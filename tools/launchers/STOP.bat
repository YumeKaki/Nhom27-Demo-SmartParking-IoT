@echo off
setlocal
for %%I in ("%~dp0..\..") do set "PARKING_STOP_ROOT=%%~fI"
powershell -NoProfile -Command "$q=[char]34; $entry=[regex]::Escape($q + (Join-Path $env:PARKING_STOP_ROOT 'app.py') + $q); $p=Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(?:w|[0-9.]+)?\.exe$' -and $_.CommandLine -match ($entry + '(?:\s|$)') }; if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction Stop }; Write-Host 'Da dung backend cua launcher trong thu muc nay. Launcher se dong simulator neu co.' } else { Write-Host 'Khong thay backend cua demo trong thu muc nay. Voi phien chay tay, nhan Ctrl+C tai cua so da khoi dong.' }"
exit /b %errorlevel%
