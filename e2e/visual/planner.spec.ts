// AA-1041 (R7 slice 1) — planner interactions at 1440 x 900 and 390 x 844 (touch), on any deployment (BASE_URL):
//   - reorder: keyboard on a stop handle (Home), a touch drag of a stop handle (390), a tap on the handle and a menu
//     item (390, no drag), undo; each saved as ONE reorder op carrying every component id (the way the planner saves
//     an order); two quick key presses with a slow first answer are saved in order and never jump back;
//   - map / list sync: hover of a stop row highlights its map marker, hover / click of a marker highlights the row,
//     "Show on map" on a phone switches to the map with the stop highlighted;
//   - photos and icons: a stop with a CIS photo shows it, one without shows its icon tile;
//   - kit states: an error with a retry when the saved trip cannot be read; the read-only share view, which prints in
//     the light theme for a viewer on the dark theme;
//   - planning chat (AA-1041 slice 2): a suggestion is applied with the planner's own mutations (remove, then
//     apply-route); a paused chat at a money cap says so and closes the composer, an outage keeps it open;
//   - AA add-ons on the day cards (AA-1152): a day lists its add-ons and a pick is saved; an add-on answer of another
//     shape leaves the planner working (S291: it took the whole planner down to the error page).
// Every /api/* call is answered by the test (page.route): no trip is written, no catalog row is read, the fixture
// names are invented. /api/trip itself and each /api/trip/<path> the planner reads are answered explicitly; any other
// /api/trip/<path> gets a 404 (the planner's "nothing to show" path), never the trip body (S291: the catch-all once
// answered the new add-on read with the trip, and every planner test timed out on the error page). The map itself is real (Mapbox, the deployment's token), so the sync tests need a build with
// NEXT_PUBLIC_MAPBOX_TOKEN. Run: BASE_URL=<host> npx playwright test -c planner.config.ts
import { expect, test, type Page, type Route } from "@playwright/test";
import { lightTokenRgb } from "./tokens.ts";

const IDS = { sessionId: "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b", tripId: "7a2b3c4d-5e6f-4a70-8b8c-9d0e1f2a3b4c" };
const A = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
const B = "1b2c3d4e-5f6a-4b7c-9d8e-0f1a2b3c4d5e";
const C = "2c3d4e5f-6a7b-4c8d-8e9f-1a2b3c4d5e6f";
const D = "3d4e5f6a-7b8c-4d9e-9f0a-2b3c4d5e6f70";
const PHOTO = "https://photos.invalid/tp-test/pell.png";

// A and B/C (one shared tour day) and D (no tour day). Invented places; plausible inland points for the map.
const STOPS = [
  { component_id: A, name: "Morning market walk", destination_name: "Dravin", activity: "local_immersion",
    source_tour_id: "src-test", source_day_index: 1, lat: 19.88, lng: 102.14, destination_id: "dd000001-0000-4000-8000-000000000001" },
  { component_id: B, name: "Old town temple visit", destination_name: "Pell", activity: "cultural_heritage",
    source_tour_id: "src-test", source_day_index: 2, lat: 18.93, lng: 102.45, destination_id: "dd000001-0000-4000-8000-000000000002" },
  { component_id: C, name: "Cooking class with a family", destination_name: "Pell", activity: "culinary",
    source_tour_id: "src-test", source_day_index: 2, lat: 18.93, lng: 102.45, destination_id: "dd000001-0000-4000-8000-000000000002" },
  { component_id: D, name: "Kayaking on Lake Miren", destination_name: "Miren", activity: "water_activities",
    source_tour_id: null, source_day_index: null, lat: 17.97, lng: 102.6, destination_id: "dd000001-0000-4000-8000-000000000003" },
];

function withDays(ids: string[]) {
  let day = 0;
  let prev: string | null = null;
  return ids.map((id) => {
    const s = STOPS.find((x) => x.component_id === id)!;
    const key = s.source_tour_id && s.source_day_index ? `${s.source_tour_id}|${s.source_day_index}` : null;
    if (!(key && key === prev)) day += 1;
    prev = key;
    return { ...s, day, rationale: null, precision: "point", located_by: "manual" };
  });
}

// A 1 x 1 PNG for the stop photo.
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

interface Mock {
  reorders: string[][];
  // How many reorder answers had left the mock, by the order the requests arrived.
  answered: number;
  // For each reorder request: how many earlier reorder requests were still unanswered when it arrived (0 = the
  // planner waited for the previous answer before sending; more = two saves on the wire at once).
  heldAtArrival: number[];
  // With holdReorders: lets reorder answer n leave the mock (0-based, in the order the requests arrived).
  release: (n: number) => void;
  tripStatus: number;
  // AA-1041 slice 2: the mutations a planning chat suggestion ran.
  removed: string[];
  applied: string[][];
  // AA-1152: the add-on picks (POST /api/trip/addons bodies).
  addonPicks: Record<string, unknown>[];
}

// AA-1152: the add-on read of a trip with none (the default answer of GET /api/trip/addons).
const NO_ADDONS = { trip_id: IDS.tripId, days: [], prices_shown: false };

// holdReorders: each reorder answer waits until the test calls mock.release(n), however long the page takes (no
// timer: the deployed host at 1440 draws the real map beside the list and is slower than a local `next start`).
// addons: the body of GET /api/trip/addons (default: no add-on); a pick answers it again with that add-on selected.
async function mockApis(
  page: Page,
  opts: { tripStatus?: number; holdReorders?: boolean; addons?: unknown; order?: string[] } = {},
): Promise<Mock> {
  const gates: { open: () => void; opened: Promise<void> }[] = [];
  const gate = (n: number) => {
    while (gates.length <= n) {
      let open = () => {};
      const opened = new Promise<void>((r) => (open = r));
      gates.push({ open, opened });
    }
    return gates[n];
  };
  const mock: Mock = {
    reorders: [],
    answered: 0,
    heldAtArrival: [],
    release: (n) => gate(n).open(),
    tripStatus: opts.tripStatus ?? 200,
    removed: [],
    applied: [],
    addonPicks: [],
  };
  let addons: unknown = opts.addons ?? NO_ADDONS;
  let order = opts.order ?? STOPS.map((s) => s.component_id);
  await page.addInitScript((ids) => {
    try {
      window.localStorage.setItem("aa-tripplanner:ids", JSON.stringify(ids));
    } catch {
      /* storage blocked: the test fails on the missing trip */
    }
  }, IDS);
  await page.route(PHOTO, (r) => r.fulfill({ status: 200, contentType: "image/png", body: PNG }));
  await page.route("**/api/trip**", async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.pathname === "/api/trip/addons") {
      if (req.method() === "GET") return route.fulfill({ json: addons });
      const pick = req.postDataJSON() as { day: number; component_id: string };
      mock.addonPicks.push(pick);
      addons = selectAddon(addons, pick.day, pick.component_id, req.method() === "POST");
      return route.fulfill({ json: addons });
    }
    if (url.pathname !== "/api/trip") return route.fulfill({ status: 404, json: { error: "not mocked" } });
    if (req.method() === "GET") {
      if (url.searchParams.get("resource") === "coverage") return route.fulfill({ status: 404, json: { error: "not found" } });
      if (url.searchParams.get("resource")) return route.fulfill({ json: { suggestions: [], activities: [] } });
      if (mock.tripStatus !== 200) return route.fulfill({ status: mock.tripStatus, json: { error: "unavailable" } });
      return route.fulfill({ json: { trip_id: IDS.tripId, itinerary: withDays(order), custom_days: [], unavailable_stops: [] } });
    }
    const body = req.postDataJSON() as {
      op: string;
      ordered_component_ids?: string[];
      component_id?: string;
      component_ids?: string[];
    };
    if (body.op === "remove" && body.component_id) {
      mock.removed.push(body.component_id);
      order = order.filter((id) => id !== body.component_id);
      return route.fulfill({ json: { trip_id: IDS.tripId, itinerary: withDays(order) } });
    }
    if (body.op === "apply_route" && body.component_ids) {
      mock.applied.push(body.component_ids);
      order = [...body.component_ids, ...order.filter((id) => !body.component_ids!.includes(id))];
      return route.fulfill({ json: { trip_id: IDS.tripId, itinerary: withDays(order) } });
    }
    if (body.op === "reorder" && body.ordered_component_ids) {
      const n = mock.reorders.push(body.ordered_component_ids) - 1;
      const mine = body.ordered_component_ids;
      mock.heldAtArrival[n] = n - mock.answered;
      if (opts.holdReorders) await gate(n).opened;
      order = mine;
      mock.answered += 1;
      return route.fulfill({ json: { trip_id: IDS.tripId, itinerary: withDays(mine) } });
    }
    return route.fulfill({ status: 400, json: { error: "not mocked" } });
  });
  await page.route("**/api/browse**", async (route: Route) => {
    const url = new URL(route.request().url());
    const resource = url.searchParams.get("resource");
    if (resource === "stops") {
      const ids = (url.searchParams.get("ids") ?? "").split(",");
      return route.fulfill({
        json: {
          stops: STOPS.filter((s) => ids.includes(s.component_id)).map((s) => ({
            id: s.component_id, name: s.name, activity: s.activity, duration_hint: null,
            source_tour_id: s.source_tour_id, source_day_index: s.source_day_index, destination_id: s.destination_id,
            destination_name: s.destination_name, country: "Laos", precision: "point",
            located_by: "manual", lat: s.lat, lng: s.lng,
            // Pell has a CIS photo; the other places do not (their rows show the icon tile).
            photo_url: s.destination_name === "Pell" ? PHOTO : null,
            photo_url_small: s.destination_name === "Pell" ? PHOTO : null,
          })),
        },
      });
    }
    if (resource === "countries") return route.fulfill({ json: { countries: [] } });
    if (resource === "tiles" || resource === "by-country") return route.fulfill({ json: { destinations: [] } });
    if (resource === "shapes") return route.fulfill({ json: { level: "lo", shapes: [] } });
    return route.fulfill({ json: {} });
  });
  return mock;
}

// The add-on answer after a pick (selected) or an unpick of one add-on of one day.
function selectAddon(body: unknown, day: number, componentId: string, selected: boolean): unknown {
  const data = body as { days: { day: number; addons: { component_id: string; selected: boolean }[] }[] };
  return {
    ...data,
    days: data.days.map((d) =>
      d.day !== day ? d : { ...d, addons: d.addons.map((a) => (a.component_id === componentId ? { ...a, selected } : a)) },
    ),
  };
}

// Uncaught errors of the page, so a planner that fell to its error page says why instead of a bare 20 s timeout.
const pageErrors = new WeakMap<Page, string[]>();

async function openPlanner(page: Page, mobile: boolean) {
  const errors: string[] = [];
  pageErrors.set(page, errors);
  page.on("pageerror", (e) => errors.push(e.message));
  const res = await page.goto("/plan", { waitUntil: "load" });
  if (res?.status() === 202) {
    // The web ACL's Challenge on the first document load: the browser solves it and reloads the page.
    await page.waitForResponse((r) => new URL(r.url()).pathname === "/plan" && r.status() !== 202, { timeout: 30_000 });
    await page.waitForLoadState("load");
  }
  try {
    if (mobile) await page.getByRole("button", { name: /Your trip/ }).click({ timeout: 20_000 });
    await expect(page.getByTestId("day-list")).toBeVisible({ timeout: 20_000 });
  } catch (e) {
    if (errors.length) throw new Error(`the planner threw before its day list showed: ${errors.join(" | ")}`, { cause: e });
    throw e;
  }
}

const isMobile = (name: string) => name === "390";
const stopNames = (page: Page) => page.getByTestId("day-list").locator("[data-stop] p.truncate").allInnerTexts();

test("reorder by keyboard is saved as one reorder op, and undo puts it back", async ({ page }, info) => {
  const mock = await mockApis(page);
  await openPlanner(page, isMobile(info.project.name));
  const handle = page.locator(`[data-handle="${D}"]`);
  await handle.focus();
  await page.keyboard.press("Home");
  await expect.poll(() => mock.reorders.length).toBe(1);
  expect(mock.reorders[0]).toEqual([D, A, B, C]);
  await expect.poll(() => stopNames(page)).toEqual([
    "Kayaking on Lake Miren", "Morning market walk", "Old town temple visit", "Cooking class with a family"]);
  await expect(page.getByTestId("reorder-announce")).toHaveText("Moved Day 3: Kayaking on Lake Miren to position 1 of 4.");
  await expect(page.locator(`[data-handle="${D}"]`)).toBeFocused();
  await page.getByTestId("reorder-undo").click();
  await expect.poll(() => mock.reorders.length).toBe(2);
  expect(mock.reorders[1]).toEqual([A, B, C, D]);
  await expect(page.getByTestId("reorder-undo")).toHaveCount(0);
});

test("two quick key presses with a slow first answer: saved in order, the list never jumps back", async ({ page }, info) => {
  const mock = await mockApis(page, { holdReorders: true });
  await openPlanner(page, isMobile(info.project.name));
  await page.locator(`[data-handle="${D}"]`).focus();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  const target = ["Morning market walk", "Kayaking on Lake Miren", "Old town temple visit", "Cooking class with a family"];
  // The second move shows at once, while the first save is still waiting for its answer (held by the mock).
  await expect.poll(() => stopNames(page)).toEqual(target);
  await expect.poll(() => mock.reorders.length).toBe(1);
  expect(mock.reorders[0]).toEqual([A, B, D, C]);
  // The first answer leaves; the second save goes out only now. Its answer is held: if the first answer (the older
  // order) were drawn, the list would show it here.
  mock.release(0);
  await expect.poll(() => mock.reorders.length).toBe(2);
  expect(mock.reorders).toEqual([[A, B, D, C], [A, D, B, C]]);
  expect(await stopNames(page)).toEqual(target);
  mock.release(1);
  await expect.poll(() => mock.answered).toBe(2);
  await expect.poll(() => stopNames(page)).toEqual(target);
  // Never two saves on the wire at once, however slow the host is.
  expect(mock.heldAtArrival).toEqual([0, 0]);
  await expect(page.locator(`[data-handle="${D}"]`)).toBeFocused();
});

test("reorder by tap only at 390: the handle opens a move menu", async ({ page }, info) => {
  test.skip(!isMobile(info.project.name), "tap runs on the 390 phone project");
  const mock = await mockApis(page);
  await openPlanner(page, true);
  await page.locator(`[data-handle="${D}"]`).tap();
  const menu = page.getByTestId("reorder-menu");
  await expect(menu).toBeVisible();
  await expect(menu.getByTestId("move-down")).toBeDisabled();
  await menu.getByTestId("move-up").tap();
  await expect.poll(() => mock.reorders.length).toBe(1);
  expect(mock.reorders[0]).toEqual([A, B, D, C]);
  await expect(menu).toHaveCount(0);
  await page.locator(`[data-handle="${D}"]`).tap();
  await page.getByTestId("reorder-menu").getByTestId("move-first").tap();
  await expect.poll(() => mock.reorders.length).toBe(2);
  expect(mock.reorders[1]).toEqual([D, A, B, C]);
  await expect(page.getByTestId("reorder-announce")).toHaveText(/to position 1 of 4/);
});

test("a day with two stops moves as a whole (day handle, arrow key)", async ({ page }, info) => {
  const mock = await mockApis(page);
  await openPlanner(page, isMobile(info.project.name));
  await page.locator(`[data-handle="day:${B}"]`).focus();
  await page.keyboard.press("ArrowDown");
  await expect.poll(() => mock.reorders.length).toBe(1);
  expect(mock.reorders[0]).toEqual([A, D, B, C]);
});

test("the move menu by keyboard (Enter) and by mouse click; Escape returns focus to the handle", async ({ page }, info) => {
  const mock = await mockApis(page);
  await openPlanner(page, isMobile(info.project.name));
  const handle = page.locator(`[data-handle="${A}"]`);
  await handle.focus();
  await page.keyboard.press("Enter");
  const menu = page.getByTestId("reorder-menu");
  await expect(menu.getByTestId("move-down")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(handle).toBeFocused();
  if (!isMobile(info.project.name)) {
    await handle.click();
    await page.getByTestId("reorder-menu").getByTestId("move-last").click();
    await expect.poll(() => mock.reorders.length).toBe(1);
    expect(mock.reorders[0]).toEqual([B, C, D, A]);
  }
});

test("reorder by a touch drag of the handle at 390", async ({ page }, info) => {
  test.skip(!isMobile(info.project.name), "touch drag runs on the 390 phone project");
  const mock = await mockApis(page);
  await openPlanner(page, true);
  const from = await page.locator(`[data-handle="${A}"]`).boundingBox();
  const to = await page.locator(`[data-handle="${D}"]`).boundingBox();
  expect(from && to).toBeTruthy();
  const x = from!.x + from!.width / 2;
  const y0 = from!.y + from!.height / 2;
  const y1 = to!.y + to!.height / 2 + 12;
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y: y0 }] });
  for (let i = 1; i <= 7; i++) {
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x, y: y0 + ((y1 - y0) * i) / 8 }] });
  }
  // A quick flick: the last move and the release are sent together, so the release can arrive before the last move
  // has rendered; the stop must still land where the finger let go (it once landed one slot short, S301).
  await Promise.all([
    cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x, y: y1 }] }),
    cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }),
  ]);
  await expect.poll(() => mock.reorders.length).toBe(1);
  expect(mock.reorders[0]).toEqual([B, C, D, A]);
  await expect.poll(() => stopNames(page)).toEqual([
    "Old town temple visit", "Cooking class with a family", "Kayaking on Lake Miren", "Morning market walk"]);
  // A drag does not open the move menu, and the next tap still does.
  await expect(page.getByTestId("reorder-menu")).toHaveCount(0);
  await page.locator(`[data-handle="${B}"]`).tap();
  await expect(page.getByTestId("reorder-menu")).toBeVisible();
});

test("stop photos and icons: a CIS photo where there is one, the icon tile otherwise", async ({ page }, info) => {
  await mockApis(page);
  await openPlanner(page, isMobile(info.project.name));
  const list = page.getByTestId("day-list");
  await expect(list.getByTestId("stop-photo").first()).toHaveAttribute("src", PHOTO);
  await expect(list.getByTestId("stop-photo-fallback").first()).toBeVisible();
  // The day of Pell (two stops) shows its photo once, and each of its stops an icon or a small photo.
  await expect(list.getByTestId("day")).toHaveCount(3);
});

test("map / list sync: row hover lights the marker, marker hover and click light the row", async ({ page }, info) => {
  test.skip(isMobile(info.project.name), "hover sync runs on the desktop project; the phone test is below");
  await mockApis(page);
  await openPlanner(page, false);
  const marker = page.locator(`[data-testid="trip-stop-marker"][data-component-ids~="${D}"]`);
  await expect(marker, "needs a build with the Mapbox token").toHaveCount(1, { timeout: 30_000 });
  await page.locator(`[data-stop="${D}"]`).hover();
  await expect(marker).toHaveAttribute("data-active", "true");
  await page.getByTestId("day-list").locator(`[data-stop="${A}"]`).hover();
  await expect(marker).toHaveAttribute("data-active", "false");
  const markerA = page.locator(`[data-testid="trip-stop-marker"][data-component-ids~="${A}"]`);
  await markerA.hover();
  await expect(page.locator(`[data-stop="${A}"]`)).toHaveAttribute("data-active", "true");
  await marker.click();
  await page.mouse.move(5, 300);
  await expect(page.locator(`[data-stop="${D}"]`)).toHaveAttribute("data-active", "true");
  await expect(marker).toHaveAccessibleName("Day 3: Kayaking on Lake Miren");
});

test("map / list sync on a phone: Show on map switches to the map with the stop lit", async ({ page }, info) => {
  test.skip(!isMobile(info.project.name), "the phone layout only");
  await mockApis(page);
  await openPlanner(page, true);
  await page.locator(`[data-stop="${D}"]`).getByTestId("show-on-map").click();
  const marker = page.locator(`[data-testid="trip-stop-marker"][data-component-ids~="${D}"]`);
  await expect(marker, "needs a build with the Mapbox token").toBeVisible({ timeout: 30_000 });
  await expect(marker).toHaveAttribute("data-active", "true");
});

test("the saved trip cannot be read: kit error state with a working retry", async ({ page }, info) => {
  const mock = await mockApis(page, { tripStatus: 503 });
  const res = await page.goto("/plan", { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  if (isMobile(info.project.name)) await page.getByRole("button", { name: /Your trip/ }).click();
  await expect(page.getByTestId("trip-load-error")).toBeVisible({ timeout: 20_000 });
  mock.tripStatus = 200;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByTestId("day-list")).toBeVisible();
});

test("the share view shows the shared stops read-only, with print and calendar", async ({ page }) => {
  await mockApis(page);
  const frag = new URLSearchParams({ v: "1", s: [D, A, B, C].join("."), d: "n0,f" }).toString();
  const res = await page.goto(`/plan/shared#${frag}`, { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  const days = page.getByTestId("shared-days");
  await expect(days).toBeVisible({ timeout: 20_000 });
  await expect(days.locator("> li")).toHaveCount(3);
  await expect(days.locator("> li").first()).toContainText("Kayaking on Lake Miren");
  await expect(page.getByText("Extra night after Kayaking on Lake Miren")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 days in Laos");
  await expect(page.getByRole("button", { name: "Print or save as PDF" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Add to calendar (.ics)" })).toBeDisabled();
  await page.getByLabel("First day").fill("2027-03-14");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Add to calendar (.ics)" }).click();
  expect((await download).suggestedFilename()).toBe("trip.ics");
});

test("the share view prints in the light theme for a viewer on the dark theme", async ({ page }) => {
  await mockApis(page);
  await page.emulateMedia({ colorScheme: "dark" });
  const frag = new URLSearchParams({ v: "1", s: [A, B].join(".") }).toString();
  const res = await page.goto(`/plan/shared#${frag}`, { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  await expect(page.getByTestId("shared-days")).toBeVisible({ timeout: 20_000 });
  const html = page.locator("html");
  await expect(html).toHaveAttribute("data-theme", "dark");
  const inkOf = () => page.getByTestId("shared-days").getByText("Morning market walk").evaluate((el) => getComputedStyle(el).color);
  await page.emulateMedia({ media: "print", colorScheme: "dark" });
  await expect(html).toHaveAttribute("data-theme", "light");
  // --aa-ink of the light theme (read from the kit's tokens.css, not typed here): dark text on white paper.
  await expect.poll(inkOf).toBe(lightTokenRgb("ink"));
  await page.emulateMedia({ media: "screen", colorScheme: "dark" });
  await expect(html).toHaveAttribute("data-theme", "dark");
});

test("a share link without a trip shows the kit empty state", async ({ page }) => {
  await mockApis(page);
  const res = await page.goto("/plan/shared", { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  await expect(page.getByText("This link has no trip in it")).toBeVisible({ timeout: 20_000 });
});

// --- AA-1347: the shared trip page on both routes --------------------------------------------------------------------

// The AA-hosted demo tenant serves the /{slug} route on every deployment; an agency's own page needs the slug of a served
// agency (E2E_AGENCY_SLUG + E2E_AGENCY_NAME, e.g. the synthetic one).
const AGENCY = { slug: process.env.E2E_AGENCY_SLUG ?? "", name: process.env.E2E_AGENCY_NAME ?? "" };
const SHARED_ROUTES = [
  { name: "/plan/shared", plan: "/plan", action: "Send to your agency", agency: false },
  { name: "/{slug}/plan/shared (demo tenant)", plan: "/aa-tripplanner/plan", action: "Send to your agency", agency: false },
  { name: "/{slug}/plan/shared (agency)", plan: `/${AGENCY.slug}/plan`, action: `Contact ${AGENCY.name}`, agency: true },
];
const MAX_CLS = 0.1; // Google's "good" limit, the issue's Done-when

for (const r of SHARED_ROUTES) {
  test(`shared trip on ${r.name}: named, mapped, one next step, nothing moves, a clean preview`, async ({ page }) => {
    test.skip(r.agency && !(AGENCY.slug && AGENCY.name), "needs E2E_AGENCY_SLUG and E2E_AGENCY_NAME");
    await mockApis(page);
    // The stops land well after the first paint, and the map picture is a stand-in (no Mapbox request).
    await page.route("**/api/browse?resource=stops**", async (route) => {
      await new Promise((done) => setTimeout(done, 700));
      await route.fallback();
    });
    await page.route("https://api.mapbox.com/styles/**/static/**", (route) =>
      route.fulfill({ status: 200, contentType: "image/png", body: PNG }));
    await page.addInitScript(() => {
      const w = window as unknown as { cls: number };
      w.cls = 0;
      new PerformanceObserver((list) => {
        for (const e of list.getEntries() as unknown as { value: number }[]) w.cls += e.value;
      }).observe({ type: "layout-shift", buffered: true });
    });
    const frag = new URLSearchParams({ v: "1", s: [A, B, C, D].join("."), d: "f" }).toString();
    const res = await page.goto(`${r.plan}/shared#${frag}`, { waitUntil: "load" });
    if (res?.status() === 202) await page.waitForLoadState("load");
    await expect(page.getByTestId("shared-days")).toBeVisible({ timeout: 20_000 });
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("4 days in Laos");
    await expect(page.locator('img[alt="Map: 4 days in Laos"]'), "needs a build with the Mapbox token").toBeVisible();
    const step = page.getByTestId("shared-next-step");
    await expect(step).toHaveCount(1);
    await expect(step).toHaveText(r.action);
    await expect(step).toHaveAttribute("href", `${r.plan}?shared=1#${frag}`);
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => (window as unknown as { cls: number }).cls)).toBeLessThan(MAX_CLS);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    const meta = (key: string) => page.locator(`meta[property="${key}"], meta[name="${key}"]`).first().getAttribute("content");
    expect(await meta("og:title")).toContain("Shared trip plan");
    expect(await meta("og:image")).toMatch(/^https?:\/\/.+\/brand\/shared-trip-preview\.png$/);
    expect(await meta("robots")).toContain("noindex");
  });
}

test("a shared trip opened in the planner asks before it joins a trip that has stops", async ({ page }) => {
  const mock = await mockApis(page);
  const E = "4e5f6a7b-8c9d-4e0f-8a1b-3c4d5e6f7a8b";
  const frag = new URLSearchParams({ v: "1", s: [D, E].join(".") }).toString();
  const res = await page.goto(`/plan?shared=1#${frag}`, { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  const box = page.getByTestId("shared-prefill");
  await expect(box).toContainText("Add the shared trip (2 places) to your current trip?", { timeout: 20_000 });
  expect(mock.applied).toEqual([]);
  await box.getByRole("button", { name: "Not now" }).click();
  await expect(box).toHaveCount(0);
  expect(new URL(page.url()).search + new URL(page.url()).hash).toBe("");
  expect(mock.applied).toEqual([]);
});

test("a shared trip opened in the planner goes straight onto an empty trip", async ({ page }) => {
  const mock = await mockApis(page, { order: [] });
  const frag = new URLSearchParams({ v: "1", s: [D, A].join(".") }).toString();
  const res = await page.goto(`/plan?shared=1#${frag}`, { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  await expect.poll(() => mock.applied, { timeout: 20_000 }).toEqual([[D, A]]);
  await expect(page.getByTestId("day-list")).toBeVisible();
  await expect.poll(() => new URL(page.url()).search).toBe("");
});

// --- AA-1041 slice 2: the planning chat ----------------------------------------------------------------------------

const stop = (id: string, isNew = false) => {
  const s = STOPS.find((x) => x.component_id === id)!;
  return { component_id: id, name: s.name, place: s.destination_name, new: isNew };
};

async function openChat(page: Page, mobile: boolean) {
  if (mobile) await page.getByTestId("mobile-chat-tab").click();
  else await page.getByRole("tab", { name: "Plan with chat" }).click();
  await expect(page.getByTestId("plan-chat").last()).toBeVisible();
}

test("planning chat: a suggestion from the catalog is applied with the planner's own mutations", async ({ page }, info) => {
  const mock = await mockApis(page);
  const asked: Record<string, unknown>[] = [];
  await page.route("**/api/trip/chat", async (route: Route) => {
    asked.push(route.request().postDataJSON());
    return route.fulfill({
      json: {
        trip_id: IDS.tripId, status: "ok", outcome: "answer", ai_generated: true,
        reply: "Here is a shorter plan without the lake day.",
        proposal: {
          action: "remove", final_component_ids: [A, B, C], add_component_ids: [], remove_component_ids: [D],
          stops: [stop(A), stop(B), stop(C)], removed: [stop(D)],
        },
      },
    });
  });
  const mobile = isMobile(info.project.name);
  await openPlanner(page, mobile);
  await openChat(page, mobile);
  const chat = page.getByTestId("plan-chat").last();
  await expect(chat.getByTestId("chat-ai-notice")).toHaveCount(0);
  await chat.getByTestId("chat-input").fill("Make it one day shorter");
  await chat.getByTestId("chat-input").press("Enter");
  await expect(chat.getByTestId("chat-assistant")).toContainText("Here is a shorter plan without the lake day.");
  // The reply was written by the model (ai_generated: true): the AI notice sits under it.
  await expect(chat.getByTestId("chat-assistant").getByTestId("chat-ai-notice")).toBeVisible();
  expect(asked).toHaveLength(1);
  expect(asked[0]).toMatchObject({ op: "chat", trip_id: IDS.tripId, message: "Make it one day shorter", history: [] });
  const card = chat.getByTestId("chat-proposal");
  await expect(card).toContainText("Removes 1 stop.");
  await expect(card).toContainText("Kayaking on Lake Miren");
  await info.attach(`chat-proposal-${info.project.name}`, { body: await page.screenshot(), contentType: "image/png" });
  await card.getByTestId("chat-apply").click();
  await expect(card).toContainText("Applied to your trip");
  expect(mock.removed).toEqual([D]);
  expect(mock.applied).toEqual([[A, B, C]]);
  // The trip panel shows the new trip.
  if (mobile) await page.getByRole("button", { name: /Your trip/ }).click();
  else await page.getByRole("tab", { name: "Your trip" }).click();
  await expect.poll(() => stopNames(page)).toEqual(["Morning market walk", "Old town temple visit", "Cooking class with a family"]);
});

test("planning chat: a server sentence carries no AI label", async ({ page }, info) => {
  await mockApis(page);
  await page.route("**/api/trip/chat", (route: Route) =>
    route.fulfill({
      json: {
        trip_id: IDS.tripId, status: "ok", outcome: "refusal", ai_generated: false, proposal: null,
        reply: "I can only plan with Adventure Asia's own tours and places.",
      },
    }));
  const mobile = isMobile(info.project.name);
  await openPlanner(page, mobile);
  await openChat(page, mobile);
  const chat = page.getByTestId("plan-chat").last();
  await chat.getByTestId("chat-input").fill("Plan five days somewhere else");
  await chat.getByTestId("chat-send").click();
  await expect(chat.getByTestId("chat-assistant")).toContainText("I can only plan with Adventure Asia's own tours");
  await expect(chat.getByTestId("chat-ai-notice")).toHaveCount(0);
});

test("planning chat: at the monthly cap the chat pauses with a plain message", async ({ page }, info) => {
  await mockApis(page);
  await page.route("**/api/trip/chat", (route: Route) =>
    route.fulfill({ json: { trip_id: IDS.tripId, status: "paused", reason: "budget" } }));
  const mobile = isMobile(info.project.name);
  await openPlanner(page, mobile);
  await openChat(page, mobile);
  const chat = page.getByTestId("plan-chat").last();
  await chat.getByTestId("chat-input").fill("Plan five days");
  await chat.getByTestId("chat-send").click();
  await expect(chat.getByRole("status").filter({ hasText: "this month's chat limit is reached" })).toBeVisible();
  await expect(chat.getByTestId("chat-input")).toBeDisabled();
  await expect(chat.getByTestId("chat-send")).toBeDisabled();
  await info.attach(`chat-paused-${info.project.name}`, { body: await page.screenshot(), contentType: "image/png" });
});

test("planning chat: switched off while the page is open, the chat says so and closes", async ({ page }, info) => {
  await mockApis(page);
  await page.route("**/api/trip/chat", (route: Route) =>
    route.fulfill({ json: { trip_id: IDS.tripId, status: "paused", reason: "off" } }));
  const mobile = isMobile(info.project.name);
  await openPlanner(page, mobile);
  await openChat(page, mobile);
  const chat = page.getByTestId("plan-chat").last();
  await chat.getByTestId("chat-input").fill("Plan five days");
  await chat.getByTestId("chat-send").click();
  await expect(chat.getByRole("status").filter({ hasText: "no longer offered on this planner" })).toBeVisible();
  await expect(chat.getByTestId("chat-input")).toBeDisabled();
  await expect(chat.getByTestId("chat-send")).toBeDisabled();
});

test("planning chat: a passing outage says so and keeps the composer open", async ({ page }, info) => {
  await mockApis(page);
  await page.route("**/api/trip/chat", (route: Route) =>
    route.fulfill({ json: { trip_id: IDS.tripId, status: "paused", reason: "unavailable" } }));
  const mobile = isMobile(info.project.name);
  await openPlanner(page, mobile);
  await openChat(page, mobile);
  const chat = page.getByTestId("plan-chat").last();
  await chat.getByTestId("chat-input").fill("Plan five days");
  await chat.getByTestId("chat-send").click();
  await expect(chat.getByRole("status").filter({ hasText: "please try the chat again later" })).toBeVisible();
  await expect(chat.getByTestId("chat-input")).toBeEnabled();
  await chat.getByTestId("chat-input").fill("Plan four days");
  await expect(chat.getByTestId("chat-send")).toBeEnabled();
});

// AA-1152: the AA add-ons of the day cards. Invented add-on; AA's own planner shows no price.
const ADDON_ID = "sv:5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b";
const ADDONS_OF_PELL = {
  trip_id: IDS.tripId,
  prices_shown: false,
  days: [{
    day: 2,
    addons: [{
      component_id: ADDON_ID, title: "Lantern boat at dusk", unit: "person", duration_minutes: 90, min_pax: 2,
      operating_weekdays: [2, 4], start_times: ["17:30"], destination_id: STOPS[1].destination_id, at: "sleep",
      selected: false, price: null,
    }],
  }],
};

test("add-ons: a day card lists the add-ons of its places, and a pick is saved for that day", async ({ page }, info) => {
  const mock = await mockApis(page, { addons: ADDONS_OF_PELL });
  await openPlanner(page, isMobile(info.project.name));
  const days = page.getByTestId("day-list").getByTestId("day");
  await expect(days.nth(1).getByTestId("day-addons")).toBeVisible();
  await expect(page.getByTestId("day-addons")).toHaveCount(1);
  await expect(days.nth(1).getByTestId("day-addon-price")).toHaveCount(0);
  const box = days.nth(1).getByRole("checkbox", { name: "Add Lantern boat at dusk" });
  await expect(box).not.toBeChecked();
  // A click, not check(): the box is controlled and turns checked when the saved answer comes back.
  await box.click();
  await expect(box).toBeChecked();
  expect(mock.addonPicks).toEqual([{ trip_id: IDS.tripId, session_id: IDS.sessionId, day: 2, component_id: ADDON_ID }]);
});

test("add-ons: an answer of another shape shows no add-on and the planner keeps working", async ({ page }, info) => {
  // The shape the catch-all mock once answered: the trip itself, without `days`.
  await mockApis(page, { addons: { trip_id: IDS.tripId, itinerary: withDays(STOPS.map((s) => s.component_id)) } });
  const read = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/trip/addons");
  await openPlanner(page, isMobile(info.project.name));
  await read;
  // Two frames after the answer: React has rendered whatever the answer set.
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
  await expect(page.getByTestId("day-list").getByTestId("day")).toHaveCount(3);
  await expect(page.getByTestId("day-addons")).toHaveCount(0);
  await expect(page.getByTestId("day-list").locator(`[data-stop="${D}"]`)).toBeVisible();
  expect(pageErrors.get(page) ?? []).toEqual([]);
});

// --- AA-1343: an agency's planner opens on the agency and its own tours ----------------------------------------------

test("an agency's planner opens on its own tours; the first card needs no scroll and nothing moves", async ({ page }) => {
  test.skip(!(AGENCY.slug && AGENCY.name), "needs E2E_AGENCY_SLUG and E2E_AGENCY_NAME (an agency with published tours)");
  await page.addInitScript(() => {
    const w = window as unknown as { cls: number };
    w.cls = 0;
    new PerformanceObserver((list) => {
      for (const e of list.getEntries() as unknown as { value: number }[]) w.cls += e.value;
    }).observe({ type: "layout-shift", buffered: true });
  });
  const res = await page.goto(`/${AGENCY.slug}/plan`, { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(AGENCY.name, { timeout: 20_000 });
  const card = page.getByTestId("start-tour").first();
  await expect(card).toBeVisible();
  // The card's name and facts, not only its top edge: its tour link sits inside the first screen.
  const link = card.getByRole("link").first();
  const box = await link.boundingBox();
  expect(box, "the first card's link has a box").not.toBeNull();
  expect(box!.y).toBeLessThan(page.viewportSize()!.height);
  await page.waitForTimeout(1500);
  expect(await page.evaluate(() => (window as unknown as { cls: number }).cls)).toBeLessThan(MAX_CLS);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await page.getByTestId("start-from-map").click();
  await expect(page.getByTestId("agency-start")).toHaveCount(0, { timeout: 20_000 });
  // The planner itself (a phone opens on the map, so the trip panel is not mounted there).
  await expect(page).toHaveURL(/[?&]view=map/);
  await expect(page.getByText("Skip to the planner")).toBeAttached();
});

test("a link to a country the agency does not sell says so on its start page", async ({ page }) => {
  test.skip(!(AGENCY.slug && AGENCY.name), "needs E2E_AGENCY_SLUG and E2E_AGENCY_NAME (an agency with published tours)");
  const res = await page.goto(`/${AGENCY.slug}/plan?country=Norland`, { waitUntil: "load" });
  if (res?.status() === 202) await page.waitForLoadState("load");
  await expect(page.getByTestId("start-no-country")).toContainText("Norland", { timeout: 20_000 });
  await expect(page.getByTestId("start-tour").first()).toBeVisible();
});
