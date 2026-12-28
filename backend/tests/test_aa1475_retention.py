"""AA-1475 — the rules of ``tp_retention_trips`` / ``tp_retention_accounts`` that need no database: the payload, the
daily tick (always a DRY RUN), the refusal of a live request while the switch is on, the outbox window from the setting.
The SQL and the runs: the last section of ``test_jobs_pg.py``. Invented values only."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from backend.jobs import accounts_retention, handler, outbox_redact, retention, tenant_target, trips_retention
from backend.jobs.queue import Job
from backend.jobs.runner import PermanentError
from backend.shared import settings

KINDS = (trips_retention.KIND, accounts_retention.KIND)


@pytest.mark.parametrize("payload, live", [
    ({}, False), ({"dry_run": True}, False), ({"trigger": "schedule"}, False),
    ({"trigger": "schedule", "dry_run": False}, False), ({"dry_run": False, "max_rows": 3}, True),
])
def test_only_a_manual_request_can_be_live(payload, live):
    assert retention.is_live(retention.validate_payload(payload)) is live


@pytest.mark.parametrize("payload, message", [
    ([], "must be an object"), ({"older_than_days": 1}, "unknown payload keys"), ({"trigger": "cron"}, "trigger"),
    ({"dry_run": "no"}, "true or false"), ({"synthetic_only": 1}, "true or false"), ({"dry_run": False}, "max_rows"),
    ({"dry_run": False, "max_rows": 0}, "max_rows"), ({"dry_run": False, "max_rows": True}, "max_rows"),
    ({"dry_run": False, "max_rows": retention.RUN_MAX_ROWS + 1}, "at most"),
])
def test_a_bad_payload_is_refused(payload, message):
    with pytest.raises(PermanentError, match=message):
        retention.validate_payload(payload)


def test_the_daily_tick_queues_both_kinds_without_a_live_flag():
    for kind in KINDS:
        payload, attempts, key = handler.DAILY[kind]
        assert not retention.is_live(retention.validate_payload(payload)) and attempts == 1
        assert key(date(2026, 12, 29)) == f"{kind}:schedule:2026-12-29"
    assert set(handler.DAILY) <= set(handler.HANDLERS) == set(handler.MAX_ATTEMPTS)


@pytest.mark.parametrize("kind", KINDS)
async def test_a_live_request_is_refused_while_the_switch_is_on(kind, settings_view):
    live = {"op": "enqueue", "kind": kind, "payload": {"dry_run": False, "max_rows": 2}}
    assert handler._enqueue_refusal("enqueue", live).startswith(retention.SWITCH_ON)      # the view was never read
    assert handler._enqueue_refusal("enqueue", {**live, "payload": {}}) is None           # a DRY RUN is welcome
    settings_view[retention.KINDS[kind][0]] = False
    await settings.refresh(None, force=True)
    assert handler._enqueue_refusal("enqueue", live) is None


@pytest.mark.parametrize("kind", KINDS)
async def test_a_live_job_never_runs_on_a_fallback_value(kind):
    with pytest.raises(PermanentError, match="settings_unreadable"):
        await retention.check_live(None, kind, Job(id="j", kind=kind), {"synthetic_only": False, "max_rows": 1})


def test_a_trip_handed_to_an_app_whose_references_cannot_be_read_is_unverified():
    sql = retention.trips_cte({"inquiry": False, "crm": True})
    assert "coalesce(h.inquiry, false) AS unverified" in sql and "crm.v_tripplanner_trip_refs_v1" in sql
    assert "booking.v_tripplanner_trip_refs_v1" not in sql
    assert "false AS unverified" in retention.trips_cte({"inquiry": True, "crm": True})


# ── The outbox window is a setting ────────────────────────────────────────────


async def test_the_outbox_window_follows_the_setting_and_a_change_forces_a_dry_run(settings_view):
    previous = {"windows": {outbox_redact.PART: 90}, "affected_total": 5}
    assert outbox_redact.decide_mode({"trigger": "schedule"}, 3, previous)[0] == "live"
    settings_view[settings.RETENTION_OUTBOX_REDACT_DAYS] = 120
    await settings.refresh(None, force=True)
    assert outbox_redact.windows() == {outbox_redact.PART: 120}
    assert outbox_redact.decide_mode({"trigger": "schedule"}, 3, previous)[0] == "dry_run"


class _Outbox:
    """Answers the statements of one outbox run: 3 candidates and a previous live run at 90 days."""

    async def fetchval(self, sql, *args):
        if "tripplanner.job" in sql:
            return '{"windows": {"payload_pii": 90}, "affected_total": 5}'
        return date(2026, 12, 29)

    async def fetchrow(self, sql, *args):
        when = datetime(2026, 1, 2, tzinfo=timezone.utc)
        return {"n": 3, "with_contact": 3, "oldest": when, "newest": when}


async def test_the_outbox_never_goes_live_on_a_window_it_could_not_read():
    job = Job(id="j", kind=outbox_redact.KIND)
    result = await outbox_redact._run_locked(_Outbox(), job, {"trigger": "schedule"}, {})
    assert result["mode"] == "dry_run" and "could not be read" in result["reason"]
    with pytest.raises(PermanentError, match="settings_unreadable"):
        await outbox_redact._run_locked(_Outbox(), job, {"dry_run": False, "max_rows": 3}, {})


@pytest.mark.parametrize("sources, refused", [
    (None, True), ([tenant_target.FEED_VIEW], True),
    ([tenant_target.SLUG_VIEW], False), ([tenant_target.FEED_VIEW, tenant_target.ACCOUNT_VIEW], False),
])
async def test_a_live_run_needs_a_view_that_names_every_pilot(sources, refused, monkeypatch):
    async def pilots(_conn):
        return sources, ["p"]
    monkeypatch.setattr(tenant_target, "pilot_tenants", pilots)
    live = {"trigger": "manual", "dry_run": False, "synthetic_only": False, "max_rows": 1}
    assert await retention.tenants(None, {**live, "dry_run": True}, []) == (["p"], None)       # a count is always fine
    if refused:
        with pytest.raises(PermanentError, match="tenant_markers_unknown"):
            await retention.tenants(None, live, [])
    else:
        assert await retention.tenants(None, live, []) == (["p"], None)
