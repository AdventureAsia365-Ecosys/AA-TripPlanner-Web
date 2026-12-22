"""AA-1186 — the planning chat switch per agency (backend/shared/plan_chat_switch.py), offline.

The value in force: the agency's own value; else off for a pilot; else the platform value; off for an agency when the
setting or the pilot marker cannot be read; Adventure Asia's own planner follows the setting and keeps today's chat when
it cannot be read. With the chat off POST /trip/{id}/chat answers `paused` / `off` before the money gates, the route, the
limits, a model call and a ledger row. The planner's pages learn the same value from GET /browse/tenant/{slug} and
GET /browse/planner-settings. Invented values only."""
from __future__ import annotations

import json

import pytest

from backend import config
from backend.assembly import handler, plan_chat
from backend.browse import handler as browse_handler
from backend.shared import llm_gateway as gw
from backend.shared import plan_chat_switch, settings, tenant
from backend.tests import plan_chat_fakes as fakes

KEY = settings.PLAN_CHAT_ENABLED
AGENCY = "7e1d0c4a-5b2f-4c3e-9a10-1186aa0a1186"
OTHER = "7e1d0c4a-5b2f-4c3e-9a10-1186aa0a2222"
TRIP = "00000000-0000-4000-8000-0000000000c1"
SESSION = "00000000-0000-4000-8000-0000000000c2"
READ_ERROR = RuntimeError("connection lost")


class Db:
    """The tenant view: ``row`` for the pilot marker (or ``error``); counts the reads."""

    def __init__(self, row=None, error=None):
        self.row, self.error, self.reads = row, error, []

    async def fetchrow(self, sql, *args):
        self.reads.append((sql, args))
        if self.error is not None:
            raise self.error
        return self.row


def _rows(platform=True, own=None, tenant_id=AGENCY):
    rows = [{"key": KEY, "value_text": json.dumps(platform), "version": 0, "tenant_id": None}]
    if own is not None:
        rows.append({"key": KEY, "value_text": json.dumps(own), "version": 3, "tenant_id": tenant_id})
    return rows


async def _load(monkeypatch, rows):
    async def read(db):
        if isinstance(rows, Exception):
            raise rows
        return rows

    monkeypatch.setattr(settings, "read", read)
    await settings.refresh(None, force=True)


@pytest.mark.parametrize("own,pilot,platform,expected", [
    (True, True, True, True),        # a pilot switched on
    (True, False, False, True),      # its own value beats the platform value
    (False, False, True, False),     # an agency switched off
    (False, True, True, False),
    (None, True, True, False),       # a pilot without a value: off
    (None, True, False, False),
    (None, False, True, True),       # any other agency: the platform value
    (None, False, False, False),
])
async def test_the_value_in_force_for_an_agency(monkeypatch, own, pilot, platform, expected):
    await _load(monkeypatch, _rows(platform, own))
    assert await plan_chat_switch.enabled(Db({"is_pilot": pilot}), AGENCY) is expected


async def test_another_agencys_value_does_not_count(monkeypatch):
    await _load(monkeypatch, _rows(True, False, tenant_id=OTHER))
    assert await plan_chat_switch.enabled(Db({"is_pilot": False}), AGENCY) is True


async def test_the_marker_is_read_only_when_it_decides(monkeypatch):
    await _load(monkeypatch, _rows(True, True))
    db = Db(error=READ_ERROR)
    assert await plan_chat_switch.enabled(db, AGENCY) is True and db.reads == []
    await _load(monkeypatch, _rows(True))
    db = Db({"is_pilot": False})
    assert await plan_chat_switch.enabled(db, AGENCY) is True
    assert db.reads == [(plan_chat_switch.PILOT_SQL, (AGENCY,))]


@pytest.mark.parametrize("db", [Db(error=READ_ERROR), Db(None), Db({"is_pilot": None})],
                         ids=["read_error", "no_row", "null"])
async def test_an_unreadable_marker_is_off(monkeypatch, db):
    await _load(monkeypatch, _rows(True))
    assert await plan_chat_switch.enabled(db, AGENCY) is False


@pytest.mark.parametrize("rows", [READ_ERROR, [], _rows(True, "yes")],
                         ids=["view_unreadable", "key_not_seeded", "own_value_refused"])
async def test_an_unreadable_setting_is_off_for_an_agency_only(monkeypatch, rows):
    await _load(monkeypatch, rows)
    db = Db({"is_pilot": False})
    assert await plan_chat_switch.enabled(db, AGENCY) is False
    assert await plan_chat_switch.enabled(db, None) is True                         # the bare path: as today
    assert await plan_chat_switch.enabled(db, config.DEFAULT_TENANT_ID) is True
    assert db.reads == []


async def test_a_failed_re_read_is_off_even_with_a_last_good_value(monkeypatch):
    await _load(monkeypatch, _rows(True, True))
    assert await plan_chat_switch.enabled(Db(), AGENCY) is True
    await _load(monkeypatch, READ_ERROR)
    assert settings.get(KEY, AGENCY) is True                                        # the snapshot is still served ...
    assert await plan_chat_switch.enabled(Db(), AGENCY) is False                    # ... but not trusted here


async def test_the_plain_planner_follows_the_platform_value_and_reads_no_marker(monkeypatch):
    await _load(monkeypatch, _rows(False))
    db = Db(error=READ_ERROR)
    assert await plan_chat_switch.enabled(db, config.DEFAULT_TENANT_ID) is False and db.reads == []


# --- the chat route ---------------------------------------------------------------------------------------------------

async def _chat():
    return await handler.route("POST", f"/trip/{TRIP}/chat", {"session_id": SESSION, "message": "3 days in Norland"},
                               conn=fakes.CatalogConn(), guest_token="t")


async def test_with_the_chat_off_nothing_past_the_switch_runs(monkeypatch):
    async def owned(*a, **k):
        return None

    async def boom(*a, **k):
        raise AssertionError("nothing past the switch may run")

    async def off(db, tenant_id):
        assert tenant_id == AGENCY
        return False

    monkeypatch.setattr(handler, "_guard", owned)
    monkeypatch.setattr(plan_chat_switch, "enabled", off)
    monkeypatch.setattr(handler.monthly_spend, "check", boom)
    monkeypatch.setattr(gw, "budget_status", boom)
    monkeypatch.setattr(gw, "load_route", boom)
    monkeypatch.setattr(gw, "record", boom)
    monkeypatch.setattr(gw, "generate_text", boom)
    monkeypatch.setattr(handler.ai_admission, "chat", boom)
    monkeypatch.setattr(plan_chat, "run_turn", boom)
    with tenant.using(AGENCY, source=tenant.SOURCE_ASSERTION):
        resp = await _chat()
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"]) == {"trip_id": TRIP, "status": "paused", "reason": "off"}


async def test_with_the_chat_on_the_turn_goes_on_to_the_money_gates(monkeypatch):
    async def owned(*a, **k):
        return None

    async def on(db, tenant_id):
        return True

    async def capped(*a, **k):
        return gw.REASON_CAP

    monkeypatch.setattr(handler, "_guard", owned)
    monkeypatch.setattr(plan_chat_switch, "enabled", on)
    monkeypatch.setattr(handler.monthly_spend, "check", capped)
    assert json.loads((await _chat())["body"])["reason"] == "budget"


# --- what the planner's pages are told --------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/browse/tenant/quillmere-voyages", "/browse/tenant-host/trip.quillmere.example"])
@pytest.mark.parametrize("pilot,expected", [(False, True), (True, False)])
async def test_the_tenant_answer_carries_the_switch(monkeypatch, path, pilot, expected):
    await _load(monkeypatch, _rows(True))
    row = {"tenant_id": AGENCY, "slug": "quillmere-voyages", "name": "Quillmere Voyages", "kind": "agency",
           "in_service": True, "served": True, "tp_launcher": False, "tp_branding": False, "theme": "{}",
           "locale": "en", "is_pilot": pilot}
    res = await browse_handler.route("GET", path, {}, pool=Db(row))
    assert res["statusCode"] == 200 and json.loads(res["body"])["tenant"]["plan_chat"] is expected


@pytest.mark.parametrize("platform", [True, False])
async def test_the_planner_settings_answer_carries_the_plain_planners_switch(monkeypatch, platform):
    await _load(monkeypatch, _rows(platform))
    res = await browse_handler.route("GET", "/browse/planner-settings", {}, pool=None)
    assert json.loads(res["body"])["plan_chat"] is platform
