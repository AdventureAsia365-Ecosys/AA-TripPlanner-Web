"use client";

// AA-812 — search-first hero form (trip.com pattern, AA flavour): where, how many days, how many
// travellers → "Plan my trip" opens the map planner with the route finder pre-filled.
// AA-995 (spec §4.1 row 3) — the white search card that overlaps the hero: "Where to" select, "How long"
// chips 5/7/10/14 (plus "Other" for any length in the planner's range, so no length the old number field allowed is lost),
// a travellers stepper and the gold "Plan my trip" button. Targets >= 44 px.
// Layout (S255 final review): the "How long" row needs ~460 px for its five pills, so one row only fits from xl
// (card = page column, 1184 px): Where · How long (its content width) · Travellers · button, hairlines between.
// md to xl: two columns — Where | Travellers, then How long and the button across the card. Below md: stacked.
// The old "one row from md" left 133 px for the pills at 768 and 332 px at 1440: "14 days" cut, "Other" hidden.

import { useState } from "react";
import { Icon, buttonClass } from "@/ui";
import { formatDays } from "@/lib/text";
import { DEFAULT_DAY_RANGE, checkDays, rangeHint, type DayRange } from "@/lib/dayRange";

const DAY_PRESETS = [5, 7, 10, 14];

export interface CountryChoice {
  country: string;
  tour_count: number;
}

export function planHref(country: string, days: number, travellers: number): string {
  const p = new URLSearchParams();
  if (country) p.set("country", country);
  p.set("days", String(days));
  p.set("travellers", String(travellers));
  return `/plan?${p}`;
}

// Clamp a typed number only when the visitor is done (blur / submit): clamping every keystroke
// turns "14" into 30 (the "1" becomes 2, then "24" becomes 30).
export function clampCount(raw: string, min: number, max: number, fallback: number): number {
  const n = Math.round(Number(raw));
  if (!raw.trim() || !Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

const TRAVELLERS_MIN = 1;
const TRAVELLERS_MAX = 20;

// AA-1223 (UI audit F9 / H-3): the range is the planner settings' (lib/dayRange.ts, read by the page); a length brought
// inside it says so next to the field ("Choose 2–30 days"), never a silent clamp.
export default function HomeSearch({
  countries,
  dayRange = DEFAULT_DAY_RANGE,
}: {
  countries: CountryChoice[];
  dayRange?: DayRange;
}) {
  const [country, setCountry] = useState("");
  // Raw strings while typing; numbers only on blur / submit.
  const [daysRaw, setDaysRaw] = useState("7");
  const [daysNote, setDaysNote] = useState(false);
  const [travellersRaw, setTravellersRaw] = useState("2");
  const daysCheck = checkDays(daysRaw, dayRange, 7);
  const days = daysCheck.days;
  const travellers = clampCount(travellersRaw, TRAVELLERS_MIN, TRAVELLERS_MAX, 2);
  const presets = DAY_PRESETS.filter((d) => d >= dayRange.min && d <= dayRange.max);
  const preset = presets.includes(days) && daysRaw === String(days);
  const settleDays = () => {
    setDaysNote(!daysCheck.ok && daysCheck.reason !== "empty");
    setDaysRaw(String(days));
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    settleDays();
    setTravellersRaw(String(travellers));
    // AA-1038: a document load, never a client-side push: the web ACL hands the planner its AWS WAF token on the
    // planner's own document load (lib/plannerNav.ts).
    window.location.assign(planHref(country, days, travellers));
  };

  const field = "flex min-w-0 flex-col gap-1.5 px-1 py-2 xl:px-5 xl:py-1";
  const label = "flex items-center gap-1.5 text-kicker uppercase text-k-muted";
  const chip = (on: boolean) =>
    `inline-flex min-h-11 shrink-0 items-center gap-1 rounded-pill border px-3.5 text-small transition-colors duration-fast ease-std ${
      on
        ? "border-k-accent bg-k-accent-tint font-semibold text-k-accent-deep"
        : "border-k-line text-k-body hover:border-k-accent-border"
    }`;
  const step = "inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-k-line text-k-ink transition-colors duration-fast ease-std hover:border-k-accent-border disabled:opacity-40";

  return (
    <form
      onSubmit={submit}
      aria-label="Plan a trip"
      className="rounded-panel border border-k-line bg-k-card p-4 shadow-e3 md:p-3"
    >
      <div className="grid gap-2 md:grid-flow-row-dense md:grid-cols-2 md:gap-x-4 xl:grid-flow-row xl:grid-cols-[minmax(0,1fr)_auto_auto_auto] xl:items-center xl:gap-x-2 xl:divide-x xl:divide-k-line">
        <label className={field}>
          <span className={label}><Icon name="pin" className="h-3.5 w-3.5" /> Where to</span>
          <select
            value={country}
            onChange={(e) => setCountry(e.target.value)}
            aria-label="Destination"
            className="min-h-11 w-full min-w-0 max-w-full rounded-tile border border-k-line bg-k-card px-3 text-body font-medium text-k-ink xl:border-0 xl:px-0"
          >
            <option value="">Anywhere in Asia</option>
            {countries.map((c) => (
              <option key={c.country} value={c.country}>
                {c.country} ({c.tour_count} tour{c.tour_count > 1 ? "s" : ""})
              </option>
            ))}
          </select>
        </label>

        <fieldset className={`${field} md:col-span-2 xl:col-span-1`}>
          <legend className="sr-only">How long</legend>
          <span aria-hidden className={label}><Icon name="calendar" className="h-3.5 w-3.5" /> How long</span>
          {/* Own horizontal scroll on a narrow screen; the page never scrolls sideways. */}
          <div className="tp-noscrollbar -m-1.5 flex items-center gap-1.5 overflow-x-auto p-1.5">
            {presets.map((d) => (
              <button key={d} type="button" onClick={() => { setDaysRaw(String(d)); setDaysNote(false); }} aria-pressed={preset && days === d} className={chip(preset && days === d)}>
                {formatDays(d)}
              </button>
            ))}
            <label className={`${chip(!preset)} cursor-text`}>
              <span className="sr-only">Other length in days</span>
              <input
                type="number"
                inputMode="numeric"
                min={dayRange.min}
                max={dayRange.max}
                value={daysRaw}
                aria-describedby="home-days-hint"
                onChange={(e) => { setDaysRaw(e.target.value); setDaysNote(false); }}
                onBlur={settleDays}
                className="w-10 bg-transparent text-center text-small font-semibold text-k-ink outline-none"
              />
              <span aria-hidden>days</span>
            </label>
          </div>
          {/* AA-1223: says the range when a typed length was brought inside it (live region, read on blur). */}
          <p id="home-days-hint" role="status" aria-live="polite" className="text-small text-k-muted empty:hidden">
            {daysNote ? rangeHint(dayRange) : ""}
          </p>
        </fieldset>

        <div className={field} role="group" aria-labelledby="home-travellers-label">
          <span id="home-travellers-label" className={label}><Icon name="users" className="h-3.5 w-3.5" /> Travellers</span>
          <div className="flex items-center gap-2">
            <button type="button" className={step} aria-label="Fewer travellers" disabled={travellers <= TRAVELLERS_MIN}
                    onClick={() => setTravellersRaw(String(Math.max(TRAVELLERS_MIN, travellers - 1)))}>
              <Icon name="minus" className="h-4 w-4" />
            </button>
            <input
              type="number"
              inputMode="numeric"
              min={TRAVELLERS_MIN}
              max={TRAVELLERS_MAX}
              value={travellersRaw}
              aria-label="Number of travellers"
              onChange={(e) => setTravellersRaw(e.target.value)}
              onBlur={() => setTravellersRaw(String(travellers))}
              className="w-10 bg-transparent text-center text-body font-semibold text-k-ink outline-none"
            />
            <button type="button" className={step} aria-label="More travellers" disabled={travellers >= TRAVELLERS_MAX}
                    onClick={() => setTravellersRaw(String(Math.min(TRAVELLERS_MAX, travellers + 1)))}>
              <Icon name="plus" className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="pt-2 md:col-span-2 xl:col-span-1 xl:py-1 xl:pl-4">
          <button type="submit" className={buttonClass("primary", "lg", "min-h-[52px] w-full xl:w-auto")}>
            <Icon name="route" className="h-4 w-4" /> Plan my trip
          </button>
        </div>
      </div>
    </form>
  );
}
