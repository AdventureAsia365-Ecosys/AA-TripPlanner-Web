// AA-1034 R0 (root ADR 0019 d8/d11, B2B-only model) — "Send to an advisor" is a demo. Adventure Asia works with
// travel agencies only and keeps no traveller record of its own, so the planner sends nothing: the button shows
// DEMO_NOTICE instead of asking for contact details, and the assembly Lambda refuses the hand-off with 410
// `b2b_only` (backend config.ADVISOR_HANDOFF_DEMO) if an old bundle still calls it. Leads go to the agency's own CRM
// later (lead.submitted.v1). NEXT_PUBLIC_ADVISOR_HANDOFF=live (build time) turns the frozen hand-off back on.

/** Demo unless the value is exactly `live` (any case); unset or mistyped keeps the demo. */
export function isAdvisorDemo(raw: string | undefined): boolean {
  return (raw ?? "").trim().toLowerCase() !== "live";
}

// Referenced literally so Next.js inlines it at build time.
export const ADVISOR_HANDOFF_DEMO = isAdvisorDemo(process.env.NEXT_PUBLIC_ADVISOR_HANDOFF);

/** The Lambda's answer while the demo is on. */
export function isB2bOnly(status: number, body: { error?: string } | null | undefined): boolean {
  return status === 410 && body?.error === "b2b_only";
}

export const DEMO_NOTICE = {
  title: "This planner is a demo",
  body:
    "Trips are planned and booked with travel agencies, so trips are not sent to an advisor from here and no " +
    "contact details are collected. Keep shaping the trip on the map; your travel agency can book it.",
};

// AA-1264 (S300 UI audit T1, J1): the planner's end action. On the AA demo (the bare /plan and the AA-hosted demo
// tenant, while the hand-off is the demo above) "Send to an advisor" was the full-width primary button and a dead end:
// it only showed DEMO_NOTICE, and the action that works, the read-only share link, was a small pill. There the end
// action is "Share this trip" (the trip panel's primary button, components/ShareTrip.tsx variant "primary"). An agency
// tenant's planner keeps "Send to {agency}" (the real lead form), and so does a build with the hand-off live.
export type PlannerEndAction = "share" | "send";

/** The trip panel's primary action: `send` on an agency tenant's planner or with the hand-off live, else `share`. */
export function plannerEndAction(agencyPlanner: boolean, demo: boolean = ADVISOR_HANDOFF_DEMO): PlannerEndAction {
  return !agencyPlanner && demo ? "share" : "send";
}
