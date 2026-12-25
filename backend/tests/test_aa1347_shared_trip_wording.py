"""AA-1347: the shared trip page's sales wording is the setting ``tripplanner.shared_trip.wording``: its shape, the
fallback while CIS has not seeded it, and the answer the pages read. Invented values only; no network, no database."""

from __future__ import annotations

import json
import pathlib

import pytest

from backend import config
from backend.browse import handler
from backend.shared import settings

KEY = settings.SHARED_TRIP_WORDING
BRAND_TS = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "lib" / "brand.ts"


@pytest.fixture
def view(monkeypatch):
    rows: list = []

    async def _read(_db):
        return rows

    monkeypatch.setattr(settings, "read", _read)
    settings.invalidate()
    yield rows
    settings.invalidate()


def _row(value) -> dict:
    return {"key": KEY, "value_text": json.dumps(value), "version": 2, "tenant_id": None}


async def _served() -> dict:
    await settings.refresh(object())
    res = await handler.route("GET", "/browse/planner-settings", {}, pool=None)
    return json.loads(res["body"])["shared_trip"]


async def test_the_pages_get_the_approved_wording(view):
    wording = {**config.SHARED_TRIP_WORDING, "agency_action": "Ask {agency} about this trip"}
    view.append(_row(wording))
    assert await _served() == wording


async def test_the_code_default_serves_until_cis_seeds_the_key(view):
    assert await _served() == config.SHARED_TRIP_WORDING


@pytest.mark.parametrize("change", [
    {"agency_action": ""},
    {"agency_action": "x" * 41},
    {"agency_note": "two\nlines"},
    {"agency_note": "Send {traveller} to {agency}"},
    {"agency_preview_title": "Shared by adventure  asia"},
    {"own_action": "Contact {agency}"},
    {"own_note": 5},
    {"extra": "x"},
])
async def test_a_wording_that_breaks_the_shape_is_refused_and_the_default_served(view, change, capsys):
    view.append(_row({**config.SHARED_TRIP_WORDING, **change}))
    assert await _served() == config.SHARED_TRIP_WORDING
    assert "settings_value_refused" in capsys.readouterr().out


def test_a_missing_line_or_another_type_is_refused():
    s = settings.SETTINGS[KEY]
    assert settings.problem(s, {"own_action": "Go"}) and settings.problem(s, "Go") and settings.problem(s, None)


def test_the_pages_fallback_holds_the_same_words():
    source = BRAND_TS.read_text(encoding="utf-8")
    for name, text in config.SHARED_TRIP_WORDING.items():
        assert f'{name}: "{text}"' in " ".join(source.split()), name
