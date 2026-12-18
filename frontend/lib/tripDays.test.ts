// AA-1439 (step 12): a trip counts a tour's published days (lib/tripDays.ts). Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { tourBlockDays, tripDayCount, type TourDayStop } from "./tripDays.ts";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");

// A 6-day tour whose route pins stops on its days 2, 3 and 5 (arrival day 1 and departure day 6 have none).
const SIX = { source_tour_id: "src-six", tour_days: 6, tour_first_stop_day: 2, tour_last_stop_day: 5, tour_stop_days: 3 };
const six = (day: number, index: number): TourDayStop => ({ ...SIX, day, source_day_index: index });

test("the whole tour counts its published days, not its stop days", () => {
  // trip days 1-3 (one per stop day, two activities on day 3) -> 6 days, as the tour card says
  assert.equal(tripDayCount([six(1, 2), six(2, 3), six(3, 5), six(3, 5)]), 6);
});

test("every published tour opened whole in the planner counts its published days", () => {
  // 0 mismatches over a spread of lengths and stop layouts (stops on some days only, on every day, one day only)
  for (let total = 1; total <= 30; total++) {
    for (const [first, last] of [[1, total], [Math.min(2, total), Math.max(1, total - 1)], [1, 1], [total, total]]) {
      if (first > last) continue;
      const indices = [...new Set([first, Math.floor((first + last) / 2), last])];
      const stops = indices.map((index, i) => ({
        day: i + 1, source_tour_id: "src-t", source_day_index: index,
        tour_days: total, tour_first_stop_day: first, tour_last_stop_day: last, tour_stop_days: indices.length,
      }));
      assert.equal(tripDayCount(stops), total, `tour of ${total} days, stops ${first}..${last}`);
    }
  }
});

test("places pinned one by one from the map count only their own days", () => {
  assert.equal(tripDayCount([six(1, 2)]), 1);                       // one place of the tour: 1 day, not 2
  assert.equal(tripDayCount([six(1, 2), six(2, 5)]), 4);            // its first and last stop days, not day 3: 2-5
  assert.equal(tourBlockDays([2, 3], SIX), 2);                      // no arrival day added
  assert.equal(tourBlockDays([3, 5], SIX), 3);                      // no departure day added
  assert.equal(tourBlockDays([3, 4], SIX), 2);                      // the days between its stops count
});

test("a part of a tour counts only its own days, the days between its stops included", () => {
  assert.equal(tripDayCount([six(1, 3), six(2, 5)]), 3);            // days 3-5 of the tour
});

test("an answer without the stop day count needs both the first and the last stop day", () => {
  const old = { tour_days: 6, tour_first_stop_day: 2, tour_last_stop_day: 5 };
  assert.equal(tourBlockDays([2, 5], old), 6);
  assert.equal(tourBlockDays([2, 3], old), 2);
  assert.equal(tourBlockDays([3, 5], old), 3);
});

test("never more than the published days, even when a stop sits past them", () => {
  assert.equal(tourBlockDays([1, 18], { tour_days: 17, tour_first_stop_day: 1, tour_last_stop_day: 18 }), 17);
  assert.equal(tourBlockDays([1, 18], { tour_days: 17 }), 17);
});

test("a stop without a tour or without facts counts one day per trip day, as before", () => {
  const free: TourDayStop = { day: 4, source_tour_id: null, source_day_index: null };
  const unknown: TourDayStop[] = [
    { day: 5, source_tour_id: "src-old", source_day_index: 1 },
    { day: 6, source_tour_id: "src-old", source_day_index: 4 },
  ];
  assert.equal(tripDayCount([six(1, 2), six(2, 3), six(3, 5), free, ...unknown]), 6 + 1 + 2);
  assert.equal(tripDayCount([]), 0);
  assert.equal(tourBlockDays([2], { tour_days: 0 }), null);
});

test("two tours of a chain add up, each counting its own days", () => {
  const other = { source_tour_id: "src-four", tour_days: 4, tour_first_stop_day: 1, tour_last_stop_day: 4,
    tour_stop_days: 2 };
  assert.equal(tripDayCount([six(1, 2), six(2, 3), six(3, 5), { ...other, day: 4, source_day_index: 1 },
    { ...other, day: 5, source_day_index: 4 }]), 10);
});

test("the trip panel, the share / print view and the itinerary type count with this helper", () => {
  assert.match(read("../components/TripPanel.tsx"), /tripDayCount\(/);
  assert.match(read("../components/SharedTripView.tsx"), /tripDayCount\(/);
  assert.match(read("./types.ts"), /tour_days\?: number \| null/);
  assert.match(read("./types.ts"), /tour_stop_days\?: number \| null/);
  assert.match(read("./api.ts"), /tour_days\?: number \| null/);
});
