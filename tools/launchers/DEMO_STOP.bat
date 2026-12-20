@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\demo-orchestrator.ps1" Stop
set "rc=%errorlevel%"
if not "%rc%"=="0" (
  echo.
  echo DEMO_STOP could not stop every owned process; exit code %rc%.
  pause
)
exit /b %rc%
