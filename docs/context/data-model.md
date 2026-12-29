# Data model: event-sourced trips

> Detail page of [CONTEXT.md](../../CONTEXT.md): the event-sourced trip model, its tables and the migrations behind it.
> Moved from CONTEXT.md on 15/12/2026 (AA-1353), unchanged except that relative links now start from this
> folder; edit it here and keep CONTEXT.md short.

### Data model — event-sourced trips

- A trip is stored as an **append-only event stream** rather than a single mutable row. Each user
  action (add destination, reorder day, remove stop) is an event; the current trip state is the
  fold over its events. This gives a natural history/undo and makes concurrent edits reconcilable.
- **Saved stops AA no longer serves (AA-986 L6, root ADR 0015 decision 5).** The trip's components are read from
  `catalog.v_tour_component` (live tours only), so a pinned component of a retired or paused tour is not found. It is
  **not** dropped: it stays in the event fold, `GET /trip/{id}` lists it in `unavailable_stops` (`available: false`,
  `reason` = `retired` | `paused` | `stop_removed` (tour served, stop gone) | `not_served`, `reason_detail` = the CIS
  lifecycle reason) and marks each served stop `available: true`; the map, legs, coverage, suggestions and narration
  keep using the served stops only. Reasons come from `catalog.v_tour` + the tombstone `catalog.v_tour_retired`
  (`backend/assembly/availability.py`, each read in a savepoint; unreadable → `not_served`, one
  `tour_availability_unreadable` log line). To name such a stop after it left the catalog, the `trip_drafts`
  projection stores per stop its name, tour key, tour day, place and point, and carries an unavailable stop over
  (`available: false`) on every rewrite. The planner shows a banner and the stops greyed with a Remove button
  (`TripPanel`, `lib/availability.ts`); a restored tour comes back as a normal stop. The hand-off still goes, with
  the flag (contract `inquiry.submitted` v1.3).
- **Taste vector**: a per-traveler preference signal built from their interactions, combined with
  **geographic** proximity to drive suggestions ("you liked X, and Y is nearby and similar").
  Since AA-590 (PR #46) "suggest next place" re-ranks by 0.6 taste (pgvector) + 0.4 distance to
  the trip's last stop (absolute km, ramp 150-1500 km) in `backend/assembly/suggestions.py`;
  with no anchor stop it falls back to taste order only. Since AA-674 (step 2) the candidates are
  **route-constrained**: what real tours do next from the trip's last stop. That means the
  components of the days after any tour stop (`catalog.v_tour_stop`) within 150 km of it (same place, or a transfer to
  another tour), up to that tour's next stop elsewhere. The response carries `mode`
  (`route` | `taste`) and each suggestion a `tour_count`. When no tour passes near the last stop,
  it falls back to taste within the trip's countries.
- **Planner on AA routes (AA-674, Jira PR-11)**:
  - The trip panel starts with a route planner: "Heading to" + days → proposals from real AA
    tours (`/browse/routes`), previewed on the map. "Start with this route" pins them
    (`POST /trip/{id}/apply-route`).
  - **Trip length range (AA-1223, CIS 516)**: the days a traveller can ask for are the CIS settings
    `tripplanner.planner.days_min` / `days_max` (default 2 / 30; bounds 1-7 / 14-60, so min < max). The browse Lambda
    checks `/browse/routes` against them and serves them at `GET /browse/planner-settings` (`{days_min, days_max,
    advisor_demo, plan_chat, shared_trip}`, 60 s cache; AA-1347 added the shared trip page's wording; AA-1186 added the plain planner's chat switch; AA-1264 added the hand-off switch, read by the planner pages through
    `getPlannerSettings`); the pages read that on the server (`frontend/lib/catalog.ts` `getDayRange`, catalog ISR) and the home
    search, the route finder and `/plan?days=` use it (`frontend/lib/dayRange.ts`; default 2-30 when unreadable). A
    days field keeps the raw text while typing and is checked on blur / submit; a value brought inside the range
    says so ("Choose 2–30 days"). Tour pages put the tour's own length in the link; the planner brings it in range.
  - A coverage block shows the AA tours the trip is built from (`/trip/{id}/coverage`: legs,
    transfers, gaps with a reason).
  - Each day card lists "Activities here" (`/trip/{id}/stops/{dest}/activities`); checking one
    pins its component.
  - **AA add-ons per day** (AA-1152, S285 advisory PR-29 T6; `backend/assembly/day_addons.py`,
    `frontend/components/DayAddons.tsx`, BFF `app/api/trip/addons/route.ts`): each day card lists the optional
    activities AA sells at the day's places (Booking's `booking.v_place_addons`, contract `supply.place_addons.v1`
    1.1 with `title`, bk-070): the place the traveller sleeps first (the overnight place of the day's AA tour day,
    `catalog.v_tour_day_route`, else the day's last stop), then the places visited, each add-on once a day, at most
    12. `GET /trip/{id}/addons`; `POST` picks one (trip event `add_addon`, tp-037: day, `sv:` id and AA's name, checked
    against the day's places, never a price) and `DELETE /trip/{id}/addons/{day}/{sv id}` unpicks it (`remove_addon`).
    The picks go with the lead (`lead.submitted.v1` 1.2 `day_plan[].addons`; such a lead says version "1.2", every
    other one "1.0"; the e-mail lists them as "Add-on:" lines). The view absent, not granted or without `title`
    (before bk-068 / bk-070) = no add-on, never an error. AA-1223: an offer whose title follows the Dev test-data
    naming rule ("SYNTHETIC …", "E2E …", the word synthetic; `backend/shared/synthetic.py`, the same rule CIS 516
    applies to catalog tours in `catalog._live_tour`) is never listed, so never picked.
  - Days can be added (extra night, free day, extra day at the end; events `add_day` /
    `remove_day`, migration 006) and are shown as the traveller's additions, not part of a tour.
- **Map extras (AA-589, PR #46)**: arrival/departure gateways are drawn on the map (airport
  marker + dashed arc to the first/last stop) and shown in the trip panel ("Getting there" / "Heading home"), and
  hovering a country in the country picker previews its highlight (custom listbox — a native `<option>` does not
  fire hover events). AA-1223: each itinerary stop carries its place's own country (`country`, `country_iso2` from
  CIS `catalog.v_destination`, added to `backend/assembly/events.py` COMPONENTS_SQL); the gateway is the nearest
  airport of `COUNTRY_GATEWAY` (`frontend/lib/types.ts`) **in that country** and the countries count uses the stops'
  own countries (`frontend/lib/gateways.ts`). A country with no listed gateway shows no "Getting there" (never a
  gateway abroad: a trip starting in Hue was told to fly into Siem Reap); a stop without a country (an older Lambda)
  keeps the nearest-airport guess. Vietnam lists Hanoi, Ho Chi Minh City, Da Nang, Hue and Nha Trang.
- Schema ownership: everything under `tripplanner.*` is owned by this repo's migrations
  (ecosystem rules: `AA-Ecosys/docs/database/schema-ownership.md`). Every migration registers itself
  in `shared.schema_versions` with the `tp-NNN` key (from tp-007, which also backfills tp-001..006
  for objects that exist) and is applied through AA-CIS-Infra **DB Migrate** from an identical copy
  in `db/migrations/tripplanner/`.
  CIS content (places included) is read only through the `catalog.*` views; never migrate or
  mutate another owner's schema from this repo.
- DB roles (X1, AA-852): **from tp-013 (applied in the X1 S8 train; until that apply the RDS master
  `aa_cis_admin` still owns everything)** the schema and every object in it are owned by the NOLOGIN role
  **`tp_owner`** (created by the Infra role bootstrap `rl-001`), not by the RDS master. The Lambdas log in
  as **`tripplanner`** (runtime, DML only, name kept), which gets its rights from default privileges
  `FOR ROLE tp_owner IN SCHEMA tripplanner` (tables DML, sequences USAGE/SELECT). From tp-013's apply
  DB Migrate runs every later file as `tp_owner` (it reads the live schema owner and `SET ROLE`s to it),
  so a new file creates objects owned by `tp_owner` with no `OWNER TO`, writes `ALTER DEFAULT PRIVILEGES
  FOR ROLE tp_owner IN SCHEMA tripplanner`, never switches roles or grants role memberships itself and
  never creates roles or extensions (those live in Infra `db/migrations/roles/`). CI job "Migrations"
  enforces this: `migrations/tests/migration_lint.py` (TripPlanner rules), the AA-CIS-Infra
  `db/run_migration.py --inspect` lint at a pinned commit (`test_infra_runner.py`) and a replay of
  tp-001…013 on PostgreSQL 15 + pgvector (`test_tp013_pg.py`; `test_tp015_pg.py` continues it with tp-014/015 as
  `tp_owner`, `test_tp016_pg.py` with tp-016, `test_tp017_pg.py` / `test_tp018_pg.py` / `test_tp019_pg.py` / `test_tp022_pg.py` with tp-017 / tp-018 / tp-019 / tp-022, `test_tp025_pg.py` with tp-025: tenant_id and the shadow RLS policies, checked as the logged-in runtime role; `test_tp028_pg.py` with tp-026 … tp-028: FORCE row-level security and the enforcing policies, as the runtime role, the owner and cis_app). `test_replay_twice_pg.py` (AA-849) applies every file twice: the second run must not error and
  must change nothing, and the registered `tp-NNN` keys must equal the files, so **every new file must be
  safe to run again** (a file whose objects a later file dropped — tp-003, tp-004, tp-013 after the tp-018 drop, tp-025 after tp-028 replaced its shadow policies — is
  listed in `SUPERSEDED_BY_DROP` with the dropping file, and must still fail or change the state when re-run) (`IF NOT EXISTS`, `CREATE OR REPLACE`, `ON CONFLICT (version) DO NOTHING`, no
  unguarded seed rows). Nothing in that job may be skipped (`--fail-on-skip`). Undoing tp-013 is the prepared Infra
  `roles/` file (branch `feat/x1-s7-tp013-undo`) run as the master, never a `tripplanner/` file.
- **Column tags (data standards DM-6.1, tp-016, AA-877).** A column holding personal data carries
  `COMMENT 'pii:<class>; <free text>'` (`contact`, `name`, `address`, `profile`, `online_id`, `free_text`, `travel`,
  `payment`; further classes named later as `also pii:<class>`), credentials and their hashes
  `conf:credential; …`. tp-016 tagged `customers.name` / `phone` / `email`, `outbox.payload`,
  `v_inquiry_outbox.payload`, `trip_drafts.itinerary` / `date_start` / `date_end`, `trip_events.payload` and restated
  the tp-011 `sessions.guest_token*` comments in the standard form. A new column holding such data ships its tag **in
  the same migration file** that creates it (COMMENT replaces the whole comment; a view rebuilt with DROP + CREATE must
  restate its tags). `migrations/tests/test_tp016_pg.py` fails on an untagged column named like personal data that is
  not on its allowlist; the schema reference section *Personal and confidential data tags (DM-6.1)* (AA-CIS-Infra
  `db/gen_schema_reference.py`, the authority) is the column inventory of the RoPA (AA-Ecosys `docs/legal/register.md`).
- **Only CIS writes content** (root ADR 0002, 01/10/2026). This repo writes only `tripplanner.*`
  user state (sessions, drafts, customers, trip events) and `shared.llm_call_log`.
  **The place pipeline (itinerary places, geocoding, tour graph) is CIS's** (root ADR 0007,
  AA-712: CIS job kinds `place_extract` / `place_geocode` / `place_graph`, schema `geo`). Since
  slice 6a this repo has **no place writers**; since **AA-712 X4** it has **no reader of anything of CIS but
  the catalog views** (plus the gateway ledger INSERT): the `PLACES_SOURCE=legacy|cis` switch and every legacy
  reader of the frozen tripplanner place tables (`itinerary_components`, `tour_day`, `tour_stop`, `tour_graph_*`,
  `tour_leg`, `tour_junction`), `shared.destinations`, `gold_aa_internal.published_tours` (and its AA-tenant GUC)
  are gone, tp-018 drops the frozen tables and CIS 270 revokes the `tripplanner` grants on the CIS objects they
  used. The guard `backend/tests/test_extraction_ops.py` fails if a backend SQL string names any schema-qualified
  object outside `catalog.*`, the gateway ledger `shared.llm_call_log` and the live `tripplanner` tables (sessions,
  customers, trip_events, trip_drafts, outbox, narration_cache, component_id_map, traveller_accounts, job,
  ai_rate_counter, ai_spend_month), or writes place data. (AA-1027 E5: `shared.llm_role_config`, `shared.llm_model_catalog` and
  `tripplanner.llm_spend_daily` left the allowlist.)
  The **browse** readers (tiles, countries, by-country, destination detail, search, routes, tour-route, shapes)
  read the CIS catalog views of CIS migration 228 and later (`catalog.v_tour_component`, `v_tour_stop`,
  `v_tour_leg`, `v_tour_junction`, `v_destination`, contract `catalog.graph.v1.2`; keyed by catalog
  `source_id`, live tours only, no AA tenant needed). The **assembly** readers (AA-847 slice 6c) too:
  `events._current_components` / `current_itinerary`, suggestions (taste, route candidates over
  `catalog.v_graph_node` / `v_tour_stop` / `v_tour_component`, the fallback top-k), coverage (options + tour names
  from `catalog.v_tour`), activities, apply-route, add-day and the narration day texts (`catalog.v_tour.itinerary_text`).
  Browse search and the suggestion fallback rank through `backend/shared/vector_topk.py` (`source=CIS`, the
  default): the HNSW top-k scans `catalog.v_component_embedding` (CIS 253, not a security_barrier view,
  `tripplanner` only; `hnsw.iterative_scan` on pgvector ≥ 0.8; the same rows as `v_tour_component` — live tours on
  usable places, never a suspect or merged one — so nothing is checked after the scan), the exact fallback
  `catalog.v_tour_component`. Through the index the ranking is recall-bounded, not identical to the exact one: when
  a pass misses a destination's best component, that destination is ranked by its next-best one (it moves down; the
  component count is always exact). `backend/tests/test_vector_topk_pg.py` bounds the recall on every index build,
  never the order inside the top 10 (S308). **Component ids across the flip** (22/10/2026, AA-847): the views serve stable uuid5
  component ids; drafts from before the flip hold ids of the dropped `itinerary_components`.
  `tripplanner.component_id_map` (tp-017; filled once, right before the flip, by AA-CIS-Infra
  `db/scripts/aa847_component_id_map_fill.py`) maps an old id to its catalog id and stays after tp-018; every
  assembly reader, and the browse Lambda's `/browse/stops` (AA-1428: the ids of a shared link), resolves the ids it is
  given through `backend/shared/component_ids.py` first. **Ids a CIS
  rebuild drops** (AA-990, CIS 285): CIS writes a redirect for every component id a place rebuild could not keep
  (`catalog.v_component_redirect`, component → the component of the same place); `component_ids.id_map` follows the
  chain across both sources (the id map first at each hop, then the CIS redirect; ≤ 5 hops, cycle-safe), so a saved
  pin survives later rewrites; an unreadable view (before 285, after its rollback) degrades to the id map alone with
  one `component_redirect_unreadable` log line. Added days resolve their `after_component_id` the same way. The map
  stays insert-only (tp-017); the one-time AA-CIS-Infra
  `aa990_component_id_backfill.py` only INSERTs (pins dropped before CIS 285). The hand-off legs
  use the narration's day check (`master_content.guarded_days`, TP #86): a tour day whose AA text does not name the
  stop moves to the nearest day that does. There is no rollback to the frozen tables after tp-018.
- **Map attribution and precision (ADR 0007, AA-847)**: wherever a Geoapify-located point is shown (planner map,
  static maps on tour / country pages, the destination popup) the page shows "Powered by Geoapify" (link) and
  "© OpenStreetMap contributors" (`components/GeocodeAttribution.tsx`, `lib/types.ts GEOCODE_ATTRIBUTION`). A place
  with `precision = 'area'` (the model's point) is drawn as a translucent area on the planner map and a grey pin on
  static maps, never as an exact pin (only `point`, or a legacy row, is an exact pin: `lib/lines.ts isExactPin`).
- **Line places (slice 6d, AA-847, owner decision S246: drawn, never a pin, a circle or hidden)**: a destination with
  `precision = 'line'` (river, road, trail; CIS 256) leaves the clustered point source for the unclustered
  `destination-lines` source (white casing; water blue, roads ink solid, trails / approximate routes ink dashed;
  the name along the line; a 14 px invisible hit line opens the same popup). Tiles select by bbox and carry no
  geometry; `GET /browse/shapes?ids=&level=lo|mid` (`backend/browse/shapes.py`, `catalog.v_destination_shape`) serves
  it by id (`lo` below zoom 7), cached per id in the client. On the trip map a line is never a waypoint: the day's
  stretch (`segment` on the component) is a gold **`feature` leg** that replaces the road / flight leg between the
  same two stops (no Directions request; joins only for an end > 2 km away), a line with no geometry yet is a dashed
  "approximate route" between the day's stops (`lib/lines.ts planTrip`, `lib/mapbox.ts fetchTripLegs`). List: a
  line glyph and "A → B · ≈ n km". Static maps: `path` overlays (≤ 3 lines, ≤ 60 vertices, `lib/staticMap.ts`).
  Kill switch `NEXT_PUBLIC_MAP_LINES_PROVISIONAL` (⚠️ underscore name, set by hand) draws every line provisional.
- Photos (AA-708, 01/10/2026): AA marketing photos are synced and matched by CIS (`photo_sync`,
  `shared.place_photo`). This repo reads them only through the catalog views (`catalog.v_tour_photo`,
  `v_destination_photo`, `v_destination.cover_image_url`, set by CIS from the photo matched to a place on the
  tour's own itinerary). Image URL = CIS public API base + view `path` + `?size=large|small`. Cover matching runs
  in CIS after its place build (`geo.*`) — see `docs/ecosystem-architecture.md` §4.5.

#### Tenancy (R5, AA-1038)

Root ADR 0019 d10. Slice 1 (tp-025, the "shadow" phase) gave the trip state an owning tenant; the FORCE slice (tp-028,
S276) makes the database enforce it: a connection without a tenant context sees and writes no tenant row.

- **Tables.** `tripplanner.sessions`, `trip_drafts`, `trip_events` and `outbox` have `tenant_id uuid NOT NULL`
  (tp-025), a soft key to `shared.tenants.tenant_id` (no FK: `shared` is CIS's). Every row written before tp-025 was
  backfilled to the demo tenant `00000000-0000-0000-0000-000000000002` (slug `aa-tripplanner`, kind `demo`).
  Not tenant-scoped, on purpose: `narration_cache` and `ai_rate_counter` (hash keys, no tenant column),
  `ai_spend_month` (tp-029: the planning chat's month sums per scope `app` | `tenant:<uuid>`; the app sum is read
  across tenants, no traveller data), `customers`
  and `traveller_accounts` (frozen since R0, retired later), `job` (system queue) and `component_id_map` (global
  catalog ids).
- **Column default** (tp-028) `NULLIF(current_setting('app.tenant_id', true), '')::uuid`: an INSERT without
  `tenant_id` takes the bound tenant; with none bound it fails (the row fails the policy's WITH CHECK, and the column
  is NOT NULL). The demo fallback of tp-025 is gone. The code's INSERTs name no `tenant_id`.
- **Policies (tp-028).** Row security is ENABLED and FORCED on the four tables, with three permissive policies each:
  - `<table>_tenant` FOR ALL TO `tripplanner`: `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`
    for reads and writes. No context (unset or `''`) = no row; a row naming another tenant fails WITH CHECK; a
    context that is not a uuid fails the statement, it never widens access.
  - `<table>_system` FOR ALL TO `tripplanner`, `tp_owner`: every row while the GUC `app.tenant_scope` is `'system'`
    (nothing else spelled like it). Only the jobs Lambda opens it (below); a later tp- file that rewrites rows as the
    owner opens it with `set_config('app.tenant_scope', 'system', true)` first, else its UPDATE reaches no row.
  - `<table>_owner_read` FOR SELECT TO `tp_owner`: every row when the session binds no tenant, the bound tenant's rows
    when it does. FORCE puts the owner under row security, so this is what the owner-owned views read through:
    `v_ops_traffic_daily`, `v_ops_data_totals`, `v_ops_pin_components`, `v_ops_inquiry_keys` (granted to `cis_app`,
    which binds no TripPlanner tenant) keep every row. The runtime role holds SELECT on them too (the tp_owner default
    privileges); they carry counts and keys, no traveller data.
  - `v_inquiry_outbox` (retired inquiry view, no consumer since tp-027) is a `security_invoker` view since tp-028: the
    caller's own policies apply through it, so it is no way around `outbox_tenant`.
- **Binding (assembly Lambda).** `backend/shared/tenant.py`: `bound(conn, tenant_id)` runs
  `SELECT set_config('app.tenant_id', $1, false)` right after the pooled connection is acquired, before `route()`,
  and `RESET app.tenant_id` in a `finally`, also when `route()` raises (`handler.serve`, `handler.serve_m2m` and
  `local_server.py` the same way). Session level, not `SET LOCAL`, because the handler mostly runs in autocommit on
  one pooled connection; asyncpg's `RESET ALL` on release is a second safety. An unbind that fails terminates the
  connection (log line `tenant_unbind_failed`) instead of returning it to the pool. The bare path's tenant is
  `config.DEFAULT_TENANT_ID` (the demo constant; env override `TP_DEFAULT_TENANT_ID`, validated as a uuid at import,
  so a bad value fails the cold start and a non-uuid is never bound). Each request logs one line `tenant_context`
  `{tenant_id, source}` (no request values). `backend/tests/test_aa1038_force_rls.py` fails when a connection in
  `backend/assembly/` is acquired without `tenant.bound` in the same `async with`.
- **Jobs path (system scope).** The jobs Lambda (same login role `tripplanner`) binds no tenant. The kinds that
  touch a tenant table, such as `tp_retention_outbox_redact`, `tp_lead_deliver` and `tp_retention_trips`, open `tenant.system_scope(conn, op=KIND)`
  for their run (`SELECT set_config('app.tenant_scope', 'system', false)`, `RESET app.tenant_scope` in a `finally`; a
  reset that fails terminates the connection, log `tenant_scope_reset_failed`); each logs `tenant_context`
  `{tenant_id: null, source: "system", scope: "system", op}`. `test_aa1038_force_rls.py` fails when any module outside
  `backend/jobs/` opens the scope, when `app.tenant_scope` is spelled outside `shared/tenant.py`, or when a job module
  that names a tenant table acquires a connection without it. The queue (`tripplanner.job`) and the rate-counter
  purge read tables without row-level security. The browse Lambda reads no tenant table (guarded too).
- **Order of the FORCE slice.** The code (jobs system scope) works under tp-025 too, so it deploys first; tp-028 is
  applied after. Applied before that code is live, the two job kinds would see no outbox row (nothing redacted, no
  error) until it deploys.
- **Tests.** `backend/tests/test_aa1038_tenant.py` (bind order, unbind on error, invalid id runs no SQL, the system
  scope's set / reset / discard), `backend/tests/test_tenant_rls_pg.py` (on the tp-028 replay, as `tripplanner`: a
  demo trip is 200 under the demo tenant and 404 under a forged one, no context sees no row, the outbox redaction and
  the lead expiry reach every tenant through the system scope), `test_aa1038_tenant_site_pg.py` and
  `test_aa1038_leads_pg.py` (the slice 2 and 3 paths, also on the tp-028 replay), `migrations/tests/test_tp028_pg.py`
  (the policies as the runtime role, the owner and cis_app). The nightly DB Isolation Probe of AA-CIS-Infra checks
  the four tables through `tripplanner`'s own login (cell `tenant.tripplanner_isolation`, expected from tp-028).

#### An agency's own domain (R8, AA-1090)

- **Which tenant.** A request whose Host is not ours (`lib/tenantHost.ts` `isOwnHost`: the public host of
  `NEXT_PUBLIC_SITE_URL`, localhost, an IP literal or a one-label name stay on the old path) is resolved by
  `proxy.ts` through `GET /browse/tenant-host/{host}` (`backend/browse/tenant_site.py` `lookup_host`): the CIS view
  `catalog.v_tenant_tripplanner_v1` appends `custom_domains` (CIS 429, contract `tenant.entitlements.v1` 1.8), the
  ACTIVE custom hosts the CIS job `tripplanner_custom_domain` attached to our agency CloudFront distribution. Only a served
  tenant's host answers; an unknown host, an unserved tenant and a deploy before CIS 429 (42703) are a plain 404 page
  (`no-store`, never AA's site); a lookup error is a 503 page, never cached. Per-instance cache as for the slug (60 s,
  30 s for a miss).
- **Paths on the agency's domain** (`tenantHostPath`), real pages only: `/` -> `/{slug}`, `/plan` and `/plan/shared`
  -> `/{slug}/plan...`, `/tours/{tour}` (one segment) -> `/{slug}/tours/{tour}` (internal rewrites, so the tenant's
  branding, tours, lead route and guest cookie are those of `/{slug}`), AA-1115 `/privacy` -> `/{slug}/privacy` and
  `/terms` -> `/{slug}/terms` (the agency's own legal pages, never AA's); the same pages under `/{slug}` (our path)
  keep working; the BFF and static files pass. Anything else (AA's own catalogue pages, the retired `/sign-in` and
  `/trips`, another tenant's `/{slug}`, an unknown sub-path such as `/plan/x` or `/tours/a/b`) is the proxy's plain
  404 there. The proxy's matcher is now every path but the build chunks; on our own host it still acts
  only on the old paths (`actsOn`).
- **Edge.** Agency domains are aliases of a TripPlanner AGENCY distribution of their own (the public host keeps its own
  distribution and certificate). AA-CIS-Infra routes every alias of both distributions to this service with a site
  header (not the Host) and scopes the three WAF rules the same way, so the rate limits and the Challenge carry
  over to every agency domain. The cookie (`__Host-tp_guest`) and the WAF token are per host.

#### The /{slug} path (R5 slice 2, AA-1038)

- **Which tenant.** `app/[tenant]/plan/page.tsx` (and `app/[tenant]/page.tsx`, a redirect to `/{slug}/plan`) resolves
  the slug on the server through the browse Lambda: `GET /browse/tenant/{slug}` (`backend/browse/tenant_site.py`)
  reads the CIS contract view `catalog.v_tenant_tripplanner_v1` (CIS 379, contract `tenant.entitlements.v1` 1.4,
  SELECT to `tripplanner`) and answers only a **served** tenant (in service and `tp.hosted` live): tenant id, slug,
  trading name, kind, launcher, the BO-8 badge flag, theme (kit token -> `#rrggbb`, filtered again here), locale and `plan_chat`
  (AA-1186: whether this agency's planner offers the planning chat, `backend/shared/plan_chat_switch.py`)
  and, since `tenant.entitlements.v1` 1.16 (AA-1486), the agency's `intro` (plain text) and `logo` (`path`, `width`,
  `height`; a path of any other form is dropped, here and in `lib/tenantSite.ts`). While the view lacks those columns
  (42703) the read runs once more without them (log `tenant_brand_columns_absent`).
  Unknown, add-on-less, suspended and badly shaped slugs are the same 404 (no shared cache; the BFF keeps a per-
  instance cache of 60 s, 30 s for a miss, `lib/tenantSite.ts`). Until CIS 379 is applied the view is absent (42P01 /
  42501): every slug is a 404 (log `tenant_view_unreadable`), the bare paths are unaffected. Any other read error is a
  503 `no-store` (log `tenant_lookup_failed`), never cached by the BFF, and the `/{slug}` pages show a retryable error
  (`app/[tenant]/error.tsx`), not the 404 page. Static routes (`/plan`, `/tours`, `/destinations` …) win over the
  dynamic segment, so those names are **reserved** (`lib/tenantSlug.ts` `RESERVED_TENANT_SLUGS`: every top-level folder
  of `app/` and `public/`, pinned by a test) and never looked up; CIS slug creation should refuse them (follow-up).
- **The planner names its tenant, the BFF signs it.** `PlannerApp` sets the page's slug once
  (`lib/plannerTenant.ts`): every `/api/trip` call carries `x-tp-tenant-slug`, and the guest ids live under
  `aa-tripplanner:ids:<slug>` (the bare `/plan` keeps `aa-tripplanner:ids`), so one agency's trip is never sent to
  another's planner. The BFF (`lib/tenantProxy.ts`) resolves the slug and sends the assembly Lambda a fresh **tenant
  assertion** `x-tp-tenant: v1.<payload>.<sig>` (claims `exp`, `iat`, `slug`, `tid`, life 120 s), HMAC-SHA256 with a key
  derived from key material (`HMAC(material, "aa-tripplanner tenant assertion v1")`, `lib/tenantAssertion.ts` and
  `backend/shared/tenant_assertion.py`, pinned equal by shared vectors; both sides strip surrounding whitespace).
  **AA-1092 (S278 audit M19): the material is a dedicated secret, `tripplanner/<env>/tenant-assertion-key`**, JSON
  `{current, previous, previous_until, edge_derived_until}` (epoch seconds), filled and rotated by AA-CIS-Infra
  `tools/identity/tripplanner_assertion_key.py`, never by Terraform. The BFF signs with `current` (web task env
  `TP_TENANT_ASSERTION_KEY`; unset or `REPLACE_ME` = the edge key, the cut-over fallback; shorter than 32 = 503). The
  Lambdas (both, one role) read the secret by name (cached 10 min; a signature miss re-reads it once, at most every
  30 s per container, so a key the container has not seen yet verifies at once) and accept `current`, `previous` until
  `previous_until`, and the edge-derived key only until `edge_derived_until` or while the secret has no value yet; a
  grace longer than 7 days is ignored; a malformed secret fails closed (503). A non-current key in use logs
  `tenant_assertion_key_used {key}`. (Before AA-1092 the material was the edge key.) A slug that
  does not resolve is a 404 `unknown_tenant` from the BFF, a lookup that is down a 503 `tenant_lookup_unavailable`; no
  slug header = no assertion = the default (demo) tenant, exactly as in slice 1. (The account calls that carried the
  tenant too, sign-in claim and My Trips, are retired with the traveller sign-in, AA-1115.)
- **The Lambda trusts only the signature.** `assembly/handler.py` `tenant_assertion_answer` runs before any
  connection or SQL: a forged, altered, expired (or `exp - iat` over 300 s, or `iat` more than 30 s ahead) assertion is
  401 `tenant_assertion_invalid`, no bind; when no key can be read (AA-1092 above), 503 `tenant_assertion_unavailable`. Log
  line `tenant_assertion_refused {reason}` (never the value). A valid one binds its `tid` with source `assertion`
  (`tenant_context` line). The browse Lambda binds nothing (it reads catalog views only).
- **What a tenant sees of the catalogue.** AA master rows only, whatever is bound: the tour views read
  `catalog._live_tour`, whose WHERE keeps the AA master tenant (decided in the 379 view contract). The agency's own
  tours come from `catalog.v_tenant_tour_v1` (CIS 404, contract `catalog.tenant_tour.v1`, AA-1094): one row per live
  AA tour with a version publishable on the agency's site (approved by it, its own edit, or AI text whose QA passed) with the served text; AA liveness wins.
  `backend/browse/tenant_tours.py` serves `GET /browse/tenant/{slug}/tours` (the planner's list on `/{slug}/plan`,
  `source: "tenant"`) and `GET /browse/tenant/{slug}/tours/{tour}` (the page `app/[tenant]/tours/[tour]`), both after
  the served-slug lookup. Only the AA-hosted tenant `aa-tripplanner` lists the AA catalogue (`source: "aa"`) and keeps
  linking to the AA tour pages; it has no tenant tour page. The rule keys on its fixed tenant id
  (`config.is_aa_hosted`: `DEMO_TENANT_ID`, which CIS 379 seeds and guards, or the bare path's `DEFAULT_TENANT_ID`),
  never on `kind`: synthetic agencies are kind `demo` too and list their own adopted tours (none adopted = an empty
  list, never the AA catalogue). The same predicate exempts AA's own planner from the tenant AI budget and the agency
  lead route (`tenant_budget.exempt`). Before CIS 404 is applied (42P01 / 42501) an agency lists no tour.
  No AA price on an agency's page (the agency is the merchant of record, ADR 0019 b5). AA-1152 (S285 B2 option C, b5 as
  amended): the agency's OWN "from" price per traveller, as its CRM computed and published it
  (`PUT /trip/m2m/v1/tenants/{id}/planner/prices`, contract `tripplanner.agency_prices.v1`, scope
  `tripplanner.leads/manage`; `tripplanner.agency_prices`, tp-036; `backend/shared/agency_prices.py`: the newest
  `computed_at` wins, an older list is 409 `stale`), shows on its tour page and on its day cards' add-ons, with
  "Indicative price; your final price is in <agency>'s quote"; nothing when the agency switched prices off, published
  none or its list is older than the setting `tripplanner.prices.agency_stale_hours` (CIS 476, default 6 h: a CRM
  that stopped publishing never leaves old prices up), never on AA's own planner. Never in a cached answer: the tour
  page (cached 30 min) reads it on each view through the no-store `GET /api/trip/agency-price` ->
  `GET /trip/agency-price` (assembly Lambda, `day_addons.tour_price`; `components/site/AgencyFromPrice.tsx`), the day
  cards through `/api/trip/addons` (no-store); the browse Lambda carries no agency price.
  TripPlanner never sees AA's B2B price, the markup or a supplier.
- **The route finder of an agency's planner (AA-1130, S283 audit T1).** On `/{slug}/plan` the route finder's reads
  name the tenant (`tenant=<slug>` on `GET /browse/countries`, `/browse/routes`, `/browse/tour-route`; BFF and client
  in `frontend/lib/routeFinder.ts`). The browse Lambda narrows them to the tours the agency sells
  (`tenant_tours.served_scope`: its rows of `catalog.v_tenant_tour_v1`): routes and chains only over those source ids
  (`routes.SINGLE_SCOPED_SQL` / `CHAIN_SCOPED_SQL`), each segment named with the agency's own title, the countries
  those of its tours, a tour route only for a tour it sells (its "not on the map" fallback keeps no AA day title). An
  agency that sells no tour gets no proposal and its planner hides the finder; an unknown slug is 404, a read that
  cannot answer 503, never the unscoped AA list. AA's planner and the AA-hosted demo tenant are not narrowed. Every
  country carries `tour_count` (live catalogue tours, or the agency's), and "Heading to" lists only countries with a
  tour; on AA's planner the map's country filter keeps every country with experiences. The trip's coverage still
  reads AA's graph (the per-tenant graph of ADR 0019 S278 is later). The planning chat keeps to the same scope
  (AA-1485, [ai-bedrock.md](ai-bedrock.md), "Planning chat").
- **The countries of an agency's planner (AA-1343).** On `/{slug}/plan` the country list, the map tiles, the country
  view and free-text search hold only the countries of the agency's own published tours
  (`tenant_tours.sold_countries_of`, `lower(country) = ANY(...)` in the SQL; `tenant=<slug>` on `GET /browse/tiles/...`,
  `/browse/destinations/by-country`, `/browse/search`), and so do the trip's destination suggestions (assembly Lambda,
  the tenant of the signed assertion). The list of countries is kept 60 s per container, because one map view asks for up
  to 16 tiles. An unknown slug is 404, an unreadable read 503, an agency without tours an empty answer: never AA's
  catalogue. One destination read by its id is not narrowed (a tour may cross a border), nor are stops and shapes.
- **The first screen (AA-1343).** `/{slug}/plan` with no trip open and nothing asked in the address opens on the agency:
  name, mark and its tours as cards (`components/AgencyStart.tsx`, decided in `lib/agencyStart.ts`), in the server's
  HTML from the cached tour list. The agency's own "from" prices follow in one no-store read
  (`GET /trip/agency-price?source_ids=a,b`). A link with a tour, days, a trip to open, a sold country or `?view=map`
  opens the planner; a country it does not sell shows the start page with a line that says so; an agency without tours
  shows the request form. The AA-hosted tenant and `/plan` have no start page.
- **Brand on the agency's pages only (AA-1094, S278 audit M21).** `/{slug}/plan` and `/{slug}/tours/{tour}` carry
  the agency's bar (`components/Header.tsx` `agency`: its trading name, linking to its planner, no Adventure Asia
  logo, an AI pill without the AA name, no account link) and its brand-token block; the planner's list links to the
  agency's tour pages, never to AA's `/tours/{slug}`. `PlannerApp` clears the tab's tenant (`lib/plannerTenant.ts`)
  when it unmounts, so an AA page reached without a document load carries no agency. AA's own pages keep AA's brand.
  No page offers "Sign in" or "My trips" (d11: travellers are guests; the pages are retired, AA-1115). AA-1130: the
  agency bar also carries the agency's Privacy and Terms links, so every /{slug} page keeps them in view, and the
  agency tour page has its "Make it yours" call to action under the facts and a legal line at its end. AA-1344 (S306):
  the agency tour page renders the AA tour page's own body (`components/site/TourBody.tsx`, through
  `components/site/AgencyTourView.tsx`; `TourDetailView.tsx` keeps AA's parts around the same body): gallery, valid
  facts `<dl>`, the day-by-day timeline from the agency's "Day N" blocks (`lib/tenantTours.ts` `itineraryDays`, other
  text collapsed under "Full itinerary"), the sticky "Make it yours" card with the agency's from-price or "Price on
  request", and a sticky "Trip actions" bar on a phone. `TourBody` holds no Adventure Asia word or motif (the brand
  guard walks its imports).
- **Agency-only brand on every /{slug} page (AA-1115, S282 audit 6.3).** `app/[tenant]/layout.tsx` replaces every
  brand-bearing key of the root layout's metadata (title default and template `%s · <agency>`, description,
  og:site_name; `lib/brand.ts` `tenantMetadata`), so a tab title or link preview never names Adventure Asia (a slug
  that does not resolve gets a neutral title). The words the planner's shared components show (narration badge, the
  catalogue AI label, "built from N tours", the next-stops caption, the AA form's consent, the BO-8 badge) come from
  `lib/brand.ts` `brandCopy(agency)` through `components/BrandContext.tsx`, which `PlannerApp` provides for an
  agency's planner (AA's own planner and the AA-hosted demo tenant keep the default, AA's). Messages both sites share
  (AI paused, route finder, tour list, retired stops, chat intro, the demo notice, the preview line) are worded
  without a brand. The planner's legal links (lead form, AI notices) go to the agency's own draft pages
  `/{slug}/privacy` and `/{slug}/terms` (`lib/legal.ts` `legalPaths`; `components/AgencyLegalPage.tsx`: the agency
  is the controller of the trips sent to it; the AA-hosted demo tenant is redirected to AA's pages). The share view
  carries the agency bar; a page under /{slug} that is not found is a plain kit state (`components/TenantNotFound.tsx`,
  the not-found files of `app/[tenant]/` and the always-404 catch-all `app/[tenant]/[...rest]`), not AA's 404 (only
  an unknown bare `/{slug}` keeps it). Guard: `lib/agencyBrand.test.ts` walks the imports of every `app/[tenant]`
  file (and the root layout): only `lib/brand.ts` may spell the brand or show "AA" as a word, only an allow-listed
  file may use AA's own words, `brandCopy(name)` and `tenantMetadata` never return it, every /{slug} page that can be
  a 404 has the agency 404. Next renders the root `app/not-found.tsx` into the RSC payload of every page, an agency's
  included, so AA's 404 sits behind a client boundary (`components/site/AaNotFound.tsx`, its body
  `AaNotFoundPage.tsx` loaded with `next/dynamic` only when shown): the root 404's server part names no brand
  (agencyBrand test), and CI runs `frontend/scripts/check-agency-render.mjs` after the build (`next start` against a
  fake browse API with one invented agency: its pages on our host and on its own domain carry no "Adventure Asia" /
  "AA AI"; AA's own pages and the prerendered AA 404 still do). Backend twin: `backend/tests/test_aa1115_traveller_text_brand.py` (no string literal of
  `backend/assembly` / `backend/browse` names the brand unless allow-listed with the reason no traveller sees it). The one exception is the BO-8 badge when the agency switched it on.
- **Language of an agency's pages (AA-1115).** One root layout renders `<html lang="en">` (AA's pages stay static);
  the /{slug} layout marks its content with the tenant locale (`en` | `vi`, CIS site settings) on a `display:
  contents` wrapper, sets `<html lang>` before paint with an inline script (`lib/tenantLang.ts`) and keeps it on a
  client-side navigation (`components/TenantLang.tsx`, which gives `en` back on unmount). The planner's EN / VI
  notices read `<html lang>`. AA-1160: the planner's own words follow the locale too: `app/[tenant]/plan/page.tsx`
  passes `lang` to `PlannerApp`, which provides it (`components/PlannerLang.tsx`, a context so the server render already
  speaks the agency's language) to every planner component; the words are the kit-typed catalogues of
  `lib/planner.messages.ts` (`defineMessages`, EN + VI, `lib/plannerI18n.test.ts`), the agency's brand words
  (`lib/brand.ts brandCopy(name, lang)`) and legal link labels (`legalPaths(slug, lang)`). The lead form sends the
  planner's language as `traveller.locale`. Data text (tour titles, place names, AI narration, activity kinds and leg
  labels of `lib/placeIcon.ts` / `lib/mapbox.ts`) stays as served. The bare `/plan` stays English.
- **Isolation.** Under tenant A's assertion only A's sessions and trips are visible (tp-028 policy `<table>_tenant`):
  another tenant's trip is the same 404 as an unknown one and a mutation is 401 with no write
  (`backend/tests/test_aa1038_tenant_site_pg.py`, two synthetic agencies). A NEW session of tenant B that writes to
  tenant A's trip id passes the token check and sees no draft, so the trip_drafts upsert meets A's hidden row and RLS
  refuses it (42501): `events.append_event` raises `TripOfAnotherTenant`, the write rolls back and `serve()` answers the
  same 403 `forbidden` as a trip owned by another session (S290; never a 500). The bare path binds the demo tenant, so it
  sees demo rows only; a connection with no tenant bound sees no row (FORCE slice, tp-028).
- **Not in this slice.** The tenant brand, `lead.submitted.v1` and the per-tenant AI caps came with slice 3
  (below); FORCE RLS (tp-028) and the ECS + CloudFront hosting move came after it. The launcher (AA-1115, entitlement
  `tp.launcher`) is a snippet the agency copies from its Add-ons page in AA-Partner: one link that opens its planner
  (its own domain's `/plan`, else `/{slug}/plan`) in a new tab; nothing changes here (no iframe, CSP unchanged).

#### Leads, brand and the per-tenant AI cap (R5 slice 3, AA-1038)

Root ADR 0019 d11 (+ the S272 amendment); contract `lead.submitted.v1` (root `docs/contracts/lead.submitted.v1.openapi.yaml`,
vendored as JSON Schema in `backend/tests/contracts/lead.submitted.v1.json`); notes
`docs/implementation-notes/AA-1038-r5-slice3.md`.

- **Send to advisor on an agency planner** (`/{slug}/plan`, a verified tenant assertion, never the bare path or the AA
  demo tenant, which keep the demo notice / 410 `b2b_only`): `assembly/handler.py _send_lead` + `assembly/leads.py`.
  The form (`components/LeadForm.tsx`, `lib/leadForm.ts`; AA-1344: visible labels, an error text under each field that
  needs a look with `aria-invalid` / `aria-describedby`, a refused send announces the count and focuses the first one)
  sends `lead` = name, e-mail, optional phone, party, optional
  start date / budget band / message, contact consent (required) and marketing consent. The Lambda validates it (422
  `consent_required` / `invalid_lead` + field codes), reads the tenant's route from `catalog.v_tenant_tripplanner_v1`
  (CIS 390: `lead_channel` crm / webhook / email / none; AA-1160, CIS 474: crm only while the CRM listed the tenant
  within the beacon window, the liveness of its CRM agency (the CRM lists only an agency it can serve), else the
  agency's own `fallback_channel` webhook / email with its target, with none the 503 below, `leads.load_route`; the
  CRM's own pull keeps crm while the add-on is live, `load_route(crm_pull=True)`) and
  refuses BEFORE storing when it could not deliver (409
  `lead_route_missing`, 503 `lead_route_unavailable` before CIS 390, 503 `lead_channel_unavailable` while the CRM
  pull is not switched on (`TP_LEAD_CRM_PULL_ENABLED`, default off) or the CRM has not listed THIS tenant within
  `TP_LEAD_CRM_PULL_FRESH_S` (600 s; the list call is the tenant's beacon, kept in `ai_rate_counter` scope `crm_pull`),
  without a webhook key or an e-mail sender, or when the webhook URL is not https or its host does not resolve (2 s
  bound, `TP_LEAD_WEBHOOK_RESOLVE_TIMEOUT_S`) to public addresses only: `leads.webhook_target_problem`). Also before
  storing: the web ACL's rate rule and Challenge on `POST /api/trip/send` (AA-1038; a challenged send never reaches
  the app and the form shows `bot_check_failed`'s "reload the page" line), then per guest session and per traveller IP limits (`ratelimit` scopes `send` / `send_ip`, 5 and
  20 an hour, 429 `rate_limited`) and a per-tenant cap of leads in 24 hours (`TP_LEAD_TENANT_DAILY_CAP`, 200, 429
  `lead_cap_reached`; counted in the send transaction after `pg_advisory_xact_lock(hashtext('tp_lead_cap:' ||
  tenant_id))`, so concurrent sends of one tenant never pass it). A phone needs `+` and the country code (contract
  `Traveller.phone`, E.164). A name needs at least one letter or digit after NFKD (`leads.has_name_token`: the CRM
  files the traveller by the name's tokens; `-`, `...` or an emoji only is 422 `invalid_lead` on `name`). Name, e-mail
  and phone follow one rule in the form, the Lambda and the CRM (control characters out, NFC, trimmed, the e-mail
  lower-cased before it is checked, code-point length, the name token, the patterns), pinned by the shared vectors `backend/tests/contracts/lead.submitted.v1.traveller-rules.json`. Then, in one transaction with the trip's `sent` event (a double click answers the same
  hand-off), one `tripplanner.outbox` row (event `lead.submitted`, `delivery_channel`, tp-026). The guest stays a guest:
  no `customers` row. Never in a lead: the guest session or token, an access token, an IP, a user agent or a price.
- **Delivery.** crm: the CRM pulls `GET /trip/m2m/v1/tenants/{id}/leads` and acknowledges `POST
  .../leads/{lead_id}/ack` (`serve_m2m`): an aa-m2m bearer token of the CRM client with scope
  `tripplanner.leads/deliver` (`shared/m2m_auth.py`, Dev issuer and client are code constants with an env override)
  replaces the edge key on these routes only, checked before any SQL; the connection binds the path's tenant (source
  `m2m`), and only a tenant whose route is crm now is served (404 `tenant_not_on_crm`: the CRM client is a platform
  credential). An ack never changes a final state (delivered, rejected; an expired lead keeps its expiry unless the
  CRM stored it). Only a public address is ever posted to (`leads.public_address_check`, checked again at each
  POST). webhook: one signed POST right after the commit (`X-AA-Signature: t=<unix s>,v1=<hex HMAC-SHA256(key,
  "<t>." + body)>`, key per tenant = HMAC-SHA256(master, "aa-tripplanner lead webhook v1:" + tenant id), master from
  `TP_LEAD_WEBHOOK_KEY` or Secrets Manager `tripplanner/<env>/lead-webhook-key`; AA-1139: the key has a version,
  tp-035 `tripplanner.lead_webhook_key`, no row = version 0 = that key, version n >= 1 adds `":" + n` to the message;
  an unreadable version sends nothing, `webhook_key_unavailable`). email: one SES e-mail from
  `TP_LEAD_EMAIL_FROM` under the agency's trading name as the sender's display name (AA-1116, `leads.sender_address`:
  control characters out, MIME encoded when not ASCII), Reply-To the traveller. Delivered = payload redacted at once
  (ids only). The live proof of the webhook and e-mail channels on a synthetic agency (signature, Reply-To, sender
  name) is the root `tools/uat/tp-lead-proof.cjs` (root runbook `docs/ops/runbooks/pilot-rehearsal.md` step 6b).
- **The agency app's module** (AA-1139, contract `lead.submitted.v1` 1.1 tag `planner`,
  `backend/assembly/planner_admin.py`; notes `docs/implementation-notes/AA-1139.md`): `/trip/m2m/v1/tenants/{id}/planner/`
  `leads` (the newest leads, ids / times / channel / status pending | retrying | delivered | rejected | expired /
  tries / last error code, and this UTC month's counts; never a traveller field), `usage` (this month's AI sessions
  against `ai_sessions_monthly`, the leads of the last 24 hours against the lead cap setting), `webhook-key` (version
  and time, never the key) and `POST webhook-key/rotate` (`{"actor": "crm-member:<uuid>"}`, or `"studio-member:<uuid>"` for the Content
  studio owner of an agency without the CRM add-on: the next version and its
  key, shown once; 503 `webhook_key_unavailable` without a master secret, nothing written). An M2M token of the CRM
  client with its own scope `tripplanner.leads/manage` (the pull's `deliver` token reaches none of them), checked
  before any SQL; the connection binds the path's tenant; a tenant CIS does not list is 404 `unknown_tenant`. The
  caller is the AA-Partner CRM API, which checks the person's agency role first.
- **Hold window.** Jobs Lambda kind `tp_lead_deliver` (daily, 3 attempts): FIRST, batch after batch (500 rows per
  transaction, 90 s budget, a failing batch tried again at once), every pending lead older than
  `TP_LEAD_HOLD_DAYS` (clamped 3..7) minus two tick intervals and a 1 h margin (`leads.hold_cutoff`, 4 d 23 h at 7
  days) is redacted with `delivery_error = 'expired'`, so under the real schedule a lead is redacted at the latest 7
  days after it was written even when the tick that picks it fails (the re-queued job runs at the next daily tick;
  two failed ticks in a row are the residual risk, each one loud); then the leads the CRM rejected since the last tick
  are counted; then (AA-1160) the pending CRM leads of a tenant whose route is no longer crm because the CRM holds no
  agency for it move once to its webhook / e-mail fallback (one guarded UPDATE of `delivery_channel`, counted in the
  job result `reroute` and logged `lead_rerouted`, ids only); then one retry per pending webhook / e-mail lead within a 120 s budget, with a breaker per tenant and
  per channel; a webhook URL on a non-public address is a route defect (`route_defect`, not retried). An expiry, a
  rejected lead, a route defect or rows left after the budget mark the job `attention` and the daily tick fails
  loudly. It
  skips before tp-026. The jobs role needs the webhook key and SES send in the same Infra apply as the assembly role
  (a deploy prerequisite of those channels).
- **Brand.** `app/[tenant]/plan/page.tsx` renders the tenant theme through the kit core brand-token layer
  (`ui/core/brandTheme.ts`, synced from CIS, root ADR 0016 amendment): one `<style>` over the accent family of `--aa-*`,
  contrast-checked; the trip panel names the agency and shows "Powered by Adventure Asia" only when `tp.branding` is on
  (BO-8, off by default). AA-1160: every `/{slug}` page renders `lib/tenantBrand.ts plannerBrandCss(theme)`: the kit's
  block for the theme with the accent tokens the agency did not set derived from its accent (tint, soft, border, a deep
  shade darkened until it reads at 4.5:1), the dark theme's accent family derived the same way, and the band accent
  `--tp-band-accent` (the "Trip Planner" label, the AI chip's ring) lightened until it reads on the navy band, and the
  map's trip colours `--tp-map-fill` / `--tp-map-line` / `--tp-map-label` (`lib/mapAccent.ts`: Mapbox paint reads no
  CSS variable, so `MapView` reads them from `<body>` when the map loads and paints the country highlight, the route,
  the featured legs and their labels; AA's gold without them), so no kit gold is left under an agency theme
  (`lib/tenantBrand.test.ts`, `lib/mapAccent.test.ts`). Follow-up: the derivation belongs in the kit core
  brand layer (CIS canonical) so every app gets it.
- **Per-tenant AI cap** (`shared/tenant_budget.py`): `llm_gateway.budget_status` checks, after the app caps, the
  tenant's month spend against its resolved `ai.budget_usd_monthly` from `catalog.v_tenant_ai_budget_v1` (CIS 390,
  cached 30 s per tenant, this container's calls charged on top). A reached budget is a cap (`ai_budget_exhausted`,
  keyword search); no budget key, no row, the view missing or a read error pause AI for that tenant only (fail closed).
  The bare path / demo tenant has no tenant budget. Every ledger row now carries the request's tenant
  (`tenant.current()`), so CIS Tenant 360 › Cost and the tenant's budget count planner AI. The browse Lambda checks the
  same assertion on search (`/api/browse/search` sends `x-tp-tenant-slug`; the BFF signs it as on `/api/trip`).
  **AA-1116 (option B, CIS 438, contract 1.9):** the stop share is CIS's, never a literal 100 %: the view appends
  `alert_pct` / `approval_pct` / `hard_stop` (the tenant's AI budget row, else the CIS settings
  `cis.billing.ai_*_default`, 80 / 100 / on). With the hard stop on (or a 0 USD budget) AI stops at `approval_pct` of the
  budget; with it off the budget only alerts, as CIS's own jobs (the daily app caps still apply); one
  `tenant_ai_budget_alert` line per container, tenant and month at `alert_pct`; a NULL stop share fails closed.
- **AI sessions quota** (AA-1116, S282 decision 10, `shared/tenant_sessions.py`, tp-032 `tripplanner.ai_session_month`):
  an AI session is a planner session with at least one AI call in a UTC month, counted once per month on its first AI
  call (narration, planning chat; search has no session and is not counted). The quota is
  `catalog.v_tenant_tripplanner_v1.ai_sessions_monthly` (CIS 438, the tenant's resolved `tp.ai_sessions`; NULL = no
  limit, still counted). A counted session continues past the quota; a new one at the quota is refused (narration basic
  with `ai_budget_exhausted`, chat `paused` / `budget`); the quota or the count unreadable stops new sessions only (fail
  closed). Count and insert run under a per-tenant advisory lock. The bare path / demo tenant is exempt.
