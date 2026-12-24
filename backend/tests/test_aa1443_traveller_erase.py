"""AA-1443 (GL-28): tp_traveller_erase without a database (the real SQL runs in test_aa1443_traveller_erase_pg.py).

Payload validation, the plan hash, the statements, the outbox rebuild per event, the guards, and the DRY RUN / apply /
verify flow over a fake connection. All ids are invented constants."""
from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager

import pytest

from backend.jobs import handler, traveller_erase as te
from backend.jobs.queue import Job
from backend.jobs.runner import PermanentError

CUSTOMER = "e1443000-0000-4000-8000-000000000c11"
TRIP = "e1443000-0000-4000-8000-000000000711"
PILOT = "e1443000-0000-4000-8000-0000000000f1"
SYNTH = "e1443000-0000-4000-8000-0000000000e1"
REAL = "e1443000-0000-4000-8000-0000000000a1"
ON = {"TENANT_ERASE_APPLY_ENABLED": "true"}
DIGEST = "d" * 32


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Conn:
    """Answers the plan reads with ``rows`` (0 once the apply ran), UPDATE / DELETE with their planned count (or
    ``touch``), the DRY RUN lookup with ``dry_run``, the tenant reads with ``tenants``."""

    def __init__(self, *, rows=1, dry_run="job-1", tenants=(SYNTH,), touch=None, trips=(TRIP,)):
        self.rows, self.dry_run, self.tenants, self.touch = rows, dry_run, list(tenants), touch
        self.trips = list(trips)
        self.applied = False
        self.calls: list[str] = []

    def transaction(self):
        return _Tx()

    async def fetchrow(self, sql, *args):
        self.calls.append(sql)
        assert sql.startswith("SELECT count(*)::int AS n"), sql
        return {"n": 0 if self.applied else self.rows, "digest": DIGEST}

    async def fetchval(self, sql, *args):
        self.calls.append(sql)
        if sql == te.RESOLVE_TRIPS_SQL:
            return self.trips
        assert sql == te.DRY_RUN_SQL, sql
        return self.dry_run

    async def fetch(self, sql, *args):
        self.calls.append(sql)
        if sql == te.OUTBOX_ROWS_SQL:
            return [{"id": 7, "event": "inquiry.submitted",
                     "payload": json.dumps({"customer": {"customer_id": CUSTOMER, "name": "Invented Name"}})}] * self.rows
        if sql == te.TENANTS_SQL:
            return [{"tenant_id": t} for t in self.tenants]
        return []

    async def execute(self, sql, *args):
        self.calls.append(sql)
        verb = sql.split()[0]
        if verb in ("DELETE", "UPDATE") or "UPDATE tripplanner.outbox" in sql:
            n = self.rows if self.touch is None else self.touch
            if sql.lstrip().startswith("UPDATE tripplanner.traveller_accounts"):
                self.applied = True
            return f"{'DELETE' if verb == 'DELETE' else 'UPDATE'} {n}"
        return "SELECT 1"


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


@pytest.fixture(autouse=True)
def _no_scope(monkeypatch):
    @asynccontextmanager
    async def scope(conn, *, op):
        yield

    monkeypatch.setattr(te.tenant, "system_scope", scope)


def _markers(monkeypatch, sources=("catalog.v_tenant_account_v1",), pilots=(), synthetic=(SYNTH,), unmarked=()):
    async def pilot_tenants(conn):
        return (list(sources) if sources is not None else None), list(pilots)

    async def markers(conn, tenant_id):
        if tenant_id in unmarked:
            return None
        return te.tenant_target.Markers(tenant_id in pilots, tenant_id in synthetic, "catalog.v_tenant_account_v1")

    monkeypatch.setattr(te.tenant_target, "pilot_tenants", pilot_tenants)
    monkeypatch.setattr(te.tenant_target, "markers", markers)


def _run(conn, payload, environ=None):
    env = ON if environ is None else environ
    return asyncio.run(te.run(_Pool(conn), Job(id="j", kind=te.KIND, payload=payload), environ=env))


@pytest.mark.parametrize(("payload", "message"), [
    ([], "must be an object"),
    ({"name": "x"}, "unknown payload keys"),
    ({}, "at least one"),
    ({"customer_ids": "x"}, "list of uuids"),
    ({"trip_ids": ["not-a-uuid"]}, "list of uuids"),
    ({"trip_ids": [TRIP], "dry_run": "no"}, "booleans"),
    ({"trip_ids": [TRIP], "verify": True, "dry_run": False}, "verify takes"),
    ({"trip_ids": [TRIP], "dry_run": False}, "expect_plan"),
])
def test_payload_is_validated_without_echoing_values(payload, message):
    with pytest.raises(PermanentError, match=message):
        te.validate_payload(payload)


def test_payload_modes_and_canonical_ids():
    v = te.validate_payload({"trip_ids": [TRIP.upper(), TRIP]})
    assert v["mode"] == "dry_run" and v["trip_ids"] == [TRIP] and v["customer_ids"] == []
    assert te.validate_payload({"trip_ids": [TRIP], "verify": True})["mode"] == "verify"
    assert te.validate_payload({"trip_ids": [TRIP], "dry_run": False, "expect_plan": "a" * 64})["mode"] == "apply"


def test_plan_hash_binds_the_subject_and_ignores_order():
    subject = te.validate_payload({"customer_ids": [CUSTOMER]})
    t = [{"table": "a", "action": "delete", "rows": 1, "digest": DIGEST}, {"table": "b", "action": "redact",
                                                                           "rows": 0, "digest": DIGEST}]
    lines = sorted(f"{x['table']}|{x['action']}|{x['rows']}|{x['digest']}" for x in t)
    expected = hashlib.sha256("\n".join([f"{te.CONTRACT}|{CUSTOMER}|||{TRIP}", *lines]).encode()).hexdigest()
    resolved = {**subject, "trips": [TRIP]}
    assert te.plan_hash(resolved, t) == expected == te.plan_hash(resolved, list(reversed(t)))
    assert te.plan_hash(te.validate_payload({"trip_ids": [CUSTOMER]}), t) != expected
    # the resolved trip set is bound into the hash: a session trip that appears or goes changes the plan
    assert te.plan_hash({**subject, "trips": []}, t) != expected


def test_statements_follow_the_foreign_keys_and_read_the_subject_row():
    assert [s[0] for s in te.STEPS] == ["tripplanner.trip_events", "tripplanner.trip_drafts", "tripplanner.outbox",
                                        "tripplanner.sessions", "tripplanner.customers",
                                        "tripplanner.traveller_accounts"]
    assert te.statement("tripplanner.sessions", "delete", "x").startswith("DELETE FROM tripplanner.sessions USING (")
    assert "sub = 'erased:' || id::text" in te.statement("tripplanner.traveller_accounts", "anonymise", "x")
    with pytest.raises(ValueError):
        te.statement("tripplanner.outbox", "redact", "x")
    assert "''" in te.digest_sql("t", "true", None) and "AT TIME ZONE 'UTC'" in te.digest_sql("t", "true", "updated_at")


def test_outbox_rows_keep_ids_only():
    inquiry = te.rebuilt("inquiry.submitted", {"customer": {"customer_id": CUSTOMER, "name": "N", "email": "e"}})
    assert inquiry["customer"]["customer_id"] == CUSTOMER and inquiry["customer"]["name"] is None
    assert te.rebuilt("inquiry.submitted", "not an object") == {"redacted": True}
    lead = te.rebuilt("lead.submitted", {"lead_id": "L1", "traveller": {"name": "N"}})
    assert lead == {"lead_id": "L1", "redacted": True}
    assert te.rebuilt("ai.allowance_used", {"x": 1}) == {"redacted": True}


def test_the_kind_is_registered_for_operator_runs_only():
    assert handler.HANDLERS[te.KIND] is te.run and handler.MAX_ATTEMPTS[te.KIND] == 1
    assert te.KIND not in handler.DAILY


def test_dry_run_counts_and_changes_nothing():
    conn = _Conn()
    result = _run(conn, {"customer_ids": [CUSTOMER]})
    assert result["status"] == "ok" and result["rows"] == 6 and te.PLAN_RE.match(result["plan_hash"])
    assert not [c for c in conn.calls if c.split()[0] in ("DELETE", "UPDATE")]


def test_apply_runs_the_planned_statements_and_records_before_after(monkeypatch):
    _markers(monkeypatch)
    plan = _run(_Conn(), {"customer_ids": [CUSTOMER]})["plan_hash"]
    conn = _Conn()
    result = _run(conn, {"customer_ids": [CUSTOMER], "dry_run": False, "expect_plan": plan})
    assert result["status"] == "ok", result
    assert all(t["rows"] == 1 and t["rows_after"] == 0 for t in result["tables"])


@pytest.mark.parametrize(("conn", "markers", "environ", "code"), [
    (_Conn(), {}, {"ENVIRONMENT": "prod"}, "apply_disabled"),
    (_Conn(), {}, {}, "apply_disabled"),
    (_Conn(), {}, {"TENANT_ERASE_APPLY_ENABLED": "yes"}, "apply_disabled"),
    (_Conn(dry_run=None), {}, {**ON, "ENVIRONMENT": "prod"}, "dry_run_missing"),
    (_Conn(), {}, {**ON, "ENVIRONMENT": "prod"}, "plan_changed"),
    (_Conn(), {"sources": None}, ON, "tenant_markers_unknown"),
    (_Conn(tenants=[PILOT]), {"pilots": [PILOT]}, ON, "pilot_refused"),
    (_Conn(tenants=[REAL]), {}, ON, "not_synthetic"),
    (_Conn(tenants=[SYNTH, REAL]), {}, ON, "not_synthetic"),
    (_Conn(tenants=[]), {}, ON, "not_synthetic"),
    (_Conn(tenants=[SYNTH, None]), {}, ON, "tenant_markers_unknown"),
    (_Conn(tenants=[REAL]), {"unmarked": [REAL]}, ON, "tenant_markers_unknown"),
])
def test_apply_refusals_change_nothing(monkeypatch, conn, markers, environ, code):
    _markers(monkeypatch, **markers)
    result = _run(conn, {"trip_ids": [TRIP], "dry_run": False, "expect_plan": "f" * 64}, environ)
    assert result["status"] == "refused" and result["error_code"] == code and result["attention"] is True
    assert not [c for c in conn.calls if c.split()[0] in ("DELETE", "UPDATE")]


def test_apply_rolls_back_when_a_statement_touches_other_rows(monkeypatch):
    _markers(monkeypatch)
    plan = _run(_Conn(), {"trip_ids": [TRIP]})["plan_hash"]
    with pytest.raises(RuntimeError, match="touched 3 rows, planned 1"):
        _run(_Conn(touch=3), {"trip_ids": [TRIP], "dry_run": False, "expect_plan": plan})


def test_apply_switch_is_the_tenant_erasure_switch_of_the_deployment():
    from backend.jobs import tenant_erase

    assert te.APPLY_FLAG == tenant_erase.APPLY_FLAG
    assert te.apply_enabled(ON) and te.apply_enabled({te.APPLY_FLAG: " TRUE "}) and not te.apply_enabled({})


def test_trip_set_is_resolved_once_before_the_first_write(monkeypatch):
    _markers(monkeypatch)
    plan = _run(_Conn(), {"customer_ids": [CUSTOMER]})["plan_hash"]
    conn = _Conn()
    result = _run(conn, {"customer_ids": [CUSTOMER], "dry_run": False, "expect_plan": plan})
    assert result["status"] == "ok" and result["trips_resolved"] == [TRIP]
    writes = [i for i, c in enumerate(conn.calls) if c.split()[0] in ("DELETE", "UPDATE")]
    resolves = [i for i, c in enumerate(conn.calls) if c == te.RESOLVE_TRIPS_SQL]
    assert resolves == [resolves[0]] and resolves[0] < writes[0]
    # every statement reads the fixed set ($3), never the session trips again
    assert all("trip_events e WHERE" not in sql for _t, _a, sql, _v in te.STEPS)
    assert "aggregate_id = ANY (p.trips)" in te.OUTBOX_ROWS_SQL


def test_verify_ok_only_when_nothing_is_left():
    assert _run(_Conn(rows=0), {"trip_ids": [TRIP], "verify": True})["status"] == "ok"
    left = _run(_Conn(rows=1), {"trip_ids": [TRIP], "verify": True})
    assert left["status"] == "refused" and left["error_code"] == "census_not_zero"
