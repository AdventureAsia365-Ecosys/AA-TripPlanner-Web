"""AA-712 integration — the top-k search returns what the full-scan aggregate returns.

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:55432/postgres`` against a
throwaway LOCAL Postgres that has the pgvector extension available. It builds a template database
(``tp_aa712_tpl_<random>``, once per module) with stand-in tables with the real index (HNSW cosine), the catalog
views the readers query (``catalog.v_component_embedding`` / ``v_tour_component`` / ``v_destination``: plain views
over the stand-in, live components only, like CIS 253) and clustered fixture vectors; each test gets its own copy
(``tp_aa712_<random>``, CREATE DATABASE ... TEMPLATE). Every database is dropped at the end.
Non-local hosts are refused so it can never touch RDS. (Until AA-712 X4 the stand-in was the frozen
tripplanner.itinerary_components with a published_tours liveness join.)
"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone
import uuid
from urllib.parse import urlparse, urlunparse

import pytest

asyncpg = pytest.importorskip("asyncpg")

from backend.assembly import suggestions as sg  # noqa: E402
from backend.browse import search as search_mod  # noqa: E402
from backend.browse.filters import BrowseFilters  # noqa: E402
from backend.shared import vector_topk as vt  # noqa: E402

DIM = 256
N_DEST = 240
COUNTRIES = ("Vietnam", "Laos", "Cambodia", "Thailand")
ACTIVITIES = ("trekking", "culinary", "cultural_heritage", "nature_wildlife")

# The full-scan aggregate (the pre-AA-712 search SQL over the live components), the equivalence baseline.
FULL_SCAN_SEARCH_SQL = """
    SELECT d.id, d.name, d.lat, d.lng,
           COUNT(c.id) AS component_count,
           MIN(c.embedding <=> $1::vector) AS best_distance
    FROM standin.places d
    JOIN standin.components c ON c.destination_id = d.id
    WHERE c.embedding IS NOT NULL AND c.live
      {where_frag}
    GROUP BY d.id, d.name, d.lat, d.lng
    ORDER BY best_distance ASC
    LIMIT {limit}
"""

# The full-scan suggestion fallback (pre-AA-712 assembly/suggestions.py), with the trip countries.
FULL_SCAN_SUGGEST_SQL = """
    SELECT d.id, d.name, d.lat, d.lng, d.country,
           COUNT(c.id) AS component_count,
           MIN(c.embedding <=> $1::vector) AS best_distance
    FROM standin.places d
    JOIN standin.components c ON c.destination_id = d.id
    WHERE c.embedding IS NOT NULL AND c.live
      AND d.id <> ALL($2::uuid[])
      AND d.country = ANY($3::text[])
    GROUP BY d.id, d.name, d.lat, d.lng, d.country
    ORDER BY best_distance ASC
    LIMIT {limit}
"""

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA standin; CREATE SCHEMA catalog;
CREATE TABLE standin.places (
    id uuid PRIMARY KEY, name text NOT NULL, country text NOT NULL,
    lat double precision, lng double precision);
-- live = the component's tour is active and not deleted (CIS keeps the others out of the catalog views)
CREATE TABLE standin.components (
    id uuid PRIMARY KEY, source_tour_id text NOT NULL, source_day_index int NOT NULL,
    destination_id uuid NOT NULL REFERENCES standin.places(id),
    activity text NOT NULL, intensity_level text NOT NULL, season_months int[] NOT NULL,
    live boolean NOT NULL, embedding vector({DIM}));
CREATE INDEX components_embedding_idx ON standin.components USING hnsw (embedding vector_cosine_ops);
CREATE INDEX components_destination_idx ON standin.components (destination_id);
CREATE INDEX components_activity_idx ON standin.components (activity);
CREATE INDEX components_season_idx ON standin.components USING GIN (season_months);
CREATE VIEW catalog.v_destination AS
    SELECT id AS destination_id, name, country, lat, lng, NULL::text AS located_by, NULL::text AS precision,
           NULL::text AS shape_kind, NULL::text AS shape_status, NULL::double precision AS length_km,
           lat AS min_lat, lng AS min_lng, lat AS max_lat, lng AS max_lng
    FROM standin.places;
CREATE VIEW catalog.v_component_embedding AS
    SELECT id AS component_id, source_tour_id AS source_id, destination_id, activity, intensity_level,
           season_months, embedding
    FROM standin.components WHERE live;
CREATE VIEW catalog.v_tour_component AS
    SELECT id AS component_id, source_tour_id AS source_id, source_day_index AS day_index, destination_id,
           activity, intensity_level, season_months, embedding
    FROM standin.components WHERE live;
"""


def _vec(rng: random.Random, center: list[float], noise: float) -> list[float]:
    return [x + rng.gauss(0, noise) for x in center]


def _lit(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.5f}" for x in v) + "]"


@pytest.fixture(autouse=True)
def _fresh_version_cache(monkeypatch):
    monkeypatch.setattr(vt, "_iterative", None)  # unit-test fakes may have cached a version


@pytest.fixture(scope="module")
def pg_dsn(request):
    dsn = request.config.getoption("--pg-dsn")
    if not dsn:
        pytest.skip("integration: pass --pg-dsn for a throwaway local Postgres with pgvector")
    host = urlparse(dsn).hostname or "localhost"
    if host not in ("localhost", "127.0.0.1", "::1"):
        pytest.skip(f"integration tests only run against a local Postgres, not {host}")
    return dsn


def _db_dsn(pg_dsn: str, name: str) -> str:
    return urlunparse(urlparse(pg_dsn)._replace(path=f"/{name}"))


@pytest.fixture(scope="module")
def template_db(pg_dsn):
    """AA-993 (TP-1): the schema and fixtures are built once per module in a template database
    (``tp_aa712_tpl_<random>``); each test copies it with CREATE DATABASE ... TEMPLATE. Every connection to the
    template is closed before the first copy (Postgres refuses to copy a database with open sessions). Sync, with
    asyncio.run, so it does not depend on a module-scoped event loop."""
    name = f"tp_aa712_tpl_{uuid.uuid4().hex[:8]}"

    async def build() -> dict:
        admin = await asyncpg.connect(pg_dsn)
        try:
            await admin.execute(f'CREATE DATABASE "{name}"')
        finally:
            await admin.close()
        conn = await asyncpg.connect(_db_dsn(pg_dsn, name))
        try:
            await conn.execute(SCHEMA)
            return await _load(conn)  # ends with ANALYZE; the copies inherit the statistics
        finally:
            await conn.close()

    async def drop() -> None:
        admin = await asyncpg.connect(pg_dsn)
        try:
            await admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        finally:
            await admin.close()

    try:
        ctx = asyncio.run(build())
        yield name, ctx
    finally:
        asyncio.run(drop())


@pytest.fixture
async def db(pg_dsn, template_db):
    """A fresh copy of the module's template database; dropped afterwards."""
    template, ctx = template_db
    name = f"tp_aa712_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(pg_dsn)
    await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    conn = None
    try:
        conn = await asyncpg.connect(_db_dsn(pg_dsn, name))
        yield conn, ctx
    finally:
        if conn is not None:
            await conn.close()
        await admin.execute(f'DROP DATABASE "{name}"')
        await admin.close()


async def _load(conn) -> dict:
    """240 destinations, each a cluster of components around its own centre; 8 topic directions
    shared across destinations so a query matches several places. 3 components of every 40th
    destination belong to an inactive or deleted tour. One 'hub' destination holds 600 components
    so a 200-row top-k is dominated by it (forces the widening path)."""
    rng = random.Random(712)
    topics = [[rng.gauss(0, 1) for _ in range(DIM)] for _ in range(8)]
    dests, comps, tours, centres = [], [], {}, []
    for i in range(N_DEST):
        did = uuid.UUID(int=i + 1)
        country = COUNTRIES[i % len(COUNTRIES)]
        dests.append((did, f"Place {i}", country, 10 + i * 0.05, 100 + i * 0.05))
        topic = topics[i % len(topics)]
        centre = _vec(rng, topic, 0.6)
        centres.append(centre)
        n = 600 if i == 7 else rng.randint(4, 30)
        for j in range(n):
            status, deleted = "active", None
            tour = uuid.UUID(int=10_000 + i * 4 + (j % 4))
            if i % 40 == 3 and j < 3:
                tour = uuid.UUID(int=900_000 + i * 10 + j)
                status = "draft" if j < 2 else "active"
                deleted = None if j < 2 else datetime(2026, 1, 1, tzinfo=timezone.utc)
            tours[tour] = (status, deleted)
            comps.append((uuid.uuid4(), str(tour), j % 10, did, ACTIVITIES[j % len(ACTIVITIES)],
                          "moderate", [1 + (j % 12), 1 + ((j + 5) % 12)], _lit(_vec(rng, centre, 0.35))))
    await conn.executemany("INSERT INTO standin.places VALUES ($1,$2,$3,$4,$5)", dests)
    live = {str(t): s == "active" and d is None for t, (s, d) in tours.items()}
    await conn.executemany(
        "INSERT INTO standin.components VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::vector)",
        [(*c[:7], live[c[1]], c[7]) for c in comps])
    await conn.execute("ANALYZE")
    # a query lands near one place of a topic, like a real search phrase near its best match
    queries = [_lit(_vec(rng, centres[i], 0.35)) for i in (0, 9, 18, 27)]
    return {"topics": topics, "queries": queries, "rng": rng}


async def _full_scan_search(conn, q: str, filters: BrowseFilters, limit: int) -> list:
    where_frag, fp = filters.where_sql(start_index=2)
    return await conn.fetch(FULL_SCAN_SEARCH_SQL.format(where_frag=where_frag, limit=limit), q, *fp)


FILTER_CASES = [
    BrowseFilters(),
    BrowseFilters(activity="trekking"),
    BrowseFilters(country="Laos"),
    BrowseFilters(season=4),
    BrowseFilters(activity="culinary", country="Vietnam", season=7),
]


async def _new_search(conn, q: str, f: BrowseFilters, limit: int, floor: float = 0.0) -> list:
    # AA-1200: floor 0 = the ranking alone (the similarity floor of the settings is tested on its own below).
    vec = [float(x) for x in q.strip("[]").split(",")]
    return (await search_mod.search("x", f, pool=conn, embedder=lambda _q: vec,
                                    limit=limit, floor=floor))["destinations"]


async def _exact_plans(conn) -> None:
    """No plain index scans: the top-k is an exact seq scan + sort (HNSW has no bitmap scan)."""
    await conn.execute("SET enable_indexscan = off")


async def test_search_matches_the_full_scan_aggregate(db):
    """Exact scan: identical destinations, order and counts for every filter set and limit."""
    conn, ctx = db
    await _exact_plans(conn)
    for q in ctx["queries"]:
        for f in FILTER_CASES:
            for limit in (5, 20, 60):
                old = await _full_scan_search(conn, q, f, limit)
                new = await _new_search(conn, q, f, limit)
                assert [str(r["id"]) for r in old] == [d["id"] for d in new], (f, limit)
                assert [r["component_count"] for r in old] == [d["component_count"] for d in new]


async def test_the_similarity_floor_drops_the_low_similarity_destinations(db):
    """AA-1200: with a floor, the answer is the full-scan ranking minus the destinations whose best similarity
    (1 - distance) is under it; a floor above every similarity answers match none."""
    conn, ctx = db
    await _exact_plans(conn)
    q = ctx["queries"][0]
    old = await _full_scan_search(conn, q, BrowseFilters(), 60)
    sims = [1.0 - float(r["best_distance"]) for r in old]
    floor = sorted(sims)[len(sims) // 2]                   # the median: about half of the destinations stay
    kept = [str(r["id"]) for r, s in zip(old, sims) if s >= floor]
    assert 0 < len(kept) < len(old)
    new = await _new_search(conn, q, BrowseFilters(), 60, floor=floor)
    assert [d["id"] for d in new] == kept
    vec = [float(x) for x in q.strip("[]").split(",")]
    none = await search_mod.search("x", BrowseFilters(), pool=conn, embedder=lambda _q: vec, limit=60,
                                   floor=max(sims) + 0.01)
    assert none["destinations"] == [] and none["match"] == "none"


# AA-995 / AA-1209: what "the index keeps the top destinations" means, as bounds that hold on every index build.
# HNSW is approximate and pgvector draws node levels at random, so every build of the template database is a different
# graph. The usual miss: a destination's best component is not among the k rows of a pass, so the destination is ranked
# by its second-best component. It stays in the top 10 but moves down by the gap between those two distances, which
# nothing bounds (fixture: up to ~0.02 of cosine distance). The rank-by-rank distance bound of AA-995 (0.01) measured
# exactly that gap and failed main CI on 07/12/2026 (season=4: 0.0184, every true top-10 destination still present).
# Measured on the CI pair (PostgreSQL 15.20 + pgvector 0.8.7, local; 150 fresh incremental index builds x the 12 cases
# the index serves = 1,800 cases; implementation note AA-1209-hnsw-topk-test.md): the old bound failed 3 times; the
# bounds below never: top-10 hits never below 9, no top-10 destination beyond the exact 11th, never fewer than 56 of
# the 60 shared. A broken index (arbitrary rows) fails them by far.
HNSW_TOP = 10
HNSW_MIN_TOP_HITS = 8       # of the exact top 10 (ties with the 10th count); measured: never below 9
HNSW_TOP_POOL = 20          # every destination of the index's top 10 is in the exact top 20; measured: 11
HNSW_MIN_OVERLAP = 0.9      # of the 60 destinations (54); measured: never below 56


async def test_search_through_the_hnsw_index_keeps_the_top_destinations(db, caplog):
    """Through the HNSW index the answer is the exact answer up to the index's recall, on every index build:
      * the same number of destinations, each one the filter allows, each with its exact component count (the count
        never goes through the index);
      * at least HNSW_MIN_TOP_HITS of the top 10 are true top-10 destinations (a destination tied with the exact 10th
        counts), and none of the top 10 is outside the exact top HNSW_TOP_POOL;
      * HNSW_MIN_OVERLAP of the 60 destinations are shared.
    No bound on the order inside the top 10 (see the constants). The unfiltered search must be served by the index
    (log "via topk:"), otherwise this would compare exact with exact. hnsw.ef_search cannot be raised from the test:
    ranked_destinations sets it transaction-locally per pass (400 for k=200, the pgvector maximum 1000 for k=1000),
    which overrides a session or SET LOCAL value."""
    conn, ctx = db
    await conn.execute("SET enable_seqscan = off")
    await conn.execute("SET enable_bitmapscan = off")
    caplog.set_level("INFO", logger=search_mod.__name__)
    for q in ctx["queries"]:
        for f in FILTER_CASES:
            # every destination the filter allows, best first (any of them may come back via the index)
            full = await _full_scan_search(conn, q, f, N_DEST)
            exact = {str(r["id"]): r["best_distance"] for r in full}
            counts = {str(r["id"]): r["component_count"] for r in full}
            ranked = [str(r["id"]) for r in full]
            old = ranked[:60]
            caplog.clear()
            found = await _new_search(conn, q, f, 60)
            new = [d["id"] for d in found]
            if f == BrowseFilters():
                # the unfiltered search is the one the index must serve; otherwise this compares exact with exact
                assert "via topk:" in caplog.text, caplog.text
            assert len(new) == len(old), f
            assert len(set(new)) == len(new), f
            assert set(new) <= set(exact), f
            assert [d["component_count"] for d in found] == [counts[i] for i in new], f
            top = min(HNSW_TOP, len(old))
            cutoff = exact[old[top - 1]] + 1e-9  # a destination tied with the exact 10th is a hit too
            hits = sum(1 for d in new[:top] if exact[d] <= cutoff)
            assert hits >= min(HNSW_MIN_TOP_HITS, top), (f, hits, new[:top], old[:top])
            pool = set(ranked[:HNSW_TOP_POOL])
            assert set(new[:top]) <= pool, (f, [ranked.index(d) + 1 for d in new[:top]])
            assert len(set(new) & set(old)) >= HNSW_MIN_OVERLAP * len(old), f


async def test_inactive_and_deleted_tours_are_never_ranked(db):
    conn, _ = db
    await _exact_plans(conn)
    # a query exactly on an inactive component: the full scan and the top-k search both skip it
    row = await conn.fetchrow("""
        SELECT c.embedding::text AS e, c.destination_id FROM standin.components c
        WHERE NOT c.live LIMIT 1""")
    vec = [float(x) for x in row["e"].strip("[]").split(",")]
    new = (await search_mod.search("x", BrowseFilters(), pool=conn, embedder=lambda _q: vec,
                                   limit=60, floor=0.0))["destinations"]
    old = await _full_scan_search(conn, row["e"], BrowseFilters(), 60)
    assert [d["id"] for d in new] == [str(r["id"]) for r in old]
    # its destination still has active components, so it may appear — but with the active count
    cnt = await conn.fetchval("SELECT COUNT(*) FROM standin.components c WHERE c.destination_id = $1 AND c.live",
                              row["destination_id"])
    hit = [d for d in new if d["id"] == str(row["destination_id"])]
    assert not hit or hit[0]["component_count"] == cnt


async def test_hub_destination_forces_widening_and_stays_equal(db):
    conn, ctx = db
    hub = await conn.fetchval("SELECT embedding::text FROM standin.components "
                              "WHERE destination_id = $1 LIMIT 1", uuid.UUID(int=8))
    await _exact_plans(conn)
    scan, keep, fp = search_mod.search_where(BrowseFilters())
    async with conn.transaction():
        rows, mode = await vt.ranked_destinations(conn, scan_where=scan, keep_where=keep,
                                                  params=[hub, *fp], dest_cols=search_mod.DEST_COLS,
                                                  limit=60)
    assert mode != "topk:200"  # 600 hub components fill the first 200-row pass
    old = await _full_scan_search(conn, hub, BrowseFilters(), 60)
    assert [r["id"] for r in rows] == [r["id"] for r in old]


@pytest.mark.parametrize("f", [BrowseFilters(), BrowseFilters(activity="trekking", season=4),
                               BrowseFilters(country="Laos")])
async def test_top_k_scan_reads_components_alone(db, f):
    """The scan has no join, so it can be an index-ordered HNSW scan (unfiltered: the planner takes
    it here once seq scans are off; at catalog scale it is the cheap plan) or, for a selective filter,
    a btree/bitmap read of the few matching rows + sort — both exact-or-ANN, never a full aggregate."""
    conn, ctx = db
    scan, keep, fp = search_mod.search_where(f)
    sql = vt.topk_sql(scan, keep, search_mod.DEST_COLS, len(fp) + 2, 60)
    await conn.execute("SET enable_seqscan = off")
    plan = "\n".join(r[0] for r in await conn.fetch("EXPLAIN " + sql, ctx["queries"][0], *fp, 200))
    lines = plan.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.strip() == "CTE scan")
    indent = len(lines[start]) - len(lines[start].lstrip())
    body = []
    for ln in lines[start + 1:]:
        if len(ln) - len(ln.lstrip()) <= indent:
            break
        body.append(ln)
    scan_plan = "\n".join(body)
    assert "Join" not in scan_plan, plan
    if f == BrowseFilters():
        assert "Index Scan using components_embedding_idx" in scan_plan, plan
        assert "Sort" not in scan_plan, plan  # ordered by the index


async def test_suggestion_fallback_matches_the_full_scan_aggregate(db, monkeypatch):
    conn, ctx = db
    await _exact_plans(conn)
    pinned = await conn.fetch("SELECT id, destination_id FROM standin.components "
                              "WHERE destination_id IN ($1, $2) AND live LIMIT 4",
                              uuid.UUID(int=2), uuid.UUID(int=6))  # both Laos (i % 4 == 1)

    async def comps(_conn, _trip):
        return [{"id": str(r["id"]), "destination_id": str(r["destination_id"])} for r in pinned]

    monkeypatch.setattr(sg.events_mod, "_current_components", comps)
    out = await sg.suggest(conn, "trip-1", limit=6)  # no coordinates -> no route step
    assert out["mode"] == "taste"
    embs = await conn.fetch("SELECT embedding::text AS e FROM standin.components "
                            "WHERE id = ANY($1::uuid[])", [r["id"] for r in pinned])
    taste = sg._avg_vector_literal([sg._parse_vector(r["e"]) for r in embs])  # same taste vector
    old = await conn.fetch(FULL_SCAN_SUGGEST_SQL.format(limit=6 * sg.CANDIDATE_MULTIPLIER), taste,
                           [str(r["destination_id"]) for r in pinned], ["Laos"])
    assert [s["id"] for s in out["suggestions"]] == [str(r["id"]) for r in old][:6]
