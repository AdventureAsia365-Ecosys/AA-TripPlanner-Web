// AA-1439 (step 12) — a trip's day count, counted the way the tour page counts a tour.
//
// The planner used to count one day per stop day (several activities of one AA tour day share a day, AA-674), so a
// 6-day tour whose route pins stops on 3 days showed as "3 days" while its card and its page say "6 days". Each stop
// now carries its tour's facts (the assembly itinerary and GET /browse/stops, backend/shared/tour_days.py):
//   tour_days            the tour's published day count (catalog.v_tour.duration_days, else its published days)
//   tour_first_stop_day  the first tour day with a stop the planner can pin
//   tour_last_stop_day   the last one
//   tour_stop_days       how many tour days have such a stop (a tour route pins one stop on each of them)
// A trip holding a stop on every pinnable day of a tour holds the whole tour (applied from its page, its card or a
// route proposal): it counts exactly the published days, arrival and departure days without a stop included. Anything
// less (places pinned one by one from the map, one segment of a two-tour route) counts only the tour days from its
// first to its last held stop (a day without a stop in between is a day of the tour too), never the days outside them.
// When the stop day count is unknown (an answer from before it), the whole tour needs both its first and its last stop
// day. Never more than the published days. A stop without a tour, or whose tour facts are unknown (an older answer),
// counts one day per trip day, as before.

export interface TourDayStop {
  day: number;
  source_tour_id?: string | null;
  source_day_index?: number | null;
  tour_days?: number | null;
  tour_first_stop_day?: number | null;
  tour_last_stop_day?: number | null;
  tour_stop_days?: number | null;
}

export type TourFacts = Pick<
  TourDayStop, "tour_days" | "tour_first_stop_day" | "tour_last_stop_day" | "tour_stop_days"
>;

const positive = (v: number | null | undefined): number | null =>
  typeof v === "number" && Number.isInteger(v) && v > 0 ? v : null;

/** The days one tour's stops stand for, or null when its facts are unknown. */
export function tourBlockDays(indices: readonly number[], facts: TourFacts): number | null {
  const total = positive(facts.tour_days);
  if (total === null || indices.length === 0) return null;
  const lo = Math.min(...indices);
  const hi = Math.max(...indices);
  const first = positive(facts.tour_first_stop_day);
  const last = positive(facts.tour_last_stop_day);
  const stopDays = positive(facts.tour_stop_days);
  const bothEnds = first !== null && last !== null && lo <= first && hi >= last;
  const everyStopDay = stopDays === null || new Set(indices).size >= stopDays;
  if (bothEnds && everyStopDay) return total;
  return Math.max(1, Math.min(total, hi - lo + 1));
}

/** The trip's day count (the added days of the trip panel are counted by the caller). */
export function tripDayCount(stops: readonly TourDayStop[]): number {
  const tours = new Map<string, { facts: TourDayStop; indices: number[]; days: Set<number> }>();
  const otherDays = new Set<number>();
  for (const s of stops) {
    const index = positive(s.source_day_index);
    if (s.source_tour_id && index !== null) {
      const t = tours.get(s.source_tour_id) ?? { facts: s, indices: [], days: new Set<number>() };
      t.indices.push(index);
      t.days.add(s.day);
      tours.set(s.source_tour_id, t);
    } else {
      otherDays.add(s.day);
    }
  }
  let n = otherDays.size;
  for (const t of tours.values()) n += tourBlockDays(t.indices, t.facts) ?? t.days.size;
  return n;
}
