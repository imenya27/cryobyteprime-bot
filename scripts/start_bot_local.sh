#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PG_LOG="${PG_LOG:-/tmp/local_pg_writer.log}"

cd "$REPO_DIR"

if [[ ! -f ".env" ]]; then
  echo "[ERROR] .env not found in $REPO_DIR"
  exit 1
fi

if [[ ! -x "venv/bin/python3" ]]; then
  echo "[ERROR] Python virtualenv not found at venv/bin/python3"
  exit 1
fi

source venv/bin/activate

set -a
# shellcheck disable=SC1091
source .env
set +a

export LIVE_EXECUTION_MODE="${LIVE_EXECUTION_MODE:-detect_only}"
export AUTO_EXECUTE_ON_DEMO="${AUTO_EXECUTE_ON_DEMO:-false}"
export PERSISTENCE_MODE="${PERSISTENCE_MODE:-active}"
export CANDLE_HISTORY_DAYS="${CANDLE_HISTORY_DAYS:-30}"
export M1_RUNTIME_WINDOW_DAYS="${M1_RUNTIME_WINDOW_DAYS:-14}"
export CANDLE_REQUIRED_TIMEFRAMES="${CANDLE_REQUIRED_TIMEFRAMES:-H1,M15,M1}"
export CANDLE_STORAGE_TIMEFRAMES="${CANDLE_STORAGE_TIMEFRAMES:-H1,M15,M1}"
export CANDLE_BACKFILL_BATCH="${CANDLE_BACKFILL_BATCH:-2000}"
export CANDLE_GAP_POLICY="${CANDLE_GAP_POLICY:-block}"
export CANDLE_BACKFILL_ON_STARTUP="${CANDLE_BACKFILL_ON_STARTUP:-true}"
export CANDLE_STARTUP_SOURCE="${CANDLE_STARTUP_SOURCE:-websocket_first}"
export HISTORICAL_REPLAY_PERSIST_DETECTORS="${HISTORICAL_REPLAY_PERSIST_DETECTORS:-false}"
export SYMBOL="${SYMBOL:-R_75}"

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

REDIS_URL_SAFE="${REDIS_URL:-redis://localhost:6379}"
if ! redis-cli -u "$REDIS_URL_SAFE" ping >/dev/null 2>&1; then
  if [[ "$REDIS_URL_SAFE" == "redis://localhost:6379" ]]; then
    echo "[INFO] Redis not reachable on localhost. Starting local Redis..."
    redis-server --save '' --appendonly no --daemonize yes
    sleep 1
    redis-cli -u "$REDIS_URL_SAFE" ping >/dev/null
  else
    echo "[ERROR] Redis unreachable at $REDIS_URL_SAFE"
    exit 1
  fi
fi

echo "[INFO] Starting pg-writer..."
python3 run_pg_writer.py >"$PG_LOG" 2>&1 &
PG_WRITER_PID=$!
echo "[INFO] pg-writer pid=$PG_WRITER_PID log=$PG_LOG"

echo "[INFO] Starting bot with safe runtime defaults..."
echo "[INFO] LIVE_EXECUTION_MODE=$LIVE_EXECUTION_MODE AUTO_EXECUTE_ON_DEMO=$AUTO_EXECUTE_ON_DEMO PERSISTENCE_MODE=$PERSISTENCE_MODE SYMBOL=$SYMBOL"

exec python3 main_strategy_live.py
