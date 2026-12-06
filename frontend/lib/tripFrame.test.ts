// AA-1264 (S300 UI audit T8): the map frames a restored trip once, and never fights a country or a search framing.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { tripFrameDecision } from "./tripFrame.ts";

const base = { ready: true, decided: false, stops: 3, country: null, searching: false };

test("a restored trip is framed once the map and the trip are ready", () => {
  assert.equal(tripFrameDecision(base), "frame");
  assert.equal(tripFrameDecision({ ...base, ready: false }), "wait");
  assert.equal(tripFrameDecision({ ...base, decided: true }), "skip", "once per load: a later edit never moves the camera");
});

test("an empty trip, a country framing or a search keeps its own camera", () => {
  assert.equal(tripFrameDecision({ ...base, stops: 0 }), "skip");
  assert.equal(tripFrameDecision({ ...base, country: "Nepal" }), "skip");
  assert.equal(tripFrameDecision({ ...base, searching: true }), "skip");
});

test("MapView frames a restored trip once through useTripFrame, on the trip's planned stops", () => {
  const map = readFileSync(new URL("../components/MapView.tsx", import.meta.url), "utf8");
  assert.match(map, /useTripFrame\(engineRef, mapReady\);/);
  const hook = readFileSync(new URL("../components/useTripFrame.ts", import.meta.url), "utf8");
  assert.match(hook, /tripFrameDecision\(\{/);
  assert.match(hook, /tripFramedRef\.current = true;/);
  assert.match(hook, /fitTo\(stops, \{ padding: 80, maxZoom: 8/);
});
