@echo off
for %%I in ("%~dp0..\..") do set "PROJECT_ROOT=%%~fI"
cd /d "%PROJECT_ROOT%"
py -m pip install -r requirements.txt
if errorlevel 1 (
  echo Khong cai duoc thu vien. Kiem tra Python / pip.
  pause
  exit /b 1
)
start "Smart Parking API" cmd /k "py app.py"
timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:8000"
echo May chu dang chay trong cua so Smart Parking API. Dong cua so do de tat server.
