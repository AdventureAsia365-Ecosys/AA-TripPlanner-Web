# AA-1004 S305 lane l7-sso-sweep: jobs runbook names the Identity Center profile

The tech lead's daily acc2 profile is `aa365-sso` (Identity Center, permission set AA-Admin) since S305; the MFA
IAM-user profile `aa365-admin` is the fallback.

## Decisions

- Only `docs/jobs-runbook.md` names a profile in this repo: every `--profile aa365-admin` becomes `aa365-sso`, plus
  one line on the fallback. Lambda invokes are not limited by any resource policy to the MFA admin role, so nothing
  waits on the Infra PR.

## Changed

- `docs/jobs-runbook.md`.

## Tradeoffs

- None: text only.

## Should know

- No test needed: runbook text only.
