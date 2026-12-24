"""AA-1443 (GL-28): the synthetic marker from TripPlanner's own tenant view and the Dev-only synthetic traveller seed,
without a database (the real SQL runs in test_aa1443_traveller_erase_pg.py).

* ``tenant_target.markers`` reads ``is_pilot`` / ``is_synthetic`` from ``catalog.v_tenant_tripplanner_v1`` when the
  request view and the account view do not answer (the view this role is granted; CIS adds ``is_synthetic`` in the
  AA-1443 migration); before that column exists nothing changes (``None``).
* ``traveller_erase.guard`` with the real ``markers``: a synthetic tenant passes, a tenant not marked synthetic is
  ``not_synthetic``, the pilot ``pilot_refused``, an unreadable view ``tenant_markers_unknown``.
* ``tp_synthetic_traveller_seed``: payload checks, stable ids, the guards (prod, AA-hosted, pilot, not synthetic,
  unknown) and the idempotent writes over a fake connection.
All ids are invented constants."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from backend import config
from backend.jobs import handler, synthetic_traveller_seed as seed, tenant_target as tt, traveller_erase as te
from backend.jobs.queue import Job
from backend.jobs.runner import PermanentError

SYNTH = "e1443000-0000-4000-8000-0000000001e1"
REAL = "e1443000-0000-4000-8000-0000000001a1"
PILOT = "e1443000-0000-4000-8000-0000000001f1"
TRIP = "e1443000-0000-4000-8000-000000000171"
FULL = ["tenant_id", "slug", "is_pilot", "is_synthetic"]
BEFORE = ["tenant_id", "slug", "is_pilot"]                  # the view after CIS 560, before the AA-1443 column
MARKS = {SYNTH: (False, True), REAL: (False, False), PILOT: (True, False)}
DEV = {"ENVIRONMENT": "dev"}


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Conn:
    """The catalog views as ``views`` (relation -> readable columns) over the markers ``MARKS``; the subject's tenants as
    ``tenants``; the seed's INSERTs counted in ``existing`` (row ids already there) and ``events``."""

    def __init__(self, views=None, *, tenants=(SYNTH,), existing=(), events=False):
        self.views = {tt.SLUG_VIEW: FULL} if views is None else views
        self.tenants, self.existing, self.events = list(tenants), set(existing), events
        self.calls: list[tuple[str, tuple]] = []

    def transaction(self):
        return _Tx()

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        if sql == tt.COLUMNS_SQL:
            return [{"name": c} for c in self.views.get(args[0], [])]
        if sql == te.TENANTS_SQL:
            return [{"tenant_id": t} for t in self.tenants]
        if "WHERE is_pilot" in sql:
            return [{"tenant_id": t} for t, (pilot, _s) in MARKS.items() if pilot]
        raise AssertionError(sql)

    async def fetchrow(self, sql, *args):
        self.calls.append((sql, args))
        assert sql.startswith("SELECT bool_or(is_pilot)") and f"FROM {tt.SLUG_VIEW} " in sql, sql
        if args[0] not in MARKS:
            return {"is_pilot": None, "is_synthetic": None}
        pilot, synth = MARKS[args[0]]
        return {"is_pilot": pilot, "is_synthetic": synth}

    async def fetchval(self, sql, *args):
        self.calls.append((sql, args))
        if sql == tt.SLUG_SQL:
            return SYNTH if args[0] == "zz-quillon-synthetic" else None
        assert sql == seed.TRIP_HAS_EVENTS_SQL, sql
        return self.events

    async def execute(self, sql, *args):
        self.calls.append((sql, args))
        if sql.startswith("INSERT INTO tripplanner.trip_events"):
            return "INSERT 0 1"
        if sql.startswith("INSERT"):
            return "INSERT 0 0" if args[0] in self.existing else "INSERT 0 1"
        return "SELECT 1"

    def writes(self):
        return [s for s, _a in self.calls if s.startswith("INSERT")]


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

    monkeypatch.setattr(seed.tenant, "system_scope", scope)


# ── markers from the TripPlanner tenant view ────────────────────────────────────────────────────────────────────────


def test_the_tripplanner_view_is_the_last_marker_source():
    assert tt.MARKER_SOURCES == (tt.FEED_VIEW, tt.ACCOUNT_VIEW, tt.SLUG_VIEW)


@pytest.mark.parametrize(("tenant_id", "expected"), [
    (SYNTH, (False, True)),
    (REAL, (False, False)),
    (PILOT, (True, False)),
])
def test_markers_read_the_tripplanner_view(tenant_id, expected):
    got = asyncio.run(tt.markers(_Conn(), tenant_id))
    assert got == tt.Markers(*expected, tt.SLUG_VIEW)


@pytest.mark.parametrize("views", [{}, {tt.SLUG_VIEW: BEFORE}])
def test_markers_unknown_without_the_synthetic_column(views):
    assert asyncio.run(tt.markers(_Conn(views), SYNTH)) is None


def test_markers_unknown_for_a_tenant_without_a_row():
    assert asyncio.run(tt.markers(_Conn(), "e1443000-0000-4000-8000-0000000001b1")) is None


# ── the traveller erase guard with the real markers ─────────────────────────────────────────────────────────────────


def _guard(conn):
    subject = {"customer_ids": [], "account_ids": [], "trip_ids": [TRIP]}
    try:
        asyncio.run(te.guard(conn, subject, prod=False))
    except te.Refused as refused:
        return refused.code
    return None


@pytest.mark.parametrize(("conn", "code"), [
    (_Conn(tenants=[SYNTH]), None),
    (_Conn(tenants=[REAL]), "not_synthetic"),
    (_Conn(tenants=[PILOT]), "pilot_refused"),
    (_Conn({}, tenants=[SYNTH]), "tenant_markers_unknown"),
    (_Conn({tt.SLUG_VIEW: BEFORE}, tenants=[SYNTH]), "tenant_markers_unknown"),
])
def test_traveller_erase_guard_on_the_tripplanner_view(conn, code):
    assert _guard(conn) == code


# ── tp_synthetic_traveller_seed ─────────────────────────────────────────────────────────────────────────────────────


def _run(conn, payload, environ=DEV):
    return asyncio.run(seed.run(_Pool(conn), Job(id="j", kind=seed.KIND, payload=payload), environ=environ))


def test_registered_as_an_operator_kind():
    assert handler.HANDLERS[seed.KIND] is seed.run and handler.MAX_ATTEMPTS[seed.KIND] == 1
    assert seed.KIND not in handler.DAILY


@pytest.mark.parametrize(("payload", "message"), [
    ([], "must be an object"),
    ({"tenant_id": SYNTH, "seed_key": "drill", "name": "x"}, "unknown payload keys"),
    ({"tenant_id": SYNTH}, "seed_key"),
    ({"tenant_id": SYNTH, "seed_key": "Drill One"}, "seed_key"),
    ({"tenant_id": SYNTH, "seed_key": "x" * 41}, "seed_key"),
])
def test_payload_errors(payload, message):
    with pytest.raises(PermanentError, match=message):
        seed.validate_payload(payload)


def test_ids_are_stable_per_tenant_and_key():
    one = seed.ids(SYNTH, "drill")
    assert one == seed.ids(SYNTH, "drill") and len(set(one.values())) == 3
    assert one != seed.ids(SYNTH, "drill-2") and one != seed.ids(REAL, "drill")


def test_seed_writes_one_traveller_with_synthetic_values():
    conn = _Conn()
    result = _run(conn, {"tenant_id": SYNTH, "seed_key": "drill"})
    assert result["status"] == "ok", result
    assert result["created"] == {"tripplanner.customers": 1, "tripplanner.sessions": 1, "tripplanner.trip_drafts": 1,
                                 "tripplanner.trip_events": 2}
    made = seed.ids(SYNTH, "drill")
    assert {k: result[k] for k in made} == made and result["tenant_id"] == SYNTH
    inserts = [(s, a) for s, a in conn.calls if s.startswith("INSERT")]
    customer = next(a for s, a in inserts if "tripplanner.customers" in s)
    assert customer[1].startswith("SYNTHETIC ") and customer[2].endswith("@example.invalid")
    for s, a in inserts:
        if "tripplanner.customers" not in s:
            assert a[-1] == SYNTH, s                                     # every tenant row names the tenant
    notes = [json.loads(a[2])["note"] for s, a in inserts if "trip_events" in s]
    assert all(n.startswith("SYNTHETIC ") for n in notes)


def test_seed_again_creates_nothing_and_returns_the_same_ids():
    made = seed.ids(SYNTH, "drill")
    conn = _Conn(existing=made.values(), events=True)
    result = _run(conn, {"tenant_id": SYNTH, "seed_key": "drill"})
    assert result["status"] == "ok" and not any(result["created"].values())
    assert result["customer_id"] == made["customer_id"]
    assert not [s for s in conn.writes() if "trip_events" in s]


def test_seed_resolves_a_slug():
    result = _run(_Conn(), {"tenant_slug": "zz-quillon-synthetic", "seed_key": "drill"})
    assert result["status"] == "ok" and result["tenant_id"] == SYNTH


@pytest.mark.parametrize(("conn", "tenant_id", "environ", "code"), [
    (_Conn(), SYNTH, {"ENVIRONMENT": "prod"}, "prod_refused"),
    (_Conn(), SYNTH, {"ENVIRONMENT": " Production "}, "prod_refused"),
    (_Conn(), SYNTH, {}, "environment_refused"),
    (_Conn(), SYNTH, {"ENVIRONMENT": "  "}, "environment_refused"),
    (_Conn(), SYNTH, {"ENVIRONMENT": "prd"}, "environment_refused"),
    (_Conn(), SYNTH, {"ENVIRONMENT": "staging"}, "environment_refused"),
    (_Conn(), config.DEMO_TENANT_ID, DEV, "aa_hosted_refused"),
    (_Conn(), PILOT, DEV, "pilot_refused"),
    (_Conn(), REAL, DEV, "not_synthetic"),
    (_Conn({}), SYNTH, DEV, "tenant_markers_unknown"),
    (_Conn({tt.SLUG_VIEW: BEFORE}), SYNTH, DEV, "tenant_markers_unknown"),
])
def test_seed_refusals_write_nothing(conn, tenant_id, environ, code):
    result = _run(conn, {"tenant_id": tenant_id, "seed_key": "drill"}, environ)
    assert result == {"status": "refused", "error_code": code, "tenant_id": tenant_id, "attention": True}
    assert conn.writes() == []


def test_seed_refuses_an_unexpected_statement_status():
    with pytest.raises(RuntimeError, match="unexpected statement status"):
        seed._inserted("UPDATE 1")


@pytest.mark.parametrize("name", ["dev", " Dev ", "test", "local"])
def test_seed_runs_in_an_allowed_environment(name):
    result = _run(_Conn(), {"tenant_id": SYNTH, "seed_key": "drill"}, {"ENVIRONMENT": name})
    assert result["status"] == "ok"


def test_seed_refuses_without_an_environment(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    result = asyncio.run(seed.run(_Pool(_Conn()), Job(id="j", kind=seed.KIND,
                                                       payload={"tenant_id": SYNTH, "seed_key": "drill"})))
    assert result["error_code"] == "environment_refused"


def test_seed_reads_the_process_environment(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "prod")
    result = asyncio.run(seed.run(_Pool(_Conn()), Job(id="j", kind=seed.KIND,
                                                       payload={"tenant_id": SYNTH, "seed_key": "drill"})))
    assert result["error_code"] == "prod_refused"
