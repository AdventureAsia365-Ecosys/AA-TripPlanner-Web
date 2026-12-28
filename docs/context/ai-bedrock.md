# AI (Bedrock)

> Detail page of [CONTEXT.md](../../CONTEXT.md): the AI stages, the model gateway client, budgets, the planning chat and its guards.
> Moved from CONTEXT.md on 15/12/2026 (AA-1353), unchanged except that relative links now start from this
> folder; edit it here and keep CONTEXT.md short.

### AI (Bedrock)

- **Every model call goes through the ecosystem AI gateway** (AA-685, root ADR 0009; as built: root
  `docs/architecture/ai-gateway.md`), in `backend/shared/llm_gateway.py`. The model, fallback order and price of each
  stage come from AA-CIS-App's control plane, read through the CIS 323 contract view (below). Every call attempt writes
  one ledger v2 row in `shared.llm_call_log` (failed attempts too; since AA-1027 E3 the cost and `pricing_mode` come
  from the shared core `aa_llm.pricing.quote`: catalog prices, the deployment's price overrides on top, a model with
  no catalog price charged the core's flagged `estimate` rates, never NULL or 0) with `app = 'tripplanner'`, so it shows on the CIS Cost Operations page, tab "AI & data spend". If the
  route cannot be read, AI pauses (`AiPaused("route_unreadable")`, fail closed since AA-642 S0) and the caller
  degrades; the built-in routes are never called. `backend/tests/test_no_gateway_bypass.py` (AA-642 L6) fails CI on
  any Bedrock / vendor SDK call, vendor SDK import or vendor endpoint string outside `llm_gateway.py` /
  `bedrock_satellite.py` (backend and `tools/`), and on a vendor AI SDK import or endpoint in `frontend/`.
  **AA-642 S8 (root ADR 0009 decision 13):** the gateway uses the shared core `backend/aa_llm/`, a byte copy of
  AA-CIS-App `shared/aa_llm/` pinned by `backend/aa_llm.lock.json` (synced by CIS `.github/scripts/llm-core-sync.sh`
  / the Llm Core Sync bot; never edit it here; `tests/test_vendored_copies.py` checks it offline,
  `backend/scripts/check_vendored_copies.py` also against CIS). The route comes from the contract view
  `catalog.v_llm_gateway_config_v1` and today's spend from `catalog.v_llm_app_spend_today_v1` (CIS 323), the only
  config and spend sources since **AA-1027 E5**: there is no table fallback, so a view that is missing, not granted
  or failing pauses AI (`route_unreadable` / `spend_unreadable`) and the caller degrades; CIS 351 revokes the
  grandfathered SELECT of CIS 173 on the two tables and tp-024 drops the tp-010 counter. Each attempt
  writes the ledger v2 row (`app = 'tripplanner'`, `status`, `error_class`, `latency_ms`, `attempt_no`, connection,
  wire id, cache tokens, `pricing_mode`, and `effort` when the body carried one: always NULL today, see E4).
  **AA-1027 E4 (stage x model params):** CIS 350 appends `supports_temperature` (catalog) and `stage_params` (the
  `shared.stage_model_params` row of the stage and model, NULL = none) to the config view. `llm_gateway.request_params`
  applies them with CIS's precedence (call site, then the row, then the protocol default): the call sites always pass
  max_tokens, so the row's `max_tokens` / `min_output_tokens` never apply; `temperature` is sent when the catalog says
  the model takes one (both wire styles); `effort` and `reasoning_mode` never: every TripPlanner attempt is a Bedrock
  call (InvokeModel or Converse) and CIS sends effort only on the Anthropic Messages API, so the field comes back only
  after a probe shows Bedrock takes it for the catalog model (or behind a catalog capability flag). What is not applied is said once per container (`llm_stage_params_not_applied`).
  No row (Dev today) = byte-identical request bodies. Kill switch `LLM_STAGE_PARAMS=off`. Before 350 is applied the
  read narrows to the 341 columns (SQLSTATE 42703) and no params apply.
  **AA-642 S263 E2:** each row also carries `request_id` (Bedrock RequestId of the reply or of the provider's error),
  and each text-generation row `prompt_hash` (sha256 of the system prompt sent) and `prompt_version` (the stage's
  newest version in the prompt manifest `backend/shared/prompt_versions.json` while the deployed source still matches
  it; `backend/shared/prompt_registry.py`, same hash as the CIS AA-900 register). The CI test
  `tests/test_prompt_registry_gate.py` fails when a prompt (`_COMPOSE_SYSTEM`, `_RENARRATE_SYSTEM`, `_build_body` in
  `backend/assembly/agent.py`) changes without `python3 backend/scripts/prompt_registry_check.py --bump`; AA-CIS-App registers the manifest rows in
  `shared.prompt_version` (the `tripplanner` role cannot read that table).
  Stages:
  - `tp_compose`: assembly narration (Claude Sonnet 4.6 via the satellite role);
  - `tp_plan_chat` (AA-1041 slice 2): the planning chat, `POST /trip/{id}/chat` (see "Planning chat" below). Until
    AA-CIS-App seeds a route row for it, it runs on the `tp_compose` route's models, logged under its own stage
    (`llm_gateway.load_route(..., borrow_from="tp_compose")`: only a view that answers with no row borrows; an
    unreadable view still pauses AI). Prompt `_SYSTEM` / `_system` (an agency's
    wording) / `_build_user` in `backend/assembly/plan_chat.py`, version v3 in `prompt_versions.json`;
  - `tp_search_embed`: browse free-text search, one Cohere Embed v4 call per distinct query (acc2
    first; on an acc2 throttle the route falls through to the satellite row `cohere-embed-v4-acc3`
    — same model and 1536-d, AA-862).
    **Search under load (AA-856)**: Cohere Embed V4 on acc2 allows 20 requests per minute (Service
    Quotas), so `llm_gateway.query_embed_cache` keeps query vectors per Lambda container (bounded LRU,
    1024 entries, 6 h TTL; key = stage + base Bedrock model id(s) of the route (geo prefix stripped, so account rows of one
    model share entries) + input type + normalised text; a hit makes no
    call, no log row, no spend, and is served even over the daily cap). When the embed fails (every
    account of the route failed: throttle or any Bedrock error; failed attempts still logged) search answers 200 with a keyword ranking
    (`ILIKE` per query word over destination/component name, country and text, same filters and
    active-tour rule; no pg_trgm on the RDS) and `"ranking": "keyword"` instead of a 500; when any
    attempt of the failed chain was a throttle the container skips the model for 10 s. A query with no letter or digit (empty,
    punctuation, zero-width characters) answers `{"destinations": []}` with no model call. The acc2
    and satellite embed clients make one attempt each (no boto retry); the satellite AssumeRole uses
    STS timeouts of 3 s connect / 5 s read, at most 2 attempts. Each search prints one `{"evt":"search_embed","outcome":hit|miss|fallback,...}` line
    with the container's cache counters (never the query text);
  - `tp_extract` / `tp_component_embed` are gone (the former offline extraction pipeline, no caller since AA-712
    slice 6a; CIS migration 336 switches their routes off and the gateway's route table no longer names them,
    AA-1024 D8).

  An admin can change a stage's model in the CIS admin, AI providers › Routing, without
  a TripPlanner deploy; the Lambdas pick the change up within 60 s. Shadow config on a tp_* stage
  is not run here (a warning is printed): a consumer app does not pay for shadows.
- **AI guards (AA-805, migration tp-010)**: a daily hard stop on **customer-facing** model spend
  only — stages `tp_compose` + `tp_search_embed` + `tp_plan_chat` (`llm_gateway.ONLINE_STAGES`,
  `TP_DAILY_SPEND_CAP_USD`, 5 USD on Dev, set by AA-CIS-Infra; today's spend is read through
  `catalog.v_llm_app_spend_today_v1` (CIS 323), the ledger sum, with no fallback since AA-1027 E5; the role cannot
  read `shared.llm_call_log` itself; an unreadable spend, or a lost ledger row of an online stage in the last 60 s,
  fails closed). Any other
  stage would be logged but neither counted nor capped here, so a backfill never takes search/narration down.
  Over the cap narration falls back to AA text + neutral day lines (`ai_budget_exhausted`) and search
  answers the keyword ranking (200, `ai_budget_exhausted`; it was a 503 before AA-642 S0).
- **Connection budget share (AA-1143, decision G3, CIS 455 / 456)**: a connection's monthly budget is one set of rows
  in CIS (its total, one share per app, CIS taking the remainder; CIS AI gateway › Budgets). `backend/shared/
  connection_share.py` reads TripPlanner's rows of `catalog.v_llm_connection_cap_v2` (by column name, cached 20 s,
  refreshed by `load_route`). With no share of its own TripPlanner spends inside the CIS remainder; since AA-1280 the
  CIS seed gives it its own share row on each connection it calls (editable on AI gateway › Budgets), and its own spend
  counts against it. A reached share is logged (`llm_connection_share_reached`, once per connection and cache window);
  `deployment_plan` leaves the connection out when the setting `tripplanner.spend.connection_share_enforce` is on
  (default on since AA-1280) and the spend rules are dev. AA-1280: FAIL CLOSED: a view that cannot be read leaves every
  connection out under the same switch and rules (`llm_connection_share_unreadable`), and a request whose every
  deployment the shares left out raises `AiPaused("connection_cap")` before any attempt (narration `basic` +
  `ai_paused`, the chat's pause answer, search keyword ranking).
- **App profile (AA-1025 H1b, CIS 347)**: `backend/shared/app_profile.py` reads TripPlanner's row of the CIS app
  profile (`shared.llm_app_profile`, CIS 345) through `catalog.v_llm_app_profile_v1` (cached 20 s per container,
  fails open: no row / no view / a read error = AI on and no profile budget; `TP_APP_PROFILE=off` skips the read). AI
  switched off for app `tripplanner` in the CIS admin (AI providers › Providers › App profiles): `load_route` writes one
  0 USD ledger row (status `refused`, error_class `disabled`, no connection) and raises `AiPaused("ai_off")`, so
  narration answers basic / master_basic with `ai_paused` (`narration_degraded` reason `ai_off`, not counted by the
  per-session limit) and search the keyword ranking with `ai_paused`. The profile's `default_daily_budget_usd`, when
  set, is the daily cap over **every** `tp_*` stage (offline ones included) in place of `TP_DAILY_SPEND_CAP_USD`
  (online stages only, the fallback); that whole-app spend is the same `catalog.v_llm_app_spend_today_v1` summed over
  every stage (no table fallback, so an unreadable view fails closed like the per-stage read, AA-1027 E5), and the
  alert line then has scope `app`, `cap_source: app_profile`. The CIS ops check
  `llm_spend_alert` (sampler tick, 5 min) reads the same row and ledger and raises the admin bell + one ops e-mail a UTC
  day per threshold, so TripPlanner's spend alert reaches CIS without a CloudWatch alarm.
- **Per-visitor AI limits (AA-1015, migration tp-023)**: `backend/shared/ratelimit.py` counts each request that would
  call a model in `tripplanner.ai_rate_counter` (fixed windows, key = HMAC of scope + kind + value keyed with the edge
  key: no IP, session or account stored): narrate 10 / hour / guest session, search 30 / minute / traveller IP, chat
  (AA-1041) 20 / hour / guest session and 40 / hour / traveller IP (the x2 signed-in allowance no longer applies: the
  BFF sends no access token or `x-tp-signed-in` since AA-1115). Over the limit: 429 `rate_limited` with `retry_after_s`
  and a calm EN / VI line in the planner. The BFF forwards `x-tp-client-ip` (all trip calls and search), trusted only
  with the right `x-tripplanner-key`. The counter fails open (ERROR line); the
  jobs Lambda kind `tp_retention_ai_rate_counter` deletes windows older than 2 days (DM-7.2). Optional stage caps
  `TP_DAILY_SPEND_CAP_SEARCH_USD` / `_COMPOSE_USD` (unset = combined cap only) and a once-a-day `llm_spend_alert`
  line at 80 % and 100 % of a cap.
- **Bot check (AA-1015, S262; AA-1038)**: the three TripPlanner rules of the ALB web ACL in front of the ECS task
  (rate per viewer IP, a tighter rate and a silent Challenge on the protected paths), never the app. The planner
  calls the protected calls at their own paths, `GET /api/browse/search`, `POST /api/trip/narrate`,
  `POST /api/trip/send` and (AA-1041) `POST /api/trip/chat` (`frontend/lib/botCheck.ts`), so map tiles and trip edits are never challenged; the edge gate
  (`lib/edgeGate.ts`, task env `TP_EDGE_GATE=on`) answers the older spellings 404 so nothing skips the rules. A
  challenged call (202 `x-amzn-waf-action: challenge`) never reaches the app, is not counted by the limits and shows
  a calm EN / VI line (`botCheck` notice). Vercel BotID did this until the Vercel retirement (AA-1038): no `botid`
  package, build flag or client init is left.
- **Planning chat (AA-1041 slice 2, `docs/implementation-notes/AA-1041.md`)**: `POST /trip/{id}/chat {session_id,
  message, history}` (assembly; owner guard like narrate). The model answers one JSON object per call (a read-only
  catalog tool of `backend/assembly/chat_tools.py`, or a reply with an optional proposal), at most 3 calls a message.
  The server keeps it inside the catalog: a proposal names only references the turn's tools returned (or the trip's
  stops) and is built from their catalog facts; a reply with a capitalised word the catalog did not give, a link, a
  dropped reference or the prompt's own words becomes a server sentence pointing to what AA offers (it names every
  country AA sells, by name). The grounding check reads whole capitalised runs: one ordinary English word passes in
  capitals ("Day 2", a plural or singular of a catalog word, a sold country's demonym), but a name of two or more words
  passes only where the turn's catalog names it ("Hidden Valley Temple" or "Royal Palace" do not). When the turn's last
  tool was `route_options` and the model answered without a proposal, the server proposes the first option and says so
  (ledger signal `server_proposal`). The planner shows the AI notice under each reply with `ai_generated: true` only
  (lane S277 l33, `docs/implementation-notes/AA-1041-l33.md`). **On an agency's planner (AA-1485)** the turn's tenant is
  resolved once to its scope (`chat_tools.agency_scope` over `tenant_tours.served_scope`): the offered countries, the
  routes and the tours are those the agency sells, under its own titles, and experiences are those in the countries it
  sells. No tour, or a scope that cannot be read, gives empty lists, never AA's tours; AA's own planner and the
  AA-hosted demo tenant are not narrowed. There the chat also speaks for the agency: the prompt carries the agency's
  public name once, in quotes (`tenant_site.display_name`, cleaned and capped by `chat_tools.seller_name`; no usable
  name = "this travel agency"), the grounding check accepts that whole name, and a reply that names Adventure Asia
  becomes the server sentence with no second call. AA's own planner sends the same prompt bytes as before. The chat writes
  no trip state: "Apply to my trip" runs `remove` + `apply-route`. Money gates before every model call: the chat's
  month caps (tp-029 `tripplanner.ai_spend_month`, `TP_PLAN_CHAT_MONTHLY_CAP_USD` for the app and
  `TP_PLAN_CHAT_TENANT_MONTHLY_CAP_USD` per tenant, 2 USD each by default), then `budget_status` (daily app caps, the
  tenant's AI budget); fail closed. At a cap: 200 `{status: "paused", reason: "budget"}`, the planner closes the
  composer with a plain line; AI off / provider down / unreadable spend: `reason: "unavailable"`. UI:
  `components/PlanChat.tsx`, a "Plan with chat" tab of the desktop side panel and a "Chat" view on a phone.
  **Switch per agency (AA-1186, `backend/shared/plan_chat_switch.py`)**: `tripplanner.ai.plan_chat_enabled` (CIS
  Platform › Settings, a platform value and one per agency). An agency's own value wins; without one a pilot agency
  (`catalog.v_tenant_tripplanner_v1.is_pilot`) has no chat and any other follows the platform value (default on); the
  setting or the marker unreadable = off for an agency, while AA's own planner keeps the code default. Off: first step
  of `_chat_gate`, 200 `{status: "paused", reason: "off"}` before the money gates, no model call, no ledger row (a
  page already open shows its own line and closes the composer); the page has no tab, view or button (`plan_chat` of
  `GET /browse/tenant/{slug}`, or of `GET /browse/planner-settings` on the plain planner). Log line `plan_chat_switch_unreadable` (`setting` / `pilot_marker`).
  **Fail-closed personal-data screen (AA-1186, `backend/assembly/chat_pii.py`)**: before any SQL, gate or model call
  (`plan_chat.request_check`), the message is screened. Personal data with a clean shape is replaced by a placeholder
  (e-mail, phone numbers incl. Vietnamese `0` / `84` / `+84` forms with any separators, CMND 9 / CCCD 12 digits,
  passport, Luhn-valid card, IBAN or "STK" bank account, a self-introduced name such as "tên tôi là ...", a birth date,
  a password); anything that looks personal but cannot be cut out cleanly (a long digit run of no known shape,
  spelled-out EN / VI digits, an obfuscated e-mail, a handle, a Zalo / WhatsApp / Facebook id or profile link, a street
  address, an identity keyword with a value) or a screen error refuses the turn: 200 `{outcome: "refusal", reply:
  <privacy sentence>, ai_generated: false, refused: "personal_data"}`, no model call, no ledger row, no limit or
  monthly counter, one `plan_chat_pii_refused` log line with codes only. History turns are screened too (a refused one
  is dropped) and `run_turn` screens again (the red-team path). Travel dates, year ranges, UUIDs and money with a
  currency pass. The corpus `backend/tests/fixtures/chat_pii_corpus.json` (invented values) is a CI gate
  (`tests/test_aa1186_chat_pii.py`); the ledger signal carries `pii_redacted` codes. The rules are a detection
  algorithm, not policy values (no setting).
- **Fail closed + degrade mode (AA-642 S0, root ADR 0009 decisions 5 and 6)**: the gateway never calls a
  model it cannot account for. Spend counter unreadable (or a counter write failed in the last 60 s,
  `SPEND_UNREADABLE_HOLD_SECONDS`, per container) → `budget_status` is `exhausted` with reason
  `spend_unreadable`; route config unreadable → `load_route` raises `AiPaused("route_unreadable")` (the
  hard-coded `BUILTIN_ROUTES` models are never called any more); every model of the route failed
  (provider outage, e.g. acc3 refusing) → degrade too. **AA-642 S263 E1:** a reply cut at its token limit
  (`stop_reason` max_tokens / length) is never returned: it is a billed failed attempt (ledger `status` /
  `error_class` `truncated`, tokens and cost kept, counted in the spend) and the route moves on. Each narration request
  has a route deadline (`route_deadline_s` of the route when the config view carries it, else 20 s, capped at 25 s
  under the HTTP API's 30 s): every attempt's boto client gets the time left as its timeout (one attempt, no boto
  retry; the satellite AssumeRole too), and when less than 1 s is left the next attempt is not started (one 0 USD
  row, `error_class` `deadline`) and narration degrades with reason `route_deadline`. Narration then answers 200 `basic` /
  `master_basic` with `"ai_paused": true` (never cached; a defect that is not a provider error still
  answers 502), search answers the keyword ranking with `"ai_paused": true`. Each degraded narration
  prints `{"evt":"narration_degraded","reason":…}`; each gateway failure that changes what travellers
  get prints `{"evt":"llm_gateway_error","level":"error","what":…}` (route_unreadable,
  spend_unreadable, spend_write_failed, call_log_write_failed). The planner shows one calm line under
  the narration (`lib/aiNotices.ts`, English by default, Vietnamese when `<html lang="vi">`).
  `/narrate` is limited to the session that created the trip and reuses
  `tripplanner.narration_cache` for an identical itinerary (the key includes the AA master day
  text, so CIS edits miss the cache). A trip whose every day has AA master text is answered first
  (`source: master`, `cached: false`): no model, cache, spend counter, route config or limit is touched, and it
  never carries `ai_budget_exhausted` / `ai_paused` (AA-1015, S262); only model text (`llm`, `mixed`) is cached. Search embeds the query as `search_query` and ranks only
  components of active, not soft-deleted tours.
- **AI labels (AA-819, AUP 2026-11)**: every AI-written text block a traveller sees carries a label
  (`components/AiLabel.tsx`, a button with an aria-expanded explanation, not a `title` tooltip):
  the site pill, the tour page summary / highlights / day by day, the map popup and stop activity
  texts ("Adventure Asia AI", "AA AI" below the sm breakpoint — brand name chosen by Nghiệp S239: CIS writer-model output, published when it passes CIS's automated checks;
  only flagged tours reach a human, so no label claims a team review of every text), and the
  narration (`master` and `master_basic` = "AA itinerary · Adventure Asia AI", the same CIS text;
  `mixed` = "AA itinerary + Adventure Asia AI"; `llm` = "Adventure Asia AI narration"; `basic` = neutral place lines only, no label). The
  narrate API's `ai_generated` is true for every source but `basic`. Place search and "You might
  also like" suggestions both rank by Cohere embeddings (suggestions: route-constrained, ranked by
  the pinned components' taste vector), and the site pill names both.
- **AI notice (AA-1033)**: beside the labels, the ecosystem's one traveller notice ("Some descriptions are written
  with the help of AI and may contain mistakes. Prices, itineraries and visa conditions are confirmed in your official
  quote.") — `ui/AiNotice.tsx` (TripPlanner's own B2C look, `role="note"`) renders the sentence from the kit core copy
  `ui/core/aiNotice.messages.ts` (the CIS kit `tokens` profile carries it with `i18n.ts`; never a local copy of the
  text): under the tour page's day-by-day itinerary; in the planner (`/plan` has no site footer), under each surface
  with AI-written text — the map popup's experience list (`DestinationPopup`), a stop's activity list
  (`StopActivities`) and the narration (`TripPanel`), each with a "Use of AI" link (`termsHref`, new tab); and in the
  site footer with a "Use of AI" link to `/terms#ai` (terms §3 "Use of AI": what AI writes, that it can be wrong, for
  information, the confirmed quote and booking conditions bind; no liability waiver). Tests: `lib/aiNoticeKit.test.ts`.
  **AA-1040 (EU AI Act Art. 50):** under a narration whose answer `source` is `llm` or `mixed` (days the AI wrote on
  this request) the notice takes the kit `narration` variant ("This text was written by AI when you asked for it…",
  `lib/aiNotices.ts` `narrationNoticeVariant`); `master` / `master_basic` keep the traveller sentence. The narration
  block carries `data-ai-generated="true"` and `data-ai-source` (machine-readable mark in the page).
  On tour pages (`app/tours/[slug]`) the catalog text blocks (summary, highlights, legacy itinerary text, each
  day body) carry `data-ai-generated="true" data-ai-source="catalog" data-ai-generated-at=<updated_at>`
  (`catalogTextMark`); never a page-wide mark, since the page also shows prices, photos and facts.
  The browse Lambda's catalog JSON carries the same mark as data (AA-1040 lane l10): every tour card and the tour
  detail have `ai` = `{ai_generated: true, generator: "Adventure Asia catalog writer", model: null, generated_at:
  <text_updated_at, else published_at>, human_edited: null}` (`backend/browse/catalog.py` `catalog_ai_mark`, the
  object of the CIS tour reads and catalog.http.v1 1.3 `Tour.ai`); the page's attributes take `ai.generated_at` first
  (`tourTextMark`). `ai` is a Lambda helper, not a `catalog.tour` view field. `text_updated_at` (CIS 359) is when the
  Master text was last published; `v_tour.updated_at` also moves with a photo change, so the mark uses it only while
  359 is not applied (`has_text_updated_at` probes `pg_attribute` until the column is there; the `*_PRE_359` reads
  select NULL in its place).
  Narration day choice (`master_content.resolve_days`), because a component row's tour day can be
  wrong: per trip day, the own tour day text of any entry whose text names its stop (component or
  place name, accent-insensitive, generic suffixes such as "Temple" dropped); else the nearest other
  day of the same tour that names it and that no other entry of the itinerary owns or already took;
  else the own day text as it is; only a day with no AA text goes to the LLM.
- **Dispatch by deployment + circuit breakers (AA-1027 E3, root plan S263):** each model of a route is called on its
  deployments (`shared.llm_model_deployment` via the view's `deployments`: connection, wire id, priority, price
  overrides), in priority order, like CIS `vendor_route.deployment_plan`. `llm_gateway.deployment_plan` leaves out a
  disabled deployment or connection, a connection whose `served_roles` exclude the stage's role (acc2 never serves a
  writer), a data scope the stage's `allowed_scopes` exclude, a connection TripPlanner cannot call (Bedrock only, T-11:
  the Lambda role for a `task_role` connection in its region, the satellite role from the Lambda env for an
  `assume_role` connection whose account comes from `BEDROCK_ACCT_PRIMARY`), and anything behind an open circuit
  (`backend/shared/llm_breaker.py`): the CIS breaker state (`shared.llm_provider_health`) that CIS migration 341
  appends to the view as `deployment_routing` — a tripped **connection** circuit (account-wide refusal, e.g. Bedrock
  "Error 002" on acc3) skips every deployment of the connection, open or half-open (TripPlanner takes no probe lease:
  a CIS call that answers clears it), a deployment circuit skips while open or while another caller holds its probe —
  plus the Lambda container's own breaker over its own attempts (CIS rules: an account refusal opens at once,
  throttling after 3, anything else after 5; a content refusal is not counted). A model with nothing left to call
  gets one 0 USD `refused` ledger row with no connection (never a provider attempt), and a request where nothing was
  attempted degrades at once with reason `circuit_open` (narration `basic` + `ai_paused`, search keyword ranking).
  Before CIS 341 is applied (SQLSTATE 42703 on the appended columns, retried after 5 minutes), on the pre-323 table
  read or for a model without deployment rows, the deployments are the catalog's `bedrock_profile_ids` on the two
  connections TripPlanner always called (acc3 by the satellite role, acc2 by the Lambda role, `account_route` first);
  a profile naming any other account is never called. Cross-account Claude access is acc3 and, since AA-1280, **acc1**
  (the CIS connection `acc1`, CIS 406, whose facts name `BEDROCK_ACCT_PAYER`; the assembly Lambda assumes
  `AA1-Bedrock-Invoker` with its own ExternalId from `BEDROCK_ROLE_NAME_PAYER` / `BEDROCK_EXTERNAL_ID_PAYER`, AA-CIS-Infra
  `tripplanner_llm_acc1.tf`; without `BEDROCK_ACCT_PAYER` the acc1 deployments are left out before any attempt). The
  accounts are `bedrock_satellite.TARGETS`. The deployments run in the CIS priority order (acc3 rows before acc1's
  today), so acc1 answers when acc3 refuses. **US only for text (AA-1280 review, root ADR 0009 decision 10: no
  `global.` profile for a TripPlanner stage):** `deployment_plan` calls a text deployment through
  `inference_geo.in_us`, so a `global.<id>` wire id is called as its `us.<id>` twin (US regions only; the acc1 invoker
  grants those profiles, AA-CIS-Infra `tp_us_models`), another geography is left out with a note, and the ledger row
  carries the `us.` id. The CIS rows keep `global.` for CIS's own stages. Embedding stays on acc2's `global.` Cohere
  profile (its `us.` quota is 20 rpm and fixed, CIS 238): an open decision for the tech lead; when every hop fails or is skipped the route's next model is tried, then
  the call degrades (narration falls back to AA text, search to
  keyword ranking). The route view also carries `route_deadline_s` since CIS 341 (the E1 deadline reads it).
  Cohere embeddings run on acc2 first; the route's satellite row (`cohere-embed-v4-acc3`, CIS
  migration 240) takes over on an acc2 throttle (acc2 has 20 rpm, acc3 2,000 rpm). Each
  container caches one no-retry satellite embed client per account (one AssumeRole until 5 minutes
  before the creds expire), AA-862.
  Search embeds the query only in the embedding space of `geo.tour_place.embedding`, read from
  `catalog.v_embedding_space_v1` (CIS 329, AA-1026; `backend/shared/embedding_space.py`, cached 60 s): the route
  is limited to that space's models; when no route model is in it or its dimension is not `EMBED_DIM`, search
  answers with keyword ranking (reason `embedding_space_mismatch`); an unreadable space pauses vector search
  (`space_unreadable`); before CIS 329 (view missing) nothing changes. The ledger row carries
  `quality_signal.embedding_space`.
- **Former place tables (AA-675 `tour_day`, AA-673 Tour Graph `tour_stop` / `tour_graph_*` / `tour_leg` /
  `tour_junction`, `itinerary_components`)**: built by this repo's former offline extraction pilot, frozen since
  AA-712 slice 6a, unread since AA-712 X4 and **dropped by tp-018** (after a DRY RUN). CIS builds and serves their
  replacement (`geo.*` behind `catalog.v_tour_stop`, `v_tour_leg`, `v_tour_junction`, `v_graph_node`,
  `v_tour_component`).
- **Extraction ops (assembly Lambda, direct invoke only, not reachable over HTTP)**:
  `{"extraction": {"op": …}}` (`backend/extraction/lambda_entry.py`) answers every former op (`tour_days`,
  `components`, `relink`, `tour_graph`, `prune`, and since X4 the checks `list`, `orphans`, `neighbours`) with
  `status` 410 "moved to CIS", anything else 400, before opening a DB connection.
- The trust and role wiring that make this call possible live in **AA-CIS-Infra**, not here.
