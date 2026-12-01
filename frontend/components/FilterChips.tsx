"use client";

import { aiNotice } from "@/lib/aiNotices";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTrip } from "@/lib/useTrip";
import {
  ACTIVITIES,
  INTENSITIES,
  REGION_OF,
  REGION_ORDER,
} from "@/lib/types";
import type { CountryOption } from "@/lib/types";
import ActivityIcon from "./ActivityIcon";
import { usePlannerLang, usePlannerT } from "@/components/PlannerLang";
import { FILTERS } from "@/lib/planner.messages";

// AA-1160: the month and value labels come from lib/planner.messages.ts FILTERS (the planner's language).
const MONTHS = Array.from({ length: 12 }, (_, i) => i);

const SEARCH_DEBOUNCE_MS = 400;


// Group countries by region (adventure.asia's own top-level grouping) so the
// country-first dropdown reads like the official site.
function groupByRegion(countries: CountryOption[]) {
  const groups: Record<string, CountryOption[]> = {};
  for (const c of countries) {
    const region = REGION_OF[c.country] ?? "Other";
    (groups[region] ??= []).push(c);
  }
  return REGION_ORDER.map((region) => ({
    region,
    items: (groups[region] ?? []).sort((a, b) =>
      a.country.localeCompare(b.country),
    ),
  })).filter((g) => g.items.length > 0);
}

export default function FilterChips() {
  const {
    filters,
    setFilters,
    runSearch,
    clearSearch,
    searching,
    searchResults,
    searchNotice,
    countries,
    setPreviewCountry,
  } = useTrip();
  const t = usePlannerT(FILTERS);
  const label = (v: string) => t("value", v);
  // AA-1160: English values read as titles ("cultural heritage" -> "Cultural Heritage"); Vietnamese keeps its case.
  const caps = usePlannerLang() === "vi" ? "" : "capitalize";
  const [open, setOpen] = useState(true);
  const [text, setText] = useState("");
  // Country picker is a custom listbox (not a native <select>) so hovering a
  // country can preview-highlight it on the map — native <option> elements
  // don't emit reliable mouseenter events.
  const [countryOpen, setCountryOpen] = useState(false);
  const countryBoxRef = useRef<HTMLDivElement>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      if (text.trim()) runSearch(text);
      else clearSearch();
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [text, runSearch, clearSearch]);

  // Close the country listbox on an outside click, and drop any hover-preview
  // highlight so the map returns to the selected country.
  useEffect(() => {
    if (!countryOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!countryBoxRef.current?.contains(e.target as Node)) {
        setCountryOpen(false);
        setPreviewCountry(null);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [countryOpen, setPreviewCountry]);

  const grouped = useMemo(() => groupByRegion(countries), [countries]);

  const toggleActivity = (a: string) =>
    setFilters({ ...filters, activity: filters.activity === a ? undefined : a });

  const activeCount =
    (filters.activity ? 1 : 0) +
    (filters.intensity_level ? 1 : 0) +
    (filters.season ? 1 : 0) +
    (filters.country ? 1 : 0);

  const resultCount = searchResults?.length ?? null;
  // AA-1200: the empty state's starting points — activities (a filter, so the map shows places at once), not words.
  const suggested = ACTIVITIES.filter((a) => a !== filters.activity).slice(0, 4);
  // Activity is a secondary refinement — invite the user to pick a country
  // first (product requirement: country → then activity).
  const activityStepEnabled = Boolean(filters.country);

  return (
    <div className="pointer-events-none absolute left-4 right-4 top-4 z-10 flex justify-start">
      <div className="pointer-events-auto w-full max-w-2xl rounded-2xl border border-k-line bg-k-card shadow-aa backdrop-blur">
        {/* Search + toggle row */}
        <div className="flex items-center gap-2 px-3 py-2.5">
          <span className="flex h-9 flex-1 items-center gap-2 rounded-xl border border-k-line bg-k-neutral-bg px-3">
            {searching ? (
              <svg width="16" height="16" viewBox="0 0 24 24" className="animate-spin text-k-accent-deep">
                <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="3" fill="none" strokeDasharray="42" strokeLinecap="round" />
              </svg>
            ) : (
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" className="text-k-muted">
                <path
                  d="M21 21l-4.3-4.3M11 19a8 8 0 100-16 8 8 0 000 16z"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            )}
            <input
              aria-label={t("search")}
              placeholder={t("searchPlaceholder")}
              value={text}
              onChange={(e) => setText(e.target.value)}
              className="aa-focus w-full bg-transparent text-sm text-k-ink placeholder:text-k-muted focus:outline-none"
            />
            {text && (
              <button
                onClick={() => setText("")}
                aria-label={t("clearSearch")}
                className="aa-focus rounded p-0.5 text-k-muted hover:text-k-ink"
              >
                ✕
              </button>
            )}
          </span>
          <button
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            className="aa-focus flex h-9 items-center gap-1.5 rounded-xl border border-k-line px-3 text-sm font-medium text-k-ink hover:bg-k-neutral-bg"
          >
            {t("filters")}
            {activeCount > 0 && (
              <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-k-accent px-1 text-[11px] font-semibold text-k-on-accent">
                {activeCount}
              </span>
            )}
          </button>
        </div>

        {/* AA-1015: the search limit, one calm line (the map keeps its pins; no spinner). */}
        {searchNotice && (
          <p role="status" className="border-t border-k-line px-3 py-1.5 text-xs text-k-muted">
            {aiNotice(searchNotice)}
          </p>
        )}

        {/* AA-1200: a search that matched nothing — say so plainly, keep the words, offer ways forward. */}
        {resultCount === 0 && (
          <div role="status" className="border-t border-k-line bg-k-accent-tint px-3 py-2 text-xs text-k-ink">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold">{t("noMatchFor", text.trim())}</span>
              <button
                onClick={() => setText("")}
                className="aa-focus shrink-0 font-semibold text-k-accent-deep underline-offset-2 hover:underline"
              >
                {t("backToMap")}
              </button>
            </div>
            <p className="mt-1 text-k-muted">{t("noMatchHint")}</p>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {suggested.map((a) => (
                <button
                  key={a}
                  type="button"
                  onClick={() => {
                    setText("");
                    setFilters({ ...filters, activity: a });
                  }}
                  className={`aa-focus inline-flex min-h-8 items-center gap-1.5 rounded-full border border-k-line bg-k-card px-3 text-xs text-k-ink hover:bg-k-neutral-bg ${caps}`}
                >
                  <ActivityIcon activity={a} size={14} />
                  {label(a)}
                </button>
              ))}
              {filters.country && (
                <button
                  type="button"
                  onClick={() => {
                    const all = { ...filters, country: undefined };
                    setFilters(all);
                    void runSearch(text, all);
                  }}
                  className="aa-focus inline-flex min-h-8 items-center rounded-full border border-k-accent px-3 text-xs font-semibold text-k-accent-deep hover:bg-k-neutral-bg"
                >
                  {t("searchAllCountries")}
                </button>
              )}
            </div>
          </div>
        )}

        {/* Search result banner */}
        {resultCount !== null && resultCount > 0 && (
          <div className="flex items-center justify-between border-t border-k-line bg-k-accent-tint px-3 py-1.5 text-xs text-k-accent-deep">
            <span>
              {t("matches", resultCount, text.trim())}
            </span>
            <button
              onClick={() => setText("")}
              className="aa-focus font-semibold underline-offset-2 hover:underline"
            >
              {t("backToMap")}
            </button>
          </div>
        )}

        {open && (
          <div className="aa-animate-in border-t border-k-line px-3 py-3">
            {/* STEP 1 — Country (primary filter). Country first, then activity. */}
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-k-ink text-[11px] font-bold text-k-bg">
                1
              </span>
              <span className="text-xs font-semibold text-k-ink">{t("country")}</span>
              <div ref={countryBoxRef} className="relative min-w-[12rem] flex-1">
                <button
                  type="button"
                  aria-haspopup="listbox"
                  aria-expanded={countryOpen}
                  onClick={() => {
                    setCountryOpen((o) => !o);
                    setPreviewCountry(null);
                  }}
                  className="aa-focus flex w-full items-center justify-between rounded-lg border border-k-line bg-k-card px-2.5 py-1.5 text-xs text-k-ink"
                >
                  <span className={filters.country ? "" : "text-k-muted"}>
                    {filters.country ?? t("allCountries")}
                  </span>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" className="text-k-muted">
                    <path d="M6 9l6 6 6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>

                {countryOpen && (
                  <div
                    role="listbox"
                    aria-label={t("country")}
                    onMouseLeave={() => setPreviewCountry(null)}
                    className="aa-animate-in absolute left-0 right-0 top-full z-20 mt-1 max-h-72 overflow-auto rounded-lg border border-k-line bg-k-card py-1 shadow-aa"
                  >
                    <button
                      type="button"
                      role="option"
                      aria-selected={!filters.country}
                      onMouseEnter={() => setPreviewCountry(null)}
                      onClick={() => {
                        setFilters({ ...filters, country: undefined });
                        setCountryOpen(false);
                        setPreviewCountry(null);
                      }}
                      className="block w-full px-3 py-1.5 text-left text-xs text-k-ink hover:bg-k-neutral-bg"
                    >
                      {t("allCountries")}
                    </button>
                    {grouped.map((g) => (
                      <div key={g.region}>
                        <div className="px-3 pb-0.5 pt-2 text-[10px] font-semibold uppercase tracking-wide text-k-muted">
                          {g.region}
                        </div>
                        {g.items.map((c) => {
                          const selected = filters.country === c.country;
                          return (
                            <button
                              key={c.country}
                              type="button"
                              role="option"
                              aria-selected={selected}
                              onMouseEnter={() => setPreviewCountry(c.country)}
                              onClick={() => {
                                setFilters({ ...filters, country: c.country });
                                setCountryOpen(false);
                                setPreviewCountry(null);
                              }}
                              className={`flex w-full items-center justify-between px-3 py-1.5 text-left text-xs hover:bg-k-neutral-bg ${
                                selected ? "font-semibold text-k-accent-deep" : "text-k-ink"
                              }`}
                            >
                              <span>{c.country}</span>
                              <span className="text-k-muted">{c.component_count}</span>
                            </button>
                          );
                        })}
                      </div>
                    ))}
                  </div>
                )}
              </div>
              {filters.country && (
                <button
                  onClick={() => {
                    setFilters({ ...filters, country: undefined });
                    setPreviewCountry(null);
                  }}
                  className="aa-focus rounded-lg px-2 py-1 text-xs font-medium text-k-muted hover:text-k-ink"
                >
                  Clear
                </button>
              )}
            </div>

            {/* STEP 2 — Activity (refines within the chosen country). */}
            <div className="mt-3">
              <div className="mb-1.5 flex items-center gap-2">
                <span
                  className={`inline-flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-bold ${
                    activityStepEnabled
                      ? "bg-k-ink text-k-bg"
                      : "bg-k-line text-k-muted"
                  }`}
                >
                  2
                </span>
                <span className="text-xs font-semibold text-k-ink">{t("activity")}</span>
                {!activityStepEnabled && (
                  <span className="text-[11px] text-k-muted">
                    {t("activityOptional")}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {ACTIVITIES.map((a) => {
                  const active = filters.activity === a;
                  return (
                    <button
                      key={a}
                      onClick={() => toggleActivity(a)}
                      aria-pressed={active}
                      className={`aa-focus flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium ${caps} transition ${
                        active
                          ? "border-k-accent bg-k-accent text-k-on-accent shadow-aa-sm"
                          : "border-k-line bg-k-card text-k-ink hover:border-k-accent-border hover:bg-k-accent-tint"
                      }`}
                    >
                      <ActivityIcon activity={a} size={14} />
                      {label(a)}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Extra refinements */}
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <select
                aria-label={t("intensity")}
                value={filters.intensity_level ?? ""}
                onChange={(e) =>
                  setFilters({ ...filters, intensity_level: e.target.value || undefined })
                }
                className={`aa-focus rounded-lg border border-k-line bg-k-card px-2.5 py-1.5 text-xs ${caps} text-k-ink`}
              >
                <option value="">{t("anyIntensity")}</option>
                {INTENSITIES.map((i) => (
                  <option key={i} value={i}>
                    {label(i)}
                  </option>
                ))}
              </select>

              <select
                aria-label={t("seasonMonth")}
                value={filters.season ?? ""}
                onChange={(e) =>
                  setFilters({
                    ...filters,
                    season: e.target.value ? Number(e.target.value) : undefined,
                  })
                }
                className="aa-focus rounded-lg border border-k-line bg-k-card px-2.5 py-1.5 text-xs text-k-ink"
              >
                <option value="">{t("anyMonth")}</option>
                {MONTHS.map((i) => (
                  <option key={i} value={i + 1}>
                    {t("month", i)}
                  </option>
                ))}
              </select>

              {activeCount > 0 && (
                <button
                  onClick={() => setFilters({})}
                  className="aa-focus ml-auto rounded-lg px-2.5 py-1.5 text-xs font-medium text-k-muted hover:text-k-ink"
                >
                  {t("clearAll")}
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
