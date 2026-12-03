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
# V8.2: the WARP pool service (/opt/warpbot) is mirrored into warpbot/ in the
# repo first (code only — venv/data/logs/.env stay runtime-local), so the
# one-line installer can rebuild a complete server from GitHub alone.
# Usage:
#   bash /root/panelcf/scripts/sync_github.sh "optional commit message"
# ---------------------------------------------------------------------------
set -euo pipefail

cd /root/panelcf

# 0.0) self-heal git plumbing a fresh server install loses (remote + identity)
git remote get-url tools >/dev/null 2>&1 || \
  git remote add tools https://github.com/arjeyproject/Tools.git
git config user.name >/dev/null 2>&1 || \
  git config user.name "arjeyproject"
git config user.email >/dev/null 2>&1 || \
  git config user.email "arjeyproject@users.noreply.github.com"

# 0) mirror the runtime pool service (/opt/warpbot) into the repo (code only)
if [ -d /opt/warpbot ] && [ -d /root/panelcf/warpbot ]; then
  tar -C /opt/warpbot \
      --exclude=venv --exclude=__pycache__ --exclude=data --exclude=logs \
      --exclude="./.env" --exclude="*.bak*" --exclude="*.pcap" --exclude="*.pyc" -cf - . \
    | tar -C /root/panelcf/warpbot -xf -
  cp /opt/warpbot/.env.example /root/panelcf/warpbot/.env.example 2>/dev/null || true
  chmod 600 /root/panelcf/warpbot/.env.example 2>/dev/null || true
fi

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
# Tools is the PRIMARY distribution repo now (the one-line installer lives here).
# panelcf (origin) is optional: it was deleted/renamed on GitHub at some point —
# if it ever comes back, it syncs again automatically.
if git push tools +main:main; then
  echo "[OK] Tools sync complete: arjeyproject/Tools"
else
  echo "[FAIL] Tools push failed" >&2
  exit 1
fi
if git push origin main 2>/dev/null; then
  echo "[OK] panelcf mirror also pushed"
else
  echo "[WARN] origin (arjeyproject/panelcf) unreachable — skipped (Tools is the source of truth)"
fi
