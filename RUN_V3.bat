@echo off

setlocal

cd /d "%~dp0"

if /I "%~1"=="cloud" goto cloud

if /I "%~1"=="telegram" goto telegram

if /I "%~1"=="fallback" goto fallback

python run_mqtt_demo.py %*

set "result=%errorlevel%"

if not "%result%"=="0" echo LOCAL DEMO FAILED. Review the component logs above.

if "%~1"=="" pause

exit /b %result%

:fallback
python run_mqtt_demo.py %2 %3 %4 %5 %6 %7 %8 %9
exit /b %errorlevel%
:cloud

echo Archived cloud diagnostic only; not the local demo.

python cloud_smoke.py

exit /b %errorlevel%

:telegram

python telegram_monitor.py

exit /b %errorlevel%
