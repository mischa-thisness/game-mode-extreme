param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("pull", "deploy")]
    [string]$Direction,
    [switch]$RestartDaemon,
    [switch]$IncludeConfig
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$daemonDir = Join-Path $repoRoot "daemon"
$liveBin = Join-Path $env:USERPROFILE ".local\bin"
$files = @(
    "gaming_mode_watcher.py",
    "gaming_telemetry_hw.py",
    "gaming_auto_classifier.py",
    "gme_agent_server.py",
    "gaming_hw_helper.ps1",
    "gaming_audio_helper.ps1",
    "gaming-mode.ps1",
    "gaming-mode.cmd"
)

if ($Direction -eq "pull") {
    New-Item -ItemType Directory -Force -Path $daemonDir | Out-Null
    foreach ($f in $files) {
        $src = Join-Path $liveBin $f
        if (Test-Path $src) {
            Copy-Item $src (Join-Path $daemonDir $f) -Force
            Write-Host "Pulled $f"
        }
    }
    if ($IncludeConfig) {
        $cfgSrc = Join-Path $env:USERPROFILE ".config\gaming-mode\config.json"
        if (Test-Path $cfgSrc) {
            $cfgDir = Join-Path $repoRoot "config"
            New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
            Copy-Item $cfgSrc (Join-Path $cfgDir "config.example.json") -Force
            Write-Host "Pulled config.example.json"
        }
    }
} else {
    New-Item -ItemType Directory -Force -Path $liveBin | Out-Null
    foreach ($f in $files) {
        $src = Join-Path $daemonDir $f
        if (Test-Path $src) {
            Copy-Item $src (Join-Path $liveBin $f) -Force
            Write-Host "Deployed $f"
        }
    }
    if ($RestartDaemon) {
        schtasks.exe /End /TN "\LegionGamingModeWatcher" 2>$null
        Start-Sleep -Seconds 1
        schtasks.exe /Run /TN "\LegionGamingModeWatcher"
        Write-Host "Restarted \LegionGamingModeWatcher"
    }
}
