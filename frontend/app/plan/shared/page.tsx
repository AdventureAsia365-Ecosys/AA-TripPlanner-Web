// AA-1041 (R7 item 6) — /plan/shared#v=1&s=<ids>: the read-only share / print view of a trip. The trip is in the
// fragment (component ids only, lib/shareTrip.ts), so this page is the same for everyone and holds nothing personal.
import type { Metadata } from "next";
import Header from "@/components/Header";
import SharedTripView from "@/components/SharedTripView";
import { sharedTripMetadata } from "@/lib/brand";

// AA-1347: the link preview (og:title, og:image) and noindex (a plan someone shared stays out of search results).
export const metadata: Metadata = sharedTripMetadata(null);

export default function SharedTripPage() {
  return (
    <div className="min-h-full bg-k-bg">
      <div className="tp-no-print">
        <Header />
      </div>
      <SharedTripView planHref="/plan" agencyName={null} />
    </div>
  );
}
