@echo off
REM ============================================================
REM  Looper console launcher — starts on a STABLE address:port.
REM  This binds on ALL interfaces (0.0.0.0:8080) so you can open:
REM     - on this laptop:  http://127.0.0.1:8080   (always works)
REM     - from devices on your network: the laptop's current LAN IP
REM       e.g. http://192.168.x.x:8080  (this IP is what changes as
REM       your Wi-Fi re-connects; see notes below for a FIXED IP)
REM
REM  The PORT is fixed at 8080. Override with WEB_PORT if you must.
REM
REM  NOTE: the engine (autonomous daemon) does NOT auto-start with
REM  the console — hit Start in the UI (or POST /api/engine/start)
REM  after a console restart.
REM
REM  SECURITY: binding 0.0.0.0 makes the console reachable from other
REM  devices on your network. Looper has NO built-in auth, so only do
REM  this on a network you trust. To keep it laptop-only, run:
REM     python -m webapp   (binds 127.0.0.1 only)
REM ============================================================
cd /d "%~dp0"

set "WEB_HOST=0.0.0.0"
set "WEB_PORT=8080"

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] .venv not found. Run: python -m venv .venv first.
  pause
  exit /b 1
)

echo.
echo  Starting Looper console at:
echo     laptop:       http://127.0.0.1:%WEB_PORT%
echo     network:      http://<this-pc-lan-ip>:%WEB_PORT%
echo.
echo  (Press Ctrl+C to stop.)
echo.
".venv\Scripts\python.exe" -m webapp
