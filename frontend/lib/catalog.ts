// AA-812 — server-side reads of the browse Lambda's catalog resources, for Server Components
// (home, tour pages, destination pages, sitemap). Runs only on the server: it uses
// BROWSE_API_URL and the shared secret directly, like the BFF route does. Responses are cached
// by Next (ISR) for CATALOG_REVALIDATE_S, matching the Lambda's CDN TTL, and dropped at once on a CIS tour lifecycle
// event (AA-987, tag CATALOG_CACHE_TAG, lib/catalogPurge.ts) or, for an agency's tour text, on a CIS tenant_text notice
// (AA-1372, tag tenantCacheTag).
// Never import this from a Client Component (it reads server-only env vars).

import { CATALOG_CACHE_TAG, tenantCacheTag } from "./catalogPurge.ts";
import { dayRangeFrom, type DayRange } from "./dayRange.ts";
import { advisorDemoFrom } from "./advisorDemo.ts";
import { plainPlanChat } from "./planChat.ts";
import type {
  CountrySummary,
  DestinationPage,
  SitemapData,
  TenantTourDetail,
  TourDetail,
  TourList,
  TourSort,
} from "./catalogTypes";

export const CATALOG_REVALIDATE_S = 1800;

export type Result<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; error: string };

// AA-833: a throttled browse Lambda (429), a busy API Gateway (503) or a dropped connection (502)
// is usually gone a few hundred ms later. One short retry keeps a single blip from becoming an
// error page; anything else (404, other 4xx, 500) returns at once.
const RETRY_STATUSES = new Set([429, 502, 503]);
export const RETRY_DELAY_MS = 400;

export interface BrowseOptions {
  /** Cache tags of the read (default: the catalog tag only). */
  tags?: string[];
  /** AA-1372: never use a cached answer older than this; read it again uncached instead (see answerAgeS). */
  maxAgeS?: number;
}

/**
 * AA-1372: the age in seconds of a browse answer, from its `date` header (the time the Lambda answered; Next's data
 * cache keeps the upstream headers, so a cached answer keeps its first date). null = no or unreadable header.
 *
 * Why a read checks it: in a page rendered per request (the agency tour page), Next serves a stale cached 200 and
 * refreshes it in the background, but stores only a 200. Once the tour leaves the agency's view (approval switched
 * back on, a version rejected) the refresh answers 404, nothing replaces the old entry, and the page keeps the old text
 * for as long as the entry lives (78+ minutes seen on Dev, S304), not the 30 min of the TTL.
 */
export function answerAgeS(dateHeader: string | null | undefined, nowMs: number): number | null {
  if (!dateHeader) return null;
  const t = Date.parse(dateHeader);
  return Number.isFinite(t) ? Math.max(0, (nowMs - t) / 1000) : null;
}

async function browseOnce<T>(
  url: string,
  headers: Record<string, string>,
  opts: BrowseOptions = {},
): Promise<Result<T>> {
  try {
    let res = await fetch(url, {
      headers,
      // AA-987: tagged, so a CIS lifecycle event (POST /api/revalidate/catalog) drops it and every page that read it.
      // AA-1372: an agency's reads also carry its own tag (an approval change purges that agency only).
      next: { revalidate: CATALOG_REVALIDATE_S, tags: opts.tags ?? [CATALOG_CACHE_TAG] },
    });
    if (res.ok && opts.maxAgeS !== undefined) {
      const age = answerAgeS(res.headers.get("date"), Date.now());
      if (age !== null && age > opts.maxAgeS) {
        // Older than the bound: a cached answer Next could not refresh (see answerAgeS). Read it uncached; the extra
        // header keeps React's per-render fetch memoisation from handing back the cached one.
        res = await fetch(url, { headers: { ...headers, "x-browse-fresh": "1" }, cache: "no-store" });
      }
    }
    if (!res.ok) return { ok: false, status: res.status, error: `browse ${res.status}` };
    return { ok: true, data: (await res.json()) as T };
  } catch (e) {
    return { ok: false, status: 502, error: e instanceof Error ? e.message : "network error" };
  }
}

// Exported for lib/catalog.test.ts; pages use the typed getters below.
export async function browseGet<T>(
  path: string,
  retryDelayMs = RETRY_DELAY_MS,
  opts: BrowseOptions = {},
): Promise<Result<T>> {
  const base = process.env.BROWSE_API_URL ?? "";
  if (!base) return { ok: false, status: 503, error: "BROWSE_API_URL not configured" };
  const headers: Record<string, string> = { accept: "application/json" };
  const key = process.env.TRIPPLANNER_API_KEY ?? "";
  if (key) headers["x-tripplanner-key"] = key;
  const first = await browseOnce<T>(`${base}${path}`, headers, opts);
  if (first.ok || !RETRY_STATUSES.has(first.status)) return first;
  await new Promise((r) => setTimeout(r, retryDelayMs));
  // The extra header changes React's per-render fetch memoisation key, which would otherwise hand
  // back the same failed response. Next caches only 200 responses, so the failure is not stored.
  return browseOnce<T>(`${base}${path}`, { ...headers, "x-browse-retry": "1" }, opts);
}

export function getTours(q: {
  country?: string;
  min_days?: number;
  max_days?: number;
  month?: number;
  sort?: TourSort;
  limit?: number;
  offset?: number;
} = {}): Promise<Result<TourList>> {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== "") p.set(k, String(v));
  const qs = p.toString();
  return browseGet<TourList>(`/browse/catalog/tours${qs ? `?${qs}` : ""}`);
}

export function getTour(slug: string): Promise<Result<TourDetail>> {
  return browseGet<TourDetail>(`/browse/catalog/tours/${encodeURIComponent(slug)}`);
}

// AA-1094: one tour of an agency tenant with the tenant's own text (catalog.v_tenant_tour_v1). The caller checks the
// slugs (lib/tenantTours.ts tenantTourPath); cached like the other catalog reads and dropped with them on a CIS
// lifecycle event, so a tour AA retires leaves the tenant page too.
// AA-1372: also tagged with the agency (tenantCacheTag), which CIS purges when the agency approves, rejects or edits a
// version or its approval setting changes (a tenant_text notice), and never served from a cached answer older than
// CATALOG_REVALIDATE_S: worst case (every purge lost) the page follows such a change within 30 minutes.
export function getTenantTour(path: string, tenantId: string): Promise<Result<TenantTourDetail>> {
  return browseGet<TenantTourDetail>(path, RETRY_DELAY_MS, {
    tags: [CATALOG_CACHE_TAG, tenantCacheTag(tenantId)],
    maxAgeS: CATALOG_REVALIDATE_S,
  });
}

// AA-1343: the first page of an agency's own tours for its planner's start page (`path`: lib/tenantTours.ts
// tenantToursPath), cached and purged as its tour pages are.
export function getTenantTours(path: string, tenantId: string): Promise<Result<TourList>> {
  return browseGet<TourList>(path, RETRY_DELAY_MS, {
    tags: [CATALOG_CACHE_TAG, tenantCacheTag(tenantId)],
    maxAgeS: CATALOG_REVALIDATE_S,
  });
}

// AA-1223: the planner's trip-length range (CIS settings tripplanner.planner.days_min / days_max, CIS 516), cached like
// the catalog reads (a settings change shows within CATALOG_REVALIDATE_S). Never fails: the default range otherwise.
export async function getDayRange(): Promise<DayRange> {
  return (await getPlannerSettings()).dayRange;
}

// AA-1264 (S306 review): the planner pages also read the hand-off switch (CIS setting tripplanner.handoff.advisor_demo)
// from the same answer, so the planner's end action (Share on the AA demo, Send when live) follows the admin setting;
// the build value NEXT_PUBLIC_ADVISOR_HANDOFF is the fallback when the answer is unreadable (lib/advisorDemo.ts).
// AA-1186: and whether Adventure Asia's own planner offers the planning chat (an agency's planner: TenantSite.plan_chat).
// AA-1347: and the shared trip page's wording as served (`sharedTrip`; lib/brand.ts sharedTripWording reads it and holds
// the fallback).
export async function getPlannerSettings(): Promise<{
  dayRange: DayRange;
  advisorDemo: boolean;
  planChat: boolean;
  sharedTrip: unknown;
}> {
  const res = await browseGet<unknown>(`/browse/planner-settings`);
  const body = res.ok ? res.data : null;
  return {
    dayRange: dayRangeFrom(body),
    advisorDemo: advisorDemoFrom(body),
    planChat: plainPlanChat(body),
    sharedTrip: (body as { shared_trip?: unknown } | null)?.shared_trip,
  };
}

export function getCountries(): Promise<Result<{ countries: CountrySummary[] }>> {
  return browseGet(`/browse/catalog/destinations`);
}

export function getDestination(slug: string): Promise<Result<DestinationPage>> {
  return browseGet<DestinationPage>(`/browse/catalog/destinations/${encodeURIComponent(slug)}`);
}

export function getSitemap(): Promise<Result<SitemapData>> {
  return browseGet<SitemapData>(`/browse/catalog/sitemap`);
}

// Canonical site origin for metadata, sitemap and JSON-LD.
export function siteUrl(): string {
  // AA-1038: the public host (ECS behind CloudFront); the image build passes the same value (frontend/Dockerfile).
  return (process.env.NEXT_PUBLIC_SITE_URL || "https://tripplanner.lumiguides.it.com").replace(/\/$/, "");
}
