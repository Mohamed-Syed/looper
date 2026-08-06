#!/usr/bin/env bash
# ============================================================
#  Looper console launcher (bash/git-bash) — stable address.
#  Binds 0.0.0.0:8080 so the console is reachable at:
#     - this laptop:        http://127.0.0.1:8080   (always works)
#     - other devices:      http://<LAN-IP>:8080     (LAN IP changes
#                           per network; run show-ip.cmd to find it)
#  Port is fixed at 8080 (override with WEB_PORT if you must).
#
#  NOTE: the engine (autonomous daemon) does NOT auto-start with the
#  console — hit Start in the UI (or POST /api/engine/start) after a
#  console restart.
#
#  SECURITY: 0.0.0.0 exposes the console on your network. Looper has
#  no auth, so only do this on a network you trust. For laptop-only
#  use run plain `python -m webapp` (binds 127.0.0.1 only).
# ============================================================
cd "$(dirname "$0")" || exit 1

export WEB_HOST="${WEB_HOST:-0.0.0.0}"
export WEB_PORT="${WEB_PORT:-8080}"

if [ ! -f ".venv/Scripts/python.exe" ]; then
  echo "[ERROR] .venv not found. Run: python -m venv .venv first." >&2
  exit 1
fi

echo "Starting Looper console:"
echo "   laptop:  http://127.0.0.1:${WEB_PORT}"
echo "   network: http://<this-pc-lan-ip>:${WEB_PORT}   (see show-ip.cmd)"
echo
exec ".venv/Scripts/python.exe" -m webapp
