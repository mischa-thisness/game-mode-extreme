<#
.SYNOPSIS
    Installs or updates Game Mode Extreme v3 on Windows 11. Run from an elevated (Administrator) PowerShell.
.DESCRIPTION
    1. Copies the daemon, its helpers and the CLI wrappers to an admin-only directory
       (default: %ProgramFiles%\GameModeExtreme) and verifies that only administrators can write there
    2. Seeds %USERPROFILE%\.config\gaming-mode\config.json from config/config.example.json (never overwrites existing config)
    3. Builds publish\GameModeExtreme.exe if the .NET 8 SDK is installed (unless -SkipBuild is passed) and installs it
    4. Registers & starts the elevated \LegionGamingModeWatcher Scheduled Task with -RegisterTask.
       An existing task is always re-registered so that it points at the admin-only copy.
    5. Creates the admin-only hardware-policy.json next to the daemon when it is missing (agent OC opt-in,
       allow_hardware_tuning, ec_machine_types; see SECURITY.md) and applies -AllowAgentOc / -DenyAgentOc.

    The task runs an all-users Python (3.12 or newer) by absolute path in isolated mode (-I). A per-user
    Python is rejected: the daemon runs with full administrator rights, so nothing it executes may be
    writable without elevation (see SECURITY.md). Older Python versions are rejected as well.

    The interpreter is looked up and checked again on every run that (re-)registers the task, so re-run
    this script after upgrading or removing Python: the task stores the interpreter's absolute path.
.PARAMETER InstallDir
    Target directory. Must be writable by administrators only; the installer refuses anything else.
.PARAMETER PythonPath
    pythonw.exe to register instead of the auto-detected all-users interpreter. Must be admin-only and
    Python 3.12 or newer too.
.PARAMETER RemoveLegacy
    Delete the daemon files that earlier versions deployed to %USERPROFILE%\.local\bin.
.PARAMETER AllowAgentOc
    Let AI agents (MCP / REST) change GPU OC and Lenovo EC limits, still only with confirm=true and within
    the hardware limits. Written to the admin-only hardware-policy.json in the install directory; the
    agent_allow_oc key in config.json is ignored.
.PARAMETER DenyAgentOc
    Withdraw that permission again (the default for new installs).
#>
param(
    [switch]$SkipBuild,
    [switch]$RegisterTask,
    [string]$InstallDir,
    [string]$PythonPath,
    [switch]$RemoveLegacy,
    [switch]$AllowAgentOc,
    [switch]$DenyAgentOc
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot "GmeInstall.Common.ps1")

$repoRoot = Split-Path -Parent $PSScriptRoot
$cfgDir   = Join-Path $env:USERPROFILE ".config\gaming-mode"
$cfgFile  = Join-Path $cfgDir "config.json"
if (-not $InstallDir) { $InstallDir = Get-GmeDefaultInstallDir }
$InstallDir = [IO.Path]::GetFullPath($InstallDir)

if (-not (Test-GmeAdministrator)) {
    Write-Error "install.ps1 writes to '$InstallDir' and must run in an elevated Administrator PowerShell session."
    exit 1
}
if ($AllowAgentOc -and $DenyAgentOc) {
    Write-Error "Pass either -AllowAgentOc or -DenyAgentOc, not both."
    exit 1
}

$existingTask = Get-ScheduledTask -TaskName $script:GmeTaskName -ErrorAction SilentlyContinue
$registerNow = [bool]$RegisterTask -or [bool]$existingTask

# Resolve the interpreter before touching anything, so a missing or too old all-users Python aborts cleanly.
$pythonw = $null
if ($registerNow) {
    $pythonw = Resolve-GmePython -PythonPath $PythonPath
    Write-Host "==> Using Python interpreter $pythonw" -ForegroundColor Cyan
}

if (-not $SkipBuild) {
    $dotnet = Get-Command dotnet -ErrorAction SilentlyContinue
    if ($dotnet) {
        Write-Host "==> Building single-file WPF Control Center (publish\GameModeExtreme.exe)" -ForegroundColor Cyan
        Push-Location $repoRoot
        try {
            & dotnet publish -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -o publish
        } finally {
            Pop-Location
        }
    } else {
        Write-Warning "dotnet SDK not found; skipping source build and looking for a prebuilt GameModeExtreme.exe."
    }
}

if ($existingTask) {
    Write-Host "==> Stopping running \$($script:GmeTaskName) task" -ForegroundColor Cyan
    Stop-ScheduledTask -TaskName $script:GmeTaskName -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 1
}

Write-Host "==> Deploying daemon scripts to $InstallDir" -ForegroundColor Cyan
$global:LASTEXITCODE = 0
& (Join-Path $PSScriptRoot "sync-daemon.ps1") -InstallDir $InstallDir
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$agentOc = $null
if ($AllowAgentOc) { $agentOc = $true } elseif ($DenyAgentOc) { $agentOc = $false }
Set-GmeHardwarePolicy -InstallDir $InstallDir -AgentAllowOc $agentOc

if (-not (Test-Path $cfgFile)) {
    New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
    Copy-Item (Join-Path $repoRoot "config\config.example.json") $cfgFile -Force
    Write-Host "==> Created initial config at $cfgFile" -ForegroundColor Green
} else {
    Write-Host "==> Existing config preserved at $cfgFile" -ForegroundColor Yellow
}

$exeCandidates = @(
    (Join-Path $repoRoot "publish\GameModeExtreme.exe"),
    (Join-Path $repoRoot "GameModeExtreme.exe")
)
$prebuiltExe = $exeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($prebuiltExe) {
    Copy-Item $prebuiltExe (Join-Path $InstallDir "GameModeExtreme.exe") -Force
    Write-Host "==> Installed GameModeExtreme.exe to $InstallDir" -ForegroundColor Green
} else {
    Write-Warning "GameModeExtreme.exe not found. Download a prebuilt release zip or install the .NET 8 SDK to build from source."
}

if ($registerNow) {
    $watcher = Join-Path $InstallDir "gaming_mode_watcher.py"
    Assert-GmeAdminOnlyPath -Path $watcher -What "Daemon script"
    # -I: isolated mode. Ignores PYTHON* environment variables and the per-user site-packages, and
    # keeps the working directory off sys.path, so only admin-only locations are imported from.
    $action  = New-ScheduledTaskAction -Execute $pythonw -Argument "-I `"$watcher`"" -WorkingDirectory $InstallDir
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $script:GmeTaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName $script:GmeTaskName
    Write-Host "==> Registered and started elevated task \$($script:GmeTaskName)" -ForegroundColor Green
} else {
    Write-Host "==> Scheduled task not registered (pass -RegisterTask to register and start the daemon)" -ForegroundColor Yellow
}

$legacyFiles = Get-GmeLegacyFiles
if ($legacyFiles.Count -gt 0) {
    if ($RemoveLegacy) {
        foreach ($f in $legacyFiles) { Remove-Item -LiteralPath $f -Force }
        Write-Host "==> Removed $($legacyFiles.Count) legacy file(s) from $(Get-GmeLegacyBinDir)" -ForegroundColor Green
    } else {
        Write-Warning ("Earlier versions deployed the daemon to $(Get-GmeLegacyBinDir). Those copies are no longer used; " +
            "delete them (or re-run with -RemoveLegacy) and drop that folder from PATH if nothing else needs it:`n  " +
            ($legacyFiles -join "`n  "))
    }
}

Write-Host ""
Write-Host "Installation complete! Ensure '$InstallDir' is on your PATH, then run:" -ForegroundColor Green
Write-Host "  gaming-mode status"
Write-Host "  gaming-mode ui"
