"""S307 (C4.3 W50, C1.2a escalation; S300 capacity review decision D3) — the destination page's place rows, kept per
country in the browse Lambda's process.

AA-1461: the rows now come from CIS's stored read model (``catalog.v_tour_place_browse_v1``, ~1 ms) once CIS serves it
(backend/browse/catalog.py ``country_place_rows``); this cache stays as the second layer. Before that:
``COUNTRY_PLACES_SQL`` (backend/browse/catalog.py) is the country page's one ``catalog.v_tour_place`` read: every
place of every listed tour of the country (Nepal: 82 tours, ~1,100 rows, ~45,700 buffers, mean ~285 ms and p95 ~800 ms
on Dev in W49 and W50). Its cost is inside the CIS view (four LATERAL lookups per place), so TripPlanner cannot make the
statement cheaper; it can avoid running it again for the same answer.

Key: the country slug. Freshness, two rules:

1. **The catalog change marker** (:func:`marker`): a digest of the country's listed tours as the page's tour read
   (``TOUR_CARDS_SQL``, run just before) returns them: every ``(tour_id, updated_at, text_updated_at, published_at)``.
   It costs no query. A tour published, superseded (new tour_id), retired, paused or restored changes the set; a
   Master text edit moves ``text_updated_at`` / ``updated_at``. So every CIS lifecycle event, the ones the AA-987
   purge of the frontend reacts to, gives a new marker and the purge's refetch reads the view again.
2. **A time bound** (:data:`TTL_S`) for what the marker cannot see: a place-pipeline or destination change (a new
   component link, a renamed / re-geocoded / hidden destination, new atoms after a rewrite) that moves no tour row.
   CIS exposes no cheap catalog version for those (no catalog view carries one; a max over ``v_destination`` would
   cost more than the read it saves). Such a change already waits for the page's ISR window (30 min, no purge fires
   for it); this cache adds at most :data:`TTL_S` on top.

Bounded: at most :data:`MAX_COUNTRIES` countries, least recently used dropped first (Dev lists ~15 countries, each
entry ~1,100 small rows). A failed read stores nothing and raises as before. One request at a time per Lambda
container, so no lock. Process lifetime: a new container starts empty.
"""
from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Iterable

# Both values bound a per-container read cache, not a product policy (the repo's other container caches are marked
# the same way, e.g. backend/shared/settings.py CACHE_TTL_SECONDS); docs/implementation-notes/AA-1209-browse-reads.md.
TTL_S = 1800.0  # technical-constant: the catalog pages' ISR window (frontend CATALOG_REVALIDATE_S, 30 min)
MAX_COUNTRIES = 32  # technical-constant: memory bound, about twice the countries the catalog lists on Dev

_MARK_FIELDS = ("tour_id", "updated_at", "text_updated_at", "published_at")

_entries: OrderedDict[str, tuple[str, float, tuple]] = OrderedDict()
_stats = {"hit": 0, "miss": 0, "stale": 0}
_clock: Callable[[], float] = time.monotonic


def _field(r: Any, k: str) -> Any:
    keys = r.keys() if hasattr(r, "keys") else ()
    return r[k] if k in keys else None


def marker(tour_rows: Iterable[Any]) -> str:
    """Digest of the listed tours' ``(tour_id, updated_at, text_updated_at, published_at)``, order-free."""
    parts = sorted("|".join(str(_field(r, k)) for k in _MARK_FIELDS) for r in tour_rows)
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


async def country_places(key: str, mark: str, load: Callable[[], Awaitable[Iterable[Any]]]) -> list:
    """The place rows of country ``key`` for marker ``mark``: the kept rows while the marker matches and the entry is
    younger than :data:`TTL_S`, else ``await load()`` (kept for next time). A copy of the list each call."""
    now = _clock()
    hit = _entries.get(key)
    if hit is not None and hit[0] == mark and now < hit[1]:
        _entries.move_to_end(key)
        _stats["hit"] += 1
        return list(hit[2])
    _stats["stale" if hit is not None else "miss"] += 1
    rows = tuple(await load())
    _entries[key] = (mark, now + TTL_S, rows)
    _entries.move_to_end(key)
    while len(_entries) > MAX_COUNTRIES:
        _entries.popitem(last=False)
    return list(rows)


def stats() -> dict:
    """Counters since the last :func:`reset` (``hit``, ``miss``: no entry, ``stale``: marker changed or expired) and the
    number of countries kept."""
    return {**_stats, "countries": len(_entries)}


def reset() -> None:
    """Forget every entry and counter (tests)."""
    _entries.clear()
    for k in _stats:
        _stats[k] = 0
