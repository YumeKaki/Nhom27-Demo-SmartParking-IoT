@echo off
setlocal
cd /d "%~dp0"
python -m pip install -r requirements-mqtt.txt
if errorlevel 1 (
  echo LOI: cai dependencies that bai.
  exit /b 1
)
echo SETUP thanh cong.
