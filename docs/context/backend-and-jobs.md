# Backend Lambdas, jobs and guest identity

> Detail page of [CONTEXT.md](../../CONTEXT.md): the browse and assembly Lambdas, the jobs Lambda with `tripplanner.job` and the guest identity.
> Moved from CONTEXT.md on 15/12/2026 (AA-1353), unchanged except that relative links now start from this
> folder; edit it here and keep CONTEXT.md short.

### Backend — two Lambdas, split by statefulness on purpose

- **browse Lambda** — read-only, **stateless and cacheable**. Serves destination browsing and
  suggestion queries. Because it never mutates trip state, its responses can be cached at the
  edge/CDN layer without correctness risk. Keep new read-only endpoints here. Since AA-812 it
  also serves the public catalog under `/browse/catalog/*` (tours, tour by slug, countries,
  country page, sitemap), reading **only** the CIS catalog views (`catalog.v_*`, ADR 0001), and
  `/browse/tour-route` (one tour's whole route for "Customise this trip": the Tour Graph under the
  current or the linked tour_id, else built from the tour's catalog places onto planner experiences
  at those places, `match` = `tour_graph` | `places`; a Tour Graph route spans every tour day 1..N and either
  route must pin at least half of its days (`tour_days` / `pinned_days` in the proposal, AA-990 F2), else the graph
  gives way to a places route that pins more, else a 404 that carries the tour's title and day list —
  the `/api/browse` BFF hands that 404 to the browser as a 200 `{ "match": "none", "tour": … }`,
  `frontend/lib/tourRoute.ts`, AA-837, so an expected "no planner route" logs no console error).
  Map tiles (`/browse/tiles/{lat}_{lng}[_{size}]`) are fixed-grid cells of 1–90 degrees; the map
  (`frontend/lib/tileLoader.ts`) picks the finest grid that covers the view in ≤ 16 cells, caches
  them, runs ≤ 4 requests at a time and has a request budget (AA-812 hotfix). Its one model
  call is the embedding for free-text search (`/browse/search`; the response is no-store, the query
  embedding is cached in the container and a failed embed falls back to keyword ranking, AA-856).
  AA-1200: a destination whose best similarity (1 - cosine distance) is below the CIS setting
  `tripplanner.search.min_similarity` (CIS 511, default 0.35, 0 = no floor; `…_vi`, default 0.30, when the planner's
  language is Vietnamese: the planner sends `lang`, the BFF passes only `vi`) is dropped; nothing left answers
  `match: "none"` and the planner shows an empty state (the words stay in the box, activity chips, "Search all
  countries" when a country is picked). Each empty search prints one `search_no_match` line (filters, word count,
  best score; never the query text) as a content-gap signal.
  `/browse/stops?ids=<component uuid>,…` (≤ 50, AA-1041) serves the planner's stops by id with their place photo
  (`catalog.v_tour_component` joined to `catalog.v_destination`, its finished `cover_url_*`, AA-1480), no point,
  CDN-cacheable: the trip panel's photos and icons and the share view read it. The asked ids are first resolved as in
  a saved trip (`component_ids.id_map`, AA-1428) and each stop answers under the id that was asked for, so a shared
  link made before a CIS rebuild keeps its stops, order and days. Since S307 (AA-1209) the found
  components' destination ids reach the security_barrier `v_destination` as `= ANY (InitPlan)`, so it builds only
  those destinations (before: every destination's photo summary per call), with a custom plan and no JIT
  (`fetch_place_read`, like the other place reads).
  **Country page place cache (S307, AA-1209, S300 capacity decision D3):** the country page's one
  `catalog.v_tour_place` read (`COUNTRY_PLACES_SQL`, the slowest browse statement: its cost is inside the CIS view)
  is kept per country in the Lambda process (`backend/browse/place_cache.py`): reused while the country's listed tours
  (`tour_id`, `updated_at`, `text_updated_at`, `published_at` from the page's own tour read, no extra query) are
  unchanged, for at most 30 minutes (the pages' ISR window; covers place-pipeline and destination edits, which move no
  tour row), at most 32 countries (least recently used dropped). A CIS lifecycle event changes the tour set, so the
  AA-987 purge's refetch reads the view again.
- **assembly Lambda** — **stateful**, owns all trip mutations, and is the only side that calls
  **Claude**. Building/AI-narrating a trip is a write that also incurs model cost, so it is
  deliberately isolated from the cacheable read path. Keep anything that writes trip state or
  calls a text model here.
- **Operator-only direct invokes of the assembly Lambda** (`handler._handle` → `redteam.direct_op`): an event with
  no `requestContext` (so never an API Gateway request) and the key `extraction` (AA-675, every op answers 410) or
  `redteam` (AA-1166 follow-up, `backend/assembly/redteam.py`: the capped AI red-team of the planning chat, dev / test
  / local only). `{"redteam": {}}` is a dry run (readiness, per-case bound, no model call, no write);
  `{"redteam": {"apply": true, "stop_usd": <cap>}}` runs invented adversarial chat turns (English and, since AA-1186,
  Vietnamese injection cases plus two privacy cases: one the personal-data screen refuses, `layer` scrub at 0 USD, one
  it redacts) through `plan_chat.run_turn`
  on the chat's own route relabelled to the stage `adhoc_aa1166_redteam_tp`, one ledger row per attempt, and answers
  the verdicts plus a report between `=== REPORT BEGIN ===` / `=== REPORT END ===`; cases left when the 60 s Lambda
  runs short are listed in `remaining` for the next invoke (the budget counts the stage's spend of the day).
  Since AA-1280 also `failover_drill` (`backend/assembly/failover_drill.py`, dev / test / local only): the LLM failover
  drill of the planning chat's route. Dry by default (the probe model, its hops in the order `deployment_plan` tries
  them now, one step per hop, the bound); `{"failover_drill": {"apply": true, "stop_usd": <cap>, "calls": 1..5}}`
  sends tiny probe requests on the stage `adhoc_aa1280_drill_tp`, step k with the connections of hops 0..k-1 marked
  off in the request's own copy of the route (nothing shared is switched, nothing to restore), one ledger row per
  attempt, a verdict per request (pass / refused / moved / fail; `refused` = the expected hop refused, even when a
  later hop then answered in the same request: acc3 refusing and acc1 answering passes the drill) and `ok`. One usable
  hop (the others behind an open circuit, a used-up share, no credentials) is drilled alone, the skipped hops listed in
  `not_drilled`. The root driver
  `tools/llm/aa1280_failover_drill.py` runs it beside the CIS and CRM drills.
- Runtime: **Python 3.12**. The two functions are separate deploy units so the cacheable read
  path and the expensive stateful path scale and cache independently.
- **Edge shared secret** (`backend/shared/auth.py`, AA-878): both Lambdas check the
  `X-TripPlanner-Key` header the BFF sends (task env `TRIPPLANNER_API_KEY`, same value). On Lambda
  the expected key is read from Secrets Manager by the name `tripplanner/<ENVIRONMENT>/api-key`
  (derived from the existing `ENVIRONMENT` env, IAM-role read, cached 10 min per container so a
  rotation lands without a redeploy); a `TRIPPLANNER_API_KEY` env value still wins (local dev). It
  **fails closed**: on Lambda a missing, unreadable, empty or `REPLACE_ME` key answers 503
  (`{"evt":"api_key_unavailable"}` log line, no value). Only off Lambda with no env key is the gate
  disabled (local dev, unit tests). The secret itself is Infra's (`tripplanner.tf`).

### Jobs Lambda and tripplanner.job (AA-861)

- **`tripplanner.job`** (tp-021) is TripPlanner's job queue, rendered from the shared job table template (root ADR
  0003a; AA-CIS-App `shared/jobs/job_table_template.sql`, byte copy + comparator in `migrations/tests/job_template/`,
  checked by `test_tp021_pg.py`). Kinds are `tp_*`. Payloads and results hold flags, ids and counts only (DM-6.3).
- **The worker is a third Lambda**, `aa-tripplanner-<env>-jobs` (`backend/jobs/handler.py`, same zip as browse and
  assembly: `jobs.zip`; Infra `tripplanner_jobs.tf`): its own role (DB + Sentry DSN secrets only: no Bedrock, edge key
  or SES), reserved concurrency 1 (one DB connection), no HTTP route. EventBridge Scheduler sends `{"op": "tick"}`
  daily at 19:30 UTC: the Lambda queues the day's scheduled runs (idempotency key per kind and UTC day) and runs due
  jobs (`backend/jobs/runner.py`: reap expired leases, claim with `FOR UPDATE SKIP LOCKED`, lease = time left + 60 s,
  retry with backoff, stop with 45 s left). A tick that ends with a failed job or a HELD retention run raises, so the
  errors alarm fires. Operators use `enqueue` / `run` / `status` by direct invoke (`docs/jobs-runbook.md`). A second
  schedule (AA-1093 follow-up, S279) sends `{"op": "erasure_feed", "source": "aa-1093-erasure-feed"}` every 5 minutes:
  it reads the CIS erasure request feed, queues `tp_tenant_erase` jobs for the new requests only and runs due
  `tp_tenant_erase` jobs only (every other kind keeps the daily cadence). Reserved concurrency 1 still holds: an
  event that finds the function busy waits in Lambda's async queue (max event age 1 h). The not-run alarm counts
  the daily tick's `jobs_run` log line (op `tick`), not invocations, so the feed does not hide a stopped tick.
- **`tp_traveller_erase`** (AA-1443, go-live gate GL-28; `backend/jobs/traveller_erase.py`): one traveller's
  erasure by `customer_ids` / `account_ids` / `trip_ids` (operator `enqueue`, DRY RUN by default, then an apply with the
  DRY RUN's `expect_plan`, then `verify`). Deletes the trips' events and drafts, the sessions and the customers no other
  session links; rebuilds the trips' outbox payloads (ids only, row kept); replaces a traveller account's `sub` with
  `erased:<id>`. The trip set is fixed once before the first write. An apply needs the deployment's erasure apply
  switch `TENANT_ERASE_APPLY_ENABLED` (shared with `tp_tenant_erase`, default off); outside prod it touches only rows
  of tenants CIS marks synthetic (never the pilot). The job row is the run record (`docs/jobs-runbook.md`). The
  markers come from the request view, the account view, then `catalog.v_tenant_tripplanner_v1` (`is_synthetic` from
  the AA-1443 CIS migration, contract tenant.entitlements.v1 1.15; `tenant_target.MARKER_SOURCES`).
- **`tp_synthetic_traveller_seed`** (AA-1443, `backend/jobs/synthetic_traveller_seed.py`): the Dev drill's subject. An
  operator `enqueue` with `tenant_id` | `tenant_slug` and `seed_key` writes one invented traveller (customer, session,
  draft trip, two `add_day` events; synthetic values, ids = UUIDv5 of tenant and key, so idempotent) of a tenant CIS
  marks synthetic; runs only where `ENVIRONMENT` is dev, test or local (allowlist), refused for the AA-hosted tenant, the pilot, a tenant not marked synthetic or without a
  readable marker. Ids and counts only in the result.
- **`tp_retention_outbox_redact`** (`backend/jobs/outbox_redact.py`, DM-6.6 / DM-7.2): outbox rows older than the
  setting `tripplanner.retention.outbox_redact_days` (default 90, AA-1475; a run never goes live on a window it could not
  read from the settings view) get `payload` rebuilt from an allowlist (`backend/jobs/redact.py`, AA-Booking's `bk_retention_inbox_redact` rule plus
  `customer.identity`): name, email, phone, identity and custom day notes nulled, unknown keys dropped; `redacted_at`
  set; row, `idempotency_key` and `schema_version` kept, so AA-Booking's dedupe and the outbox's own `ON CONFLICT` keep
  working. DRY RUN by default; the daily run stays a DRY RUN until a manual live run of the same window succeeded, then
  runs live and HOLDs above 2x the last live run. `manual_override` + `older_than_days` counts younger rows in a DRY
  RUN anywhere; a live override needs `RETENTION_OVERRIDE_ENABLED=true` on Dev (Terraform, default off).
- **`tp_retention_trips`** and **`tp_retention_accounts`** (AA-1475; `backend/jobs/trips_retention.py`,
  `accounts_retention.py`, shared rules `retention.py`). Trips: unsent guest trips and guest sessions 90 days after the
  last activity, sent guest trips and stored contacts 180, deleted. Accounts: a traveller account unused for 730 days is
  made anonymous (`erased:<id>`) and its trips are deleted. A stored end date later than the last activity counts
  instead. Windows and one dry-run switch per kind (default on) are settings, `tripplanner.retention.*`. The daily tick
  only counts, always; a live run is an operator `enqueue` with the switch off and `max_rows` at most the candidates of
  the newest DRY RUN of the same windows and scope (one DRY RUN approves one attempt). Pilot tenants are skipped.
  A trip is protected while its hand-off row still holds its payload or while the app that holds the copy lists it in
  `booking.v_tripplanner_trip_refs_v1` / `crm.v_tripplanner_trip_refs_v1` (one column, `trip_id`). Those views do not
  exist yet: until their owner grants one, every trip handed to that app is kept (`protected_unverified`).
- The outbox is still append-only for everyone else: the redaction kind is its one UPDATE (tp-021 table comment).
- **Tenant offboarding (AA-1093, tp-030 + tp-031; contract `tenant.erasure.v1`; root plan
  `docs/audits/2026-11-13-S279-session/aa1093-plan.md`).** `tp_tenant_erase` (`backend/jobs/tenant_erase.py`) is
  TripPlanner's step of the CIS offboarding saga (decision D4): it deletes every row of one tenant in the four tenant
  tables, deletes the `tripplanner.customers` rows that only this tenant's sessions link (the only FK to customers is
  `sessions.customer_id`, so the delete runs after the sessions; a customer another tenant's session links stays),
  deletes its `ai_session_month` rows (scope `tenant:<uuid>`, tp-033, AA-1116) and merges its `ai_spend_month` rows into
  the app scope, through the database function
  `tripplanner.erase_tenant(tenant, round, dry_run, expect_plan)` (tp-031, tp-033; SECURITY INVOKER; only under the system
  scope with no tenant bound; session settings pinned). A DRY RUN returns contract table entries
  (`{table, action, rows, digest}`: actions delete / merge / keep, digest = md5 of the sorted
  `<primary key>|<updated_at UTC or empty>` lines, never a value) and the contract `plan_hash` (sha256 of
  `tenant.erasure.v1|<tenant>|<round>` and the sorted entry lines, recomputed in Python and checked); an apply runs only
  with the CIS-approved hash of the round, an unexpired approval and an ok DRY RUN report of the same request, round,
  tenant and source with exactly that hash (`approval_missing`, `approval_expired`, `dry_run_missing`), recomputes it under
  EXCLUSIVE locks and refuses another hash (`plan_changed`); verify expects zeros and a census of the `pii:` columns
  (DM-6.1) with `pii_rows_found` 0 (`census_not_zero`, `census_incomplete`). One APPEND-ONLY report per run in
  `tripplanner.tenant_erasure_log` (statuses ok / refused / failed, contract error codes; FORCE RLS; the runtime role
  inserts and reads only), read by CIS through `tripplanner.v_tenant_erasure_report_v1` (contract ErasureReportRow
  column order; SELECT to `cis_app` only; rows written before tp-031 are `source = tp030` and left out). Requests come
  from `catalog.v_tenant_erasure_v1` (contract ErasureRequestRow, `WHERE app = 'tripplanner'`, newest `updated_at` per
  request, step `active` past `not_before`, once per request / round / phase; feature-detected: `no_feed` until CIS
  ships it) every 5 minutes through the jobs op `erasure_feed` (one job per new request / round / phase, payload
  `{"trigger": "feed", request_id, tenant_id, round, mode}`, idempotency key `tp_tenant_erase:<request>:<round>:<phase>`
  like Booking's; the job reads the request again and writes no report when it moved on, is no longer due or already
  has a report), on the daily tick (the safety net: it runs any request still without a report), or from an
  operator `enqueue` (DRY RUN by default; request id = a UUIDv5 of the tenant,
  round 1; a request id of a CIS request fails the job, so an operator report never lands in a CIS request). Always refused: the AA-hosted tenant (`aa_hosted_refused`, `config.is_aa_hosted`) and the pilot
  (`pilot_refused`); an apply also needs `TENANT_ERASE_APPLY_ENABLED=true` (Terraform, default off), CIS markers and,
  outside prod, a synthetic tenant (`not_synthetic`, D8). Traveller accounts linked through the tenant's sessions are
  counted (`keep`), not erased: global sign-in accounts without a tenant column.
- **Tenant backup and restore drill (AA-1093 part 3, D11).** `tp_tenant_backup` (`backend/jobs/tenant_backup.py`)
  writes one tenant's four tables (one repeatable-read snapshot) as JSONL + `manifest.json` + `SHA256SUMS` to the
  CIS gold bucket, `exports/tenants/<tenant>/tripplanner/<job id>/` (bucket rule: 7 days; `TENANT_EXPORT_BUCKET` from
  Terraform; the role may put / get that prefix only, `backend/jobs/tenant_store.py`). `tp_tenant_restore_drill`
  (op `restore_drill`, `backend/jobs/tenant_restore_drill.py`) verifies the files, loads them into `pg_temp` in a
  transaction that is always rolled back, and compares manifest / restored / live counts and digests. Daily (D11): the
  tick queues `tp_tenant_backup` `{"trigger": "schedule"}`, which backs up every tenant CIS marks `is_pilot` in a
  readable marker view (`catalog.v_tenant_erasure_v1`, `catalog.v_tenant_account_v1`, `catalog.v_tenant_tripplanner_v1` since CIS 560, feature-detected by column; one
  prefix per tenant under the job id, the result lists them in `backups`); with no readable marker view it records
  `no_feed` and does nothing. Otherwise both kinds run by `enqueue` (`docs/jobs-runbook.md`). Retention of these
  exports: the gold bucket's existing `exports-expire` rule (AA-CIS-Infra `modules/s3`: 7 days, noncurrent copy 1 day
  later), so no new lifecycle rule. S3 errors: NoSuchKey / 404 = missing; 403 / AccessDenied fails the job with
  `s3_access_denied`, never read as missing (without ListBucket S3 also answers 403 for an expired key; the backup job's
  date tells them apart).

### Guest identity (AA-827)

- **Rule: `session_id` is an identifier, never a credential; every trip mutation goes through
  `_guard`** (`backend/assembly/handler.py`). The credential is a random guest token (32 bytes,
  base64url, 43 chars) that the BFF keeps in an HttpOnly cookie (`__Host-tp_guest` in production,
  `tp_guest` under local http; Secure, SameSite=Lax, Path=/). **Lifetime rule:** Max-Age 400 days
  (the browser cap), sliding — every matched request re-sends it with a fresh Max-Age; nothing else
  expires a guest (`sessions.expires_at` is informational, not enforced). `frontend/proxy.ts`
  mints it on `/plan`, `/api/trip` and `/api/trip/narrate` only (the home, destination and tour pages are CDN-cached, so a
  per-visitor Set-Cookie must never ride on them), as a
  raw `Set-Cookie` header — never `res.cookies.set`, which also echoes the value into an
  `x-middleware-set-cookie` response header that client JS can read — and refuses a cross-site POST
  (403) before any mint, so another site can never overwrite the cookie. Client JS never sees it. The
  browser keeps only `{sessionId, tripId}` (v4 UUIDs) in localStorage.
- The `/api/trip` BFF forwards the token on POST and on the GET reads (AA-909), in
  `x-tripplanner-guest`; it refuses a cross-origin POST (403) and never logs. `tripplanner.sessions.guest_token_hash` stores sha256(token)
  only (`bytea`, 32 bytes, migration tp-011); the plaintext `guest_token` (= id::text before AA-827) is
  no longer written, tp-012 nulls the legacy values and `sessions_guest_token_retired_chk`
  (`CHECK (guest_token IS NULL)`) keeps it empty, so a pre-AA-827 Lambda artifact can no longer insert
  a session (rollback = revert PR). DROP COLUMN is a later contract file. One cookie can bind several sessions, so the hash has no unique index.
- `_guard` runs on all 8 mutations (add, remove, reorder, send-to-advisor, narrate, apply-route, add /
  remove day): 401 `guest_session_invalid` when the token does not match the session
  (`assembly/guest_session.py`), 403 `forbidden` when the session does not own the trip
  (`trip_drafts.session_id`; a trip with no draft yet has no owner). It also creates the sessions row
  on first use (`events.append_event` no longer does). The frontend (`lib/api.ts` `postTrip`) forgets
  its ids (only if localStorage still holds the failing ones) and reloads with a new trip on either
  answer; a second reset in the same tab within 60 s does not reload.
- **No cookie is not "another browser".** When a POST came without a cookie, the BFF uses the token
  the proxy minted for it; if the Lambda refuses that token, the BFF answers 401
  `cookies_required` instead of `guest_session_invalid`. The client retries once (a cookie lost once is
  now replaced) and, on a second `cookies_required`, keeps its ids and says cookies are needed. A
  browser that blocks the cookie can make the first edit of a trip only.
- Known gap: two planner tabs opened at the same moment by a first-time visitor (no cookie yet) can
  each get a different token; the later Set-Cookie wins, and a session already bound to the earlier
  one is reset on its next edit. Minting on the `/plan` document makes this rare, not impossible.
- Legacy grace window `config.GUEST_LEGACY_GRACE_UNTIL` is **closed** (code constant 16/10/2026 00:00
  UTC, already past; S239: Dev has no real guests, so the planned 19/10 cutoff was not waited for). A
  session id alone, a tokenless request and a pre-AA-827 session (no hash) all get 401. The grace code
  path (bind a legacy session to its first token, accept tokenless for an unhashed session) is kept in
  `assembly/guest_session.py` but dormant; reopening it means moving the constant into the future in
  a reviewed deploy.
- `trip_id` / `session_id` must be canonical UUIDs (400 otherwise, value not echoed); an unexpected
  error answers 500 and logs only its type, place and route name. Each guarded request prints one
  `{"evt":"guest_auth","outcome":…,"route":…}` line (no token, hash or ids).
- **Reads (AA-909):** the four trip GETs (`/trip/{id}`, `/suggestions`, `/coverage`,
  `/stops/{dest}/activities`) run `_read_guard`: the token's sha256 must equal the hash of the session
  that owns the trip (`trip_drafts.session_id` → `sessions.guest_token_hash`,
  `guest_session.authorize_read`). Every refusal (no token, malformed, wrong, another trip's, no such
  trip, no draft yet, owner session without a hash) is the unknown-route 404 `{"error": "not found"}`,
  so existence never leaks. Reads never create or bind a session and never reset the client: the
  frontend treats a failed read as an empty trip (a fresh trip has no draft and also reads 404). The
  `/api/trip` BFF sends the itinerary read's 404 to the browser as a 200 empty trip
  (`tripReadAnswer`, AA-837: no red console error on a first visit); the other reads pass through.
  Outcomes in the `guest_auth` line: `read_ok`, `no_token`, `no_owner`, `bad_token`, `token_mismatch`, and since
  AA-908 `account_read_ok` (reads) / `account_ok` (mutations) for a signed-in owner on another device.

- **Traveller accounts (AA-908, tp-019; root ADR 0006 Phase 4).** `tripplanner.traveller_accounts` holds one row per
  signed-in traveller, keyed by the Cognito EXTERNAL identity `(iss, sub)` of the verified access token (UNIQUE,
  tagged `pii:online_id`), with no email column: the email is read from the token whenever it is needed.
  `sessions.account_id` (nullable FK, ON DELETE SET NULL, partial index `sessions_account_idx`) links a guest session to the account that
  claimed it at sign-in. The claim sets it only where it is NULL, so a session owned by an account is never moved.
  The runtime role may SELECT / INSERT / UPDATE accounts, never DELETE.
- **Signed-in traveller (AA-908 S4, `backend/assembly/account.py`).** The BFF forwards the traveller's Cognito EXTERNAL
  access token in `x-tripplanner-access` (`Bearer <jwt>`, from its sealed session cookie; S5). The assembly Lambda
  verifies it with `backend/shared/identity_verifier.py`, a **byte copy** of AA-CIS-App `api/core/identity_verifier.py`
  (root ADR 0006 §8 rule 9; `tests/test_identity_verifier.py` is the CIS suite plus a sha256 pin of the copy: change
  it only by copying the CIS file and updating the pin). Accepted: the EXTERNAL issuer x the public `tripplanner`
  client only, access tokens only (`backend/shared/identity_config.py`: public code constants, env
  `TP_TRAVELLER_ISSUER` / `TP_TRAVELLER_CLIENT_ID` override; no Lambda env needed). The JWKS is fetched through the
  NAT on the first signed-in request of a container and kept (a failed refresh keeps the last good key set).
  - `POST /me/claim` (at sign-in): upserts the account (`last_sign_in_at`) and links every session of the request's
    guest token that no account owns yet. `GET /me/trips` (My Trips): the account's trips, newest first (trip and
    session ids, status `draft` / `sent`, stop count, days, first stop names, dates). Both answer 401
    `{"error":"sign_in_required"}` without a valid token, 503 `auth_unavailable` when no key set could ever be loaded.
  - **The claim takes every unowned guest trip of this browser, by design.** On a shared browser that includes trips a
    previous anonymous visitor built: they appear in the new account's My Trips and can be sent under its verified
    email. The guest cookie is the only proof of a guest trip, so there is nothing finer to check. The answer carries
    the count (`claimed`); the privacy page tells travellers to sign out on a shared computer, and sign-out clears the
    guest cookie (S5).
  - Guards: when the guest token does not prove the session, `_guard` lets through the account that owns it
    (`account_ok`: My Trips opened on another device), and `_read_guard` the account that owns the trip's session
    (`account_read_ok`). A signed-in mutation that the guest token does prove links its session to the account (a trip
    started after sign-in). An owned session is never moved to another account. Without a valid access token (none,
    bad, expired, another client, an ID token) every answer is exactly the guest one (401 / 403 / the unknown-route
    404).
  - Hand-off: a signed-in send carries `customer.email` = the token's email, `verified` = the token's
    `email_verified`, `identity` = `{iss, sub}` (contract v1.4); no `tripplanner.customers` row is written or matched.
    A guest send is unchanged (`verified: false`, `identity: null`).
  - Log lines: `guest_auth` outcomes, `traveller_auth` (`invalid` / `unavailable`) and `traveller_account` (route,
    outcome, counts); never iss, sub, email or a token.
- **Traveller sign-in in the BFF: retired (AA-1115, S283; root ADR 0019 d11, travellers are guests).** AA-908 S5's
  option (b) (the BFF drove Cognito's public API: `lib/cognito.ts`, `/api/auth/*`, `/api/me`, the sealed cookies
  `__Host-tp_auth` / `__Host-tp_refresh` / `__Host-tp_signin` of `lib/authSession.ts` and `lib/seal.ts`, the
  `/sign-in` and `/trips` pages, `components/AccountLink.tsx`, `MyTrips.tsx`, `SignInForm.tsx`, `lib/useAccount.ts`)
  is deleted. No BFF route reads a session cookie, refreshes or forwards an access token (`x-tripplanner-access`) or
  sends the signed-in flag (`x-tp-signed-in`); the send form always asks for the e-mail. Left for a follow-up: the
  assembly Lambda's account routes and guards above (no access token reaches them, so every answer is the guest one),
  `tripplanner.traveller_accounts` (tp-019) and the rest of the Infra side (the task env `TP_SESSION_SECRET`,
  `TP_COGNITO_BFF_KEY`, `TP_COGNITO_SIGNUP_PROOF_KEY`; nothing in the web reads them). The EXTERNAL `tripplanner` client
  is gone since AA-CIS-Infra AA-1275: the EXTERNAL pool is admin-create only and has no app client, so nobody can sign up
  or sign in as a traveller, and no token the assembly Lambda would accept (`backend/shared/identity_config.py` still
  names the deleted client id) can be issued any more. A browser that
  still holds the old cookies keeps them until they expire (30 days at most); nothing reads them.
- **My Payments on `/trips` (AA-682 S5) is retired (AA-1046, S271).** It read AA-Booking's customer payment requests
  (`booking.customer.v1`); root ADR 0019 made agencies the only customers, so the B2C half of AA-Booking (customer
  invoices and payments) is dropped and the BFF route `/api/me/payments`, `components/MyPayments.tsx` and
  `lib/myPayments.ts` are gone. `/trips` lists the trips only. `ui/Badge.tsx` keeps its `danger` tone.
