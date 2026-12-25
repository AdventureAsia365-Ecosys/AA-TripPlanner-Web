// AA-1181 (b) — the TripPlanner preview of a hand-made tour before it is published: /preview/tours/<token>.
//
// CIS (the content workspace, "Preview on TripPlanner") signs a short-lived link bound to the tour and to the draft as
// it is then; this page reads the draft from CIS with that token (GET <CIS>/content/tour-previews/<token>, contract
// catalog.tour.preview v1) and renders it with the public tour page's body (components/site/TourDetailView.tsx).
//
// The token: `tp1.<base64url JSON {t, v, e, i, n}>.<base64url HMAC-SHA256>`, signed with a sub-key of the shared
// CIS↔TripPlanner secret that already signs the catalogue purge notices (task env CATALOG_REVALIDATE_SECRET, same value
// as CIS `aa-cis/<env>/tripplanner-revalidate-hmac`): HMAC-SHA256(secret, "aa.tour-preview.v1"). This module checks the
// shape, the signature and the expiry before any call to CIS, so a made-up or expired link costs no request; CIS checks
// the same again and also the draft version (a change of the tour since the link was made: 410 preview_stale). With
// the secret unset here, only the shape is checked and CIS decides. A signed token claiming a life longer than the
// lifetime setting's maximum (240 min) or issued more than 60 s in the future is refused like a bad signature (CIS does
// the same). The app logs no request path; the Sentry reporter cuts the token to a 12-character prefix
// (lib/sentryLite.ts); CloudFront / ALB access logs keep the full path for the link's lifetime (infrastructure).
// Blast radius: whoever holds CATALOG_REVALIDATE_SECRET can mint preview tokens and read unpublished drafts, not only
// purge the cache.
//
// No next/* import here (npm test runs it). Server only: it reads server env and uses node:crypto.

import { createHmac, timingSafeEqual } from "node:crypto";
import type { CatalogPhoto, TourDetail, TourPlace } from "./catalogTypes";
import { slugify } from "./text.ts";

export const PREVIEW_CONTRACT = "catalog.tour.preview";
export const PREVIEW_SUBKEY_LABEL = "aa.tour-preview.v1";
export const PREVIEW_TOKEN_RE = /^tp1\.[A-Za-z0-9_-]{16,400}\.[A-Za-z0-9_-]{43}$/;
// The CIS API host, for the two calls the web task makes to CIS: this preview read and the Web Vitals ingest
// (lib/webVitalsRoute.ts). Never for a photo: photo URLs come finished from the catalog (AA-1480).
export const DEFAULT_CIS_PUBLIC_API_BASE = "https://api-cis.lumiguides.it.com";
// technical-constant: the max_value of CIS setting cis.content.manual_tour.preview_ttl_minutes (CIS 508), in seconds
export const PREVIEW_MAX_LIFETIME_S = 240 * 60;
// technical-constant: clock skew allowed between CIS (which issued the token) and this task
export const PREVIEW_CLOCK_SKEW_S = 60;
// technical-constant: how long the page waits for CIS before it shows the "not available" page
export const PREVIEW_FETCH_TIMEOUT_MS = 8000;

export type PreviewFailure = "invalid" | "expired" | "stale" | "unavailable";
export type PreviewClaims = { tourId: string; version: string; expiresAt: number; issuedAt: number };

export interface TourPreviewDoc {
  contract: string;
  version: number;
  preview: { expires_at: string; issued_at: string; draft_version: string; state: string };
  source_system: string;
  source_id: string;
  tour_id: string;
  title: string;
  subtitle: string | null;
  summary: string | null;
  description: string | null;
  highlights: string[];
  country: string | null;
  country_iso2: string | null;
  duration_raw: string | null;
  duration_days: number | null;
  activities: string[];
  inclusions: string | null;
  exclusions: string | null;
  best_time_to_go: string | null;
  group_size: string | null;
  itinerary_text: string | null;
  cover_url: string | null;
  photo_count: number;
  published_at: string | null;
  updated_at: string | null;
  days: { day_number: number; title: string; body: string; places: string[] }[];
  places: TourPlace[];
  photos: (CatalogPhoto & { position: number; path?: string })[];
}

export type PreviewResult = { ok: true; doc: TourPreviewDoc } | { ok: false; reason: PreviewFailure };

function subkey(secret: string): Buffer {
  return createHmac("sha256", secret).update(PREVIEW_SUBKEY_LABEL).digest();
}

type TokenCheck = { ok: true; claims: PreviewClaims | null } | { ok: false; reason: "invalid" | "expired" };

/** The claims of a token whose HMAC (preview sub-key of `secret`) holds, else null. Pure. */
function signedClaims(token: string, secret: string): PreviewClaims | null {
  const cut = token.lastIndexOf(".");
  const head = token.slice(0, cut);
  const expected = createHmac("sha256", subkey(secret)).update(head).digest();
  const given = Buffer.from(token.slice(cut + 1), "base64url");
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) return null;
  try {
    const data = JSON.parse(Buffer.from(head.slice(4), "base64url").toString("utf8"));
    return { tourId: String(data.t), version: String(data.v), expiresAt: Number(data.e), issuedAt: Number(data.i) };
  } catch {
    return null;
  }
}

/** A life no token CIS issues can have: not numbers, longer than the setting allows, or issued in the future. */
function impossibleLife(c: PreviewClaims, nowS: number): boolean {
  if (!Number.isFinite(c.expiresAt) || !Number.isFinite(c.issuedAt)) return true;
  return c.expiresAt - c.issuedAt > PREVIEW_MAX_LIFETIME_S || c.issuedAt > nowS + PREVIEW_CLOCK_SKEW_S;
}

/** Shape, signature (when `secret` is set), lifetime and expiry of a preview token. `nowS`: unix seconds. Pure. */
export function checkPreviewToken(token: unknown, secret: string, nowS: number): TokenCheck {
  if (typeof token !== "string" || token.length > 512 || !PREVIEW_TOKEN_RE.test(token)) return { ok: false, reason: "invalid" };
  if (!secret) return { ok: true, claims: null };
  const claims = signedClaims(token, secret);
  if (!claims || impossibleLife(claims, nowS)) return { ok: false, reason: "invalid" };
  if (nowS >= claims.expiresAt) return { ok: false, reason: "expired" };
  return { ok: true, claims };
}

/** The CIS answer to a failure of ours: 404 = invalid, 410 = expired or stale (X-Error-Code), anything else = not
 * available right now. */
export function failureOf(status: number, code: string | null): PreviewFailure {
  if (status === 404) return "invalid";
  if (status === 410) return code === "preview_stale" ? "stale" : "expired";
  return "unavailable";
}

export function cisPreviewUrl(token: string, base = process.env.CIS_PUBLIC_API_BASE || DEFAULT_CIS_PUBLIC_API_BASE): string {
  return `${base.replace(/\/+$/, "")}/content/tour-previews/${encodeURIComponent(token)}`;
}

/** Read the draft from CIS. Never cached (no-store): the link is bound to the draft as it is. */
export async function getTourPreview(token: string, fetchImpl: typeof fetch = fetch): Promise<PreviewResult> {
  const local = checkPreviewToken(token, process.env.CATALOG_REVALIDATE_SECRET ?? "", Date.now() / 1000);
  if (!local.ok) return { ok: false, reason: local.reason };
  try {
    const res = await fetchImpl(cisPreviewUrl(token), {
      cache: "no-store",
      headers: { accept: "application/json" },
      signal: AbortSignal.timeout(PREVIEW_FETCH_TIMEOUT_MS),
    });
    if (!res.ok) return { ok: false, reason: failureOf(res.status, res.headers.get("x-error-code")) };
    const doc = (await res.json()) as TourPreviewDoc;
    if (doc?.contract !== PREVIEW_CONTRACT || doc.version !== 1) return { ok: false, reason: "unavailable" };
    return { ok: true, doc };
  } catch {
    return { ok: false, reason: "unavailable" };
  }
}

/** The preview document as the tour page's TourDetail (no price, no slug: a preview links nowhere). Pure. */
export function previewTourDetail(doc: TourPreviewDoc): TourDetail {
  return {
    source_id: doc.source_id,
    tour_id: doc.tour_id,
    slug: "",
    title: doc.title,
    subtitle: doc.subtitle,
    summary: doc.summary,
    description: doc.description,
    highlights: doc.highlights ?? [],
    country: doc.country,
    country_slug: doc.country ? slugify(doc.country) : "",
    duration_raw: doc.duration_raw,
    duration_days: doc.duration_days,
    activities: doc.activities ?? [],
    inclusions: doc.inclusions,
    exclusions: doc.exclusions,
    best_time_to_go: doc.best_time_to_go,
    group_size: doc.group_size,
    lifecycle_stage: null,
    itinerary_text: doc.itinerary_text,
    cover_url: doc.cover_url,
    cover_source: doc.cover_url ? "tour" : null,
    cover_place: null,
    photo_count: doc.photo_count ?? 0,
    published_at: doc.published_at,
    updated_at: doc.updated_at,
    from_price: null,
    days: doc.days ?? [],
    places: doc.places ?? [],
    photos: (doc.photos ?? []).map((p) => ({
      photo_id: p.photo_id, place_label: p.place_label, width: p.width, height: p.height, url: p.url,
      url_small: p.url_small, position: p.position,
    })),
  };
}

/** "10:30 UTC, 30 Nov 2026" for the banner; "" for an unreadable time. */
export function formatPreviewExpiry(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const time = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
  const day = d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  return `${time} UTC, ${day}`;
}
