"""AA-1343 integration: the map, search and suggestions of an agency's planner on a real Postgres.

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`` against a throwaway LOCAL Postgres.
Reuses the catalog stand-in and its invented tours of test_places_source_pg.py (fixtures ``pg_dsn`` and ``pool``).
"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("asyncpg")

from backend.assembly import chat_tools  # noqa: E402
from backend.assembly import suggestions as suggest_mod  # noqa: E402
from backend.browse import search as search_mod  # noqa: E402
from backend.browse import tiles as tiles_mod  # noqa: E402
from backend.browse.filters import BrowseFilters  # noqa: E402
from backend.tests.test_places_source_pg import D, pg_dsn, pool  # noqa: E402,F401 (fixtures)


async def test_the_map_reads_and_suggestions_of_an_agency_stay_in_its_countries(pool):
    """AA-1343: with an agency's countries, a tile and the keyword search return its places only and the suggestions'
    route read keeps to them (the taste fallback too)."""
    everything = await tiles_mod.query_tile("0_90_90", BrowseFilters(), pool=pool)
    per_country = {c: {d["id"] for d in (await tiles_mod.query_tile(
        "0_90_90", BrowseFilters().scoped((c,)), pool=pool))["destinations"]} for c in ("laos", "vietnam")}
    assert per_country["laos"] and per_country["vietnam"] and not per_country["laos"] & per_country["vietnam"]
    assert per_country["laos"] | per_country["vietnam"] == {d["id"] for d in everything["destinations"]}
    both = BrowseFilters(country="Vietnam").scoped(("laos",))
    assert (await tiles_mod.query_tile("0_90_90", both, pool=pool))["destinations"] == []

    sql, params = search_mod.keyword_sql(BrowseFilters().scoped(("vietnam",)), 60)
    assert {str(r["id"]) for r in await pool.fetch(sql, ["%a%"], *params)} <= per_country["vietnam"]

    first = await pool.fetchval("SELECT component_id::text FROM catalog.v_tour_component WHERE destination_id = $1 "
                                "ORDER BY name LIMIT 1", D["VTE"])
    await pool.execute("INSERT INTO tripplanner.trip_events (trip_id, event_type, payload) VALUES ('t-sold', "
                       "'add_component', $1::jsonb)", json.dumps({"component_id": first}))
    free = await suggest_mod.suggest(pool, "t-sold")
    laos = await suggest_mod.suggest(pool, "t-sold", sold=("laos",))
    viet = await suggest_mod.suggest(pool, "t-sold", sold=("vietnam",))
    assert free["suggestions"] and laos["suggestions"]
    assert {s["id"] for s in laos["suggestions"]} <= per_country["laos"]
    assert {s["id"] for s in viet["suggestions"]} <= per_country["vietnam"]


async def test_the_chats_experience_search_of_an_agency_stays_in_its_countries(pool):
    """AA-1485: the planning chat's scoped experience SQL returns the experiences of the sold countries only; with every
    country sold it equals the unscoped read."""
    async def found(sold, country=None):
        return [dict(r) for r in await pool.fetch(chat_tools.FIND_EXPERIENCES_SCOPED_SQL, country, ["culinary"], 50,
                                                  sold)]

    everything = [dict(r) for r in await pool.fetch(chat_tools.FIND_EXPERIENCES_SQL, None, ["culinary"], 50)]
    assert {r["country"] for r in everything} == {"Laos", "Vietnam"}
    assert await found(["laos", "vietnam"]) == everything
    assert await found(["laos"]) == [r for r in everything if r["country"] == "Laos"]
    assert await found(["laos"], "Vietnam") == [] and await found([]) == []
