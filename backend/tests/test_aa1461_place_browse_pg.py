"""AA-1461 — the country page's place read from CIS's stored read model (catalog.v_tour_place_browse_v1), on a real
Postgres.

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`` against a throwaway LOCAL Postgres
(non-local hosts are refused); the test creates and drops its own ``tp_aa1461_*`` database. Both catalog views are stood
in for by TABLES with the columns the readers select (the views' logic is CIS's). Checks: the probe answers false while
the view is missing or not readable by the role and true once it is; the stored read answers the same rows, row shape and
types as COUNTRY_PLACES_SQL for the same tour ids. Invented ids only.
"""
from __future__ import annotations

import uuid
from urllib.parse import urlparse, urlunparse

import pytest

asyncpg = pytest.importorskip("asyncpg")

from backend.browse import catalog as cat  # noqa: E402

TOUR = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
OTHER = "5c4d3e2f-7a6b-4c8d-9e0f-2a1b3c4d5e6f"
DEST = "4a3b2c1d-6e5f-4b7a-9c8d-1e0f2a3b4c5d"
COLS = ("tour_id uuid, destination_id uuid, destination_name text, day_number smallint, lat double precision, "
        "lng double precision, activity_types text[], located_by text, precision text")
ROWS = ("($1, $2, 'Velmora', 1, 21.03, 105.85, '{food,walking}', 'geocoder', 'point'), "
        "($1, $2, 'Velmora', 2, 21.03, 105.85, '{}', 'geocoder', 'point'), "
        "($3, $2, 'Velmora', 1, 21.03, 105.85, '{boat}', 'manual', 'area')")


@pytest.fixture(scope="module")
def pg_dsn(request):
    dsn = request.config.getoption("--pg-dsn")
    if not dsn:
        pytest.skip("integration: pass --pg-dsn for a throwaway local Postgres")
    host = urlparse(dsn).hostname or "localhost"
    if host not in ("localhost", "127.0.0.1", "::1"):
        pytest.skip(f"integration tests only run against a local Postgres, not {host}")
    return dsn


class _Pool:
    def __init__(self, conn):
        self.c = conn

    async def fetch(self, query, *args):
        return await self.c.fetch(query, *args)

    async def fetchval(self, query, *args):
        return await self.c.fetchval(query, *args)

    def acquire(self):
        c = self.c

        class _Ctx:
            async def __aenter__(self):
                return c

            async def __aexit__(self, *a):
                return False
        return _Ctx()


@pytest.fixture
async def conn(pg_dsn):
    name = f"tp_aa1461_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(pg_dsn)
    await admin.execute(f'CREATE DATABASE "{name}"')
    c = await asyncpg.connect(urlunparse(urlparse(pg_dsn)._replace(path=f"/{name}")))
    try:
        await c.execute(f"CREATE SCHEMA catalog; CREATE TABLE catalog.v_tour_place ({COLS})")
        await c.execute(f"INSERT INTO catalog.v_tour_place VALUES {ROWS}", TOUR, DEST, OTHER)
        await c.execute("INSERT INTO catalog.v_tour_place VALUES ($1, NULL, NULL, 3, NULL, NULL, '{}', NULL, NULL)",
                        TOUR)   # no destination: never on the country page
        yield c
    finally:
        await c.close()
        await admin.execute(f'DROP DATABASE "{name}"')
        await admin.close()


async def test_probe_is_false_until_the_view_is_there_and_readable(conn):
    cat.reset_place_browse_probe()
    try:
        assert await cat.has_place_browse(_Pool(conn)) is False
        await conn.execute(f"CREATE TABLE catalog.v_tour_place_browse_v1 ({COLS})")
        role = f"zz_aa1461_{uuid.uuid4().hex[:6]}"
        await conn.execute(f'CREATE ROLE "{role}"')
        try:
            await conn.execute(f'GRANT USAGE ON SCHEMA catalog TO "{role}"')
            async with conn.transaction():
                await conn.execute(f'SET LOCAL ROLE "{role}"')
                assert await conn.fetchval(cat.PLACE_BROWSE_PROBE_SQL) is False     # exists, not granted
                await conn.execute("RESET ROLE")
                await conn.execute(f'GRANT SELECT ON catalog.v_tour_place_browse_v1 TO "{role}"')
                await conn.execute(f'SET LOCAL ROLE "{role}"')
                assert await conn.fetchval(cat.PLACE_BROWSE_PROBE_SQL) is True
                await conn.execute("RESET ROLE")
        finally:
            await conn.execute(f'DROP OWNED BY "{role}"')
            await conn.execute(f'DROP ROLE "{role}"')
        assert await cat.has_place_browse(_Pool(conn)) is True
    finally:
        cat.reset_place_browse_probe()


async def test_the_stored_read_answers_the_rows_of_the_view_read(conn):
    await conn.execute(f"CREATE TABLE catalog.v_tour_place_browse_v1 ({COLS})")
    await conn.execute(f"INSERT INTO catalog.v_tour_place_browse_v1 VALUES {ROWS}", TOUR, DEST, OTHER)
    cat.reset_place_browse_probe()
    try:
        new = await cat.country_place_rows(_Pool(conn), [TOUR])
        old = await cat.fetch_place_read(_Pool(conn), cat.COUNTRY_PLACES_SQL, [TOUR])
        key = lambda r: tuple(str(v) for v in r.values())  # noqa: E731
        assert [list(r.keys()) for r in new] == [list(r.keys()) for r in old]
        assert sorted(map(key, new)) == sorted(map(key, old)) and len(new) == 2
        assert all(isinstance(r["tour_id"], str) and isinstance(r["destination_id"], str) for r in new)
    finally:
        cat.reset_place_browse_probe()
