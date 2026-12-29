"use client";

// AA-1486: the mark beside the agency's name on its start page. The agency's own logo (stored by CIS, served from this
// origin through /photo-cdn) sits on a white plate in both themes, so a dark transparent logo stays readable. No logo,
// or a file that does not load, shows the icon the page always had (lib/agencyIcon.ts). Decorative: the name is next
// to it.
import { useCallback, useState } from "react";

export type AgencyLogoImage = { src: string; width: number; height: number };

export default function AgencyMark({ logo, icon }: { logo: AgencyLogoImage | null; icon: string }) {
  // The URL that failed, so a new logo is tried again.
  const [failed, setFailed] = useState<string | null>(null);
  const src = logo?.src ?? null;
  // The server sends the <img>, so it can fail before React listens for onError.
  const onMount = useCallback((img: HTMLImageElement | null) => {
    if (img?.complete && img.naturalWidth === 0) setFailed(src);
  }, [src]);
  if (!logo || failed === src) {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={icon} alt="" width={48} height={48} className="h-12 w-12 shrink-0" />;
  }
  return (
    <span className="tp-logo-plate shrink-0 rounded-tile border border-k-line p-2" data-testid="agency-logo">
      {/* eslint-disable-next-line @next/next/no-img-element -- a small file CIS already sized */}
      <img ref={onMount} src={logo.src} alt="" width={logo.width} height={logo.height} onError={() => setFailed(src)}
        className="h-12 w-auto max-w-[200px] object-contain" />
    </span>
  );
}
