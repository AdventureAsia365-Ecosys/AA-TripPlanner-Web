"""The AI features on the legal pages are what the root AI Use Register says (AA-1346).

Two files here are copies, and both must be fresh:

1. ``.github/scripts/gen_legal_annex.py`` is a byte copy of AA-Partner ``api/scripts/gen_legal_annex.py`` (the one
   generator of public legal data; never edit the copy);
2. ``frontend/lib/aiUse.generated.json`` is what that script makes of the ``tripplanner`` rows of the root
   ``docs/architecture/ai-use-register.md`` on ``master``.

Reads both public repos through the GitHub API (``check_kit_provenance.github_get``; ``GITHUB_TOKEN`` only lifts the
rate limit). Standard library only. Exit codes: 0 fine, 1 a copy is stale or cannot be compared.

Usage: ``python3 .github/scripts/check_ai_use.py``
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_kit_provenance as github  # noqa: E402
import gen_legal_annex as gen  # noqa: E402

ORG = "AdventureAsia365-Ecosys"
REGISTER = gen.REGISTER_SOURCE["path"]
SURFACES = ("tripplanner",)
GENERATOR = Path(gen.__file__).resolve()
GENERATED = GENERATOR.parents[2] / "frontend" / "lib" / "aiUse.generated.json"
RERUN = (
    f"python3 .github/scripts/gen_legal_annex.py --register <AA-Ecosys>/{REGISTER} "
    f"--surfaces {','.join(SURFACES)} --out frontend/lib/aiUse.generated.json"
)


def read(get: github.Getter, repo: str, branch: str, path: str) -> bytes:
    body = get(f"/repos/{ORG}/{repo}/contents/{path}?ref={branch}", "application/vnd.github.raw")
    if body is None:
        raise github.FetchError(f"{repo}@{branch}:{path} not found: merge that change first, then run this again")
    return body


def problems(get: github.Getter, generator: Path = GENERATOR, generated: Path = GENERATED) -> list[str]:
    found: list[str] = []
    try:
        if read(get, "AA-Partner", "main", "api/scripts/gen_legal_annex.py") != generator.read_bytes():
            found.append(f"{generator.name} differs from AA-Partner main: copy that file byte for byte")
        want = gen.render(gen.extract_ai(read(get, "AA-Ecosys", "master", REGISTER).decode("utf-8"), SURFACES))
        if want != generated.read_text(encoding="utf-8"):
            found.append(f"{generated.name} is stale: {RERUN}")
    except (github.FetchError, gen.AnnexError, OSError) as exc:
        found.append(str(exc))
    return found


def main(get: github.Getter = github.github_get) -> int:
    found = problems(get)
    for problem in found:
        print(f"FAIL  {problem}")
    if not found:
        print("ok    the AI features match the root AI Use Register")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
