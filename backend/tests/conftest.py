"""Shared pytest options.

``--pg-dsn`` enables the Postgres integration tests (AA-712 vector search equivalence). They need a
throwaway LOCAL Postgres with pgvector; without the option they are skipped, so CI stays offline.
"""
from __future__ import annotations


def pytest_addoption(parser):
    parser.addoption("--pg-dsn", default=None,
                     help="DSN of a throwaway local Postgres with pgvector (integration tests)")


import pytest


@pytest.fixture(autouse=True)
def _advisor_handoff_live(monkeypatch):
    """AA-1034 R0: send-to-advisor answers 410 b2b_only by default (config.ADVISOR_HANDOFF_DEMO). The frozen hand-off
    code stays tested with the demo off; tests/test_aa1034_b2b_only.py turns it on."""
    from backend import config

    monkeypatch.setattr(config, "ADVISOR_HANDOFF_DEMO", False)


@pytest.fixture(autouse=True)
def _no_app_profile(monkeypatch):
    """AA-1025 H1b: no test reads the CIS app profile view unless it says so (the fake DBs answer any SQL); the default
    profile (AI on, no budget) is what every older test expects. Tests of the profile patch ``app_profile.read``."""
    from backend.shared import app_profile

    async def _default(db):
        return app_profile.DEFAULT

    app_profile.invalidate()
    monkeypatch.setattr(app_profile, "read", _default)
    yield
    app_profile.invalidate()


@pytest.fixture(autouse=True)
def _no_connection_share(monkeypatch):
    """AA-1143: no test reads the CIS connection cap view unless it says so (the fake DBs answer any SQL): no share is
    known, nothing is left out. Tests of the reader patch ``connection_share._fetch``."""
    from backend.shared import connection_share

    async def _none(db):
        return []

    connection_share.reset()
    monkeypatch.setattr(connection_share, "_fetch", _none)
    yield
    connection_share.reset()


@pytest.fixture(autouse=True)
def _no_settings_view(monkeypatch):
    """S279 L5 (AA-1096): no test reads the CIS settings view unless it says so (the fake DBs answer any SQL): the view
    counts as not migrated, so every setting serves its fallback, the config attribute the older tests patch. Tests of
    the reader patch ``settings.read``."""
    from backend.shared import settings

    async def _not_migrated(db):
        raise _ViewMissing()

    settings.invalidate()
    monkeypatch.setattr(settings, "read", _not_migrated)
    yield
    settings.invalidate()


@pytest.fixture
def settings_view(monkeypatch):
    """AA-1475: the CIS settings view as migrated: every key with its default, version 0. Returns the dict of values the
    view answers; a test changes it to change a setting (``settings.invalidate()`` drops the cache)."""
    import json

    from backend.shared import settings

    values = {key: s.fallback() for key, s in settings.SETTINGS.items()}

    async def _read(db):
        return [{"key": k, "value_text": json.dumps(v), "version": 0, "tenant_id": None} for k, v in values.items()]

    settings.invalidate()
    monkeypatch.setattr(settings, "read", _read)
    return values


class _ViewMissing(Exception):
    sqlstate = "42P01"


@pytest.fixture(autouse=True)
def _fresh_search_embed_state():
    """AA-856: the query-embedding cache and the throttle cooldown are per container (module
    globals); every test starts with both empty."""
    from backend.browse import search as search_mod
    from backend.shared import llm_gateway

    llm_gateway.query_embed_cache.clear()
    search_mod._throttled_until = 0.0
    llm_gateway._spend_unreadable_until = 0.0  # AA-642 S0: the per-container "spend unreadable" hold
    llm_gateway._alerted.clear()                # AA-1015: the once-per-day spend alert lines
    llm_gateway.llm_breaker.local.clear()       # AA-1027 E3: the container's circuits
    yield
    llm_gateway.query_embed_cache.clear()
    search_mod._throttled_until = 0.0
    llm_gateway._spend_unreadable_until = 0.0
    llm_gateway._alerted.clear()
    llm_gateway.llm_breaker.local.clear()


@pytest.fixture(autouse=True)
def _tenant_assertion_key_shell(monkeypatch):
    """AA-1092: the dedicated tenant-assertion secret is a shell with no value unless a test says otherwise (the
    edge-derived key, the behaviour every older test expects), and no test ever reaches Secrets Manager for it."""
    from backend import config
    from backend.shared import tenant_assertion

    tenant_assertion.reset_cache()
    monkeypatch.setattr(config, "TENANT_ASSERTION_KEY", "")
    monkeypatch.setattr(tenant_assertion, "_fetch_secret", lambda name: None)
    yield
    tenant_assertion.reset_cache()


@pytest.fixture(autouse=True)
def _fresh_spend_bell():
    """AA-1126 L4: the degraded-check staff bell is paced per container (module global); every test starts empty."""
    from backend.shared import spend_bell

    spend_bell.clear()
    yield
    spend_bell.clear()


@pytest.fixture(autouse=True)
def _fresh_country_places_cache():
    """S307 (AA-1209): the destination page's place rows are kept per country in the process (module globals); every
    test starts with none, so a page built by one test never answers another test's fake pool."""
    from backend.browse import catalog, place_cache

    place_cache.reset()
    catalog.reset_place_browse_probe()   # AA-1461: the stored-places probe answer is a module global too
    yield
    place_cache.reset()
    catalog.reset_place_browse_probe()
