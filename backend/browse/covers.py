"""AA-812 D4/D5, AA-1345 — the cover fallback of tours without a photo of their own.

Order: the cover of the tour's main destination (catalog.v_tour_place -> v_destination), else a covered destination of
the tour's country, picked per tour by ``country_pick``. Every SQL and helper read here lives in ``catalog`` (imported
at call time: ``catalog`` re-exports these functions, so a top-level import would be circular).
AA-1480: a place takes part when it has an AA photo (``cover_photo_path``); what is shown is its finished cover URL
(``cover_url_*``), which is the hand-made cover when a person typed one.
"""
from __future__ import annotations

import hashlib
from typing import Any, Iterable, Optional


def photo_sizes(p: Any) -> dict:
    """The URL fields of one photo of a tour page, from a v_tour_photo row."""
    return {"url": p["url_large"] or None, "url_medium": p["url_medium"] or None, "url_small": p["url_small"] or None}


def country_hero(cards: list[dict], photos: list[dict]) -> dict:
    """The hero of a country page in each size: the first card with a cover of its own, else the first gallery photo."""
    cover = next((c for c in cards if c["cover_url"]), None)
    if cover:
        return {k: cover[k] for k in ("cover_url", "cover_url_medium", "cover_url_small")}
    first = photos[0] if photos else {}
    return {"cover_url": first.get("url"), "cover_url_medium": None, "cover_url_small": first.get("url_small")}


def main_destinations(rows: Iterable[Any]) -> dict[str, list[tuple[str, Optional[str]]]]:
    """Per tour, its destinations ranked as the "main" one first: most itinerary days there, then
    the earliest day (a place with no day number last), then the name. -> {tour_id: [(id, name)]}"""
    by: dict[str, dict[str, dict]] = {}
    for r in rows:
        d = by.setdefault(r["tour_id"], {}).setdefault(
            r["destination_id"], {"name": r["destination_name"], "days": set(), "first": None})
        n = r["day_number"]
        if n is not None:
            d["days"].add(n)
            d["first"] = n if d["first"] is None else min(d["first"], n)
    out: dict[str, list[tuple[str, Optional[str]]]] = {}
    for tid, dests in by.items():
        ranked = sorted(dests.items(), key=lambda kv: (
            -len(kv[1]["days"]), kv[1]["first"] if kv[1]["first"] is not None else 10_000,
            kv[1]["name"] or ""))
        out[tid] = [(did, d["name"]) for did, d in ranked]
    return out


def country_pick(tour_id: str, pool: list[Any]) -> Optional[Any]:
    """AA-1345: the country cover of one tour, picked from the country's curated covers (each place's own CIS cover,
    ``COUNTRY_COVERS_SQL``) by rendezvous hashing of (tour id, place id): the same tour always gets the same photo (its
    card, its page and the ribbon agree, page after page), tours of one country spread over all of its covered places
    instead of all showing the best-covered one, and a place that gains or loses its cover moves only the tours that
    pick it. No randomness, no clock: the answer stays CDN-cacheable. None for an empty pool."""
    def weight(r: Any) -> str:
        return hashlib.sha256(f"{tour_id}:{r['destination_id'] or r['name']}".encode()).hexdigest()

    return max(pool, key=weight) if pool else None


def _put(it: dict, r: Any, source: str, place: Optional[str], country: Optional[str]) -> None:
    it["cover_url"] = r["cover_url_large"]
    for size in ("medium", "small"):
        if f"cover_url_{size}" in it:
            it[f"cover_url_{size}"] = r[f"cover_url_{size}"] or None
    it["cover_source"] = source
    it["cover_place"] = place
    it["cover_country"] = country


async def _destination_covers(missing: list[dict], pool: Any, place_rows: Optional[Iterable[Any]]) -> None:
    """Step 1: the cover of each tour's main destination that has one."""
    from backend.browse import catalog as cat
    ids_missing = [it["tour_id"] for it in missing]
    if place_rows is None:
        rows: Iterable[Any] = await cat.fetch_place_read(pool, cat.TOUR_DESTINATIONS_SQL, ids_missing)
    else:
        wanted = set(ids_missing)
        rows = [r for r in place_rows if r["tour_id"] in wanted and r["destination_id"]]
    ranked = main_destinations(rows)
    ids = sorted({did for dests in ranked.values() for did, _ in dests})
    if not ids:
        return
    covers = {r["destination_id"]: r for r in await pool.fetch(cat.DESTINATION_COVERS_SQL, ids)
              if r["cover_photo_path"] and r["cover_url_large"]}
    for it in missing:
        hit = next(((did, name) for did, name in ranked.get(it["tour_id"], []) if did in covers), None)
        if hit:
            r = covers[hit[0]]
            _put(it, r, "destination", hit[1], r.get("country"))


async def _country_covers(missing: list[dict], pool: Any) -> None:
    """Step 2: a covered destination of the tour's country (v_destination.country, case-insensitive), per tour."""
    from backend.browse import catalog as cat
    left = [it for it in missing if not it.get("cover_url") and it.get("country")]
    countries = sorted({it["country"].lower() for it in left})
    if not countries:
        return
    by_country: dict[str, list[Any]] = {}
    for r in await pool.fetch(cat.COUNTRY_COVERS_SQL, countries):
        if r["cover_url_large"]:
            by_country.setdefault(r["country_key"], []).append(r)
    for it in left:
        r = country_pick(str(it["tour_id"]), by_country.get(it["country"].lower(), []))
        if r:
            _put(it, r, "country", r["name"], r.get("country"))


async def fill_fallback_covers(items: list[dict], *, pool: Any,
                               place_rows: Optional[Iterable[Any]] = None) -> None:
    """Give tours without their own cover a destination photo, in place (AA-812 D4/D5).

    Order: the cover of the tour's main destination, else a covered destination of the tour's country picked per tour
    by ``country_pick`` (AA-1345: was always the best-covered one, so most cards of a country showed one photo). Sets
    cover_url (+ cover_url_medium / cover_url_small when the item has them), cover_source ("destination" | "country"), cover_place (the
    destination's name) and cover_country (AA-1345: the destination's own country, so a place across the border is
    captioned with its country, never with the tour's), so the page labels it a destination photo and never presents
    it as a photo of the tour. Items that already have a cover are not touched; when no place photo exists the item
    keeps cover_url None (the placeholder).

    `place_rows`: v_tour_place rows the caller already read for these tours (tour_id, destination_id,
    destination_name, day_number; destination_id never NULL, as TOUR_DESTINATIONS_SQL returns them). Given,
    the places are not read again (S257: the destination page reads v_tour_place once)."""
    missing = [it for it in items if not it.get("cover_url")]
    if not missing:
        return
    await _destination_covers(missing, pool, place_rows)
    await _country_covers(missing, pool)
