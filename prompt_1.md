# Dashboard action buttons prompt

## Objective
Add GUI admin action buttons to the dashboard for in-place operational remediation, reducing the need for backend shell interactions.

## Scope
1. Unresolved gaps fix
2. Historical replay trigger
3. Kill switch toggle
4. Database integrity audit
5. Candle refresh per timeframe

## Requirements
- authenticated admin-only access
- CSRF protection and confirmation dialogs
- audit logging in DB (`admin_actions`) with user + action + result
- async non-blocking backend tasks
- status toast notifications

## API Endpoints (new)
- `POST /api/admin/fix_gaps`
- `POST /api/admin/replay`
- `POST /api/admin/kill_switch` (on/off)
- `POST /api/admin/audit_integrity`
- `POST /api/admin/refresh_candles`

## UI
- Add buttons to existing templates:
  - `dashboard/templates/overview.html` (kill switch, fix gaps)
  - `dashboard/templates/startup.html` (replay)
  - `dashboard/templates/infra.html` (audit integrity)
  - `dashboard/templates/warehouse.html` (refresh candle)

## Next step
- Implement one button (fix gaps) as POC.
- Add tests in `tests/test_dashboard_admin.py`.
