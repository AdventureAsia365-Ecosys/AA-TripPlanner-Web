// AA-1223 (S300 UI audit B2-1 / F9 / P0-13) — the trip length, in days, a traveller can ask the planner for.
//
// The range is two CIS platform settings (tripplanner.planner.days_min / days_max, CIS 516), served by the browse
// Lambda at GET /browse/planner-settings and read on the server by the pages (lib/catalog.ts getDayRange). The home
// search, the route finder and a /plan link all use the same range; DEFAULT_DAY_RANGE (equal to the CIS seed and to
// backend/config.py) is the fallback when the settings cannot be read.
//
// Typing: a number field keeps the raw text while the traveller types (clamping every keystroke turned "12" into 2
// then 22, B2-1); the value is checked on blur / submit, and a value outside the range is brought inside with a
// message that says the range (no silent clamp, F9).

export interface DayRange {
  min: number;
  max: number;
}

export const DEFAULT_DAY_RANGE: DayRange = Object.freeze({ min: 2, max: 30 });
// A /plan link carries at most this many days whatever the setting (URL sanity; the setting's own ceiling is 60).
export const DAYS_URL_CAP = 90;

const isWhole = (n: unknown): n is number => typeof n === "number" && Number.isInteger(n);

// The range of a /browse/planner-settings answer; the default for anything unusable (missing, not whole numbers,
// min not below max).
export function dayRangeFrom(body: unknown): DayRange {
  const b = (body ?? {}) as { days_min?: unknown; days_max?: unknown };
  const min = b.days_min;
  const max = b.days_max;
  if (!isWhole(min) || !isWhole(max) || min < 1 || max > DAYS_URL_CAP || min >= max) return DEFAULT_DAY_RANGE;
  return { min, max };
}

export function clampDays(n: number, range: DayRange): number {
  return Math.max(range.min, Math.min(range.max, Math.round(n)));
}

export type DaysCheck =
  | { ok: true; days: number }
  | { ok: false; days: number; reason: "empty" | "low" | "high" };

// The days a typed value stands for. `days` is always usable (the fallback for an empty or unreadable field, else the
// value brought inside the range); `ok` is false when the traveller should be told the range.
export function checkDays(raw: string, range: DayRange, fallback: number): DaysCheck {
  const text = raw.trim();
  const n = Number(text);
  if (!text || !Number.isFinite(n)) return { ok: false, days: clampDays(fallback, range), reason: "empty" };
  const r = Math.round(n);
  if (r < range.min) return { ok: false, days: range.min, reason: "low" };
  if (r > range.max) return { ok: false, days: range.max, reason: "high" };
  return { ok: true, days: r };
}

// "Choose 2–30 days": the message shown next to the field when a value was brought inside the range.
export function rangeHint(range: DayRange): string {
  return `Choose ${range.min}–${range.max} days`;
}

// The days of a /plan link: digits only, brought inside the range (a hand-edited "days=99" becomes the longest trip
// allowed, never a 400 from the route finder).
export function daysFromQuery(v: string | undefined, range: DayRange): number | undefined {
  if (!v || !/^\d{1,3}$/.test(v)) return undefined;
  return clampDays(Number(v), range);
}

// The days a tour page puts in its planner link: the tour's own length, capped for the URL only; the planner brings
// it inside the range it reads.
export function linkDays(durationDays: number): number {
  return Math.max(1, Math.min(DAYS_URL_CAP, Math.round(durationDays)));
}
