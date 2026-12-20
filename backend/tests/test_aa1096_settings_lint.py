"""AA-1096 — settings-lint, the CI guard of TripPlanner's admin-editable settings (root thresholds audit
docs/audits/2026-11-13-S279-session/thresholds-audit/ section 5.4; tech lead S279: a threshold, limit, cap or policy
value is a setting the administrator edits on the CIS admin page Platform › Settings, never a code literal or an env
var alone). The TripPlanner copy of AA-CIS-App tests/unit/test_s279_settings_lint.py; the CI job "Settings Lint"
(.github/workflows/ci.yml) runs this file on every pull request.

1. **No new policy constant in the backend.** In every module of ``backend/`` (:data:`SCANNED`, minus the tests, the
   vendored CIS copies ``aa_llm`` and ``shared/identity_verifier.py``, which AA-CIS-App lints, and the CI helper
   scripts), a module-level UPPER_CASE constant
   whose name looks like policy (``*_MAX``, ``MAX_*``, ``*_CAP``, ``*_LIMIT``, ``*_DAYS``, ``*_HOURS``, ``*_PCT``,
   ``*_THRESHOLD``, ``*_USD``, ``*_ATTEMPTS``, ``*_RETRIES``, ``*_TTL``, ...) bound to a number literal, or to a number
   read from the environment (``int(_get(...))``, ``float(os.environ.get(...))``), fails unless:
   - its line carries ``# technical-constant: <reason>`` (an engineering constant: a timeout, a page size, a protocol
     bound), or
   - it is the fallback of a registry setting (``backend/config.py``, the ``attr`` of a
     ``backend.shared.settings.SETTINGS`` entry: the CIS registry row wins, the constant only serves while the view
     cannot be read), or
   - it is in the baseline of the constants that were there on 14/11/2026
     (``fixtures/aa1096_settings_lint_baseline.json``, a list that only shrinks).
   Fix: add the value to the registry (a CIS migration seed row with app ``tripplanner`` + a ``SETTINGS`` entry here,
   lane L5 pattern), or mark a true engineering constant.
2. **The baseline only shrinks.** A baseline entry whose constant is gone (or is now a setting or marked) fails until
   it is removed from the file.
3. **No policy value inline either** (AA-1449, S317: the AA-Booking settings-lint rule 8, copied). Over the same
   modules, a number other than 0 in ``timedelta(...)`` (``timedelta(<unit>=1)`` is the calendar step), a number
   compared with ``.days`` / ``.hours`` / ``.seconds`` / ``.minutes`` / ``.weeks`` / ``total_seconds()``, or a numeric
   default of an argument named like policy (``max_attempts=5``) fails unless a line of the expression carries
   ``# technical-constant: <reason>`` or it is in ``fixtures/aa1449_inline_literals_baseline.json`` (counts per
   finding on 20/12/2026, a list that only shrinks).

The other direction (every registry key has a reader, every reader key exists) is ``test_s279_settings.py``.
No DB, no network. Rewrite the baselines only to remove entries: ``python -m backend.tests.test_aa1096_settings_lint``
from the repo root.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest

from backend.shared import settings

BACKEND = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).resolve().parent / "fixtures" / "aa1096_settings_lint_baseline.json"

SCANNED = ("",)                                      # the whole backend package
# tests; the vendored CIS byte copies (aa_llm, the identity verifier: linted in AA-CIS-App, their owner, and
# compared byte for byte by test_vendored_copies.py, so a marker here would break the copy); CI helper scripts.
EXCLUDED = ("tests/", "aa_llm/", "shared/identity_verifier.py", "scripts/")
POLICY_NAME = re.compile(
    r"(^|_)(MAX|MIN|CAP|LIMIT|LIMITS|DAYS|HOURS|PCT|PERCENT|THRESHOLD|THRESHOLDS|USD|ATTEMPTS|RETRIES|QUOTA|BUDGET|"
    r"FLOOR|CEILING|TTL)(_|$)"
)
MARK = "# technical-constant:"
ENV_NAMES = ("_get", "getenv", "environ")            # config._get(name, default) is the env reader of config.py
ENV_ATTRS = ("get", "getenv", "environ")


def _files() -> list[Path]:
    out: list[Path] = []
    for rel in SCANNED:
        p = BACKEND / rel
        out.extend([p] if p.suffix == ".py" else sorted(p.rglob("*.py")))
    keep = []
    for p in out:
        rel = p.relative_to(BACKEND).as_posix()
        if "__pycache__" in p.parts or rel.startswith(EXCLUDED):
            continue
        keep.append(p)
    return keep


def _is_number(node: ast.AST | None) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        node = node.operand
    return isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool)


def _env_read(node: ast.AST | None) -> bool:
    """int(_get(...)) / float(os.environ.get(...)) / int(os.getenv(...)) and the like: a numeric env read."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("int", "float")):
        return False
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute) and n.attr in ENV_ATTRS:
            return True
        if isinstance(n, ast.Name) and n.id in ENV_NAMES:
            return True
    return False


def setting_fallbacks() -> set[str]:
    """``config.py:<attr>`` of every registry setting: the fallback the CIS row overrides (lint rule 1, exception 2)."""
    return {f"config.py:{s.attr}" for s in settings.SETTINGS.values()}


def findings() -> list[str]:
    """Every policy-looking numeric constant or numeric env read at module level of a scanned file, unmarked and not a
    registry fallback, as ``<path under backend/>:<NAME>``."""
    allowed = setting_fallbacks()
    out = []
    for path in _files():
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        rel = path.relative_to(BACKEND).as_posix()
        for node in ast.parse(text).body:
            targets: list[ast.expr] = []
            value = None
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            for t in targets:
                if not (isinstance(t, ast.Name) and t.id.isupper() and POLICY_NAME.search(t.id)):
                    continue
                if not (_is_number(value) or _env_read(value)):
                    continue
                if MARK in lines[node.lineno - 1] or f"{rel}:{t.id}" in allowed:
                    continue
                out.append(f"{rel}:{t.id}")
    return sorted(set(out))


def _baseline() -> list[str]:
    return json.loads(BASELINE.read_text(encoding="utf-8"))["constants"]


def test_no_new_policy_constant_in_the_backend() -> None:
    new = sorted(set(findings()) - set(_baseline()))
    assert not new, (
        "policy-looking constants with no setting (make each a registry setting, lane L5 pattern: a CIS seed row with "
        f"app 'tripplanner' + backend/shared/settings.py SETTINGS, or mark '{MARK} <reason>'): {new}"
    )


def test_the_baseline_only_shrinks() -> None:
    stale = sorted(set(_baseline()) - set(findings()))
    assert not stale, (
        f"remove these from {BASELINE.name} (python -m backend.tests.test_aa1096_settings_lint): {stale}"
    )


def test_the_baseline_is_sorted_and_unique() -> None:
    base = _baseline()
    assert base == sorted(set(base))


def test_every_setting_fallback_exists_in_config() -> None:
    config_text = (BACKEND / "config.py").read_text(encoding="utf-8")
    for s in settings.SETTINGS.values():
        assert re.search(rf"^{s.attr}\b", config_text, re.M), f"{s.key}: config.{s.attr} is gone"


def test_the_lint_catches_a_new_cap(tmp_path: Path, monkeypatch) -> None:
    mod = tmp_path / "zz_lint"
    mod.mkdir(parents=True)
    (mod / "m.py").write_text(
        "import os\nRUN_CAP_USD = 5.0\nPOOL_SIZE = 3\nWAIT_DAYS = 2  # technical-constant: x\n"
        'RETRY_MAX = int(os.environ.get("ZZ", "3"))\nHOLD_HOURS = int(_get("ZZ_H", "48"))\nNAME_MAX = "x"\n'
        "MAX_STOPS: int = -1\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text("SKIP_MAX = 1\n", encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "BACKEND", tmp_path)
    assert findings() == [
        "zz_lint/m.py:HOLD_HOURS", "zz_lint/m.py:MAX_STOPS", "zz_lint/m.py:RETRY_MAX", "zz_lint/m.py:RUN_CAP_USD",
    ]


# --- inline literals (AA-1449: the AA-Booking settings-lint rule 8, copied) -------------------------------------------
# A finding is a number other than 0 in ``timedelta(...)`` (``timedelta(<unit>=1)``, the calendar step "next day", is
# not one), a number compared directly with ``.days`` / ``.hours`` / ``.seconds`` / ``.minutes`` / ``.weeks`` /
# ``total_seconds()``, or a numeric default of an argument named like policy (``max_attempts=5``, ``hold_hours=48``;
# ``limit`` alone is a page size). It fails unless a line of the expression carries ``# technical-constant: <why>``
# or it is in ``INLINE_BASELINE`` (counts per finding on 20/12/2026, a list that only shrinks).

INLINE_BASELINE = Path(__file__).resolve().parent / "fixtures" / "aa1449_inline_literals_baseline.json"
DURATION_ATTRS = ("days", "hours", "seconds", "minutes", "weeks")
PAGE_SIZE_ARGS = ("limit",)


def _literal_number(node: ast.AST | None) -> float | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        node = node.operand
    if isinstance(node, ast.Constant) and type(node.value) in (int, float) and node.value != 0:
        return node.value
    return None


def _is_duration(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and node.attr in DURATION_ATTRS:
        return True
    return isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "total_seconds"


def _call_name(node: ast.Call) -> str:
    return getattr(node.func, "id", getattr(node.func, "attr", ""))


def _inline_hits(tree: ast.AST) -> list[tuple[ast.AST, str]]:
    hits: list[tuple[ast.AST, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _call_name(node) == "timedelta":
            values = [_literal_number(a) for a in [*node.args, *(k.value for k in node.keywords)]]
            if any(v is not None and v != 1 for v in values):
                hits.append((node, "timedelta"))
        elif isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            for a, b in zip(sides, sides[1:], strict=False):
                if (_is_duration(a) and _literal_number(b) is not None) or (
                    _is_duration(b) and _literal_number(a) is not None
                ):
                    hits.append((node, "compare"))
                    break
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            args = node.args
            positional = [*args.posonlyargs, *args.args]
            pairs = list(zip(positional[len(positional) - len(args.defaults) :], args.defaults, strict=True))
            pairs += [(a, d) for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is not None]
            for arg, default in pairs:
                if arg.arg in PAGE_SIZE_ARGS or _literal_number(default) is None:
                    continue
                if POLICY_NAME.search(arg.arg.upper()):
                    hits.append((default, f"default {arg.arg}"))
    return hits


def inline_lint(rel: str, source: str) -> list[str]:
    """Inline findings of one module as ``<rel>:<kind>:<expression>`` (no line number: the baseline survives edits)."""
    lines = source.splitlines()
    found = []
    for node, kind in _inline_hits(ast.parse(source)):
        span = lines[node.lineno - 1 : (node.end_lineno or node.lineno)]
        if any(MARK in line for line in span):
            continue
        found.append(f"{rel}:{kind}:{ast.unparse(node)[:80]}")
    return found


def inline_findings(files: list[Path] | None = None) -> dict[str, int]:
    counts: dict[str, int] = {}
    for p in files if files is not None else _files():
        for f in inline_lint((p.relative_to(BACKEND) if p.is_relative_to(BACKEND) else Path(p.name)).as_posix(), p.read_text(encoding="utf-8")):
            counts[f] = counts.get(f, 0) + 1
    return dict(sorted(counts.items()))


def _inline_baseline() -> dict[str, int]:
    return json.loads(INLINE_BASELINE.read_text(encoding="utf-8"))["findings"]


def test_no_new_inline_policy_literal() -> None:
    base = _inline_baseline()
    new = {k: n for k, n in inline_findings().items() if n > base.get(k, 0)}
    assert not new, f"inline durations / limits with no setting (read a setting, or mark the line '{MARK} <why>'): {new}"


def test_the_inline_baseline_only_shrinks() -> None:
    current = inline_findings()
    stale = {k: n for k, n in _inline_baseline().items() if current.get(k, 0) < n}
    assert not stale, f"lower these in {INLINE_BASELINE.name} (python -m backend.tests.test_aa1096_settings_lint): {stale}"


@pytest.mark.parametrize(
    "planted",
    [
        "from datetime import timedelta\nHOLD = timedelta(days=30)\n",
        "import datetime as dt\ndef f(a, b):\n    return (b - a).days > 366\n",
        "def f(d):\n    return d.total_seconds() >= 3600\n",
        "def f(d):\n    return 7 < d.days\n",
        "def hold(case, hold_hours=48):\n    return case\n",
        "async def run(*, max_attempts=5):\n    return 1\n",
    ],
)
def test_inline_lint_catches_a_planted_value(planted: str) -> None:
    assert inline_lint("assembly/quotes.py", planted)


@pytest.mark.parametrize(
    "allowed",
    [
        "from datetime import timedelta\nNEXT = timedelta(days=1)\nZERO = timedelta(0)\n",
        "def f(d):\n    return d.days < 0\n",
        "def f(n, facts):\n    return 1 <= n < facts.days\n",
        "def page(limit=50, name='x', flag=True):\n    return limit\n",
        "from datetime import timedelta\nX = timedelta(days=31)  # technical-constant: one calendar month window\n",
        "def f(d):\n    return (\n        d.days\n        > 31  # technical-constant: a calendar month\n    )\n",
    ],
)
def test_inline_lint_allows_a_technical_value(allowed: str) -> None:
    assert inline_lint("assembly/quotes.py", allowed) == []


def test_a_planted_inline_value_turns_the_check_red(tmp_path: Path) -> None:
    src = tmp_path / "zz_quotes.py"
    src.write_text("from datetime import timedelta\nEXPIRY = timedelta(days=14)\n", encoding="utf-8")
    found = {k.split(":", 1)[1]: n for k, n in inline_findings([src]).items()}
    assert found == {"timedelta:timedelta(days=14)": 1}


def _write_inline_baseline() -> None:
    current = inline_findings()
    if INLINE_BASELINE.exists():  # never adds a finding or raises a count: a new one is fixed or marked instead
        old = _inline_baseline()
        current = {k: min(n, old[k]) for k, n in current.items() if k in old}
    INLINE_BASELINE.write_text(
        json.dumps(
            {
                "_doc": "AA-1449 inline-literal baseline (the AA-Booking settings-lint rule 8): inline durations, "
                "duration comparisons and policy-named numeric defaults on 20/12/2026 (finding -> count). "
                "Only shrinks.",
                "findings": current,
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"wrote {INLINE_BASELINE.name} ({len(current)} entries)")


if __name__ == "__main__":  # rewrite the baseline to the current findings (only to remove entries)
    _write_inline_baseline()
    current = findings()
    BASELINE.write_text(
        json.dumps(
            {
                "_doc": "AA-1096 settings-lint baseline: policy-looking constants of the TripPlanner backend on "
                        "14/11/2026 that are not registry settings yet and not marked technical. Only shrinks.",
                "constants": current,
            },
            indent=1,
        ) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {BASELINE.relative_to(BACKEND)} ({len(current)} entries)")
