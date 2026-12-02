// AA-1223 (S300 UI audit B3-2) — the arrival / departure gateway of a trip, and the countries it visits, from each
// stop's own country.
//
// Before: the gateway was the airport nearest the first stop by straight line across EVERY country's list, so a trip
// starting in Hue (Vietnam) was told "fly into Siem Reap (REP), then a domestic flight", and each stop's country was
// the country of its nearest airport (a stop in central Vietnam counted as Cambodia). Now:
//   * a stop's country is its place's own country (CIS catalog.v_destination country / country_iso2, carried on each
//     itinerary stop by the assembly Lambda: places keep their own ISO country, cross-border tours stay right);
//   * the gateway is the nearest airport IN that country; a country with no gateway in the list shows no
//     "Getting there" (never a gateway abroad);
//   * a stop without a country (an older Lambda's answer) keeps the old nearest-airport guess.

import { haversineKm, type TripPlan } from "./lines.ts";
import { COUNTRY_GATEWAY, COUNTRY_ISO, type Gateway } from "./types.ts";

export interface GatewayStop {
  lat?: number | null;
  lng?: number | null;
  country?: string | null;
  country_iso2?: string | null;
}

export interface GatewayPick {
  gw: Gateway;
  km: number;
  country: string;
}

const ALL: { gw: Gateway; country: string }[] = Object.entries(COUNTRY_GATEWAY).flatMap(([country, gws]) =>
  gws.map((gw) => ({ gw, country })),
);

// The gateway list's country name of an ISO 3166-1 alpha-2 code.
const NAME_BY_ISO: Record<string, string> = Object.fromEntries(
  Object.keys(COUNTRY_GATEWAY)
    .filter((name) => COUNTRY_ISO[name])
    .map((name) => [COUNTRY_ISO[name], name]),
);

const coordOf = (s: GatewayStop): [number, number] | null =>
  typeof s.lat === "number" && typeof s.lng === "number" ? [s.lng, s.lat] : null;

// The stop's own country as a gateway-list name, or its catalogue name when the list has no entry for it; undefined
// when the stop carries no country.
export function stopCountry(s: GatewayStop): string | undefined {
  const iso = s.country_iso2?.trim().toUpperCase();
  if (iso && NAME_BY_ISO[iso]) return NAME_BY_ISO[iso];
  const name = s.country?.trim();
  if (name) return name;
  return undefined;
}

function nearest(coord: [number, number], pool: { gw: Gateway; country: string }[]): GatewayPick | null {
  let best: GatewayPick | null = null;
  for (const { gw, country } of pool) {
    const km = haversineKm(coord, [gw.lng, gw.lat]);
    if (!best || km < best.km) best = { gw, km, country };
  }
  return best;
}

// The gateway to fly into (first stop) or out of (last stop): the nearest airport in the stop's own country; null
// when the stop has no point, or its country has no gateway in the list.
export function gatewayFor(s: GatewayStop | undefined): GatewayPick | null {
  if (!s) return null;
  const coord = coordOf(s);
  if (!coord) return null;
  const country = stopCountry(s);
  if (country === undefined) return nearest(coord, ALL);         // an older Lambda: no country on the stop
  return nearest(coord, ALL.filter((g) => g.country === country));
}

// The countries a trip visits: each stop's own country (the nearest airport's only for a stop without one).
export function countriesVisited(stops: GatewayStop[]): Set<string> {
  const out = new Set<string>();
  for (const s of stops) {
    const own = stopCountry(s);
    if (own) {
      out.add(own);
      continue;
    }
    const coord = coordOf(s);
    const guess = coord ? nearest(coord, ALL) : null;
    if (guess) out.add(guess.country);
  }
  return out;
}

// The gateway stop of a drawn plan's stop i (the map): its point, and its itinerary entry's country.
export function planStop(
  plan: TripPlan,
  itinerary: { component_id: string; country?: string | null; country_iso2?: string | null }[],
  i: number,
): GatewayStop | undefined {
  const p = plan.stops[i];
  if (!p) return undefined;
  const d = itinerary.find((x) => x.component_id === p.componentId);
  return { lng: p.coord[0], lat: p.coord[1], country: d?.country, country_iso2: d?.country_iso2 };
}
