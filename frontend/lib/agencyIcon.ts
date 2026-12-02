// AA-1224 (S300 UI audit X-1) — the favicon of an agency's site (every page under /{slug}, and its own domain).
//
// The root app/icon.svg is Adventure Asia's logo mark (the gold mountain lines on navy). It was the tab, bookmark and
// home-screen icon of every agency page, next to the agency's name. An agency page now gets its own icon: the first
// letter or digit of the agency's name on its accent (the kit's neutral slate when its theme sets no usable accent,
// ui/core/brandTheme.ts tenantTheme), the label colour picked for contrast by the kit. It is an inline SVG data URL,
// so it needs no route: it works on our host and on the agency's own domain alike (proxy.ts maps only page paths).
// The /{slug} layout sets it (app/[tenant]/layout.tsx); the AA-hosted demo tenant keeps AA's icon.
import { onColour, resolveBrandTheme, tenantTheme } from "../ui/core/brandTheme.ts";

/** The letter shown: the first letter or digit of the name, upper case; none when the name has neither. */
export function agencyInitial(name: string): string | null {
  const m = name.match(/[\p{L}\p{N}]/u);
  return m ? m[0].toLocaleUpperCase("en") : null;
}

/** The icon as SVG text: a rounded square in the accent, the initial (or a small map pin) in the label colour. */
export function agencyIconSvg(site: { name: string; theme: unknown }): string {
  const light = resolveBrandTheme(tenantTheme(site.theme)).light;
  const accent = light.accent as string;
  const label = light["on-accent"] ?? onColour(accent);
  const initial = agencyInitial(site.name);
  const mark = initial
    ? `<text x="32" y="44" text-anchor="middle" font-family="system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif" ` +
      `font-size="34" font-weight="600" fill="${label}">${initial}</text>`
    : `<path d="M32 14a12 12 0 0 0-12 12c0 9 12 24 12 24s12-15 12-24a12 12 0 0 0-12-12Zm0 7a5 5 0 1 1 0 10a5 5 0 0 1 0-10Z" ` +
      `fill="${label}"/>`;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" ` +
    `fill="${accent}"/>${mark}</svg>`;
}

/** The `icons` metadata of an agency's pages (replaces the root layout's app/icon.svg). */
export function agencyIcons(site: { name: string; theme: unknown }) {
  const url = `data:image/svg+xml,${encodeURIComponent(agencyIconSvg(site))}`;
  return { icon: [{ url, type: "image/svg+xml" }], shortcut: [{ url, type: "image/svg+xml" }] };
}
