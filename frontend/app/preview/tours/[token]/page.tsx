// AA-1181 (b) — /preview/tours/<token>: a hand-made tour on TripPlanner before it is published, laid out exactly like
// its public tour page (components/site/TourDetailView.tsx) but from the draft CIS serves for a signed, short-lived
// link (lib/tourPreview.ts; CIS GET /content/tour-previews/{token}, contract catalog.tour.preview v1). A visible
// "Preview — not published" banner, no booking, planner or advisor action, no structured data. Never indexed or cached:
// robots meta noindex here, X-Robots-Tag noindex + Cache-Control no-store + Referrer-Policy no-referrer on /preview/*
// (next.config.mjs), /preview/ disallowed in robots.txt (lib/siteMode.ts), rendered per request (force-dynamic).
// An invalid, expired or stale link (the tour changed since the link was made) is the friendly 404 of this segment
// (./not-found.tsx); CIS not answering is the retryable error page (./error.tsx).
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import TourDetailView from "@/components/site/TourDetailView";
import { getTourPreview, previewTourDetail } from "@/lib/tourPreview";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Tour preview (not published)",
  robots: { index: false, follow: false, nocache: true, googleBot: { index: false, follow: false } },
  referrer: "no-referrer",
};

type Props = { params: Promise<{ token: string }> };

export default async function TourPreviewPage({ params }: Props) {
  const { token } = await params;
  const res = await getTourPreview(token);
  if (!res.ok) {
    if (res.reason === "unavailable") throw new Error("tour preview unavailable");
    notFound();
  }
  return <TourDetailView t={previewTourDetail(res.doc)} preview={{ expiresAt: res.doc.preview.expires_at }} />;
}
