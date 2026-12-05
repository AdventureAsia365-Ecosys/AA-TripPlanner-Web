// AA-1201 (S304/S305): TripPlanner's Web Vitals server route: the site origin it forwards, the CIS ingest URL, the
// handler (204 always, 403 only to another site; forwards as tripplanner with the X-Web-Vitals-App header; drops an
// oversized body) and the wiring (the layout mounts the kit reporter on the route). Run: npm test. Invented hosts.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { FORWARD_MAX_BYTES } from "../ui/core/webVitals.ts";
import { WEB_VITALS_ROUTE, cisIngestUrl, forwardReport, handleWebVitals, reportOrigin } from "./webVitalsRoute.ts";

const h = (m: Record<string, string>) => ({ get: (n: string) => m[n.toLowerCase()] ?? null });
const read = (p: string) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

test("reportOrigin takes the Origin of this host, else https plus the host", () => {
  assert.equal(reportOrigin(h({ host: "tripplanner.zz.test", origin: "https://tripplanner.zz.test" })),
    "https://tripplanner.zz.test");
  assert.equal(reportOrigin(h({ host: "localhost:3000", origin: "http://localhost:3000" })), "http://localhost:3000");
  assert.equal(reportOrigin(h({ "x-forwarded-host": "agency.zz.test", host: "10.0.0.5:3000" })), "https://agency.zz.test");
  assert.equal(reportOrigin(h({ host: "tripplanner.zz.test", origin: "https://evil.zz.test" })), null);
  assert.equal(reportOrigin(h({ host: "tripplanner.zz.test", origin: "null" })), null);
  assert.equal(reportOrigin(h({})), null);
});

test("cisIngestUrl is the ingest path under CIS_PUBLIC_API_BASE", () => {
  assert.equal(cisIngestUrl({}), "https://api-cis.lumiguides.it.com/content/web-vitals/v1/samples");
  assert.equal(cisIngestUrl({ CIS_PUBLIC_API_BASE: "https://cis.zz.test/" }),
    "https://cis.zz.test/content/web-vitals/v1/samples");
});

test("the layout mounts the kit reporter once on the route, which answers through handleWebVitals", () => {
  assert.equal(WEB_VITALS_ROUTE, "/api/web-vitals");
  const layout = read("app/layout.tsx");
  assert.match(layout, /<WebVitalsReporter endpoint=\{WEB_VITALS_ROUTE\} \/>/);
  assert.equal(layout.match(/<WebVitalsReporter /g)?.length, 1);
  const route = read("app/api/web-vitals/route.ts");
  assert.match(route, /withApiErrors\("web-vitals", \(req: NextRequest\): Promise<Response> => handleWebVitals\(req\)\)/);
  assert.doesNotMatch(route, /cookies|guestCookieName/);
});

test("forwardReport posts as tripplanner and never throws", async () => {
  const calls: [string, RequestInit][] = [];
  const lines: string[] = [];
  const ok = (async (url: string, init: RequestInit) => {
    calls.push([url, init]);
    return new Response(null, { status: 202 });
  }) as unknown as typeof fetch;
  await forwardReport("https://cis.zz.test/x", "{}", ok, (l) => lines.push(l));
  assert.equal(calls.length, 1);
  const headers = calls[0][1].headers as Record<string, string>;
  assert.equal(headers["X-Web-Vitals-App"], "tripplanner");
  assert.equal(calls[0][1].method, "POST");
  assert.equal(lines.length, 0);
  const failing = (async () => new Response(null, { status: 503 })) as unknown as typeof fetch;
  await forwardReport("https://cis.zz.test/x", "{}", failing, (l) => lines.push(l));
  const down = (async () => { throw new Error("down"); }) as unknown as typeof fetch;
  await forwardReport("https://cis.zz.test/x", "{}", down, (l) => lines.push(l));
  assert.deepEqual(lines, ["web-vitals: CIS ingest answered 503", "web-vitals: CIS ingest unreachable (Error)"]);
});

const SITE = "https://tripplanner.zz.test";
const REPORT = {
  nav_id: "0123456789abcdef0123456789abcdef", route: "/plan", device: "mobile", nav_type: "navigate",
  metrics: [{ name: "INP", value: 120, id: "v5-1-2" }],
};
const ENV = { CIS_PUBLIC_API_BASE: "https://cis.zz.test", GIT_SHA: "ABCDEF0" };

function req(body: string, headers: Record<string, string> = { origin: SITE }) {
  return { headers: h({ host: "tripplanner.zz.test", ...headers }), text: async () => body };
}

function recorder(answer: () => Response = () => new Response(null, { status: 202 })) {
  const calls: [string, RequestInit][] = [];
  const lines: string[] = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    calls.push([url, init]);
    return answer();
  }) as unknown as typeof fetch;
  return { calls, lines, opts: { env: ENV, fetchImpl, warn: (l: string) => lines.push(l) } };
}

test("handleWebVitals forwards a same-site report as tripplanner with its origin and commit, answering 204", async () => {
  const { calls, opts } = recorder();
  const res = await handleWebVitals(req(JSON.stringify({ ...REPORT, app: "cis", origin: "https://zz.test" })), opts);
  assert.equal(res.status, 204);
  assert.equal(res.headers.get("cache-control"), "no-store");
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "https://cis.zz.test/content/web-vitals/v1/samples");
  assert.equal((calls[0][1].headers as Record<string, string>)["X-Web-Vitals-App"], "tripplanner");
  assert.deepEqual(JSON.parse(calls[0][1].body as string),
    { app: "tripplanner", origin: SITE, build_sha: "abcdef0", ...REPORT });
});

test("handleWebVitals refuses another site 403 and forwards nothing", async () => {
  const { calls, opts } = recorder();
  assert.equal((await handleWebVitals(req(JSON.stringify(REPORT), { origin: "https://evil.zz.test" }), opts)).status, 403);
  assert.equal(calls.length, 0);
});

test("handleWebVitals answers 204 without forwarding an oversized, broken or unreadable body", async () => {
  const { calls, opts } = recorder();
  assert.equal((await handleWebVitals(req("x".repeat(FORWARD_MAX_BYTES + 1)), opts)).status, 204);
  assert.equal((await handleWebVitals(req("{}", { origin: SITE, "content-length": String(FORWARD_MAX_BYTES + 1) }),
    opts)).status, 204);
  assert.equal((await handleWebVitals(req("not json"), opts)).status, 204);
  const gone = { headers: h({ host: "tripplanner.zz.test", origin: SITE }), text: async () => { throw new Error("aborted"); } };
  assert.equal((await handleWebVitals(gone, opts)).status, 204);
  assert.equal(calls.length, 0);
});

test("handleWebVitals answers 204 when CIS fails or is down", async () => {
  const failing = recorder(() => new Response(null, { status: 503 }));
  assert.equal((await handleWebVitals(req(JSON.stringify(REPORT)), failing.opts)).status, 204);
  const down = recorder(() => { throw new TypeError("fetch failed"); });
  assert.equal((await handleWebVitals(req(JSON.stringify(REPORT)), down.opts)).status, 204);
  assert.deepEqual([...failing.lines, ...down.lines],
    ["web-vitals: CIS ingest answered 503", "web-vitals: CIS ingest unreachable (TypeError)"]);
});
