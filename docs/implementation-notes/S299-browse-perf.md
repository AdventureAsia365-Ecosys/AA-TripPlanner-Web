# S299 — browse reads over the 300 ms objective (C4.3 W49 finding 2)

Refs AA-838 (weekly DB review C4.3). Source: root `docs/audits/2026-11-30-S299-session/c43-w49/README.md`, finding 2.
Two TripPlanner statements, role `tripplanner`, all buffer hits (CPU time), first week visible:

| Statement | Calls | Mean | p95 (mean + 2 sd) | Max | Buffers / call |
|---|---:|---:|---:|---:|---:|
| `TOUR_BY_SLUG_SQL` (tour page) | 1,962 | 197.4 ms | ~392 ms | 764 ms | ~15,000 (1 row) |
| `COUNTRY_PLACES_SQL` (destination page places) | 68 | 287.5 ms | ~942 ms | 1,635 ms | ~38,000 (~900 rows) |

## Decisions

- **Tour page: resolve the key first, then read one row by `tour_id`.** `catalog.v_tour` is `security_barrier`; the slug
  is a value the view computes and the suffix test (`left(replace(source_id, '-', ''), 8)`) uses functions that are not
  leakproof, so neither filter can be pushed below the barrier. The S298 statement therefore built every column of
  every live tour (md5 `content_hash` over the whole Master text, the `duration_days` regexp, cover and photo count)
  and kept one row. The S299 statement keeps the same filter and tie rule in an InitPlan that reads only `tour_id`,
  `slug` and `source_id` (the planner drops the unused heavy columns; same shape as `SERVED_SLUGS_SQL`, 29.4 ms on Dev),
  then reads the full row with `t.tour_id = (InitPlan)`. uuid equality is leakproof, so the key goes through the
  barrier to `published_tours_tour_id_key` / `raw_tours_pkey` and into the tour partition of `shared.v_tour_photos`.
- **One statement, not two round trips or a cache.** Same snapshot (no window where the key resolves but the row has
  gone), one entry in `pg_stat_statements`, and the fake pool and every caller keep the `(slug, suffix)` call.
  A Lambda-side slug → key cache was rejected: AA-987 purges the frontend's catalog cache within a minute of a CIS
  lifecycle event and the purge refetches from this Lambda, so any Lambda cache longer than ~60 s would serve a
  retired / superseded tour after the purge.
- **Destination page places: no TripPlanner SQL change; a CIS proposal instead** (below). The statement is already a
  `tour_id = ANY($1)` read on the security_barrier view with a custom plan and JIT off (S257). Its cost is the per-row
  work inside CIS's `catalog.v_tour_place` (four LATERAL lookups per place, see CIS 432), which TripPlanner cannot
  change; the response needs every place of every listed tour (tour counts per destination, top activities, fallback
  covers), so it cannot read fewer rows either. A per-country Lambda cache was rejected for the AA-987 reason above:
  at ~11 calls a day (each a 30-min ISR miss), a cache short enough to respect the purge would almost never hit.
- **No migration.** Nothing here reads a TripPlanner-owned table; no index on a `tripplanner.*` table would help.

## Changed

- `backend/browse/catalog.py`: `TOUR_BY_SLUG_SQL` (and so `TOUR_BY_SLUG_SQL_PRE_359`, derived by replace) rewritten as
  above. Same columns, same order, same values; same call `(slug, source_id_suffix(slug))`.
- `backend/tests/test_s299_browse_reads_pg.py` (new, `--pg-dsn`): rebuilds `catalog.v_tour` from CIS's verbatim view
  bodies (273 `_live_tour`, 290 `v_tour_photos`, 359 `v_tour`) over stand-in base tables with the RDS indexes, FORCE
  RLS and policies, owned by a catalog_owner stand-in and read by a tripplanner stand-in.
  - parity: S298 vs S299 statement, row for row (all 27 columns) for every live tour's slug, an old slug sharing only
    the suffix, two live keys sharing a suffix (exact slug wins), non-live tours, no suffix, unknown, empty; also the
    `_PRE_359` twins;
  - plan: the S299 outer read of `published_tours` is an index scan returning ≤ 1 row (the key from the one InitPlan);
    the S298 statement reads every live tour.
- `.github/workflows/ci.yml`: the new module joins the "Catalog-view SQL on PostgreSQL 15" step (must report PASSED).

## Tradeoffs

- The InitPlan still scans every live tour once (the slug is computed). It is the narrow scan (~4,600 buffers locally,
  ~3,500 on Dev for the slug-only read) instead of the full one (~15,000). Going below that needs a stored, indexed
  slug in the CIS catalog model (proposal 2 below), not a TripPlanner change.
- Ties between two keys sharing a suffix with no exact slug match stay "one of them", as before (the S298 statement had
  no order among equal sort keys either). tour_id is unique in v_tour (published_tours.tour_id UNIQUE, raw_tours PK),
  so the outer read has no `ORDER BY ... LIMIT 1` (it would only restate that; dropped to keep `catalog.py` within
  its code-health line baseline, 875).

## Measured (local, PostgreSQL 16, Dev-like volume)

Stand-in of the test module at Dev scale: 990 raw tours → 891 live (Dev ~892 published / ~988 raw), 3,300 photos on 300
tours (Dev ~3,232), Master text of realistic size. 120 timed calls per statement over 40 slugs, prepared statement.

| Statement | JIT | Mean | p95 | Max | Buffers (EXPLAIN) |
|---|---|---:|---:|---:|---:|
| S298 | on | 112.4 ms | 119.9 ms | 122.1 ms | 20,337 (first call 241.8 ms incl. JIT compile) |
| S298 | off | 80.1 ms | 87.2 ms | 91.7 ms | 15,357 |
| S299 | on (not triggered: cost below `jit_above_cost`) | 7.2 ms | 8.9 ms | 11.6 ms | 6,641 |
| S299 | off | 7.3 ms | 7.9 ms | 8.9 ms | 4,591 |
| S299, `force_generic_plan` | off | 7.1 ms | — | 8.8 ms | — |

A second run with the final statement text (no outer ORDER BY / LIMIT; 908 live tours) gave the same picture: S298
87.5 ms (JIT off) / 113.6 ms (JIT on), S299 7.2–7.6 ms, 15,694 → 4,708 buffers.

Plan shape (S299): `InitPlan 1` = the narrow scan (4,581 of the 4,591 buffers); outer = `Index Scan using
published_tours_tour_id_key (tour_id = $1)` + `Index Scan using raw_tours_pkey (tour_id = $1)` + `place_photo_tour_idx
(tour_id = $1)` for cover and counts; the `duration_days` regexp runs once. Local S298 buffers (15,357) match Dev's
~15,000 per call, so the stand-in has Dev's shape. Dev's S298 mean (197 ms) is ~2.5× the local JIT-off figure; scaled,
**S299 on Dev should be ~15–25 ms per call** (bounded above by the slug-only read, 29.4 ms, plus Booking's keyed v_tour
lookup, 10.3 ms), well under the 300 ms objective. The JIT compile the S298 plan could trigger is gone too.

## Proposal for CIS (destination page places, `COUNTRY_PLACES_SQL`)

Not done here (CIS owns `catalog.*`). Ordered by cost:

1. **Measure first (read-only).** DB Migrate `mode=run-script`: as `tripplanner` (SET ROLE), `SET LOCAL jit = off;
   SET LOCAL plan_cache_mode = force_custom_plan;` then `EXPLAIN (ANALYZE, BUFFERS)` of `COUNTRY_PLACES_SQL` with the
   tour ids of the largest country (`SELECT tour_id FROM catalog.v_tour WHERE lower(country) = 'vietnam'`), to split
   the ~38,000 buffers between the per-tour part (day text, atoms, cards) and the four per-place LATERALs.
2. **v_tour_place: skip the work a row does not need, same rows** (CIS 432 recipe: md5 of every row before/after as
   catalog_owner):
   - the `legacy` LATERAL (name + country match on `shared.destinations`) runs for every place although `d` takes it
     only when neither the pipeline link nor the card's destination is usable: guard its subquery with a one-time
     filter (`WHERE NOT EXISTS (usable pipeline.destination_id or pc.destination_id)`, `OFFSET 0`), so it runs only
     for the places that fall through;
   - the `seg` LATERAL (`geo.graph_build` ⋈ `geo.tour_segment`) runs for every place although only a `line`
     destination has a stretch: add `d.geo_precision = 'line'` inside its WHERE (a one-time filter) after checking that
     no `geo.tour_segment` row points at a non-line destination (one count).
3. **Lasting fix: a stored place index.** `v_tour_place` rows change only when the catalogue, the place pipeline or a
   destination changes. A CIS-maintained table (refreshed by a job on those events, read by `v_tour_place` with the
   same columns) turns every reader into an index read. It would also cut the platform's largest statement: the
   unfiltered `aa_app_user` read of `catalog.v_tour_place` (W49 probe: 14,568 calls, 2,953 s, mean 202.7 ms, p95
   ~667 ms).

Same for the tour page, if the InitPlan's narrow scan ever matters: a stored, indexed `slug` (and suffix) in the CIS
catalog model would make the key lookup an index probe (CIS migration; TripPlanner's statement would not change).

## Should know

- Response shape is unchanged by construction (same SELECT list; parity test row for row). `tour_detail`, the 404 /
  410 path and the fake pool (`catalog_fixture.py`, dispatch by the statement constant) are untouched.
- The S298 text is kept verbatim in the test module as the reference; `TOUR_BY_SLUG_SQL_PRE_359` follows by replace.
- `pg_stat_statements` will show a NEW entry for the tour read (new text, new queryid); the W49 entry stops growing.
  W50 should judge on the new entry: expected mean ~15–25 ms, p95 well under 100 ms.
- `tests/test_catalog_reads_pg.py` (S257) is still not in the CI PG step; left as is (out of scope).
- Live steps for the orchestrator (no AWS call made in this lane): deploy the browse Lambda (`deploy-lambdas.yml`),
  time `GET /browse/catalog/tours/<slug>` and `GET /browse/catalog/destinations/<country>` a few times each, and next
  week's read-only DB Migrate `run-script` probe `db/scripts/aa838_capacity_probe.py` for the new entry.
