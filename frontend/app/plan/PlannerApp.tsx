"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import dynamic from "next/dynamic";
import AgencyStart from "@/components/AgencyStart";
import type { AgencyLogoImage } from "@/components/AgencyMark";
import Header, { type HeaderAgency } from "@/components/Header";
import FilterChips from "@/components/FilterChips";
import TripPanel from "@/components/TripPanel";
import TourListPane from "@/components/TourListPane";
import PlanPrefill from "@/components/PlanPrefill";
import SharedPrefill from "@/components/SharedPrefill";
import { initialMobileView, showTripAfterPrefill, type MobileView } from "@/lib/plannerMobileView";
import GuestResetNotice from "@/components/GuestResetNotice";
import { TripProvider, useTrip, type PlanIntent } from "@/lib/useTrip";
import { setPlannerTenant, type PlannerAgency } from "@/lib/plannerTenant";
import { BrandProvider } from "@/components/BrandContext";
import { isAgencyPlanner } from "@/lib/leadForm";
import { reloadIntoPlannerDocument } from "@/lib/plannerNav";
import { whenIdle } from "@/lib/idle";
import { markOpenTrip, openTripMark, type AgencyStartData } from "@/lib/agencyStart";
import { Icon } from "@/ui/Icon";
import { LoadingState } from "@/ui/States";
import { PlannerLangProvider, usePlannerT } from "@/components/PlannerLang";
import { PLANNER, type Lang } from "@/lib/planner.messages";

// AA-1041 (first-load performance, S277 Lighthouse check): the map and the Mapbox library (about 1.4 MB of script, the
// bulk of the planner's first load) are their own chunk, asked for once the planner has hydrated, painted and gone idle
// (`whenIdle`, lib/idle.ts). Before, the page could not hydrate (search box, route finder, trip panel) until Mapbox was
// downloaded and evaluated, and its evaluation, the hydration and the map's construction could land in one long
// main-thread task. The map area keeps its place with a neutral box until the map draws (absolute, so nothing moves).
function MapPending() {
  return <div aria-hidden data-testid="map-loading" className="absolute inset-0 bg-k-neutral-bg" />;
}
const MapView = dynamic(() => import("@/components/MapView"), { ssr: false, loading: MapPending });

// AA-1041: the planning chat is fetched and mounted the first time its tab (or the phone's Chat view) opens, then
// stays mounted so the conversation survives a tab switch. Nothing of it runs on the planner's first load.
function ChatPending() {
  const t = usePlannerT(PLANNER);
  return (
    <div className="p-4">
      <LoadingState label={t("loadingChat")} rows={2} compact />
    </div>
  );
}
const PlanChat = dynamic(() => import("@/components/PlanChat"), { ssr: false, loading: ChatPending });

// Below this width we stack map/trip and toggle between them, so neither
// gets squeezed on a phone. Above it, the classic side-by-side layout.
const MOBILE_BREAKPOINT = 768;

// AA-812: Map | List switch over the map area. The map stays mounted under the list (Mapbox keeps
// its canvas), the list is an overlay.
// AA-1130 (S283 audit T1): where the map is narrow (a phone, and the side-by-side layout up to xl, where the map is the
// viewport less the 25rem trip panel) the switch sits above the Geoapify / OpenStreetMap attribution
// (GeocodeAttribution, bottom-8 left-2), which the OSM licence requires to stay readable; from xl it is clear of it.
const PANE_TOGGLE_BOTTOM = "bottom-16 xl:bottom-4";

function PaneToggle({ pane, setPane }: { pane: "map" | "list"; setPane: (p: "map" | "list") => void }) {
  const t = usePlannerT(PLANNER);
  const btn = (p: "map" | "list", label: string) => (
    <button
      onClick={() => setPane(p)}
      aria-pressed={pane === p}
      className={`aa-focus whitespace-nowrap px-3.5 py-1.5 text-xs font-semibold transition ${
        pane === p ? "bg-k-ink text-k-bg" : "text-k-ink hover:bg-k-accent-tint"
      }`}
    >
      {label}
    </button>
  );
  return (
    <div
      data-testid="pane-toggle"
      className={`absolute ${PANE_TOGGLE_BOTTOM} left-1/2 z-20 flex -translate-x-1/2 overflow-hidden rounded-full border border-k-line bg-k-card shadow-aa`}
    >
      {btn("map", t("map"))}
      {btn("list", t("tourList"))}
    </div>
  );
}

// AA-1041 slice 2: the desktop side panel holds the trip and the planning chat as two tabs. Both stay mounted (the
// chat keeps its conversation while the traveller looks at the trip); the hidden one is `hidden`.
type SideTab = "trip" | "chat";

function SideTabs({ tab, setTab }: { tab: SideTab; setTab: (t: SideTab) => void }) {
  const tr = usePlannerT(PLANNER);
  const btn = (t: SideTab, label: string, icon: string) => (
    <button
      type="button"
      role="tab"
      id={`side-tab-${t}`}
      aria-selected={tab === t}
      aria-controls={`side-panel-${t}`}
      onClick={() => setTab(t)}
      className={`aa-focus flex flex-1 items-center justify-center gap-1.5 py-2.5 text-xs font-semibold transition ${
        tab === t ? "border-b-2 border-k-accent text-k-ink" : "border-b-2 border-transparent text-k-muted hover:text-k-ink"
      }`}
    >
      <Icon name={icon} className="h-4 w-4" />
      {label}
    </button>
  );
  return (
    <div role="tablist" aria-label={tr("tripPanel")} className="flex border-b border-k-line bg-k-card">
      {btn("trip", tr("yourTrip"), "route")}
      {btn("chat", tr("planWithChat"), "chat")}
    </div>
  );
}

// The desktop side panel. AA-1186: with the planning chat off for this planner it is the trip alone, with no tab list.
function SidePanel({ planChat, tab, setTab, chatOpened }: {
  planChat: boolean;
  tab: SideTab;
  setTab: (t: SideTab) => void;
  chatOpened: boolean;
}) {
  if (!planChat) {
    return (
      <div id="side-panel-trip" style={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
        <TripPanel />
      </div>
    );
  }
  return (
    <>
      <SideTabs tab={tab} setTab={setTab} />
      <div id="side-panel-trip" role="tabpanel" aria-labelledby="side-tab-trip" hidden={tab !== "trip"}
        style={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
        <TripPanel />
      </div>
      <div id="side-panel-chat" role="tabpanel" aria-labelledby="side-tab-chat" hidden={tab !== "chat"}
        style={{ flex: 1, minHeight: 0 }}>
        {chatOpened && <PlanChat />}
      </div>
    </>
  );
}

// AA-1041 slice 2: the planning chat, its own view on a phone (mounted, so the conversation stays).
function MobileChatView({ shown, chatOpened }: { shown: boolean; chatOpened: boolean }) {
  const t = usePlannerT(PLANNER);
  return (
    <section
      aria-label={t("planWithChat")}
      style={{
        position: "absolute",
        inset: 0,
        visibility: shown ? "visible" : "hidden",
      }}
    >
      {chatOpened && <PlanChat />}
    </section>
  );
}

// The phone's third bottom button.
function MobileChatTab({ mobileView, onOpen }: { mobileView: MobileView | "chat"; onOpen: () => void }) {
  const t = usePlannerT(PLANNER);
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-pressed={mobileView === "chat"}
      data-testid="mobile-chat-tab"
      className={`aa-focus flex-1 py-3 text-sm font-semibold transition ${
        mobileView === "chat"
          ? "bg-k-accent-tint text-k-accent-deep"
          : "text-k-muted"
      }`}
    >
      <Icon name="chat" className="mr-1 inline h-4 w-4 align-[-3px]" />
      {t("chat")}
    </button>
  );
}

function Layout({ intent, agency, planChat }: {
  intent: PlanIntent;
  agency: HeaderAgency | null;
  /** AA-1186: whether this planner offers the planning chat, as the server says (no tab, view or button without it). */
  planChat: boolean;
}) {
  const { itinerary } = useTrip();
  const t = usePlannerT(PLANNER);
  const [isMobile, setIsMobile] = useState(false);
  const [mobileView, setMobileView] = useState<MobileView | "chat">(() => initialMobileView(intent));
  const [sideTab, setSideTab] = useState<SideTab>("trip");
  // AA-1041: the chat panel mounts on its first opening and stays mounted after (see PlanChat above).
  const [chatOpened, setChatOpened] = useState(false);
  const showSideTab = (t: SideTab) => {
    if (t === "chat") setChatOpened(true);
    setSideTab(t);
  };
  const showMobileView = (v: "map" | "trip" | "chat") => {
    if (v === "chat") setChatOpened(true);
    setMobileView(v);
  };
  const [pane, setPane] = useState<"map" | "list">("map");
  // AA-1041: the map is mounted (and its chunk fetched) after the first paint, when the main thread is idle.
  const [mapWanted, setMapWanted] = useState(false);
  useEffect(() => whenIdle(() => setMapWanted(true)), []);
  // From a tour page (AA-1264: "Customise this trip" too): the phone opens on the map, where the tour prompt shows;
  // once its route is pinned, show the trip (lib/plannerMobileView.ts).
  const onPrefilled = () => {
    if (showTripAfterPrefill(intent)) setMobileView("trip");
  };
  const mapArea = (
    <>
      <FilterChips />
      {mapWanted ? <MapView /> : <MapPending />}
      {pane === "list" && <TourListPane />}
      <PaneToggle pane={pane} setPane={setPane} />
      <PlanPrefill onApplied={onPrefilled} />
      {intent.shared && <SharedPrefill onApplied={onPrefilled} />}
    </>
  );

  useEffect(() => {
    const mq = window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT - 1}px)`);
    const onChange = () => setIsMobile(mq.matches);
    onChange();
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // Desktop: side-by-side. The map's absolute container needs a sized,
  // positioned ancestor (load-bearing inline styles for Mapbox sizing).
  if (!isMobile) {
    return (
      <div style={{ display: "flex", flexDirection: "column", height: "100vh", width: "100vw" }}>
        {/* AA-1199 (S300 audit F13 / Q6): a skip link past the agency bar, and the page's one h1 (visually hidden). */}
        <a href="#planner-main" className="tp-skip">{t("skipToPlanner")}</a>
        <Header agency={agency} />
        <main id="planner-main" tabIndex={-1} className="overflow-hidden" style={{ display: "flex", flex: 1, minHeight: 0 }}>
          <h1 className="sr-only">{t("tripPlanner")}</h1>
          <section style={{ position: "relative", flex: 1, height: "100%" }}>
            {mapArea}
          </section>
          <aside
            className="border-l border-k-line bg-k-bg"
            style={{ height: "100%", width: "25rem", flexShrink: 0, display: "flex", flexDirection: "column" }}
          >
            <SidePanel planChat={planChat} tab={sideTab} setTab={showSideTab} chatOpened={chatOpened} />
          </aside>
        </main>
      </div>
    );
  }

  // Mobile: one pane at a time with a bottom toggle. Both panes stay mounted
  // (map hidden with visibility, not unmounted) so Mapbox keeps its canvas.
  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100vh", width: "100vw" }}>
      {/* AA-1199 (S300 audit F13 / Q6): a skip link past the agency bar, and the page's one h1 (visually hidden). */}
      <a href="#planner-main" className="tp-skip">{t("skipToPlanner")}</a>
      <Header agency={agency} />
      <main id="planner-main" tabIndex={-1} className="overflow-hidden" style={{ position: "relative", flex: 1, minHeight: 0 }}>
        <h1 className="sr-only">{t("tripPlanner")}</h1>
        <section
          style={{
            position: "absolute",
            inset: 0,
            visibility: mobileView === "map" ? "visible" : "hidden",
          }}
        >
          {mapArea}
        </section>
        <aside
          className="bg-k-bg"
          style={{
            position: "absolute",
            inset: 0,
            overflowY: "auto",
            visibility: mobileView === "trip" ? "visible" : "hidden",
          }}
        >
          {/* AA-1041: "Show on map" on a phone switches to the map, where the stop is highlighted. */}
          <TripPanel onShowOnMap={() => setMobileView("map")} />
        </aside>
        {planChat && <MobileChatView shown={mobileView === "chat"} chatOpened={chatOpened} />}
      </main>

      {/* Bottom toggle. AA-1264 (S300 audit T6): each button says which view is showing (aria-pressed). */}
      <nav aria-label={t("plannerViews")} className="flex border-t border-k-line bg-k-card">
        <button
          type="button"
          onClick={() => setMobileView("map")}
          aria-pressed={mobileView === "map"}
          data-testid="mobile-map-tab"
          className={`aa-focus flex-1 py-3 text-sm font-semibold transition ${
            mobileView === "map"
              ? "bg-k-accent-tint text-k-accent-deep"
              : "text-k-muted"
          }`}
        >
          <Icon name="map" className="mr-1 inline h-4 w-4 align-[-3px]" />
          {t("explore")}
        </button>
        <button
          type="button"
          onClick={() => setMobileView("trip")}
          aria-pressed={mobileView === "trip"}
          data-testid="mobile-trip-tab"
          className={`aa-focus relative flex-1 py-3 text-sm font-semibold transition ${
            mobileView === "trip"
              ? "bg-k-accent-tint text-k-accent-deep"
              : "text-k-muted"
          }`}
        >
          <Icon name="route" className="mr-1 inline h-4 w-4 align-[-3px]" />
          {t("yourTripShort")}
          {itinerary.length > 0 && (
            <span className="ml-1.5 rounded-full bg-k-ink px-1.5 py-0.5 text-[10px] font-bold text-k-bg">
              {new Set(itinerary.map((d) => d.day)).size}
            </span>
          )}
        </button>
        {planChat && <MobileChatTab mobileView={mobileView} onOpen={() => showMobileView("chat")} />}
      </nav>
    </div>
  );
}

/** AA-1343: the start page of an agency's planner: its data (lib/agencyStart.ts agencyOpening) and its mark. */
export type PlannerStart = { data: AgencyStartData; icon: string; logo: AgencyLogoImage | null; intro: string | null };

const neverChanges = () => () => undefined;

/** True while the agency's planner has a trip open; the browser keeps its mark for the next visit. null = not known yet. */
function useOpenTrip(agencySlug: string | null, noTours: boolean): boolean | null {
  const { ready, loadFailed, tripId, itinerary, customDays, unavailableStops } = useTrip();
  const marked = useSyncExternalStore(
    neverChanges,
    () => agencySlug !== null && openTripMark(agencySlug) === tripId,
    () => false,
  );
  // A free day alone is a request sent to an agency without tours (AgencyStart NoTours): its page takes another one.
  const stops = itinerary.length + unavailableStops.length + (noTours ? 0 : customDays.length);
  useEffect(() => {
    if (agencySlug && ready && !loadFailed) markOpenTrip(agencySlug, stops > 0 ? tripId : null);
  }, [agencySlug, ready, loadFailed, stops, tripId]);
  if (marked) return true;
  return ready ? stops > 0 : null;
}

// AA-1343: an agency's planner opens on the agency (components/AgencyStart.tsx) while no trip is open. The saved trip
// is known at once from the browser's mark, else when it has been read; that is decided once, so a trip begun or
// emptied later never swaps the page under the traveller. "Start from the map" opens the planner in place.
function StartPage({ start, agency, onPlanner }: { start: PlannerStart; agency: HeaderAgency; onPlanner: () => void }) {
  const open = useOpenTrip(agency.slug, start.data.list?.total === 0);
  const decided = useRef(false);
  const missing = start.data.missingCountry !== null;
  useLayoutEffect(() => {
    if (decided.current || open === null) return;
    decided.current = true;
    // A link to a country the agency does not sell keeps its page, which says so.
    if (open && !missing) onPlanner();
  }, [open, missing, onPlanner]);
  const openMap = () => {
    window.history.replaceState(window.history.state, "", `${window.location.pathname}?view=map`);
    onPlanner();
    requestAnimationFrame(() => {
      window.scrollTo(0, 0);
      document.getElementById("planner-main")?.focus();
    });
  };
  return <AgencyStart agency={agency} {...start} onMap={openMap} />;
}

function PlannerView({ agencySlug, ...layout }: { agencySlug: string | null } & Parameters<typeof Layout>[0]) {
  useOpenTrip(agencySlug, false);
  return <Layout {...layout} />;
}

function StartOrPlanner({ start, agencySlug, ...layout }: { start?: PlannerStart | null } & Parameters<typeof PlannerView>[0]) {
  const [view, setView] = useState<"start" | "planner">(start && agencySlug ? "start" : "planner");
  const toPlanner = useCallback(() => setView("planner"), []);
  if (view === "start" && start && layout.agency) {
    return <StartPage start={start} agency={layout.agency} onPlanner={toPlanner} />;
  }
  return <PlannerView agencySlug={agencySlug} {...layout} />;
}

// The agency bar of a /{slug} planner, and the agency whose words and legal pages it shows (AA-1115,
// components/BrandContext.tsx): an agency's planner only; AA's own planner and the AA-hosted demo tenant keep
// Adventure Asia's (the demo tenant still has the agency bar with its own trading name, AA-1094).
function plannerBrand(tenantSlug: string | null, agencyName: string | null) {
  const headerAgency = tenantSlug && agencyName ? { slug: tenantSlug, name: agencyName } : null;
  const brandSlug = headerAgency && isAgencyPlanner(tenantSlug) ? tenantSlug : null;
  return { headerAgency, brandSlug };
}

export default function PlannerApp({
  intent,
  planChat,
  tenantSlug = null,
  agency = null,
  lang = "en",
  start,
}: {
  intent: PlanIntent;
  /** AA-1186: the planning chat is on for this planner (GET /browse/tenant/{slug} or /browse/planner-settings). */
  planChat: boolean;
  tenantSlug?: string | null;
  agency?: PlannerAgency | null;
  /** AA-1160: the agency's locale on /{slug}/plan; English on the bare /plan. */
  lang?: Lang;
  /** AA-1343: an agency's start page, shown while no trip is open; null = open the planner itself. */
  start?: PlannerStart | null;
}) {
  // AA-1038 R5 slice 2: a /{slug}/plan page names its tenant before the trip state loads (the ids key and the
  // x-tp-tenant-slug header of every /api/trip call, lib/plannerTenant.ts). The bare /plan passes none. Set during
  // render on purpose: TripProvider's lazy state init (below) reads the ids key in this same render.
  setPlannerTenant(tenantSlug, agency);
  // AA-1038 R5 hosting: the web ACL hands the browser its AWS WAF token on a document load of a planner page. Every
  // in-site link into the planner is a full page load (ui/SiteLink.tsx); this catches any other client-side way in
  // (a redirect, back / forward) with one reload into a planner document (lib/plannerNav.ts).
  useEffect(() => {
    reloadIntoPlannerDocument();
  }, []);
  // AA-1094 (S278 audit M21): the tenant is this page's only. Leaving the planner without a document load (back /
  // forward to an AA page) must not keep the agency's slug for AA's pages (their account link, their /api/trip calls).
  // Set again in the effect too, so a development double mount does not leave it cleared.
  const agencyName = agency?.name ?? null;
  const agencyBadge = agency?.brandingBadge ?? false;
  useEffect(() => {
    setPlannerTenant(tenantSlug, agencyName === null ? null : { name: agencyName, brandingBadge: agencyBadge });
    return () => setPlannerTenant(null);
  }, [tenantSlug, agencyName, agencyBadge]);
  const { headerAgency, brandSlug } = plannerBrand(tenantSlug, agencyName);
  // AA-837: the planner follows the site theme (ui/core/tokens.css). Its surfaces and form controls use
  // the k-* tokens, so browser-styled controls (country select, days input) stay readable in dark.
  // The Mapbox basemap stays the light outdoors style in both themes (map imagery, not UI text).
  return (
    <PlannerLangProvider lang={lang}>
      <BrandProvider agency={brandSlug ? agencyName : null} agencySlug={brandSlug} lang={lang}>
        <TripProvider initialIntent={intent}>
          <StartOrPlanner start={start} agencySlug={brandSlug} agency={headerAgency} intent={intent}
            planChat={planChat} />
          <GuestResetNotice />
        </TripProvider>
      </BrandProvider>
    </PlannerLangProvider>
  );
}
