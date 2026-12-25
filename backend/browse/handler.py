"""Lambda A entrypoint — Map/Browse.

Routes:
  GET /browse/tiles/{tile_id}
  GET /browse/destinations/{destination_id}
  GET /browse/search?q=...
  GET /browse/shapes?ids=<uuid>,…&level=lo|mid   (AA-847 slice 6d: line geometry by id, CIS 256)
  GET /browse/stops?ids=<component uuid>,…    (AA-1041: stops by id with their place photo, for the trip panel
      and the read-only share / print view; AA-1428: an id a CIS rebuild moved answers under the id asked for)
  GET /browse/routes?country=Nepal&days=10   (AA-674: whole-route proposals from real tours; days in the planner range)
      &tenant=<slug> on countries, routes and tour-route: an agency's planner, only the tours it sells (AA-1130)
  GET /browse/planner-settings               (AA-1223: the planner's trip-length range, CIS 516 settings, for the pages;
                                              AA-1264: + advisor_demo, the hand-off switch)
  GET /browse/tour-route?tour_id=<uuid>&source_id=<id>  (AA-812: one tour's whole route, for
      "Customise"; source_id, when known, resolves the current tour_id)
  GET /browse/catalog/tours?country=&min_days=&max_days=&month=&sort=&limit=&offset=
  GET /browse/catalog/tours/{slug}           (AA-812: tour page, catalog.tour v1)
  GET /browse/catalog/destinations           (AA-812: countries with live tours)
  GET /browse/catalog/destinations/{country} (AA-812: country page data)
  GET /browse/catalog/sitemap                (AA-812: slugs for sitemap.xml)
  GET /browse/catalog/retired                (AA-986 L6: slug suffixes of retired tours, for the 410 proxy)
  GET /browse/tenant/{slug}                  (AA-1038 R5 slice 2: the served tenant of a /{slug} path, for the BFF)
  GET /browse/tenant/{slug}/tours            (AA-1094: the tenant's tours with its own text, catalog.v_tenant_tour_v1)
  GET /browse/tenant/{slug}/tours/{tour}     (AA-1094: one tour of the tenant, its tour page)

Every read uses only the CIS catalog views (ADR 0001; stops first resolves its ids through component_ids, which also
reads tripplanner.component_id_map): /browse/catalog/* the tour views of CIS migration 225, the
place / tour-graph reads (tiles, countries, by-country, destinations, search, routes, tour-route, shapes, stops) the
place and graph views of migration 228 and later (AA-712 slice 6b). The PLACES_SOURCE switch and the frozen
tripplanner place tables it chose between are gone (AA-712 X4).

Read routes (tiles, destinations) are CDN-cacheable with a fixed TTL;
/search sends no-store. Never calls Bedrock except for the search
embedding. The core `route()` coroutine is framework-agnostic and unit-
tested directly; `handler()` adapts a Lambda Function URL / API Gateway
event onto it.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from backend import config
from backend.browse import catalog as catalog_mod
from backend.browse import countries as countries_mod
from backend.browse import destinations as dest_mod
from backend.browse import routes as routes_mod
from backend.browse import tiles as tiles_mod
from backend.browse import search as search_mod
from backend.browse import shapes as shapes_mod
from backend.browse import stops as stops_mod
from backend.browse import tenant_site as tenant_site_mod
from backend.browse import tenant_tours as tenant_tours_mod
from backend.browse import warm as warm_mod
from backend.browse.filters import BrowseFilters
from backend.browse.tiles import TileError
from backend.shared import observability, plan_chat_switch, prewarm, ratelimit, settings, tenant, tenant_assertion

_TILE_RE = re.compile(r"^/browse/tiles/([^/]+)$")
_DEST_RE = re.compile(r"^/browse/destinations/([^/]+)$")
_SEARCH_RE = re.compile(r"^/browse/search$")
_COUNTRIES_RE = re.compile(r"^/browse/countries$")
_BY_COUNTRY_RE = re.compile(r"^/browse/by-country$")
_ROUTES_RE = re.compile(r"^/browse/routes$")
_PLANNER_SETTINGS_RE = re.compile(r"^/browse/planner-settings$")
_TOUR_ROUTE_RE = re.compile(r"^/browse/tour-route$")
_SHAPES_RE = re.compile(r"^/browse/shapes$")
_STOPS_RE = re.compile(r"^/browse/stops$")
# catalog source ids are uuids today; accept any short id-like token, never free text.
_SOURCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CAT_TOURS_RE = re.compile(r"^/browse/catalog/tours$")
_CAT_TOUR_RE = re.compile(r"^/browse/catalog/tours/([a-z0-9-]{1,120})$")
_CAT_DESTS_RE = re.compile(r"^/browse/catalog/destinations$")
_CAT_DEST_RE = re.compile(r"^/browse/catalog/destinations/([a-z0-9-]{1,80})$")
_CAT_SITEMAP_RE = re.compile(r"^/browse/catalog/sitemap$")
_CAT_RETIRED_RE = re.compile(r"^/browse/catalog/retired$")
# AA-1038 R5 slice 2: any one path segment; tenant_site.lookup checks the slug shape (a bad one is the same 404).
_TENANT_RE = re.compile(r"^/browse/tenant/([^/]{1,120})$")
# AA-1094: the tours of a tenant and one tour page (catalog.v_tenant_tour_v1, CIS 404); the tour slug as /catalog/tours.
_TENANT_TOURS_RE = re.compile(r"^/browse/tenant/([^/]{1,120})/tours$")
_TENANT_TOUR_RE = re.compile(r"^/browse/tenant/([^/]{1,120})/tours/([a-z0-9-]{1,120})$")
# AA-1090 R8: an agency's own domain (Host) -> its served tenant (CIS 429 custom_domains); lookup_host checks the shape.
_TENANT_HOST_RE = re.compile(r"^/browse/tenant-host/([^/]{1,260})$")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

_CACHE_HEADERS = {
    "content-type": "application/json",
    "cache-control": f"public, max-age={config.CDN_TTL_SECONDS}",
}
# AA-1223: the planner settings change on CIS Platform › Settings; a short cache so a change shows within minutes.
_SETTINGS_HEADERS = {
    "content-type": "application/json",
    "cache-control": "public, max-age=60",
}
_NO_STORE_HEADERS = {
    "content-type": "application/json",
    "cache-control": "no-store",
}


def _resp(status: int, body: dict, headers: dict) -> dict:
    return {"statusCode": status, "headers": headers, "body": json.dumps(body)}


async def route(
    method: str,
    path: str,
    query: dict[str, Any],
    *,
    pool,
    client: ratelimit.Client = ratelimit.UNKNOWN_CLIENT,
) -> dict:
    if method != "GET":
        return _resp(405, {"error": "method not allowed"}, _NO_STORE_HEADERS)

    filters = BrowseFilters.from_query(query)

    m = _TILE_RE.match(path)
    if m:
        return await _tile_answer(m.group(1), filters, query, pool)

    if _ROUTES_RE.match(path) or _PLANNER_SETTINGS_RE.match(path):
        return await _routes_answer(path, query, pool)

    # --- AA-812: catalog reads (CIS catalog views only) ---------------------------------------
    if _CAT_TOURS_RE.match(path):
        try:
            q = catalog_mod.parse_list_query(query)
        except catalog_mod.QueryError as e:
            return _resp(400, {"error": str(e)}, _NO_STORE_HEADERS)
        return _resp(200, await catalog_mod.list_tours(q, pool=pool), _CACHE_HEADERS)

    m = _CAT_TOUR_RE.match(path)
    if m:
        data = await catalog_mod.tour_detail(m.group(1), pool=pool)
        if data is None:
            # AA-986 L6 (ADR 0015 Q5): a retired tour is 410 Gone; paused, never served or unknown stays 404.
            gone = await catalog_mod.tour_gone(m.group(1), pool=pool)
            if gone and gone["state"] == "retired":
                return _resp(410, {"error": "tour_retired", "reason": gone["reason"]}, _NO_STORE_HEADERS)
            return _resp(404, {"error": "tour not found"}, _NO_STORE_HEADERS)
        return _resp(200, data, _CACHE_HEADERS)

    if _CAT_RETIRED_RE.match(path):
        return _resp(200, await catalog_mod.retired_suffixes(pool=pool), _CACHE_HEADERS)

    if _CAT_DESTS_RE.match(path):
        return _resp(200, await catalog_mod.list_countries(pool=pool), _CACHE_HEADERS)

    # --- AA-1038 R5 slice 2 (/{slug}) and AA-1090 R8 (a custom host): the served tenant (_tenant_site_answer) -----
    answer = await _tenant_site_answer(path, pool)
    if answer is not None:
        return answer

    # --- AA-1094: a tenant's own tours (catalog.v_tenant_tour_v1, CIS 404); the slug resolved first, served only ----
    m = _TENANT_TOURS_RE.match(path) or _TENANT_TOUR_RE.match(path)
    if m:
        try:
            q = catalog_mod.parse_list_query(query) if m.re is _TENANT_TOURS_RE else None
        except catalog_mod.QueryError as e:
            return _resp(400, {"error": str(e)}, _NO_STORE_HEADERS)
        try:
            site = await tenant_site_mod.lookup(m.group(1), pool=pool)
            if site is None:
                return _resp(404, {"error": "tenant not found"}, _NO_STORE_HEADERS)
            if q is not None:
                return _resp(200, await tenant_tours_mod.list_tours(site, q, pool=pool), _CACHE_HEADERS)
            data = await tenant_tours_mod.tour_detail(site, m.group(2), pool=pool)
        except (tenant_site_mod.TenantLookupUnavailable, tenant_tours_mod.TenantToursUnavailable):
            return _resp(503, {"error": "tenant tours unavailable"}, _NO_STORE_HEADERS)
        if data is None:
            return _resp(404, {"error": "tour not found"}, _NO_STORE_HEADERS)
        return _resp(200, data, _CACHE_HEADERS)

    m = _CAT_DEST_RE.match(path)
    if m:
        data = await catalog_mod.destination_page(m.group(1), pool=pool)
        if data is None:
            return _resp(404, {"error": "destination not found"}, _NO_STORE_HEADERS)
        return _resp(200, data, _CACHE_HEADERS)

    if _CAT_SITEMAP_RE.match(path):
        return _resp(200, await catalog_mod.sitemap(pool=pool), _CACHE_HEADERS)

    if _TOUR_ROUTE_RE.match(path):
        return await _tour_route_answer(query, pool)

    if _COUNTRIES_RE.match(path):
        refused, scope = await _tenant_scope(query, pool)
        if refused:
            return refused
        data = await countries_mod.list_countries(pool=pool, scope=scope)
        return _resp(200, data, _CACHE_HEADERS)

    if _BY_COUNTRY_RE.match(path):
        return await _by_country_answer(query, pool)

    m = _DEST_RE.match(path)
    if m:
        data = await dest_mod.destination_detail(m.group(1), pool=pool)
        if data is None:
            # AA-847: a destination CIS merged into another answers 301 to its keeper (relative Location: the
            # last path segment is replaced, whatever prefix the CDN / BFF puts in front)
            keeper = await dest_mod.destination_redirect(m.group(1), pool=pool)
            if keeper:
                return _resp(301, {"redirect_to": keeper}, {**_CACHE_HEADERS, "location": keeper})
            return _resp(404, {"error": "destination not found"}, _NO_STORE_HEADERS)
        return _resp(200, data, _CACHE_HEADERS)

    if _SHAPES_RE.match(path):
        def _q1(key: str) -> Optional[str]:
            v = query.get(key)
            return (v[0] if v else None) if isinstance(v, list) else v
        try:
            data = await shapes_mod.shapes(_q1("ids"), _q1("level"), pool=pool)
        except shapes_mod.ShapesError as e:
            return _resp(400, {"error": str(e)}, _NO_STORE_HEADERS)
        return _resp(200, data, _CACHE_HEADERS)

    if _STOPS_RE.match(path):
        ids = query.get("ids")
        if isinstance(ids, list):
            ids = ids[0] if ids else None
        try:
            data = await stops_mod.stops(ids, pool=pool)
        except stops_mod.StopsError as e:
            return _resp(400, {"error": str(e)}, _NO_STORE_HEADERS)
        return _resp(200, data, _CACHE_HEADERS)

    if _SEARCH_RE.match(path):
        q = query.get("q")
        if isinstance(q, list):
            q = q[0] if q else None
        refused, sold = await _tenant_countries(query, pool)
        if refused:
            return refused
        filters = filters.scoped(sold)
        # AA-1015: 30 searches per minute per traveller IP (twice that signed in), when the BFF told us the IP. A query
        # with no word never reaches the model and is not counted.
        if client.ip and search_mod.has_search_word(q):
            decision = await ratelimit.hit(pool, ratelimit.SCOPE_SEARCH, ratelimit.KIND_IP, client.ip,
                                           signed_in=client.signed_in)
            if not decision.allowed:
                return _resp(429, ratelimit.limited_body(decision),
                             ratelimit.limited_headers(decision, _NO_STORE_HEADERS))
        # AA-642 S0: a refused model call (cap, spend or route unreadable) is a keyword ranking, never 503.
        # AA-1200: the planner's language picks the similarity floor (anything but "vi" is the default floor).
        data = await search_mod.search(q or "", filters, pool=pool, lang=search_mod.request_lang(query))
        return _resp(200, data, _NO_STORE_HEADERS)

    return _resp(404, {"error": "not found"}, _NO_STORE_HEADERS)


# --- Lambda adapter ---------------------------------------------------------

def _extract_request(event: dict) -> tuple[str, str, dict]:
    """Pull (method, path, query) from a Function URL / API Gateway v2 event."""
    ctx = event.get("requestContext", {})
    http = ctx.get("http", {})
    method = http.get("method") or event.get("httpMethod") or "GET"
    path = http.get("path") or event.get("rawPath") or event.get("path") or "/"
    query = event.get("queryStringParameters") or {}
    return method, path, query


# AA-871: the route NAME for the request_completed log line (never the path, which carries ids and slugs).
_ROUTE_NAMES: tuple[tuple[re.Pattern, str], ...] = (
    (_TILE_RE, "tiles"), (_DEST_RE, "destination"), (_SEARCH_RE, "search"), (_COUNTRIES_RE, "countries"),
    (_BY_COUNTRY_RE, "by_country"), (_ROUTES_RE, "routes"), (_TOUR_ROUTE_RE, "tour_route"), (_SHAPES_RE, "shapes"),
    (_STOPS_RE, "stops"), (_PLANNER_SETTINGS_RE, "planner_settings"),
    (_CAT_TOURS_RE, "catalog_tours"), (_CAT_TOUR_RE, "catalog_tour"), (_CAT_DESTS_RE, "catalog_destinations"),
    (_CAT_DEST_RE, "catalog_destination"), (_CAT_SITEMAP_RE, "catalog_sitemap"), (_CAT_RETIRED_RE, "catalog_retired"),
    (_TENANT_RE, "tenant"), (_TENANT_TOURS_RE, "tenant_tours"), (_TENANT_TOUR_RE, "tenant_tour"),
    (_TENANT_HOST_RE, "tenant_host"),
)


async def _tenant_site_answer(path: str, pool: Any) -> Optional[dict]:
    """The served tenant of a /{slug} path (GET /browse/tenant/{slug}, CIS 379) or of a custom host (GET
    /browse/tenant-host/{host}, CIS 429 custom_domains), else None for any other path."""
    m = _TENANT_RE.match(path)
    lookup = tenant_site_mod.lookup
    if m is None:
        m = _TENANT_HOST_RE.match(path)
        lookup = tenant_site_mod.lookup_host
    if m is None:
        return None
    try:
        site = await lookup(m.group(1), pool=pool)
    except tenant_site_mod.TenantLookupUnavailable:
        # Transient: the BFF does not cache it and the page shows a retryable error, never the 404 page.
        return _resp(503, {"error": "tenant lookup unavailable"}, _NO_STORE_HEADERS)
    if site is None:
        return _resp(404, {"error": "tenant not found"}, _NO_STORE_HEADERS)
    # AA-1186: whether this agency's planner offers the chat (its setting, the pilot rule); no field = no chat tab.
    site["plan_chat"] = await plan_chat_switch.enabled(pool, site["tenant_id"])
    # The BFF keeps its own short cache; a suspension must not sit in a shared cache.
    return _resp(200, {"tenant": site}, _NO_STORE_HEADERS)


def _one(query: dict, key: str) -> str:
    """One query value as a stripped string ("" when absent)."""
    v = query.get(key)
    return str((v[0] if v else "") if isinstance(v, list) else (v or "")).strip()


def days_range() -> tuple[int, int]:
    """AA-1223: the planner's trip-length range (days_min, days_max) from the settings snapshot (CIS 516; the code
    defaults when unreadable). The two keys' bounds do not overlap (1-7, 14-60), so min < max always holds."""
    return (int(settings.get(settings.PLANNER_DAYS_MIN)), int(settings.get(settings.PLANNER_DAYS_MAX)))


async def _routes_answer(path: str, query: dict, pool: Any) -> dict:
    """GET /browse/routes?country=&days=[&tenant=]: AA-674 whole-route proposals (AA-1130: an agency's own tours).
    AA-1223: ``days`` must lie in the planner's range (settings), the same range the pages offer; GET
    /browse/planner-settings answers that range (``{days_min, days_max}``, 60 s cache) for the pages. AA-1264: and
    ``advisor_demo`` (tripplanner.handoff.advisor_demo, the switch the hand-off Lambda obeys), so the planner's end
    action (Share on the AA demo, Send when the hand-off is live) follows the admin setting, not a build-time env.
    AA-1186: and ``plan_chat``, the chat switch of AA's own planner (an agency's is in its tenant answer).
    AA-1347: and ``shared_trip``, the wording of the shared trip page (tripplanner.shared_trip.wording)."""
    lo, hi = days_range()
    if _PLANNER_SETTINGS_RE.match(path):
        demo = bool(settings.get(settings.ADVISOR_HANDOFF_DEMO))
        chat = await plan_chat_switch.enabled(pool, config.DEFAULT_TENANT_ID)
        return _resp(200, {"days_min": lo, "days_max": hi, "advisor_demo": demo, "plan_chat": chat,
                           "shared_trip": settings.get(settings.SHARED_TRIP_WORDING)}, _SETTINGS_HEADERS)
    country, days_raw = _one(query, "country"), _one(query, "days")
    if not country or not days_raw.isdigit() or not lo <= int(days_raw) <= hi:
        return _resp(400, {"error": f"country and days ({lo}-{hi}) required"}, _NO_STORE_HEADERS)
    refused, scope = await _tenant_scope(query, pool)
    if refused:
        return refused
    async with pool.acquire() as conn:
        data = await routes_mod.proposals(conn, country, int(days_raw), scope=scope)
    return _resp(200, data, _CACHE_HEADERS)


async def _tour_route_answer(query: dict, pool: Any) -> dict:
    """GET /browse/tour-route?tour_id=&source_id=[&tenant=]: AA-812 one tour's route (AA-1130: a tour the agency sells,
    under its title)."""
    tid, sid = _one(query, "tour_id"), _one(query, "source_id")
    if tid and not _UUID_RE.match(tid):
        return _resp(400, {"error": "tour_id must be a uuid"}, _NO_STORE_HEADERS)
    if sid and not _SOURCE_ID_RE.match(sid):
        return _resp(400, {"error": "source_id is malformed"}, _NO_STORE_HEADERS)
    if not tid and not sid:
        return _resp(400, {"error": "tour_id (uuid) or source_id required"}, _NO_STORE_HEADERS)
    refused, scope = await _tenant_scope(query, pool)
    if refused:
        return refused
    async with pool.acquire() as conn:
        current = await routes_mod.resolve_tour_id(conn, tid or None, sid or None)
        if scope is not None:
            # AA-1130: an agency's planner opens only a tour the agency sells, under its own title.
            key = (await conn.fetchval(routes_mod.SOURCE_BY_TOUR_SQL, current) if current else None) or sid
            if key not in scope:
                return _resp(404, {"error": "no planner route for this tour", "tour": None}, _NO_STORE_HEADERS)
        proposal = await routes_mod.tour_route(conn, current) if current else None
        fallback = await routes_mod.tour_fallback(conn, current) if current and proposal is None else None
    if scope is not None:
        proposal, fallback = routes_mod.scope_tour_route(proposal, fallback, scope[key].get("title"))
    if proposal is None:
        # The planner pre-fills country + days and shows the tour's day list from `tour`.
        return _resp(404, {"error": "no planner route for this tour", "tour": fallback},
                     _NO_STORE_HEADERS)
    return _resp(200, {"tour_id": current, "proposal": proposal}, _CACHE_HEADERS)


async def _tenant_scope(query: dict, pool: Any) -> tuple[Optional[dict], Optional[dict[str, dict]]]:
    """AA-1130 (S283 audit T1): (refusal, scope) for the route finder's reads (countries, routes, tour-route) of an
    agency's planner, which names its tenant (`tenant=<slug>`, unsigned: the answer is the agency's public tour list).

    No `tenant`: (None, None), every tour (AA's planner). A served agency: the tours it sells by source_id
    (tenant_tours.served_scope), empty when it sells none; the AA-hosted demo tenant: None (it serves the AA
    catalogue). An unknown or unserved slug is a 404 before any catalogue read; a lookup or view read that cannot
    answer is a 503 no-store, never the unscoped AA list."""
    slug = _one(query, "tenant")
    if not slug:
        return None, None
    try:
        site = await tenant_site_mod.lookup(slug, pool=pool)
        if site is None:
            return _resp(404, {"error": "tenant not found"}, _NO_STORE_HEADERS), None
        return None, await tenant_tours_mod.served_scope(site, pool=pool)
    except (tenant_site_mod.TenantLookupUnavailable, tenant_tours_mod.TenantToursUnavailable):
        return _resp(503, {"error": "tenant tours unavailable"}, _NO_STORE_HEADERS), None


async def _tenant_countries(query: dict, pool: Any) -> tuple[Optional[dict], Optional[tuple[str, ...]]]:
    """AA-1343: (refusal, countries) for the map's reads (tiles, by-country, search) of an agency's planner, which names
    its tenant as the route finder does (`tenant=<slug>`): only places in the countries of the tours the agency sells.

    The same answers as _tenant_scope: no `tenant` or the AA-hosted tenant = (None, None), every country; an agency
    that sells nothing = (); an unknown slug 404; a read that cannot answer 503, never AA's whole map. A place opened
    by its id (/browse/destinations/{id}) is not narrowed: a tour the agency sells may stop in a second country, and
    the traveller opens that stop from the trip."""
    slug = _one(query, "tenant")
    if not slug:
        return None, None
    try:
        served, sold = await tenant_tours_mod.sold_countries_of(slug, pool=pool, lookup=tenant_site_mod.lookup)
    except (tenant_site_mod.TenantLookupUnavailable, tenant_tours_mod.TenantToursUnavailable):
        return _resp(503, {"error": "tenant tours unavailable"}, _NO_STORE_HEADERS), None
    if not served:
        return _resp(404, {"error": "tenant not found"}, _NO_STORE_HEADERS), None
    return None, sold


async def _tile_answer(tile: str, filters: Any, query: dict, pool: Any) -> dict:
    """GET /browse/tiles/{tile}[?tenant=]: one map cell."""
    refused, sold = await _tenant_countries(query, pool)
    if refused:
        return refused
    try:
        data = await tiles_mod.query_tile(tile, filters.scoped(sold), pool=pool)
    except TileError as e:
        return _resp(400, {"error": str(e)}, _NO_STORE_HEADERS)
    return _resp(200, data, _CACHE_HEADERS)


async def _by_country_answer(query: dict, pool: Any) -> dict:
    """GET /browse/destinations/by-country?country=[&tenant=]."""
    country = _one(query, "country")
    if not country:
        return _resp(400, {"error": "country required"}, _NO_STORE_HEADERS)
    refused, sold = await _tenant_countries(query, pool)
    if refused:
        return refused
    return _resp(200, await countries_mod.destinations_in_country(country, pool=pool, scope=sold), _CACHE_HEADERS)


def route_name(method: str, path: str) -> str:
    for rx, name in _ROUTE_NAMES:
        if rx.match(path):
            return name
    return "unknown"


def _handle(event, context):  # pragma: no cover - thin AWS adapter
    from backend.shared import auth
    from backend.shared.db import event_loop, get_pool

    denied = auth.check_event(event)
    if denied is not None:
        return denied

    method, path, query = _extract_request(event)
    headers = auth._headers_lower(event)  # noqa: SLF001
    # AA-1015: the traveller's IP and signed-in state, trusted only with the right edge key (ratelimit.py).
    client = ratelimit.client_from_headers(headers)
    # AA-1038 slice 3: a /{slug} planner's search names its tenant (the BFF's signed assertion, checked before any
    # SQL), so the tenant's AI budget applies and the ledger row carries the tenant. No header = AA's own site.
    picked = search_tenant(headers)
    if "response" in picked:
        return picked["response"]

    async def _run():
        pool = await get_pool()
        await settings.refresh(pool)          # S279 L5: the search allowance and its signed-in factor (cached 25 s)
        if picked["tenant_id"] is None:
            return await route(method, path, query, pool=pool, client=client)
        with tenant.using(picked["tenant_id"], source=tenant.SOURCE_ASSERTION):
            return await route(method, path, query, pool=pool, client=client)

    # AA-1267: the container's one loop, the one the init phase opened the pool on (db.open_at_init).
    return event_loop().run_until_complete(_run())


def search_tenant(headers: dict[str, str]) -> dict:
    """{"tenant_id": <uuid> | None} from the request's tenant assertion, else {"response": 401 | 503}. The browse reads
    are the same for every tenant (catalog views), so only the AI budget and the ledger row use it."""
    try:
        checked = tenant_assertion.from_headers(headers)
    except tenant_assertion.AssertionRefused:
        return {"response": tenant_assertion.refused_response()}
    except tenant_assertion.AssertionKeyUnavailable:
        return {"response": tenant_assertion.unavailable_response()}
    return {"tenant_id": checked.tenant_id if checked else None}


# AA-871: request id (BFF header > API Gateway requestId), one JSON request_completed line, Sentry when SENTRY_DSN set.
handler = observability.instrument(_handle, "browse", route_name)

# AA-1267: logging, Sentry, the secret reads, the pool's one connection and the warm-up statements (browse/warm.py) in
# the init phase (full CPU), not in the first request. A no-op off Lambda; never raises (a failed step is left to the
# request path, as before); the connection step is bounded by config.DB_INIT_TIMEOUT_S.
prewarm.prewarm("browse", warm=warm_mod.warm)
