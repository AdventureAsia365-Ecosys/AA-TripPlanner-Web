// AA-1094 (root ADR 0019 d10, S278 audit M20 / M21) — /{slug}/tours/{tour}: one tour on an agency tenant's own site,
// with the agency's own text (CIS view catalog.v_tenant_tour_v1 through the browse Lambda) under the agency's brand:
// its trading name in the bar, its brand tokens (the same kit core brand-token block as /{slug}/plan), no Adventure
// Asia logo, no AA price (the agency is the merchant of record) and no account link (travellers are guests, d11).
// AA-1152 (B2 option C): the agency's OWN "from" price when its CRM publishes one (components/site/AgencyFromPrice.tsx).
// The planner's tour list on /{slug}/plan opens these pages; "Plan this trip" goes back to the agency's planner.
// AA-1130 (S283 audit T1): the call to action also sits near the top, under the facts ("Make it yours", like the AA
// tour page's card), so it is not 5,000 px down after a long itinerary; the page ends with the agency's own Privacy
// and Terms links (the agency bar carries them too) and the AI notice links the agency's "Use of AI" terms.
// An unknown or unserved slug, a tour the agency did not make its own, or one AA no longer serves is the 404 page; a
// lookup that cannot answer throws to app/[tenant]/error.tsx (retryable). An older tour slug (a title change) answers
// 308 to the current one, as the AA tour pages do.
// AA-1344 (S300 UI audit C5): the body is the AA tour page's own (components/site/TourBody.tsx through AgencyTourView):
// gallery, facts (a valid <dl>), day-by-day timeline (the agency's "Day N" blocks), "Make it yours" card with the
// agency's from-price or "Price on request", a sticky bar on a phone, the agency's legal links. Was a thinner one-off
// layout with an invalid <dl> and the itinerary as one wall of text.
import type { Metadata } from "next";
import { notFound, permanentRedirect } from "next/navigation";
import Header from "@/components/Header";
import AgencyTourView from "@/components/site/AgencyTourView";
import { getTenantTour } from "@/lib/catalog";
import { clip } from "@/lib/text";
import { isTenantSlug, resolveTenant } from "@/lib/tenantSite";
import { tenantPlanHref, tenantTextMark, tenantTourDetail, tenantTourPath } from "@/lib/tenantTours";
import { legalPaths } from "@/lib/legal";
import { agencyBrandCss } from "@/lib/tenantBrand";

type Props = { params: Promise<{ tenant: string; tour: string }> };

async function load(tenant: string, tour: string) {
  if (!isTenantSlug(tenant)) return null;
  const site = await resolveTenant(tenant);
  const path = site ? tenantTourPath(site.slug, tour.toLowerCase()) : null;
  if (!site || !path) return null;
  const res = await getTenantTour(path, site.tenant_id);
  if (!res.ok) {
    if (res.status === 404) return null;
    throw new Error(`tenant tour unavailable (${res.status})`);
  }
  return { site, t: res.data };
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { tenant, tour } = await params;
  const found = await load(tenant, tour).catch(() => null);
  if (!found) return { title: "Tour", robots: { index: false, follow: false } };
  const { t } = found;
  return {
    // AA-1115: "· <agency>" comes from the /{slug} layout's title template.
    title: t.seo_title || t.title,
    description: clip(t.seo_meta || t.summary || t.subtitle || t.title),
    // An agency's site is not indexed yet (canonical URLs per tenant are a later slice).
    robots: { index: false, follow: true },
  };
}

export default async function TenantTourPage({ params }: Props) {
  const { tenant, tour } = await params;
  const found = await load(tenant, tour);
  if (!found) notFound();
  const { site, t } = found;
  if (t.slug !== tour) permanentRedirect(`/${site.slug}/tours/${t.slug}`);
  const brand = agencyBrandCss(site);
  const legal = legalPaths(site.slug);
  const agency = {
    slug: site.slug,
    name: site.name,
    planHref: tenantPlanHref(site.slug, t),
    askHref: tenantPlanHref(site.slug, t, true),
    legal: { links: legal.links, termsAi: legal.termsAi },
    textMark: tenantTextMark(t.ai),
  };

  return (
    <div className="min-h-screen bg-k-bg text-k-ink" data-testid="tenant-tour-page">
      {brand && <style data-testid="tenant-brand">{brand}</style>}
      <Header agency={{ slug: site.slug, name: site.name }} />
      <AgencyTourView t={tenantTourDetail(t)} agency={agency} />
    </div>
  );
}
