# Frontend, theme and pages

> Detail page of [CONTEXT.md](../../CONTEXT.md): the Next.js frontend, the theme and contrast rules and the page list.
> Moved from CONTEXT.md on 15/12/2026 (AA-1353), unchanged except that relative links now start from this
> folder; edit it here and keep CONTEXT.md short.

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
  (14 days), with one table in the job summary. It also checks that the browser landed on the page asked for, that no
  form control is hidden in a row that scrolls sideways at 768 / 1024 / 1440 (a rail meant to scroll carries
  `data-scroll-rail`), and that the site icon is served (`e2e/visual/checks.ts`). It captures the public host `https://tripplanner.lumiguides.it.com`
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
- **A trip counts a tour's published days (AA-1439).** The trip panel and the share / print view count with
  `lib/tripDays.ts` `tripDayCount`, from the tour facts each stop carries (`tour_days`, `tour_first_stop_day`,
  `tour_last_stop_day`, `tour_stop_days`; backend `shared/tour_days.py`): a tour held whole (a stop on each of its
  pinnable days, as applying it pins) counts `catalog.v_tour.duration_days`, the number its card and page show, never
  one day per stop day; places pinned one by one count only the tour days from the first to the last held stop. The call to action names the agency ("Send to
  {agency}", "Send to your agency"), never "an advisor".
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
- `/{slug}/plan` of an agency opens on its own tours (AA-1343: `components/AgencyStart.tsx`, `lib/agencyStart.ts`);
  `?view=map` is the planner itself. The map and the panel load only when the planner opens. Details: `data-model.md`
  "The first screen". AA-1486: the agency's logo (`components/AgencyMark.tsx`, from `/photo-cdn/agency-logos/…`, on a
  plate that is white in both themes; a file that does not load gives the icon) and its introduction (a text node in
  place of the lead line). An agency without them keeps the page as it was.
- `/plan/shared#v=1&s=<component ids>` and `/{slug}/plan/shared#…` (AA-1041): the read-only share / print view of a
  trip. The fragment carries component ids only (never text, no trip id or guest token; `lib/shareTrip.ts`), the
  page reads the stops from `/browse/stops` (an id a CIS rebuild moved still answers, under the link's own id,
  AA-1428), prints with the browser ("Print or save as PDF") and builds an `.ics`
  from a start date the traveller picks. noindex; the tenant page resolves and brands like `/{slug}/plan`.
  AA-1347: the page is named from the trip's days and countries (`tripTitle`; the planner keeps no trip name), draws the
  stops on the tour pages' static map (`mapPoints`; `/browse/stops` gives the point, never of a place CIS hides), keeps
  every block above the day list at its final size while it loads (CLS < 0.1) and offers one next step: "Contact
  {agency}" on an agency's planner, "Send to your agency" on Adventure Asia's. It opens `/plan?shared=1#…`
  (`plannerHref`), where `components/SharedPrefill.tsx` puts the stops on the recipient's own trip (asking first when
  that trip has stops) and the planner's end action takes over. The link preview (`lib/brand.ts` `sharedTripMetadata`)
  is fixed per planner: the server never sees the fragment, so it can hold nothing of the trip. The words of the next
  step and the preview are the setting `tripplanner.shared_trip.wording` (`shared_trip` of `/browse/planner-settings`,
  `sharedTripWording`; the code words serve until CIS seeds the key); only `{agency}` is filled in.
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
  **same-origin** (AA-1480: with the CIS setting on the photo CDN the catalog sends the file URLs of every size, so there
  is no 302 to follow and only this rewrite is left) as `/photo-cdn/<path>?v=…`, an external rewrite in `next.config.mjs` to the CIS photo CDN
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
- **Legal page layout** (AA-1346): AA's legal pages and an agency's (`components/AgencyLegalPage.tsx`) render the kit
  `LegalDocument` (`ui/core`): draft banner, "In brief", contents rail from 1024 px (folded list below), 720 px text.
  An "In brief" line is a sentence of its section, word for word (`lib/legal.test.ts`). The AI cards at the top of the
  `ai` section come from `lib/aiUse.generated.json`, made from the public table of the root AI Use Register by
  `.github/scripts/gen_legal_annex.py` (a byte copy of AA-Partner's generator); the workflow `ai-register-sync.yml`
  (weekly, and on a pull request that touches the copies; it gates no deploy) fails when either copy is stale. An agency with the planning chat off does not show that card. Agents do not
  change the legal wording.
- Kit pages use `frontend/ui/` (tokens copied from the CIS kit with the same values, light +
  dark via `<html data-theme>`, localStorage `tp_theme`); the planner keeps its light `aa-*` palette.
