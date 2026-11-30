// AA-812 — tour page (PDP), SSR + ISR from the CIS catalog (contract catalog.tour v1) through the
// browse Lambda. AA-1029: the "from" price comes only from AA-Booking (contract price.from.v1, read by the browse
// Lambda): the suggested retail price per person for 2 travellers. Without one no price is shown, never invented.
// AA-995 "Golden Hour" (spec §4.3): solid navy header → breadcrumb → gallery (the LCP: a swipe strip below md, a
// 1 + 2 mosaic from md; the first photo resolved to its CDN URL on the server) → title block, key facts, activity
// chips → highlights → day-by-day timeline → where you go → included / not included, next to a sticky "Make it yours"
// card (lg) or above a sticky bottom bar (below lg) → navy CTA band (long itineraries) → "More from this trip" ribbon
// (>= 8 unique photos after the gallery's 3). Same single catalog read as before; "Similar tours" is not built (it would add
// a browse read per tour page, spec R11). AA-1181 (b): the body is components/site/TourDetailView.tsx, shared with the
// TripPlanner preview of an unpublished hand-made tour (app/preview/tours/[token]/page.tsx).
import type { Metadata } from "next";
import { notFound, permanentRedirect } from "next/navigation";
import TourDetailView from "@/components/site/TourDetailView";
import { getTour } from "@/lib/catalog";
import { clip, coverAlt } from "@/lib/text";

// Route segment config must be a literal (Next 15 reads it statically and fails the build on an
// imported constant). Keep it equal to CATALOG_REVALIDATE_S (lib/segmentConfig.test.ts checks).
export const revalidate = 1800;

// Pages are rendered on first request and cached (ISR); nothing is pre-built at deploy time.
export function generateStaticParams() {
  return [];
}

// Next 15: route params arrive as a Promise (async request APIs).
type Props = { params: Promise<{ slug: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { slug } = await params;
  const res = await getTour(slug.toLowerCase());
  if (!res.ok) return { title: "Tour", robots: { index: false } };
  const t = res.data;
  const description = clip(t.summary || t.subtitle || t.description || `${t.title} — an Adventure Asia tour.`);
  return {
    title: `${t.title}${t.country ? ` — ${t.country}` : ""}`,
    description,
    alternates: { canonical: `/tours/${t.slug}` },
    // A retired tour keeps its page for old links but leaves search results (and the sitemap).
    ...(t.lifecycle_stage === "retired" ? { robots: { index: false, follow: true } } : {}),
    openGraph: {
      title: t.title,
      description,
      type: "website",
      url: `/tours/${t.slug}`,
      // A destination fallback cover keeps its "destination photo" alt here too.
      images: t.cover_url ? [{ url: t.cover_url, alt: coverAlt(t) }] : undefined,
    },
  };
}

export default async function TourSlugPage({ params }: Props) {
  const { slug } = await params;
  // Slugs are lowercase; /tours/Hanoi-And-... moves to the canonical URL instead of a 404.
  const lower = slug.toLowerCase();
  if (lower !== slug) permanentRedirect(`/tours/${lower}`);
  const res = await getTour(slug);
  if (!res.ok) {
    // AA-986 L6: a retired tour is answered 410 by proxy.ts; until its 30-min list catches up, a 410 from the
    // browse Lambda shows the not-found page (404) rather than an error.
    if (res.status === 404 || res.status === 410) notFound();
    throw new Error(`tour read failed (${res.status})`);
  }
  const t = res.data;
  // The slug follows the title; an old link resolves by its source-id suffix and moves here.
  if (t.slug !== slug) permanentRedirect(`/tours/${t.slug}`);

  return <TourDetailView t={t} />;
}
