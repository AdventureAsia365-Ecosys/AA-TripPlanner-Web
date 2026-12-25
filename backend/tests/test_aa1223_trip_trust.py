"""AA-1223 (S300 audits N11 / P0-13, offline): Dev test data never reaches a traveller's trip, the planner's
trip-length range is the CIS 516 settings, and every itinerary stop carries its place's own country (the trip panel's
"Getting there" gateway). Invented places and offers only; no network, no database."""
from __future__ import annotations

import json
import pathlib

import pytest

from backend import config
from backend.assembly import day_addons, events
from backend.browse import handler
from backend.shared import settings, synthetic

from backend.tests.test_aa1152_day_addons import ITINERARY, ISLE, ROWS, SV2, _addon, _Conn

CIS_RULE = r"'\msynthetic\M|(^|\n)\s*e2e\M'"   # AA-CIS-App api/migrations/516_*.sql


@pytest.mark.parametrize("name", ["SYNTHETIC S289 Cu Chi tunnels half day", "E2E fixture offer", "  e2e lower",
                                  "Rehearsal (synthetic) kayak", "Day trip\nE2E second line"])
def test_a_test_item_name_is_synthetic(name):
    assert synthetic.is_synthetic(name)


@pytest.mark.parametrize("name", [None, "", "Photosynthetic garden walk", "Synthetics museum", "Route e2e north",
                                  "Mekong delta day trip"])
def test_a_real_name_is_not(name):
    assert not synthetic.is_synthetic(name)


def test_the_rule_is_the_cis_516_rule():
    doc = (pathlib.Path(synthetic.__file__)).read_text(encoding="utf-8")
    assert CIS_RULE.replace("\\", "\\\\") in doc


@pytest.mark.asyncio
async def test_a_synthetic_add_on_offer_is_never_listed_so_never_picked():
    rows = ROWS + [_addon("sv:7d9f8b00-0000-4000-8000-0000000000c9", ISLE, "SYNTHETIC S289 Saigon river dinner cruise",
                          featured=True),
                   _addon("sv:7d9f8b00-0000-4000-8000-0000000000c8", ISLE, "E2E fixture cooking class")]
    days = await day_addons.offered(_Conn(addons=rows), ITINERARY)
    titles = [a["title"] for d in days.values() for a in d]
    assert titles and not any(synthetic.is_synthetic(t) for t in titles)
    assert SV2 in [a["component_id"] for a in days[2]]


def test_the_itinerary_stop_carries_its_place_country():
    sql = " ".join(events.COMPONENTS_SQL.split())
    assert "d.country AS country, d.country_iso2 AS country_iso2" in sql


def test_the_range_settings_fall_back_to_the_cis_seed():
    settings.invalidate()
    assert (config.PLANNER_DAYS_MIN, config.PLANNER_DAYS_MAX) == (2, 30)
    assert handler.days_range() == (2, 30)
    assert settings.SETTINGS[settings.PLANNER_DAYS_MIN].lo == 1 and settings.SETTINGS[settings.PLANNER_DAYS_MIN].hi == 7
    assert settings.SETTINGS[settings.PLANNER_DAYS_MAX].lo == 14 and settings.SETTINGS[settings.PLANNER_DAYS_MAX].hi == 60


@pytest.mark.asyncio
async def test_planner_settings_route_and_the_route_finder_follow_the_settings(monkeypatch):
    values = {settings.PLANNER_DAYS_MIN: 3, settings.PLANNER_DAYS_MAX: 45, settings.ADVISOR_HANDOFF_DEMO: False,
              settings.PLAN_CHAT_ENABLED: True, settings.SHARED_TRIP_WORDING: {"own_action": "Pass it on"}}
    monkeypatch.setattr(settings, "get", lambda key, tenant_id=None: values[key])
    res = await handler.route("GET", "/browse/planner-settings", {}, pool=None)
    # AA-1264: the hand-off switch travels with the range, so the planner's end action follows the admin setting.
    assert res["statusCode"] == 200 and json.loads(res["body"]) == {"days_min": 3, "days_max": 45, "advisor_demo": False,
                                                                 "plan_chat": True,
                                                                 "shared_trip": {"own_action": "Pass it on"}}
    assert "max-age=60" in res["headers"]["cache-control"]
    # outside the range: refused before any SQL (pool=None would fail on use)
    for days in ("2", "46", "x"):
        res = await handler.route("GET", "/browse/routes", {"country": "Laos", "days": days}, pool=None)
        assert res["statusCode"] == 400 and "3-45" in json.loads(res["body"])["error"], days


@pytest.mark.asyncio
async def test_planner_settings_answer_the_hand_off_switch_default():
    settings.invalidate()
    res = await handler.route("GET", "/browse/planner-settings", {}, pool=None)
    assert json.loads(res["body"])["advisor_demo"] is config.ADVISOR_HANDOFF_DEMO


def test_the_route_name_is_logged():
    assert ("planner_settings" in {name for _, name in handler._ROUTE_NAMES})  # noqa: SLF001
