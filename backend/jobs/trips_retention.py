"""AA-1475 — job kind ``tp_retention_trips``: delete the guest trips, guest sessions and stored contacts that are past
their window (approved by the tech lead on 28/12/2026; rules shared with the accounts kind: ``backend.jobs.retention``).

- **Unsent guest trips and guest sessions**: ``tripplanner.retention.guest_trip_days`` (90) after the last activity.
- **Sent guest trips and stored contacts** (``tripplanner.customers``): ``tripplanner.retention.sent_trip_days`` (180).
  A session with a contact or a sent trip waits for this window too.

A guest = a session no traveller account owns; a signed-in traveller's trips belong to ``tp_retention_accounts``. A
session goes only when every trip of it goes, a contact only when no session links it any more. Kept: a protected trip and
its session, every row of a pilot tenant, the outbox row (its own kind clears it).

A live run works session by session, oldest first, at most 100 sessions per transaction: the sessions are locked first
(an edit of a trip inserts an event, which needs the session row, so it waits or was already committed), then what is due
is read again, so an edit made since the count keeps the trip. The run stops before the first session that would pass
``max_rows``. A guest who comes back later gets a new session and an empty trip (``guest_session.authorize``).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from backend.jobs import retention
from backend.jobs.outbox_redact import LOCK_SQL, TODAY_SQL, UNLOCK_SQL
from backend.jobs.queue import Job
from backend.jobs.runner import JobFailed, PermanentError
from backend.shared import observability, tenant

KIND = retention.TRIPS_KIND
MAX_ATTEMPTS = retention.MAX_ATTEMPTS
PARTS = ("unsent_trips", "sent_trips", "sessions", "contacts")

TENANTS_SQL = "SELECT DISTINCT tenant_id::text AS tenant_id FROM tripplanner.sessions"


def due_ctes(readable: dict[str, bool], scoped: bool = False) -> str:
    """$1 guest cutoff, $2 sent cutoff, $3 pilot tenants, $4 only these tenants (null = all), $5 session ids (scoped)."""
    in_scope = " AND s.id = ANY ($5::uuid[])" if scoped else ""
    return f"""WITH {retention.trips_cte(readable, '$5' if scoped else None)},
    guest AS (
        SELECT s.id, s.customer_id, s.created_at FROM tripplanner.sessions s
         WHERE s.account_id IS NULL AND s.tenant_id <> ALL ($3::uuid[])
           AND ($4::uuid[] IS NULL OR s.tenant_id = ANY ($4::uuid[])){in_scope}),
    guest_trips AS (
        SELECT t.trip_id, t.session_ids[1] AS session_id, t.sent, t.last_at, t.unverified AND NOT t.referenced AS unverified,
               t.referenced OR t.unverified OR cardinality(t.session_ids) > 1 AS protected,
               t.last_at < CASE WHEN t.sent THEN $2::timestamptz ELSE $1::timestamptz END AS past
          FROM trips t WHERE t.session_ids && ARRAY(SELECT id FROM guest)),
    guest_sessions AS (
        SELECT g.id, g.customer_id, coalesce(bool_and(t.past AND NOT t.protected), true)
                 AND greatest(g.created_at, max(t.last_at))
                     < CASE WHEN g.customer_id IS NOT NULL OR coalesce(bool_or(t.sent), false)
                            THEN $2::timestamptz ELSE $1::timestamptz END AS due,
               greatest(g.created_at, max(t.last_at)) AS last_at,
               coalesce(array_agg(t.trip_id) FILTER (WHERE t.past AND NOT t.protected), '{{}}') AS trip_ids
          FROM guest g LEFT JOIN trips a ON g.id = ANY (a.session_ids)
          LEFT JOIN guest_trips t ON t.trip_id = a.trip_id
         GROUP BY g.id, g.customer_id, g.created_at)"""


# A contact no session links any more, or only sessions that go in this run. A contact without a session has no tenant, so
# a run limited to synthetic tenants leaves it alone.
CONTACTS = """
    SELECT count(*) FROM tripplanner.customers c
     WHERE c.created_at < $2::timestamptz
       AND NOT EXISTS (SELECT 1 FROM tripplanner.sessions s WHERE s.customer_id = c.id
                          AND NOT EXISTS (SELECT 1 FROM guest_sessions g WHERE g.id = s.id AND g.due))
       AND ($4::uuid[] IS NULL OR EXISTS (SELECT 1 FROM tripplanner.sessions s WHERE s.customer_id = c.id))
"""


def count_sql(readable: dict[str, bool]) -> str:
    return f"""{due_ctes(readable)}
    SELECT (SELECT count(*) FROM guest_trips WHERE past AND NOT protected AND NOT sent) AS unsent_trips,
           (SELECT count(*) FROM guest_trips WHERE past AND NOT protected AND sent) AS sent_trips,
           (SELECT count(*) FROM guest_sessions WHERE due) AS sessions,
           ({CONTACTS}) AS contacts,
           (SELECT count(*) FROM guest_trips WHERE past AND protected) AS protected,
           (SELECT count(*) FROM guest_trips WHERE past AND unverified) AS protected_unverified,
           (SELECT count(*) FROM tripplanner.trip_events e
              JOIN guest_trips t ON t.trip_id = e.trip_id WHERE t.past AND NOT t.protected) AS events"""


def units_sql(readable: dict[str, bool], scoped: bool = False) -> str:
    """The sessions with something to delete, oldest first."""
    limit = "" if scoped else f" LIMIT {retention.RUN_MAX_UNITS}"
    return f"""{due_ctes(readable, scoped)}
    SELECT g.id, g.due, g.customer_id, g.trip_ids,
           (SELECT count(*) FROM guest_trips t WHERE t.trip_id = ANY (g.trip_ids) AND t.sent) AS sent_trips
      FROM guest_sessions g WHERE g.due OR cardinality(g.trip_ids) > 0 ORDER BY g.last_at, g.id{limit}"""


LOCK_SESSIONS_SQL = "SELECT id FROM tripplanner.sessions WHERE id = ANY ($1::uuid[]) FOR UPDATE SKIP LOCKED"
DELETE_EVENTS_SQL = "DELETE FROM tripplanner.trip_events WHERE trip_id = ANY ($1::uuid[])"
DELETE_DRAFTS_SQL = "DELETE FROM tripplanner.trip_drafts WHERE id = ANY ($1::uuid[])"
DELETE_SESSIONS_SQL = "DELETE FROM tripplanner.sessions WHERE id = ANY ($1::uuid[])"
# $1 the sent cutoff, $2 the most rows, $3 the contacts of the sessions this run deleted, $4 only those.
LOCK_CONTACTS_SQL = """
    SELECT c.id FROM tripplanner.customers c
     WHERE c.created_at < $1::timestamptz AND (NOT $4 OR c.id = ANY ($3::uuid[]))
       AND NOT EXISTS (SELECT 1 FROM tripplanner.sessions s WHERE s.customer_id = c.id)
     ORDER BY c.created_at, c.id LIMIT $2 FOR UPDATE SKIP LOCKED
"""
# Read again after the lock: a session linked meanwhile keeps the contact.
DELETE_CONTACTS_SQL = """
    DELETE FROM tripplanner.customers c WHERE c.id = ANY ($1::uuid[])
       AND NOT EXISTS (SELECT 1 FROM tripplanner.sessions s WHERE s.customer_id = c.id)
"""


async def _delete(conn: Any, readable: dict[str, bool], args: tuple, limit: int, done: dict[str, int]) -> None:
    """Delete at most ``limit`` candidates, one transaction per batch; ``done`` holds what is committed."""
    units = [r["id"] for r in await conn.fetch(units_sql(readable), *args)]
    contacts: set = set()
    left, full = limit, False
    for batch in retention.batches(units):
        if full:
            break
        async with conn.transaction():
            await conn.execute(f"SET LOCAL statement_timeout = '{retention.BATCH_STATEMENT_TIMEOUT}'")
            locked = [r["id"] for r in await conn.fetch(LOCK_SESSIONS_SQL, batch)]
            trips, sessions, sent = [], [], 0
            for r in await conn.fetch(units_sql(readable, scoped=True), *args, locked):
                cost = len(r["trip_ids"]) + bool(r["due"])
                if cost > left:
                    full = True
                    break
                left -= cost
                sent += r["sent_trips"]
                trips += r["trip_ids"]
                if r["due"]:
                    sessions.append(r["id"])
                    if r["customer_id"] is not None:
                        contacts.add(r["customer_id"])
            events = retention.touched(await conn.execute(DELETE_EVENTS_SQL, trips))
            await conn.execute(DELETE_DRAFTS_SQL, trips)
            retention.touched(await conn.execute(DELETE_SESSIONS_SQL, sessions), len(sessions))
        for part, n in (("unsent_trips", len(trips) - sent), ("sent_trips", sent), ("sessions", len(sessions)),
                        ("events", events)):
            done[part] += n
    if left and not full:
        async with conn.transaction():
            await conn.execute(f"SET LOCAL statement_timeout = '{retention.BATCH_STATEMENT_TIMEOUT}'")
            ids = [r["id"] for r in await conn.fetch(LOCK_CONTACTS_SQL, args[1], left, list(contacts),
                                                     args[3] is not None)]
            n = retention.touched(await conn.execute(DELETE_CONTACTS_SQL, ids))
        done["contacts"] += n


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
    args = (cut["guest_trips"], cut["sent_trips"], pilots, only)
    found = await conn.fetchrow(count_sql(readable), *args)
    result: dict[str, Any] = {
        "kind": KIND, "action": "delete", "mode": "live" if live else "dry_run", "trigger": payload["trigger"],
        "windows": days, "cutoffs": {part: c.isoformat() for part, c in cut.items()},
        "synthetic_only": payload["synthetic_only"],
        "candidates_total": sum(found[p] for p in PARTS), "candidates": {p: found[p] for p in PARTS},
        "candidate_events": found["events"], "protected_total": found["protected"],
        "protected_unverified": found["protected_unverified"], "reference_views": readable,
        "limit_rows": payload["max_rows"] if live else 0, "affected_total": 0,
    }
    if live:
        done = dict.fromkeys((*PARTS, "events"), 0)
        error = None
        try:
            await _delete(conn, readable, args, payload["max_rows"], done)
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
