#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

start_session() {
  local name="$1"
  shift
  if tmux has-session -t "$name" 2>/dev/null; then
    tmux kill-session -t "$name"
  fi
  tmux new-session -d -s "$name" "$*"
}

start_session r75_pg_writer "venv/bin/python3 -m dotenv run -- venv/bin/python3 run_pg_writer.py"
start_session r75_dashboard "venv/bin/python3 -m dotenv run -- venv/bin/python3 run_dashboard.py"
start_session r75_bot "venv/bin/python3 -m dotenv run -- venv/bin/python3 main_strategy_live.py"

tmux ls
