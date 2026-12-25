// AA-1094 (root ADR 0019 d10, S278 audit M20 / M21) — the tours of an agency tenant's own pages.
//
// On /{slug}/plan the planner's tour list reads the tenant's tours (browse GET /browse/tenant/{slug}/tours, CIS view
// catalog.v_tenant_tour_v1: the live AA tours the agency made its own, with its own text) and each tour opens the
// tenant's tour page /{slug}/tours/{tour}, under the agency's brand. The AA-hosted demo tenant answers the AA
// catalogue (`source: "aa"`), so its list keeps linking to the AA tour pages /tours/{tour}. The bare /plan never names
// a tenant and keeps the AA catalogue. No next/* import, so `npm test` runs it.

import { isTenantSlug } from "./tenantSlug.ts";
import { linkDays } from "./dayRange.ts";
import type { TenantTourDetail, TourDetail } from "./catalogTypes.ts";

export type TourListSource = "aa" | "tenant";

// The tour slug as the browse Lambda accepts it (backend/browse/handler.py _TENANT_TOUR_RE).
export const TOUR_SLUG_RE = /^[a-z0-9-]{1,120}$/;

/** The tours one page of the planner's list and of the agency start page shows. Layout only (a page size). */
export const TOUR_PAGE_SIZE = 24;

/** The query keys the planner list passes through (backend/browse/catalog.py parse_list_query). */
export const LIST_KEYS = ["country", "min_days", "max_days", "month", "sort", "limit", "offset"] as const;

/** The browse path of a tenant's tour list, or null for a slug that cannot be a tenant (the BFF answers 400). */
export function tenantToursPath(tenant: string | null | undefined, query: URLSearchParams): string | null {
  if (!isTenantSlug(tenant)) return null;
  const q = new URLSearchParams();
  for (const k of LIST_KEYS) {
    const v = query.get(k);
    if (v) q.set(k, v);
  }
  const qs = q.toString();
  return `/browse/tenant/${tenant}/tours${qs ? `?${qs}` : ""}`;
}

/** The browse path of one tour page of a tenant, or null when either slug is malformed. */
export function tenantTourPath(tenant: string | null | undefined, tour: string | null | undefined): string | null {
  if (!isTenantSlug(tenant) || typeof tour !== "string" || !TOUR_SLUG_RE.test(tour)) return null;
  return `/browse/tenant/${tenant}/tours/${tour}`;
}

/** Where a tour of the planner's list opens: the tenant's own tour page when the list is the tenant's, else the AA
 * tour page (the bare planner and the demo tenant). */
export function tourHref(tenant: string | null | undefined, source: TourListSource | undefined, tourSlug: string): string {
  if (source === "tenant" && isTenantSlug(tenant)) return `/${tenant}/tours/${tourSlug}`;
  return `/tours/${tourSlug}`;
}

/** The tenant's planner with this tour pre-filled ("Plan this trip" on the tenant's tour page). AA-1130: `ask` opens
 * the trip view once the route is pinned, to send it to the agency (as the AA tour page's "Ask an advisor"). */
export function tenantPlanHref(
  tenant: string,
  t: { tour_id: string; source_id: string; country: string | null; duration_days: number | null },
  ask = false,
): string {
  const p = new URLSearchParams({ tour: t.tour_id, source: t.source_id });
  if (t.country) p.set("country", t.country);
  if (t.duration_days) p.set("days", String(linkDays(t.duration_days)));   // AA-1223: the planner brings it in range
  if (ask) p.set("ask", "1");
  return `/${tenant}/plan?${p}`;
}

// AA-1094 (EU AI Act Art. 50(2)): the machine-readable mark on a tenant's AI-written text blocks (summary, highlights,
// itinerary), from the browse answer's `ai` (backend tenant_ai_mark): an AI rewrite made at `generated_at`, or a
// version the agency edited (`human_edited`, no generation time of its own).
export type TenantTextMarkAttrs = {
  "data-ai-generated": "true";
  "data-ai-source": "tenant";
  "data-ai-human-edited": "true" | "false";
  "data-ai-generated-at"?: string;
};

export function tenantTextMark(ai: { generated_at: string | null; human_edited: boolean | null } | null | undefined): TenantTextMarkAttrs {
  const base: TenantTextMarkAttrs = {
    "data-ai-generated": "true",
    "data-ai-source": "tenant",
    "data-ai-human-edited": ai?.human_edited ? "true" : "false",
  };
  return ai?.generated_at ? { ...base, "data-ai-generated-at": ai.generated_at } : base;
}

// AA-1115: the planner an agency page's 404 offers (components/TenantNotFound.tsx; a not-found file gets no params): on
// our host the address is /{slug}/... -> /{slug}/plan; on an agency's own domain the browser shows the unprefixed path
// (/tours/{tour}, /plan/shared, /privacy; proxy.ts rewrites it) -> /plan, which that domain maps to the agency's planner.
export function tenantPlanPathFromPath(pathname: string | null | undefined): string {
  const first = (pathname ?? "").split("/")[1] ?? "";
  return isTenantSlug(first) ? `/${first}/plan` : "/plan";
}

// AA-1344 (S300 UI audit C5): the agency's tour page renders through the AA tour page's body
// (components/site/TourDetailView.tsx, agency mode), so both share the gallery, the facts, the day-by-day timeline and
// the "Make it yours" card. The agency's tour carries its own free-text itinerary, not day rows: a text whose lines
// start "Day 1", "Day 2"… (in order, at least two) becomes those days; any other text stays one block, shown collapsed
// under "Full itinerary". Never rewritten: the days are the agency's own words, split at its own markers.
// Two linear steps, no overlapping quantifiers (an agency writes this text, so a backtracking pattern on a long line
// would stall the page render): the marker, then at most one separator before the title.
const DAY_MARKER_RE = /^\s*day\s+(\d{1,3})(?!\w)/i;
const DAY_SEPARATOR_RE = /^\s*[:.)\-–—]?/;
// Every line break JavaScript knows, so a lone \r or a line / paragraph separator never stays inside a line.
const LINE_BREAK_RE = /\r\n?|\n|\u2028|\u2029/;

export interface ParsedDay {
  day_number: number;
  title: string;
  body: string;
  places: string[];
}

/** The day a line opens ("Day 3 — Lake walk" -> 3, "Lake walk"), or null. */
function dayMarker(line: string): { n: number; title: string } | null {
  const m = DAY_MARKER_RE.exec(line);
  if (!m) return null;
  const title = line.slice(m[0].length).replace(DAY_SEPARATOR_RE, "").trim();
  return { n: Number(m[1]), title: title || `Day ${m[1]}` };
}

/** The days of an itinerary text written as "Day N <title>" blocks, or [] when it is not (fewer than two markers, or
 * markers out of order). Text before the first marker is kept at the top of day 1's body. */
export function itineraryDays(text: string | null | undefined): ParsedDay[] {
  const days: ParsedDay[] = [];
  const intro: string[] = [];
  const bodies: string[][] = [];
  for (const line of (text ?? "").split(LINE_BREAK_RE)) {
    const marker = dayMarker(line);
    if (!marker) {
      (bodies.length ? bodies[bodies.length - 1] : intro).push(line);
      continue;
    }
    if (days.length && marker.n <= days[days.length - 1].day_number) return [];
    days.push({ day_number: marker.n, title: marker.title, body: "", places: [] });
    bodies.push([]);
  }
  if (days.length < 2) return [];
  days.forEach((d, i) => (d.body = bodies[i].join("\n").trim()));
  const lead = intro.join("\n").trim();
  if (lead) days[0].body = `${lead}\n\n${days[0].body}`.trim();
  return days;
}

/** The agency's tour in the shape of the AA tour page body: its own text and photos, the days parsed from its
 * itinerary, and nothing AA-only (no AA price, no inclusions or activities of the AA catalogue, no route places). */
export function tenantTourDetail(t: TenantTourDetail): TourDetail {
  return {
    source_id: t.source_id,
    tour_id: t.tour_id,
    slug: t.slug,
    title: t.title,
    subtitle: t.subtitle,
    summary: t.summary,
    description: null,
    highlights: t.highlights,
    country: t.country,
    country_slug: t.country_slug,
    duration_raw: t.duration_raw,
    duration_days: t.duration_days,
    activities: [],
    inclusions: null,
    exclusions: null,
    best_time_to_go: t.best_time_to_go,
    group_size: null,
    lifecycle_stage: null,
    itinerary_text: t.itinerary_text,
    cover_url: t.cover_url,
    cover_url_medium: t.cover_url_medium,
    cover_url_small: t.cover_url_small,
    cover_source: t.cover_source,
    cover_place: t.cover_place,
    cover_country: t.cover_country ?? null,
    photo_count: t.photo_count,
    published_at: null,
    updated_at: null,
    ai: t.ai,
    from_price: null,
    days: itineraryDays(t.itinerary_text),
    places: [],
    photos: t.photos.map((p, i) => ({ ...p, position: i + 1 })),
  };
}
