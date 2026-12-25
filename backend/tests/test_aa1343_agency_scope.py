"""AA-1343 — an agency's planner holds only the countries of the tours the agency sells, enforced by the answers.

The map's reads (tiles, by-country, search) take `tenant=<slug>` as the route finder's do; the trip's suggestions take
the signed tenant; the tour list names its countries; a page of tour cards reads its prices in one call. Offline: the
recording fake pool of test_aa1130_tenant_route_finder.py. Invented names and places only.
"""
from __future__ import annotations

import json
import uuid

import pytest

from backend.assembly import day_addons
from backend.assembly import handler as assembly
from backend.assembly import suggestions as sg
from backend.browse import countries as countries_mod
from backend.browse import handler as h
from backend.browse import search as search_mod
from backend.browse import tenant_site, tenant_tours
from backend.browse.filters import BrowseFilters
from backend.shared import agency_prices, tenant
from backend.tests.test_aa1130_tenant_route_finder import AGENCY, DEMO, Pool, _PgError, _site_row


def with_scope(sql: str, args: tuple) -> tuple:
    """The suggestions' arguments for a text of them: plus the agency's countries ($9, NULL = every country) where it has
    them (test_places_source_pg.py also runs older, frozen texts without)."""
    return (*args, None) if "$9" in sql else args

SOLD = [{"country": "laos"}]
SLUG = "quillmere-voyages"
MAP_READS = [
    ("/browse/tiles/0_90_90", {}),
    ("/browse/by-country", {"country": "Laos"}),
    ("/browse/search", {"q": "lantern market"}),
]


@pytest.fixture(autouse=True)
def _fresh():
    tenant_tours.reset_sold()
    yield
    tenant_tours.reset_sold()


@pytest.fixture(autouse=True)
def _no_model(monkeypatch):
    """Search ranks by keyword: no model call in these tests."""
    async def none(q, pool):
        return None, "throttle"
    monkeypatch.setattr(search_mod, "_query_vector", none)


def _pool(sold=SOLD, site=None, **kw) -> Pool:
    return Pool(site=_site_row() if site is None else site,
                rules=[("SELECT DISTINCT lower(t.country)", sold)], **kw)


async def _get(pool, path, query):
    r = await h.route("GET", path, query, pool=pool)
    return r["statusCode"], json.loads(r["body"])


def _catalogue(pool) -> list:
    return [(s, a) for s, a in pool.calls if "catalog.v_destination" in s]


@pytest.mark.parametrize("path,query", MAP_READS)
async def test_the_map_reads_of_an_agency_are_bound_to_its_countries(path, query):
    pool = _pool()
    status, _ = await _get(pool, path, {**query, "tenant": SLUG})
    assert status == 200
    ((sql, args),) = _catalogue(pool)
    if path.endswith("by-country"):
        assert args == ("Laos",)      # the country itself was checked against the agency's
    else:
        assert "lower(d.country) = ANY(" in sql and args[-1] == ["laos"]


@pytest.mark.parametrize("path,query", MAP_READS)
async def test_an_agency_without_tours_gets_an_empty_map_and_no_catalogue_read(path, query):
    pool = _pool(sold=[])
    status, body = await _get(pool, path, {**query, "tenant": SLUG})
    assert status == 200 and body["destinations"] == [] and _catalogue(pool) == []


@pytest.mark.parametrize("path,query", MAP_READS)
async def test_the_map_of_aa_and_of_the_demo_tenant_is_not_narrowed(path, query):
    bare, demo = _pool(), _pool(site=_site_row(DEMO, "aa-tripplanner"))
    await _get(bare, path, query)
    await _get(demo, path, {**query, "tenant": "aa-tripplanner"})
    assert _catalogue(bare) == _catalogue(demo) != []
    assert "lower(d.country)" not in _catalogue(bare)[0][0]


@pytest.mark.parametrize("path,query", MAP_READS)
async def test_an_unknown_tenant_is_404_and_a_failed_read_503_never_the_whole_map(path, query):
    pool = Pool(site=None)
    assert (await _get(pool, path, {**query, "tenant": "no-such-agency"}))[0] == 404
    assert _catalogue(pool) == []
    down = Pool(site=None, lookup_error=_PgError("57014"))
    assert (await _get(down, path, {**query, "tenant": SLUG}))[0] == 503
    assert _catalogue(down) == []


async def test_a_country_the_agency_does_not_sell_has_no_place():
    pool = _pool()
    status, body = await _get(pool, "/browse/by-country", {"country": "Norland", "tenant": SLUG})
    assert status == 200 and body == {"destinations": []} and _catalogue(pool) == []
    # another country in the filter of a tile stays inside the agency's countries (both conditions apply)
    await _get(pool, "/browse/tiles/0_90_90", {"country": "Norland", "tenant": SLUG})
    ((sql, args),) = _catalogue(pool)
    assert "d.country = $5" in sql and "lower(d.country) = ANY($6::text[])" in sql and args[4:] == ("Norland", ["laos"])


async def test_the_countries_of_an_agency_are_kept_a_minute_per_slug_and_a_failure_is_not(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(tenant_tours, "_clock", lambda: now[0])
    pool = _pool()
    for _ in range(3):
        await _get(pool, "/browse/tiles/0_90_90", {"tenant": SLUG})
    assert sum(tenant_tours.SOLD_COUNTRIES_SQL == s for s in pool.sqls()) == 1
    now[0] += tenant_tours.SOLD_TTL_S
    gone = Pool(site=None)
    assert (await _get(gone, "/browse/tiles/0_90_90", {"tenant": SLUG}))[0] == 404
    assert (await _get(pool, "/browse/tiles/0_90_90", {"tenant": SLUG}))[0] == 200
    assert sum(tenant_tours.SOLD_COUNTRIES_SQL == s for s in pool.sqls()) == 2


def test_the_scope_never_comes_from_the_query_and_search_keeps_it_in_the_scan():
    assert BrowseFilters.from_query({"scope": "laos"}).scope is None
    where, _, params = search_mod.search_where(BrowseFilters(country="Laos").scoped(("laos",)))
    assert "dc.country = $2" in where and "lower(dc.country) = ANY($3::text[])" in where and "d.country" not in \
        where.replace("dc.country", "")
    assert params == ["Laos", ["laos"]]


async def test_by_country_matches_the_name_whatever_its_case():
    pool = _pool()
    await countries_mod.destinations_in_country("LAOS", pool=pool, scope=("laos",))
    assert len(_catalogue(pool)) == 1


async def test_the_agency_tour_list_names_its_countries():
    from backend.tests.test_aa1094_tenant_tours import _tour_row
    row = _tour_row(country="Laos")
    pool = Pool(rules=[("FROM catalog.v_tenant_tour_v1", [row, {**row, "source_id": "x2", "country": "Norland"}])])
    q = h.catalog_mod.parse_list_query({"limit": "1"})
    out = await tenant_tours.list_tours(tenant_site.shape(_site_row()), q, pool=pool)
    assert out["total"] == 2 and len(out["tours"]) == 1 and out["countries"] == ["Laos", "Norland"]


# --- the trip's suggestions ------------------------------------------------------------------------------------------


class SuggestConn:
    def __init__(self, country="Laos"):
        self.country, self.calls = country, []

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        if sql == sg.TASTE_SQL:
            return [{"embedding": "[0.1,0.2]", "country": self.country}]
        return []

    async def execute(self, sql, *args):
        pass

    async def fetchval(self, sql, *args):
        return "0.7.4"

    def transaction(self):
        return Pool().transaction()


async def _suggest(monkeypatch, conn, sold):
    async def comps(_conn, _trip):
        return [{"id": "c1", "destination_id": str(uuid.UUID(int=1)), "lat": 1.0, "lng": 2.0}]
    monkeypatch.setattr(sg.events_mod, "_current_components", comps)
    return await sg.suggest(conn, "trip", sold=sold)


async def test_suggestions_stay_in_the_agency_countries(monkeypatch):
    conn = SuggestConn()
    await _suggest(monkeypatch, conn, ("laos",))
    route = next(a for s, a in conn.calls if s == sg.ROUTE_CANDIDATES_SQL)
    assert route[8] == ["laos"]
    assert ["Laos"] in conn.calls[-1][1]                       # the trip's own country, sold
    abroad = SuggestConn("Norland")
    await _suggest(monkeypatch, abroad, ("laos",))
    sql, args = abroad.calls[-1]
    assert "lower(dc.country) = ANY(" in sql and ["laos"] in args and ["Norland"] not in args


async def test_suggestions_of_aa_are_not_narrowed_and_of_an_agency_without_tours_are_none(monkeypatch):
    conn = SuggestConn("Norland")
    await _suggest(monkeypatch, conn, None)
    assert next(a for s, a in conn.calls if s == sg.ROUTE_CANDIDATES_SQL)[8] is None
    assert ["Norland"] in conn.calls[-1][1]
    none = SuggestConn()
    assert await _suggest(monkeypatch, none, ()) == {"suggestions": []} and none.calls == []


async def test_the_sold_countries_of_a_trip_request_come_from_its_signed_tenant():
    pool = _pool()
    with tenant.using(AGENCY, source=tenant.SOURCE_ASSERTION):
        assert await sg.sold_countries(pool) == ("laos",)
        assert pool.calls[0][1] == (AGENCY,)
        broken = Pool()
        broken.fetch = _raise
        assert await sg.sold_countries(broken) == ()     # never AA's whole catalogue
    with tenant.using(DEMO, source=tenant.SOURCE_DEFAULT):
        assert await sg.sold_countries(_pool()) is None


async def _raise(*a):
    raise _PgError("57014")


# --- the prices of a page of tour cards ------------------------------------------------------------------------------


async def test_a_page_of_cards_reads_its_agency_prices_in_one_call(monkeypatch):
    reads = []

    class Prices:
        def tour(self, sid):
            return {"from_per_person": "120", "currency": "USD"} if sid == "syn-1" else None

    async def read(conn, tid):
        reads.append(tid)
        return Prices()
    monkeypatch.setattr(agency_prices, "read", read)
    out = await day_addons.tour_prices(None, "syn-1,syn-2,syn-1")
    assert out == {"prices": {"syn-1": {"from_per_person": "120", "currency": "USD"}}} and len(reads) == 1
    too_many = ",".join(f"s{i}" for i in range(day_addons.MAX_PRICE_IDS + 1))
    for bad in ("", None, "a,,b", "a\nb", too_many):
        assert await day_addons.tour_prices(None, bad) is None
    assert len(reads) == 1


async def test_no_price_list_is_no_price(monkeypatch):
    async def read(conn, tid):
        return None
    monkeypatch.setattr(agency_prices, "read", read)
    assert await day_addons.tour_prices(None, "syn-1") == {"prices": {}}
