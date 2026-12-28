"""S279 thresholds lane L5 (AA-1096): TripPlanner's admin-editable settings, read from the CIS contract view
``catalog.v_app_settings_v1`` (CIS migration 415; rows of ``shared.setting_definition`` / ``shared.setting_value`` with
app ``tripplanner``, CIS 407 / 414). The administrator edits them on the CIS admin page Platform › Settings
(TripPlanner tab; maker-checker, audited); the TripPlanner daily AI cap is not here: its one source is the app profile
(``backend/shared/app_profile.py``, AI gateway › App profiles).

    from backend.shared import settings
    await settings.refresh(db)                                   # once per request / job run (cached)
    settings.get(settings.RATE_NARRATE_PER_HOUR)                 # sync: the last snapshot, never the database
    settings.get(settings.LEAD_TENANT_DAILY_CAP, tenant_id)      # a tenant override when the view has one

Resolution of ``get(key, tenant_id=None)``:
  1. the view's row of the tenant (``tenant_id`` given; only the keys with a per-tenant scope have such rows);
  2. the view's platform row (the approved value in force, else the CIS default as version 0);
  3. the fallback: the code default (the module attribute of ``backend/config.py``; ``backend/tests/test_s279_settings.py``
     pins it equal to the CIS seed).
No env var takes part (AA-1096 l5): the env fallbacks and the ``TP_SETTINGS_ENV_FIRST`` emergency switch were kept for
one release and are gone.
A value from the view that breaks its definition here (type, bounds) is refused (one ``settings_value_refused`` error
line) and the fallback is served.

Cache: one snapshot of the view per container, re-read when older than ``CACHE_TTL_SECONDS`` (25 s, inside the 20-30 s
window of the lane). Feature-detected: the view missing or not granted yet (SQLSTATE 42P01 / 42501, CIS 415 not
applied) keeps the fallbacks and retries after ``VIEW_RETRY_SECONDS``; any other read error keeps the last good
snapshot (or the fallbacks) and retries after ``FAILURE_TTL_SECONDS`` (one ``settings_unreadable`` error line). A read
never raises. The read runs in a savepoint when ``db`` is a connection, so a failed read never aborts the caller's
transaction.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from backend import config
from backend.shared import observability

APP = "tripplanner"
VIEW = "catalog.v_app_settings_v1"
# Column names, never *, so a column CIS appends changes nothing (contract v1).
SETTINGS_SQL = (f"SELECT key, value::text AS value_text, version, tenant_id::text AS tenant_id "  # noqa: S608
                f"FROM {VIEW} WHERE app = '{APP}'")
CACHE_TTL_SECONDS = 25.0  # technical-constant: reader cache inside the lane's 20-30 s window (CIS cache_s is 30)
FAILURE_TTL_SECONDS = 60.0  # technical-constant: retry pace after a read error (the app profile's)
VIEW_RETRY_SECONDS = 300.0  # technical-constant: retry pace while the view is not migrated (the app profile's)
_MISSING_VIEW_STATES = ("42P01", "42501")

RATE_NARRATE_PER_HOUR = "tripplanner.rate.narrate_per_hour"
RATE_SEARCH_PER_MINUTE = "tripplanner.rate.search_per_minute"
RATE_SIGNED_IN_FACTOR = "tripplanner.rate.signed_in_factor"
RATE_SEND_PER_HOUR = "tripplanner.rate.send_per_hour"
RATE_SEND_IP_PER_HOUR = "tripplanner.rate.send_ip_per_hour"
RATE_CHAT_PER_HOUR = "tripplanner.rate.chat_per_hour"
RATE_CHAT_IP_PER_HOUR = "tripplanner.rate.chat_ip_per_hour"
PLAN_CHAT_MONTHLY_CAP_USD = "tripplanner.spend.plan_chat_monthly_cap_usd"
PLAN_CHAT_TENANT_MONTHLY_CAP_USD = "tripplanner.spend.plan_chat_tenant_monthly_cap_usd"
LEAD_TENANT_DAILY_CAP = "tripplanner.leads.tenant_daily_cap"
LEAD_HOLD_DAYS = "tripplanner.leads.hold_days"
NARRATION_CACHE_TTL_HOURS = "tripplanner.ai.narration_cache_ttl_hours"
NARRATION_MAX_TOKENS = "tripplanner.ai.narration_max_tokens"
PLAN_CHAT_MAX_STEPS = "tripplanner.ai.plan_chat_max_steps"
PLAN_CHAT_MAX_TOKENS = "tripplanner.ai.plan_chat_max_tokens"
PLAN_CHAT_ENABLED = "tripplanner.ai.plan_chat_enabled"  # AA-1186: the chat, per agency (plan_chat_switch.py)
ADVISOR_HANDOFF_DEMO = "tripplanner.handoff.advisor_demo"
REQUIRE_REGISTRATION = "tripplanner.handoff.require_registration"
SPEND_ENVIRONMENT = "tripplanner.spend.environment"  # AA-1126 (CIS 447): dev | prod
STAGE_CAP_COMPOSE_USD = "tripplanner.spend.stage_cap_compose_usd"  # AA-1126 (CIS 447): 0 = no stage cap
STAGE_CAP_SEARCH_USD = "tripplanner.spend.stage_cap_search_usd"
NEAR_CAP_PCT = "tripplanner.spend.near_cap_pct"
CONNECTION_SHARE_ENFORCE = "tripplanner.spend.connection_share_enforce"  # AA-1143 (CIS 456): log only by default
AGENCY_PRICES_STALE_HOURS = "tripplanner.prices.agency_stale_hours"  # AA-1152 (CIS 476)
SEARCH_MIN_SIMILARITY = "tripplanner.search.min_similarity"  # AA-1200 (CIS 511): planner search floor (English)
SEARCH_MIN_SIMILARITY_VI = "tripplanner.search.min_similarity_vi"  # AA-1200 (CIS 511): the Vietnamese planner's floor
PLANNER_DAYS_MIN = "tripplanner.planner.days_min"  # AA-1223 (CIS 516): the shortest trip a traveller can ask for
PLANNER_DAYS_MAX = "tripplanner.planner.days_max"  # AA-1223 (CIS 516): the longest
SHARED_TRIP_WORDING = "tripplanner.shared_trip.wording"  # AA-1347: next step and link preview of a shared trip
RETENTION_GUEST_TRIP_DAYS = "tripplanner.retention.guest_trip_days"  # AA-1475: the retention windows and switches
RETENTION_SENT_TRIP_DAYS = "tripplanner.retention.sent_trip_days"
RETENTION_INACTIVE_ACCOUNT_DAYS = "tripplanner.retention.inactive_account_days"
RETENTION_OUTBOX_REDACT_DAYS = "tripplanner.retention.outbox_redact_days"
RETENTION_TRIPS_DRY_RUN = "tripplanner.retention.trips_dry_run"
RETENTION_ACCOUNTS_DRY_RUN = "tripplanner.retention.accounts_dry_run"
SPEND_DEV, SPEND_PROD = "dev", "prod"
AGENCY_PLACEHOLDER = "{agency}"


@dataclass(frozen=True)
class Text:
    """One line of a "texts" setting. ``agency``: a line an agency's pages show, so it may hold ``{agency}`` (nothing
    else is ever filled in) and never names Adventure Asia (root ADR 0019 d10)."""

    name: str
    max_len: int
    agency: bool = False


# The lengths are layout and preview limits (a button on a 390 px phone, what chat apps show), not a business choice.
SHARED_TRIP_TEXTS = (
    Text("agency_action", 40, True), Text("agency_note", 200, True),
    Text("agency_preview_title", 70, True), Text("agency_preview_description", 200, True),
    Text("own_action", 40), Text("own_note", 200), Text("own_preview_title", 70), Text("own_preview_description", 200),
)


@dataclass(frozen=True)
class Setting:
    """One key: its type (int | float | bool | enum | texts), the bounds of its CIS definition and the config attribute that holds the
    fallback (the code default, equal to the CIS seed)."""

    key: str
    kind: str
    attr: str
    lo: Optional[float] = None
    hi: Optional[float] = None
    tenant_scoped: bool = False
    allowed: tuple = ()                    # kind "enum": the allowed values (AA-1126)
    texts: tuple[Text, ...] = ()           # kind "texts": the lines of the JSON object, all required (AA-1347)

    def fallback(self) -> Any:
        return getattr(config, self.attr)


SETTINGS: dict[str, Setting] = {s.key: s for s in (
    Setting(RATE_NARRATE_PER_HOUR, "int", "TP_RATE_NARRATE_PER_HOUR", 1, 200),
    Setting(RATE_SEARCH_PER_MINUTE, "int", "TP_RATE_SEARCH_PER_MINUTE", 1, 600),
    Setting(RATE_SIGNED_IN_FACTOR, "int", "TP_RATE_SIGNED_IN_FACTOR", 1, 10),
    Setting(RATE_SEND_PER_HOUR, "int", "TP_RATE_SEND_PER_HOUR", 1, 100),
    Setting(RATE_SEND_IP_PER_HOUR, "int", "TP_RATE_SEND_IP_PER_HOUR", 1, 500),
    Setting(RATE_CHAT_PER_HOUR, "int", "TP_RATE_CHAT_PER_HOUR", 1, 200),
    Setting(RATE_CHAT_IP_PER_HOUR, "int", "TP_RATE_CHAT_IP_PER_HOUR", 1, 1000),
    Setting(PLAN_CHAT_MONTHLY_CAP_USD, "float", "TP_PLAN_CHAT_MONTHLY_CAP_USD", 0, 200),
    Setting(PLAN_CHAT_TENANT_MONTHLY_CAP_USD, "float", "TP_PLAN_CHAT_TENANT_MONTHLY_CAP_USD", 0, 200,
            tenant_scoped=True),
    Setting(LEAD_TENANT_DAILY_CAP, "int", "TP_LEAD_TENANT_DAILY_CAP", 1, 5000, tenant_scoped=True),
    Setting(LEAD_HOLD_DAYS, "int", "LEAD_HOLD_DAYS", 3, 7),
    Setting(NARRATION_CACHE_TTL_HOURS, "int", "NARRATION_CACHE_TTL_HOURS", 1, 720),
    Setting(NARRATION_MAX_TOKENS, "int", "NARRATION_MAX_TOKENS", 400, 4000),
    Setting(PLAN_CHAT_MAX_STEPS, "int", "PLAN_CHAT_MAX_STEPS", 1, 5),
    Setting(PLAN_CHAT_MAX_TOKENS, "int", "PLAN_CHAT_MAX_TOKENS", 200, 2000),
    Setting(PLAN_CHAT_ENABLED, "bool", "PLAN_CHAT_ENABLED", tenant_scoped=True),
    Setting(ADVISOR_HANDOFF_DEMO, "bool", "ADVISOR_HANDOFF_DEMO"),
    Setting(REQUIRE_REGISTRATION, "bool", "REQUIRE_REGISTRATION_BEFORE_HANDOFF"),
    Setting(SPEND_ENVIRONMENT, "enum", "TP_SPEND_ENVIRONMENT", allowed=(SPEND_DEV, SPEND_PROD)),
    Setting(STAGE_CAP_COMPOSE_USD, "float", "TP_DAILY_SPEND_CAP_COMPOSE_USD", 0, 200),
    Setting(STAGE_CAP_SEARCH_USD, "float", "TP_DAILY_SPEND_CAP_SEARCH_USD", 0, 200),
    Setting(NEAR_CAP_PCT, "int", "SPEND_NEAR_CAP_PCT", 50, 99),
    Setting(CONNECTION_SHARE_ENFORCE, "bool", "TP_CONNECTION_SHARE_ENFORCE"),
    Setting(AGENCY_PRICES_STALE_HOURS, "int", "AGENCY_PRICES_STALE_HOURS", 2, 168),
    Setting(SEARCH_MIN_SIMILARITY, "float", "SEARCH_MIN_SIMILARITY", 0, 0.9),
    Setting(SEARCH_MIN_SIMILARITY_VI, "float", "SEARCH_MIN_SIMILARITY_VI", 0, 0.9),
    Setting(PLANNER_DAYS_MIN, "int", "PLANNER_DAYS_MIN", 1, 7),
    Setting(PLANNER_DAYS_MAX, "int", "PLANNER_DAYS_MAX", 14, 60),
    Setting(RETENTION_GUEST_TRIP_DAYS, "int", "RETENTION_GUEST_TRIP_DAYS", 30, 365),
    Setting(RETENTION_SENT_TRIP_DAYS, "int", "RETENTION_SENT_TRIP_DAYS", 90, 730),
    Setting(RETENTION_INACTIVE_ACCOUNT_DAYS, "int", "RETENTION_INACTIVE_ACCOUNT_DAYS", 365, 1825),
    Setting(RETENTION_OUTBOX_REDACT_DAYS, "int", "RETENTION_OUTBOX_REDACT_DAYS", 30, 365),
    Setting(RETENTION_TRIPS_DRY_RUN, "bool", "RETENTION_TRIPS_DRY_RUN"),
    Setting(RETENTION_ACCOUNTS_DRY_RUN, "bool", "RETENTION_ACCOUNTS_DRY_RUN"),
    Setting(SHARED_TRIP_WORDING, "texts", "SHARED_TRIP_WORDING", texts=SHARED_TRIP_TEXTS),
)}


def _text_problem(t: Text, value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return "empty or not a text"
    if len(value) > t.max_len or not value.isprintable():
        return f"not one line of at most {t.max_len} characters"
    rest = value.replace(AGENCY_PLACEHOLDER, "") if t.agency else value
    if "{" in rest or "}" in rest:
        return f"a placeholder other than {AGENCY_PLACEHOLDER}" if t.agency else "a placeholder"
    if t.agency and re.search(r"adventure\W*asia", value, re.I):
        return "names Adventure Asia on an agency's page"
    return None


def _texts_problem(s: Setting, value: Any) -> Optional[str]:
    if not isinstance(value, dict) or set(value) != {t.name for t in s.texts}:
        return f"not an object of exactly {', '.join(t.name for t in s.texts)}"
    found = ((t.name, _text_problem(t, value[t.name])) for t in s.texts)
    return next((f"{name}: {why}" for name, why in found if why), None)


def problem(s: Setting, value: Any) -> Optional[str]:
    """Why ``value`` (JSON-decoded) does not fit ``s``; None when it fits. Pure."""
    if s.kind == "bool":
        return None if isinstance(value, bool) else "not true or false"
    if s.kind == "enum":
        return None if isinstance(value, str) and value in s.allowed else f"not one of {', '.join(s.allowed)}"
    if s.kind == "texts":
        return _texts_problem(s, value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "not a number"
    if s.kind == "int" and float(value) != int(value):
        return "not a whole number"
    if (s.lo is not None and value < s.lo) or (s.hi is not None and value > s.hi):
        return f"outside {s.lo:g}..{s.hi:g}"
    return None


def _typed(s: Setting, value: Any) -> Any:
    return int(value) if s.kind == "int" else float(value) if s.kind == "float" else value


@dataclass
class _State:
    snapshot: Optional[dict] = None       # (key, tenant_id | None) -> (value, version)
    refused: frozenset = frozenset()      # the (key, tenant_id | None) of the view's rows snapshot_of left out
    loaded_at: float = -1e18
    retry_after: float = 0.0
    source: str = "fallback"              # view | fallback (never read, view missing) | last_good (a read failed)
    error: Optional[str] = None


_state = _State()
_warned: set = set()
Read = Callable[[Any], Any]


async def read(db: Any) -> list:
    """One read of the view (no cache), in a savepoint when ``db`` is a connection. Raises on a database error."""
    transaction = getattr(db, "transaction", None)
    if transaction is None:
        return list(await db.fetch(SETTINGS_SQL))
    async with transaction():
        return list(await db.fetch(SETTINGS_SQL))


def invalidate() -> None:
    global _state
    _state = _State()
    _warned.clear()


def _once(event: str, mark: tuple, **kw: Any) -> None:
    if mark not in _warned:
        _warned.add(mark)
        observability.emit(event, level="error" if event.endswith("refused") else "warning", **kw)


def snapshot_of(rows: list) -> dict:
    """The snapshot of the view's rows: refused rows are left out (logged once). Unknown keys (a newer CIS migration)
    are ignored."""
    snap: dict = {}
    for r in rows:
        s = SETTINGS.get(r["key"])
        if s is None:
            continue
        try:
            value = json.loads(r["value_text"])
        except (TypeError, ValueError):
            value = None
        why = problem(s, value)
        if why is not None:
            _once("settings_value_refused", (s.key, r["version"]), key=s.key, version=r["version"], problem=why)
            continue
        snap[(s.key, r["tenant_id"])] = (_typed(s, value), int(r["version"]))
    return snap


async def refresh(db: Any, *, force: bool = False) -> str:
    """Re-read the view when the snapshot is older than CACHE_TTL_SECONDS (or ``force``). Never raises. Returns the
    source the snapshot now has (view | last_good | fallback)."""
    now = time.monotonic()
    if not force and (now - _state.loaded_at < CACHE_TTL_SECONDS or now < _state.retry_after):
        return _state.source
    try:
        rows = await read(db)
    except Exception as e:  # noqa: BLE001 — feature-detected, fail to the last good snapshot / the fallbacks
        missing = getattr(e, "sqlstate", None) in _MISSING_VIEW_STATES
        _state.retry_after = now + (VIEW_RETRY_SECONDS if missing else FAILURE_TTL_SECONDS)
        _state.error = type(e).__name__
        _state.source = "last_good" if _state.snapshot is not None else "fallback"
        if missing:
            observability.emit("settings_note", view=VIEW, error=type(e).__name__,
                               detail=f"{VIEW} is not readable yet (CIS migration 415): code defaults")
        else:
            observability.emit("settings_unreadable", level="error", view=VIEW, error=type(e).__name__,
                               detail=str(e)[:200])
        return _state.source
    _state.snapshot, _state.loaded_at, _state.source, _state.error = snapshot_of(rows), now, "view", None
    _state.refused = frozenset((r["key"], r["tenant_id"]) for r in rows) - _state.snapshot.keys()
    return _state.source


def resolve(key: str, tenant_id: Optional[str] = None) -> tuple[Any, str, Optional[int]]:
    """(value, source, version): source tenant | platform | fallback (module docstring)."""
    s = SETTINGS[key]
    snap = _state.snapshot or {}
    if tenant_id is not None and s.tenant_scoped and (key, str(tenant_id)) in snap:
        value, version = snap[(key, str(tenant_id))]
        return value, "tenant", version
    if (key, None) in snap:
        value, version = snap[(key, None)]
        return value, "platform", version
    return s.fallback(), "fallback", None


def readable(key: str, tenant_id: Optional[str] = None) -> bool:
    """True when the value in force comes from a good read of the view: the last read worked, the key is there and the
    tenant's own row (if any) was not refused. For a switch that must fail closed (AA-1186): ``resolve`` alone would
    serve the code default, the last good snapshot, or the platform value in place of a refused own value."""
    return (_state.source == "view" and (key, None) in (_state.snapshot or {})
            and (key, None if tenant_id is None else str(tenant_id)) not in _state.refused)


def get(key: str, tenant_id: Optional[str] = None) -> Any:
    """The value in force (sync; the last snapshot, never the database)."""
    return resolve(key, tenant_id)[0]


def status() -> dict:
    """What this container serves: the snapshot's source and every key's value, source and version (ids, numbers,
    switches and page wording only). For the jobs Lambda op ``settings``."""
    out = {}
    for key in sorted(SETTINGS):
        value, source, version = resolve(key)
        out[key] = {"value": value, "source": source, "version": version}
    tenants = sorted({t for (_k, t) in (_state.snapshot or {}) if t is not None})
    return {"view": VIEW, "source": _state.source, "error": _state.error, "settings": out,
            "tenant_overrides": len(tenants)}


def spend_prod() -> bool:
    """AA-1126: True when ``tripplanner.spend.environment`` says prod (the pay-per-use rules: app-wide caps alert only,
    a read error degrades with a warning). The last snapshot, never the database; dev (the stricter rules) on any
    doubt."""
    try:
        return get(SPEND_ENVIRONMENT) == SPEND_PROD
    except Exception:  # noqa: BLE001 — never on the call path
        return False
