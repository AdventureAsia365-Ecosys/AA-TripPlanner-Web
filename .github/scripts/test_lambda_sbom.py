"""Tests for the Lambda zip SBOM check and the attestation steps of deploy-lambdas.yml (AA-1350). From the repo root:

    python3 -m unittest discover -s .github/scripts -p 'test_*.py'

Stdlib only; the workflow is read as text. Invented package names.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

import lambda_sbom as ls

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github" / "workflows" / "deploy-lambdas.yml").read_text(encoding="utf-8")
REQUIREMENTS = "# Runtime\nmango-db==1.2.0\n# why\nPapaya[crypto]==3.0  # note\n\n# Dev / test\nkiwitest==9.0\n"
CONTENT = {"mango_db": "1.2.0", "papaya": "3.0", "seedling": "0.4"}  # seedling: transitive


class CheckTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.zip = self.dir / "browse.zip"
        with zipfile.ZipFile(self.zip, "w") as archive:
            for name, version in CONTENT.items():
                archive.writestr(f"{name}-{version}.dist-info/METADATA",
                                 f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\nVersion: 99\n")
            archive.writestr("backend/requirements.txt", REQUIREMENTS)
        (self.dir / "requirements.txt").write_text(REQUIREMENTS)

    def run_check(self, packages: dict[str, str], digest: str = "", requirements: str = "") -> tuple[int, str]:
        digest = digest or hashlib.sha256(self.zip.read_bytes()).hexdigest()
        sbom = {"bomFormat": "CycloneDX", "metadata": {"component": {"version": f"sha256:{digest}"}},
                "components": [{"type": "file", "name": "x.so"}] + [
                    {"name": n, "version": v, "purl": f"pkg:pypi/{n}@{v}"} for n, v in packages.items()]}
        (self.dir / "browse.cdx.json").write_text(json.dumps(sbom))
        if requirements:
            (self.dir / "requirements.txt").write_text(requirements)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ls.main(["check", "--zip", str(self.zip), "--sbom", str(self.dir / "browse.cdx.json"),
                            "--requirements", str(self.dir / "requirements.txt")])
        return code, out.getvalue()

    def test_matching_sbom_passes_with_other_name_spelling(self) -> None:
        code, out = self.run_check({"mango-db": "1.2.0", "papaya": "3.0", "seedling": "0.4"})
        self.assertEqual(code, 0, out)
        self.assertIn("3 Python packages", out)

    def test_empty_sbom_fails(self) -> None:
        code, out = self.run_check({})
        self.assertEqual(code, 1)
        self.assertIn("mango-db 1.2.0 (runtime requirement)", out)

    def test_missing_transitive_wrong_version_and_dev_tool_fail(self) -> None:
        cases = {"seedling 0.4 (installed in the zip)": {"mango-db": "1.2.0", "papaya": "3.0"},
                 "the SBOM has 1.1.0": {**CONTENT, "mango_db": "1.1.0"},
                 "kiwitest 9.0: in the SBOM, not installed": {**CONTENT, "kiwitest": "9.0"}}
        for message, packages in cases.items():
            with self.subTest(message):
                code, out = self.run_check(packages)
                self.assertEqual(code, 1)
                self.assertIn(message, out)

    def test_sbom_of_another_zip_fails(self) -> None:
        code, out = self.run_check(CONTENT, digest="0" * 64)
        self.assertEqual(code, 1)
        self.assertIn("the zip is sha256:", out)

    def test_a_requirement_the_check_cannot_read_fails(self) -> None:
        for text in ("mango-db>=1\n", "# Dev / test\nkiwitest==9.0\n"):
            with self.subTest(text):
                self.assertEqual(self.run_check(CONTENT, requirements=text)[0], 1)

    def test_repo_requirements_parse_and_the_packager_stops_at_the_same_marker(self) -> None:
        pins = ls.runtime_pins((ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8"))
        self.assertIn("asyncpg", pins)
        self.assertNotIn("pytest", pins)
        packager = (ROOT / "backend" / "package_lambdas.sh").read_text(encoding="utf-8")
        self.assertIn("/" + ls.DEV_MARKER.replace("/", r"\/") + "/{exit}", packager)


class WorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.head, jobs = WORKFLOW.split("\njobs:\n", 1)
        self.jobs = dict(re.findall(r"^  ([a-z]+):\n((?:(?:    .*|\s*#.*)?\n)+)", jobs, re.M))
        self.steps = re.split(r"^      - ", self.jobs["deploy"], flags=re.M)[1:]

    def index(self, text: str) -> int:
        hits = [i for i, step in enumerate(self.steps) if text in step]
        self.assertEqual(len(hits), 1, f"{text!r} in steps {hits}")
        return hits[0]

    def test_order_build_sbom_check_attest_then_aws(self) -> None:
        attests = [i for i, s in enumerate(self.steps) if "uses: actions/attest@" in s]
        order = [self.index("run: bash backend/package_lambdas.sh"), self.index("tool: syft"), self.index("syft scan"),
                 self.index("actions/upload-artifact@"), *attests,
                 self.index("aws-actions/configure-aws-credentials@"), self.index("aws s3 cp"),
                 self.index("update-function-code")]
        self.assertEqual(order, sorted(order))
        self.assertIn("lambda_sbom.py check", self.steps[self.index("syft scan")])

    def test_every_uploaded_zip_has_provenance_and_its_own_sbom_attestation(self) -> None:
        attests = [s for s in self.steps if "uses: actions/attest@" in s]
        provenance = [s for s in attests if "sbom-path:" not in s]
        self.assertEqual(len(provenance), 1)
        uploaded = re.search(r"for name in ([a-z ]+); do", self.steps[self.index("aws s3 cp")])[1].split()
        self.assertEqual(uploaded, ["browse", "assembly", "jobs"])
        self.assertIn(f"for name in {' '.join(uploaded)}; do", self.steps[self.index("syft scan")])
        self.assertEqual(len(attests), 1 + len(uploaded))
        for name in uploaded:
            self.assertIn(f"dist/tripplanner/{name}.zip", provenance[0])
            pair = f"subject-path: dist/tripplanner/{name}.zip\n          sbom-path: dist/sbom/{name}.cdx.json\n"
            self.assertEqual(sum(pair in s for s in attests), 1, name)

    def test_a_failed_attestation_stops_the_deploy(self) -> None:
        self.assertNotIn("continue-on-error", self.jobs["deploy"])
        self.assertFalse([s for s in self.steps if re.search(r"^        if:", s, re.M)])

    def test_only_the_deploy_job_may_write_attestations(self) -> None:
        self.assertNotIn("write", self.head.split("\npermissions:", 1)[1].split("\n\n", 1)[0])
        self.assertEqual(WORKFLOW.count("attestations: write"), 1)
        block = re.search(r"^    permissions:\n((?:      .*\n)+)", self.jobs["deploy"], re.M)[1]
        self.assertEqual(sorted(re.findall(r"^      ([a-z-]+: [a-z]+)", block, re.M)),
                         ["attestations: write", "contents: read", "id-token: write"])


if __name__ == "__main__":
    unittest.main()
