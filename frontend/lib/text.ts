// AA-812 — small text helpers for catalog content (server and client safe).

// "Private guide\n- Transfers; Breakfast" → ["Private guide", "Transfers", "Breakfast"]
// AA-1345: a leading middle dot, square or round bullet ("· Breakfast", "▪ Breakfast") is a bullet too, so a row never
// shows the list's check icon and a second bullet.
export function splitLines(text: string | null | undefined): string[] {
  if (!text) return [];
  return text
    .split(/\r?\n|;|•/)
    .map((s) => s.replace(/^[\s\-*–—·▪◦‣●○■□➢►]+/, "").trim())
    .filter(Boolean);
}

export type ListKind = "included" | "excluded";

// AA-1345 (S300 UI audit T3 / L-2): a source's own section headings ("Included:", "Price excludes", "What's not
// included:") are not items. The kind a heading names; null for an ordinary line.
const HEADING =
  /^(?:what['’]?s\s+|what\s+is\s+|(?:the\s+)?(?:(?:tour|trip|package)\s+)?price\s+|(?:the\s+)?(?:tour|trip|package)\s+)?(not\s+included|included|includes?|inclusions?|excluded|excludes?|exclusions?)(?:\s+in\s+(?:the\s+)?(?:(?:tour|trip|package)\s+)?price)?\s*[:\-–—.]?$/i;
// A heading that opens a line which goes on with an item ("Included: airport transfers").
const HEADING_PREFIX = /^(?:price\s+)?(not\s+included|included|includes?|inclusions?|excluded|excludes?|exclusions?)\s*:\s*(.+)$/i;

function headingKind(word: string): ListKind {
  return /^(not\s+included|exclu)/i.test(word) ? "excluded" : "included";
}

/** The kind of section a line is a heading of ("Included:" → "included"), else null. */
export function listHeading(line: string): ListKind | null {
  const m = HEADING.exec(line.trim());
  return m ? headingKind(m[1]) : null;
}

/**
 * The items of a tour's Included (`kind` "included") or Not included ("excluded") text: splitLines without the
 * source's own heading lines. A line after a heading of the other kind belongs to the other list and is left out, so
 * an inclusions text that goes on with "Excluded:" never shows exclusions as included; a heading prefix on an item
 * ("Included: airport transfers") is dropped from the item.
 */
export function listItems(text: string | null | undefined, kind: ListKind): string[] {
  const out: string[] = [];
  let current: ListKind = kind;
  for (const line of splitLines(text)) {
    const heading = listHeading(line);
    if (heading) {
      current = heading;
      continue;
    }
    const prefixed = HEADING_PREFIX.exec(line);
    if (prefixed) {
      current = headingKind(prefixed[1]);
      if (current === kind) out.push(prefixed[2].trim());
      continue;
    }
    if (current === kind) out.push(line);
  }
  return out;
}

// First ~max chars on a word boundary, for meta descriptions.
export function clip(text: string | null | undefined, max = 160): string {
  const t = (text ?? "").replace(/\s+/g, " ").trim();
  if (t.length <= max) return t;
  const cut = t.slice(0, max - 1);
  return `${cut.slice(0, Math.max(cut.lastIndexOf(" "), max - 20))}…`;
}

// AA-837 (D12): every day-count label goes through these two, so a one-day tour reads "1 day",
// never "1 days".
export function formatDays(n: number): string {
  return `${n} ${n === 1 ? "day" : "days"}`;
}

// A min–max length ("3 to 5 days", "3–5 days"); a single length when both ends are equal ("1 day").
export function formatDayRange(min: number, max: number, sep = " to "): string {
  return min === max ? formatDays(min) : `${min}${sep}${max} days`;
}

export function daysText(n: number | null | undefined, raw?: string | null): string | null {
  if (n) return formatDays(n);
  return raw || null;
}

export function titleCase(v: string): string {
  return v.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

// Same rule as the backend's catalog.slugify (and catalog.v_tour.slug): lowercase, every run of
// characters outside [a-z0-9] becomes "-", trimmed. Takes a raw route param (URL-encoded or not).
export function slugify(raw: string): string {
  let text = raw;
  try {
    text = decodeURIComponent(raw);
  } catch {
    /* already decoded / malformed: use as is */
  }
  return text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

type CoverFields = {
  title: string;
  country?: string | null;
  cover_source?: string | null;
  cover_place?: string | null;
  cover_country?: string | null;
};

// AA-1345: the name of a fallback cover's place, with the place's OWN country when it is not the tour's (a place keeps
// its own country, and a stop across the border is valid): "Lumen Peak" on a tour of its country, "Lumen Peak,
// Arcadia" on a tour of another one. Never the tour's country next to a place of another country. Null when the cover
// is not a fallback.
export function coverPlaceLabel(t: Omit<CoverFields, "title">): string | null {
  if ((t.cover_source !== "destination" && t.cover_source !== "country") || !t.cover_place) return null;
  const own = t.cover_country?.trim();
  return own && own.toLowerCase() !== (t.country ?? "").trim().toLowerCase() ? `${t.cover_place}, ${own}` : t.cover_place;
}

// A ribbon caption of a fallback cover: "Lumen Peak · Arcadia", the place with its own country (the tour's when an
// older API sends no cover_country). Null when the cover is not a fallback.
export function coverCaption(t: Omit<CoverFields, "title">): string | null {
  if ((t.cover_source !== "destination" && t.cover_source !== "country") || !t.cover_place) return null;
  return [t.cover_place, t.cover_country?.trim() || t.country].filter(Boolean).join(" · ");
}

// Alt text for a tour cover. A fallback cover is a photo of a destination, not of the tour, so it
// is named as such ("Hanoi — destination photo") instead of carrying the tour's title.
export function coverAlt(t: CoverFields): string {
  const place = coverPlaceLabel(t);
  return place ? `${place} — destination photo` : t.title;
}

// Travel months for the month filter (value = 1-12, the browse API's `month`).
export const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
] as const;
