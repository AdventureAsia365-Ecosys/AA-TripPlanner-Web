// AA-1181 (b) — the TripPlanner preview of a hand-made tour (lib/tourPreview.ts, app/preview/tours/[token]):
//   1. the cross-language vector CIS signs (AA-CIS-App tests/unit/test_aa1181_tripplanner_preview.py VECTOR) verifies;
//   2. tampered, foreign-key, raw-secret and malformed tokens are invalid; expiry; no secret = shape only;
//   3. CIS refusals map to invalid / expired / stale / unavailable, a made-up token never reaches CIS;
//   4. the document becomes the tour page's TourDetail (no price, cover first, country slug);
//   5. the page: noindex meta, no-store / noindex / no-referrer headers on /preview/*, robots, reserved slug, the view
//      hides every booking and advisor action and the structured data in preview, the 404 of the segment.
//   6. a signed token claiming an impossible life (> the setting max, issued in the future) is invalid;
//   7. an error report never holds the token (Sentry URL and message keep a 12-character prefix);
//   8. the static map still loads on a preview: the map image sends only the origin (referrerPolicy strict-origin, the
//      Mapbox token is URL-restricted) on preview and published pages alike, while the page stays no-referrer;
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import nextConfig, { PREVIEW_PAGE_HEADERS } from "../next.config.mjs";
import { buildEvent, redactPreviewToken } from "./sentryLite.ts";
import {
  PREVIEW_CONTRACT, PREVIEW_MAX_LIFETIME_S, checkPreviewToken, cisPreviewUrl, failureOf, formatPreviewExpiry, getTourPreview,
  previewTourDetail, type TourPreviewDoc,
} from "./tourPreview.ts";
import { RESERVED_TENANT_SLUGS } from "./tenantSlug.ts";
import { robotsFor } from "./siteMode.ts";
import { STATIC_MAP_REFERRER_POLICY } from "./staticMap.ts";

const SECRET = "vector-secret-aa1181";
const TOUR = "11111111-1111-4111-8111-111111111111";
const VECTOR =
  "tp1.eyJlIjoyMDAwMDAwMDAwLCJpIjoxOTk5OTk4MjAwLCJuIjoiQUFBQUFBQUFBQUFBIiwidCI6IjExMTExMTExLTExMTEtNDExMS04MTEx" +
  "LTExMTExMTExMTExMSIsInYiOiIwMTIzNDU2Nzg5YWJjZGVmIn0.MREHh7BHPVGSHZVW55kDDTnNv_qqnt5wjXSzT9vCySM";
const src = (p: string) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

test("1. the CIS vector verifies with the shared secret", () => {
  const r = checkPreviewToken(VECTOR, SECRET, 1_999_999_000);
  assert.deepEqual(r, { ok: true, claims: { tourId: TOUR, version: "0123456789abcdef", expiresAt: 2_000_000_000, issuedAt: 1_999_998_200 } });
});

function resign(head: string, key: Buffer | string): string {
  return `${head}.${createHmac("sha256", key).update(head).digest("base64url")}`;
}

test("2. invalid tokens, expiry and the shape-only mode", () => {
  const head = VECTOR.slice(0, VECTOR.lastIndexOf("."));
  const forged = Buffer.from(JSON.stringify({ e: 2_100_000_000, i: 1, n: "x", t: TOUR, v: "0123456789abcdef" })).toString("base64url");
  for (const token of [
    null, "", "tp1", "x".repeat(600), VECTOR.replace("tp1.", "tp2."), `${head}.${"A".repeat(43)}`,
    `tp1.${forged}.${VECTOR.slice(VECTOR.lastIndexOf(".") + 1)}`,
    resign(head, SECRET),                       // signed with the raw secret, not the preview sub-key
    resign(head, "another-secret"),
  ]) {
    assert.deepEqual(checkPreviewToken(token, SECRET, 1_999_999_000), { ok: false, reason: "invalid" }, String(token));
  }
  assert.deepEqual(checkPreviewToken(VECTOR, SECRET, 2_000_000_000), { ok: false, reason: "expired" });
  assert.deepEqual(checkPreviewToken(VECTOR, "another-secret", 1), { ok: false, reason: "invalid" });
  // the secret not set here: the shape only, CIS decides
  assert.deepEqual(checkPreviewToken(VECTOR, "", 2_100_000_000), { ok: true, claims: null });
  assert.deepEqual(checkPreviewToken("tp1.short.x", "", 0), { ok: false, reason: "invalid" });
});

test("3. CIS answers, and a made-up token never reaches CIS", async () => {
  assert.equal(failureOf(404, "preview_not_found"), "invalid");
  assert.equal(failureOf(410, "preview_expired"), "expired");
  assert.equal(failureOf(410, "preview_stale"), "stale");
  assert.equal(failureOf(503, "preview_unavailable"), "unavailable");
  assert.equal(failureOf(500, null), "unavailable");
  assert.equal(cisPreviewUrl(VECTOR, "https://cis.example/"), `https://cis.example/content/tour-previews/${VECTOR}`);

  const saved = process.env.CATALOG_REVALIDATE_SECRET;
  const calls: string[] = [];
  const fake = (status: number, body: unknown, code: string | null = null) =>
    (async (url: string | URL | Request) => {
      calls.push(String(url));
      return new Response(JSON.stringify(body), { status, headers: code ? { "x-error-code": code } : {} });
    }) as typeof fetch;
  try {
    process.env.CATALOG_REVALIDATE_SECRET = SECRET;
    assert.deepEqual(await getTourPreview("tp1.made.up", fake(200, {})), { ok: false, reason: "invalid" });
    assert.equal(calls.length, 0);
    delete process.env.CATALOG_REVALIDATE_SECRET;   // the vector expired in 2033: check shape only, CIS decides
    assert.deepEqual(await getTourPreview(VECTOR, fake(410, {}, "preview_stale")), { ok: false, reason: "stale" });
    assert.deepEqual(await getTourPreview(VECTOR, fake(200, { contract: "other", version: 1 })), { ok: false, reason: "unavailable" });
    const ok = await getTourPreview(VECTOR, fake(200, DOC));
    assert.ok(ok.ok && ok.doc.title === "Quiet Valley Loop");
    assert.equal(calls.length, 3);
    const thrown = await getTourPreview(VECTOR, (async () => { throw new Error("down"); }) as typeof fetch);
    assert.deepEqual(thrown, { ok: false, reason: "unavailable" });
  } finally {
    if (saved === undefined) delete process.env.CATALOG_REVALIDATE_SECRET;
    else process.env.CATALOG_REVALIDATE_SECRET = saved;
  }
});

const DOC: TourPreviewDoc = {
  contract: PREVIEW_CONTRACT, version: 1,
  preview: { expires_at: "2026-11-30T10:30:00+00:00", issued_at: "2026-11-30T10:00:00+00:00", draft_version: "0123456789abcdef", state: "draft" },
  source_system: "cis", source_id: TOUR, tour_id: TOUR, title: "Quiet Valley Loop", subtitle: "Two easy days",
  summary: "Wording summary", description: null, highlights: ["Lantern streets"], country: "Viet Nam", country_iso2: "VN",
  duration_raw: "2 days 1 night", duration_days: 2, activities: [], inclusions: "Guide", exclusions: "Flights",
  best_time_to_go: "Feb to Apr", group_size: "2-8 travellers", itinerary_text: "Day 1 — Arrive\nLanterns.",
  cover_url: "https://cis.example/content/photos/a?size=large", photo_count: 1, published_at: null,
  updated_at: "2026-11-30T09:00:00", days: [{ day_number: 1, title: "Arrive", body: "Lanterns.", places: ["Hoi An"] }],
  places: [{ day_number: 1, position: 1, place_name: "Hoi An", place_display_name: null, destination_id: "d1",
    destination_name: "Hoi An", lat: 15.88, lng: 108.33, activity_types: [], located_by: "geoapify", precision: "point" }],
  photos: [{ photo_id: "a", path: "/content/photos/a", place_label: "Old town", width: 1600, height: 900, position: 1,
    url: "https://cis.example/content/photos/a?size=large", url_small: "https://cis.example/content/photos/a?size=small" }],
};

test("4. the document as the tour page's TourDetail", () => {
  const t = previewTourDetail(DOC);
  assert.equal(t.title, "Quiet Valley Loop");
  assert.equal(t.country_slug, "viet-nam");
  assert.equal(t.from_price, null);
  assert.equal(t.slug, "");
  assert.equal(t.cover_source, "tour");
  assert.equal(t.photos[0].url_small, "https://cis.example/content/photos/a?size=small");
  assert.equal("path" in t.photos[0], false);
  assert.deepEqual(t.days, DOC.days);
  assert.equal(formatPreviewExpiry(DOC.preview.expires_at), "10:30 UTC, 30 Nov 2026");
  assert.equal(formatPreviewExpiry("nonsense"), "");
});

test("5. the page is never indexed, cached or a tenant, and offers no booking", async () => {
  const page = src("app/preview/tours/[token]/page.tsx");
  assert.match(page, /export const dynamic = "force-dynamic";/);
  assert.match(page, /robots: \{ index: false, follow: false, nocache: true/);
  assert.match(page, /notFound\(\)/);
  assert.match(page, /preview=\{\{ expiresAt: res\.doc\.preview\.expires_at \}\}/);
  const rules = (await nextConfig.headers?.()) ?? [];
  const last = rules.at(-1) as { source: string; headers: { key: string; value: string }[] };
  assert.equal(last.source, "/preview/:path*");
  assert.deepEqual(last.headers, PREVIEW_PAGE_HEADERS);
  const h = new Map(PREVIEW_PAGE_HEADERS.map(({ key, value }) => [key, value]));
  assert.equal(h.get("X-Robots-Tag"), "noindex, nofollow, noarchive");
  assert.equal(h.get("Cache-Control"), "private, no-store, max-age=0");
  assert.equal(h.get("Referrer-Policy"), "no-referrer");
  for (const live of [true, false]) {
    const r = robotsFor(live, "https://x").rules as { disallow: string[] }[];
    assert.ok(r[0].disallow.includes("/preview/"));
  }
  assert.ok(RESERVED_TENANT_SLUGS.has("preview"));
  // The shared view: in preview the banner, the note instead of the card, no JSON-LD, no CTA band, no sticky bar.
  const view = src("components/site/TourDetailView.tsx");
  assert.match(view, /return preview \? <PreviewBanner expiresAt=\{preview\.expiresAt\} \/> : <JsonLd data=\{tripJsonLd\(t, points\)\} \/>;/);
  assert.match(view, /<PageMarks t=\{t\} points=\{points\} preview=\{preview\} \/>/);
  assert.match(view, /aside=\{preview \? <PreviewNote \/> : <CtaCard t=\{t\} \/>\}/);
  assert.match(view, /!preview && t\.days\.length >= CTA_BAND_MIN_DAYS && \(/);
  assert.match(view, /\{!preview && <MobileCtaBar t=\{t\} \/>\}/);
  // planHref (the planner and advisor links) only appears in the booking parts hidden above
  const uses = [...view.matchAll(/planHref\(t/g)].length;
  assert.equal(uses, 7, "planHref: its definition, CtaCard 2, CtaBand 2, MobileCtaBar 2");
  const banner = src("components/site/PreviewBanner.tsx");
  assert.match(banner, /role="status" data-testid="preview-banner"/);
  assert.match(banner, /Preview — not published\./);
  assert.match(src("app/preview/tours/[token]/not-found.tsx"), /This preview link no longer works/);
});

function mint(claims: Record<string, unknown>, secret = SECRET): string {
  const key = createHmac("sha256", secret).update("aa.tour-preview.v1").digest();
  const head = `tp1.${Buffer.from(JSON.stringify({ n: "nonce-x", t: TOUR, v: "0123456789abcdef", ...claims })).toString("base64url")}`;
  return `${head}.${createHmac("sha256", key).update(head).digest("base64url")}`;
}

test("6. a signed token with an impossible life is invalid (mirrors CIS verify)", () => {
  const now = 1_999_998_200;
  assert.equal(PREVIEW_MAX_LIFETIME_S, 240 * 60);
  assert.deepEqual(checkPreviewToken(mint({ i: now, e: now + 240 * 60 + 1 }), SECRET, now), { ok: false, reason: "invalid" });
  assert.deepEqual(checkPreviewToken(mint({ i: now + 61, e: now + 600 }), SECRET, now), { ok: false, reason: "invalid" });
  assert.equal(checkPreviewToken(mint({ i: now, e: now + 240 * 60 }), SECRET, now).ok, true);
  assert.equal(checkPreviewToken(mint({ i: now + 60, e: now + 600 }), SECRET, now).ok, true);
  assert.deepEqual(checkPreviewToken(mint({ i: "x", e: now + 60 }), SECRET, now), { ok: false, reason: "invalid" });
});

test("7. an error report never holds the token", () => {
  assert.equal(redactPreviewToken(`/preview/tours/${VECTOR}`), `/preview/tours/${VECTOR.slice(0, 12)}~redacted`);
  assert.equal(redactPreviewToken("/preview/tours/[token]"), "/preview/tours/[token]");
  const ev = buildEvent(new Error(`tour preview failed for ${VECTOR}`),
    { path: `/preview/tours/${VECTOR}?x=1`, method: "GET", headers: {} },
    { routePath: "/preview/tours/[token]", routeType: "render" }, {}) as {
      request: { url: string }; tags: Record<string, string>; exception: { values: { value: string }[] } };
  const text = JSON.stringify(ev);
  assert.ok(!text.includes(VECTOR) && !text.includes(VECTOR.slice(VECTOR.lastIndexOf(".") + 1)));
  assert.equal(ev.request.url, `/preview/tours/${VECTOR.slice(0, 12)}~redacted`);
  assert.equal(ev.tags.route, "/preview/tours/[token]");
  assert.match(ev.exception.values[0].value, /tp1\.eyJlIjoy~redacted/);
});

test("8. the static map loads on a preview: origin-only Referer on the map image, page stays no-referrer", async () => {
  // Mapbox's URL restriction needs the site's origin; strict-origin sends https://<host>/ only, never the token path.
  assert.equal(STATIC_MAP_REFERRER_POLICY, "strict-origin");
  const map = src("components/site/StaticMap.tsx");
  assert.match(map, /<NearViewImage\s+src=\{url\}[^>]*\sreferrerPolicy=\{STATIC_MAP_REFERRER_POLICY\}[^>]*\/>/);
  // NearViewImage keeps referrerPolicy in ...rest and spreads it on both the lazy <img> and its <noscript> copy.
  const img = src("components/site/NearViewImage.tsx");
  assert.match(img, /export default function NearViewImage\(\{ src, alt, className, \.\.\.rest \}: NearViewImageProps\)/);
  assert.doesNotMatch(img, /referrerPolicy/, "NearViewImage must not set or drop referrerPolicy itself");
  assert.equal([...img.matchAll(/<img\b[^>]*\{\.\.\.rest\}/g)].length, 2, "both <img> elements spread ...rest");
  // One map for both pages: the tour body (components/site/TourBody.tsx, AA-1344) renders the same StaticMap with no
  // preview branch around it (published tour and preview), and the destination page uses the same component.
  const view = src("components/site/TourBody.tsx");
  assert.match(view, /\{\(points\.length > 0 \|\| lines\.length > 0\) && \(\s*<section[^>]*aria-labelledby="route-map">/);
  assert.match(view, /<StaticMap points=\{points\} lines=\{lines\} route /);
  assert.match(src("app/destinations/[country]/page.tsx"), /<StaticMap points=\{points\}/);
  // The page-level policy on /preview/* is unchanged: header and meta both no-referrer.
  const h = new Map(PREVIEW_PAGE_HEADERS.map(({ key, value }) => [key, value]));
  assert.equal(h.get("Referrer-Policy"), "no-referrer");
  const rules = (await nextConfig.headers?.()) ?? [];
  const preview = rules.find((r) => r.source === "/preview/:path*") as { headers: { key: string; value: string }[] };
  assert.ok(preview.headers.some((x) => x.key === "Referrer-Policy" && x.value === "no-referrer"));
  assert.match(src("app/preview/tours/[token]/page.tsx"), /referrer: "no-referrer",/);
});
