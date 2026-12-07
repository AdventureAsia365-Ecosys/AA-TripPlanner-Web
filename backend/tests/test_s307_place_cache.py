"""S307 (C4.3 W50 C1.2a escalation, S300 decision D3; AA-1209) — the destination page's place rows kept per country in
the browse Lambda (backend/browse/place_cache.py). Offline: the fake catalog pool of catalog_fixture.py.

What is checked: a second page for the same country and the same listed tours reads COUNTRY_PLACES_SQL no more and
answers the same JSON (hit); a tour edited (updated_at / text_updated_at), published, retired or superseded is a new
marker and reads again (invalidation); the entry expires after TTL_S; another country is its own entry; the number of
countries is bounded (least recently used goes); a failed read keeps nothing; the marker ignores row order.
"""
from __future__ import annotations

import pytest

from backend import config
from backend.browse import catalog as cat
from backend.browse import handler as h
from backend.browse import place_cache
from backend.tests import catalog_fixture as fx

PAGE = "/browse/catalog/destinations/vietnam"


@pytest.fixture(autouse=True)
def _cis_base(monkeypatch):
    monkeypatch.setattr(config, "CIS_PUBLIC_API_BASE", "https://cis.example/")


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(place_cache, "_clock", lambda: now[0])
    return now


def _places_reads(pool) -> int:
    return sum(1 for q, _ in pool.calls if q == cat.COUNTRY_PLACES_SQL)


async def _page(pool, path=PAGE):
    resp = await h.route("GET", path, {}, pool=pool)
    assert resp["statusCode"] == 200, resp
    return resp["body"]


async def test_same_country_same_tours_reads_the_places_once(clock):
    pool = fx.FakeCatalogPool()
    first = await _page(pool)
    second = await _page(pool)
    assert _places_reads(pool) == 1
    assert second == first                                    # byte for byte the same answer
    assert place_cache.stats() == {"hit": 1, "miss": 1, "stale": 0, "countries": 1}
    # the page's other reads still run each time (cheap, and they carry photos and covers)
    assert sum(1 for q, _ in pool.calls if q == cat.TOUR_CARDS_SQL) == 2


async def test_a_hit_answers_like_a_fresh_read(clock):
    warm = fx.FakeCatalogPool()
    await _page(warm)
    cached = await _page(warm)
    place_cache.reset()
    assert await _page(fx.FakeCatalogPool()) == cached


@pytest.mark.parametrize("change", ["updated_at", "text_updated_at", "published_at"])
async def test_an_edited_tour_reads_again(clock, change):
    pool = fx.FakeCatalogPool(tours=[dict(t) for t in fx.TOURS])
    await _page(pool)
    pool.tours[0][change] = "2026-12-07T01:02:03+00:00"
    await _page(pool)
    assert _places_reads(pool) == 2 and place_cache.stats()["stale"] == 1


async def test_a_retired_tour_reads_again_without_it(clock):
    pool = fx.FakeCatalogPool(tours=[dict(t) for t in fx.TOURS])
    await _page(pool)
    pool.tours[0]["lifecycle_stage"] = cat.HIDDEN_LIFECYCLE
    await _page(pool)
    assert _places_reads(pool) == 2
    last = [a for q, a in pool.calls if q == cat.COUNTRY_PLACES_SQL][-1]
    assert fx.TOURS[0]["tour_id"] not in last[0]


async def test_a_superseded_or_new_tour_reads_again(clock):
    pool = fx.FakeCatalogPool(tours=[dict(t) for t in fx.TOURS])
    await _page(pool)
    pool.tours[0]["tour_id"] = "7f7f7f7f-0000-4000-8000-000000000001"   # a new version: new tour_id, same key
    await _page(pool)
    pool.tours.append({**fx.TOURS[1], "tour_id": "7f7f7f7f-0000-4000-8000-000000000002", "slug": "new-one"})
    await _page(pool)
    assert _places_reads(pool) == 3


async def test_the_entry_expires_after_the_ttl(clock):
    pool = fx.FakeCatalogPool()
    await _page(pool)
    clock[0] += place_cache.TTL_S - 1
    await _page(pool)
    assert _places_reads(pool) == 1
    clock[0] += 1
    await _page(pool)
    assert _places_reads(pool) == 2 and place_cache.stats()["stale"] == 1


async def test_each_country_is_its_own_entry(clock):
    pool = fx.FakeCatalogPool()
    countries = sorted({fx._cslug(t) for t in fx.TOURS if fx._visible(t)})
    assert len(countries) >= 2
    for c in countries * 2:
        await _page(pool, f"/browse/catalog/destinations/{c}")
    assert _places_reads(pool) == len(countries)


async def test_the_number_of_countries_is_bounded(clock, monkeypatch):
    monkeypatch.setattr(place_cache, "MAX_COUNTRIES", 2)

    async def load(rows):
        return rows

    for key in ("a", "b", "c"):
        await place_cache.country_places(key, "m", lambda key=key: load([key]))
    assert place_cache.stats()["countries"] == 2
    seen = []
    assert await place_cache.country_places("a", "m", lambda: load(seen)) == []    # "a" was the oldest: dropped
    assert await place_cache.country_places("c", "m", lambda: load(["x"])) == ["c"]  # kept


async def test_a_hit_moves_the_country_to_the_back(clock, monkeypatch):
    monkeypatch.setattr(place_cache, "MAX_COUNTRIES", 2)

    async def load(rows):
        return rows

    await place_cache.country_places("a", "m", lambda: load(["a"]))
    await place_cache.country_places("b", "m", lambda: load(["b"]))
    await place_cache.country_places("a", "m", lambda: load(["never"]))      # hit: "a" is now the newest
    await place_cache.country_places("c", "m", lambda: load(["c"]))          # drops "b"
    assert await place_cache.country_places("a", "m", lambda: load(["never"])) == ["a"]
    assert await place_cache.country_places("b", "m", lambda: load(["b2"])) == ["b2"]


async def test_a_failed_read_keeps_nothing(clock):
    async def boom():
        raise RuntimeError("db down")

    async def ok():
        return ["row"]

    with pytest.raises(RuntimeError):
        await place_cache.country_places("vietnam", "m", boom)
    assert place_cache.stats()["countries"] == 0
    assert await place_cache.country_places("vietnam", "m", ok) == ["row"]


async def test_callers_get_their_own_list(clock):
    async def load():
        return ["a", "b"]

    got = await place_cache.country_places("k", "m", load)
    got.append("mutated")
    assert await place_cache.country_places("k", "m", load) == ["a", "b"]


def test_marker_ignores_order_and_sees_every_field():
    rows = [{"tour_id": "t1", "updated_at": "u1", "text_updated_at": None, "published_at": "p1"},
            {"tour_id": "t2", "updated_at": "u2", "text_updated_at": "x2", "published_at": "p2"}]
    m = place_cache.marker(rows)
    assert place_cache.marker(list(reversed(rows))) == m
    for k in ("tour_id", "updated_at", "text_updated_at", "published_at"):
        assert place_cache.marker([{**rows[0], k: "changed"}, rows[1]]) != m
    assert place_cache.marker(rows[:1]) != m
    assert place_cache.marker([{"tour_id": "t1"}]) == place_cache.marker(
        [{"tour_id": "t1", "updated_at": None, "text_updated_at": None, "published_at": None}])  # a column absent


def test_bounds_are_marked_engineering_constants():
    """Both bounds are per-container cache constants (settings-lint: a `# technical-constant:` mark), the TTL no
    longer than the catalog pages' ISR window (frontend CATALOG_REVALIDATE_S = 1800)."""
    src = open(place_cache.__file__).read().splitlines()
    for name in ("TTL_S", "MAX_COUNTRIES"):
        line = next(ln for ln in src if ln.startswith(f"{name} = "))
        assert "# technical-constant:" in line
    assert 0 < place_cache.TTL_S <= 1800 and place_cache.MAX_COUNTRIES >= 16
