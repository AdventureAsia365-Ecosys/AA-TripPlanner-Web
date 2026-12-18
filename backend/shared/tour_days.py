"""AA-1439 (step 12) — the published day count of the tours a trip's stops come from.

The planner numbered a trip's days from its stops (one day per AA tour day that has a stop), so a 6-day tour whose
route pins stops on 3 days showed as 3 days. The tour card, the tour page and the planner's tour prompt show the
tour's published length (``catalog.v_tour.duration_days``). Every stop the trip panel (the assembly itinerary) and the
share / print view (``GET /browse/stops``) receive now carries the facts the client needs to count the trip like the
tour page does (``frontend/lib/tripDays.ts``):

- ``tour_days``: the tour's published day count, ``catalog.v_tour.duration_days``, else the number of its published
  itinerary days (``catalog.v_tour_day``) when the length is unknown; None when neither is known;
- ``tour_first_stop_day`` / ``tour_last_stop_day``: the first and last day of the tour that has a stop the planner can
  pin (``catalog.v_tour_component`` with an embedding, the components the tour routes pin, browse/routes.py);
- ``tour_stop_days``: how many tour days have such a stop. A tour route pins one stop on each of them
  (browse/routes.py ``day_by_day``), so a trip holding a stop on every one of them holds the whole tour.

A trip holding a stop on every pinnable day of a tour is that whole tour: it counts ``tour_days``, the days before the
first stop (arrival) and after the last stop (departure) included. Anything less (places pinned one by one from the
map, one segment of a two-tour route) counts the tour days from its first to its last stop.

Catalog data only (no trip, no guest): one read per call for the distinct tours asked for.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional, Protocol

# The facts of each source tour asked for ($1 = source ids). catalog.v_tour has no RLS for readers.
TOUR_DAYS_SQL = """
    SELECT t.source_id,
           COALESCE(t.duration_days,
                    NULLIF((SELECT count(*) FROM catalog.v_tour_day d WHERE d.tour_id = t.tour_id), 0))::int
               AS tour_days,
           s.first_stop_day AS tour_first_stop_day, s.last_stop_day AS tour_last_stop_day,
           s.stop_days::int AS tour_stop_days
    FROM catalog.v_tour t
    LEFT JOIN LATERAL (
        SELECT min(c.day_index) AS first_stop_day, max(c.day_index) AS last_stop_day,
               count(DISTINCT c.day_index) AS stop_days
        FROM catalog.v_tour_component c
        WHERE c.source_id = t.source_id AND c.embedding IS NOT NULL
    ) s ON true
    WHERE t.source_id = ANY($1::text[])
"""

FACT_KEYS = ("tour_days", "tour_first_stop_day", "tour_last_stop_day", "tour_stop_days")


class _Conn(Protocol):
    async def fetch(self, query: str, *args: Any) -> Any: ...


def _positive(v: Any) -> Optional[int]:
    """An int day count or day index above zero, else None (an unknown or broken value never counts)."""
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


async def facts(conn: _Conn, source_ids: Iterable[Optional[str]]) -> dict[str, dict]:
    """{source_id: {tour_days, tour_first_stop_day, tour_last_stop_day, tour_stop_days}} of the tours asked for."""
    keys = sorted({str(s) for s in source_ids if s})
    if not keys:
        return {}
    out: dict[str, dict] = {}
    for r in await conn.fetch(TOUR_DAYS_SQL, keys):
        # One row per tour; a second row of the same source_id only repeats it.
        out.setdefault(str(r["source_id"]), {k: _positive(r[k]) for k in FACT_KEYS})
    return out


def attach(entries: Iterable[dict], by_tour: dict[str, dict], key: str = "source_tour_id") -> None:
    """Add the facts to each entry (in place), None for a stop with no tour or an unknown tour."""
    for e in entries:
        f = by_tour.get(str(e.get(key))) if e.get(key) else None
        for k in FACT_KEYS:
            e[k] = f.get(k) if f else None
