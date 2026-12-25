// AA-1034 R0 (root ADR 0019, B2B-only model): "Send to an advisor" is a demo by default. The button shows the demo
// notice and never calls the hand-off; a 410 b2b_only from the Lambda (old bundle) shows the same notice.
// Run: npm test (node --test with type stripping; no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ADVISOR_HANDOFF_DEMO, DEMO_NOTICE, advisorDemoFrom, advisorDemoOf, isAdvisorDemo, isB2bOnly, plannerEndAction,
} from "./advisorDemo.ts";

const src = (rel: string) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

test("the demo is on unless NEXT_PUBLIC_ADVISOR_HANDOFF is exactly live", () => {
  for (const raw of [undefined, "", "demo", "on", "true", "lvie"]) assert.equal(isAdvisorDemo(raw), true, String(raw));
  for (const raw of ["live", " LIVE "]) assert.equal(isAdvisorDemo(raw), false, raw);
  assert.match(src("lib/advisorDemo.ts"), /isAdvisorDemo\(process\.env\.NEXT_PUBLIC_ADVISOR_HANDOFF\)/);
});

test("only a 410 with error b2b_only is the demo answer", () => {
  assert.equal(isB2bOnly(410, { error: "b2b_only" }), true);
  assert.equal(isB2bOnly(410, { error: "gone" }), false);
  assert.equal(isB2bOnly(409, { error: "b2b_only" }), false);
  assert.equal(isB2bOnly(410, null), false);
});

test("the notice is plain English and names no internal id", () => {
  assert.match(DEMO_NOTICE.title, /demo/i);
  assert.match(DEMO_NOTICE.body, /travel agenc/);
  assert.doesNotMatch(DEMO_NOTICE.title + DEMO_NOTICE.body, /AA-\d+|b2b_only/);
});

test("TripPanel answers the demo before calling send and renders the notice", () => {
  const panel = src("components/TripPanel.tsx");
  const handler = panel.slice(panel.indexOf("const handleSend"), panel.indexOf("const tooLong"));
  assert.ok(
    handler.indexOf("if (handoffDemo)") >= 0 &&
      handler.indexOf("if (handoffDemo)") < handler.indexOf("await send("),
    "the demo check must come before the hand-off call",
  );
  assert.match(handler, /if \(res\.demo\)/);
  assert.match(panel, /data-testid="advisor-demo-notice"/);
  assert.match(src("lib/useTrip.tsx"), /if \(isB2bOnly\(code, body\)\) return \{ ok: false, needsRegistration: false, demo: true \};/);
});

// AA-1264 (S300 UI audit T1, T6, J1): on the AA demo the planner ends on "Share this trip", never on the demo dead end.
test("the AA demo ends on Share; an agency planner or a live hand-off ends on Send", () => {
  assert.equal(plannerEndAction(false, true), "share");
  assert.equal(plannerEndAction(true, true), "send");
  assert.equal(plannerEndAction(false, false), "send");
  assert.equal(plannerEndAction(true, false), "send");
});

test("TripPanel renders Share as the footer's primary on the AA demo and keeps the inline block for an agency", () => {
  const panel = src("components/TripPanel.tsx");
  assert.match(panel, /const handoffDemo = advisorDemoOf\(intent\);/);
  assert.match(panel, /const endAction = plannerEndAction\(isAgencyPlanner\(agencySlug\), handoffDemo\);/);
  assert.match(panel, /\{endAction === "send" && <ShareTrip \/>\}/);
  assert.match(panel, /\{endAction === "share" \? \(\s*<ShareTrip variant="primary" \/>/);
  const share = src("components/ShareTrip.tsx");
  assert.match(share, /t\("sharePrimary"\)/);
  assert.match(share, /min-h-11 w-full/, "a full-width button at least 44 px tall, not the 26 px pill");
  // The bottom bar says which view shows (T6; which view a phone opens on: lib/plannerMobileView.test.ts).
  const app = src("app/plan/PlannerApp.tsx");
  assert.equal((app.match(/aria-pressed=\{mobileView === "(map|trip|chat)"\}/g) ?? []).length, 3);
  // The prefill note says "share it" on the AA demo.
  assert.match(src("components/PlanPrefill.tsx"), /t\("applied", st\.name, st\.places, share\)/);
});

// AA-1264 (S306 review): the switch is the admin setting tripplanner.handoff.advisor_demo, the one the hand-off Lambda
// obeys, served by GET /browse/planner-settings; the build value is only the fallback.
test("the planner's hand-off switch follows the planner-settings answer, the build value only as fallback", () => {
  assert.equal(advisorDemoFrom({ days_min: 2, days_max: 30, advisor_demo: false }, true), false);
  assert.equal(advisorDemoFrom({ advisor_demo: true }, false), true);
  for (const bad of [null, undefined, {}, { advisor_demo: "false" }, { advisor_demo: 0 }]) {
    assert.equal(advisorDemoFrom(bad, true), true, JSON.stringify(bad));
    assert.equal(advisorDemoFrom(bad, false), false, JSON.stringify(bad));
  }
  assert.equal(advisorDemoOf({ advisorDemo: false }), false);
  assert.equal(advisorDemoOf({ advisorDemo: true }), true);
  assert.equal(advisorDemoOf({}), ADVISOR_HANDOFF_DEMO);
  assert.equal(advisorDemoOf(null), ADVISOR_HANDOFF_DEMO);
  // Both planner pages pass the setting on the intent, and every end-action reader takes it from there.
  for (const page of ["app/plan/page.tsx", "app/[tenant]/plan/page.tsx"]) {
    assert.match(src(page), /getPlannerSettings\(\)/, page);
    assert.match(src(page), /intent=\{\{ \.\.\.parseIntent\(sp, dayRange\),( country: intent\.country,)? advisorDemo \}\}/, page);
  }
  assert.match(src("lib/catalog.ts"), /advisorDemo: advisorDemoFrom\(body\)/);
  assert.match(src("components/PlanPrefill.tsx"), /plannerEndAction\(isAgencyPlanner\(plannerTenant\(\)\), advisorDemoOf\(intent\)\)/);
  assert.doesNotMatch(src("components/TripPanel.tsx"), /ADVISOR_HANDOFF_DEMO/, "TripPanel reads the switch through advisorDemoOf");
});
