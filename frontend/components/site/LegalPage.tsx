// AA-886 — shell of the legal pages (/privacy, /terms): kit header and footer, a draft banner that is
// always visible while counsel has not approved the text, and a readable single column.
// AA-1346: the body is the kit LegalDocument (draft banner, "In brief", contents, sections).
// AA-995: opens with the Golden Hour title band (PageIntro: breadcrumb, h1, version line).
import type { ReactNode } from "react";
import Link from "next/link";
import PageIntro from "@/components/site/PageIntro";
import SiteFooter from "@/components/site/SiteFooter";
import SiteHeader from "@/components/site/SiteHeader";
import { LEGAL_DRAFT_LABEL, LEGAL_STICKY_TOP, LEGAL_UPDATED, LEGAL_VERSION } from "@/lib/legal";
import { AA_LEGAL_CONTACT_EMAIL } from "@/lib/brand";
import { Icon } from "@/ui";
import { LegalDocument, type LegalBrief } from "@/ui/core/LegalDocument";
import { LegalAiFacts, LegalSection } from "./LegalSection";

export function DraftBanner() {
  return (
    <div
      role="note"
      data-testid="legal-draft-banner"
      className="flex items-start gap-3 rounded-card border border-k-accent-border bg-k-accent-tint px-4 py-3 text-small text-k-body"
    >
      <Icon name="info" className="mt-0.5 h-5 w-5 shrink-0 text-k-accent-deep" />
      <div>
        <p className="font-semibold uppercase tracking-[0.04em] text-k-accent-deep">{LEGAL_DRAFT_LABEL}</p>
        <p className="mt-1">
          This is a working draft. Adventure Asia&apos;s legal counsel has not reviewed or approved it, and it
          may change before the Trip Planner launches. Parts marked [to be confirmed] are still open. Questions:{" "}
          <a href={`mailto:${AA_LEGAL_CONTACT_EMAIL}`} className="font-semibold text-k-accent-deep hover:underline">
            {AA_LEGAL_CONTACT_EMAIL}
          </a>
          .
        </p>
      </div>
    </div>
  );
}

// AA-1115: the section component lives in ./LegalSection.tsx (an agency's legal pages use it too, without this shell).
export { LegalAiFacts, LegalSection };

export default function LegalPage({
  title,
  intro,
  inBrief,
  otherPage,
  children,
}: {
  title: string;
  intro: ReactNode;
  /** Sentences of the page, word for word, each with its section (lib/legal.test.ts compares them). */
  inBrief: readonly LegalBrief[];
  otherPage: { href: string; label: string };
  children: ReactNode;
}) {
  return (
    <div className="aa-site">
      <SiteHeader />
      <main id="main">
        <PageIntro title={title} crumbs={[{ href: "/", label: "Home" }]} lead={`${LEGAL_VERSION} · last updated ${LEGAL_UPDATED}`} />
        <div className="mx-auto max-w-page px-gutter pb-section pt-10">
          <LegalDocument
            size="reading"
            stickyTop={LEGAL_STICKY_TOP}
            notice={<DraftBanner />}
            intro={intro}
            inBrief={inBrief}
            footer={
              <p className="mt-10 border-t border-k-line pt-4 text-small text-k-muted">
                See also our{" "}
                <Link href={otherPage.href} className="font-semibold text-k-accent-deep hover:underline">
                  {otherPage.label}
                </Link>
                .
              </p>
            }
          >
            {children}
          </LegalDocument>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
