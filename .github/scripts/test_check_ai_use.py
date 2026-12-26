"""Tests of .github/scripts/check_ai_use.py (AA-1346): offline, a fake GitHub.

Run: python3 -B -m unittest discover -s .github/scripts -p 'test_check_ai_use.py'
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_ai_use as check  # noqa: E402

COLUMNS = ["Surface", "Stages", *check.gen.REGISTER_COLUMNS]


def register(facts: list[dict]) -> bytes:
    rows = [COLUMNS, ["---"] * len(COLUMNS)]
    rows += [
        ["tripplanner", "`zz`", f["key"], f["title"], f["purpose"], "; ".join(f["providers"]), f["data"], f["check"]]
        for f in facts
    ]
    table = "\n".join("| " + " | ".join(r) + " |" for r in rows)
    return f"{check.gen.REGISTER_BEGIN}\n{table}\n{check.gen.REGISTER_END}\n".encode()


def github(generator: bytes | None = None, facts: list[dict] | None = None):
    committed = json.loads(check.GENERATED.read_text(encoding="utf-8"))["surfaces"]["tripplanner"]

    def get(path: str, _accept: str) -> bytes | None:
        if "/AA-Partner/contents/api/scripts/gen_legal_annex.py?ref=main" in path:
            return check.GENERATOR.read_bytes() if generator is None else generator
        assert "/AA-Ecosys/contents/docs/architecture/ai-use-register.md?ref=master" in path, path
        return register(committed if facts is None else facts)

    return get


class CheckAiUse(unittest.TestCase):
    def test_the_committed_files_match(self):
        self.assertEqual(check.problems(github()), [])

    def test_an_edited_generator_fails(self):
        self.assertIn("differs from AA-Partner main", check.problems(github(generator=b"# other"))[0])

    def test_a_changed_register_row_fails_with_the_command(self):
        row = {"key": "zz", "title": "Zz", "purpose": "Zz.", "providers": ["Zz AI"], "data": "Zz.", "check": "Zz."}
        self.assertIn("--surfaces tripplanner --out", check.problems(github(facts=[row]))[0])

    def test_a_missing_file_or_a_broken_register_fails(self):
        self.assertIn("not found", check.problems(lambda _p, _a: None)[0])
        self.assertIn("no row for tripplanner", check.problems(github(facts=[]))[0])

    def test_main_reports_and_exits(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(check.main(github()), 0)
            self.assertEqual(check.main(lambda _p, _a: None), 1)
        self.assertIn("ok    ", out.getvalue())
        self.assertIn("FAIL  ", out.getvalue())

    def test_no_reusable_workflow_runs_the_check(self):
        """It compares with other repos' branches, so it must not sit in a workflow a deploy can call (ci.yml)."""
        workflows = check.GENERATOR.parents[1] / "workflows"
        users = [p for p in sorted(workflows.glob("*.yml")) if "check_ai_use.py" in self.commands(p)]
        self.assertEqual([p.name for p in users], ["ai-register-sync.yml"])
        self.assertNotIn("workflow_call", self.commands(users[0]))

    @staticmethod
    def commands(workflow: Path) -> str:
        lines = workflow.read_text(encoding="utf-8").splitlines()
        return "\n".join(line for line in lines if not line.lstrip().startswith(("#", '- "')))


if __name__ == "__main__":
    unittest.main()
