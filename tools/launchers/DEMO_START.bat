@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\demo-orchestrator.ps1" Start
set "rc=%errorlevel%"
if not "%rc%"=="0" (
  echo.
  echo DEMO_START failed with exit code %rc%.
  pause
)
exit /b %rc%
