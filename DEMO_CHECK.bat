@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\demo-orchestrator.ps1" Check
set "rc=%errorlevel%"
if not "%rc%"=="0" (
  echo.
  echo DEMO_CHECK found a service issue; exit code %rc%.
  pause
)
exit /b %rc%
