"""AA-1461 — the country page reads its places from CIS's stored read model when CIS serves it. Offline: no DB.

catalog.v_tour_place_browse_v1 (contract catalog.tour_place_browse.v1) answers the rows COUNTRY_PLACES_SQL answers
(the fake pool gives both the same rows). Checks: with the view the page runs the stored read once (a plain read,
without the S257 custom-plan / no-JIT transaction) and never the view read; the page is the same either way; without
the view the S257 read stays; the probe runs once per Lambda after a true answer and only on a place-cache miss.
"""
from __future__ import annotations

import json

from backend.browse import catalog as cat
from backend.browse import handler as h
from backend.browse import place_cache
from backend.tests import catalog_fixture as fx

PAGE = "/browse/catalog/destinations/vietnam"


async def _page(pool):
    resp = await h.route("GET", PAGE, {}, pool=pool)
    return resp["statusCode"], json.loads(resp["body"])


def _reads(pool, sql):
    return sum(1 for q, _ in pool.calls if q == sql)


async def test_with_the_view_the_page_reads_the_stored_places_once():
    pool = fx.FakeCatalogPool()
    pool.has_place_browse = True
    status, page = await _page(pool)
    assert status == 200 and page["places"]
    assert _reads(pool, cat.PLACE_BROWSE_SQL) == 1 and _reads(pool, cat.COUNTRY_PLACES_SQL) == 0
    args = next(a for q, a in pool.calls if q == cat.PLACE_BROWSE_SQL)
    assert set(args[0]) == {fx.TOURS[0]["tour_id"], fx.TOURS[1]["tour_id"]}     # the listed tours only
    assert cat.NO_JIT_SQL not in [q for q, _ in pool.calls]                      # a plain read of a keyed table


async def test_the_page_is_the_same_from_either_read():
    old_pool = fx.FakeCatalogPool()
    _, old = await _page(old_pool)
    assert _reads(old_pool, cat.COUNTRY_PLACES_SQL) == 1 and _reads(old_pool, cat.PLACE_BROWSE_SQL) == 0
    place_cache.reset()
    cat.reset_place_browse_probe()
    new_pool = fx.FakeCatalogPool()
    new_pool.has_place_browse = True
    _, new = await _page(new_pool)
    assert new == old


async def test_the_probe_runs_once_and_only_on_a_cache_miss():
    pool = fx.FakeCatalogPool()
    pool.has_place_browse = True
    await _page(pool)
    await _page(pool)                       # the place cache answers: no place read, no probe
    place_cache.reset()
    await _page(pool)                       # a miss: the kept probe answer, one more stored read
    assert _reads(pool, cat.PLACE_BROWSE_PROBE_SQL) == 1 and _reads(pool, cat.PLACE_BROWSE_SQL) == 2


async def test_a_false_probe_is_asked_again_and_the_view_read_stays():
    pool = fx.FakeCatalogPool()
    await _page(pool)
    place_cache.reset()
    await _page(pool)
    assert _reads(pool, cat.PLACE_BROWSE_PROBE_SQL) == 2 and _reads(pool, cat.COUNTRY_PLACES_SQL) == 2


def test_the_stored_read_selects_exactly_the_view_reads_columns():
    def cols(sql):
        return sql.split("FROM")[0].split()
    assert cols(cat.PLACE_BROWSE_SQL) == cols(cat.COUNTRY_PLACES_SQL)
    assert "catalog.v_tour_place_browse_v1" in cat.PLACE_BROWSE_SQL and "= ANY($1::uuid[])" in cat.PLACE_BROWSE_SQL
