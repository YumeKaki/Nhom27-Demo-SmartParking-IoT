param([Parameter(Mandatory)][ValidateSet('Start','Stop','Check')][string]$Action)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$ownerFile = Join-Path $root 'data/cloud/demo-owner.json'
$defaultHttpPort = 8000
$httpPort = if ($env:PARKING_HTTP_PORT) { [int]$env:PARKING_HTTP_PORT } else { $defaultHttpPort }
$url = "http://127.0.0.1:$httpPort"

function Set-DemoPort([int]$port) {
    $script:httpPort = $port
    $script:url = "http://127.0.0.1:$port"
}

function Get-PortListener([int]$port) {
    $line = netstat.exe -ano -p tcp 2>$null | Select-String -Pattern ":$port\s+\S+\s+LISTENING\s+\d+" | Select-Object -First 1
    if (-not $line) { return }
    $match = [regex]::Match($line.Line, 'LISTENING\s+(\d+)')
    if ($match.Success) { return [int]$match.Groups[1].Value }
}

function Test-PortBind([int]$port) {
    $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $port)
    $probe.ExclusiveAddressUse = $true
    try { $probe.Start(); return $true } catch { return $false }
    finally { $probe.Stop() }
}

function Select-DemoPort {
    $explicit = -not [string]::IsNullOrWhiteSpace($env:PARKING_HTTP_PORT)
    if (Test-PortBind $script:httpPort) { return $script:httpPort }
    $listenerPid = Get-PortListener $script:httpPort
    if ($listenerPid) { throw "Port $script:httpPort dang duoc PID $listenerPid su dung; tu choi tao backend trung." }
    if ($explicit) { throw "Khong bind duoc 127.0.0.1:$script:httpPort (port reserve hoac khong kha dung)." }
    $fallback = 8001
    if (Test-PortBind $fallback) { return $fallback }
    $fallbackPid = Get-PortListener $fallback
    if ($fallbackPid) { throw "Port $script:httpPort bi reserve; port $fallback dang duoc PID $fallbackPid su dung." }
    throw "Khong bind duoc 127.0.0.1:$script:httpPort hoac 127.0.0.1:$fallback."
}

function Get-DemoState {
    try {
        $state = Invoke-RestMethod "$url/api/state" -TimeoutSec 2
        if ($state.transport.kind -eq 'MQTT_DEVICE') { return $state }
    } catch { return $null }
}

function Show-DemoState($state) {
    $transport = $state.transport
    Write-Host ('Backend Ready    {0}' -f [bool]$state)
    Write-Host ('Broker Connected {0}' -f ($transport.external_mqtt_connected -eq $true))
    Write-Host ('Device Online    {0}' -f ($transport.device_online -eq $true))
    Write-Host ('Telemetry Fresh  {0}' -f ($transport.stale -eq $false))
}

function Assert-BrokerConnected($state) {
    if (-not $state -or $state.transport.external_mqtt_connected -ne $true) {
        throw 'Backend API da san sang nhung MQTT broker chua ket noi; khong bao MQTT Connected.'
    }
}

function Get-DemoProcess {
    if (-not (Test-Path -LiteralPath $ownerFile -PathType Leaf)) { return }
    $owner = Get-Content -LiteralPath $ownerFile -Raw | ConvertFrom-Json
    $script:ownerRecord = $owner
    $script:ownerProcessUnavailable = $false
    $process = Get-Process -Id $owner.pid -ErrorAction SilentlyContinue
    if (-not $process) {
        # The external process-list utility is unreliable in some managed
        # Windows sessions. The owned listener detects the unsafe case instead.
        $listenerPid = if ($owner.port) { Get-PortListener ([int]$owner.port) }
        if ($listenerPid -eq [int]$owner.pid) {
            $script:ownerProcessUnavailable = $true
        }
        return
    }
    if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $owner.started) {
        $process | Add-Member -NotePropertyName DemoProfile -NotePropertyValue $owner.profile -Force
        $process | Add-Member -NotePropertyName DemoPort -NotePropertyValue $owner.port -Force
        return $process
    }
}

function Find-Code {
    $installations = @()
    $command = Get-Command code.cmd -ErrorAction SilentlyContinue
    if ($command) { $installations += Split-Path -Parent (Split-Path -Parent $command.Source) }
    $installations += Join-Path $env:LOCALAPPDATA 'Programs/Microsoft VS Code'
    $installations += Join-Path $env:ProgramFiles 'Microsoft VS Code'
    foreach ($install in $installations) {
        $exe = Join-Path $install 'Code.exe'
        if (Test-Path -LiteralPath $exe -PathType Leaf) { return $exe }
    }
    throw 'Khong tim thay Code.exe. Cai VS Code hoac them lenh code vao PATH.'
}

function Open-Demo($code, $wokwi, $profile) {
    if ($env:PARKING_DEMO_ORCHESTRATOR -eq '1') {
        Write-Host 'Popup VS Code/Dashboard duoc giao cho DEMO_START.'
        return
    }
    Start-Process $code -ArgumentList @('--new-window', ('"{0}"' -f $wokwi))
    Start-Process $url
    if ($profile -eq 'public-test') { Write-Host 'Trong VS Code: F1 > Wokwi: Start Simulator. Tai Serial, nhap public-test (chi dung du lieu demo).' }
    else { Write-Host 'Trong VS Code: F1 > Wokwi: Start Simulator. Nhap mat khau MQTT tai Wokwi Terminal.' }
}

function Start-Demo {
    $profile = Read-Host 'MQTT profile (cloud/public-test)'
    if ($profile -notin @('cloud','public-test')) { throw 'Profile phai la cloud hoac public-test.' }
    $wokwi = Join-Path $root 'firmware/wokwi_mqtt'
    $running = Get-DemoProcess
    if ($script:ownerProcessUnavailable) { throw "Launcher-owned PID $($script:ownerRecord.pid) dang chay nhung khong the xac minh; tu choi tao backend trung." }
    if ($running) {
        $runningProfile = if ($running.DemoProfile) { $running.DemoProfile } else { 'cloud' }
        if ($runningProfile -ne $profile) { throw "Backend launcher dang chay profile $runningProfile; dung phien do truoc khi chuyen sang $profile." }
        if ($running.DemoPort) {
            if ($env:PARKING_HTTP_PORT -and [int]$env:PARKING_HTTP_PORT -ne [int]$running.DemoPort) { throw 'Backend launcher da chay tren port khac PARKING_HTTP_PORT.' }
            Set-DemoPort ([int]$running.DemoPort)
        }
        $state = Get-DemoState
        Show-DemoState $state
        if (-not $state) { throw 'Backend demo dang chay nhung API chua san sang.' }
        Assert-BrokerConnected $state
        $code = if ($env:PARKING_DEMO_ORCHESTRATOR -eq '1') { $null } else { Find-Code }
        Open-Demo $code $wokwi $profile
        return
    }
    # Probe without keeping the port open; Uvicorn binds after launch.
    Set-DemoPort (Select-DemoPort)

    $ca = Join-Path $root $(if ($profile -eq 'cloud') { 'integrations/emqxsl-ca.crt' } else { 'integrations/mosquitto.org.crt' })
    $config = Get-Content -LiteralPath (Join-Path $wokwi 'wokwi.toml') -Raw
    foreach ($key in @('firmware','elf')) {
        $entry = [regex]::Match($config, ('(?m)^\s*{0}\s*=\s*["'']([^"'']+)["'']' -f $key))
        if (-not $entry.Success) { throw "wokwi.toml thieu $key." }
        $artifact = Join-Path $wokwi $entry.Groups[1].Value
        if (-not (Test-Path -LiteralPath $artifact -PathType Leaf) -or (Get-Item -LiteralPath $artifact).Length -eq 0) {
            throw "Thieu $artifact. Chay python -m platformio run -d firmware/wokwi_mqtt."
        }
    }
    foreach ($file in @($ca, (Join-Path $wokwi 'diagram.json'))) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Thieu $file." }
    }
    $code = if ($env:PARKING_DEMO_ORCHESTRATOR -eq '1') { $null } else { Find-Code }
    $python = (Get-Command python.exe -ErrorAction Stop).Source
    $python = & $python -c 'import ssl, sys, fastapi, uvicorn, paho.mqtt.client; ssl.create_default_context(cafile=sys.argv[1]); print(sys.executable)' $ca
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw 'Python, dependencies MQTT hoac CA khong hop le. Kiem tra SETUP.bat va certificate.'
    }

    $backend = $null
    try {
        New-Item -ItemType Directory -Force (Split-Path -Parent $ownerFile) | Out-Null
        if ($profile -eq 'cloud') {
            . (Join-Path $root 'integrations/cloud-demo.ps1')
            if ([string]::IsNullOrWhiteSpace($env:PARKING_CLOUD_PASSWORD)) { throw 'Mat khau MQTT khong duoc rong.' }
        } else {
            Remove-Item Env:PARKING_CLOUD_PASSWORD,Env:PARKING_CLOUD_USER,Env:MQTT_USER,Env:MQTT_PASSWORD -ErrorAction SilentlyContinue
            $env:PARKING_MQTT_PROFILE = 'public-test'
            $env:PARKING_MODE = 'mqtt_device'
            $env:PARKING_MQTT_NAMESPACE = 'smartparking/public-test/spiot3d-7e39c1/v2'
            $env:PARKING_CLOUD_CA = $ca
            $env:MQTT_HISTORY_DB = Join-Path $root 'data/public-test/server.sqlite3'
            $env:DEVICE_DB = Join-Path $root 'data/public-test/device.sqlite3'
        }
        $env:PARKING_HTTP_PORT = [string]$httpPort
        $backend = Start-Process -PassThru -WindowStyle Hidden -WorkingDirectory $root -FilePath $python -ArgumentList 'app.py'
        Remove-Item Env:PARKING_CLOUD_PASSWORD -ErrorAction SilentlyContinue
        [pscustomobject]@{ pid = $backend.Id; started = $backend.StartTime.ToUniversalTime().Ticks.ToString(); profile = $profile; port = $httpPort } |
            ConvertTo-Json -Compress | Set-Content -LiteralPath $ownerFile -Encoding ASCII

        $deadline = [DateTime]::UtcNow.AddSeconds(45)
        do {
            if ($backend.HasExited) { throw 'Backend da thoat truoc khi API san sang.' }
            $state = Get-DemoState
            if ($state -and $state.transport.external_mqtt_connected -eq $true) { break }
            Start-Sleep -Milliseconds 300
        } while ([DateTime]::UtcNow -lt $deadline)
        if (-not $state) { throw 'Backend API khong san sang trong 45 giay.' }
        if ($state.transport.external_mqtt_connected -ne $true) { throw 'Backend API da san sang nhung MQTT broker khong ket noi sau 45 giay.' }
        $listenerPid = Get-PortListener $httpPort
        if ($listenerPid -ne $backend.Id) { throw "API port $httpPort khong thuoc backend vua khoi dong." }

        Show-DemoState $state
        Open-Demo $code $wokwi $profile
    } catch {
        if ($backend -and -not $backend.HasExited) { $backend.Kill(); $backend.WaitForExit() }
        Remove-Item -LiteralPath $ownerFile -ErrorAction SilentlyContinue
        throw
    } finally {
        Remove-Item Env:PARKING_CLOUD_PASSWORD,Env:PARKING_MQTT_PROFILE,Env:PARKING_MQTT_NAMESPACE,Env:PARKING_CLOUD_HOST,Env:PARKING_CLOUD_PORT,Env:PARKING_CLOUD_DEVICE,Env:PARKING_CLOUD_CA,Env:PARKING_CLOUD_USER,Env:MQTT_USER,Env:MQTT_PASSWORD,Env:PARKING_HTTP_PORT -ErrorAction SilentlyContinue
    }
}

try {
    if ($Action -eq 'Check') {
        $owned = Get-DemoProcess
        if ($owned -and $owned.DemoPort) { Set-DemoPort ([int]$owned.DemoPort) }
        elseif ($script:ownerProcessUnavailable -and $script:ownerRecord.port) { Set-DemoPort ([int]$script:ownerRecord.port) }
        $state = Get-DemoState
        Show-DemoState $state
        if (-not $state) { exit 1 }
        if ($state.transport.external_mqtt_connected -ne $true) {
            [Console]::Error.WriteLine('CHECK_DEMO failed (exit code 1): MQTT broker is disconnected.')
            exit 1
        }
        exit 0
    }

    $sha = [Security.Cryptography.SHA256]::Create()
    $key = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.ToUpperInvariant())))
    $sha.Dispose()
    $mutex = [Threading.Mutex]::new($false, "Local\SmartParkingDemo-$key")
    try {
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) { throw 'Launcher dang thuc hien thao tac khac.' }
        if ($Action -eq 'Start') { Start-Demo }
        else {
            $process = Get-DemoProcess
            if ($process) {
                $process.Kill()
                if (-not $process.WaitForExit(5000)) { throw 'Backend chua dung trong 5 giay.' }
                Write-Host 'Da dung backend cua START_DEMO.'
                if (Test-Path -LiteralPath $ownerFile) { Remove-Item -LiteralPath $ownerFile }
            } elseif ($script:ownerProcessUnavailable) {
                throw "Launcher-owned PID $($script:ownerRecord.pid) van ton tai nhung khong the xac minh; giu owner record, khong dung process khac."
            } else {
                Write-Host 'Khong co backend cua START_DEMO dang chay.'
                if (Test-Path -LiteralPath $ownerFile) { Remove-Item -LiteralPath $ownerFile }
            }
        }
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
    exit 0
} catch {
    $where = if ($_.InvocationInfo.ScriptLineNumber) { ' at line {0}' -f $_.InvocationInfo.ScriptLineNumber } else { '' }
    [Console]::Error.WriteLine(('START_DEMO {0} (exit code 1): {1}{2}' -f $Action.ToUpperInvariant(),$_.Exception.Message,$where))
    exit 1
}
