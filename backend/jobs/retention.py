"""AA-1475 — what the retention kinds ``tp_retention_trips`` and ``tp_retention_accounts`` share: the payload, the mode
rules, the settings, the references that protect a trip, the "which trips are past their window" SQL and the ``status``
report. It opens no connection: each kind acquires its own under ``tenant.system_scope``.

Payload: ``{"trigger": "schedule" | "manual", "dry_run": bool, "max_rows": int, "synthetic_only": bool}``

- ``schedule`` (the daily tick) -> always a DRY RUN: it counts, whatever the switch says.
- ``manual``, ``dry_run`` absent or true -> DRY RUN.
- ``manual``, ``dry_run`` false -> live, and refused (nothing changed) unless all of this holds:
  the kind's dry-run switch is off (setting, default on); the switch and the windows were just read from the settings
  view (a value the reader had to fall back on never deletes anything); CIS says which tenants are pilots; and the
  newest DRY RUN of the same windows and scope is newer than every earlier live attempt and found at least ``max_rows``
  candidates. One DRY RUN approves one live attempt, so a live run never exceeds the approved count.
- ``synthetic_only``: only rows of tenants CIS marks synthetic (the first live proof on Dev).

A count is a number of things removed or anonymised that a person approves: trips, sessions, stored contacts, accounts.
The events of a trip go with it and are reported beside the count. Results hold counts, never an id (DM-6.3).

**Last activity.** The newest of a trip's events and its draft's last change; the day after the stored end date counts
instead when it is later. **Sent** = the trip was handed over: a ``sent`` event or status, or a hand-off outbox row.

**A trip something else still refers to is protected** (kept, and counted as such):

- its hand-off row in ``tripplanner.outbox`` still holds its payload: the lead is not delivered, or its own window
  (``tp_retention_outbox_redact``) is not over;
- the owner of the copy lists it in :data:`REFERENCE_VIEWS` (one row per TripPlanner trip a lead, booking or trip case
  still refers to). TripPlanner cannot read those apps' tables. While a view is missing or not granted, every trip handed
  to that app counts as referred to (``protected_unverified``): it is never guessed that a trip is free.
- its events belong to more than one owner (never expected).
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Optional

from backend.jobs import outbox_redact, tenant_target
from backend.jobs.queue import Job
from backend.jobs.runner import PermanentError
from backend.shared import settings

TRIPS_KIND = "tp_retention_trips"
ACCOUNTS_KIND = "tp_retention_accounts"

MAX_ATTEMPTS = 1  # technical-constant: job runner mechanics (a live run keeps no checkpoint: one attempt)
RUN_MAX_ROWS = 10_000  # technical-constant: what one 300 s Lambda run can do; the approved count is max_rows
RUN_MAX_UNITS = 2_000  # technical-constant: sessions / accounts one run walks (same reason)
BATCH_UNITS = 100  # technical-constant: sessions / accounts locked by one transaction
BATCH_STATEMENT_TIMEOUT = "30s"

TRIGGERS = ("schedule", "manual")
PAYLOAD_KEYS = frozenset({"trigger", "dry_run", "max_rows", "synthetic_only"})

# kind -> (its dry-run switch, {part: window setting}). The outbox kind keeps its own brake and has no switch.
KINDS: dict[str, tuple[Optional[str], dict[str, str]]] = {
    TRIPS_KIND: (settings.RETENTION_TRIPS_DRY_RUN, {"guest_trips": settings.RETENTION_GUEST_TRIP_DAYS,
                                                    "sent_trips": settings.RETENTION_SENT_TRIP_DAYS}),
    ACCOUNTS_KIND: (settings.RETENTION_ACCOUNTS_DRY_RUN, {"accounts": settings.RETENTION_INACTIVE_ACCOUNT_DAYS}),
    outbox_redact.KIND: (None, {outbox_redact.PART: settings.RETENTION_OUTBOX_REDACT_DAYS}),
}
SWITCH_ON = "retention_dry_run_on"

# hand-off -> the view of the app that holds the copy (one column ``trip_id uuid``; owner: that app).
REFERENCE_VIEWS = {"inquiry": ("booking", "v_tripplanner_trip_refs_v1"), "crm": ("crm", "v_tripplanner_trip_refs_v1")}
# No to_regclass here: it raises when the role has no USAGE on the schema (crm today).
VIEW_SQL = """
    SELECT EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'trip_id' AND a.atttypid = 'uuid'::regtype
         WHERE n.nspname = $1 AND c.relname = $2 AND has_schema_privilege(n.oid, 'USAGE')
           AND has_table_privilege(c.oid, 'SELECT')) AS ok
"""


# ── Payload, settings, mode ───────────────────────────────────────────────────


def validate_payload(payload: Any) -> dict[str, Any]:
    """The payload with its defaults, or PermanentError (no value is echoed)."""
    if not isinstance(payload, dict):
        raise PermanentError("the payload must be an object")
    if set(payload) - PAYLOAD_KEYS:
        raise PermanentError(f"unknown payload keys (allowed: {sorted(PAYLOAD_KEYS)})")
    out = {"trigger": "manual", "dry_run": True, "synthetic_only": False, "max_rows": None, **payload}
    if out["trigger"] not in TRIGGERS:
        raise PermanentError(f"trigger must be one of {list(TRIGGERS)}")
    if not isinstance(out["dry_run"], bool) or not isinstance(out["synthetic_only"], bool):
        raise PermanentError("dry_run and synthetic_only must be true or false")
    max_rows = out["max_rows"]
    if max_rows is not None and (not isinstance(max_rows, int) or isinstance(max_rows, bool) or max_rows < 1):
        raise PermanentError("max_rows must be a whole number >= 1")
    if not is_live(out):
        return out
    if max_rows is None:
        raise PermanentError("a live run needs max_rows (the approved count of the DRY RUN)")
    if max_rows > RUN_MAX_ROWS:
        raise PermanentError(f"max_rows must be at most {RUN_MAX_ROWS} a run")
    return out


def is_live(payload: dict[str, Any]) -> bool:
    return payload.get("trigger", "manual") != "schedule" and payload.get("dry_run", True) is False


def windows(kind: str) -> dict[str, int]:
    return {part: settings.get(key) for part, key in KINDS[kind][1].items()}


def switch_refusal(kind: Any, payload: dict[str, Any]) -> Optional[str]:
    """Why an operator's live request of a kind with a switch is not queued (None = queue it)."""
    switch = KINDS.get(kind, (None, {}))[0]
    if switch is None or not is_live(payload) or not settings.get(switch):
        return None
    return f"{SWITCH_ON}: the setting {switch} is on, so this kind only counts"


# The newest DRY RUN of this scope, unless a live attempt (any outcome) started after it: then it is used up.
APPROVAL_SQL = """
    SELECT d.result::text AS result FROM tripplanner.job d
     WHERE d.kind = $1 AND d.status = 'succeeded' AND d.result ->> 'mode' = 'dry_run'
       AND (d.result ->> 'synthetic_only')::boolean = $3
       AND NOT EXISTS (SELECT 1 FROM tripplanner.job l
                        WHERE l.kind = $1 AND l.id <> $2::uuid AND l.payload ->> 'dry_run' = 'false'
                          AND l.started_at >= d.finished_at)
     ORDER BY d.finished_at DESC LIMIT 1
"""


async def require_approval(conn: Any, kind: str, job: Job, payload: dict[str, Any], in_force: dict[str, int]) -> None:
    """Raises unless a DRY RUN approved this live run (module docstring)."""
    raw = await conn.fetchval(APPROVAL_SQL, kind, job.id, payload["synthetic_only"])
    dry = json.loads(raw) if raw else None
    if dry is None:
        raise PermanentError("dry_run_missing: run a DRY RUN of the same scope first")
    if dry.get("windows") != in_force:
        raise PermanentError("window_changed: the windows changed since the DRY RUN, run it again")
    if payload["max_rows"] > int(dry.get("candidates_total") or 0):
        raise PermanentError("max_rows is above the candidates of the DRY RUN")


async def check_live(conn: Any, kind: str, job: Job, payload: dict[str, Any]) -> None:
    """Every refusal of a live run that does not depend on the rows."""
    await settings.refresh(conn, force=True)
    switch, keys = KINDS[kind]
    if not all(settings.readable(key) for key in (switch, *keys.values())):
        raise PermanentError("settings_unreadable: the switch and windows must come from the settings view")
    if settings.get(switch):
        raise PermanentError(f"{SWITCH_ON}: this kind only counts")
    await require_approval(conn, kind, job, payload, windows(kind))


# ── Tenants and references ────────────────────────────────────────────────────


async def tenants(conn: Any, payload: dict[str, Any], tenant_ids: list[str]) -> tuple[list[str], Optional[list[str]]]:
    """(pilot tenants, never touched; the synthetic tenants when the run is limited to them, else None)."""
    sources, pilots = await tenant_target.pilot_tenants(conn)
    # The erasure feed holds a row per request, not per tenant: alone it cannot name an ordinary pilot.
    if is_live(payload) and not {tenant_target.ACCOUNT_VIEW, tenant_target.SLUG_VIEW} & set(sources or ()):
        raise PermanentError("tenant_markers_unknown: CIS does not say which tenants are pilots")
    if not payload["synthetic_only"]:
        return pilots, None
    synthetic = []
    for tenant_id in tenant_ids:
        marks = await tenant_target.markers(conn, tenant_id)
        if marks is not None and marks.is_synthetic and not marks.is_pilot:
            synthetic.append(tenant_id)
    return pilots, synthetic


async def readable_views(conn: Any) -> dict[str, bool]:
    return {name: bool(await conn.fetchval(VIEW_SQL, *view)) for name, view in REFERENCE_VIEWS.items()}


# ── SQL: every trip with its last activity and what protects it ───────────────


def trips_cte(readable: dict[str, bool], scope: Optional[str] = None) -> str:
    """The CTEs ``ev`` (one row per event and draft), ``handoff`` and ``trips``: trip_id, session_ids, last_at, sent,
    referenced, unverified. ``scope``: a parameter ("$5") with session ids, to read only the trips of those sessions."""
    only = "" if scope is None else (
        f" WHERE x.trip_id IN (SELECT e.trip_id FROM tripplanner.trip_events e WHERE e.session_id = ANY ({scope}::uuid[])"
        f" UNION SELECT d.id FROM tripplanner.trip_drafts d WHERE d.session_id = ANY ({scope}::uuid[]))")
    listed = ["coalesce(h.pending, false)"]
    unverified = []
    for name, (schema, view) in REFERENCE_VIEWS.items():
        if readable[name]:
            listed.append(f"EXISTS (SELECT 1 FROM {schema}.{view} r WHERE r.trip_id = t.trip_id)")
        else:
            unverified.append(f"coalesce(h.{name}, false)")
    return f"""
    ev AS (
        SELECT * FROM (
            SELECT trip_id, session_id, created_at AS ts, event_type = 'sent' AS sent, NULL::date AS date_end
              FROM tripplanner.trip_events
            UNION ALL
            SELECT id, session_id, updated_at, status = 'sent', date_end FROM tripplanner.trip_drafts) x{only}),
    handoff AS (
        SELECT aggregate_id AS trip_id, bool_or(redacted_at IS NULL) AS pending,
               bool_or(event = 'inquiry.submitted') AS inquiry, bool_or(delivery_channel = 'crm') AS crm
          FROM tripplanner.outbox WHERE event IN ('inquiry.submitted', 'lead.submitted') GROUP BY aggregate_id),
    trips AS (
        SELECT t.trip_id, t.session_ids, t.last_at, t.sent OR h.trip_id IS NOT NULL AS sent,
               {' OR '.join(listed)} AS referenced,
               {' OR '.join(unverified) or 'false'} AS unverified
          FROM (SELECT trip_id, array_agg(DISTINCT session_id) AS session_ids, bool_or(sent) AS sent,
                       greatest(max(ts), (max(date_end) + 1)::timestamp AT TIME ZONE 'UTC') AS last_at
                  FROM ev GROUP BY trip_id) t
          LEFT JOIN handoff h ON h.trip_id = t.trip_id)"""


# ── Result and status ─────────────────────────────────────────────────────────


def cutoffs(today: date, days: dict[str, int]) -> dict[str, datetime]:
    return {part: outbox_redact.cutoff_for(today, n) for part, n in days.items()}


def summary_line(result: dict[str, Any]) -> str:
    if result["mode"] == "dry_run":
        return f"dry_run: {result['candidates_total']} candidates, {result['protected_total']} protected; nothing changed"
    return f"{result['mode']}: {result['affected_total']} of at most {result['limit_rows']}"


def batches(units: list[Any]) -> list[list[Any]]:
    return [units[i:i + BATCH_UNITS] for i in range(0, len(units), BATCH_UNITS)]


def touched(status: str, expected: Optional[int] = None) -> int:
    """The row count of a command tag; raises when it is not the number of rows that were locked."""
    n = int(status.split()[-1])
    if expected is not None and n != expected:
        raise outbox_redact.CountMismatch(f"locked {expected} rows, the statement touched {n}")
    return n


def schedule_key(kind: str, day: date) -> str:
    return f"{kind}:schedule:{day.isoformat()}"


LAST_RUN_SQL = """
    SELECT DISTINCT ON (kind) kind, status, finished_at, coalesce(payload ->> 'trigger', 'manual') AS trigger,
           result ->> 'mode' AS mode, result ->> 'candidates_total' AS candidates,
           result ->> 'affected_total' AS affected, (result -> 'windows')::text AS windows
      FROM tripplanner.job WHERE kind = ANY ($1::text[]) AND finished_at IS NOT NULL
     ORDER BY kind, finished_at DESC
"""


async def status(conn: Any) -> list[dict[str, Any]]:
    """Per retention kind: the switch and windows in force, and the last run's mode and counts (counts only)."""
    last = {r["kind"]: r for r in await conn.fetch(LAST_RUN_SQL, sorted(KINDS))}
    out = []
    for kind, (switch, _keys) in KINDS.items():
        r = last.get(kind)
        out.append({
            "kind": kind, "dry_run_switch": None if switch is None else settings.get(switch), "windows": windows(kind),
            "last_run": None if r is None else {
                "status": r["status"], "mode": r["mode"], "trigger": r["trigger"], "finished_at": r["finished_at"],
                "windows": json.loads(r["windows"]) if r["windows"] else None,
                "candidates": None if r["candidates"] is None else int(r["candidates"]),
                "affected": None if r["affected"] is None else int(r["affected"])}})
    return out
