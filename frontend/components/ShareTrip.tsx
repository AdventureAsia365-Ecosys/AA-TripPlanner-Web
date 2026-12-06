"use client";

// AA-1041 (R7 item 6): share the trip read-only, or open its print view. The link carries component ids only (no
// trip id, session or guest token; lib/shareTrip.ts), so whoever opens it sees the stops from the catalog and can
// change nothing. "Print view" opens the same page in a new tab, where the browser prints it or saves it as a PDF.
// AA-1264 (S300 UI audit T1): on the AA demo sharing is the planner's end action (lib/advisorDemo.ts plannerEndAction),
// so the trip panel's footer renders the `primary` variant: a full-width "Share this trip" button (a phone opens its
// share sheet, a desktop copies the link) and "Print or save as PDF" next to it. The `inline` variant (an agency
// tenant's planner, whose primary action is "Send to {agency}") stays the small block above the days.
import { useState } from "react";
import { useTrip } from "@/lib/useTrip";
import { encodeShare, sharePath, shareUrl } from "@/lib/shareTrip";
import { plannerTenant } from "@/lib/plannerTenant";
import { Icon } from "@/ui/Icon";
import { usePlannerT } from "@/components/PlannerLang";
import { SHARE } from "@/lib/planner.messages";

// The trip panel's primary button (the same look as "Send to {agency}" in components/TripPanel.tsx).
const PRIMARY =
  "aa-focus inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-k-accent px-3 py-2.5 text-sm " +
  "font-semibold text-k-on-accent shadow-aa-sm transition hover:brightness-95";
const SECONDARY =
  "aa-focus inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-xl border border-k-line px-3 py-2 " +
  "text-xs font-semibold text-k-ink transition hover:border-k-accent-border";

export default function ShareTrip({ variant = "inline" }: { variant?: "inline" | "primary" } = {}) {
  const { itinerary, customDays } = useTrip();
  const [copied, setCopied] = useState<"ok" | "failed" | null>(null);
  const t = usePlannerT(SHARE);
  if (itinerary.length === 0) return null;
  const fragment = encodeShare(itinerary, customDays);
  const href = `${sharePath(plannerTenant())}#${fragment}`;

  const copy = async () => {
    const url = shareUrl(window.location.origin, plannerTenant(), fragment);
    try {
      if (navigator.share && window.matchMedia("(pointer: coarse)").matches) {
        await navigator.share({ title: t("title"), url });
        setCopied("ok");
        return;
      }
      await navigator.clipboard.writeText(url);
      setCopied("ok");
    } catch {
      setCopied("failed");
    }
  };

  const status = copied === "ok" ? t("copied") : copied === "failed" ? t("copyFailed") : t("readOnly");

  if (variant === "primary") {
    return (
      <div className="tp-no-print" data-testid="share-trip">
        {/* The primary on its own row (the panel is 25rem wide), the print view under it. */}
        <div className="grid gap-2">
          <button type="button" onClick={() => void copy()} data-testid="share-copy" className={PRIMARY}>
            <Icon name="share" className="h-4 w-4" />
            {t("sharePrimary")}
          </button>
          <a href={href} target="_blank" rel="noopener" data-testid="share-open" className={SECONDARY}>
            <Icon name="print" className="h-4 w-4" />
            {t("printPdf")}
          </a>
        </div>
        <p role="status" className="mt-2 text-center text-xs text-k-muted">
          {status}
        </p>
      </div>
    );
  }

  return (
    <div className="tp-no-print mb-3 rounded-xl border border-k-line bg-k-card p-2.5" data-testid="share-trip">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => void copy()}
          data-testid="share-copy"
          className="aa-focus inline-flex min-h-8 items-center gap-1.5 rounded-full border border-k-accent-border px-3 py-1 text-xs font-semibold text-k-accent-deep transition hover:bg-k-accent-tint"
        >
          <Icon name="share" className="h-3.5 w-3.5" />
          {t("share")}
        </button>
        <a
          href={href}
          target="_blank"
          rel="noopener"
          data-testid="share-open"
          className="aa-focus inline-flex min-h-8 items-center gap-1.5 rounded-full border border-k-line px-3 py-1 text-xs font-semibold text-k-ink transition hover:border-k-accent-border"
        >
          <Icon name="print" className="h-3.5 w-3.5" />
          {t("print")}
        </a>
      </div>
      <p role="status" className="mt-1.5 text-xs text-k-muted">
        {status}
      </p>
    </div>
  );
}
