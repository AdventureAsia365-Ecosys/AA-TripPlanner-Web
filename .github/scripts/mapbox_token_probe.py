#!/usr/bin/env python3
"""The public Mapbox token answers the site's own origin only (lesson S239, guard S313).

The token ships in the browser bundle, so its URL restriction is what keeps it from being used elsewhere. The style JSON
answers 200 to any Referer even on a restricted token; tiles do not. This probe asks for one v4 vector tile twice:

  Referer https://evil.example.com/   must get 403 (else the restriction is gone);
  Referer <site origin>/              must get 200 (else the map of the live site is broken).

Environment: MAPBOX_TOKEN (the public token), SITE_URL. Neither the token nor a URL that holds it is ever printed.
Stdlib only. Run by .github/workflows/mapbox-token-probe.yml; tests: test_mapbox_token_probe.py.
Exit 0 = both answers as expected, 1 = one is not, 2 = not configured.
"""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from urllib.parse import quote

TILE = "https://api.mapbox.com/v4/mapbox.mapbox-streets-v8/0/0/0.mvt?access_token="
FOREIGN = "https://evil.example.com/"

Fetch = Callable[[str, str], int]


def fetch_status(url: str, referer: str) -> int:
    """The HTTP status of GET `url` sent with `referer`; 0 when nothing answered."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Referer": referer}), timeout=30) as res:
            return res.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return 0


def problems(token: str, site: str, fetch: Fetch) -> list[str]:
    url = TILE + quote(token, safe="")
    found = []
    foreign = fetch(url, FOREIGN)
    if foreign != 403:
        found.append(f"a foreign Referer got HTTP {foreign} on a tile, expected 403: check the token's URL restriction")
    own = fetch(url, site.rstrip("/") + "/")
    if own != 200:
        found.append(f"the site's own Referer got HTTP {own} on a tile, expected 200: the live map cannot load")
    return found


def main(env: dict[str, str] | None = None, fetch: Fetch = fetch_status) -> int:
    env = dict(os.environ) if env is None else env
    token, site = env.get("MAPBOX_TOKEN", ""), env.get("SITE_URL", "")
    if not token or not site:
        print("::error::MAPBOX_TOKEN or SITE_URL is not set: nothing was probed")
        return 2
    found = problems(token, site, fetch)
    for line in found:
        print(f"::error title=Mapbox token::{line}")
    if not found:
        print("OK: a tile answers 403 to a foreign Referer and 200 to the site's own.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
