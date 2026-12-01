<#
.SYNOPSIS
    Development mode: runs the watcher daemon straight from this checkout, in the foreground.
.DESCRIPTION
    No copy step and no second source of truth: the daemon, its helper scripts and the agent server
    are all taken from daemon\ in this checkout (helpers are resolved beside the Python modules).

    The script stops the installed \LegionGamingModeWatcher task (only one daemon can own the pipe),
    runs `python -I daemon\gaming_mode_watcher.py` until you press Ctrl+C, then starts the installed
    task again unless -NoRestore is given.

    SECURITY: this runs code from a user-writable folder with administrator rights for as long as it
    is open. That is acceptable for a developer who started it on purpose, and it is exactly what the
    installed task must never do. Do not register a scheduled task that points at a checkout.
.PARAMETER PythonPath
    python.exe to use. Default: the admin-only interpreter the installer would pick, else python on PATH.
.PARAMETER NoRestore
    Leave the installed task stopped when the development daemon exits.
#>
param(
    [string]$PythonPath,
    [switch]$NoRestore
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot "GmeInstall.Common.ps1")

if (-not (Test-GmeAdministrator)) {
    Write-Error "dev-run.ps1 must run in an elevated Administrator PowerShell session (the daemon needs elevation)."
    exit 1
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$watcher = Join-Path $repoRoot "daemon\gaming_mode_watcher.py"

if (-not $PythonPath) {
    try {
        $pythonw = Resolve-GmePython
        $PythonPath = Join-Path (Split-Path -Parent $pythonw) "python.exe"
    } catch {
        $cmd = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $cmd) { Write-Error "python.exe not found. Pass -PythonPath."; exit 1 }
        $PythonPath = $cmd.Source
    }
}
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    Write-Error "Python interpreter not found: $PythonPath"
    exit 1
}

$task = Get-ScheduledTask -TaskName $script:GmeTaskName -ErrorAction SilentlyContinue
if ($task) {
    Write-Host "==> Stopping installed task \$($script:GmeTaskName)" -ForegroundColor Cyan
    Stop-ScheduledTask -TaskName $script:GmeTaskName -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 1
}

Write-Warning "Development mode: running the elevated daemon from $repoRoot (user-writable). Press Ctrl+C to stop."
try {
    Push-Location (Join-Path $repoRoot "daemon")
    & $PythonPath -I $watcher
} finally {
    Pop-Location
    if ($task -and -not $NoRestore) {
        Start-ScheduledTask -TaskName $script:GmeTaskName
        Write-Host "==> Restarted installed task \$($script:GmeTaskName)" -ForegroundColor Green
    }
}
