# AA-1186 follow-up: the daily pilot backup finds an ordinary pilot

S319, 22/12/2026. Found while the planning chat switch of AA-1186 looked for the pilot marker.

## Decisions

- **`pilot_tenants` also reads `catalog.v_tenant_tripplanner_v1.is_pilot`** (CIS migration 560). It read the marker from
  `catalog.v_tenant_erasure_v1`, which has a row per erasure request only, and from `catalog.v_tenant_account_v1`, which
  this role may not read: a pilot that never asked for an erasure was never backed up, and the run still ended green.
- **`markers` stays as it is.** It decides whether an erasure may run and needs `is_synthetic` too, which the new source
  does not have. For a pilot without an erasure request it still answers "unknown": an operator's DRY RUN then runs
  instead of saying `pilot_refused`, and an apply is refused, so nothing is deleted.

## Changed

- `backend/jobs/tenant_target.py`; one case in `backend/tests/test_aa1093_tenant_erase_pg.py` (red without the change).

## Tradeoffs

- None: the source is feature-detected by column, so the code may deploy before or after CIS 560.

## Should know

- Before CIS 560 is applied, a pilot without an erasure request is still not backed up (`mode: no_feed` or an empty list).
