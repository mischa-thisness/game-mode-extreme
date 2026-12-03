<#
.SYNOPSIS
    Deploys the daemon from this checkout to the installed copy. One-way: repo -> install directory.
.DESCRIPTION
    The repository is the only source of truth. This script copies daemon\* and the Python stdio MCP server
    (mcp\game_mode_extreme_mcp.py) into the admin-only install directory (default:
    %ProgramFiles%\GameModeExtreme) and optionally restarts the watcher task.
    It needs an elevated Administrator PowerShell.

    There is no "pull": never edit the installed copy, edit the checkout and deploy. To iterate without
    deploying, use scripts\dev-run.ps1, which runs the watcher straight from the checkout.

    -ExportConfig writes a copy of your live config.json with all token/secret/password values blanked
    to config\config.local.json, which is git-ignored. Nothing is ever written to config.example.json.
.PARAMETER Direction
    Accepted for old command lines only. "deploy" is the default and the only supported value.
#>
param(
    [string]$Direction = "deploy",
    [switch]$RestartDaemon,
    [switch]$ExportConfig,
    [string]$InstallDir
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot "GmeInstall.Common.ps1")

$repoRoot = Split-Path -Parent $PSScriptRoot
$daemonDir = Join-Path $repoRoot "daemon"

if ($Direction -ne "deploy") {
    Write-Error ("-Direction '$Direction' is not supported. Copying the installed files (or the live config) back over " +
        "tracked files was removed: the repository is the only source of truth. Use '-Direction deploy', " +
        "scripts\dev-run.ps1 for development, or -ExportConfig for a scrubbed, git-ignored config copy.")
    exit 1
}

function Clear-GmeSecrets($node) {
    if ($node -is [System.Management.Automation.PSCustomObject]) {
        foreach ($prop in @($node.PSObject.Properties)) {
            if ($prop.Name -match '(?i)token|secret|password|passwd|api_?key') {
                if ($prop.Value -is [string]) { $prop.Value = "" } else { $prop.Value = $null }
            } else {
                Clear-GmeSecrets $prop.Value
            }
        }
    } elseif ($node -is [System.Collections.IEnumerable] -and $node -isnot [string]) {
        foreach ($item in $node) { Clear-GmeSecrets $item }
    }
}

if ($ExportConfig) {
    $cfgSrc = Join-Path $env:USERPROFILE ".config\gaming-mode\config.json"
    if (-not (Test-Path -LiteralPath $cfgSrc)) {
        Write-Error "No live config found at $cfgSrc"
        exit 1
    }
    $cfg = Get-Content -LiteralPath $cfgSrc -Raw -Encoding UTF8 | ConvertFrom-Json
    Clear-GmeSecrets $cfg
    $out = Join-Path $repoRoot "config\config.local.json"
    $cfg | ConvertTo-Json -Depth 32 | Set-Content -LiteralPath $out -Encoding UTF8
    Write-Host "Exported scrubbed config to $out (git-ignored; it still contains your device names and profiles)"
    exit 0
}

if (-not $InstallDir) { $InstallDir = Get-GmeDefaultInstallDir }
$InstallDir = [IO.Path]::GetFullPath($InstallDir)

if (-not (Test-GmeAdministrator)) {
    Write-Error "Deploying to '$InstallDir' requires an elevated Administrator PowerShell session."
    exit 1
}
Copy-GmeDaemonFiles -SourceDir $daemonDir -InstallDir $InstallDir -McpSourceDir (Join-Path $repoRoot "mcp")
if ($RestartDaemon) {
    $schtasks = Join-Path ([Environment]::SystemDirectory) "schtasks.exe"
    & $schtasks /End /TN "\$($script:GmeTaskName)" 2>$null
    Start-Sleep -Seconds 1
    & $schtasks /Run /TN "\$($script:GmeTaskName)"
    Write-Host "Restarted \$($script:GmeTaskName)"
}
