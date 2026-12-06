// AA-1264 (S300 UI audit T6): which view a phone opens the planner on, and when it moves to the trip by itself.
// A tour intent ("Customise this trip" / "Ask an advisor" on a tour page) opens on the map, because the tour prompt
// (PlanPrefill: "Add X to your current trip?", the error and the not-on-the-map notes) lives in the map view; once the
// tour's route is applied the phone shows the trip, with no tap. A bare "ask" (no tour) opens on the trip. Pure, so
// `npm test` runs it.

export type MobileView = "map" | "trip";

export interface MobileIntent {
  tourId?: string;
  sourceId?: string;
  ask?: boolean;
}

const hasTour = (i: MobileIntent) => Boolean(i.tourId || i.sourceId);

export function initialMobileView(intent: MobileIntent): MobileView {
  return intent.ask && !hasTour(intent) ? "trip" : "map";
}

/** After PlanPrefill applied the tour's route: show the trip (tour or ask intent), or stay where the user is. */
export function showTripAfterPrefill(intent: MobileIntent): boolean {
  return hasTour(intent) || Boolean(intent.ask);
}
