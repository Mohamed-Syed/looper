@echo off
REM ============================================================
REM  Show where the Looper console is reachable.
REM  Use this when the address "keeps changing" — 127.0.0.1 always
REM  works on this laptop; the LAN IP (for other devices) is shown.
REM ============================================================
setlocal enabledelayedexpansion
echo.
echo  Looper console — on THIS laptop (never changes):
echo     http://127.0.0.1:8080
echo.
echo  Looper console — from other devices on your current network:
for /f "usebackq tokens=1" %%a in (`powershell -NoProfile -Command "Get-NetIPAddress -AddressFamily IPv4 | Where-Object {\"$_.IPAddress\" -notlike '127.*' -and \"$_.IPAddress\" -notlike '169.254.*' -and \"$_.IPAddress\" -notlike '172.*' -and \"$_.PrefixOrigin\" -ne 'WellKnown'} | Select-Object -First 1 -ExpandProperty IPAddress"`) do set "LAN=%%a"
echo     http://%LAN%:8080
echo.
echo  NOTE: %LAN% is your current Wi-Fi IP. It changes when you
echo  reconnect or switch networks. Run this anytime to re-check,
echo  or open start-console.cmd for the permanent-fix options.
echo.
