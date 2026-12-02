param(
    [Parameter(Mandatory=$true)]
    [ValidateSet("wmi-sensors","wmi-custom-set","fan-fullspeed","gpu-oc-get","gpu-oc-set")]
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
    [int]$FullSpeed = -1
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

if ($Action -eq "wmi-sensors") {
    $other = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_OTHER_METHOD -ErrorAction SilentlyContinue
    if (-not $other) {
        @{ ok = $false; error = "LENOVO_OTHER_METHOD unavailable" } | ConvertTo-Json -Compress
        exit 0
    }
    $out = @{
        ok            = $true
        cpu_temp      = Get-WmiFeature $other 0x05040000
        gpu_temp      = Get-WmiFeature $other 0x05050000
        ic_temp       = Get-WmiFeature $other 0x05010000
        fan1_rpm      = Get-WmiFeature $other 0x04030001
        fan2_rpm      = Get-WmiFeature $other 0x04030002
        fan3_rpm      = Get-WmiFeature $other 0x04030004
        fan_fullspeed = Get-WmiFeature $other 0x04020000
        cpu_pl2       = Get-WmiFeature $other 0x01010000
        cpu_pl1       = Get-WmiFeature $other 0x01020000
        cpu_cross     = Get-WmiFeature $other 0x01060000
        cpu_temp_lim  = Get-WmiFeature $other 0x01040000
        gpu_temp_lim  = Get-WmiFeature $other 0x02030000
        gpu_ctgp      = Get-WmiFeature $other 0x02020000
        gpu_dyn_boost = Get-WmiFeature $other 0x02010000
    }
    $out | ConvertTo-Json -Compress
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
    $applied = @{}
    if ($CpuPl2 -ge 60 -and $CpuPl2 -le 210)     { $applied.cpu_pl2      = Set-WmiFeature $other 0x01010000 $CpuPl2 }
    if ($CpuPl1 -ge 50 -and $CpuPl1 -le 165)     { $applied.cpu_pl1      = Set-WmiFeature $other 0x01020000 $CpuPl1 }
    if ($CpuCross -ge 30 -and $CpuCross -le 105) { $applied.cpu_cross    = Set-WmiFeature $other 0x01060000 $CpuCross }
    if ($CpuTemp -ge 85 -and $CpuTemp -le 105)   { $applied.cpu_temp_lim = Set-WmiFeature $other 0x01040000 $CpuTemp }
    if ($GpuTemp -ge 75 -and $GpuTemp -le 87)    { $applied.gpu_temp_lim = Set-WmiFeature $other 0x02030000 $GpuTemp }
    # Critical 83F5 BIOS fix: God Mode (0xFF) defaults GPU to 95W cTGP + 15W DB (110W) and 0x0204=40W!
    # Always unlock full 150W cTGP + 25W Dynamic Boost (175W) + 135W cross-power matching Extreme mode.
    $applied.gpu_ctgp      = Set-WmiFeature $other 0x02020000 150
    $applied.gpu_dyn_boost = Set-WmiFeature $other 0x02010000 25
    $applied.gpu_cross_pwr = Set-WmiFeature $other 0x02040000 135
    $applied.gpu_pwr_off   = Set-WmiFeature $other 0x020B0000 0
    $applied.cpu_boost_en  = Set-WmiFeature $other 0x01080000 1
    $applied.gpu_boost_en  = Set-WmiFeature $other 0x02050000 1
    if ($FullSpeed -ge 0)                        { $applied.fan_fullspeed = Set-WmiFeature $other 0x04020000 $(if($FullSpeed -gt 0){1}else{0}) }
    @{ ok = $true; applied = $applied } | ConvertTo-Json -Depth 4 -Compress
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
    # Hard safety bounds regardless of caller input
    $safeCore = [Math]::Max(-250, [Math]::Min(550, $CoreMhz))
    $safeMem  = [Math]::Max(-500, [Math]::Min(2200, $MemMhz))
    $safeCap  = if ($VoltCapMv -ge 750 -and $VoltCapMv -le 1050) { $VoltCapMv } else { 0 }

    $p0Id   = [NvAPIWrapper.Native.GPU.PerformanceStateId]::P0_3DPerformance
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
                if ($wantVf.Count -eq $curTbl.GPUDeltas.Length) {
                    for ($i = $firstIdx; $i -le $lastIdx; $i++) {
                        $d = [Math]::Max($minKHz, [Math]::Min($maxKHz, [int]$wantVf[$i]))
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
            } elseif ($safeCore -eq 0 -and $safeMem -eq 0) {
                # Full clean stock VF curve reset
                for ($i = $firstIdx; $i -le $lastIdx; $i++) {
                    $deltas[$i] = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1+GPUDelta]::new(0)
                }
                $newTbl = [NvAPIWrapper.Native.GPU.Structures.PrivateClockBoostTableV1]::new($deltas)
                [NvAPIWrapper.Native.GPUApi]::SetClockBoostTable($gpu.Handle, $newTbl, 1)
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
    @{ ok = $true; applied_core_mhz = $rbCore; applied_mem_mhz = $rbMem; applied_volt_cap_mv = $appliedCapMv; capped_max_mhz = $cappedMaxMhz; vf_restored = $vfRestored } | ConvertTo-Json -Compress
    exit 0
}
