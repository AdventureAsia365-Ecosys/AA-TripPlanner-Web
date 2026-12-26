// AA-886: the draft legal pages exist, say they are drafts, stay out of search engines, and are linked
// from the site footer and from the contact form (the only form that collects personal data).
// Run: npm test (node --test with type stripping; no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { aiUse } from "./aiUse.ts";
import {
  ANTHROPIC_USAGE_POLICY_URL,
  LEGAL_DRAFT_LABEL,
  LEGAL_LINKS,
  PRIVACY_PATH,
  TERMS_AI_PATH,
  TERMS_PATH,
  legalPaths,
} from "./legal.ts";

const src = (rel: string) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

test("legal links are /privacy then /terms", () => {
  assert.deepEqual(
    LEGAL_LINKS.map((l) => l.href),
    [PRIVACY_PATH, TERMS_PATH],
  );
  assert.deepEqual([PRIVACY_PATH, TERMS_PATH], ["/privacy", "/terms"]);
});

test("the draft label says the text is not approved", () => {
  assert.match(LEGAL_DRAFT_LABEL, /draft/i);
  assert.match(LEGAL_DRAFT_LABEL, /legal review/i);
});

for (const page of ["app/privacy/page.tsx", "app/terms/page.tsx"]) {
  test(`${page} renders the legal shell (draft banner) and is noindex`, () => {
    const s = src(page);
    assert.match(s, /<LegalPage\b/, "page must use the LegalPage shell, which always shows the draft banner");
    assert.match(s, /robots:\s*\{\s*index:\s*false/, "a draft legal page must not be indexed");
  });
}

test("the legal shell always renders the draft banner", () => {
  const s = src("components/site/LegalPage.tsx");
  assert.match(s, /LEGAL_DRAFT_LABEL/);
  assert.match(s, /notice=\{<DraftBanner \/>\}/);
});

test("the site footer and the contact forms link the legal pages", () => {
  assert.match(src("components/site/SiteFooter.tsx"), /LEGAL_LINKS\.map\(/, "the site footer must render LEGAL_LINKS");
  // AA-1115: the planner's forms link the page's own legal pages (AA's, or an agency's /{slug}/privacy and /terms).
  for (const file of ["components/TripPanel.tsx", "components/LeadForm.tsx"]) {
    assert.match(src(file), /legal\.links\.map\(/, `${file} must render the page's legal links`);
  }
});

test("AA-1115: an agency's planner links the agency's own legal pages, AA's planner keeps /privacy and /terms", () => {
  assert.deepEqual(legalPaths(null), { privacy: PRIVACY_PATH, terms: TERMS_PATH, termsAi: TERMS_AI_PATH, links: LEGAL_LINKS });
  const a = legalPaths("quillmere-voyages");
  assert.equal(a.privacy, "/quillmere-voyages/privacy");
  assert.equal(a.terms, "/quillmere-voyages/terms");
  assert.equal(a.termsAi, "/quillmere-voyages/terms#ai");
  assert.deepEqual(a.links.map((l) => l.href), [a.privacy, a.terms]);
});

// AA-820 (S266): the "Use of AI" section names the model that writes the narration and links the Anthropic Usage
// Policy (root docs/legal/tenant-ai-schedule.md §2 (c)); travellers are end users, not tenants.
test("the terms' AI section names the writer and links the Anthropic Usage Policy", () => {
  assert.equal(ANTHROPIC_USAGE_POLICY_URL, "https://www.anthropic.com/legal/aup");
  const s = src("app/terms/page.tsx");
  const ai = s.slice(s.indexOf('<LegalSection id="ai"'), s.indexOf("</LegalSection>", s.indexOf('<LegalSection id="ai"')));
  const flat = ai.replace(/\s+/g, " ");
  assert.match(flat, /href=\{ANTHROPIC_USAGE_POLICY_URL\}/);
  assert.match(flat, /Anthropic&apos;s Claude, through Amazon Bedrock/);
  assert.match(flat, /Adventure Asia&apos;s own account/);
  assert.match(flat, /AI-written text is labelled as such/);
});

// AA-1346: every legal page shows the generated AI features in its "ai" section, and "In brief" makes no new promise:
// each line is a sentence of the section it links to, word for word.
const plain = (tsx: string) =>
  tsx
    .replace(/\{" "\}/g, " ")
    .split(/<[^>]+>/)
    .join("")
    .replace(/&apos;/g, "'")
    .replace(/\s+/g, " ");
const section = (s: string, id: string) => {
  const start = s.indexOf(`<LegalSection id="${id}"`);
  assert.notEqual(start, -1, `no section ${id}`);
  return s.slice(start, s.indexOf("</LegalSection>", start));
};

for (const page of ["app/privacy/page.tsx", "app/terms/page.tsx", "app/[tenant]/privacy/page.tsx", "app/[tenant]/terms/page.tsx"]) {
  test(`${page}: "In brief" repeats the page and the AI features are generated`, () => {
    const s = src(page);
    const brief = [...s.matchAll(/\{ section: "([^"]+)", text: ["`](.+)["`] \}/g)];
    assert.ok(brief.length >= 3, "a legal page has an In brief box");
    for (const [, id, text] of brief) {
      const line = text.replaceAll("${a}", "{a}");
      assert.ok(plain(section(s, id)).includes(line), `"${line}" is not in section ${id}`);
    }
    assert.match(section(s, "ai"), /<LegalAiFacts facts=\{aiUse\(/);
  });
}

test("an agency's legal pages show the planning chat only when the agency has it on", () => {
  assert.ok(aiUse().some((f) => f.key === "planning-chat"));
  assert.ok(!aiUse({ planChat: false }).some((f) => f.key === "planning-chat"));
  for (const page of ["privacy", "terms"]) assert.match(src(`app/[tenant]/${page}/page.tsx`), /aiUse\(\{ planChat: site\.plan_chat \}\)/);
});

test("the generated AI features never name Adventure Asia (an agency's pages show them too)", () => {
  assert.doesNotMatch(JSON.stringify(aiUse()), /adventure asia/i);
});
