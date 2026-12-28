"""AA-1094 (root ADR 0019 d10, S278 audit M20) — the tours of one agency tenant, with the tenant's own text.

GET /browse/tenant/{slug}/tours            the planner's tour list on /{slug}/plan
GET /browse/tenant/{slug}/tours/{tour}     the tenant's tour page /{slug}/tours/{tour}

Both read the CIS contract view catalog.v_tenant_tour_v1 (CIS 404, contract catalog.tenant_tour.v1, SELECT to role
tripplanner): one row per live AA tour with a version publishable on the tenant's site (approved by it, its own
edit, or AI text whose QA passed), with the served text and the AA facts of the live tour. AA liveness wins (a retired or paused tour is not in the view).

The slug is resolved first (tenant_site.lookup: only a SERVED tenant). The AA-hosted tenant aa-tripplanner
(config.is_aa_hosted: its fixed tenant id, never `kind`) has no agency text of its own: its list is the AA catalogue
(catalog.list_tours) with `source: "aa"`, so its planner keeps linking to the AA tour pages; it has no tenant tour page
(404). Every other served tenant, a synthetic demo agency (kind demo) included, lists its own adopted tours and has
tenant tour pages; one with no adopted tour lists nothing, never the AA catalogue (AA-1094, S278 finding: keying on
kind demo gave every synthetic agency the AA catalogue).

The view absent or not granted (42P01 / 42501: CIS 404 not applied yet): an agency lists no tour and has no tour
page; one log line says why. Any other read error raises (the handler answers 503 no-store).

No price is read or answered: the agency is the merchant of record (ADR 0019 b5) and AA's suggested retail price is
AA's catalogue price, not the agency's. No score, no personal data (the view carries none).
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Optional

from backend import config
from backend.browse import catalog

VIEW = "catalog.v_tenant_tour_v1"
VIEW_ABSENT_SQLSTATES = frozenset({"42P01", "42501"})
# The generator name of a tenant's T2 text (CIS ai_marking.version_mark GENERATOR is admin-side; this is the public
# label the page shows, as catalog.CATALOG_AI_GENERATOR is for AA's text).
TENANT_AI_GENERATOR = "Adventure Asia content writer"

# Column names, never * (the CIS test test_aa1094_migration_404.py pins the view's columns; the stand-in of
# backend/tests/test_aa1038_tenant_site_pg.py copies them).
COLUMNS = """
    t.source_system, t.source_id, t.tour_id::text AS tour_id, t.slug, t.title, t.subtitle, t.summary, t.highlights,
    t.itinerary_text, t.seo_title, t.seo_meta, t.country, t.duration_raw, t.duration_days, t.best_time_to_go,
    t.photo_count, t.version_id::text AS version_id, t.text_updated_at, t.human_edited,
    t.content_hash
"""

CARDS_SQL = f"""
    SELECT {COLUMNS}
    FROM {VIEW} t
    WHERE t.tenant_id = $1::uuid
      AND ($2::text IS NULL OR {catalog._COUNTRY_SLUG_SQL} = $2::text)
      AND ($3::int IS NULL OR t.duration_days >= $3::int)
      AND ($4::int IS NULL OR t.duration_days <= $4::int)
"""

BY_SLUG_SQL = f"""
    SELECT {COLUMNS}
    FROM {VIEW} t
    WHERE t.tenant_id = $1::uuid AND (t.slug = $2 OR ($3 <> '' AND left(replace(t.source_id, '-', ''), 8) = $3))
    ORDER BY (t.slug = $2) DESC
    LIMIT 1
"""


# AA-1480: the contract view carries the cover's path only, so the finished cover URLs of the tours shown are read from
# the AA photo view: a tour's cover is its photo at position 1 (catalog.v_tour, CIS 566).
COVERS_SQL = """
    SELECT tour_id::text AS tour_id, url_large, url_medium, url_small
    FROM catalog.v_tour_photo WHERE tour_id = ANY($1::uuid[]) AND position = 1
"""


# AA-1130 (S283 audit T1): the tours an agency sells, for the route finder of its planner (countries, routes,
# tour-route): source id, the agency's title, the tour's country and length. No text beyond the title.
SCOPE_SQL = f"""
    SELECT t.source_id, t.title, t.country, t.duration_days
    FROM {VIEW} t
    WHERE t.tenant_id = $1::uuid
"""


# AA-1485: the find_tours read of the planning chat on an agency's planner: the agency's tours whose own title or
# summary holds every search word. $3 = words already reduced to letters and digits (chat_tools.search_words). The
# order is the one of the AA read (chat_tools.FIND_TOURS_SQL).
FIND_SQL = f"""
    SELECT t.tour_id::text AS tour_id, t.title, t.country, t.duration_days
    FROM {VIEW} t
    WHERE t.tenant_id = $1::uuid
      AND ($2::text IS NULL OR lower(t.country) = lower($2::text))
      AND (cardinality(coalesce($3::text[], '{{}}')) = 0 OR (
            SELECT bool_and((t.title || ' ' || coalesce(t.summary, '')) ILIKE '%' || w || '%')
            FROM unnest($3::text[]) AS w))
      AND ($4::int IS NULL OR t.duration_days <= $4::int)
    ORDER BY t.duration_days NULLS LAST, t.title
    LIMIT $5::int
"""


# AA-1343: the countries of the tours an agency sells, lower-cased: the only countries its planner's map shows.
SOLD_COUNTRIES_SQL = f"""
    SELECT DISTINCT lower(t.country) AS country
    FROM {VIEW} t
    WHERE t.tenant_id = $1::uuid AND t.country IS NOT NULL AND t.country <> ''
"""
# A map view asks for several tiles at once, each needing the same list: kept per container, as long as the BFF keeps
# the tenant itself (frontend/lib/tenantSite.ts TENANT_TTL_MS). Read caches, not a product policy.
SOLD_TTL_S = 60.0  # technical-constant: the BFF's tenant cache window
SOLD_MAX = 200  # technical-constant: memory bound of the container cache
_sold: dict[str, tuple[float, Optional[tuple[str, ...]]]] = {}
_clock: Callable[[], float] = time.monotonic


class TenantToursUnavailable(Exception):
    """The view could not be read (database or pool error): unknown, not "no tours"."""


def tenant_ai_mark(text_updated_at: Any, human_edited: Any) -> dict:
    """The machine-readable mark of a tenant's T2 text (EU AI Act Art. 50(2)): an AI rewrite made at the version's
    time; a tenant edit is AI-assisted and human-edited, with no generation time of its own (CIS version_mark)."""
    edited = bool(human_edited)
    return {
        "ai_generated": True,
        "generator": TENANT_AI_GENERATOR,
        "model": None,
        "generated_at": None if edited else catalog._iso(text_updated_at),
        "human_edited": edited,
    }


def _card(r: Any) -> dict:
    """A tenant tour as the planner's TourCard (the same keys as catalog._card)."""
    return {
        "source_id": r["source_id"],
        "tour_id": r["tour_id"],
        "slug": r["slug"],
        "title": r["title"],
        "subtitle": r["subtitle"],
        "summary": r["summary"],
        "country": r["country"],
        "country_slug": catalog.slugify(r["country"]),
        "duration_days": r["duration_days"],
        "duration_raw": r["duration_raw"],
        "best_time_to_go": r["best_time_to_go"],
        "highlights": catalog._str_list(r["highlights"])[:3],
        # filled by _own_covers for the tours of the page
        "cover_url": None,
        "cover_url_medium": None,
        "cover_url_small": None,
        "cover_source": None,
        "cover_place": None,
        "cover_country": None,
        "photo_count": r["photo_count"] or 0,
        "lifecycle_stage": None,
        # The tenant's text date stands in for the publish date (the "recent" / "featured" sorts).
        "published_at": catalog._iso(r["text_updated_at"]),
        "updated_at": catalog._iso(r["text_updated_at"]),
        "ai": tenant_ai_mark(r["text_updated_at"], r["human_edited"]),
    }


async def _own_covers(cards: list[dict], *, pool: Any) -> None:
    """Give each card its tour's own cover, in place; a tour without one keeps None (fill_fallback_covers is next)."""
    ids = [c["tour_id"] for c in cards]
    covers = {r["tour_id"]: r for r in await pool.fetch(COVERS_SQL, ids)} if ids else {}
    for c in cards:
        r = covers.get(c["tour_id"])
        if r and r["url_large"]:
            c.update(cover_url=r["url_large"], cover_url_medium=r["url_medium"] or None,
                     cover_url_small=r["url_small"] or None, cover_source="tour")


async def _fetch(pool: Any, sql: str, *args: Any) -> Optional[list]:
    """Rows of the view, None when the view is absent for this role (before CIS 404)."""
    try:
        return await pool.fetch(sql, *args)
    except Exception as exc:  # noqa: BLE001 — only the type is logged, never str(exc) (asyncpg echoes values)
        if getattr(exc, "sqlstate", None) in VIEW_ABSENT_SQLSTATES:
            print(json.dumps({"evt": "tenant_tour_view_unreadable", "error": type(exc).__name__}))
            return None
        print(json.dumps({"evt": "tenant_tours_failed", "error": type(exc).__name__}))
        raise TenantToursUnavailable(type(exc).__name__) from None


def serves_aa_catalogue(site: dict) -> bool:
    """True for the AA-hosted tenant only (config.is_aa_hosted on the tenant id); the tenant's `kind` plays no part."""
    return config.is_aa_hosted(site.get("tenant_id"))


async def served_scope(site: dict, *, pool: Any) -> Optional[dict[str, dict]]:
    """AA-1130: the tours a served tenant sells, {source_id: {title, country, duration_days}}, for its planner's route
    finder. None for the AA-hosted tenant (it serves the AA catalogue, so nothing is narrowed); an agency that sells
    no tour, or the view absent (before CIS 404), is an empty scope (the finder proposes nothing, never AA's tours).
    A read error raises TenantToursUnavailable."""
    if serves_aa_catalogue(site):
        return None
    rows = await _fetch(pool, SCOPE_SQL, site["tenant_id"]) or []
    return {r["source_id"]: {"title": r["title"], "country": r["country"], "duration_days": r["duration_days"]}
            for r in rows}


async def find_tours(tenant_id: str, *, country: Optional[str], words: Optional[list[str]], max_days: Optional[int],
                     limit: int, pool: Any) -> list:
    """AA-1485: the agency's tours (tour_id, its own title, country, duration_days) that match, for the planning chat;
    none when the view is absent. A read error raises TenantToursUnavailable."""
    return await _fetch(pool, FIND_SQL, tenant_id, country, words, max_days, limit) or []


async def sold_countries(site: dict, *, pool: Any) -> Optional[tuple[str, ...]]:
    """AA-1343: the lower-cased countries of the tours a served tenant sells; None for the AA-hosted tenant (not
    narrowed), () for an agency that sells none (or the view absent). A read error raises TenantToursUnavailable."""
    if serves_aa_catalogue(site):
        return None
    rows = await _fetch(pool, SOLD_COUNTRIES_SQL, site["tenant_id"]) or []
    return tuple(sorted(r["country"] for r in rows))


async def sold_countries_of(slug: str, *, pool: Any,
                            lookup: Callable[..., Any]) -> tuple[bool, Optional[tuple[str, ...]]]:
    """(served, sold_countries) of a tenant slug, kept SOLD_TTL_S per container. ``lookup`` is tenant_site.lookup; an
    unknown or unserved slug is (False, None) and is not kept, nor is a read that failed (it raises)."""
    now = _clock()
    hit = _sold.get(slug)
    if hit is not None and now < hit[0]:
        return True, hit[1]
    site = await lookup(slug, pool=pool)
    if site is None:
        _sold.pop(slug, None)
        return False, None
    countries = await sold_countries(site, pool=pool)
    if len(_sold) >= SOLD_MAX:
        _sold.clear()
    _sold[slug] = (now + SOLD_TTL_S, countries)
    return True, countries


def reset_sold() -> None:
    """Forget the kept countries (tests)."""
    _sold.clear()


async def list_tours(site: dict, q: dict, *, pool: Any) -> dict:
    """The planner's tour list of a served tenant: the AA catalogue for the AA-hosted tenant (`source: "aa"`), the
    tenant's own tours otherwise (`source: "tenant"`, empty when it adopted none). Same page shape as
    catalog.list_tours."""
    if serves_aa_catalogue(site):
        return {**await catalog.list_tours(q, pool=pool), "source": "aa"}
    rows = await _fetch(pool, CARDS_SQL, site["tenant_id"], q["country"], q["min_days"], q["max_days"]) or []
    cards = [_card(r) for r in rows]
    countries = sorted({c["country"] for c in cards if c["country"]})
    if q["month"]:
        cards = [c for c in cards
                 if (m := catalog.months_from_text(c["best_time_to_go"])) is None or q["month"] in m]
    cards = catalog.sort_cards(cards, q["sort"])
    page = cards[q["offset"]: q["offset"] + q["limit"]]
    await _own_covers(page, pool=pool)
    await catalog.fill_fallback_covers(page, pool=pool)
    return {
        "filters": {k: q[k] for k in ("country", "min_days", "max_days", "month", "sort")},
        "total": len(cards),
        "limit": q["limit"],
        "offset": q["offset"],
        "tours": page,
        # AA-1343: the countries of the listed tours (the country and length filters applied, not the month), so the
        # planner can say that a link names a country the agency does not sell.
        "countries": countries,
        "source": "tenant",
    }


async def tour_detail(site: dict, slug: str, *, pool: Any) -> Optional[dict]:
    """One tour of a served agency tenant with the tenant's text, or None (the AA-hosted tenant, a tour the tenant did
    not make its own, a tour AA no longer serves, or the view absent). The slug may be an older spelling: its source-id
    suffix finds the tour and `slug` in the answer is the current one (the page redirects)."""
    if serves_aa_catalogue(site):
        return None
    slug = (slug or "").strip().lower()
    rows = await _fetch(pool, BY_SLUG_SQL, site["tenant_id"], slug, catalog.source_id_suffix(slug))
    if not rows:
        return None
    t = rows[0]
    photos = await pool.fetch(catalog.TOUR_PHOTOS_SQL, t["tour_id"])     # in position order: the first is the cover
    cover = catalog.photo_sizes(photos[0]) if photos else {"url": None, "url_medium": None, "url_small": None}
    out = {
        "contract": "catalog.tenant_tour",
        "version": 1,
        "tenant": {"slug": site["slug"], "name": site["name"]},
        "source_system": t["source_system"],
        "source_id": t["source_id"],
        "tour_id": t["tour_id"],
        "slug": t["slug"],
        "title": t["title"],
        "subtitle": t["subtitle"],
        "summary": t["summary"],
        "highlights": catalog._str_list(t["highlights"]),
        "itinerary_text": t["itinerary_text"],
        "seo_title": t["seo_title"],
        "seo_meta": t["seo_meta"],
        "country": t["country"],
        "country_slug": catalog.slugify(t["country"]),
        "duration_raw": t["duration_raw"],
        "duration_days": t["duration_days"],
        "best_time_to_go": t["best_time_to_go"],
        "cover_url": cover["url"],
        "cover_url_medium": cover["url_medium"],
        "cover_url_small": cover["url_small"],
        "cover_source": "tour" if cover["url"] else None,
        "cover_place": None,
        "cover_country": None,
        "photo_count": t["photo_count"] or 0,
        "content_hash": t["content_hash"],
        "ai": tenant_ai_mark(t["text_updated_at"], t["human_edited"]),
        "photos": [
            {"photo_id": p["photo_id"], "path": p["path"], "place_label": p["place_label"],
             "width": p["width"], "height": p["height"], "position": p["position"],
             **catalog.photo_sizes(p)}
            for p in catalog._unique_paths(photos)
        ],
    }
    if not out["photos"]:
        await catalog.fill_fallback_covers([out], pool=pool)
    return out
