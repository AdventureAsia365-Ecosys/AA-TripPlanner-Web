// AA-1439 (step 12): AA sells only through agencies, so the call to action sends the trip to the agency (its name on
// an agency's pages, "your agency" elsewhere), never to "an advisor". Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { TRIP, PREFILL } from "./planner.messages.ts";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");

test("the planner's hand-off names the agency", () => {
  assert.equal(TRIP.en.sendTo("Lotus Trails"), "Send to Lotus Trails");
  assert.equal(TRIP.en.sendToYourAgency, "Send to your agency");
  assert.equal(TRIP.en.sentToAgency("Lotus Trails"), "✓ Sent to Lotus Trails");
  assert.equal(TRIP.en.confirmsLogistics("your travel agency"),
    "Your travel agency confirms every detail before anything is booked.");
  assert.equal(TRIP.vi.sentToAgency("Lotus Trails"), "✓ Đã gửi cho Lotus Trails");
});

test("no planner message, tour page or share view promises an advisor", () => {
  for (const cat of [TRIP, PREFILL]) {
    for (const lang of ["en", "vi"] as const) {
      for (const [key, v] of Object.entries(cat[lang] as Record<string, unknown>)) {
        const text = typeof v === "function" ? String((v as (...a: unknown[]) => unknown)("Lotus Trails", false)) : String(v);
        assert.doesNotMatch(text, /advisor|tư vấn/i, `${lang}.${key}`);
      }
    }
  }
  assert.match(read("../components/site/AgencyTourView.tsx"), /Send to \{agency\.name\}/);
  assert.match(read("../components/site/AgencyTourView.tsx"), /askLabel=\{`Send to \$\{agency\.name\}`\}/);
  assert.doesNotMatch(read("../components/site/AgencyTourView.tsx"), />\s*Ask \{agency\.name\}/);
  assert.doesNotMatch(read("../components/site/TourDetailView.tsx"), /Ask an advisor/);
  assert.doesNotMatch(read("../components/TripPanel.tsx"), /Sent to an advisor|so an advisor can|"sendToAdvisor"/);
  assert.doesNotMatch(read("../components/SharedTripView.tsx"), /the travel advisor/);
});
