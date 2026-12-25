"use client";

// AA-1347 — the planner opened from a shared trip's page (`/plan?shared=1#v=1&s=…`, lib/shareTrip.ts plannerHref): the
// shared stops go on the recipient's OWN trip (never the sender's: the link carries no trip id), so the planner's end
// action can send them to the agency. The rules of PlanPrefill: an empty trip gets them at once, a trip that already has
// stops asks first (apply-route merges, it never deletes), and a trip that already holds them all changes nothing.
import { useEffect, useRef, useState } from "react";
import { useTrip } from "@/lib/useTrip";
import { decodeShare, type SharedTrip } from "@/lib/shareTrip";
import { usePlannerT } from "@/components/PlannerLang";
import { PREFILL } from "@/lib/planner.messages";
import { advisorDemoOf, plannerEndAction } from "@/lib/advisorDemo";
import { isAgencyPlanner } from "@/lib/leadForm";
import { plannerTenant } from "@/lib/plannerTenant";

// Once answered, drop the shared trip from the URL so a reload does not ask again.
function forgetShared() {
  const url = new URL(window.location.href);
  url.searchParams.delete("shared");
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}`);
}

type State = { s: "idle" | "applied" | "error" } | { s: "confirm"; trip: SharedTrip };

export default function SharedPrefill({ onApplied }: { onApplied: () => void }) {
  const { intent, ready, itinerary, applyRoute, addDay } = useTrip();
  const t = usePlannerT(PREFILL);
  const [st, setSt] = useState<State>({ s: "idle" });
  const [busy, setBusy] = useState(false);
  const started = useRef(false);
  const share = plannerEndAction(isAgencyPlanner(plannerTenant()), advisorDemoOf(intent)) === "share";

  const apply = async (trip: SharedTrip) => {
    const ok = await applyRoute({ days: trip.ids.map((id) => ({ component_id: id })) });
    if (ok) {
      for (const a of trip.added) await addDay(a.kind, a.afterIndex === null ? undefined : trip.ids[a.afterIndex]);
      forgetShared();
      onApplied();
    }
    setBusy(false);
    setSt({ s: ok ? "applied" : "error" });
  };

  useEffect(() => {
    if (!ready || started.current) return;
    started.current = true;
    // In a microtask: the answer is a state update, never set synchronously in the effect.
    queueMicrotask(() => {
      const trip = decodeShare(window.location.hash);
      const held = new Set(itinerary.map((d) => d.component_id));
      if (trip.ids.every((id) => held.has(id))) {
        forgetShared();
        if (trip.ids.length > 0) onApplied();
      } else if (held.size === 0) void apply(trip);
      else setSt({ s: "confirm", trip });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready]);

  if (st.s === "idle") return null;
  const add = (trip: SharedTrip) => {
    setBusy(true);
    void apply(trip);
  };
  const close = () => {
    forgetShared();
    setSt({ s: "idle" });
  };

  return (
    <div className="pointer-events-none absolute inset-x-3 bottom-28 z-20 xl:bottom-16" role="status" data-testid="shared-prefill">
      <div className="pointer-events-auto mx-auto max-w-md rounded-xl border border-k-line bg-k-card px-3 py-2.5 text-xs text-k-ink shadow-aa">
        {st.s === "confirm" ? (
          <>
            <p>{t("sharedConfirm", st.trip.ids.length)}</p>
            <div className="mt-2 flex gap-2">
              <button onClick={() => add(st.trip)} disabled={busy}
                className="aa-focus rounded-md bg-k-accent px-2.5 py-1 font-semibold text-k-on-accent disabled:opacity-50">
                {t("sharedAdd")}
              </button>
              <button onClick={close} disabled={busy} className="aa-focus rounded-md border border-k-line px-2.5 py-1 text-k-muted">
                {t("notNow")}
              </button>
            </div>
          </>
        ) : (
          <p>
            {st.s === "applied" ? t("sharedApplied", share) : t("sharedError")}{" "}
            <button onClick={close} className="aa-focus text-k-muted underline">{t("ok")}</button>
          </p>
        )}
      </div>
    </div>
  );
}
