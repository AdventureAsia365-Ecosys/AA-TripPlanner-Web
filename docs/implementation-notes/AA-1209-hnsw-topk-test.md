# AA-1209 — the HNSW top-k test bounds recall, not order (main CI red 07/12/2026)

Refs AA-1209 (epic "act on what we measure": `main` must not stay red). Main CI run 47730422502 (push of #351),
job "Migrations (lint, PG 15 replay)", step "Catalog-view SQL on PostgreSQL 15 + pgvector":
`tests/test_vector_topk_pg.py::test_search_through_the_hnsw_index_keeps_the_top_destinations` failed with
`assert 0.018400398205077773 <= 0.01` (filter `season=4`, top-k pass k=200). #351 did not touch the search; the test
was flaky before (S257 #187, S305 merge queue #338, lesson log line "Test top-k qua chỉ mục HNSW…").

## Decisions

- **Root cause: the bound measured an unbounded quantity.** The AA-995 bound said: at every rank of the top 10, the
  destination found through the index is at most 0.01 (cosine distance) worse than the exact answer's destination at
  that rank. The usual HNSW miss is one component: a pass does not return a destination's *best* component, so the
  destination is ranked by its next-best one and moves down the list. Everything between its true and its new place
  moves up one rank, so the "excess" at those ranks is the gap between neighbours, and at the destination's own new
  rank it is the gap between its best and next-best component. Nothing bounds those gaps (fixture: up to ~0.02).
  Reproduced locally on the CI pair (PostgreSQL 15.20 + pgvector 0.8.7 from PGDG, incremental index build like the
  fixture): over 120 fresh builds x 12 index-served cases, 2 cases had excess > 0.005 (0.0068, 0.0125), **both with
  all 10 true top-10 destinations present**. The failing CI case is the same shape.
- **New bounds (all hold on every build measured, none on list order):**
  - same length, no duplicates, only destinations the filter allows;
  - `component_count` of every returned destination equals the exact count (deterministic: the count is a subquery
    over the exact view, never through the index);
  - at least 8 of the top 10 are true top-10 destinations (ties with the 10th count) — unchanged;
  - every destination of the top 10 is in the exact top 20 (new; replaces the distance bound as the "no garbage in
    the top 10" check);
  - at least 90 % of the 60 shared — unchanged.
  A broken index (arbitrary rows, wrong distances) fails these by far; a correct index never came close (see
  Tradeoffs for the measured distribution).
- **Not "raise ef_search in the test".** `ranked_destinations` sets `hnsw.ef_search` with `set_config(..., true)`
  per pass, which overrides a session or `SET LOCAL` value; adding a test-only override would test a configuration
  production does not run. An exhaustive HNSW search (ef ≥ rows, so the result is exact) needs ≤ 400 indexed rows for
  the k=200 pass; the fixture has 4,744 live components (the hub widening test needs 600 of them), and a tiny
  second fixture would only prove what `test_search_matches_the_full_scan_aggregate` already proves exactly.
- **Not "fix the seed".** pgvector draws node levels from PostgreSQL's per-backend PRNG
  (`pg_global_prng_state`, seeded at backend start); `setseed()` does not reach it. The graph cannot be made
  deterministic from SQL.
- **Production query: unchanged in this change.** Diagnosis on the synthetic fixture: the misses come from the
  k=200 pass at `ef_search` 400; the same pass at 1000 returned the exact top 10 in both bad cases (strict_order did
  not help; iterative scan off did not help). Whether real Cohere embeddings show the same misses is unknown: AA-712
  left "recall on real embeddings must be measured on Dev" open. A read-only probe, run on Dev by the orchestrator in S308 (results
  in the root session log), compares the production passes with ef_search 1000 on every pass, on real
  `geo.tour_place` embeddings and the same HNSW index (recall@10 histogram, overlap@60, top-10 order, latency
  p50/max). If it shows misses that ef 1000 removes at an acceptable latency, the
  follow-up is an admin setting for the first pass's `ef_search` (a CIS seed row + a reader here, lane L5 pattern; a
  CIS migration, so not in this lane).

## Changed

- `backend/tests/test_vector_topk_pg.py`: the HNSW test's bounds and its comment block (constants
  `HNSW_TOP_POOL`, `HNSW_MIN_OVERLAP` added, `HNSW_RANK_DISTANCE_TOLERANCE` removed); the fixture, the index, the
  other eight tests and production code untouched.
- `CONTEXT.md`: one sentence on what "through the index" means for the ranking (recall-bounded; a missed best
  component moves a destination down; counts exact).

## Tradeoffs

- The test no longer checks the order inside the top 10. That order is exactly what HNSW does not guarantee; a check
  on it can only be a tolerance on a gap the data decides. The set checks (hits, pool, overlap) are what a traveller
  sees as "the same places".
- Measured on the CI pair (PostgreSQL 15.20 + pgvector 0.8.7, local, the module's own fixture and search path, 150
  fresh incremental index builds x the 12 cases the index serves = 1,800 cases; country filters run exact-first and
  are excluded): the old rank-by-rank bound failed 3 times (~2 % of module runs with 12 cases each); the new bounds
  never. Top-10 hits: 10/10 in 1,795 cases, 9/10 in 5; the worst destination in the index's top 10 was the exact 11th;
  overlap of the 60: 60 (1,198), 59 (445), 58 (41), 57 (115), 56 (1). The bounds (8 hits, top 20, 54 of 60) leave
  room for two more misses than ever observed, and an index returning arbitrary rows fails all three.
- The module was then run 20 times in a row (all 9 tests, fresh template per run): 20/20 passed.

## Should know

- Local run (no sudo needed): download the PGDG debs `postgresql-15_15.20-1.pgdg24.04+1_amd64.deb` and
  `postgresql-15-pgvector_0.8.7-2.pgdg24.04+1_amd64.deb` from `apt.postgresql.org/pub/repos/apt/pool/main/p/…`,
  `dpkg-deb -x` both into one scratch dir, `initdb -U postgres -A trust`, start with `jit=off` (the extracted tree has
  no libLLVM, a JIT plan fails with "could not load library llvmjit.so") on a free port, then
  `PYTHONPATH=<repo> pytest tests/test_vector_topk_pg.py --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`
  from `backend/`.
