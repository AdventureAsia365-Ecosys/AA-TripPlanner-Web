// e2e/visual/tokens.ts — S309: the kit colour a spec expects is read from the kit's own token file
// (frontend/ui/core/tokens.css, synced from the CIS canonical copy), never typed into the spec. A spec that pinned
// "rgb(31, 41, 51)" (the light --aa-ink before the S308 v2 visual refresh) went red on main for 13 h after the kit
// sync changed the token to #18212C, while the page itself was right. frontend/lib/visualTokens.test.ts checks this
// parser on the real file and that no spec here types an rgb() colour again.
import { readFileSync } from "node:fs";

const TOKENS_CSS = new URL("../../frontend/ui/core/tokens.css", import.meta.url);

/** The body of the light theme block (`:root, [data-theme="light"] { ... }`) of a tokens.css text. */
export function lightBlock(css: string): string {
  const start = css.search(/:root,\s*\[data-theme="light"\]\s*\{/);
  if (start < 0) throw new Error('tokens.css: no ":root, [data-theme=\\"light\\"]" block');
  const open = css.indexOf("{", start);
  const close = css.indexOf("}", open);
  if (close < 0) throw new Error("tokens.css: the light theme block is not closed");
  return css.slice(open + 1, close);
}

/** "#RRGGBB" (or "#RGB") -> "rgb(r, g, b)", the form getComputedStyle answers. */
export function hexToRgb(hex: string): string {
  let h = hex.replace(/^#/, "");
  if (h.length === 3) h = h.split("").map((c) => c + c).join("");
  if (!/^[0-9a-fA-F]{6}$/.test(h)) throw new Error(`not a hex colour: ${hex}`);
  const n = parseInt(h, 16);
  return `rgb(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255})`;
}

/** The computed-style colour of a light theme token, e.g. lightTokenRgb("ink") for --aa-ink. */
export function lightTokenRgb(name: string, css: string = readFileSync(TOKENS_CSS, "utf8")): string {
  const m = lightBlock(css).match(new RegExp(`--aa-${name}\\s*:\\s*(#[0-9a-fA-F]{3,6})\\b`));
  if (!m) throw new Error(`tokens.css: the light theme has no hex --aa-${name}`);
  return hexToRgb(m[1]);
}
