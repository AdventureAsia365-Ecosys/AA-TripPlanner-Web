"""AA-861 integration — the jobs Lambda on a real Postgres: tripplanner.job claim / lease / retry and the
tp_retention_outbox_redact kind end to end (DRY RUN, override, live, schedule, HELD), as the runtime role; since AA-1475
also tp_retention_trips and tp_retention_accounts (last section, on their own database).

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`` against a throwaway LOCAL Postgres
(non-local hosts are refused); each test creates and drops its own ``tp_aa861_*`` database. The schema is the REAL
migration migrations/021_job_table_outbox_redaction.sql, run as tp_owner over a stand-in of what it needs (schema
tripplanner owned by tp_owner with the tp-013 default privileges, tripplanner.outbox in its tp-008 shape,
shared.schema_versions); the code then connects as the runtime role ``tripplanner``, so the grants are tested too.
Roles are cluster-wide: ``tp_owner`` / ``tripplanner`` are created when missing and ``tripplanner`` gets LOGIN.

Outbox rows are synthetic (example.test addresses, a 555 phone number) and backdated with ``created_at``.
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest

asyncpg = pytest.importorskip("asyncpg")

from backend.assembly import guest_session  # noqa: E402
from backend.jobs import accounts_retention, handler, outbox_redact as kind, queue  # noqa: E402
from backend.jobs import rate_counter_purge as purge, runner, trips_retention  # noqa: E402
from backend.jobs.queue import Job  # noqa: E402
from backend.shared import settings  # noqa: E402

TP021 = Path(__file__).resolve().parents[2] / "migrations" / "021_job_table_outbox_redaction.sql"
TP023 = Path(__file__).resolve().parents[2] / "migrations" / "023_ai_rate_counter.sql"  # AA-1015
STANDIN = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tp_owner') THEN CREATE ROLE tp_owner NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tripplanner') THEN CREATE ROLE tripplanner LOGIN; END IF;
END $$;
ALTER ROLE tripplanner LOGIN;
CREATE SCHEMA shared;
CREATE TABLE shared.schema_versions (version text PRIMARY KEY, applied_at timestamptz, description text);
GRANT USAGE ON SCHEMA shared TO tp_owner;
GRANT SELECT, INSERT ON shared.schema_versions TO tp_owner;
CREATE SCHEMA tripplanner AUTHORIZATION tp_owner;
GRANT USAGE ON SCHEMA tripplanner TO tripplanner;
ALTER DEFAULT PRIVILEGES FOR ROLE tp_owner IN SCHEMA tripplanner GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO tripplanner;
ALTER DEFAULT PRIVILEGES FOR ROLE tp_owner IN SCHEMA tripplanner GRANT SELECT, USAGE ON SEQUENCES TO tripplanner;
SET ROLE tp_owner;
CREATE TABLE tripplanner.outbox (
    id BIGSERIAL PRIMARY KEY, event TEXT NOT NULL, schema_version INT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
    aggregate_id UUID NOT NULL, payload JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT outbox_event_chk CHECK (event IN ('inquiry.submitted')));
CREATE VIEW tripplanner.v_inquiry_outbox AS
SELECT id, schema_version, idempotency_key, aggregate_id AS trip_id, payload, created_at
FROM tripplanner.outbox WHERE event = 'inquiry.submitted';
-- AA-1475: what the daily tp_retention_trips / tp_retention_accounts count (empty here)
ALTER TABLE tripplanner.outbox ADD COLUMN delivery_channel text;
CREATE TABLE tripplanner.customers (id uuid PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE tripplanner.traveller_accounts (id uuid PRIMARY KEY, iss text, sub text, created_at timestamptz,
    last_sign_in_at timestamptz);
CREATE TABLE tripplanner.sessions (id uuid PRIMARY KEY, customer_id uuid, account_id uuid, tenant_id uuid,
    created_at timestamptz);
CREATE TABLE tripplanner.trip_drafts (id uuid PRIMARY KEY, session_id uuid, status text, date_end date,
    updated_at timestamptz);
CREATE TABLE tripplanner.trip_events (id bigserial PRIMARY KEY, trip_id uuid, session_id uuid, event_type text,
    created_at timestamptz);
RESET ROLE;
"""


def _contact_payload(key: str, trip: str, n: int) -> dict:
    return {"contract": "inquiry.submitted", "version": 1.4, "idempotency_key": key, "source": "tripplanner",
            "trip_id": trip, "handoff_id": f"h-{n}", "submitted_at": "2026-07-01T00:00:00+00:00",
            "customer": {"customer_id": None, "name": f"Test Traveller {n}", "phone": "+1 555 0100",
                         "email": f"traveller{n}@example.test", "consent": True, "consent_at": None,
                         "verified": False, "identity": None},
            "itinerary": {"legs": [], "days": [{"day": 1, "component_id": "c-1", "name": "Old Quarter"}],
                          "custom_days": [{"day_id": "x", "kind": "free", "after_component_id": None,
                                           "note": "free text"}]}}


@pytest.fixture(scope="module")
def pg_dsn(request):
    dsn = request.config.getoption("--pg-dsn")
    if not dsn:
        pytest.skip("integration: pass --pg-dsn for a throwaway local Postgres")
    host = urlparse(dsn).hostname or "localhost"
    if host not in ("localhost", "127.0.0.1", "::1"):
        pytest.skip(f"integration tests only run against a local Postgres, not {host}")
    return dsn


@pytest.fixture
async def env(pg_dsn, settings_view):
    name = f"tp_aa861_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(pg_dsn)
    await admin.execute(f'CREATE DATABASE "{name}"')
    db_dsn = urlunparse(urlparse(pg_dsn)._replace(path=f"/{name}"))
    su = await asyncpg.connect(db_dsn)
    pool = None
    try:
        await su.execute(STANDIN)
        await su.execute("SET ROLE tp_owner")
        await su.execute(TP021.read_text(encoding="utf-8"))
        await su.execute(TP023.read_text(encoding="utf-8"))
        await su.execute("RESET ROLE")
        parsed = urlparse(db_dsn)
        tp_dsn = urlunparse(parsed._replace(netloc=f"tripplanner@{parsed.hostname}:{parsed.port or 5432}"))
        pool = await asyncpg.create_pool(tp_dsn, min_size=1, max_size=1)
        yield {"su": su, "pool": pool}
    finally:
        if pool is not None:
            await pool.close()
        await su.close()
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


async def _outbox(su, n: int, age_days: int) -> list[int]:
    ids = []
    for i in range(n):
        trip = str(uuid.uuid4())
        key = f"{trip}:h-{i}"
        ids.append(await su.fetchval(
            "INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload, created_at) "
            "VALUES ('inquiry.submitted', 1, $1, $2, $3::jsonb, now() - make_interval(days => $4)) RETURNING id",
            key, trip, json.dumps(_contact_payload(key, trip, i)), age_days))
    return ids


def _never_out_of_time() -> float:
    return 600.0


async def _serve(env, event, today=None):
    return await handler.serve(event, pool=env["pool"], worker="test-worker", time_left=_never_out_of_time,
                               today=today)


def _of(out, kind_name: str) -> dict:
    """The one job of `kind_name` in a serve answer (a tick runs every daily kind)."""
    jobs = [j for j in out["jobs"] if j["kind"] == kind_name]
    assert len(jobs) == 1, out["jobs"]
    return jobs[0]


async def test_tick_queues_one_scheduled_dry_run_per_day_and_counts_without_writing(env):
    su = env["su"]
    await _outbox(su, 3, 120)
    await _outbox(su, 2, 10)
    first = await _serve(env, {"op": "tick"}, today=date(2026, 10, 29))
    again = await _serve(env, {"op": "tick"}, today=date(2026, 10, 29))
    assert len(first["queued"]) == len(handler.DAILY) == 7 and again["queued"] == [] and again["jobs"] == []
    job = _of(first, kind.KIND)
    assert job["status"] == "succeeded" and job["kind"] == kind.KIND
    res = job["result"]
    assert (res["mode"], res["trigger"], res["candidates_total"], res["candidates_with_contact"]) == \
        ("dry_run", "schedule", 3, 3)
    assert res["reason"].startswith("no approved live run")
    assert await su.fetchval("SELECT count(*) FROM tripplanner.outbox WHERE redacted_at IS NOT NULL") == 0
    row = await su.fetchrow("SELECT idempotency_key, max_attempts, created_by FROM tripplanner.job WHERE id = $1::uuid",
                            job["job_id"])
    assert (row["idempotency_key"], row["max_attempts"], row["created_by"]) == \
        ("tp_retention_outbox_redact:schedule:2026-10-29", 1, handler.SCHEDULER)


async def test_override_dry_run_counts_young_rows_without_the_gate(env):
    su = env["su"]
    await _outbox(su, 2, 10)
    await _outbox(su, 1, 2)
    out = await _serve(env, {"op": "enqueue", "kind": kind.KIND,
                             "payload": {"trigger": "manual_override", "older_than_days": 5}})
    res = out["jobs"][0]["result"]
    assert (res["mode"], res["candidates_total"], res["override"]["older_than_days"]) == ("dry_run", 2, 5)
    assert await su.fetchval("SELECT count(*) FROM tripplanner.outbox WHERE redacted_at IS NOT NULL") == 0


async def test_live_override_is_refused_without_the_opt_in(env):
    await _outbox(env["su"], 2, 10)
    out = await _serve(env, {"op": "enqueue", "kind": kind.KIND, "payload": {
        "trigger": "manual_override", "older_than_days": 7, "dry_run": False, "max_rows": 2}})
    job = out["jobs"][0]
    assert job["status"] == "failed" and "refused" in job["error"]


async def test_manual_live_run_redacts_oldest_first_keeps_keys_and_dedupe(env):
    su = env["su"]
    old = await _outbox(su, 5, 120)
    young = await _outbox(su, 1, 30)
    out = await _serve(env, {"op": "enqueue", "kind": kind.KIND, "payload": {
        "dry_run": False, "max_rows": 3, "batch_size": 2, "pause_ms": 0}})
    res = out["jobs"][0]["result"]
    assert (res["mode"], res["affected_total"], res["parts"][0]["batches"]) == ("live", 3, 2)
    assert res["remaining_with_contact"] == 2  # max_rows stopped it; the rest waits
    assert res["parts"][0]["fields_redacted"] == {"customer.name": 3, "customer.email": 3, "customer.phone": 3,
                                                  "itinerary.custom_days[].note": 3}
    redacted = [r["id"] for r in await su.fetch(
        "SELECT id FROM tripplanner.outbox WHERE redacted_at IS NOT NULL ORDER BY id")]
    assert redacted == old[:3]  # oldest first (same age: id order)

    # Finish the rest; the young row is never touched.
    out = await _serve(env, {"op": "enqueue", "kind": kind.KIND, "payload": {"dry_run": False, "max_rows": 100,
                                                                              "pause_ms": 0}})
    res = out["jobs"][0]["result"]
    assert (res["affected_total"], res["remaining_with_contact"]) == (2, 0)
    rows = await su.fetch("SELECT id, idempotency_key, schema_version, aggregate_id, payload::text AS payload, "
                          "redacted_at FROM tripplanner.outbox ORDER BY id")
    for r in rows:
        payload = json.loads(r["payload"])
        if r["id"] in old:
            assert r["redacted_at"] is not None
            assert payload["customer"]["name"] is None and payload["customer"]["email"] is None
            assert payload["customer"]["phone"] is None and payload["customer"]["consent"] is True
            assert payload["idempotency_key"] == r["idempotency_key"] and r["schema_version"] == 1
            assert payload["itinerary"]["days"][0]["name"] == "Old Quarter"
        else:
            assert r["id"] in young and r["redacted_at"] is None and payload["customer"]["name"]

    # The runbook verification query: no row older than 90 days still holds contact data.
    cut = datetime.now(timezone.utc) - timedelta(days=90)
    assert await su.fetchval(kind.REMAINING_SQL, cut) == 0
    # Dedupe: the outbox still refuses a second row under a redacted row's key, and the view still serves it.
    key = rows[0]["idempotency_key"]
    dup = await su.fetchval(
        "INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload) "
        "VALUES ('inquiry.submitted', 1, $1, $2, '{}'::jsonb) ON CONFLICT (idempotency_key) DO NOTHING RETURNING id",
        key, rows[0]["aggregate_id"])
    assert dup is None
    assert await su.fetchval("SELECT count(*) FROM tripplanner.v_inquiry_outbox WHERE idempotency_key = $1", key) == 1
    # A third run finds nothing.
    out = await _serve(env, {"op": "enqueue", "kind": kind.KIND, "payload": {}})
    assert out["jobs"][0]["result"]["candidates_total"] == 0


async def test_schedule_goes_live_after_an_approved_live_run_and_holds_on_growth(env):
    su = env["su"]
    await _outbox(su, 2, 120)
    await _serve(env, {"op": "enqueue", "kind": kind.KIND, "payload": {"dry_run": False, "max_rows": 2,
                                                                        "pause_ms": 0}})
    await _outbox(su, 3, 100)
    out = await _serve(env, {"op": "tick"}, today=date(2026, 10, 30))
    res = _of(out, kind.KIND)["result"]
    assert (res["mode"], res["affected_total"], res["previous_live_affected"]) == ("live", 3, 2)

    # Growth past max(2 x 3, 1000) is HELD: nothing written, and a tick reports it as an error.
    await su.execute(
        "INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload, created_at) "
        "SELECT 'inquiry.submitted', 1, 'bulk:' || g, gen_random_uuid(), '{}'::jsonb, now() - interval '120 days' "
        "FROM generate_series(1, 1001) g")
    with pytest.raises(handler.JobsNeedAttention):
        await _serve(env, {"op": "tick"}, today=date(2026, 10, 31))
    held = await su.fetchrow("SELECT status, result::text AS result FROM tripplanner.job "
                             "WHERE idempotency_key = 'tp_retention_outbox_redact:schedule:2026-10-31'")
    assert held["status"] == "succeeded" and json.loads(held["result"])["mode"] == "held"
    assert await su.fetchval("SELECT count(*) FROM tripplanner.outbox WHERE redacted_at IS NULL") == 1001


async def test_override_live_run_never_counts_as_the_last_live_run(env):
    su = env["su"]
    await _outbox(su, 2, 10)
    payload = {"trigger": "manual_override", "older_than_days": 7, "dry_run": False, "max_rows": 2, "pause_ms": 0}
    job = Job(id=str(await su.fetchval(
        "INSERT INTO tripplanner.job (kind, payload, max_attempts, status, locked_by, locked_until, attempt) "
        "VALUES ($1, $2::jsonb, 1, 'running', 'test-worker', now() + interval '5 minutes', 1) RETURNING id",
        kind.KIND, json.dumps(payload))), kind=kind.KIND, payload=payload)
    result = await kind.run(env["pool"], job, environ={"ENVIRONMENT": "dev", kind.OVERRIDE_FLAG: "true"})
    assert (result["mode"], result["affected_total"]) == ("live", 2)
    async with env["pool"].acquire() as conn:
        await queue.complete(conn, job.id, "test-worker", result)
        assert await kind.last_live(conn) is None
    out = await _serve(env, {"op": "tick"}, today=date(2026, 11, 1))
    assert _of(out, kind.KIND)["result"]["mode"] == "dry_run"


async def test_claim_lease_reap_and_retry_backoff(env):
    su, pool = env["su"], env["pool"]
    async with pool.acquire() as conn:
        a = await queue.enqueue(conn, "tp_probe", {}, created_by="test", max_attempts=2)
        b = await queue.enqueue(conn, "tp_probe", {}, created_by="test", max_attempts=1)
        assert await queue.enqueue(conn, "tp_probe", {}, created_by="test", idempotency_key="k",
                                   max_attempts=3) is not None
        assert await queue.enqueue(conn, "tp_probe", {}, created_by="test", idempotency_key="k") is None
        job_a = await queue.claim(conn, "w1", ["tp_probe"], 60)
        job_b = await queue.claim(conn, "w1", ["tp_probe"], 60)
    assert {job_a.id, job_b.id} == {a, b} and job_a.attempt == 1
    # Both leases run out: the job with an attempt left goes back to the queue, the other fails.
    await su.execute("UPDATE tripplanner.job SET locked_until = now() - interval '1 second' WHERE id = ANY($1::uuid[])",
                     [a, b])
    async with pool.acquire() as conn:
        assert await queue.reap(conn) == {"cancelled": 0, "reaped": 2}
        # A reaped job's late completion is refused (the lease is gone).
        assert await queue.complete(conn, a, "w1", {"x": 1}) is False
    states = {r["id"]: (r["status"], r["error"]) for r in await su.fetch(
        "SELECT id::text AS id, status, error FROM tripplanner.job WHERE id = ANY($1::uuid[])", [a, b])}
    assert states[a] == ("queued", queue.LEASE_EXPIRED_ERROR) and states[b] == ("failed", queue.LEASE_EXPIRED_ERROR)

    async def boom(_pool, _job):
        raise RuntimeError("payload text that must not be stored")

    out = await runner.run_due(pool, {"tp_probe": boom}, worker="w2", time_left=_never_out_of_time)
    statuses = sorted(j["status"] for j in out["jobs"])
    assert statuses == ["failed", "queued"]  # a: attempt 2 of 2 -> failed; the keyed job: retry with backoff
    rows = await su.fetch("SELECT status, error, run_after > now() AS later FROM tripplanner.job WHERE kind = 'tp_probe'")
    assert all(r["error"] in ("RuntimeError", queue.LEASE_EXPIRED_ERROR) for r in rows)
    assert any(r["status"] == "queued" and r["later"] for r in rows)


async def test_cancel_requested_queued_job_never_starts(env):
    su, pool = env["su"], env["pool"]
    async with pool.acquire() as conn:
        job_id = await queue.enqueue(conn, "tp_probe", {}, created_by="test")
    await su.execute("UPDATE tripplanner.job SET cancel_requested = true WHERE id = $1::uuid", job_id)
    out = await runner.run_due(pool, {"tp_probe": lambda *_: None}, worker="w", time_left=_never_out_of_time)
    assert out["reaped"]["cancelled"] == 1 and out["jobs"] == []


async def test_runner_stops_claiming_when_the_invocation_is_almost_over(env):
    async with env["pool"].acquire() as conn:
        await queue.enqueue(conn, "tp_probe", {}, created_by="test")
    out = await runner.run_due(env["pool"], {"tp_probe": lambda *_: None}, worker="w", time_left=lambda: 10.0)
    assert out["jobs"] == []


async def test_status_and_bad_events(env):
    await _serve(env, {"op": "tick"}, today=date(2026, 10, 29))
    status = await _serve(env, {"op": "status"})
    # AA-1038 slice 3: tp_lead_deliver skips on this replay (tp-026 is not part of it): no lead row can exist.
    # AA-1093: tp_tenant_erase and the daily pilot tp_tenant_backup answer no_feed while CIS has no marker view
    # (catalog.v_tenant_erasure_v1 / v_tenant_account_v1; none in this stand-in).
    assert {j["kind"]: j["result"]["mode"] for j in status["jobs"]} == {kind.KIND: "dry_run", purge.KIND: "dry_run",
                                                                        "tp_lead_deliver": "skipped",
                                                                        "tp_tenant_erase": "no_feed",
                                                                        "tp_tenant_backup": "no_feed",
                                                                        "tp_retention_trips": "dry_run",
                                                                        "tp_retention_accounts": "dry_run"}
    assert "unknown op" in (await _serve(env, {}))["error"]
    assert "unknown kind" in (await _serve(env, {"op": "enqueue", "kind": "bk_retention_job"}))["error"]
    assert "reserved" in (await _serve(env, {"op": "enqueue", "kind": kind.KIND,
                                             "payload": {"trigger": "schedule"}}))["error"]


# --- AA-1015: tp_retention_ai_rate_counter ------------------------------------------------------------------------

async def _windows(su, n: int, age: str) -> None:
    await su.execute(
        "INSERT INTO tripplanner.ai_rate_counter (key_hash, window_start, count) "
        f"SELECT md5('k' || g || '{age}'), date_trunc('minute', now() - interval '{age}'), 3 FROM generate_series(1, $1) g",
        n)


async def test_rate_counter_purge_dry_run_then_manual_live_then_scheduled_live(env):
    su = env["su"]
    await _windows(su, 4, "3 days")
    await _windows(su, 2, "5 minutes")
    first = _of(await _serve(env, {"op": "tick"}, today=date.today()), purge.KIND)["result"]
    assert (first["mode"], first["candidates_total"]) == ("dry_run", 4)
    assert first["reason"].startswith("no approved live run")
    assert await su.fetchval("SELECT count(*) FROM tripplanner.ai_rate_counter") == 6

    live = _of(await _serve(env, {"op": "enqueue", "kind": purge.KIND,
                                  "payload": {"dry_run": False, "max_rows": 4, "batch_size": 3, "pause_ms": 0}}),
               purge.KIND)["result"]
    assert (live["mode"], live["affected_total"], live["batches"], live["remaining"]) == ("live", 4, 2, 0)
    assert await su.fetchval("SELECT count(*) FROM tripplanner.ai_rate_counter") == 2   # the live windows stay

    await _windows(su, 3, "4 days")
    tomorrow = date.today() + timedelta(days=1)
    sched = _of(await _serve(env, {"op": "tick"}, today=tomorrow), purge.KIND)["result"]
    assert (sched["mode"], sched["affected_total"], sched["previous_live_affected"]) == ("live", 3, 4)


async def test_rate_counter_purge_holds_on_growth(env):
    su = env["su"]
    await _windows(su, 1, "3 days")
    await _serve(env, {"op": "enqueue", "kind": purge.KIND, "payload": {"dry_run": False, "max_rows": 1,
                                                                         "pause_ms": 0}})
    await _windows(su, purge.GROWTH_FLOOR_ROWS + 1, "3 days")
    with pytest.raises(handler.JobsNeedAttention):
        await _serve(env, {"op": "tick"}, today=date.today())
    assert await su.fetchval("SELECT count(*) FROM tripplanner.ai_rate_counter") == purge.GROWTH_FLOOR_ROWS + 1


# --- AA-1475: tp_retention_trips and tp_retention_accounts ---------------------------------------------------------
# On the tp-031 replay (migrations/tests/test_tp031_pg.erasure_database: FORCE row-level security, real foreign keys)
# with its rows removed; every row here is invented and back-dated. Stand-ins of other owners' views:
# catalog.v_tenant_account_v1 (pilot and synthetic markers) and booking / crm .v_tripplanner_trip_refs_v1.

MIGRATION_TESTS = Path(__file__).resolve().parents[2] / "migrations" / "tests"
AGENCY = "a1475000-0000-4000-8000-0000000000e1"
PILOT = "a1475000-0000-4000-8000-0000000000e2"
SYNTHETIC = "a1475000-0000-4000-8000-0000000000e3"
TRIPS, ACCOUNTS = trips_retention.KIND, accounts_retention.KIND
TABLES = ("trip_events", "trip_drafts", "outbox", "sessions", "customers", "traveller_accounts")
MARKERS = f"""
CREATE SCHEMA IF NOT EXISTS catalog;
CREATE TABLE catalog.account_standin (tenant_id uuid, is_pilot boolean, is_synthetic boolean);
INSERT INTO catalog.account_standin VALUES ('{AGENCY}', false, false), ('{PILOT}', true, false),
                                           ('{SYNTHETIC}', false, true);
CREATE VIEW catalog.v_tenant_account_v1 AS SELECT tenant_id, is_pilot, is_synthetic FROM catalog.account_standin;
GRANT USAGE ON SCHEMA catalog TO tripplanner;
GRANT SELECT ON catalog.v_tenant_account_v1 TO tripplanner;
"""
REFERENCES = """
CREATE SCHEMA IF NOT EXISTS {0};
CREATE TABLE {0}.refs_standin (trip_id uuid);
CREATE VIEW {0}.v_tripplanner_trip_refs_v1 AS SELECT trip_id FROM {0}.refs_standin;
GRANT USAGE ON SCHEMA {0} TO tripplanner;
GRANT SELECT ON {0}.v_tripplanner_trip_refs_v1 TO tripplanner;
"""


def _id(n: int, block: str = "8000") -> str:
    return f"b1475000-0000-4000-{block}-{n:012d}"


@pytest.fixture
def db(pg_dsn):
    if str(MIGRATION_TESTS) not in sys.path:
        sys.path.insert(0, str(MIGRATION_TESTS))
    import test_tp025_pg as replay  # noqa: E402  (the drop helper)
    import test_tp031_pg as tp031  # noqa: E402  (the tp-031 database)
    ctx, error = tp031.erasure_database(pg_dsn)
    try:
        assert error is None, error
        yield ctx
    finally:
        replay._drop(pg_dsn, ctx["name"])


class World:
    """The database of one test: helpers that add back-dated invented rows and run the jobs Lambda."""

    def __init__(self, su, pool, values):
        self.su, self.pool, self.values = su, pool, values

    async def account(self, n: int, days: int) -> str:
        await self.su.execute("INSERT INTO tripplanner.traveller_accounts (id, iss, sub, created_at, last_sign_in_at) "
                              "VALUES ($1::uuid, 'https://issuer.example.test', $2, now() - interval '1500 days', "
                              "now() - make_interval(days => $3))", _id(n, "8aaa"), f"invented-{n}", days)
        return _id(n, "8aaa")

    async def customer(self, n: int, days: int) -> str:
        await self.su.execute("INSERT INTO tripplanner.customers (id, name, email, created_at, contact_consent) VALUES "
                              "($1::uuid, 'Wren Abernathy', $2, now() - make_interval(days => $3), true)",
                              _id(n, "8ccc"), f"wren{n}@example.test", days)
        return _id(n, "8ccc")

    async def session(self, n: int, days: int, *, tenant=AGENCY, account=None, customer=None) -> str:
        await self.su.execute("INSERT INTO tripplanner.sessions (id, tenant_id, account_id, customer_id, created_at) "
                              "VALUES ($1::uuid, $2::uuid, $3::uuid, $4::uuid, now() - make_interval(days => $5))",
                              _id(n, "8555"), tenant, account, customer, days)
        return _id(n, "8555")

    async def trip(self, n: int, session: str, days: int, *, sent=False, ends_in=None, events=1) -> str:
        """A trip last touched ``days`` ago; ``ends_in``: its stored end date, in days from today."""
        trip = _id(n, "8777")
        await self.su.execute(
            "INSERT INTO tripplanner.trip_drafts (id, session_id, tenant_id, status, itinerary, date_end, created_at, "
            "updated_at) SELECT $1::uuid, s.id, s.tenant_id, $3, '[]', current_date + $4::int, "
            "now() - make_interval(days => $5), now() - make_interval(days => $5) "
            "FROM tripplanner.sessions s WHERE s.id = $2::uuid", trip, session, "sent" if sent else "draft", ends_in, days)
        for i in range(events):
            await self.su.execute(
                "INSERT INTO tripplanner.trip_events (trip_id, session_id, tenant_id, event_type, payload, created_at) "
                "SELECT $1::uuid, s.id, s.tenant_id, $3, '{}', now() - make_interval(days => $4) "
                "FROM tripplanner.sessions s WHERE s.id = $2::uuid", trip, session,
                "sent" if sent and i == 0 else "add_day", days)
        return trip

    async def handoff(self, trip: str, *, channel=None, redacted=True) -> None:
        """The outbox row of a sent trip: ``channel`` None = inquiry.submitted (Booking), else a lead."""
        await self.su.execute(
            "INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload, tenant_id, "
            "delivery_channel, created_at, redacted_at) SELECT $2, 1, 'it-1475:' || $1, d.id, '{\"customer\": {}}', "
            "d.tenant_id, $3, d.updated_at, CASE WHEN $4 THEN now() END FROM tripplanner.trip_drafts d "
            "WHERE d.id = $1::uuid", trip, "inquiry.submitted" if channel is None else "lead.submitted", channel, redacted)

    async def switch(self, key: str, on: bool) -> None:
        self.values[key] = on
        settings.invalidate()

    async def references(self, schema: str, *trips: str) -> None:
        await self.su.execute(REFERENCES.format(schema))
        for trip in trips:
            await self.su.execute(f"INSERT INTO {schema}.refs_standin VALUES ($1::uuid)", trip)

    async def serve(self, event, **kw):
        return await handler.serve(event, pool=self.pool, worker="test-worker", time_left=lambda: 600.0, **kw)

    async def run(self, kind: str, **payload) -> dict:
        out = await self.serve({"op": "enqueue", "kind": kind, "payload": payload})
        assert len(out["jobs"]) == 1, out
        return out["jobs"][0]

    async def dry(self, kind: str, **payload) -> dict:
        job = await self.run(kind, **payload)
        assert job["status"] == "succeeded" and job["result"]["mode"] == "dry_run", job
        return job["result"]

    async def ids(self, table: str) -> set[str]:
        return {r["id"] for r in await self.su.fetch(f"SELECT id::text AS id FROM tripplanner.{table}")}

    async def fingerprint(self) -> str:
        return "|".join([await self.su.fetchval(
            f"SELECT coalesce(string_agg(md5(x::text), ',' ORDER BY x.id), '') AS f FROM tripplanner.{t} x")
            for t in TABLES])


@pytest.fixture
async def world(db, settings_view):
    su = await asyncpg.connect(db["su_dsn"])
    pool = await asyncpg.create_pool(db["tp_dsn"], min_size=1, max_size=1)
    try:
        for table in TABLES:
            await su.execute(f"DELETE FROM tripplanner.{table}")
        await su.execute(MARKERS)
        yield World(su, pool, settings_view)
    finally:
        await pool.close()
        await su.close()


async def test_one_row_each_side_of_every_window(world):
    """Counted: unsent 91 days, sent 181 days, their sessions, a contact of 181 days. Kept: one day younger of each, a
    trip whose end date is later than its last change, a signed-in traveller's trip, a pilot's trip."""
    old = await world.trip(1, await world.session(1, 91), 91, events=3)
    young = await world.trip(2, await world.session(2, 200), 89)
    sent_old = await world.trip(3, await world.session(3, 181), 181, sent=True)
    sent_young = await world.trip(4, await world.session(4, 400), 179, sent=True)
    ends_late = await world.trip(5, await world.session(5, 200), 200, ends_in=-30)
    ends_early = await world.trip(6, await world.session(6, 100), 91, ends_in=-300)
    owned = await world.trip(7, await world.session(7, 400, account=await world.account(1, 400)), 400)
    pilot = await world.trip(8, await world.session(8, 400, tenant=PILOT), 400)
    empty_old, empty_young = await world.session(9, 91), await world.session(10, 89)
    contact = await world.customer(1, 181)
    with_contact = await world.session(11, 181, customer=contact)
    recent_contact = await world.customer(2, 120)
    waits = await world.session(12, 120, customer=recent_contact)     # past 90 days, but a contact waits for 180
    draft_of_contact = await world.trip(13, waits, 120)
    before = await world.fingerprint()

    result = await world.dry(TRIPS)
    assert result["candidates"] == {"unsent_trips": 3, "sent_trips": 1, "sessions": 5, "contacts": 1}, result
    assert (result["candidates_total"], result["candidate_events"], result["protected_total"]) == (10, 6, 0)
    assert result["affected_total"] == 0 and await world.fingerprint() == before
    text = json.dumps(result)
    assert old not in text and contact not in text and "example.test" not in text      # counts only

    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    done = await world.run(TRIPS, dry_run=False, max_rows=10)
    assert done["status"] == "succeeded" and done["result"]["affected_total"] == 10, done
    assert done["result"]["affected"] == result["candidates"] and done["result"]["affected_events"] == 6
    drafts, sessions = await world.ids("trip_drafts"), await world.ids("sessions")
    assert drafts == {young, sent_young, ends_late, owned, pilot}
    assert not {old, sent_old, ends_early, draft_of_contact} & drafts
    assert {empty_young, waits} <= sessions and not {empty_old, with_contact, _id(1, "8555"), _id(3, "8555")} & sessions
    assert await world.ids("customers") == {recent_contact}
    assert await world.su.fetchval("SELECT count(*) FROM tripplanner.trip_events e WHERE NOT EXISTS "
                                   "(SELECT 1 FROM tripplanner.trip_drafts d WHERE d.id = e.trip_id)") == 0
    assert (await world.dry(TRIPS))["candidates_total"] == 0


async def test_a_trip_a_lead_a_booking_or_a_case_refers_to_is_protected(world):
    """Six sent trips past the window; a trip goes only when it is known that nothing refers to it any more."""
    trips = {}
    for n, name in enumerate(("lead_pending", "lead_crm", "crm_closed", "case", "case_closed", "webhook"), start=1):
        trips[name] = await world.trip(n, await world.session(n, 300), 300, sent=True)
    await world.handoff(trips["lead_pending"], channel="crm", redacted=False)      # not delivered yet
    await world.handoff(trips["lead_crm"], channel="crm")
    await world.handoff(trips["crm_closed"], channel="crm")
    await world.handoff(trips["case"])
    await world.handoff(trips["case_closed"])
    await world.handoff(trips["webhook"], channel="webhook")                       # the agency has its own copy

    # Neither app answers which trips it still refers to: every trip handed to it is kept.
    blind = await world.dry(TRIPS)
    assert blind["reference_views"] == {"inquiry": False, "crm": False}
    assert blind["candidates"] == {"unsent_trips": 0, "sent_trips": 1, "sessions": 1, "contacts": 0}
    assert (blind["protected_total"], blind["protected_unverified"]) == (5, 4)

    await world.references("crm", trips["lead_crm"])
    await world.references("booking", trips["case"])
    result = await world.dry(TRIPS)
    assert result["reference_views"] == {"inquiry": True, "crm": True}
    assert (result["candidates"]["sent_trips"], result["protected_total"], result["protected_unverified"]) == (3, 3, 0)
    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    done = await world.run(TRIPS, dry_run=False, max_rows=result["candidates_total"])
    assert done["result"]["affected"] == result["candidates"], done
    assert await world.ids("trip_drafts") == {trips["lead_pending"], trips["lead_crm"], trips["case"]}
    assert len(await world.ids("sessions")) == 3
    assert len(await world.ids("outbox")) == 6                                     # the hand-off rows stay


async def test_an_unsent_trip_a_case_refers_to_is_protected_too(world):
    trip = await world.trip(1, await world.session(1, 200), 200)
    await world.references("booking", trip)
    result = await world.dry(TRIPS)
    assert (result["candidates_total"], result["protected_total"]) == (0, 1)


async def test_every_refusal_of_a_live_run_changes_nothing(world):
    for n in (1, 2, 3):
        await world.trip(n, await world.session(n, 200), 200)
    before = await world.fingerprint()
    on = await world.serve({"op": "enqueue", "kind": TRIPS, "payload": {"dry_run": False, "max_rows": 6}})
    assert on["error"].startswith("retention_dry_run_on")
    assert await world.su.fetchval("SELECT count(*) FROM tripplanner.job WHERE kind = $1", TRIPS) == 0

    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    assert "dry_run_missing" in (await world.run(TRIPS, dry_run=False, max_rows=6))["error"]
    assert (await world.dry(TRIPS))["candidates_total"] == 6
    assert "above the candidates" in (await world.run(TRIPS, dry_run=False, max_rows=7))["error"]
    # One DRY RUN approves one attempt: the refused one used it up.
    assert "dry_run_missing" in (await world.run(TRIPS, dry_run=False, max_rows=6))["error"]
    await world.dry(TRIPS)
    assert "dry_run_missing" in (await world.run(TRIPS, dry_run=False, max_rows=6, synthetic_only=True))["error"]
    await world.dry(TRIPS)
    world.values[settings.RETENTION_GUEST_TRIP_DAYS] = 60
    settings.invalidate()
    assert "window_changed" in (await world.run(TRIPS, dry_run=False, max_rows=6))["error"]
    await world.dry(TRIPS)
    await world.su.execute("REVOKE SELECT ON catalog.v_tenant_account_v1 FROM tripplanner")
    assert "tenant_markers_unknown" in (await world.run(TRIPS, dry_run=False, max_rows=6))["error"]
    assert await world.fingerprint() == before


async def test_a_live_run_stops_at_the_approved_count_oldest_first(world):
    for n, days in ((1, 300), (2, 250), (3, 200)):
        await world.trip(n, await world.session(n, days), days)
    await world.dry(TRIPS)
    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    done = await world.run(TRIPS, dry_run=False, max_rows=5)                       # each session costs 2
    assert done["result"]["affected_total"] == 4 and done["result"]["limit_rows"] == 5
    assert await world.ids("trip_drafts") == {_id(3, "8777")}


async def test_synthetic_only_leaves_every_other_tenant_alone(world):
    contact = await world.customer(1, 300)                                        # no session: no tenant to check
    await world.trip(1, await world.session(1, 300), 300)
    await world.trip(2, await world.session(2, 300, tenant=SYNTHETIC), 300)
    result = await world.dry(TRIPS, synthetic_only=True)
    assert result["candidates"] == {"unsent_trips": 1, "sent_trips": 0, "sessions": 1, "contacts": 0}
    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    done = await world.run(TRIPS, dry_run=False, max_rows=2, synthetic_only=True)
    assert done["result"]["affected_total"] == 2
    assert await world.ids("trip_drafts") == {_id(1, "8777")} and await world.ids("customers") == {contact}


async def test_an_edit_in_progress_keeps_its_trip(world):
    """The count saw an old trip; the guest is editing it: its session is locked, so the run leaves it alone."""
    trip = await world.trip(1, session := await world.session(1, 200), 200)
    await world.trip(2, await world.session(2, 200), 200)
    await world.dry(TRIPS)
    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    edit = world.su.transaction()
    await edit.start()
    await world.su.execute("INSERT INTO tripplanner.trip_events (trip_id, session_id, tenant_id, event_type, payload) "
                           "VALUES ($1::uuid, $2::uuid, $3::uuid, 'add_day', '{}')", trip, session, AGENCY)
    done = await asyncio.wait_for(world.run(TRIPS, dry_run=False, max_rows=4), 20)
    await edit.commit()
    assert done["result"]["affected"] == {"unsent_trips": 1, "sent_trips": 0, "sessions": 1, "contacts": 0}
    assert await world.ids("trip_drafts") == {trip}


async def test_a_guest_who_comes_back_gets_a_new_session(world):
    session = await world.session(1, 200)
    await world.trip(1, session, 200)
    await world.dry(TRIPS)
    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    await world.run(TRIPS, dry_run=False, max_rows=2)
    async with world.pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", AGENCY)
        outcome = await guest_session.authorize(conn, session, "g" * 43)
    assert outcome == guest_session.TOKEN_NEW and session in await world.ids("sessions")


async def test_accounts_unused_past_the_window_are_anonymised_with_their_trips(world):
    unused = await world.account(1, 731)
    trip = await world.trip(1, await world.session(1, 900, account=unused), 800, events=2)
    recent = await world.account(2, 729)
    active = await world.account(3, 900)                                           # signed in once, still editing
    kept = [await world.trip(3, await world.session(3, 900, account=active), 10),
            await world.trip(4, await world.session(4, 900, account=await world.account(4, 900), tenant=PILOT), 900)]
    case = await world.account(5, 900)
    kept.append(await world.trip(5, await world.session(5, 900, account=case), 900, sent=True))
    await world.handoff(kept[-1])
    await world.references("booking", kept[-1])
    bare = await world.account(6, 900)                                             # an account without a session
    guest = await world.trip(7, await world.session(7, 900), 900)
    before = await world.fingerprint()

    result = await world.dry(ACCOUNTS)
    assert result["candidates"] == {"accounts": 2, "trips": 1, "sessions": 1}, result
    assert result["protected_total"] == 1 and await world.fingerprint() == before
    refused = await world.serve({"op": "enqueue", "kind": ACCOUNTS, "payload": {"dry_run": False, "max_rows": 4}})
    assert refused["error"].startswith("retention_dry_run_on")

    await world.switch(settings.RETENTION_ACCOUNTS_DRY_RUN, False)
    done = await world.run(ACCOUNTS, dry_run=False, max_rows=4)
    assert done["result"]["affected"] == {"accounts": 2, "trips": 1, "sessions": 1}, done
    assert done["result"]["affected_events"] == 2
    subs = {r["id"]: r["sub"] for r in await world.su.fetch(
        "SELECT id::text AS id, sub FROM tripplanner.traveller_accounts")}
    assert {a for a, sub in subs.items() if sub == f"erased:{a}"} == {unused, bare}
    assert subs[recent] == "invented-2" and subs[active] == "invented-3" and subs[case] == "invented-5"
    assert await world.ids("trip_drafts") == {*kept, guest} and trip not in kept
    assert (await world.dry(ACCOUNTS))["candidates_total"] == 0


async def test_the_daily_tick_only_counts_even_with_both_switches_off(world):
    await world.trip(1, await world.session(1, 300), 300)
    await world.trip(2, await world.session(2, 900, account=await world.account(1, 900)), 900)
    await world.switch(settings.RETENTION_TRIPS_DRY_RUN, False)
    await world.switch(settings.RETENTION_ACCOUNTS_DRY_RUN, False)
    await world.su.execute("UPDATE catalog.account_standin SET is_pilot = false")   # no pilot backup in this tick
    before = await world.fingerprint()
    out = await world.serve({"op": "tick"}, today=date(2026, 12, 29))
    modes = {j["kind"]: j["result"]["mode"] for j in out["jobs"] if j["kind"] in (TRIPS, ACCOUNTS)}
    assert modes == {TRIPS: "dry_run", ACCOUNTS: "dry_run"} and await world.fingerprint() == before

    report = {r["kind"]: r for r in (await world.serve({"op": "status"}))["retention"]}
    assert set(report) == {TRIPS, ACCOUNTS, "tp_retention_outbox_redact"}
    trips = report[TRIPS]
    assert trips["dry_run_switch"] is False and trips["windows"] == {"guest_trips": 90, "sent_trips": 180}
    assert {k: trips["last_run"][k] for k in ("status", "mode", "trigger", "candidates", "affected")} == {
        "status": "succeeded", "mode": "dry_run", "trigger": "schedule", "candidates": 2, "affected": 0}
    assert report[ACCOUNTS]["last_run"]["candidates"] == 3
    assert report["tp_retention_outbox_redact"]["dry_run_switch"] is None
