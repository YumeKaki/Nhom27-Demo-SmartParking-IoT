param(
    [Parameter(Mandatory)]
    [ValidateSet('Start','Check','Stop')]
    [string]$Action
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backendScript = Join-Path $PSScriptRoot 'demo-launcher.ps1'
$backendOwnerFile = Join-Path $root 'data/public-test/demo-owner.json'
$orchestratorDir = Join-Path $root 'data/demo-orchestrator'
$ownerFile = Join-Path $orchestratorDir 'owner.json'
$nodeRedDir = Join-Path $env:USERPROFILE '.node-red'
$nodeRedUrl = 'http://127.0.0.1:1880'
$wokwiDir = Join-Path $root 'firmware/wokwi_mqtt'
$publicNamespace = 'smartparking/public-test/spiot3d-7e39c1/v2'
$publicCa = Join-Path $root 'integrations/mosquitto.org.crt'
$script:backendUrl = $null
$script:backendState = $null
$script:backendOwner = $null
$script:nodeRedFlows = $null
$script:nodeRedApiAvailable = $false
$script:nodeRedFlowState = $null
$script:nodeRedMqttConnected = $null
$script:nodeRedConfigMatch = $null
$script:nodeRedRunning = $false
$script:dashboardReady = $false
$script:popupIncomplete = $false
$script:record = $null

function Write-Check([string]$name, [string]$result, [string]$detail = '') {
    $suffix = if ($detail) { " - $detail" } else { '' }
    Write-Host ('[{0}] {1}{2}' -f $result,$name,$suffix)
}

function Read-Record {
    if (Test-Path -LiteralPath $ownerFile -PathType Leaf) {
        try { return (Get-Content -LiteralPath $ownerFile -Raw | ConvertFrom-Json) }
        catch { throw "Owner record orchestrator khong doc duoc: $ownerFile" }
    }
    return [pscustomobject]@{
        version = 1
        popupFlags = [pscustomobject]@{ vscode = $false; dashboard = $false; nodeRed = $false }
        backend = [pscustomobject]@{ startedByOrchestrator = $false; pid = 0; started = ''; port = 0 }
        nodeRed = [pscustomobject]@{ startedByOrchestrator = $false; pid = 0; started = ''; executable = ''; userDir = $nodeRedDir }
    }
}

function Save-Record {
    New-Item -ItemType Directory -Force -Path $orchestratorDir | Out-Null
    $record | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $ownerFile -Encoding ASCII
}

function Get-Owner([string]$path) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    try { return (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json) }
    catch { throw "Owner record khong hop le: $path" }
}

function Get-PortListener([int]$port) {
    $line = netstat.exe -ano -p tcp 2>$null | Select-String -Pattern (":{0}\s+\S+\s+LISTENING\s+\d+" -f $port) | Select-Object -First 1
    if (-not $line) { return 0 }
    $m = [regex]::Match($line.Line,'LISTENING\s+(\d+)')
    if ($m.Success) { return [int]$m.Groups[1].Value }
    return 0
}

function Test-TcpPort([int]$port) {
    $client = [Net.Sockets.TcpClient]::new()
    try {
        $pending = $client.BeginConnect([Net.IPAddress]::Loopback,$port,$null,$null)
        if (-not $pending.AsyncWaitHandle.WaitOne(700)) { return $false }
        $client.EndConnect($pending)
        return $true
    } catch { return $false }
    finally { $client.Dispose() }
}

function Get-BackendSnapshot {
    $owners = @()
    $stored = Get-Owner $backendOwnerFile
    if ($stored -and $stored.port) { $owners += [int]$stored.port }
    foreach ($port in @(8000,8001)) { if ($port -notin $owners) { $owners += $port } }
    foreach ($port in $owners) {
        try {
            $s = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/state" -TimeoutSec 2
            if ($s.transport.kind -eq 'MQTT_DEVICE') {
                $script:backendUrl = "http://127.0.0.1:$port"
                $script:backendState = $s
                $script:backendOwner = $stored
                return $s
            }
        } catch { }
    }
    return $null
}

function Test-BackendOwner([object]$owner) {
    if (-not $owner -or -not $owner.pid -or -not $owner.started -or -not $owner.port) { return $false }
    $p = Get-Process -Id ([int]$owner.pid) -ErrorAction SilentlyContinue
    if (-not $p) { return $false }
    try { $ticks = $p.StartTime.ToUniversalTime().Ticks.ToString() } catch { return $false }
    if ($ticks -ne [string]$owner.started) { return $false }
    return ((Get-PortListener ([int]$owner.port)) -eq [int]$owner.pid)
}

function Invoke-BackendStart {
    $inputFile = Join-Path $env:TEMP ('smart-parking-profile-{0}.txt' -f [guid]::NewGuid().ToString('N'))
    [IO.File]::WriteAllText($inputFile,"public-test`r`n",[Text.Encoding]::ASCII)
    $shell = (Get-Command powershell.exe -ErrorAction Stop).Source
    $launcherArgs = @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"{0}"' -f $backendScript),'Start')
    $env:PARKING_DEMO_ORCHESTRATOR = '1'
    try {
        $p = Start-Process -FilePath $shell -ArgumentList $launcherArgs -WorkingDirectory $root -RedirectStandardInput $inputFile -PassThru -Wait -NoNewWindow
        if ($p.ExitCode -ne 0) { throw "Backend launcher thoat ma $($p.ExitCode)." }
    } finally {
        Remove-Item Env:PARKING_DEMO_ORCHESTRATOR -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $inputFile -Force -ErrorAction SilentlyContinue
    }
}

function Invoke-BackendStop {
    $shell = (Get-Command powershell.exe -ErrorAction Stop).Source
    $launcherArgs = @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"{0}"' -f $backendScript),'Stop')
    $p = Start-Process -FilePath $shell -ArgumentList $launcherArgs -WorkingDirectory $root -PassThru -Wait -NoNewWindow
    if ($p.ExitCode -ne 0) { throw "Backend STOP_DEMO thoat ma $($p.ExitCode)." }
}

function Test-HttpPage([string]$url, [string]$requiredText = '') {
    try {
        $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
        if ($response.StatusCode -lt 200 -or $response.StatusCode -ge 400) { return $false }
        if ($requiredText -and $response.Content -notmatch $requiredText) { return $false }
        return $true
    } catch { return $false }
}

function Get-NodeRedFlows {
    try {
        $headers = @{ 'Node-RED-API-Version' = 'v2' }
        $flows = Invoke-RestMethod -Uri "$nodeRedUrl/flows" -Headers $headers -TimeoutSec 3
        if ($flows.flows) { return @($flows.flows) }
        if ($flows -is [System.Array]) { return @($flows) }
    } catch { }
    return $null
}

function Test-NodeRedConfig($flows) {
    if (-not $flows) { return $null }
    $tab = $flows | Where-Object { $_.id -eq 'spmon' -and $_.type -eq 'tab' } | Select-Object -First 1
    if (-not $tab) { return $false }
    $sub = $flows | Where-Object { $_.type -eq 'mqtt in' -and $_.z -eq 'spmon' -and $_.name -eq 'Device telemetry' } | Select-Object -First 1
    if (-not $sub) { return $false }
    $broker = $flows | Where-Object { $_.id -eq $sub.broker -and $_.type -eq 'mqtt-broker' } | Select-Object -First 1
    if (-not $broker) { return $false }
    $tls = $flows | Where-Object { $_.id -eq $broker.tls -and $_.type -eq 'tls-config' } | Select-Object -First 1
    if (-not $tls) { return $false }
    $expectedTopic = "$publicNamespace/ESP32-SIM-01/telemetry"
    $expectedCa = (Join-Path $root 'integrations/mosquitto.org.crt')
    $topicOkay = ($sub.topic -eq $expectedTopic -and [string]$sub.qos -eq '1')
    $brokerOkay = ($broker.broker -eq 'test.mosquitto.org' -and [string]$broker.port -eq '8883' -and $broker.usetls -eq $true -and $broker.tls -eq $tls.id -and $broker.clientid -eq 'node-red-spiot3d-public-7e39c1')
    $tlsOkay = ($tls.verifyservercert -eq $true -and $tls.servername -eq 'test.mosquitto.org' -and $tls.ca -eq $expectedCa)
    $forbidden = [bool]($flows | Where-Object { $_.z -eq 'spmon' -and $_.type -match '^(mqtt out|sqlite.*|.*database.*|file|exec)$' })
    return ($topicOkay -and $brokerOkay -and $tlsOkay -and -not $forbidden)
}

function Get-NodeRedSnapshot {
    $portOpen = Test-TcpPort 1880
    if (-not $portOpen) { return $false }
    $page = Test-HttpPage $nodeRedUrl 'Node-RED'
    if (-not $page) { return $null }
    $script:nodeRedRunning = $true
    $script:nodeRedFlows = Get-NodeRedFlows
    $script:nodeRedApiAvailable = [bool]$script:nodeRedFlows
    if ($script:nodeRedApiAvailable) { $script:nodeRedConfigMatch = Test-NodeRedConfig $script:nodeRedFlows }
    try { $script:nodeRedFlowState = (Invoke-RestMethod -Uri "$nodeRedUrl/flows/state" -TimeoutSec 2).state } catch { $script:nodeRedFlowState = $null }
    # Node-RED's standard Admin API reports flow deployment state, not per-node
    # MQTT connection state. Never infer MQTT Connected from process/port alone.
    $script:nodeRedMqttConnected = $null
    return $true
}

function Find-NodeRedRuntime {
    $nodePaths = @(
        (Join-Path $env:APPDATA 'npm/node.exe'),
        (Join-Path $env:ProgramFiles 'nodejs/node.exe')
    )
    $nodeCommand = Get-Command node.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($nodeCommand) { $nodePaths += $nodeCommand.Source }
    $nodePath = $nodePaths | Select-Object -Unique | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if (-not $nodePath) { throw 'Khong tim thay node.exe trong PATH hoac thu muc Node.js chuan.' }
    $scripts = @()
    $nodeRedCommand = Get-Command node-red.cmd,node-red -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($nodeRedCommand) {
        $base = Split-Path -Parent $nodeRedCommand.Source
        $scripts += Join-Path $base 'node_modules/node-red/red.js'
    }
    $npm = Join-Path $env:APPDATA 'npm'
    $scripts += Join-Path $npm 'node_modules/node-red/red.js'
    $scripts += Join-Path $env:ProgramFiles 'nodejs/node_modules/node-red/red.js'
    $npmCommand = Get-Command npm.cmd,npm -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($npmCommand) {
        try {
            $globalModules = (& $npmCommand.Source root -g 2>$null | Select-Object -First 1)
            if ($globalModules) { $scripts += Join-Path $globalModules 'node-red/red.js' }
        } catch { }
    }
    foreach ($scriptPath in ($scripts | Select-Object -Unique)) {
        if (Test-Path -LiteralPath $scriptPath -PathType Leaf) {
            return [pscustomobject]@{ Node = $nodePath; Script = $scriptPath }
        }
    }
    throw 'Khong tim thay node-red/red.js trong cac thu muc npm global thong dung.'
}

function Start-NodeRed {
    if (-not (Test-Path -LiteralPath $nodeRedDir -PathType Container) -or -not (Test-Path -LiteralPath (Join-Path $nodeRedDir 'settings.js') -PathType Leaf)) {
        throw "Khong tim thay Node-RED user directory hien tai: $nodeRedDir"
    }
    if (Test-TcpPort 1880) {
        if (Test-HttpPage $nodeRedUrl 'Node-RED') { return $false }
        throw 'Port 1880 dang duoc dung nhung khong xac minh duoc Node-RED; khong tao instance trung.'
    }
    $runtime = Find-NodeRedRuntime
    $process = Start-Process -FilePath $runtime.Node -ArgumentList @($runtime.Script,'--userDir',$nodeRedDir) -WorkingDirectory $nodeRedDir -WindowStyle Hidden -PassThru
    $record.nodeRed = [pscustomobject]@{ startedByOrchestrator = $true; pid = $process.Id; started = $process.StartTime.ToUniversalTime().Ticks.ToString(); executable = $runtime.Node; userDir = $nodeRedDir }
    Save-Record
    $limit = [DateTime]::UtcNow.AddSeconds(35)
    do {
        if ($process.HasExited) { throw 'Node-RED da thoat truoc khi port 1880 san sang.' }
        if (Test-HttpPage $nodeRedUrl 'Node-RED') { return $true }
        Start-Sleep -Milliseconds 400
    } while ([DateTime]::UtcNow -lt $limit)
    throw 'Node-RED khong san sang tai 127.0.0.1:1880 sau 35 giay.'
}

function Find-Code {
    $paths = @()
    $command = Get-Command code.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { $paths += Join-Path (Split-Path -Parent (Split-Path -Parent $command.Source)) 'Code.exe' }
    $paths += Join-Path $env:LOCALAPPDATA 'Programs/Microsoft VS Code/Code.exe'
    $paths += Join-Path $env:ProgramFiles 'Microsoft VS Code/Code.exe'
    foreach ($path in $paths) { if (Test-Path -LiteralPath $path -PathType Leaf) { return $path } }
    throw 'Khong tim thay Code.exe.'
}

function Test-WokwiWindowOpen {
    try {
        $needle = [regex]::Escape($wokwiDir)
        $apps = Get-CimInstance Win32_Process -Filter "Name='Code.exe'" -ErrorAction Stop
        return [bool]($apps | Where-Object { $_.CommandLine -and $_.CommandLine -match $needle })
    } catch {
        if (Get-Process Code -ErrorAction SilentlyContinue) { return $null }
        return $false
    }
}

function Open-Apps {
    if (-not $record.popupFlags.vscode) {
        try {
            $wokwiOpen = Test-WokwiWindowOpen
            if ($null -eq $wokwiOpen) {
                Write-Check 'VS Code Wokwi project' 'WAIT' 'VS Code is running but workspace detection is unavailable; left the existing app untouched.'
                $script:popupIncomplete = $true
            } elseif (-not $wokwiOpen) {
                $code = Find-Code
                Start-Process -FilePath $code -ArgumentList @('--new-window',('"{0}"' -f $wokwiDir)) | Out-Null
                $record.popupFlags.vscode = $true
                Save-Record
                Write-Check 'VS Code Wokwi project' 'PASS' 'opened firmware/wokwi_mqtt'
            } else {
                Write-Check 'VS Code Wokwi project' 'PASS' 'reused existing workspace'
                $record.popupFlags.vscode = $true
                Save-Record
            }
        } catch { $script:popupIncomplete = $true; Write-Check 'VS Code Wokwi project' 'FAIL' $_.Exception.Message }
    } else { Write-Check 'VS Code Wokwi project' 'PASS' 'already opened; not duplicating it' }
    if (-not $record.popupFlags.dashboard) {
        try {
            Start-Process -FilePath $script:backendUrl | Out-Null
            $record.popupFlags.dashboard = $true
            Save-Record
            Write-Check 'Dashboard popup' 'PASS' $script:backendUrl
        } catch { $script:popupIncomplete = $true; Write-Check 'Dashboard popup' 'FAIL' $_.Exception.Message }
    } else { Write-Check 'Dashboard popup' 'PASS' 'already opened; not duplicating it' }
    if ($script:nodeRedRunning -and -not $record.popupFlags.nodeRed) {
        try {
            Start-Process -FilePath $nodeRedUrl | Out-Null
            $record.popupFlags.nodeRed = $true
            Save-Record
            Write-Check 'Node-RED Editor popup' 'PASS' $nodeRedUrl
        } catch { $script:popupIncomplete = $true; Write-Check 'Node-RED Editor popup' 'FAIL' $_.Exception.Message }
    } elseif ($script:nodeRedRunning) { Write-Check 'Node-RED Editor popup' 'PASS' 'already opened; not duplicating it' }
}

function Print-Status {
    $s = $script:backendState
    $backendReady = [bool]$s
    $broker = ($s -and $s.transport.external_mqtt_connected -eq $true)
    $online = ($s -and $s.transport.device_online -eq $true)
    $fresh = ($s -and $s.transport.stale -eq $false)
    Write-Check 'Backend Ready' $(if ($backendReady) {'PASS'} else {'FAIL'})
    $port = if ($script:backendUrl) { ([uri]$script:backendUrl).Port } else { 8000 }
    $backendPid = if ($script:backendOwner) { [int]$script:backendOwner.pid } else { 0 }
    $listener = Get-PortListener $port
    $owned = Test-BackendOwner $script:backendOwner
    Write-Check 'Backend process ownership (PID + start time)' $(if ($owned) {'PASS'} else {'FAIL'})
    Write-Check 'Backend profile public-test' $(if ($owned -and $script:backendOwner.profile -eq 'public-test') {'PASS'} else {'FAIL'})
    Write-Check "Port $port listener" $(if ($backendReady -and $listener -gt 0 -and $owned -and $listener -eq $backendPid) {'PASS'} else {'FAIL'}) $(if ($listener) {"PID $listener"} else {'no listener'})
    if ($port -ne 8000) { Write-Check 'Port 8000 default' 'WAIT' "launcher selected port $port" }
    Write-Check 'MQTT Broker Connected' $(if ($broker) {'PASS'} else {'FAIL'})
    $telegramStatus = $null
    if ($script:backendUrl) {
        try { $telegramStatus = Invoke-RestMethod -Uri "$script:backendUrl/api/telegram/status" -TimeoutSec 2 } catch { }
    }
    Write-Check 'Telegram Configured' $(if ($telegramStatus -and $telegramStatus.configured) {'PASS'} elseif ($telegramStatus) {'WAIT'} else {'WAIT'}) $(if ($telegramStatus -and $telegramStatus.configured) {'runtime configuration present'} else {'NOT_CONFIGURED; set TELEGRAM_BOT_TOKEN in backend environment'})
    Write-Check 'Telegram Service Ready' $(if ($telegramStatus -and $telegramStatus.service_ready) {'PASS'} else {'WAIT'})
    Write-Check 'Telegram Last Notification Result' $(if ($telegramStatus) {'INFO'} else {'WAIT'}) $(if ($telegramStatus) {[string]$telegramStatus.last_notification_result} else {'API status unavailable'})
    Write-Check 'Node-RED Running / port 1880' $(if ($script:nodeRedRunning) {'PASS'} else {'FAIL'}) $(if ($script:nodeRedRunning) {$nodeRedUrl} else {'listener/API unavailable'})
    if ($null -ne $script:nodeRedFlowState) {
        Write-Check 'Node-RED flow runtime state' $(if ($script:nodeRedFlowState -eq 'start') {'PASS'} else {'FAIL'}) ([string]$script:nodeRedFlowState)
    } else { Write-Check 'Node-RED flow runtime state' 'WAIT' 'runtimeState endpoint unavailable or disabled' }
    if ($script:nodeRedApiAvailable) {
        Write-Check 'Node-RED public-test flow config' $(if ($script:nodeRedConfigMatch) {'PASS'} else {'FAIL'})
    } else {
        Write-Check 'Node-RED flow config via Admin API' 'WAIT' 'API unavailable or protected'
    }
    Write-Check 'Node-RED MQTT Connected' 'WAIT' 'per-node connection status is not exposed by the standard Admin API; inspect Editor node status'
    Write-Check 'Wokwi Device Online' $(if ($online) {'PASS'} else {'WAIT'})
    Write-Check 'Telemetry Fresh' $(if ($fresh) {'PASS'} else {'WAIT'})
    $script:dashboardReady = if ($script:backendUrl) { Test-HttpPage $script:backendUrl } else { $false }
    Write-Check 'Dashboard HTTP' $(if ($script:dashboardReady) {'PASS'} else {'FAIL'}) $(if ($script:backendUrl) {$script:backendUrl} else {'backend route unavailable'})
    if ($backendReady -and $broker -and $script:nodeRedRunning -and $script:nodeRedConfigMatch) {
        Write-Host 'INFRA READY (Node-RED MQTT node status must be confirmed in Editor).'
    } else {
        Write-Host 'INFRA READY: WAIT'
    }
    if ($backendReady -and $broker -and $script:nodeRedRunning -and $script:nodeRedConfigMatch -and $script:nodeRedMqttConnected -eq $true -and $online -and $fresh -and $script:dashboardReady) {
        Write-Host '================================'
        Write-Host 'SMART PARKING IOT 3D'
        Write-Host 'DEMO READY'
        Write-Host '================================'
        return $true
    }
    Write-Host 'DEMO READY: WAIT (confirm Node-RED MQTT connection in the Editor).'
    return $false
}

function Refresh-All {
    $null = Get-BackendSnapshot
    $null = Get-NodeRedSnapshot
}

function Start-OrchestratedDemo {
    $record = Read-Record
    $backendState = Get-BackendSnapshot
    $backendMeta = Get-Owner $backendOwnerFile
    if ($backendState) {
        if (-not (Test-BackendOwner $backendMeta)) { throw 'API tai port 8000/8001 san sang nhung khong the xac minh PID + start time cua START_DEMO; khong tao backend trung.' }
        if ($backendMeta.profile -ne 'public-test') { throw "Backend dang chay profile '$($backendMeta.profile)', yeu cau public-test; hay dung dung launcher chu so huu truoc." }
        $record.backend = [pscustomobject]@{ startedByOrchestrator = [bool]$record.backend.startedByOrchestrator; pid = [int]$backendMeta.pid; started = [string]$backendMeta.started; port = [int]$backendMeta.port }
    } else {
        if (Test-BackendOwner $backendMeta) { throw 'Backend launcher-owned PID van chay nhung API khong ready; khong tao instance thu hai.' }
        Invoke-BackendStart
        $backendMeta = Get-Owner $backendOwnerFile
        if (-not (Test-BackendOwner $backendMeta) -or $backendMeta.profile -ne 'public-test') { throw 'START_DEMO khong tao duoc backend public-test co ownership hop le.' }
        $backendState = Get-BackendSnapshot
        if (-not $backendState -or $backendState.transport.external_mqtt_connected -ne $true) { throw 'Backend/API hoac broker public-test chua ready sau START_DEMO.' }
        $record.backend = [pscustomobject]@{ startedByOrchestrator = $true; pid = [int]$backendMeta.pid; started = [string]$backendMeta.started; port = [int]$backendMeta.port }
    }
    Save-Record

    $nodeReady = Get-NodeRedSnapshot
    if ($nodeReady -eq $false) {
        try { $nodeStarted = Start-NodeRed; $nodeReady = $true }
        catch { Write-Check 'Node-RED start' 'FAIL' $_.Exception.Message; $nodeReady = $false }
    } elseif ($nodeReady -eq $true) {
        if (-not (Test-NodeRedOwner $record.nodeRed)) { $record.nodeRed.startedByOrchestrator = $false; $record.nodeRed.pid = 0; $record.nodeRed.started = '' }
    }
    if ($nodeReady) { $null = Get-NodeRedSnapshot }
    $null = Get-BackendSnapshot
    Open-Apps
    $demoReady = Print-Status
    if (-not $nodeReady) { exit 2 }
    if ($script:nodeRedConfigMatch -eq $false) { exit 2 }
    if (-not $script:backendState -or -not $script:backendState.transport.external_mqtt_connected -or -not $script:dashboardReady) { exit 1 }
    if ($script:popupIncomplete) { exit 2 }
    return $demoReady
}

function Test-NodeRedOwner([object]$owner) {
    if (-not $owner -or -not $owner.startedByOrchestrator -or -not $owner.pid -or -not $owner.started) { return $false }
    $p = Get-Process -Id ([int]$owner.pid) -ErrorAction SilentlyContinue
    if (-not $p) { return $false }
    try { return ($p.StartTime.ToUniversalTime().Ticks.ToString() -eq [string]$owner.started -and $p.Path -eq [string]$owner.executable) }
    catch { return $false }
}

function Stop-OrchestratedDemo {
    $record = Read-Record
    $errors = @()
    if ($record.backend.startedByOrchestrator) {
        $backendMeta = Get-Owner $backendOwnerFile
        if (-not (Test-BackendOwner $backendMeta) -or [int]$backendMeta.pid -ne [int]$record.backend.pid -or [string]$backendMeta.started -ne [string]$record.backend.started) {
            $errors += 'Backend ownership check failed; process left running.'
        } else {
            try { Invoke-BackendStop; $record.backend.startedByOrchestrator = $false; $record.backend.pid = 0; $record.backend.started = ''; $record.backend.port = 0 }
            catch { $errors += $_.Exception.Message }
        }
    } else { Write-Host 'Backend was reused or not owned by DEMO_START; left running.' }

    if ($record.nodeRed.startedByOrchestrator) {
        if (-not (Test-NodeRedOwner $record.nodeRed)) {
            $errors += 'Node-RED PID/start-time ownership check failed; process left running.'
        } else {
            $p = Get-Process -Id ([int]$record.nodeRed.pid)
            $p.Kill()
            if (-not $p.WaitForExit(8000)) { $errors += 'Owned Node-RED process did not stop within 8 seconds.' }
            else { $record.nodeRed.startedByOrchestrator = $false; $record.nodeRed.pid = 0; $record.nodeRed.started = ''; Write-Host 'Stopped launcher-owned Node-RED process.' }
        }
    } else { Write-Host 'Node-RED was reused or not owned by DEMO_START; left running.' }
    Save-Record
    if ($errors.Count) { foreach ($e in $errors) { Write-Check 'STOP' 'FAIL' $e }; exit 1 }
    Write-Host 'Browser and VS Code windows left open; they may predate this launcher.'
}

try {
    if ($Action -eq 'Stop') { Stop-OrchestratedDemo; exit 0 }
    if ($Action -eq 'Start') {
        $null = Start-OrchestratedDemo
        exit 0
    }
    Refresh-All
    $null = Print-Status
    $brokerReady = ($script:backendState -and $script:backendState.transport.external_mqtt_connected -eq $true)
    if (-not $script:backendState -or -not $brokerReady -or -not (Test-BackendOwner $script:backendOwner) -or $script:backendOwner.profile -ne 'public-test' -or -not $script:nodeRedRunning -or $script:nodeRedConfigMatch -ne $true -or -not $script:dashboardReady) { exit 1 }
    exit 0
} catch {
    [Console]::Error.WriteLine(('DEMO_{0} failed: {1}' -f $Action.ToUpperInvariant(),$_.Exception.Message))
    exit 1
}
