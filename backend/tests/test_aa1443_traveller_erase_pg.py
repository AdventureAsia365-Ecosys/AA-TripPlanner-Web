"""AA-1443 (GL-28) integration — tp_traveller_erase on a real Postgres, as the runtime role ``tripplanner`` through
the jobs Lambda's own ``handler.serve``.

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`` (a SUPERUSER DSN of a throwaway
LOCAL Postgres with pgvector). The database is the tp-031 replay with its invented TARGET and OTHER rows
(``migrations/tests/test_tp031_pg.erasure_database``); each test adds one invented traveller (a customer, a sign-in
account, a session in OTHER with a draft, two events and a hand-off outbox row) and a stand-in of the CIS account view
``catalog.v_tenant_account_v1`` (a table behind a view, SELECT to tripplanner).

Checks: a DRY RUN counts the traveller's rows and changes nothing; an apply with the switch off, without that DRY
RUN's hash, outside prod without a marker view, touching the pilot tenant or a tenant not marked synthetic is refused
and changes nothing; the apply deletes the events,
drafts, session and customer, rebuilds the outbox payload (no name or e-mail, the row kept) and anonymises the account,
while every other row stays; a verification then finds nothing; a trip-only run deletes the trip and keeps its session;
a by-account run redacts a lead outbox row matched only through a session trip (the trip set is fixed before the
events and drafts are deleted).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest

asyncpg = pytest.importorskip("asyncpg")

from backend.jobs import handler, synthetic_traveller_seed, traveller_erase  # noqa: E402

MIGRATION_TESTS = Path(__file__).resolve().parents[2] / "migrations" / "tests"
OTHER = "b8b8b8b8-0000-4000-8000-0000000000e2"      # the invented tenants of test_tp030_pg.py
TARGET = "a7a7a7a7-0000-4000-8000-0000000000e1"
CUSTOMER = "e1443000-0000-4000-8000-000000000c01"
ACCOUNT = "e1443000-0000-4000-8000-000000000a01"
SESSION = "e1443000-0000-4000-8000-000000000501"
TRIP = "e1443000-0000-4000-8000-000000000701"
ON = {"TENANT_ERASE_APPLY_ENABLED": "true"}
DEV = {"ENVIRONMENT": "dev", **ON}
PROD = {"ENVIRONMENT": "prod", **ON}
TABLES = ("sessions", "trip_drafts", "trip_events", "outbox", "customers", "traveller_accounts")
ACCOUNT_STANDIN = """
CREATE SCHEMA IF NOT EXISTS catalog;
CREATE TABLE catalog.account_standin (tenant_id uuid, is_pilot boolean, is_synthetic boolean);
CREATE VIEW catalog.v_tenant_account_v1 AS SELECT tenant_id, is_pilot, is_synthetic FROM catalog.account_standin;
GRANT USAGE ON SCHEMA catalog TO tripplanner;
GRANT SELECT ON catalog.v_tenant_account_v1 TO tripplanner;
"""


def _replay():
    if str(MIGRATION_TESTS) not in sys.path:
        sys.path.insert(0, str(MIGRATION_TESTS))
    import test_tp025_pg as replay  # noqa: E402  (the drop helper)
    import test_tp031_pg as tp031  # noqa: E402  (the tp-031 database)
    return replay, tp031


@pytest.fixture(scope="module")
def pg_dsn(request):
    dsn = request.config.getoption("--pg-dsn")
    if not dsn:
        pytest.skip("integration: pass --pg-dsn with a superuser DSN of a throwaway local Postgres")
    host = urlparse(dsn).hostname or "localhost"
    if host not in ("localhost", "127.0.0.1", "::1"):
        pytest.skip(f"integration tests only run against a local Postgres, not {host}")
    return dsn


@pytest.fixture
def db(pg_dsn):
    replay, tp031 = _replay()
    ctx, error = tp031.erasure_database(pg_dsn)
    try:
        assert error is None, error
        yield ctx
    finally:
        replay._drop(pg_dsn, ctx["name"])


@pytest.fixture
async def env(db):
    su = await asyncpg.connect(db["su_dsn"])
    pool = await asyncpg.create_pool(db["tp_dsn"], min_size=1, max_size=1)
    await su.execute("INSERT INTO tripplanner.customers (id, name, email, created_at, contact_consent) "
                     "VALUES ($1::uuid, 'Wren Abernathy', 'wren@example.test', now(), true)", CUSTOMER)
    await su.execute("INSERT INTO tripplanner.traveller_accounts (id, iss, sub) VALUES ($1::uuid, "
                     "'https://issuer.example.test', 'invented-sub-1443')", ACCOUNT)
    await su.execute("INSERT INTO tripplanner.sessions (id, tenant_id, customer_id, account_id) "
                     "VALUES ($1::uuid, $2::uuid, $3::uuid, $4::uuid)", SESSION, OTHER, CUSTOMER, ACCOUNT)
    await su.execute("INSERT INTO tripplanner.trip_drafts (id, session_id, tenant_id, itinerary) VALUES "
                     "($1::uuid, $2::uuid, $3::uuid, '{\"days\": [{\"day\": 1, \"name\": \"Saltmarsh Cove\"}]}')",
                     TRIP, SESSION, OTHER)
    for _ in range(2):
        await su.execute("INSERT INTO tripplanner.trip_events (trip_id, session_id, event_type, payload, tenant_id) "
                         "VALUES ($1::uuid, $2::uuid, 'add_day', '{}', $3::uuid)", TRIP, SESSION, OTHER)
    payload = {"contract": "inquiry.submitted", "version": "1.4", "trip_id": TRIP,
               "customer": {"customer_id": CUSTOMER, "name": "Wren Abernathy", "email": "wren@example.test"}}
    await su.execute("INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload, "
                     "tenant_id) VALUES ('inquiry.submitted', 1, 'it-1443-handoff', $1::uuid, $2::jsonb, $3::uuid)",
                     TRIP, json.dumps(payload), OTHER)
    try:
        yield {"su": su, "pool": pool}
    finally:
        await pool.close()
        await su.close()


async def _markers(su, pilot: str | None, synthetic: bool = True) -> None:
    await su.execute(ACCOUNT_STANDIN)
    for t in (TARGET, OTHER):
        await su.execute("INSERT INTO catalog.account_standin VALUES ($1::uuid, $2, $3)", t, t == pilot, synthetic)


async def _enqueue(env, payload, monkeypatch, environ):
    monkeypatch.setattr(traveller_erase.os, "environ", environ)
    out = await handler.serve({"op": "enqueue", "kind": traveller_erase.KIND, "payload": payload},
                              pool=env["pool"], worker="test-worker", time_left=lambda: 600.0)
    assert len(out["jobs"]) == 1, out
    return out["jobs"][0]


async def _fingerprint(su) -> str:
    """Every row of the six tables (as the superuser, which bypasses row security)."""
    parts = []
    for t in TABLES:
        parts.append(await su.fetchval(f"SELECT coalesce(string_agg(md5(x::text), ',' ORDER BY x.id), '') AS f "
                                       f"FROM tripplanner.{t} x"))
    return "|".join(parts)


async def _rows_of_others(su) -> str:
    return "|".join([
        await su.fetchval(f"SELECT coalesce(string_agg(md5(x::text), ',' ORDER BY x.id), '') AS f FROM tripplanner.{t} x "
                          f"WHERE {where}")
        for t, where in (("sessions", f"id <> '{SESSION}'"), ("trip_drafts", f"id <> '{TRIP}'"),
                         ("trip_events", f"trip_id <> '{TRIP}'"), ("outbox", f"aggregate_id <> '{TRIP}'"),
                         ("customers", f"id <> '{CUSTOMER}'"))
    ])


SUBJECT = {"customer_ids": [CUSTOMER], "account_ids": [ACCOUNT]}


async def test_dry_run_apply_verify_erase_only_the_traveller(env, monkeypatch):
    su = env["su"]
    before, others = await _fingerprint(su), await _rows_of_others(su)
    dry = await _enqueue(env, SUBJECT, monkeypatch, DEV)
    assert dry["status"] == "succeeded", dry
    result = dry["result"]
    assert result["status"] == "ok" and result["mode"] == "dry_run"
    assert {t["table"]: t["rows"] for t in result["tables"]} == {
        "tripplanner.trip_events": 2, "tripplanner.trip_drafts": 1, "tripplanner.outbox": 1,
        "tripplanner.sessions": 1, "tripplanner.customers": 1, "tripplanner.traveller_accounts": 1}
    assert await _fingerprint(su) == before  # a DRY RUN changes nothing

    off = await _enqueue(env, {**SUBJECT, "dry_run": False, "expect_plan": result["plan_hash"]}, monkeypatch,
                         {"ENVIRONMENT": "prod"})
    assert off["result"]["error_code"] == "apply_disabled"  # the deployment's erasure apply switch is off
    stale = await _enqueue(env, {**SUBJECT, "dry_run": False, "expect_plan": "e" * 64}, monkeypatch, PROD)
    assert stale["result"]["error_code"] == "dry_run_missing"
    unknown = await _enqueue(env, {**SUBJECT, "dry_run": False, "expect_plan": result["plan_hash"]}, monkeypatch, DEV)
    assert unknown["result"]["error_code"] == "tenant_markers_unknown"  # outside prod: who is the pilot?
    await _markers(su, pilot=OTHER)
    pilot = await _enqueue(env, {**SUBJECT, "dry_run": False, "expect_plan": result["plan_hash"]}, monkeypatch, DEV)
    assert pilot["result"]["status"] == "refused" and pilot["result"]["error_code"] == "pilot_refused"
    assert pilot["result"]["attention"] is True
    assert await _fingerprint(su) == before

    await su.execute("UPDATE catalog.account_standin SET is_pilot = false, is_synthetic = false")
    real = await _enqueue(env, {**SUBJECT, "dry_run": False, "expect_plan": result["plan_hash"]}, monkeypatch, DEV)
    assert real["result"]["error_code"] == "not_synthetic"  # outside prod only a synthetic tenant's rows
    assert await _fingerprint(su) == before

    await su.execute("UPDATE catalog.account_standin SET is_synthetic = true")
    done = await _enqueue(env, {**SUBJECT, "dry_run": False, "expect_plan": result["plan_hash"]}, monkeypatch, DEV)
    assert done["status"] == "succeeded" and done["result"]["status"] == "ok", done
    assert all(t["rows_after"] == 0 for t in done["result"]["tables"])
    for t, where in (("sessions", "id"), ("trip_drafts", "id"), ("customers", "id")):
        key = {"sessions": SESSION, "trip_drafts": TRIP, "customers": CUSTOMER}[t]
        assert await su.fetchval(f"SELECT count(*) FROM tripplanner.{t} WHERE {where} = $1::uuid", key) == 0
    assert await su.fetchval("SELECT count(*) FROM tripplanner.trip_events WHERE trip_id = $1::uuid", TRIP) == 0
    row = await su.fetchrow("SELECT payload::text AS payload, redacted_at FROM tripplanner.outbox "
                            "WHERE aggregate_id = $1::uuid", TRIP)
    kept = json.loads(row["payload"])
    assert row["redacted_at"] is not None and kept["customer"]["name"] is None and kept["customer"]["email"] is None
    assert await su.fetchval("SELECT sub FROM tripplanner.traveller_accounts WHERE id = $1::uuid", ACCOUNT) == \
        f"erased:{ACCOUNT}"
    assert await _rows_of_others(su) == others  # every other row stays

    checked = await _enqueue(env, {**SUBJECT, "verify": True}, monkeypatch, DEV)
    assert checked["result"]["status"] == "ok" and checked["result"]["rows_left"] == 0


async def test_a_trip_only_run_keeps_the_session(env, monkeypatch):
    su = env["su"]
    dry = await _enqueue(env, {"trip_ids": [TRIP]}, monkeypatch, PROD)
    rows = {t["table"]: t["rows"] for t in dry["result"]["tables"]}
    assert rows["tripplanner.trip_drafts"] == 1 and rows["tripplanner.trip_events"] == 2
    assert rows["tripplanner.sessions"] == 0 and rows["tripplanner.customers"] == 0
    done = await _enqueue(env, {"trip_ids": [TRIP], "dry_run": False, "expect_plan": dry["result"]["plan_hash"]},
                          monkeypatch, PROD)
    assert done["result"]["status"] == "ok", done
    assert await su.fetchval("SELECT count(*) FROM tripplanner.trip_drafts WHERE id = $1::uuid", TRIP) == 0
    assert await su.fetchval("SELECT count(*) FROM tripplanner.sessions WHERE id = $1::uuid", SESSION) == 1
    assert await su.fetchval("SELECT count(*) FROM tripplanner.customers WHERE id = $1::uuid", CUSTOMER) == 1


async def test_a_lead_row_of_a_session_trip_is_redacted_by_account(env, monkeypatch):
    """The lead payload names no customer id, so only the trip matches it; an account-only run must still redact it
    after deleting the trip's events and draft (the trip set is resolved before the first write)."""
    su = env["su"]
    lead = {"lead_id": "e1443000-0000-4000-8000-0000000001e1", "trip_id": TRIP,
            "traveller": {"name": "Wren Abernathy", "email": "wren@example.test"}}
    await su.execute("INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload, "
                     "tenant_id, delivery_channel) VALUES ('lead.submitted', 1, 'it-1443-lead', $1::uuid, $2::jsonb, $3::uuid, "
                     "'crm')",
                     TRIP, json.dumps(lead), OTHER)
    await _markers(su, pilot=None)
    subject = {"account_ids": [ACCOUNT]}
    dry = await _enqueue(env, subject, monkeypatch, DEV)
    assert dry["result"]["trips_resolved"] == [TRIP]
    rows = {t["table"]: t["rows"] for t in dry["result"]["tables"]}
    assert rows["tripplanner.outbox"] == 2 and rows["tripplanner.trip_events"] == 2 and rows["tripplanner.sessions"] == 1
    done = await _enqueue(env, {**subject, "dry_run": False, "expect_plan": dry["result"]["plan_hash"]},
                          monkeypatch, DEV)
    assert done["status"] == "succeeded" and done["result"]["status"] == "ok", done
    assert await su.fetchval("SELECT count(*) FROM tripplanner.outbox WHERE aggregate_id = $1::uuid "
                             "AND redacted_at IS NULL", TRIP) == 0
    kept = json.loads(await su.fetchval("SELECT payload::text FROM tripplanner.outbox WHERE idempotency_key = "
                                        "'it-1443-lead'"))
    assert "traveller" not in kept and kept["redacted"] is True
    # the customer was not given: it stays (an account-only run), its session is gone
    assert await su.fetchval("SELECT count(*) FROM tripplanner.customers WHERE id = $1::uuid", CUSTOMER) == 1
    assert await su.fetchval("SELECT count(*) FROM tripplanner.sessions WHERE id = $1::uuid", SESSION) == 0


# AA-1443 follow-up: the markers come from TripPlanner's own tenant view (CIS adds is_synthetic to it; the account view
# is Booking's only), and the Dev drill's subject is made by tp_synthetic_traveller_seed.
TP_VIEW_STANDIN = """
CREATE SCHEMA IF NOT EXISTS catalog;
CREATE TABLE catalog.tp_standin (tenant_id uuid, slug text, is_pilot boolean, is_synthetic boolean);
CREATE VIEW catalog.v_tenant_tripplanner_v1 AS SELECT tenant_id, slug, is_pilot, is_synthetic FROM catalog.tp_standin;
GRANT USAGE ON SCHEMA catalog TO tripplanner;
GRANT SELECT ON catalog.v_tenant_tripplanner_v1 TO tripplanner;
"""


async def _serve(env, kind, payload, monkeypatch, environ):
    monkeypatch.setattr(traveller_erase.os, "environ", environ)
    monkeypatch.setattr(synthetic_traveller_seed.os, "environ", environ)
    out = await handler.serve({"op": "enqueue", "kind": kind, "payload": payload},
                              pool=env["pool"], worker="test-worker", time_left=lambda: 600.0)
    assert len(out["jobs"]) == 1, out
    return out["jobs"][0]


async def test_seeded_traveller_of_a_synthetic_tenant_is_erased_through_the_tripplanner_view(env, monkeypatch):
    su = env["su"]
    await su.execute(TP_VIEW_STANDIN)
    await su.execute("INSERT INTO catalog.tp_standin VALUES ($1::uuid, 'zz-target-synthetic', false, false), "
                     "($2::uuid, 'zz-other-synthetic', false, true)", TARGET, OTHER)
    seed_payload = {"tenant_slug": "zz-other-synthetic", "seed_key": "gl28-drill"}
    refused = await _serve(env, synthetic_traveller_seed.KIND, {"tenant_id": TARGET, "seed_key": "gl28-drill"},
                           monkeypatch, DEV)
    assert refused["result"]["error_code"] == "not_synthetic"
    in_prod = await _serve(env, synthetic_traveller_seed.KIND, seed_payload, monkeypatch, PROD)
    assert in_prod["result"]["error_code"] == "prod_refused"

    first = await _serve(env, synthetic_traveller_seed.KIND, seed_payload, monkeypatch, DEV)
    made = first["result"]
    assert first["status"] == "succeeded" and made["status"] == "ok", first
    assert made["tenant_id"] == OTHER and sum(made["created"].values()) == 5
    again = await _serve(env, synthetic_traveller_seed.KIND, seed_payload, monkeypatch, DEV)
    assert again["result"]["customer_id"] == made["customer_id"] and not any(again["result"]["created"].values())
    assert await su.fetchval("SELECT count(*) FROM tripplanner.trip_events WHERE trip_id = $1::uuid",
                             made["trip_id"]) == 2
    assert await su.fetchval("SELECT tenant_id::text FROM tripplanner.sessions WHERE id = $1::uuid",
                             made["session_id"]) == OTHER

    subject = {"customer_ids": [made["customer_id"]]}
    dry = await _serve(env, traveller_erase.KIND, subject, monkeypatch, DEV)
    rows = {t["table"]: t["rows"] for t in dry["result"]["tables"]}
    assert rows["tripplanner.customers"] == 1 and rows["tripplanner.sessions"] == 1
    assert rows["tripplanner.trip_drafts"] == 1 and rows["tripplanner.trip_events"] == 2
    apply = {**subject, "dry_run": False, "expect_plan": dry["result"]["plan_hash"]}
    await su.execute("UPDATE catalog.tp_standin SET is_pilot = true WHERE tenant_id = $1::uuid", OTHER)
    pilot = await _serve(env, traveller_erase.KIND, apply, monkeypatch, DEV)
    assert pilot["result"]["error_code"] == "pilot_refused"
    await su.execute("UPDATE catalog.tp_standin SET is_pilot = false WHERE tenant_id = $1::uuid", OTHER)
    done = await _serve(env, traveller_erase.KIND, apply, monkeypatch, DEV)
    assert done["result"]["status"] == "ok", done
    checked = await _serve(env, traveller_erase.KIND, {**subject, "trip_ids": done["result"]["trips_resolved"],
                                                       "verify": True}, monkeypatch, DEV)
    assert checked["result"]["status"] == "ok" and checked["result"]["rows_left"] == 0
