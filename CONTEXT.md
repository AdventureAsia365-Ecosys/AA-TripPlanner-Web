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
| Catalog without a database | `CIS_PUBLIC_API_BASE=http://localhost:8011 .venv/bin/python -m backend.tests.dev_browse_server`, from the repo root (not `backend/`); `curl -s localhost:8011/browse/countries` answers JSON | nothing: fixtures and generated placeholder photos (`DEV_BROWSE_PORT` moves it off 8011) |
| Web app | `cd frontend && npm ci && cp .env.local.example .env.local && npm run dev` (port 3000); set its browse API base in `.env.local` to `http://localhost:8011`, the fixtures server | Node; a map token only for the map itself |
| Web checks | `npm run lint`, `npm run typecheck`, `npm test` (in `frontend/`) | |
| Pre-push checks | `scripts/install-hooks.sh` once per clone; each push then runs `scripts/pre-push.sh` | |

- Never point a local run at the Dev database or the Dev Lambdas with a real key. Run frontend installs in a
  worktree, not in the main checkout of the workspace.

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
planner (or the hand-off setting off) keeps "Send to {agency}". On a phone a planner URL carrying a tour opens on the
map (where the add-to-trip prompt shows) and moves to the trip view by itself once the route is applied, and a planner opened with a saved trip frames its stops on the map once (`lib/tripFrame.ts`).
Journey J1 (home → country → tour → "Customise this trip" → "Share this trip", at most 5 taps at 1440 and 390) runs in
`e2e/visual/journey.spec.ts` (report-only step of `visual.yml`; the trip calls are mocked).

The journey ends with a **draft trip + customer** sent to an advisor ("Send to advisor" +
sign-up), not a completed booking — booking belongs to AA-Booking (live on Dev since 2026-10-14), which pulls the
`inquiry.submitted` outbox row (see "Contracts with other apps").
TripPlanner sends no e-mail: the staff "new inquiry" e-mail is sent by AA-Booking when it processes the
`inquiry.submitted` outbox row (job `bk_notify_email`, AA-811); `backend/assembly/notify.py` only logs the hand-off.

### Frontend

- **Next.js 16.4** (App Router, Turbopack build) on **React 19.2**, served by **ECS behind CloudFront** (AA-1038 R5;
  the Vercel project was retired after the S272 cut-over) (AA-904 15.5,
  AA-906 16 — same major as the CIS admin/portal and Booking). Route `params` / `searchParams` are
  Promises (await them); route segment config (`export const revalidate`) must be a number literal
  (`lib/segmentConfig.test.ts` keeps the catalog pages equal to `CATALOG_REVALIDATE_S`). The request
  hook is `frontend/proxy.ts` (Next 16 name for `middleware.ts`; runs on the Node.js runtime).
  Lint is the ESLint 9 CLI with a native flat config (`frontend/eslint.config.mjs`,
  `eslint-config-next/core-web-vitals`), which includes the **React Compiler rules** of
  eslint-plugin-react-hooks 7 as errors: no ref read/write during render (`react-hooks/refs`), no
  synchronous setState in an effect body (`set-state-in-effect`), no self-reference before declaration
  (`immutability`). Fix them with lazy state init, derived state (tag async results with the key they
  were fetched for), the "adjust state when a prop changes" render pattern, or a layout-effect ref
  sync — not with rule disables (see `docs/implementation-notes/AA-906.md`). The React Compiler itself
  is not enabled (no `babel-plugin-react-compiler`). `next-env.d.ts` is generated, not committed.
  `package.json` `overrides` pins `postcss-selector-parser` 7.1.6 under Tailwind 3 (advisory fixed
  only in 7.x; Tailwind 3 asks `^6`); drop it when Tailwind moves to v4. Next 16 no longer pins a
  vulnerable postcss, so the AA-904 postcss override is gone (`npm audit --omit=dev`: 0).
- **Mapbox GL** for the interactive map (destination pins, trip routing, day-by-day view).
- **Shared map engine** (AA-948, S294 tech lead decision D8; the root ADR 0016 guarded byte copy pattern):
  `frontend/lib/map-engine/` is the **canonical** copy of the ecosystem's map engine, extracted from
  `components/MapView.tsx`: a framework-free core (`geo.ts` great-circle legs, bounds, route stops; `motion.ts` the
  reduce-motion gate; `layers.ts` the "stops + route" layer set; `engine.ts` map creation and sizing, sources, camera
  framing, DOM markers, one popup, layer clicks, teardown; mapbox-gl passed in) and a thin React binding (`react.ts`,
  `useMapEngine`). It imports nothing outside itself but mapbox-gl types and react (`react.ts`). MapView draws through
  it; the planner's own layers, data and colours stay in MapView. AA-Partner holds a byte copy
  (`web/lib/map-engine/`, `web/map-engine.lock.json`) for the CRM proposal builder map, never TripPlanner app code
  (its CI import guard). After editing the engine: `node frontend/lib/map-engine/check-map-engine.mjs --write`
  (`npm test` fails on a stale `MANIFEST.json`), merge, then `--sync` the copy into AA-Partner
  (`docs/implementation-notes/AA-948.md`).
- Talks to the backend Lambdas over HTTP; no direct DB access from the browser.
- Deploy is CI-driven: `.github/workflows/deploy-web-dev.yml` (below) is the only deploy of the frontend. The Vercel
  deploy (`vercel-deploy.yml`, `frontend/vercel.json`, the repo secret `VERCEL_TOKEN`) was retired with the Vercel
  project (AA-1038, root runbook `docs/ops/runbooks/tripplanner-web-ecs-cutover.md` section 4).
- **ECS hosting (AA-1038 R5, Dev; root ADR 0019 d23, S265 tech-lead decision).** The frontend ships as a
  Next.js standalone image (`frontend/Dockerfile`, `NEXT_OUTPUT=standalone`, non-root uid 10001, ARM64) to the ECS
  service `aa-tripplanner-dev-web` (one Fargate Spot task, AA-CIS-Infra `modules/environment/tripplanner_web.tf`)
  behind a CloudFront distribution (`accounts/aa365/tripplanner_web_edge.tf`) and three TripPlanner rules in the ALB
  web ACL (`modules/waf`, scoped to this host: a rate rule per viewer IP, a stricter one on the protected paths (the
  two model calls and "Send to advisor"), a Challenge on the protected paths and on a document load of a planner
  page; no Bot Control and no web ACL of its
  own, S272 cost decision). The planner gets its WAF token from that Challenge on its own document load: every
  in-site way into it is a full page load (`ui/SiteLink.tsx` renders a plain `<a>` for a planner href, `ButtonLink`
  goes through it, the home search uses `window.location.assign`), and a planner reached client-side anyway reloads
  once into a document (`lib/plannerNav.ts`). There is no JavaScript SDK (AWS WAF gives `challenge.js` only to a web
  ACL with a paid intelligent-threat group). A model call still challenged (`lib/wafChallenge.ts`: `202` +
  `x-amzn-waf-action: challenge`, e.g. after the 4 h token) triggers one planner reload per 5 minutes, then the
  `botCheck` notice (never an empty answer), and none while a lead form holds typed input (`holdWafReload` in
  `components/LeadForm.tsx`: the `botCheck` notice instead); a challenged send never reloads (the lead form would be
  lost) and is answered as the bot-check refusal ("reload the page"). `.github/workflows/deploy-web-dev.yml` builds on an arm64 runner, pushes the immutable git-SHA tag,
  copies the family's latest task definition with only the image swapped and verifies through CloudFront
  (`/api/health` git_sha, pages with real catalog content, headers, `202` + `x-amzn-waf-action: challenge` without a
  token on search, narrate, send and the document load of `/plan` and `/aa-tripplanner/plan` (a 200 there means the
  rule is broken), a tour page loaded as a document 200, the older spellings 404); then job `release` (post-deploy-verify.yml, app web: health git_sha and the
  release-please version on the public host) and job `visual` (report-only). Its PR job `preview` checks the image
  (the standalone server started in the runner); there is no per-PR deployment. Build-time values: `NEXT_PUBLIC_MAPBOX_TOKEN` (repo secret
  `TP_MAPBOX_PUBLIC_TOKEN`) and `NEXT_PUBLIC_SITE_URL`; every server value is task
  env or a Secrets Manager secret, so the image cannot read the catalog at build: the home, `/destinations` and
  `sitemap.xml` render on request there (`lib/renderMode.ts`), their catalog reads still cached by the tagged fetch
  cache, resolved photo redirects kept in process for the catalog TTL (`lib/photoResolve.ts`).
  The web ACL's rules are the whole bot check (Vercel BotID left with Vercel: no `botid` / `@vercel/functions`
  package, `lib/botCheck.test.ts` guards it), and the task env `TP_EDGE_GATE=on` makes
  the BFF answer search, narration and "Send to advisor" only on `/api/browse/search`, `/api/trip/narrate` and
  `/api/trip/send` (the paths the web ACL
  sees after URL-decoding and normalizing, matched with `CONTAINS` so a dot-segment spelling, a leading
  `/%2e%2e/` included, is caught at the edge too; the older spellings get
  404 `use_protected_path`, `lib/edgeGate.ts`). `TP_CLIENT_IP_SOURCE=cloudfront` takes the
  traveller's address from `CloudFront-Viewer-Address` (`lib/clientIp.ts`): behind CloudFront the leftmost
  `x-forwarded-for` entry is the viewer's own words. CloudFront caches only `/_next/static/*` and `/photo-cdn/*` (the latter keyed on `?v=`); pages
  and `/api/*` go to the task (the catalog purge drops the in-process ISR cache; there is no CDN entry to purge).
  `tripplanner.lumiguides.it.com` is a CNAME to the distribution (S272 cut-over; the DNS switch and its Vercel
  rollback target were removed at the Vercel retirement). Rollback = redeploy the previous image (Deploy Web Dev on
  the reverted commit). Runbook: root `docs/ops/runbooks/tripplanner-web-ecs-cutover.md`.
- **Security headers (AA-876; AA-1111 S284 after the ZAP baseline)** on every response, the proxy's own 404 / 410 /
  503 pages included (`frontend/next.config.mjs`, same list as the CIS admin, the Booking admin and the CRM web):
  HSTS (two years, sub-domains, no preload), `nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`,
  `X-Frame-Options: DENY`, `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy` (camera, microphone,
  geolocation, payment, usb off), no `x-powered-by`, and a full CSP (`contentSecurityPolicy()`): `frame-ancestors
  'none'` first, `default-src 'self'`, `connect-src` self + the Mapbox API / tile / telemetry hosts, blob workers for
  Mapbox GL, images from any https host, `form-action 'self'`, `object-src 'none'`. `script-src` keeps
  `'unsafe-inline'` (no nonce): the home, destination and tour pages are prerendered and CDN-cached, a nonce needs a
  per-request render (follow-up in `docs/implementation-notes/AA-1111-headers.md`). `frame-ancestors 'none'`
  blocks any partner iframe of TripPlanner until an allow-list is designed (KAN-20 B2B). A deploy fails red if the
  public host (through CloudFront) or the PR's preview image lacks any of them (`.github/scripts/check_security_headers.sh`
  in `deploy-web-dev.yml`; TripPlanner has no UI smoke workflow, so this is its header smoke).
- **JSON answers name their charset (S294 hardening)**: every JSON answer is `application/json; charset=utf-8`: the
  BFF routes and the proxy build theirs with `jsonInit()` (`frontend/lib/jsonResponse.ts`; `lib/jsonResponse.test.ts`
  refuses a bare `NextResponse.json` or a bare `application/json` in `app/` and `proxy.ts`), and every Lambda
  answer passes `with_json_charset()` in `backend/shared/observability.py` (`instrument()`). Input checks per data
  item: `docs/input-validation.md`.
- **Visual run (AA-994 S5b).** After every verified deploy, `deploy-web-dev.yml` job `visual` calls
  `.github/workflows/visual.yml` (also dispatchable with any `base_url`): Playwright (`e2e/visual/`, its own pinned
  package) opens every page of `e2e/visual/pages.ts` at 1440 x 900 and 390 x 844 in light and dark, checks no page-level
  horizontal overflow, no console / page error, no failed same-origin request, and uploads full-page PNGs + `report.json`
  (14 days), with one table in the job summary. It captures the public host `https://tripplanner.lumiguides.it.com`
  and reads no secret (no protected preview any more). Report-only: the deploy verdict
  (`result`) does not wait on it. `frontend/lib/visualPages.test.ts` fails when an `app/**/page.tsx` route is neither
  listed nor excluded with a reason.

### Theme and contrast (AA-812, AA-837, AA-995, AA-994)

- **Kit core, tokens profile (AA-994 S5a, root ADR 0016).** `frontend/ui/core/` is a byte copy of AA-CIS-App
  `frontend/app/_kit/core/` (tokens.css, tokens.ts, brand.ts, theme.ts, check-kit-copy.mjs, eslint-kit.mjs,
  MANIFEST.json), written only by the root `tools/kit/kit-sync.sh` (the CIS kit-sync bot opens the PR) and pinned in
  `frontend/kit.lock.json`; never edit it here. The Frontend job checks integrity (`check-kit-copy.mjs`, plus
  `--css .`: no `--aa-*` definition outside `ui/core/tokens.css`) and provenance
  (`.github/scripts/check_kit_provenance.py`: the manifest is CIS's at the lock's ref, and the ref is on CIS main),
  and lints `app/`, `components/`, `ui/` with the kit's token rules (`no-hex-colour`, `no-raw-aa-var`,
  `no-aa-var-definition`) at error; older violations (Mapbox paint colours, the theme-color meta) sit in
  `frontend/eslint-suppressions.json`, which may only shrink.
- One palette: the `--aa-*` tokens of the kit core (`frontend/ui/core/tokens.css`, imported first in
  `app/layout.tsx`; `frontend/ui/tokens.css` adds only the `--tp-*` values), exposed to Tailwind as `k-*` (`bg-k-card`, `text-k-muted`,
  `text-k-accent-deep`, `bg-k-accent text-k-on-accent`, inverted `bg-k-ink text-k-bg`…). Every page
  uses them, **the map planner included**: AA-837 retired the planner's light-only `aa-*` hex palette.
  Tokens are CSS variables, so Tailwind opacity modifiers (`/40`) do not apply — pick a token.
- Light / dark / system theme on every page (the kit's `createThemeStore({ storageKey: "tp_theme" })` in
  `ui/restoreTheme.ts`, used by `ui/theme.ts`; restore script in `app/layout.tsx`,
  `ThemeToggle` in both the site header and the planner header). The Mapbox basemap stays the light
  `outdoors-v12` style in both themes (map imagery, drawn on a canvas); the planner chrome around it
  follows the theme.
- Guards (`npm test`): the `--aa-*` text/background pairs are checked in CIS (`lib/tokensContrast.test.mjs`, on
  the core file, before any sync); `lib/contrast.test.ts` fails on raw palette classes (`aa-*`, `bg-white`, `text-gray-500`,
  `[#hex]`…) in the planner's files. Rendered-page check: axe `color-contrast` on `/plan` in light
  and dark at 1440 and 390 px (AA-837 implementation notes).
- **Customer pages, "Golden Hour" (AA-995).** The type, radius, space, shadow and motion scales (`--aa-*`) are
  in the kit core since AA-994 S1b; `ui/tokens.css` holds the B2C surfaces (`--tp-*`: sand band, navy band
  and its text, photo scrims, script face, ribbon speed), mapped to new Tailwind names only (`text-display|h1|h3|
  lead|body|small|caption|kicker|script`, `rounded-card|tile|panel|pill`, `shadow-e1..e3`, `duration-fast…`,
  `ease-std|out|in`, `k-sand`, `k-band`, `k-on-band`…), so the planner's Tailwind defaults are untouched. Fonts:
  Poppins + Satisfy (section titles only, `display: optional`) in the root layout; the map planner
  `/plan` included (spec R10); Inter and Fahkwang removed. Text on photos sits only on `--tp-scrim-text` (alpha .70) or darker.
- **Motion gate (AA-995).** The restore script also sets `<html data-motion="ok|reduce">` (prefers-reduced-motion,
  live, or `localStorage.tp_motion = "reduce"`). Every keyframe animation and every hidden "before reveal" state is
  scoped under `html[data-motion="ok"]` (`app/globals.css`); no JS = static and fully visible. Only one element moves
  by itself on a page: the photo ribbon (`components/site/PhotoRibbon.tsx`), with a pause toggle (stored in
  `tp_motion_paused`), paused off screen and on hover, and a still scroll row on keyboard focus.
  The footer "Reduce motion" toggle (`components/site/MotionToggle.tsx` + `ui/motion.ts`) writes `tp_motion` and sets
  `data-motion` at runtime; `html[data-motion="reduce"]` also carries the global animation / transition safety net, and
  JS motion (the planner map camera in `components/MapView.tsx`, `TourCarousel` smooth scroll) reads the gate at call
  time.
- **`.tp-cv` (content-visibility, AA-995).** Below-fold sections only, via the class + `cvSize(px)`
  (`lib/contentVisibility.ts`); never on an anchor-first section, a section with an AI-label popover, or one whose
  children draw shadows / overflow to its edge (paint containment clips them). `[data-reveal]` inside a `.tp-cv`
  section works because `RevealObserver` measures the section, not the skipped child.
- More guards (`npm test`): `lib/contrast.test.ts` also checks the sand / navy band pairs and every photo scrim
  (composited over a white pixel); `lib/tokens.test.ts` bans raw px font sizes, hex, raw durations / easings,
  `rgba()` and `rounded-2xl` / `shadow-aa` in the rebuilt customer files; `lib/restoreTheme.test.ts` runs the
  inline script; `lib/photos.test.ts` covers the duplicate-cover rule, grid order and the ribbon fill rule.
- Day counts go through `formatDays` / `formatDayRange` (`lib/text.ts`): "1 day", "3 to 8 days".
- **Prefetch rule (AA-833; breadcrumbs and links to `/` added by AA-995, S255).** No `prefetch` on card / tile /
  photo links, footer links, breadcrumbs, or any link to `/`: a prefetch of `/` runs the home hero preload (60 KB
  AVIF, high priority) on the current page, inside its LCP window. The favicon is `app/icon.svg`
  (without it every view logged a `/favicon.ico` 404).
- **LCP images render through a Client Component (S256).** React Flight turns every eager `<img>` / `<link
  rel="preload">` a Server Component renders into an image preload hint in the RSC payload, and a prefetch of that
  route applies the hints on the page the visitor is on. The LCP images (home hero picture `HomeHeroPicture`,
  destination hero, tour gallery photo, first `/destinations` tile) therefore render through
  `components/site/LcpImage.tsx` / `HomeHeroPicture.tsx` ("use client", same HTML, no hint).

### Pages (AA-812)

- `/` search-first home (destination, days, travellers → `/plan?country=&days=&travellers=`). AA-995 order:
  photo hero (static curated asset in `public/hero/`, from a CIS catalog photo) under a transparent navy header →
  search card → ways in → featured tours row (9) → proof line → destinations grid → how it works → navy CTA band
  → photo ribbon → navy footer (trust strip inside). Still two catalog reads.
- `/plan` the map planner (moved from `/`), with a Map | List-of-tours toggle; `?tour=<tour_id>`
  pins that tour's whole route through the existing apply-route flow (`&ask=1` opens the trip).
  **R7 planner UX (AA-1041 slice 1, `docs/implementation-notes/AA-1041.md`):** the trip panel's days
  (`components/DayList.tsx`) show a photo per day and per stop (the place's CIS cover photo from `/browse/stops`, the
  stop's icon on the brand tint when there is none) and an icon per stop and leg (`lib/placeIcon.ts`, ~30 classes);
  trip stops on the map are DOM markers (buttons named "Day N: …", k-* tokens) synced with the list through `useTrip`
  (`activeStopId`: hover / focus highlights both sides, a click selects: the map eases to it or the list scrolls to
  it); days and stops reorder by a pointer drag of their handle (mouse and touch) or the arrow keys / Home / End on it,
  saved as the one `reorder` op the planner always used, with one step of undo (`lib/itineraryOrder.ts`); the panel
  and the place popup use the kit loading, empty and error states (a failed trip read offers "Try again").
  First load (AA-1041 S277 perf): the map component and Mapbox GL are a lazy chunk (`next/dynamic`, `ssr: false`)
  mounted once the planner has painted and gone idle (`lib/idle.ts` `whenIdle`), the planning chat mounts on its first
  opening, and the map / list hover sync is its own context (`useStopSync()`), so a hover re-renders only the map and
  the day list. Guards: `lib/plannerPerf.test.ts`.
- `/plan/shared#v=1&s=<component ids>` and `/{slug}/plan/shared#…` (AA-1041): the read-only share / print view of a
  trip. The fragment carries component ids only (never text, no trip id or guest token; `lib/shareTrip.ts`), the
  page reads the stops from `/browse/stops`, prints with the browser ("Print or save as PDF") and builds an `.ics`
  from a start date the traveller picks. noindex; the tenant page resolves and brands like `/{slug}/plan`.
- `/tours/[slug]` and `/destinations/[country]`: Server Components with ISR (30 min, the browse
  CDN TTL), JSON-LD (`TouristTrip`, `TouristDestination`), `sitemap.xml`, `robots.txt`.
- **Tour preview before publishing (AA-1181 b):** `/preview/tours/[token]` renders a hand-made tour that is not
  published yet with the tour page's own body (`components/site/TourDetailView.tsx`, shared with `/tours/[slug]`), from
  the draft CIS answers for a signed short-lived link (`lib/tourPreview.ts`). The token (`tp1.<payload>.<sig>`) is signed
  by CIS with a sub-key of the purge secret (`HMAC-SHA256(CATALOG_REVALIDATE_SECRET, "aa.tour-preview.v1")`); the page
  checks shape, signature and expiry before it calls CIS (`CIS_PUBLIC_API_BASE`, default the Dev CIS API host), CIS
  checks again plus the draft version. A "Preview — not published" banner, no booking / planner / advisor action, no
  price, no JSON-LD; rendered per request; `noindex` meta, `X-Robots-Tag: noindex`, `Cache-Control: no-store` and
  `Referrer-Policy: no-referrer` on `/preview/*` (`next.config.mjs`), `/preview/` disallowed in `robots.txt`; `preview`
  is a reserved tenant slug. An invalid, expired or stale link is the segment's friendly 404; CIS down is the retryable
  error page.
- **Preview until go-live (TL-24, S262):** every deployment, the Dev host included, is a preview unless its runtime
  env sets `SITE_INDEXING=on` (`frontend/lib/siteMode.ts`): root-layout robots `noindex, nofollow`, an `X-Robots-Tag:
  noindex, nofollow` header on every response (`next.config.mjs`), `robots.txt` without the sitemap line (crawl rules
  kept so crawlers read the noindex), and a "Preview site" line in the footer. No other variable decides it. Go-live
  sets the flag on the live task only.
- AA-995 (S254) puts the rest of the customer pages on "Golden Hour": `/destinations/[country]` (photo hero under the
  transparent header → tours → places map + list → navy CTA band → "Around {country}" ribbon; since AA-1342 the tours
  section lists EVERY tour of the country (the destination answer's `tour_list`, each with `activity_types` and
  `months`, no extra read) with length / activity chips, a travel month, a sort and 12 cards per page, filtered in the
  browser so the page stays ISR, `components/site/CountryTourList.tsx`, `lib/countryTours.ts`),
  `/tours/[slug]` (gallery strip / mosaic → title, key facts, chips → highlights → day-by-day timeline → where you go
  → included, sticky "Make it yours" card / bottom bar), a new `/destinations` index (every country, ISR, one
  `getCountries()` read; in the sitemap and the purge paths), and the legal pages, not-found
  and the error page on one navy title band (`components/site/PageIntro.tsx`). The planner keeps its layout and
  Inter; only its header turned navy. **LCP photo of a destination / tour page** is resolved on the server
  (`lib/photoResolve.ts`): the catalog photo URL's 302 `Location` (the image CDN) is read once per ISR render (1.5 s
  timeout, any failure keeps the catalog URL) and used for that one image; a presigned
  (expiring) Location or a redirect cached for less than a day is refused, since the ISR page can be served stale
  long after a presign expires. Since S257 the photos a page fetches while it loads are resolved the same way
  (`resolvePhotoMap`: up to 24 distinct URLs in parallel under ONE shared 1.5 s deadline): every tile of
  `/destinations` and the tour cards of a destination page. Every other photo (places list, photo ribbons, home)
  keeps the catalog URL. Same browse reads per page as before. Since S256 a resolved photo-CDN file is served
  **same-origin** as `/photo-cdn/<path>?v=…`, an external rewrite in `next.config.mjs` to the CIS photo CDN
  (`img.lumiguides.it.com`, AA-844); CloudFront caches the versioned file (behaviour `/photo-cdn/*`, `?v=` in the
  cache key, AA-CIS-Infra `tripplanner_web_edge.tf`) and the browser reuses the HTML connection (no preconnect needed). The hero also asks the catalog for
  `?size=medium` (960 w) and adds it to the srcset only when CIS redirects it to a file (CIS answers 422 today).
  The first-row tiles of `/destinations` load eagerly (the first is the LCP); the others stay lazy.
  Since S258 the static map (destination and tour pages) and the destination page's place thumbnails render through
  `components/site/NearViewImage.tsx` (no `src` until 300 px below the viewport; `<noscript>` copy), because Chrome's
  `loading="lazy"` fetched them during load on a phone; and a tour card that shows the hero's own file reuses the
  hero's srcset + `sizes` (`sameFileAsHero`), so the browser takes the file it already has.
- **On-demand purge on a CIS tour lifecycle event (AA-987).** CIS posts one HMAC-signed notice per event of
  `catalog.v_tour_lifecycle_outbox` (CIS job `tripplanner_purge`, retried with backoff, swept every 5 min) to
  `POST /api/revalidate/catalog` (`app/api/revalidate/catalog/route.ts`, logic in `lib/catalogPurge.ts`). Header
  `X-AA-Signature: t=<unix s>,v1=<hex hmac-sha256 of "t.body">`, secret = task env `CATALOG_REVALIDATE_SECRET`
  (same value as CIS secret `aa-cis/<env>/tripplanner-revalidate-hmac`), 5-minute timestamp window, body contract
  `catalog.tour.lifecycle.v1` (`events[]`: `event_id`, `source_id`, `event`, …). It drops every cache that can show the
  old state: `revalidateTag("tp-catalog", { expire: 0 })` (every catalog fetch of `lib/catalog.ts` carries that tag),
  `revalidatePath` of `/`, `/tours/[slug]`, `/destinations/[country]`. No CDN step: CloudFront caches no page and no
  `/api/*` answer (the Vercel CDN tag purge left with the Vercel project, AA-1038). A cacheable `/api/browse` answer
  is kept by the browser for 60 s at most. Idempotent (a replay purges again); 401 bad / stale signature, 400 bad body, 503 secret unset, 502 purge
  failed (CIS retries). One `{"evt":"catalog_purge",…}` log line per call (event ids and kinds, no source ids).
- **Agency tour text follows an approval change (AA-1372, contract minor 1.1).** An agency's tour page
  `/{slug}/tours/{tour}` reads `catalog.v_tenant_tour_v1` through `getTenantTour` (`lib/catalog.ts`), tagged
  `tp-catalog` AND `tp-tenant:<tenant id>`. When the agency approves, rejects or edits a version in the Content studio,
  or an administrator changes `cis.content.t2_requires_agency_approval` for it, CIS sends the same signed notice with
  `tenant_text[]` (`{tenant_id, reason}`; `tenant_id` null = the platform value) instead of `events[]`; the route drops
  `tp-tenant:<id>` (null: `tp-catalog`) and the `/[tenant]/tours/[tour]` route, never AA's own pages for one agency.
  Bound when every notice is lost: the page is rendered per request, and Next serves a stale cached 200 while it
  refreshes in the background but never stores a 404, so a tour that LEFT the agency's view used to stay served for as
  long as the entry lived (78+ minutes on Dev, S304). `getTenantTour` therefore never uses a cached answer whose `date`
  is older than `CATALOG_REVALIDATE_S` (`answerAgeS`): it reads it again uncached, so the worst case is 30 minutes and
  the usual case is the purge (seconds). AA's own pages are ISR (a regeneration waits for fresh data), unchanged.
- **Tours AA no longer serves (AA-986 L6, root ADR 0015 decision 5 / Q5).** Lists, countries, the sitemap and every
  planner read already hide them (they read `catalog.v_tour` / `v_tour_component`, live tours only). A tour page of a
  **retired** key answers **410 Gone** (a plain noindex page): Next has no "gone" for a page, so `frontend/proxy.ts`
  (matcher `/tours/:slug`, no cookie ever set there) checks the slug's source-id suffix against an in-memory list of
  retired suffixes (`lib/goneTours.ts`, `GET /browse/catalog/retired`, refreshed every minute per instance in the
  background; AA-987: a request waits for the browse call, at most 1.5 s, only when the list is over 2 minutes old or
  was never loaded, so a retired tour answers 410 within 2 minutes on every instance; a failed refresh keeps the last
  list and makes nobody wait until its retry is due). The 410 is never kept by the CDN (CloudFront caches no
  page; browser 60 s), so a restored tour comes back as fast. The browse Lambda reads the CIS tombstone `catalog.v_tour_retired` (CIS 274) and
  answers `/browse/catalog/tours/{slug}` 410 for a retired key too (the page shows 404 until the proxy list catches
  up). A **paused** key stays **404** (temporary). A **superseded** version needs nothing: the slug suffix is the
  stable `source_id`, so the old slug finds the current version and the page permanent-redirects (308) to its slug.
  A tombstone that cannot be read (before CIS 274, grant missing) degrades to the pre-L6 404.
- `/sign-in` and `/trips` are retired (AA-1115): the traveller sign-in and My Trips pages, their account BFF and
  Cognito client are gone (see "Traveller sign-in in the BFF"); both paths are the 404 page and stay reserved
  (`lib/tenantSlug.ts` `RETIRED_PATH_SLUGS`), so an old link never opens a tenant's site.
- `/privacy` and `/terms` (AA-886): **draft** legal pages (static, `noindex`, not in the sitemap) built on
  `components/site/LegalPage.tsx`, which always shows a "Draft — pending legal review" banner. Paths and
  the draft label live in `lib/legal.ts`; the site footer and the contact form in `TripPanel` (the only
  form that collects personal data) link both pages. Every factual sentence must match what the code
  does; open legal points stay `[to be confirmed]` until counsel approves the text.
- Kit pages use `frontend/ui/` (tokens copied from the CIS kit with the same values, light +
  dark via `<html data-theme>`, localStorage `tp_theme`); the planner keeps its light `aa-*` palette.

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
  (`catalog.v_tour_component` joined to `catalog.v_destination`, `cover_photo_path` as the CIS photo URL), no point,
  CDN-cacheable: the trip panel's photos and icons and the share view read it. Since S307 (AA-1209) the found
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
- **`tp_retention_outbox_redact`** (`backend/jobs/outbox_redact.py`, DM-6.6 / DM-7.2): outbox rows older than 90 days
  get `payload` rebuilt from an allowlist (`backend/jobs/redact.py`, AA-Booking's `bk_retention_inbox_redact` rule plus
  `customer.identity`): name, email, phone, identity and custom day notes nulled, unknown keys dropped; `redacted_at`
  set; row, `idempotency_key` and `schema_version` kept, so AA-Booking's dedupe and the outbox's own `ON CONFLICT` keep
  working. DRY RUN by default; the daily run stays a DRY RUN until a manual live run of the same window succeeded, then
  runs live and HOLDs above 2x the last live run. `manual_override` + `older_than_days` counts younger rows in a DRY
  RUN anywhere; a live override needs `RETENTION_OVERRIDE_ENABLED=true` on Dev (Terraform, default off).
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
  readable marker view (`catalog.v_tenant_erasure_v1`, `catalog.v_tenant_account_v1`, feature-detected by column; one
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
    advisor_demo}`, 60 s cache; AA-1264 added the hand-off switch, read by the planner pages through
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
  assembly reader resolves the ids it is given through `backend/shared/component_ids.py` first. **Ids a CIS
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
- **Jobs path (system scope).** The jobs Lambda (same login role `tripplanner`) binds no tenant. The two kinds that
  touch a tenant table, `tp_retention_outbox_redact` and `tp_lead_deliver`, open `tenant.system_scope(conn, op=KIND)`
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
  trading name, kind, launcher, the BO-8 badge flag, theme (kit token -> `#rrggbb`, filtered again here) and locale.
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
  tour; the map's country filter keeps every country with experiences. The map, search and the trip's coverage still
  read AA's graph on an agency's planner (the per-tenant graph of ADR 0019 S278 is later).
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
    unreadable view still pauses AI). Prompt `_SYSTEM` / `_build_user` in `backend/assembly/plan_chat.py`;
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
  (lane S277 l33, `docs/implementation-notes/AA-1041-l33.md`). The chat writes
  no trip state: "Apply to my trip" runs `remove` + `apply-route`. Money gates before every model call: the chat's
  month caps (tp-029 `tripplanner.ai_spend_month`, `TP_PLAN_CHAT_MONTHLY_CAP_USD` for the app and
  `TP_PLAN_CHAT_TENANT_MONTHLY_CAP_USD` per tenant, 2 USD each by default), then `budget_status` (daily app caps, the
  tenant's AI budget); fail closed. At a cap: 200 `{status: "paused", reason: "budget"}`, the planner closes the
  composer with a plain line; AI off / provider down / unreadable spend: `reason: "unavailable"`. UI:
  `components/PlanChat.tsx`, a "Plan with chat" tab of the desktop side panel and a "Chat" view on a phone.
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

## Logs, request ids and errors (AA-871)

- **One request id end to end.** The BFF (`frontend/lib/requestId.ts`) keeps a well-formed incoming `x-request-id`
  (`[A-Za-z0-9._:-]{1,128}`) or makes a UUID, sends it to the Lambda as `x-request-id` and echoes it on its response.
  The Lambda (`backend/shared/observability.py`, `instrument()` around both handlers) takes that header, else API
  Gateway's `requestContext.requestId`, else the Lambda `aws_request_id`; it binds it to every log line of the
  invocation and echoes it as `x-request-id`. The ISR catalog reads (`lib/catalog.ts`) send no id: a per-request header
  would change Next's data-cache key; the Lambda then uses API Gateway's id.
- **Lambda log lines are JSON.** The existing `{"evt": ...}` lines go through `observability.emit()` (same fields,
  then the bound `request_id` / `aws_request_id`); stdlib `logging` calls are rendered as JSON by the root handler set
  up on the first invocation; the former plain-text `[llm_gateway]` / `[narration_cache]` prints are `llm_gateway_note`
  / `narration_cache_skipped` lines. One `request_completed` line per invocation: method, **route name** (never the
  path: it carries trip and session ids), status, `duration_ms`. Everything passes `backend/shared/scrub.py` (a copy of
  AA-Booking's: e-mails, `+` phones, Bearer tokens, JWTs, key-like query values, PII-named keys). BFF: one
  `{"evt":"bff_upstream","route","op","status","ms","request_id"}` line per upstream call (the web task's log group `/ecs/aa-tripplanner-dev-web`).
- **Sentry, only when a DSN is found.** Lambdas: the `SENTRY_DSN` env (local, tests) or, on Lambda with no env value,
  the secret `tripplanner/<ENVIRONMENT>/sentry-dsn` read by name once per cold start (same pattern as the edge key; no
  DSN in the Lambda env; Infra creates the shell and grants the read); no value / failed read = Sentry off, logged as
  `sentry_disabled` with the reason, requests unaffected. Errors only (no tracing, no auto-enabled integrations),
  `send_default_pii=False`, no frame locals, no request data, an isolation scope per invocation (a warm container
  carries nothing over), exception messages of asyncpg / pydantic / jsonschema / json dropped (they echo input values),
  the rest scrubbed; captured: unhandled errors (re-raised) and the assembly catch-all 500. `release` = `backend/GIT_SHA`
  (written by `package_lambdas.sh` from the deployed commit) or `GIT_SHA`; tag `version` = the release (AA-891). `SENTRY_REQUIRED=true` without a DSN fails
  every invocation (the missing-DSN guard; off by default). Live check: a direct `lambda invoke` with
  `{"sentry_test": true}` (not reachable over HTTP) raises `SentryTestError`, which must appear in Sentry with its fake
  e-mail shown as `[email]`. Next.js: `frontend/instrumentation.ts` `onRequestError`
  posts server-side errors with a dependency-free reporter (`lib/sentryLite.ts`, no `@sentry/nextjs`): no browser
  errors, no source maps, no headers / query / body; `release` = `SENTRY_RELEASE` (the image's commit),
  `environment` = `SENTRY_ENVIRONMENT` (task env).

## Deploy & CI

- **Frontend**: ECS Dev behind CloudFront, deployed by `.github/workflows/deploy-web-dev.yml` on a merge to `main` that
  touches `frontend/**` (PR: the `preview` job checks the image in the runner). The Vercel project and its deploy
  workflow were retired (AA-1038).
- **Backend Lambdas**: deployed via GitHub Actions assuming the OIDC role
  `aa-tripplanner-dev-app-deploy` (an Infra-owned IAM role). The role's trust is scoped to this
  repo through the org OIDC subject
  `repo:AdventureAsia365-Ecosys*/AA-TripPlanner-Web*:*` — see AA-CIS-Infra's `tripplanner.tf`.
- Because the org has "include repo ID in the OIDC subject" enabled, the trust uses the
  `AdventureAsia365-Ecosys*/...` wildcard form; a plain `repo:Ecosys/...` subject fails
  AccessDenied. This is the same OIDC fact that AA-588 corrected in Infra.
- **Deploy after CI + smoke (AA-879)**: `deploy-lambdas.yml` calls the whole `ci.yml` (reusable via
  `workflow_call`) as its `ci` job; `deploy` has `needs: ci`. After the update the `verify` job runs the read-only
  smoke rows through the production BFF (`/api/browse?resource=countries` with a cache-buster → 200 + countries;
  `/api/trip?resource=coverage&trip_id=<all-zero UUID>` → the Lambda's 404 `{"error": "not found"}` passed
  through (AA-909); `/api/trip?trip_id=<all-zero UUID>` → the BFF's 200 empty trip (AA-837)), so a broken
  Lambda turns the run red.
- **Post-deploy verify (AA-993 V4, root ADR 0016 D3)**: `.github/workflows/post-deploy-verify.yml` (app `web` |
  `lambdas`; `workflow_call` from the deploy workflows, `workflow_dispatch` with `expected_sha` from `main`), script
  `.github/scripts/post_deploy_verify.sh`, rows `.github/verify/{web,lambdas}.rows`. Web, after every verified ECS
  deploy (job `release` of `deploy-web-dev.yml`): `GET https://tripplanner.lumiguides.it.com/api/health` → 200 with
  `git_sha` = the deployed commit (`github.sha`) and `version` = its manifest. Lambdas: each function `Active`, `LastUpdateStatus`
  `Successful`, `CodeSha256` = the uploaded zip, whose S3 metadata `git-sha` / `app-version` = the deployed commit /
  version (written by the upload step), plus the smoke rows above. Red/green only, table in the job summary; a
  `result` job per deploy workflow is red when the deploy or verify did not succeed (Deploy Web Dev: verify and
  release may skip only while the service runs no task). A PR that adds a route or Lambda worth guarding adds a row.
- **Code-health ratchets** (AA-1097; `.github/scripts/code_health.py`, limits and exemptions with reasons in
  `.github/code-health.json`): a new function over cyclomatic complexity 10 (Python: ruff C901, in "Backend (pytest)";
  TypeScript: ESLint `complexity`, in "Frontend (lint + build)") or a new source file over 800 lines (tests included;
  the vendored kit core and `backend/aa_llm` exempt) fails; today's offenders sit in `.github/code-health-baseline.json`,
  may not get worse, and the baseline only shrinks: after an improvement run `python3 .github/scripts/code_health.py
  update` and commit it. `scripts/pre-push.sh` runs it too.
- **Merge queue, coverage floor, rollback (AA-1119)**: `ci.yml` and `pr-title.yml` run on `merge_group` (and
  `secret-scan.yml`'s `gitleaks` from the second AA-1119 PR); the ruleset copy is `.github/rulesets/main-merge-queue.json`
  (applied by the tech lead, with strict required checks). "Backend (pytest)" fails below `fail_under` in
  `backend/.coveragerc` (90.0, measured 90.31 % on 24/11/2026), and `.github/scripts/coverage_floor.py` refuses a lower
  floor than the base's. A red `verify` or `release` of `deploy-web-dev.yml` rolls the service back to the revision it
  ran before the deploy (`.github/scripts/ecs_smoke_rollback.py`, refused when unsafe) and opens a `deploy-smoke-red`
  issue.
- **CI checks**: required "Backend (pytest)", "Frontend (lint + build)", "Migrations (lint, PG 15
  replay)" (on a PR it also refuses an added line naming a migration by an old number after a renumber,
  `.github/scripts/migration_refs.py`, AA-1024 l22; a history note carries `old-mig-ok`; and an added tp-NNN that is not main max + 1 on the main of the run, or that an older open PR also adds under another name, `.github/scripts/migration_numbers.py`: a pull_request step only, not run in the merge queue, so re-run the PR's CI after another migration PR merged); plus "Security Audit" (AA-879: pip-audit on `backend/requirements.txt`, failing). Secret scan
  (AA-981 follow-up): `secret-scan.yml`, check "gitleaks" on every PR (lines the PR adds, rules and baseline from
  the base branch) and "gitleaks full history" (`secret-scan-history.yml`) nightly / on push to `main` (branches, tags, pull
  request heads);
  rules in `.gitleaks.toml` (same as the root repo), reviewed findings pinned in `.gitleaksignore`; a PR that
  changes either file, either secret scan workflow, `.github/CODEOWNERS` or any `.gitattributes`, or adds an inline
  `gitleaks:allow`, needs the label
  `secret-scan-baseline-reviewed` after the last push (any later push, reopen or label change removes it). Merge
  commits (remerge diff), renames and type changes are scanned too, every file as text. A red result means the
  value is public: rotate it, even if it was force-pushed away. False positives: prefer a narrow allowlist in `.gitleaks.toml`; a
  commit fingerprint does not survive the squash merge (header of `.gitleaksignore`).
  The PR check runs on `pull_request_target`: GitHub always runs the base branch's copy of the workflow and the PR
  head is only read as data, so a PR cannot change the check that judges it. It also scans a squash preview of the PR
  (what the squash merge writes), and it fails when another workflow has a job named `gitleaks`. `.gitleaks.toml`
  carries a copy of the gitleaks v8.30.1 default rules and no path allowlist, so every file is scanned (`.svg`,
  `go.sum`, `node_modules/`, images, lock files); UTF-16 files are transcoded to UTF-8 and scanned too.
- **Security headers (AA-879, AA-876)**: `.github/scripts/check_security_headers.sh` (plain curl, optional
  `RESOLVE` pin) in `deploy-web-dev.yml`: on the PR's preview image (`/privacy`) and on the public host through the
  distribution (`/`). A missing header or no answer fails (tests: `.github/scripts/test_check_security_headers.py`,
  run in "Backend (pytest)"). The Vercel Deployment Protection branches left with the Vercel project (AA-1038).
- **Releases (AA-891)**: release-please in manifest mode (`release-please-config.json`,
  `.release-please-manifest.json`, `CHANGELOG.md`, tags `vX.Y.Z`, `bump-minor-pre-major`), run by
  `.github/workflows/release-please.yml` on push to `main` in the environment `ci-bot` with an `aa-ecosys-ci-bot`
  App token (so the release PR gets its checks). The manifest is the only version file (the frontend `package.json`
  has none). A release commit touches only root files, so it deploys nothing; a build reports the manifest version
  of its commit: Lambdas `version` next to `git_sha` on log lines and as a Sentry tag (`backend/VERSION`, written
  by `package_lambdas.sh`); web app `GET /api/health` → `{"status","service","version","git_sha"}` (`APP_VERSION` /
  `GIT_SHA` baked into the image by `deploy-web-dev.yml`).

## Contracts with other apps

| Other side | This repo reads | This repo writes | Granted by |
|---|---|---|---|
| AA-CIS-App (catalog, AA-812) | `catalog.v_tour`, `v_tour_day`, `v_tour_place`, `v_tour_photo`, `v_destination`, `v_destination_photo` (contract `catalog.tour.v1`); photo URLs = `CIS_PUBLIC_API_BASE` + path | — | CIS migration 225 |
| AA-CIS-App (tenants, AA-1038 R5 slice 2) | `catalog.v_tenant_tripplanner_v1` (contract `tenant.entitlements.v1` 1.4: `tenant_id`, `slug`, `name`, `kind`, `account_status`, `in_service`, `served`, `tp_launcher`, `tp_branding`, `theme`, `locale`), read by the browse Lambda's `/browse/tenant/{slug}` for the `/{slug}` path; unreadable = every slug 404; 1.8 (AA-1090) `custom_domains` read by `/browse/tenant-host/{host}` for an agency's own domain (absent = every host 404) | — | CIS migration 379, 428 (SELECT to `tripplanner` only) |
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
| AA-CIS-App (tenant offboarding, AA-1093) | `catalog.v_tenant_erasure_v1` (contract `tenant.erasure.v1` ErasureRequestRow: `request_id`, `tenant_id`, `phase`, `round`, `opened_at`, `approval_expires_at`, `is_pilot`, `is_synthetic`, `app`, `step_status`, `not_before`, `approved_plan_hash`, `updated_at`), feature-detected by column, read by the jobs Lambda's `tp_tenant_erase` (op `erasure_feed` every 5 minutes, and the daily tick); `catalog.v_tenant_account_v1` markers when granted | — (CIS **reads** `tripplanner.v_tenant_erasure_report_v1`, contract ErasureReportRow: report, request, tenant, app, round, mode, status, error code, plan hash, tables, blockers, census, job, time; ids, codes, counts and hashes only) | tp-030 / tp-031 grant `cis_app` SELECT on the report view only; the CIS view's grant to `tripplanner` comes with its CIS migration |
| AA-CIS-App (admin-editable settings, AA-1096 lane L5) | `catalog.v_app_settings_v1` (`app`, `key`, `value` jsonb, `version`, `tenant_id`, `effective_from`: per key the platform value in force, else the CIS default as version 0, plus a row per tenant override), read by `backend/shared/settings.py` (cached 25 s per container; feature-detected: 42P01 / 42501 = the code default of `backend/config.py`, equal to the CIS seed; no env var takes part since AA-1096 l5). The `tripplanner.*` keys (visitor rate limits, planning chat monthly caps, lead cap per tenant, lead hold, narration cache TTL and max_tokens, planning chat steps and max_tokens, the two hand-off switches, the planner search floors of CIS 511, the planner trip-length range of CIS 516) are edited on the CIS admin page Platform › Settings, TripPlanner tab; the daily AI cap is the app profile row above, not a setting. Jobs Lambda op `settings` reports what a container serves | — | CIS 414 (definitions, app profile budget 5.0) and 415 (the view, SELECT to `tripplanner` only; it shows a reader its own app's rows only) |
| AA-CIS-App (AI notices, AA-1126 L2 / L4) | — | `tripplanner.outbox` events `ai.allowance_used` (an agency's monthly AI sessions, plan key `tp.ai_sessions`, are used up: one per tenant and UTC month, `backend/shared/tenant_sessions.py`) and `ai.spend_degraded` (a spend / AI budget / AI sessions check degraded under the prod spend rules: one per check and UTC day, `backend/shared/spend_bell.py`); idempotency key `<event>:<key>`, payload without personal data (tp-034 CHECK). CIS **reads** them through `tripplanner.v_ai_notices_v1` and writes its own bell rows (agency Content studio bell, admin bell). TripPlanner never writes a CIS table besides the ledger (data standards DM-5.4; CIS 274 / 351 guards) | tp-034 grants `cis_app` SELECT on the view only |
| AA-CIS-Infra | — | — | owns the Lambdas, API Gateway, OIDC deploy role, secrets and the DB Migrate workflow that applies `migrations/` |

Schema owners and version keys: `AA-Ecosys/docs/database/schema-ownership.md`.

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
