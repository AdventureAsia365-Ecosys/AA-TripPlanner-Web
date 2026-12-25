// AA-812 — the /plan query string → what the planner pre-fills. Validated here so a hand-edited
// URL can never reach the BFF with junk (tour must be a uuid, numbers in range).
// AA-1223: the days are brought inside the planner's range (CIS settings, lib/dayRange.ts), which travels with the intent
// so the route finder offers the same range.
import type { PlanIntent } from "./useTrip";
import { DEFAULT_DAY_RANGE, daysFromQuery, type DayRange } from "./dayRange.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SOURCE_ID = /^[A-Za-z0-9_-]{1,64}$/;

function one(v: string | string[] | undefined): string | undefined {
  const s = Array.isArray(v) ? v[0] : v;
  return s && s.trim() ? s.trim() : undefined;
}

function intInRange(v: string | undefined, lo: number, hi: number): number | undefined {
  if (!v || !/^\d+$/.test(v)) return undefined;
  const n = Number(v);
  return n >= lo && n <= hi ? n : undefined;
}

export function parseIntent(
  sp: Record<string, string | string[] | undefined>,
  dayRange: DayRange = DEFAULT_DAY_RANGE,
): PlanIntent {
  const tour = one(sp.tour);
  const source = one(sp.source);
  return {
    country: one(sp.country)?.slice(0, 80),
    days: daysFromQuery(one(sp.days), dayRange),
    travellers: intInRange(one(sp.travellers), 1, 20),
    tourId: tour && UUID.test(tour) ? tour : undefined,
    sourceId: source && SOURCE_ID.test(source) ? source : undefined,
    ask: one(sp.ask) === "1",
    shared: one(sp.shared) === "1",
    dayRange,
  };
}
