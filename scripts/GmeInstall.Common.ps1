# Shared helpers for install.ps1 and sync-daemon.ps1 (dot-sourced; Windows PowerShell 5.1 compatible).
#
# The watcher task runs with the full administrator token. Everything it executes -- the Python
# interpreter, the daemon modules and the PowerShell helpers -- must therefore live where only
# administrators can write. These helpers pick that location and verify it.

$script:GmeTaskName = "LegionGamingModeWatcher"

# Oldest Python the daemon supports and CI tests. Keep in sync with MIN_PYTHON in daemon\gme_paths.py.
$script:GmeMinPython = [version]"3.12"

# Every file the daemon needs at runtime. All of them are deployed into one admin-only directory.
$script:GmeDaemonFiles = @(
    "gme_config_patch.py",
    "gme_hw_limits.py",
    "gme_paths.py",
    "gme_pipe.py",
    "gme_safe_io.py",
    "gme_win32.py",
    "gaming_mode_watcher.py",
    "gaming_telemetry_hw.py",
    "gaming_auto_classifier.py",
    "gme_agent_server.py",
    "gaming_hw_helper.ps1",
    "gaming_audio_helper.ps1",
    "gaming-mode.ps1",
    "gaming-mode.cmd"
)

# The Python stdio MCP server (repo mcp\), deployed next to the daemon modules it imports so that
# `GameModeExtreme.exe --mcp-config python` can point installed copies at it.
$script:GmeMcpFiles = @(
    "game_mode_extreme_mcp.py"
)

# Principals that may hold write access to elevated code: SYSTEM, Administrators, TrustedInstaller,
# and CREATOR OWNER (a placeholder that only ever resolves to whoever created a child object).
$script:GmeTrustedSids = @(
    "S-1-5-18",
    "S-1-5-32-544",
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
    "S-1-3-0"
)

# WriteData/AddFile, AppendData/AddSubdirectory, DeleteChild, Delete, WriteDac, WriteOwner, GENERIC_WRITE, GENERIC_ALL
$script:GmeWriteMask = 0x2 -bor 0x4 -bor 0x40 -bor 0x10000 -bor 0x40000 -bor 0x80000 -bor 0x40000000 -bor 0x10000000

function Get-GmeDefaultInstallDir {
    Join-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)) "GameModeExtreme"
}

function Get-GmeLegacyBinDir {
    Join-Path $env:USERPROFILE ".local\bin"
}

function Test-GmeAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-GmeAclProblems {
    <#
    .SYNOPSIS
        Lists reasons why a non-administrator could replace or modify the given file or directory.
    .DESCRIPTION
        Checks the item and every parent directory up to (not including) the volume root: no junctions
        or symbolic links, owner is a trusted principal, and no Allow entry that applies to the object
        grants a write, delete or permission-change right to anyone else. Returns an empty array when
        the path is admin-only.
    #>
    param([Parameter(Mandatory = $true)][string]$Path)

    $problems = New-Object System.Collections.Generic.List[string]
    $cur = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    while ($cur) {
        $isDir = $cur -is [IO.DirectoryInfo]
        if ($isDir -and $null -eq $cur.Parent) { break }
        if ($cur.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            $problems.Add("$($cur.FullName): is a junction, symbolic link or app alias")
        }
        $acl = Get-Acl -LiteralPath $cur.FullName
        $ownerSid = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
        if ($script:GmeTrustedSids -notcontains $ownerSid) {
            $problems.Add("$($cur.FullName): owned by $($acl.Owner), who can rewrite its permissions")
        }
        foreach ($ace in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
            if ($ace.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow) { continue }
            # Inherit-only entries count too: they are copied onto every file created here later
            # (__pycache__\*.pyc, the helpers' Add-Type output in tmp\), which the elevated process loads.
            $sid = $ace.IdentityReference.Value
            if ($script:GmeTrustedSids -contains $sid) { continue }
            if (([int]$ace.FileSystemRights -band $script:GmeWriteMask) -ne 0) {
                $name = $sid
                try { $name = $ace.IdentityReference.Translate([Security.Principal.NTAccount]).Value } catch { }
                $problems.Add("$($cur.FullName): writable by $name")
            }
        }
        if ($isDir) { $cur = $cur.Parent } else { $cur = $cur.Directory }
    }
    return ,$problems.ToArray()
}

function Assert-GmeAdminOnlyPath {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$What
    )
    $problems = Get-GmeAclProblems -Path $Path
    if ($problems.Count -gt 0) {
        throw ("$What '$Path' is not admin-only, so it must not be used by the elevated daemon:`n  " + ($problems -join "`n  "))
    }
}

function Get-GmePythonCandidates {
    # Nothing is executed here: candidates come from the machine-wide registry, Program Files and PATH.
    $found = New-Object System.Collections.Generic.List[string]
    foreach ($hive in @("HKLM:\SOFTWARE\Python\PythonCore", "HKLM:\SOFTWARE\WOW6432Node\Python\PythonCore")) {
        if (-not (Test-Path $hive)) { continue }
        $tags = Get-ChildItem $hive -ErrorAction SilentlyContinue | Sort-Object {
            $v = $null
            if ([version]::TryParse(($_.PSChildName -replace "-.*$", ""), [ref]$v)) { $v } else { [version]"0.0" }
        } -Descending
        foreach ($tag in $tags) {
            $ip = Get-ItemProperty -Path (Join-Path $tag.PSPath "InstallPath") -ErrorAction SilentlyContinue
            if (-not $ip) { continue }
            if ($ip.WindowedExecutablePath) { $found.Add([string]$ip.WindowedExecutablePath) }
            elseif ($ip.'(default)') { $found.Add((Join-Path ([string]$ip.'(default)') "pythonw.exe")) }
        }
    }
    $pf = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
    Get-ChildItem -Path (Join-Path $pf "Python3*\pythonw.exe") -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | ForEach-Object { $found.Add($_.FullName) }
    Get-Command pythonw.exe -All -ErrorAction SilentlyContinue | ForEach-Object { $found.Add($_.Source) }
    return ,@($found | Where-Object { $_ } | Select-Object -Unique)
}

function Get-GmePythonVersion {
    <#
    .SYNOPSIS
        Version of the interpreter that owns the given pythonw.exe, or $null when it cannot be determined.
    .DESCRIPTION
        Call this only for an interpreter that already passed the admin-only check: it runs the
        console python.exe beside pythonw.exe (isolated, -I) when that file is admin-only as well,
        and otherwise falls back to the version resource of the executable.
    #>
    param([Parameter(Mandatory = $true)][string]$PythonwPath)

    $console = Join-Path (Split-Path -Parent $PythonwPath) "python.exe"
    if ((Test-Path -LiteralPath $console -PathType Leaf) -and (Get-GmeAclProblems -Path $console).Count -eq 0) {
        try {
            $out = & $console -I -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
            $parsed = $null
            $text = ([string]($out | Select-Object -First 1)).Trim()
            if ($LASTEXITCODE -eq 0 -and [version]::TryParse($text, [ref]$parsed)) { return $parsed }
        } catch { }
    }
    $info = (Get-Item -LiteralPath $PythonwPath -Force).VersionInfo
    if ($info -and $info.FileMajorPart -ge 2) {
        return New-Object System.Version -ArgumentList $info.FileMajorPart, $info.FileMinorPart
    }
    return $null
}

function Test-GmePythonVersion {
    # True when the version meets the floor. Only major.minor is compared.
    param([version]$Version)
    if (-not $Version) { return $false }
    return (New-Object System.Version -ArgumentList $Version.Major, $Version.Minor) -ge $script:GmeMinPython
}

function Resolve-GmePython {
    <#
    .SYNOPSIS
        Returns the absolute path of a pythonw.exe that only administrators can modify and that is
        at least Python $script:GmeMinPython.
    #>
    param([string]$PythonPath)

    if ($PythonPath) { $candidates = @($PythonPath) } else { $candidates = Get-GmePythonCandidates }
    $rejected = New-Object System.Collections.Generic.List[string]
    foreach ($cand in $candidates) {
        if (-not (Test-Path -LiteralPath $cand -PathType Leaf)) { continue }
        $full = (Get-Item -LiteralPath $cand -Force).FullName
        if ((Split-Path -Leaf $full) -ieq "python.exe") {
            $w = Join-Path (Split-Path -Parent $full) "pythonw.exe"
            if (Test-Path -LiteralPath $w -PathType Leaf) { $full = $w }
        }
        $problems = @(Get-GmeAclProblems -Path $full)
        # The interpreter also loads its DLL, the standard library and site-packages (.pth files run at
        # startup even with -I), so those must be admin-only as well, not just pythonw.exe and its folder.
        $pyDir = Split-Path -Parent $full
        $extra = @(Get-ChildItem -LiteralPath $pyDir -Filter "python3*.dll" -File -Force -ErrorAction SilentlyContinue |
            ForEach-Object { $_.FullName })
        foreach ($sub in @("DLLs", "Lib", "Lib\site-packages")) {
            $p = Join-Path $pyDir $sub
            if (Test-Path -LiteralPath $p -PathType Container) { $extra += $p }
        }
        foreach ($p in $extra) {
            if ($problems.Count -gt 0) { break }
            $problems = @(Get-GmeAclProblems -Path $p)
        }
        if ($problems.Count -gt 0) {
            $rejected.Add("$full ($($problems[0]))")
            continue
        }
        $version = Get-GmePythonVersion -PythonwPath $full
        if (Test-GmePythonVersion -Version $version) { return $full }
        if ($version) {
            $rejected.Add("$full (Python $($version.Major).$($version.Minor) is older than $script:GmeMinPython)")
        } else {
            $rejected.Add("$full (could not determine the Python version)")
        }
    }
    $msg = "No usable Python interpreter found. Game Mode Extreme needs Python $script:GmeMinPython or newer, installed for all users. " +
           "The elevated daemon must not run a per-user Python " +
           "(for example under %LOCALAPPDATA% or the Microsoft Store alias), because any program running as you could replace it.`n" +
           "Install Python for all users (python.org installer: 'Install for all users', or " +
           "'winget install --scope machine Python.Python.3.12') or pass -PythonPath <...\pythonw.exe>."
    if ($rejected.Count -gt 0) { $msg += "`nRejected:`n  " + ($rejected -join "`n  ") }
    throw $msg
}

function Copy-GmeDaemonFiles {
    param(
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$InstallDir,
        [string]$McpSourceDir
    )
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Assert-GmeAdminOnlyPath -Path $InstallDir -What "Install directory"
    $sources = @($script:GmeDaemonFiles | ForEach-Object { Join-Path $SourceDir $_ })
    if ($McpSourceDir) { $sources += @($script:GmeMcpFiles | ForEach-Object { Join-Path $McpSourceDir $_ }) }
    foreach ($src in $sources) {
        $f = Split-Path -Leaf $src
        if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { throw "Missing daemon file: $src" }
        $dst = Join-Path $InstallDir $f
        Copy-Item -LiteralPath $src -Destination $dst -Force
        # Overwriting keeps the owner and ACL of a file that was already there, so check each one.
        Assert-GmeAdminOnlyPath -Path $dst -What "Deployed file"
        Write-Host "Deployed $f"
    }
    # Private TEMP for elevated PowerShell helpers (Add-Type compiles here instead of the user's %TEMP%).
    $tmp = Join-Path $InstallDir "tmp"
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    Assert-GmeAdminOnlyPath -Path $tmp -What "Helper TEMP directory"
}

# Admin-only hardware policy read by the elevated daemon (daemon\gme_hw_limits.py). It lives in the install
# directory, never in config.json, because every process running as the user can write config.json.
$script:GmePolicyFileName = "hardware-policy.json"

function Set-GmeHardwarePolicy {
    <#
    .SYNOPSIS
        Creates InstallDir\hardware-policy.json with the safe defaults when it is missing and applies the
        requested agent OC opt-in. An existing file keeps every value that is not changed explicitly.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$InstallDir,
        [Nullable[bool]]$AgentAllowOc = $null
    )
    $path = Join-Path $InstallDir $script:GmePolicyFileName
    $policy = [ordered]@{
        agent_allow_oc        = $false
        allow_hardware_tuning = $true
        ec_machine_types      = @("83F5")
    }
    $existed = Test-Path -LiteralPath $path -PathType Leaf
    if ($existed) {
        Assert-GmeAdminOnlyPath -Path $path -What "Hardware policy"
        try {
            $cur = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
            foreach ($k in @("agent_allow_oc", "allow_hardware_tuning")) {
                if ($cur.PSObject.Properties[$k] -and $cur.$k -is [bool]) { $policy[$k] = $cur.$k }
            }
            if ($cur.PSObject.Properties["ec_machine_types"]) { $policy["ec_machine_types"] = @($cur.ec_machine_types | ForEach-Object { [string]$_ }) }
        } catch {
            Write-Warning "Could not read $path ($_); rewriting it with safe defaults."
        }
    }
    if ($null -ne $AgentAllowOc) { $policy["agent_allow_oc"] = [bool]$AgentAllowOc }
    if (-not $existed -or $null -ne $AgentAllowOc) {
        ($policy | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $path -Encoding UTF8
        Assert-GmeAdminOnlyPath -Path $path -What "Hardware policy"
    }
    Write-Host ("==> Hardware policy {0}: agent_allow_oc={1}, allow_hardware_tuning={2}, ec_machine_types={3}" -f `
        $path, $policy["agent_allow_oc"], $policy["allow_hardware_tuning"], ($policy["ec_machine_types"] -join ",")) -ForegroundColor Cyan
}

function Get-GmeLegacyFiles {
    $legacy = Get-GmeLegacyBinDir
    $names = @($script:GmeDaemonFiles) + @("GameModeExtreme.exe")
    return ,@($names | ForEach-Object { Join-Path $legacy $_ } | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
}
