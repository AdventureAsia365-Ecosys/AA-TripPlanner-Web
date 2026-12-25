"""S307 (C4.3 W50 finding 1, AA-1209) — the planner stops read (STOPS_SQL) reads only its destinations, on a real
Postgres.

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`` against a throwaway LOCAL Postgres
(non-local hosts are refused). Reuses the security_barrier stand-in of test_places_source_pg.py (CATALOG_VIEWS_SCHEMA:
CIS's v_tour_component (258), v_destination (256 / 279 body) and _live_tour over base tables with FORCE RLS, owned by
a non-superuser role and read as a second one), with Dev-like destination volume: most destinations have photos and
``shared.place_photo`` has its Dev index on destination_id.

What is checked:
  * parity: the AA-1041 statement (kept verbatim below) and the S307 statement return the same rows (every column)
    for many id sets: live components, stale ones (built from an older tour_id), components of tours that are not
    live, of suspect / merged destinations, unknown ids, duplicates, the empty list;
  * plan: the S307 statement builds the photo summary of the found destinations only (``place_photo`` visited at most
    once per destination, ``shared.destinations`` read by ``id = ANY``), while the AA-1041 statement builds it for
    every destination;
  * the endpoint: ``stops()`` (through fetch_place_read) answers the same JSON as the old statement's rows.
"""
from __future__ import annotations

import json
import random
import uuid

import pytest

asyncpg = pytest.importorskip("asyncpg")

from backend.browse import stops as stops_mod  # noqa: E402
from backend.shared import tour_days  # noqa: E402
from backend.tests.test_places_source_pg import (  # noqa: E402,F401  (pytest fixtures used by name)
    D,
    _get,
    catalog_rows,
    load_catalog_views,
    pg_dsn,
    pool,
    suggest_graph,
    views_pool,
)

# The AA-1041 statement (before S307), the parity reference (AA-1347 added the point columns to both, AA-1480 put the cover URLs
# in the place of the cover path).
STOPS_SQL_AA1041 = """
    SELECT c.component_id::text AS id, c.name, c.activity, c.duration_hint,
           c.source_id AS source_tour_id, c.day_index AS source_day_index,
           c.destination_id::text AS destination_id, d.name AS destination_name, d.country,
           d.precision, d.cover_url_large, d.cover_url_small, d.lat, d.lng, d.located_by, d.geo_status
    FROM catalog.v_tour_component c
    JOIN catalog.v_destination d ON d.destination_id = c.destination_id
    WHERE c.component_id = ANY($1::uuid[])
"""

FILLER_PLACES = 2500


async def _load(conn, seed: int) -> dict:
    """The stand-in catalog with FILLER_PLACES extra destinations, two photos on most of them (Dev: ~8,200
    destinations, ~3,200 photos; what matters is that the old read visits every destination's photos)."""
    g = suggest_graph(seed, {"Laos": 30}, places_per_country=60)
    rows = catalog_rows(g, seed, filler_tours=300, filler_places=FILLER_PLACES)
    for j in range(FILLER_PLACES):
        if j % 5:
            for n in range(2):
                rows["photos"].append((uuid.UUID(int=95_000_000 + 10 * j + n), uuid.UUID(int=85_000_000 + j),
                                       "matched", f"f{j}{n}", f"g{n}.jpg"))
    await conn.execute("CREATE INDEX place_photo_destination_idx ON shared.place_photo (destination_id) "
                       "WHERE destination_id IS NOT NULL")
    await load_catalog_views(conn, rows)
    # AA-1428: the endpoint resolves its ids first (empty here: no id moved)
    await conn.execute(
        "CREATE TABLE catalog.v_component_redirect (component_id uuid, new_component_id uuid); "
        "CREATE SCHEMA tripplanner; "
        "CREATE TABLE tripplanner.component_id_map (old_id uuid PRIMARY KEY, new_id uuid NOT NULL); "
        f"GRANT USAGE ON SCHEMA tripplanner TO {conn.reader}; "
        f"GRANT SELECT ON tripplanner.component_id_map, catalog.v_component_redirect TO {conn.reader}")
    # AA-1439: the endpoint adds each stop's tour day facts (shared/tour_days.py); stand-in v_tour / v_tour_day, every
    # tour published as long as its last component day
    await conn.execute(
        "CREATE TABLE catalog.v_tour (source_id text, tour_id uuid, duration_days int); "
        "CREATE TABLE catalog.v_tour_day (tour_id uuid, day_number int); "
        "INSERT INTO catalog.v_tour SELECT source_id, NULL, max(day_index) FROM catalog.v_tour_component "
        "GROUP BY source_id; "
        f"GRANT SELECT ON catalog.v_tour, catalog.v_tour_day TO {conn.reader}")
    await conn.execute(f"SET ROLE {conn.reader}")
    return g


def _key(rows) -> list:
    return sorted(tuple(r.values()) for r in rows)


async def _id_sets(conn, g: dict, seed: int) -> list[list]:
    rng = random.Random(seed)
    served = [r["component_id"] for r in await conn.fetch(
        "SELECT component_id FROM catalog.v_tour_component ORDER BY component_id")]
    every = [c[1] for c in g["components"]]                     # incl. hidden ones (not live, suspect, merged)
    hidden = sorted(set(every) - set(served))
    assert served and hidden                                     # the stand-in does hide components
    sets = [[], served[:1], served[:50], hidden[:20], [uuid.UUID(int=12345)], served[:3] + served[:3]]
    for _ in range(12):
        sets.append(rng.sample(every, k=min(len(every), rng.randint(1, 50))) + [uuid.UUID(int=rng.randint(1, 99))])
    return sets


async def _custom_plan(conn, sql: str, ids: list) -> dict:
    async with conn.transaction():
        await conn.execute("SET LOCAL plan_cache_mode = force_custom_plan")
        await conn.execute("SET LOCAL jit = off")
        return json.loads(await conn.fetchval("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, ids))[0]["Plan"]


def _nodes(plan: dict):
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


def _photo_visits(plan: dict) -> int:
    return sum(n["Actual Loops"] for n in _nodes(plan) if n.get("Relation Name") == "place_photo")


async def test_s307_stops_same_rows_as_the_aa1041_statement(views_pool):
    g = await _load(views_pool, 307)
    checked = 0
    for ids in await _id_sets(views_pool, g, 307):
        old = await views_pool.fetch(STOPS_SQL_AA1041, ids)
        new = await views_pool.fetch(stops_mod.STOPS_SQL, ids)
        if old:
            assert list(new[0].keys()) == list(old[0].keys())   # same columns, same order
        assert _key(new) == _key(old), ids
        checked += len(new)
    assert checked > 100


async def test_s307_stops_build_only_the_found_destinations(views_pool):
    g = await _load(views_pool, 308)
    ids = [r["component_id"] for r in await views_pool.fetch(
        "SELECT component_id FROM catalog.v_tour_component ORDER BY component_id LIMIT 12")]
    dests = {r["destination_id"] for r in await views_pool.fetch(stops_mod.STOPS_SQL, ids)}
    assert dests
    old = await _custom_plan(views_pool, STOPS_SQL_AA1041, ids)
    new = await _custom_plan(views_pool, stops_mod.STOPS_SQL, ids)
    assert _photo_visits(old) > FILLER_PLACES                   # every destination's photo summary
    assert 0 < _photo_visits(new) <= len(dests)                 # only the found ones
    assert any(n.get("Relation Name") == "destinations" and "id = ANY" in n.get("Index Cond", "")
               for n in _nodes(new))
    assert new["Shared Hit Blocks"] * 20 < old["Shared Hit Blocks"]
    assert len(g["components"]) > len(ids)


async def test_s307_stops_endpoint_answers_as_before(views_pool):
    await _load(views_pool, 309)
    ids = [str(r["component_id"]) for r in await views_pool.fetch(
        "SELECT component_id FROM catalog.v_tour_component ORDER BY component_id LIMIT 20")]
    got = await stops_mod.stops(",".join(ids + [str(uuid.UUID(int=7))]), pool=views_pool)
    old = await views_pool.fetch(STOPS_SQL_AA1041, [uuid.UUID(i) for i in ids])
    expected = {"stops": [stops_mod._stop(r) for r in sorted(old, key=lambda r: r["id"])]}
    # AA-1439: the same stops plus their tour day facts (a published length and a first / last stop day each)
    facts = {s["id"]: {k: s.pop(k) for k in tour_days.FACT_KEYS} for s in got["stops"]}
    assert got == expected and len(got["stops"]) == 20
    assert all(all(f.values()) for f in facts.values())
    # the read left the session settings as they were (SET LOCAL ended with its transaction)
    assert await views_pool.fetchval("SHOW plan_cache_mode") == "auto"


async def test_aa1428_stops_follow_the_id_map_and_the_cis_redirects(views_pool):
    """AA-1428: a shared link's old ids (a pre-flip id, then two CIS rebuilds; a second old id of the same stop; a loop;
    an unknown id) over the real SQL: each served stop comes back under the id asked for."""
    await _load(views_pool, 310)
    served = str(await views_pool.fetchval(
        "SELECT component_id FROM catalog.v_tour_component ORDER BY component_id LIMIT 1"))
    old, x, y, twin, loop_a, loop_b, gone = (str(uuid.UUID(int=900 + i)) for i in range(7))
    await views_pool.execute("RESET ROLE")
    await views_pool.execute("INSERT INTO tripplanner.component_id_map VALUES ($1::uuid, $2::uuid)", old, x)
    await views_pool.executemany("INSERT INTO catalog.v_component_redirect VALUES ($1::uuid, $2::uuid)",
                                 [(x, y), (y, served), (twin, served), (loop_a, loop_b), (loop_b, loop_a)])
    await views_pool.execute(f"SET ROLE {views_pool.reader}")
    got = (await stops_mod.stops(",".join([old, twin, loop_a, gone, served]), pool=views_pool))["stops"]
    assert [s["id"] for s in got] == sorted([old, twin, served])
    assert all({**s, "id": served} == {**got[0], "id": served} for s in got)      # one stop, under three ids


# AA-1439 (step 12): the tour day facts read (backend/shared/tour_days.py) over the stand-in catalog tables of
# test_places_source_pg.py (its `pool` fixture); kept here because this module already runs in the CI PostgreSQL job.
async def test_aa1439_tour_days_read_over_the_views(pool):
    """AA-1439: the tour day facts read runs over the catalog views. src-a is published as 4 days with stops on days
    1-4; a length the catalog does not know falls back to the published days (v_tour_day); a component without an
    embedding (the routes never pin it) does not move the last stop day; /browse/stops carries the facts."""
    got = await tour_days.facts(pool, ["src-a", "src-b", "src-unknown"])
    assert got["src-a"] == {"tour_days": 4, "tour_first_stop_day": 1, "tour_last_stop_day": 4, "tour_stop_days": 4}
    assert got["src-b"]["tour_days"] == 3 and "src-unknown" not in got
    await pool.execute("UPDATE catalog.v_tour SET duration_days = NULL WHERE source_id = 'src-b'")
    await pool.execute("UPDATE catalog.v_tour_component SET embedding = NULL "
                       "WHERE source_id = 'src-b' AND day_index = 3")
    got = await tour_days.facts(pool, ["src-b"])
    assert got["src-b"] == {"tour_days": 3, "tour_first_stop_day": 1, "tour_last_stop_day": 2, "tour_stop_days": 2}
    (cid,) = [str(r["component_id"]) for r in await pool.fetch(
        "SELECT component_id FROM catalog.v_tour_component WHERE source_id = 'src-a' AND day_index = 2")]
    status, body = await _get(pool, "/browse/stops", {"ids": cid})
    assert status == 200
    (stop,) = body["stops"]
    assert (stop["tour_days"], stop["tour_first_stop_day"], stop["tour_last_stop_day"], stop["tour_stop_days"]) == (
        4, 1, 4, 4)


async def test_aa1041_stops_read_over_the_views(pool):
    """AA-1041: /browse/stops runs its join over the catalog views; a place photo comes with the URL CIS publishes, a place
    without one gives None (the planner shows the activity icon), an unknown id is simply absent."""
    await pool.execute("UPDATE catalog.v_destination SET cover_url_large = 'https://img.example/abc-1600.webp', "
                       "cover_url_small = 'https://img.example/abc-600.webp' WHERE destination_id = $1", D["LPB"])
    rows = await pool.fetch("SELECT component_id, destination_id FROM catalog.v_tour_component "
                            "WHERE destination_id = ANY($1::uuid[]) ORDER BY component_id", [D["LPB"], D["VTE"]])
    ids = [str(r["component_id"]) for r in rows][:3] + [str(uuid.UUID(int=999))]
    status, body = await _get(pool, "/browse/stops", {"ids": ",".join(ids)})
    assert status == 200 and len(body["stops"]) == 3
    for s in body["stops"]:
        if s["destination_id"] == str(D["LPB"]):
            assert s["photo_url"] == "https://img.example/abc-1600.webp"
            assert s["photo_url_small"] == "https://img.example/abc-600.webp" and s["destination_name"] == "Luang Prabang"
        else:
            assert s["photo_url"] is None and s["destination_name"] == "Vientiane"
        assert s["source_tour_id"] in ("src-a", "src-b") and isinstance(s["source_day_index"], int)
