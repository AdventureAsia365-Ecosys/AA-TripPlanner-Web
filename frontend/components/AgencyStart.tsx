"use client";

// AA-1343 (S300 UI audit X-3 / C1, P3-T03) — the first screen of an agency's planner (/{slug}/plan) while no trip is
// open: the agency's bar, name and mark, and its own published tours as cards, drawn on the server so the first card
// needs no request of the browser (and no map: Mapbox loads only once the planner opens). A card opens the tour in the
// planner (the address its tour page uses); "Start from the map" opens the map. An agency with no tour gets the
// request form instead. Nothing here names Adventure Asia or a supplier; the agency's own "from" prices are read after
// the cards show, never cached (lib/dayAddons.ts agencyPricesOf), in a place kept free so nothing moves.
// AA-1486: the agency's own logo (components/AgencyMark.tsx) and introduction show here when it has them; without them
// its mark is the one of its tab icon and the lead line is ours. The introduction is plain text, never HTML.
import { useEffect, useRef, useState, type MouseEvent } from "react";
import AgencyMark, { type AgencyLogoImage } from "@/components/AgencyMark";
import Header, { type HeaderAgency } from "@/components/Header";
import LeadForm from "@/components/LeadForm";
import { usePlannerLang, usePlannerT } from "@/components/PlannerLang";
import { fetchCatalogTours } from "@/lib/api";
import { sendRequest, type AgencyStartData } from "@/lib/agencyStart";
import type { TourCard } from "@/lib/catalogTypes";
import { agencyPricesOf, priceText, type DayAddonPrice } from "@/lib/dayAddons";
import type { LeadBody } from "@/lib/leadForm";
import { PLANNER, START, TOURS, formatDaysIn } from "@/lib/planner.messages";
import { tenantRequestHeaders } from "@/lib/plannerTenant";
import { TOUR_PAGE_SIZE, tenantPlanHref } from "@/lib/tenantTours";
import { coverAlt } from "@/lib/text";
import { useTrip } from "@/lib/useTrip";
import { Button, ButtonLink } from "@/ui/Button";
import { Icon } from "@/ui/Icon";
import { EmptyState, ErrorState } from "@/ui/States";

const NO_PRICES: ReadonlyMap<string, DayAddonPrice> = new Map();

/** The agency's own "from" prices of these tours, read once they are on the page; none until then, and on a failure. */
function useAgencyPrices(slug: string, tours: readonly TourCard[]): ReadonlyMap<string, DayAddonPrice> {
  const ids = tours.map((t) => t.source_id).join(",");
  const [read, setRead] = useState(NO_PRICES);
  useEffect(() => {
    if (!ids) return;
    let live = true;
    fetch(`/api/trip/agency-price?${new URLSearchParams({ source_ids: ids })}`, {
      cache: "no-store",
      headers: tenantRequestHeaders(slug),
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((body) => live && setRead(agencyPricesOf(body)))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [slug, ids]);
  return read;
}

function StartCard({ slug, tour, price, eager }: {
  slug: string;
  tour: TourCard;
  price: DayAddonPrice | undefined;
  eager: boolean;
}) {
  const t = usePlannerT(START);
  const lang = usePlannerLang();
  const days = tour.duration_days ? formatDaysIn(tour.duration_days, lang) : tour.duration_raw;
  return (
    <li className="flex flex-col overflow-hidden rounded-card border border-k-line bg-k-card shadow-e1" data-testid="start-tour">
      {/* A document load (no client navigation): the planner gets its WAF token on one (lib/plannerNav.ts). */}
      <a href={tenantPlanHref(slug, tour)} className="aa-focus group block flex-1">
        <span className="block aspect-[16/9] overflow-hidden bg-k-accent-tint">
          {tour.cover_url_small ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={tour.cover_url_small}
              alt={tour.cover_source === "tour" ? "" : coverAlt(tour)}
              width={600}
              height={338}
              loading={eager ? "eager" : "lazy"}
              fetchPriority={eager ? "high" : undefined}
              decoding="async"
              className="h-full w-full object-cover"
            />
          ) : (
            <span aria-hidden className="flex h-full w-full items-center justify-center text-k-accent-deep">
              <Icon name="route" className="h-8 w-8" />
            </span>
          )}
        </span>
        <span className="block px-4 pt-3">
          <span className="block text-caption text-k-accent-deep">{[days, tour.country].filter(Boolean).join(" · ")}</span>
          <span className="mt-1 line-clamp-2 text-body font-semibold text-k-ink">{tour.title}</span>
          <span className="mt-1 flex items-center gap-1 text-small font-semibold text-k-accent-deep group-hover:underline">
            {t("planThis")} <span aria-hidden>→</span>
          </span>
        </span>
      </a>
      <div className="flex min-h-10 items-center justify-between gap-3 px-4 pb-3 pt-1 text-small">
        <span className="text-k-ink" data-testid="start-price">
          {price && t("from", priceText(price, lang === "vi" ? "vi-VN" : "en-US"))}
        </span>
        <a href={`/${slug}/tours/${tour.slug}`} aria-label={t("detailsOf", tour.title)}
          className="aa-focus shrink-0 py-1 text-k-muted underline underline-offset-2 hover:text-k-ink">
          {t("details")}
        </a>
      </div>
    </li>
  );
}

function CardPage({ agency, tours, first }: { agency: HeaderAgency; tours: readonly TourCard[]; first: boolean }) {
  const t = usePlannerT(START);
  const prices = useAgencyPrices(agency.slug, tours);
  return (
    <>
      <ul className="mt-4 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        {tours.map((tour, i) => (
          <StartCard key={tour.tour_id} slug={agency.slug} tour={tour} price={prices.get(tour.source_id)} eager={first && i === 0} />
        ))}
      </ul>
      {prices.size > 0 && <p className="mt-3 text-caption text-k-muted">{t("priceNote", agency.name)}</p>}
    </>
  );
}

function Tours({ agency, first, total }: { agency: HeaderAgency; first: readonly TourCard[]; total: number }) {
  const t = usePlannerT(START);
  const tt = usePlannerT(TOURS);
  const [more, setMore] = useState<TourCard[][]>([]);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");
  const pages = [first, ...more];
  const shown = pages.reduce((n, p) => n + p.length, 0);
  const showMore = async () => {
    setState("loading");
    const r = await fetchCatalogTours({ limit: TOUR_PAGE_SIZE, offset: shown });
    if (r && r.tours.length > 0) setMore([...more, r.tours]);
    setState(r ? "idle" : "error");
  };
  return (
    <section aria-labelledby="start-tours">
      <h2 id="start-tours" className="text-h3 text-k-ink">
        {t("tours")} <span className="font-normal text-k-muted">({total})</span>
      </h2>
      {pages.map((p, i) => (
        <CardPage key={p[0]?.tour_id ?? i} agency={agency} tours={p} first={i === 0} />
      ))}
      {shown < total && (
        <div className="mt-6 text-center">
          <Button variant="secondary" onClick={showMore} disabled={state === "loading"}>
            {state === "loading" ? tt("loadingMore") : tt("showMore", shown, total)}
          </Button>
          {state === "error" && <p role="status" className="mt-2 text-small text-k-muted">{tt("moreError")}</p>}
        </div>
      )}
    </section>
  );
}

// An agency with no tour here: the request form of its planner. A request needs a trip (assembly `empty_trip`), so each
// new one gets a free day of its own (lib/agencyStart.ts sendRequest); the traveller's own words go in the message.
// After a reload the form is back, for another request.
function NoTours({ agency }: { agency: HeaderAgency }) {
  const t = usePlannerT(START);
  const { ready, customDays, addDay, removeDay, sendLead } = useTrip();
  const [done, setDone] = useState<string | null>(null);
  const tried = useRef<string | null>(null);
  const send = async (lead: LeadBody) => {
    const r = await sendRequest({ customDays, addDay, removeDay, sendLead }, lead, tried.current);
    tried.current = r.tried;
    return r.answer ?? { status: 0, body: {} };
  };
  return (
    <div className="mx-auto max-w-xl" data-testid="start-empty">
      <EmptyState title={t("emptyTitle", agency.name)}>{t("emptyBody")}</EmptyState>
      <div className="mt-5 rounded-card border border-k-line bg-k-card p-5">
        {done ? (
          <p role="status" className="text-body text-k-ink">{done}</p>
        ) : (
          <fieldset disabled={!ready} className="min-w-0">
            <LeadForm agency={agency.name} onSend={send} onDone={setDone} />
          </fieldset>
        )}
      </div>
    </div>
  );
}

export default function AgencyStart({ agency, icon, logo, intro, data, onMap }: {
  agency: HeaderAgency;
  /** The agency's mark as an image address (lib/agencyIcon.ts). */
  icon: string;
  /** The agency's own logo and introduction (AA-1486); null = it has none. */
  logo: AgencyLogoImage | null;
  intro: string | null;
  data: AgencyStartData;
  onMap: () => void;
}) {
  const t = usePlannerT(START);
  const tp = usePlannerT(PLANNER);
  const tt = usePlannerT(TOURS);
  const { list, missingCountry } = data;
  const empty = list?.total === 0;
  const openMap = (e: MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    onMap();
  };
  return (
    <div className="min-h-screen bg-k-bg" data-testid="agency-start">
      <a href="#planner-main" className="tp-skip">{tp("skipToPlanner")}</a>
      <Header agency={agency} />
      <main id="planner-main" tabIndex={-1} className="mx-auto max-w-page px-gutter pb-12 pt-6 md:pt-8">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className={logo ? "flex min-w-0 flex-col items-start gap-4 sm:flex-row sm:items-center" : "flex min-w-0 items-center gap-4"}>
            <AgencyMark logo={logo} icon={icon} />
            <div className="min-w-0">
              <h1 className="break-words text-h2 text-k-ink">{agency.name}</h1>
              {intro ? (
                <p className="mt-1 max-w-2xl break-words text-small text-k-muted" data-testid="agency-intro">{intro}</p>
              ) : (
                !empty && <p className="mt-1 text-small text-k-muted">{t("lead")}</p>
              )}
            </div>
          </div>
          {!empty && (
            <ButtonLink href={`/${agency.slug}/plan?view=map`} variant="secondary" onClick={openMap} data-testid="start-from-map">
              <Icon name="map" className="h-4 w-4" /> {t("fromMap")}
            </ButtonLink>
          )}
        </div>
        {missingCountry && (
          <p role="status" className="mt-5 rounded-card border border-k-accent-border bg-k-accent-tint px-4 py-3 text-small text-k-ink"
            data-testid="start-no-country">
            {t("noCountry", agency.name, missingCountry)}
          </p>
        )}
        <div className="mt-6">
          {!list ? (
            <ErrorState title={t("errorTitle")}>
              <ButtonLink href={`/${agency.slug}/plan`} variant="secondary" size="sm" className="mt-3">
                <Icon name="refresh" className="h-3.5 w-3.5" /> {tt("tryAgain")}
              </ButtonLink>
            </ErrorState>
          ) : empty ? (
            <NoTours agency={agency} />
          ) : (
            <Tours agency={agency} first={list.tours} total={list.total} />
          )}
        </div>
      </main>
    </div>
  );
}
