"""AA-1443 (go-live gate GL-28) — job kind ``tp_synthetic_traveller_seed``: create one invented traveller of a synthetic
tenant on Dev, so the traveller erasure drill (``tp_traveller_erase``) has a subject.

Why. A real traveller of an agency tenant is created only through that agency's planner, behind the BFF-signed tenant
assertion; no operator tool could make one for the E2E tenant, so the GL-28 drill on Dev had no subject. This kind
makes one from an operator ``enqueue``, never from a schedule.

**Payload**::

    {"tenant_id": "<uuid>" | "tenant_slug": "<slug>", "seed_key": "<label>"}

``seed_key`` (1 to 40 of ``a-z``, ``0-9``, ``-``) names the traveller: every id is a UUIDv5 of the tenant and the key,
so a second run with the same key creates nothing (``created`` all zero) and returns the same ids; a run after the
traveller was erased creates it again (a new drill).

**What it writes** (role ``tripplanner`` under the jobs system scope, tp-028), synthetic values only: one
``tripplanner.customers`` row (name ``SYNTHETIC drill traveller <key>``, an ``example.invalid`` e-mail, no phone, no
contact consent), one ``tripplanner.sessions`` row of the tenant linked to it (no guest token), one
``tripplanner.trip_drafts`` row (status draft, empty itinerary) and two ``tripplanner.trip_events`` rows of that trip
(``add_day`` free days with a synthetic note), all with the tenant's id.

**Guards (fail closed; a refusal is a result with ``attention: true``, never a change).** Only where ``ENVIRONMENT``
is dev, test or local (an allowlist, as ``outbox_redact.override_gate``): prod or production is ``prod_refused``, an
unset or any other value ``environment_refused``; never the AA-hosted tenant (``aa_hosted_refused``); and only a
tenant CIS marks synthetic (:func:`backend.jobs.tenant_target.markers`): the pilot is ``pilot_refused``, a tenant not
marked synthetic ``not_synthetic``, no readable marker ``tenant_markers_unknown``.

**Result**: ids and counts only (DM-6.3): ``tenant_id``, ``customer_id``, ``session_id``, ``trip_id`` and the rows
created per table. Pass ``customer_ids: [customer_id]`` to ``tp_traveller_erase``.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Mapping
from typing import Any, Optional

from backend import config
from backend.jobs import tenant_target
from backend.jobs.queue import Job
from backend.jobs.runner import PermanentError
from backend.shared import observability, tenant

KIND = "tp_synthetic_traveller_seed"
MAX_ATTEMPTS = 1  # technical-constant: job runner mechanics (an operator drill step, one attempt)
PROD_ENVIRONMENTS = frozenset({"prod", "production"})
# The seed writes rows, so it runs only in a named non-prod environment (allowlist: an unset or misspelt value refuses).
SEED_ENVIRONMENTS = frozenset({"dev", "test", "local"})
PAYLOAD_KEYS = frozenset({"tenant_id", "tenant_slug", "seed_key"})
SEED_KEY_RE = re.compile(r"^[a-z0-9-]{1,40}$")
# The namespace of this kind's ids (a fixed UUIDv5 of the kind name): ids depend on the tenant and the key only.
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "aa-tripplanner:" + KIND)
EVENTS = 2  # technical-constant: the shape of the invented trip (two free days), not a limit

Environ = Mapping[str, str]

CUSTOMER_SQL = (
    "INSERT INTO tripplanner.customers (id, name, email, created_at, contact_consent)"
    " VALUES ($1::uuid, $2, $3, now(), false) ON CONFLICT (id) DO NOTHING"
)
SESSION_SQL = (
    "INSERT INTO tripplanner.sessions (id, customer_id, tenant_id) VALUES ($1::uuid, $2::uuid, $3::uuid)"
    " ON CONFLICT (id) DO NOTHING"
)
DRAFT_SQL = (
    "INSERT INTO tripplanner.trip_drafts (id, session_id, status, itinerary, tenant_id)"
    " VALUES ($1::uuid, $2::uuid, 'draft', '[]'::jsonb, $3::uuid) ON CONFLICT (id) DO NOTHING"
)
# The events have a serial id: they are written only while the trip has none, so a second run adds nothing.
EVENT_SQL = (
    "INSERT INTO tripplanner.trip_events (trip_id, session_id, event_type, payload, tenant_id)"
    " VALUES ($1::uuid, $2::uuid, 'add_day', $3::jsonb, $4::uuid)"
)
TRIP_HAS_EVENTS_SQL = "SELECT EXISTS (SELECT 1 FROM tripplanner.trip_events WHERE trip_id = $1::uuid) AS has_events"


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def environment_refusal(environ: Environ) -> Optional[str]:
    """None when this process may seed; otherwise the refusal code. Reads the raw environ with no default."""
    env = (environ.get("ENVIRONMENT") or "").strip().lower()
    if env in SEED_ENVIRONMENTS:
        return None
    return "prod_refused" if env in PROD_ENVIRONMENTS else "environment_refused"


def validate_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PermanentError("payload must be an object")
    unknown = sorted(set(payload) - PAYLOAD_KEYS)
    if unknown:
        raise PermanentError("unknown payload keys: " + ", ".join(unknown))
    key = payload.get("seed_key")
    if not isinstance(key, str) or not SEED_KEY_RE.match(key):
        raise PermanentError("seed_key must be 1 to 40 of a-z, 0-9 and -")
    return payload


def ids(tenant_id: str, seed_key: str) -> dict[str, str]:
    """The traveller's ids: UUIDv5 of the tenant, the key and the row kind (stable across runs)."""
    return {name: str(uuid.uuid5(NAMESPACE, f"{tenant_id}:{seed_key}:{name}"))
            for name in ("customer_id", "session_id", "trip_id")}


async def guard(conn: Any, tenant_id: str, *, environ: Environ) -> None:
    refusal = environment_refusal(environ)
    if refusal:
        raise Refused(refusal)
    if config.is_aa_hosted(tenant_id):
        raise Refused("aa_hosted_refused")
    marks = await tenant_target.markers(conn, tenant_id)
    if marks is None:
        raise Refused("tenant_markers_unknown")
    if marks.is_pilot:
        raise Refused("pilot_refused")
    if not marks.is_synthetic:
        raise Refused("not_synthetic")


def _inserted(status: str) -> int:
    match = re.fullmatch(r"INSERT 0 (\d+)", status or "")
    if not match:
        raise RuntimeError("unexpected statement status")
    return int(match.group(1))


async def seed(conn: Any, tenant_id: str, seed_key: str) -> dict[str, Any]:
    made = ids(tenant_id, seed_key)
    customer, session, trip = made["customer_id"], made["session_id"], made["trip_id"]
    # Synthetic values only: the name follows the Dev test-data naming rule, the e-mail domain never delivers.
    name = f"SYNTHETIC drill traveller {seed_key}"
    email = f"synthetic-{customer}@example.invalid"
    created = {"tripplanner.customers": 0, "tripplanner.sessions": 0, "tripplanner.trip_drafts": 0,
               "tripplanner.trip_events": 0}
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"{KIND}:{tenant_id}:{seed_key}")
        created["tripplanner.customers"] = _inserted(await conn.execute(CUSTOMER_SQL, customer, name, email))
        created["tripplanner.sessions"] = _inserted(await conn.execute(SESSION_SQL, session, customer, tenant_id))
        created["tripplanner.trip_drafts"] = _inserted(await conn.execute(DRAFT_SQL, trip, session, tenant_id))
        if not await conn.fetchval(TRIP_HAS_EVENTS_SQL, trip):
            for n in range(EVENTS):
                payload = json.dumps({"day_id": str(uuid.uuid5(NAMESPACE, f"{trip}:day:{n}")), "kind": "free_day",
                                      "after_component_id": None, "note": f"SYNTHETIC drill day {n + 1}"})
                created["tripplanner.trip_events"] += _inserted(
                    await conn.execute(EVENT_SQL, trip, session, payload, tenant_id))
    return {**made, "created": created}


async def run(pool: Any, job: Job, *, environ: Optional[Environ] = None) -> dict[str, Any]:
    payload = validate_payload(job.payload)
    env = os.environ if environ is None else environ
    async with pool.acquire() as conn, tenant.system_scope(conn, op=KIND):
        tenant_id = await tenant_target.resolve(conn, {k: v for k, v in payload.items() if k != "seed_key"})
        try:
            await guard(conn, tenant_id, environ=env)
            result = {"status": "ok", "tenant_id": tenant_id, "seed_key": payload["seed_key"],
                      **await seed(conn, tenant_id, payload["seed_key"])}
        except Refused as refused:
            result = {"status": "refused", "error_code": refused.code, "tenant_id": tenant_id, "attention": True}
    observability.emit("synthetic_traveller_seed", job_id=job.id, status=result["status"],
                       error_code=result.get("error_code"), created=result.get("created"))
    return result
