"""AA-1439 (step 12) — shared/tour_days.py: the published day count, first / last stop day and
stop day count of the tours a trip's
stops come from, attached to the assembly itinerary (trip panel). Offline: fake connections; the SQL runs over the
catalog tables on a local Postgres in test_s307_browse_reads_pg.py (test_aa1439_tour_days_read_over_the_views)."""
from __future__ import annotations

from backend.assembly import events
from backend.shared import tour_days


class _Conn:
    def __init__(self, rows=()):
        self.rows, self.reads = list(rows), []

    async def fetch(self, query, *args):
        assert query == tour_days.TOUR_DAYS_SQL
        self.reads.append(list(args[0]))
        return [r for r in self.rows if r["source_id"] in args[0]]


ROW = {"source_id": "src-a", "tour_days": 6, "tour_first_stop_day": 1, "tour_last_stop_day": 5, "tour_stop_days": 3}


async def test_facts_read_the_distinct_tours_once():
    conn = _Conn([ROW])
    got = await tour_days.facts(conn, ["src-a", None, "src-a", "src-b"])
    assert conn.reads == [["src-a", "src-b"]]
    assert got == {"src-a": {"tour_days": 6, "tour_first_stop_day": 1, "tour_last_stop_day": 5, "tour_stop_days": 3}}


async def test_no_tour_reads_nothing():
    conn = _Conn([ROW])
    assert await tour_days.facts(conn, [None, ""]) == {} and conn.reads == []


async def test_a_broken_value_never_counts():
    conn = _Conn([{"source_id": "src-a", "tour_days": 0, "tour_first_stop_day": -1, "tour_last_stop_day": True,
                   "tour_stop_days": 0}])
    assert await tour_days.facts(conn, ["src-a"]) == {
        "src-a": {"tour_days": None, "tour_first_stop_day": None, "tour_last_stop_day": None, "tour_stop_days": None}}


def test_attach_adds_the_facts_or_none():
    entries = [{"source_tour_id": "src-a"}, {"source_tour_id": None}, {"source_tour_id": "src-z"}]
    tour_days.attach(entries, {"src-a": {"tour_days": 6, "tour_first_stop_day": 1, "tour_last_stop_day": 5,
                                         "tour_stop_days": 3}})
    assert [e["tour_days"] for e in entries] == [6, None, None]
    assert [e["tour_stop_days"] for e in entries] == [3, None, None]
    assert entries[0]["tour_last_stop_day"] == 5 and entries[2]["tour_first_stop_day"] is None


class _TripConn:
    """Two events (add A, add B) of one 6-day tour; the components read, the facts read; nothing else."""

    def __init__(self):
        self.queries = []

    async def fetch(self, query, *args):
        self.queries.append(query)
        if "FROM tripplanner.trip_events" in query:
            return [{"event_type": "add_component", "payload": {"component_id": c}} for c in ("c-1", "c-2")]
        if query == events.COMPONENTS_SQL:
            return [{"id": c, "name": n, "source_tour_id": "src-a", "source_day_index": d, "lat": 1.0, "lng": 2.0}
                    for c, n, d in (("c-1", "Market walk", 2), ("c-2", "River boat", 4))]
        if query == tour_days.TOUR_DAYS_SQL:
            return [ROW]
        return []

    async def fetchrow(self, query, *args):
        return None


async def test_the_itinerary_carries_the_facts(monkeypatch):
    async def _same(conn, ids):
        return {}
    monkeypatch.setattr(events.component_ids, "id_map", _same)
    itinerary = await events.current_itinerary(_TripConn(), "trip-1")
    assert [e["day"] for e in itinerary] == [1, 2]
    assert all((e["tour_days"], e["tour_first_stop_day"], e["tour_last_stop_day"], e["tour_stop_days"]) == (6, 1, 5, 3)
               for e in itinerary)
