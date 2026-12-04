# AA-1201 — eslint skips the kit's TypeScript declaration modules (S304)

## Decisions
- `**/*.d.mts` joins `globalIgnores` in `frontend/eslint.config.mjs`, next to `next-env.d.ts`, which is ignored for the
  same reason: the JavaScript parser of the flat config cannot read a TypeScript declaration module.

## Changed
- One line of `frontend/eslint.config.mjs`.

## Tradeoffs
- A declaration file is not linted. It carries types only; `tsc` still checks it when the app imports the module.

## Should know
- The CIS kit core gains `axe-gate.d.mts` (types of the axe gate, CIS PR for AA-1201). The Kit consumers check of that
  PR runs this repo's lint with the kit copied in, so this change has to be on main first.
