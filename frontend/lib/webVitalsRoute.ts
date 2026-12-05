// AA-1201 (S304/S305): what TripPlanner's Web Vitals server route (app/api/web-vitals/route.ts) does, testable without
// Next (lib/webVitalsRoute.test.ts). The kit reporter (ui/core/WebVitalsReporter.tsx, mounted in app/layout.tsx) sends
// one report when a page is hidden; handleWebVitals() refuses a request from another site (lib/guestToken.ts
// isSameOrigin: 403), drops a body over the kit cap, forwards the rest through the kit forwardBody (app "tripplanner",
// the site origin from here, GIT_SHA) to the CIS ingest with header X-Web-Vitals-App, and answers 204 whatever CIS says
// or when it is down: a dropped report must never be a console error of the page. On an agency's own domain
// (AA-1090 R8) /api/* passes unchanged, so the site origin is the agency's: CIS stores it only when that host is in its
// setting cis.web_vitals.allowed_origin_hosts. No guest cookie, no session, no secret: the ingest is public.
import { FORWARD_MAX_BYTES, WEB_VITALS_APP_HEADER, WEB_VITALS_INGEST_PATH, forwardBody } from "../ui/core/webVitals.ts";
import { isSameOrigin } from "./guestToken.ts";
import { JSON_CONTENT_TYPE } from "./jsonResponse.ts";
import { DEFAULT_CIS_PUBLIC_API_BASE } from "./tourPreview.ts";

export const WEB_VITALS_ROUTE = "/api/web-vitals";

interface HeaderSource {
  get(name: string): string | null;
}

/** The public origin of the site the browser was on: its Origin header when it names this host (http or https),
 * else https:// plus the forwarded or plain Host; null when there is no host. */
export function reportOrigin(headers: HeaderSource): string | null {
  const host = (headers.get("x-forwarded-host") ?? headers.get("host") ?? "").split(",")[0].trim().toLowerCase();
  if (!host) return null;
  const origin = headers.get("origin");
  if (origin) {
    try {
      const u = new URL(origin);
      if (u.host.toLowerCase() === host && (u.protocol === "https:" || u.protocol === "http:")) return u.origin;
    } catch {
      return null;
    }
    return null;
  }
  return `https://${host}`;
}

/** The CIS ingest URL under CIS_PUBLIC_API_BASE (the same base as the tour preview read). */
export function cisIngestUrl(env: Record<string, string | undefined> = process.env): string {
  const base = (env.CIS_PUBLIC_API_BASE || DEFAULT_CIS_PUBLIC_API_BASE).replace(/\/+$/, "");
  return `${base}${WEB_VITALS_INGEST_PATH}`;
}

const FORWARD_TIMEOUT_MS = 3000; // a report is best effort: never hold a server worker longer

/** Posts one forwarded report to the CIS ingest; never throws (a dropped report is only logged). The answer body is
 * not read: nothing of it reaches the browser. */
export async function forwardReport(url: string, body: string,
  fetchImpl: typeof fetch = fetch, warn: (line: string) => void = (l) => console.warn(l)): Promise<void> {
  try {
    const res = await fetchImpl(url, {
      method: "POST", body, cache: "no-store", signal: AbortSignal.timeout(FORWARD_TIMEOUT_MS),
      headers: { "content-type": JSON_CONTENT_TYPE, [WEB_VITALS_APP_HEADER]: "tripplanner" },
    });
    if (res.status >= 500) warn(`web-vitals: CIS ingest answered ${res.status}`);
  } catch (e) {
    warn(`web-vitals: CIS ingest unreachable (${e instanceof Error ? e.name : "error"})`);
  }
}

function answer(status: 204 | 403): Response {
  return new Response(null, { status, headers: { "cache-control": "no-store" } });
}

export interface WebVitalsRequest {
  headers: HeaderSource;
  text(): Promise<string>;
}

/** The route's answer to one browser report: 403 to another site, else 204 (forwarded when it is a report). */
export async function handleWebVitals(req: WebVitalsRequest, opts: {
  env?: Record<string, string | undefined>; fetchImpl?: typeof fetch; warn?: (line: string) => void;
} = {}): Promise<Response> {
  const env = opts.env ?? process.env;
  const origin = reportOrigin(req.headers);
  if (!isSameOrigin(req) || origin === null) return answer(403);
  if (Number(req.headers.get("content-length") ?? "0") > FORWARD_MAX_BYTES) return answer(204);
  let text: string;
  try {
    text = await req.text();
  } catch {
    return answer(204); // the browser went away mid-body
  }
  const body = forwardBody(text, { app: "tripplanner", origin, buildSha: env.GIT_SHA });
  if (body !== null) await forwardReport(cisIngestUrl(env), body, opts.fetchImpl, opts.warn);
  return answer(204);
}
