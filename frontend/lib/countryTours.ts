// AA-1342 (S300 UI audit T4, P3-T02) — the full tour list of a country page (/destinations/{country}): every tour of
// the country (the destination answer's `tour_list`), filtered by length, activity and travel month, sorted, and shown
// one page at a time (components/site/CountryTourList.tsx). The audit found Nepal showing 12 of its 81 tours in a
// carousel with no filter. Filtering runs in the browser over the list the page already carries (no extra read), so
// the page stays ISR. Pure, so `npm test` runs it.
import type { CountryTourEntry, TourCard } from "./catalogTypes.ts";

// The length filter's bands. How a country page groups its tours by length is a merchandising choice the business
// owner may change, so the bands are an INPUT of the list (filterTours / filterOptions / CountryTourList take them);
// LENGTH_BANDS is only the code default. Follow-up (S306 review, no settings key yet): an admin-editable CIS setting
// (for example tripplanner.planner.length_bands, a list of {key, label, min, max}) served by GET
// /browse/planner-settings next to the day range; it needs a CIS migration and a list kind in
// backend/shared/settings.py, so it is not in this change (docs/implementation-notes/AA-1342.md).
export interface LengthBandDef {
  key: string;
  label: string;
  min: number;
  /** null: no upper end. */
  max: number | null;
}
export const LENGTH_BANDS: readonly LengthBandDef[] = Object.freeze([
  { key: "week", label: "Up to a week", min: 1, max: 7 },
  { key: "fortnight", label: "1 to 2 weeks", min: 8, max: 14 },
  { key: "long", label: "Over 2 weeks", min: 15, max: null },
]);
export type LengthBand = string;

export const COUNTRY_TOUR_SORTS = [
  { key: "featured", label: "Featured" },
  { key: "duration_asc", label: "Shortest first" },
  { key: "duration_desc", label: "Longest first" },
  { key: "title", label: "Name (A to Z)" },
] as const;
export type CountryTourSort = (typeof COUNTRY_TOUR_SORTS)[number]["key"];

export const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
] as const;

// How many cards one page shows (a 3-column grid of 4 rows at 1440; layout, not a policy value).
export const TOURS_PER_PAGE = 12;

export interface CountryTourFilters {
  length: LengthBand | null;
  activity: string | null;
  month: number | null;
  sort: CountryTourSort;
}

export const NO_FILTERS: CountryTourFilters = { length: null, activity: null, month: null, sort: "featured" };

/** What a card of the list needs (TourCard's fields, text trimmed) plus the filter facts and its photo decision. */
export interface ListTour extends TourCard {
  activity_types: string[];
  months: number[] | null;
  /** Its position in the featured order (the destination answer's order). */
  rank: number;
}

function cut(text: string | null, max: number): string | null {
  if (!text) return text;
  const t = text.replace(/\s+/g, " ").trim();
  return t.length <= max ? t : `${t.slice(0, max - 1).trimEnd()}…`;
}

/** The list entries the page hands to the browser: the card fields the card shows, long text trimmed (the card
 * clamps it to two lines anyway), highlights cut (the card shows their count), the `ai` mark left out. An older Lambda
 * without `tour_list` gives the featured first page with no facts. */
export function listTours(page: { tours: TourCard[]; tour_list?: CountryTourEntry[] }): ListTour[] {
  const src: (TourCard & Partial<Pick<CountryTourEntry, "activity_types" | "months">>)[] = page.tour_list ?? page.tours;
  return src.map((t, rank) => ({
    source_id: t.source_id,
    tour_id: t.tour_id,
    slug: t.slug,
    title: t.title,
    subtitle: cut(t.subtitle, 160),
    summary: t.subtitle ? null : cut(t.summary, 160),
    country: t.country,
    country_slug: t.country_slug,
    duration_days: t.duration_days,
    duration_raw: cut(t.duration_raw, 40),
    best_time_to_go: cut(t.best_time_to_go, 80),
    highlights: t.highlights.map(() => ""),
    cover_url: t.cover_url,
    cover_url_small: t.cover_url_small,
    cover_source: t.cover_source,
    cover_place: t.cover_place,
    cover_country: t.cover_country ?? null,
    photo_count: t.photo_count,
    lifecycle_stage: t.lifecycle_stage,
    published_at: t.published_at,
    updated_at: null,
    activity_types: t.activity_types ?? [],
    months: t.months ?? null,
    rank,
  }));
}

/** True when the list carries the filter facts (a current Lambda); an older one shows the list without chips. */
export function hasFacets(page: { tour_list?: CountryTourEntry[] }): boolean {
  return Array.isArray(page.tour_list);
}

function inBand(days: number | null, b: LengthBandDef | undefined): boolean {
  if (!b || days === null) return false;
  return days >= b.min && (b.max === null || days <= b.max);
}

export function filterTours<T extends ListTour>(
  tours: readonly T[],
  f: CountryTourFilters,
  bands: readonly LengthBandDef[] = LENGTH_BANDS,
): T[] {
  const band = f.length === null ? undefined : bands.find((x) => x.key === f.length);
  return tours.filter(
    (t) =>
      (f.length === null || inBand(t.duration_days, band)) &&
      (f.activity === null || t.activity_types.includes(f.activity)) &&
      // A tour whose best time names no month stays under every month: unknown is not "wrong season".
      (f.month === null || t.months === null || t.months.includes(f.month)),
  );
}

export function sortTours<T extends ListTour>(tours: readonly T[], sort: CountryTourSort): T[] {
  const big = Number.MAX_SAFE_INTEGER;
  const byRank = (a: T, b: T) => a.rank - b.rank;
  const out = [...tours];
  if (sort === "duration_asc") out.sort((a, b) => (a.duration_days ?? big) - (b.duration_days ?? big) || byRank(a, b));
  else if (sort === "duration_desc") out.sort((a, b) => (b.duration_days ?? -1) - (a.duration_days ?? -1) || byRank(a, b));
  else if (sort === "title") out.sort((a, b) => a.title.localeCompare(b.title, "en", { sensitivity: "base" }) || byRank(a, b));
  else out.sort(byRank);
  return out;
}

export function pageCount(total: number, size: number = TOURS_PER_PAGE): number {
  return Math.max(1, Math.ceil(total / size));
}

/** Page `page` (1-based, clamped) of `tours`. */
export function pageOf<T>(tours: readonly T[], page: number, size: number = TOURS_PER_PAGE): T[] {
  const p = Math.min(Math.max(1, Math.floor(page) || 1), pageCount(tours.length, size));
  return tours.slice((p - 1) * size, p * size);
}

/** "Showing 13 to 24 of 81 tours" (or the empty answer). */
export function showingText(total: number, page: number, size: number = TOURS_PER_PAGE): string {
  if (total === 0) return "No tours match these filters.";
  const p = Math.min(Math.max(1, page), pageCount(total, size));
  const from = (p - 1) * size + 1;
  const to = Math.min(total, p * size);
  return `Showing ${from} to ${to} of ${total} tour${total === 1 ? "" : "s"}`;
}

/** The filter options with how many tours each keeps: length bands and activities present in the list (activities
 * most common first, then by name). Options that keep no tour are left out. */
export function filterOptions(tours: readonly ListTour[], bands: readonly LengthBandDef[] = LENGTH_BANDS): {
  lengths: { key: LengthBand; label: string; count: number }[];
  activities: { key: string; count: number }[];
} {
  const lengths = bands.map((b) => ({
    key: b.key,
    label: b.label,
    count: tours.filter((t) => inBand(t.duration_days, b)).length,
  })).filter((b) => b.count > 0);
  const counts = new Map<string, number>();
  for (const t of tours) for (const a of new Set(t.activity_types)) counts.set(a, (counts.get(a) ?? 0) + 1);
  const activities = [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([key, count]) => ({ key, count }));
  return { lengths, activities };
}

export function anyFilter(f: CountryTourFilters): boolean {
  return f.length !== null || f.activity !== null || f.month !== null;
}
