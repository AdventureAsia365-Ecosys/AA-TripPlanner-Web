"""AA-1186 — is the planning chat offered on this planner? One rule, read by the chat route (backend/assembly/handler.py
``_chat``) and by the answers that tell the planner page what to show (backend/browse/handler.py).

The setting ``tripplanner.ai.plan_chat_enabled`` (CIS Platform › Settings, TripPlanner tab; a platform value and one
value per agency). In force for an agency:

  1. its own value, when it has one;
  2. off while CIS marks it as a pilot (``catalog.v_tenant_tripplanner_v1.is_pilot``, contract tenant.entitlements.v1
     1.14), whatever the platform value says: a pilot gets the chat only when an administrator turns it on for it;
  3. the platform value (default on).

**Fails closed for an agency**: the settings view unreadable (or the key not seeded, or the agency's own value refused),
or the pilot marker unreadable (the column not there yet, any read error, no row) = off, with one log line. Adventure
Asia's own planner (``tenant_budget.exempt``: the bare path and the AA-hosted tenant) is no agency: it follows the
setting and keeps the code default (on) when the setting cannot be read.

The marker is not ``catalog.v_tenant_erasure_v1.is_pilot``: that view has a row per erasure request only.
"""
from __future__ import annotations

from typing import Any, Optional

from backend.shared import observability, settings, tenant_budget

REASON_OFF = "off"                       # the stable `reason` of a refused chat turn
VIEW = "catalog.v_tenant_tripplanner_v1"
# Column names, never * (the CIS test test_aa1186_migration_plan_chat_switch.py runs this statement as tripplanner).
PILOT_SQL = f"SELECT is_pilot FROM {VIEW} WHERE tenant_id = $1::uuid"  # noqa: S608 — a constant view name


def _unreadable(what: str, error: Optional[str]) -> bool:
    observability.emit("plan_chat_switch_unreadable", level="error", what=what, error=error)
    return False


async def enabled(db: Any, tenant_id: Optional[str]) -> bool:
    """Whether the chat is on for ``tenant_id`` (None: the bare path). Reads the settings snapshot of this request
    (``settings.refresh`` ran in the Lambda adapter) and at most one row of the tenant view. Never raises."""
    if tenant_budget.exempt(tenant_id):
        return bool(settings.get(settings.PLAN_CHAT_ENABLED, tenant_id))
    if not settings.readable(settings.PLAN_CHAT_ENABLED, tenant_id):
        return _unreadable("setting", settings.status()["error"])
    value, source, _version = settings.resolve(settings.PLAN_CHAT_ENABLED, tenant_id)
    if source == "tenant" or not value:
        return bool(value)
    try:
        row = await db.fetchrow(PILOT_SQL, tenant_id)
    except Exception as e:  # noqa: BLE001 — only the type is logged; an unknown marker is a pilot's (off)
        return _unreadable("pilot_marker", type(e).__name__)
    if row is None or row["is_pilot"] is None:
        return _unreadable("pilot_marker", None)
    return not row["is_pilot"]


async def refusal(db: Any, tenant_id: Optional[str]) -> Optional[str]:
    """None while the chat is on, else ``REASON_OFF`` (the first money gate of a chat turn, handler ``_chat_gate``)."""
    return None if await enabled(db, tenant_id) else REASON_OFF
