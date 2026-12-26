#!/usr/bin/env python3
"""Refuse a Lambda zip SBOM that does not describe the zip (AA-1350; deploy-lambdas.yml runs it).

    python3 .github/scripts/lambda_sbom.py check --requirements backend/requirements.txt \\
        --zip dist/tripplanner/browse.zip --sbom dist/sbom/browse.cdx.json

syft exits 0 when it recognises no package at all, and it also reads the backend/requirements.txt shipped inside the
zip, which names the test tools that are NOT in the zip. So the SBOM (CycloneDX JSON of `syft scan file:<zip>`) must:

  1. describe this zip: metadata.component.version is the sha256 of the bytes on disk;
  2. list every Python distribution installed in the zip (*.dist-info/METADATA at its root), at its version, and no
     other PyPI package;
  3. list every runtime requirement (requirements.txt up to "# Dev / test", the block package_lambdas.sh installs)
     at its pin.

Stdlib only. Exit 0 = the SBOM matches, 1 = findings (one ::error:: line each).
"""
from __future__ import annotations

import argparse
import email.parser
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

DEV_MARKER = "# Dev / test"  # the line package_lambdas.sh stops at
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;#]+)$")
DIST_INFO = re.compile(r"^[^/]+\.dist-info/METADATA$")


def normalise(name: str) -> str:
    """PEP 503 name: typing_extensions, Typing.Extensions and typing-extensions are one package."""
    return re.sub(r"[-_.]+", "-", name).lower()


def runtime_pins(text: str) -> dict[str, str]:
    """{name: version} of the runtime block; a line that is not an exact pin is an error, never skipped."""
    pins: dict[str, str] = {}
    for raw in text.split(DEV_MARKER, 1)[0].splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = PIN.match(line)
        if not match:
            raise ValueError(f"runtime requirement is not an exact pin: {line!r}")
        pins[normalise(match[1])] = match[2]
    if not pins:
        raise ValueError("no runtime requirement found")
    return pins


def installed(zip_path: Path) -> dict[str, str]:
    """{name: version} of the distributions installed at the root of the zip."""
    found: dict[str, str] = {}
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.namelist():
            if DIST_INFO.match(member):
                meta = email.parser.Parser().parsestr(archive.read(member).decode("utf-8"), headersonly=True)
                found[normalise(meta["Name"])] = meta["Version"]
    return found


def listed(sbom: dict) -> dict[str, str]:
    """{name: version} of the PyPI packages the SBOM names."""
    return {normalise(c["name"]): c.get("version", "") for c in sbom.get("components") or []
            if str(c.get("purl", "")).startswith("pkg:pypi/")}


def problems(sbom: dict, zip_path: Path, pins: dict[str, str]) -> list[str]:
    out = []
    digest = "sha256:" + hashlib.sha256(zip_path.read_bytes()).hexdigest()
    described = ((sbom.get("metadata") or {}).get("component") or {}).get("version")
    if sbom.get("bomFormat") != "CycloneDX":
        out.append("not a CycloneDX document")
    if described != digest:
        out.append(f"describes {described}, the zip is {digest}")
    names, content = listed(sbom), installed(zip_path)
    for source, wanted in (("installed in the zip", content), ("runtime requirement", pins)):
        for name, version in sorted(wanted.items()):
            if names.get(name) != version:
                out.append(f"{name} {version} ({source}): the SBOM has {names.get(name) or 'no such package'}")
    out += [f"{name} {names[name]}: in the SBOM, not installed in the zip"
            for name in sorted(set(names) - set(content))]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a Lambda zip SBOM against the zip and the requirements.")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("--zip", type=Path, required=True)
    check.add_argument("--sbom", type=Path, required=True)
    check.add_argument("--requirements", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        sbom = json.loads(args.sbom.read_text(encoding="utf-8"))
        found = problems(sbom, args.zip, runtime_pins(args.requirements.read_text(encoding="utf-8")))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        found = [str(exc)]
    for problem in found:
        print(f"::error::{args.sbom.name}: {problem}")
    if not found:
        print(f"{args.sbom.name}: {len(listed(sbom))} Python packages, the content of {args.zip.name}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
