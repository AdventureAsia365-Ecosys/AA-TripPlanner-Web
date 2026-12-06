// AA-1264 (S300 UI audit T8): coming back to the planner, the trip panel showed the saved trip while the map stayed
// on the whole of Asia ("All countries"). Once the map is ready and the saved trip has been read, the map frames the
// trip's stops, ONCE per planner load: a stop added or moved later never moves the camera. A country picked in the URL
// (?country=, a tour page's "Customise this trip" or the home search) frames that country itself (MapView), and a
// search frames its results, so neither is overridden. Pure, so `npm test` runs it.

export type TripFrameDecision = "wait" | "frame" | "skip";

export function tripFrameDecision(s: {
  /** The map's layers exist and the saved trip has been read (useTrip `ready`). */
  ready: boolean;
  /** This load has already decided (framed or skipped). */
  decided: boolean;
  /** How many trip stops have a point on the map. */
  stops: number;
  /** The country filter (a country framing of its own), if any. */
  country: string | null | undefined;
  /** A search result set is on the map. */
  searching: boolean;
}): TripFrameDecision {
  if (s.decided) return "skip";
  if (!s.ready) return "wait";
  return s.stops > 0 && !s.country && !s.searching ? "frame" : "skip";
}
