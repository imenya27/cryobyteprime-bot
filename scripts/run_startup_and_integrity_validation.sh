#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/mnt/c/Users/Edet Nya/Documents/project/r75_automation_trading"
PG_LOG="/tmp/pg_writer_validate.log"
RUNNER_LOG="/tmp/full_startup_validation_runner.out"
MAIN_LOG="/tmp/full_startup_validation.log"
MARKER_LOG="/tmp/full_startup_markers.txt"
METRICS_LOG="/tmp/startup_metrics.json"
INTEGRITY_LOG="/tmp/db_integrity.json"

cd "$REPO_DIR"
source venv/bin/activate

export PERSISTENCE_MODE="${PERSISTENCE_MODE:-active}"
export LIVE_EXECUTION_MODE="${LIVE_EXECUTION_MODE:-detect_only}"
export AUTO_EXECUTE_ON_DEMO="${AUTO_EXECUTE_ON_DEMO:-false}"
export CANDLE_GAP_POLICY="${CANDLE_GAP_POLICY:-block}"
export CANDLE_BACKFILL_ON_STARTUP="${CANDLE_BACKFILL_ON_STARTUP:-true}"
export CANDLE_STARTUP_SOURCE="${CANDLE_STARTUP_SOURCE:-websocket_first}"

cleanup() {
  if [[ -n "${PG_WRITER_PID:-}" ]] && kill -0 "$PG_WRITER_PID" 2>/dev/null; then
    kill -TERM "$PG_WRITER_PID" || true
    sleep 2
  fi
  if [[ -n "${PG_WRITER_PID:-}" ]] && kill -0 "$PG_WRITER_PID" 2>/dev/null; then
    kill -KILL "$PG_WRITER_PID" || true
  fi
}
trap cleanup EXIT

pkill -TERM -f "python3 main_strategy_live.py" || true
pkill -TERM -f "python3 run_pg_writer.py" || true
sleep 2

: > "$PG_LOG"
: > "$RUNNER_LOG"

python3 run_pg_writer.py >"$PG_LOG" 2>&1 &
PG_WRITER_PID=$!

echo "validation_start=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "pg_writer_pid=$PG_WRITER_PID"
echo "repo_dir=$REPO_DIR"
echo "env:PERSISTENCE_MODE=$PERSISTENCE_MODE"
echo "env:LIVE_EXECUTION_MODE=$LIVE_EXECUTION_MODE"
echo "env:AUTO_EXECUTE_ON_DEMO=$AUTO_EXECUTE_ON_DEMO"
echo "env:CANDLE_GAP_POLICY=$CANDLE_GAP_POLICY"
echo "env:CANDLE_BACKFILL_ON_STARTUP=$CANDLE_BACKFILL_ON_STARTUP"
echo "env:CANDLE_STARTUP_SOURCE=$CANDLE_STARTUP_SOURCE"

bash scripts/run_no_timeout_startup_validation.sh >"$RUNNER_LOG" 2>&1

python3 scripts/collect_pg_metrics.py >"$METRICS_LOG"
python3 scripts/check_db_integrity.py >"$INTEGRITY_LOG"

echo
echo "VALIDATION COMPLETE"
echo "runner_log=$RUNNER_LOG"
echo "main_log=$MAIN_LOG"
echo "marker_log=$MARKER_LOG"
echo "pg_log=$PG_LOG"
echo "metrics_log=$METRICS_LOG"
echo "integrity_log=$INTEGRITY_LOG"
echo
echo "STARTUP MARKERS"
cat "$MARKER_LOG"
echo
echo "DB INTEGRITY"
cat "$INTEGRITY_LOG"
