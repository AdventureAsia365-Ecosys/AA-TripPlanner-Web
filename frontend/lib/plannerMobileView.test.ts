// AA-1264 (S300 UI audit T6): a phone arriving with a tour opens where the tour prompt is visible (the map), then
// shows the trip once the route is applied. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { initialMobileView, showTripAfterPrefill } from "./plannerMobileView.ts";

test("a tour intent opens on the map, where the add-to-trip prompt and the error note show", () => {
  assert.equal(initialMobileView({ tourId: "t-1" }), "map");
  assert.equal(initialMobileView({ sourceId: "s-1" }), "map");
  assert.equal(initialMobileView({ tourId: "t-1", ask: true }), "map", "returning traveller: the confirm prompt must be visible");
  assert.equal(initialMobileView({ shared: true }), "map", "AA-1347: the shared trip's prompt is there too");
  assert.equal(initialMobileView({}), "map");
  assert.equal(initialMobileView({ ask: true }), "trip", "a bare ask has no prompt: open on the trip");
});

test("once the tour's route is applied the phone shows the trip by itself", () => {
  assert.equal(showTripAfterPrefill({ tourId: "t-1" }), true);
  assert.equal(showTripAfterPrefill({ sourceId: "s-1" }), true);
  assert.equal(showTripAfterPrefill({ ask: true }), true);
  assert.equal(showTripAfterPrefill({ shared: true }), true);
  assert.equal(showTripAfterPrefill({}), false);
});

test("PlannerApp wires both rules and mounts PlanPrefill in the map area", () => {
  const app = readFileSync(new URL("../app/plan/PlannerApp.tsx", import.meta.url), "utf8");
  assert.match(app, /useState<MobileView \| "chat">\(\(\) => initialMobileView\(intent\)\)/);
  assert.match(app, /if \(showTripAfterPrefill\(intent\)\) setMobileView\("trip"\);/);
  assert.match(app, /<PlanPrefill onApplied=\{onPrefilled\} \/>/);
});
