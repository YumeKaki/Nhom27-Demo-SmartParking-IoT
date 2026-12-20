@echo off
setlocal
cd /d "%~dp0"
call RUN_V3.bat
exit /b %errorlevel%
