#!/usr/bin/env bash
# git_push.sh
# Push r75-automation-trading to GitHub.
# Run from anywhere on WSL:  bash git_push.sh
# Or from the project root:  bash scripts/git_push.sh

set -euo pipefail

REPO_DIR="/mnt/c/Users/Edet Nya/Documents/project/r75_automation_trading"
REMOTE="https://github.com/Imenya1/r75-automation-trading"
BRANCH="main"

# ── Move into the repo ────────────────────────────────────────────────────────
cd "$REPO_DIR"

# ── Confirm this is a git repo ────────────────────────────────────────────────
if [ ! -d ".git" ]; then
    echo "ERROR: .git not found in $REPO_DIR"
    echo "Initialise the repo first:"
    echo "  cd \"$REPO_DIR\""
    echo "  git init"
    echo "  git remote add origin $REMOTE"
    exit 1
fi

# ── Ensure remote is set ──────────────────────────────────────────────────────
if ! git remote get-url origin &>/dev/null; then
    echo "Remote 'origin' not found — adding it now."
    git remote add origin "$REMOTE"
fi

# ── Show current status ───────────────────────────────────────────────────────
echo "--- git status ---"
git status --short

# ── Prompt for commit message ─────────────────────────────────────────────────
echo ""
read -rp "Commit message (leave blank to skip commit and push as-is): " MSG

if [ -n "$MSG" ]; then
    git add -A
    git commit -m "$MSG"
else
    echo "No new commit — pushing existing HEAD."
fi

# ── Push ──────────────────────────────────────────────────────────────────────
echo ""
echo "Pushing to $REMOTE  branch: $BRANCH"
git push -u origin "$BRANCH"

echo ""
echo "Push complete."
