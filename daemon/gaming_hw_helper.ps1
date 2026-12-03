param(
    [Parameter(Mandatory=$true)]
    [ValidateSet("serve","wmi-sensors","wmi-sensors-fast","wmi-limits-get","wmi-custom-set","wmi-restore","fan-fullspeed","gpu-oc-get","gpu-oc-set")]
    [string]$Action,
    [int]$CoreMhz = 0,
    [int]$MemMhz = 0,
    [int]$VoltCapMv = 0,
    # gpu-oc-set: comma-separated VF-curve deltas (kHz) as reported by gpu-oc-get's vf_deltas_khz.
    # When given, the graphics VF curve is set back to exactly these deltas (used to restore a prior curve).
    [string]$VfDeltasKhz = "",
    [int]$CpuPl2 = -1,
    [int]$CpuPl1 = -1,
    [int]$CpuCross = -1,
    [int]$CpuTemp = -1,
    [int]$GpuTemp = -1,
    [int]$FullSpeed = -1,
    # wmi-restore only: GPU power values and boost flags captured by wmi-sensors before a session
    [int]$GpuCtgp = -1,
    [int]$GpuDynBoost = -1,
    [int]$GpuCrossPwr = -1,
    [int]$GpuPwrOff = -1,
    [int]$CpuBoostEn = -1,
    [int]$GpuBoostEn = -1,
    # wmi-custom-set / wmi-restore: comma-separated machine-type prefixes (Win32_ComputerSystem.Model) on which EC
    # power/temperature limits may be written; the daemon passes ec_machine_types from hardware-policy.json.
    [string]$EcMachineTypes = "83F5"
)

$ErrorActionPreference = 'Stop'

function Get-WmiFeature($other, [uint32]$id) {
    try {
        $r = Invoke-CimMethod -InputObject $other -MethodName GetFeatureValue -Arguments @{ IDs = $id } -ErrorAction Stop
        return [int]$r.value
    } catch { return -1 }
}

function Set-WmiFeature($other, [uint32]$id, [int]$val) {
    try {
        $null = Invoke-CimMethod -InputObject $other -MethodName SetFeatureValue -Arguments @{ IDs = $id; value = [uint32]$val } -ErrorAction Stop
        return $true
    } catch { return $false }
}

# Values reported by wmi-sensors. wmi-sensors-fast reads only the ones the session flight recorder
# samples (5 WMI calls instead of 14).
$SensorIds = [ordered]@{
    cpu_temp      = 0x05040000
    gpu_temp      = 0x05050000
    ic_temp       = 0x05010000
    fan1_rpm      = 0x04030001
    fan2_rpm      = 0x04030002
    fan3_rpm      = 0x04030004
    fan_fullspeed = 0x04020000
    cpu_pl2       = 0x01010000
    cpu_pl1       = 0x01020000
    cpu_cross     = 0x01060000
    cpu_temp_lim  = 0x01040000
    gpu_temp_lim  = 0x02030000
    gpu_ctgp      = 0x02020000
    gpu_dyn_boost = 0x02010000
}
$FastSensorKeys = @("cpu_temp", "ic_temp", "fan1_rpm", "fan2_rpm", "fan3_rpm")

function Get-LenovoOtherMethod {
    return Get-CimInstance -Namespace root\WMI -ClassName LENOVO_OTHER_METHOD -ErrorAction SilentlyContinue
}

function Get-SensorReport($other, [string[]]$keys) {
    $out = @{ ok = $true }
    foreach ($k in $keys) { $out[$k] = Get-WmiFeature $other $SensorIds[$k] }
    return $out
}

function Get-SensorKeys([string]$request) {
    if ($request -eq "wmi-sensors-fast") { return $FastSensorKeys }
    return @($SensorIds.Keys)
}

if ($Action -eq "serve") {
    # Long-lived, read-only sensor server for the daemon: one request name per stdin line, one JSON line
    # back. It keeps one LENOVO_OTHER_METHOD instance (or the fact that there is none) for its lifetime,
    # so the flight recorder does not start a cold PowerShell every few seconds. It never writes to the
    # EC: every write still runs as its own one-shot helper call. It exits when stdin is closed.
    $other = Get-LenovoOtherMethod
    $stdin = [Console]::In
    $stdout = [Console]::Out
    while ($true) {
        $line = $stdin.ReadLine()
        if ($null -eq $line) { break }
        $req = $line.Trim()
        if (-not $req) { continue }
        try {
            if ($req -eq "ping") {
                $resp = @{ ok = $true; pong = $true }
            } elseif ($req -eq "wmi-sensors" -or $req -eq "wmi-sensors-fast") {
                if (-not $other) {
                    $resp = @{ ok = $false; error = "LENOVO_OTHER_METHOD unavailable" }
                } else {
                    $keys = Get-SensorKeys $req
                    $resp = Get-SensorReport $other $keys
                    # The cached instance can go stale (WMI provider restart): re-query once when nothing reads.
                    if (-not ($keys | Where-Object { $resp[$_] -ge 0 })) {
                        $fresh = Get-LenovoOtherMethod
                        if ($fresh) {
                            $other = $fresh
                            $resp = Get-SensorReport $other $keys
                        }
                    }
                }
            } else {
                $resp = @{ ok = $false; error = "unsupported request" }
            }
            $json = $resp | ConvertTo-Json -Compress
        } catch {
            $json = @{ ok = $false; error = [string]$_ } | ConvertTo-Json -Compress
        }
        $stdout.WriteLine($json)
        $stdout.Flush()
    }
    exit 0
}

if ($Action -eq "wmi-sensors" -or $Action -eq "wmi-sensors-fast") {
    $other = Get-LenovoOtherMethod
    if (-not $other) {
        @{ ok = $false; error = "LENOVO_OTHER_METHOD unavailable" } | ConvertTo-Json -Compress
        exit 0
    }
    Get-SensorReport $other (Get-SensorKeys $Action) | ConvertTo-Json -Compress
    exit 0
}

# Every EC value wmi-custom-set / fan-fullspeed may write, so a caller can capture them first and
# put them back with wmi-restore (-1 = not readable on this machine; such a value is never written).
$EcLimitIds = [ordered]@{
    cpu_pl2       = 0x01010000
    cpu_pl1       = 0x01020000
    cpu_cross     = 0x01060000
    cpu_temp_lim  = 0x01040000
    gpu_temp_lim  = 0x02030000
    gpu_ctgp      = 0x02020000
    gpu_dyn_boost = 0x02010000
    gpu_cross_pwr = 0x02040000
    gpu_pwr_off   = 0x020B0000
    cpu_boost_en  = 0x01080000
    gpu_boost_en  = 0x02050000
    fan_fullspeed = 0x04020000
}

function Get-MachineTypes {
    # Lenovo reports the machine type (for example 83F5) as Win32_ComputerSystem.Model and
    # Win32_ComputerSystemProduct.Name.
    $names = @()
    try { $names += [string](Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop).Model } catch {}
    try { $names += [string](Get-CimInstance -ClassName Win32_ComputerSystemProduct -ErrorAction Stop).Name } catch {}
    return @($names | Where-Object { $_ } | ForEach-Object { $_.Trim() })
}

function Test-EcMachineTypeAllowed([string[]]$machineTypes) {
    # True when a machine type starts with one of the -EcMachineTypes prefixes (hardware-policy.json).
    $allowedTypes = @($EcMachineTypes.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^[A-Za-z0-9]{2,16}$' })
    return [bool]($machineTypes | Where-Object { $mt = $_; $allowedTypes | Where-Object { $mt -like "$_*" } })
}

if ($Action -eq "wmi-limits-get") {
    $other = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_OTHER_METHOD -ErrorAction SilentlyContinue
    if (-not $other) {
        @{ ok = $false; error = "LENOVO_OTHER_METHOD unavailable" } | ConvertTo-Json -Compress
        exit 0
    }
    $limits = @{}
    foreach ($k in $EcLimitIds.Keys) { $limits[$k] = Get-WmiFeature $other $EcLimitIds[$k] }
    @{ ok = $true; limits = $limits } | ConvertTo-Json -Depth 4 -Compress
    exit 0
}

if ($Action -eq "wmi-restore") {
    $other = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_OTHER_METHOD -ErrorAction SilentlyContinue
    if (-not $other) {
        @{ ok = $false; error = "LENOVO_OTHER_METHOD unavailable" } | ConvertTo-Json -Compress
        exit 0
    }
    # The values come from the user-writable state file: like wmi-custom-set, write nothing on a machine type
    # the hardware policy does not list (sessions there never write EC limits, so there is nothing to restore).
    $machineTypes = Get-MachineTypes
    if (-not (Test-EcMachineTypeAllowed $machineTypes)) {
        @{ ok = $false; error = "ec_model_not_allowed"; machine_type = (@($machineTypes) + @(''))[0]; applied = @{} } | ConvertTo-Json -Depth 4 -Compress
        exit 0
    }
    # Values captured before a session. Only the same safety ceilings as wmi-custom-set apply (no floor:
    # a prior value is whatever the EC held), so a tampered state file cannot push anything higher.
    $want = [ordered]@{
        cpu_pl2       = @($CpuPl2, 210)
        cpu_pl1       = @($CpuPl1, 165)
        cpu_cross     = @($CpuCross, 105)
        cpu_temp_lim  = @($CpuTemp, 105)
        gpu_temp_lim  = @($GpuTemp, 87)
        gpu_ctgp      = @($GpuCtgp, 175)
        gpu_dyn_boost = @($GpuDynBoost, 30)
        gpu_cross_pwr = @($GpuCrossPwr, 175)
        gpu_pwr_off   = @($GpuPwrOff, 255)
        cpu_boost_en  = @($CpuBoostEn, 1)
        gpu_boost_en  = @($GpuBoostEn, 1)
        fan_fullspeed = @($FullSpeed, 1)
    }
    $applied = @{}
    $rejected = @()
    $allOk = $true
    foreach ($k in $want.Keys) {
        $val = [int]$want[$k][0]; $max = [int]$want[$k][1]
        if ($val -lt 0) { continue }
        if ($val -gt $max) { $rejected += $k; $allOk = $false; continue }
        $applied[$k] = Set-WmiFeature $other $EcLimitIds[$k] $val
        if (-not $applied[$k]) { $allOk = $false }
    }
    @{ ok = $allOk; applied = $applied; rejected = $rejected } | ConvertTo-Json -Depth 4 -Compress
    exit 0
}

if ($Action -eq "fan-fullspeed") {
    $other = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_OTHER_METHOD -ErrorAction SilentlyContinue
    if (-not $other -or $FullSpeed -lt 0) {
        @{ ok = $false; error = "invalid args or WMI unavailable" } | ConvertTo-Json -Compress
        exit 0
    }
    $val = if ($FullSpeed -gt 0) { 1 } else { 0 }
    $ok = Set-WmiFeature $other 0x04020000 $val
    @{ ok = $ok; fan_fullspeed = (Get-WmiFeature $other 0x04020000) } | ConvertTo-Json -Compress
    exit 0
}

if ($Action -eq "wmi-custom-set") {
    $other = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_OTHER_METHOD -ErrorAction SilentlyContinue
    if (-not $other) {
        @{ ok = $false; error = "LENOVO_OTHER_METHOD unavailable" } | ConvertTo-Json -Compress
        exit 0
    }
    # EC limits are only written on machine types the hardware policy lists (default: 83F5, the model
    # these ceilings were verified on).
    $machineTypes = Get-MachineTypes
    if (-not (Test-EcMachineTypeAllowed $machineTypes)) {
        @{ ok = $false; error = "ec_model_not_allowed"; machine_type = (@($machineTypes) + @(''))[0]; applied = @{} } | ConvertTo-Json -Depth 4 -Compress
        exit 0
    }
    $applied = @{}
    $skipped = @()
    # A value that cannot be read back cannot be restored after the session, so it is not written either.
    function Set-Restorable($name, [int]$val) {
        if ((Get-WmiFeature $other $EcLimitIds[$name]) -lt 0) { $script:skipped += $name; return }
        $script:applied[$name] = Set-WmiFeature $other $EcLimitIds[$name] $val
    }
    # Same ranges as HW_LIMITS in daemon\gme_hw_limits.py.
    if ($CpuPl2 -ge 60 -and $CpuPl2 -le 210)     { Set-Restorable cpu_pl2 $CpuPl2 }
    if ($CpuPl1 -ge 50 -and $CpuPl1 -le 165)     { Set-Restorable cpu_pl1 $CpuPl1 }
    if ($CpuCross -ge 30 -and $CpuCross -le 105) { Set-Restorable cpu_cross $CpuCross }
    if ($CpuTemp -ge 85 -and $CpuTemp -le 105)   { Set-Restorable cpu_temp_lim $CpuTemp }
    if ($GpuTemp -ge 75 -and $GpuTemp -le 87)    { Set-Restorable gpu_temp_lim $GpuTemp }
    # 83F5 BIOS fix: God Mode (0xFF) defaults the GPU to 95W cTGP + 15W DB (110W) and 0x0204=40W, so unlock
    # 150W cTGP + 25W Dynamic Boost (175W) + 135W cross-power matching Extreme mode. These wattages are
    # specific to that machine type and are never written on any other model.
    $gpuUnlock = [bool]($machineTypes | Where-Object { $_ -like '83F5*' })
    if ($gpuUnlock) {
        Set-Restorable gpu_ctgp 150
        Set-Restorable gpu_dyn_boost 25
        Set-Restorable gpu_cross_pwr 135
        Set-Restorable gpu_pwr_off 0
        Set-Restorable cpu_boost_en 1
        Set-Restorable gpu_boost_en 1
    }
    if ($FullSpeed -ge 0)                        { Set-Restorable fan_fullspeed $(if($FullSpeed -gt 0){1}else{0}) }
    @{ ok = $true; applied = $applied; skipped = $skipped; gpu_unlock = $gpuUnlock; machine_type = (@($machineTypes) + @(''))[0] } | ConvertTo-Json -Depth 4 -Compress
    exit 0
}

$nvDll = "C:\Program Files\LenovoLegionToolkit\NvAPIWrapper.dll"
if (-not (Test-Path $nvDll)) {
    @{ ok = $false; error = "NvAPIWrapper.dll not found" } | ConvertTo-Json -Compress
    exit 0
}
Add-Type -Path $nvDll
[NvAPIWrapper.NVIDIA]::Initialize()
$gpus = [NvAPIWrapper.GPU.PhysicalGPU]::GetPhysicalGPUs()
if (-not $gpus -or $gpus.Count -eq 0) {
    @{ ok = $false; error = "No NVIDIA GPU found" } | ConvertTo-Json -Compress
    exit 0
}
$gpu = $gpus[0]

function Read-LltGpuOc {
    $p = Join-Path $env:LOCALAPPDATA "LenovoLegionToolkit\gpu_oc.json"
    if (Test-Path $p) {
        try { return (Get-Content $p -Raw | ConvertFrom-Json) } catch {}
    }
    return $null
}

if ($Action -eq "gpu-oc-get") {
    $ps20 = [NvAPIWrapper.Native.GPUApi]::GetPerformanceStates20($gpu.Handle)
    $p0Key = [NvAPIWrapper.Native.GPU.PerformanceStateId]::P0_3DPerformance
    $coreDelta = 0; $coreMin = -200; $coreMax = 350
    $memDelta = 0;  $memMin = -500;  $memMax = 1500
    foreach ($c in $ps20.Clocks[$p0Key]) {
        if ($c.DomainId -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Graphics) {
            $coreDelta = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaValue / 1000.0)
            $coreMin   = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaRange.Minimum / 1000.0)
            $coreMax   = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaRange.Maximum / 1000.0)
        } elseif ($c.DomainId -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Memory) {
            $memDelta = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaValue / 1000.0)
            $memMin   = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaRange.Minimum / 1000.0)
            $memMax   = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaRange.Maximum / 1000.0)
        }
    }
    $llt = Read-LltGpuOc
    # Inspect live VF curve to report current capped max frequency & whether a voltage cap is active
    $vfCapMv = 0; $vfMaxMhz = 0
    # Full VF delta table, so a caller can restore exactly this curve later (gpu-oc-set -VfDeltasKhz)
    $vfDeltas = @()
    try {
        $tbl = [NvAPIWrapper.Native.GPUApi]::GetClockBoostTable($gpu.Handle, 1)
        if ($tbl) {
            $vfDeltas = @($tbl.GPUDeltas | ForEach-Object { [int]$_.FrequencyDeltaInkHz })
        }
    } catch { $vfDeltas = @() }
    try {
        $vfp = [NvAPIWrapper.Native.GPUApi]::GetClientClkVFPointsStatus($gpu.Handle, 1)
        $rng = [NvAPIWrapper.Native.GPUApi]::GetClockBoostRanges($gpu.Handle)
        $grRng = $rng.ClockBoostRanges | Where-Object { $_.ClockDomain -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Graphics } | Select-Object -First 1
        if ($vfp -and $grRng) {
            $lastIdx = [int]$grRng.LastPointIndex
            $topFreq = [int]$vfp.Points[$lastIdx].FrequencyInkHz
            $vfMaxMhz = [int][Math]::Round($topFreq / 1000.0)
            # Detect flat cap plateau at top of curve (if >= 6 consecutive top points share topFreq)
            $flatStart = $lastIdx
            for ($i = $lastIdx - 1; $i -ge [int]$grRng.FirstPointIndex; $i--) {
                if ([Math]::Abs([int]$vfp.Points[$i].FrequencyInkHz - $topFreq) -le 15000) { $flatStart = $i } else { break }
            }
            if (($lastIdx - $flatStart) -ge 6) {
                $vfCapMv = [int]$vfp.Points[$flatStart].VoltageInMilliV
            }
        }
    } catch {}
    @{
        ok = $true
        gpu_name = $gpu.FullName
        editable = [bool]$ps20.IsEditable
        core_mhz = $coreDelta
        core_min = $coreMin
        core_max = $coreMax
        mem_mhz  = $memDelta
        mem_min  = $memMin
        mem_max  = $memMax
        volt_cap_mv = $vfCapMv
        vf_max_mhz  = $vfMaxMhz
        vf_deltas_khz = $vfDeltas
        llt_gpu_oc_enabled = [bool]($llt -and $llt.Enabled)
        llt_core_mhz = if ($llt -and $llt.Info) { [int]$llt.Info.CoreDeltaMhz } else { 0 }
        llt_mem_mhz  = if ($llt -and $llt.Info) { [int]$llt.Info.MemoryDeltaMhz } else { 0 }
        llt_volt_cap_mv = if ($llt -and $llt.Info) { [int]$llt.Info.VoltageCapMv } else { 0 }
    } | ConvertTo-Json -Compress
    exit 0
}

if ($Action -eq "gpu-oc-set") {
    # Hard safety bounds regardless of caller input. Keep equal to HW_LIMITS in daemon\gme_hw_limits.py
    # (tests\test_hw_limits.py compares them).
    $safeCore = [Math]::Max(-250, [Math]::Min(450, $CoreMhz))
    $safeMem  = [Math]::Max(-500, [Math]::Min(2000, $MemMhz))
    $safeCap  = if ($VoltCapMv -ge 750 -and $VoltCapMv -le 1050) { $VoltCapMv } else { 0 }

    $p0Id   = [NvAPIWrapper.Native.GPU.PerformanceStateId]::P0_3DPerformance
    # Never ask for more than the P0 delta range the driver reports (gpu-oc-get core_min/core_max, mem_min/mem_max).
    try {
        $ps20Cur = [NvAPIWrapper.Native.GPUApi]::GetPerformanceStates20($gpu.Handle)
        foreach ($c in $ps20Cur.Clocks[$p0Id]) {
            $dMin = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaRange.Minimum / 1000.0)
            $dMax = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaRange.Maximum / 1000.0)
            if ($dMin -gt 0 -or $dMax -lt 0) { continue }
            if ($c.DomainId -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Graphics) {
                $safeCore = [Math]::Max($dMin, [Math]::Min($dMax, $safeCore))
            } elseif ($c.DomainId -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Memory) {
                $safeMem = [Math]::Max($dMin, [Math]::Min($dMax, $safeMem))
            }
        }
    } catch {}
    $clkGr  = [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20ClockEntryV1]::new(
        [NvAPIWrapper.Native.GPU.PublicClockDomain]::Graphics,
        [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20ParameterDelta]::new($safeCore * 1000)
    )
    $clkMem = [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20ClockEntryV1]::new(
        [NvAPIWrapper.Native.GPU.PublicClockDomain]::Memory,
        [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20ParameterDelta]::new($safeMem * 1000)
    )
    $psEntry = [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20InfoV1+PerformanceState20]::new(
        $p0Id,
        [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20ClockEntryV1[]]@($clkGr, $clkMem),
        [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20BaseVoltageEntryV1[]]@()
    )
    $info = [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20InfoV2]::new(
        [NvAPIWrapper.Native.GPU.Structures.PerformanceStates20InfoV1+PerformanceState20[]]@($psEntry),
        2, 0
    )
    [NvAPIWrapper.Native.GPUApi]::SetPerformanceStates20($gpu.Handle, $info)

    # Apply true flat-curve Voltage Cap via SetClockBoostTable (flattens all VF points above $safeCap mV)
    $appliedCapMv = 0
    $cappedMaxMhz = 0
    $vfRestored = $false
    $vfReset = $false
    $wantVf = @()
    if ($VfDeltasKhz.Trim()) {
        $wantVf = @($VfDeltasKhz.Split(',') | ForEach-Object { [int]$_.Trim() })
    }
    try {
        $curTbl = [NvAPIWrapper.Native.GPUApi]::GetClockBoostTable($gpu.Handle, 1)
        $rng    = [NvAPIWrapper.Native.GPUApi]::GetClockBoostRanges($gpu.Handle)
        $grRng  = $rng.ClockBoostRanges | Where-Object { $_.ClockDomain -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Graphics } | Select-Object -First 1
        if ($curTbl -and $grRng) {
            $firstIdx = [int]$grRng.FirstPointIndex
            $lastIdx  = [int]$grRng.LastPointIndex
            $minKHz   = [int]$grRng.MinimumInkHz
            $maxKHz   = [int]$grRng.MaximumInkHz
            $deltas   = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1+GPUDelta[]]::new($curTbl.GPUDeltas.Length)
            for ($i = 0; $i -lt $curTbl.GPUDeltas.Length; $i++) {
                $deltas[$i] = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1+GPUDelta]::new([int]$curTbl.GPUDeltas[$i].FrequencyDeltaInkHz)
            }

            if ($wantVf.Count -gt 0) {
                # Restore a previously captured curve: only the graphics points this helper ever changes,
                # clamped to the driver's allowed delta range, and only when the table layout still matches.
                # The deltas come from the user-writable state file, so no point may be raised above the core
                # offset limit (450 MHz, HW_LIMITS in daemon\gme_hw_limits.py); lower is always allowed.
                if ($wantVf.Count -eq $curTbl.GPUDeltas.Length) {
                    for ($i = $firstIdx; $i -le $lastIdx; $i++) {
                        $d = [Math]::Max($minKHz, [Math]::Min([Math]::Min($maxKHz, 450000), [int]$wantVf[$i]))
                        $deltas[$i] = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1+GPUDelta]::new($d)
                    }
                    $newTbl = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1]::new($deltas)
                    [NvAPIWrapper.Native.GPUApi]::SetClockBoostTable($gpu.Handle, $newTbl, 1)
                    $vfRestored = $true
                }
            } elseif ($safeCap -gt 0) {
                $vfp =[NvAPIWrapper.Native.GPUApi]::GetClientClkVFPointsStatus($gpu.Handle, 1)
                # Recover stock base frequency for each VF point (current VF freq minus current uniform delta)
                $capIdx = $lastIdx
                for ($i = $firstIdx; $i -le $lastIdx; $i++) {
                    if ([int]$vfp.Points[$i].VoltageInMilliV -le $safeCap) { $capIdx = $i }
                }
                $targetFreqKHz = [int]$vfp.Points[$capIdx].FrequencyInkHz
                for ($i = $capIdx + 1; $i -le $lastIdx; $i++) {
                    $baseKHz = [int]$vfp.Points[$i].FrequencyInkHz - [int]$curTbl.GPUDeltas[$i].FrequencyDeltaInkHz
                    $wantDelta = $targetFreqKHz - $baseKHz
                    $wantDelta = [Math]::Max($minKHz, [Math]::Min($maxKHz, $wantDelta))
                    $deltas[$i] = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1+GPUDelta]::new($wantDelta)
                }
                $newTbl = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1]::new($deltas)
                [NvAPIWrapper.Native.GPUApi]::SetClockBoostTable($gpu.Handle, $newTbl, 1)
                $appliedCapMv = [int]$vfp.Points[$capIdx].VoltageInMilliV
                $cappedMaxMhz = [int][Math]::Round($targetFreqKHz / 1000.0)
            } else {
                # No cap requested: an uncapped (stock-shaped) VF curve, whatever the offsets. Otherwise the
                # flattened curve of an earlier cap would stay active while config and UI report no cap.
                # The P0 offsets set above carry the overclock.
                $hasDeltas = $false
                for ($i = $firstIdx; $i -le $lastIdx; $i++) {
                    if ([int]$curTbl.GPUDeltas[$i].FrequencyDeltaInkHz -ne 0) { $hasDeltas = $true }
                    $deltas[$i] = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1+GPUDelta]::new(0)
                }
                if ($hasDeltas) {
                    $newTbl = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1]::new($deltas)
                    [NvAPIWrapper.Native.GPUApi]::SetClockBoostTable($gpu.Handle, $newTbl, 1)
                    $vfReset = $true
                }
            }
        }
    } catch {}

    # Read back live to confirm driver accepted
    $ps20 = [NvAPIWrapper.Native.GPUApi]::GetPerformanceStates20($gpu.Handle)
    $rbCore = 0; $rbMem = 0
    foreach ($c in $ps20.Clocks[$p0Id]) {
        if ($c.DomainId -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Graphics) { $rbCore = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaValue / 1000.0) }
        if ($c.DomainId -eq [NvAPIWrapper.Native.GPU.PublicClockDomain]::Memory)   { $rbMem  = [int][Math]::Round($c.FrequencyDeltaInkHz.DeltaValue / 1000.0) }
    }
    @{ ok = $true; applied_core_mhz = $rbCore; applied_mem_mhz = $rbMem; applied_volt_cap_mv = $appliedCapMv; capped_max_mhz = $cappedMaxMhz; vf_restored = $vfRestored; vf_reset = $vfReset } | ConvertTo-Json -Compress
    exit 0
}
