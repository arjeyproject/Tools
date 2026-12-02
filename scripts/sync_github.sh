#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# sync_github.sh — sync the panelcf project from THIS SERVER to both GitHub
# repositories:
#   origin -> arjeyproject/panelcf   (development mirror)
#   tools  -> arjeyproject/Tools     (public distribution repo — the one-line
#                                     installer lives here; this branch is
#                                     force-mirrored from the server)
#
# The server copy (/root/panelcf) is the single source of truth.
# Usage:
#   bash /root/panelcf/scripts/sync_github.sh "optional commit message"
# ---------------------------------------------------------------------------
set -euo pipefail

cd /root/panelcf

# 1) Commit any pending changes
if [ -n "$(git status --porcelain)" ]; then
  git add -A
  git commit -m "sync from server $(date -u '+%Y-%m-%d %H:%M') UTC — ${1:-auto}"
fi

# 2) Push to both repos.
#    '+main:main' force-mirrors the Tools branch: after the first push the
#    histories are identical, so it behaves like a normal fast-forward push —
#    but if anyone ever edits the Tools repo directly on GitHub, the next sync
#    restores the server version (server wins, by design).
git push origin main
git push tools +main:main

echo "[OK] GitHub sync complete: arjeyproject/panelcf + arjeyproject/Tools"
