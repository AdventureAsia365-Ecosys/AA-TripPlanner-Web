"""AA-812 — catalog reads for the home, tour pages and destination pages. Offline: no DB.

The fake pool (catalog_fixture.py) answers the module's exact SQL constants from rows shaped like
the CIS catalog views (migration 225). backend/tests/contracts/catalog.tour.v1.2.json is a vendored
copy of AA-Ecosys docs/contracts/catalog.tour.v1.2.json (the root repo is the source of truth); AA-847 moved the
tour answer to v1.1 (places carry located_by / precision, CIS 228), then v1.2 (slice 6d, CIS 256: a line place
carries its day stretch and shape_lo).
"""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from backend import config
from backend.browse import catalog as cat
from backend.browse import handler as h
from backend.browse import routes as routes_mod
from backend.tests import catalog_fixture as fx

SCHEMA = json.loads((Path(__file__).parent / "contracts" / "catalog.tour.v1.2.json").read_text())


async def _get(path: str, query: dict | None = None, pool=None):
    resp = await h.route("GET", path, query or {}, pool=pool or fx.FakeCatalogPool())
    return resp["statusCode"], json.loads(resp["body"]), resp["headers"]


# --- pure helpers -----------------------------------------------------------------------------

def test_slugify_matches_catalog_slug_rule():
    # The contract's example: '<title>-<country>' -> 'hanoi-and-ha-long-vietnam-3f0c2a8e'.
    assert cat.slugify("Hanoi and Ha Long Vietnam") == "hanoi-and-ha-long-vietnam"
    assert cat.slugify("Sri Lanka") == "sri-lanka"
    assert cat.slugify("  Côte d'Ivoire ") == "c-te-d-ivoire"
    assert cat.slugify(None) == ""


@pytest.mark.parametrize("slug, suffix", [
    ("hanoi-and-ha-long-vietnam-3f0c2a8e", "3f0c2a8e"),
    ("-3f0c2a8e", "3f0c2a8e"),            # empty title part still carries a suffix
    ("a--3f0c2a8e", "3f0c2a8e"),
    ("3f0c2a8e", ""),                     # no '-' before it
    ("tour-3f0c2a8", ""),                 # 7 hex
    ("tour-3f0c2a8e9", ""),               # 9 hex
    ("tour-3f0c2a8g", ""),                # not hex
    ("tour-3f0c2a8e-", ""),               # trailing '-'
    ("tour-3F0C2A8E", ""),                # callers lowercase first
    ("", ""),
])
def test_source_id_suffix(slug, suffix):
    assert cat.source_id_suffix(slug) == suffix


def test_source_id_suffix_agrees_with_the_old_regex_on_route_slugs():
    """Same answers as the replaced `.*-[0-9a-f]{8}` fullmatch over the route's [a-z0-9-] alphabet."""
    import itertools
    import re
    old = re.compile(r".*-[0-9a-f]{8}")
    tails = ["3f0c2a8e", "3f0c2a8", "3f0c2a8e9", "3f0c2a8z", "", "abcdef12"]
    heads = ["", "-", "a", "a-", "a-b", "tour-name", "x--"]
    for head, sep, tail in itertools.product(heads, ["", "-"], tails):
        s = head + sep + tail
        want = s.rsplit("-", 1)[-1] if old.fullmatch(s) else ""
        assert cat.source_id_suffix(s) == want, s


def test_source_id_suffix_is_linear_on_long_adversarial_input():
    # CodeQL py/polynomial-redos input shapes; a bounded split + fixed-length match returns at once.
    for s in ("a" * 1_000_000, "-" * 1_000_000, "-aaaaaaa" * 125_000, "a-" * 500_000):
        assert cat.source_id_suffix(s) == ""


@pytest.mark.parametrize("text,months", [
    ("October to April", {10, 11, 12, 1, 2, 3, 4}),
    ("Nov - Mar", {11, 12, 1, 2, 3}),
    ("Nov–Feb and Jul–Aug", {11, 12, 1, 2, 7, 8}),
    ("March, April and May", {3, 4, 5}),
    ("All year round", set(range(1, 13))),
    ("year-round", set(range(1, 13))),
    ("Best in the dry season", None),
    (None, None),
    ("", None),
    # the verb "may" is not May; negated clauses remove their months
    ("Rain may fall, best October to April", {10, 11, 12, 1, 2, 3, 4}),
    ("Mid-May to September", {5, 6, 7, 8, 9}),
    ("October to April, avoid June to August", {10, 11, 12, 1, 2, 3, 4}),
    ("All year except July", set(range(1, 13)) - {7}),
    ("Avoid June to August", set(range(1, 13)) - {6, 7, 8}),
    ("December to March. Not recommended in July", {12, 1, 2, 3}),
    ("Any time, but May is busiest", set(range(1, 13))),
])
def test_months_from_text(text, months):
    assert cat.months_from_text(text) == months


def test_photo_url_uses_cis_base(monkeypatch):
    monkeypatch.setattr(config, "CIS_PUBLIC_API_BASE", "https://cis.example/")
    assert cat.photo_url("/content/photos/x", "small") == "https://cis.example/content/photos/x?size=small"
    assert cat.photo_url(None) is None


def test_str_list_accepts_the_shapes_cis_stores():
    assert cat._str_list('["a", " b ", ""]') == ["a", "b"]
    assert cat._str_list([{"text": "x"}, {"title": "y"}, 3]) == ["x", "y"]
    assert cat._str_list("one\n- two\n\nthree") == ["one", "two", "three"]
    assert cat._str_list(None) == []


def test_new_reads_never_touch_cis_internals():
    # ADR 0001: new code reads only the catalog views.
    sqls = [v for k, v in vars(cat).items() if k.endswith("_SQL")] + [routes_mod.TOUR_TITLE_SQL,
                                                                       routes_mod.TOUR_ID_BY_SOURCE_SQL]
    assert len(sqls) >= 9
    src = "\n".join(sqls)
    assert "catalog.v_" in src
    for internal in ("gold_aa_internal", "silver_aa_internal", "acp_contract", "acp_shared"):
        assert internal not in src


# --- list --------------------------------------------------------------------------------------

async def test_list_default_featured_hides_retired_and_caches():
    status, body, headers = await _get("/browse/catalog/tours")
    assert status == 200
    assert "max-age" in headers["cache-control"]
    titles = [t["title"] for t in body["tours"]]
    assert "Old Saigon Food Walk" not in titles  # retired
    assert body["total"] == 3
    # featured = tours with photos first, newest first among them
    assert titles == ["Hanoi and Ha Long Bay", "Sri Lanka Hill Country Trek", "Mekong Delta by Boat"]
    card = body["tours"][0]
    assert card["country_slug"] == "vietnam"
    assert card["cover_url"].endswith("?size=large")
    assert card["highlights"] == ["Private guide", "Hand-picked stays", "Local food"]


@pytest.mark.parametrize("country", ["Sri Lanka", "sri-lanka", "SRI LANKA"])
async def test_list_country_by_name_or_slug(country):
    _, body, _ = await _get("/browse/catalog/tours", {"country": country})
    assert [t["country"] for t in body["tours"]] == ["Sri Lanka"]
    assert body["filters"]["country"] == "sri-lanka"


async def test_list_duration_range_and_sort():
    _, body, _ = await _get("/browse/catalog/tours", {"min_days": "4", "max_days": "9", "sort": "duration_desc"})
    assert [t["duration_days"] for t in body["tours"]] == [9, 7, 4]
    _, body, _ = await _get("/browse/catalog/tours", {"sort": "duration_asc"})
    assert [t["duration_days"] for t in body["tours"]] == [4, 7, 9]


async def test_list_month_filter_keeps_unknown_and_matching():
    _, body, _ = await _get("/browse/catalog/tours", {"month": "6"})
    # June: not Oct–Apr, not Nov–Mar; "All year" matches.
    assert [t["title"] for t in body["tours"]] == ["Sri Lanka Hill Country Trek"]
    _, body, _ = await _get("/browse/catalog/tours", {"month": "1"})
    assert body["total"] == 3


async def test_list_paging():
    _, body, _ = await _get("/browse/catalog/tours", {"limit": "1", "offset": "1", "sort": "duration_asc"})
    assert body["total"] == 3 and len(body["tours"]) == 1
    assert body["tours"][0]["duration_days"] == 7


@pytest.mark.parametrize("query", [
    {"sort": "price"}, {"min_days": "x"}, {"month": "13"}, {"min_days": "9", "max_days": "3"},
    {"limit": "500"},
])
async def test_list_bad_query_is_400_no_store(query):
    status, body, headers = await _get("/browse/catalog/tours", query)
    assert status == 400 and "error" in body
    assert headers["cache-control"] == "no-store"


async def test_list_empty_catalog():
    status, body, _ = await _get("/browse/catalog/tours", pool=fx.FakeCatalogPool(tours=[]))
    assert status == 200 and body["total"] == 0 and body["tours"] == []


# --- tour detail ------------------------------------------------------------------------------

def _contract_view(tour: dict) -> dict:
    """The catalog.tour v1 part of the answer (the API adds display helpers next to it; AA-1040: and `ai`, the AI mark
    it derives from updated_at / published_at, tests/test_browse_ai_mark.py; AA-1029: and `from_price`, read from the
    Booking contract price.from.v1, tests/test_aa1029_from_price.py)."""
    extras = {"country_slug", "cover_url", "cover_source", "cover_place", "cover_country", "ai", "from_price"}
    out = {k: v for k, v in tour.items() if k not in extras}
    out["photos"] = [{k: v for k, v in p.items() if k not in ("url", "url_small")} for p in tour["photos"]]
    return out


async def test_tour_detail_matches_contract():
    slug = fx.TOURS[0]["slug"]
    status, tour, headers = await _get(f"/browse/catalog/tours/{slug}")
    assert status == 200 and "max-age" in headers["cache-control"]
    jsonschema.validate(_contract_view(tour), SCHEMA)
    assert tour["slug"] == slug
    assert [d["day_number"] for d in tour["days"]] == [1, 2, 3, 4]
    assert tour["days"][1]["places"] == ["Ha Long Bay"]
    assert tour["places"][0]["lat"] == pytest.approx(21.0285)
    assert [p["position"] for p in tour["photos"]] == [1, 2, 3]
    assert tour["photos"][0]["url"].endswith("?size=large")
    assert tour["activities"] == ["walking", "boat trip"]


async def test_tour_detail_old_slug_resolves_by_source_id_suffix():
    sid8 = fx.TOURS[0]["source_id"].replace("-", "")[:8]
    status, tour, _ = await _get(f"/browse/catalog/tours/an-old-title-{sid8}")
    assert status == 200
    assert tour["slug"] == fx.TOURS[0]["slug"]  # the page redirects to this


async def test_tour_detail_retired_still_reachable():
    status, tour, _ = await _get(f"/browse/catalog/tours/{fx.TOURS[3]['slug']}")
    assert status == 200 and tour["lifecycle_stage"] == "retired"


async def test_tour_detail_legacy_itinerary_has_text_but_no_days():
    status, tour, _ = await _get(f"/browse/catalog/tours/{fx.TOURS[3]['slug']}")
    assert status == 200 and tour["days"] == []
    assert tour["itinerary_text"].startswith("Morning:")  # the page's fallback
    jsonschema.validate(_contract_view(tour), SCHEMA)


async def test_tour_detail_unknown_is_404_no_store():
    status, _, headers = await _get("/browse/catalog/tours/no-such-tour")
    assert status == 404 and headers["cache-control"] == "no-store"


async def test_tour_detail_rejects_bad_slug_chars():
    status, _, _ = await _get("/browse/catalog/tours/Bad_Slug!")
    assert status == 404  # not matched by the route


# --- destinations -----------------------------------------------------------------------------

async def test_country_list():
    _, body, _ = await _get("/browse/catalog/destinations")
    vn = body["countries"][0]
    assert vn["country"] == "Vietnam" and vn["slug"] == "vietnam"
    assert vn["tour_count"] == 2  # the retired tour is not counted
    assert (vn["min_days"], vn["max_days"]) == (4, 9)
    assert vn["cover_url"]


async def test_destination_page():
    status, page, _ = await _get("/browse/catalog/destinations/vietnam")
    assert status == 200
    assert page["country"] == "Vietnam" and page["tour_count"] == 2
    assert (page["min_days"], page["max_days"]) == (4, 9)
    names = [p["name"] for p in page["places"]]
    assert set(names) == {"Hanoi", "Ha Long Bay", "Can Tho"}
    hanoi = next(p for p in page["places"] if p["name"] == "Hanoi")
    assert hanoi["tour_count"] == 1 and hanoi["lat"] == pytest.approx(21.0285)
    assert hanoi["cover_url"] and hanoi["activity_types"][:2] == ["food", "walking"]
    assert "boat trip" in page["top_activities"]
    assert {p["place_label"] for p in page["photos"]} == {"Old Quarter", "Karsts"}
    assert [t["title"] for t in page["tours"]][0] == "Hanoi and Ha Long Bay"


async def test_destination_page_lists_every_tour_with_its_filter_facts():
    # AA-1342 (S300 UI audit T4): the page lists the whole country, not the featured first page only.
    _, page, _ = await _get("/browse/catalog/destinations/vietnam")
    assert len(page["tour_list"]) == page["tour_count"] == 2
    assert [t["title"] for t in page["tour_list"]][: len(page["tours"])] == [t["title"] for t in page["tours"]]
    by_title = {t["title"]: t for t in page["tour_list"]}
    hanoi = by_title["Hanoi and Ha Long Bay"]
    # place activity types of its days, most frequent first then by name
    assert hanoi["activity_types"] == ["boat trip", "food", "kayaking", "walking"]
    assert hanoi["months"] == [1, 2, 3, 4, 10, 11, 12]  # "October to April"
    mekong = by_title["Mekong Delta by Boat"]
    assert mekong["activity_types"] == ["boat trip", "food"] and mekong["months"] == [1, 2, 3, 11, 12]
    assert mekong["cover_source"] == "country"  # the cover fallback covers the whole list


async def test_destination_page_full_list_adds_no_read():
    pool = fx.FakeCatalogPool(tours=_without_photos(0))
    await _get("/browse/catalog/destinations/vietnam", pool=pool)
    assert sum(1 for q, _ in pool.calls if q == cat.COUNTRY_PLACES_SQL) == 1
    assert sum(1 for q, _ in pool.calls if q == cat.TOUR_CARDS_SQL) == 1
    assert not any(q == cat.TOUR_DESTINATIONS_SQL for q, _ in pool.calls)


def test_tour_facets_without_months_or_places():
    card = {"tour_id": "t1", "best_time_to_go": "Best in the dry season"}
    rows = [{"tour_id": "t2", "activity_types": ["trekking"]}, {"tour_id": "t1", "activity_types": None}]
    assert cat.tour_facets(card, rows) == {"activity_types": [], "months": None}
    assert cat.tour_facets({"tour_id": "t1", "best_time_to_go": None}, []) == {"activity_types": [], "months": None}


async def test_destination_place_without_geocode_is_left_out():
    _, page, _ = await _get("/browse/catalog/destinations/sri-lanka")
    assert [p["name"] for p in page["places"]] == ["Ella", "Kandy"]  # not Nuwara Eliya (no lat/lng)
    assert page["photos"] == []


async def test_destination_unknown_is_404():
    status, _, _ = await _get("/browse/catalog/destinations/atlantis")
    assert status == 404


# --- cover fallback (D4/D5) -------------------------------------------------------------------

def _without_photos(i: int) -> list[dict]:
    """The fixture tours with tour i stripped of its own photos (cover NULL, photo_count 0)."""
    tours = [dict(t) for t in fx.TOURS]
    tours[i].update(cover_photo_path=None, photo_count=0)
    return tours


def test_main_destination_is_most_days_then_earliest():
    rows = [
        {"tour_id": "t", "destination_id": "a", "destination_name": "A", "day_number": 3},
        {"tour_id": "t", "destination_id": "b", "destination_name": "B", "day_number": 1},
        {"tour_id": "t", "destination_id": "b", "destination_name": "B", "day_number": 2},
        {"tour_id": "t", "destination_id": "c", "destination_name": "C", "day_number": None},
        {"tour_id": "t", "destination_id": "a", "destination_name": "A", "day_number": 4},
        {"tour_id": "t", "destination_id": "d", "destination_name": "D", "day_number": 5},
    ]
    assert [d for d, _ in cat.main_destinations(rows)["t"]] == ["b", "a", "d", "c"]


async def test_list_card_without_photo_gets_country_destination_photo():
    _, body, _ = await _get("/browse/catalog/tours", {"country": "vietnam"})
    mekong = next(t for t in body["tours"] if t["title"] == "Mekong Delta by Boat")
    # Can Tho (its only place) has no photo -> a covered Vietnam destination, the tour's own pick (AA-1345).
    assert mekong["cover_source"] == "country" and mekong["cover_place"] in ("Hanoi", "Ha Long Bay")
    pool_rows = [{"destination_id": fx.HANOI, "name": "Hanoi"}, {"destination_id": fx.HALONG, "name": "Ha Long Bay"}]
    assert mekong["cover_place"] == cat.country_pick(mekong["tour_id"], pool_rows)["name"]
    assert mekong["cover_country"] == "Vietnam"
    assert mekong["cover_url"].endswith("?size=large") and mekong["cover_url_small"].endswith("?size=small")
    assert mekong["photo_count"] == 0  # the featured sort still ranks on real photos
    hanoi = next(t for t in body["tours"] if t["title"] == "Hanoi and Ha Long Bay")
    assert hanoi["cover_source"] == "tour" and hanoi["cover_place"] is None


async def test_list_card_prefers_the_tours_main_destination():
    pool = fx.FakeCatalogPool(tours=_without_photos(0))
    _, body, _ = await _get("/browse/catalog/tours", {"country": "vietnam"}, pool=pool)
    t0 = next(t for t in body["tours"] if t["title"] == "Hanoi and Ha Long Bay")
    # Hanoi (days 1, 4) and Ha Long Bay (days 2, 3) tie on days; Hanoi comes first in the trip.
    assert t0["cover_source"] == "destination" and t0["cover_place"] == "Hanoi"
    assert "a0000000-0000-4000-8000-000000000001" in t0["cover_url"]


async def test_fallback_queries_only_for_the_page_without_covers():
    pool = fx.FakeCatalogPool()
    await _get("/browse/catalog/tours", {"country": "sri-lanka"}, pool=pool)
    assert not any(q in (cat.TOUR_DESTINATIONS_SQL, cat.COUNTRY_COVERS_SQL) for q, _ in pool.calls)
    pool = fx.FakeCatalogPool()
    await _get("/browse/catalog/tours", {"limit": "1", "offset": "2"}, pool=pool)  # Mekong only
    args = [a for q, a in pool.calls if q == cat.TOUR_DESTINATIONS_SQL]
    assert args == [([fx.TOURS[1]["tour_id"]],)]


async def test_country_fallback_ignores_case():
    # CIS joins shared.destinations to a tour's country with lower() (mig 225); so does the fallback.
    item = {"tour_id": "00000000-0000-4000-8000-0000000000ff", "country": "VIETNAM",
            "cover_url": None, "cover_url_small": None, "cover_source": None, "cover_place": None}
    pool = fx.FakeCatalogPool()
    await cat.fill_fallback_covers([item], pool=pool)
    assert item["cover_source"] == "country" and item["cover_place"] in ("Hanoi", "Ha Long Bay")
    assert item["cover_country"] == "Vietnam"
    assert [a for q, a in pool.calls if q == cat.COUNTRY_COVERS_SQL] == [(["vietnam"],)]


# --- AA-1345: curated, deterministic country covers; the place's own country on the caption ---------------------

_INVENTED_POOL = [{"destination_id": f"00000000-0000-4000-8000-{i:012d}", "name": f"Lumen Valley {i}",
                   "country": "Arcadia", "cover_photo_path": f"/content/photos/00000000-0000-4000-8000-{i:012d}"}
                  for i in range(1, 7)]
_INVENTED_TOURS = [f"11111111-0000-4000-8000-{i:012d}" for i in range(1, 41)]


def test_country_pick_is_stable_for_a_tour():
    first = cat.country_pick(_INVENTED_TOURS[0], _INVENTED_POOL)
    assert cat.country_pick(_INVENTED_TOURS[0], _INVENTED_POOL)["name"] == first["name"]
    # the same tour gets the same place whatever the pool's order
    assert cat.country_pick(_INVENTED_TOURS[0], list(reversed(_INVENTED_POOL)))["name"] == first["name"]
    assert cat.country_pick(_INVENTED_TOURS[0], []) is None


def test_country_pick_spreads_tours_over_the_pool():
    picks = {cat.country_pick(t, _INVENTED_POOL)["name"] for t in _INVENTED_TOURS}
    # 40 tours over 6 covered places: not one photo for every card (the old best-covered rule)
    assert len(picks) >= 4


def test_country_pick_moves_only_the_tours_of_a_removed_place():
    before = {t: cat.country_pick(t, _INVENTED_POOL)["name"] for t in _INVENTED_TOURS}
    gone = _INVENTED_POOL[0]["name"]
    after = {t: cat.country_pick(t, _INVENTED_POOL[1:])["name"] for t in _INVENTED_TOURS}
    moved = {t for t in _INVENTED_TOURS if before[t] != after[t]}
    assert moved == {t for t in _INVENTED_TOURS if before[t] == gone}


async def test_card_and_page_of_one_tour_get_the_same_country_cover():
    tid = "22222222-0000-4000-8000-000000000001"
    card = {"tour_id": tid, "country": "Vietnam", "cover_url": None, "cover_url_small": None,
            "cover_source": None, "cover_place": None, "cover_country": None}
    page = {"tour_id": tid, "country": "Vietnam", "cover_url": None, "cover_source": None, "cover_place": None,
            "cover_country": None}
    await cat.fill_fallback_covers([card], pool=fx.FakeCatalogPool())
    await cat.fill_fallback_covers([page], pool=fx.FakeCatalogPool())
    assert card["cover_place"] == page["cover_place"] and card["cover_url"] == page["cover_url"]


async def test_destination_fallback_carries_the_places_own_country():
    # A tour of one country whose main place lies across the border: the place keeps its own country (never the
    # tour's), so the caption can say where the photo was taken.
    tid = "33333333-0000-4000-8000-000000000001"
    item = {"tour_id": tid, "country": "Sri Lanka", "cover_url": None, "cover_url_small": None,
            "cover_source": None, "cover_place": None, "cover_country": None}
    rows = [{"tour_id": tid, "destination_id": fx.HANOI, "destination_name": "Hanoi", "day_number": 1}]
    await cat.fill_fallback_covers([item], pool=fx.FakeCatalogPool(), place_rows=rows)
    assert item["cover_source"] == "destination" and item["cover_place"] == "Hanoi"
    assert item["cover_country"] == "Vietnam" and item["country"] == "Sri Lanka"


async def test_no_place_photo_keeps_the_placeholder():
    pool = fx.FakeCatalogPool(tours=_without_photos(2), dest_photos=[])
    _, body, _ = await _get("/browse/catalog/tours", {"country": "sri-lanka"}, pool=pool)
    card = body["tours"][0]
    assert card["cover_url"] is None and card["cover_url_small"] is None
    assert card["cover_source"] is None and card["cover_place"] is None


async def test_tour_detail_without_photos_gets_a_labelled_destination_hero(monkeypatch):
    monkeypatch.setattr(fx, "PHOTOS", [p for p in fx.PHOTOS if p["tour_id"] != fx.TOURS[0]["tour_id"]])
    pool = fx.FakeCatalogPool(tours=_without_photos(0))
    status, tour, _ = await _get(f"/browse/catalog/tours/{fx.TOURS[0]['slug']}", pool=pool)
    assert status == 200 and tour["photos"] == []
    assert tour["cover_source"] == "destination" and tour["cover_place"] == "Hanoi"
    assert tour["cover_url"].endswith("?size=large") and "cover_url_small" not in tour
    jsonschema.validate(_contract_view(tour), SCHEMA)
    # a tour with its own photos never reads the fallback
    monkeypatch.undo()
    pool = fx.FakeCatalogPool()
    _, tour, _ = await _get(f"/browse/catalog/tours/{fx.TOURS[0]['slug']}", pool=pool)
    assert tour["cover_source"] == "tour"
    assert not any(q == cat.TOUR_DESTINATIONS_SQL for q, _ in pool.calls)


async def test_destination_page_tours_and_hero_fallback():
    _, page, _ = await _get("/browse/catalog/destinations/vietnam")
    assert page["cover_url"] and "8d2e4f60" in page["cover_url"]  # the Hanoi tour's own cover
    mekong = next(t for t in page["tours"] if t["title"] == "Mekong Delta by Boat")
    assert mekong["cover_source"] == "country"
    # no tour photo in the country -> hero = the first gallery photo
    tours = [dict(t, cover_photo_path=None, photo_count=0) for t in fx.TOURS]
    _, page, _ = await _get("/browse/catalog/destinations/vietnam", pool=fx.FakeCatalogPool(tours=tours))
    assert page["cover_url"] == page["photos"][0]["url"]


async def test_country_without_tour_photos_uses_a_destination_photo():
    tours = [dict(t, cover_photo_path=None, photo_count=0) if t["country"] == "Vietnam" else t
             for t in fx.TOURS]
    _, body, _ = await _get("/browse/catalog/destinations", pool=fx.FakeCatalogPool(tours=tours))
    vn = next(c for c in body["countries"] if c["country"] == "Vietnam")
    assert "a0000000-0000-4000-8000-000000000002" in vn["cover_url"]  # Ha Long Bay (name order on a tie)
    sl = next(c for c in body["countries"] if c["country"] == "Sri Lanka")
    assert "2b3c4d5e" in sl["cover_url"]  # its own tour cover, untouched


# --- sitemap ----------------------------------------------------------------------------------

async def test_sitemap():
    _, body, _ = await _get("/browse/catalog/sitemap")
    assert len(body["tours"]) == 3
    assert {c["slug"] for c in body["countries"]} == {"vietnam", "sri-lanka"}
    assert all(t["updated_at"] for t in body["tours"])


# --- tour route (Customise this trip) ---------------------------------------------------------

async def test_tour_route_whole_tour_in_day_order():
    tid = fx.TOURS[0]["tour_id"]
    status, body, _ = await _get("/browse/tour-route", {"tour_id": tid})
    assert status == 200
    p = body["proposal"]
    assert p["whole_tour"] and p["total_days"] == 4
    assert p["segments"][0]["tour_name"] == "Hanoi and Ha Long Bay"
    assert [d["component_id"][-1] for d in p["days"]] == ["1", "2", "3", "4"]
    assert [d["name"] for d in p["days"]] == ["Hanoi", "Ha Long Bay", "Ha Long Bay", "Hanoi"]


async def test_tour_route_graph_match_is_labelled():
    status, body, _ = await _get("/browse/tour-route", {"tour_id": fx.TOURS[0]["tour_id"]})
    assert status == 200 and body["proposal"]["match"] == "tour_graph"


async def test_tour_route_graph_under_older_tour_id(monkeypatch):
    # AA-812 D2: the link carries the tour's previous tour_id; the source_id resolves the re-uploaded one, and the
    # graph (keyed by source_id) answers under the current id.
    t = fx.TOURS[1]
    monkeypatch.setitem(t, "duration_days", 1)  # its graph has one day; 1 pinned of 9 is under the half (AA-990 F2)
    status, body, _ = await _get("/browse/tour-route", {"tour_id": fx.MEKONG_OLD_ID, "source_id": t["source_id"]})
    assert status == 200
    p = body["proposal"]
    assert body["tour_id"] == t["tour_id"] and p["match"] == "tour_graph"
    assert p["segments"][0]["tour_id"] == t["tour_id"] and p["segments"][0]["tour_name"] == t["title"]
    assert [d["component_id"] for d in p["days"]] == ["c1000000-0000-4000-8000-000000000001"]
    assert all(d["tour_id"] == t["tour_id"] for d in p["days"])


# AA-990 F2: a Tour Graph route covers every tour day (1..N), and follows the S236 half-pinned rule.

T0 = fx.TOURS[0]
T0_STOPS = [s for s in fx.STOPS if s["tour_id"] == T0["source_id"]]
T0_COMPS = [c for c in fx.PLANNER_COMPONENTS if c["source_tour_id"] == T0["source_id"]]


def _shifted(rows: list[dict], key: str, by: int) -> list[dict]:
    return [dict(r, **{key: r[key] + by}) for r in rows]


async def test_tour_route_full_graph_route_is_unchanged():
    # Every day has a stop and a component: same days as before, plus the two additive keys.
    status, body, _ = await _get("/browse/tour-route", {"tour_id": T0["tour_id"]})
    p = body["proposal"]
    assert status == 200 and p["match"] == "tour_graph" and p["whole_tour"]
    assert p["total_days"] == 4 and p["tour_days"] == 4 and p["pinned_days"] == 4
    assert [(s["day_from"], s["day_to"], s["days"]) for s in p["segments"]] == [(1, 4, 4)]
    assert [(d["day"], d["tour_day"], d["name"], d["component_id"][-1]) for d in p["days"]] == [
        (1, 1, "Hanoi", "1"), (2, 2, "Ha Long Bay", "2"), (3, 3, "Ha Long Bay", "3"), (4, 4, "Hanoi", "4")]


async def test_tour_route_graph_keeps_a_departure_day_without_a_stop():
    # Day 4 (departure) has no stop in the graph: it used to be cut off (route 3 of 4 days). It now carries the
    # last stop, unpinned, as any stop-less day inside a tour does.
    pool = fx.FakeCatalogPool(stops=T0_STOPS[:3], components=T0_COMPS[:3])
    status, body, _ = await _get("/browse/tour-route", {"tour_id": T0["tour_id"]}, pool=pool)
    p = body["proposal"]
    assert status == 200 and p["match"] == "tour_graph"
    assert p["total_days"] == 4 and p["segments"][0]["day_to"] == 4 and p["segments"][0]["days"] == 4
    assert p["tour_days"] == 4 and p["pinned_days"] == 3
    last = p["days"][-1]
    assert (last["day"], last["tour_day"], last["component_id"]) == (4, 4, None)
    assert (last["name"], last["lat"]) == ("Ha Long Bay", fx.DESTS[fx.HALONG][2])


async def test_tour_route_graph_keeps_arrival_and_departure_days(monkeypatch):
    # A 6-day tour whose graph has stops on days 2-5 only: days 1 and 6 are in the route, unpinned. The arrival
    # day has no place yet (no coordinates are made up); the departure day carries the last stop.
    monkeypatch.setitem(T0, "duration_days", 6)
    pool = fx.FakeCatalogPool(stops=_shifted(T0_STOPS, "day_index", 1),
                              components=_shifted(T0_COMPS, "source_day_index", 1))
    status, body, _ = await _get("/browse/tour-route", {"tour_id": T0["tour_id"]}, pool=pool)
    p = body["proposal"]
    assert status == 200 and p["match"] == "tour_graph"
    assert p["total_days"] == 6 and (p["segments"][0]["day_from"], p["segments"][0]["day_to"]) == (1, 6)
    assert p["tour_days"] == 6 and p["pinned_days"] == 4
    assert [d["tour_day"] for d in p["days"]] == [1, 2, 3, 4, 5, 6]
    first, last = p["days"][0], p["days"][-1]
    assert first["component_id"] is None and not {"name", "lat", "lng", "destination_id"} & first.keys()
    assert first["source_id"] == T0["source_id"]
    assert last["component_id"] is None and last["name"] == "Hanoi"
    assert [d["component_id"] is not None for d in p["days"]] == [False, True, True, True, True, False]


async def test_tour_route_graph_under_half_pinned_falls_back_to_the_day_list():
    # A graph that pins 1 of 4 days (its only component is at a place the tour does not visit, so the places
    # route has nothing either) is not offered: 404 with the day list. It used to be accepted on any one pin.
    stray = {"id": "c9000000-0000-4000-8000-000000000001", "source_tour_id": T0["source_id"],
             "source_day_index": 4, "destination_id": fx.CANTHO, "embedding": True}
    pool = fx.FakeCatalogPool(stops=T0_STOPS, components=[stray])
    status, body, _ = await _get("/browse/tour-route", {"tour_id": T0["tour_id"]}, pool=pool)
    assert status == 404 and body["tour"]["title"] == T0["title"]


async def test_tour_route_graph_at_exactly_half_is_offered():
    pool = fx.FakeCatalogPool(stops=T0_STOPS, components=T0_COMPS[:2])
    status, body, _ = await _get("/browse/tour-route", {"tour_id": T0["tour_id"]}, pool=pool)
    p = body["proposal"]
    assert status == 200 and p["match"] == "tour_graph" and p["pinned_days"] == 2 and p["total_days"] == 4


async def test_tour_route_graph_under_half_gives_way_to_a_places_route_that_pins_more():
    # Graph: one pin (day 4, Hanoi) of 4 days. Places: Hanoi on days 1 and 4 -> 2 of 4 pinned, the share is met
    # and it pins more, so the places route is offered.
    pool = fx.FakeCatalogPool(stops=T0_STOPS, components=[T0_COMPS[3]])
    status, body, _ = await _get("/browse/tour-route", {"tour_id": T0["tour_id"]}, pool=pool)
    p = body["proposal"]
    assert status == 200 and p["match"] == "places"
    assert p["pinned_days"] == 2 and p["tour_days"] == 4
    assert p["segments"][0]["tour_name"] == T0["title"]
    assert [d["component_id"] is not None for d in p["days"]] == [True, False, False, True]


def test_graph_span_covers_one_to_n():
    stops = [{"day_index": d} for d in (2, 3)]
    assert routes_mod._graph_span(stops, 5) == (1, 5)  # noqa: SLF001
    assert routes_mod._graph_span(stops, 0) == (1, 3)  # unknown length: up to the last stop  # noqa: SLF001
    assert routes_mod._graph_span([{"day_index": d} for d in (1, 2, 3, 4)], 4) == (1, 4)  # noqa: SLF001


async def test_tour_route_from_catalog_places_when_not_in_graph(monkeypatch):
    # AA-812 D2: Sri Lanka is not in the Tour Graph at all, but its places (catalog.v_tour_place) have planner
    # experiences from another tour: the route is built from them.
    t = fx.TOURS[2]
    monkeypatch.setitem(t, "duration_days", 3)  # 2 pinned days of 3 clears the half-of-days bar
    status, body, _ = await _get("/browse/tour-route", {"tour_id": t["tour_id"], "source_id": t["source_id"]})
    assert status == 200
    p = body["proposal"]
    assert p["match"] == "places" and p["total_days"] == 2 and p["whole_tour"]
    assert p["segments"][0]["tour_name"] == "Sri Lanka Hill Country Trek"
    assert [d["name"] for d in p["days"]] == ["Kandy", "Ella"]
    # day 1 Kandy -> first Kandy experience; day 2 Ella (Nuwara Eliya has no destination row)
    assert [d["component_id"] for d in p["days"]] == ["c2000000-0000-4000-8000-000000000001",
                                                      "c2000000-0000-4000-8000-000000000003"]
    assert [d["lat"] for d in p["days"]] == [fx.DESTS[fx.KANDY][2], fx.DESTS[fx.ELLA][2]]


async def test_tour_route_places_needs_half_of_the_days(monkeypatch):
    # S236: a places-built route that pins under half of the tour's days is not offered; the
    # planner gets the 404 with the day list instead (AA-712 fills the Tour Graph later).
    t = fx.TOURS[2]
    monkeypatch.setitem(t, "duration_days", 10)  # 2 pinned days of 10
    status, body, _ = await _get("/browse/tour-route", {"tour_id": t["tour_id"]})
    assert status == 404 and body["tour"]["title"] == "Sri Lanka Hill Country Trek"
    monkeypatch.setitem(t, "duration_days", 4)  # 2 of 4 = half: offered
    status, body, _ = await _get("/browse/tour-route", {"tour_id": t["tour_id"]})
    assert status == 200 and body["proposal"]["match"] == "places"


async def test_tour_route_places_prefers_the_tours_own_components(monkeypatch):
    t = fx.TOURS[2]
    monkeypatch.setitem(t, "duration_days", 3)  # 2 pinned days of 3 clears the half-of-days bar
    own = {"id": "c3000000-0000-4000-8000-000000000001", "source_tour_id": t["source_id"],
           "source_day_index": 1, "destination_id": fx.KANDY, "embedding": True}
    pool = fx.FakeCatalogPool(stops=[], components=fx.PLANNER_COMPONENTS + [own])
    status, body, _ = await _get("/browse/tour-route", {"tour_id": t["tour_id"]}, pool=pool)
    assert status == 200 and body["proposal"]["days"][0]["component_id"] == own["id"]


async def test_tour_route_places_spread_a_stay_over_several_experiences(monkeypatch):
    # Two days at Kandy pin two different experiences, not the same one twice.
    t = fx.TOURS[2]
    monkeypatch.setitem(t, "duration_days", 3)  # 2 pinned days of 3 clears the half-of-days bar
    extra = [{"tour_id": t["tour_id"], "day_number": 2, "position": 0, "place_name": "Kandy",
              "destination_id": fx.KANDY, "destination_name": "Kandy", "lat": fx.DESTS[fx.KANDY][2],
              "lng": fx.DESTS[fx.KANDY][3], "country": "Sri Lanka"}]
    fx.PLACES.extend(extra)
    try:
        status, body, _ = await _get("/browse/tour-route", {"tour_id": t["tour_id"]})
    finally:
        del fx.PLACES[-1]
    ids = [d["component_id"] for d in body["proposal"]["days"]]
    assert status == 200 and ids[0] != ids[1] and len(ids) == 2


async def test_tour_route_none_at_all_is_404_with_tour_days():
    # Truly nothing in the planner for this tour: 404, but with what the planner needs to help
    # (title, country, length, day titles), never a bare error.
    t = fx.TOURS[2]
    pool = fx.FakeCatalogPool(stops=[], components=[])
    status, body, headers = await _get("/browse/tour-route", {"tour_id": t["tour_id"]}, pool=pool)
    assert status == 404 and headers["cache-control"] == "no-store"
    assert body["tour"]["title"] == "Sri Lanka Hill Country Trek"
    assert body["tour"]["country"] == "Sri Lanka" and body["tour"]["duration_days"] == 7
    assert body["tour"]["days"] == [{"day": 1, "title": "Kandy"}, {"day": 2, "title": "Kandy to Ella"}]


async def test_tour_route_unknown_tour_is_404_without_tour():
    status, body, _ = await _get("/browse/tour-route", {"tour_id": "00000000-0000-4000-8000-00000000abcd"})
    assert status == 404 and body["tour"] is None


async def test_tour_route_ignores_components_without_embedding():
    t = fx.TOURS[2]
    only_unembedded = [c for c in fx.PLANNER_COMPONENTS if c["embedding"] is None]
    pool = fx.FakeCatalogPool(stops=[], components=only_unembedded)
    status, _, _ = await _get("/browse/tour-route", {"tour_id": t["tour_id"]}, pool=pool)
    assert status == 404


async def test_tour_route_resolves_current_tour_id_from_source_id():
    # A stale tour_id (the tour was re-uploaded) plus its stable source_id still finds the route.
    t = fx.TOURS[0]
    stale = "00000000-0000-4000-8000-000000000000"
    status, body, _ = await _get("/browse/tour-route", {"tour_id": stale, "source_id": t["source_id"]})
    assert status == 200 and body["tour_id"] == t["tour_id"]
    status, body, _ = await _get("/browse/tour-route", {"source_id": t["source_id"]})
    assert status == 200 and body["proposal"]["total_days"] == 4


async def test_tour_route_unknown_source_falls_back_to_tour_id():
    t = fx.TOURS[0]
    status, body, _ = await _get("/browse/tour-route", {"tour_id": t["tour_id"], "source_id": "gone"})
    assert status == 200 and body["tour_id"] == t["tour_id"]


async def test_tour_route_rejects_bad_source_id():
    status, _, _ = await _get("/browse/tour-route", {"source_id": "x'; drop"})
    assert status == 400
    status, _, _ = await _get("/browse/tour-route", {})
    assert status == 400


async def test_destination_places_query_takes_tour_ids():
    pool = fx.FakeCatalogPool()
    await h.route("GET", "/browse/catalog/destinations/vietnam", {}, pool=pool)
    args = next(a for q, a in pool.calls if q == cat.COUNTRY_PLACES_SQL)
    assert set(args[0]) == {fx.TOURS[0]["tour_id"], fx.TOURS[1]["tour_id"]}  # retired one excluded


async def test_destination_page_reads_the_places_once():
    # S257 (C4.3 W44): the page's one v_tour_place read also ranks the top tours' fallback covers.
    pool = fx.FakeCatalogPool(tours=_without_photos(0))
    _, page, _ = await _get("/browse/catalog/destinations/vietnam", pool=pool)
    assert sum(1 for q, _ in pool.calls if q == cat.COUNTRY_PLACES_SQL) == 1
    assert not any(q == cat.TOUR_DESTINATIONS_SQL for q, _ in pool.calls)
    t0 = next(t for t in page["tours"] if t["title"] == "Hanoi and Ha Long Bay")
    assert t0["cover_source"] == "destination" and t0["cover_place"] == "Hanoi"
    mekong = next(t for t in page["tours"] if t["title"] == "Mekong Delta by Boat")
    assert mekong["cover_source"] == "country"


async def test_destination_page_fallback_from_shared_rows_matches_the_separate_read():
    # Same covers as the list endpoint's own read (TOUR_DESTINATIONS_SQL) for the same tours.
    tours = [dict(t, cover_photo_path=None, photo_count=0) for t in fx.TOURS]
    _, page, _ = await _get("/browse/catalog/destinations/vietnam", pool=fx.FakeCatalogPool(tours=tours))
    _, listed, _ = await _get("/browse/catalog/tours", {"country": "vietnam"}, pool=fx.FakeCatalogPool(tours=tours))
    key = lambda t: (t["title"], t["cover_source"], t["cover_place"], t["cover_url"])  # noqa: E731
    assert sorted(map(key, page["tours"])) == sorted(map(key, listed["tours"]))


async def test_destination_place_with_a_destination_but_no_coordinates(monkeypatch):
    # The shared read now returns places without lat/lng too: off the map and the counts, still a fallback
    # candidate (ranking by days, as before).
    halong_no_geo = [dict(p, lat=None, lng=None) if p["destination_id"] == fx.HALONG else p for p in fx.PLACES]
    monkeypatch.setattr(fx, "PLACES", halong_no_geo)
    _, page, _ = await _get("/browse/catalog/destinations/vietnam", pool=fx.FakeCatalogPool(tours=_without_photos(0)))
    assert {p["name"] for p in page["places"]} == {"Hanoi", "Can Tho"}
    assert "kayaking" not in page["top_activities"]  # Ha Long Bay's activity, as when the SQL dropped the row
    t0 = next(t for t in page["tours"] if t["title"] == "Hanoi and Ha Long Bay")
    assert t0["cover_place"] == "Hanoi"


def _tuned_read(calls: list, sql: str) -> bool:
    """Every `sql` call sits in its own BEGIN, SET LOCAL plan_cache_mode, SET LOCAL jit, sql, END window."""
    qs = [q for q, _ in calls]
    hits = [i for i, q in enumerate(qs) if q == sql]
    return bool(hits) and all(
        qs[i - 3:i + 2] == ["BEGIN", cat.FORCE_CUSTOM_PLAN_SQL, cat.NO_JIT_SQL, sql, "END"] for i in hits)


async def test_place_reads_run_custom_plan_no_jit_in_their_own_transaction():
    # S257: the v_tour_place `= ANY` reads, never under a generic plan nor JIT; the other reads keep the defaults.
    from backend.browse import routes as rt
    assert cat.FORCE_CUSTOM_PLAN_SQL == rt.FORCE_CUSTOM_PLAN_SQL == "SET LOCAL plan_cache_mode = force_custom_plan"
    assert cat.NO_JIT_SQL == "SET LOCAL jit = off"
    pool = fx.FakeCatalogPool(tours=_without_photos(0))
    await _get("/browse/catalog/destinations/vietnam", pool=pool)
    assert _tuned_read(pool.calls, cat.COUNTRY_PLACES_SQL)
    assert [q for q, _ in pool.calls].count(cat.NO_JIT_SQL) == 1
    pool = fx.FakeCatalogPool()
    await _get("/browse/catalog/tours", {"limit": "1", "offset": "2"}, pool=pool)  # Mekong: no own cover
    assert _tuned_read(pool.calls, cat.TOUR_DESTINATIONS_SQL)
    assert [q for q, _ in pool.calls].count(cat.FORCE_CUSTOM_PLAN_SQL) == 1


async def test_fill_fallback_covers_with_place_rows_skips_the_read():
    item = {"tour_id": fx.TOURS[0]["tour_id"], "country": "Vietnam",
            "cover_url": None, "cover_url_small": None, "cover_source": None, "cover_place": None}
    rows = [{"tour_id": p["tour_id"], "destination_id": p["destination_id"],
             "destination_name": p["destination_name"], "day_number": p["day_number"]}
            for p in fx.PLACES if p["destination_id"]]
    pool = fx.FakeCatalogPool()
    await cat.fill_fallback_covers([item], pool=pool, place_rows=rows)
    assert item["cover_source"] == "destination" and item["cover_place"] == "Hanoi"
    assert not any(q == cat.TOUR_DESTINATIONS_SQL for q, _ in pool.calls)


async def test_tour_route_needs_uuid():
    status, _, _ = await _get("/browse/tour-route", {"tour_id": "x'; drop"})
    assert status == 400


async def test_destination_gallery_dedupes_by_path_not_photo_id():
    """AA-995: copies of one file keep their own photo_id but share the canonical path (CIS 290) — shown once."""
    shared = fx.DEST_PHOTOS[0]["path"]
    dup = {**fx.DEST_PHOTOS[1], "photo_id": "a0000000-0000-4000-8000-000000000009", "path": shared,
           "place_label": "Same file, other folder", "position": 2}
    pool = fx.FakeCatalogPool(dest_photos=[*fx.DEST_PHOTOS, dup])
    _, page, _ = await _get("/browse/catalog/destinations/vietnam", pool=pool)
    paths = [p["url"] for p in page["photos"]]
    assert len(paths) == len(set(paths)) == 2
    assert {p["place_label"] for p in page["photos"]} == {"Old Quarter", "Karsts"}


async def test_tour_detail_photos_dedupe_by_path(monkeypatch):
    """AA-995: a tour holding two copies of the same file lists that picture once, first position wins."""
    tid = fx.TOURS[0]["tour_id"]
    rows = [p for p in fx.PHOTOS if p["tour_id"] == tid]
    copy = {**rows[0], "photo_id": f"{tid[:8]}-0000-4000-8000-000000000099", "position": len(rows) + 1}
    monkeypatch.setattr(fx, "PHOTOS", [*fx.PHOTOS, copy])
    _, tour, _ = await _get(f"/browse/catalog/tours/{fx.TOURS[0]['slug']}")
    assert [p["position"] for p in tour["photos"]] == [1, 2, 3]
    assert [p["photo_id"] for p in tour["photos"]] == [p["photo_id"] for p in rows]
    jsonschema.validate(_contract_view(tour), SCHEMA)
