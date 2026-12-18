// AA-1344 (S300 UI audit C5) — an agency tenant's tour page (/{slug}/tours/{tour}) in the AA tour page's own layout
// (components/site/TourBody.tsx): gallery, facts, the day-by-day timeline (the agency's "Day N" blocks, lib/tenantTours.ts
// itineraryDays; other text collapsed under "Full itinerary"), the sticky "Make it yours" card with the agency's
// from-price or "Price on request", "Send to {agency}" (AA-1439), a sticky bar on a phone, the agency's legal links and its "Use of
// AI" terms. The page around it (app/[tenant]/tours/[tour]/page.tsx) renders the agency bar and brand tokens. Nothing
// of Adventure Asia's: no header, footer, breadcrumb, label, price, reassurances, CTA band, structured data or mark.
import TourBody, { TripActionsBar } from "@/components/site/TourBody";
import AgencyFromPrice from "@/components/site/AgencyFromPrice";
import type { TourDetail } from "@/lib/catalogTypes";
import type { TenantTextMarkAttrs } from "@/lib/tenantTours";
import { ButtonLink, Icon } from "@/ui";

export type AgencyTourMode = {
  slug: string;
  name: string;
  /** The agency's planner with this tour, and the same opening on the trip to send it (lib/tenantTours.ts). */
  planHref: string;
  askHref: string;
  legal: { links: readonly { href: string; label: string }[]; termsAi: string };
  /** The machine-readable mark of the agency's AI-written text (lib/tenantTours.ts tenantTextMark). */
  textMark: TenantTextMarkAttrs;
};

function AgencyCtaCard({ t, agency }: { t: TourDetail; agency: AgencyTourMode }) {
  return (
    <section aria-labelledby="make-it-yours" className="rounded-panel border border-k-line bg-k-card p-6 shadow-e3" data-testid="tenant-tour-cta">
      <h2 id="make-it-yours" className="font-script text-script-sm text-k-ink">Make it yours</h2>
      {/* The agency's OWN from-price (its CRM, AA-1152), else "Price on request" once the read answered. */}
      <AgencyFromPrice slug={agency.slug} sourceId={t.source_id} agency={agency.name} onRequest />
      <p className="mt-3 text-small text-k-muted">
        Start from this itinerary on the map, change what you like, and {agency.name} confirms every detail and price in
        your quote.
      </p>
      <div className="mt-6 flex flex-col gap-2">
        <ButtonLink href={agency.planHref} variant="primary" size="lg" className="min-h-12" data-testid="tenant-tour-plan">
          <Icon name="route" className="h-4 w-4" /> Customise this trip
        </ButtonLink>
        <ButtonLink href={agency.askHref} variant="secondary" size="lg" className="min-h-12">
          <Icon name="chat" className="h-4 w-4" /> Send to {agency.name}
        </ButtonLink>
      </div>
    </section>
  );
}

// A tour without any photo: a quiet tile in the agency's own tokens with the tour's title (never the AA motif).
function AgencyNoPhoto({ t }: { t: TourDetail }) {
  return (
    <div className="flex h-full w-full items-end bg-k-accent-tint p-6">
      <p className="max-w-[40ch] text-h3 text-k-accent-deep">{t.title}</p>
    </div>
  );
}

export default async function AgencyTourView({ t, agency }: { t: TourDetail; agency: AgencyTourMode }) {
  return (
    <div className="aa-site pb-[calc(80px+env(safe-area-inset-bottom))] lg:pb-0">
      <main id="main">
        <TourBody
          t={t}
          aiMark={agency.textMark}
          guide={agency.name}
          termsAi={agency.legal.termsAi}
          collapseText
          titleTestId="tenant-tour-title"
          noPhoto={<AgencyNoPhoto t={t} />}
          top={
            <div className="mx-auto max-w-page px-gutter pb-3 pt-4">
              <a href={`/${agency.slug}/plan`} className="aa-focus inline-flex min-h-8 items-center gap-1 text-small text-k-muted hover:text-k-accent-deep">
                <Icon name="chevron-left" className="h-4 w-4" />
                Back to the planner
              </a>
            </div>
          }
          aside={<AgencyCtaCard t={t} agency={agency} />}
        />
      </main>

      <TripActionsBar plan={agency.planHref} ask={agency.askHref} askLabel={`Send to ${agency.name}`} />

      <footer className="mx-auto max-w-page border-t border-k-line px-gutter py-6 text-caption text-k-muted" data-testid="tenant-tour-legal">
        <ul className="flex flex-wrap gap-4">
          {agency.legal.links.map((l) => (
            <li key={l.href}>
              <a href={l.href} className="aa-focus underline-offset-2 hover:text-k-ink hover:underline">{l.label}</a>
            </li>
          ))}
          <li>
            <a href={agency.legal.termsAi} className="aa-focus underline-offset-2 hover:text-k-ink hover:underline">Use of AI</a>
          </li>
        </ul>
      </footer>
    </div>
  );
}
