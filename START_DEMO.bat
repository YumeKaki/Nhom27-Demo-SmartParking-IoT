@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\demo-launcher.ps1" Start
set "rc=%errorlevel%"
if not "%rc%"=="0" (
  echo.
  echo START_DEMO failed with exit code %rc%.
  pause
)
exit /b %rc%
