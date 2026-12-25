"""AA-1480 slice 5 (root docs/architecture/photo-delivery.md) — no TripPlanner code builds a photo URL on a CIS host.

CIS publishes the finished URL of every photo size (catalog views, CIS 566). A URL joined here from the CIS host and a
photo path would keep every photo tied to the CIS API being up, and would ignore the setting cis.photos.public_host.
Every Lambda and web source file is scanned, comments left out:

- the photo route ``content/photos`` may be written only where a URL is recognised (frontend/lib/photos.ts);
- the CIS API host, and the variable that holds it, may be read only by the two web calls to CIS that are not photos.
"""
from __future__ import annotations

import ast
import io
import re
import tokenize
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


def _python_code(text: str) -> str:
    """Python source without comments and docstrings, read by the parser: any other string (SQL, a URL) stays."""
    lines = text.split("\n")
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            row, col = token.start
            lines[row - 1] = lines[row - 1][:col]
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if ast.get_docstring(node, clean=False) is None:
            continue
        doc = node.body[0]
        first, last = doc.lineno - 1, doc.end_lineno - 1
        before = lines[first].encode()[: doc.col_offset].decode()  # the parser counts columns in bytes
        after = lines[last].encode()[doc.end_col_offset :].decode()
        lines[first : last + 1] = [before, *[""] * (last - first)]
        lines[last] += after
    return "\n".join(lines)


def _strip_comments(text: str, suffix: str) -> str:
    """The code without comments and docstrings; in web code a comment beside code stays (stricter)."""
    if suffix == ".py":
        return _python_code(text)
    # A block comment ends at its own first "*/", so a match never runs over code into the next comment.
    text = re.sub(r"(?m)^[ \t]*\{?/\*(?:(?!\*/)(?:.|\n))*\*/\}?[ \t]*$", "", text)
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
    ("frontend/lib/x.ts", "/* a */ const u = CIS_PUBLIC_API_BASE + path;\n/* b */"),
    ("backend/browse/x.py", 'def f(): "doc"; return "https://api-cis.example" + path'),
])
def test_the_guard_catches_a_joined_url(rel, code):
    assert findings(rel, code)


PHOTO_BASE = 'PHOTO_BASE = "https://api-cis.example/content/photos/"'


def test_the_guard_reads_the_code_after_a_triple_quoted_constant():
    code = f'SQL = """\nSELECT 1\n"""\n{PHOTO_BASE}\n\n\ndef f():\n    """What f does."""\n    return SQL\n'
    assert len(findings("backend/browse/x.py", code)) == 2


@pytest.mark.parametrize("rel", ["backend/browse/catalog.py", "backend/browse/covers.py", "backend/browse/stops.py",
                                 "backend/browse/tenant_tours.py", "backend/browse/destinations.py"])
def test_the_guard_reads_every_part_of_the_photo_readers(rel):
    """A photo base written before any top-level statement, or at the end, of the real file is found."""
    text = (ROOT / rel).read_text(encoding="utf-8")
    lines = text.splitlines()
    # After the docstring and the __future__ import, which stay first; a decorated function starts at the decorator.
    starts = [min([n.lineno, *(d.lineno for d in getattr(n, "decorator_list", []))]) for n in ast.parse(text).body[2:]]
    assert len(starts) > 3
    assert [at for at in [*starts, len(lines) + 1]
            if not findings(rel, "\n".join([*lines[:at - 1], PHOTO_BASE, *lines[at - 1:]]))] == []


@pytest.mark.parametrize("rel, code", [
    ("backend/browse/x.py", '"""The route /content/photos/<id>."""\n# api-cis.example/content/photos\nx = 1'),
    ("frontend/lib/x.ts", "// `<CIS API>/content/photos/<id>`\nconst x = photo.url;"),
])
def test_the_guard_ignores_prose(rel, code):
    assert findings(rel, code) == []
