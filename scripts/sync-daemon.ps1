param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("pull", "deploy")]
    [string]$Direction,
    [switch]$RestartDaemon,
    [switch]$IncludeConfig,
    [string]$InstallDir
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot "GmeInstall.Common.ps1")

$repoRoot = Split-Path -Parent $PSScriptRoot
$daemonDir = Join-Path $repoRoot "daemon"
if (-not $InstallDir) { $InstallDir = Get-GmeDefaultInstallDir }
$InstallDir = [IO.Path]::GetFullPath($InstallDir)
$files = $script:GmeDaemonFiles

if ($Direction -eq "pull") {
    New-Item -ItemType Directory -Force -Path $daemonDir | Out-Null
    foreach ($f in $files) {
        $src = Join-Path $InstallDir $f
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
    if (-not (Test-GmeAdministrator)) {
        Write-Error "Deploying to '$InstallDir' requires an elevated Administrator PowerShell session."
        exit 1
    }
    Copy-GmeDaemonFiles -SourceDir $daemonDir -InstallDir $InstallDir
    if ($RestartDaemon) {
        $schtasks = Join-Path ([Environment]::SystemDirectory) "schtasks.exe"
        & $schtasks /End /TN "\$($script:GmeTaskName)" 2>$null
        Start-Sleep -Seconds 1
        & $schtasks /Run /TN "\$($script:GmeTaskName)"
        Write-Host "Restarted \$($script:GmeTaskName)"
    }
}
