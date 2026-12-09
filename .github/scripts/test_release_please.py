"""Lint of the release-please set-up (AA-891). Run from the repo root:

    python3 -m unittest discover -s .github/scripts -p 'test_*.py'

Stdlib only (this suite runs before Python dependencies are installed), so the workflows are read as text.
Pinned here:
  - the release-please config / manifest (manifest mode, bump-minor-pre-major, v-prefixed tags, CHANGELOG.md);
  - .github/workflows/release-please.yml: push to main + workflow_dispatch only, environment "ci-bot",
    GITHUB_TOKEN read-only, the release PR opened with an aa-ecosys-ci-bot App token (so required checks run on it);
  - a release commit (CHANGELOG.md + the manifest, repo root) deploys nothing: the push `paths:` filters of the two
    deploy workflows match none of the files release-please writes.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
CONFIG = ROOT / "release-please-config.json"
MANIFEST = ROOT / ".release-please-manifest.json"
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
# What a release commit touches (release-type "simple" also updates version.txt when one exists).
RELEASE_FILES = ["CHANGELOG.md", ".release-please-manifest.json", "release-please-config.json", "version.txt"]
DEPLOY_WORKFLOWS = ["deploy-web-dev.yml", "deploy-lambdas.yml"]


def _glob_re(pattern: str) -> re.Pattern[str]:
    """GitHub `paths:` glob -> regex (`**` any depth, `*` one segment, `?` one char)."""
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(f"^{out}$")


def _push_paths(text: str) -> list[str] | None:
    """The `paths:` list under `on.push` (None when push has no paths filter)."""
    lines = text.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if re.match(r"^  push:\s*$", ln))
    except StopIteration:
        return None
    paths: list[str] | None = None
    for ln in lines[start + 1:]:
        if re.match(r"^  \S", ln) or re.match(r"^\S", ln):
            break
        if re.match(r"^    paths:\s*$", ln):
            paths = []
            continue
        m = re.match(r"^      - [\"']?([^\"']+)[\"']?\s*$", ln)
        if paths is not None and m:
            paths.append(m.group(1))
        elif paths is not None and re.match(r"^    \S", ln):
            break
    return paths


class ReleasePleaseConfig(unittest.TestCase):
    def test_manifest_mode_options(self) -> None:
        cfg = json.loads(CONFIG.read_text())
        self.assertIs(cfg.get("bump-minor-pre-major"), True)
        self.assertIs(cfg.get("include-v-in-tag"), True)
        self.assertEqual(list(cfg["packages"]), ["."])
        pkg = cfg["packages"]["."]
        self.assertEqual(pkg.get("changelog-path"), "CHANGELOG.md")
        self.assertEqual(pkg.get("release-type"), "simple")

    def test_manifest_holds_one_semver(self) -> None:
        manifest = json.loads(MANIFEST.read_text())
        self.assertEqual(list(manifest), ["."])
        self.assertRegex(manifest["."], SEMVER)

    def test_no_release_as(self) -> None:
        """The next version comes from the manifest + the commits (0.3.0 + a `feat:` → 0.4.0). A `release-as` left
        in the config would make release-please propose that same version on every later release PR."""
        cfg = json.loads(CONFIG.read_text())
        self.assertNotIn("release-as", cfg)
        self.assertNotIn("release-as", cfg["packages"]["."])


class ReleaseWorkflow(unittest.TestCase):
    text = (WORKFLOWS / "release-please.yml").read_text()

    def test_triggers_only_push_to_main_and_dispatch(self) -> None:
        on_block = self.text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        events = re.findall(r"^  ([a-z_]+):", on_block, flags=re.M)
        self.assertEqual(events, ["push", "workflow_dispatch"])
        self.assertRegex(on_block, r"branches: \[main\]")

    def test_github_token_is_read_only(self) -> None:
        # Read-only for the release job; the AA-1271 report job alone gets issues: write (ReleaseRedIssue below).
        self.assertRegex(self.text, r"\npermissions:\n  contents: read\n")
        self.assertEqual(self.text.count("permissions:"), 2)
        self.assertNotIn("permissions:", self.text.split("\n  report:\n", 1)[0].split("\njobs:\n", 1)[1])

    def test_environment_release(self) -> None:
        self.assertRegex(self.text, r"\n    environment: ci-bot\n")

    def test_app_token_opens_the_release_pr(self) -> None:
        self.assertRegex(self.text, r"uses: actions/create-github-app-token@[0-9a-f]{40} # v3\.")
        for perm in ("permission-contents: write", "permission-pull-requests: write", "permission-issues: write"):
            self.assertIn(perm, self.text)
        self.assertIn("app-id: ${{ vars.AA_CI_BOT_APP_ID }}", self.text)
        self.assertIn("private-key: ${{ secrets.AA_CI_BOT_PRIVATE_KEY }}", self.text)
        self.assertRegex(self.text, r"uses: googleapis/release-please-action@[0-9a-f]{40} # v5\.")
        self.assertIn("token: ${{ steps.app-token.outputs.token }}", self.text)
        self.assertNotIn("secrets.GITHUB_TOKEN", self.text)
        self.assertNotIn("github.token", self.text.split("\n  report:\n", 1)[0])


class ReleaseRedIssue(unittest.TestCase):
    """AA-1271: a red run of main keeps one open issue (label release-please-red); the drill input tests it once."""

    text = (WORKFLOWS / "release-please.yml").read_text()
    release_job, report_job = text.split("\njobs:\n", 1)[1].split("\n  report:\n", 1)

    def test_drill_is_an_opt_in_boolean_dispatch_input(self) -> None:
        on_block = self.text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertRegex(on_block, r"  workflow_dispatch:\n    inputs:\n      drill:\n        description: [^\n]+\n"
                                   r"        type: boolean\n        default: false\n")

    def test_drill_step_runs_first_and_only_on_the_input(self) -> None:
        steps = self.release_job.split("    steps:\n", 1)[1]
        drill = steps.split("      - name: ", 2)[1]
        self.assertTrue(drill.startswith("Drill (fail on purpose)"), drill[:80])
        self.assertIn("if: ${{ inputs.drill }}", drill)
        self.assertIn("exit 1", drill)

    def test_report_job_writes_only_issues(self) -> None:
        self.assertIn("GH_TOKEN: ${{ github.token }}", self.report_job)
        perms = self.report_job.split("    permissions:\n", 1)[1].split("    env:\n", 1)[0]
        self.assertEqual(perms, "      issues: write\n")
        self.assertNotIn("actions/checkout", self.report_job)

    def test_report_job_keeps_one_issue_for_main(self) -> None:
        self.assertIn("    needs: release-please\n", self.report_job)
        self.assertIn("if: ${{ !cancelled() && github.ref == 'refs/heads/main' }}", self.report_job)
        script = self.report_job.split("        run: |\n", 1)[1]
        self.assertIn('[ "$RESULT" = "skipped" ] && exit 0', script)
        self.assertIn("gh issue list --label release-please-red --state open", script)
        green = script.split('if [ "$RESULT" = "success" ]; then', 1)[1].split("exit 0", 1)[0]
        self.assertIn('gh issue close "$N"', green)
        self.assertIn('gh issue comment "$N"', script)
        self.assertIn('gh issue create --title "$TITLE" --label release-please-red', script)


class ReleaseCommitDeploysNothing(unittest.TestCase):
    def test_push_paths_skip_release_files(self) -> None:
        for name in DEPLOY_WORKFLOWS:
            with self.subTest(workflow=name):
                paths = _push_paths((WORKFLOWS / name).read_text())
                self.assertTrue(paths, f"{name}: push needs a paths filter")
                for pattern in paths:
                    for f in RELEASE_FILES:
                        self.assertFalse(_glob_re(pattern.lstrip("!")).match(f), f"{name}: {pattern} matches {f}")

    def test_glob_helper(self) -> None:
        self.assertTrue(_glob_re("frontend/**").match("frontend/app/page.tsx"))
        self.assertFalse(_glob_re("frontend/**").match("CHANGELOG.md"))
        self.assertTrue(_glob_re("**").match("CHANGELOG.md"))


if __name__ == "__main__":
    unittest.main()
