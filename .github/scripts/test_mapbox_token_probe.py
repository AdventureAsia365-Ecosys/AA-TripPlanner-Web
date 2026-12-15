"""Tests for .github/scripts/mapbox_token_probe.py (guard S313). A fake fetch answers; no network. Run from the repo root:

    python3 -m unittest discover -s .github/scripts -p 'test_mapbox_token_probe.py'
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("mapbox_probe", Path(__file__).resolve().parent / "mapbox_token_probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

SITE = "https://planner.example.test"
ENV = {"MAPBOX_TOKEN": "fake-value", "SITE_URL": SITE}


def run(foreign: int, own: int, env=None):
    calls = []

    def fetch(url, referer):
        calls.append((url, referer))
        return foreign if referer == probe.FOREIGN else own

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = probe.main(ENV if env is None else env, fetch)
    return code, out.getvalue(), calls


class ProbeTests(unittest.TestCase):
    def test_a_restricted_token_passes(self):
        code, _, calls = run(403, 200)
        self.assertEqual(code, 0)
        self.assertEqual([referer for _, referer in calls], ["https://evil.example.com/", SITE + "/"])

    def test_the_probe_reads_tiles_not_the_style(self):
        for url, _ in run(403, 200)[2]:
            self.assertIn("/v4/", url)
            self.assertIn(".mvt?", url)

    def test_an_unrestricted_token_fails(self):
        code, out, _ = run(200, 200)
        self.assertEqual(code, 1)
        self.assertIn("expected 403", out)

    def test_a_token_the_site_cannot_use_fails(self):
        for own in (403, 401, 0):
            self.assertEqual(run(403, own)[0], 1)

    def test_no_token_is_an_error_not_a_pass(self):
        self.assertEqual(run(403, 200, {"SITE_URL": SITE})[0], 2)

    def test_the_token_is_never_printed(self):
        for answers in ((403, 200), (200, 403)):
            self.assertNotIn("fake-value", run(*answers)[1])


if __name__ == "__main__":
    unittest.main()
