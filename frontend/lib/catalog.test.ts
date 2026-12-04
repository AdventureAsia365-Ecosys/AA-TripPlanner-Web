// AA-833: one throttled browse call (429/502/503) gets a single short retry; other errors do not.
// Run: npm test (node --test with type stripping; no extra dependencies).
import { afterEach, beforeEach, test } from "node:test";
import assert from "node:assert/strict";
import { CATALOG_REVALIDATE_S, answerAgeS, browseGet, getTenantTour } from "./catalog.ts";
import { CATALOG_CACHE_TAG, tenantCacheTag } from "./catalogPurge.ts";

type Init = { headers?: Record<string, string>; cache?: string; next?: { revalidate?: number; tags?: string[] } };
type Call = { url: string; headers: Record<string, string>; init: Init };
const realFetch = globalThis.fetch;
let calls: Call[] = [];

// Each queued item is a status code (JSON body {n: index}), a status with a `date` header, or an Error to throw.
type Reply = number | Error | { status: number; date: string };
function queue(...replies: Reply[]) {
  calls = [];
  globalThis.fetch = (async (url: string, init?: Init) => {
    calls.push({ url, headers: { ...(init?.headers ?? {}) }, init: init ?? {} });
    const r = replies.shift();
    if (r === undefined) throw new Error("unexpected extra fetch");
    if (r instanceof Error) throw r;
    const [status, headers] = typeof r === "number" ? [r, {}] : [r.status, { date: r.date }];
    return new Response(JSON.stringify({ n: calls.length }), { status, headers });
  }) as typeof fetch;
}

const TENANT = "0b6c1f7e-1a2b-4c3d-8e9f-0123456789ab";
const httpDate = (secondsAgo: number) => new Date(Date.now() - secondsAgo * 1000).toUTCString();

beforeEach(() => {
  process.env.BROWSE_API_URL = "https://browse.test";
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

test("a 200 is returned without a retry", async () => {
  queue(200);
  const res = await browseGet<{ n: number }>("/browse/catalog/tours", 0);
  assert.deepEqual(res, { ok: true, data: { n: 1 } });
  assert.equal(calls.length, 1);
});

for (const status of [429, 502, 503]) {
  test(`a ${status} is retried once and the retry's result is returned`, async () => {
    queue(status, 200);
    const res = await browseGet<{ n: number }>("/browse/catalog/destinations/vietnam", 0);
    assert.deepEqual(res, { ok: true, data: { n: 2 } });
    assert.equal(calls.length, 2);
    assert.equal(calls[1].url, "https://browse.test/browse/catalog/destinations/vietnam");
    // The retry must not share the first call's fetch memoisation key.
    assert.equal(calls[0].headers["x-browse-retry"], undefined);
    assert.equal(calls[1].headers["x-browse-retry"], "1");
  });
}

test("a network error is retried like a 502", async () => {
  queue(new Error("socket hang up"), 200);
  const res = await browseGet("/browse/catalog/sitemap", 0);
  assert.equal(res.ok, true);
  assert.equal(calls.length, 2);
});

test("only one retry: a second throttle is returned as the error", async () => {
  queue(503, 503);
  const res = await browseGet("/browse/catalog/tours", 0);
  assert.deepEqual(res, { ok: false, status: 503, error: "browse 503" });
  assert.equal(calls.length, 2);
});

for (const status of [400, 403, 404, 500]) {
  test(`a ${status} is returned at once`, async () => {
    queue(status);
    const res = await browseGet("/browse/catalog/tours/nope", 0);
    assert.deepEqual(res, { ok: false, status, error: `browse ${status}` });
    assert.equal(calls.length, 1);
  });
}

test("a missing BROWSE_API_URL is not retried", async () => {
  delete process.env.BROWSE_API_URL;
  queue();
  const res = await browseGet("/browse/catalog/tours", 0);
  assert.equal(res.ok, false);
  assert.equal(calls.length, 0);
});

// AA-1372: Next keeps a stale cached 200 when its background refresh answers 404 (it stores only a 200), so an agency
// tour page rendered per request kept AI text 78+ minutes after approval was switched back on. An agency read never
// uses a cached answer older than CATALOG_REVALIDATE_S.
test("answerAgeS reads the date header; no or a bad header is unknown", () => {
  const now = Date.parse("2027-03-01T10:00:00Z");
  assert.equal(answerAgeS("Mon, 01 Mar 2027 09:30:00 GMT", now), 1800);
  assert.equal(answerAgeS("Mon, 01 Mar 2027 10:00:05 GMT", now), 0); // a clock a little ahead is age 0
  assert.equal(answerAgeS(null, now), null);
  assert.equal(answerAgeS("not a date", now), null);
});

test("an agency tour read is tagged with the catalog and the agency, cached for the catalog TTL", async () => {
  queue({ status: 200, date: httpDate(5) });
  const res = await getTenantTour("/browse/tenant/atlas-trails/tours/river-days-3", TENANT);
  assert.equal(res.ok, true);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].init.next, { revalidate: CATALOG_REVALIDATE_S, tags: [CATALOG_CACHE_TAG, tenantCacheTag(TENANT)] });
  assert.equal(tenantCacheTag(TENANT), `tp-tenant:${TENANT}`);
});

test("a cached agency answer older than the TTL is read again uncached, and its 404 wins", async () => {
  queue({ status: 200, date: httpDate(CATALOG_REVALIDATE_S + 60) }, 404);
  const res = await getTenantTour("/browse/tenant/atlas-trails/tours/river-days-3", TENANT);
  assert.deepEqual(res, { ok: false, status: 404, error: "browse 404" });
  assert.equal(calls.length, 2);
  assert.equal(calls[1].init.cache, "no-store");
  assert.equal(calls[1].init.next, undefined);
  // A different memoisation key than the cached read of the same render.
  assert.equal(calls[0].headers["x-browse-fresh"], undefined);
  assert.equal(calls[1].headers["x-browse-fresh"], "1");
});

test("an old cached agency answer still served by the Lambda comes back from the uncached read", async () => {
  queue({ status: 200, date: httpDate(CATALOG_REVALIDATE_S * 3) }, { status: 200, date: httpDate(0) });
  const res = await getTenantTour("/browse/tenant/atlas-trails/tours/river-days-3", TENANT);
  assert.deepEqual(res, { ok: true, data: { n: 2 } });
});

test("a fresh or undated agency answer is used as is (one read)", async () => {
  for (const reply of [{ status: 200, date: httpDate(CATALOG_REVALIDATE_S - 30) }, 200] as Reply[]) {
    queue(reply);
    const res = await getTenantTour("/browse/tenant/atlas-trails/tours/river-days-3", TENANT);
    assert.equal(res.ok, true);
    assert.equal(calls.length, 1);
  }
});

test("the AA catalog reads keep the catalog tag only and no age check", async () => {
  queue({ status: 200, date: httpDate(CATALOG_REVALIDATE_S * 3) });
  const res = await browseGet("/browse/catalog/tours", 0);
  assert.equal(res.ok, true);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].init.next, { revalidate: CATALOG_REVALIDATE_S, tags: [CATALOG_CACHE_TAG] });
});
