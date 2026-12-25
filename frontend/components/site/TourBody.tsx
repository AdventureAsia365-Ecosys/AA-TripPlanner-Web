// AA-1344 (S300 UI audit C5) — the tour page body shared by Adventure Asia's tour page (components/site/TourDetailView.tsx:
// published tour and the AA-1181 b preview) and an agency tenant's tour page (components/site/AgencyTourView.tsx,
// app/[tenant]/tours/[tour]/page.tsx): gallery (the LCP photo resolved on the server) → title block, key facts (a valid
// <dl>), activity chips → highlights → day-by-day timeline → where you go → included / not included, next to the sticky
// card (`aside`) → `after` → "More from this trip" ribbon. Brand-neutral on purpose: an agency page reaches this file, so
// it holds no Adventure Asia word, label or mark (lib/agencyBrand.test.ts); each page passes its own in the slots.
import type { ReactNode } from "react";
import DayToggleAll from "@/components/site/DayToggleAll";
import LcpImage from "@/components/site/LcpImage";
import PhotoRibbon from "@/components/site/PhotoRibbon";
import StaticMap from "@/components/site/StaticMap";
import type { CatalogPhoto, TourDetail } from "@/lib/catalogTypes";
import { resolveHeroPhoto, type HeroPhoto } from "@/lib/photoResolve";
import { RIBBON_MIN_ANIMATED, uniqueRibbonItems, type RibbonItem } from "@/lib/photos";
import { cvSize } from "@/lib/contentVisibility";
import { coverAlt, coverPlaceLabel, daysText, listItems, titleCase } from "@/lib/text";
import { routeLines, routePoints } from "@/lib/tourMap";
import { AiNotice, Badge, ButtonLink, Icon } from "@/ui";

// How many photos the gallery strip shows below md (the mosaic shows 3 from md); the ribbon takes the photos after the
// mosaic's 3 when at least 8 unique ones remain (spec §4.3 row 12), so it always moves. Counted on the same deduped
// list PhotoRibbon renders, so the gallery chip never links to a ribbon that is not there.
const STRIP_PHOTOS = 7;
const MOSAIC_PHOTOS = 3;
// Spec §4.3 row 5: up to 5 activity chips, then "+N more".
const ACTIVITY_CHIPS = 5;
// "Expand all / Collapse all" over the timeline only when there is more than one day to open.
const DAY_TOGGLE_MIN_DAYS = 2;

// `label`: the page's AI label next to the heading (Adventure Asia's catalog label; none on an agency page).
function SectionHeading({ id, children, label = null }: { id: string; children: string; label?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
      <div>
        <h2 id={id} className="font-script text-script-sm text-k-ink">{children}</h2>
        <span aria-hidden className="mt-2 block h-0.5 w-10 rounded-pill bg-k-accent" />
      </div>
      {label}
    </div>
  );
}

// The CDN preconnect for the LCP image (React 19 hoists the <link> to <head>, as in PageHero).
function HeroPreconnect({ hero }: { hero: HeroPhoto | null }) {
  return hero?.preconnect ? <link rel="preconnect" href={hero.preconnect} /> : null;
}

// `photos`: the tour photos that have a URL (filtered once in TourPage); `ribbon`: id and photo count of the
// "More from this trip" ribbon when the page renders one.
function Gallery({
  t,
  photos,
  hero,
  ribbon,
  noPhoto,
}: {
  t: TourDetail;
  photos: CatalogPhoto[];
  hero: HeroPhoto | null;
  ribbon: { id: string; count: number } | null;
  noPhoto: ReactNode;
}) {
  if (photos.length === 0) {
    // No tour photo: the API may send a destination photo instead (cover_source), captioned so it never reads as a
    // picture of this tour. No photo at all: the page's no-photo tile (`noPhoto`), never the camera icon.
    const fallback = t.cover_url ? coverPlaceLabel(t) : null;
    return (
      <div className="mx-auto max-w-page md:px-gutter">
        <HeroPreconnect hero={hero} />
        <figure className="relative h-[260px] overflow-hidden bg-k-hero-bg md:h-[440px] md:rounded-panel">
          {hero ? (
            <LcpImage src={hero.src} srcSet={hero.srcSet ?? undefined} sizes="(min-width: 1248px) 1184px, 100vw" alt={coverAlt(t)}
                 width={1600} height={900} fetchPriority="high" loading="eager" decoding="async" className="h-full w-full object-cover" />
          ) : (
            noPhoto
          )}
          {hero && fallback && (
            <figcaption className="absolute bottom-3 left-3 max-w-[calc(100%-24px)] truncate rounded-pill bg-k-scrim px-3 py-1 text-caption text-white">
              Destination photo · {fallback}
            </figcaption>
          )}
        </figure>
      </div>
    );
  }
  const shown = photos.slice(0, STRIP_PHOTOS);
  // From md the mosaic: one large photo (2 rows) and up to two stacked; with 1 or 2 photos they fill the frame.
  const span = (i: number) => {
    if (photos.length === 1) return "md:col-span-2 md:row-span-2";
    if (i === 0) return "md:row-span-2";
    if (photos.length === 2) return "md:row-span-2";
    return "";
  };
  return (
    <div className="relative mx-auto max-w-page md:px-gutter">
      <HeroPreconnect hero={hero} />
      {/* Below md: a swipe strip (focusable, so arrow keys scroll it). From md: the mosaic, no scrolling. */}
      <ul
        aria-label="Tour photos"
        tabIndex={0}
        className="tp-snap-row flex gap-2 overflow-x-auto px-gutter md:grid md:h-[440px] md:grid-cols-[2fr_1fr] md:grid-rows-2 md:overflow-hidden md:rounded-panel md:px-0"
      >
        {shown.map((p, i) => (
          <li
            key={p.photo_id}
            className={`relative h-[260px] ${photos.length === 1 ? "w-full" : "w-[88%]"} shrink-0 overflow-hidden rounded-tile bg-k-hero-bg md:h-auto md:w-auto md:rounded-none ${span(i)} ${i >= MOSAIC_PHOTOS ? "md:hidden" : ""}`}
          >
            {i === 0 && hero ? (
              // The LCP image: resolved CDN URL, eager, high priority; a client component, so no Flight preload hint
              // (components/site/LcpImage.tsx).
              <LcpImage src={hero.src} srcSet={hero.srcSet ?? undefined} sizes={GALLERY_LCP_SIZES}
                   alt={p.place_label || t.title} width={1600} height={900} fetchPriority="high" loading="eager" decoding="async"
                   className="h-full w-full object-cover" />
            ) : (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={((i === 0 ? p.url : p.url_small) ?? p.url ?? p.url_small) as string} alt={p.place_label || `${t.title} photo ${i + 1}`}
                   width={600} height={450} loading={i === 0 ? "eager" : "lazy"} decoding="async" className="h-full w-full object-cover" />
            )}
          </li>
        ))}
      </ul>
      {photos.length > 1 && (
        ribbon ? (
          <a href={`#${ribbon.id}`}
             className="absolute bottom-3 left-[calc(var(--tp-gutter)+12px)] inline-flex min-h-8 items-center gap-1.5 rounded-pill bg-k-scrim px-3 text-caption text-white hover:underline md:left-[calc(var(--tp-gutter)+16px)] md:bottom-4">
            <Icon name="camera" className="h-4 w-4" /> View {ribbon.count} more photos
          </a>
        ) : (
          <span className="pointer-events-none absolute bottom-3 left-[calc(var(--tp-gutter)+12px)] inline-flex min-h-8 items-center gap-1.5 rounded-pill bg-k-scrim px-3 text-caption text-white md:bottom-4 md:left-[calc(var(--tp-gutter)+16px)]">
            <Icon name="camera" className="h-4 w-4" /> {photos.length} photos
          </span>
        )
      )}
    </div>
  );
}

// The rendered width of the first gallery photo (measured S255 at 320–1440): below md the strip tile is 88 % of the
// row inside the 16 px gutters; from md the mosaic's large cell is 2/3 of the page column (max 784 px at 1440). The
// old "88vw" over-stated the phone slot, so a 1.75x phone (Lighthouse mobile) took the 1600 w file (142 KB) for a
// 334 px slot instead of the 600 w one (42 KB).
const GALLERY_LCP_SIZES = "(min-width: 1248px) 784px, (min-width: 768px) 62vw, calc(88vw - 28px)";

function KeyFacts({ facts }: { facts: { icon: string; label: string; value: string }[] }) {
  if (facts.length === 0) return null;
  return (
    <dl className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-4">
      {facts.map((f) => (
        // A <dl> group may hold only <dt>/<dd> (axe definition-list / dlitem, S255): the icon is a decorative,
        // aria-hidden third <dd>, placed in the first grid column across both rows.
        <div key={f.label} className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 rounded-tile border border-k-line bg-k-card p-3">
          <dt className="col-start-2 row-start-1 text-caption font-normal text-k-muted">{f.label}</dt>
          <dd className="col-start-2 row-start-2 min-w-0 text-small font-semibold text-k-ink">{f.value}</dd>
          <dd aria-hidden className="col-start-1 row-span-2 row-start-1 flex h-9 w-9 shrink-0 items-center justify-center self-start rounded-full bg-k-accent-tint">
            <Icon name={f.icon} className="h-4 w-4 text-k-accent-deep" />
          </dd>
        </div>
      ))}
    </dl>
  );
}


/** The sticky trip actions below lg (after main in the DOM; the page keeps bottom padding so the footer is not
 * covered). A landmark of its own (S300 audit journey §1.3: the bar sat outside any landmark, axe `region`). */
export function TripActionsBar({ plan, ask, askLabel, price = null }: { plan: string; ask: string; askLabel: string; price?: ReactNode }) {
  return (
    <aside aria-label="Trip actions" className="fixed inset-x-0 bottom-0 z-sticky-cta border-t border-k-line bg-k-card px-gutter pb-[calc(12px+env(safe-area-inset-bottom))] pt-3 shadow-e3 lg:hidden">
      {price}
      <div className="mx-auto flex max-w-page gap-2">
        <ButtonLink href={plan} variant="primary" size="md" className="min-h-12 flex-1 whitespace-nowrap !px-3 normal-case !tracking-normal">
          Customise this trip
        </ButtonLink>
        <ButtonLink href={ask} variant="secondary" size="md" className="min-h-12 min-w-0 flex-1 truncate !px-3 normal-case !tracking-normal">
          {askLabel}
        </ButtonLink>
      </div>
    </aside>
  );
}

export type TourBodyProps = {
  t: TourDetail;
  /** The machine-readable AI mark on the AI-written text blocks (summary, highlights, legacy text, each day). */
  aiMark: Record<string, string>;
  /** Next to the summary and the highlights / day-by-day headings: the page's AI label (none on an agency page). */
  aiLabel?: ReactNode;
  /** Above the gallery: the breadcrumb, or the agency's way back to its planner. */
  top: ReactNode;
  /** Before the title: badges (the country link on AA's page). */
  badges?: ReactNode;
  /** The sticky card from lg (the "Make it yours" card, or the preview note). */
  aside: ReactNode;
  /** The gallery's tile when the tour has no photo at all. */
  noPhoto: ReactNode;
  /** Who walks the traveller through an itinerary that is not written yet ("An advisor", the agency's name). */
  guide: string;
  /** Where the AI notice's "Use of AI" link goes (the page's own terms; the notice's default without it). */
  termsAi?: string;
  /** An itinerary that is free text (no day rows) starts collapsed under "Full itinerary" (an agency's long text). */
  collapseText?: boolean;
  /** Between the main grid and the photo ribbon (AA's CTA band). */
  after?: ReactNode;
  titleTestId?: string;
};

/** The tour page body of `t` (inside <main>); the page around it renders its header, marks, sticky bar and footer.
 * Named TourPage like the function it came from (TourDetailView.tsx), so the code-health baseline follows the move. */
export default async function TourPage({
  t,
  aiMark,
  aiLabel = null,
  top,
  badges = null,
  aside,
  noPhoto,
  guide,
  termsAi,
  collapseText = false,
  after = null,
  titleTestId,
}: TourBodyProps) {
  const points = routePoints(t);
  // AA-847 slice 6d: rivers, roads and trails of the tour, drawn as lines (never pins)
  const lines = routeLines(t);
  // AA-1345: the source's own "Included:" / "Excluded:" heading lines are not items (lib/text.ts listItems).
  const inclusions = listItems(t.inclusions, "included");
  const exclusions = listItems(t.exclusions, "excluded");
  const days = daysText(t.duration_days, t.duration_raw);
  const placeCount = new Set([...points.map((p) => p.name), ...lines.map((l) => l.name ?? "")].filter(Boolean)).size;
  const facts = [
    days && { icon: "calendar", label: "Duration", value: days },
    placeCount > 0 && { icon: "pin", label: "Places", value: `${placeCount} place${placeCount > 1 ? "s" : ""}` },
    t.best_time_to_go && { icon: "sun", label: "Best time to go", value: t.best_time_to_go },
    // No group size: AA runs every tour for the travellers who ask, one person included (business owner, 4 December 2026).
    // The source's own figure ("minimum 2", "2-8 travellers") would read as a condition.
    // A tour without route places (an agency's tour): its country instead (AA-1344).
    placeCount === 0 && t.country && { icon: "pin", label: "Country", value: t.country },
  ].filter(Boolean) as { icon: string; label: string; value: string }[];
  // Photos without any URL are dropped once here, so the gallery never renders an empty <img src> and the destination
  // cover fallback (with its "Destination photo" caption) applies only when no tour photo can be shown.
  const photos = t.photos.filter((p) => p.url || p.url_small);
  const ribbonItems: RibbonItem[] = uniqueRibbonItems(
    photos.slice(MOSAIC_PHOTOS).map((p, i) => ({
      href: null,
      src: p.url_small ?? p.url,
      alt: p.place_label || `${t.title} photo ${i + MOSAIC_PHOTOS + 1}`,
      caption: p.place_label || t.country || t.title,
    })),
  );
  const ribbon = ribbonItems.length >= RIBBON_MIN_ANIMATED ? { id: "more-photos", count: ribbonItems.length } : null;
  // The LCP image: the first tour photo, else the fallback cover, resolved to its CDN URL on the server.
  const hero = await resolveHeroPhoto(
    photos[0]
      ? { large: photos[0].url ?? photos[0].url_small, medium: photos[0].url_medium, small: photos[0].url_small }
      : { large: t.cover_url, medium: t.cover_url_medium, small: t.cover_url_small },
  );

  return (
    <>
      {top}

      <Gallery t={t} photos={photos} hero={hero} ribbon={ribbon} noPhoto={noPhoto} />

      <div className="mx-auto grid max-w-page gap-10 px-gutter pb-section pt-8 lg:grid-cols-12">
        <article className="min-w-0 lg:col-span-8">
          <div className="flex flex-wrap gap-2">
            {badges}
            {t.lifecycle_stage === "retired" && <Badge tone="info">No longer offered as is</Badge>}
          </div>
          <h1 className="mt-3 text-h1 text-k-ink" data-testid={titleTestId}>{t.title}</h1>
          {t.subtitle && <p className="mt-2 text-lead text-k-muted">{t.subtitle}</p>}
          {t.summary && <p className="mt-4 max-w-[72ch] text-body text-k-body" {...aiMark}>{t.summary}</p>}
          {/* AA-819 (D4): the page's AI label next to the tour text (Adventure Asia's catalog writer). */}
          {aiLabel && (t.summary || t.subtitle) && <div className="mt-2">{aiLabel}</div>}

          <KeyFacts facts={facts} />

          {t.activities.length > 0 && (
            <ul aria-label="Activities" className="mt-4 flex flex-wrap gap-2">
              {t.activities.slice(0, ACTIVITY_CHIPS).map((a) => (
                <li key={a} className="rounded-pill bg-k-accent-tint px-3 py-1 text-caption text-k-accent-deep">{titleCase(a)}</li>
              ))}
              {t.activities.length > ACTIVITY_CHIPS && (
                <li className="rounded-pill border border-k-line px-3 py-1 text-caption text-k-muted"
                    title={t.activities.slice(ACTIVITY_CHIPS).map(titleCase).join(", ")}>
                  <span className="sr-only">and {t.activities.length - ACTIVITY_CHIPS} more: {t.activities.slice(ACTIVITY_CHIPS).map(titleCase).join(", ")}</span>
                  <span aria-hidden>+{t.activities.length - ACTIVITY_CHIPS} more</span>
                </li>
              )}
            </ul>
          )}

          {t.highlights.length > 0 && (
            <section className="mt-12" aria-labelledby="highlights">
              <SectionHeading id="highlights" label={aiLabel}>Highlights</SectionHeading>
              <ul className="mt-5 grid gap-3 md:grid-cols-2" {...aiMark}>
                {t.highlights.map((h) => (
                  <li key={h} className="flex gap-3 text-body text-k-body">
                    <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-k-accent-tint">
                      <Icon name="check" className="h-3.5 w-3.5 text-k-accent-deep" />
                    </span>
                    {h}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {/* Not content-visibility: its AI label's explanation popover could be clipped by paint containment. */}
          <section className="mt-12" aria-labelledby="itinerary">
            <div className="flex max-w-[72ch] flex-wrap items-end justify-between gap-x-4 gap-y-1">
              <SectionHeading id="itinerary" label={t.days.length > 0 || t.itinerary_text?.trim() ? aiLabel : null}>Day by day</SectionHeading>
              {t.days.length >= DAY_TOGGLE_MIN_DAYS && <DayToggleAll listId="itinerary-days" />}
            </div>
            {t.days.length === 0 && t.itinerary_text?.trim() ? (
              // Legacy itinerary text that is not in "Day N — Title" blocks: show it as written. An agency's long
              // free text starts collapsed under "Full itinerary" (AA-1344: 20 days were one 4,000 px wall of text).
              <details open={!collapseText} className="tp-day group mt-5 max-w-[72ch] rounded-card border border-k-line bg-k-card">
                <summary className="flex min-h-14 cursor-pointer list-none items-center justify-between gap-4 px-5 py-3 text-body font-semibold text-k-ink [&::-webkit-details-marker]:hidden">
                  Full itinerary
                  <Icon name="chevron" className="h-5 w-5 shrink-0 text-k-muted transition-transform duration-base ease-std group-open:rotate-180" />
                </summary>
                <div className="whitespace-pre-line px-5 pb-5 text-body text-k-body" {...aiMark}>
                  {t.itinerary_text.trim()}
                </div>
              </details>
            ) : t.days.length === 0 ? (
              <p className="mt-5 rounded-card border border-dashed border-k-accent-border bg-k-card p-5 text-small text-k-muted">
                The day-by-day itinerary for this tour is being prepared. {guide} can walk you through it.
              </p>
            ) : (
              // Timeline: a dotted gold line behind the day circles; each day is a <details>, day 1 open.
              <ol id="itinerary-days" className="tp-timeline relative mt-5 max-w-[72ch] space-y-3">
                {t.days.map((d, i) => (
                  <li key={d.day_number} className="relative pl-12">
                    <details open={i === 0} className="tp-day group rounded-card border border-k-line bg-k-card">
                      <summary className="flex min-h-14 cursor-pointer list-none items-center gap-4 px-4 py-3 [&::-webkit-details-marker]:hidden">
                        {/* The day circle sits on the timeline, left of the card (positioned on the li). */}
                        <span className="absolute left-0 top-2.5 z-10 inline-flex h-9 min-w-9 items-center justify-center rounded-full border border-k-accent-border bg-k-accent-tint px-2 text-small font-semibold text-k-accent-deep ring-4 ring-k-bg">
                          <span className="sr-only">Day </span>{d.day_number}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block text-body font-semibold text-k-ink">{d.title}</span>
                          {d.places.length > 0 && (
                            <span className="block truncate text-caption font-normal text-k-muted">{d.places.join(" · ")}</span>
                          )}
                        </span>
                        <Icon name="chevron" className="h-5 w-5 shrink-0 text-k-muted transition-transform duration-base ease-std group-open:rotate-180" />
                      </summary>
                      <div className="whitespace-pre-line px-4 pb-5 text-body text-k-body" {...aiMark}>{d.body}</div>
                    </details>
                  </li>
                ))}
              </ol>
            )}
            {/* AA-1033: the ecosystem's traveller notice under the AI-written tour text (summary, highlights, days). */}
            <AiNotice className="mt-5 max-w-[72ch]" testId="tour-ai-notice" termsHref={termsAi} />
          </section>

          {(points.length > 0 || lines.length > 0) && (
            <section className="tp-cv mt-12" style={cvSize(560)} aria-labelledby="route-map">
              <SectionHeading id="route-map">Where you go</SectionHeading>
              <div className="mt-5 grid gap-5 rounded-panel bg-k-sand p-4 md:grid-cols-[1fr_220px] md:p-6">
                <StaticMap points={points} lines={lines} route title={`${t.title} route`} caption="Numbers follow the itinerary order." />
                <ol className="space-y-2 text-small text-k-body">
                  {points.map((p, i) => (
                    <li key={`${p.name}-${i}`} className="flex items-center gap-2">
                      <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-k-accent text-caption font-semibold text-k-on-accent">
                        {i + 1}
                      </span>
                      {p.name}
                    </li>
                  ))}
                  {lines.map((l) => (
                    <li key={`line-${l.name}`} className="flex items-center gap-2">
                      <span role="img" aria-label="Route" className="inline-flex h-6 w-6 shrink-0 items-center justify-center text-k-accent-deep">
                        <Icon name="wave" className="h-5 w-5" />
                      </span>
                      {l.name}
                    </li>
                  ))}
                </ol>
              </div>
            </section>
          )}

          {(inclusions.length > 0 || exclusions.length > 0) && (
            <section className="mt-12 grid gap-4 md:grid-cols-2" aria-label="What's included">
              {inclusions.length > 0 && (
                <div className="rounded-card border border-k-line bg-k-card p-5 shadow-e1">
                  <h2 className="text-h3 text-k-ink">Included</h2>
                  <ul className="mt-3 space-y-2">
                    {inclusions.map((x) => (
                      <li key={x} className="flex gap-2 text-small text-k-body">
                        <Icon name="check" className="mt-0.5 h-4 w-4 shrink-0 text-k-success" /> {x}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {exclusions.length > 0 && (
                <div className="rounded-card border border-k-line bg-k-card p-5 shadow-e1">
                  <h2 className="text-h3 text-k-ink">Not included</h2>
                  <ul className="mt-3 space-y-2">
                    {exclusions.map((x) => (
                      <li key={x} className="flex gap-2 text-small text-k-body">
                        <Icon name="close" className="mt-0.5 h-4 w-4 shrink-0 text-k-muted" /> {x}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </section>
          )}
        </article>

        <aside className="hidden lg:col-span-4 lg:block">
          <div className="sticky top-[calc(var(--tp-header-h)+24px)]">{aside}</div>
        </aside>
      </div>

      {after}

      {ribbon && (
        <PhotoRibbon id={ribbon.id} title="More from this trip" label={`More photos from ${t.title}`} items={ribbonItems} cvHeight={440} />
      )}
    </>
  );
}
