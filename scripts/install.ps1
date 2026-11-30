<#
.SYNOPSIS
    Installs or updates Game Mode Extreme v3 on Windows 11.
.DESCRIPTION
    1. Copies daemon scripts & CLI wrappers to %USERPROFILE%\.local\bin
    2. Seeds %USERPROFILE%\.config\gaming-mode\config.json from config/config.example.json (never overwrites existing config)
    3. Builds publish\GameModeExtreme.exe if the .NET 8 SDK is installed (unless -SkipBuild is passed)
    4. Optionally registers & starts the elevated \LegionGamingModeWatcher Scheduled Task (-RegisterTask; requires Administrator)
#>
param(
    [switch]$SkipBuild,
    [switch]$RegisterTask
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$liveBin  = Join-Path $env:USERPROFILE ".local\bin"
$cfgDir   = Join-Path $env:USERPROFILE ".config\gaming-mode"
$cfgFile  = Join-Path $cfgDir "config.json"

Write-Host "==> Deploying daemon scripts to $liveBin" -ForegroundColor Cyan
& (Join-Path $PSScriptRoot "sync-daemon.ps1") -Direction deploy

if (-not (Test-Path $cfgFile)) {
    New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
    Copy-Item (Join-Path $repoRoot "config\config.example.json") $cfgFile -Force
    Write-Host "==> Created initial config at $cfgFile" -ForegroundColor Green
} else {
    Write-Host "==> Existing config preserved at $cfgFile" -ForegroundColor Yellow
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

$exeCandidates = @(
    (Join-Path $repoRoot "publish\GameModeExtreme.exe"),
    (Join-Path $repoRoot "GameModeExtreme.exe")
)
$prebuiltExe = $exeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($prebuiltExe) {
    Copy-Item $prebuiltExe (Join-Path $liveBin "GameModeExtreme.exe") -Force
    Write-Host "==> Installed GameModeExtreme.exe to $liveBin" -ForegroundColor Green
} else {
    Write-Warning "GameModeExtreme.exe not found. Download a prebuilt release zip or install the .NET 8 SDK to build from source."
}

if ($RegisterTask) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        Write-Error "-RegisterTask requires an elevated Administrator PowerShell session."
        exit 1
    }
    $pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
    if (-not $pythonw) {
        Write-Error "pythonw.exe not found on PATH. Install Python 3.10+ first."
        exit 1
    }
    $watcher = Join-Path $liveBin "gaming_mode_watcher.py"
    $action  = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$watcher`"" -WorkingDirectory $liveBin
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName "LegionGamingModeWatcher" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName "LegionGamingModeWatcher"
    Write-Host "==> Registered and started elevated task \LegionGamingModeWatcher" -ForegroundColor Green
}

Write-Host ""
Write-Host "Installation complete! Ensure '$liveBin' is on your User PATH, then run:" -ForegroundColor Green
Write-Host "  gaming-mode status"
Write-Host "  gaming-mode ui"
