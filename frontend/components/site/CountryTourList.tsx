"use client";

// AA-1342 (S300 UI audit T4, P3-T02) — every tour of a country on its page: filter chips (length, activity), a travel
// month and a sort, then a grid of 12 cards per page with a pager. The server renders the first page (featured order,
// the same first 12 as before, photos resolved on the server); filters and paging run here over the list the page
// carries (lib/countryTours.ts), so the page stays ISR and makes no extra read. "See them on the map" stays as the
// secondary way into the planner.
// Accessibility: the chips are toggle buttons (aria-pressed) in named groups, the selects have visible labels, the
// count line is a polite live region, and a page change moves the focus to the list heading.
import { useRef, useState, type ReactNode } from "react";
import TourCard from "@/components/site/TourCard";
import type { NoPhotoTone } from "@/components/site/NoPhotoTile";
import type { HeroPhoto } from "@/lib/photoResolve";
import {
  COUNTRY_TOUR_SORTS,
  MONTH_NAMES,
  NO_FILTERS,
  anyFilter,
  filterOptions,
  filterTours,
  pageCount,
  pageOf,
  showingText,
  sortTours,
  type CountryTourFilters,
  type CountryTourSort,
  type LengthBandDef,
  type ListTour,
} from "@/lib/countryTours";
import { titleCase } from "@/lib/text";
import { EmptyState, Icon } from "@/ui";

export interface CountryTourCard {
  tour: ListTour;
  showPhoto: boolean;
  tone: NoPhotoTone;
  /** The cover resolved on the server (first page only), else null (the card uses the catalog URL). */
  photo: string | null;
  heroFile: HeroPhoto | null;
}

const CHIP =
  "aa-focus inline-flex min-h-10 items-center gap-1.5 rounded-pill border px-3.5 text-small font-medium transition-colors duration-fast ease-std";
const CHIP_ON = "border-k-accent bg-k-accent text-k-on-accent";
const CHIP_OFF = "border-k-line bg-k-card text-k-ink hover:border-k-accent-border";
const SELECT =
  "aa-focus mt-1 block min-h-10 w-full rounded-tile border border-k-line bg-k-card px-3 text-small text-k-ink";

function ChipGroup({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-2">
      <span aria-hidden className="mr-1 text-caption font-semibold uppercase tracking-[0.06em] text-k-muted">
        {label}
      </span>
      {children}
    </div>
  );
}

export default function CountryTourList({
  country,
  cards,
  facets,
  titleId,
  title,
  action,
  lengthBands,
}: {
  country: string;
  cards: CountryTourCard[];
  /** False when the destination answer has no filter facts (an older browse Lambda): no chips, list and paging only. */
  facets: boolean;
  titleId: string;
  title: string;
  action?: ReactNode;
  /** The length filter's bands (a merchandising choice); unset = lib/countryTours.ts LENGTH_BANDS, the code default
   * until an admin setting serves them (filterOptions / filterTours default it). */
  lengthBands?: readonly LengthBandDef[];
}) {
  const [filters, setFilters] = useState<CountryTourFilters>(NO_FILTERS);
  const [page, setPage] = useState(1);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const byId = new Map(cards.map((c) => [c.tour.source_id, c]));
  const all = cards.map((c) => c.tour);
  const options = filterOptions(all, lengthBands);
  const matching = sortTours(filterTours(all, filters, lengthBands), filters.sort);
  const pages = pageCount(matching.length);
  const current = Math.min(page, pages);
  const shown = pageOf(matching, current);

  const update = (patch: Partial<CountryTourFilters>) => {
    setFilters({ ...filters, ...patch });
    setPage(1);
  };
  const goTo = (p: number) => {
    setPage(p);
    // The list starts again at its heading: the focus moves there (screen readers read the new page from the top).
    headingRef.current?.focus({ preventScroll: true });
    headingRef.current?.scrollIntoView({ block: "start" });
  };

  return (
    <div data-testid="country-tour-list">
      <div className="relative flex flex-col items-center text-center md:block">
        <h2 id={titleId} ref={headingRef} tabIndex={-1} className="font-script text-script text-k-ink focus:outline-none">
          {title}
        </h2>
        <p className="mx-auto mt-3 max-w-[56ch] text-lead text-k-muted">
          {all.length} {all.length === 1 ? "tour" : "tours"} in {country}. Open one and change it day by day.
        </p>
        <span aria-hidden className="mx-auto mt-4 block h-0.5 w-10 rounded-pill bg-k-accent" />
        {action && (
          <div className="mt-4 flex items-center justify-center gap-2 md:absolute md:bottom-0 md:right-0 md:mt-0">{action}</div>
        )}
      </div>

      {facets && (
        <div className="mt-8 space-y-3 rounded-panel border border-k-line bg-k-bg p-4 md:p-5" data-testid="tour-filters">
          {options.lengths.length > 1 && (
            <ChipGroup label="Length">
              {options.lengths.map((b) => (
                <button key={b.key} type="button" aria-pressed={filters.length === b.key}
                  onClick={() => update({ length: filters.length === b.key ? null : b.key })}
                  className={`${CHIP} ${filters.length === b.key ? CHIP_ON : CHIP_OFF}`}>
                  {b.label} <span className="text-caption opacity-80">({b.count})</span>
                </button>
              ))}
            </ChipGroup>
          )}
          {options.activities.length > 1 && (
            <ChipGroup label="Activity">
              {options.activities.map((a) => (
                <button key={a.key} type="button" aria-pressed={filters.activity === a.key}
                  onClick={() => update({ activity: filters.activity === a.key ? null : a.key })}
                  className={`${CHIP} ${filters.activity === a.key ? CHIP_ON : CHIP_OFF}`}>
                  {titleCase(a.key)} <span className="text-caption opacity-80">({a.count})</span>
                </button>
              ))}
            </ChipGroup>
          )}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,240px)_minmax(0,240px)_1fr] lg:items-end">
            <label className="block text-caption font-semibold uppercase tracking-[0.06em] text-k-muted">
              Travel month
              <select value={filters.month ?? ""} data-testid="tour-filter-month"
                onChange={(e) => update({ month: e.target.value ? Number(e.target.value) : null })}
                className={`${SELECT} normal-case tracking-normal`}>
                <option value="">Any month</option>
                {MONTH_NAMES.map((m, i) => (
                  <option key={m} value={i + 1}>{m}</option>
                ))}
              </select>
            </label>
            <label className="block text-caption font-semibold uppercase tracking-[0.06em] text-k-muted">
              Sort by
              <select value={filters.sort} data-testid="tour-sort"
                onChange={(e) => update({ sort: e.target.value as CountryTourSort })}
                className={`${SELECT} normal-case tracking-normal`}>
                {COUNTRY_TOUR_SORTS.map((s) => (
                  <option key={s.key} value={s.key}>{s.label}</option>
                ))}
              </select>
            </label>
            {anyFilter(filters) && (
              <button type="button" onClick={() => update({ length: null, activity: null, month: null })}
                className="aa-focus inline-flex min-h-10 items-center gap-1.5 justify-self-start rounded-pill px-2 text-small font-semibold text-k-accent-deep underline-offset-2 hover:underline lg:justify-self-end">
                <Icon name="close" className="h-4 w-4" /> Clear filters
              </button>
            )}
          </div>
        </div>
      )}

      <p role="status" aria-live="polite" className="mt-6 text-small text-k-muted" data-testid="tour-count">
        {showingText(matching.length, current)}
      </p>

      {matching.length === 0 ? (
        <div className="mt-4">
          <EmptyState title="No tours match these filters">
            Try another month or length, or clear the filters to see every tour in {country}.
          </EmptyState>
        </div>
      ) : (
        <ul className="mt-4 grid gap-4 md:grid-cols-2 md:gap-6 lg:grid-cols-3" aria-label={`Tours in ${country}`}>
          {shown.map((t) => {
            const c = byId.get(t.source_id);
            return (
              <li key={t.source_id} className="min-w-0">
                <TourCard tour={t} eager={false} showPhoto={c?.showPhoto ?? true} noPhotoTone={c?.tone ?? "band"}
                  photo={c?.photo ?? null} heroFile={c?.heroFile ?? null} />
              </li>
            );
          })}
        </ul>
      )}

      {pages > 1 && (
        <nav aria-label={`Pages of tours in ${country}`} className="mt-8 flex flex-wrap items-center justify-center gap-2" data-testid="tour-pager">
          <button type="button" onClick={() => goTo(current - 1)} disabled={current === 1}
            className={`${CHIP} ${CHIP_OFF} disabled:cursor-not-allowed disabled:opacity-50`}>
            <Icon name="chevron-left" className="h-4 w-4" /> Previous
          </button>
          {Array.from({ length: pages }, (_, i) => i + 1).map((p) => (
            <button key={p} type="button" onClick={() => goTo(p)} aria-current={p === current ? "page" : undefined}
              aria-label={`Page ${p}`} className={`${CHIP} min-w-10 justify-center ${p === current ? CHIP_ON : CHIP_OFF}`}>
              {p}
            </button>
          ))}
          <button type="button" onClick={() => goTo(current + 1)} disabled={current === pages}
            className={`${CHIP} ${CHIP_OFF} disabled:cursor-not-allowed disabled:opacity-50`}>
            Next <Icon name="chevron-right" className="h-4 w-4" />
          </button>
        </nav>
      )}
    </div>
  );
}
