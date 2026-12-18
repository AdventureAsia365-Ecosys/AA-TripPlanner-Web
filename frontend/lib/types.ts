// Shared frontend types, mirroring the backend browse/assembly contracts.

// AA-847 (ADR 0007): how a place was located, on the cis places source. "geoapify" (or "manual") points are
// pins; "llm" points carry precision "area" and are drawn as an area, never as a pinpoint. Absent on the legacy
// source. Slice 6d (owner decision S246): a "line" (river, road, trail) is DRAWN as a line from its geometry
// (/browse/shapes), never a pin, a circle or hidden; lib/lines.ts isExactPin: anything but "point" is never a pin.
export type LocatedBy = "geoapify" | "mapbox" | "llm" | "manual";
export type GeoPrecision = "point" | "area" | "line";
export type ShapeStatus = "pending" | "ok" | "approximate" | "not_found" | "failed" | "manual";
export type GeoJSONLine = { type: "LineString" | "MultiLineString"; coordinates: unknown };

/** AA-847 slice 6d (CIS 256): the extra fields of a line destination (tiles, search, by-country, detail). */
export interface LineFields {
  shape_kind?: "line" | "area" | null;
  shape_status?: ShapeStatus | null;
  length_km?: number | null;
  bbox?: [number, number, number, number] | null; // [min_lng, min_lat, max_lng, max_lat]
}

/** The day's stretch of a line (catalog.graph v1.2 component / catalog.tour v1.2 place). */
export interface SegmentFields {
  segment?: GeoJSONLine | null;
  segment_basis?: "day_anchors" | "anchor_window" | "feature" | null;
  segment_from_destination_id?: string | null;
  segment_to_destination_id?: string | null;
  segment_km?: number | null;
}

export interface DestinationPin extends LineFields {
  id: string;
  name: string;
  lat: number;
  lng: number;
  component_count: number;
  located_by?: LocatedBy | null;
  precision?: GeoPrecision | null;
}

export interface Component {
  id: string;
  name: string;
  activity: string;
  intensity_level: string;
  duration_hint: string;
  text_extract: string;
  thumbnail_url: string | null;
  in_trip_day: number | null;
}

export interface DestinationDetail extends LineFields {
  id: string;
  name: string;
  country: string;
  cover_image_url?: string | null;
  components: Component[];
  located_by?: LocatedBy | null;
  precision?: GeoPrecision | null;
}

export interface ItineraryDay extends SegmentFields {
  day: number;
  component_id: string;
  name: string | null;
  rationale: string | null;
  // Present in the assembly API response (from the destination row); used to
  // draw the day-order path on the map. Optional so older callers still typecheck.
  lat?: number;
  lng?: number;
  // AA-674: the component's destination (activity toggles per stop).
  destination_id?: string | null;
  // AA-847: as DestinationPin (cis places source only).
  located_by?: LocatedBy | null;
  precision?: GeoPrecision | null;
  // The component row the assembly Lambda returns with each stop (backend/assembly/events.py COMPONENTS_SQL):
  // AA-1041 reads the activity and the place name (stop icon) and the AA tour day (which stops share a day).
  activity?: string | null;
  destination_name?: string | null;
  source_tour_id?: string | null;
  source_day_index?: number | null;
  // AA-1223: the place's own country (CIS v_destination; the trip panel's "Getting there" and countries count).
  country?: string | null;
  country_iso2?: string | null;
  // AA-1439: the stop's tour's published day count, first / last stop day and stop day count
  // (backend/shared/tour_days.py), so the trip counts a whole tour as its page does (lib/tripDays.ts). Absent in an
  // older answer.
  tour_days?: number | null;
  tour_first_stop_day?: number | null;
  tour_last_stop_day?: number | null;
  tour_stop_days?: number | null;
  // AA-986 L6: GET /trip marks every served stop available (mutation answers leave it out).
  available?: true;
  reason?: null;
}

// AA-986 L6 (ADR 0015 decision 5): why a saved stop is no longer served (backend/assembly/availability.py).
export type UnavailableReason = "retired" | "paused" | "stop_removed" | "not_served";

// A saved stop whose tour AA no longer serves. It is not on the map and not in the day list (those are the served
// stops); the trip panel lists it greyed, with a reason, until the traveller removes it or AA serves it again.
export interface UnavailableStop {
  component_id: string;
  day: number | null;
  name: string | null;
  source_tour_id: string | null;
  destination_name: string | null;
  available: false;
  reason: UnavailableReason;
  reason_detail: string | null;
}

/** AA-847 (ADR 0007, Geoapify Free plan + ODbL): shown wherever a Geoapify-located point is on screen. */
export const GEOCODE_ATTRIBUTION = {
  geoapify: { label: "Powered by Geoapify", href: "https://www.geoapify.com/" },
  osm: { label: "© OpenStreetMap contributors", href: "https://www.openstreetmap.org/copyright" },
} as const;

/** Do these places need the Geoapify / OpenStreetMap attribution? */
export function needsGeocodeAttribution(places: Array<{ located_by?: LocatedBy | null }>): boolean {
  return places.some((p) => p.located_by === "geoapify");
}

export interface BrowseFilters {
  activity?: string;
  intensity_level?: string;
  country?: string;
  season?: number;
}

export interface CountryOption {
  country: string;
  component_count: number;
  // AA-1130: live tours filed under the country (the agency's own on its planner); the route finder lists only
  // countries with one. Absent from an older browse Lambda.
  tour_count?: number;
}

// Regions mirror adventure.asia's own top-level grouping (Southeast / East /
// South / Central Asia). Used to group the country dropdown so the country
// filter reads like the official site. Countries not mapped fall under
// "Other".
export const REGION_OF: Record<string, string> = {
  // Southeast Asia
  Cambodia: "Southeast Asia",
  Indonesia: "Southeast Asia",
  Laos: "Southeast Asia",
  Malaysia: "Southeast Asia",
  Myanmar: "Southeast Asia",
  Philippines: "Southeast Asia",
  Singapore: "Southeast Asia",
  Thailand: "Southeast Asia",
  Vietnam: "Southeast Asia",
  "Timor-Leste": "Southeast Asia",
  Brunei: "Southeast Asia",
  // East Asia
  China: "East Asia",
  Japan: "East Asia",
  "South Korea": "East Asia",
  Mongolia: "East Asia",
  Taiwan: "East Asia",
  // South Asia
  India: "South Asia",
  Nepal: "South Asia",
  Bhutan: "South Asia",
  "Sri Lanka": "South Asia",
  Bangladesh: "South Asia",
  Pakistan: "South Asia",
  Maldives: "South Asia",
  // Central Asia
  Kazakhstan: "Central Asia",
  Kyrgyzstan: "Central Asia",
  Uzbekistan: "Central Asia",
  Tajikistan: "Central Asia",
  Turkmenistan: "Central Asia",
};

export const REGION_ORDER = [
  "Southeast Asia",
  "East Asia",
  "South Asia",
  "Central Asia",
  "Other",
] as const;

// Approximate country bounding boxes [west, south, east, north]. Used ONLY to
// discard clearly mis-geocoded outliers when fitting the map to a country
// (a known data issue: Mapbox limit=1 sometimes resolves a same-named place
// on the wrong continent). Does not modify data; only keeps the camera sane.
export const COUNTRY_BBOX: Record<string, [number, number, number, number]> = {
  Laos: [100.0, 13.5, 108.0, 22.6],
  "Sri Lanka": [79.5, 5.8, 82.0, 10.0],
  "South Korea": [125.5, 33.0, 130.0, 38.7],
  Nepal: [80.0, 26.3, 88.3, 30.5],
  Japan: [122.0, 24.0, 146.0, 45.6],
  India: [68.0, 6.5, 97.5, 35.7],
};

// ISO 3166-1 alpha-2 codes (uppercase) for the countries we operate in.
// Used to highlight the selected country's polygon via Mapbox's free
// `country-boundaries-v1` tileset (its `iso_3166_1` property is alpha-2).
export const COUNTRY_ISO: Record<string, string> = {
  Laos: "LA",
  "Sri Lanka": "LK",
  "South Korea": "KR",
  Nepal: "NP",
  Japan: "JP",
  India: "IN",
  Cambodia: "KH",
  Vietnam: "VN",
  Thailand: "TH",
  Myanmar: "MM",
  Indonesia: "ID",
  Malaysia: "MY",
  Philippines: "PH",
  China: "CN",
  Mongolia: "MN",
  Bhutan: "BT",
  Bangladesh: "BD",
  Pakistan: "PK",
  Taiwan: "TW",
};

// Main international gateway airports per country. Used to suggest how a
// traveller gets to the first stop (fly into the gateway, then transfer) and
// leaves from the last stop. When a country has more than one gateway we pick
// the one nearest the relevant stop. Coordinates are [lng, lat].
export interface Gateway {
  iata: string;
  city: string;
  lng: number;
  lat: number;
}

export const COUNTRY_GATEWAY: Record<string, Gateway[]> = {
  Laos: [
    { iata: "VTE", city: "Vientiane", lng: 102.563, lat: 17.988 },
    { iata: "LPQ", city: "Luang Prabang", lng: 102.161, lat: 19.897 },
  ],
  "Sri Lanka": [{ iata: "CMB", city: "Colombo", lng: 79.884, lat: 7.181 }],
  "South Korea": [
    { iata: "ICN", city: "Seoul (Incheon)", lng: 126.451, lat: 37.469 },
    { iata: "PUS", city: "Busan", lng: 128.938, lat: 35.179 },
  ],
  Nepal: [{ iata: "KTM", city: "Kathmandu", lng: 85.359, lat: 27.697 }],
  Japan: [
    { iata: "NRT", city: "Tokyo (Narita)", lng: 140.386, lat: 35.765 },
    { iata: "KIX", city: "Osaka (Kansai)", lng: 135.244, lat: 34.427 },
    { iata: "CTS", city: "Sapporo (New Chitose)", lng: 141.692, lat: 42.775 },
    { iata: "FUK", city: "Fukuoka", lng: 130.451, lat: 33.586 },
  ],
  India: [
    { iata: "DEL", city: "Delhi", lng: 77.103, lat: 28.556 },
    { iata: "BOM", city: "Mumbai", lng: 72.868, lat: 19.089 },
    { iata: "MAA", city: "Chennai", lng: 80.169, lat: 12.99 },
  ],
  // AA-674: the other countries AA sells (Bhutan trips flew "into Kathmandu" without these).
  Bhutan: [{ iata: "PBH", city: "Paro", lng: 89.425, lat: 27.403 }],
  China: [
    { iata: "PEK", city: "Beijing", lng: 116.585, lat: 40.08 },
    { iata: "PVG", city: "Shanghai (Pudong)", lng: 121.805, lat: 31.144 },
    { iata: "CTU", city: "Chengdu", lng: 103.947, lat: 30.578 },
    { iata: "LXA", city: "Lhasa", lng: 90.912, lat: 29.298 },
    { iata: "URC", city: "Urumqi", lng: 87.474, lat: 43.907 },
  ],
  Mongolia: [{ iata: "UBN", city: "Ulaanbaatar", lng: 106.819, lat: 47.646 }],
  Thailand: [
    { iata: "BKK", city: "Bangkok", lng: 100.747, lat: 13.69 },
    { iata: "CNX", city: "Chiang Mai", lng: 98.962, lat: 18.767 },
  ],
  Taiwan: [{ iata: "TPE", city: "Taipei (Taoyuan)", lng: 121.233, lat: 25.08 }],
  // AA-1223: central Vietnam too (a trip starting in Hue was sent to Siem Reap; the gateway is now picked within the
  // first stop's own country, lib/gateways.ts).
  Vietnam: [
    { iata: "HAN", city: "Hanoi", lng: 105.807, lat: 21.221 },
    { iata: "SGN", city: "Ho Chi Minh City", lng: 106.652, lat: 10.819 },
    { iata: "DAD", city: "Da Nang", lng: 108.199, lat: 16.044 },
    { iata: "HUI", city: "Hue (Phu Bai)", lng: 107.703, lat: 16.401 },
    { iata: "CXR", city: "Nha Trang (Cam Ranh)", lng: 109.219, lat: 11.998 },
  ],
  Cambodia: [{ iata: "REP", city: "Siem Reap", lng: 103.813, lat: 13.411 }],
};

// Activity iconography lives in components/ActivityIcon.tsx (line-style SVGs).
// The emoji map that used to be here was removed in favour of it.

export const ACTIVITIES = [
  "trekking",
  "cultural_heritage",
  "wildlife_nature",
  "water_activities",
  "culinary",
  "wellness_relaxation",
  "adventure_sport",
  "local_immersion",
] as const;

export const INTENSITIES = [
  "leisurely",
  "moderate",
  "active",
  "strenuous",
] as const;

// --- AA-674 / Jira PR-11: routes from real AA tours --------------------------

// One day of a proposed route: where the traveller is, from which tour day.
export interface RouteDay {
  day: number;
  tour_id: string;
  tour_day: number;
  component_id: string | null;
  destination_id?: string;
  name?: string;
  lat?: number;
  lng?: number;
  country?: string;
}

export interface RouteSegment {
  tour_id: string;
  tour_name: string | null;
  day_from: number;
  day_to: number;
  days: number;
}

// A whole route proposal: one tour leg, or two tours chained at a junction.
export interface RouteProposal {
  total_days: number;
  transfers: number;
  transfer_km: number;
  whole_tour: boolean;
  // AA-812 (tour-route only): "tour_graph" = the tour's own extracted route; "places" = built from
  // the tour's catalog places, each day pinned to a planner experience at that place.
  match?: "tour_graph" | "places";
  // AA-990 F2 (tour-route): the tour's length and how many route days carry a pin. AA-1130: routes also send
  // tour_days for a one-tour proposal (null for a chain), so the finder can say "days 1–7 of 8".
  tour_days?: number | null;
  pinned_days?: number;
  segments: RouteSegment[];
  days: RouteDay[];
}

// AA-812: what tour-route returns with a 404 when the planner has nothing for the tour.
export interface TourRouteFallback {
  title: string | null;
  country: string | null;
  duration_days: number | null;
  days: { day: number; title: string | null }[];
}

export interface CoverageLeg {
  tour_id: string;
  tour_name?: string | null;
  day_from: number;
  day_to: number;
  days: number;
  pins: string[];
}

export interface CoverageTransfer {
  from_pin: string;
  to_pin: string;
  from_name?: string | null;
  to_name?: string | null;
  km: number | null;
  ok: boolean;
  reason?: string;
}

// A day the traveller added on top of the AA legs (not part of any tour).
export interface CustomDay {
  day_id: string;
  kind: "extra_night" | "free_day" | "extend_end";
  after_component_id: string | null;
  note: string | null;
  customization: true;
}

export interface Coverage {
  coverable: boolean;
  legs: CoverageLeg[];
  transfers: CoverageTransfer[];
  gaps: CoverageTransfer[];
  leg_days: number;
  total_days: number;
  tours: number;
  custom_days: CustomDay[];
}

// An activity AA tours offer at a stop; selecting it pins its component.
export interface StopActivity {
  component_id: string;
  name: string;
  activity: string;
  intensity_level: string | null;
  duration_hint: string | null;
  text_extract: string | null;
  tour_count: number;
  selected: boolean;
}
