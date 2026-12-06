// AA-1264 (S300 UI audit journey J1, docs/audits/2026-12-01-S300-uiux-advisory/full/journeys/traveller.md of the root
// repo): "I want a trek in a country. Find one, make it mine, send it to my partner." on any deployment (BASE_URL), at
// 1440 x 900 and 390 x 844 (touch). Every tap goes through `tap()`, which counts it; the journey must end in at most
// JOURNEY_MAX_CLICKS (default 5) taps on both viewports (the audit counted 5 on desktop and 7 on a phone before).
//
// Path: home → the country's tile in "Where to go" → the first tour of the country's tour list → "Customise this trip"
// → the planner (a phone opens on the map, where the tour prompt shows, and moves to the trip by itself once the route
// is applied, no tap) → "Share this trip" (the trip panel's primary action on the AA
// demo) → the link is copied (desktop) or handed to the share sheet (phone; stubbed here, the URL is recorded).
//
// The catalog pages and the planner's catalog reads are the deployment's own (read only). The trip itself is mocked:
// every /api/trip call is answered here (page.route), so the run writes no guest trip; the stops it answers are the
// days of the real tour route the planner fetched (/api/browse?resource=tour-route...). Country: JOURNEY_COUNTRY (a
// slug, default "nepal"; the first tile when the home lists no such country). Writes results/journey-<project>.json
// (taps and seconds per step). "J1 returning" starts with one invented stop already in the trip: the planner asks
// "Add ... to your current trip?" and that prompt must be visible on both viewports (a phone used to open on the trip
// view with the prompt hidden behind it). Run: BASE_URL=<host> npx playwright test -c journey.config.ts
import { mkdirSync, writeFileSync } from "node:fs";
import { expect, test, type Locator, type Page, type Route } from "@playwright/test";

const MAX_CLICKS = Number(process.env.JOURNEY_MAX_CLICKS ?? "5");
const COUNTRY = (process.env.JOURNEY_COUNTRY ?? "nepal").toLowerCase();
const IDS = { sessionId: "4e5f6a7b-8c9d-4e0f-9a1b-2c3d4e5f6a70", tripId: "5f6a7b8c-9d0e-4f1a-8b2c-3d4e5f6a7b81" };

interface Step {
  step: string;
  taps: number;
  seconds: number;
}

interface RouteDayLike {
  day?: number;
  component_id?: string | null;
  name?: string;
  lat?: number;
  lng?: number;
  destination_id?: string;
  country?: string;
}

// An invented stop for the returning traveller's saved trip (not a catalog place).
const SAVED_STOP = {
  day: 1, component_id: "journey-saved-stop", name: "Sample Lakeside Village", rationale: null, lat: 27.7, lng: 85.3,
  destination_id: null, destination_name: "Sample Lakeside Village", country: null, activity: null, source_tour_id: null,
  source_day_index: null, precision: "point", located_by: "manual",
};

// The trip, answered by the test: empty (or one saved stop, `returning`) until the planner applies the tour's route,
// then those days.
async function mockTrip(page: Page, returning = false): Promise<{ applied: () => string[] }> {
  const routeDays = new Map<string, RouteDayLike>();
  let applied: string[] = [];
  page.on("response", async (res) => {
    if (!res.url().includes("/api/browse") || !res.url().includes("tour-route") || !res.ok()) return;
    try {
      const body = (await res.json()) as { proposal?: { days?: RouteDayLike[] } };
      for (const d of body.proposal?.days ?? []) if (d.component_id) routeDays.set(d.component_id, d);
    } catch {
      /* not JSON: the planner shows its own fallback and the journey fails on the missing trip */
    }
  });
  const itinerary = () => {
    const days = applied.map((id, i) => {
      const d = routeDays.get(id) ?? {};
      return {
        day: d.day ?? i + 1, component_id: id, name: d.name ?? null, rationale: null, lat: d.lat, lng: d.lng,
        destination_id: d.destination_id ?? null, destination_name: d.name ?? null, country: d.country ?? null,
        activity: null, source_tour_id: null, source_day_index: null, precision: "point", located_by: "manual",
      };
    });
    return returning && applied.length === 0 ? [SAVED_STOP] : days;
  };
  await page.addInitScript((ids) => {
    try {
      window.localStorage.setItem("aa-tripplanner:ids", JSON.stringify(ids));
    } catch {
      /* storage blocked: the planner makes its own ids; the mock answers any */
    }
    // The phone's share sheet cannot be driven headless: record what the page hands to it instead.
    const nav = navigator as Navigator & { share?: (d: ShareData) => Promise<void> };
    nav.share = async (d: ShareData) => {
      (window as unknown as { __sharedUrl?: string }).__sharedUrl = d.url;
    };
  }, IDS);
  await page.route("**/api/trip**", async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.pathname === "/api/trip/addons") return route.fulfill({ json: { trip_id: IDS.tripId, days: [], prices_shown: false } });
    if (url.pathname !== "/api/trip") return route.fulfill({ status: 404, json: { error: "not mocked" } });
    if (req.method() === "GET") {
      const resource = url.searchParams.get("resource");
      if (resource === "coverage") return route.fulfill({ status: 404, json: { error: "not found" } });
      if (resource) return route.fulfill({ json: { suggestions: [], activities: [] } });
      return route.fulfill({ json: { trip_id: IDS.tripId, itinerary: itinerary(), custom_days: [], unavailable_stops: [] } });
    }
    const body = req.postDataJSON() as { op?: string; component_ids?: string[] };
    if (body.op === "apply_route" && body.component_ids) {
      applied = [...body.component_ids];
      return route.fulfill({ json: { trip_id: IDS.tripId, itinerary: itinerary() } });
    }
    return route.fulfill({ json: { trip_id: IDS.tripId, itinerary: itinerary() } });
  });
  return { applied: () => applied };
}

// Home → country → first tour → "Customise this trip", each tap through the caller's `tap()`.
async function walkToPlanner(page: Page, tap: (t: Locator) => Promise<void>, done: (s: string, n: number) => void) {
  await page.goto("/", { waitUntil: "domcontentloaded" });
  done("home", 0);
  const tiles = page.locator('#destinations a[href^="/destinations/"]');
  await expect(tiles.first()).toBeVisible({ timeout: 30_000 });
  const wanted = page.locator(`#destinations a[href="/destinations/${COUNTRY}"]`);
  await tap((await wanted.count()) > 0 ? wanted.first() : tiles.first());
  await page.waitForURL(/\/destinations\/[a-z0-9-]+$/);
  done("country page", 1);
  const tours = page.locator('#tours a[href^="/tours/"]');
  await expect(tours.first()).toBeVisible({ timeout: 30_000 });
  await tap(tours.first());
  await page.waitForURL(/\/tours\//);
  done("tour page", 1);
  await tap(page.getByRole("link", { name: /customise this trip/i }).filter({ visible: true }).first());
  await page.waitForURL(/\/plan\?/, { timeout: 60_000 });
  done("planner opens", 1);
}

test("J1 returning: the add-to-trip prompt is visible and adding the route shows the trip", async ({ page }) => {
  test.skip(!process.env.BASE_URL, "BASE_URL is the deployment to walk");
  const trip = await mockTrip(page, true);
  const tap = async (target: Locator) => {
    await target.scrollIntoViewIfNeeded();
    await target.click();
  };
  await walkToPlanner(page, tap, () => {});
  const add = page.getByRole("button", { name: /add its route/i });
  await expect(add, "the prompt shows on the view the planner opened on").toBeVisible({ timeout: 60_000 });
  await tap(add);
  const share = page.getByTestId("share-copy").filter({ visible: true }).first();
  await expect(share, "after adding the route the trip is shown (a phone switches by itself)").toBeVisible({ timeout: 60_000 });
  expect(trip.applied().length, "the tour's route was applied to the trip").toBeGreaterThan(0);
});

test("J1: find a tour, make it yours and share it in at most the allowed taps", async ({ page, context, browserName }, info) => {
  test.skip(!process.env.BASE_URL, "BASE_URL is the deployment to walk");
  if (browserName === "chromium") await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const trip = await mockTrip(page);
  const steps: Step[] = [];
  let taps = 0;
  let mark = Date.now();
  const done = (step: string, stepTaps: number) => {
    steps.push({ step, taps: stepTaps, seconds: Math.round((Date.now() - mark) / 100) / 10 });
    mark = Date.now();
  };
  const tap = async (target: Locator) => {
    await target.scrollIntoViewIfNeeded();
    await target.click();
    taps += 1;
  };

  // 1-3. The country's tile in "Where to go" (the first tile when the home lists no such country), the first tour of
  // the country's tour list, "Customise this trip" (the sticky bar on a phone, the "Make it yours" card on a desktop).
  await walkToPlanner(page, tap, done);

  // 4. The planner shows the trip (a phone moves from the map to the trip view by itself once the route is applied)
  // and "Share this trip" is the primary.
  const share = page.getByTestId("share-copy").filter({ visible: true }).first();
  await expect(share).toBeVisible({ timeout: 60_000 });
  await expect(share).toHaveText(/share this trip/i);
  expect(trip.applied().length, "the tour's route was applied to the trip").toBeGreaterThan(0);
  done("trip shown", 0);

  // 5. Share it.
  await tap(share);
  await expect(page.getByTestId("share-trip").getByRole("status")).toHaveText(/link copied/i);
  const shared = await page.evaluate(() => (window as unknown as { __sharedUrl?: string }).__sharedUrl ?? null);
  const copied = shared ?? (await page.evaluate(() => navigator.clipboard.readText()).catch(() => null));
  expect(copied ?? "", "a share link of the trip").toMatch(/\/plan\/shared#v=1&s=/);
  done("shared", 1);

  mkdirSync("results", { recursive: true });
  writeFileSync(`results/journey-${info.project.name}.json`, JSON.stringify({ journey: "J1", taps, max: MAX_CLICKS, steps }, null, 2));
  expect(taps, `J1 took ${taps} taps: ${steps.map((s) => `${s.step} ${s.taps}`).join(", ")}`).toBeLessThanOrEqual(MAX_CLICKS);
});
