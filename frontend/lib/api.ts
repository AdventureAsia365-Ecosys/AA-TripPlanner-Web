// Thin client that talks to the BFF routes (never the Lambdas directly).
import { limitNotice, narrationNotice, type AiNoticeKey } from "./aiNotices";
import type {
  BrowseFilters,
  CountryOption,
  Coverage,
  CustomDay,
  DestinationDetail,
  DestinationPin,
  ItineraryDay,
  GeoJSONLine,
  RouteProposal,
  ShapeStatus,
  StopActivity,
  UnavailableStop,
} from "./types";
import type { TourList, TourSort } from "./catalogTypes";
import { readTourRoute, type TourRouteResult } from "./tourRoute";
import { COOKIES_NOTICE, COOKIES_REQUIRED, resetGuestIds, showGuestNotice } from "./guestIds";
import { BOT_CHECK_FAILED, CHAT_PATH, NARRATE_PATH, SEARCH_PATH, SEND_PATH, isBotRefusal } from "./botCheck";
import { readChatAnswer, type ChatAnswer } from "./planChat";
// AA-1038 R5 hosting: the web ACL's Challenge answer on the two model calls behind CloudFront (none elsewhere).
import { isWafChallenge, throughWafEdge } from "./wafChallenge";
// AA-1038 R5 slice 2: every /api/trip call names the page's tenant (none on the bare /plan).
import { plannerTenant, tenantFetch } from "./plannerTenant";
import { tripAddonsOf, type TripAddons } from "./dayAddons";
import { withTenant } from "./routeFinder";
import type { LeadBody } from "./leadForm";

function filterParams(f: BrowseFilters): string {
  const p = new URLSearchParams();
  if (f.activity) p.set("activity", f.activity);
  if (f.intensity_level) p.set("intensity_level", f.intensity_level);
  if (f.country) p.set("country", f.country);
  if (f.season) p.set("season", String(f.season));
  return p.toString();
}

export function tileScope(filters: BrowseFilters): string {
  // AA-1343: an agency's map holds its own countries only, so its tiles are never another page's.
  return `${plannerTenant() ?? ""}|${filterParams(filters)}`;
}

// AA-1343: the map's reads name the page's agency, as the route finder's do (none on AA's planner).
function mapParams(params: Record<string, string>, filters?: BrowseFilters): URLSearchParams {
  const p = new URLSearchParams(filters ? filterParams(filters) : "");
  for (const [k, v] of Object.entries(params)) p.set(k, v);
  return withTenant(p, plannerTenant());
}

// AA-812 hotfix: throws on a non-2xx (e.g. 503 under Lambda throttling) so the tile loader does not
// cache a failed tile as empty; it retries it on the next view instead.
export async function fetchTile(
  tileId: string,
  filters: BrowseFilters,
  signal?: AbortSignal,
): Promise<DestinationPin[]> {
  const res = await fetch(`/api/browse?${mapParams({ resource: "tiles", tile_id: tileId }, filters)}`, { signal });
  if (!res.ok) throw new Error(`tile ${tileId}: HTTP ${res.status}`);
  const data = await res.json();
  return data.destinations ?? [];
}

// AA-847 slice 6d: the geometry of line places (rivers, roads, trails) by id. Cached per id and level for the page's
// lifetime (shapes change rarely; the CDN caches the answer too). Ids already cached are not asked again.
export interface LineShape {
  id: string;
  status: ShapeStatus;
  geometry: GeoJSONLine | null;
}
const SHAPE_BATCH = 50;
const shapeCache = new Map<string, LineShape>();

export async function fetchShapes(ids: string[], level: "lo" | "mid"): Promise<Map<string, LineShape>> {
  const out = new Map<string, LineShape>();
  const missing: string[] = [];
  for (const id of new Set(ids)) {
    const hit = shapeCache.get(`${level}:${id}`);
    if (hit) out.set(id, hit);
    else missing.push(id);
  }
  for (let i = 0; i < missing.length; i += SHAPE_BATCH) {
    const batch = missing.slice(i, i + SHAPE_BATCH).sort();
    const res = await fetch(`/api/browse?resource=shapes&level=${level}&ids=${batch.map(encodeURIComponent).join(",")}`);
    if (!res.ok) continue; // a failed batch draws nothing now and is asked again on the next view
    const data = await res.json();
    for (const sh of (data.shapes ?? []) as LineShape[]) {
      shapeCache.set(`${level}:${sh.id}`, sh);
      out.set(sh.id, sh);
    }
  }
  return out;
}

// AA-1041 (items 1, 2, 6): the trip's stops by component id with their place photo and activity (GET /browse/stops,
// CDN-cacheable). Cached per id for the page's lifetime; ids already cached are not asked again. A failed batch gives
// no photo now (the icon tile shows) and is asked again on the next change of the trip.
export interface StopDetail {
  id: string;
  name: string;
  activity: string | null;
  duration_hint: string | null;
  source_tour_id: string | null;
  source_day_index: number | null;
  destination_id: string | null;
  destination_name: string | null;
  country: string | null;
  precision: string | null;
  // AA-1347: the place's point for the share view's map; null for a hidden place, absent in an older answer.
  located_by?: string | null;
  lat?: number | null;
  lng?: number | null;
  photo_url: string | null;
  photo_url_small: string | null;
  // AA-1439: the tour's published day count, first / last stop day and stop day count (lib/tripDays.ts); absent in an
  // older answer.
  tour_days?: number | null;
  tour_first_stop_day?: number | null;
  tour_last_stop_day?: number | null;
  tour_stop_days?: number | null;
}
const STOP_BATCH = 50;
const stopCache = new Map<string, StopDetail>();

export async function fetchStops(ids: string[]): Promise<{ stops: Map<string, StopDetail>; failed: boolean }> {
  const out = new Map<string, StopDetail>();
  const missing: string[] = [];
  let failed = false;
  for (const id of new Set(ids)) {
    const hit = stopCache.get(id);
    if (hit) out.set(id, hit);
    else missing.push(id);
  }
  for (let i = 0; i < missing.length; i += STOP_BATCH) {
    const batch = missing.slice(i, i + STOP_BATCH).sort();
    try {
      const res = await fetch(`/api/browse?resource=stops&ids=${batch.map(encodeURIComponent).join(",")}`);
      if (!res.ok) {
        failed = true;
        continue;
      }
      const data = await res.json();
      for (const st of (data.stops ?? []) as StopDetail[]) {
        stopCache.set(st.id, st);
        out.set(st.id, st);
      }
    } catch {
      failed = true;
    }
  }
  return { stops: out, failed };
}

export async function fetchDestination(
  id: string,
): Promise<DestinationDetail | null> {
  const res = await fetch(
    `/api/browse?resource=destination&id=${encodeURIComponent(id)}`,
  );
  if (!res.ok) return null;
  return res.json();
}

// AA-1130: on an agency's planner the countries are those of the tours the agency sells (lib/routeFinder.ts).
// null = the read failed (not "no country").
export async function fetchCountries(): Promise<CountryOption[] | null> {
  try {
    const res = await fetch(`/api/browse?${withTenant(new URLSearchParams({ resource: "countries" }), plannerTenant())}`);
    if (!res.ok) return null;
    const data = await res.json();
    return data.countries ?? [];
  } catch {
    return null;
  }
}

export async function fetchByCountry(
  country: string,
): Promise<DestinationPin[]> {
  const res = await fetch(
    `/api/browse?${mapParams({ resource: "by-country", country })}`,
  );
  if (!res.ok) return [];
  const data = await res.json();
  return data.destinations ?? [];
}

// `notice` (AA-1015): this visitor reached the per-IP search limit (429) or the bot check refused the request (403
// bot_check_failed, or (AA-1038) the web ACL challenged it: HTTP 202, never parsed as an answer; the planner then
// reloads itself once per 5 minutes for a new token); the caller keeps what the map shows and says why. Search has its own path for the bot check.
// AA-1200: `lang` is the planner's language; the backend picks its search similarity floor by it (Vietnamese queries
// score lower against the catalogue, so they have their own setting).
export async function search(
  q: string,
  filters: BrowseFilters,
  lang: "en" | "vi" = "en",
): Promise<{ pins: DestinationPin[]; notice: AiNoticeKey | null }> {
  // AA-1038 slice 3: a /{slug} planner names its tenant on search too (its AI budget), via tenantFetch.
  const res = await throughWafEdge(() => tenantFetch(
    `${SEARCH_PATH}?${mapParams({ q, lang }, filters)}`,
  ));
  if (isWafChallenge(res)) return { pins: [], notice: "botCheck" };
  if (res.status === 429) return { pins: [], notice: limitNotice("search") };
  if (res.status === 403 && isBotRefusal(res.status, await res.json().catch(() => null))) {
    return { pins: [], notice: "botCheck" };
  }
  if (!res.ok) return { pins: [], notice: null };
  const data = await res.json();
  return { pins: data.destinations ?? [], notice: null };
}

interface TripResponse {
  trip_id: string;
  itinerary: ItineraryDay[];
  status?: string;
  custom_days?: CustomDay[];
  // AA-986 L6: saved stops whose tour AA no longer serves (absent from older Lambdas).
  unavailable_stops?: UnavailableStop[];
}

export async function fetchTrip(tripId: string): Promise<TripResponse | null> {
  const res = await tenantFetch(`/api/trip?trip_id=${encodeURIComponent(tripId)}`);
  if (!res.ok) return null;
  return res.json();
}

// AA-1041 (item 7): the restore read with its failure told apart. A new trip (404: no draft yet, or not this
// browser's) is an empty trip; a 5xx or a network failure is an error the panel shows with a retry.
export async function loadTrip(tripId: string): Promise<{ trip: TripResponse | null; failed: boolean }> {
  try {
    const res = await tenantFetch(`/api/trip?trip_id=${encodeURIComponent(tripId)}`);
    if (res.ok) return { trip: (await res.json()) as TripResponse, failed: false };
    return { trip: null, failed: res.status >= 500 };
  } catch {
    return { trip: null, failed: true };
  }
}

// AA-827: every trip mutation goes through here (body always carries session_id + trip_id).
// - 401 guest_session_invalid (this browser's cookie does not match the stored session) or 403
//   forbidden (the trip belongs to another session): the stored ids are unusable, start a new trip
//   (resetGuestIds reloads the page, unless it just did).
// - 401 cookies_required: the request came without a cookie and the token minted for it was refused.
//   Retry once: if the cookie was only lost, the browser now holds the new one and the retry gets the
//   real answer. A second cookies_required means this browser does not keep the cookie: keep the ids,
//   say cookies are needed. A refused mutation changed nothing, so the retry is safe.
// `path`: POST /api/trip, or the narrate / send op's own path (AA-1015, the bot check: lib/botCheck.ts). The narrate
// path goes through the web ACL's Challenge step (AA-1038, lib/wafChallenge.ts: one reload of the planner); the send
// path is challenged too, but never reloads (sendToAdvisor). `challenged` = the web ACL answered with its Challenge
// (HTTP 202, no app answer), never reported as ok.
async function postTrip<T = Record<string, unknown>>(
  body: Record<string, unknown> & { session_id: string; trip_id: string },
  path: string = "/api/trip",
): Promise<{ ok: boolean; status: number; challenged: boolean; data: T & { error?: string } }> {
  const post = () =>
    tenantFetch(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
  const send = async () => {
    const res = path === NARRATE_PATH ? await throughWafEdge(post) : await post();
    const data = (await res.json().catch(() => ({}))) as T & { error?: string };
    return { res, data };
  };
  const cookiesRequired = (r: { res: Response; data: { error?: string } }) =>
    r.res.status === 401 && r.data.error === COOKIES_REQUIRED;

  let r = await send();
  if (cookiesRequired(r)) {
    r = await send();
    if (cookiesRequired(r)) showGuestNotice(COOKIES_NOTICE);
  }
  const { res, data } = r;
  if (
    (res.status === 401 && data.error === "guest_session_invalid") ||
    (res.status === 403 && data.error === "forbidden")
  ) {
    resetGuestIds({ sessionId: body.session_id, tripId: body.trip_id });
  }
  const challenged = isWafChallenge(res);
  return { ok: res.ok && !challenged, status: res.status, challenged, data };
}

export async function addComponent(
  tripId: string,
  sessionId: string,
  componentId: string,
): Promise<TripResponse> {
  const { data } = await postTrip<TripResponse>({
    op: "add",
    trip_id: tripId,
    session_id: sessionId,
    component_id: componentId,
  });
  return data;
}

export async function removeComponent(
  tripId: string,
  sessionId: string,
  componentId: string,
): Promise<TripResponse> {
  const { data } = await postTrip<TripResponse>({
    op: "remove",
    trip_id: tripId,
    session_id: sessionId,
    component_id: componentId,
  });
  return data;
}

export async function reorder(
  tripId: string,
  sessionId: string,
  orderedComponentIds: string[],
): Promise<TripResponse> {
  const { data } = await postTrip<TripResponse>({
    op: "reorder",
    trip_id: tripId,
    session_id: sessionId,
    ordered_component_ids: orderedComponentIds,
  });
  return data;
}

export async function narrate(
  tripId: string,
  sessionId: string,
  mode: "compose" | "renarrate" = "compose",
): Promise<{ ok: boolean; narration: string; source: string; notice: AiNoticeKey | null }> {
  const { ok, status, challenged, data } = await postTrip<{
    narration?: string;
    source?: string;
    ai_paused?: boolean;
    ai_budget_exhausted?: boolean;
  }>({
    op: "narrate",
    trip_id: tripId,
    session_id: sessionId,
    mode,
  }, NARRATE_PATH);
  // AA-1015: the per-session narration limit (429) or a bot-check refusal (403) keeps the current narration and says why.
  if (status === 429) return { ok: false, narration: "", source: "", notice: limitNotice("narrate") };
  if (challenged || isBotRefusal(status, data)) return { ok: false, narration: "", source: "", notice: "botCheck" };
  if (!ok) return { ok: false, narration: "", source: "", notice: null };
  return {
    ok: true,
    narration: data.narration ?? "",
    source: data.source ?? "",
    // AA-642 S0: AI paused / daily budget spent -> the basic narration plus a calm notice.
    notice: narrationNotice(data),
  };
}

export async function sendToAdvisor(
  tripId: string,
  sessionId: string,
  customer?: { name: string; phone: string; email: string; consent: boolean },
  lead?: LeadBody,
): Promise<{ status: number; body: TripResponse & { error?: string; fields?: string[] } }> {
  const { status, challenged, data } = await postTrip<TripResponse & { fields?: string[] }>({
    op: "send",
    trip_id: tripId,
    session_id: sessionId,
    customer,
    lead,
  }, SEND_PATH);
  // AA-1038 (review S272): behind the edge the web ACL challenges a send without a valid WAF token (HTTP 202, the app
  // never saw it, so nothing was stored). Answered as the bot-check refusal, whose line asks the traveller to reload
  // the page (that document load issues the token). No automatic reload here: it would lose the form they typed.
  if (challenged) return { status: 403, body: { error: BOT_CHECK_FAILED } as TripResponse & { error?: string } };
  return { status, body: data };
}

// AA-1041 slice 2: one planning chat message (POST /api/trip/chat, its own protected path). A web ACL Challenge is
// answered as the bot-check line without a planner reload (the conversation would be lost); the traveller reloads.
export async function sendChat(
  tripId: string,
  sessionId: string,
  message: string,
  history: { role: "user" | "assistant"; text: string }[],
): Promise<ChatAnswer> {
  try {
    const { status, challenged, data } = await postTrip<Record<string, unknown>>({
      op: "chat",
      trip_id: tripId,
      session_id: sessionId,
      message,
      history,
    }, CHAT_PATH);
    return readChatAnswer(status, challenged, data);
  } catch {
    return { kind: "error" };
  }
}

export interface Suggestion {
  id: string;
  name: string;
  lat: number;
  lng: number;
  country: string;
  component_count: number;
  // AA-674: how many real AA tours go there next from the trip's last stop (0 = taste fallback).
  tour_count?: number;
  why: string;
}

// Next-to-pin suggestions for the current trip (Assembly Lambda; per-visitor
// state, never cached). Returns [] when the trip is empty or has no basis.
// AA-674: candidates follow real AA tours; activity/intensity filters narrow them.
export async function fetchSuggestions(
  tripId: string,
  filters: BrowseFilters = {},
): Promise<Suggestion[]> {
  const p = new URLSearchParams({ resource: "suggestions", trip_id: tripId });
  if (filters.activity) p.set("activity", filters.activity);
  if (filters.intensity_level) p.set("intensity_level", filters.intensity_level);
  const res = await tenantFetch(`/api/trip?${p}`);
  if (!res.ok) return [];
  const data = await res.json();
  return data.suggestions ?? [];
}

// --- AA-674 / Jira PR-11 ----------------------------------------------------

// Whole-route proposals from real AA tours for a country and a number of days. AA-1130: on an agency's planner only
// the tours the agency sells, under its own titles (lib/routeFinder.ts).
export async function fetchRoutes(country: string, days: number): Promise<RouteProposal[]> {
  const p = withTenant(new URLSearchParams({ resource: "routes", country, days: String(days) }), plannerTenant());
  const res = await fetch(`/api/browse?${p}`);
  if (!res.ok) return [];
  const data = await res.json();
  return data.proposals ?? [];
}

// The leg chain of real tours that covers the trip, plus added days.
export async function fetchCoverage(tripId: string): Promise<Coverage | null> {
  const res = await tenantFetch(`/api/trip?resource=coverage&trip_id=${encodeURIComponent(tripId)}`);
  if (!res.ok) return null;
  return res.json();
}

// What AA tours do at a stop; selecting one pins its component.
export async function fetchStopActivities(tripId: string, destinationId: string): Promise<StopActivity[]> {
  const p = new URLSearchParams({ resource: "activities", trip_id: tripId, destination_id: destinationId });
  const res = await tenantFetch(`/api/trip?${p}`);
  if (!res.ok) return [];
  const data = await res.json();
  return data.activities ?? [];
}

// Start from a proposed route: pin its components in its day order.
export async function applyRoute(
  tripId: string,
  sessionId: string,
  componentIds: string[],
): Promise<TripResponse | null> {
  const { ok, data } = await postTrip<TripResponse>({
    op: "apply_route", trip_id: tripId, session_id: sessionId, component_ids: componentIds,
  });
  return ok ? data : null;
}

export async function addDay(
  tripId: string,
  sessionId: string,
  kind: CustomDay["kind"],
  afterComponentId?: string,
): Promise<CustomDay[] | null> {
  const { ok, data } = await postTrip<{ custom_days?: CustomDay[] }>({
    op: "add_day", trip_id: tripId, session_id: sessionId, kind, after_component_id: afterComponentId,
  });
  return ok ? data.custom_days ?? [] : null;
}

export async function removeDay(tripId: string, sessionId: string, dayId: string): Promise<CustomDay[] | null> {
  const { ok, data } = await postTrip<{ custom_days?: CustomDay[] }>({ op: "remove_day", trip_id: tripId, session_id: sessionId, day_id: dayId });
  return ok ? data.custom_days ?? [] : null;
}

// --- AA-812: catalog reads for the planner (list view, tour pre-fill) -------------------------

// Tour cards from the CIS catalog (via the browse Lambda). null = the read failed (show an error
// state), not "no tours".
export async function fetchCatalogTours(q: {
  country?: string;
  month?: number;
  sort?: TourSort;
  limit?: number;
  offset?: number;
}): Promise<TourList | null> {
  // AA-1094: on an agency's planner (/{slug}/plan) the list is that tenant's own tours (lib/tenantTours.ts).
  const tenant = plannerTenant();
  const p = new URLSearchParams({ resource: tenant ? "tenant-tours" : "catalog-tours" });
  if (tenant) p.set("tenant", tenant);
  if (q.country) p.set("country", q.country);
  if (q.month) p.set("month", String(q.month));
  if (q.sort) p.set("sort", q.sort);
  if (q.limit) p.set("limit", String(q.limit));
  if (q.offset) p.set("offset", String(q.offset));
  try {
    const res = await fetch(`/api/browse?${p}`);
    if (!res.ok) return null;
    return (await res.json()) as TourList;
  } catch {
    return null;
  }
}

// One tour's whole route as a route proposal (for "Customise this trip"); see lib/tourRoute.ts.
// AA-837: "no planner route" comes back as a 200 `{ match: "none" }`, so the console stays clean.
export type { TourRouteResult } from "./tourRoute";

export async function fetchTourRoute(
  tourId: string | undefined,
  sourceId?: string,
): Promise<TourRouteResult> {
  try {
    // AA-1130: on an agency's planner the tour route carries the agency's title (a tour it sells only).
    const p = withTenant(new URLSearchParams({ resource: "tour-route" }), plannerTenant());
    if (tourId) p.set("tour_id", tourId);
    if (sourceId) p.set("source_id", sourceId);
    const res = await fetch(`/api/browse?${p}`);
    const data = res.status === 404 || res.ok ? await res.json().catch(() => null) : null;
    return readTourRoute(res.status, data);
  } catch {
    return "error";
  }
}

// AA-1152: the AA add-ons of each day card (app/api/trip/addons/route.ts, lib/dayAddons.ts). A failed read is "no add-on".
export async function fetchTripAddons(tripId: string): Promise<TripAddons | null> {
  const res = await tenantFetch(`/api/trip/addons?${new URLSearchParams({ trip_id: tripId })}`);
  if (!res.ok) return null;
  return tripAddonsOf(await res.json().catch(() => null));
}

// Pick (POST) or unpick (DELETE) one add-on of one day; the answer is the trip's add-ons again (null when refused).
export async function setTripAddon(
  tripId: string,
  sessionId: string,
  day: number,
  componentId: string,
  picked: boolean,
): Promise<TripAddons | null> {
  const res = await tenantFetch("/api/trip/addons", {
    method: picked ? "POST" : "DELETE",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ trip_id: tripId, session_id: sessionId, day, component_id: componentId }),
  });
  if (!res.ok) return null;
  return tripAddonsOf(await res.json().catch(() => null));
}
