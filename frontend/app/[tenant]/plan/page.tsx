// AA-1038 R5 slice 2 (root ADR 0019 d10) — /{slug}/plan: the map planner of one agency tenant, on the existing host.
// The slug is resolved on the server (lib/tenantSite.ts, CIS view catalog.v_tenant_tripplanner_v1): only a served
// tenant opens the planner; an unknown slug, a tenant without the TripPlanner add-on or a suspended one is the 404
// page; a lookup that cannot answer throws to app/[tenant]/error.tsx (retryable, never the 404). The planner then
// names the tenant on every /api/trip call and the BFF signs it for the Lambda. The bare /plan stays the demo tenant.
// AA-1038 slice 3: the tenant's theme tokens (CIS site settings, through the view) go through the kit core brand-token
// layer (ui/core/brandTheme.ts, root ADR 0016 amendment): one <style> block over the accent family of --aa-*, checked
// for contrast, so every planner surface follows the agency's brand with no per-page variant. The agency's name and
// the BO-8 badge flag reach the trip panel (lead form, "Powered by Adventure Asia" only when tp.branding is on).
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import PlannerApp, { type PlannerStart } from "../../plan/PlannerApp";
import { parseIntent } from "@/lib/planIntent";
import { getPlannerSettings, getTenantTours } from "@/lib/catalog";
import { isTenantSlug, resolveTenant, type TenantSite } from "@/lib/tenantSite";
import { agencyIcons } from "@/lib/agencyIcon";
import { agencyOpening, mapAsked, opensATrip } from "@/lib/agencyStart";
import { isAgencyPlanner } from "@/lib/leadForm";
import { PHOTO_PROXY_PREFIX } from "@/lib/photoResolve";
import { TOUR_PAGE_SIZE, tenantToursPath } from "@/lib/tenantTours";
import type { PlanIntent } from "@/lib/useTrip";
import { agencyBrandCss } from "@/lib/tenantBrand";
import { plannerLang } from "@/lib/planner.messages";

type Props = {
  params: Promise<{ tenant: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

// AA-1115: the agency's name comes from the /{slug} layout's title template ("Trip planner · <agency>").
export const metadata: Metadata = {
  title: "Trip planner",
  // Personal planning state: keep it out of search results (as /plan).
  robots: { index: false, follow: false },
};

// AA-1343: with no trip asked for, an agency's planner opens on the agency's own tours, read here with the page's other
// cached reads. AA's catalogue tenant and a link to one tour or a shared trip read nothing and open the planner.
async function opening(site: TenantSite, intent: PlanIntent, view: string | string[] | undefined): Promise<{
  start: PlannerStart | null;
  intent: PlanIntent;
}> {
  const path = tenantToursPath(site.slug, new URLSearchParams({ limit: String(TOUR_PAGE_SIZE) }));
  if (!path || !isAgencyPlanner(site.slug) || opensATrip(intent)) return { start: null, intent };
  const res = await getTenantTours(path, site.tenant_id);
  const o = agencyOpening(intent, res.ok ? res.data : null, mapAsked(view));
  // AA-1486: the logo is served from this origin (next.config.mjs proxies /photo-cdn to the photo CDN).
  const logo = site.logo && {
    src: `${PHOTO_PROXY_PREFIX}/${site.logo.path}`, width: site.logo.width, height: site.logo.height,
  };
  const start = o.start && { data: o.start, icon: agencyIcons(site).icon[0].url, logo, intro: site.intro };
  return { start, intent: o.intent };
}

export default async function TenantPlanPage({ params, searchParams }: Props) {
  const { tenant } = await params;
  if (!isTenantSlug(tenant)) notFound();
  const site = await resolveTenant(tenant);
  if (!site) notFound();
  const brand = agencyBrandCss(site);
  // AA-1223: the planner settings' range; AA-1264: and the hand-off switch (the planner's end action). AA-1186: the
  // planning chat follows the agency's own answer (site.plan_chat), never the plain planner's.
  const sp = await searchParams;
  const [{ dayRange, advisorDemo }, { start, intent }] = await Promise.all([
    getPlannerSettings(),
    opening(site, parseIntent(sp), sp.view),
  ]);
  return (
    <>
      {brand && <style data-testid="tenant-brand">{brand}</style>}
      <PlannerApp
        intent={{ ...parseIntent(sp, dayRange), country: intent.country, advisorDemo }}
        start={start}
        planChat={site.plan_chat}
        tenantSlug={site.slug}
        agency={{ name: site.name, brandingBadge: site.branding_badge }}
        lang={plannerLang(site.locale)}
      />
    </>
  );
}
