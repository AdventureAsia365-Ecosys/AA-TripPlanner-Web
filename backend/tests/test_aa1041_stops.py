"""AA-1041 (R7 slice 1) — GET /browse/stops: the planner's stops by component id, with the place's CIS cover photo
(trip panel photos and icons, the read-only share / print view). Offline: a fake pool; the SQL itself runs on a local
Postgres in test_places_source_pg.py (test_aa1041_stops_read_over_the_views)."""
from __future__ import annotations

import json

import pytest

from backend import config
from backend.browse import handler as h
from backend.browse import stops as stops_mod
from backend.shared import component_ids, tour_days

A = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
B = "1b2c3d4e-5f6a-4b7c-9d8e-0f1a2b3c4d5e"


class _Pool:
    """Answers the stops read with the ``rows`` of the ids asked, and the two id reads (AA-1428) from ``id_map`` and
    ``redirects``; records the stops statements in ``sql`` and the id reads in ``id_reads`` (S307: the read runs
    through fetch_place_read, so acquire / transaction / the two SET LOCAL statements are part of the call)."""

    def __init__(self, rows=(), *, redirects=None, id_map=None, tours=()):
        self.rows, self.sql, self.setup, self.id_reads = list(rows), [], [], []
        self.moves = {component_ids.REDIRECT_SQL: redirects or {}, component_ids.MAP_SQL: id_map or {}}
        # AA-1439: the tour day facts read (shared/tour_days.py), recorded apart in ``tour_reads``
        self.tours, self.tour_reads = list(tours), []

    async def fetch(self, query, *args):
        if query == tour_days.TOUR_DAYS_SQL:
            self.tour_reads.append(list(args[0]))
            return [t for t in self.tours if t["source_id"] in args[0]]
        if query in self.moves:
            self.id_reads.append((query, list(args[0])))
            return [{"old_id": i, "new_id": n} for i, n in self.moves[query].items() if i in args[0]]
        self.sql.append((query, args))
        return [r for r in self.rows if r["id"] in args[0]]

    async def execute(self, query, *args):
        self.setup.append(query)
        return "SET"

    def transaction(self):
        pool = self

        class _Txn:
            async def __aenter__(self):
                pool.setup.append("BEGIN")

            async def __aexit__(self, *a):
                pool.setup.append("END")
                return False
        return _Txn()

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self):
                return pool

            async def __aexit__(self, *a):
                return False
        return _Ctx()


def _row(cid, name, photo):
    return {"id": cid, "name": name, "activity": "cultural_heritage", "duration_hint": "half_day",
            "source_tour_id": "src-x", "source_day_index": 2, "destination_id": "dest-1",
            "destination_name": "Ban Imaginaire", "country": "Laos", "precision": "point", "cover_photo_path": photo,
            "lat": 18.5, "lng": 102.5, "located_by": "geoapify", "geo_status": "ok"}


@pytest.fixture(autouse=True)
def _cis_base(monkeypatch):
    monkeypatch.setattr(config, "CIS_PUBLIC_API_BASE", "https://cis.example/")


async def test_stops_read_the_catalog_join_and_build_photo_urls():
    pool = _Pool([_row(B, "Old town walk", "/content/photos/p1"), _row(A, "Morning market", None)])
    resp = await h.route("GET", "/browse/stops", {"ids": f"{B},{A},{A.upper()}"}, pool=pool)
    assert resp["statusCode"] == 200 and "max-age" in resp["headers"]["cache-control"]
    body = json.loads(resp["body"])
    assert [s["id"] for s in body["stops"]] == [A, B]                      # sorted, one per id
    by = {s["id"]: s for s in body["stops"]}
    assert by[B]["photo_url"] == "https://cis.example/content/photos/p1?size=large"
    assert by[B]["photo_url_small"] == "https://cis.example/content/photos/p1?size=small"
    assert by[A]["photo_url"] is None and by[A]["photo_url_small"] is None  # no CIS photo: the client shows the icon
    assert by[A]["activity"] == "cultural_heritage" and by[A]["source_day_index"] == 2
    assert (by[A]["lat"], by[A]["lng"]) == (18.5, 102.5) and "bbox" not in by[A]   # AA-1347: the share view's map
    sql, args = pool.sql[0]
    assert sql == stops_mod.STOPS_SQL
    assert "catalog.v_tour_component" in sql and "catalog.v_destination" in sql
    assert args == ([A, B],)                                                # deduplicated, lower-cased, sorted
    # S307: custom plan, no JIT, both scoped to the read's own transaction (the catalog's other place reads)
    # (the first pair is the redirect read's own savepoint, AA-1428)
    assert pool.setup == ["BEGIN", "END",
                          "BEGIN", "SET LOCAL plan_cache_mode = force_custom_plan", "SET LOCAL jit = off", "END"]


def test_stops_sql_reads_the_destinations_by_the_components_keys():
    """S307 (C4.3 W50 finding 1): the components are read once (a CTE) and v_destination is filtered by their
    destination ids as `= ANY (ARRAY(subquery))`, a value known before the security_barrier view runs, so the view
    builds only those destinations. The real plan is checked in test_s307_browse_reads_pg.py."""
    sql = " ".join(stops_mod.STOPS_SQL.split())
    assert "WITH c AS MATERIALIZED (" in sql and "WHERE c.component_id = ANY($1::uuid[])" in sql
    assert "WHERE d.destination_id = ANY (ARRAY(SELECT k.destination_id FROM c k))" in sql
    assert sql.count("catalog.v_tour_component") == 1 and sql.count("catalog.v_destination") == 1


@pytest.mark.parametrize("query", [{}, {"ids": "not-a-uuid"},
                                   {"ids": ",".join(f"{i:08d}-0000-4000-8000-000000000000" for i in range(51))}])
async def test_stops_refuse_bad_ids_without_a_query(query):
    pool = _Pool()
    resp = await h.route("GET", "/browse/stops", query, pool=pool)
    assert resp["statusCode"] == 400 and resp["headers"]["cache-control"] == "no-store"
    assert pool.sql == [] and pool.setup == [] and pool.id_reads == []


async def test_stops_of_tours_no_longer_served_are_absent():
    resp = await h.route("GET", "/browse/stops", {"ids": A}, pool=_Pool())
    assert json.loads(resp["body"]) == {"stops": []}


def test_route_name_is_logged_without_ids():
    assert h.route_name("GET", "/browse/stops") == "stops"


def test_cap_matches_the_shapes_cap():
    assert stops_mod.MAX_IDS == 50


# ── AA-1428: ids a CIS rebuild moved (a shared link keeps the id it was made with) ──────────────────────────


def _u(n: int) -> str:
    return f"{n:08d}-0000-4000-8000-000000000000"


async def _stops(pool, *ids) -> list[dict]:
    resp = await h.route("GET", "/browse/stops", {"ids": ",".join(ids)}, pool=pool)
    assert resp["statusCode"] == 200
    return json.loads(resp["body"])["stops"]


async def test_a_moved_stop_is_served_under_the_id_asked_for():
    old, new = _u(1), _u(2)
    pool = _Pool([_row(new, "Morning market", "/content/photos/p1")], redirects={old: new})
    (stop,) = await _stops(pool, old)
    assert stop["id"] == old and stop["name"] == "Morning market" and stop["source_day_index"] == 2
    assert stop["photo_url_small"].endswith("/content/photos/p1?size=small")
    assert pool.sql == [(stops_mod.STOPS_SQL, ([new],))]
    (same,) = await _stops(pool, new)                                        # the new id answers as it always did
    assert same == {**stop, "id": new}


async def test_a_chain_over_the_id_map_and_the_redirects_is_followed():
    pre_flip, a, b, now = (_u(i) for i in range(1, 5))
    pool = _Pool([_row(now, "Old town walk", None)], id_map={pre_flip: a}, redirects={a: b, b: now})
    assert [(s["id"], s["name"]) for s in await _stops(pool, pre_flip)] == [(pre_flip, "Old town walk")]


async def test_a_redirect_loop_ends_and_the_other_stops_are_served():
    a, b, ok = _u(1), _u(2), _u(3)
    pool = _Pool([_row(ok, "Old town walk", None)], redirects={a: b, b: a})
    assert [s["id"] for s in await _stops(pool, a, b, ok)] == [ok]
    assert len(pool.id_reads) <= 2 * component_ids.REDIRECT_HOPS


async def test_two_old_ids_of_one_stop_stay_two_stops():
    a, b, now = _u(1), _u(2), _u(3)
    pool = _Pool([_row(now, "Morning market", None)], redirects={a: now, b: now})
    got = await _stops(pool, b, a)
    assert [s["id"] for s in got] == [a, b] and {s["name"] for s in got} == {"Morning market"}
    assert pool.sql[0][1] == ([now],)                                        # one stop is read once
    assert [s["id"] for s in await _stops(pool, a, now)] == [a, now]         # an old id beside the stop's own id


async def test_a_gone_stop_stays_absent_with_or_without_a_redirect():
    gone, moved, gone_too = _u(1), _u(2), _u(3)
    assert await _stops(_Pool(redirects={moved: gone_too}), gone, moved) == []


async def test_a_mixed_link_gives_every_served_stop_under_its_own_id():
    """The page looks its own ids up in link order (components/SharedTripView.tsx), so order and days are the link's."""
    kept, gone, moved, twin, now = _u(9), _u(4), _u(7), _u(1), _u(2)
    link = [kept, moved, gone, twin]
    pool = _Pool([_row(kept, "Old town walk", None), _row(now, "Morning market", None)],
                 redirects={moved: now, twin: now})
    by_id = {s["id"]: s["name"] for s in await _stops(pool, *link)}
    assert [by_id.get(i) for i in link] == ["Old town walk", "Morning market", None, "Morning market"]


async def test_the_ids_are_resolved_in_bulk():
    """50 moved ids: two id reads per hop for the whole set (the last hop finds nothing), one stops read."""
    old, new = [_u(i) for i in range(1, 51)], [_u(i) for i in range(101, 151)]
    pool = _Pool([_row(i, "Morning market", None) for i in new], redirects=dict(zip(old, new)))
    assert [s["id"] for s in await _stops(pool, *old)] == old
    assert len(pool.id_reads) == 4 and len(pool.sql) == 1


async def test_an_unreadable_redirect_view_serves_the_ids_as_they_are(monkeypatch, capsys):
    pool = _Pool([_row(A, "Morning market", None)], redirects={B: A})
    fetch = pool.fetch

    async def _fetch(query, *args):
        if query == component_ids.REDIRECT_SQL:
            raise RuntimeError("permission denied for view v_component_redirect")
        return await fetch(query, *args)

    monkeypatch.setattr(pool, "fetch", _fetch)
    assert [s["id"] for s in await _stops(pool, A, B)] == [A]
    assert "component_redirect_unreadable" in capsys.readouterr().out


async def test_aa1439_each_stop_carries_its_tour_day_facts():
    """AA-1439: one facts read for the distinct tours of the answer; each stop names its tour's published day count and
    first / last stop day, so the share view counts a whole tour as its tour page does."""
    pool = _Pool([_row(A, "Morning market", None), _row(B, "Old town walk", None)],
                 tours=[{"source_id": "src-x", "tour_days": 6, "tour_first_stop_day": 2, "tour_last_stop_day": 5,
                         "tour_stop_days": 3}])
    stops = await _stops(pool, A, B)
    assert pool.tour_reads == [["src-x"]]
    for s in stops:
        assert (s["tour_days"], s["tour_first_stop_day"], s["tour_last_stop_day"], s["tour_stop_days"]) == (6, 2, 5, 3)


async def test_aa1439_an_unknown_tour_gives_no_facts_and_an_empty_answer_reads_nothing():
    pool = _Pool([_row(A, "Morning market", None)])
    (stop,) = await _stops(pool, A)
    assert all(stop[k] is None for k in tour_days.FACT_KEYS)
    empty = _Pool([])
    assert await _stops(empty, A) == [] and empty.tour_reads == []


async def test_aa1347_a_stop_carries_its_point_for_the_share_map_but_never_a_hidden_one():
    """AA-1347: the share view draws the stops on a static map; a place CIS hides (suspect) gives no point (AA-997)."""
    pool = _Pool([_row(A, "Morning market", None), {**_row(B, "Old town walk", None), "geo_status": "suspect"}])
    shown, hidden = await _stops(pool, A, B)
    assert (shown["lat"], shown["lng"], shown["located_by"]) == (18.5, 102.5, "geoapify")
    assert (hidden["lat"], hidden["lng"], hidden["located_by"]) == (None, None, None)
    assert hidden["name"] == "Old town walk" and "geo_status" not in shown and "geo_status" not in hidden
