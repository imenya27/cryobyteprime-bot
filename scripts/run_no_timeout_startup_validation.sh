#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/mnt/c/Users/Edet Nya/Documents/project/r75_automation_trading"
LOG_FILE="/tmp/full_startup_validation.log"
MARKER_FILE="/tmp/full_startup_markers.txt"

cd "$REPO_DIR"
source venv/bin/activate

REQ_TF_LINE="$(grep -E '^CANDLE_REQUIRED_TIMEFRAMES=' .env || true)"
if [[ -n "$REQ_TF_LINE" ]]; then
  REQ_TF_VALUE="${REQ_TF_LINE#CANDLE_REQUIRED_TIMEFRAMES=}"
  export CANDLE_REQUIRED_TIMEFRAMES="$REQ_TF_VALUE"
  EFFECTIVE_REQ_TF="$REQ_TF_VALUE"
else
  EFFECTIVE_REQ_TF="(unset -> default H1,M15,M1)"
fi

STORAGE_TF_LINE="$(grep -E '^CANDLE_STORAGE_TIMEFRAMES=' .env || true)"
if [[ -n "$STORAGE_TF_LINE" ]]; then
  STORAGE_TF_VALUE="${STORAGE_TF_LINE#CANDLE_STORAGE_TIMEFRAMES=}"
  export CANDLE_STORAGE_TIMEFRAMES="$STORAGE_TF_VALUE"
  EFFECTIVE_STORAGE_TF="$STORAGE_TF_VALUE"
else
  EFFECTIVE_STORAGE_TF="(unset -> default D,H4,H1,M15,M5,M1)"
fi

wait_for_storage_backfill=0
for tf in D H4 M5; do
  if printf '%s' "$EFFECTIVE_STORAGE_TF" | tr ',' '\n' | grep -Fxq "$tf"; then
    wait_for_storage_backfill=1
    break
  fi
done

: > "$LOG_FILE"
: > "$MARKER_FILE"

echo "validation_start=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "candle_required_timeframes=$EFFECTIVE_REQ_TF"
echo "candle_storage_timeframes=$EFFECTIVE_STORAGE_TF"
echo "wait_for_storage_backfill=$wait_for_storage_backfill"

python3 main_strategy_live.py > "$LOG_FILE" 2>&1 &
BOT_PID=$!
echo "bot_pid=$BOT_PID"

history_gate=0
replay_ready=0
streams_configured=0
ready=0
connected=0
bootstrap=0
storage_backfill=0

while kill -0 "$BOT_PID" 2>/dev/null; do
  if grep -q "startup_history_gate_passed_after_backfill" "$LOG_FILE" || grep -q "startup_history_gate_passed" "$LOG_FILE"; then
    history_gate=1
  fi
  if grep -q "startup_historical_replay_status" "$LOG_FILE"; then
    replay_ready=1
  fi
  if grep -q "candle_streams_configured" "$LOG_FILE"; then
    streams_configured=1
  fi
  if grep -q "strategy_live_ready" "$LOG_FILE"; then
    ready=1
  fi
  if grep -q "connected_and_subscribed" "$LOG_FILE"; then
    connected=1
  fi
  if grep -q "startup_websocket_bootstrap_complete" "$LOG_FILE"; then
    bootstrap=1
  fi
  if [[ "$wait_for_storage_backfill" -eq 0 ]] || grep -q "storage_history_backfill_complete" "$LOG_FILE"; then
    storage_backfill=1
  fi

  if [[ "$history_gate" -eq 1 && "$replay_ready" -eq 1 && "$streams_configured" -eq 1 && "$ready" -eq 1 && "$connected" -eq 1 && "$bootstrap" -eq 1 && "$storage_backfill" -eq 1 ]]; then
    break
  fi
  sleep 10
done

if kill -0 "$BOT_PID" 2>/dev/null; then
  kill -TERM "$BOT_PID" || true
  sleep 5
fi
if kill -0 "$BOT_PID" 2>/dev/null; then
  kill -KILL "$BOT_PID" || true
  sleep 1
fi
wait "$BOT_PID" 2>/dev/null || true

echo "validation_end=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "marker_report_begin"
grep -E "startup_history_gate_passed_after_backfill|startup_history_gate_passed|startup_historical_replay_status|candle_streams_configured|strategy_live_ready|connected_and_subscribed|startup_websocket_bootstrap_complete|storage_history_backfill_complete" "$LOG_FILE" > "$MARKER_FILE" || true
cat "$MARKER_FILE"
echo "marker_report_end"

if [[ "$history_gate" -eq 1 && "$replay_ready" -eq 1 && "$streams_configured" -eq 1 && "$ready" -eq 1 && "$connected" -eq 1 && "$bootstrap" -eq 1 && "$storage_backfill" -eq 1 ]]; then
  exit 0
fi
exit 1
