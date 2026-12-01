"use client";

// AA-1200 (UI/UX audit M12a): the line under the planner search box. With results: "N places match …, best first".
// With none (the backend's similarity floor, CIS setting tripplanner.search.min_similarity): say so plainly, keep the
// words in the box, offer activities (a filter, so the map shows places at once, not words that could miss again) and
// "Search all countries" when a country is picked. `text` is the query that produced `count` (not the box's live text,
// which can already be newer). The announcement sits in a live region that is always mounted, so a screen reader hears
// each new answer (a region mounted together with its text is often not announced).
import { ACTIVITIES } from "@/lib/types";
import { usePlannerLang, usePlannerT } from "@/components/PlannerLang";
import { FILTERS } from "@/lib/planner.messages";
import ActivityIcon from "./ActivityIcon";

const SUGGESTED = 4;

export default function SearchResultBanner({
  count,
  text,
  onClearText,
  onPickActivity,
  onSearchAllCountries,
  excludeActivity,
}: {
  count: number | null;
  text: string;
  onClearText: () => void;
  onPickActivity: (activity: string) => void;
  onSearchAllCountries?: () => void;
  excludeActivity?: string;
}) {
  const t = usePlannerT(FILTERS);
  const message = count === null ? "" : count > 0 ? t("matches", count, text.trim()) : t("noMatchFor", text.trim());
  return (
    <>
      <p role="status" aria-live="polite" className="sr-only">{message}</p>
      <BannerBody count={count} text={text} onClearText={onClearText} onPickActivity={onPickActivity}
        onSearchAllCountries={onSearchAllCountries} excludeActivity={excludeActivity} />
    </>
  );
}

function BannerBody({
  count,
  text,
  onClearText,
  onPickActivity,
  onSearchAllCountries,
  excludeActivity,
}: {
  count: number | null;
  text: string;
  onClearText: () => void;
  onPickActivity: (activity: string) => void;
  onSearchAllCountries?: () => void;
  excludeActivity?: string;
}) {
  const t = usePlannerT(FILTERS);
  const caps = usePlannerLang() === "vi" ? "" : "capitalize";
  if (count === null) return null;

  const back = (
    <button
      onClick={onClearText}
      className="aa-focus shrink-0 font-semibold text-k-accent-deep underline-offset-2 hover:underline"
    >
      {t("backToMap")}
    </button>
  );

  if (count > 0) {
    return (
      <div className="flex items-center justify-between border-t border-k-line bg-k-accent-tint px-3 py-1.5 text-xs text-k-accent-deep">
        <span>{t("matches", count, text.trim())}</span>
        {back}
      </div>
    );
  }

  const suggested = ACTIVITIES.filter((a) => a !== excludeActivity).slice(0, SUGGESTED);
  return (
    <div className="border-t border-k-line bg-k-accent-tint px-3 py-2 text-xs text-k-ink">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">{t("noMatchFor", text.trim())}</span>
        {back}
      </div>
      <p className="mt-1 text-k-muted">{t("noMatchHint")}</p>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        {suggested.map((a) => (
          <button
            key={a}
            type="button"
            onClick={() => onPickActivity(a)}
            className={`aa-focus inline-flex min-h-8 items-center gap-1.5 rounded-full border border-k-line bg-k-card px-3 text-xs text-k-ink hover:bg-k-neutral-bg ${caps}`}
          >
            <ActivityIcon activity={a} size={14} />
            {t("value", a)}
          </button>
        ))}
        {onSearchAllCountries && (
          <button
            type="button"
            onClick={onSearchAllCountries}
            className="aa-focus inline-flex min-h-8 items-center rounded-full border border-k-accent px-3 text-xs font-semibold text-k-accent-deep hover:bg-k-neutral-bg"
          >
            {t("searchAllCountries")}
          </button>
        )}
      </div>
    </div>
  );
}
