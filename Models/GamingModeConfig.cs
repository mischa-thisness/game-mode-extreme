using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;
using Microsoft.Win32;

namespace GameModeExtremeWin.Models;

public sealed class GamingActionsConfig
{
    [JsonPropertyName("power_mode")] public string PowerMode { get; set; } = "extreme";
    [JsonPropertyName("restore_power_mode")] public bool RestorePowerMode { get; set; } = true;
    [JsonPropertyName("pause_tailscale_exit_node")] public bool PauseTailscaleExitNode { get; set; } = false;
    [JsonPropertyName("pause_hex")] public bool PauseHex { get; set; } = true;
    [JsonPropertyName("disable_internal_display")] public bool DisableInternalDisplay { get; set; } = true;
    [JsonPropertyName("stop_apollo")] public bool StopApollo { get; set; } = true;
    [JsonPropertyName("stop_warpkm")] public bool StopWarpKm { get; set; } = true;
    [JsonPropertyName("stop_keysight")] public bool StopKeySight { get; set; } = true;
    [JsonPropertyName("stop_desklux")] public bool StopDeskLux { get; set; } = true;
    [JsonPropertyName("stop_pixelwin")] public bool StopPixelWin { get; set; } = true;
    [JsonPropertyName("stop_beam")] public bool StopBeam { get; set; } = true;
    [JsonPropertyName("switch_audio_to_headphones")] public bool SwitchAudioToHeadphones { get; set; } = true;
    [JsonPropertyName("gaming_audio_output_match")] public string GamingAudioOutputMatch { get; set; } = "Headphones (Realtek(R) Audio)";
    [JsonPropertyName("gaming_audio_input_match")] public string GamingAudioInputMatch { get; set; } = "Microphone (Realtek(R) Audio)";
    [JsonPropertyName("stop_antigravity")] public bool StopAntigravity { get; set; } = true;
    [JsonPropertyName("stop_powertoys")] public bool StopPowerToys { get; set; } = true;
    [JsonPropertyName("stop_spacewin")] public bool StopSpaceWin { get; set; } = true;
    [JsonPropertyName("stop_raycast")] public bool StopRaycast { get; set; } = true;
    [JsonPropertyName("stop_1password")] public bool Stop1Password { get; set; } = true;
    [JsonPropertyName("stop_beeper")] public bool StopBeeper { get; set; } = true;
    [JsonPropertyName("stop_chrome")] public bool StopChrome { get; set; } = true;
    [JsonPropertyName("stop_wsearch")] public bool StopWSearch { get; set; } = true;
    [JsonPropertyName("stop_adb")] public bool StopAdb { get; set; } = true;
    [JsonPropertyName("stop_cross_device")] public bool StopCrossDevice { get; set; } = true;
    [JsonPropertyName("restore_all_on_exit")] public bool RestoreAllOnExit { get; set; } = true;
}

public sealed class HardwareTuningConfig
{
    [JsonPropertyName("gpu_oc_enabled")] public bool GpuOcEnabled { get; set; } = false;
    [JsonPropertyName("gpu_core_offset_mhz")] public int GpuCoreOffsetMhz { get; set; } = 0;
    [JsonPropertyName("gpu_mem_offset_mhz")] public int GpuMemOffsetMhz { get; set; } = 0;
    [JsonPropertyName("gpu_volt_cap_mv")] public int GpuVoltCapMv { get; set; } = 950;
    [JsonPropertyName("lock_vram_p0")] public bool LockVramP0 { get; set; } = false;
    [JsonPropertyName("custom_power_limits_enabled")] public bool CustomPowerLimitsEnabled { get; set; } = false;
    [JsonPropertyName("cpu_pl2_watts")] public int CpuPl2Watts { get; set; } = 195;
    [JsonPropertyName("cpu_pl1_watts")] public int CpuPl1Watts { get; set; } = 150;
    [JsonPropertyName("cpu_cross_load_watts")] public int CpuCrossLoadWatts { get; set; } = 90;
    [JsonPropertyName("cpu_temp_limit_c")] public int CpuTempLimitC { get; set; } = 100;
    [JsonPropertyName("gpu_temp_limit_c")] public int GpuTempLimitC { get; set; } = 87;
    [JsonPropertyName("fan_full_speed")] public bool FanFullSpeed { get; set; } = false;
    [JsonPropertyName("lock_win_key")] public bool LockWinKey { get; set; } = false;
    [JsonPropertyName("lock_touchpad")] public bool LockTouchpad { get; set; } = false;
    [JsonPropertyName("purge_standby_ram")] public bool PurgeStandbyRam { get; set; } = true;
    [JsonPropertyName("boost_game_priority")] public bool BoostGamePriority { get; set; } = true;
    [JsonPropertyName("pin_launchers_to_ecores")] public bool PinLaunchersToECores { get; set; } = true;
}

public sealed class TelemetryConfig
{
    [JsonPropertyName("record_sessions")] public bool RecordSessions { get; set; } = true;
    [JsonPropertyName("record_fps_etw")] public bool RecordFpsEtw { get; set; } = true;
    [JsonPropertyName("sample_interval_sec")] public double SampleIntervalSec { get; set; } = 1.0;
    [JsonPropertyName("max_saved_sessions")] public int MaxSavedSessions { get; set; } = 40;
    /// <summary>Saved session reports older than this many days are deleted; 0 keeps them (count limit only).</summary>
    [JsonPropertyName("session_retention_days")] public double SessionRetentionDays { get; set; } = 0;
}

public sealed class AutoClassifyConfig
{
    [JsonPropertyName("enabled")] public bool Enabled { get; set; } = true;
    [JsonPropertyName("fetch_steam_metadata")] public bool FetchSteamMetadata { get; set; } = true;
    [JsonPropertyName("telemetry_auto_promote")] public bool TelemetryAutoPromote { get; set; } = true;
    [JsonPropertyName("notify_on_change")] public bool NotifyOnChange { get; set; } = true;
    [JsonPropertyName("light_max_gb")] public double LightMaxGb { get; set; } = 4.0;
    [JsonPropertyName("heavy_min_gb")] public double HeavyMinGb { get; set; } = 10.0;
    [JsonPropertyName("telemetry_min_active_sec")] public double TelemetryMinActiveSec { get; set; } = 45.0;
    [JsonPropertyName("telemetry_heavy_gpu_w")] public double TelemetryHeavyGpuW { get; set; } = 95.0;
    [JsonPropertyName("telemetry_heavy_gpu_util")] public double TelemetryHeavyGpuUtil { get; set; } = 70.0;
    [JsonPropertyName("telemetry_heavy_vram_gb")] public double TelemetryHeavyVramGb { get; set; } = 6.0;
    [JsonPropertyName("telemetry_cpu_sim_pcore_peak")] public double TelemetryCpuSimPCorePeak { get; set; } = 85.0;
    [JsonPropertyName("telemetry_light_max_gpu_w")] public double TelemetryLightMaxGpuW { get; set; } = 50.0;
    [JsonPropertyName("telemetry_light_max_gpu_util")] public double TelemetryLightMaxGpuUtil { get; set; } = 40.0;
    [JsonPropertyName("telemetry_light_max_vram_gb")] public double TelemetryLightMaxVramGb { get; set; } = 4.0;
}

public sealed class AgentConfig
{
    [JsonPropertyName("agent_mcp_enabled")] public bool AgentMcpEnabled { get; set; } = true;
    [JsonPropertyName("agent_mcp_host")] public string AgentMcpHost { get; set; } = "127.0.0.1";
    [JsonPropertyName("agent_mcp_port")] public int AgentMcpPort { get; set; } = 18440;
    [JsonPropertyName("agent_remote_token")] public string AgentRemoteToken { get; set; } = "";
    [JsonPropertyName("agent_allow_oc")] public bool AgentAllowOc { get; set; } = false;
}

public sealed class PerGameProfile
{
    [JsonPropertyName("enabled")] public bool Enabled { get; set; } = true;
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("label")] public string Label { get; set; } = "Custom";
    [JsonPropertyName("multitask_mode")] public bool MultitaskMode { get; set; } = false;
    [JsonPropertyName("skip_lockdown")] public bool SkipLockdown { get; set; } = false;
    [JsonPropertyName("auto_classified")] public bool AutoClassified { get; set; } = false;
    [JsonPropertyName("auto_layer")] public int AutoLayer { get; set; } = 0;
    [JsonPropertyName("auto_reason")] public string AutoReason { get; set; } = "";
    [JsonPropertyName("actions")] public Dictionary<string, object?> Actions { get; set; } = new();
    [JsonPropertyName("tuning")] public Dictionary<string, object?> Tuning { get; set; } = new();
}

public sealed class GamingModeConfig
{
    [JsonPropertyName("version")] public int Version { get; set; } = 3;
    [JsonPropertyName("mode")] public string Mode { get; set; } = "game_only_lockdown";
    [JsonPropertyName("enabled")] public bool Enabled { get; set; } = true;
    [JsonPropertyName("poll_interval_sec")] public double PollIntervalSec { get; set; } = 2.0;
    [JsonPropertyName("game_start_confirm_sec")] public double GameStartConfirmSec { get; set; } = 2.0;
    [JsonPropertyName("game_exit_debounce_sec")] public double GameExitDebounceSec { get; set; } = 15.0;
    [JsonPropertyName("game_path_roots")] public List<string> GamePathRoots { get; set; } = new()
    {
        @"d:\games\", @"\steamapps\common\", @"\epic games\", @"\xboxgames\",
        @"\gog galaxy\games\", @"\ubisoft game launcher\games\", @"\ea games\",
    };
    [JsonPropertyName("ignore_game_path_substrings")] public List<string> IgnoreGamePathSubstrings { get; set; } = new()
    {
        @"\steamworks shared\", @"\steam controller configs\", @"\_commonredist\",
        @"\directx\", @"\vcredist\", @"\epic games\launcher\", @"\ubisoft game launcher\cache\",
    };
    [JsonPropertyName("ignore_game_exes")] public List<string> IgnoreGameExes { get; set; } = new()
    {
        "steam.exe", "steamwebhelper.exe", "steamservice.exe", "steamerrorreporter.exe",
        "steamerrorreporter64.exe", "gameoverlayui.exe", "gameoverlayui64.exe", "streaming_client.exe",
        "write_minidump.exe", "epicgameslauncher.exe", "epicwebhelper.exe", "crashreportclient.exe",
        "crashpad_handler.exe", "unitycrashhandler64.exe", "unitycrashhandler32.exe", "unrealcefsubprocess.exe",
        "easyanticheat_eos_setup.exe", "easyanticheat_setup.exe", "vcredist_x64.exe", "vcredist_x86.exe",
        "vc_redist.x64.exe", "vc_redist.x86.exe", "dxsetup.exe", "ueprereqsetup_x64.exe",
        "setup.exe", "unins000.exe", "installscript.exe", "systeminfosetupassistant.exe"
    };
    [JsonPropertyName("ignore_steam_appids")] public List<int> IgnoreSteamAppIds { get; set; } = new()
    {
        228980, 431960, 1070560, 1391110, 1493710, 1628350
    };
    [JsonPropertyName("extra_game_exes")] public List<string> ExtraGameExes { get; set; } = new();
    [JsonPropertyName("actions")] public GamingActionsConfig Actions { get; set; } = new();
    [JsonPropertyName("tuning")] public HardwareTuningConfig Tuning { get; set; } = new();
    [JsonPropertyName("telemetry")] public TelemetryConfig Telemetry { get; set; } = new();
    [JsonPropertyName("auto_classify")] public AutoClassifyConfig AutoClassify { get; set; } = new();
    [JsonPropertyName("agent")] public AgentConfig Agent { get; set; } = new();
    [JsonPropertyName("profiles")] public Dictionary<string, PerGameProfile> Profiles { get; set; } = new();

    public static string ConfigDir => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config", "gaming-mode");
    public static string ConfigPath => Path.Combine(ConfigDir, "config.json");
    public static string StateDir => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".local", "state", "gaming-mode");
    public static string LogPath => Path.Combine(StateDir, "watcher.log");
    public static string SessionsDir => Path.Combine(StateDir, "sessions");
    public static string BriefPath => Path.Combine(StateDir, "latest_ai_brief.md");

    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        WriteIndented = true,
        PropertyNameCaseInsensitive = true,
    };

    /// <summary>The config on disk (defaults when the file does not exist yet). On a read or parse error this
    /// returns defaults for display only: every save goes through <see cref="SaveChanges"/>, which refuses to
    /// overwrite a file it cannot parse, so those defaults never replace the user's file.</summary>
    public static GamingModeConfig Load() => TryLoad(out var cfg, out _) ? cfg : new GamingModeConfig();

    public static bool TryLoad(out GamingModeConfig cfg, out string? error)
    {
        error = null;
        try
        {
            if (File.Exists(ConfigPath))
            {
                var parsed = JsonSerializer.Deserialize<GamingModeConfig>(File.ReadAllText(ConfigPath), JsonOpts);
                if (parsed == null) throw new JsonException("config.json is empty or null");
                cfg = Normalize(parsed);
                return true;
            }
            cfg = new GamingModeConfig();
            return true;
        }
        catch (Exception ex)
        {
            error = ex.Message;
            cfg = new GamingModeConfig();
            return false;
        }
    }

    private static GamingModeConfig Normalize(GamingModeConfig cfg)
    {
        cfg.Version = 3;
        cfg.Actions ??= new GamingActionsConfig();
        cfg.Tuning ??= new HardwareTuningConfig();
        cfg.Telemetry ??= new TelemetryConfig();
        cfg.AutoClassify ??= new AutoClassifyConfig();
        cfg.Agent ??= new AgentConfig();
        cfg.Profiles ??= new Dictionary<string, PerGameProfile>();
        cfg.GamePathRoots ??= new List<string>();
        cfg.IgnoreGamePathSubstrings ??= new List<string>();
        cfg.IgnoreGameExes ??= new List<string>();
        cfg.IgnoreSteamAppIds ??= new List<int>();
        cfg.ExtraGameExes ??= new List<string>();
        return cfg;
    }

    public JsonObject ToJsonObject() => (JsonObject)JsonSerializer.SerializeToNode(this, JsonOpts)!;

    public GamingModeConfig Clone() =>
        Normalize(JsonSerializer.Deserialize<GamingModeConfig>(JsonSerializer.Serialize(this, JsonOpts), JsonOpts)!);

    /// <summary>Last-write stamp of config.json (null when missing), to notice edits made by other writers.</summary>
    public static (DateTime WriteUtc, long Length)? FileStamp() => ConfigPatch.Stamp(ConfigPath);

    /// <summary>
    /// Saves only what differs between <paramref name="baseline"/> (the config as it was loaded) and
    /// <paramref name="edited"/>, merged into config.json as it is on disk now, and returns the merged result.
    /// Profiles, policies and switches changed meanwhile by the daemon, agents or a hand edit are kept.
    /// Throws <see cref="ConfigFileUnreadableException"/> (file left untouched) when config.json cannot be parsed.
    /// </summary>
    public static GamingModeConfig SaveChanges(GamingModeConfig baseline, GamingModeConfig edited) =>
        SaveEdits(ConfigPatch.Diff(baseline.ToJsonObject(), edited.ToJsonObject()));

    public static GamingModeConfig SaveEdits(IReadOnlyCollection<ConfigEdit> edits)
    {
        var doc = ConfigPatch.PatchFile(ConfigPath, edits, () => new GamingModeConfig().ToJsonObject());
        return Normalize(doc.Deserialize<GamingModeConfig>(JsonOpts) ?? new GamingModeConfig());
    }

    public static bool IsWindowsBuiltInGameModeOn()
    {
        try
        {
            using var k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\GameBar");
            if (k == null) return true;
            var val = k.GetValue("AutoGameModeEnabled");
            if (val == null) return true;
            return Convert.ToInt32(val) != 0;
        }
        catch { return true; }
    }
}
