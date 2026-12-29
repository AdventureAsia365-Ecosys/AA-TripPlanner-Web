---
id: ARCH-06-tripplanner
title: "AA-TripPlanner-Web — Repo Context"
description: Stack, boundaries, ownership, domain terms and working rules of AA-TripPlanner-Web (Next.js frontend and its three backend Lambdas); read it before designing or changing code in this repo.
type: explanation
status: active
owner: nghiep
audience: [engineer, agent]
applies_to: [aa-tripplanner, tripplanner-lambda]
last_reviewed: 2026-11-17
review_every_days: 90
related: [ARCH-01, ARCH-05, ARCH-08, docs/adr/README.md]
---

# AA-TripPlanner-Web — Repo Context

Map-based trip planner in the Adventure Asia (AA) ecosystem, offered B2B as a white-label product of partner agencies
(root ADR 0019). An end traveler explores destinations on an interactive map, assembles a personal multi-day trip,
and gets AI-assisted suggestions and narrative. This repo is a self-contained product: its own frontend, its own
serverless backend, and its own database schema — it does **not** share application code with
AA-CIS-App. What it shares with the rest of the ecosystem is a small set of AWS-level resources
(Bedrock access, OIDC deploy roles, the destinations reference data) provisioned by AA-CIS-Infra.

> Scope of this file: describe the whole repo accurately — what it is, how it is laid out, how it
> runs, and where its boundary with the rest of the AA ecosystem sits. Deep per-subsystem design
> notes belong in their own doc next to the code, not here.

## What it is (role in the AA ecosystem)

- **Product surface**: a B2B white-label planner (root ADR 0019 d10/d11). Adventure Asia sells to partner agencies
  only; each agency tenant offers the planner to its own travellers under its brand, and a trip's lead goes to that
  tenant's CRM (`lead.submitted.v1`), never to an Adventure Asia traveller record. The visitor is still a traveller
  planning a trip, not an AA admin, but the planner is the tenant's product, not AA's consumer storefront. Today the
  only tenant is the AA-hosted demo (`aa-tripplanner`, kind `demo`): "Send to an advisor" is a demo notice (AA-1034
  R0), and every trip row belongs to the demo tenant (see "Tenancy (R5, AA-1038)"). Since slice 2 a served agency
  tenant has its planner on `/{slug}/plan` of the same host (signed BFF tenant assertion), under its own brand, with
  its own tours and text (`catalog.v_tenant_tour_v1`, AA-1094) and its own tour pages `/{slug}/tours/{tour}`.
- **Position**: a leaf product. It reads CIS content only through the `catalog.*` views (tours, places,
  tour graph) that the CIS side owns, and it calls Bedrock for AI assembly. One HTTP exception (AA-1181 b): the page
  `/preview/tours/[token]` reads the draft of an unpublished hand-made tour from CIS (`GET /content/tour-previews/{token}`,
  contract `catalog.tour.preview` v1) by a signed link a content writer makes in CIS. Nothing in the CIS content pipeline
  depends on TripPlanner — the arrow points one way (TripPlanner → shared/Bedrock), never back.
- **Ownership split**: this repo owns its application code and its own schema (`tripplanner.*`).
  AWS resources it needs (Lambda plumbing, OIDC deploy role, cross-account Bedrock trust) are
  owned by **AA-CIS-Infra**, consistent with the ecosystem rule "App owns code, Infra owns
  resources."

## Run it locally

The shortest path that works without AWS access, a database, Mapbox or Bedrock. The [README](README.md#local-setup)
has the full commands.

| Part | Command | Needs |
|---|---|---|
| Python setup | `python3.12 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt` | Python 3.12 |
| Backend unit tests | `cd backend && PYTHONPATH=.. ../.venv/bin/pytest <test files>` | nothing else: the unit tests are offline. Run the files you touched; the whole suite needs a lot of memory |
| Catalog without a database | `.venv/bin/python -m backend.tests.dev_browse_server`, from the repo root (not `backend/`); `curl -s localhost:8011/browse/countries` answers JSON | nothing: fixtures and generated placeholder photos (`DEV_BROWSE_PORT` moves it off 8011) |
| Web app | `cd frontend && npm ci && cp .env.local.example .env.local && npm run dev` (port 3000); set its browse API base in `.env.local` to `http://localhost:8011`, the fixtures server | Node; a map token only for the map itself |
| Web checks | `npm run lint`, `npm run typecheck`, `npm test` (in `frontend/`) | |
| Pre-push checks | `scripts/install-hooks.sh` once per clone; each push then runs `scripts/pre-push.sh` | |

- Never point a local run at the Dev database or the Dev Lambdas with a real key. Run frontend installs in a
  worktree, not in the main checkout of the workspace.

## Detail pages

This file is the short entry point (AA-1353: it had grown to 1,549 lines). The detail moved, unchanged, to
[`docs/context/`](docs/context/); read the page of the area you change before designing or changing code there, and
update that page in the same PR as the code. A section that code or another document names as CONTEXT.md "<heading>"
is on the page whose row lists that heading.

| Page | What it holds | Sections, as headed in the old file |
|---|---|---|
| [Frontend, theme and pages](docs/context/frontend.md) | The Next.js frontend, the theme and contrast rules and the page list | Frontend; Theme and contrast (AA-812, AA-837, AA-995, AA-994); Pages (AA-812) |
| [Backend Lambdas, jobs and guest identity](docs/context/backend-and-jobs.md) | The browse and assembly Lambdas, the jobs Lambda with `tripplanner.job` and the guest identity | Backend — two Lambdas, split by statefulness on purpose; Jobs Lambda and tripplanner.job (AA-861); Guest identity (AA-827) |
| [Data model: event-sourced trips](docs/context/data-model.md) | The event-sourced trip model, its tables and the migrations behind it | Data model — event-sourced trips |
| [AI (Bedrock)](docs/context/ai-bedrock.md) | The AI stages, the model gateway client, budgets, the planning chat and its guards | AI (Bedrock) |
| [Logs, deploy and CI](docs/context/logs-deploy-ci.md) | Structured logs and request ids, the deploy workflows and the required checks | Logs, request ids and errors (AA-871); Deploy & CI |

## Architecture at a glance

Architecture diagram (AWS icons): `AA-Ecosys/docs/architecture/diagrams/tripplanner.svg`, drawn from `tripplanner.py` in the
same folder; the catalog page `AA-Ecosys/docs/architecture/diagrams/README.md` holds every view and is shown in the CIS
admin at `/admin/docs?path=docs/architecture/diagrams/README.md`.

```text
Traveler (browser)
      │
      ▼
Next.js 16 frontend  ──(Mapbox GL)──►  interactive map UI
      │  same-origin /api/* (BFF, server-side; holds the TripPlanner API key)
      ▼
API Gateway HTTP v2  (ANY /browse/{proxy+}, ANY /trip/{proxy+}; edge shared secret
      │               X-TripPlanner-Key; guest token on trip mutations, AA-827, and reads, AA-909)
      ▼
Two HTTP Python 3.12 Lambda functions
  ├─ browse      → stateless, cacheable reads (destinations, suggestions); embeds search text
  └─ assembly    → stateful writes (trip mutations) + Bedrock (AI narrative/plan)
(+ jobs Lambda, no HTTP route: daily EventBridge tick → tripplanner.job worker, AA-861;
   + a 5-minute erasure feed read, AA-1093)
      │
      ▼
Postgres (the shared RDS in acc2)
  ├─ tripplanner.*        (owned here — customers, sessions, trip_events, trip_drafts, outbox (+ AI notice events, tp-034),
  │                        narration_cache, component_id_map, job, ai_rate_counter, ai_spend_month (tp-029),
  │                        ai_session_month (tp-032);
  │                        llm_spend_daily dropped by tp-024)
  ├─ catalog.v_llm_*      (CIS AI gateway contract views, CIS 323: route config + today's spend; CIS 347: app profile)
  ├─ shared.llm_call_log  (INSERT only: one ledger v2 row per attempt, app = 'tripplanner')
  └─ read-only: catalog.* views (CIS-owned: tours, places, tour graph, embeddings)
      │
      ▼
Amazon Bedrock  — Cohere Embed v4: acc2 first, then acc3 via the satellite role (AA-862);
                  Claude via the cross-account role on acc3 (the main chat account, root ADR 0009)
```

**B2B-only demo (AA-1034 R0, root ADR 0019 d8/d11, since 2026-11-03):** "Send to an advisor" is a demo. Adventure Asia
sells to partner agencies only and keeps no traveller record of its own, so the button shows a demo notice
(`frontend/lib/advisorDemo.ts`; since AA-1264 the planner pages read the admin setting
`tripplanner.handoff.advisor_demo` from `GET /browse/planner-settings`, the build flag `NEXT_PUBLIC_ADVISOR_HANDOFF`,
demo unless `live`, is only the fallback) and
`POST /trip/{id}/send-to-advisor` answers 410 `{"error": "b2b_only"}` before any SQL (`backend/config.py`
`ADVISOR_HANDOFF_DEMO`, a code default, on unless `ADVISOR_HANDOFF_DEMO=false`): no registration, no `sent` event, no
`inquiry.submitted` outbox row, so no Booking case. The hand-off described below is frozen until leads go to the
tenant's CRM (`lead.submitted.v1`). Since AA-1264 (S306) the AA demo does not even offer that button: its trip panel
ends on **"Share this trip"** (the footer's primary, `lib/advisorDemo.ts` `plannerEndAction`, `components/ShareTrip.tsx`
variant `primary`; a phone hands the read-only link to its share sheet) + "Print or save as PDF"; an agency tenant's
planner (or the hand-off setting off) keeps "Send to {agency}" (AA-1439: every call to action names the agency, "Send to your agency" where no agency is known; the trip counts a tour's published days, `lib/tripDays.ts`). On a phone a planner URL carrying a tour opens on the
map (where the add-to-trip prompt shows) and moves to the trip view by itself once the route is applied, and a planner opened with a saved trip frames its stops on the map once (`lib/tripFrame.ts`).
Journey J1 (home → country → tour → "Customise this trip" → "Share this trip", at most 5 taps at 1440 and 390) runs in
`e2e/visual/journey.spec.ts` (report-only step of `visual.yml`; the trip calls are mocked).

The journey ends with a **draft trip + customer** sent to an advisor ("Send to advisor" +
sign-up), not a completed booking — booking belongs to AA-Booking (live on Dev since 2026-10-14), which pulls the
`inquiry.submitted` outbox row (see "Contracts with other apps").
TripPlanner sends no e-mail: the staff "new inquiry" e-mail is sent by AA-Booking when it processes the
`inquiry.submitted` outbox row (job `bk_notify_email`, AA-811); `backend/assembly/notify.py` only logs the hand-off.

The subsections of the architecture (frontend, backend Lambdas, jobs, guest identity, data model, AI) are
[detail pages](#detail-pages).

## Contracts with other apps

| Other side | This repo reads | This repo writes | Granted by |
|---|---|---|---|
| AA-CIS-App (catalog, AA-812) | `catalog.v_tour`, `v_tour_day`, `v_tour_place`, `v_tour_photo`, `v_destination`, `v_destination_photo` (contract `catalog.tour.v1`); photo URLs are the finished `url_*` / `cover_url_*` columns, used as they are: never a host + path here (AA-1480, `backend/tests/test_aa1480_photo_host_guard.py`) | — | CIS migrations 225, 566 |
| AA-CIS-App (tenants, AA-1038 R5 slice 2) | `catalog.v_tenant_tripplanner_v1` (contract `tenant.entitlements.v1` 1.4: `tenant_id`, `slug`, `name`, `kind`, `account_status`, `in_service`, `served`, `tp_launcher`, `tp_branding`, `theme`, `locale`), read by the browse Lambda's `/browse/tenant/{slug}` for the `/{slug}` path; unreadable = every slug 404; 1.8 (AA-1090) `custom_domains` read by `/browse/tenant-host/{host}` for an agency's own domain (absent = every host 404); 1.14 (AA-1186) `is_pilot` for the planning chat switch (unreadable = an agency's chat is off); 1.15 (AA-1443) `is_synthetic`, the erasure jobs' marker source after the request and account views (absent = an apply outside prod is refused `tenant_markers_unknown`); 1.16 (AA-1486) `intro_text`, `logo_path`, `logo_width`, `logo_height` for the agency's start page (absent = read again without them, the site is served as before) | — | CIS migration 379, 428, `aa1186_plan_chat_switch`, `aa1443_tp_synthetic_marker` (SELECT to `tripplanner` only); CIS migration 580 (AA-1486: the four logo and introduction columns) |
| AA-CIS-App (stored browse places, AA-1461) | `catalog.v_tour_place_browse_v1` (contract `catalog.tour_place_browse.v1`: per live tour the `v_tour_place` rows with a destination, the columns of the country page's place read, stored by CIS and kept in step after each publish and new tour graph), read by the browse Lambda's country page (`browse/catalog.py` `country_place_rows`, ~1 ms instead of ~280 ms); until it is readable (probe `PLACE_BROWSE_PROBE_SQL`) the page keeps `COUNTRY_PLACES_SQL` on `v_tour_place`; the per-country place cache stays as the second layer | — | CIS migration of AA-1461 (SELECT to `tripplanner` only) |
| AA-CIS-App (tour liveness, AA-986) | `catalog.v_tour_retired` (tombstone: `source_system`, `source_id`, `state`, `reason`; contract `catalog.tour.v1.3`) for the saved-trip reasons and the tour page 410 | — | CIS migration 274 (until applied every read degrades to the pre-L6 answer) |
| AA-CIS-App (places / tour graph, AA-712) | `catalog.v_tour_component`, `v_tour_stop`, `v_tour_leg`, `v_tour_junction`, `v_graph_node`, `v_destination` (+ `located_by`, `precision`; 256: shape kind / status / length / bbox / `shape_lo`), `v_component_embedding` (HNSW top-k, AA-847), `v_destination_shape` (line geometry by id, slice 6d), `v_destination_redirect` (merged destination id → keeper: `/browse/destinations/{id}` answers 301, AA-847 Problem 2), `v_component_redirect` (dropped component id → the component of the same place, followed by every assembly reader, AA-990) — contract `catalog.graph.v1.2` / `catalog.tour.v1.2` | — | CIS migrations 228, 253 (`v_component_embedding`), 256 (`v_destination_shape`): SELECT to `tripplanner` only; 257 (`v_destination_redirect`); 285 (`v_component_redirect`, `tripplanner` only) |
| AA-CIS-App (AI gateway) | `catalog.v_llm_gateway_config_v1`, `catalog.v_llm_app_spend_today_v1` (AA-642 S8, CIS 323, applied); `catalog.v_embedding_space_v1` (AA-1026, CIS 329: the space of `geo.tour_place.embedding`); the view's 341 / 350 columns (deployment routing, stage x model params); `catalog.v_llm_app_profile_v1` (AA-1025 H1b, CIS 347: TripPlanner's app profile row). No read of `shared.llm_role_config` / `shared.llm_model_catalog` since AA-1027 E5 (CIS 351 revokes them) | `shared.llm_call_log` (ledger v2, `app = 'tripplanner'`) | CIS 173, 323, 329, 341, 347, 350, 351 |
| AA-Booking (tour from price, AA-1029) | `booking.v_from_prices` (contract `price.from.v1`: per catalog key the suggested retail price per person for 2 travellers, root ADR 0019 b15), read by the browse Lambda's tour detail (`from_price`, `browse/catalog.py`); unreadable or no row = no price shown, never computed here. The tour page shows "From … per person" in the "Make it yours" card and the mobile bar, and a schema.org `Offer`. Per-tenant reads (`catalog.v_tenant_tour_v1`, ADR 0019 d10) replace this AA catalogue path when that view exists | — | Booking `bk-039` (SELECT on the view + USAGE on schema `booking` to role `tripplanner`, nothing else of `booking`; guard `tests/test_extraction_ops.py`) |
| AA-Booking (add-ons per day, AA-1152) | `booking.v_place_addons` (contract `supply.place_addons.v1` 1.1: per published add-on offer, place and day, `sv:` id, sale rules, `title`), read by the assembly Lambda's day cards (`backend/assembly/day_addons.py`); unreadable = no add-on | — | Booking `bk-068` (SELECT to role `tripplanner`), `bk-070` (`title`) |
| AA-Partner (agency prices, AA-1152) | — (the CRM PUTs) | `PUT /trip/m2m/v1/tenants/{id}/planner/prices` (contract `tripplanner.agency_prices.v1`): the agency's own "from" prices and its switch, stored in `tripplanner.agency_prices` (tp-036) | tp-036 |
| AA-Booking (retired, AA-1046: no consumer; tp-027 revoked `booking`'s SELECT on the view and USAGE on the schema, the view stays until a destructive drop with the leftover hand-off code) | — | `tripplanner.outbox` row `inquiry.submitted` v1 … v1.4 (customer + consent, days, leg chain, custom days), written in the same transaction as the `sent` event (AA-676, migration tp-008). AA-Booking reads `tripplanner.v_inquiry_outbox` and keeps its own inbox by `idempotency_key`; it never writes here. Contract: `AA-Ecosys/docs/contracts/inquiry.submitted.v1.4.json` (payload `version` 1.4 since AA-908: `customer.identity` = `{iss, sub}` of a signed-in traveller, else null, and `verified` true only with it; AA-Booking accepts 1.4 since bk-024 / Booking #90 and links the identity to one customer; 1.3 since AA-986 L6: every leg and day adds `available`, `reason`, `reason_detail`, and stops whose tour AA no longer serves follow the served ones with `available: false`; 1.2 since AA-830: each leg also carries the catalog tour key `source_system` + `source_id`, resolved against `catalog.v_tour` at send time — or, for a stop that left, from the tombstone — both null when unresolvable; outbox column `schema_version` = major 1) | ecosystem ADR 0001 decision 6 (outbox); migration tp-009 granted role `booking` USAGE on schema `tripplanner` + SELECT on the view only (AA-681); tp-027 revoked both |
| AA-CIS-App (admin overview, AA-858) | — | — (it **reads** `tripplanner.v_ops_traffic_daily`: per UTC day `planner_session_started`, `trip_started`, `trip_edited`, `inquiry_sent`, aggregates only, last 400 days; contract `ops.overview.v1`, metric names append-only) | migration tp-015 grants role `cis_app` (the CIS runtime from X1 S18; until then the CIS runtime `aa_cis_admin` reads it through its `tp_owner` membership) USAGE on schema `tripplanner` + SELECT on the view only |
| AA-CIS-App (admin data coverage, AA-992) | — | — (it **reads** `tripplanner.v_ops_data_totals` (metric, n: sessions, trip drafts / sent, trips with events, pin events, id-map rows, customers, traveller accounts, outbox rows, narration cache rows; totals, aggregates only), `tripplanner.v_ops_pin_components` (pinned catalog component id + number of trips; no trip / session id, no payload text) and `tripplanner.v_ops_component_id_map` (id-map edges, catalog ids only) to count pins whose component is gone, walking map + CIS redirect like `component_ids.id_map`; contract `ops.data_coverage.v1`, metric names and columns append-only) | migration tp-020 grants role `cis_app` SELECT on the three views only (USAGE on the schema since tp-015) |
| AA-CIS-App (TP-03 inquiry handoff check, AA-1003; retired 2026-11-03 with the B2B-only model, root ADR 0019: no CIS reader now, the view goes with the B2C drop) | — | — (it **read** `tripplanner.v_ops_inquiry_keys` (`idempotency_key`, `created_at` of each `inquiry.submitted` outbox row of the last 30 days; the hand-off key `<trip id>:<hand-off id>`, no payload, no contact) and matches it with `booking.v_ops_inquiry_inbox` (bk-035) to name each inquiry not received and its age; contract `ops.overview.v1` key view, columns append-only) | migration tp-022 (contract file: manual DB Migrate apply) grants role `cis_app` SELECT on the view only |
| AA-CIS-App (tenant offboarding, AA-1093) | `catalog.v_tenant_erasure_v1` (contract `tenant.erasure.v1` ErasureRequestRow: `request_id`, `tenant_id`, `phase`, `round`, `opened_at`, `approval_expires_at`, `is_pilot`, `is_synthetic`, `app`, `step_status`, `not_before`, `approved_plan_hash`, `updated_at`), feature-detected by column, read by the jobs Lambda's `tp_tenant_erase` (op `erasure_feed` every 5 minutes, and the daily tick); `catalog.v_tenant_account_v1` markers when granted; the daily pilot backup also reads `is_pilot` of `catalog.v_tenant_tripplanner_v1` (CIS 560) | — (CIS **reads** `tripplanner.v_tenant_erasure_report_v1`, contract ErasureReportRow: report, request, tenant, app, round, mode, status, error code, plan hash, tables, blockers, census, job, time; ids, codes, counts and hashes only) | tp-030 / tp-031 grant `cis_app` SELECT on the report view only; the CIS view's grant to `tripplanner` comes with its CIS migration |
| AA-CIS-App (admin-editable settings, AA-1096 lane L5) | `catalog.v_app_settings_v1` (`app`, `key`, `value` jsonb, `version`, `tenant_id`, `effective_from`: per key the platform value in force, else the CIS default as version 0, plus a row per tenant override), read by `backend/shared/settings.py` (cached 25 s per container; feature-detected: 42P01 / 42501 = the code default of `backend/config.py`, equal to the CIS seed; no env var takes part since AA-1096 l5). The `tripplanner.*` keys (visitor rate limits, planning chat monthly caps, lead cap per tenant, lead hold, narration cache TTL and max_tokens, planning chat steps and max_tokens, the two hand-off switches, the planner search floors of CIS 511, the planner trip-length range of CIS 516) are edited on the CIS admin page Platform › Settings, TripPlanner tab; the daily AI cap is the app profile row above, not a setting. Jobs Lambda op `settings` reports what a container serves | — | CIS 414 (definitions, app profile budget 5.0) and 415 (the view, SELECT to `tripplanner` only; it shows a reader its own app's rows only) |
| AA-CIS-App (AI notices, AA-1126 L2 / L4) | — | `tripplanner.outbox` events `ai.allowance_used` (an agency's monthly AI sessions, plan key `tp.ai_sessions`, are used up: one per tenant and UTC month, `backend/shared/tenant_sessions.py`) and `ai.spend_degraded` (a spend / AI budget / AI sessions check degraded under the prod spend rules: one per check and UTC day, `backend/shared/spend_bell.py`); idempotency key `<event>:<key>`, payload without personal data (tp-034 CHECK). CIS **reads** them through `tripplanner.v_ai_notices_v1` and writes its own bell rows (agency Content studio bell, admin bell). TripPlanner never writes a CIS table besides the ledger (data standards DM-5.4; CIS 274 / 351 guards) | tp-034 grants `cis_app` SELECT on the view only |
| AA-CIS-Infra | — | — | owns the Lambdas, API Gateway, OIDC deploy role, secrets and the DB Migrate workflow that applies `migrations/` |

Schema owners and version keys: `AA-Ecosys/docs/database/schema-ownership.md`.

## Rules agents must not break

- Schema `tripplanner.*` only: migrations `tp-NNN` live in this repo and are applied by AA-CIS-Infra, never from a
  laptop. CIS content is read only through the `catalog.*` views (one HTTP exception, the signed tour preview link:
  "What it is" above). Table and column names come from `AA-Ecosys/docs/architecture/db-schema-reference.md`, never
  from memory ([data model](docs/context/data-model.md)).
- Never hardcode a model id: stages and routes come from the CIS gateway control plane, and every model call writes
  one `shared.llm_call_log` row; traveller text reaches a model only through the planning chat, after the fail-closed
  personal-data screen ([AI](docs/context/ai-bedrock.md)).
- This repo owns the Lambda code; AA-CIS-Infra owns the resources (Lambdas, API Gateway, OIDC role, secrets)
  ([backend](docs/context/backend-and-jobs.md), [deploy and CI](docs/context/logs-deploy-ci.md)).
- The repo is public: no account ID, ARN, resource ID or real personal data in any file.

## Boundaries — what this repo does NOT do

- It does not run the content pipeline (Atom/Segment/Route/Slate/Piece/publish) — that is
  AA-CIS-App's domain entirely.
- It does not own the `shared` schema (CIS does). It created `shared.destinations` (migrations
  002 / 005), but since ADR 0002 / CIS migration 201 the table is CIS-owned, and since AA-712 X4 (CIS 270) this
  repo cannot read it either (it reads `catalog.v_destination`); the only `shared` table it writes is the AI
  gateway ledger `llm_call_log` (INSERT), and it still holds the grandfathered SELECT on two gateway config tables.
- It does not provision its own AWS resources or OIDC roles — those live in AA-CIS-Infra.
- **No direct push to `main`.** Every change ships as a PR. The merge rule is the ecosystem's (root data standards
  DM-11.5): during the dev phase the orchestrating agent squash-merges its own PR once the required checks are green
  (the tech lead settled in S262 that this repo follows that rule too); subagents never merge. From the first prod or
  paying tenant, Terraform / IAM, migration, auth / security and data-deletion PRs wait for the tech lead's approval.
  `main` is protected: deletion and force push are blocked, and the checks Backend (pytest), Frontend (lint + build),
  Migrations (lint, PG 15 replay), Security Audit and gitleaks are required.

## Known gaps (deferred)

CloudFront in front of
browse; Mapbox token URL restriction; more countries in the gateway table.

## Related documents

- `README.md` (this repo) — setup/run instructions.
- `docs/ecosystem-architecture.md` (root docs repo) — the ecosystem-wide account map, Bedrock
  routing, OIDC design, and how TripPlanner sits next to AA-CIS-App / AA-CIS-Infra.
- `AA-CIS-Infra/tripplanner.tf` — the OIDC deploy role and any TripPlanner-specific AWS resources.
