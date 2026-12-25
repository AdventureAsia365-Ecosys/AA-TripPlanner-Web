"""AA-1038 R5 slice 3 integration — lead.submitted.v1 end to end on the tp-028 replay, as the runtime role.

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`` (a SUPERUSER DSN of a throwaway
LOCAL Postgres). The database is the tp-025 replay of ``migrations/tests/test_tp025_pg.py`` plus tp-026 … tp-028 (FORCE
row-level security, ``test_tp028_pg.forced_database``; the daily run goes through the jobs Lambda's system scope), with stand-ins
for the CIS contract views ``catalog.v_tenant_tripplanner_v1`` (CIS 379 + 390 columns, ``CIS_390_COLUMNS`` copied from
the CIS test) and ``catalog.v_tenant_ai_budget_v1``, granted to ``tripplanner`` as CIS grants them.

Two synthetic agencies: A routes leads to its CRM, B to a webhook; C has no route. Checks: A's send stores one pending
CRM lead with A's tenant and contract shape, and a double click answers the same hand-off; the CRM pull of A lists it,
the pull of B never does; B's ack of A's lead is a 404; A's ack redacts it (ids only) and a second ack is "already";
B's send is delivered to the (fake) webhook at once and redacted; C's send is refused and stores nothing; the bare path
keeps the demo answer; the daily run ends the hold of an old pending lead; two concurrent sends of one agency on two
connections never pass its daily cap (the per-tenant advisory lock). Invented names only.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import jsonschema
import pytest

asyncpg = pytest.importorskip("asyncpg")

MIGRATION_TESTS = Path(__file__).resolve().parents[2] / "migrations" / "tests"
if str(MIGRATION_TESTS) not in sys.path:
    sys.path.insert(0, str(MIGRATION_TESTS))

import test_tp025_pg as replay  # noqa: E402
import test_tp028_pg as forced  # noqa: E402

from backend import config  # noqa: E402
from backend.assembly import handler, leads  # noqa: E402
from backend.jobs import lead_deliver  # noqa: E402
from backend.jobs.queue import Job  # noqa: E402
from backend.shared import ratelimit  # noqa: E402
from backend.shared import tenant_assertion as ta  # noqa: E402

DEMO = config.DEMO_TENANT_ID
AGENCY_A = "4b1d7e57-0000-4000-8000-0000000001a1"
AGENCY_B = "4b1d7e57-0000-4000-8000-0000000001b2"
AGENCY_C = "4b1d7e57-0000-4000-8000-0000000001c3"
AGENCY_D = "4b1d7e57-0000-4000-8000-0000000001d4"   # AA-1160: crm.core, no CRM agency yet, an e-mail fallback
AGENCY_E = "4b1d7e57-0000-4000-8000-0000000001e5"   # AA-1160: crm.core, a CRM agency later locked, an e-mail fallback
SCHEMA = json.loads((Path(__file__).parent / "contracts" / "lead.submitted.v1.json").read_text())
# Copied verbatim from AA-CIS-App tests/integration/test_aa1038_migration_390.py (COLUMNS, BUDGET_COLUMNS), then the
# CIS 474 columns this stand-in needs (AA-1160: the fallback route; the 429 / 438 columns are not read by the lead path,
# so they are left out of the stand-in).
CIS_390_COLUMNS = (
    "tenant_id uuid, slug text, name text, kind text, account_status text, in_service boolean, served boolean, "
    "tp_launcher boolean, tp_branding boolean, theme jsonb, locale text, crm_core boolean, lead_channel text, "
    "lead_webhook_url text, lead_email text, fallback_channel text, fallback_webhook_url text, fallback_email text"
)
# AA-1116: the CIS 438 column list (BUDGET_COLUMNS of AA-CIS-App tests/integration/test_aa1116_migration_438.py), the
# columns backend/shared/tenant_budget.py BUDGET_SQL reads.
CIS_390_BUDGET = ("tenant_id uuid, budget_source text, monthly_usd numeric, month_spent_usd numeric(14,6), "
                  "month_calls integer, alert_pct integer, approval_pct integer, hard_stop boolean")
VIEW_STANDIN = f"""
CREATE SCHEMA IF NOT EXISTS catalog;
CREATE TABLE catalog.zz_tenant_rows ({CIS_390_COLUMNS});
INSERT INTO catalog.zz_tenant_rows VALUES
 ('{DEMO}', 'aa-tripplanner', 'Adventure Asia TripPlanner demo', 'demo', 'active', true, true, true, false, '{{}}',
  'en', false, 'none', NULL, NULL, 'none', NULL, NULL),
 ('{AGENCY_A}', 'quillmere-voyages', 'Quillmere Voyages', 'agency', 'active', true, true, true, false, '{{}}', 'en',
  true, 'crm', NULL, NULL, 'none', NULL, NULL),
 ('{AGENCY_B}', 'ottervale-journeys', 'Ottervale Journeys', 'agency', 'active', true, true, true, false, '{{}}', 'en',
  false, 'webhook', 'https://ottervale.example.invalid/hooks/leads', NULL, 'webhook',
  'https://ottervale.example.invalid/hooks/leads', NULL),
 ('{AGENCY_C}', 'saltmarsh-routes', 'Saltmarsh Routes', 'agency', 'active', true, true, true, false, '{{}}', 'en',
  false, 'none', NULL, NULL, 'none', NULL, NULL),
 ('{AGENCY_D}', 'brackenford-trails', 'Brackenford Trails', 'agency', 'active', true, true, true, false, '{{}}', 'vi',
  true, 'crm', NULL, NULL, 'email', NULL, 'desk@brackenford.example.invalid'),
 ('{AGENCY_E}', 'larkhollow-escapes', 'Larkhollow Escapes', 'agency', 'active', true, true, true, false, '{{}}', 'en',
  true, 'crm', NULL, NULL, 'email', NULL, 'desk@larkhollow.example.invalid');
CREATE VIEW catalog.v_tenant_tripplanner_v1 WITH (security_barrier = true) AS SELECT * FROM catalog.zz_tenant_rows;
CREATE TABLE catalog.zz_budget_rows ({CIS_390_BUDGET});
CREATE VIEW catalog.v_tenant_ai_budget_v1 WITH (security_barrier = true) AS SELECT * FROM catalog.zz_budget_rows;
GRANT USAGE ON SCHEMA catalog TO tripplanner;
GRANT SELECT ON catalog.v_tenant_tripplanner_v1, catalog.v_tenant_ai_budget_v1 TO tripplanner;
"""
EDGE = "-".join(["aa1038", "leads", "edge"])
FORM = {"traveller": {"name": "Ada Fernwick", "email": "ada@example.invalid"}, "party": {"adults": 2},
        "consent": {"contact": True}}


@pytest.fixture(scope="module")
def pg_dsn(request):
    dsn = request.config.getoption("--pg-dsn")
    if not dsn:
        pytest.skip("integration: pass --pg-dsn with a superuser DSN of a throwaway local Postgres")
    host = urlparse(dsn).hostname or "localhost"
    if host not in ("localhost", "127.0.0.1", "::1"):
        pytest.skip(f"integration tests only run against a local Postgres, not {host}")
    return dsn


@pytest.fixture(scope="module")
def db(pg_dsn):
    ctx, error = forced.forced_database(pg_dsn, extra_sql=VIEW_STANDIN)
    try:
        assert error is None, error
        yield ctx
    finally:
        replay._drop(pg_dsn, ctx["name"])


@pytest.fixture
async def tp_conn(db):
    conn = await asyncpg.connect(db["tp_dsn"])
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(config, "TRIPPLANNER_API_KEY", EDGE)
    monkeypatch.setattr(config, "DEFAULT_TENANT_ID", DEMO)
    monkeypatch.setattr(config, "ADVISOR_HANDOFF_DEMO", True)
    monkeypatch.setattr(config, "TP_LEAD_WEBHOOK_KEY", "synthetic-master")
    monkeypatch.setattr(config, "LEAD_CRM_PULL_ENABLED", True)


def _acquire(conn):
    @asynccontextmanager
    async def acquire():
        yield conn

    return acquire


def _header(tenant_id: str, slug: str) -> dict[str, str]:
    return {config.TENANT_ASSERTION_HEADER: ta.sign(ta.derive_key(EDGE), tenant_id, slug)}


async def _request(conn, method, path, body=None, token=None, headers=None):
    picked = handler.tenant_assertion_answer(headers or {})
    assert "response" not in picked
    out = await handler.serve(method, path, body or {}, guest_token=token, acquire=_acquire(conn), **picked["tenant"])
    return out["statusCode"], json.loads(out["body"])


async def _trip(conn, headers):
    session, trip, token = str(uuid.uuid4()), str(uuid.uuid4()), secrets.token_urlsafe(32)
    status, body = await _request(conn, "POST", f"/trip/{trip}/days", {"session_id": session, "kind": "free_day"},
                                  token, headers)
    assert status == 200, body
    return session, trip, token


async def _crm(conn, method, path, body=None):
    async def verify(_a):
        return "crm-client"
    out = await handler.serve_m2m(method, path, body or {}, "Bearer synthetic", acquire=_acquire(conn), verify=verify)
    return out["statusCode"], json.loads(out["body"])


async def _lead_rows(su_dsn):
    su = await asyncpg.connect(su_dsn)
    try:
        return [dict(r) for r in await su.fetch(
            "SELECT tenant_id::text AS tenant_id, delivery_channel, delivered_at, redacted_at, delivery_error, payload "
            "FROM tripplanner.outbox WHERE event = 'lead.submitted' ORDER BY id")]
    finally:
        await su.close()


async def test_crm_lead_of_one_agency_only(db, tp_conn):
    a = _header(AGENCY_A, "quillmere-voyages")
    session, trip, token = await _trip(tp_conn, a)
    before = len(await _lead_rows(db["su_dsn"]))
    # S272 review: the CRM has not listed this tenant yet (no beacon) -> refused, nothing stored.
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, a)
    assert (status, body) == (503, {"error": "lead_channel_unavailable"})
    assert len(await _lead_rows(db["su_dsn"])) == before
    status, page = await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads")  # the CRM's pull: beacon
    assert status == 200
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, a)
    assert status == 200 and body["lead"]["channel"] == "crm", body
    lead_id = body["lead"]["lead_id"]
    again_status, again = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                         {"session_id": session, "lead": FORM}, token, a)
    assert again_status == 200 and again["already_sent"] is True

    rows = [r for r in await _lead_rows(db["su_dsn"]) if json.loads(r["payload"]).get("lead_id") == lead_id]
    assert len(rows) == 1 and rows[0]["tenant_id"] == AGENCY_A and rows[0]["delivery_channel"] == "crm"
    jsonschema.validate(json.loads(rows[0]["payload"]), SCHEMA)

    status, page = await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads")
    assert status == 200 and lead_id in [p["lead_id"] for p in page["leads"]]
    # B's route is not crm: the CRM client (a platform credential) reaches nothing of B (S272 review hardening).
    status, page_b = await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_B}/leads")
    assert (status, page_b) == (404, {"error": "tenant_not_on_crm"})
    status, wrong = await _crm(tp_conn, "POST", f"/trip/m2m/v1/tenants/{AGENCY_B}/leads/{lead_id}/ack",
                               {"outcome": "stored"})
    assert (status, wrong) == (404, {"error": "tenant_not_on_crm"})
    # another tenant's lead id under the right tenant path is still 404 lead_not_found
    status, wrong = await _crm(tp_conn, "POST", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads/{uuid.uuid4()}/ack",
                               {"outcome": "stored"})
    assert (status, wrong) == (404, {"error": "lead_not_found"})

    status, ack = await _crm(tp_conn, "POST", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads/{lead_id}/ack",
                             {"outcome": "stored"})
    assert status == 200 and ack == {"lead_id": lead_id, "state": "delivered", "already": False}
    status, ack2 = await _crm(tp_conn, "POST", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads/{lead_id}/ack",
                              {"outcome": "stored"})
    assert ack2["already"] is True
    row = [r for r in await _lead_rows(db["su_dsn"]) if json.loads(r["payload"]).get("lead_id") == lead_id][0]
    assert row["delivered_at"] is not None and row["redacted_at"] is not None
    stored = json.loads(row["payload"])
    assert stored["redacted"] is True and "traveller" not in stored and "trip" not in stored
    status, page = await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads")
    assert lead_id not in [p["lead_id"] for p in page["leads"]]


async def test_a_new_free_day_makes_the_next_request_a_new_lead(db, tp_conn):
    """AA-1343: the request form of an agency with no tour replaces its free day, so a second request is stored."""
    a = _header(AGENCY_A, "quillmere-voyages")
    session, trip, token = await _trip(tp_conn, a)
    await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads")  # the CRM's pull: beacon
    send = ("POST", f"/trip/{trip}/send-to-advisor", {"session_id": session, "lead": FORM}, token, a)
    status, first = await _request(tp_conn, *send)
    assert (status, first["already_sent"]) == (200, False), first
    status, body = await _request(tp_conn, "GET", f"/trip/{trip}", {}, token, a)
    assert status == 200, body
    day_id = body["custom_days"][0]["day_id"]
    status, body = await _request(tp_conn, "DELETE", f"/trip/{trip}/days/{day_id}", {"session_id": session}, token, a)
    assert (status, body["custom_days"]) == (200, []), body
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/days",
                                  {"session_id": session, "kind": "free_day"}, token, a)
    assert (status, len(body["custom_days"])) == (200, 1), body
    status, second = await _request(tp_conn, *send)
    assert (status, second["already_sent"]) == (200, False), second
    assert second["lead"]["lead_id"] != first["lead"]["lead_id"]


async def test_webhook_lead_is_delivered_and_redacted_at_once(db, tp_conn, monkeypatch):
    sent = []

    def post(url, body, headers, timeout):
        sent.append((url, json.loads(body), headers))
        return 200

    monkeypatch.setattr(leads, "urllib_post", post)
    monkeypatch.setattr(leads, "resolve_host_bounded", lambda host: ["93.184.215.14"])  # a public address
    b = _header(AGENCY_B, "ottervale-journeys")
    session, trip, token = await _trip(tp_conn, b)
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, b)
    assert status == 200 and body["lead"]["channel"] == "webhook"
    assert sent and sent[0][0] == "https://ottervale.example.invalid/hooks/leads"
    assert sent[0][1]["tenant"]["tenant_id"] == AGENCY_B and sent[0][2]["X-AA-Signature"].startswith("t=")
    row = [r for r in await _lead_rows(db["su_dsn"])
           if json.loads(r["payload"]).get("lead_id") == body["lead"]["lead_id"]][0]
    assert row["tenant_id"] == AGENCY_B and row["delivered_at"] is not None and row["redacted_at"] is not None


async def test_no_route_and_the_demo_store_nothing(db, tp_conn):
    before = len(await _lead_rows(db["su_dsn"]))
    c = _header(AGENCY_C, "saltmarsh-routes")
    session, trip, token = await _trip(tp_conn, c)
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, c)
    assert (status, body) == (409, {"error": "lead_route_missing"})
    session, trip, token = await _trip(tp_conn, {})
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, {})
    assert status == 410 and body["error"] == "b2b_only"
    a = _header(AGENCY_A, "quillmere-voyages")
    session, trip, token = await _trip(tp_conn, a)
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": {**FORM, "consent": {"contact": False}}}, token, a)
    assert (status, body) == (422, {"error": "consent_required"})
    assert len(await _lead_rows(db["su_dsn"])) == before


async def test_crm_pull_off_refuses_and_stores_nothing(db, tp_conn, monkeypatch):
    monkeypatch.setattr(config, "LEAD_CRM_PULL_ENABLED", False)
    before = len(await _lead_rows(db["su_dsn"]))
    a = _header(AGENCY_A, "quillmere-voyages")
    session, trip, token = await _trip(tp_conn, a)
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, a)
    assert (status, body) == (503, {"error": "lead_channel_unavailable"})
    assert len(await _lead_rows(db["su_dsn"])) == before


async def test_the_daily_run_ends_the_hold(db, tp_conn):
    su = await asyncpg.connect(db["su_dsn"])
    try:
        lead_id = str(uuid.uuid4())
        await su.execute(
            "INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload, "
            "delivery_channel, tenant_id, created_at) VALUES ('lead.submitted', 1, $1, $2, $3::jsonb, 'crm', $4, "
            "now() - interval '8 days')",
            f"tp-lead:{lead_id}", uuid.uuid4(),
            json.dumps({"lead_id": lead_id, "traveller": {"name": "Old Lead"}, "tenant": {"tenant_id": AGENCY_A}}),
            AGENCY_A)
    finally:
        await su.close()

    class Pool:
        def acquire(self):
            return _acquire(tp_conn)()

    dry = await lead_deliver.run(Pool(), Job(id="j1", kind=lead_deliver.KIND, payload={"dry_run": True},
                                             attempt=1, max_attempts=1))
    assert dry["mode"] == "dry_run" and dry["expire"]["candidates"] >= 1 and dry["expire"]["expired"] == 0
    live = await lead_deliver.run(Pool(), Job(id="j2", kind=lead_deliver.KIND, payload={"trigger": "schedule"},
                                              attempt=1, max_attempts=1))
    assert live["expire"]["expired"] >= 1 and live["expire"]["by_channel"].get("crm", 0) >= 1
    assert live["attention"] == ["lead_expired_undelivered"]
    row = [r for r in await _lead_rows(db["su_dsn"]) if json.loads(r["payload"]).get("lead_id") == lead_id][0]
    assert row["delivery_error"] == "expired" and row["redacted_at"] is not None
    assert "traveller" not in json.loads(row["payload"])


async def test_two_concurrent_sends_never_pass_the_tenant_cap(db, tp_conn, monkeypatch):
    """S272 review: the cap was count-then-store without a tenant lock, so two sends of one agency (two trips, two
    connections) both counted cap - 1 and both stored. trip_summary (after the count, before the insert) is slowed so
    both transactions would count before either inserts; the per-tenant advisory lock makes the second one wait for
    the first commit, count it and answer 429."""
    a = _header(AGENCY_A, "quillmere-voyages")
    status, _page = await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_A}/leads")  # beacon fresh
    assert status == 200
    other = await asyncpg.connect(db["tp_dsn"])
    try:
        first, second = await _trip(tp_conn, a), await _trip(other, a)
        su = await asyncpg.connect(db["su_dsn"])
        try:
            count = await su.fetchval(leads.TENANT_LEADS_24H_SQL, AGENCY_A)
        finally:
            await su.close()
        monkeypatch.setattr(config, "TP_LEAD_TENANT_DAILY_CAP", count + 1)
        real_summary = leads.trip_summary

        async def slow_summary(*args, **kwargs):
            await asyncio.sleep(0.5)
            return await real_summary(*args, **kwargs)

        monkeypatch.setattr(leads, "trip_summary", slow_summary)
        before = len(await _lead_rows(db["su_dsn"]))
        results = await asyncio.gather(
            *[_request(conn, "POST", f"/trip/{trip}/send-to-advisor", {"session_id": session, "lead": FORM}, token, a)
              for conn, (session, trip, token) in ((tp_conn, first), (other, second))])
    finally:
        await other.close()
    assert sorted(status for status, _body in results) == [200, 429], results
    assert {"error": "lead_cap_reached"} in [body for _status, body in results]
    assert len(await _lead_rows(db["su_dsn"])) == before + 1


async def test_crm_core_without_an_agency_takes_the_fallback_and_old_crm_leads_move_once(db, tp_conn, monkeypatch):
    """AA-1160 (S285 live gap): crm.core but no CRM agency (the CRM never lists the tenant: no beacon).
    A send goes to the agency's own e-mail route and is delivered at once; a CRM lead stored earlier (before AA-1160)
    is re-routed once by the daily run and delivered by e-mail; the CRM's own call still sees the crm route."""
    mails: list[dict] = []
    monkeypatch.setattr(config, "TP_LEAD_EMAIL_FROM", "planner@example.invalid")
    monkeypatch.setattr(leads, "ses_mailer", mails.append)
    d = _header(AGENCY_D, "brackenford-trails")
    session, trip, token = await _trip(tp_conn, d)
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, d)
    assert status == 200 and body["lead"]["channel"] == "email", body
    row = [r for r in await _lead_rows(db["su_dsn"])
           if json.loads(r["payload"]).get("lead_id") == body["lead"]["lead_id"]][0]
    assert row["delivery_channel"] == "email" and row["delivered_at"] is not None

    su = await asyncpg.connect(db["su_dsn"])
    try:
        old_id = str(uuid.uuid4())
        await su.execute(
            "INSERT INTO tripplanner.outbox (event, schema_version, idempotency_key, aggregate_id, payload, "
            "delivery_channel, tenant_id, created_at) VALUES ('lead.submitted', 1, $1, $2, $3::jsonb, 'crm', $4, "
            "now() - interval '1 day')",
            f"tp-lead:{old_id}", uuid.uuid4(),
            json.dumps({"contract": "lead.submitted.v1", "lead_id": old_id,
                        "traveller": {"name": "Wren Halloway", "email": "wren@example.invalid", "phone": None},
                        "party": {"adults": 2, "child_ages": []},
                        "trip": {"days": 4, "countries": ["Not specified"], "tours": [], "day_plan": []},
                        "tenant": {"tenant_id": AGENCY_D, "slug": "brackenford-trails"}}), AGENCY_D)
    finally:
        await su.close()

    class Pool:
        def acquire(self):
            return _acquire(tp_conn)()

    sent_before = len(mails)
    out = await lead_deliver.run(Pool(), Job(id="j-1160", kind=lead_deliver.KIND, payload={"trigger": "schedule"},
                                             attempt=1, max_attempts=1))
    assert out["reroute"]["rerouted"] == 1 and out["reroute"]["by_channel"] == {"email": 1}, out
    assert len(mails) == sent_before + 1
    old = [r for r in await _lead_rows(db["su_dsn"]) if json.loads(r["payload"]).get("lead_id") == old_id][0]
    assert old["delivery_channel"] == "email" and old["delivered_at"] is not None and old["redacted_at"] is not None
    again = await lead_deliver.run(Pool(), Job(id="j-1160b", kind=lead_deliver.KIND, payload={"trigger": "schedule"},
                                               attempt=1, max_attempts=1))
    assert again["reroute"]["rerouted"] == 0 and len(mails) == sent_before + 1      # once
    # The CRM's own list call is still served (the add-on is live): an empty page, and its beacon is then fresh.
    status, page = await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_D}/leads")
    assert status == 200 and page["leads"] == []


async def test_a_locked_crm_agency_falls_back_and_its_pending_crm_leads_move_once(db, tp_conn, monkeypatch):
    """AA-1160 review: a CRM agency that the CRM held and then locked (last-owner lock), offboarded or deleted. While the
    CRM lists the tenant (fresh beacon) a send is a crm lead and the daily run keeps it for the CRM; once the CRM stops
    listing it (Forbidden / NotFound before the list call: the beacon goes stale) a new send takes the agency's own
    e-mail route, never 503, and the pending crm lead moves once to that route and is delivered."""
    mails: list[dict] = []
    monkeypatch.setattr(config, "TP_LEAD_EMAIL_FROM", "planner@example.invalid")
    monkeypatch.setattr(leads, "ses_mailer", mails.append)
    e = _header(AGENCY_E, "larkhollow-escapes")
    status, _page = await _crm(tp_conn, "GET", f"/trip/m2m/v1/tenants/{AGENCY_E}/leads")   # the CRM serves it
    assert status == 200
    session, trip, token = await _trip(tp_conn, e)
    status, body = await _request(tp_conn, "POST", f"/trip/{trip}/send-to-advisor",
                                  {"session_id": session, "lead": FORM}, token, e)
    assert status == 200 and body["lead"]["channel"] == "crm", body
    crm_lead = body["lead"]["lead_id"]

    class Pool:
        def acquire(self):
            return _acquire(tp_conn)()

    def job(jid):
        return Job(id=jid, kind=lead_deliver.KIND, payload={"trigger": "schedule"}, attempt=1, max_attempts=1)

    kept = await lead_deliver.run(Pool(), job("j-1160-e1"))
    assert kept["reroute"]["rerouted"] == 0 and kept["reroute"]["kept_crm"] >= 1, kept

    # The agency is locked in the CRM: its pull skips it (skipped_agency), so the beacon ages past its window.
    su = await asyncpg.connect(db["su_dsn"])
    try:
        await su.execute("UPDATE tripplanner.ai_rate_counter SET window_start = window_start - interval '1 day' "
                         "WHERE key_hash = $1",
                         ratelimit.key_hash(ratelimit.SCOPE_CRM_PULL, ratelimit.KIND_TENANT, AGENCY_E))
    finally:
        await su.close()

    session2, trip2, token2 = await _trip(tp_conn, e)
    status, body = await _request(tp_conn, "POST", f"/trip/{trip2}/send-to-advisor",
                                  {"session_id": session2, "lead": FORM}, token2, e)
    assert status == 200 and body["lead"]["channel"] == "email", body
    sent_before = len(mails)
    moved = await lead_deliver.run(Pool(), job("j-1160-e2"))
    assert moved["reroute"]["rerouted"] == 1 and moved["reroute"]["by_channel"] == {"email": 1}, moved
    old = [r for r in await _lead_rows(db["su_dsn"]) if json.loads(r["payload"]).get("lead_id") == crm_lead][0]
    assert old["delivery_channel"] == "email" and old["delivered_at"] is not None
    assert len(mails) == sent_before + 1
    again = await lead_deliver.run(Pool(), job("j-1160-e3"))
    assert again["reroute"]["rerouted"] == 0 and len(mails) == sent_before + 1      # once
