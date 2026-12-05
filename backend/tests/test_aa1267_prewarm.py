"""AA-1267 — the browse Lambda's set-up runs in the init phase (backend/shared/prewarm.py, db.prefetch_dsn), and
since the follow-up also its pool connection and warm-up statements (db.open_at_init, backend/browse/warm.py).

Offline: every AWS read and every database is a fake; off Lambda (no AWS_LAMBDA_FUNCTION_NAME) nothing runs at all.
"""
from __future__ import annotations

import ast
import asyncio
import json
import time
from pathlib import Path

import pytest

from backend import config
from backend.browse import catalog, countries, warm
from backend.shared import auth, db, observability, prewarm, settings

LAMBDA_NAME = "aa-tripplanner-test-browse"
FAKE_DSN = "postgresql://reader@db.invalid:5432/app"  # invented, never a real host


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(db, "_dsn", None)
    monkeypatch.setattr(db, "_pool", None)
    monkeypatch.setattr(db, "_loop", None)
    auth.reset_cache()
    settings.invalidate()
    catalog.reset_text_updated_at_probe()
    yield
    loop = db._loop
    if loop is not None and not loop.is_closed():
        loop.close()
    auth.reset_cache()
    settings.invalidate()
    catalog.reset_text_updated_at_probe()


class FakeConn:
    def __init__(self, log: list[str]):
        self.log = log

    async def prepare(self, sql: str):
        self.log.append(f"prepare:{sql}")
        return object()


class FakePool:
    """One connection, like the real pool (max_size 1); no ``transaction`` attribute (settings.read uses fetch)."""

    def __init__(self, log: list[str]):
        self.log = log
        self.loop = asyncio.get_running_loop()

    async def fetch(self, sql: str, *args):
        self.log.append(f"fetch:{sql}")
        return []

    async def fetchval(self, sql: str, *args):
        self.log.append(f"fetchval:{sql}")
        return True

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self):
                return FakeConn(pool.log)

            async def __aexit__(self, *exc):
                return False

        return _Ctx()


def _fake_create_pool(log: list[str], made: list[FakePool], delay_s: float = 0.0):
    async def create_pool(**kwargs):
        log.append(f"create_pool:max_size={kwargs['max_size']}")
        if delay_s:
            await asyncio.sleep(delay_s)
        pool = FakePool(log)
        made.append(pool)
        return pool

    return create_pool


def _lines(capsys) -> list[dict]:
    out = []
    for raw in capsys.readouterr().out.splitlines():
        try:
            out.append(json.loads(raw))
        except ValueError:
            continue
    return out


def test_off_lambda_nothing_runs(monkeypatch, capsys):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    calls: list[str] = []
    assert prewarm.prewarm("browse", [("a", lambda: calls.append("a"))]) == {}
    assert calls == []
    assert not [x for x in _lines(capsys) if x.get("evt") == "prewarm_done"]


def test_steps_run_in_order_and_a_failure_stays_local(monkeypatch, capsys):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", LAMBDA_NAME)
    calls: list[str] = []

    def boom():
        calls.append("b")
        raise RuntimeError("secret read failed")

    got = prewarm.prewarm("browse", [("a", lambda: calls.append("a")), ("b", boom), ("c", lambda: calls.append("c"))])
    assert calls == ["a", "b", "c"]
    assert got == {"a": "ok", "b": "failed:RuntimeError", "c": "ok"}
    done = [x for x in _lines(capsys) if x.get("evt") == "prewarm_done"]
    assert len(done) == 1
    assert done[0]["outcome"] == "a:ok,b:failed:RuntimeError,c:ok"
    assert done[0]["service"] == "browse"
    assert isinstance(done[0]["duration_ms"], (int, float))
    assert "secret read failed" not in json.dumps(done[0])  # an error message is never logged, only its class


def test_never_raises_even_when_logging_fails(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", LAMBDA_NAME)

    def no_log(*_a, **_k):
        raise OSError("stdout closed")

    monkeypatch.setattr(observability, "emit", no_log)
    assert prewarm.prewarm("browse", [("a", lambda: None)]) == {"a": "ok"}


def test_default_steps_read_the_secrets_but_open_no_connection(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", LAMBDA_NAME)
    seen: list[str] = []
    monkeypatch.setattr(observability, "setup", lambda service: seen.append(f"setup:{service}"))
    monkeypatch.setattr(auth, "expected_key", lambda: seen.append("edge") or "k")
    monkeypatch.setattr(db, "_resolve_dsn", lambda: seen.append("dsn") or FAKE_DSN)

    async def no_pool(*_a, **_k):  # pragma: no cover - must not be reached
        raise AssertionError("prewarm must not open a database connection")

    monkeypatch.setattr(db.asyncpg, "create_pool", no_pool)
    assert prewarm.prewarm("browse") == {"observability": "ok", "edge": "ok", "database": "ok"}
    assert seen == ["setup:browse", "edge", "dsn"]
    assert db._dsn == FAKE_DSN


def test_failed_edge_read_is_forgotten_for_the_first_request(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", LAMBDA_NAME)
    monkeypatch.setattr(observability, "setup", lambda service: None)
    monkeypatch.setattr(db, "_resolve_dsn", lambda: FAKE_DSN)
    monkeypatch.setattr(auth.config, "TRIPPLANNER_API_KEY", "")
    monkeypatch.setattr(auth.config, "ENVIRONMENT", "test")

    def unreachable(_name):
        raise ConnectionError("no route")

    monkeypatch.setattr(auth, "_fetch_secret", unreachable)
    got = prewarm.prewarm("browse")
    assert got["edge"] == "failed:ApiKeyUnavailable"
    assert auth._cache["retry_at"] == 0.0  # no retry pause carried into the first request
    monkeypatch.setattr(auth, "_fetch_secret", lambda _name: "edge-value-for-tests")
    assert auth.expected_key() == "edge-value-for-tests"


def test_prefetch_dsn_resolves_once_and_keeps_nothing_on_failure(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(db, "_resolve_dsn", lambda: calls.append(1) or FAKE_DSN)
    assert db.prefetch_dsn() == FAKE_DSN
    assert db.prefetch_dsn() == FAKE_DSN
    assert calls == [1]

    monkeypatch.setattr(db, "_dsn", None)

    def fail():
        raise RuntimeError("no DB config")

    monkeypatch.setattr(db, "_resolve_dsn", fail)
    with pytest.raises(RuntimeError):
        db.prefetch_dsn()
    assert db._dsn is None


def test_browse_handler_prewarms_at_import():
    tree = ast.parse((Path(__file__).resolve().parents[1] / "browse" / "handler.py").read_text(encoding="utf-8"))
    module_calls = [
        node.value for node in tree.body
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
    ]
    assert any(
        isinstance(c.func, ast.Attribute) and c.func.attr == "prewarm"
        and isinstance(c.func.value, ast.Name) and c.func.value.id == "prewarm"
        and [a.value for a in c.args if isinstance(a, ast.Constant)] == ["browse"]
        for c in module_calls
    ), "backend/browse/handler.py must call prewarm.prewarm('browse') at module level"


# --- the follow-up: the pool connection and the warm-up statements at init -----------------------------------------


def test_open_at_init_opens_the_one_connection_and_the_first_request_reuses_it(monkeypatch):
    monkeypatch.setattr(db, "_dsn", FAKE_DSN)
    log: list[str] = []
    made: list[FakePool] = []
    monkeypatch.setattr(db.asyncpg, "create_pool", _fake_create_pool(log, made))
    warmed: list[object] = []

    async def warm_up(pool):
        warmed.append(pool)

    db.open_at_init(warm_up, timeout_s=1.0)
    assert len(made) == 1 and warmed == made
    assert log == ["create_pool:max_size=1"]  # the AA-824 cap is unchanged
    assert made[0].loop is db.event_loop()   # opened on the container's loop, the one the handler runs on

    # The first request (backend/browse/handler.py _handle runs on db.event_loop()) gets the same pool.
    assert db.event_loop().run_until_complete(db.get_pool()) is made[0]
    assert log == ["create_pool:max_size=1"]


def test_open_at_init_honours_the_timeout_and_leaves_no_pool(monkeypatch):
    monkeypatch.setattr(db, "_dsn", FAKE_DSN)
    log: list[str] = []
    made: list[FakePool] = []
    monkeypatch.setattr(db.asyncpg, "create_pool", _fake_create_pool(log, made, delay_s=5.0))
    started = time.perf_counter()
    with pytest.raises(asyncio.TimeoutError):
        db.open_at_init(timeout_s=0.05)
    assert time.perf_counter() - started < 1.0
    assert made == [] and db._pool is None  # the first request opens it, as before


def test_open_at_init_keeps_the_open_pool_when_the_warm_up_runs_out_of_time(monkeypatch):
    monkeypatch.setattr(db, "_dsn", FAKE_DSN)
    made: list[FakePool] = []
    monkeypatch.setattr(db.asyncpg, "create_pool", _fake_create_pool([], made))

    async def slow_warm(_pool):
        await asyncio.sleep(5.0)

    started = time.perf_counter()
    with pytest.raises(asyncio.TimeoutError):
        db.open_at_init(slow_warm, timeout_s=0.05)
    assert time.perf_counter() - started < 1.0
    assert db._pool is made[0]


def test_open_at_init_reads_its_bound_from_config(monkeypatch):
    monkeypatch.setattr(db, "_dsn", FAKE_DSN)
    monkeypatch.setattr(db.asyncpg, "create_pool", _fake_create_pool([], [], delay_s=5.0))
    monkeypatch.setattr(config, "DB_INIT_TIMEOUT_S", 0.05)
    started = time.perf_counter()
    with pytest.raises(asyncio.TimeoutError):
        db.open_at_init()
    assert time.perf_counter() - started < 1.0


def test_open_at_init_needs_the_dsn_already_resolved(monkeypatch):
    async def no_pool(**_k):  # pragma: no cover - must not be reached
        raise AssertionError("no connection without a resolved DSN")

    monkeypatch.setattr(db.asyncpg, "create_pool", no_pool)
    monkeypatch.setattr(db, "_resolve_dsn", lambda: (_ for _ in ()).throw(AssertionError("no blocking DSN read")))
    with pytest.raises(RuntimeError):
        db.open_at_init(timeout_s=1.0)


def test_the_init_bound_is_a_marked_constant_well_under_the_lambda_init_limit():
    assert 0 < config.DB_INIT_TIMEOUT_S <= 3.0
    src = (Path(config.__file__)).read_text(encoding="utf-8")
    line = next(x for x in src.splitlines() if x.startswith("DB_INIT_TIMEOUT_S ="))
    assert "# technical-constant:" in line


def _on_lambda_with_fake_secrets(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", LAMBDA_NAME)
    monkeypatch.setattr(observability, "setup", lambda service: None)
    monkeypatch.setattr(auth, "expected_key", lambda: "k")
    monkeypatch.setattr(db, "_resolve_dsn", lambda: FAKE_DSN)


def test_prewarm_with_warm_opens_the_connection_last(monkeypatch, capsys):
    _on_lambda_with_fake_secrets(monkeypatch)
    log: list[str] = []
    made: list[FakePool] = []
    monkeypatch.setattr(db.asyncpg, "create_pool", _fake_create_pool(log, made))
    got = prewarm.prewarm("browse", warm=warm.warm)
    assert got == {"observability": "ok", "edge": "ok", "database": "ok", "connection": "ok"}
    assert db._pool is made[0]
    done = [x for x in _lines(capsys) if x.get("evt") == "prewarm_done"]
    assert done[0]["outcome"] == "observability:ok,edge:ok,database:ok,connection:ok"


def test_prewarm_connection_timeout_never_raises_and_stays_bounded(monkeypatch):
    _on_lambda_with_fake_secrets(monkeypatch)
    monkeypatch.setattr(db.asyncpg, "create_pool", _fake_create_pool([], [], delay_s=5.0))
    monkeypatch.setattr(config, "DB_INIT_TIMEOUT_S", 0.05)
    started = time.perf_counter()
    got = prewarm.prewarm("browse", warm=warm.warm)
    assert time.perf_counter() - started < 1.0
    assert got["connection"] == "failed:TimeoutError"
    assert got["database"] == "ok"
    assert db._pool is None


def test_prewarm_skips_the_connection_when_the_dsn_read_failed(monkeypatch):
    _on_lambda_with_fake_secrets(monkeypatch)

    def no_dsn():
        raise RuntimeError("secret unreadable")

    monkeypatch.setattr(db, "_resolve_dsn", no_dsn)

    async def no_pool(**_k):  # pragma: no cover - must not be reached
        raise AssertionError("no connection without a DSN")

    monkeypatch.setattr(db.asyncpg, "create_pool", no_pool)
    got = prewarm.prewarm("browse", warm=warm.warm)
    assert got["database"] == "failed:RuntimeError"
    assert got["connection"] == "failed:RuntimeError"


def test_warm_reads_settings_probes_once_and_prepares_the_hot_statements_without_reading_rows(monkeypatch):
    monkeypatch.setattr(db, "_dsn", FAKE_DSN)
    log: list[str] = []
    made: list[FakePool] = []
    monkeypatch.setattr(db.asyncpg, "create_pool", _fake_create_pool(log, made))

    async def read(pool):  # the conftest stubs the view as not migrated; record the real read's statement instead
        return list(await pool.fetch(settings.SETTINGS_SQL))

    monkeypatch.setattr(settings, "read", read)
    db.open_at_init(warm.warm, timeout_s=1.0)
    assert log == [
        "create_pool:max_size=1",
        f"fetch:{settings.SETTINGS_SQL}",
        f"fetchval:{catalog.TEXT_UPDATED_AT_SQL}",
        f"prepare:{catalog.TOUR_CARDS_SQL}",
        f"prepare:{catalog.COUNTRIES_SQL}",
        f"prepare:{catalog.TOUR_BY_SLUG_SQL}",
        f"prepare:{countries.COUNTRIES_SQL}",
    ]
    # The probe answer is kept: the first catalog request does not ask again.
    assert db.event_loop().run_until_complete(catalog.has_text_updated_at(made[0])) is True
    assert sum(1 for x in log if x.startswith("fetchval:")) == 1


def test_warm_statements_follow_the_probe():
    assert warm.statements(True)[0] == catalog.TOUR_CARDS_SQL
    assert warm.statements(False)[0] == catalog.TOUR_CARDS_SQL_PRE_359
    assert warm.statements(False)[2] == catalog.TOUR_BY_SLUG_SQL_PRE_359


def test_browse_handler_passes_its_warm_up_and_runs_requests_on_the_container_loop():
    src = (Path(__file__).resolve().parents[1] / "browse" / "handler.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = [n.value for n in tree.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)]
    prewarm_call = next(c for c in calls if isinstance(c.func, ast.Attribute) and c.func.attr == "prewarm")
    kw = {k.arg: k.value for k in prewarm_call.keywords}
    assert isinstance(kw.get("warm"), ast.Attribute) and kw["warm"].attr == "warm"
    assert "event_loop().run_until_complete(_run())" in src
    assert "asyncio.get_event_loop()" not in src
