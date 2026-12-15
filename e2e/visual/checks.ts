// S313 — the decision logic of three checks of the visual run (visual.spec.ts). Pure functions (no Playwright import), so
// frontend/lib/s313VisualChecks.test.ts (CI: npm test, every PR) tests them on samples without a browser.

const SIGN_IN = /(^|\/)(sign-?in|log-?in|sso|sso-api|oauth2?|authorize)(\/|$)/i;
const bare = (path: string) => path.replace(/\/+$/, "") || "/";

/**
 * Where the page landed when that is not the page asked for, else null. A redirect to a sign-in page answers 200 too
 * (S258: 40 captures of vercel.com/sso-api passed as pages), so host and path must match; query and fragment may differ.
 */
export function landedElsewhere(wanted: string, landed: string): string | null {
  const w = new URL(wanted);
  const l = new URL(landed);
  if (l.origin === w.origin && bare(l.pathname) === bare(w.pathname) && !SIGN_IN.test(l.pathname)) return null;
  return `${l.origin}${l.pathname}`; // never the query: a sign-in URL carries state there
}

/** The icon a browser fetches: the first `<link rel~=icon>`, or /favicon.ico when the page has none. */
export function iconUrl(hrefs: (string | null)[], pageUrl: string): string {
  const href = hrefs.find((h) => h);
  return new URL(href ?? "/favicon.ico", pageUrl).toString();
}

/** What is wrong with the icon's answer, or null. Headless Chromium never requests the icon, so a 404 shows nowhere. */
export function iconProblem(status: number, contentType: string | undefined): string | null {
  if (status !== 200) return `HTTP ${status}`;
  return /^image\//i.test(contentType ?? "") ? null : `content type ${contentType || "missing"}, not an image`;
}

/** One form control inside a row that scrolls sideways, in viewport pixels, the row at its start (scrollLeft 0). */
export interface ControlInRow {
  row: string;
  control: string;
  /** The row is meant to scroll sideways: it carries data-scroll-rail. */
  rail: boolean;
  rowLeft: number;
  rowRight: number;
  left: number;
  right: number;
}

/** Form controls a visitor cannot see without scrolling their row sideways (S255: the home search hid its button). */
export function hiddenControls(controls: ControlInRow[], allow: { match: string }[] = []): string[] {
  return controls
    .filter((c) => !c.rail && !allow.some((a) => c.row.includes(a.match)))
    .filter((c) => c.left < c.rowLeft - 1 || c.right > c.rowRight + 1)
    .map((c) => `${c.control} in ${c.row}: ${Math.round(Math.max(c.right - c.rowRight, c.rowLeft - c.left))} px out of view`);
}
