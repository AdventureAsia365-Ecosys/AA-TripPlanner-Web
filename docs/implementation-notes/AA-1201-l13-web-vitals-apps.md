# AA-1201 — Web Vitals: TripPlanner wiring (lane l13-web-vitals-apps, S305; first written in S304 lane l9)

The kit reporter and the CIS side (ingest, table CIS 522, admin page Platform › Web Vitals) live in AA-CIS-App; this PR
only wires the TripPlanner web to them, the same way the CIS admin is wired. The kit core came in with today's Kit Sync
PR; this branch restarts the unmerged S304 lane l9 branch from the current main. Lighthouse CI for `/plan` is not part
of this slice.

## Decisions

- The kit tokens profile (the files TripPlanner receives) now also holds `webVitals.ts` and `WebVitalsReporter.tsx`
  (CIS change in `check-kit-copy.mjs` TOKENS_PROFILE), so TripPlanner reports with the same code as the other apps.
- The root layout mounts the kit `WebVitalsReporter` on `/api/web-vitals` (`lib/webVitalsRoute.ts WEB_VITALS_ROUTE`), a
  server route of this app. The browser never calls CIS. On an agency's own domain `/api/*` passes unchanged
  (`lib/tenantHost.ts` PASS_PREFIXES), so the same route serves it.
- The route logic is `handleWebVitals()` in `lib/webVitalsRoute.ts` (S305: moved out of the route file so the node
  tests run the real handler, not regexes over its source); `app/api/web-vitals/route.ts` only wraps it in
  `withApiErrors`. A body the browser stops sending mid-way is a 204 too, never the 500 of `withApiErrors`.
- The route refuses a request from another site (`lib/guestToken.ts isSameOrigin`), takes the site origin from the
  Origin header of this host (else https plus the forwarded or plain Host, `reportOrigin`), calls the kit
  `forwardBody()` with app `tripplanner` and `GIT_SHA`, and posts with `forwardReport()` to the CIS ingest under
  `CIS_PUBLIC_API_BASE` (the base the tour preview read already uses). It is wrapped in `withApiErrors` and posts from
  `lib/` (the `/api` route guards of `lib/apiError.test.ts` and `lib/jsonResponse.test.ts`).
- It answers 204 whatever CIS answers (a dropped report must never be a console error of a page) and 403 only to a
  request from another site. No guest cookie: `proxy.ts` acts only on the planner and trip paths.

## Changed

- Nothing against the issue.

## Tradeoffs

- An agency's own domain reports only once its host is in the CIS setting `cis.web_vitals.allowed_origin_hosts`; until
  then CIS refuses its reports (403) and the route still answers 204. The CIS setting is the one place to allow it.
- No per-visitor limit here: CIS limits per caller address and app (`cis.web_vitals.ingest_requests_per_minute`).

## Should know

- TripPlanner never had a `bff/web-vitals` route on main (no such path in the history of any branch); the only earlier
  route was the unmerged S304 lane l9 branch, written before the Kit Sync, which this PR replaces. `/api/*` is the
  TripPlanner BFF convention.
- The Dev host `tripplanner.lumiguides.it.com` is a sub-domain of `lumiguides.it.com`, which the default of the CIS
  setting `cis.web_vitals.allowed_origin_hosts` already allows; no setting change is needed on Dev. A report from any
  other host (a preview host, an agency domain not in the list) is refused by CIS and still answered 204 here.
- CSP: the browser posts same-origin only, so `connect-src 'self'` (next.config.mjs) covers it; nothing new.
- Test: `frontend/lib/webVitalsRoute.test.ts` (`npm test`).
- Live check after deploy: browse 5-10 TripPlanner pages, then the CIS page Platform › Web Vitals (or
  `GET /api/admin/platform/web-vitals?days=1` on the CIS admin) lists app `tripplanner` with samples.
