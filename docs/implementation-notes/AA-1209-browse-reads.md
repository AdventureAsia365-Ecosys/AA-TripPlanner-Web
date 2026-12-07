# AA-1209 — browse reads over the 300 ms objective (C4.3 W50)

Refs AA-1209 (epic "act on what we measure"). Source: root `docs/audits/2026-12-07-S307-session/c43-w50/README.md`
(finding 1 and the C1.2a escalation) and its raw probe `probe-2026-12-07.txt`; previous week's
`docs/audits/2026-11-30-S299-session/c43-w49/README.md` (finding 2) and this repo's
`docs/implementation-notes/S299-browse-perf.md`. The tech lead approved the country-places cache as S300 capacity review
decision D3 (root `docs/audits/2026-12-01-S300-capacity-review/README.md`).

| Statement (role `tripplanner`) | W50 calls | Mean | p95 (mean + 2 sd) | Max | Buffers / call | Rows / call |
|---|---:|---:|---:|---:|---:|---:|
| `COUNTRY_PLACES_SQL` (country page places), second consecutive miss | 93 | 285.2 ms | ~795 ms | 1,527 ms | ~45,700 | ~1,100 |
| `STOPS_SQL` (planner trip panel, share view), first miss | 11 | 472.5 ms | ~587 ms | 556 ms | ~228,000 | ~10 |

## Decisions

- **Stops: the destination key reaches `v_destination` (the #312 pattern).** `catalog.v_destination` is a
  `security_barrier` view (CIS 256 / 279) whose rows carry a LATERAL photo summary. The AA-1041 statement filtered the
  components inside `v_tour_component` (a pushable `component_id = ANY($1)`) but joined `v_destination` on
  `d.destination_id = c.destination_id`: a join condition cannot enter a subquery the planner keeps whole, so every
  destination's photo summary was built (Dev ~8,200 destinations) to keep about ten. The S307 statement reads the
  components once (`WITH c AS MATERIALIZED`) and adds `d.destination_id = ANY (ARRAY(SELECT k.destination_id FROM c
  k))`: an uncorrelated sub-select is an InitPlan, its result a parameter known before the view runs, and `uuid =
  ANY` is leakproof, so the filter goes through the barrier to `destinations_pkey` and the photo LATERAL runs once per
  found destination. The added condition is implied by the join, so the rows are the same (parity test).
- **Stops also run through `fetch_place_read`** (custom plan, JIT off, both `SET LOCAL` in the read's own
  transaction), as the W50 review proposed and as every other place read does: the old plan cost was far above
  `jit_above_cost`; the new one is small, and a custom plan keeps the row estimates for the actual id list.
- **One statement, not two round trips** (as S299): same snapshot, one `pg_stat_statements` entry, the handler and
  the fake pools keep one call.
- **Country places: a per-country cache in the Lambda, keyed on a free change marker** (D3). The marker is a digest
  of the country's listed tours as the page's own tour read (`TOUR_CARDS_SQL`, run just before) returns them:
  `(tour_id, updated_at, text_updated_at, published_at)` of each, order-free. No extra query.
  - The W50 escalation named `TEXT_UPDATED_AT_SQL` as "the catalog's change marker the Lambda already reads". It is
    not one: it is a once-per-process `pg_attribute` probe of whether the column exists. CIS exposes no catalog
    version view (no catalog view in the 06/12 schema dump carries a catalog-wide version or change time; a max over
    `v_destination.updated_at` would rebuild every destination's photo summary, the very cost the stops fix removes).
    The tour rows the page already reads are the cheapest marker that exists.
  - What it sees: publish (new id in the set), supersede (new `tour_id`), retire / pause (id leaves the set), restore
    (id comes back), Master text edit (`text_updated_at`, `updated_at`), photo change (`updated_at`; a harmless
    extra miss). These are the CIS lifecycle events the AA-987 purge reacts to, so the purge's refetch is a miss and
    reads the view again: the S299 objection to a Lambda cache (it would serve a retired tour after the purge) does
    not apply to a cache keyed this way.
  - What it cannot see: a change that moves no tour row (a new place-pipeline link, a destination renamed,
    re-geocoded, hidden or merged, atoms re-extracted after a rewrite). For those a time bound, `TTL_S` = 1,800 s: the
    pages' ISR window (frontend `CATALOG_REVALIDATE_S`), the bound the escalation proposed ("for at most the page's
    CDN TTL").
  - Bounded size: `MAX_COUNTRIES` = 32, least recently used dropped first (Dev lists ~15 countries; an entry is ~1,100
    small asyncpg records, well under 1 MB).
- **Both bounds are `# technical-constant:`, not admin settings.** They bound a per-container read cache, like the
  repo's other container caches (settings 25 s, app profile 20 s, embedding space 60 s, tenant lookups 60 s), which
  are all marked engineering constants. Making the TTL editable would need a CIS seed row (CIS migration 527 was
  reserved for this lane only if truly needed) plus a `SETTINGS` entry; not done. If the tech lead wants a no-deploy
  off switch, it is that one migration plus a `settings.get` in `place_cache.country_places`.
- **No query-side change to `COUNTRY_PLACES_SQL`.** Same reasoning as S299: the statement is already a pushable
  `tour_id = ANY($1)` with a custom plan and JIT off; its cost is the per-place work inside CIS's `v_tour_place` (day
  text, atoms, four LATERALs), and the page needs every place of every listed tour (counts, activities, fallback
  covers, filter facets since AA-1342), so it cannot read fewer rows. The structural fix (a CIS-maintained per-tour
  place read model) stays the escalation's item 2 for the December capacity review. The measurement script prints
  the plan so that review sees where the buffers go.
- **No CIS migration** (number 527 unused): the stops fix and the cache are TripPlanner-only.

## Changed

- `backend/browse/stops.py`: `STOPS_SQL` rewritten as above (same columns, same order); `stops()` reads through
  `catalog.fetch_place_read`.
- `backend/browse/place_cache.py` (new): `marker()`, `country_places()` (hit / miss / stale counters in `stats()`),
  `reset()`.
- `backend/browse/catalog.py`: `destination_page` takes its place rows from `place_cache.country_places(cslug,
  marker(rows), <the same fetch_place_read call>)`. `COUNTRY_PLACES_SQL` itself is unchanged.
- Tests:
  - `backend/tests/test_s307_place_cache.py` (offline): hit (one read, byte-identical answer, equal to a cold read),
    invalidation (edited `updated_at` / `text_updated_at` / `published_at`, retired, superseded and new tours), TTL
    expiry, one entry per country, LRU bound and recency, a failed read keeps nothing, callers get their own list, the
    marker ignores order and sees each field, both bounds marked.
  - `backend/tests/test_aa1041_stops.py`: the fake pool supports the transaction; the read runs as BEGIN, the two SET
    LOCALs, the statement, END; the statement's shape.
  - `backend/tests/test_s307_browse_reads_pg.py` (new, `--pg-dsn`): over the security_barrier stand-in views of
    `test_places_source_pg.py` (CIS 258 / 256 bodies, FORCE RLS, owner and reader roles) with 2,500 extra destinations
    with photos and the Dev `place_photo_destination_idx`: parity of the AA-1041 and S307 statements on 18 id sets
    (live, stale, hidden components, suspect / merged destinations, unknown ids, duplicates, empty); plan (the old
    statement visits `place_photo` for every destination, the new one at most once per found destination, with an
    `id = ANY` index condition on `destinations` and under 1/20 of the buffers); the endpoint's JSON equals the one
    built from the old rows, and the session settings are back to defaults after the read.
  - `backend/tests/conftest.py`: an autouse fixture empties the cache around every test.
- `.github/workflows/ci.yml`: the new PG module joins the "Catalog-view SQL on PostgreSQL 15" step and its PASSED check.
- `CONTEXT.md`: the stops read and the country page place cache.

## Measured (local, PostgreSQL 16 stand-in, before Dev)

Stops, 10 component ids, ~2,700 destinations of which ~2,000 with two photos, custom plan, JIT off, 40 timed calls:

| Statement | Mean | p95 | Max | Buffers (EXPLAIN) | Rows |
|---|---:|---:|---:|---:|---:|
| AA-1041 | 6.27 ms | 7.46 ms | 8.39 ms | 7,327 | 10 |
| S307 | 0.57 ms | 0.70 ms | 0.85 ms | 103 | 10 |

The old cost grows with the number of destinations (Dev has ~3× the stand-in's and heavier rows: ~228,000 buffers,
472 ms); the new one with the number of ids asked (≤ 50). Expected on Dev: a few hundred buffers and single-digit
milliseconds per call.

## Tradeoffs

- The cache serves place-pipeline and destination edits up to 30 minutes late on top of the ISR window (worst case
  ~60 minutes from the edit to the page for such a change, tour lifecycle changes unaffected). Accepted by D3; a
  shorter TTL would mostly miss at the page's traffic (one ISR refresh per frontend task and country per 30 minutes).
- The per-statement p95 the weekly review measures for `COUNTRY_PLACES_SQL` stays near today's on a miss (the
  statement is unchanged); what drops is the number of calls and the page's DB time. The escalation said so; if the
  tech lead prefers to judge browse by request DB time (Performance Insights by `db.application.name`, C1.1b), that
  goes into C1.2.
- Process-local: each warm Lambda container holds its own copy; a cold container reads once per country. No shared
  cache (no new AWS service, 0 USD).

## Should know

- `pg_stat_statements` gets a NEW entry for the stops read (new text, new query id); the W50 entry stops growing.
  W51 should judge on the new entry. `COUNTRY_PLACES_SQL` keeps its entry; its calls per week should fall.
- Response shapes are unchanged (same SELECT lists; parity and byte-identical tests).
- Order of `COUNTRY_PLACES_SQL` rows: the statement has no ORDER BY, so row order was already the plan's; a hit
  repeats the first read's order. Every consumer groups or sorts.
- No AWS call or DB access was made in this lane. Measurement script for the orchestrator (read-only, prints plans,
  timings, buffer and row counts only): root `.tmp-session/S307/perf-tp/measure_browse_reads.py`.
