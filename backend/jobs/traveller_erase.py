"""AA-1443 (go-live gate GL-28) — job kind ``tp_traveller_erase``: erase one traveller (data subject) in TripPlanner,
by traveller (``customer_ids``, ``account_ids``) and by trip (``trip_ids``).

Root runbooks: ``docs/ops/runbooks/customer-data-erase.md`` (this kind) and ``docs/legal/dsar-erasure-runbook.md``
section 3 (the whole data-subject request; the ids come from its section 2 lookup: ``tp_customers``,
``tp_traveller_accounts`` and the trips of ``tp_trip_events``). Same shape as the AA-1093 tenant erasure
(``backend.jobs.tenant_erase``): a DRY RUN first (rows and digest per table, a plan hash, nothing changed), then an
apply that recomputes the plan in one transaction and changes nothing unless the hash is exactly the DRY RUN's.

**The subject.** The sessions of the given customers and traveller accounts (every tenant: a person is erased
everywhere), and the trips: the given trip ids plus every trip of those sessions (its events and its draft, whose id
is the trip id). A trip-only run erases the trip's events, draft and outbox rows and keeps the session (it may hold
other trips) and the customer.

**What changes** (role ``tripplanner`` under the jobs system scope, tp-028; the deletes follow the foreign keys):

- ``trip_events``, ``trip_drafts`` of the trips and sessions: deleted;
- ``outbox`` rows of the trips (``aggregate_id``) or naming a given customer: the payload rebuilt from the retention
  allowlist (``inquiry.submitted``: ``backend.jobs.redact``; ``lead.submitted``: ``backend.assembly.leads``, ids
  only; any other event: ``{"redacted": true}``), ``redacted_at`` set; the row and its ``idempotency_key`` stay, so
  AA-Booking's dedupe keeps working;
- ``sessions`` of the given customers and accounts: deleted;
- ``customers`` given: deleted once no session links them;
- ``traveller_accounts`` given: ``sub`` replaced by ``erased:<account id>`` (the role has no DELETE there; ``iss`` is
  the issuer URL, not the person; the Cognito user is deleted by the runbook).

TripPlanner holds no invoice and no legal hold (holds live in the CRM, ``crm.legal_hold``, checked by the runbook
before the apply).

**Payload** (an operator ``enqueue``, DRY RUN by default)::

    {"customer_ids": [...], "account_ids": [...], "trip_ids": [...]}                       # DRY RUN
    {..., "dry_run": false, "expect_plan": "<plan_hash of the DRY RUN>"}                   # apply
    {..., "verify": true}                                                                  # verification

**The trip set is fixed once** (``resolve``, before the plan and inside the apply's transaction): the given trip ids
plus every trip of the subject's sessions, read before any write and bound into the plan hash. Every statement reads
that concrete set, so deleting the events and drafts never shrinks what the outbox step matches.

**Guards (fail closed).** An apply needs the deployment's erasure apply switch ``TENANT_ERASE_APPLY_ENABLED=true``
(Terraform, default off, shared with ``tp_tenant_erase``; ``apply_disabled``), a succeeded DRY RUN job of this kind
whose result carries exactly that plan hash (``dry_run_missing``) and a recomputed plan with the same hash
(``plan_changed``); each statement must touch exactly its planned rows (else the transaction rolls back and the job
fails). Outside ``ENVIRONMENT=prod`` an apply touches only rows of tenants CIS marks synthetic: it refuses a row of the
pilot tenant (``pilot_refused``), a tenant not marked synthetic or a subject with no tenant row (``not_synthetic``),
and a row without a tenant, a tenant no CIS view marks, or no readable marker view (``tenant_markers_unknown``). A
refusal is a result (``status: refused``, ``attention: true``), never a change.

**The run record** is the job row itself (``tripplanner.job``: payload = the subject's ids, result = mode, status,
plan hash, rows per table before and after); TripPlanner has no audit table. Ids, codes, counts and hashes only
(DM-6.3).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from collections.abc import Mapping
from typing import Any, Optional

from backend.assembly import leads
from backend.jobs import redact, tenant_target
from backend.jobs.queue import Job
from backend.jobs.runner import PermanentError
from backend.shared import observability, tenant

KIND = "tp_traveller_erase"
MAX_ATTEMPTS = 1  # technical-constant: job runner mechanics (an apply keeps no checkpoint: one attempt)
CONTRACT = "tripplanner.traveller_erase.v1"
PROD_ENVIRONMENTS = frozenset({"prod", "production"})
ID_KEYS = ("customer_ids", "account_ids", "trip_ids")
PAYLOAD_KEYS = frozenset({*ID_KEYS, "dry_run", "expect_plan", "verify"})
PLAN_RE = re.compile(r"^[0-9a-f]{64}$")
APPLY_FLAG = "TENANT_ERASE_APPLY_ENABLED"  # the deployment's erasure apply switch (Terraform, default off; tenant_erase)

Environ = Mapping[str, str]

# Every statement reads the subject from one row: $1 customers, $2 accounts, $3 trips.
SUBJECT = "(SELECT $1::uuid[] AS customers, $2::uuid[] AS accounts, $3::uuid[] AS trips) p"
SESSIONS = "SELECT s.id FROM tripplanner.sessions s WHERE s.customer_id = ANY (p.customers) OR s.account_id = ANY (p.accounts)"
# The trips are fixed once, before the first write (``resolve``): the given trip ids plus every trip of the subject's
# sessions (their events and drafts). Every statement then reads that concrete set from ``p.trips``, so deleting the
# events and drafts never shrinks the set the outbox step matches (an outbox row matched only by its trip).
RESOLVE_TRIPS_SQL = (
    f"SELECT coalesce(array_agg(x.t::text ORDER BY x.t), '{{}}') FROM {SUBJECT}, LATERAL (SELECT unnest(p.trips) AS t"
    f" UNION SELECT e.trip_id FROM tripplanner.trip_events e WHERE e.session_id IN ({SESSIONS})"
    f" UNION SELECT d.id FROM tripplanner.trip_drafts d WHERE d.session_id IN ({SESSIONS})) x"
    " WHERE x.t IS NOT NULL"
)
ERASED_SUB = "'erased:' || id::text"
OUTBOX_WHERE = ("redacted_at IS NULL AND (aggregate_id = ANY (p.trips)"
                " OR payload -> 'customer' ->> 'customer_id' = ANY (p.customers::text[]))")

# (table, action, where, version column, statement). Order = the foreign keys: events and drafts, the outbox, then
# the sessions, the customers and the traveller accounts.
STEPS: tuple[tuple[str, str, str, Optional[str]], ...] = (
    ("tripplanner.trip_events", "delete", f"trip_id = ANY (p.trips) OR session_id IN ({SESSIONS})", None),
    ("tripplanner.trip_drafts", "delete", f"id = ANY (p.trips) OR session_id IN ({SESSIONS})", "updated_at"),
    ("tripplanner.outbox", "redact", OUTBOX_WHERE, None),
    ("tripplanner.sessions", "delete", "customer_id = ANY (p.customers) OR account_id = ANY (p.accounts)", None),
    ("tripplanner.customers", "delete",
     "id = ANY (p.customers) AND NOT EXISTS (SELECT 1 FROM tripplanner.sessions s WHERE s.customer_id = customers.id"
     " AND NOT (s.customer_id = ANY (p.customers) OR s.account_id = ANY (p.accounts)))", None),
    ("tripplanner.traveller_accounts", "anonymise", f"id = ANY (p.accounts) AND sub <> {ERASED_SUB}", None),
)  # fmt: skip

# The tenants of every row an apply touches (the four tables with a tenant column; customers and traveller accounts
# have none). A NULL tenant (tp-025 shadow column) comes back as NULL: the guard refuses it.
TENANTS_SQL = " UNION ".join(
    f"SELECT DISTINCT tenant_id::text AS tenant_id FROM {table}, {SUBJECT} WHERE {where}"
    for table, _action, where, _version in STEPS if table != "tripplanner.customers"
    and table != "tripplanner.traveller_accounts"
)
OUTBOX_ROWS_SQL = (
    "SELECT outbox.id, outbox.event, outbox.payload::text AS payload"
    f" FROM tripplanner.outbox, {SUBJECT} WHERE {OUTBOX_WHERE} ORDER BY outbox.id FOR UPDATE OF outbox"
)
OUTBOX_REDACT_SQL = """
    UPDATE tripplanner.outbox o SET payload = u.payload::jsonb, redacted_at = now()
      FROM unnest($1::bigint[], $2::text[]) AS u(id, payload)
     WHERE o.id = u.id AND o.redacted_at IS NULL
"""
DRY_RUN_SQL = (
    "SELECT id::text FROM tripplanner.job WHERE kind = $1 AND status = 'succeeded' AND result ->> 'mode' = 'dry_run'"
    " AND result ->> 'status' = 'ok' AND result ->> 'plan_hash' = $2 ORDER BY finished_at DESC LIMIT 1"
)


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _ids(payload: dict[str, Any], key: str) -> list[str]:
    value = payload.get(key, [])
    if not isinstance(value, list):
        raise PermanentError(f"{key} must be a list of uuids")
    try:
        return sorted({str(uuid.UUID(str(v))) for v in value})
    except ValueError:
        raise PermanentError(f"{key} must be a list of uuids") from None


def validate_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PermanentError("the payload must be an object")
    if set(payload) - PAYLOAD_KEYS:
        raise PermanentError(f"unknown payload keys (allowed: {sorted(PAYLOAD_KEYS)})")
    out: dict[str, Any] = {key: _ids(payload, key) for key in ID_KEYS}
    if not any(out[key] for key in ID_KEYS):
        raise PermanentError("give at least one of customer_ids, account_ids, trip_ids")
    dry_run = payload.get("dry_run", True)
    verify = payload.get("verify", False)
    if not isinstance(dry_run, bool) or not isinstance(verify, bool):
        raise PermanentError("dry_run and verify must be booleans")
    if verify and not dry_run:
        raise PermanentError("verify takes no dry_run: false")
    out["mode"] = "verify" if verify else ("dry_run" if dry_run else "apply")
    expect = payload.get("expect_plan")
    if out["mode"] == "apply" and not (isinstance(expect, str) and PLAN_RE.fullmatch(expect)):
        raise PermanentError("an apply needs expect_plan: the 64-hex plan_hash of the DRY RUN")
    out["expect_plan"] = expect if out["mode"] == "apply" else None
    return out


def _args(subject: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """$1 customers, $2 accounts, $3 trips: the resolved trip set once ``resolve`` ran, else the given trip ids."""
    return subject["customer_ids"], subject["account_ids"], subject.get("trips", subject["trip_ids"])


async def resolve(conn: Any, subject: dict[str, Any]) -> dict[str, Any]:
    """The subject with its trip set fixed (``trips``): the given trip ids plus every trip of its sessions. Read once
    before the plan, so every statement of the apply works on the same trips the DRY RUN counted."""
    given = {key: subject[key] for key in ID_KEYS}
    trips = await conn.fetchval(RESOLVE_TRIPS_SQL, *_args(given))
    return {**subject, "trips": sorted(str(t) for t in trips or [])}


def digest_sql(table: str, where: str, version: Optional[str]) -> str:
    """Rows and digest: md5 of the sorted '<id>|<updated_at UTC ISO 8601 or empty>' lines (as the tenant erasure)."""
    ver = (f"""coalesce(to_char({version} AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '')"""
           if version else "''")
    return (f"SELECT count(*)::int AS n, md5(coalesce(string_agg(line, E'\\n' ORDER BY line COLLATE \"C\"), ''))"
            f" AS digest FROM (SELECT id::text || '|' || {ver} AS line FROM {table}, {SUBJECT} WHERE {where}) s")


def statement(table: str, action: str, where: str) -> str:
    if action == "delete":
        return f"DELETE FROM {table} USING {SUBJECT} WHERE {where}"
    if action == "anonymise":
        return f"UPDATE {table} SET sub = {ERASED_SUB} FROM {SUBJECT} WHERE {where}"
    raise ValueError(action)  # the outbox redaction is a row-by-row rebuild (redact_outbox)


def plan_hash(subject: dict[str, Any], tables: list[dict[str, Any]]) -> str:
    """sha256 of '<contract>|<customers>|<accounts>|<trip ids given>|<trips resolved>' and the sorted table lines."""
    head = "|".join([CONTRACT, *(",".join(subject[key]) for key in ID_KEYS), ",".join(subject.get("trips", []))])
    lines = sorted(f"{t['table']}|{t['action']}|{t['rows']}|{t['digest'] or ''}" for t in tables)
    return hashlib.sha256("\n".join([head, *lines]).encode()).hexdigest()


async def plan(conn: Any, subject: dict[str, Any]) -> dict[str, Any]:
    tables = []
    for table, action, where, version in STEPS:
        row = await conn.fetchrow(digest_sql(table, where, version), *_args(subject))
        tables.append({"table": table, "action": action, "rows": int(row["n"]), "digest": row["digest"]})
    return {"tables": tables, "rows": sum(t["rows"] for t in tables), "plan_hash": plan_hash(subject, tables)}


def counts(tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"table": t["table"], "action": t["action"], "rows": t["rows"]} for t in tables]


def rebuilt(event: str, payload: Any) -> dict[str, Any]:
    """The payload an erased subject's outbox row keeps (ids only, never a traveller field)."""
    if event == "inquiry.submitted":
        out, _paths = redact.redact_payload(payload)
        return out if isinstance(out, dict) else {"redacted": True}
    if event == "lead.submitted":
        return leads.redacted_payload(payload)
    return {"redacted": True}


async def redact_outbox(conn: Any, subject: dict[str, Any]) -> int:
    ids, payloads = [], []
    for r in await conn.fetch(OUTBOX_ROWS_SQL, *_args(subject)):
        ids.append(r["id"])
        payloads.append(json.dumps(rebuilt(r["event"], json.loads(r["payload"]))))
    if not ids:
        return 0
    return _count(await conn.execute(OUTBOX_REDACT_SQL, ids, payloads))


def _count(status: str) -> int:
    match = re.fullmatch(r"(?:DELETE|UPDATE) (\d+)", status or "")
    if not match:
        raise RuntimeError("unexpected statement status")
    return int(match.group(1))


def is_prod(environ: Environ) -> bool:
    return (environ.get("ENVIRONMENT") or "").strip().lower() in PROD_ENVIRONMENTS


def apply_enabled(environ: Environ) -> bool:
    """The erasure apply switch of this deployment (Terraform, default off), shared with ``tp_tenant_erase``."""
    return (environ.get(APPLY_FLAG) or "").strip().lower() == "true"


async def guard(conn: Any, subject: dict[str, Any], *, prod: bool) -> None:
    """Outside prod an apply touches only rows of tenants CIS marks synthetic (never the pilot), and refuses when it
    cannot tell: a row without a tenant, a tenant no CIS view marks, or a subject with no tenant row at all."""
    if prod:
        return
    sources, pilots = await tenant_target.pilot_tenants(conn)
    if sources is None:
        raise Refused("tenant_markers_unknown")
    rows = [r["tenant_id"] for r in await conn.fetch(TENANTS_SQL, *_args(subject))]
    if any(t is None for t in rows):
        raise Refused("tenant_markers_unknown")
    found = {tenant.canonical(t) for t in rows}
    if found & set(pilots):
        raise Refused("pilot_refused")
    if not found:
        raise Refused("not_synthetic")
    for tenant_id in sorted(found):
        marks = await tenant_target.markers(conn, tenant_id)
        if marks is None:
            raise Refused("tenant_markers_unknown")
        if marks.is_pilot:
            raise Refused("pilot_refused")
        if not marks.is_synthetic:
            raise Refused("not_synthetic")


async def _apply(conn: Any, subject: dict[str, Any], expect: str, *, prod: bool) -> dict[str, Any]:
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", KIND)
        subject = await resolve(conn, subject)
        await guard(conn, subject, prod=prod)
        if await conn.fetchval(DRY_RUN_SQL, KIND, expect) is None:
            raise Refused("dry_run_missing")
        planned = await plan(conn, subject)
        if planned["plan_hash"] != expect:
            raise Refused("plan_changed")
        for (table, action, where, _version), entry in zip(STEPS, planned["tables"]):
            if action == "redact":
                touched = await redact_outbox(conn, subject)
            else:
                touched = _count(await conn.execute(statement(table, action, where), *_args(subject)))
            if touched != entry["rows"]:
                raise RuntimeError(f"{table}: touched {touched} rows, planned {entry['rows']}")
        left = {t["table"]: t["rows"] for t in (await plan(conn, subject))["tables"]}
        if any(left.values()):
            raise RuntimeError("rows of the subject are left after the apply")
    return {"plan_hash": expect, "rows": planned["rows"], "trips_resolved": subject["trips"],
            "tables": [{**t, "rows_after": left[t["table"]]} for t in counts(planned["tables"])]}


async def run(pool: Any, job: Job, *, environ: Optional[Environ] = None) -> dict[str, Any]:
    subject = validate_payload(job.payload)
    env = os.environ if environ is None else environ
    mode = subject["mode"]
    ids = {key: subject[key] for key in ID_KEYS}
    async with pool.acquire() as conn, tenant.system_scope(conn, op=KIND):
        try:
            if mode == "dry_run":
                subject = await resolve(conn, subject)
                planned = await plan(conn, subject)
                result = {"mode": mode, "status": "ok", **ids, "plan_hash": planned["plan_hash"],
                          "rows": planned["rows"], "trips_resolved": subject["trips"],
                          "tables": counts(planned["tables"])}
            elif mode == "verify":
                planned = await plan(conn, await resolve(conn, subject))
                if planned["rows"]:
                    raise Refused("census_not_zero")
                result = {"mode": mode, "status": "ok", **ids, "rows_left": 0, "tables": counts(planned["tables"])}
            else:
                if not apply_enabled(env):
                    raise Refused("apply_disabled")
                result = {"mode": mode, "status": "ok", **ids,
                          **await _apply(conn, subject, subject["expect_plan"], prod=is_prod(env))}
        except Refused as refused:
            result = {"mode": mode, "status": "refused", "error_code": refused.code, **ids, "attention": True}
    observability.emit("traveller_erase", job_id=job.id, mode=mode, status=result["status"],
                       error_code=result.get("error_code"), plan_hash=result.get("plan_hash"),
                       rows=result.get("rows"))
    return result
