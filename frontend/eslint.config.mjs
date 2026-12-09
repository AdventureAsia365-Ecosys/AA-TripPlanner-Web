// AA-906 — ESLint 9 native flat config. eslint-config-next 16 ships flat presets, so the
// FlatCompat bridge of AA-904 (and the @eslint/eslintrc dependency) is gone. Same preset as before
// (`core-web-vitals`), which in Next 16 also carries the React Compiler rules of
// eslint-plugin-react-hooks 7 (refs, set-state-in-effect, immutability, purity …) as errors.
// `npm run lint` calls the ESLint CLI directly (`next lint` was removed in Next 16).
//
// AA-994 S5a (root ADR 0016 decision 7) — the UI kit conformance rules, vendored with the kit core tokens profile
// (ui/core/eslint-kit.mjs, byte-identical in every app), `tailwind` preset at `error`, only the token rules:
//   no-hex-colour (4), no-raw-aa-var (6), no-aa-var-definition (7).
// The others are off: TripPlanner has the tokens profile only, so there is no PageFrame, DataTable, Drawer/Modal or kit
// Button to send a page to (no-raw-main, no-raw-table, no-raw-dialog, no-hand-styled-button: plan guards G1-G3, G5),
// and no legacy kit module exists here (no-legacy-kit).
// Scope: page code (app/**) and the app's components (components/**, ui/** minus the kit core copy).
// Violations that existed before S5a are frozen in eslint-suppressions.json (ESLint bulk suppressions); the Frontend job
// prunes it and fails when it is stale or grows (check-kit-copy.mjs --suppressions).
// AA-1217 (S300 UI audit M11): the staged rule 11 `no-native-dialog` (no browser confirm() / alert() / prompt()) is on
// too; TripPlanner has no such call, so nothing is frozen for it.
// AA-1201 (S306): the staged scale rules 12 `no-raw-font-size` and 13 `no-raw-spacing` (SCALE_RULES) are on too: a raw
// font size or spacing length (`text-[13px]`, `p-[10px]`, `fontSize: 13`) is refused in new code; TripPlanner reads its
// fluid type scale through the Tailwind token classes (text-display / h1 / h2 / h3 / lead / body / small / caption,
// tailwind.config.ts) and Tailwind's 4 px spacing scale. The uses that existed when the rules were switched on are
// frozen in eslint-suppressions.json and only shrink; CI's "Suppressions do not grow" lets a rule this change switches
// on start its baseline once (scripts/kit-new-rules.mjs).
// AA-1227 / AA-1228 (S309, S300 UI audit P1-01 / P1-04): every path that renders UI is in scope: lib/**/*.tsx (the trip
// hook's provider) joins app/, components/ and ui/ (no violation there). Rule 14 `no-brand-object` (BRAND_RULES: no raw
// BRAND palette; the token classes) is on with no use, and alone (brandConfig) on the other lib/ files and the root
// .ts files.
import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import { BRAND_RULES, NATIVE_DIALOG_RULES, SCALE_RULES, brandConfig, kitConfig } from "./ui/core/eslint-kit.mjs";

const eslintConfig = defineConfig([
  ...nextVitals,
  globalIgnores([".next/**", ".vercel/**", "out/**", "build/**", "next-env.d.ts", "**/*.d.mts"]),
  kitConfig({
    preset: "tailwind",
    files: ["app/**/*.{ts,tsx}", "components/**/*.{ts,tsx}", "ui/**/*.{ts,tsx}", "lib/**/*.tsx"],
    ignores: ["ui/core/**"],
    rules: {
      "aa-kit/no-raw-main": "off",
      "aa-kit/no-raw-table": "off",
      "aa-kit/no-raw-dialog": "off",
      "aa-kit/no-hand-styled-button": "off",
      "aa-kit/no-legacy-kit": "off",
      ...NATIVE_DIALOG_RULES,
      ...SCALE_RULES,
      ...BRAND_RULES,
    },
  }),
  brandConfig({ files: ["lib/**/*.{ts,mjs}", "*.ts"] }),
]);

export default eslintConfig;
