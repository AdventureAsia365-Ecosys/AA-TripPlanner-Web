// AA-1181 (b) — the 404 of a TripPlanner preview link that is not valid, has expired, or shows a draft that changed
// since the link was made (lib/tourPreview.ts). One friendly page for the three: the link is a staff review aid, and
// telling a made-up link apart from an expired one helps nobody else.
import PageIntro from "@/components/site/PageIntro";
import SiteFooter from "@/components/site/SiteFooter";
import SiteHeader from "@/components/site/SiteHeader";
import { ButtonLink } from "@/ui";

export default function PreviewNotFound() {
  return (
    <div className="aa-site" data-testid="preview-not-found">
      <SiteHeader />
      <main id="main">
        <PageIntro
          narrow
          kicker="Tour preview"
          title="This preview link no longer works"
          lead="Preview links work for a short time only, and only until the tour is changed. Make a new link with Preview on TripPlanner in the content workspace."
        >
          <div className="flex flex-col justify-center gap-3 sm:flex-row">
            <ButtonLink href="/" variant="on-dark" size="lg" className="min-h-12">Home</ButtonLink>
          </div>
        </PageIntro>
      </main>
      <SiteFooter />
    </div>
  );
}
