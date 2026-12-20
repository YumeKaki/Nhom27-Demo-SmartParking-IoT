param([ValidateSet('backend','device','probe')][string]$Mode='backend')
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
. .\integrations\cloud-demo.ps1
try {
    if ($Mode -eq 'backend') { python app.py }
    elseif ($Mode -eq 'device') { python device_simulator.py }
    else { python cloud_smoke.py }
    if ($LASTEXITCODE -ne 0) { throw "Python failed: $LASTEXITCODE" }
} finally { Remove-Item Env:PARKING_CLOUD_PASSWORD -ErrorAction SilentlyContinue }
