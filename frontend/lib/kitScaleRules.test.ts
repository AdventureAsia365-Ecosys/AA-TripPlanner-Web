// AA-1201 (S306): the kit scale rules are on in TripPlanner, and CI can tell which rules a change switches on
// (scripts/kit-new-rules.mjs), so their existing uses are frozen once and then only shrink.
// Run: npm test (node --test with type stripping).
import { test } from "node:test";
import assert from "node:assert/strict";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { ESLint } from "eslint";
import { newRules } from "../scripts/kit-new-rules.mjs";

const FRONTEND = fileURLToPath(new URL("..", import.meta.url));
const SCALE = ["aa-kit/no-raw-font-size", "aa-kit/no-raw-spacing"];
type Cfg = { rules: Record<string, unknown[]> };

test("eslint.config.mjs: the kit scale rules are errors on app, components and ui code, not on the kit core", async () => {
  const eslint = new ESLint({ cwd: FRONTEND });
  for (const file of ["app/example/page.tsx", "components/Example.tsx", "ui/Example.tsx"]) {
    const cfg = await eslint.calculateConfigForFile(join(FRONTEND, file));
    for (const rule of SCALE) assert.deepEqual(cfg.rules[rule], [2], `${rule} is error on ${file}`);
  }
  const core = await eslint.calculateConfigForFile(join(FRONTEND, "ui/core/tokens.ts"));
  for (const rule of SCALE) assert.equal(core.rules?.[rule], undefined, `${rule} is off on the kit core copy`);
});

test("AA-1227 / AA-1228: rendering code under lib/ is linted, and no file may read the raw BRAND palette", async () => {
  const eslint = new ESLint({ cwd: FRONTEND });
  const hook = await eslint.calculateConfigForFile(join(FRONTEND, "lib/useTrip.tsx"));
  for (const rule of [...SCALE, "aa-kit/no-hex-colour", "aa-kit/no-brand-object"]) {
    assert.deepEqual(hook.rules[rule], [2], `${rule} on lib/*.tsx`);
  }
  for (const file of ["app/example/page.tsx", "components/Example.tsx", "ui/Example.tsx", "lib/example.ts", "proxy.ts"]) {
    const cfg = await eslint.calculateConfigForFile(join(FRONTEND, file));
    assert.deepEqual(cfg.rules["aa-kit/no-brand-object"], [2], `no-brand-object on ${file}`);
  }
  const [r] = await eslint.lintText(`import { BRAND } from "@/ui/core/brand";
export const c = BRAND.ink;
`,
    { filePath: join(FRONTEND, "lib/example.ts") });
  assert.equal(r.messages.filter((m) => m.ruleId === "aa-kit/no-brand-object").length, 1);
});

test("a raw size fails lint, the Tailwind token classes pass", async () => {
  const eslint = new ESLint({ cwd: FRONTEND });
  const filePath = join(FRONTEND, "app/s306-proof/page.tsx");
  const [bad] = await eslint.lintText(
    `export default function Page() {\n  return <p className="text-[13px] p-[10px]">x</p>;\n}\n`,
    { filePath },
  );
  assert.deepEqual(bad.messages.filter((m) => SCALE.includes(m.ruleId ?? "")).map((m) => m.ruleId).sort(), SCALE);
  const [good] = await eslint.lintText(
    `export default function Page() {\n  return <p className="text-h2 text-small p-3 gap-gutter">x</p>;\n}\n`,
    { filePath },
  );
  assert.deepEqual(good.messages.filter((m) => SCALE.includes(m.ruleId ?? "")), []);
});

test("kit-new-rules: a rule is new only when on at the head and off at the base for every file listing it", async () => {
  const supp = { "app/a.tsx": { N: { count: 2 }, R: { count: 1 } }, "app/b.tsx": { N: { count: 1 }, M: { count: 1 } } };
  const head = async (): Promise<Cfg> => ({ rules: { N: [2], R: [2], M: [2] } });
  const base = async (f: string): Promise<Cfg> => ({ rules: { R: [2], ...(f === "app/b.tsx" ? { M: [0] } : { M: [2] }) } });
  assert.deepEqual(await newRules(supp, head, base), ["M", "N"]);
  const baseOnForA = async (f: string): Promise<Cfg> => ({ rules: f === "app/a.tsx" ? { N: [2], R: [2] } : {} });
  assert.deepEqual(await newRules(supp, head, baseOnForA), ["M", "N@app/b.tsx"],
    "N ran at the base for a.tsx: not new as a whole, only for b.tsx (AA-1228)");
  assert.deepEqual(await newRules(supp, async () => ({ rules: { N: [0] } }), async () => ({ rules: {} })), []);
});
