"""AA-1475 — job kind ``tp_retention_accounts``: a traveller account nobody used for
``tripplanner.retention.inactive_account_days`` (730, approved by the tech lead on 28/12/2026) is made anonymous and its
trips are deleted. Rules shared with the trips kind: ``backend.jobs.retention``.

**Unused** = no sign-in, no new session and no change to one of its trips in the window (a stored end date that is later
counts, as for guest trips). The last sign-in alone is not enough: a browser that stays signed in stamps it once.

**What changes** (as ``tp_traveller_erase`` does for one person): the events and drafts of the account's trips and its
sessions are deleted, and ``sub`` becomes ``erased:<account id>`` (the role has no DELETE on accounts; ``iss`` is the
issuer, not the person). The Cognito user is a separate step of the runbook. A contact its sessions linked is left
without a session and goes with the next ``tp_retention_trips`` run past its own window. A traveller who signs in later
gets a new account row.

An account is handled whole or not at all. Kept: an account with a protected trip or a session in a pilot tenant. A live
run locks the account and its sessions first (a sign-in updates the account, an edit needs the session), then reads again
whether it is due, and stops before the first account that would pass ``max_rows`` (accounts, trips and sessions count).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from backend.jobs import retention
from backend.jobs.outbox_redact import LOCK_SQL, TODAY_SQL, UNLOCK_SQL
from backend.jobs.queue import Job
from backend.jobs.runner import JobFailed, PermanentError
from backend.shared import observability, tenant

KIND = retention.ACCOUNTS_KIND
MAX_ATTEMPTS = retention.MAX_ATTEMPTS
PARTS = ("accounts", "trips", "sessions")

TENANTS_SQL = "SELECT DISTINCT tenant_id::text AS tenant_id FROM tripplanner.sessions WHERE account_id IS NOT NULL"


def past_cte(readable: dict[str, bool]) -> str:
    """$1 cutoff, $2 pilot tenants, $3 only these tenants (null = all; an account without a session has none, so it is
    then left alone), $4 account ids (null = all)."""
    return f"""WITH {retention.trips_cte(readable)},
    acct AS (
        SELECT a.id, coalesce(a.last_sign_in_at, a.created_at) AS seen_at FROM tripplanner.traveller_accounts a
         WHERE a.sub NOT LIKE 'erased:%' AND coalesce(a.last_sign_in_at, a.created_at) < $1::timestamptz
           AND ($4::uuid[] IS NULL OR a.id = ANY ($4::uuid[]))),
    owned AS (
        SELECT c.id, c.seen_at, coalesce(array_agg(s.id) FILTER (WHERE s.id IS NOT NULL), '{{}}') AS session_ids,
               max(s.created_at) AS session_at, coalesce(bool_or(s.tenant_id = ANY ($2::uuid[])), false) AS pilot,
               coalesce(bool_and(s.tenant_id = ANY ($3::uuid[])), false) AS all_only
          FROM acct c LEFT JOIN tripplanner.sessions s ON s.account_id = c.id GROUP BY c.id, c.seen_at),
    past AS (
        SELECT o.id, o.session_ids, greatest(o.seen_at, o.session_at, max(t.last_at)) AS last_at,
               coalesce(array_agg(t.trip_id) FILTER (WHERE t.trip_id IS NOT NULL), '{{}}') AS trip_ids,
               coalesce(bool_or(t.referenced OR t.unverified OR NOT t.session_ids <@ o.session_ids), false) AS protected,
               coalesce(bool_or(t.unverified AND NOT t.referenced), false) AS unverified
          FROM owned o LEFT JOIN trips t ON t.session_ids && o.session_ids
         WHERE NOT o.pilot AND ($3::uuid[] IS NULL OR o.all_only)
         GROUP BY o.id, o.seen_at, o.session_at, o.session_ids
        HAVING greatest(o.seen_at, o.session_at, max(t.last_at)) < $1::timestamptz)"""


def count_sql(readable: dict[str, bool]) -> str:
    return f"""{past_cte(readable)}
    SELECT count(*) FILTER (WHERE NOT protected) AS accounts,
           coalesce(sum(cardinality(trip_ids)) FILTER (WHERE NOT protected), 0)::bigint AS trips,
           coalesce(sum(cardinality(session_ids)) FILTER (WHERE NOT protected), 0)::bigint AS sessions,
           count(*) FILTER (WHERE protected) AS protected, count(*) FILTER (WHERE unverified) AS protected_unverified
      FROM past"""


def units_sql(readable: dict[str, bool]) -> str:
    return f"""{past_cte(readable)}
    SELECT id, session_ids, trip_ids FROM past WHERE NOT protected
     ORDER BY last_at, id LIMIT {retention.RUN_MAX_UNITS}"""


LOCK_ACCOUNTS_SQL = "SELECT id FROM tripplanner.traveller_accounts WHERE id = ANY ($1::uuid[]) FOR UPDATE SKIP LOCKED"
# Waits (statement_timeout) for an edit in progress: skipping one session would leave the account half done.
LOCK_SESSIONS_SQL = "SELECT id FROM tripplanner.sessions WHERE account_id = ANY ($1::uuid[]) ORDER BY id FOR UPDATE"
DELETE_EVENTS_SQL = "DELETE FROM tripplanner.trip_events WHERE trip_id = ANY ($1::uuid[])"
DELETE_DRAFTS_SQL = "DELETE FROM tripplanner.trip_drafts WHERE id = ANY ($1::uuid[])"
DELETE_SESSIONS_SQL = "DELETE FROM tripplanner.sessions WHERE id = ANY ($1::uuid[])"
ANONYMISE_SQL = "UPDATE tripplanner.traveller_accounts SET sub = 'erased:' || id::text WHERE id = ANY ($1::uuid[])"


async def _anonymise(conn: Any, readable: dict[str, bool], args: tuple, limit: int, done: dict[str, int]) -> None:
    """Handle accounts up to ``limit`` candidates, one transaction per batch; ``done`` holds what is committed."""
    units = [r["id"] for r in await conn.fetch(units_sql(readable), *args, None)]
    left, full = limit, False
    for batch in retention.batches(units):
        if full:
            break
        async with conn.transaction():
            await conn.execute(f"SET LOCAL statement_timeout = '{retention.BATCH_STATEMENT_TIMEOUT}'")
            locked = [r["id"] for r in await conn.fetch(LOCK_ACCOUNTS_SQL, batch)]
            await conn.fetch(LOCK_SESSIONS_SQL, locked)
            accounts, trips, sessions = [], [], []
            for r in await conn.fetch(units_sql(readable), *args, locked):
                cost = 1 + len(r["trip_ids"]) + len(r["session_ids"])
                if cost > left:
                    full = True
                    break
                left -= cost
                accounts.append(r["id"])
                trips += r["trip_ids"]
                sessions += r["session_ids"]
            events = retention.touched(await conn.execute(DELETE_EVENTS_SQL, trips))
            await conn.execute(DELETE_DRAFTS_SQL, trips)
            retention.touched(await conn.execute(DELETE_SESSIONS_SQL, sessions), len(sessions))
            retention.touched(await conn.execute(ANONYMISE_SQL, accounts), len(accounts))
        for part, n in (("accounts", len(accounts)), ("trips", len(trips)), ("sessions", len(sessions)),
                        ("events", events)):
            done[part] += n


async def run(pool: Any, job: Job) -> dict[str, Any]:
    """The kind handler (runner signature); holds the pool's connection for the whole run."""
    payload = retention.validate_payload(job.payload or {})
    async with pool.acquire() as conn, tenant.system_scope(conn, op=KIND):
        if not await conn.fetchval(LOCK_SQL, KIND):
            raise PermanentError(f"another {KIND} run holds the lock; this one did nothing")
        try:
            return await _run_locked(conn, job, payload)
        finally:
            await conn.fetchval(UNLOCK_SQL, KIND)


async def _run_locked(conn: Any, job: Job, payload: dict[str, Any]) -> dict[str, Any]:
    live = retention.is_live(payload)
    if live:
        await retention.check_live(conn, KIND, job, payload)
    days = retention.windows(KIND)
    cut = retention.cutoffs(await conn.fetchval(TODAY_SQL), days)
    tenant_ids = [r["tenant_id"] for r in await conn.fetch(TENANTS_SQL)]
    pilots, only = await retention.tenants(conn, payload, tenant_ids)
    readable = await retention.readable_views(conn)
    args = (cut["accounts"], pilots, only)
    found = await conn.fetchrow(count_sql(readable), *args, None)
    result: dict[str, Any] = {
        "kind": KIND, "action": "anonymise", "mode": "live" if live else "dry_run", "trigger": payload["trigger"],
        "windows": days, "cutoffs": {part: c.isoformat() for part, c in cut.items()},
        "synthetic_only": payload["synthetic_only"],
        "candidates_total": sum(found[p] for p in PARTS), "candidates": {p: found[p] for p in PARTS},
        "protected_total": found["protected"], "protected_unverified": found["protected_unverified"],
        "reference_views": readable, "limit_rows": payload["max_rows"] if live else 0, "affected_total": 0,
    }
    if live:
        done = dict.fromkeys((*PARTS, "events"), 0)
        error = None
        try:
            await _anonymise(conn, readable, args, payload["max_rows"], done)
        except Exception as exc:  # noqa: BLE001 — committed batches stay: the failed job says how far it got (DM-6.3)
            error = exc
        result.update(affected_total=sum(done[p] for p in PARTS), affected={p: done[p] for p in PARTS},
                      affected_events=done["events"])
        if error is not None:
            result.update(mode="failed", error=type(error).__name__)
            result["summary"] = retention.summary_line(result)
            observability.emit("retention_failed", kind=KIND, job_id=job.id, affected=result["affected_total"],
                               error=type(error).__name__)
            raise JobFailed(type(error).__name__, result) from error
    result["summary"] = retention.summary_line(result)
    return result


def schedule_key(day: date) -> str:
    return retention.schedule_key(KIND, day)
