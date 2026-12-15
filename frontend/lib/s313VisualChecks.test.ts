// S313 — the visual run's checks (e2e/visual/checks.ts) on samples, and its Playwright configs keep the scrollbars.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";

// Loaded at run time, not imported: the files live outside frontend/ (see visualPages.test.ts).
type Control = { row: string; control: string; rail: boolean; rowLeft: number; rowRight: number; left: number; right: number };
const VISUAL = new URL("../../e2e/visual/", import.meta.url);
const { hiddenControls, iconProblem, iconUrl, landedElsewhere } = (await import(new URL("checks.ts", VISUAL).href)) as {
  hiddenControls: (controls: Control[], allow?: { match: string }[]) => string[];
  iconProblem: (status: number, contentType: string | undefined) => string | null;
  iconUrl: (hrefs: (string | null)[], pageUrl: string) => string;
  landedElsewhere: (wanted: string, landed: string) => string | null;
};

const HOST = "https://planner.example.test";

test("a redirect to a sign-in page or another page is refused (lesson S258)", () => {
  assert.equal(landedElsewhere(`${HOST}/plan`, "https://sso.example.test/sso-api?url=x"), "https://sso.example.test/sso-api");
  assert.equal(landedElsewhere(`${HOST}/plan`, `${HOST}/login?next=/plan`), `${HOST}/login`);
  assert.equal(landedElsewhere(`${HOST}/login`, `${HOST}/login`), `${HOST}/login`);
  assert.equal(landedElsewhere(`${HOST}/privacy`, `${HOST}/`), `${HOST}/`);
});

test("the page asked for passes, whatever its query, fragment or trailing slash", () => {
  assert.equal(landedElsewhere(`${HOST}/plan`, `${HOST}/plan?day=2#t=abc`), null);
  assert.equal(landedElsewhere(`${HOST}/`, HOST), null);
  assert.equal(landedElsewhere(`${HOST}/tours/signing-valley`, `${HOST}/tours/signing-valley/`), null);
});

const search = (right: number, extra: Partial<Control> = {}): Control => ({
  row: "div.search-row", control: "button.go", rail: false, rowLeft: 100, rowRight: 700, left: right - 90, right, ...extra,
});

test("a form control in the hidden part of a scroll row is refused (lesson S255)", () => {
  assert.deepEqual(hiddenControls([search(780)]), ["button.go in div.search-row: 80 px out of view"]);
  assert.equal(hiddenControls([search(150)]).length, 1, "hidden at the start side too");
});

test("visible controls, a marked rail and an allowlisted row pass", () => {
  assert.deepEqual(hiddenControls([search(700)]), []);
  assert.deepEqual(hiddenControls([search(780, { rail: true })]), []);
  assert.deepEqual(hiddenControls([search(780)], [{ match: "search-row" }]), []);
});

test("the icon is the page's link, /favicon.ico only without one", () => {
  assert.equal(iconUrl(["/icon.svg?v=1"], `${HOST}/destinations`), `${HOST}/icon.svg?v=1`);
  assert.equal(iconUrl([], `${HOST}/destinations`), `${HOST}/favicon.ico`);
});

test("an icon that is missing or not an image is refused", () => {
  assert.equal(iconProblem(404, "text/html"), "HTTP 404");
  assert.match(iconProblem(200, "text/html; charset=utf-8") ?? "", /not an image/);
  assert.equal(iconProblem(200, "image/svg+xml"), null);
  assert.equal(iconProblem(200, "image/x-icon"), null);
});

// The option must sit in the shared `use` block, before `projects`, where every project inherits it.
const showsScrollbars = (config: string) => {
  const [shared, projects = ""] = config.split(/^ {2}projects:/m);
  return /^ {4}launchOptions: \{ ignoreDefaultArgs: \["--hide-scrollbars"\] \},$/m.test(shared) && !projects.includes("launchOptions");
};

test("every Playwright config of the visual run shows scrollbars (lesson S239)", () => {
  const configs = readdirSync(VISUAL).filter((f) => f.endsWith(".config.ts"));
  assert.ok(configs.length >= 3, configs.join(", "));
  for (const f of configs) assert.ok(showsScrollbars(readFileSync(new URL(f, VISUAL), "utf8")), f);
  assert.equal(showsScrollbars("  use: {\n    baseURL: x,\n  },\n  projects: [],\n"), false);
});
