"use client";

import { useEffect, useState } from "react";
import { useTrip } from "@/lib/useTrip";
import { fetchTripLegs, formatLeg, type RouteLeg } from "@/lib/mapbox";
import { countriesVisited as visitedCountries, gatewayFor } from "@/lib/gateways";
import { isLine, planTrip } from "@/lib/lines";
import RoutePlanner from "@/components/RoutePlanner";
import DayList from "@/components/DayList";
import ShareTrip from "@/components/ShareTrip";
import { PlaceIcon } from "@/components/ActivityIcon";
import { Icon } from "@/ui/Icon";
import { EmptyState, ErrorState, LoadingState } from "@/ui/States";
import { Button } from "@/ui/Button";
import { AiNotice } from "@/ui/AiNotice";
import AiLabel from "@/components/AiLabel";
import { aiNotice, narrationNoticeVariant } from "@/lib/aiNotices";
import { parseNarration } from "@/lib/narration";
import { useBrand } from "@/components/BrandContext";
import type { NarrationSource } from "@/lib/brand";
import { reasonText, stopLabel, unavailableBanner } from "@/lib/availability";
import { DEMO_NOTICE, advisorDemoOf, plannerEndAction } from "@/lib/advisorDemo";
import LeadForm from "@/components/LeadForm";
import { isAgencyPlanner } from "@/lib/leadForm";
import { plannerAgency, plannerTenant } from "@/lib/plannerTenant";
import { usePlannerLang, usePlannerT } from "@/components/PlannerLang";
import { TRIP, formatDaysIn } from "@/lib/planner.messages";
import { tripDayCount } from "@/lib/tripDays";

// AA-1160: the added-day kinds, in the planner's language (lib/planner.messages.ts TRIP).
const DAY_KIND_KEY = { extra_night: "kindExtraNight", free_day: "kindFreeDay", extend_end: "kindEndDay" } as const;

const LONG_TRIP_WARN_DAYS = 25;

// AA-819 (D2): the narration badge per `source` of POST /trip/{id}/narrate (AA-1115: its words come from the page's brand,
// components/BrandContext.tsx, so an agency's planner never names Adventure Asia). `basic` (daily AI budget spent, no
// AA day at all: neutral name lines) has no AI text and no badge; `master_basic` is the same fallback with some AA
// days in it.

// Transfer hint from the gateway airport to the stop, tuned for adventure
// trips (overland / boat / domestic flight rather than city cabs).
function transferHint(km: number): "hintAirport" | "hintTransfer" | "hintDrive" | "hintFlight" {
  if (km < 15) return "hintAirport";
  if (km < 120) return "hintTransfer";
  if (km < 400) return "hintDrive";
  return "hintFlight";
}

// The notes above the trip panel's primary action: the demo notice (a 410 b2b_only answer of an old bundle) and the
// hand-off result line. Its own component so TripPanel stays within its complexity baseline (AA-1264).
function FooterNotices({ demoNotice, sentMsg, sent }: { demoNotice: boolean; sentMsg: string | null; sent: boolean }) {
  return (
    <>
      {demoNotice && (
        <div
          role="status"
          data-testid="advisor-demo-notice"
          className="mb-2 flex gap-2 rounded-lg border border-k-accent-border bg-k-accent-tint px-2.5 py-2 text-xs text-k-accent-deep"
        >
          <Icon name="info" className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <div>
            <p className="font-semibold">{DEMO_NOTICE.title}</p>
            <p className="mt-0.5 text-k-body">{DEMO_NOTICE.body}</p>
          </div>
        </div>
      )}
      {sentMsg && (
        <p
          className={`mb-2 rounded-lg px-2.5 py-1.5 text-xs font-medium ${
            sent
              ? "bg-k-accent-tint text-k-accent-deep"
              : "bg-k-danger-soft text-k-danger"
          }`}
        >
          {sentMsg}
        </p>
      )}
    </>
  );
}

export default function TripPanel({ onShowOnMap }: { onShowOnMap?: () => void } = {}) {
  const {
    itinerary,
    status,
    narration,
    narrating,
    narrationSource,
    narrationNotice,
    suggestions,
    focusDestination,
    remove,
    narrate,
    send,
    sendLead,
    coverage,
    customDays,
    addDay,
    removeDay,
    unavailableStops,
    ready,
    loadFailed,
    retryLoad,
    undoOrder,
    undoReorder,
    reorderFailed,
    intent,
  } = useTrip();
  const t = usePlannerT(TRIP);
  const lang = usePlannerLang();
  const days = (n: number) => formatDaysIn(n, lang);
  // AA-1439: a tour counts its published days, as its card and page say (lib/tripDays.ts); several activities of one AA
  // tour day still share a day (AA-674).
  const tripDays = tripDayCount(itinerary);
  const totalDays = tripDays + customDays.length;
  const [showReg, setShowReg] = useState(false);
  const [reg, setReg] = useState({ name: "", phone: "", email: "", consent: false });
  const [sentMsg, setSentMsg] = useState<string | null>(null);
  const [demoNotice, setDemoNotice] = useState(false);
  // AA-1038 slice 3: on an agency tenant's planner the button opens the trip request form (lead.submitted.v1).
  const [showLead, setShowLead] = useState(false);
  const agencySlug = plannerTenant();
  const agency = isAgencyPlanner(agencySlug) ? plannerAgency() : null;
  const agencyName = agency?.name || t("yourAgency");
  // AA-1264 (S300 UI audit T1): the AA demo ends on "Share this trip" (the footer's primary button); an agency's
  // planner ends on "Send to {agency}" and keeps the share link as the small block above the days.
  // The switch is the admin setting carried on the intent (lib/advisorDemo.ts advisorDemoOf), the build value otherwise.
  const handoffDemo = advisorDemoOf(intent);
  const endAction = plannerEndAction(isAgencyPlanner(agencySlug), handoffDemo);
  // AA-1115: the words and legal links of this page's brand (an agency's own, or Adventure Asia's).
  const { copy, legal } = useBrand();
  const badge = copy.poweredBy(agency?.brandingBadge ?? false);
  // Per-leg travel estimates between consecutive stops, keyed by the component the leg leaves from. AA-847 slice
  // 6d: a river / road / trail day is a "feature" leg along the line between its two stops (lib/lines.ts planTrip).
  const [legs, setLegs] = useState<Map<string, RouteLeg>>(new Map());
  // How many narration day-blocks are revealed so far — drives a light
  // "typing" reveal. The narration itself arrives in one response (mostly
  // AA's authored text, so instant); this just animates it in for polish.
  // AA-906: tagged with the narration it counts for, so a new narration starts at 0 by derivation
  // (React Compiler lint, no setState in an effect body).
  const [reveal, setReveal] = useState<{ text: string; n: number }>({ text: "", n: 0 });
  const revealCount = reveal.text === narration ? reveal.n : 0;

  // Recompute travel legs whenever the ordered set of geocoded stops changes.
  // Keyed on the id+coord sequence so a pure re-render doesn't refetch.
  const legKey = itinerary
    .map((d) => `${d.component_id}:${d.lat ?? ""},${d.lng ?? ""}:${d.segment_basis ?? ""}`)
    .join("|");
  // AA-906 (React Compiler lint, no setState in an effect body): a trip that drops below two stops
  // clears its legs during render ("adjust state when a prop changes", once per new key); otherwise the
  // previous legs stay drawn until the new ones land, as before.
  const [legKeySeen, setLegKeySeen] = useState(legKey);
  if (legKey !== legKeySeen) {
    setLegKeySeen(legKey);
    if (planTrip(itinerary).stops.length < 2) setLegs(new Map());
  }
  useEffect(() => {
    const plan = planTrip(itinerary);
    if (plan.stops.length < 2) return;
    let cancelled = false;
    fetchTripLegs(plan).then((result) => {
      if (!cancelled) setLegs(new Map(result.map((leg, i) => [plan.stops[i].componentId, leg])));
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [legKey]);

  // Progressive reveal of narration blocks. Resets when the narration text
  // changes, then ticks up to the block count.
  const narrationBlocks = narration ? parseNarration(narration) : [];
  useEffect(() => {
    if (!narration) return;
    const total = parseNarration(narration).length;
    let n = 0;
    const id = setInterval(() => {
      n += 1;
      setReveal({ text: narration, n });
      if (n >= total) clearInterval(id);
    }, 180);
    return () => clearInterval(id);
  }, [narration]);

  // Total road distance — sum ONLY real road legs (flight legs have no
  // meaningful driving distance). Also count how many legs are flights so we
  // can label the total honestly ("road" km, not the whole journey).
  const allLegs = [...legs.values()].flatMap((l) => [l, ...(l.joins ?? [])]);
  const totalRoadKm = allLegs.reduce((s, l) => s + (l.mode === "road" ? l.distanceKm ?? 0 : 0), 0);
  const hasFlightLeg = allLegs.some((l) => l.mode === "flight");

  // Arrival (fly into the gateway nearest the first stop, in that stop's own country) and departure (the same for the
  // last stop). Purely informative — an advisor arranges the real flights. AA-1223: never a gateway abroad (a trip
  // starting in Hue was told to fly into Siem Reap); a country with no gateway in the list shows no block.
  const geoStops = itinerary.filter(
    (d) => typeof d.lat === "number" && typeof d.lng === "number" && !isLine(d),
  );
  const arrival = gatewayFor(geoStops[0]);
  const departure = gatewayFor(geoStops[geoStops.length - 1]);

  // Countries visited: each stop's own place country (AA-1223; was the country of its nearest airport).
  const countriesVisited = visitedCountries(geoStops);

  const handleSend = async (withCustomer: boolean) => {
    setSentMsg(null);
    if (isAgencyPlanner(agencySlug)) {
      setShowLead(true);
      return;
    }
    // AA-1034 R0 (B2B-only model): the hand-off is a demo; nothing is sent and no contact details are asked for.
    if (handoffDemo) {
      setShowReg(false);
      setDemoNotice(true);
      return;
    }
    const res = await send(withCustomer ? reg : undefined);
    if (res.demo) {
      setShowReg(false);
      setDemoNotice(true);
    } else if (res.ok) {
      setShowReg(false);
      setSentMsg(`Sent to ${agencyName}. They'll be in touch shortly.`);
    } else if (res.needsRegistration) {
      setShowReg(true);
    } else {
      setSentMsg("Something went wrong. Please try again.");
    }
  };

  const tooLong = tripDays > LONG_TRIP_WARN_DAYS;
  const sent = status === "sent";

  return (
    <div className="flex h-full flex-col">
      {/* Panel header */}
      <div className="flex items-baseline justify-between border-b border-k-line px-4 py-3.5">
        <h2 className="text-base font-semibold text-k-ink">{t("yourTrip")}</h2>
        {itinerary.length > 0 && (
          <div className="flex items-center gap-2">
            {totalRoadKm > 0 && (
              <span className="text-xs text-k-muted">
                {t("kmByRoad", Math.round(totalRoadKm), hasFlightLeg)}
              </span>
            )}
            <span className="rounded-full bg-k-ink px-2.5 py-0.5 text-xs font-semibold text-k-bg">
              {days(totalDays)}
            </span>
          </div>
        )}
      </div>

      {/* AA-986 L6 (ADR 0015 decision 5): saved stops whose tour AA no longer serves. They are not on the map
          or in the day list; they stay here, greyed, until the traveller removes them or AA serves them again. */}
      {unavailableStops.length > 0 && (
        <div className="border-b border-k-line px-4 py-3">
          <div
            role="status"
            className="rounded-xl border border-k-accent-border bg-k-accent-tint p-2.5 text-xs text-k-accent-deep"
          >
            {unavailableBanner(unavailableStops)}
          </div>
          <ul className="mt-2 space-y-1.5" aria-label={t("unavailable")}>
            {unavailableStops.map((s) => (
              <li
                key={s.component_id}
                className="flex items-start gap-3 rounded-xl border border-dashed border-k-line bg-k-bg p-2.5"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm text-k-muted line-through">{stopLabel(s)}</p>
                  <p className="mt-0.5 text-[11px] text-k-muted">
                    {reasonText(s.reason)}
                    {s.destination_name && s.name && s.destination_name !== s.name && <> · {s.destination_name}</>}
                  </p>
                </div>
                <button
                  onClick={() => remove(s.component_id)}
                  aria-label={t("removeNamed", stopLabel(s))}
                  className="aa-focus shrink-0 rounded-md px-1.5 py-0.5 text-xs text-k-muted hover:text-k-danger"
                >
                  {t("remove")}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* AA-1041 (R7 item 7): kit loading and error states while the saved trip is read. */}
      {!ready ? (
        <div className="px-4 py-4" data-testid="trip-loading">
          <LoadingState label={t("loadingTrip")} rows={3} compact />
        </div>
      ) : loadFailed && itinerary.length === 0 ? (
        <div className="px-4 py-4" data-testid="trip-load-error">
          <ErrorState title={t("loadErrorTitle")}>
            <p>{t("loadErrorBody")}</p>
            <Button variant="secondary" size="sm" className="mt-3" onClick={retryLoad}>
              <Icon name="refresh" className="h-3.5 w-3.5" />
              {t("tryAgain")}
            </Button>
          </ErrorState>
        </div>
      ) : itinerary.length === 0 ? (
        <div className="flex flex-1 flex-col justify-center px-5 py-8" data-testid="trip-empty">
          <RoutePlanner />
          <EmptyState title={t("emptyTitle")} icon="map">
            {t("emptyBody")}
          </EmptyState>

          <ol className="mt-6 space-y-3">
            {[
              { n: "1", title: t("step1Title"), body: t("step1Body") },
              { n: "2", title: t("step2Title"), body: t("step2Body") },
              { n: "3", title: t("step3Title"), body: t("step3Body") },
            ].map((step) => (
              <li key={step.n} className="flex items-start gap-3">
                <span className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-k-accent-tint text-xs font-bold text-k-accent-deep">
                  {step.n}
                </span>
                <div>
                  <p className="text-xs font-semibold text-k-ink">
                    {step.title}
                  </p>
                  <p className="mt-0.5 text-[11px] leading-relaxed text-k-muted">
                    {step.body}
                  </p>
                </div>
              </li>
            ))}
          </ol>

          <p className="mt-6 rounded-xl border border-k-line bg-k-accent-tint px-3 py-2.5 text-center text-[11px] leading-relaxed text-k-muted">
            <Icon name="info" className="mr-1 inline h-3.5 w-3.5 align-[-2px] text-k-accent-deep" />
            {t("tipLead")}
            <span className="font-medium text-k-ink"> {t("tipExample1")}</span> {t("tipOr")}
            <span className="font-medium text-k-ink"> {t("tipExample2")}</span>.
          </p>
        </div>
      ) : (
        <>
          <div className="flex-1 overflow-y-auto px-4 py-3">
            {/* Trip summary: at-a-glance overview of the draft. */}
            <div className="mb-3 grid grid-cols-3 gap-2">
              <div className="rounded-xl border border-k-line bg-k-card p-2.5 text-center">
                <p className="text-base font-bold text-k-ink">{totalDays}</p>
                <p className="text-[10px] uppercase tracking-wide text-k-muted">
                  {t("days", totalDays)}
                </p>
              </div>
              <div className="rounded-xl border border-k-line bg-k-card p-2.5 text-center">
                <p className="text-base font-bold text-k-ink">
                  {countriesVisited.size || 1}
                </p>
                <p className="text-[10px] uppercase tracking-wide text-k-muted">
                  {t("countries", countriesVisited.size)}
                </p>
              </div>
              <div className="rounded-xl border border-k-line bg-k-card p-2.5 text-center">
                <p className="text-base font-bold text-k-ink">
                  {totalRoadKm > 0 ? `~${Math.round(totalRoadKm)}` : "—"}
                </p>
                <p className="text-[10px] uppercase tracking-wide text-k-muted">
                  {t("kmByRoadShort")}
                </p>
              </div>
            </div>

            {/* AA-1041 (R7 item 6): a read-only link to the trip, and its print view. AA-1264: on the AA demo it is the
                footer's primary action instead (below). */}
            {endAction === "send" && <ShareTrip />}

            <RoutePlanner compact />

            {/* AA-1041 (R7 item 4): the last reorder can be undone; a reorder that could not be saved says so. */}
            {reorderFailed && (
              <p role="alert" data-testid="reorder-failed"
                className="mb-2 rounded-lg border border-k-danger-border bg-k-danger-soft px-2.5 py-1.5 text-xs text-k-danger">
                {t("reorderFailed")}
              </p>
            )}
            {undoOrder && !reorderFailed && (
              <div role="status" data-testid="reorder-saved"
                className="tp-no-print mb-2 flex items-center justify-between gap-2 rounded-lg border border-k-line bg-k-card px-2.5 py-1.5 text-xs text-k-body">
                <span>{t("orderSaved")}</span>
                <button type="button" onClick={() => void undoReorder()} data-testid="reorder-undo"
                  className="aa-focus inline-flex items-center gap-1 font-semibold text-k-accent-deep">
                  <Icon name="undo" className="h-3.5 w-3.5" />
                  {t("undo")}
                </button>
              </div>
            )}

            {/* AA-674: the real tours this trip is built from. */}
            {coverage && coverage.legs.length > 0 && (
              <div
                className={`mb-3 rounded-xl border p-3 ${
                  coverage.coverable ? "border-k-line bg-k-card" : "border-k-danger-border bg-k-danger-soft"
                }`}
                aria-label={copy.coverage.aria}
              >
                <p className="text-xs font-semibold text-k-ink">
                  {coverage.coverable
                    ? copy.coverage.built(coverage.tours)
                    : copy.coverage.uncovered}
                </p>
                <ul className="mt-1.5 space-y-1">
                  {coverage.legs.map((leg, i) => (
                    <li key={`${leg.tour_id}-${leg.day_from}-${i}`} className="text-[11px] text-k-body">
                      <span className="font-medium text-k-ink">{leg.tour_name ?? copy.coverage.unnamedTour}</span>
                      {" "}· {t("tourDay", leg.day_from, leg.day_to)}
                      {coverage.transfers[i] && (
                        <span className={coverage.transfers[i].ok ? "text-k-muted" : "text-k-danger"}>
                          {" "}→ {coverage.transfers[i].ok ? t("transfer") : copy.coverage.noLink}
                          {coverage.transfers[i].km != null && ` (${Math.round(coverage.transfers[i].km as number)} km)`}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
                {coverage.gaps.map((g) => (
                  <p key={`${g.from_pin}-${g.to_pin}`} role="alert" className="mt-1.5 text-[11px] text-k-danger">
                    {t("gap", g.from_name ?? "", g.to_name ?? "", g.reason ?? "")}
                  </p>
                ))}
              </div>
            )}

            {tooLong && (
              <div
                role="alert"
                className="mb-3 rounded-xl border border-k-accent-border bg-k-accent-tint p-2.5 text-xs text-k-accent-deep"
              >
                {t("tooLong", days(tripDays))}
              </div>
            )}

            {/* Arrival: fly into the nearest gateway, then transfer to day 1. */}
            {arrival && (
              <div className="mb-2 flex items-start gap-3 rounded-xl border border-dashed border-k-line bg-k-bg p-3">
                <span className="mt-0.5 text-k-accent-deep">
                  <PlaceIcon kind="flight" size={18} />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold text-k-ink">
                    {t("gettingThere")}
                  </p>
                  <p className="mt-0.5 text-[11px] leading-relaxed text-k-muted">
                    {t("flyInto")} <span className="font-medium text-k-ink">{arrival.gw.city} ({arrival.gw.iata})</span>
                    {t("thenTransfer", t(transferHint(arrival.km)))}
                    {arrival.km >= 15 && t("aboutKm", Math.round(arrival.km))}
                    {t("toFirstStop")}
                  </p>
                </div>
              </div>
            )}

            {/* AA-1041 (R7 slice 1): days with photos and icons, map sync, drag / keyboard reorder. */}
            <DayList legs={legs} onShowOnMap={onShowOnMap} />

            {/* AA-674 / PR-11 point 3: days added on top of the AA tours. */}
            <div className="mt-2 rounded-xl border border-dashed border-k-line p-2.5">
              {customDays
                .filter((c) => c.kind !== "extra_night")
                .map((c) => (
                  <p key={c.day_id} className="mb-1 text-[11px] text-k-body">
                    ➕ {c.kind in DAY_KIND_KEY ? t(DAY_KIND_KEY[c.kind as keyof typeof DAY_KIND_KEY]) : c.kind}{" "}
                    <span className="text-k-muted">{t("yourAddition")}</span>{" "}
                    <button onClick={() => removeDay(c.day_id)} className="aa-focus text-k-muted hover:text-k-danger">
                      {t("removeLower")}
                    </button>
                  </p>
                ))}
              <div className="flex gap-2">
                <button
                  onClick={() => addDay("free_day")}
                  className="aa-focus rounded-md border border-k-line px-2 py-0.5 text-[11px] text-k-ink hover:border-k-accent-border"
                >
                  {t("addFreeDay")}
                </button>
                <button
                  onClick={() => addDay("extend_end")}
                  className="aa-focus rounded-md border border-k-line px-2 py-0.5 text-[11px] text-k-ink hover:border-k-accent-border"
                >
                  {t("addEndDay")}
                </button>
              </div>
            </div>

            {/* Departure: transfer from the last stop to its nearest gateway. */}
            {departure && (
              <div className="mt-2 flex items-start gap-3 rounded-xl border border-dashed border-k-line bg-k-bg p-3">
                <span className="mt-0.5 text-k-accent-deep">
                  <PlaceIcon kind="flight" size={18} />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold text-k-ink">{t("headingHome")}</p>
                  <p className="mt-0.5 text-[11px] leading-relaxed text-k-muted">
                    {t("afterLastStop", t(transferHint(departure.km)))}
                    {departure.km >= 15 && t("aboutKm", Math.round(departure.km))}{t("backTo")}
                    <span className="font-medium text-k-ink">{departure.gw.city} ({departure.gw.iata})</span>
                    {t("flightHome")}
                  </p>
                </div>
              </div>
            )}

            <p className="mt-2 px-1 text-[11px] text-k-muted">
              {t("reorderHelp")}
            </p>

            {/* Next-to-pin suggestions — places similar to what's pinned.
                Clicking opens the destination so the traveller picks a
                specific experience (never a whole-destination add). */}
            {suggestions.length > 0 && (
              <div className="mt-4 rounded-xl border border-k-line bg-k-card p-3">
                <p className="text-xs font-semibold text-k-ink">
                  {t("alsoLike")}
                </p>
                <p className="mt-0.5 text-[11px] text-k-muted">
                  {suggestions.some((x) => (x.tour_count ?? 0) > 0)
                    ? copy.nextStops
                    : t("basedOnPins")}
                </p>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {suggestions.map((s) => (
                    <button
                      key={s.id}
                      onClick={() => focusDestination(s.id)}
                      title={`${s.name} — ${s.why}`}
                      className="aa-focus rounded-full border border-k-line px-2.5 py-1 text-xs text-k-ink transition hover:border-k-accent-border hover:bg-k-accent-tint"
                    >
                      + {s.name}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* AI narration — proposes connective day-by-day copy. The
                customer's chosen order is always respected. */}
            <div className="mt-4 rounded-xl border border-k-line bg-k-card p-3">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold text-k-ink">
                  {t("narrationTitle")}
                </p>
                <button
                  onClick={() => narrate("compose")}
                  disabled={narrating}
                  className="aa-focus shrink-0 rounded-lg border border-k-accent px-2.5 py-1 text-xs font-semibold text-k-accent-deep transition hover:bg-k-accent-tint disabled:opacity-50"
                >
                  {narrating
                    ? t("composing")
                    : narration
                      ? t("regenerate")
                      : t("compose")}
                </button>
              </div>
              {/* AA-819: each narration state labelled honestly. On its own row and opening in
                  the flow: the panel scrolls, so a floating explanation would be clipped and
                  scroll it sideways (S239 review). */}
              {narration && narrationSource && narrationSource in copy.narration && (
                <AiLabel
                  className="mt-1.5"
                  placement="inline"
                  label={copy.narration[narrationSource as NarrationSource].label}
                  shortLabel={copy.narration[narrationSource as NarrationSource].shortLabel}
                  explanation={copy.narration[narrationSource as NarrationSource].explanation}
                  variant={narrationSource === "llm" ? "outline" : "solid"}
                />
              )}
              {/* AA-642 S0: a narration made without AI says why, in one calm line (no spinner, no error). */}
              {narrationNotice && (
                <p role="status" className="mt-1.5 text-[11px] leading-snug text-k-muted">
                  {aiNotice(narrationNotice)}
                </p>
              )}
              {narration ? (
                // AA-1040: machine-readable mark of the narration (EU AI Act Art. 50(2)); `data-ai-source` is the
                // narrate answer's `source` (master = AA itinerary text written earlier by AI, llm/mixed = on request).
                <div className="mt-2.5 space-y-2.5" data-testid="narration-text" data-ai-generated="true"
                  data-ai-source={narrationSource ?? undefined}>
                  {narrationBlocks.slice(0, revealCount).map((b, i) => (
                    <div key={i} className="flex gap-2.5">
                      {b.day !== null && (
                        <span className="mt-0.5 inline-flex h-5 shrink-0 items-center rounded-full bg-k-accent-tint px-2 text-[10px] font-bold uppercase tracking-wide text-k-accent-deep">
                          {t("dayN", b.day)}
                        </span>
                      )}
                      <div className="min-w-0 text-xs leading-relaxed text-k-body">
                        {b.title && (
                          <p className="font-semibold text-k-ink">{b.title}</p>
                        )}
                        {b.text && <p className="whitespace-pre-line">{b.text}</p>}
                      </div>
                    </div>
                  ))}
                  {/* AA-1033: the traveller notice under the narration (AI-written or AI-assisted day text). AA-1040:
                      the narration variant when AI wrote days on this request (llm / mixed), Art. 50(1). */}
                  <AiNotice size="sm" variant={narrationNoticeVariant(narrationSource)} termsHref={legal.termsAi}
                    testId="narration-ai-notice" />
                </div>
              ) : (
                <p className="mt-2 text-[11px] text-k-muted">
                  {copy.narrationIntro}
                </p>
              )}
            </div>
          </div>

          {/* Sticky CTA footer */}
          <div className="border-t border-k-line bg-k-card px-4 py-3">
            <FooterNotices demoNotice={demoNotice} sentMsg={sentMsg} sent={sent} />
            {endAction === "share" ? (
              <ShareTrip variant="primary" />
            ) : showLead && !sent ? (
              <LeadForm
                agency={agencyName}
                onSend={sendLead}
                onDone={(text) => {
                  setShowLead(false);
                  setSentMsg(text);
                }}
              />
            ) : !showReg ? (
              <button
                onClick={() => handleSend(false)}
                disabled={sent}
                className="aa-focus w-full rounded-xl bg-k-accent px-3 py-2.5 text-sm font-semibold text-k-on-accent shadow-aa-sm transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {sent ? t("sentToAgency", agencyName) : agency ? t("sendTo", agencyName) : t("sendToYourAgency")}
              </button>
            ) : (
              <div className="space-y-2">
                <p className="text-xs text-k-muted">
                  Add your details so {agencyName} can turn this draft into a
                  bookable itinerary.
                </p>
                <input
                  placeholder="Full name"
                  value={reg.name}
                  onChange={(e) => setReg({ ...reg, name: e.target.value })}
                  className="aa-focus w-full rounded-lg border border-k-line bg-k-card px-3 py-2 text-sm text-k-ink placeholder:text-k-muted"
                />
                <input
                  placeholder="Phone"
                  value={reg.phone}
                  onChange={(e) => setReg({ ...reg, phone: e.target.value })}
                  className="aa-focus w-full rounded-lg border border-k-line bg-k-card px-3 py-2 text-sm text-k-ink placeholder:text-k-muted"
                />
                <input
                  placeholder="Email"
                  value={reg.email}
                  onChange={(e) => setReg({ ...reg, email: e.target.value })}
                  className="aa-focus w-full rounded-lg border border-k-line bg-k-card px-3 py-2 text-sm text-k-ink placeholder:text-k-muted"
                />
                {/* AA-676: explicit contact consent travels with the hand-off to AA-Booking. */}
                <label className="flex items-start gap-2 text-xs text-k-muted">
                  <input
                    type="checkbox"
                    checked={reg.consent}
                    onChange={(e) => setReg({ ...reg, consent: e.target.checked })}
                    className="aa-focus mt-0.5"
                  />
                  <span>{copy.consent}</span>
                </label>
                {/* AA-886: the legal pages sit next to the only PII form; a new tab keeps the form as typed. */}
                <p className="text-[11px] text-k-muted" data-testid="trip-legal-links">
                  How we use your details:{" "}
                  {legal.links.map((l, i) => (
                    <span key={l.href}>
                      {i > 0 && " · "}
                      <a
                        href={l.href}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="aa-focus font-semibold text-k-ink underline underline-offset-2 hover:text-k-accent-deep"
                      >
                        {l.label}
                      </a>
                    </span>
                  ))}
                  {" "}(draft)
                </p>
                <button
                  onClick={() => handleSend(true)}
                  disabled={!reg.name || (!reg.phone && !reg.email) || !reg.consent}
                  className="aa-focus w-full rounded-xl bg-k-accent px-3 py-2.5 text-sm font-semibold text-k-on-accent shadow-aa-sm transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Register &amp; send
                </button>
              </div>
            )}
            <p className="mt-2 text-center text-xs text-k-muted">
              {endAction === "share" ? t("shareWithAgency") : t("confirmsLogistics", agencyName)}
            </p>
            {/* BO-8 (root ADR 0019 b8): the "Powered by" badge only when the agency's tp.branding flag is on (off by
                default; lib/brand.ts poweredBy); small, nofollow, never inside an AI text block. */}
            {badge && (
              <p className="mt-1 text-center text-[10px] text-k-muted" data-testid="powered-by">
                {t("poweredBy")}{" "}
                <a href={badge.href} rel="nofollow noopener" target="_blank" className="aa-focus underline">
                  {badge.name}
                </a>
              </p>
            )}
          </div>
        </>
      )}
    </div>
  );
}
