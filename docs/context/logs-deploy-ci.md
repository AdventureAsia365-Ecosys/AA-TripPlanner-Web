# Logs, deploy and CI

> Detail page of [CONTEXT.md](../../CONTEXT.md): structured logs and request ids, the deploy workflows and the required checks.
> Moved from CONTEXT.md on 15/12/2026 (AA-1353), unchanged except that relative links now start from this
> folder; edit it here and keep CONTEXT.md short.

## Logs, request ids and errors (AA-871)

- **One request id end to end.** The BFF (`frontend/lib/requestId.ts`) keeps a well-formed incoming `x-request-id`
  (`[A-Za-z0-9._:-]{1,128}`) or makes a UUID, sends it to the Lambda as `x-request-id` and echoes it on its response.
  The Lambda (`backend/shared/observability.py`, `instrument()` around both handlers) takes that header, else API
  Gateway's `requestContext.requestId`, else the Lambda `aws_request_id`; it binds it to every log line of the
  invocation and echoes it as `x-request-id`. The ISR catalog reads (`lib/catalog.ts`) send no id: a per-request header
  would change Next's data-cache key; the Lambda then uses API Gateway's id.
- **Lambda log lines are JSON.** The existing `{"evt": ...}` lines go through `observability.emit()` (same fields,
  then the bound `request_id` / `aws_request_id`); stdlib `logging` calls are rendered as JSON by the root handler set
  up on the first invocation; the former plain-text `[llm_gateway]` / `[narration_cache]` prints are `llm_gateway_note`
  / `narration_cache_skipped` lines. One `request_completed` line per invocation: method, **route name** (never the
  path: it carries trip and session ids), status, `duration_ms`. Everything passes `backend/shared/scrub.py` (a copy of
  AA-Booking's: e-mails, `+` phones, Bearer tokens, JWTs, key-like query values, PII-named keys). BFF: one
  `{"evt":"bff_upstream","route","op","status","ms","request_id"}` line per upstream call (the web task's log group `/ecs/aa-tripplanner-dev-web`).
- **Sentry, only when a DSN is found.** Lambdas: the `SENTRY_DSN` env (local, tests) or, on Lambda with no env value,
  the secret `tripplanner/<ENVIRONMENT>/sentry-dsn` read by name once per cold start (same pattern as the edge key; no
  DSN in the Lambda env; Infra creates the shell and grants the read); no value / failed read = Sentry off, logged as
  `sentry_disabled` with the reason, requests unaffected. Errors only (no tracing, no auto-enabled integrations),
  `send_default_pii=False`, no frame locals, no request data, an isolation scope per invocation (a warm container
  carries nothing over), exception messages of asyncpg / pydantic / jsonschema / json dropped (they echo input values),
  the rest scrubbed; captured: unhandled errors (re-raised) and the assembly catch-all 500. `release` = `backend/GIT_SHA`
  (written by `package_lambdas.sh` from the deployed commit) or `GIT_SHA`; tag `version` = the release (AA-891). `SENTRY_REQUIRED=true` without a DSN fails
  every invocation (the missing-DSN guard; off by default). Live check: a direct `lambda invoke` with
  `{"sentry_test": true}` (not reachable over HTTP) raises `SentryTestError`, which must appear in Sentry with its fake
  e-mail shown as `[email]`. Next.js: `frontend/instrumentation.ts` `onRequestError`
  posts server-side errors with a dependency-free reporter (`lib/sentryLite.ts`, no `@sentry/nextjs`): no browser
  errors, no source maps, no headers / query / body; `release` = `SENTRY_RELEASE` (the image's commit),
  `environment` = `SENTRY_ENVIRONMENT` (task env).

## Deploy & CI

- **Frontend**: ECS Dev behind CloudFront, deployed by `.github/workflows/deploy-web-dev.yml` on a merge to `main` that
  touches `frontend/**` (PR: the `preview` job checks the image in the runner). The Vercel project and its deploy
  workflow were retired (AA-1038).
- **Backend Lambdas**: deployed via GitHub Actions assuming the OIDC role
  `aa-tripplanner-dev-app-deploy` (an Infra-owned IAM role). The role's trust is scoped to this
  repo through the org OIDC subject
  `repo:AdventureAsia365-Ecosys*/AA-TripPlanner-Web*:*` — see AA-CIS-Infra's `tripplanner.tf`.
- Because the org has "include repo ID in the OIDC subject" enabled, the trust uses the
  `AdventureAsia365-Ecosys*/...` wildcard form; a plain `repo:Ecosys/...` subject fails
  AccessDenied. This is the same OIDC fact that AA-588 corrected in Infra.
- **Deploy after CI + smoke (AA-879)**: `deploy-lambdas.yml` calls the whole `ci.yml` (reusable via
  `workflow_call`) as its `ci` job; `deploy` has `needs: ci`. After the update the `verify` job runs the read-only
  smoke rows through the production BFF (`/api/browse?resource=countries` with a cache-buster → 200 + countries;
  `/api/trip?resource=coverage&trip_id=<all-zero UUID>` → the Lambda's 404 `{"error": "not found"}` passed
  through (AA-909); `/api/trip?trip_id=<all-zero UUID>` → the BFF's 200 empty trip (AA-837)), so a broken
  Lambda turns the run red.
- **Post-deploy verify (AA-993 V4, root ADR 0016 D3)**: `.github/workflows/post-deploy-verify.yml` (app `web` |
  `lambdas`; `workflow_call` from the deploy workflows, `workflow_dispatch` with `expected_sha` from `main`), script
  `.github/scripts/post_deploy_verify.sh`, rows `.github/verify/{web,lambdas}.rows`. Web, after every verified ECS
  deploy (job `release` of `deploy-web-dev.yml`): `GET https://tripplanner.lumiguides.it.com/api/health` → 200 with
  `git_sha` = the deployed commit (`github.sha`) and `version` = its manifest. Lambdas: each function `Active`, `LastUpdateStatus`
  `Successful`, `CodeSha256` = the uploaded zip, whose S3 metadata `git-sha` / `app-version` = the deployed commit /
  version (written by the upload step), plus the smoke rows above. Red/green only, table in the job summary; a
  `result` job per deploy workflow is red when the deploy or verify did not succeed (Deploy Web Dev: verify and
  release may skip only while the service runs no task). A PR that adds a route or Lambda worth guarding adds a row.
- **SBOM and provenance of the Lambda zips (AA-1350)**: before the AWS login, `deploy-lambdas.yml` makes one CycloneDX
  SBOM per zip (syft from `release-bin`; `.github/scripts/lambda_sbom.py` fails it when it does not list exactly the
  Python packages in the zip and every runtime pin) and signs GitHub artifact attestations (`actions/attest`: build
  provenance and one SBOM each) for the bytes it uploads. A failed attestation stops the deploy before any upload.
  How to verify a running zip: [jobs runbook](../jobs-runbook.md#check-where-a-running-lambda-zip-came-from).
- **Code-health ratchets** (AA-1097; `.github/scripts/code_health.py`, limits and exemptions with reasons in
  `.github/code-health.json`): a new function over cyclomatic complexity 10 (Python: ruff C901, in "Backend (pytest)";
  TypeScript: ESLint `complexity`, in "Frontend (lint + build)") or a new source file over 800 lines (tests included;
  the vendored kit core and `backend/aa_llm` exempt) fails; today's offenders sit in `.github/code-health-baseline.json`,
  may not get worse, and the baseline only shrinks: after an improvement run `python3 .github/scripts/code_health.py
  update` and commit it. `scripts/pre-push.sh` runs it too.
- **Merge queue, coverage floor, rollback (AA-1119)**: `ci.yml` and `pr-title.yml` run on `merge_group` (and
  `secret-scan.yml`'s `gitleaks` from the second AA-1119 PR); the ruleset copy is `.github/rulesets/main-merge-queue.json`
  (applied by the tech lead, with strict required checks). "Backend (pytest)" fails below `fail_under` in
  `backend/.coveragerc` (90.0, measured 90.31 % on 24/11/2026), and `.github/scripts/coverage_floor.py` refuses a lower
  floor than the base's. A red `verify` or `release` of `deploy-web-dev.yml` rolls the service back to the revision it
  ran before the deploy (`.github/scripts/ecs_smoke_rollback.py`, refused when unsafe) and opens a `deploy-smoke-red`
  issue.
- **CI checks**: required "Backend (pytest)", "Frontend (lint + build)", "Migrations (lint, PG 15
  replay)" (on a PR it also refuses an added line naming a migration by an old number after a renumber,
  `.github/scripts/migration_refs.py`, AA-1024 l22; a history note carries `old-mig-ok`; and an added tp-NNN that is not main max + 1 on the main of the run, or that an older open PR also adds under another name, `.github/scripts/migration_numbers.py`: a pull_request step only, not run in the merge queue, so re-run the PR's CI after another migration PR merged); plus "Security Audit" (AA-879: pip-audit on `backend/requirements.txt`, failing). Secret scan
  (AA-981 follow-up): `secret-scan.yml`, check "gitleaks" on every PR (lines the PR adds, rules and baseline from
  the base branch) and "gitleaks full history" (`secret-scan-history.yml`) nightly / on push to `main` (branches, tags, pull
  request heads);
  rules in `.gitleaks.toml` (same as the root repo), reviewed findings pinned in `.gitleaksignore`; a PR that
  changes either file, either secret scan workflow, `.github/CODEOWNERS` or any `.gitattributes`, or adds an inline
  gitleaks allow comment, needs the label
  `secret-scan-baseline-reviewed` after the last push (any later push, reopen or label change removes it). Merge
  commits (remerge diff), renames and type changes are scanned too, every file as text. A red result means the
  value is public: rotate it, even if it was force-pushed away. False positives: prefer a narrow allowlist in `.gitleaks.toml`; a
  commit fingerprint does not survive the squash merge (header of `.gitleaksignore`).
  The PR check runs on `pull_request_target`: GitHub always runs the base branch's copy of the workflow and the PR
  head is only read as data, so a PR cannot change the check that judges it. It also scans a squash preview of the PR
  (what the squash merge writes), and it fails when another workflow has a job named `gitleaks`. `.gitleaks.toml`
  carries a copy of the gitleaks v8.30.1 default rules and no path allowlist, so every file is scanned (`.svg`,
  `go.sum`, `node_modules/`, images, lock files); UTF-16 files are transcoded to UTF-8 and scanned too.
- **Security headers (AA-879, AA-876)**: `.github/scripts/check_security_headers.sh` (plain curl, optional
  `RESOLVE` pin) in `deploy-web-dev.yml`: on the PR's preview image (`/privacy`) and on the public host through the
  distribution (`/`). A missing header or no answer fails (tests: `.github/scripts/test_check_security_headers.py`,
  run in "Backend (pytest)"). The Vercel Deployment Protection branches left with the Vercel project (AA-1038).
- **Releases (AA-891)**: release-please in manifest mode (`release-please-config.json`,
  `.release-please-manifest.json`, `CHANGELOG.md`, tags `vX.Y.Z`, `bump-minor-pre-major`), run by
  `.github/workflows/release-please.yml` on push to `main` in the environment `ci-bot` with an `aa-ecosys-ci-bot`
  App token (so the release PR gets its checks). The manifest is the only version file (the frontend `package.json`
  has none). A release commit touches only root files, so it deploys nothing; a build reports the manifest version
  of its commit: Lambdas `version` next to `git_sha` on log lines and as a Sentry tag (`backend/VERSION`, written
  by `package_lambdas.sh`); web app `GET /api/health` → `{"status","service","version","git_sha"}` (`APP_VERSION` /
  `GIT_SHA` baked into the image by `deploy-web-dev.yml`).
