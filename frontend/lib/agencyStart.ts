// AA-1343 (S300 UI audit X-3 / C1, P3-T03) — what an agency's planner (/{slug}/plan) opens on.
//
// With no trip open and nothing asked for in the address, the first screen is the agency: its name, its mark and its own
// published tours (components/AgencyStart.tsx, drawn on the server from GET /browse/tenant/{slug}/tours). A tour opens
// in the planner through the link its tour page already uses (lib/tenantTours.ts tenantPlanHref); "Start from the map"
// (?view=map) opens the map planner. A link that names a country the agency has no tour in opens the start page with a
// line that says so, never an empty map. AA's own planner and the AA-hosted demo tenant have no start page.
// No next/* import, so `npm test` runs it.
import type { TourList } from "./catalogTypes.ts";
import type { LeadBody } from "./leadForm.ts";
import type { CustomDay } from "./types.ts";
import type { PlanIntent } from "./useTrip";

/** What the page asked of the planner that the start page would hide: a tour, a shared trip or "send my trip". */
export function opensATrip(intent: PlanIntent): boolean {
  return Boolean(intent.tourId || intent.sourceId || intent.shared || intent.ask);
}

export interface AgencyStartData {
  /** The first page of the agency's tours; null = they could not be read now (the page offers a retry). */
  list: TourList | null;
  /** The country a link asked for that the agency has no tour in; null = none. */
  missingCountry: string | null;
}

export interface AgencyOpening {
  /** The start page, or null when the address opens the planner itself. */
  start: AgencyStartData | null;
  /** The intent the planner keeps: a country the agency does not sell is dropped, another is in the tours' spelling. */
  intent: PlanIntent;
}

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** A link that names a country: the planner on it when the agency sells it, else the start page that says so. */
function countryOpening(intent: PlanIntent, asked: string, list: TourList | null): AgencyOpening {
  // `countries` is absent on an older browse answer: the country is then kept, as before.
  if (!list?.countries) return { start: null, intent };
  const sold = list.countries.find((c) => same(c, asked));
  if (sold) return { start: null, intent: { ...intent, country: sold } };
  return { start: { list, missingCountry: asked }, intent: { ...intent, country: undefined } };
}

/** What /{slug}/plan opens on. `list` is the agency's unfiltered first page (null = the read failed). */
export function agencyOpening(intent: PlanIntent, list: TourList | null, mapAsked: boolean): AgencyOpening {
  if (opensATrip(intent)) return { start: null, intent };
  // An agency with no tour has an empty map too: its start page (with the request form) is all there is to open.
  if (list && list.total === 0) {
    return { start: { list, missingCountry: null }, intent: { ...intent, country: undefined } };
  }
  if (intent.country) return countryOpening(intent, intent.country, list);
  if (mapAsked || intent.days || intent.travellers) return { start: null, intent };
  return { start: { list, missingCountry: null }, intent };
}

/** ?view=map: the planner's map without the start page. */
export function mapAsked(view: string | string[] | undefined): boolean {
  return view === "map";
}

// The browser remembers which trip was open on this agency's planner, so a returning traveller goes straight to it
// instead of seeing the start page until the saved trip is read. Only the trip's id, already in this storage.
const OPEN_KEY = "aa-tripplanner:open-trip:";

export function openTripMark(slug: string): string | null {
  try {
    return window.localStorage.getItem(OPEN_KEY + slug);
  } catch {
    return null;
  }
}

export function markOpenTrip(slug: string, tripId: string | null): void {
  try {
    if (tripId) window.localStorage.setItem(OPEN_KEY + slug, tripId);
    else window.localStorage.removeItem(OPEN_KEY + slug);
  } catch {
    /* storage blocked: the saved trip is found when it is read */
  }
}

export interface RequestTrip<A> {
  customDays: readonly CustomDay[];
  addDay: (kind: "free_day") => Promise<boolean>;
  removeDay: (dayId: string) => Promise<boolean>;
  sendLead: (lead: LeadBody) => Promise<A>;
}

/**
 * Send a request to an agency with no tour. The planner's hand-off needs a trip with a day in it, and answers a trip
 * that did not change since its last hand-off with that first one (`already_sent`, nothing new stored). So each new
 * request gets a new free day in place of the earlier ones, and the agency receives it. `tried` is the last request
 * sent from this page: the same answers sent again after a failure keep their day, so a hand-off whose answer was lost
 * is not stored twice. `answer` is null when the trip could not be prepared (nothing was sent).
 */
export async function sendRequest<A>(
  trip: RequestTrip<A>, lead: LeadBody, tried: string | null,
): Promise<{ answer: A | null; tried: string | null }> {
  const key = JSON.stringify(lead);
  if (key !== tried) {
    for (const d of trip.customDays) {
      if (d.kind === "free_day" && !(await trip.removeDay(d.day_id))) return { answer: null, tried };
    }
    if (!(await trip.addDay("free_day"))) return { answer: null, tried };
  }
  return { answer: await trip.sendLead(lead), tried: key };
}
