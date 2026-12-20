@echo off
setlocal

for %%I in ("%~dp0..\..") do set "PROJECT_ROOT=%%~fI"
cd /d "%PROJECT_ROOT%"

set "PARKING_MODE=wokwi_serial"
set "WOKWI_SERIAL_URL=rfc2217://127.0.0.1:4015"
set "WOKWI_SERIAL_DB=%CD%\data\wokwi-serial\server.sqlite3"
set "PARKING_PORT=8000"

echo [1/5] Checking Python serial dependencies
python -c "import serial, fastapi, uvicorn; print('PASS: Python serial/backend dependencies')"
if errorlevel 1 (
  echo FAIL: install with python -m pip install -r firmware\wokwi_serial\requirements.txt
  exit /b 1
)

echo [2/5] Checking that RFC2217 has no existing client
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; if (-not (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue)) { exit 2 }; $clients = @(Get-NetTCPConnection -State Established -ErrorAction Stop | Where-Object { $_.RemotePort -eq 4015 }); if ($clients.Count -gt 0) { exit 1 }; exit 0"
if errorlevel 1 (
  echo FAIL: an RFC2217 client may already be connected, or ownership could not be verified.
  echo Stop the existing adapter/probe before starting another client.
  exit /b 1
)

echo [3/5] Checking firmware build
python -m platformio run -d "%CD%\firmware\wokwi_serial"
if errorlevel 1 (
  echo FAIL: firmware build
  exit /b 1
)

echo [4/5] Waiting for user to start the Wokwi project
echo Open VS Code: firmware\wokwi_serial\diagram.json
echo Start the existing Wokwi simulation, keep the simulator tab visible, then return.
python integrations\wokwi_serial_ping.py --url "%WOKWI_SERIAL_URL%" --timeout 30
if errorlevel 1 (
  echo FAIL: real RFC2217 PING/PONG. No fake serial evidence will be claimed.
  exit /b 1
)

echo [5/5] Starting Smart Parking serial backend
echo Dashboard: http://127.0.0.1:%PARKING_PORT%/
echo Overview: http://127.0.0.1:%PARKING_PORT%/overview
python app.py
exit /b %errorlevel%
