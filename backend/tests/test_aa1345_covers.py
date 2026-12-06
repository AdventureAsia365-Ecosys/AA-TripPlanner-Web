"""AA-1345 — curated, deterministic country covers and the place's own country on a fallback cover
(backend/browse/covers.py). Invented names and places only; no network, no database."""
from __future__ import annotations

from backend.browse import catalog as cat
from backend.tests import catalog_fixture as fx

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
