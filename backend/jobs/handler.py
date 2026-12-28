"""AA-861 — the TripPlanner jobs Lambda (``aa-tripplanner-<env>-jobs``): the worker of ``tripplanner.job``.

Root ADR 0003a decision 4: a Lambda-only owner runs its worker as a scheduled Lambda that claims from its own table;
the EventBridge Scheduler rule only wakes it (AA-CIS-Infra ``accounts/aa365/tripplanner_jobs.tf``, daily). No API
Gateway route reaches this function: it is invoked by the scheduler or by an operator's ``aws lambda invoke`` (IAM).
Same zip as browse and assembly (``backend/package_lambdas.sh``), its own role (DB secret only: no Bedrock, no edge
key, no SES).

Events (``op``; the scheduler sends ``{"op": "tick", "source": "aa-861-daily"}``):

``tick``
    Queue today's scheduled run of every daily kind (idempotency key per kind and UTC day, so a second tick the same
    day queues nothing), then run due jobs. Raises :class:`JobsNeedAttention` after the work when a job failed or a
    retention run was HELD, so the invocation counts as an error (the Errors alarm mails the alert topic; the
    scheduler target has no retry, nothing runs twice).
``enqueue``
    ``{"op": "enqueue", "kind": "<kind>", "payload": {...}}``: queue one manual run (the kind validates its payload
    when it runs; a retention payload without ``"dry_run": false`` is a DRY RUN) and run due jobs at once, so the
    answer carries the result. ``created_by`` is ``operator:lambda-invoke``.
``run``
    Run due jobs only.
``status``
    The 20 latest jobs of every registered kind (ids, status, counts; read only), and ``retention`` (AA-1475): per
    retention kind its dry-run switch, its windows and the mode, candidates and affected count of its last run.
``settings``
    S279 L5 (AA-1096): what this container serves from the admin-editable settings (``backend/shared/settings.py``,
    read from ``catalog.v_app_settings_v1``): each key's value, source (tenant / platform / fallback / env) and version,
    and the daily AI cap with its source (``app_profile`` once the CIS app profile sets it, else ``env``). Read only.
``restore_drill``
    ``{"op": "restore_drill", "payload": {"tenant_id" | "tenant_slug", "backup_id"}}``: the same as an ``enqueue`` of
    ``tp_tenant_restore_drill`` (AA-1093): load a tenant backup into ``pg_temp``, compare, roll back.
``erasure_feed``
    AA-1093 follow-up (S279): read the CIS erasure request feed (``catalog.v_tenant_erasure_v1``) and queue one
    ``tp_tenant_erase`` job per new (request, round, phase) of TripPlanner (``trigger: feed``, idempotency key per
    request, round and phase, so a request is queued once), then run due ``tp_tenant_erase`` jobs only (no other
    kind: their cadence stays the daily tick's). Woken every 5 minutes by its own EventBridge schedule
    (``{"op": "erasure_feed", "source": "aa-1093-erasure-feed"}``, AA-CIS-Infra ``tripplanner_jobs.tf``) and callable by
    an operator. Answer ``{"feed": "no_feed" | "feed_shape_unknown" | "feed", "due", "queued", "jobs"}``; raises
    :class:`JobsNeedAttention` like ``tick`` when an erase job it ran failed or refused an apply. A view without the
    contract columns is reported by the daily tick (attention), not every 5 minutes.

AA-1093 (tenant offboarding, part 2 and 3 of the root plan): ``tp_tenant_erase`` (daily: the CIS request feed when it
exists; by ``enqueue``: an operator drill), ``tp_tenant_backup`` (daily: the tenants CIS marks ``is_pilot``, D11,
``no_feed`` until a marker view is readable; by ``enqueue``: one tenant) and ``tp_tenant_restore_drill`` (by
``enqueue`` / op ``restore_drill``).

AA-1443 (GL-28): ``tp_traveller_erase`` (by ``enqueue``: one traveller, DRY RUN first) and
``tp_synthetic_traveller_seed`` (by ``enqueue``, never in prod: one invented traveller of a tenant CIS marks synthetic,
the subject of the Dev erasure drill).

AA-1475: ``tp_retention_trips`` and ``tp_retention_accounts`` (daily, DRY RUN only; by ``enqueue``: a DRY RUN, or a live
run with the approved count while the kind's dry-run switch is off; ``backend/jobs/retention.py``).

Every answer is ids, statuses and counts only (DM-6.3); the log lines are ``job_*`` / ``jobs_*`` events.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional

from backend import config
from backend.jobs import (
    accounts_retention,
    lead_deliver,
    outbox_redact,
    queue,
    rate_counter_purge,
    retention,
    runner,
    synthetic_traveller_seed,
    tenant_backup,
    tenant_erase,
    tenant_restore_drill,
    traveller_erase,
    trips_retention,
)
from backend.shared import app_profile, observability, settings, tenant

# kind -> handler(pool, job). Every kind matches '^tp_[a-z0-9_]+$' (tp-021 job_kind_chk, owners.yaml tp_).
HANDLERS: dict[str, runner.Handler] = {
    outbox_redact.KIND: outbox_redact.run,
    rate_counter_purge.KIND: rate_counter_purge.run,  # AA-1015: tripplanner.ai_rate_counter windows > 2 days
    lead_deliver.KIND: lead_deliver.run,  # AA-1038 slice 3: the lead hold (<= 7 days), rejected leads, retries
    tenant_erase.KIND: tenant_erase.run,  # AA-1093: the TripPlanner part of the tenant offboarding saga
    tenant_backup.KIND: tenant_backup.run,  # AA-1093: one tenant's rows to the gold bucket (exports/, 7 days)
    tenant_restore_drill.KIND: tenant_restore_drill.run,  # AA-1093: a backup into pg_temp, compared, rolled back
    traveller_erase.KIND: traveller_erase.run,  # AA-1443: one traveller's erasure (operator enqueue, DRY RUN first)
    synthetic_traveller_seed.KIND: synthetic_traveller_seed.run,  # AA-1443: a synthetic traveller for the Dev drill
    trips_retention.KIND: trips_retention.run,  # AA-1475: guest trips, sessions and contacts past their window
    accounts_retention.KIND: accounts_retention.run,  # AA-1475: unused traveller accounts (anonymised)
}
# Kinds the daily tick queues: kind -> (payload, max_attempts, idempotency key of a UTC day).
DAILY: dict[str, tuple[dict[str, Any], int, Callable[[date], str]]] = {
    outbox_redact.KIND: ({"trigger": "schedule"}, outbox_redact.MAX_ATTEMPTS, outbox_redact.schedule_key),
    rate_counter_purge.KIND: ({"trigger": "schedule"}, rate_counter_purge.MAX_ATTEMPTS,
                              rate_counter_purge.schedule_key),
    lead_deliver.KIND: ({"trigger": "schedule"}, lead_deliver.MAX_ATTEMPTS, lead_deliver.schedule_key),
    tenant_erase.KIND: ({"trigger": "schedule"}, tenant_erase.MAX_ATTEMPTS, tenant_erase.schedule_key),
    # AA-1093 D11: back up the tenants CIS marks is_pilot (no_feed, nothing done, until a marker view is readable)
    tenant_backup.KIND: ({"trigger": "schedule"}, tenant_backup.MAX_ATTEMPTS, tenant_backup.schedule_key),
    # AA-1475: the daily run of these two is a DRY RUN, always
    trips_retention.KIND: ({"trigger": "schedule"}, trips_retention.MAX_ATTEMPTS, trips_retention.schedule_key),
    accounts_retention.KIND: ({"trigger": "schedule"}, accounts_retention.MAX_ATTEMPTS,
                              accounts_retention.schedule_key),
}
MAX_ATTEMPTS: dict[str, int] = {outbox_redact.KIND: outbox_redact.MAX_ATTEMPTS,
                                rate_counter_purge.KIND: rate_counter_purge.MAX_ATTEMPTS,
                                lead_deliver.KIND: lead_deliver.MAX_ATTEMPTS,
                                tenant_erase.KIND: tenant_erase.MAX_ATTEMPTS,
                                tenant_backup.KIND: tenant_backup.MAX_ATTEMPTS,
                                tenant_restore_drill.KIND: tenant_restore_drill.MAX_ATTEMPTS,
                                traveller_erase.KIND: traveller_erase.MAX_ATTEMPTS,
                                synthetic_traveller_seed.KIND: synthetic_traveller_seed.MAX_ATTEMPTS,
                                trips_retention.KIND: trips_retention.MAX_ATTEMPTS,
                                accounts_retention.KIND: accounts_retention.MAX_ATTEMPTS}
SCHEDULER = "scheduler:tp-jobs-daily"
FEED_SCHEDULER = "scheduler:tp-erasure-feed"
FEED_SOURCE = "aa-1093-erasure-feed"    # the "source" of the erasure feed schedule's event (AA-CIS-Infra)
OPERATOR = "operator:lambda-invoke"
OPS = ("tick", "enqueue", "run", "status", "restore_drill", "settings", "erasure_feed")
# Payload triggers an operator enqueue may not use: each belongs to its scheduler path.
RESERVED_TRIGGERS = {"schedule": "trigger 'schedule' is reserved for the daily tick",
                     tenant_erase.FEED_TRIGGER: "trigger 'feed' is reserved for the op erasure_feed"}
# Ops that are an enqueue of one fixed kind (AA-1093).
OP_KINDS = {"restore_drill": tenant_restore_drill.KIND}
ATTENTION_MODES = ("held",)


class JobsNeedAttention(Exception):
    """A scheduled run finished with a failed job or a HELD retention run (the message names job ids only)."""


def _worker(context: Any) -> str:
    name = os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "tripplanner-jobs-local")
    request = getattr(context, "aws_request_id", None) or "local"
    return f"{name}:{request}"[:200]


def _time_left(context: Any) -> Callable[[], float]:
    getter = getattr(context, "get_remaining_time_in_millis", None)
    if callable(getter):
        return lambda: getter() / 1000.0
    return lambda: 600.0


def attention(jobs: list[dict[str, Any]]) -> list[str]:
    """Ids of the jobs a scheduled run must report: failed, lost, re-queued after an error, a HELD retention run, or a
    result that asks."""
    out = []
    for j in jobs:
        result = j.get("result") or {}
        # A result may also ask for attention itself (tp_lead_deliver: a lead expired undelivered, AA-1038). A run
        # that raised and was re-queued (attempts left, e.g. tp_lead_deliver) is reported now, not only at its end.
        if (j.get("status") in ("failed", "lost") or j.get("error") or result.get("mode") in ATTENTION_MODES
                or result.get("attention")):
            out.append(j["job_id"])
    return out


async def queue_daily(pool: Any, today: date) -> list[str]:
    queued = []
    async with pool.acquire() as conn:
        for kind, (payload, attempts, key) in DAILY.items():
            job_id = await queue.enqueue(conn, kind, dict(payload), created_by=SCHEDULER, idempotency_key=key(today),
                                         max_attempts=attempts)
            if job_id:
                queued.append(job_id)
    return queued


async def erasure_feed(event: dict[str, Any], *, pool: Any, worker: str,
                       time_left: Callable[[], float]) -> dict[str, Any]:
    """Op ``erasure_feed``: queue the new CIS erasure requests, then run due ``tp_tenant_erase`` jobs only."""
    emit = observability.emit
    created_by = FEED_SCHEDULER if event.get("source") == FEED_SOURCE else OPERATOR
    fed = await tenant_erase.queue_feed(pool, created_by=created_by)
    emit("jobs_queued", op="erasure_feed", queued=len(fed["queued"]))
    ran = await runner.run_due(pool, {tenant_erase.KIND: HANDLERS[tenant_erase.KIND]}, worker=worker,
                               time_left=time_left, emit=emit)
    needs = attention(ran["jobs"])
    emit("jobs_run", op="erasure_feed", feed=fed["feed"], queued=len(fed["queued"]), ran=len(ran["jobs"]),
         attention=len(needs), **ran["reaped"])
    if needs:
        raise JobsNeedAttention(f"jobs need attention: {', '.join(needs)}")
    return {"op": "erasure_feed", **fed, **ran}


async def settings_status(pool: Any) -> dict[str, Any]:
    """Op ``settings``: the settings this container serves and the daily AI cap with its source (values, sources and
    versions only)."""
    profile = await app_profile.current(pool)
    cap = profile.default_daily_budget_usd
    daily = ({"cap_usd": cap, "source": "app_profile"} if cap is not None
             else {"cap_usd": float(config.TP_DAILY_SPEND_CAP_USD), "source": "env"})
    out = {"op": "settings", **settings.status(), "daily_cap": {**daily, "profile_source": profile.source}}
    observability.emit("jobs_settings", source=out["source"], daily_cap_source=daily["source"],
                       daily_cap_usd=daily["cap_usd"])
    return out


def _enqueue_refusal(op: str, event: dict[str, Any]) -> Optional[str]:
    """The error of an operator enqueue (op ``enqueue`` or an op of :data:`OP_KINDS`) that is not queued, or None."""
    if (OP_KINDS.get(op) or event.get("kind")) not in HANDLERS:
        return f"unknown kind; one of {sorted(HANDLERS)}"
    payload = event.get("payload") or {}
    if not isinstance(payload, dict):
        return "payload must be an object"
    return (RESERVED_TRIGGERS.get(str(payload.get("trigger")))
            or retention.switch_refusal(event.get("kind"), payload))


async def serve(event: dict[str, Any], *, pool: Any, worker: str, time_left: Callable[[], float],
                today: Optional[date] = None) -> dict[str, Any]:
    """Handle one jobs event. ``pool`` is the asyncpg pool (one connection)."""
    op = event.get("op")
    if op not in OPS:
        return {"error": f"unknown op; one of {list(OPS)}"}
    emit = observability.emit
    # AA-1038: tenant-less ON PURPOSE. The kinds that touch tripplanner.outbox (the outbox redaction and the lead
    # delivery) work across every tenant: since tp-028 (FORCE row-level security, strict tenant policies) a connection
    # without a tenant context sees no row there, so each of them opens tenant.system_scope (policy outbox_system)
    # for its run. The queue (tripplanner.job) and the rate-counter purge read tables without row-level security.
    tenant.system_context(op)
    await settings.refresh(pool)                  # S279 L5: e.g. the lead hold of tp_lead_deliver (cached 25 s)
    if op == "settings":
        return await settings_status(pool)
    if op == "status":
        async with pool.acquire() as conn:
            return {"op": op, "jobs": await queue.recent(conn, sorted(HANDLERS)),
                    "retention": await retention.status(conn)}
    if op == "erasure_feed":
        return await erasure_feed(event, pool=pool, worker=worker, time_left=time_left)
    queued: list[str] = []
    if op == "tick":
        queued = await queue_daily(pool, today or datetime.now(timezone.utc).date())
    elif op == "enqueue" or op in OP_KINDS:
        refused = _enqueue_refusal(op, event)
        if refused:
            return {"error": refused}
        kind = OP_KINDS.get(op) or event["kind"]
        async with pool.acquire() as conn:
            job_id = await queue.enqueue(conn, kind, event.get("payload") or {}, created_by=OPERATOR,
                                         max_attempts=MAX_ATTEMPTS[kind])
        queued = [job_id] if job_id else []
    emit("jobs_queued", op=op, queued=len(queued))
    ran = await runner.run_due(pool, HANDLERS, worker=worker, time_left=time_left, emit=emit)
    answer = {"op": op, "queued": queued, **ran}
    needs = attention(ran["jobs"])
    emit("jobs_run", op=op, queued=len(queued), ran=len(ran["jobs"]), attention=len(needs), **ran["reaped"])
    if op == "tick" and needs:
        raise JobsNeedAttention(f"jobs need attention: {', '.join(needs)}")
    return answer


def _handle(event, context):  # pragma: no cover - thin AWS adapter
    import asyncio

    from backend.shared import db

    if "requestContext" in event:  # no API Gateway route reaches this function; refuse one anyway
        return {"error": "not an HTTP function"}

    async def go():
        return await serve(event, pool=await db.get_pool(), worker=_worker(context), time_left=_time_left(context))

    # Timestamps in the answer become ISO strings: the Lambda runtime serialises the return value with plain json.
    return json.loads(json.dumps(asyncio.get_event_loop().run_until_complete(go()), default=str))


handler = observability.instrument(_handle, "jobs", lambda method, path: "jobs")
