"""AA-1480 slice 5 (root docs/architecture/photo-delivery.md) — no TripPlanner code builds a photo URL on a CIS host.

CIS publishes the finished URL of every photo size (catalog views, CIS 566). A URL joined here from the CIS host and a
photo path would keep every photo tied to the CIS API being up, and would ignore the setting cis.photos.public_host.
Every Lambda and web source file is scanned, comments left out:

- the photo route ``content/photos`` may be written only where a URL is recognised (frontend/lib/photos.ts);
- the CIS API host, and the variable that holds it, may be read only by the two web calls to CIS that are not photos.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ROUTE = re.compile(r"content/+photos")
CIS_HOST = re.compile(r"CIS_PUBLIC_API_BASE|CIS_MEDIA_URL|api-cis\.")
MAY_NAME_ROUTE = {"frontend/lib/photos.ts"}                         # isPhotoRoute: recognises, never builds
MAY_NAME_HOST = {"frontend/lib/tourPreview.ts",                     # the signed preview of a hand-made tour
                 "frontend/lib/webVitalsRoute.ts"}                  # the Web Vitals ingest
SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
SKIP_DIRS = {"node_modules", ".next", ".venv", "tests", "__pycache__", "out", "coverage"}


def _strip_comments(text: str, suffix: str) -> str:
    """The code without whole-line comments and docstrings; a trailing comment stays (stricter)."""
    if suffix == ".py":
        text = re.sub(r'(?m)^([ \t]*)"""(?:.|\n)*?"""[ \t]*$', "", text)
        return re.sub(r"(?m)^[ \t]*#.*$", "", text)
    text = re.sub(r"(?m)^[ \t]*\{?/\*(?:.|\n)*?\*/\}?[ \t]*$", "", text)
    return re.sub(r"(?m)^[ \t]*//.*$", "", text)


def findings(rel: str, text: str) -> list[str]:
    code = _strip_comments(text, Path(rel).suffix)
    out = []
    if ROUTE.search(code) and rel not in MAY_NAME_ROUTE:
        out.append(f"{rel}: names the CIS photo route; use the URL the catalog sends")
    if CIS_HOST.search(code) and rel not in MAY_NAME_HOST:
        out.append(f"{rel}: reads the CIS API host; photos never need it")
    if rel in MAY_NAME_HOST and re.search(r"photo[^\n]*(?:CIS_PUBLIC_API_BASE|api-cis)", code, re.I):
        out.append(f"{rel}: puts the CIS API host next to a photo")
    return out


def _sources() -> list[Path]:
    return [p for top in ("backend", "frontend") for p in sorted((ROOT / top).rglob("*"))
            if p.suffix in SUFFIXES and p.is_file() and not SKIP_DIRS & set(p.relative_to(ROOT).parts)
            and ".test." not in p.name]


def test_no_source_builds_a_photo_url_on_a_cis_host():
    files = _sources()
    rels = {p.relative_to(ROOT).as_posix() for p in files}
    assert {"backend/browse/catalog.py", "frontend/lib/photoResolve.ts"} | MAY_NAME_ROUTE | MAY_NAME_HOST <= rels
    assert [f for p in files for f in findings(p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8"))] == []


@pytest.mark.parametrize("rel, code", [
    ("backend/browse/x.py", 'url = CIS_API + "/content/photos/" + photo_id'),
    ("backend/browse/x.py", 'return f"{config.CIS_PUBLIC_API_BASE}{path}?size=large"'),
    ("frontend/lib/x.ts", "const u = `${process.env.CIS_PUBLIC_API_BASE}${path}`;"),
    ("frontend/components/X.tsx", "<img src={`https://api-cis.example${p.path}`} />"),
    ("frontend/lib/photoResolve.ts", "const u = `${base}/content/photos/${id}`;"),
    ("frontend/lib/tourPreview.ts", "const photoUrl = DEFAULT_CIS_PUBLIC_API_BASE + p.path;"),
])
def test_the_guard_catches_a_joined_url(rel, code):
    assert findings(rel, code)


@pytest.mark.parametrize("rel, code", [
    ("backend/browse/x.py", '"""The route /content/photos/<id>."""\n# api-cis.example/content/photos\nx = 1'),
    ("frontend/lib/x.ts", "// `<CIS API>/content/photos/<id>`\nconst x = photo.url;"),
])
def test_the_guard_ignores_prose(rel, code):
    assert findings(rel, code) == []
