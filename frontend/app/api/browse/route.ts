import { NextRequest, NextResponse } from "next/server";
import { REQUEST_ID_HEADER, requestIdFor, upstreamLogLine } from "@/lib/requestId";
import { NOT_CONFIGURED, errorResponse, upstreamErrorBody, withApiErrors } from "@/lib/apiError";
import { tourRouteBffAnswer } from "@/lib/tourRoute";
import { browseCacheHeaders } from "@/lib/catalogPurge";
import { aiLimitHeaders } from "@/lib/tripProxy";
import { clientIp } from "@/lib/clientIp";
import { edgeGateOn, edgeGateRefusal } from "@/lib/edgeGate";
import { TENANT_SLUG_HEADER, tenantHeaders } from "@/lib/tenantProxy";
import { resolveTenant } from "@/lib/tenantSite";
import { assertionKeyMaterialFromEnv } from "@/lib/tenantAssertion";
import { tenantToursPath } from "@/lib/tenantTours";
import { scopedUpstreamPath } from "@/lib/routeFinder";
import { JSON_CONTENT_TYPE, jsonInit } from "@/lib/jsonResponse";

// BFF proxy to Lambda A (Map/Browse). Keeps BROWSE_API_URL server-side so
// the Lambda URL is never exposed to the browser. Maps a single
// ?resource= entrypoint onto the Lambda's REST paths.
const BROWSE_API_URL = process.env.BROWSE_API_URL ?? "";
// Shared secret the Lambdas verify (X-TripPlanner-Key). Server-side only —
// never exposed to the browser. Omitted header when unset (local dev).
const TRIPPLANNER_API_KEY = process.env.TRIPPLANNER_API_KEY ?? "";
// AA-1092: the tenant assertion is signed with its own key (lib/tenantAssertion.ts), never derived from the edge key
// once the task env carries TP_TENANT_ASSERTION_KEY. Server-side only.
const TENANT_ASSERTION_KEY = assertionKeyMaterialFromEnv(process.env);

function upstreamHeaders(extra: Record<string, string> = {}): HeadersInit {
  const h: Record<string, string> = { ...extra };
  if (TRIPPLANNER_API_KEY) h["x-tripplanner-key"] = TRIPPLANNER_API_KEY;
  return h;
}

function passthroughFilters(src: URLSearchParams, dst: URLSearchParams) {
  for (const k of ["activity", "intensity_level", "country", "season"]) {
    const v = src.get(k);
    if (v) dst.set(k, v);
  }
}

// AA-1200: the planner's language picks the search similarity floor; only "vi" passes (anything else = the default).
function passthroughLang(src: URLSearchParams, dst: URLSearchParams) {
  if (src.get("lang") === "vi") dst.set("lang", "vi");
}

async function GET(req: NextRequest) {
  // AA-871: one id per request, sent to the Lambda and echoed on the response.
  const requestId = requestIdFor(req.headers);
  if (!BROWSE_API_URL) return errorResponse(NOT_CONFIGURED, 503, requestId);
  const q = req.nextUrl.searchParams;
  const resource = q.get("resource");
  const filters = new URLSearchParams();
  passthroughFilters(q, filters);

  // null = a tenant slug that cannot be one (400 below, nothing reaches the Lambda).
  let upstreamPath: string | null;
  if (resource === "tiles") {
    const tileId = q.get("tile_id") ?? "";
    upstreamPath = `/browse/tiles/${encodeURIComponent(tileId)}?${filters}`;
  } else if (resource === "destination") {
    const id = q.get("id") ?? "";
    upstreamPath = `/browse/destinations/${encodeURIComponent(id)}`;
  } else if (resource === "search") {
    filters.set("q", q.get("q") ?? "");
    passthroughLang(q, filters);
    upstreamPath = `/browse/search?${filters}`;
  } else if (resource === "shapes") {
    // AA-847 slice 6d: line geometry by id (CDN-cacheable upstream).
    const r = new URLSearchParams({ ids: q.get("ids") ?? "", level: q.get("level") ?? "lo" });
    upstreamPath = `/browse/shapes?${r}`;
  } else if (resource === "stops") {
    // AA-1041: the trip's stops by component id with their place photo (CDN-cacheable upstream).
    const r = new URLSearchParams({ ids: q.get("ids") ?? "" });
    upstreamPath = `/browse/stops?${r}`;
  } else if (resource === "countries") {
    upstreamPath = `/browse/countries`;
  } else if (resource === "routes") {
    // AA-674 / PR-11: whole-route proposals from real AA tours.
    const r = new URLSearchParams({ country: q.get("country") ?? "", days: q.get("days") ?? "" });
    upstreamPath = `/browse/routes?${r}`;
  } else if (resource === "by-country") {
    const country = q.get("country") ?? "";
    upstreamPath = `/browse/by-country?country=${encodeURIComponent(country)}`;
  } else if (resource === "catalog-tours") {
    // AA-812: tour cards from the CIS catalog views (planner list view).
    const r = new URLSearchParams();
    for (const k of ["country", "min_days", "max_days", "month", "sort", "limit", "offset"]) {
      const v = q.get(k);
      if (v) r.set(k, v);
    }
    upstreamPath = `/browse/catalog/tours${r.toString() ? `?${r}` : ""}`;
  } else if (resource === "tenant-tours") {
    // AA-1094: an agency's own tours on its planner (/{slug}/plan; CIS catalog.v_tenant_tour_v1). The Lambda resolves
    // the slug (served tenants only, 404 otherwise); a slug that cannot be a tenant never reaches it.
    upstreamPath = tenantToursPath(q.get("tenant"), q);
  } else if (resource === "tour-route") {
    // AA-812: one tour's whole route ("Customise this trip").
    // source_id (stable) lets the Lambda resolve the current tour_id after a CIS re-upload.
    const r = new URLSearchParams();
    for (const k of ["tour_id", "source_id"]) {
      const v = q.get(k);
      if (v) r.set(k, v);
    }
    upstreamPath = `/browse/tour-route?${r}`;
  } else {
    return NextResponse.json({ error: "unknown resource" }, jsonInit({ status: 400 }));
  }
  // AA-1130: an agency's planner names its tenant on the route finder's reads (countries, routes, tour-route), so the
  // Lambda proposes only the tours the agency sells, under its own titles. A malformed slug never reaches the Lambda.
  upstreamPath = scopedUpstreamPath(resource, upstreamPath, q.get("tenant"));
  if (upstreamPath === null) {
    return NextResponse.json({ error: "bad tenant" }, jsonInit({ status: 400, headers: { "cache-control": "no-store" } }));
  }

  // AA-1015: search calls the embedding model, so it carries the traveller's address for the per-IP limit (30 a
  // minute; AA-1115: no signed-in allowance, the traveller sign-in is retired). Only search: the other reads are
  // CDN-cached and call no model.
  let limitHeaders: Record<string, string> = {};
  if (resource === "search") {
    // AA-1038: behind CloudFront and the web ACL's TripPlanner rules (ECS), search is answered only on its protected
    // path (lib/edgeGate.ts): there the rate rule and the Challenge are its bot check, before the Lambda is called.
    const gated = edgeGateRefusal("search", req.nextUrl.pathname, edgeGateOn());
    if (gated) {
      return NextResponse.json(gated.body, jsonInit({
        status: gated.status,
        headers: { "cache-control": "no-store", [REQUEST_ID_HEADER]: requestId },
      }));
    }
    limitHeaders = aiLimitHeaders(clientIp(req.headers));
    // AA-1038 R5 slice 3: a /{slug} planner's search names its tenant, so the Lambda applies that tenant's AI budget
    // and writes the ledger row for it. Signed here exactly as on /api/trip (lib/tenantProxy.ts); no header = AA's site.
    const pick = await tenantHeaders(req.headers.get(TENANT_SLUG_HEADER), TENANT_ASSERTION_KEY, resolveTenant);
    if (!pick.ok) {
      return NextResponse.json({ error: pick.error }, jsonInit({
        status: pick.status,
        headers: { "cache-control": "no-store", [REQUEST_ID_HEADER]: requestId },
      }));
    }
    limitHeaders = { ...limitHeaders, ...pick.headers };
  }
  const started = Date.now();
  const upstream = await fetch(`${BROWSE_API_URL}${upstreamPath}`, {
    headers: upstreamHeaders({ accept: "application/json", [REQUEST_ID_HEADER]: requestId, ...limitHeaders }),
  });
  let body = await upstream.text();
  console.log(
    upstreamLogLine({ route: "browse", op: resource ?? "unknown", status: upstream.status, ms: Date.now() - started, request_id: requestId }),
  );
  // Upstream cache-control decides what is cacheable (tiles/detail cacheable, search not). AA-987: a cacheable answer
  // is kept by the browser for 60 s at most (lib/catalogPurge.browseCacheHeaders); CloudFront does not cache /api/*.
  let cacheControl = upstream.headers.get("cache-control") ?? "no-store";
  let status = upstream.status;
  if (resource === "tour-route") {
    // AA-837 (D11): "no planner route for this tour" is a 200 `{ match: "none", tour }` for the
    // browser (an expected answer, not a red console error); the Lambda keeps its 404.
    const answer = tourRouteBffAnswer(upstream.status, body);
    if (answer.rewritten) {
      ({ status, body } = answer);
      cacheControl = "no-store";
    }
  }
  const cacheHeaders: Record<string, string> =
    status === 200 ? browseCacheHeaders(cacheControl) : { "cache-control": cacheControl };
  // AA-1111: an upstream 5xx (API Gateway's own body included) goes on as {"error": "<code>", "request_id"} only.
  return new NextResponse(upstreamErrorBody(status, body, requestId), {
    status,
    headers: {
      "content-type": JSON_CONTENT_TYPE,
      ...cacheHeaders,
      [REQUEST_ID_HEADER]: requestId,
    },
  });
}

// AA-1111: a throw answers 500 {"error": "internal", "request_id"} (lib/apiError.ts), never Next's bare 500. The
// handler keeps its name (GET) for the code-health baseline; the guarded one is what Next serves.
const guardedGET = withApiErrors("browse", GET);
export { guardedGET as GET };
