# AA-TripPlanner-Web — Claude Code Context
# Rewritten 09/12/2026 (S309, AA-1284): rules only. What the product is, its layout, schema and models live in
# CONTEXT.md (read it before any design or multi-module change, plus the docs/context/ page of the area you change);
# history lives in git, Linear and the session logs.

## Where things are
- Workspace: `~/projects/AA-Ecosys/apps/AA-TripPlanner-Web` (own `.git`), org `AdventureAsia365-Ecosys`. Ecosystem map:
  `~/projects/AA-Ecosys/docs/ecosystem-architecture.md`.
- Product: a B2B white-label trip planner of partner agencies (root ADR 0019; CONTEXT.md "What it is").
- Three deploy units: the Next.js frontend on ECS behind CloudFront (`deploy-web-dev.yml`; no Vercel since AA-1038) and
  the Lambdas (`deploy-lambdas.yml`, OIDC role `aa-tripplanner-dev-app-deploy` defined in AA-CIS-Infra, not here).

## Boundaries
- This repo owns the Lambda **code**; AA-CIS-Infra `modules/environment/tripplanner.tf` owns the **resources** (Lambdas, API
  Gateway, artifact bucket, OIDC role, secrets). Terraform ignores the code attributes, so a code deploy is never
  overwritten by an apply.
- DB: schema `tripplanner.*` only (migrations `tp-NNN` in this repo, applied by AA-CIS-Infra). CIS content is read only
  through the `catalog.*` views. Table and column names: `AA-Ecosys/docs/architecture/db-schema-reference.md`, never
  from memory; owners: `AA-Ecosys/docs/database/schema-ownership.md`.

## Models (Model Gateway, AA-685)
- Never hardcode a model id. Stages and routes come from the CIS gateway control plane through the contract view
  `catalog.v_llm_gateway_config_v1` (client `backend/shared/llm_gateway.py`); every call writes one
  `shared.llm_call_log` row (`quality_signal.app = "tripplanner"`). Current stages and models: the root AI Use Register
  (`AA-Ecosys/docs/architecture/ai-use-register.md`); change them in the CIS admin, no deploy.
- Traveller text reaches a model only through the planning chat, after the fail-closed personal-data screen
  (`backend/assembly/chat_pii.py`, AA-1186).

## Process
- Commits `feat|fix|chore|refactor|test|docs: <english>`, body `Refs AA-xxx`; never `[AA-xx]` or `Fixes`/`Closes`.
- Subagents never merge, push, deploy, apply Terraform or run DB Migrate; the orchestrating agent merges after green CI
  through the merge queue (dev phase, root steering `session-workflow.md`).
- Per-issue decisions in `docs/implementation-notes/<ISSUE>.md`, written while working. This repo is public: no account
  ID, ARN, resource ID or real personal data in any file.
- Lean repo (AA-1161): commit code, tests, config, text docs and only a few compressed key screenshots (at most
  500 KiB each, 10 MiB per PR; AA-Ecosys `tools/docs/compress_images.py`). Build artifacts (`dist/`, zips), binaries
  and files over 5 MiB stay out of git; `tools/repo/lean_guard.py` refuses them at push and in CI.
