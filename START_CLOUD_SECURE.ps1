param([ValidateSet('simulator', 'backend')][string]$Mode = 'simulator')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$secret = Read-Host 'Mat khau MQTT smartparking' -AsSecureString
$password = [System.Net.NetworkCredential]::new('', $secret).Password
$secret.Dispose()
if ([string]::IsNullOrWhiteSpace($password)) { throw 'Mat khau MQTT khong duoc rong' }

$env:PARKING_CLOUD_HOST = 'p0c4518f.ala.asia-southeast1.emqxsl.com'
$env:PARKING_CLOUD_PORT = '8883'
$env:PARKING_CLOUD_USER = 'smartparking'
$env:PARKING_CLOUD_PASSWORD = $password
$env:PARKING_CLOUD_DEVICE = 'ESP32-SIM-01'
$env:PARKING_CLOUD_CA = Join-Path $PSScriptRoot 'integrations/emqxsl-ca.crt'
$env:PARKING_MQTT_PROFILE = 'cloud'
$env:PARKING_MODE = 'mqtt_device'
if (-not (Test-Path $env:PARKING_CLOUD_CA)) { throw 'Thieu integrations/emqxsl-ca.crt' }

New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot 'data/cloud') | Out-Null
$env:MQTT_HISTORY_DB = Join-Path $PSScriptRoot 'data/cloud/server.sqlite3'
$env:DEVICE_DB = Join-Path $PSScriptRoot 'data/cloud/device.sqlite3'

$backend = $null
$device = $null
try {
    $backend = Start-Process -PassThru -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -FilePath 'python' -ArgumentList ('"{0}"' -f (Join-Path $PSScriptRoot 'app.py'))
    if ($Mode -eq 'simulator') {
        $device = Start-Process -PassThru -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -FilePath 'python' -ArgumentList ('"{0}"' -f (Join-Path $PSScriptRoot 'device_simulator.py'))
    }
    Remove-Item Env:PARKING_CLOUD_PASSWORD -ErrorAction SilentlyContinue
    Remove-Variable password

    Start-Sleep -Seconds 3
    if ($backend.HasExited -or ($device -and $device.HasExited)) {
        throw 'Backend hoac simulator da thoat. Kiem tra port 8000, cau hinh va dependencies.'
    }
    Start-Process 'http://127.0.0.1:8000'
    Write-Host "Mode Cloud: $Mode. Nhan Ctrl+C trong cua so nay de dung."
    while (-not $backend.HasExited -and (-not $device -or -not $device.HasExited)) { Start-Sleep -Seconds 1 }
} finally {
    foreach ($process in @($backend, $device)) {
        if ($process -and -not $process.HasExited) { $process.Kill() }
    }
    Remove-Item Env:PARKING_CLOUD_PASSWORD -ErrorAction SilentlyContinue
}
