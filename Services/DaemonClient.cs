using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using Microsoft.Win32.SafeHandles;
using System.Text.Json;
using System.Text.Json.Serialization;
using GameModeExtremeWin.Models;

namespace GameModeExtremeWin.Services;

public sealed class DisplayItemDto
{
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("gdi")] public string Gdi { get; set; } = "";
    [JsonPropertyName("hz")] public double Hz { get; set; }
    [JsonPropertyName("internal")] public bool IsInternal { get; set; }
    [JsonPropertyName("virtual")] public bool IsVirtual { get; set; }
}

public sealed class DaemonSnapshotSummaryDto
{
    [JsonPropertyName("game_name")] public string GameName { get; set; } = "";
    [JsonPropertyName("profile_used")] public string ProfileUsed { get; set; } = "";
    [JsonPropertyName("power_mode_applied")] public string PowerModeApplied { get; set; } = "";
    [JsonPropertyName("multitask_mode")] public bool MultitaskMode { get; set; }
}

public sealed class DaemonStatusDto
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("enabled")] public bool Enabled { get; set; } = true;
    [JsonPropertyName("active")] public bool Active { get; set; }
    [JsonPropertyName("multitask_active")] public bool MultitaskActive { get; set; }
    [JsonPropertyName("state")] public string State { get; set; } = "off";
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("manual_suppressed")] public bool ManualSuppressed { get; set; }
    [JsonPropertyName("daemon_pid")] public int DaemonPid { get; set; }
    [JsonPropertyName("uptime_sec")] public double UptimeSec { get; set; }
    [JsonPropertyName("apollo_streaming")] public bool ApolloStreaming { get; set; }
    [JsonPropertyName("apollo_status")] public string ApolloStatus { get; set; } = "idle";
    [JsonPropertyName("active_games")] public List<string> ActiveGames { get; set; } = new();
    [JsonPropertyName("bypassed_games")] public List<string> BypassedGames { get; set; } = new();
    [JsonPropertyName("displays")] public List<DisplayItemDto> Displays { get; set; } = new();
    [JsonPropertyName("snapshot")] public DaemonSnapshotSummaryDto? Snapshot { get; set; }
}

public sealed class DryRunDto
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("state")] public string State { get; set; } = "off";
    [JsonPropertyName("apollo_streaming")] public bool ApolloStreaming { get; set; }
    [JsonPropertyName("apollo_reason")] public string ApolloReason { get; set; } = "idle";
    [JsonPropertyName("would_stop_on_lockdown")] public List<string> WouldStop { get; set; } = new();
}

public sealed class NvmlSampleDto
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("gpu_temp_c")] public int GpuTempC { get; set; }
    [JsonPropertyName("gpu_power_w")] public double GpuPowerW { get; set; }
    [JsonPropertyName("enforced_power_limit_w")] public double EnforcedPowerLimitW { get; set; }
    [JsonPropertyName("gpu_core_mhz")] public int GpuCoreMhz { get; set; }
    [JsonPropertyName("gpu_mem_mhz")] public int GpuMemMhz { get; set; }
    [JsonPropertyName("gpu_util_pct")] public int GpuUtilPct { get; set; }
    [JsonPropertyName("gpu_mem_util_pct")] public int GpuMemUtilPct { get; set; }
    [JsonPropertyName("vram_used_mb")] public double VramUsedMb { get; set; }
    [JsonPropertyName("vram_reserved_mb")] public double VramReservedMb { get; set; }
    [JsonPropertyName("vram_total_mb")] public double VramTotalMb { get; set; }
    [JsonPropertyName("pstate")] public int Pstate { get; set; }
    [JsonPropertyName("pcie_gen")] public int PcieGen { get; set; }
    [JsonPropertyName("pcie_width")] public int PcieWidth { get; set; }
    [JsonPropertyName("nvenc_util_pct")] public int NvencUtilPct { get; set; }
    [JsonPropertyName("nvdec_util_pct")] public int NvdecUtilPct { get; set; }
    [JsonPropertyName("is_power_cap")] public bool IsPowerCap { get; set; }
    [JsonPropertyName("is_thermal")] public bool IsThermal { get; set; }
    [JsonPropertyName("is_hw_slowdown")] public bool IsHwSlowdown { get; set; }
}

public sealed class WmiSensorsDto
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("cpu_temp")] public int CpuTemp { get; set; }
    [JsonPropertyName("gpu_temp")] public int GpuTemp { get; set; }
    [JsonPropertyName("ic_temp")] public int IcTemp { get; set; }
    [JsonPropertyName("fan1_rpm")] public int Fan1Rpm { get; set; }
    [JsonPropertyName("fan2_rpm")] public int Fan2Rpm { get; set; }
    [JsonPropertyName("fan3_rpm")] public int Fan3Rpm { get; set; }
    [JsonPropertyName("fan_fullspeed")] public int FanFullSpeed { get; set; }
    [JsonPropertyName("cpu_pl2")] public int CpuPl2 { get; set; }
    [JsonPropertyName("cpu_pl1")] public int CpuPl1 { get; set; }
    [JsonPropertyName("cpu_cross")] public int CpuCross { get; set; }
    [JsonPropertyName("cpu_temp_lim")] public int CpuTempLim { get; set; }
    [JsonPropertyName("gpu_temp_lim")] public int GpuTempLim { get; set; }
}

public sealed class CpuDetailedDto
{
    [JsonPropertyName("cpu_pct")] public double CpuPct { get; set; }
    [JsonPropertyName("p_avg_pct")] public double PAvgPct { get; set; }
    [JsonPropertyName("p_max_pct")] public double PMaxPct { get; set; }
    [JsonPropertyName("e_avg_pct")] public double EAvgPct { get; set; }
    [JsonPropertyName("dpc_isr_pct")] public double DpcIsrPct { get; set; }
}

public sealed class RamInfoDto
{
    [JsonPropertyName("total_mb")] public double TotalMb { get; set; }
    [JsonPropertyName("avail_mb")] public double AvailMb { get; set; }
    [JsonPropertyName("used_mb")] public double UsedMb { get; set; }
    [JsonPropertyName("load_pct")] public int LoadPct { get; set; }
}

public sealed class CpuTopoDto
{
    [JsonPropertyName("p_count")] public int PCount { get; set; }
    [JsonPropertyName("e_count")] public int ECount { get; set; }
    [JsonPropertyName("p_mask")] public long PMask { get; set; }
    [JsonPropertyName("e_mask")] public long EMask { get; set; }
}

public sealed class GpuOcDto
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("gpu_name")] public string GpuName { get; set; } = "";
    [JsonPropertyName("editable")] public bool Editable { get; set; }
    [JsonPropertyName("core_mhz")] public int CoreMhz { get; set; }
    [JsonPropertyName("mem_mhz")] public int MemMhz { get; set; }
    [JsonPropertyName("volt_cap_mv")] public int VoltCapMv { get; set; }
    [JsonPropertyName("vf_max_mhz")] public int VfMaxMhz { get; set; }
    [JsonPropertyName("llt_gpu_oc_enabled")] public bool LltGpuOcEnabled { get; set; }
    [JsonPropertyName("llt_core_mhz")] public int LltCoreMhz { get; set; }
    [JsonPropertyName("llt_mem_mhz")] public int LltMemMhz { get; set; }
    [JsonPropertyName("llt_volt_cap_mv")] public int LltVoltCapMv { get; set; }
}

/// <summary>
/// Hardware tuning limits the UI offers. Defaults mirror HW_LIMITS in daemon/gme_hw_limits.py (checked by
/// tests/test_hw_limits.py); telemetry replaces them with the daemon's effective limits. The daemon clamps
/// to its own table either way, so these only keep the controls honest.
/// </summary>
public static class HardwareLimits
{
    private static readonly Dictionary<string, (int Min, int Max)> Defaults = new()
    {
        ["gpu_core_offset_mhz"] = (-250, 450),
        ["gpu_mem_offset_mhz"] = (-500, 2000),
        ["gpu_volt_cap_mv"] = (750, 1050),
        ["cpu_pl2_watts"] = (60, 210),
        ["cpu_pl1_watts"] = (50, 165),
        ["cpu_cross_load_watts"] = (30, 105),
        ["cpu_temp_limit_c"] = (85, 105),
        ["gpu_temp_limit_c"] = (75, 87),
    };

    private static Dictionary<string, (int Min, int Max)> _current = new(Defaults);

    public static (int Min, int Max) Get(string key) => _current.TryGetValue(key, out var r) ? r : Defaults[key];

    public static int Clamp(string key, int value)
    {
        var (min, max) = Get(key);
        return Math.Clamp(value, min, max);
    }

    /// <summary>Takes the daemon's effective limits; returns true when anything changed.</summary>
    public static bool Update(Dictionary<string, int[]>? limits)
    {
        if (limits == null) return false;
        var next = new Dictionary<string, (int Min, int Max)>(Defaults);
        foreach (var (key, def) in Defaults)
        {
            if (limits.TryGetValue(key, out var r) && r is { Length: 2 } && r[0] <= r[1]
                && r[0] >= def.Min && r[1] <= def.Max)
                next[key] = (r[0], r[1]);
        }
        bool changed = next.Count != _current.Count || next.Any(kv => !_current.TryGetValue(kv.Key, out var cur) || cur != kv.Value);
        _current = next;
        return changed;
    }
}

public sealed class TelemetrySnapshotDto
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("nvml")] public NvmlSampleDto? Nvml { get; set; }
    [JsonPropertyName("wmi")] public WmiSensorsDto? Wmi { get; set; }
    [JsonPropertyName("ram")] public RamInfoDto? Ram { get; set; }
    [JsonPropertyName("cpu_util_pct")] public double CpuUtilPct { get; set; }
    [JsonPropertyName("cpu_detailed")] public CpuDetailedDto? CpuDetailed { get; set; }
    [JsonPropertyName("cpu_topology")] public CpuTopoDto? CpuTopology { get; set; }
    [JsonPropertyName("gpu_oc")] public GpuOcDto? GpuOc { get; set; }
    // Effective hardware limits ([min, max] per tuning key), daemon/gme_hw_limits.py narrowed to the driver range.
    [JsonPropertyName("hw_limits")] public Dictionary<string, int[]>? HwLimits { get; set; }
    [JsonPropertyName("power_mode")] public string PowerMode { get; set; } = "";
    [JsonPropertyName("presentmon_available")] public bool PresentMonAvailable { get; set; }
}

public sealed class InstalledGameDto
{
    [JsonPropertyName("key")] public string Key { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("appid")] public int AppId { get; set; }
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("install_dir")] public string InstallDir { get; set; } = "";
    public override string ToString() => $"{Name} ({Source})";
}

public sealed class SessionSampleDto
{
    [JsonPropertyName("t")] public double T { get; set; }
    [JsonPropertyName("gt")] public double Gt { get; set; }
    [JsonPropertyName("ct")] public double Ct { get; set; }
    [JsonPropertyName("gp")] public double Gp { get; set; }
    [JsonPropertyName("gc")] public double Gc { get; set; }
    [JsonPropertyName("gu")] public double Gu { get; set; }
    [JsonPropertyName("mu")] public double Mu { get; set; }
    [JsonPropertyName("pa")] public double Pa { get; set; }
    [JsonPropertyName("pm")] public double Pm { get; set; }
    [JsonPropertyName("f3")] public double F3 { get; set; }
    [JsonPropertyName("fps")] public double Fps { get; set; }
    [JsonPropertyName("dfps")] public double Dfps { get; set; }
    [JsonPropertyName("ft")] public double Ft { get; set; }
    [JsonPropertyName("gb")] public double Gb { get; set; }
    [JsonPropertyName("dl")] public double Dl { get; set; }
}

public sealed class SessionSummaryDto
{
    [JsonPropertyName("duration_sec")] public double DurationSec { get; set; }
    [JsonPropertyName("sample_count")] public int SampleCount { get; set; }
    [JsonPropertyName("avg_gpu_temp_c")] public double AvgGpuTempC { get; set; }
    [JsonPropertyName("max_gpu_temp_c")] public double MaxGpuTempC { get; set; }
    [JsonPropertyName("p95_gpu_temp_c")] public double P95GpuTempC { get; set; }
    [JsonPropertyName("avg_cpu_temp_c")] public double AvgCpuTempC { get; set; }
    [JsonPropertyName("max_cpu_temp_c")] public double MaxCpuTempC { get; set; }
    [JsonPropertyName("max_ic_temp_c")] public double MaxIcTempC { get; set; }
    [JsonPropertyName("avg_gpu_power_w")] public double AvgGpuPowerW { get; set; }
    [JsonPropertyName("max_gpu_power_w")] public double MaxGpuPowerW { get; set; }
    [JsonPropertyName("active_gpu_power_w")] public double ActiveGpuPowerW { get; set; }
    [JsonPropertyName("min_enforced_power_limit_w")] public double MinEnforcedPowerLimitW { get; set; }
    [JsonPropertyName("total_gpu_wh")] public double TotalGpuWh { get; set; }
    [JsonPropertyName("fps_per_watt")] public double FpsPerWatt { get; set; }
    [JsonPropertyName("avg_gpu_core_mhz")] public double AvgGpuCoreMhz { get; set; }
    [JsonPropertyName("active_gpu_core_mhz")] public double ActiveGpuCoreMhz { get; set; }
    [JsonPropertyName("max_gpu_core_mhz")] public double MaxGpuCoreMhz { get; set; }
    [JsonPropertyName("avg_gpu_mem_mhz")] public double AvgGpuMemMhz { get; set; }
    [JsonPropertyName("avg_gpu_util_pct")] public double AvgGpuUtilPct { get; set; }
    [JsonPropertyName("active_gpu_util_pct")] public double ActiveGpuUtilPct { get; set; }
    [JsonPropertyName("avg_gpu_mem_util_pct")] public double AvgGpuMemUtilPct { get; set; }
    [JsonPropertyName("pct_p0_state")] public double PctP0State { get; set; }
    [JsonPropertyName("pcie_link")] public string PcieLink { get; set; } = "";
    [JsonPropertyName("max_nvenc_util_pct")] public int MaxNvencUtilPct { get; set; }
    [JsonPropertyName("avg_cpu_util_pct")] public double AvgCpuUtilPct { get; set; }
    [JsonPropertyName("avg_p_core_pct")] public double AvgPCorePct { get; set; }
    [JsonPropertyName("max_p_core_pct")] public double MaxPCorePct { get; set; }
    [JsonPropertyName("avg_e_core_pct")] public double AvgECorePct { get; set; }
    [JsonPropertyName("avg_dpc_isr_pct")] public double AvgDpcIsrPct { get; set; }
    [JsonPropertyName("max_dpc_isr_pct")] public double MaxDpcIsrPct { get; set; }
    [JsonPropertyName("peak_vram_gb")] public double PeakVramGb { get; set; }
    [JsonPropertyName("peak_ram_gb")] public double PeakRamGb { get; set; }
    [JsonPropertyName("max_fan1_rpm")] public int MaxFan1Rpm { get; set; }
    [JsonPropertyName("max_fan2_rpm")] public int MaxFan2Rpm { get; set; }
    [JsonPropertyName("max_fan3_rpm")] public int MaxFan3Rpm { get; set; }
    [JsonPropertyName("pct_power_capped")] public double PctPowerCapped { get; set; }
    [JsonPropertyName("active_pct_power_capped")] public double ActivePctPowerCapped { get; set; }
    [JsonPropertyName("pct_thermal_throttled")] public double PctThermalThrottled { get; set; }
    [JsonPropertyName("pct_hw_slowdown")] public double PctHwSlowdown { get; set; }
    [JsonPropertyName("nvlddmkm_errors")] public int NvlddmkmErrors { get; set; }
    [JsonPropertyName("tdr_resets")] public int TdrResets { get; set; }
    [JsonPropertyName("whea_errors")] public int WheaErrors { get; set; }

    // PresentMon 2.x Kernel ETW Frame/Latency Metrics
    [JsonPropertyName("has_fps")] public bool HasFps { get; set; }
    [JsonPropertyName("tracked_exe")] public string TrackedExe { get; set; } = "";
    [JsonPropertyName("present_runtime")] public string PresentRuntime { get; set; } = "";
    [JsonPropertyName("total_frames")] public int TotalFrames { get; set; }
    [JsonPropertyName("avg_fps")] public double AvgFps { get; set; }
    [JsonPropertyName("avg_displayed_fps")] public double AvgDisplayedFps { get; set; }
    [JsonPropertyName("fps_1_low")] public double Fps1Low { get; set; }
    [JsonPropertyName("fps_0_1_low")] public double Fps01Low { get; set; }
    [JsonPropertyName("min_fps")] public double MinFps { get; set; }
    [JsonPropertyName("max_fps")] public double MaxFps { get; set; }
    [JsonPropertyName("avg_frametime_ms")] public double AvgFrametimeMs { get; set; }
    [JsonPropertyName("median_frametime_ms")] public double MedianFrametimeMs { get; set; }
    [JsonPropertyName("p95_frametime_ms")] public double P95FrametimeMs { get; set; }
    [JsonPropertyName("p99_frametime_ms")] public double P99FrametimeMs { get; set; }
    [JsonPropertyName("p99_9_frametime_ms")] public double P999FrametimeMs { get; set; }
    [JsonPropertyName("stutter_count")] public int StutterCount { get; set; }
    [JsonPropertyName("pct_stutter_frames")] public double PctStutterFrames { get; set; }
    [JsonPropertyName("avg_anim_error_ms")] public double AvgAnimErrorMs { get; set; }
    [JsonPropertyName("p95_anim_error_ms")] public double P95AnimErrorMs { get; set; }
    [JsonPropertyName("avg_gpu_busy_ms")] public double AvgGpuBusyMs { get; set; }
    [JsonPropertyName("avg_gpu_wait_ms")] public double AvgGpuWaitMs { get; set; }
    [JsonPropertyName("gpu_busy_pct")] public double GpuBusyPct { get; set; }
    [JsonPropertyName("avg_cpu_busy_ms")] public double AvgCpuBusyMs { get; set; }
    [JsonPropertyName("cpu_busy_pct")] public double CpuBusyPct { get; set; }
    [JsonPropertyName("avg_render_latency_ms")] public double AvgRenderLatencyMs { get; set; }
    [JsonPropertyName("avg_display_latency_ms")] public double AvgDisplayLatencyMs { get; set; }
    [JsonPropertyName("p95_display_latency_ms")] public double P95DisplayLatencyMs { get; set; }
    [JsonPropertyName("avg_pc_latency_ms")] public double AvgPcLatencyMs { get; set; }
    [JsonPropertyName("avg_click_to_photon_ms")] public double AvgClickToPhotonMs { get; set; }
    [JsonPropertyName("dominant_present_mode")] public string DominantPresentMode { get; set; } = "";
    [JsonPropertyName("pct_independent_flip")] public double PctIndependentFlip { get; set; }
    [JsonPropertyName("pct_tearing_allowed")] public double PctTearingAllowed { get; set; }
    [JsonPropertyName("sync_interval_mode")] public string SyncIntervalMode { get; set; } = "";
    [JsonPropertyName("dropped_frames")] public int DroppedFrames { get; set; }
    [JsonPropertyName("pct_dropped_frames")] public double PctDroppedFrames { get; set; }
    [JsonPropertyName("dlss_fg_detected")] public bool DlssFgDetected { get; set; }
}

public sealed class SessionDiagnosisDto
{
    [JsonPropertyName("primary_bottleneck")] public string PrimaryBottleneck { get; set; } = "";
    [JsonPropertyName("recommendations")] public List<string> Recommendations { get; set; } = new();
}

public sealed class GameSessionReportDto
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("is_live")] public bool IsLive { get; set; }
    [JsonPropertyName("game_name")] public string GameName { get; set; } = "";
    [JsonPropertyName("profile_key")] public string ProfileKey { get; set; } = "";
    [JsonPropertyName("profile_used")] public string ProfileUsed { get; set; } = "";
    [JsonPropertyName("started_at")] public string StartedAt { get; set; } = "";
    [JsonPropertyName("ram_freed_mb")] public double RamFreedMb { get; set; }
    [JsonPropertyName("vram_freed_mb")] public double VramFreedMb { get; set; }
    [JsonPropertyName("summary")] public SessionSummaryDto? Summary { get; set; }
    [JsonPropertyName("diagnosis")] public SessionDiagnosisDto? Diagnosis { get; set; }
    [JsonPropertyName("series")] public List<SessionSampleDto> Series { get; set; } = new();
    public override string ToString()
    {
        var dur = Summary != null ? (Summary.DurationSec >= 60 ? $"{Summary.DurationSec / 60.0:F1}m" : $"{Summary.DurationSec:F0}s") : "—";
        var fpsTag = Summary is { HasFps: true, AvgFps: > 0 } ? $" · {Summary.AvgFps:F0} FPS (1% {Summary.Fps1Low:F0})" : "";
        if (IsLive) return $"● LIVE · {GameName} ({dur}){fpsTag}";
        var bot = Diagnosis?.PrimaryBottleneck ?? "";
        return string.IsNullOrEmpty(fpsTag) ? $"{GameName} · {dur} · {bot}" : $"{GameName} · {dur}{fpsTag}";
    }
}

public sealed class AudioDeviceItem
{
    public string Id { get; init; } = "";
    public string Name { get; init; } = "";
    public override string ToString() => Name;
}

public sealed class LocalAudioInventory
{
    public string DefaultRenderName { get; init; } = "Unknown";
    public string DefaultRenderId { get; init; } = "";
    public string DefaultCaptureName { get; init; } = "Unknown";
    public string DefaultCaptureId { get; init; } = "";
    public List<AudioDeviceItem> ActiveRender { get; init; } = new();
    public List<AudioDeviceItem> ActiveCapture { get; init; } = new();
}

public static class DaemonClient
{
    public const string PipeName = "LegionGamingMode_v2";
    private static readonly UTF8Encoding Utf8NoBom = new(encoderShouldEmitUTF8Identifier: false);
    private static readonly JsonSerializerOptions JsonOpts = new() { PropertyNameCaseInsensitive = true };

    // How long a reply may take beyond the connect timeout (lockdown transitions take seconds).
    private const int ReplyGraceMs = 30000;
    private static readonly SecurityIdentifier SidSystem = new(WellKnownSidType.LocalSystemSid, null);
    private static readonly SecurityIdentifier SidAdministrators = new(WellKnownSidType.BuiltinAdministratorsSid, null);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeServerSessionId(SafePipeHandle pipe, out uint serverSessionId);

    public static async Task<(bool Ok, string RawJson, string Error)> SendCommandAsync(string command, int timeoutMs = 2500)
    {
        return await Task.Run(async () =>
        {
            try
            {
                // Identification level: the server can see who is calling but can never impersonate us.
                using var client = new NamedPipeClientStream(".", PipeName, PipeDirection.InOut, PipeOptions.Asynchronous, TokenImpersonationLevel.Identification);
                await client.ConnectAsync(timeoutMs).ConfigureAwait(false);
                var untrusted = VerifyServer(client);
                if (untrusted != null) return (false, "", untrusted);

                using var cts = new CancellationTokenSource(timeoutMs + ReplyGraceMs);
                var req = Utf8NoBom.GetBytes(command + "\n");
                await client.WriteAsync(req, cts.Token).ConfigureAwait(false);
                await client.FlushAsync(cts.Token).ConfigureAwait(false);

                using var ms = new MemoryStream();
                var buf = new byte[4096];
                int n;
                while ((n = await client.ReadAsync(buf, cts.Token).ConfigureAwait(false)) > 0)
                    ms.Write(buf, 0, n);
                return (true, Utf8NoBom.GetString(ms.ToArray()).Trim(), "");
            }
            catch (OperationCanceledException) { return (false, "", "The daemon did not reply in time."); }
            catch (Exception ex) { return (false, "", ex.Message); }
        });
    }

    /// <summary>
    /// Null when the pipe belongs to the real daemon: owned by SYSTEM, Administrators (the elevated
    /// daemon) or this user, and served from this logon session. Otherwise the reason it is refused,
    /// so a pipe squatted by another account is treated as "daemon offline".
    /// </summary>
    private static string? VerifyServer(NamedPipeClientStream client)
    {
        var owner = client.GetAccessControl().GetOwner(typeof(SecurityIdentifier)) as SecurityIdentifier;
        using var me = WindowsIdentity.GetCurrent();
        if (owner == null || !(owner.Equals(SidSystem) || owner.Equals(SidAdministrators) || (me.User != null && owner.Equals(me.User))))
            return $"Refusing pipe owned by untrusted account {owner?.Value ?? "?"}.";
        if (!GetNamedPipeServerSessionId(client.SafePipeHandle, out var serverSession))
            return $"Could not read the pipe server's session (error {Marshal.GetLastWin32Error()}).";
        using var self = Process.GetCurrentProcess();
        if (serverSession != (uint)self.SessionId)
            return $"Refusing pipe served from logon session {serverSession}.";
        return null;
    }

    public static async Task<DaemonStatusDto?> GetStatusAsync()
    {
        var (ok, json, _) = await SendCommandAsync("status", 2000);
        if (!ok || string.IsNullOrWhiteSpace(json)) return null;
        try { return JsonSerializer.Deserialize<DaemonStatusDto>(json, JsonOpts); } catch { return null; }
    }

    public static async Task<DryRunDto?> GetDryRunAsync()
    {
        var (ok, json, _) = await SendCommandAsync("dry-run", 8000);
        if (!ok || string.IsNullOrWhiteSpace(json)) return null;
        try { return JsonSerializer.Deserialize<DryRunDto>(json, JsonOpts); } catch { return null; }
    }

    public static async Task<TelemetrySnapshotDto?> GetTelemetryAsync()
    {
        var (ok, json, _) = await SendCommandAsync("telemetry", 10000);
        if (!ok || string.IsNullOrWhiteSpace(json)) return null;
        try { return JsonSerializer.Deserialize<TelemetrySnapshotDto>(json, JsonOpts); } catch { return null; }
    }

    public static async Task<List<InstalledGameDto>> GetInstalledGamesAsync()
    {
        var (ok, json, _) = await SendCommandAsync("games-catalog", 4000);
        if (!ok || string.IsNullOrWhiteSpace(json)) return new();
        try
        {
            using var doc = JsonDocument.Parse(json);
            if (doc.RootElement.TryGetProperty("games", out var g))
                return JsonSerializer.Deserialize<List<InstalledGameDto>>(g.GetRawText(), JsonOpts) ?? new();
        }
        catch { }
        return new();
    }

    public static async Task<List<GameSessionReportDto>> GetSessionsAsync()
    {
        var (ok, json, _) = await SendCommandAsync("sessions", 4000);
        if (!ok || string.IsNullOrWhiteSpace(json)) return new();
        try
        {
            using var doc = JsonDocument.Parse(json);
            if (doc.RootElement.TryGetProperty("sessions", out var s))
                return JsonSerializer.Deserialize<List<GameSessionReportDto>>(s.GetRawText(), JsonOpts) ?? new();
        }
        catch { }
        return new();
    }

    public static async Task<bool> ReloadAsync() => (await SendCommandAsync("reload", 2000)).Ok;

    /// <summary>
    /// The outcome of a pipe command as the daemon reported it: a pipe failure, or the reply's "ok" field
    /// (a reply without one counts as success) with its "message" or "error" text. A successful round trip
    /// alone is not success: hardware helpers answer ok:false when the change did not happen.
    /// </summary>
    public static (bool Ok, string Message) ReadReply(bool pipeOk, string json, string pipeError)
    {
        if (!pipeOk) return (false, string.IsNullOrWhiteSpace(pipeError) ? "The daemon is not reachable." : pipeError);
        if (string.IsNullOrWhiteSpace(json)) return (false, "The daemon sent an empty reply.");
        try
        {
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return (true, json);
            bool ok = !root.TryGetProperty("ok", out var op) || op.ValueKind != JsonValueKind.False;
            string msg = "";
            if (root.TryGetProperty("message", out var mp) && mp.ValueKind == JsonValueKind.String) msg = mp.GetString() ?? "";
            if (string.IsNullOrWhiteSpace(msg) && root.TryGetProperty("error", out var ep))
                msg = ep.ValueKind == JsonValueKind.String ? ep.GetString() ?? "" : ep.GetRawText();
            if (!ok && string.IsNullOrWhiteSpace(msg)) msg = "the daemon reported a failure without details";
            return (ok, msg);
        }
        catch (JsonException) { return (true, json); }
    }

    public static async Task<(bool Ok, string Message)> TriggerAsync(string action)
    {
        var (ok, json, err) = await SendCommandAsync(action, 12000);
        if (!ok) return (false, err);
        try
        {
            using var doc = JsonDocument.Parse(json);
            var msg = doc.RootElement.TryGetProperty("message", out var mp) ? mp.GetString() ?? "" : json;
            var resOk = !doc.RootElement.TryGetProperty("ok", out var op) || op.GetBoolean();
            return (resOk, msg);
        }
        catch { return (true, json); }
    }

    public const string DaemonTaskName = @"\LegionGamingModeWatcher";

    /// <summary>Ends and re-runs the daemon's scheduled task. Ok only when schtasks accepted the /Run; the
    /// caller still has to confirm that a new daemon answers on the pipe.</summary>
    public static (bool Ok, string Message) RestartDaemonTask()
    {
        var task = $"\"{DaemonTaskName}\"";
        var (qCode, qOut) = RunHidden("schtasks.exe", $"/Query /TN {task}");
        if (qCode < 0) return (false, $"schtasks.exe could not be run: {qOut}");
        if (qCode != 0)
            return (false, $"Scheduled task {DaemonTaskName} is not registered. Run scripts\\install.ps1 from an elevated PowerShell.");
        var (eCode, eOut) = RunHidden("schtasks.exe", $"/End /TN {task}");
        Thread.Sleep(400);
        var (rCode, rOut) = RunHidden("schtasks.exe", $"/Run /TN {task}");
        if (rCode != 0)
        {
            var endNote = eCode != 0 && !string.IsNullOrWhiteSpace(eOut) ? $" (/End: {eOut})" : "";
            return (false, $"schtasks /Run failed (exit {rCode}): {rOut}{endNote}");
        }
        return (true, eCode != 0 && !string.IsNullOrWhiteSpace(eOut) ? $"/End reported: {eOut}" : "");
    }

    public static string TailLog(int maxLines = 120)
    {
        try
        {
            var path = GamingModeConfig.LogPath;
            if (!File.Exists(path)) return "(No watcher.log entries yet)";
            var lines = File.ReadAllLines(path);
            return lines.Length <= maxLines ? string.Join(Environment.NewLine, lines) : string.Join(Environment.NewLine, lines.Skip(lines.Length - maxLines));
        }
        catch (Exception ex) { return $"Could not read log: {ex.Message}"; }
    }

    /// <summary>Where the brief says the config lives: a profile-relative path, so no account name is sent.</summary>
    private const string BriefConfigPath = @"%USERPROFILE%\.config\gaming-mode\config.json";

    /// <summary>
    /// Builds the AI Coach brief (hardware readings, the selected session's statistics, live sensors) and saves
    /// it to latest_ai_brief.md. The brief goes to a cloud model, so it carries no computer name, account name
    /// or absolute profile path; the UI asks for consent before sending it (see MainWindow.ConfirmAiCoachSend).
    /// </summary>
    public static string BuildAntigravityBrief(GamingModeConfig cfg, TelemetrySnapshotDto? live, GameSessionReportDto? session)
    {
        var sb = new StringBuilder();
        sb.AppendLine("# Game Mode Extreme v3 — Hardware & Session Telemetry Brief");
        sb.AppendLine($"- **Generated:** {DateTime.Now:yyyy-MM-dd HH:mm:ss}");
        sb.AppendLine("- **OS:** Windows 11");
        sb.AppendLine($"- **Config Path:** `{BriefConfigPath}` (reload daemon via `gaming-mode reload`)");
        sb.AppendLine();

        if (session?.Summary != null)
        {
            var s = session.Summary;
            sb.AppendLine($"## Recorded Session: {session.GameName}");
            sb.AppendLine($"- **Profile Used:** `{session.ProfileUsed}` (`{session.ProfileKey}`) | **Duration:** {s.DurationSec / 60.0:F1} min");
            sb.AppendLine($"- **Resources Reclaimed on Launch:** +{session.RamFreedMb / 1024.0:F2} GB RAM · +{session.VramFreedMb / 1024.0:F2} GB VRAM");
            if (s.HasFps)
            {
                string fgTxt = s.DlssFgDetected ? " · **DLSS Frame Gen Detected**" : "";
                string dispTxt = s.AvgDisplayedFps > 0 ? $" · Displayed **{s.AvgDisplayedFps:F1} FPS**" : "";
                sb.AppendLine($"- **Frame Rate (PresentMon ETW · `{s.TrackedExe}` / {s.PresentRuntime} · {s.TotalFrames:N0} frames):** Avg **{s.AvgFps:F1} FPS**{dispTxt} · 1% Low **{s.Fps1Low:F1} FPS** · 0.1% Low **{s.Fps01Low:F1} FPS** · Range {s.MinFps:F0}–{s.MaxFps:F0} FPS{fgTxt}");
                sb.AppendLine($"- **Frame Pacing & Stutters:** Avg {s.AvgFrametimeMs:F2} ms · Median {s.MedianFrametimeMs:F2} ms · P95 {s.P95FrametimeMs:F2} ms · P99 {s.P99FrametimeMs:F2} ms · P99.9 {s.P999FrametimeMs:F2} ms · Stutters **{s.StutterCount}** ({s.PctStutterFrames:F2}%) · Anim Error {s.AvgAnimErrorMs:F2} ms avg (P95 {s.P95AnimErrorMs:F2} ms)");
                string latExtra = "";
                if (s.AvgPcLatencyMs > 0) latExtra += $" · Reflex PC Latency {s.AvgPcLatencyMs:F1} ms";
                if (s.AvgClickToPhotonMs > 0) latExtra += $" · Click-to-Photon {s.AvgClickToPhotonMs:F1} ms";
                sb.AppendLine($"- **Pipeline & Latency:** GPU Busy **{s.AvgGpuBusyMs:F2} ms ({s.GpuBusyPct:F1}%)** · CPU Busy **{s.AvgCpuBusyMs:F2} ms ({s.CpuBusyPct:F1}%)** · Display Latency {s.AvgDisplayLatencyMs:F1} ms (P95 {s.P95DisplayLatencyMs:F1} ms) · Render Present {s.AvgRenderLatencyMs:F1} ms{latExtra}");
                sb.AppendLine($"- **Presentation Mode:** `{s.DominantPresentMode}` · Independent Flip **{s.PctIndependentFlip:F1}%** · Tearing/VRR **{s.PctTearingAllowed:F0}%** · SyncInterval `{s.SyncIntervalMode}` · Dropped **{s.DroppedFrames}** ({s.PctDroppedFrames:F2}%)");
            }
            string activeCore = s.ActiveGpuCoreMhz > 0 ? $" (Active {s.ActiveGpuCoreMhz:F0} MHz)" : "";
            string activePwr = s.ActiveGpuPowerW > 0 ? $" (Active {s.ActiveGpuPowerW:F1}W)" : "";
            string plTxt = s.MinEnforcedPowerLimitW > 0 ? $" · Enforced TGP {s.MinEnforcedPowerLimitW:F0}W" : "";
            string effTxt = s.TotalGpuWh > 0 ? $" · Energy {s.TotalGpuWh:F1} Wh{(s.FpsPerWatt > 0 ? $" ({s.FpsPerWatt:F2} FPS/W)" : "")}" : "";
            string pcieTxt = !string.IsNullOrEmpty(s.PcieLink) ? $" · PCIe {s.PcieLink}" : "";
            sb.AppendLine($"- **GPU (RTX 5090):** Avg {s.AvgGpuCoreMhz:F0} MHz{activeCore} / Peak {s.MaxGpuCoreMhz:F0} MHz · VRAM {s.AvgGpuMemMhz:F0} MHz (Peak {s.PeakVramGb:F1}/24 GB, MemCtrl {s.AvgGpuMemUtilPct:F0}%, P0 {s.PctP0State:F0}%) · Power {s.AvgGpuPowerW:F1}W{activePwr} / {s.MaxGpuPowerW:F1}W pk{plTxt}{effTxt} · Temp {s.AvgGpuTempC:F1}°C avg / {s.MaxGpuTempC:F0}°C pk (P95 {s.P95GpuTempC:F0}°C) · Util {s.AvgGpuUtilPct:F1}%{pcieTxt}");
            string fan3Txt = s.MaxFan3Rpm > 0 ? $" / {s.MaxFan3Rpm}" : "";
            string icTxt = s.MaxIcTempC > 0 ? $" · Chassis/IC {s.MaxIcTempC:F0}°C" : "";
            sb.AppendLine($"- **CPU (275HX) & Cooling:** Temp {s.AvgCpuTempC:F1}°C avg / {s.MaxCpuTempC:F0}°C pk{icTxt} · Total {s.AvgCpuUtilPct:F1}% · P-Cores {s.AvgPCorePct:F1}% avg (Peak Core **{s.MaxPCorePct:F0}%**) · E-Cores {s.AvgECorePct:F1}% · Kernel DPC/ISR {s.AvgDpcIsrPct:F2}% avg ({s.MaxDpcIsrPct:F2}% pk) · Fans Max {s.MaxFan1Rpm} / {s.MaxFan2Rpm}{fan3Txt} RPM · Peak RAM {s.PeakRamGb:F1}/64 GB");
            sb.AppendLine($"- **Throttle & Driver Health:** Power-Capped (175W) = **{s.PctPowerCapped:F1}%** (Active {s.ActivePctPowerCapped:F1}%) · Thermal = **{s.PctThermalThrottled:F1}%** · HW Slowdown = **{s.PctHwSlowdown:F1}%** · `nvlddmkm` Errors = **{s.NvlddmkmErrors}** · TDR Resets = **{s.TdrResets}** · WHEA = **{s.WheaErrors}**");
            if (session.Diagnosis != null)
            {
                sb.AppendLine($"- **Local Diagnosis:** **{session.Diagnosis.PrimaryBottleneck}**");
                foreach (var r in session.Diagnosis.Recommendations) sb.AppendLine($"  - {r}");
            }
            sb.AppendLine();
        }

        if (live?.Nvml?.Ok == true)
        {
            sb.AppendLine("## Current Live Hardware Snapshot");
            sb.AppendLine($"- **Power Mode:** `{live.PowerMode}` | **GPU:** {live.Nvml.GpuTempC}°C · {live.Nvml.GpuPowerW:F1}W / {live.Nvml.EnforcedPowerLimitW:F0}W TGP · Core {live.Nvml.GpuCoreMhz} MHz · VRAM {live.Nvml.GpuMemMhz} MHz ({live.Nvml.VramUsedMb / 1024.0:F1}/24 GB, MemCtrl {live.Nvml.GpuMemUtilPct}%, P{live.Nvml.Pstate}, PCIe Gen {live.Nvml.PcieGen} x{live.Nvml.PcieWidth})");
            if (live.Wmi?.Ok == true)
            {
                string f3 = live.Wmi.Fan3Rpm > 0 ? $"/{live.Wmi.Fan3Rpm}" : "";
                string pCore = live.CpuDetailed != null ? $" (P-Cores {live.CpuDetailed.PAvgPct:F0}% / Pk {live.CpuDetailed.PMaxPct:F0}%, E-Cores {live.CpuDetailed.EAvgPct:F0}%, DPC {live.CpuDetailed.DpcIsrPct:F2}%)" : "";
                sb.AppendLine($"- **CPU & EC:** {live.Wmi.CpuTemp}°C ({live.CpuUtilPct:F1}%){pCore} · IC {live.Wmi.IcTemp}°C · Fans {live.Wmi.Fan1Rpm}/{live.Wmi.Fan2Rpm}{f3} RPM · Custom Limits PL2={live.Wmi.CpuPl2}W / PL1={live.Wmi.CpuPl1}W / CrossLoad={live.Wmi.CpuCross}W");
            }
            if (live.GpuOc?.Ok == true)
                sb.AppendLine($"- **GPU OC:** Driver P0 Delta = {live.GpuOc.CoreMhz:+#;-#;0} / {live.GpuOc.MemMhz:+#;-#;0} MHz{(live.GpuOc.VoltCapMv > 0 ? $" @ {live.GpuOc.VoltCapMv} mV (max {live.GpuOc.VfMaxMhz} MHz)" : "")} | LLT gpu_oc.json = {(live.GpuOc.LltGpuOcEnabled ? $"+{live.GpuOc.LltCoreMhz}/+{live.GpuOc.LltMemMhz} MHz @ {live.GpuOc.LltVoltCapMv} mV" : "Disabled")}");
            sb.AppendLine();
        }

        sb.AppendLine("## Request for Antigravity / Gemini Performance Coach");
        sb.AppendLine($"Analyze this hardware & session telemetry and recommend concrete, safe, zero-snake-oil optimizations (GPU Core/VRAM OC vs voltage cap, CPU PL1/PL2/Cross-Loading limits, fan profile, in-game DLSS/Reflex/frame-cap settings, and a tailored per-game profile in `{BriefConfigPath}`). Propose changes for the user to approve, then apply approved ones only through the Game Mode Extreme MCP tools (gme_profiles / gme_oc_profile), which enforce the OC opt-in, confirm=true and the hardware limits; never edit config.json directly.");

        var text = sb.ToString();
        try
        {
            Directory.CreateDirectory(GamingModeConfig.StateDir);
            File.WriteAllText(GamingModeConfig.BriefPath, text);
        }
        catch { }
        return text;
    }

    /// <summary>Asks the agy CLI to analyse the brief at <paramref name="briefPath"/> (written by BuildAntigravityBrief).</summary>
    public static async Task<(bool Ok, string Output)> RunAgyAnalysisAsync(string briefPath)
    {
        return await Task.Run(() =>
        {
            var agyExe = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "agy", "bin", "agy.exe");
            if (!File.Exists(agyExe))
                return (false, "agy.exe CLI not found. Use 'Copy Brief & Open Antigravity' instead.");
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = agyExe,
                    // Relative to the brief's folder, so the prompt sent to the model carries no account name.
                    WorkingDirectory = Path.GetDirectoryName(briefPath) ?? "",
                    Arguments = $"--prompt \"Read {Path.GetFileName(briefPath)} and return a concise, concrete hardware & per-game tuning recommendation for this PC (do not edit files yet, just give the exact bulleted plan with numbers).\"",
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    CreateNoWindow = true,
                };
                using var p = Process.Start(psi);
                if (p == null) return (false, "Failed to start agy.exe");
                // Drain both pipes concurrently: reading one to the end first can deadlock when the child fills
                // the other, and it would also keep the 60 s timeout below from ever taking effect.
                var stdoutTask = p.StandardOutput.ReadToEndAsync();
                var stderrTask = p.StandardError.ReadToEndAsync();
                if (!p.WaitForExit(60000))
                {
                    try { p.Kill(entireProcessTree: true); } catch { }
                    return (false, "agy.exe did not finish within 60 s and was stopped.");
                }
                if (!Task.WaitAll(new Task[] { stdoutTask, stderrTask }, 5000))
                    return (false, "agy.exe exited but its output could not be read.");
                string stdout = stdoutTask.Result;
                string stderr = stderrTask.Result;
                if (p.ExitCode == 0 && !string.IsNullOrWhiteSpace(stdout))
                    return (true, stdout.Trim());
                return (false, string.IsNullOrWhiteSpace(stderr) ? stdout : stderr.Trim());
            }
            catch (Exception ex) { return (false, ex.Message); }
        });
    }

    public static void OpenAntigravityApp()
    {
        var exe = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Antigravity", "Antigravity.exe");
        if (File.Exists(exe))
        {
            try { Process.Start(new ProcessStartInfo(exe) { UseShellExecute = true }); } catch { }
        }
    }

    public static Dictionary<string, bool> GetLiveAppPresence()
    {
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        try
        {
            foreach (var p in Process.GetProcesses())
            {
                try { names.Add(p.ProcessName); } catch { }
                finally { p.Dispose(); }
            }
        }
        catch { }

        return new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase)
        {
            ["beam"] = names.Contains("BeamWin"),
            ["warpkm"] = names.Contains("WarpKMWin"),
            ["keysight"] = names.Contains("KeySightWin"),
            ["desklux"] = names.Contains("DeskLuxWin"),
            ["pixelwin"] = names.Contains("PixelWin"),
            ["hex"] = names.Contains("hex"),
            ["antigravity"] = names.Contains("Antigravity"),
            ["chrome"] = names.Contains("chrome"),
            ["powertoys"] = names.Any(n => n.StartsWith("PowerToys", StringComparison.OrdinalIgnoreCase)),
            ["spacewin"] = names.Contains("spacewin-daemon") || names.Contains("spacewin"),
            ["raycast"] = names.Contains("Raycast"),
            ["1password"] = names.Contains("1Password"),
            ["beeper"] = names.Contains("Beeper"),
            ["apollo"] = names.Contains("sunshine") || names.Contains("sunshinesvc"),
            ["wsearch"] = names.Contains("SearchIndexer"),
            ["adb"] = names.Contains("adb"),
            ["crossdevice"] = names.Contains("CrossDeviceResume"),
        };
    }

    /// <summary>Runs a console tool without a window. Exit code and its first stderr (or stdout) line;
    /// -1 when it could not start, -2 when it did not finish within 5 s (it is then stopped).</summary>
    private static (int ExitCode, string Output) RunHidden(string file, string args)
    {
        try
        {
            using var p = Process.Start(new ProcessStartInfo
            {
                FileName = file, Arguments = args, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
            });
            if (p == null) return (-1, $"{file} did not start");
            var stdoutTask = p.StandardOutput.ReadToEndAsync();
            var stderrTask = p.StandardError.ReadToEndAsync();
            if (!p.WaitForExit(5000))
            {
                try { p.Kill(entireProcessTree: true); } catch { }
                return (-2, $"{file} did not finish within 5 s");
            }
            Task.WaitAll(new Task[] { stdoutTask, stderrTask }, 2000);
            string text = stderrTask.IsCompletedSuccessfully && !string.IsNullOrWhiteSpace(stderrTask.Result) ? stderrTask.Result
                : stdoutTask.IsCompletedSuccessfully ? stdoutTask.Result : "";
            var first = text.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).FirstOrDefault() ?? "";
            return (p.ExitCode, first);
        }
        catch (Exception ex) { return (-1, ex.Message); }
    }

    // Native In-Process CoreAudio Enumeration & Switch
    private const uint DEVICE_STATE_ACTIVE = 0x00000001;
    private const uint STGM_READ = 0x00000000;
    private static readonly Guid CLSID_MMDeviceEnumerator = new("BCDE0395-E52F-467C-8E3D-C4579291692E");
    private static readonly Guid CLSID_PolicyConfigClient = new("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9");
    private static readonly PropertyKey PKEY_Device_FriendlyName = new(new Guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14);

    public static LocalAudioInventory InspectAudioInProcess()
    {
        var renders = new List<AudioDeviceItem>();
        var captures = new List<AudioDeviceItem>();
        string defOutName = "Unknown", defOutId = "", defInName = "Unknown", defInId = "";
        try
        {
            var en = (IMMDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_MMDeviceEnumerator)!)!;
            try
            {
                if (en.GetDefaultAudioEndpoint(0, 0, out var dOut) == 0 && dOut != null) { dOut.GetId(out defOutId); defOutName = GetName(dOut); Marshal.ReleaseComObject(dOut); }
                if (en.GetDefaultAudioEndpoint(1, 0, out var dIn) == 0 && dIn != null) { dIn.GetId(out defInId); defInName = GetName(dIn); Marshal.ReleaseComObject(dIn); }
                renders = EnumFlow(en, 0);
                captures = EnumFlow(en, 1);
            }
            finally { Marshal.ReleaseComObject(en); }
        }
        catch { }
        return new LocalAudioInventory { DefaultRenderName = defOutName, DefaultRenderId = defOutId ?? "", DefaultCaptureName = defInName, DefaultCaptureId = defInId ?? "", ActiveRender = renders, ActiveCapture = captures };
    }

    public static bool SetDefaultEndpointAllRoles(string deviceId)
    {
        if (string.IsNullOrWhiteSpace(deviceId)) return false;
        try
        {
            var pol = (IPolicyConfig)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_PolicyConfigClient)!)!;
            try { return pol.SetDefaultEndpoint(deviceId, 0) == 0 && pol.SetDefaultEndpoint(deviceId, 1) == 0 && pol.SetDefaultEndpoint(deviceId, 2) == 0; }
            finally { Marshal.ReleaseComObject(pol); }
        }
        catch { return false; }
    }

    private static List<AudioDeviceItem> EnumFlow(IMMDeviceEnumerator en, int flow)
    {
        var list = new List<AudioDeviceItem>();
        if (en.EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, out var col) == 0 && col != null)
        {
            try
            {
                col.GetCount(out var cnt);
                for (uint i = 0; i < cnt; i++)
                    if (col.Item(i, out var dev) == 0 && dev != null)
                    {
                        try { dev.GetId(out var id); var name = GetName(dev); if (!string.IsNullOrWhiteSpace(name)) list.Add(new AudioDeviceItem { Id = id ?? "", Name = name }); }
                        finally { Marshal.ReleaseComObject(dev); }
                    }
            }
            finally { Marshal.ReleaseComObject(col); }
        }
        return list;
    }

    private static string GetName(IMMDevice dev)
    {
        try
        {
            if (dev.OpenPropertyStore(STGM_READ, out var st) == 0 && st != null)
            {
                try
                {
                    var key = PKEY_Device_FriendlyName;
                    if (st.GetValue(ref key, out var pv) == 0)
                    {
                        try { if (pv.vt == 31 && pv.p != IntPtr.Zero) return Marshal.PtrToStringUni(pv.p) ?? ""; }
                        finally { PropVariantClear(ref pv); }
                    }
                }
                finally { Marshal.ReleaseComObject(st); }
            }
        }
        catch { }
        return "";
    }

    [DllImport("ole32.dll")] private static extern int PropVariantClear(ref PropVariant pvar);
    [StructLayout(LayoutKind.Sequential)] private struct PropertyKey { public Guid fmtid; public uint pid; public PropertyKey(Guid g, uint p) { fmtid = g; pid = p; } }
    // Native PROPVARIANT is 24 bytes on x64 (16 on x86): GetValue copies and PropVariantClear zeroes all of it.
    [StructLayout(LayoutKind.Explicit, Size = 24)] private struct PropVariant { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; }
    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator { [PreserveSig] int EnumAudioEndpoints(int dataFlow, uint dwStateMask, out IMMDeviceCollection ppDevices); [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppEndpoint); }
    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceCollection { [PreserveSig] int GetCount(out uint pcDevices); [PreserveSig] int Item(uint nDevice, out IMMDevice ppDevice); }
    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice { [PreserveSig] int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface); [PreserveSig] int OpenPropertyStore(uint stgmAccess, out IPropertyStore ppProperties); [PreserveSig] int GetId([MarshalAs(UnmanagedType.LPWStr)] out string ppstrId); [PreserveSig] int GetState(out uint pdwState); }
    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore { [PreserveSig] int GetCount(out uint cProps); [PreserveSig] int GetAt(uint iProp, out PropertyKey pkey); [PreserveSig] int GetValue(ref PropertyKey key, out PropVariant pv); }
    [ComImport, Guid("F8679F50-850A-41CF-9C72-430F290290C8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPolicyConfig
    {
        [PreserveSig] int GetMixFormat(string pszDeviceName, IntPtr ppFormat);
        [PreserveSig] int GetDeviceFormat(string pszDeviceName, int bDefault, IntPtr ppFormat);
        [PreserveSig] int ResetDeviceFormat(string pszDeviceName);
        [PreserveSig] int SetDeviceFormat(string pszDeviceName, IntPtr pEndpointFormat, IntPtr mixFormat);
        [PreserveSig] int GetProcessingPeriod(string pszDeviceName, int bDefault, IntPtr pmftDefaultPeriod, IntPtr pmftMinimumPeriod);
        [PreserveSig] int SetProcessingPeriod(string pszDeviceName, IntPtr pmftPeriod);
        [PreserveSig] int GetShareMode(string pszDeviceName, IntPtr pMode);
        [PreserveSig] int SetShareMode(string pszDeviceName, IntPtr mode);
        [PreserveSig] int GetPropertyValue(string pszDeviceName, int bFxStore, IntPtr key, IntPtr pv);
        [PreserveSig] int SetPropertyValue(string pszDeviceName, int bFxStore, IntPtr key, IntPtr pv);
        [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int role);
        [PreserveSig] int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int bVisible);
    }
}
