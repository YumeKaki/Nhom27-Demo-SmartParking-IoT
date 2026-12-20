# Dot-source; credentials live only in this PowerShell session.
$root = Split-Path -Parent $PSScriptRoot
$env:PARKING_CLOUD_HOST = 'p0c4518f.ala.asia-southeast1.emqxsl.com'
$env:PARKING_CLOUD_PORT = '8883'
$env:PARKING_CLOUD_DEVICE = 'ESP32-SIM-01'
$env:PARKING_CLOUD_CA = Join-Path $root 'integrations/emqxsl-ca.crt'
$env:PARKING_CLOUD_USER = 'smartparking'
$secret = Read-Host 'MQTT password' -AsSecureString
try { $env:PARKING_CLOUD_PASSWORD = [System.Net.NetworkCredential]::new('', $secret).Password } finally { $secret.Dispose() }
$env:PARKING_MQTT_PROFILE = 'cloud'
$env:PARKING_MODE = 'mqtt_device'
$env:MQTT_HISTORY_DB = Join-Path $root 'data/cloud/server.sqlite3'
$env:DEVICE_DB = Join-Path $root 'data/cloud/device.sqlite3'
