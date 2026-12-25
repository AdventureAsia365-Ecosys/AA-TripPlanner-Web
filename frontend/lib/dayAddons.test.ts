// AA-1152: the day cards' AA add-ons — the BFF's Lambda paths, the day lookup, the fact and price words. Invented ids.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  addonsOfDay, addonsUpstream, agencyPriceOf, agencyPriceUpstream, agencyPricesOf, agencyPricesUpstream, durationText, priceText, tripAddonsOf,
  type TripAddons,
} from "./dayAddons.ts";
import { ADDONS } from "./dayAddons.messages.ts";
import { translator } from "../ui/core/i18n.ts";

const SV = "sv:7d9f8b00-0000-4000-8000-0000000000c2";
const TRIP = "4a1b2c3d-0000-4000-8000-000000001152";

test("the BFF maps a read, a pick and an unpick onto the Lambda's add-on routes", () => {
  assert.deepEqual(addonsUpstream("GET", TRIP), { method: "GET", path: `/trip/${TRIP}/addons` });
  assert.deepEqual(addonsUpstream("POST", TRIP, { session_id: "s1", day: 2, component_id: SV }), {
    method: "POST", path: `/trip/${TRIP}/addons`, payload: { session_id: "s1", day: 2, component_id: SV },
  });
  assert.deepEqual(addonsUpstream("DELETE", TRIP, { session_id: "s1", day: "3", component_id: SV }), {
    method: "DELETE", path: `/trip/${TRIP}/addons/3/${encodeURIComponent(SV)}`, payload: { session_id: "s1" },
  });
  for (const bad of [
    { session_id: "s1", day: 0, component_id: SV },
    { session_id: "s1", day: 91, component_id: SV },
    { session_id: "s1", day: 2, component_id: "tp:123" },
    { day: 2, component_id: SV },
  ]) {
    assert.equal(addonsUpstream("POST", TRIP, bad), null);
  }
  assert.equal(addonsUpstream("GET", "../etc"), null);
  assert.equal(addonsUpstream("GET", null), null);
});

test("a day's add-ons, the duration and the price in the agency's currency", () => {
  const data: TripAddons = {
    trip_id: TRIP, prices_shown: true,
    days: [{ day: 1, addons: [{
      component_id: SV, title: "Evening lantern walk", unit: "person", duration_minutes: 90, min_pax: 2,
      operating_weekdays: [2, 4], start_times: ["17:30"], destination_id: "d1", at: "sleep", selected: false,
      price: { from_per_person: "42", currency: "USD" },
    }] }],
  };
  assert.equal(addonsOfDay(data, 1)[0].title, "Evening lantern walk");
  assert.deepEqual(addonsOfDay(data, 2), []);
  assert.deepEqual(addonsOfDay(null, 1), []);
  assert.equal(durationText(90), "1 h 30 min");
  assert.equal(durationText(180), "3 h");
  assert.equal(priceText({ from_per_person: "42", currency: "USD" }, "en-US"), "$42");
  assert.match(priceText({ from_per_person: "1040000", currency: "VND" }, "vi-VN"), /1\.040\.000/);
  assert.equal(priceText({ from_per_person: "x", currency: "USD" }, "en-US"), "x USD");
});

test("the add-on words in both languages", () => {
  const en = translator(ADDONS, "en");
  const vi = translator(ADDONS, "vi");
  assert.equal(en("runs", [1, 2, 3, 4, 5, 6, 7]), "Runs every day");
  assert.equal(en("runs", [6, 2]), "Runs Tue, Sat");
  assert.equal(vi("runs", [7]), "Hoạt động CN");
  assert.equal(en("from", "$42"), "From $42 per person");
  assert.doesNotMatch(en("priceNote", "Lantern Travel"), /Adventure Asia/);
});

test("the tour page reads the agency's price through a no-store path, and only a well-formed answer shows", () => {
  assert.equal(agencyPriceUpstream("SYN-TOUR-0042"), "/trip/agency-price?source_id=SYN-TOUR-0042");
  assert.equal(agencyPriceUpstream("a&b"), "/trip/agency-price?source_id=a%26b");
  assert.equal(agencyPriceUpstream(""), null);
  assert.equal(agencyPriceUpstream(null), null);
  assert.equal(agencyPriceUpstream("bad\nkey"), null);
  assert.deepEqual(agencyPriceOf({ price: { from_per_person: "1235", currency: "USD" } }), {
    from_per_person: "1235", currency: "USD",
  });
  for (const bad of [null, {}, { price: null }, { price: { from_per_person: 12, currency: "USD" } },
    { price: { from_per_person: "1.234", currency: "USD" } }, { price: { from_per_person: "10", currency: "usd" } }]) {
    assert.equal(agencyPriceOf(bad), null);
  }
});

// S291: a 200 with another body (the planner spec's catch-all trip mock answered the add-on read with the trip itself)
// threw in addonsOfDay and the planner fell to its error page. Any answer that is not the add-on shape is "no add-on".
test("an add-on answer of another shape is no add-on, never a crash of the day list", () => {
  const trip = { trip_id: TRIP, itinerary: [{ day: 1, component_id: "c1" }], custom_days: [], unavailable_stops: [] };
  for (const bad of [null, undefined, "x", 42, [], {}, trip, { days: null }, { days: "1" }]) {
    assert.equal(tripAddonsOf(bad), null);
    assert.deepEqual(addonsOfDay(tripAddonsOf(bad), 1), []);
  }
  // A value typed TripAddons that is not one (a cast elsewhere) is still no add-on.
  assert.deepEqual(addonsOfDay(trip as unknown as TripAddons, 1), []);
});

test("a well-formed answer keeps its add-ons; malformed days and items are dropped, missing lists are empty", () => {
  const parsed = tripAddonsOf({
    trip_id: TRIP, prices_shown: true,
    days: [
      { day: 1, addons: [
        { component_id: SV, title: "Evening lantern walk", unit: "person", duration_minutes: 90, min_pax: 2,
          operating_weekdays: [2, 4], start_times: ["17:30"], destination_id: "d1", at: "sleep", selected: true,
          price: { from_per_person: "42", currency: "USD" } },
        { component_id: SV, title: "River boat at dawn" },
        { title: "no id" },
        "not an add-on",
      ] },
      { day: "2", addons: [] },
      { day: 3 },
      { day: 4, addons: [{ component_id: SV, title: "Bad price", price: { from_per_person: 7, currency: "USD" } }] },
    ],
  });
  assert.ok(parsed);
  assert.equal(parsed.prices_shown, true);
  assert.deepEqual(parsed.days.map((d) => d.day), [1, 4]);
  const [walk, boat] = addonsOfDay(parsed, 1);
  assert.equal(addonsOfDay(parsed, 1).length, 2);
  assert.deepEqual(walk, {
    component_id: SV, title: "Evening lantern walk", unit: "person", duration_minutes: 90, min_pax: 2,
    operating_weekdays: [2, 4], start_times: ["17:30"], destination_id: "d1", at: "sleep", selected: true,
    price: { from_per_person: "42", currency: "USD" },
  });
  assert.deepEqual(boat, {
    component_id: SV, title: "River boat at dawn", unit: "person", duration_minutes: null, min_pax: 1,
    operating_weekdays: [], start_times: [], destination_id: "", at: "visited", selected: false, price: null,
  });
  assert.equal(addonsOfDay(parsed, 4)[0].price, null);
});

test("AA-1343: a page of tour cards asks for its prices in one call and drops a bad entry", () => {
  assert.equal(agencyPricesUpstream("SYN-1,SYN-2"), "/trip/agency-price?source_ids=SYN-1%2CSYN-2");
  for (const bad of [null, "", "a,,b", "a,b\n"]) assert.equal(agencyPricesUpstream(bad), null);
  const good = { from_per_person: "1235", currency: "USD" };
  const prices = agencyPricesOf({ prices: { "SYN-1": good, "SYN-2": { from_per_person: "free", currency: "USD" }, "SYN-3": null } });
  assert.deepEqual([...prices], [["SYN-1", good]]);
  for (const bad of [null, {}, { prices: [] }, { price: good }]) assert.equal(agencyPricesOf(bad).size, 0);
});
