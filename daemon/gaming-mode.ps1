param([Parameter(ValueFromRemainingArguments = $true)][string[]]$ArgsList)

$ErrorActionPreference = 'Stop'

if (-not $ArgsList -or $ArgsList.Count -eq 0) { $ArgsList = @("status") }
$first = $ArgsList[0].TrimStart('-').ToLowerInvariant()

if ($first -in @("help", "h")) {
@"
Game Mode Extreme v3.2 CLI (Windows 11 -- Game-Only Full Lockdown + Light Multitask + 3-Layer Auto-Classifier + Embedded MCP)

Usage:
  gaming-mode ui | settings    Open the native Windows 11 Game Mode Extreme settings app
  gaming-mode status           Show live state (OFF / MULTITASK / LOCKDOWN), displays, games, Apollo/Audio guards
  gaming-mode dry-run          Inspect exact apps, displays & services Lockdown will pause (no changes)
  gaming-mode telemetry        Print live NVIDIA NVML, Lenovo EC CPU/Fan, RAM & GPU OC telemetry
  gaming-mode sessions         List recorded game telemetry sessions & bottleneck diagnoses
  gaming-mode clear-history    Delete saved sessions, Steam/fingerprint caches and the AI Coach brief
  gaming-mode auto-classify    Auto-classify unprofiled installed games (3-layer heuristic)
  gaming-mode classify-preview Preview heuristic scores across all installed games (read-only)
  gaming-mode purge-ram        Run one-shot Windows Standby RAM purge right now
  gaming-mode fan-test [sec]   Full-speed fans for 1-30 s (default 5); the daemon restores the automatic curve
  gaming-mode toggle           Toggle Full Gaming Lockdown ON / Restore Full Desktop OFF
  gaming-mode on | lockdown    Engage Full Gaming Lockdown immediately (manual)
  gaming-mode light-multitask  Engage Light Multitask Mode (desktop/displays untouched + telemetry)
  gaming-mode bypass           Bypass auto-lockdown for the running game (needs a game running)
  gaming-mode off | restore    Restore Full Desktop immediately (Exit Gaming Mode)
  gaming-mode reload           Reload %USERPROFILE%\.config\gaming-mode\config.json
  gaming-mode log              Tail recent watcher daemon log entries
  gaming-mode json <cmd>       Print raw JSON response for any command

AI / MCP Endpoints (embedded in daemon on 127.0.0.1:18440):
  Streamable HTTP MCP          http://127.0.0.1:18440/mcp
  REST API v1 / OpenAPI 3.1    http://127.0.0.1:18440/openapi.json
  Live SSE Stream              http://127.0.0.1:18440/api/v1/events
  Native Stdio MCP             GameModeExtreme.exe --mcp
  MCP Client Config            GameModeExtreme.exe --mcp-config [http|stdio|claude|cursor|antigravity|codex|vscode]
"@ | Write-Output
    exit 0
}

if ($first -in @("ui", "settings", "app", "open")) {
    # Beside this script (installed copy), this checkout's own build (script run from daemon\),
    # then the default install directory. No developer-specific paths.
    $candidates = @(
        (Join-Path $PSScriptRoot "GameModeExtreme.exe"),
        (Join-Path (Split-Path -Parent $PSScriptRoot) "publish\GameModeExtreme.exe"),
        (Join-Path $env:ProgramFiles "GameModeExtreme\GameModeExtreme.exe")
    )
    $exe = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($exe) {
        Start-Process -FilePath $exe
        Write-Output "Opened Game Mode Extreme"
        exit 0
    } else {
        Write-Error "GameModeExtreme.exe not found. Build it with 'dotnet publish' or run scripts\install.ps1."
        exit 1
    }
}

if ($first -eq "log") {
    $logPath = Join-Path $env:USERPROFILE ".local\state\gaming-mode\watcher.log"
    if (Test-Path $logPath) {
        Get-Content $logPath -Tail 40
    } else {
        Write-Output "No watcher log found at $logPath"
    }
    exit 0
}

$rawJson = $false
if ($first -eq "json") {
    $rawJson = $true
    $ArgsList = @($ArgsList | Select-Object -Skip 1)
    if ($ArgsList.Count -eq 0) { $ArgsList = @("status") }
}

$cmd = ($ArgsList -join " ").TrimStart('-')
$pipeName = "LegionGamingMode_v2"
$utf8 = [System.Text.UTF8Encoding]::new($false)

function Assert-GamingPipeServer([System.IO.Pipes.NamedPipeClientStream]$client) {
    # Only talk to a pipe owned by SYSTEM, Administrators (the elevated daemon) or this user; a pipe
    # created by any other account is a squatter and is treated as "daemon not reachable".
    if ($client.PSObject.Methods['GetAccessControl']) {
        $sec = $client.GetAccessControl()  # Windows PowerShell 5.1 / .NET Framework
    } else {
        $sec = [System.IO.Pipes.PipesAclExtensions]::GetAccessControl($client)
    }
    $owner = $sec.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
    $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    if (@("S-1-5-18", "S-1-5-32-544", $me) -notcontains $owner) {
        throw "Refusing pipe owned by untrusted account $owner."
    }
}

function Invoke-GamingPipe([string]$command, [int]$timeoutMs = 2500) {
    # Identification level: the server can see who is calling but can never impersonate this user.
    $client = [System.IO.Pipes.NamedPipeClientStream]::new(".", $pipeName, [System.IO.Pipes.PipeDirection]::InOut,
        [System.IO.Pipes.PipeOptions]::Asynchronous, [System.Security.Principal.TokenImpersonationLevel]::Identification)
    try {
        $client.Connect($timeoutMs)
        Assert-GamingPipeServer $client
        $req = $utf8.GetBytes($command + "`n")
        $client.Write($req, 0, $req.Length)
        $client.Flush()

        # Lockdown transitions can take seconds, but a reply never takes longer than this.
        $deadline = [DateTime]::UtcNow.AddMilliseconds($timeoutMs + 30000)
        $ms = [System.IO.MemoryStream]::new()
        $buf = New-Object byte[] 4096
        while ($true) {
            $left = [int][Math]::Max(0, ($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            $read = $client.ReadAsync($buf, 0, $buf.Length)
            if (-not $read.Wait($left)) { throw "The daemon did not reply in time." }
            $n = $read.Result
            if ($n -le 0) { break }
            $ms.Write($buf, 0, $n)
        }
        return $utf8.GetString($ms.ToArray()).Trim()
    } finally {
        $client.Dispose()
    }
}

$respText = $null
try {
    $respText = Invoke-GamingPipe -command $cmd -timeoutMs 2000
} catch {
    try {
        schtasks.exe /Run /TN "\LegionGamingModeWatcher" 2>$null | Out-Null
        Start-Sleep -Milliseconds 1500
        $respText = Invoke-GamingPipe -command $cmd -timeoutMs 3500
    } catch {
        Write-Error "LegionGamingModeWatcher daemon is not reachable ($($_.Exception.Message))."
        exit 1
    }
}

if ($rawJson) {
    Write-Output $respText
    exit 0
}

try {
    $obj = $respText | ConvertFrom-Json
} catch {
    Write-Output $respText
    exit 0
}

if (-not $obj.ok) {
    Write-Error ("Gaming Mode error: " + $obj.error + $(if ($obj.message) { " -- " + $obj.message } else { "" }))
    exit 1
}

if ($obj.message) {
    Write-Output $obj.message
    exit 0
}

if ($cmd -in @("dry-run", "inspect")) {
    Write-Output ("Current State: " + $obj.state.ToUpper() + " (Game-Only Lockdown / Light Multitask -- launchers alone do nothing)")
    Write-Output ("Active Games : " + ($(if ($obj.active_games.Count) { $obj.active_games -join ", " } else { "none" })))
    if ($obj.bypassed_games -and $obj.bypassed_games.Count) {
        Write-Output ("Bypassed     : " + ($obj.bypassed_games -join ", "))
    }
    Write-Output ("Apollo Guard : " + ($(if ($obj.apollo_streaming) { "ACTIVE STREAM ($($obj.apollo_reason)) -- will preserve Apollo, displays & audio" } else { "idle (safe to stop Apollo, switch display & switch audio)" })))
    if ($obj.audio_info -and $obj.audio_info.ok) {
        $curOut = $obj.audio_info.default_render.role0.name
        $curIn  = $obj.audio_info.default_capture.role0.name
        $tOut   = if ($obj.audio_info.target_output) { $obj.audio_info.target_output.name } else { "NOT PLUGGED IN" }
        $tIn    = if ($obj.audio_info.target_input)  { $obj.audio_info.target_input.name }  else { "NOT PLUGGED IN" }
        Write-Output "Audio Out    : '$curOut' -> '$tOut'"
        Write-Output "Audio In     : '$curIn' -> '$tIn'"
    }
    Write-Output "Displays     :"
    foreach ($d in $obj.displays) {
        $tag = if ($d.is_virtual) { "VIRTUAL" } elseif ($d.is_internal) { "INTERNAL" } else { "EXTERNAL" }
        Write-Output ("  - [$tag] $($d.name) ($($d.gdi), $($d.hz) Hz)")
    }
    Write-Output "Will Pause / Apply on Game Launch:"
    foreach ($item in $obj.would_stop_on_lockdown) {
        Write-Output ("  * " + $item)
    }
    exit 0
}

if ($cmd -eq "status") {
    $stateLabel = $obj.state.ToUpper()
    $src = if ($obj.source) { " ($($obj.source))" } else { "" }
    $sup = if ($obj.manual_suppressed) { " [manual_suppressed]" } else { "" }
    Write-Output "Gaming Mode : $stateLabel$src$sup | Uptime: $($obj.uptime_sec)s"
    Write-Output ("Active Games: " + ($(if ($obj.active_games.Count) { $obj.active_games -join ", " } else { "none (launchers untouched)" })))
    if ($obj.bypassed_games -and $obj.bypassed_games.Count) {
        Write-Output ("Bypassed    : " + ($obj.bypassed_games -join ", "))
    }
    $dispStr = ($obj.displays | ForEach-Object {
        $t = if ($_.virtual) { "virt" } elseif ($_.internal) { "int" } else { "ext" }
        "$($_.name) [$t $($_.hz)Hz]"
    }) -join " + "
    Write-Output "Displays    : $dispStr"
    Write-Output ("Apollo      : " + ($(if ($obj.apollo_streaming) { "STREAMING ($($obj.apollo_status))" } else { $obj.apollo_status })))
    if ($obj.snapshot -and ($obj.snapshot.PSObject.Properties.Count -gt 0)) {
        if ($obj.snapshot.game_name) {
            $modeDesc = if ($obj.snapshot.multitask_mode) { "Light Multitask (desktop/displays/apps untouched)" } else { "Full Lockdown" }
            Write-Output "Active Game : $($obj.snapshot.game_name) [$($obj.snapshot.profile_used)] -- $modeDesc"
        }
        $paused = @()
        if ($obj.snapshot.display_switched_external) { $paused += "internal-display" }
        if ($obj.snapshot.audio_switched_headphones) { $paused += "audio->headphones" }
        if ($obj.snapshot.exit_node_paused -or $obj.snapshot.exit_node) { $paused += "vpn-exit-node" }
        foreach ($p in $obj.snapshot.PSObject.Properties) {
            if ($p.Name.EndsWith("_stopped") -and $p.Value -eq $true) {
                $paused += $p.Name.Replace("_stopped", "")
            }
        }
        if ($paused.Count -gt 0) {
            Write-Output ("Paused      : " + ($paused -join ", "))
        } elseif ($obj.snapshot.multitask_mode) {
            Write-Output "Paused      : none (power=$($obj.snapshot.power_mode_applied) + telemetry active)"
        }
    }
    exit 0
}

if ($cmd -eq "telemetry") {
    $nv = $obj.nvml; $w = $obj.wmi; $r = $obj.ram; $oc = $obj.gpu_oc
    Write-Output "Power Mode : $($obj.power_mode)"
    if ($nv -and $nv.ok) {
        Write-Output ("RTX 5090   : $($nv.gpu_temp_c)C | $($nv.gpu_power_w)W / 175W | Core $($nv.gpu_core_mhz) MHz | VRAM $($nv.gpu_mem_mhz) MHz | Util $($nv.gpu_util_pct)% | VRAM $([math]::Round($nv.vram_used_mb/1024,1))/24 GB")
    }
    if ($w -and $w.ok) {
        Write-Output ("CPU / Fans : $($w.cpu_temp)C ($($obj.cpu_util_pct)%) | Fan1 $($w.fan1_rpm) RPM | Fan2 $($w.fan2_rpm) RPM | EC Limits PL2=$($w.cpu_pl2)W PL1=$($w.cpu_pl1)W Cross=$($w.cpu_cross)W")
    }
    if ($r) {
        Write-Output ("System RAM : $([math]::Round($r.used_mb/1024,1)) / $([math]::Round($r.total_mb/1024,0)) GB ($($r.load_pct)% used)")
    }
    if ($oc -and $oc.ok) {
        Write-Output ("GPU OC     : NVAPI P0 $($oc.core_mhz)/$($oc.mem_mhz) MHz | LLT gpu_oc=$($oc.llt_gpu_oc_enabled) (+$($oc.llt_core_mhz)/+$($oc.llt_mem_mhz) @ $($oc.llt_volt_cap_mv)mV)")
    }
    exit 0
}

if ($cmd -eq "sessions") {
    if (-not $obj.sessions -or $obj.sessions.Count -eq 0) {
        Write-Output "No recorded game sessions yet. Launch a game (or 3DMark Demo) to record your first session."
        exit 0
    }
    foreach ($s in $obj.sessions) {
        $sm = $s.summary
        $bot = if ($s.diagnosis) { $s.diagnosis.primary_bottleneck } else { "-" }
        Write-Output ("{0,-28} | {1,5:F1}m | GPU {2,2:F0}C/{3,3:F0}W | CPU {4,2:F0}C | {5}" -f $s.game_name, ($sm.duration_sec/60.0), $sm.max_gpu_temp_c, $sm.avg_gpu_power_w, $sm.max_cpu_temp_c, $bot)
    }
    exit 0
}

if ($cmd -in @("auto-classify", "rescan-auto")) {
    if (-not $obj.enabled) {
        Write-Output "Auto-Classify is currently disabled in config.json."
        exit 0
    }
    # The daemon scans in the background and answers at once; poll until the requested scan has finished.
    if ($obj.PSObject.Properties["scan_id"]) {
        $scanId = [int]$obj.scan_id
        Write-Output "Auto-Classify scan running in the background..."
        $deadline = (Get-Date).AddMinutes(10)
        $done = $null
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 1000
            try {
                $st = (Invoke-GamingPipe -command "auto-classify-status" -timeoutMs 2000) | ConvertFrom-Json
            } catch { continue }
            if ($st.last_scan -and [int]$st.last_scan.scan_id -ge $scanId) { $done = $st.last_scan; break }
        }
        if (-not $done) {
            Write-Output "Auto-Classify scan is still running; check again later with 'gaming-mode auto-classify'."
            exit 0
        }
        if (-not $done.ok) {
            Write-Error ("Auto-Classify scan failed: " + $done.error)
            exit 1
        }
        $obj = $done
    }
    if (-not $obj.updated -or $obj.updated.Count -eq 0) {
        Write-Output "Auto-Classify scan complete: all installed games are already up to date (Steam metadata refresh queued in background)."
        exit 0
    }
    Write-Output "Auto-Classified $($obj.updated_count) game(s):"
    foreach ($u in $obj.updated) {
        Write-Output ("  * {0,-34} -> {1,-16} (L{2}) | {3}" -f $u.name, $u.archetype, $u.layer, $u.reason)
    }
    exit 0
}

if ($cmd -eq "classify-preview") {
    foreach ($g in $obj.games) {
        Write-Output ("{0,-34} | {1,6:F2} GB | {2,-15} | {3,-10} | {4}" -f $g.name, $g.size_gb, $g.suggested, $g.ownership, $g.reason)
    }
    exit 0
}

if ($cmd -eq "clear-history") {
    $kept = if ($obj.live_session_kept) { " (the session recording now was kept)" } else { "" }
    Write-Output ("History cleared: {0} session file(s), caches [{1}], AI brief removed: {2}{3}" -f $obj.sessions_removed, ($obj.caches_removed -join ", "), $obj.brief_removed, $kept)
    exit 0
}

if ($cmd -eq "purge-ram") {
    Write-Output "Standby RAM Purged: +$($obj.freed_mb) MB reclaimed (NTSTATUS=$($obj.ntstatus))"
    exit 0
}

Write-Output ($obj | ConvertTo-Json -Depth 6)
