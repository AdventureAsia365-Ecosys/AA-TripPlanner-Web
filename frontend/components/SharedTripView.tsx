"use client";

// AA-1041 (R7 item 6): the read-only share / print view of a trip (`/plan/shared#…`, `/{slug}/plan/shared#…`).
// The fragment carries component ids only (lib/shareTrip.ts); the stops, their places and photos come from the CIS
// catalog (GET /browse/stops). Nothing here writes: no trip call, no cookie read, nothing stored. Kit loading, empty
// and error states (item 7); the agency tenant's brand tokens colour it (the tenant page adds its <style>).
// AA-1347: the page is named from the trip (its days and countries: the planner keeps no trip name), shows its stops on
// the static map of the tour pages, and offers ONE next step (NextStep). Everything above the day list has its final size
// from the server's HTML on and nothing sits under the list, so the page does not move when the stops land (CLS < 0.1).
// "Print or save as PDF" is the browser's print (app/globals.css @media print hides the controls; lib/printTheme.ts
// prints in the light theme even when the viewer reads in dark), and the
// calendar file (.ics) needs a start date the traveller picks.
import { useEffect, useMemo, useState } from "react";
import { fetchStops, type StopDetail } from "@/lib/api";
import { assignDays, groupByDay, type DayGroup } from "@/lib/itineraryOrder";
import { kindLabel, placeKind } from "@/lib/placeIcon";
import { printInLightTheme } from "@/lib/printTheme";
import { decodeShare, mapPoints, parseStartDate, plannerHref, tripIcs, tripTitle, type SharedTrip } from "@/lib/shareTrip";
import { staticMapUrl } from "@/lib/staticMap";
import { tripDayCount } from "@/lib/tripDays";
import { PlaceIcon } from "@/components/ActivityIcon";
import StopPhoto from "@/components/StopPhoto";
import StaticMap from "@/components/site/StaticMap";
import { Button, ButtonLink } from "@/ui/Button";
import { Icon } from "@/ui/Icon";
import { EmptyState, ErrorState, LoadingState } from "@/ui/States";

const ADDED_LABEL = { extra_night: "Extra night", free_day: "Free day", extend_end: "Extra day at the end" } as const;

type Stop = StopDetail & { component_id: string; day: number };
type Loaded = { key: string; stops: Map<string, StopDetail>; failed: boolean };
type Phase = "loading" | "empty" | "failed" | "gone" | "ready";

// AA-1439: who confirms the plan (the agency's name on its own page; AA sells only through agencies).
function confirmerOf(agencyName: string | null): string {
  return agencyName ?? "your travel agency";
}

function readFragment(): SharedTrip {
  return typeof window === "undefined" ? { ids: [], added: [] } : decodeShare(window.location.hash);
}

/** The trip of the link: read once on the client (the server never sees the fragment), again on a hash change. */
function useSharedTrip() {
  const [shared, setShared] = useState<SharedTrip | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    const read = () => setShared(readFragment());
    const id = window.setTimeout(read, 0);
    window.addEventListener("hashchange", read);
    return () => {
      window.clearTimeout(id);
      window.removeEventListener("hashchange", read);
    };
  }, []);

  const key = shared ? `${shared.ids.join(",")}#${attempt}` : "";
  useEffect(() => {
    if (!shared || shared.ids.length === 0) return;
    let active = true;
    fetchStops(shared.ids).then(({ stops, failed }) => {
      if (active) setLoaded({ key, stops, failed });
    });
    return () => {
      active = false;
    };
  }, [shared, key]);

  // The served stops in the link's order, numbered into days like the planner (lib/itineraryOrder.ts assignDays).
  const stops = useMemo<Stop[]>(() => {
    if (!shared || !loaded || loaded.key !== key) return [];
    return assignDays(
      shared.ids
        .map((id) => loaded.stops.get(id))
        .filter((s): s is StopDetail => s !== undefined)
        .map((s) => ({ ...s, component_id: s.id })),
    );
  }, [shared, loaded, key]);

  let phase: Phase = "ready";
  if (shared?.ids.length === 0) phase = "empty";
  else if (!shared || !loaded || loaded.key !== key) phase = "loading";
  else if (stops.length === 0) phase = loaded.failed ? "failed" : "gone";
  return { shared, stops, phase, retry: () => setAttempt((n) => n + 1) };
}

/** The one next step of whoever opened the link: the trip in the planner, whose end action sends it to the agency (its
 * lead form) or, on Adventure Asia's planner, hands it to the traveller's own agency (lib/advisorDemo.ts). The CIS tenant
 * view publishes no public contact of an agency, so there is no mail or phone link to offer here. */
function NextStep({ href, agencyName }: { href: string; agencyName: string | null }) {
  return (
    <section aria-label="Next step" className="tp-no-print mt-4 rounded-card border border-k-line bg-k-card p-4">
      <ButtonLink href={href} size="lg" className="min-h-12 w-full sm:w-auto" data-testid="shared-next-step">
        <Icon name="chat" className="h-4 w-4" />
        {agencyName ? `Contact ${agencyName}` : "Send to your agency"}
      </ButtonLink>
      <p className="mt-2 text-small text-k-muted">
        {agencyName
          ? `Opens this trip in the planner, where you send it to ${agencyName} with your contact details.`
          : "Opens this trip in the planner, where you can change it and pass it to your travel agency."}
      </p>
    </section>
  );
}

/** The stops on the static map of the tour pages. The box has the map's size while the stops load and when there is no
 * map to draw (no point, or a build without the map token), so nothing under it moves. */
function TripMap({ stops, loading, title }: { stops: Stop[]; loading: boolean; title: string }) {
  const points = mapPoints(stops);
  if (staticMapUrl(points, { route: true })) {
    return <StaticMap points={points} route title={title} caption="Numbers follow the order of the trip." />;
  }
  return (
    <div data-testid="shared-map-box" className="tp-no-print overflow-hidden rounded-card border border-k-line bg-k-card shadow-e1">
      <div className={`flex aspect-[5/3] w-full items-center justify-center ${loading ? "tp-skeleton" : "bg-k-accent-tint"}`}>
        {!loading && <p className="px-4 text-center text-small text-k-muted">No map for this trip. The places are listed below.</p>}
      </div>
      <p aria-hidden className="px-4 py-2.5 text-caption">&nbsp;</p>
    </div>
  );
}

function TripTools({ stops, title }: { stops: Stop[]; title: string }) {
  const [start, setStart] = useState("");
  const startDate = parseStartDate(start);
  const none = stops.length === 0;

  const downloadIcs = () => {
    if (none || !startDate) return;
    const calDays = groupByDay(stops).map((d) => ({
      day: d.day,
      title: d.stops.map((s) => s.name).join(" · "),
      description: d.stops.map((s) => [s.name, s.destination_name].filter(Boolean).join(", ")).join("\n"),
    }));
    const blob = new Blob([tripIcs(calDays, startDate, title)], { type: "text/calendar;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "trip.ics";
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };

  return (
    <div className="tp-no-print mt-4 flex flex-wrap items-end gap-2">
      <label className="text-small text-k-body">
        <span className="block text-caption font-semibold text-k-muted">First day</span>
        <input
          type="date"
          value={start}
          onChange={(e) => setStart(e.target.value)}
          disabled={none}
          className="aa-focus mt-1 rounded-lg border border-k-line bg-k-card px-2 py-1 text-small text-k-ink"
        />
      </label>
      <Button variant="ghost" size="sm" onClick={downloadIcs} disabled={none || !startDate} data-ics="1">
        <Icon name="download" className="h-3.5 w-3.5" />
        Add to calendar (.ics)
      </Button>
      <Button variant="ghost" size="sm" onClick={() => window.print()} disabled={none}>
        <Icon name="print" className="h-3.5 w-3.5" />
        Print or save as PDF
      </Button>
    </div>
  );
}

function StopRow({ stop }: { stop: Stop }) {
  const kind = placeKind(stop);
  return (
    <li className="flex items-start gap-2">
      <span className="mt-0.5 text-k-accent-deep">
        <PlaceIcon kind={kind} size={16} title={kindLabel(kind)} />
      </span>
      <span className="min-w-0">
        <span className="block text-body font-semibold text-k-ink">{stop.name}</span>
        {stop.destination_name && (
          <span className="block text-small text-k-muted">{[stop.destination_name, stop.country].filter(Boolean).join(", ")}</span>
        )}
      </span>
    </li>
  );
}

function DayCard({ day }: { day: DayGroup<Stop> }) {
  const photo = day.stops.map((s) => s.photo_url_small).find(Boolean) ?? null;
  return (
    <li className="tp-print-day rounded-card border border-k-line bg-k-card p-4">
      <div className="flex items-start gap-4">
        <StopPhoto src={photo} kind={placeKind(day.stops[0])} />
        <div className="min-w-0 flex-1">
          <p className="text-caption font-semibold uppercase tracking-wide text-k-accent-deep">Day {day.day}</p>
          <ul className="mt-1 space-y-1.5">
            {day.stops.map((s) => (
              <StopRow key={s.id} stop={s} />
            ))}
          </ul>
        </div>
      </div>
    </li>
  );
}

function AddedDays({ shared, stops }: { shared: SharedTrip; stops: Stop[] }) {
  if (shared.added.length === 0) return null;
  // The night's place by the link's own index: a stop that is not served any more has no name to show.
  const after = (i: number | null) => (i === null ? undefined : stops.find((s) => s.id === shared.ids[i])?.name);
  return (
    <ul className="mt-3 space-y-1 rounded-card border border-dashed border-k-line p-3 text-small text-k-body">
      {shared.added.map((a, i) => {
        const place = after(a.afterIndex);
        return (
          <li key={i}>
            {ADDED_LABEL[a.kind]}
            {place ? ` after ${place}` : ""} <span className="text-k-muted">(an addition, not part of a tour)</span>
          </li>
        );
      })}
    </ul>
  );
}

function MissingNote({ missing }: { missing: number }) {
  if (missing <= 0) return null;
  return (
    <p role="status" className="mt-3 text-small text-k-muted">
      {missing === 1 ? "One place" : `${missing} places`} in this link {missing === 1 ? "is" : "are"} not offered any more
      and {missing === 1 ? "is" : "are"} left out.
    </p>
  );
}

/** The states without a trip to show; each keeps one way on. */
function NoTrip({ phase, planHref, retry }: { phase: "empty" | "failed" | "gone"; planHref: string; retry: () => void }) {
  if (phase === "failed") {
    return (
      <ErrorState title="We couldn't load this trip">
        <p>Check your connection and try again.</p>
        <Button variant="secondary" size="sm" className="mt-3" onClick={retry}>
          <Icon name="refresh" className="h-3.5 w-3.5" />
          Try again
        </Button>
      </ErrorState>
    );
  }
  const empty = phase === "empty";
  return (
    <EmptyState title={empty ? "This link has no trip in it" : "These places are not offered any more"} icon="route">
      <p>
        {empty
          ? "Ask for the link again, or plan a trip of your own."
          : "The tours in this trip are not available now. Plan a new trip to see what is."}
      </p>
      <ButtonLink href={planHref} variant="secondary" size="sm" className="mt-3">
        <Icon name="map" className="h-3.5 w-3.5" />
        Plan your own trip
      </ButtonLink>
    </EmptyState>
  );
}

export default function SharedTripView({ planHref, agencyName }: { planHref: string; agencyName: string | null }) {
  const { shared, stops, phase, retry } = useSharedTrip();

  // Printing always uses the light theme (dark text on white paper), whatever theme the viewer reads in.
  useEffect(() => printInLightTheme(window), []);

  // AA-1439: a tour counts its published days, as its card and page say (lib/tripDays.ts), like the trip panel.
  const title =
    phase === "ready" && shared
      ? tripTitle(tripDayCount(stops) + shared.added.length, stops.map((s) => s.country))
      : "Trip plan";
  const next = phase === "ready" && shared ? plannerHref(planHref, shared, (id) => stops.some((s) => s.id === id)) : planHref;

  return (
    <main className="tp-print-sheet mx-auto max-w-3xl px-4 py-6 sm:px-6 sm:py-10" data-testid="shared-trip">
      <p className="text-caption font-semibold uppercase tracking-[0.18em] text-k-accent-deep">Shared trip</p>
      {/* Room for the name before it is known: two lines on a phone. */}
      <h1 className="mt-1 min-h-[2lh] text-h1 font-semibold text-k-ink sm:min-h-[1lh]">{title}</h1>
      <p className="mt-2 text-small text-k-muted">
        A draft plan built from real tours. Places and timings are confirmed by {confirmerOf(agencyName)} before anything
        is booked.
      </p>

      {phase === "loading" || (phase === "ready" && shared) ? (
        <>
          <NextStep href={next} agencyName={agencyName} />
          <TripTools stops={stops} title={title} />
          <div className="mt-6">
            <TripMap stops={stops} loading={phase === "loading"} title={title} />
          </div>
          <div className="mt-6">
            {phase === "ready" && shared ? (
              <>
                <ol className="space-y-3" data-testid="shared-days">
                  {groupByDay(stops).map((d) => (
                    <DayCard key={d.stops[0].id} day={d} />
                  ))}
                </ol>
                <AddedDays shared={shared} stops={stops} />
                <MissingNote missing={shared.ids.length - stops.length} />
              </>
            ) : (
              <LoadingState label="Loading the trip" rows={4} />
            )}
          </div>
        </>
      ) : (
        <div className="mt-6">
          <NoTrip phase={phase as "empty" | "failed" | "gone"} planHref={planHref} retry={retry} />
        </div>
      )}
    </main>
  );
}
