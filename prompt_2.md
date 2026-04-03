# Dashboard admin actions completion check

## Objective

Add missing endpoint and UI test coverage for existing admin actions to achieve full assurance.

## Scope
1. API-level tests for each admin action endpoint:
   - `POST /api/admin/fix_gaps`
   - `POST /api/admin/replay`
   - `POST /api/admin/kill_switch`
   - `POST /api/admin/audit_integrity`
   - `POST /api/admin/refresh_candles`
2. UI integration tests verifying:
   - `data-admin-action` button wiring and `data-confirm` prompts
   - CSRF header is included automatically from `meta[name="csrf-token"]`
   - toast notifications appear for success/error
3. End-to-end test validating `admin_actions` table gets updated with action/result

## Requirements
- Keep admin guard + CSRF in-place
- Use async test clients to verify non-blocking behavior (202 for `run` endpoints)
- Preserve existing `tests/test_dashboard_admin.py` as unit test baseline

## Next step
- Implement tests in `tests/test_dashboard_admin.py`, plus new `tests/test_dashboard_admin_endpoints.py`.
