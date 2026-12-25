// AA-1041 (R7 item 6) — /plan/shared#v=1&s=<ids>: the read-only share / print view of a trip. The trip is in the
// fragment (component ids only, lib/shareTrip.ts), so this page is the same for everyone and holds nothing personal.
import type { Metadata } from "next";
import { connection } from "next/server";
import Header from "@/components/Header";
import SharedTripView from "@/components/SharedTripView";
import { sharedTripMetadata, sharedTripWording } from "@/lib/brand";
import { getPlannerSettings } from "@/lib/catalog";
import { rendersOnRequest } from "@/lib/renderMode";

// The wording (a CIS setting) is read on the server, cached like the catalog reads (ISR; per request in the ECS image).
export const revalidate = 1800;

// AA-1347: the link preview (og:title, og:image) and noindex (a plan someone shared stays out of search results).
export async function generateMetadata(): Promise<Metadata> {
  return sharedTripMetadata(null, (await getPlannerSettings()).sharedTrip);
}

export default async function SharedTripPage() {
  if (rendersOnRequest()) await connection();
  const wording = sharedTripWording((await getPlannerSettings()).sharedTrip, null);
  return (
    <div className="min-h-full bg-k-bg">
      <div className="tp-no-print">
        <Header />
      </div>
      <SharedTripView planHref="/plan" agencyName={null} wording={wording} />
    </div>
  );
}
