"""AA-1267 — the browse Lambda's set-up runs in the init phase (backend/shared/prewarm.py, db.prefetch_dsn).

Offline: every AWS read is a fake; off Lambda (no AWS_LAMBDA_FUNCTION_NAME) nothing runs at all.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from backend.shared import auth, db, observability, prewarm

LAMBDA_NAME = "aa-tripplanner-test-browse"
FAKE_DSN = "postgresql://reader@db.invalid:5432/app"  # invented, never a real host


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(db, "_dsn", None)
    auth.reset_cache()
    yield
    auth.reset_cache()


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
