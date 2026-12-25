"use client";

// AA-812 — arriving from a tour page ("Customise this trip" / "Ask an advisor"): load that tour's
// whole route and pin it with the existing apply-route flow. An empty trip gets it at once; a trip
// that already has stops asks first (apply-route merges, it never deletes). If the tour is not on
// the planner's Tour Graph yet, the Lambda builds it from the tour's places (match "places"); if the
// planner has nothing for the tour at all, the route finder stays pre-filled with its country and
// length and this box lists the tour's days (AA-812 hotfix D2), instead of a bare "not on the map".

import { useEffect, useRef, useState } from "react";
import { useTrip } from "@/lib/useTrip";
import { fetchTourRoute } from "@/lib/api";
import { usePlannerLang, usePlannerT } from "@/components/PlannerLang";
import { PREFILL, formatDaysIn } from "@/lib/planner.messages";
import type { RouteProposal, TourRouteFallback } from "@/lib/types";
import { advisorDemoOf, plannerEndAction } from "@/lib/advisorDemo";
import { isAgencyPlanner } from "@/lib/leadForm";
import { plannerAgency, plannerTenant } from "@/lib/plannerTenant";

// Once the prompt is answered (route added, "Not now", "OK"), drop the tour params from the URL so a
// reload of the restored trip does not ask again. Other params (country, days) stay.
function forgetTourParams() {
  const url = new URL(window.location.href);
  let changed = false;
  for (const k of ["tour", "source", "ask"]) {
    if (url.searchParams.has(k)) {
      url.searchParams.delete(k);
      changed = true;
    }
  }
  if (changed) window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

type State =
  | { s: "idle" }
  | { s: "confirm"; p: RouteProposal }
  | { s: "applied"; name: string; places: boolean }
  | { s: "missing"; tour: TourRouteFallback | null }
  | { s: "notOffered"; agency: string }
  | { s: "error" };

// AA-1343: a link to a tour the agency does not sell.
function NotOffered({ st, onClose }: { st: State; onClose: () => void }) {
  const t = usePlannerT(PREFILL);
  if (st.s !== "notOffered") return null;
  return (
    <p data-testid="tour-not-offered">
      {t("notOffered", st.agency)}{" "}
      <button onClick={onClose} className="aa-focus text-k-muted underline">{t("ok")}</button>
    </p>
  );
}

export default function PlanPrefill({ onApplied }: { onApplied?: () => void }) {
  const { intent, ready, itinerary, applyRoute, filters, setFilters } = useTrip();
  const t = usePlannerT(PREFILL);
  const lang = usePlannerLang();
  const formatDays = (n: number) => formatDaysIn(n, lang);
  const [st, setSt] = useState<State>({ s: "idle" });
  // AA-1264: on the AA demo the trip ends on "Share this trip", so the notes say "share it", not "send it to an advisor".
  const share = plannerEndAction(isAgencyPlanner(plannerTenant()), advisorDemoOf(intent)) === "share";
  const started = useRef(false);

  const apply = async (p: RouteProposal) => {
    if (await applyRoute(p)) {
      forgetTourParams();
      setSt({ s: "applied", name: p.segments[0]?.tour_name ?? t("thisTourCap"), places: p.match === "places" });
      onApplied?.();
    } else {
      setSt({ s: "error" });
    }
  };

  useEffect(() => {
    if ((!intent.tourId && !intent.sourceId) || !ready || started.current) return;
    started.current = true;
    fetchTourRoute(intent.tourId, intent.sourceId).then((p) => {
      if (p === "error") setSt({ s: "error" });
      else if ("missing" in p) {
        // AA-1343: on an agency's planner no route and no day list = not a tour it sells (GET /browse/tour-route). The
        // link's country goes too: it is that tour's, and the map would open on a country with nothing of the agency.
        const agency = isAgencyPlanner(plannerTenant()) ? plannerAgency() : null;
        if (agency && !p.tour) {
          setFilters({ ...filters, country: undefined });
          setSt({ s: "notOffered", agency: agency.name });
        } else setSt({ s: "missing", tour: p.tour });
      }
      else if (itinerary.length === 0) void apply(p);
      else setSt({ s: "confirm", p });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intent.tourId, intent.sourceId, ready]);

  if (st.s === "idle") return null;
  const close = () => {
    forgetTourParams();
    setSt({ s: "idle" });
  };
  const box = "pointer-events-auto mx-auto max-w-md rounded-xl border border-k-line bg-k-card px-3 py-2.5 text-xs text-k-ink shadow-aa";

  return (
    // AA-1130: above the Map / List switch, which sits higher where the map is narrow (app/plan/PlannerApp.tsx).
    <div className="pointer-events-none absolute inset-x-3 bottom-28 z-20 xl:bottom-16" role="status">
      <div className={box}>
        {st.s === "confirm" && (
          <>
            <p>{t("confirm", st.p.segments[0]?.tour_name ?? t("thisTour"), formatDays(st.p.total_days))}</p>
            <div className="mt-2 flex gap-2">
              <button onClick={() => apply(st.p)} className="aa-focus rounded-md bg-k-accent px-2.5 py-1 font-semibold text-k-on-accent">
                {t("addItsRoute")}
              </button>
              <button onClick={close} className="aa-focus rounded-md border border-k-line px-2.5 py-1 text-k-muted">
                {t("notNow")}
              </button>
            </div>
          </>
        )}
        {st.s === "applied" && (
          <p>
            {t("applied", st.name, st.places, share)}{" "}
            <button onClick={close} className="aa-focus text-k-muted underline">{t("ok")}</button>
          </p>
        )}
        {st.s === "missing" && (
          <>
            <p>
              {t("missing", st.tour?.title || t("thisTourCap"), st.tour?.country ?? intent.country ?? t("itsCountry"),
                st.tour?.duration_days ?? intent.days
                  ? formatDays((st.tour?.duration_days ?? intent.days) as number) : null, share)}
            </p>
            {st.tour && st.tour.days.length > 0 && (
              <ol className="mt-1.5 max-h-32 overflow-y-auto border-t border-k-line pt-1.5 text-[11px] text-k-muted">
                {st.tour.days.map((d) => (
                  <li key={d.day}>
                    <span className="font-semibold text-k-ink">{t("dayN", d.day)}</span>
                    {d.title ? ` — ${d.title}` : ""}
                  </li>
                ))}
              </ol>
            )}
            <button onClick={close} className="aa-focus mt-1.5 text-k-muted underline">{t("ok")}</button>
          </>
        )}
        <NotOffered st={st} onClose={close} />
        {st.s === "error" && (
          <p>
            {t("error")}{" "}
            <button onClick={close} className="aa-focus text-k-muted underline">{t("ok")}</button>
          </p>
        )}
      </div>
    </div>
  );
}
