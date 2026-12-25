// AA-1041 (R7 item 6) — /{slug}/plan/shared#…: an agency tenant's read-only share / print view of a trip. Same tenant
// resolution as /{slug}/plan (lib/tenantSite.ts: only a served tenant; unknown, suspended or no TripPlanner add-on is
// the 404 page; a lookup that cannot answer throws to app/[tenant]/error.tsx), same brand-token layer, so the shared
// trip carries the agency's colours and name.
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import Header from "@/components/Header";
import SharedTripView from "@/components/SharedTripView";
import { sharedTripMetadata, sharedTripWording } from "@/lib/brand";
import { getPlannerSettings } from "@/lib/catalog";
import { isAgencyPlanner } from "@/lib/leadForm";
import { isTenantSlug, resolveTenant, type TenantSite } from "@/lib/tenantSite";
import { agencyBrandCss } from "@/lib/tenantBrand";

type Props = { params: Promise<{ tenant: string }> };

// The AA-hosted demo tenant is no agency: its shared page is worded like the plain /plan/shared.
const agencyOf = (site: TenantSite) => (isAgencyPlanner(site.slug) ? site : null);

// AA-1115: the agency's name comes from the /{slug} layout's title template ("Shared trip · <agency>"). AA-1347: and
// the link preview names the agency (lib/brand.ts sharedTripMetadata). A lookup that cannot answer keeps the layout's
// neutral metadata; the page throws it to error.tsx.
export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { tenant } = await params;
  const site = isTenantSlug(tenant) ? await resolveTenant(tenant).catch(() => null) : null;
  const served = site ? (await getPlannerSettings()).sharedTrip : null;
  return site ? sharedTripMetadata(agencyOf(site), served) : { title: "Shared trip", robots: { index: false, follow: false } };
}

export default async function TenantSharedTripPage({ params }: Props) {
  const { tenant } = await params;
  if (!isTenantSlug(tenant)) notFound();
  const site = await resolveTenant(tenant);
  if (!site) notFound();
  const brand = agencyBrandCss(site);
  const agencyName = agencyOf(site)?.name ?? null;
  const wording = sharedTripWording((await getPlannerSettings()).sharedTrip, agencyName);
  return (
    <div className="min-h-full bg-k-bg">
      {brand && <style data-testid="tenant-brand">{brand}</style>}
      <div className="tp-no-print">
        {/* AA-1115: the agency's bar (its name, no Adventure Asia logo), as on /{slug}/plan. */}
        <Header agency={{ slug: site.slug, name: site.name }} />
      </div>
      <SharedTripView planHref={`/${site.slug}/plan`} agencyName={agencyName} wording={wording} />
    </div>
  );
}
