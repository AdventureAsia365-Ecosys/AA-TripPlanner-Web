// AA-812 / AA-995 — the tour page (PDP) body, shared by the public tour page (app/tours/[slug]/page.tsx, a published
// tour from the CIS catalog) and, since AA-1181 (b), the TripPlanner preview of a hand-made tour before it is published
// (app/preview/tours/[token]/page.tsx, the draft read from CIS by a signed link). Same layout for both: solid navy
// header → breadcrumb → gallery (the LCP: a swipe strip below md, a 1 + 2 mosaic from md; the first photo resolved to
// its CDN URL on the server) → title block, key facts, activity chips → highlights → day-by-day timeline → where you go
// → included / not included, next to a sticky "Make it yours" card (lg) or above a sticky bottom bar (below lg) → navy
// CTA band (long itineraries) → "More from this trip" ribbon (>= 8 unique photos after the gallery's 3).
// AA-1029: the "from" price comes only from AA-Booking (price.from.v1); without one no price is shown, never invented.
// A preview (`preview` set) shows the "Preview — not published" banner and no booking or advisor action at all (no
// "Make it yours" card, no CTA band, no sticky bar, no price) and no structured data.
// AA-1344: the body (gallery → … → ribbon) is components/site/TourBody.tsx, shared with an agency tenant's tour page;
// this file keeps Adventure Asia's own parts around it (header, breadcrumb, AI label, card, CTA band, sticky bar with
// the AA price, structured data, footer).
// AA-1038: SiteLink = next/link, except a planner href renders a plain <a> (a document load, ui/SiteLink.tsx).
import { SiteLink } from "@/ui/SiteLink";
import AiLabel from "@/components/AiLabel";
import { AA_AI_REPORT, AA_CATALOG_AI } from "@/lib/brand";
import CtaBand, { CTA_REASSURANCES } from "@/components/site/CtaBand";
import JsonLd from "@/components/site/JsonLd";
import NoPhotoTile from "@/components/site/NoPhotoTile";
import PreviewBanner, { PreviewNote } from "@/components/site/PreviewBanner";
import RevealObserver from "@/components/site/RevealObserver";
import SiteFooter from "@/components/site/SiteFooter";
import SiteHeader from "@/components/site/SiteHeader";
import TourBody, { TripActionsBar } from "@/components/site/TourBody";
import type { MapPoint } from "@/lib/tourMap";
import { siteUrl } from "@/lib/catalog";
import type { TourDetail } from "@/lib/catalogTypes";
import { tourTextMark } from "@/lib/aiNotices";
import { formatFromPrice, fromPriceOffer } from "@/lib/fromPrice";
import { clip } from "@/lib/text";
import { routePoints } from "@/lib/tourMap";
import { Badge, ButtonLink, Icon } from "@/ui";
import { linkDays } from "@/lib/dayRange";

/** Set on a preview of an unpublished tour (AA-1181 b): when its link stops working (ISO time). */
export type TourPreviewInfo = { expiresAt: string };

// tour_id changes when CIS re-uploads the tour; source_id does not, so the planner resolves the
// current tour_id from it (a cached or bookmarked link keeps working).
function planHref(t: TourDetail, ask = false): string {
  const p = new URLSearchParams({ tour: t.tour_id, source: t.source_id });
  if (t.country) p.set("country", t.country);
  // AA-1223: the tour's own length; the planner brings it inside its range (planner settings, lib/dayRange.ts)
  if (t.duration_days) p.set("days", String(linkDays(t.duration_days)));
  if (ask) p.set("ask", "1");
  return `/plan?${p}`;
}

function tripJsonLd(t: TourDetail, points: MapPoint[]) {
  const url = `${siteUrl()}/tours/${t.slug}`;
  return {
    "@context": "https://schema.org",
    "@type": "TouristTrip",
    name: t.title,
    description: t.summary || t.subtitle || undefined,
    url,
    image: t.photos.slice(0, 5).map((p) => p.url).filter(Boolean),
    // touristType is the audience; activities belong in keywords.
    keywords: t.activities.length ? t.activities.slice(0, 8).join(", ") : undefined,
    provider: { "@type": "TravelAgency", name: "Adventure Asia", url: "https://adventure.asia/" },
    offers: fromPriceOffer(t.from_price, url),
    itinerary: {
      "@type": "ItemList",
      numberOfItems: t.days.length,
      itemListElement: t.days.map((d) => ({
        "@type": "ListItem",
        position: d.day_number,
        name: `Day ${d.day_number}: ${d.title}`,
        description: clip(d.body, 300),
      })),
    },
    ...(points.length
      ? {
          contentLocation: points.slice(0, 10).map((p) => ({
            "@type": "Place",
            name: p.name,
            geo: { "@type": "GeoCoordinates", latitude: p.lat, longitude: p.lng },
          })),
        }
      : {}),
  };
}

// The navy CTA band only on long pages (spec: > 3 viewports); a server page cannot measure, so long = 5+ days.
const CTA_BAND_MIN_DAYS = 5;

function Reassurances() {
  return (
    <ul className="space-y-2 text-small text-k-body">
      {CTA_REASSURANCES.map((r) => (
        <li key={r} className="flex items-start gap-2">
          <Icon name="check" className="mt-0.5 h-4 w-4 shrink-0 text-k-accent-deep" /> {r}
        </li>
      ))}
    </ul>
  );
}

function FromPriceLine({ t }: { t: TourDetail }) {
  const price = formatFromPrice(t.from_price);
  if (!price) return null;
  return (
    <div className="mt-3" data-testid="from-price">
      <p className="text-body text-k-ink">
        From <span className="text-lead font-semibold">{price}</span> per person
      </p>
      <p className="text-caption text-k-muted">Suggested price for 2 travellers. Your advisor confirms the final price.</p>
    </div>
  );
}

function CtaCard({ t }: { t: TourDetail }) {
  return (
    <div className="rounded-panel border border-k-line bg-k-card p-6 shadow-e3">
      <p className="font-script text-script-sm text-k-ink">Make it yours</p>
      <FromPriceLine t={t} />
      <p className="mt-3 text-small text-k-muted">
        Every Adventure Asia trip is tailor-made: start from this itinerary, change what you like, and an advisor
        prices and confirms it with you.
      </p>
      <div className="mt-4">
        <Reassurances />
      </div>
      <div className="mt-6 flex flex-col gap-2">
        <ButtonLink href={planHref(t)} variant="primary" size="lg" className="min-h-12">
          <Icon name="route" className="h-4 w-4" /> Customise this trip
        </ButtonLink>
        <ButtonLink href={planHref(t, true)} variant="secondary" size="lg" className="min-h-12">
          <Icon name="chat" className="h-4 w-4" /> Send to your agency
        </ButtonLink>
      </div>
    </div>
  );
}

// Mobile sticky CTA bar (components/site/TourBody.tsx TripActionsBar) with AA's suggested price.
function MobileCtaBar({ t }: { t: TourDetail }) {
  const price = formatFromPrice(t.from_price);
  return (
    <TripActionsBar plan={planHref(t)} ask={planHref(t, true)} askLabel="Send to your agency" price={price && (
      <p className="mx-auto mb-2 max-w-page text-small text-k-ink">
        From <span className="font-semibold">{price}</span> per person
        <span className="text-k-muted"> · suggested, 2 travellers</span>
      </p>
    )} />
  );
}

// A published page carries its structured data (TouristTrip); a preview carries the banner instead (no JSON-LD).
function PageMarks({ t, points, preview }: { t: TourDetail; points: MapPoint[]; preview: TourPreviewInfo | null }) {
  return preview ? <PreviewBanner expiresAt={preview.expiresAt} /> : <JsonLd data={tripJsonLd(t, points)} />;
}

/** The tour page of `t`; `preview` set = the TripPlanner preview of an unpublished tour (no booking actions). The body
 * is components/site/TourBody.tsx, shared with an agency's tour page (AA-1344). */
export default async function TourPage({ t, preview = null }: { t: TourDetail; preview?: TourPreviewInfo | null }) {
  const points = routePoints(t);
  // AA-1040 (Art. 50(2)): machine-readable mark on the AI-written text blocks only (summary, highlights, days).
  const aiMark = tourTextMark(t);
  // AA-819 (D4): the tour text is the CIS writer model's output (automated checks).
  const aiLabel = (
    <AiLabel tone="kit" label={AA_CATALOG_AI.label} shortLabel={AA_CATALOG_AI.shortLabel} explanation={AA_CATALOG_AI.explanation} report={AA_AI_REPORT} />
  );

  return (
    <div className={preview ? "aa-site" : "aa-site pb-[calc(80px+env(safe-area-inset-bottom))] lg:pb-0"}>
      <SiteHeader />
      <PageMarks t={t} points={points} preview={preview} />

      <main id="main">
        <TourBody
          t={t}
          aiMark={aiMark}
          aiLabel={aiLabel}
          guide="An advisor"
          noPhoto={<NoPhotoTile name={t.country ?? "Adventure Asia"} caption={t.title} className="h-full w-full" />}
          top={
            // No prefetch on breadcrumbs (S255): a prefetch of "/" ran the home hero preload (a 60 KB AVIF at high
            // priority) on this page while its own LCP photo loads; Lighthouse mobile LCP 4.8 s → 3.9 s without them.
            <nav aria-label="Breadcrumb" className="mx-auto max-w-page px-gutter pb-3 pt-4 text-caption font-normal text-k-muted">
              <SiteLink href="/" prefetch={false} className="hover:text-k-accent-deep">Home</SiteLink>
              <span aria-hidden> / </span>
              <SiteLink href="/destinations" prefetch={false} className="hover:text-k-accent-deep">Destinations</SiteLink>
              {t.country && (
                <>
                  <span aria-hidden> / </span>
                  <SiteLink href={`/destinations/${t.country_slug}`} prefetch={false} className="hover:text-k-accent-deep">{t.country}</SiteLink>
                </>
              )}
            </nav>
          }
          badges={
            t.country && (
              <SiteLink href={`/destinations/${t.country_slug}`} className="rounded-full">
                <Badge tone="accent">{t.country}</Badge>
              </SiteLink>
            )
          }
          aside={preview ? <PreviewNote /> : <CtaCard t={t} />}
          after={
            !preview && t.days.length >= CTA_BAND_MIN_DAYS && (
              <CtaBand id="plan-this-trip" planHref={planHref(t)} askHref={planHref(t, true)} cvHeight={420} />
            )
          }
        />
      </main>

      {!preview && <MobileCtaBar t={t} />}

      <SiteFooter />
      <RevealObserver />
    </div>
  );
}
