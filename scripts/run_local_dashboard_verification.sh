#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${1:-http://127.0.0.1:${PORT:-8000}}"

echo "local_dashboard_verification_start=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "base_url=${BASE_URL}"

if ! command -v redis-cli >/dev/null 2>&1; then
  echo "redis_cli=missing"
else
  echo "redis_ping=$(redis-cli ping 2>/dev/null || echo no_response)"
fi

python3 scripts/collect_pg_metrics.py >/tmp/dashboard_local_metrics.json
python3 scripts/check_db_integrity.py >/tmp/dashboard_local_integrity.json
python3 scripts/verify_dashboard_data_flow.py --base-url "${BASE_URL}" >/tmp/dashboard_data_flow.json

echo "metrics_file=/tmp/dashboard_local_metrics.json"
echo "integrity_file=/tmp/dashboard_local_integrity.json"
echo "data_flow_file=/tmp/dashboard_data_flow.json"
echo "verification_result=$(cat /tmp/dashboard_data_flow.json)"
