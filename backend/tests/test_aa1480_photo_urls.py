"""AA-1480 slice 3 — every browse answer that carries a photo hands out the URL the CIS catalog views publish.

- Before/after: ``aa1480_answers_before.json`` holds the answers of every changed route over the invented fixtures,
  recorded on the code before this change (which joined the CIS API host and the photo path). While the CIS setting
  cis.photos.public_host is ``cis_api`` each of those fields still has the same value; the change only adds fields.
- The same routes with the setting on ``cdn``: every photo URL is a file of the photos CDN, none names the CIS host.
- A hand-made cover on another host is passed as is, and a NULL URL is None (the page shows its placeholder).

Invented names and places only; no network, no database.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from backend.browse import destinations as dest_mod
from backend.browse import handler as h
from backend.browse import place_cache, tenant_tours
from backend.browse import stops as stops_mod
from backend.tests import catalog_fixture as fx

BEFORE = Path(__file__).parent / "aa1480_answers_before.json"
STOP_IDS = [f"d0000000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3)]
HAND_MADE = "https://photos.example/covers/fern-gate.jpg?id=7"
SITE = {"tenant_id": "a9e10000-0000-4000-8000-0000000000a1", "slug": "quillmere-voyages", "name": "Quillmere Voyages",
        "kind": "agency", "in_service": True, "served": True, "tp_launcher": True, "tp_branding": False,
        "theme": "{}", "locale": "en"}


class Pool(fx.FakeCatalogPool):
    """The catalog fixtures plus the reads they do not model: a tenant's site and tours, the planner's stops and the
    destination popup."""

    def __init__(self, *, popup_cover: str | None = None, **kw):
        super().__init__(**kw)
        self.popup_cover = popup_cover

    def _place(self, did: str) -> dict:
        name, country, lat, lng = fx.DESTS[did]
        return fx.with_photo_urls({"destination_id": did, "destination_name": name, "name": name, "country": country,
                                   "lat": lat, "lng": lng, "cover_photo_path": self._dest_cover(did),
                                   "precision": "point", "located_by": "geoapify", "geo_status": "ok"},
                                  self.photo_host)

    def _tenant_tours(self) -> list[dict]:
        # catalog.v_tenant_tour_v1 carries the cover's path only, no URL column
        return [{**t, "version_id": "v1", "human_edited": False, "seo_title": None, "seo_meta": None}
                for t in self.tours[:3]]

    async def fetch(self, query, *args):
        if query == tenant_tours.CARDS_SQL:
            return self._tenant_tours()
        if query == tenant_tours.BY_SLUG_SQL:
            return [t for t in self._tenant_tours() if t["slug"] == args[1]]
        if query == getattr(tenant_tours, "COVERS_SQL", None):
            return [fx.with_photo_urls(p, self.photo_host) for p in fx.PHOTOS
                    if p["tour_id"] in args[0] and p["position"] == 1]
        if query == stops_mod.STOPS_SQL:
            return [{"id": cid, "name": f"Invented stop {i}", "activity": "walking", "duration_hint": "half_day",
                     "source_tour_id": "src-x", "source_day_index": i, **self._place(did)}
                    for i, (cid, did) in enumerate(zip(STOP_IDS, (fx.HANOI, fx.HALONG, fx.KANDY)), start=1)]
        return await super().fetch(query, *args)

    async def fetchrow(self, query, *args):
        if "v_tenant_tripplanner_v1" in query:
            return SITE
        if query == dest_mod.DEST_SQL:
            d = self._place(args[0])
            stored = self.popup_cover or fx.photo_urls(d["cover_photo_path"])["large"]
            urls = {f"cover_url_{s}": self.popup_cover for s in ("large", "medium", "small")} if self.popup_cover else {}
            return {**d, "id": args[0], "cover_image_url": stored, **urls}
        return await super().fetchrow(query, *args)


TOUR_SLUGS = [t["slug"] for t in fx.TOURS]
ROUTES: list[tuple[str, dict]] = [
    ("/browse/catalog/tours", {}),
    *[(f"/browse/catalog/tours/{s}", {}) for s in TOUR_SLUGS],
    ("/browse/catalog/destinations", {}),
    ("/browse/catalog/destinations/vietnam", {}),
    ("/browse/catalog/destinations/sri-lanka", {}),
    ("/browse/tenant/quillmere-voyages/tours", {}),
    *[(f"/browse/tenant/quillmere-voyages/tours/{s}", {}) for s in TOUR_SLUGS[:3]],
    ("/browse/stops", {"ids": ",".join(STOP_IDS)}),
    *[(f"/browse/destinations/{d}", {}) for d in (fx.HANOI, fx.KANDY)],
]


@pytest.fixture(autouse=True)
def _fresh_place_cache():
    place_cache.reset()
    yield
    place_cache.reset()


async def _answer(path: str, query: dict, pool: Pool) -> dict:
    resp = await h.route("GET", path, query, pool=pool)
    assert resp["statusCode"] == 200, (path, resp)
    return json.loads(resp["body"])


async def _answers(**kw) -> dict[str, dict]:
    return {path: await _answer(path, query, Pool(**kw)) for path, query in ROUTES}


def _missing(before, after, at: str = "") -> list[str]:
    """Where ``after`` does not carry what ``before`` had (a new key in an object is allowed, nothing else is)."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [m for k, v in before.items()
                for m in ([f"{at}.{k} is gone"] if k not in after else _missing(v, after[k], f"{at}.{k}"))]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [m for i, (b, a) in enumerate(zip(before, after)) for m in _missing(b, a, f"{at}[{i}]")]
    return [] if before == after else [f"{at}: {before!r} -> {after!r}"]


def _photo_urls(node, key: str = "") -> list[str]:
    if isinstance(node, dict):
        return [u for k, v in node.items() for u in _photo_urls(v, k)]
    if isinstance(node, list):
        return [u for v in node for u in _photo_urls(v, key)]
    return [node] if isinstance(node, str) and ("url" in key) else []


async def test_with_the_setting_on_cis_api_every_answer_is_the_one_from_before():
    answers = await _answers()
    if os.environ.get("AA1480_RECORD"):     # run once on the code before the change
        BEFORE.write_text(json.dumps(answers, sort_keys=True, separators=(",", ":")) + "\n")
    before = json.loads(BEFORE.read_text())
    assert set(before) == {path for path, _ in ROUTES}
    assert _missing(before, answers) == []
    urls = _photo_urls(before)
    assert len(urls) > 40 and all(u.startswith(fx.CIS_API + "/content/photos/") for u in urls)


async def test_with_the_setting_on_cdn_every_photo_is_a_cdn_file():
    before = json.loads(BEFORE.read_text())
    answers = await _answers(photo_host=fx.PHOTO_CDN)
    for path, answer in answers.items():
        # the popup's stored cover of this stand-in is a CIS URL; the answer must be the published one all the same
        urls = _photo_urls(answer)
        assert [u for u in urls if not u.startswith(fx.PHOTO_CDN + "/")] == [], path
        # the same fields carry a photo, whatever the host
        old = [u for u in _photo_urls(before[path])]
        assert len(urls) >= len(old), path
        assert "/content/photos/" not in "".join(urls), path


async def test_every_size_is_its_own_file():
    tour = (await _answers(photo_host=fx.PHOTO_CDN))[f"/browse/catalog/tours/{TOUR_SLUGS[0]}"]
    for d, prefix in ((tour, "cover_url"), (tour["photos"][0], "url")):
        assert [d[k].split("?")[0].rsplit("-", 1)[1] for k in (prefix, f"{prefix}_medium", f"{prefix}_small")] == [
            "1600.webp", "960.webp", "600.webp"]
    assert tour["photos"][0]["path"].startswith("/content/photos/")     # the identity duplicates are dropped by


async def test_the_country_hero_has_the_sizes_of_the_same_photo():
    page = (await _answers(photo_host=fx.PHOTO_CDN))["/browse/catalog/destinations/vietnam"]
    assert {page[k].split("?")[0].rsplit("-", 1)[0] for k in ("cover_url", "cover_url_medium", "cover_url_small")} == {
        page["cover_url"].split("?")[0].removesuffix("-1600.webp")}


async def test_a_hand_made_cover_on_another_host_is_passed_as_is():
    pool = Pool(popup_cover=HAND_MADE, photo_host=fx.PHOTO_CDN)
    assert (await _answer(f"/browse/destinations/{fx.HANOI}", {}, pool))["cover_image_url"] == HAND_MADE

    class HandMade(Pool):
        def _place(self, did):
            return {**super()._place(did), **{f"cover_url_{s}": HAND_MADE for s in ("large", "medium", "small")}}

    stops = (await _answer("/browse/stops", {"ids": STOP_IDS[0]}, HandMade()))["stops"]
    assert stops[0]["photo_url"] == stops[0]["photo_url_small"] == HAND_MADE


@pytest.mark.parametrize("empty", [None, ""])
async def test_a_null_or_empty_url_is_none_and_the_fallback_runs(empty):
    """A photo row without a URL must read as "no photo" (the page's placeholder), never as an empty <img src>."""
    blank = {f"{p}url_{s}": empty for p in ("", "cover_") for s in ("large", "medium", "small")}

    class NoUrls(Pool):
        async def fetch(self, query, *args):
            return [{**r, **blank, "cover_urls": json.dumps({"large": empty, "small": empty})}
                    for r in await super().fetch(query, *args)]

        async def fetchrow(self, query, *args):
            r = await super().fetchrow(query, *args)
            return r and {**r, **blank}

    for path, query in ROUTES:
        answer = await _answer(path, query, NoUrls())
        assert _photo_urls(answer) == [], path
        for t in answer.get("tours") or []:
            assert t["cover_url"] is None and t["cover_source"] is None, path
