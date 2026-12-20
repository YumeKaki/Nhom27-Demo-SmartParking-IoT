@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0START_CLOUD_SECURE.ps1" %*
exit /b %errorlevel%
