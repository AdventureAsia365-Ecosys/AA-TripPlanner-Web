// AA-812 — /plan: the map planner (moved from "/" unchanged in behaviour). The query string carries
// what the visitor chose on the home search or a tour page:
//   ?country=Vietnam&days=7&travellers=2   → route finder pre-filled, map on that country
//   ?tour=<tour_id>&source=<source_id>[&ask=1] → that tour's whole route pinned (apply-route)
import type { Metadata } from "next";
import PlannerApp from "./PlannerApp";
import { parseIntent } from "@/lib/planIntent";
import { getPlannerSettings } from "@/lib/catalog";

export const metadata: Metadata = {
  title: "Trip planner",
  description:
    "Browse Adventure Asia destinations on a map, pin the experiences that move you, and watch a day-by-day itinerary come together.",
  alternates: { canonical: "/plan" },
  // Personal planning state: keep it out of search results.
  robots: { index: false, follow: true },
};

// Next 15: searchParams arrives as a Promise (async request APIs).
type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function PlanPage({ searchParams }: Props) {
  // AA-1223: the days of the link and the route finder follow the planner settings (lib/dayRange.ts); AA-1264: so does
  // the hand-off switch (the planner's end action, lib/advisorDemo.ts); AA-1186: and the planning chat's switch.
  const [sp, { dayRange, advisorDemo, planChat }] = await Promise.all([searchParams, getPlannerSettings()]);
  return <PlannerApp intent={{ ...parseIntent(sp, dayRange), advisorDemo }} planChat={planChat} />;
}
