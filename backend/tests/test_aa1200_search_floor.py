"""AA-1200 (UI/UX audit M12a) — the planner search floor: a destination whose best similarity (1 - cosine distance) is
below the admin setting tripplanner.search.min_similarity (CIS 511) is dropped; nothing left = match "none" and one
content-gap log line without the query text. Offline (fake pool, injected embedder)."""
from __future__ import annotations

import json

import pytest

from backend import config
from backend.browse import search as search_mod
from backend.browse.filters import BrowseFilters
from backend.shared import settings


class _Txn:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class Pool:
    def __init__(self, rows):
        self.rows = rows

    async def fetch(self, query, *args):
        return self.rows

    async def fetchrow(self, query, *args):
        return None

    async def execute(self, query, *args):
        return "OK"

    async def fetchval(self, query, *args):
        return None

    def transaction(self):
        return _Txn()


def _row(dest_id, distance):
    return {"id": dest_id, "name": f"Place {dest_id}", "lat": 1.0, "lng": 2.0, "component_count": 2,
            "best_distance": distance}


def _embed(_q):
    return [0.0] * 8


def test_the_fallback_is_the_cis_seed():
    settings.invalidate()
    assert config.SEARCH_MIN_SIMILARITY == 0.35 == search_mod.min_similarity() == search_mod.min_similarity("en")
    assert config.SEARCH_MIN_SIMILARITY_VI == 0.30 == search_mod.min_similarity("vi")
    assert search_mod.min_similarity("xx") == 0.35                      # any other value: the default floor


@pytest.mark.asyncio
async def test_a_vietnamese_query_uses_the_vietnamese_floor():
    # Dev 01/12/2026: a real Vietnamese query can top out at 0.324, under the English floor but over the Vietnamese one.
    settings.invalidate()
    pool = Pool([_row("a", 0.676), _row("b", 0.75)])                    # similarity 0.324, 0.25
    vi = await search_mod.search("biển đẹp", BrowseFilters(), pool=pool, embedder=_embed, lang="vi")
    en = await search_mod.search("biển đẹp", BrowseFilters(), pool=pool, embedder=_embed, lang="en")
    assert [d["id"] for d in vi["destinations"]] == ["a"] and en["match"] == "none"


@pytest.mark.asyncio
async def test_the_handler_passes_only_a_known_language(monkeypatch):
    from backend.browse import handler as h
    seen = []

    async def fake_search(q, filters, *, pool, lang=None, **kw):
        seen.append(lang)
        return {"destinations": []}

    monkeypatch.setattr(h.search_mod, "search", fake_search)
    for lang in ("vi", "en", "fr", None):
        await h.route("GET", "/browse/search", {"q": "chợ nổi", **({"lang": lang} if lang else {})}, pool=Pool([]))
    assert seen == ["vi", "en", None, None]


def test_above_floor_keeps_close_rows_only():
    rows = [_row("a", 0.50), _row("b", 0.66), _row("c", 0.70)]       # similarity 0.50, 0.34, 0.30
    assert [r["id"] for r in search_mod.above_floor(rows, 0.35)] == ["a"]
    assert [r["id"] for r in search_mod.above_floor(rows, 0.30)] == ["a", "b", "c"]
    assert len(search_mod.above_floor(rows, 0)) == 3                     # 0 = no floor
    assert search_mod.above_floor([{"id": "x", "best_distance": None}], 0.9) == [{"id": "x", "best_distance": None}]
    assert search_mod.best_similarity(rows) == 0.5 and search_mod.best_similarity([]) is None


@pytest.mark.asyncio
async def test_gibberish_below_the_floor_is_no_match_and_the_log_has_no_query_text(capsys):
    settings.invalidate()
    pool = Pool([_row("a", 0.73), _row("b", 0.78)])                     # best similarity 0.27, like "zzqxw" on Dev
    out = await search_mod.search("zzqxw", BrowseFilters(country="Nepal"), pool=pool, embedder=_embed)
    assert out == {"destinations": [], "ranking": "semantic", "match": "none"}
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    gap = next(x for x in lines if x["evt"] == "search_no_match")
    assert gap["ranking"] == "semantic" and gap["candidates"] == 2 and gap["best_similarity"] == 0.27
    assert gap["min_similarity"] == 0.35 and gap["country_filter"] is True and gap["words"] == 1
    assert "Nepal" not in json.dumps(gap)                              # free text from the URL is never logged
    assert not any("zzqxw" in json.dumps(x) for x in lines)


@pytest.mark.asyncio
async def test_a_real_query_still_matches_best_first():
    settings.invalidate()
    pool = Pool([_row("a", 0.52), _row("b", 0.60), _row("c", 0.70)])
    out = await search_mod.search("street food", BrowseFilters(), pool=pool, embedder=_embed)
    assert [d["id"] for d in out["destinations"]] == ["a", "b"] and "match" not in out


@pytest.mark.asyncio
async def test_the_admin_value_is_the_floor(monkeypatch):
    real_get = settings.get
    monkeypatch.setattr(settings, "get",
                        lambda key, tenant_id=None: 0.0 if key == settings.SEARCH_MIN_SIMILARITY else real_get(key))
    pool = Pool([_row("a", 0.73)])
    out = await search_mod.search("zzqxw", BrowseFilters(), pool=pool, embedder=_embed)
    assert [d["id"] for d in out["destinations"]] == ["a"]


@pytest.mark.asyncio
async def test_keyword_ranking_with_no_row_is_no_match(capsys):
    out = await search_mod.keyword_search("zzqxw", BrowseFilters(), pool=Pool([]), reason="budget_cap")
    assert out == {"destinations": [], "ranking": "keyword", "match": "none"}
    assert "zzqxw" not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_keyword_ranking_with_no_usable_term_is_no_match_too(capsys):
    # One-letter words only: no ILIKE term, so nothing is searched; same answer and the same content-gap line.
    out = await search_mod.keyword_search("a b", BrowseFilters(), pool=Pool([]), reason="budget_cap")
    assert out == {"destinations": [], "ranking": "keyword", "match": "none"}
    assert any('"evt": "search_no_match"' in x for x in capsys.readouterr().out.splitlines())
