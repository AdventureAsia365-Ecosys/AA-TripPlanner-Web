# AA-1425 — the post-deploy check no longer fails on a closed pipe (S314)

## Decisions

- On 16/12/2026 a good web deploy was rolled back: `grep -o ... | head -1` under `set -o pipefail` made grep end with
  "write error: Broken pipe" (exit 2). The home page lists enough tours now that grep still writes when head has closed
  the pipe. The links go to a file and the first line is read from it.

## Changed

- `.github/workflows/deploy-web-dev.yml`, job `verify`: the tour link of the document-load check.

## Tradeoffs

- None. A home page without a tour link still fails the check ("no tour link on the home page").

## Should know

- The sitemap check of the same job had the same problem earlier and was solved the same way.
