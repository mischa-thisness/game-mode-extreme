using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Threading;
using GameModeExtremeWin.Models;
using GameModeExtremeWin.Services;
using CheckBox = System.Windows.Controls.CheckBox;
using Clipboard = System.Windows.Clipboard;
using MessageBox = System.Windows.MessageBox;
using Path = System.IO.Path;

namespace GameModeExtremeWin.UI;

public partial class MainWindow : Window
{
    private const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;
    private const int DWMWA_CAPTION_COLOR = 35;
    private const int DWMWA_SYSTEMBACKDROP_TYPE = 38;
    private const int DWMSBT_MAINWINDOW = 2;

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    private readonly bool _previewMode;
    private GamingModeConfig _cfg;
    // The config as last read from disk; _cfg minus _cfgBase is what code-behind changed directly (presets,
    // profiles, lists). _cfgBound is what the controls showed when last bound; controls minus _cfgBound is
    // what the user changed. Only those differences are saved (field patch), never the whole snapshot.
    private GamingModeConfig _cfgBase = new();
    private GamingModeConfig _cfgBound = new();
    private (DateTime WriteUtc, long Length)? _cfgStamp;
    // Set while config.json cannot be parsed: the window then shows defaults and saves nothing until the file is fixed.
    private string? _cfgLoadError;
    private bool _suppressSave;
    // Lowest stop of the VF voltage cap slider, shown as "Off" and saved as 0 (no cap); real caps are 750..1050 mV.
    private const int VoltCapOff = 725;
    private bool _suppressProfUi;
    private int _activeNav;
    private readonly DispatcherTimer _pollTimer;
    private bool _pollBusy;
    private readonly Dictionary<string, (CheckBox Toggle, TextBlock LiveBadge, Border LivePill)> _appRows = new();
    private LocalAudioInventory _audioInv = new();
    private TelemetrySnapshotDto? _lastTelemetry;
    private List<InstalledGameDto> _installedGames = new();
    private List<GameSessionReportDto> _sessions = new();
    private GameSessionReportDto? _selectedSession;

    public MainWindow(bool previewMode = false)
    {
        _previewMode = previewMode;
        InitializeComponent();
        if (!GamingModeConfig.TryLoad(out _cfg, out var loadError)) _cfgLoadError = loadError ?? "unknown error";
        _cfgBase = _cfg.Clone();
        _cfgStamp = GamingModeConfig.FileStamp();
        BuildAppToggleCards();
        BindConfigToUi();
        if (_cfgLoadError != null) ShowConfigLoadError();
        SelectNavIndex(0);
        Activated += (_, _) => ReloadConfigIfChangedOnDisk();

        _pollTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(3) };
        _pollTimer.Tick += async (_, _) =>
        {
            // A slow reply must not let the next tick start a second, overlapping round of pipe calls.
            if (_pollBusy) return;
            _pollBusy = true;
            try
            {
                await RefreshLiveStateAsync(includeDryRun: false);
                if (_activeNav == 0 || _activeNav == 1 || _activeNav == 5)
                    await RefreshTelemetryAsync();
                if (_activeNav == 5)
                    await RefreshSessionsAsync();
            }
            finally { _pollBusy = false; }
        };
    }

    private async void Window_Loaded(object sender, RoutedEventArgs e)
    {
        ApplyWin11MicaChrome();
        RefreshWindowsGameModeBanner();
        RefreshAudioDropdowns();
        await RefreshLiveStateAsync(includeDryRun: true);
        await RefreshTelemetryAsync();
        await RefreshInstalledGamesAsync();
        await RefreshSessionsAsync();
        TxtLog.Text = DaemonClient.TailLog();
        if (!_previewMode) _pollTimer.Start();
    }

    private void ApplyWin11MicaChrome()
    {
        try
        {
            var hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd == IntPtr.Zero) return;
            int dark = 1;
            DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ref dark, sizeof(int));
            int captionColor = 0x00261F1C;
            DwmSetWindowAttribute(hwnd, DWMWA_CAPTION_COLOR, ref captionColor, sizeof(int));
            int backdrop = DWMSBT_MAINWINDOW;
            DwmSetWindowAttribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ref backdrop, sizeof(int));
        }
        catch { }
    }

    public void SelectNavIndex(int idx)
    {
        _activeNav = idx;
        var pages = new FrameworkElement[] { Page0, Page1, Page2, Page3, Page4, Page5, Page6 };
        var inds = new FrameworkElement[] { NavInd0, NavInd1, NavInd2, NavInd3, NavInd4, NavInd5, NavInd6 };
        var btns = new System.Windows.Controls.Button[] { NavBtn0, NavBtn1, NavBtn2, NavBtn3, NavBtn4, NavBtn5, NavBtn6 };

        for (int i = 0; i < pages.Length; i++)
        {
            bool sel = i == idx;
            pages[i].Visibility = sel ? Visibility.Visible : Visibility.Collapsed;
            inds[i].Visibility = sel ? Visibility.Visible : Visibility.Collapsed;
            btns[i].Background = sel ? new SolidColorBrush(System.Windows.Media.Color.FromArgb(24, 255, 255, 255)) : System.Windows.Media.Brushes.Transparent;
            btns[i].Foreground = sel
                ? (System.Windows.Media.Brush)FindResource("TextPrimary")
                : (System.Windows.Media.Brush)FindResource("TextSecondary");
            btns[i].FontWeight = sel ? FontWeights.SemiBold : FontWeights.Normal;
        }

        if (idx == 5) DrawSparkline(_selectedSession);
        if (idx == 6) TxtLog.Text = DaemonClient.TailLog();
    }

    private void NavBtn_Click(object sender, RoutedEventArgs e)
    {
        if (sender is System.Windows.Controls.Button b && int.TryParse(b.Tag?.ToString(), out int idx))
            SelectNavIndex(idx);
    }

    // -----------------------------------------------------------------------
    // Dynamic Fluent Cards for Apps & Services
    // -----------------------------------------------------------------------

    private void BuildAppToggleCards()
    {
        AppsGroupTray.Children.Clear();
        AppsGroupDesktop.Children.Clear();
        AppsGroupServices.Children.Clear();
        _appRows.Clear();

        AddAppCard(AppsGroupTray, "beam", "\uE7F5", "BeamWin (Sonos Beam & BeamLink)", "Stops WASAPI mixer, UDP bridge & volume-key hook; headphone jack takes over.", () => _cfg.Actions.StopBeam, v => _cfg.Actions.StopBeam = v);
        AddAppCard(AppsGroupTray, "warpkm", "\uE977", "WarpKMWin (Cross-Machine KVM)", "Removes global low-level mouse/keyboard hooks & stops peer polling.", () => _cfg.Actions.StopWarpKm, v => _cfg.Actions.StopWarpKm = v);
        AddAppCard(AppsGroupTray, "keysight", "\uE765", "KeySightWin (Shortcut HUD & Trainer)", "Removes global keyboard hook & UI Automation overlay overhead.", () => _cfg.Actions.StopKeySight, v => _cfg.Actions.StopKeySight = v);
        AddAppCard(AppsGroupTray, "desklux", "\uE706", "DeskLuxWin (3-Display Brightness Sync)", "Stops WMI display watcher & GPU tray surface while single-screen gaming.", () => _cfg.Actions.StopDeskLux, v => _cfg.Actions.StopDeskLux = v);
        AddAppCard(AppsGroupTray, "pixelwin", "\uE8EA", "PixelWin (Pixel 10 Pro XL Tray Bridge)", "Pauses Pixel companion tray app and restores via \\PixelWin-Tray on exit.", () => _cfg.Actions.StopPixelWin, v => _cfg.Actions.StopPixelWin = v);
        AddAppCard(AppsGroupTray, "hex", "\uE720", "Hex Voice Dictation (~3 GB VRAM)", "Frees ~2.95 GB of RTX 5090 VRAM & CUDA context; resumes via \\Hex-Elevated.", () => _cfg.Actions.PauseHex, v => _cfg.Actions.PauseHex = v);

        AddAppCard(AppsGroupDesktop, "antigravity", "\uE99A", "Antigravity + MCP Fleet + PeerMesh", "Shuts down Antigravity.exe, child Node/Python MCP servers & PeerMesh (~4.5 GB RAM); restores silently to system tray.", () => _cfg.Actions.StopAntigravity, v => _cfg.Actions.StopAntigravity = v);
        AddAppCard(AppsGroupDesktop, "chrome", "\uE774", "Google Chrome (Graceful Session Save)", "Closes cleanly via Windows Restart Manager so all windows/tabs restore with --restore-last-session (~4+ GB RAM).", () => _cfg.Actions.StopChrome, v => _cfg.Actions.StopChrome = v);
        AddAppCard(AppsGroupDesktop, "powertoys", "\uE90F", "Microsoft PowerToys", "Stops Peek, QuickAccess, FancyZones & LightSwitch (frees 3 GPU contexts).", () => _cfg.Actions.StopPowerToys, v => _cfg.Actions.StopPowerToys = v);
        AddAppCard(AppsGroupDesktop, "spacewin", "\uE7F4", "SpaceWin (Virtual Workspaces Daemon)", "Stops spacewin-daemon cleanly and relaunches at Medium integrity on exit.", () => _cfg.Actions.StopSpaceWin, v => _cfg.Actions.StopSpaceWin = v);
        AddAppCard(AppsGroupDesktop, "raycast", "\uE721", "Raycast + Node Extension Host", "Frees ~490 MB RAM + GPU context; restores via login task on quit.", () => _cfg.Actions.StopRaycast, v => _cfg.Actions.StopRaycast = v);
        AddAppCard(AppsGroupDesktop, "1password", "\uE72E", "1Password Background App", "Frees ~450 MB RAM + GPU context; restores silently at Medium integrity.", () => _cfg.Actions.Stop1Password, v => _cfg.Actions.Stop1Password = v);
        AddAppCard(AppsGroupDesktop, "beeper", "\uE8BD", "Beeper Desktop (Electron)", "Frees ~990 MB RAM + Electron GPU & AudioService procs; restores on quit.", () => _cfg.Actions.StopBeeper, v => _cfg.Actions.StopBeeper = v);

        AddAppCard(AppsGroupServices, "apollo", "\uE7F8", "ApolloService (Remote Streaming Host)", "Stops sunshine.exe; automatically kept alive if streaming via Artemis/SudoVDA.", () => _cfg.Actions.StopApollo, v => _cfg.Actions.StopApollo = v);
        AddAppCard(AppsGroupServices, "wsearch", "\uE721", "Windows Search Indexing (WSearch)", "Pauses background SearchIndexer NVMe I/O during gameplay.", () => _cfg.Actions.StopWSearch, v => _cfg.Actions.StopWSearch = v);
        AddAppCard(AppsGroupServices, "adb", "\uE756", "Android Debug Bridge (adb.exe)", "Stops idle ADB daemon (auto-restarts on demand later).", () => _cfg.Actions.StopAdb, v => _cfg.Actions.StopAdb = v);
        AddAppCard(AppsGroupServices, "crossdevice", "\uE8EA", "Windows CrossDeviceResume", "Terminates idle background GPU process.", () => _cfg.Actions.StopCrossDevice, v => _cfg.Actions.StopCrossDevice = v);
    }

    private void AddAppCard(System.Windows.Controls.Panel parent, string key, string iconGlyph, string title, string subtitle, Func<bool> getter, Action<bool> setter)
    {
        var card = new Border
        {
            CornerRadius = new CornerRadius(8),
            Background = (System.Windows.Media.Brush)FindResource("CardBg"),
            BorderBrush = (System.Windows.Media.Brush)FindResource("CardBorder"),
            BorderThickness = new Thickness(1),
            Padding = new Thickness(16, 11, 16, 11),
            Margin = new Thickness(0, 0, 0, 6),
        };
        var grid = new Grid();
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var glyph = new TextBlock
        {
            FontFamily = new System.Windows.Media.FontFamily("Segoe Fluent Icons"),
            Text = iconGlyph,
            FontSize = 17,
            Foreground = (System.Windows.Media.Brush)FindResource("AccentBrush"),
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(0, 0, 14, 0),
            Width = 20,
            TextAlignment = TextAlignment.Center,
        };
        Grid.SetColumn(glyph, 0);
        grid.Children.Add(glyph);

        var textCol = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 12, 0) };
        textCol.Children.Add(new TextBlock { Text = title, FontSize = 13.5, FontWeight = FontWeights.SemiBold, Foreground = (System.Windows.Media.Brush)FindResource("TextPrimary") });
        textCol.Children.Add(new TextBlock { Text = subtitle, FontSize = 11.8, Foreground = (System.Windows.Media.Brush)FindResource("TextSecondary"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 1, 0, 0) });
        Grid.SetColumn(textCol, 1);
        grid.Children.Add(textCol);

        var pillText = new TextBlock { Text = "Stopped", FontSize = 11, FontWeight = FontWeights.SemiBold, Foreground = (System.Windows.Media.Brush)FindResource("TextMuted") };
        var pill = new Border
        {
            CornerRadius = new CornerRadius(9),
            Background = new SolidColorBrush(System.Windows.Media.Color.FromArgb(20, 255, 255, 255)),
            Padding = new Thickness(8, 2, 8, 2),
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(0, 0, 14, 0),
            Child = pillText,
        };
        Grid.SetColumn(pill, 2);
        grid.Children.Add(pill);

        var chk = new CheckBox { Style = (Style)FindResource("Win11Toggle"), IsChecked = getter() };
        chk.Checked += (_, _) => { if (!_suppressSave) { setter(true); _ = SaveAndSyncAsync(); } };
        chk.Unchecked += (_, _) => { if (!_suppressSave) { setter(false); _ = SaveAndSyncAsync(); } };
        Grid.SetColumn(chk, 3);
        grid.Children.Add(chk);

        card.Child = grid;
        parent.Children.Add(card);
        _appRows[key] = (chk, pillText, pill);
    }

    // -----------------------------------------------------------------------
    // Bind Config <-> UI
    // -----------------------------------------------------------------------

    private void BindConfigToUi()
    {
        _suppressSave = true;
        try
        {
            ChkMasterEnabledOverview.IsChecked = _cfg.Enabled;
            ChkDisableInternalDisplay.IsChecked = _cfg.Actions.DisableInternalDisplay;
            ChkSwitchAudioHeadphones.IsChecked = _cfg.Actions.SwitchAudioToHeadphones;
            ChkRestorePowerMode.IsChecked = _cfg.Actions.RestorePowerMode;
            ChkPauseTailscale.IsChecked = _cfg.Actions.PauseTailscaleExitNode;
            ChkRestoreAll.IsChecked = _cfg.Actions.RestoreAllOnExit;

            // Tuning
            ChkGpuOcEnabled.IsChecked = _cfg.Tuning.GpuOcEnabled;
            BindTuningSliders();
            // The hardware accepts a cap of 750..1050 mV or 0 (none); the slider's lowest stop means "Off".
            SldGpuVoltCap.Value = _cfg.Tuning.GpuVoltCapMv >= 750 ? Math.Clamp(_cfg.Tuning.GpuVoltCapMv, 750, 1050) : VoltCapOff;
            ChkCustomPowerLimits.IsChecked = _cfg.Tuning.CustomPowerLimitsEnabled;
            ChkFanFullSpeed.IsChecked = _cfg.Tuning.FanFullSpeed;
            ChkPurgeStandbyRam.IsChecked = _cfg.Tuning.PurgeStandbyRam;
            ChkBoostGamePriority.IsChecked = _cfg.Tuning.BoostGamePriority;
            ChkPinLaunchersECores.IsChecked = _cfg.Tuning.PinLaunchersToECores;
            ChkLockWinKey.IsChecked = _cfg.Tuning.LockWinKey;
            ChkLockTouchpad.IsChecked = _cfg.Tuning.LockTouchpad;
            ChkRecordSessions.IsChecked = _cfg.Telemetry.RecordSessions;
            ChkRecordFpsEtw.IsChecked = _cfg.Telemetry.RecordFpsEtw;
            ChkAutoClassifyEnabled.IsChecked = _cfg.AutoClassify.Enabled;
            ChkTelemetryPromote.IsChecked = _cfg.AutoClassify.TelemetryAutoPromote;
            ChkNotifyOnChange.IsChecked = _cfg.AutoClassify.NotifyOnChange;

            string pwr = _cfg.Actions.PowerMode ?? "extreme";
            foreach (ComboBoxItem item in CmbPowerMode.Items)
            {
                if (string.Equals(item.Tag?.ToString(), pwr, StringComparison.OrdinalIgnoreCase))
                {
                    CmbPowerMode.SelectedItem = item;
                    break;
                }
            }

            SetAppRow("beam", _cfg.Actions.StopBeam);
            SetAppRow("warpkm", _cfg.Actions.StopWarpKm);
            SetAppRow("keysight", _cfg.Actions.StopKeySight);
            SetAppRow("desklux", _cfg.Actions.StopDeskLux);
            SetAppRow("pixelwin", _cfg.Actions.StopPixelWin);
            SetAppRow("hex", _cfg.Actions.PauseHex);
            SetAppRow("antigravity", _cfg.Actions.StopAntigravity);
            SetAppRow("chrome", _cfg.Actions.StopChrome);
            SetAppRow("powertoys", _cfg.Actions.StopPowerToys);
            SetAppRow("spacewin", _cfg.Actions.StopSpaceWin);
            SetAppRow("raycast", _cfg.Actions.StopRaycast);
            SetAppRow("1password", _cfg.Actions.Stop1Password);
            SetAppRow("beeper", _cfg.Actions.StopBeeper);
            SetAppRow("apollo", _cfg.Actions.StopApollo);
            SetAppRow("wsearch", _cfg.Actions.StopWSearch);
            SetAppRow("adb", _cfg.Actions.StopAdb);
            SetAppRow("crossdevice", _cfg.Actions.StopCrossDevice);

            // Slider ranges match what the agent API accepts; a value set outside them (by hand) is shown in the
            // label and only written back when the user moves that slider.
            SldStartConfirm.Value = Math.Clamp(_cfg.GameStartConfirmSec, SldStartConfirm.Minimum, SldStartConfirm.Maximum);
            SldExitDebounce.Value = Math.Clamp(_cfg.GameExitDebounceSec, SldExitDebounce.Minimum, SldExitDebounce.Maximum);
            SldPollInterval.Value = Math.Clamp(_cfg.PollIntervalSec, SldPollInterval.Minimum, SldPollInterval.Maximum);
            UpdateSliderLabels();

            LstGameRoots.ItemsSource = null; LstGameRoots.ItemsSource = _cfg.GamePathRoots.ToList();
            LstExtraExes.ItemsSource = null; LstExtraExes.ItemsSource = _cfg.ExtraGameExes.ToList();
            LstIgnoreAppIds.ItemsSource = null; LstIgnoreAppIds.ItemsSource = _cfg.IgnoreSteamAppIds.Select(x => x.ToString()).ToList();
            CaptureBoundSnapshot();
        }
        finally { _suppressSave = false; }
    }

    /// <summary>Records what the controls show right now, so a later save writes only controls the user moved.</summary>
    private void CaptureBoundSnapshot()
    {
        var bound = _cfg.Clone();
        CopyControlsInto(bound);
        _cfgBound = bound;
    }

    /// <summary>Takes over a config just read from or written to disk and shows it.</summary>
    private void AdoptConfig(GamingModeConfig fresh)
    {
        _cfgLoadError = null;
        _cfg = fresh;
        _cfgBase = fresh.Clone();
        _cfgStamp = GamingModeConfig.FileStamp();
        SelectAudioMatches();
        BindConfigToUi();
    }

    /// <summary>Picks up changes the daemon, an agent or a text editor saved while this window was open.</summary>
    private void ReloadConfigIfChangedOnDisk()
    {
        if (_suppressSave || GamingModeConfig.FileStamp() == _cfgStamp) return;
        if (_cfgLoadError != null)
        {
            // The window showed defaults and saved nothing; take over the file as soon as it parses again.
            if (GamingModeConfig.TryLoad(out var fixedCfg, out var stillBroken))
            {
                _cfgLoadError = null;
                AdoptConfig(fixedCfg);
                FooterSyncDot.Fill = (System.Windows.Media.Brush)FindResource("GreenBrush");
                FooterSyncText.Text = "config.json loaded again; saving is back on";
            }
            else
            {
                _cfgStamp = GamingModeConfig.FileStamp();
                _cfgLoadError = stillBroken ?? "unknown error";
                ShowConfigLoadError();
            }
            return;
        }
        // Edits that could not be saved yet are not discarded.
        if (ConfigPatch.Diff(_cfgBase.ToJsonObject(), _cfg.ToJsonObject()).Count > 0) return;
        if (GamingModeConfig.TryLoad(out var fresh, out _)) AdoptConfig(fresh);
    }

    private void ShowConfigLoadError()
    {
        FooterSyncDot.Fill = (System.Windows.Media.Brush)FindResource("DangerBrush");
        FooterSyncText.Text = $"config.json cannot be read ({_cfgLoadError}). Showing defaults; nothing is saved until you fix the file.";
    }

    private void UpdateSliderLabels()
    {
        if (LblGpuCoreOc == null || LblGpuVoltCap == null || LblCpuPl2 == null || LblCpuPl1 == null || LblCpuCross == null ||
            LblCpuTempLim == null || LblGpuTempLim == null || LblStartConfirm == null ||
            LblExitDebounce == null || LblPollInterval == null) return;
        LblGpuCoreOc.Text = $"{(int)SldGpuCoreOc.Value:+#;-#;0} MHz";
        LblGpuMemOc.Text = $"{(int)SldGpuMemOc.Value:+#;-#;0} MHz";
        int vcap = (int)SldGpuVoltCap.Value;
        LblGpuVoltCap.Text = vcap <= VoltCapOff ? "Off" : $"{vcap} mV";
        LblCpuPl2.Text = $"{(int)SldCpuPl2.Value} W";
        LblCpuPl1.Text = $"{(int)SldCpuPl1.Value} W";
        LblCpuCross.Text = $"{(int)SldCpuCross.Value} W";
        LblCpuTempLim.Text = $"{(int)SldCpuTempLim.Value} °C";
        LblGpuTempLim.Text = $"{(int)SldGpuTempLim.Value} °C";
        LblStartConfirm.Text = SecondsLabel(SldStartConfirm, _cfg.GameStartConfirmSec);
        LblExitDebounce.Text = SecondsLabel(SldExitDebounce, _cfg.GameExitDebounceSec);
        LblPollInterval.Text = SecondsLabel(SldPollInterval, _cfg.PollIntervalSec);
    }

    /// <summary>The slider's value, or the configured value when it lies outside the slider's range and the
    /// slider still sits at the clamped position (the user has not moved it).</summary>
    private static string SecondsLabel(System.Windows.Controls.Slider s, double configured)
    {
        double shown = s.Value;
        if ((configured < s.Minimum || configured > s.Maximum) && shown == Math.Clamp(configured, s.Minimum, s.Maximum))
            shown = configured;
        return $"{shown:0.#}s";
    }

    private void SetAppRow(string key, bool val) { if (_appRows.TryGetValue(key, out var r)) r.Toggle.IsChecked = val; }

    private void RefreshAudioDropdowns()
    {
        _suppressSave = true;
        try
        {
            _audioInv = DaemonClient.InspectAudioInProcess();
            LblCurrentOutput.Text = $"Current default: {_audioInv.DefaultRenderName}";
            LblCurrentInput.Text = $"Current default: {_audioInv.DefaultCaptureName}";

            CmbAudioOutput.Items.Clear();
            foreach (var d in _audioInv.ActiveRender) CmbAudioOutput.Items.Add(d);
            CmbAudioInput.Items.Clear();
            foreach (var d in _audioInv.ActiveCapture) CmbAudioInput.Items.Add(d);
            SelectAudioMatches();
            CaptureBoundSnapshot();
        }
        finally { _suppressSave = false; }
    }

    /// <summary>Selects the configured gaming audio devices among the listed ones (adds a placeholder entry for a
    /// configured device that is not currently present).</summary>
    private void SelectAudioMatches()
    {
        bool prev = _suppressSave;
        _suppressSave = true;
        try
        {
            SelectAudioMatch(CmbAudioOutput, _cfg.Actions.GamingAudioOutputMatch);
            SelectAudioMatch(CmbAudioInput, _cfg.Actions.GamingAudioInputMatch);
        }
        finally { _suppressSave = prev; }
    }

    private static void SelectAudioMatch(System.Windows.Controls.ComboBox combo, string? wanted)
    {
        foreach (var item in combo.Items)
        {
            if (item is AudioDeviceItem d && d.Name.Equals(wanted, StringComparison.OrdinalIgnoreCase))
            {
                combo.SelectedItem = d;
                return;
            }
        }
        if (!string.IsNullOrWhiteSpace(wanted))
        {
            var s = new AudioDeviceItem { Id = "", Name = wanted };
            combo.Items.Insert(0, s); combo.SelectedItem = s;
        }
    }

    private void RefreshWindowsGameModeBanner()
    {
        bool winOn = GamingModeConfig.IsWindowsBuiltInGameModeOn();
        WinGameModeCompareTitle.Text = $"Distinct from Windows Built-In Game Mode (Windows Setting: {(winOn ? "On" : "Off")})";
    }

    /// <summary>Copies every settings control into <paramref name="c"/>.</summary>
    private void CopyControlsInto(GamingModeConfig c)
    {
        c.Enabled = ChkMasterEnabledOverview.IsChecked == true;
        c.Actions.DisableInternalDisplay = ChkDisableInternalDisplay.IsChecked == true;
        c.Actions.SwitchAudioToHeadphones = ChkSwitchAudioHeadphones.IsChecked == true;
        c.Actions.RestorePowerMode = ChkRestorePowerMode.IsChecked == true;
        c.Actions.PauseTailscaleExitNode = ChkPauseTailscale.IsChecked == true;
        c.Actions.RestoreAllOnExit = ChkRestoreAll.IsChecked == true;

        c.Tuning.GpuOcEnabled = ChkGpuOcEnabled.IsChecked == true;
        c.Tuning.GpuCoreOffsetMhz = (int)SldGpuCoreOc.Value;
        c.Tuning.GpuMemOffsetMhz = (int)SldGpuMemOc.Value;
        c.Tuning.GpuVoltCapMv = (int)SldGpuVoltCap.Value <= VoltCapOff ? 0 : (int)SldGpuVoltCap.Value;
        c.Tuning.CustomPowerLimitsEnabled = ChkCustomPowerLimits.IsChecked == true;
        c.Tuning.CpuPl2Watts = (int)SldCpuPl2.Value;
        c.Tuning.CpuPl1Watts = (int)SldCpuPl1.Value;
        c.Tuning.CpuCrossLoadWatts = (int)SldCpuCross.Value;
        c.Tuning.CpuTempLimitC = (int)SldCpuTempLim.Value;
        c.Tuning.GpuTempLimitC = (int)SldGpuTempLim.Value;
        c.Tuning.FanFullSpeed = ChkFanFullSpeed.IsChecked == true;
        c.Tuning.PurgeStandbyRam = ChkPurgeStandbyRam.IsChecked == true;
        c.Tuning.BoostGamePriority = ChkBoostGamePriority.IsChecked == true;
        c.Tuning.PinLaunchersToECores = ChkPinLaunchersECores.IsChecked == true;
        c.Tuning.LockWinKey = ChkLockWinKey.IsChecked == true;
        c.Tuning.LockTouchpad = ChkLockTouchpad.IsChecked == true;
        c.Telemetry.RecordSessions = ChkRecordSessions.IsChecked == true;
        c.Telemetry.RecordFpsEtw = ChkRecordFpsEtw.IsChecked == true;
        c.AutoClassify.Enabled = ChkAutoClassifyEnabled.IsChecked == true;
        c.AutoClassify.TelemetryAutoPromote = ChkTelemetryPromote.IsChecked == true;
        c.AutoClassify.NotifyOnChange = ChkNotifyOnChange.IsChecked == true;

        if (CmbPowerMode.SelectedItem is ComboBoxItem pi) c.Actions.PowerMode = pi.Tag?.ToString() ?? "extreme";
        if (CmbAudioOutput.SelectedItem is AudioDeviceItem ao) c.Actions.GamingAudioOutputMatch = ao.Name;
        if (CmbAudioInput.SelectedItem is AudioDeviceItem ai) c.Actions.GamingAudioInputMatch = ai.Name;

        c.GameStartConfirmSec = SldStartConfirm.Value;
        c.GameExitDebounceSec = SldExitDebounce.Value;
        c.PollIntervalSec = SldPollInterval.Value;
    }

    private async Task SaveAndSyncAsync()
    {
        if (_suppressSave) return;
        if (_cfgLoadError != null)
        {
            // The controls show defaults, not the user's settings: writing them (even field by field) would mix
            // defaults into the file. Wait until config.json parses again (picked up on window activation).
            ShowConfigLoadError();
            return;
        }
        try
        {
            // Field patch: only settings the user changed in this window (controls that differ from what was
            // bound, plus direct edits such as presets and profiles) are merged into config.json as it is on disk
            // now. Profiles, policies and switches written meanwhile by the daemon, agents or an editor survive.
            var current = _cfg.Clone();
            CopyControlsInto(current);
            var edits = ConfigPatch.Diff(_cfgBase.ToJsonObject(), _cfg.ToJsonObject());
            edits.AddRange(ConfigPatch.Diff(_cfgBound.ToJsonObject(), current.ToJsonObject()));
            AdoptConfig(GamingModeConfig.SaveEdits(edits));
            bool reloaded = await DaemonClient.ReloadAsync();
            var ts = DateTime.Now.ToString("HH:mm:ss");
            FooterSyncDot.Fill = (System.Windows.Media.Brush)FindResource(reloaded ? "GreenBrush" : "AmberBrush");
            FooterSyncText.Text = reloaded ? $"Saved & synced live to daemon · {ts}" : $"Saved to config.json (daemon offline) · {ts}";
            if (_activeNav == 0) await RefreshLiveStateAsync(includeDryRun: true);
        }
        catch (ConfigFileUnreadableException ex)
        {
            FooterSyncDot.Fill = (System.Windows.Media.Brush)FindResource("DangerBrush");
            FooterSyncText.Text = $"Not saved: {ex.Message}. Fix or delete config.json; it was left untouched.";
        }
        catch (Exception ex)
        {
            FooterSyncDot.Fill = (System.Windows.Media.Brush)FindResource("DangerBrush");
            FooterSyncText.Text = $"Save error: {ex.Message}";
        }
    }

    // -----------------------------------------------------------------------
    // Live Telemetry, Status, Games Catalog & Session Sparklines
    // -----------------------------------------------------------------------

    private async Task RefreshLiveStateAsync(bool includeDryRun)
    {
        var status = await DaemonClient.GetStatusAsync();
        var liveApps = await Task.Run(DaemonClient.GetLiveAppPresence);

        foreach (var kv in _appRows)
        {
            bool running = liveApps.TryGetValue(kv.Key, out bool r) && r;
            kv.Value.LiveBadge.Text = running ? "Running" : "Stopped";
            kv.Value.LiveBadge.Foreground = (System.Windows.Media.Brush)FindResource(running ? "GreenBrush" : "TextMuted");
            kv.Value.LivePill.Background = running
                ? (System.Windows.Media.Brush)FindResource("GreenSoftBrush")
                : new SolidColorBrush(System.Windows.Media.Color.FromArgb(18, 255, 255, 255));
        }

        if (status == null)
        {
            NavDaemonDot.Fill = (System.Windows.Media.Brush)FindResource("DangerBrush");
            NavDaemonTitle.Text = "Daemon Offline";
            NavDaemonSub.Text = "Restart in Detection & Logs";
            HeroBadgeBg.Background = (System.Windows.Media.Brush)FindResource("DangerSoftBrush");
            HeroBadgeText.Foreground = (System.Windows.Media.Brush)FindResource("DangerBrush");
            HeroBadgeText.Text = "DAEMON OFFLINE";
            return;
        }

        string uptime = status.UptimeSec >= 3600 ? $"{status.UptimeSec / 3600:F1}h" : status.UptimeSec >= 60 ? $"{status.UptimeSec / 60:F0}m" : $"{status.UptimeSec:F0}s";
        HeroUptimeText.Text = $"Daemon PID {status.DaemonPid} · Uptime {uptime}";
        DiagSummaryText.Text = $"PID {status.DaemonPid} · Uptime {uptime} · Pipe \\\\.\\pipe\\LegionGamingMode_v2 · Config {GamingModeConfig.ConfigPath}";

        if (status.Active && (status.MultitaskActive || string.Equals(status.State, "multitask", StringComparison.OrdinalIgnoreCase)))
        {
            string gName = !string.IsNullOrWhiteSpace(status.Snapshot?.GameName)
                ? status.Snapshot!.GameName
                : (status.ActiveGames.Count > 0 ? string.Join(", ", status.ActiveGames) : "Multitask Game");
            string pwrUsed = !string.IsNullOrWhiteSpace(status.Snapshot?.PowerModeApplied) ? status.Snapshot!.PowerModeApplied : "balance";
            NavDaemonDot.Fill = (System.Windows.Media.Brush)FindResource("PurpleBrush");
            NavDaemonTitle.Text = "LIGHT MULTITASK";
            NavDaemonSub.Text = gName;
            HeroBadgeBg.Background = (System.Windows.Media.Brush)FindResource("PurpleSoftBrush");
            HeroBadgeText.Foreground = (System.Windows.Media.Brush)FindResource("PurpleBrush");
            HeroBadgeText.Text = $"LIGHT MULTITASK ACTIVE ({status.Source.ToUpperInvariant()})";
            HeroHeadline.Text = $"{gName} · Desktop & Dual Displays Active";
            HeroSubtext.Text = $"Chrome, Antigravity, Hex, Beam & dual displays stay open. Power mode: {pwrUsed} · 1 Hz Flight Recorder & ETW telemetry active.";
            HeroPrimaryBtn.Content = "End Light Multitask";
        }
        else if (status.Active)
        {
            NavDaemonDot.Fill = (System.Windows.Media.Brush)FindResource("AccentBrush");
            NavDaemonTitle.Text = "LOCKDOWN ACTIVE";
            NavDaemonSub.Text = status.ActiveGames.Count > 0 ? string.Join(", ", status.ActiveGames) : $"Manual ({status.Source})";
            HeroBadgeBg.Background = (System.Windows.Media.Brush)FindResource("AccentSoftBrush");
            HeroBadgeText.Foreground = (System.Windows.Media.Brush)FindResource("AccentBrush");
            HeroBadgeText.Text = $"FULL LOCKDOWN ACTIVE ({status.Source.ToUpperInvariant()})";
            HeroHeadline.Text = "Maximum Gaming Performance Engaged";
            HeroSubtext.Text = "PG32UCDP isolated, background apps paused, hardware tuning & 1 Hz Flight Recorder active. Everything restores automatically on quit.";
            HeroPrimaryBtn.Content = "Restore Desktop Now";
        }
        else if (!status.Enabled)
        {
            NavDaemonDot.Fill = (System.Windows.Media.Brush)FindResource("AmberBrush");
            NavDaemonTitle.Text = "Auto-Trigger Paused";
            NavDaemonSub.Text = "Manual toggle still works";
            HeroBadgeBg.Background = (System.Windows.Media.Brush)FindResource("AmberSoftBrush");
            HeroBadgeText.Foreground = (System.Windows.Media.Brush)FindResource("AmberBrush");
            HeroBadgeText.Text = "AUTO-TRIGGER OFF";
            HeroHeadline.Text = "Automatic Game Detection Paused";
            HeroSubtext.Text = "Automatic triggers are paused. Use Engage Full Lockdown for manual sessions.";
            HeroPrimaryBtn.Content = "Engage Full Lockdown";
        }
        else
        {
            NavDaemonDot.Fill = (System.Windows.Media.Brush)FindResource("GreenBrush");
            NavDaemonTitle.Text = "Daemon Live";
            NavDaemonSub.Text = "Watching game launches";
            HeroBadgeBg.Background = (System.Windows.Media.Brush)FindResource("GreenSoftBrush");
            HeroBadgeText.Foreground = (System.Windows.Media.Brush)FindResource("GreenBrush");
            HeroBadgeText.Text = "STANDBY — LAUNCHERS UNTOUCHED";
            HeroHeadline.Text = "Desktop Normal · Armed for Next Game";
            HeroSubtext.Text = "Steam & other launchers stay untouched. Heavy games engage Full Lockdown; Light Multitask games keep Chrome, Antigravity & dual displays open while recording telemetry.";
            HeroPrimaryBtn.Content = "Engage Full Lockdown";
        }

        CardDisplaysVal.Text = status.Displays.Count > 0 ? string.Join(" + ", status.Displays.Select(d => $"{d.Name} ({d.Hz:F0} Hz)")) : "Unknown";
        CardApolloVal.Text = status.ApolloStreaming ? $"STREAMING ACTIVE ({status.ApolloStatus}) — protected" : "Idle — safe to stop Apollo, switch displays & audio";
        if (status.ActiveGames.Count > 0)
        {
            string bypassNote = status.BypassedGames.Count > 0 ? $" (bypassed: {string.Join(", ", status.BypassedGames)})" : "";
            CardGamesVal.Text = string.Join(", ", status.ActiveGames) + bypassNote;
        }
        else
        {
            CardGamesVal.Text = "None (launchers untouched until a game launches)";
        }
        CardAudioVal.Text = $"{_audioInv.DefaultRenderName} → {_cfg.Actions.GamingAudioOutputMatch}\nMic → {_cfg.Actions.GamingAudioInputMatch}";

        if (includeDryRun)
        {
            var dr = await DaemonClient.GetDryRunAsync();
            if (dr != null && dr.Ok) DryRunList.ItemsSource = dr.WouldStop;
        }
    }

    /// <summary>Sizes the OC/EC sliders to HardwareLimits and shows the saved values within them. Runs with
    /// _suppressSave: narrowing a range coerces the value, which must not be saved as if the user moved it.</summary>
    private void BindTuningSliders()
    {
        bool prev = _suppressSave;
        _suppressSave = true;
        try
        {
            ApplyHardwareLimitsToSliders();
            SldGpuCoreOc.Value = HardwareLimits.Clamp("gpu_core_offset_mhz", _cfg.Tuning.GpuCoreOffsetMhz);
            SldGpuMemOc.Value = HardwareLimits.Clamp("gpu_mem_offset_mhz", _cfg.Tuning.GpuMemOffsetMhz);
            SldCpuPl2.Value = HardwareLimits.Clamp("cpu_pl2_watts", _cfg.Tuning.CpuPl2Watts);
            SldCpuPl1.Value = HardwareLimits.Clamp("cpu_pl1_watts", _cfg.Tuning.CpuPl1Watts);
            SldCpuCross.Value = HardwareLimits.Clamp("cpu_cross_load_watts", _cfg.Tuning.CpuCrossLoadWatts);
            SldCpuTempLim.Value = HardwareLimits.Clamp("cpu_temp_limit_c", _cfg.Tuning.CpuTempLimitC);
            SldGpuTempLim.Value = HardwareLimits.Clamp("gpu_temp_limit_c", _cfg.Tuning.GpuTempLimitC);
        }
        finally { _suppressSave = prev; }
    }

    private void ApplyHardwareLimitsToSliders()
    {
        void Size(System.Windows.Controls.Slider s, string key)
        {
            var (min, max) = HardwareLimits.Get(key);
            s.Minimum = min;
            s.Maximum = max;
        }
        Size(SldGpuCoreOc, "gpu_core_offset_mhz");
        Size(SldGpuMemOc, "gpu_mem_offset_mhz");
        Size(SldCpuPl2, "cpu_pl2_watts");
        Size(SldCpuPl1, "cpu_pl1_watts");
        Size(SldCpuCross, "cpu_cross_load_watts");
        Size(SldCpuTempLim, "cpu_temp_limit_c");
        Size(SldGpuTempLim, "gpu_temp_limit_c");
        var (cMin, cMax) = HardwareLimits.Get("gpu_core_offset_mhz");
        var (mMin, mMax) = HardwareLimits.Get("gpu_mem_offset_mhz");
        // Snap stops on multiples of the step counted from 0 (not from Minimum), so 0 / stock is always reachable
        // by dragging whatever range the driver reports.
        SldGpuCoreOc.Ticks = ZeroAnchoredTicks(cMin, cMax, 5);
        SldGpuMemOc.Ticks = ZeroAnchoredTicks(mMin, mMax, 50);
        LblGpuCoreRange.Text = $"Hardware limit {cMin:+#;-#;0} to {cMax:+#;-#;0} MHz (narrowed to the driver's range)";
        LblGpuMemRange.Text = $"Hardware limit {mMin:+#;-#;0} to {mMax:+#;-#;0} MHz (narrowed to the driver's range)";
    }

    private static DoubleCollection ZeroAnchoredTicks(int min, int max, int step)
    {
        var ticks = new DoubleCollection { min };
        int first = (int)Math.Ceiling(min / (double)step) * step;
        for (int v = first; v <= max; v += step)
            if (v != min) ticks.Add(v);
        if (ticks[^1] != max) ticks.Add(max);
        return ticks;
    }

    private async Task RefreshTelemetryAsync()
    {
        var t = await DaemonClient.GetTelemetryAsync();
        if (t == null || !t.Ok) return;
        _lastTelemetry = t;

        if (HardwareLimits.Update(t.HwLimits))
            BindTuningSliders();

        if (t.Nvml?.Ok == true)
        {
            double tgp = t.Nvml.EnforcedPowerLimitW > 0 ? t.Nvml.EnforcedPowerLimitW : 175.0;
            OvGpuStat.Text = $"{t.Nvml.GpuTempC}°C · {t.Nvml.GpuPowerW:F0}W";
            OvGpuClock.Text = $"{t.Nvml.GpuCoreMhz} / {t.Nvml.GpuMemMhz} MHz · P{t.Nvml.Pstate}";
            OvMemStat.Text = $"{t.Nvml.VramUsedMb / 1024.0:F1} / {t.Nvml.VramTotalMb / 1024.0:F0} GB";

            TelGpuTemp.Text = $"{t.Nvml.GpuTempC} °C";
            TelGpuPower.Text = $"{t.Nvml.GpuPowerW:F1} W / {tgp:F0}W";
            TelGpuCore.Text = $"{t.Nvml.GpuCoreMhz} MHz";
            TelGpuMem.Text = $"VRAM {t.Nvml.GpuMemMhz} · MC {t.Nvml.GpuMemUtilPct}%";
            TelVram.Text = $"{t.Nvml.VramUsedMb / 1024.0:F1} / 24G";
        }
        if (t.Wmi?.Ok == true)
        {
            string cpuDetail = t.CpuDetailed != null
                ? $"P {t.CpuDetailed.PAvgPct:F0}% (Pk {t.CpuDetailed.PMaxPct:F0}%) · E {t.CpuDetailed.EAvgPct:F0}%"
                : $"Load {t.CpuUtilPct:F0}%";
            OvCpuStat.Text = $"{t.Wmi.CpuTemp}°C · {t.CpuUtilPct:F0}%";
            OvFanStat.Text = t.Wmi.Fan3Rpm > 0
                ? $"{t.Wmi.Fan1Rpm}/{t.Wmi.Fan2Rpm}/{t.Wmi.Fan3Rpm}"
                : $"{t.Wmi.Fan1Rpm} / {t.Wmi.Fan2Rpm} RPM";
            TelCpuTemp.Text = $"{t.Wmi.CpuTemp} °C";
            TelCpuUtil.Text = cpuDetail;
            TelFan1.Text = t.Wmi.Fan3Rpm > 0
                ? $"{t.Wmi.Fan1Rpm}/{t.Wmi.Fan2Rpm}"
                : $"{t.Wmi.Fan1Rpm} RPM";
            TelFan2.Text = t.Wmi.Fan3Rpm > 0
                ? $"F3: {t.Wmi.Fan3Rpm} · IC {t.Wmi.IcTemp}°C"
                : $"Fan 2: {t.Wmi.Fan2Rpm} RPM";
        }
        if (t.CpuTopology != null && t.CpuTopology.PCount > 0)
            OvCpuTopo.Text = $"{t.CpuTopology.PCount}P + {t.CpuTopology.ECount}E Arrow Lake";
        if (t.Ram != null && t.Ram.TotalMb > 0)
        {
            OvRamStat.Text = $"RAM {t.Ram.UsedMb / 1024.0:F1} / {t.Ram.TotalMb / 1024.0:F0} GB";
            TelRam.Text = $"RAM {t.Ram.UsedMb / 1024.0:F1} / 64G";
        }
        OvPowerMode.Text = $"Mode: {(string.IsNullOrEmpty(t.PowerMode) ? "—" : t.PowerMode)}";

        if (t.GpuOc?.Ok == true)
        {
            string capTxt = t.GpuOc.VoltCapMv > 0 ? $" · Cap {t.GpuOc.VoltCapMv} mV (max {t.GpuOc.VfMaxMhz} MHz)" : (t.GpuOc.VfMaxMhz > 0 ? $" · Uncapped (max {t.GpuOc.VfMaxMhz} MHz)" : "");
            LblLiveGpuOc.Text = $"Live NVAPI P0: {t.GpuOc.CoreMhz:+#;-#;0} MHz Core / {t.GpuOc.MemMhz:+#;-#;0} MHz VRAM{capTxt}";
            if (t.GpuOc.LltGpuOcEnabled)
            {
                LltOcNoticeBorder.Visibility = Visibility.Visible;
                LblLltOcNotice.Text = $"Note: Lenovo Legion Toolkit gpu_oc.json is currently enabled (+{t.GpuOc.LltCoreMhz} MHz Core / +{t.GpuOc.LltMemMhz} MHz VRAM @ {t.GpuOc.LltVoltCapMv} mV cap). Keep Game Mode Extreme GPU OC disabled unless you want per-game NVAPI P0 overrides instead of LLT's curve.";
            }
            else
            {
                LltOcNoticeBorder.Visibility = Visibility.Collapsed;
            }
        }
    }

    private async Task RefreshInstalledGamesAsync()
    {
        _installedGames = await DaemonClient.GetInstalledGamesAsync();
        int mtCount = _installedGames.Count(g => _cfg.Profiles.TryGetValue(g.Key, out var p) && p.MultitaskMode && !p.SkipLockdown);
        LblGamesCatalogCount.Text = $"Installed Games ({_installedGames.Count} · {mtCount} Multitask)";
        LstInstalledGames.ItemsSource = null;
        LstInstalledGames.ItemsSource = _installedGames.Select(g =>
        {
            if (_cfg.Profiles.TryGetValue(g.Key, out var prof))
            {
                string autoTag = prof.AutoClassified ? " (Auto)" : "";
                if (prof.SkipLockdown) return $"⊘ {g.Name}{autoTag}";
                if (prof.MultitaskMode) return $"◇ {g.Name}{autoTag}";
                return $"★ {g.Name}{autoTag}";
            }
            return $"   {g.Name}";
        }).ToList();
        if (_installedGames.Count > 0 && LstInstalledGames.SelectedIndex < 0)
            LstInstalledGames.SelectedIndex = 0;
    }

    private async Task RefreshSessionsAsync()
    {
        string prevId = _selectedSession?.Id ?? "";
        _sessions = await DaemonClient.GetSessionsAsync();
        LstSessions.ItemsSource = null;
        LstSessions.ItemsSource = _sessions;
        if (_sessions.Count > 0)
        {
            int idx = string.IsNullOrEmpty(prevId) ? 0 : _sessions.FindIndex(s => s.Id == prevId);
            LstSessions.SelectedIndex = idx >= 0 ? idx : 0;
        }
    }

    private void DrawSparkline(GameSessionReportDto? sess)
    {
        SparkCanvas.Children.Clear();
        if (sess == null || sess.Series == null || sess.Series.Count < 2) return;
        double w = SparkCanvas.ActualWidth > 40 ? SparkCanvas.ActualWidth : 440;
        double h = SparkCanvas.ActualHeight > 20 ? SparkCanvas.ActualHeight : 96;

        Polyline MakeLine(Func<SessionSampleDto, double> sel, double maxVal, string hex)
        {
            var pts = new PointCollection();
            int n = sess.Series.Count;
            for (int i = 0; i < n; i++)
            {
                double x = (i / (double)(n - 1)) * w;
                double v = Math.Clamp(sel(sess.Series[i]) / maxVal, 0, 1);
                double y = h - (v * (h - 14)) - 4;
                pts.Add(new System.Windows.Point(x, y));
            }
            return new Polyline
            {
                Points = pts,
                Stroke = (System.Windows.Media.Brush)new BrushConverter().ConvertFromString(hex)!,
                StrokeThickness = 1.8,
            };
        }

        SparkCanvas.Children.Add(MakeLine(s => s.Gp, 185.0, "#6CCB5F"));
        SparkCanvas.Children.Add(MakeLine(s => s.Ct, 110.0, "#FFB900"));
        SparkCanvas.Children.Add(MakeLine(s => s.Gt, 100.0, "#60CDFF"));

        double peakFps = sess.Series.Max(s => s.Fps);
        if (peakFps >= 5.0)
        {
            double fpsScale = Math.Max(60.0, Math.Ceiling(peakFps / 30.0) * 30.0);
            SparkCanvas.Children.Add(MakeLine(s => s.Fps, fpsScale, "#B692FF"));
            LegendFps.Text = $"━ FPS (0–{fpsScale:F0})  ";
            LegendFps.Visibility = Visibility.Visible;
        }
        else
        {
            LegendFps.Visibility = Visibility.Collapsed;
        }
    }

    // -----------------------------------------------------------------------
    // Event Handlers
    // -----------------------------------------------------------------------

    private async void ConfigChanged(object sender, RoutedEventArgs e)
    {
        if (!IsLoaded || _suppressSave) return;
        await SaveAndSyncAsync();
    }
    private async void ComboConfigChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!IsLoaded || _suppressSave) return;
        await SaveAndSyncAsync();
    }

    private async void SliderConfigChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
    {
        UpdateSliderLabels();
        if (!IsLoaded || _suppressSave) return;
        await SaveAndSyncAsync();
    }

    private async void RefreshAll_Click(object sender, RoutedEventArgs e)
    {
        RefreshAudioDropdowns();
        await RefreshLiveStateAsync(includeDryRun: true);
        await RefreshTelemetryAsync();
        await RefreshSessionsAsync();
        TxtLog.Text = DaemonClient.TailLog();
    }

    private async void RefreshDryRun_Click(object sender, RoutedEventArgs e) => await RefreshLiveStateAsync(includeDryRun: true);

    private async void HeroPrimaryBtn_Click(object sender, RoutedEventArgs e)
    {
        var st = await DaemonClient.GetStatusAsync();
        if (st?.Active == true)
        {
            var (_, msg) = await DaemonClient.TriggerAsync("off");
            FooterSyncText.Text = msg;
            await RefreshLiveStateAsync(includeDryRun: true);
            return;
        }
        var confirm = MessageBox.Show(
            "Engage Game Mode Extreme Full Lockdown right now?\n\nThis isolates PG32UCDP, switches audio to Headphones, runs RAM/CPU tuning, and pauses all selected background apps (including Antigravity, Chrome, Raycast, WarpKM, BeamWin, and this window).",
            "Engage Game Mode Extreme", MessageBoxButton.YesNo, MessageBoxImage.Question);
        if (confirm != MessageBoxResult.Yes) return;
        var (_, msg2) = await DaemonClient.TriggerAsync("lockdown");
        FooterSyncText.Text = msg2;
    }

    private async void RestoreDesktop_Click(object sender, RoutedEventArgs e)
    {
        var (_, msg) = await DaemonClient.TriggerAsync("off");
        FooterSyncText.Text = msg;
        RefreshAudioDropdowns();
        await RefreshLiveStateAsync(includeDryRun: true);
    }

    private void OpenWinGameMode_Click(object sender, RoutedEventArgs e)
    {
        try { Process.Start(new ProcessStartInfo("ms-settings:gaming-gamemode") { UseShellExecute = true }); } catch { }
    }

    // Overclocking & Tuning Handlers
    private async void GpuOcPresetStock_Click(object sender, RoutedEventArgs e) { SldGpuCoreOc.Value = 0; SldGpuMemOc.Value = 0; SldGpuVoltCap.Value = VoltCapOff; await SaveAndSyncAsync(); }
    private async void GpuOcPresetBal_Click(object sender, RoutedEventArgs e) { ChkGpuOcEnabled.IsChecked = true; SldGpuCoreOc.Value = 180; SldGpuMemOc.Value = 800; SldGpuVoltCap.Value = 950; await SaveAndSyncAsync(); }
    private async void GpuOcPresetExt_Click(object sender, RoutedEventArgs e) { ChkGpuOcEnabled.IsChecked = true; SldGpuCoreOc.Value = 270; SldGpuMemOc.Value = 1000; SldGpuVoltCap.Value = 950; await SaveAndSyncAsync(); }

    private enum ResultLevel { Success, Warning, Error }

    /// <summary>Footer status line plus its dot colour: green success, amber warning, red error.</summary>
    private void ShowResult(ResultLevel level, string text)
    {
        FooterSyncText.Text = text;
        FooterSyncDot.Fill = (System.Windows.Media.Brush)FindResource(
            level == ResultLevel.Success ? "GreenBrush" : level == ResultLevel.Warning ? "AmberBrush" : "DangerBrush");
    }

    private static bool IsUnknownCommand(string message) => message.StartsWith("Unknown command", StringComparison.Ordinal);

    private async void ApplyGpuOcNow_Click(object sender, RoutedEventArgs e)
    {
        int c = (int)SldGpuCoreOc.Value, m = (int)SldGpuMemOc.Value, v = (int)SldGpuVoltCap.Value <= VoltCapOff ? 0 : (int)SldGpuVoltCap.Value;
        var (pipeOk, raw, err) = await DaemonClient.SendCommandAsync($"gpu-oc-set {c} {m} {v}", 10000);
        var (ok, msg) = DaemonClient.ReadReply(pipeOk, raw, err);
        if (ok)
            ShowResult(ResultLevel.Success, $"Applied live GPU OC ({c:+#;-#;0} / {m:+#;-#;0} MHz{(v > 0 ? $" @ {v} mV cap" : "")})");
        else
            ShowResult(ResultLevel.Error, $"GPU OC not applied: {msg}. Check the NVIDIA driver and the log (Settings).");
        await RefreshTelemetryAsync();
    }

    private async void ResetGpuOcNow_Click(object sender, RoutedEventArgs e)
    {
        var (pipeOk, raw, err) = await DaemonClient.SendCommandAsync("gpu-oc-set 0 0 0", 10000);
        var (ok, msg) = DaemonClient.ReadReply(pipeOk, raw, err);
        if (ok) ShowResult(ResultLevel.Success, "Reset live NVAPI GPU P0 OC & VF curve to stock (0 / 0 MHz)");
        else ShowResult(ResultLevel.Error, $"GPU OC reset failed: {msg}");
        await RefreshTelemetryAsync();
    }

    private async void TestFullFans_Click(object sender, RoutedEventArgs e)
    {
        // The daemon runs the timed test and switches the fans back itself ('fan-test'), so closing this
        // window or a lockdown ending the UI during the test cannot leave the fans at full speed.
        const int seconds = 5;
        var button = sender as System.Windows.Controls.Button;
        if (button != null) button.IsEnabled = false;
        try
        {
            ShowResult(ResultLevel.Warning, $"Testing Legion Full-Speed Fans for {seconds} seconds...");
            var (pipeOk, raw, err) = await DaemonClient.SendCommandAsync($"fan-test {seconds}", 10000);
            var (ok, msg) = DaemonClient.ReadReply(pipeOk, raw, err);
            if (!ok)
            {
                ShowResult(pipeOk && !IsUnknownCommand(msg) ? ResultLevel.Warning : ResultLevel.Error,
                    IsUnknownCommand(msg)
                        ? "The running daemon is older than this Control Center and has no fan test. Use Restart Daemon (Settings) after updating."
                        : $"Fan test not started: {msg}");
                return;
            }
            await Task.Delay(seconds * 1000 + 500);

            // The restore may retry for a few seconds; wait for the daemon's verdict.
            JsonElement status = default;
            bool haveStatus = false, running = true;
            for (int i = 0; i < 16 && running; i++)
            {
                var (sOk, sRaw, _) = await DaemonClient.SendCommandAsync("fan-test-status", 3000);
                if (sOk)
                {
                    try
                    {
                        using (var doc = JsonDocument.Parse(sRaw)) status = doc.RootElement.Clone();
                        haveStatus = true;
                        running = status.TryGetProperty("running", out var r) && r.ValueKind == JsonValueKind.True;
                    }
                    catch (JsonException) { }
                }
                if (running) await Task.Delay(500);
            }

            if (!haveStatus || running)
            {
                ShowResult(ResultLevel.Warning, "Fan test: the daemon has not confirmed the automatic fan curve yet. Check the fans and the log (Settings).");
                return;
            }
            bool restored = status.TryGetProperty("restored", out var rs) && rs.ValueKind == JsonValueKind.True;
            bool handed = status.TryGetProperty("handed_to_session", out var hs) && hs.ValueKind == JsonValueKind.True;
            string error = status.TryGetProperty("error", out var es) && es.ValueKind == JsonValueKind.String ? es.GetString() ?? "" : "";
            if (restored && handed)
                ShowResult(ResultLevel.Success, "Fan test complete. The running game session uses full-speed fans; they switch back when it ends.");
            else if (restored)
                ShowResult(ResultLevel.Success, "Full-Speed Fan test complete: the automatic fan curve is back.");
            else
                ShowResult(ResultLevel.Error, $"Fans may still be at full speed: {error}. Run 'gaming-mode fan-fullspeed 0' or switch the fan mode in Lenovo Legion Toolkit.");
        }
        finally
        {
            if (button != null) button.IsEnabled = true;
            await RefreshTelemetryAsync();
        }
    }

    private async void PurgeRamNow_Click(object sender, RoutedEventArgs e)
    {
        var (pipeOk, json, pipeErr) = await DaemonClient.SendCommandAsync("purge-ram", 8000);
        var (ok, err) = DaemonClient.ReadReply(pipeOk, json, pipeErr);
        if (ok)
        {
            try
            {
                using var doc = JsonDocument.Parse(json);
                double mb = doc.RootElement.GetProperty("freed_mb").GetDouble();
                FooterSyncText.Text = $"Standby RAM purged cleanly: +{mb:F1} MB reclaimed";
            }
            catch { FooterSyncText.Text = "Standby RAM purged."; }
            await RefreshTelemetryAsync();
        }
        else FooterSyncText.Text = $"RAM purge failed: {err}";
    }

    // Audio Handlers
    private void RefreshAudio_Click(object sender, RoutedEventArgs e) => RefreshAudioDropdowns();

    private async void TestAudioSwitch_Click(object sender, RoutedEventArgs e)
    {
        var outItem = CmbAudioOutput.SelectedItem as AudioDeviceItem;
        var inItem = CmbAudioInput.SelectedItem as AudioDeviceItem;
        if (outItem == null || string.IsNullOrEmpty(outItem.Id)) { FooterSyncText.Text = "Selected output device is not plugged in."; return; }
        string prevOut = _audioInv.DefaultRenderId, prevIn = _audioInv.DefaultCaptureId;
        bool wantIn = inItem != null && !string.IsNullOrEmpty(inItem.Id);
        bool outSet = false, inSet = false, restoreOk = true;
        string switchProblem = "";
        try
        {
            outSet = DaemonClient.SetDefaultEndpointAllRoles(outItem.Id);
            inSet = wantIn && DaemonClient.SetDefaultEndpointAllRoles(inItem!.Id);
            var now = DaemonClient.InspectAudioInProcess();
            if (!outSet || now.DefaultRenderId != outItem.Id)
                switchProblem = $"Windows did not switch the default output to {outItem.Name}.";
            else if (wantIn && (!inSet || now.DefaultCaptureId != inItem!.Id))
                switchProblem = $"Windows did not switch the default input to {inItem!.Name}.";
            else
            {
                ShowResult(ResultLevel.Warning, $"Switched to {outItem.Name} — restoring in 2s...");
                await Task.Delay(2000);
            }
        }
        finally
        {
            // Put back whatever was default before, even after a partial switch.
            if (!string.IsNullOrEmpty(prevOut) && outSet) restoreOk &= DaemonClient.SetDefaultEndpointAllRoles(prevOut);
            if (!string.IsNullOrEmpty(prevIn) && inSet) restoreOk &= DaemonClient.SetDefaultEndpointAllRoles(prevIn);
        }
        RefreshAudioDropdowns();
        bool backOut = string.IsNullOrEmpty(prevOut) || _audioInv.DefaultRenderId == prevOut;
        bool backIn = string.IsNullOrEmpty(prevIn) || _audioInv.DefaultCaptureId == prevIn;
        if (!restoreOk || !backOut || !backIn)
            ShowResult(ResultLevel.Error, $"{switchProblem} The previous default devices could not be restored; the default output is now {_audioInv.DefaultRenderName}. Fix it in Windows Sound settings.".Trim());
        else if (switchProblem != "")
            ShowResult(ResultLevel.Error, $"Audio round-trip failed: {switchProblem} The previous devices are still the default.");
        else
            ShowResult(ResultLevel.Success, $"Audio round-trip verified & restored to {_audioInv.DefaultRenderName}");
    }

    // Per-Game Profiles Handlers
    private InstalledGameDto? SelectedCatalogGame() =>
        LstInstalledGames.SelectedIndex >= 0 && LstInstalledGames.SelectedIndex < _installedGames.Count
            ? _installedGames[LstInstalledGames.SelectedIndex] : null;

    private static bool ReadBool(Dictionary<string, object?> dict, string key, bool fallback)
    {
        if (!dict.TryGetValue(key, out var val) || val == null) return fallback;
        if (val is bool b) return b;
        if (val is JsonElement je && (je.ValueKind == JsonValueKind.True || je.ValueKind == JsonValueKind.False)) return je.GetBoolean();
        return fallback;
    }

    private static int ReadInt(Dictionary<string, object?> dict, string key, int fallback)
    {
        if (!dict.TryGetValue(key, out var val) || val == null) return fallback;
        if (val is int i) return i;
        if (val is JsonElement je && je.TryGetInt32(out int ji)) return ji;
        return fallback;
    }

    private static string ReadStr(Dictionary<string, object?> dict, string key, string fallback)
    {
        if (!dict.TryGetValue(key, out var val) || val == null) return fallback;
        if (val is string s) return s;
        if (val is JsonElement je && je.ValueKind == JsonValueKind.String) return je.GetString() ?? fallback;
        return fallback;
    }

    private void SelectProfPowerTag(string pwr)
    {
        foreach (ComboBoxItem item in CmbProfPower.Items)
        {
            if (string.Equals(item.Tag?.ToString() ?? "", pwr ?? "", StringComparison.OrdinalIgnoreCase))
            {
                CmbProfPower.SelectedItem = item;
                return;
            }
        }
    }

    private void UpdateProfOverridesEnabledState()
    {
        bool skip = ChkProfSkipLockdown.IsChecked == true;
        PnlProfOverrides.IsEnabled = !skip;
        PnlProfOverrides.Opacity = skip ? 0.45 : 1.0;
    }

    private void LstInstalledGames_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        var g = SelectedCatalogGame();
        if (g == null) return;
        _suppressProfUi = true;
        try
        {
            LblProfGameTitle.Text = $"{g.Name} ({g.Source})";
            bool has = _cfg.Profiles.TryGetValue(g.Key, out var prof);
            bool isSkip = has && prof!.SkipLockdown;
            bool isMt = has && prof!.MultitaskMode && !isSkip;

            if (isSkip)
                LblProfStatus.Text = $"Bypassed Completely: {prof!.Label} ({g.Key})";
            else if (isMt)
                LblProfStatus.Text = $"Light Multitask Profile: {prof!.Label} ({g.Key})";
            else if (has)
                LblProfStatus.Text = $"Active Custom Profile: {prof!.Label} ({g.Key})";
            else
                LblProfStatus.Text = $"Inheriting Global Defaults ({g.Key})";

            if (has && prof!.AutoClassified)
            {
                string layerTag = prof.AutoLayer > 0 ? $"Auto L{prof.AutoLayer}" : "Auto";
                string why = !string.IsNullOrWhiteSpace(prof.AutoReason) ? prof.AutoReason : "Heuristic match";
                LblProfAutoReason.Text = $"{layerTag} · {why} (click any preset or Save to lock manually)";
                LblProfAutoReason.Visibility = Visibility.Visible;
            }
            else
            {
                LblProfAutoReason.Text = "";
                LblProfAutoReason.Visibility = Visibility.Collapsed;
            }

            ChkProfMultitask.IsChecked = isMt;
            ChkProfSkipLockdown.IsChecked = isSkip;

            string defPwr = isMt ? "balance" : _cfg.Actions.PowerMode;
            bool defDisp = isMt ? false : _cfg.Actions.DisableInternalDisplay;
            bool defHp = isMt ? false : _cfg.Actions.SwitchAudioToHeadphones;
            bool defChrome = isMt ? false : _cfg.Actions.StopChrome;
            bool defAg = isMt ? false : _cfg.Actions.StopAntigravity;
            bool defFan = isMt ? false : _cfg.Tuning.FanFullSpeed;
            bool defOc = isMt ? false : _cfg.Tuning.GpuOcEnabled;
            int defCore = isMt ? 0 : _cfg.Tuning.GpuCoreOffsetMhz;
            int defMem = isMt ? 0 : _cfg.Tuning.GpuMemOffsetMhz;

            string pwr = has ? ReadStr(prof!.Actions, "power_mode", defPwr) : defPwr;
            SelectProfPowerTag(pwr);

            ChkProfDisableDisp.IsChecked = has ? ReadBool(prof!.Actions, "disable_internal_display", defDisp) : defDisp;
            ChkProfHeadphones.IsChecked = has ? ReadBool(prof!.Actions, "switch_audio_to_headphones", defHp) : defHp;
            ChkProfStopChrome.IsChecked = has ? ReadBool(prof!.Actions, "stop_chrome", defChrome) : defChrome;
            ChkProfStopAntigravity.IsChecked = has ? ReadBool(prof!.Actions, "stop_antigravity", defAg) : defAg;
            ChkProfFullFan.IsChecked = has ? ReadBool(prof!.Tuning, "fan_full_speed", defFan) : defFan;
            ChkProfGpuOc.IsChecked = has ? ReadBool(prof!.Tuning, "gpu_oc_enabled", defOc) : defOc;
            TxtProfCoreMhz.Text = (has ? ReadInt(prof!.Tuning, "gpu_core_offset_mhz", defCore) : defCore).ToString();
            TxtProfMemMhz.Text = (has ? ReadInt(prof!.Tuning, "gpu_mem_offset_mhz", defMem) : defMem).ToString();
            UpdateProfOverridesEnabledState();
        }
        finally { _suppressProfUi = false; }
    }

    private void ProfModeToggle_Changed(object sender, RoutedEventArgs e)
    {
        if (_suppressProfUi) return;
        _suppressProfUi = true;
        try
        {
            if (sender == ChkProfMultitask && ChkProfMultitask.IsChecked == true)
            {
                ChkProfSkipLockdown.IsChecked = false;
                SelectProfPowerTag("balance");
                ChkProfDisableDisp.IsChecked = false;
                ChkProfHeadphones.IsChecked = false;
                ChkProfStopChrome.IsChecked = false;
                ChkProfStopAntigravity.IsChecked = false;
                ChkProfFullFan.IsChecked = false;
                ChkProfGpuOc.IsChecked = false;
                TxtProfCoreMhz.Text = "0";
                TxtProfMemMhz.Text = "0";
            }
            else if (sender == ChkProfSkipLockdown && ChkProfSkipLockdown.IsChecked == true)
            {
                ChkProfMultitask.IsChecked = false;
            }
            UpdateProfOverridesEnabledState();
        }
        finally { _suppressProfUi = false; }
    }

    private async Task ApplyProfileForSelectedAsync(
        string label,
        string pwr,
        bool disp,
        bool hp,
        bool chrome,
        bool antigravity,
        bool fan,
        bool oc,
        int core,
        int mem,
        bool customCpu = false,
        bool multitask = false,
        bool skipLockdown = false)
    {
        var g = SelectedCatalogGame();
        if (g == null) return;
        var actions = new Dictionary<string, object?>
        {
            ["power_mode"] = pwr,
            ["disable_internal_display"] = disp,
            ["switch_audio_to_headphones"] = hp,
            ["stop_beam"] = hp,
            ["stop_chrome"] = chrome,
            ["stop_antigravity"] = antigravity,
        };
        if (!multitask)
            actions["stop_raycast"] = chrome;

        var tuning = new Dictionary<string, object?>
        {
            ["fan_full_speed"] = fan,
            ["gpu_oc_enabled"] = oc,
            ["gpu_core_offset_mhz"] = HardwareLimits.Clamp("gpu_core_offset_mhz", core),
            ["gpu_mem_offset_mhz"] = HardwareLimits.Clamp("gpu_mem_offset_mhz", mem),
            ["custom_power_limits_enabled"] = customCpu,
        };
        if (multitask)
        {
            tuning["lock_vram_p0"] = false;
            tuning["lock_win_key"] = false;
            tuning["lock_touchpad"] = false;
        }
        else if (customCpu)
        {
            tuning["cpu_cross_load_watts"] = 100;
            tuning["cpu_pl1_watts"] = 160;
        }

        _cfg.Profiles[g.Key] = new PerGameProfile
        {
            Enabled = true,
            Name = g.Name,
            Label = label,
            MultitaskMode = multitask && !skipLockdown,
            SkipLockdown = skipLockdown,
            AutoClassified = false,
            AutoLayer = 0,
            AutoReason = "",
            Actions = actions,
            Tuning = tuning,
        };
        await SaveAndSyncAsync();
        int idx = LstInstalledGames.SelectedIndex;
        await RefreshInstalledGamesAsync();
        LstInstalledGames.SelectedIndex = idx;
    }

    private async void AutoClassifyScan_Click(object sender, RoutedEventArgs e)
    {
        BtnAutoClassifyScan.IsEnabled = false;
        FooterSyncText.Text = "Running 3-Layer Auto-Classifier scan across installed games...";
        try
        {
            var (ok, raw, err) = await DaemonClient.SendCommandAsync("auto-classify", 8000);
            if (!ok)
            {
                FooterSyncText.Text = $"Auto-classify failed: {err}";
                return;
            }
            int updatedCount = 0;
            int scanId = -1;
            try
            {
                using var doc = JsonDocument.Parse(raw);
                if (doc.RootElement.TryGetProperty("updated_count", out var uc))
                    updatedCount = uc.GetInt32();
                if (doc.RootElement.TryGetProperty("scan_id", out var sid) && sid.ValueKind == JsonValueKind.Number)
                    scanId = sid.GetInt32();
            }
            catch { }

            // The daemon scans in the background and answers at once; poll until this scan has finished.
            if (scanId >= 0)
            {
                bool finished = false;
                var deadline = DateTime.UtcNow.AddMinutes(5);
                while (!finished && DateTime.UtcNow < deadline)
                {
                    await Task.Delay(1000);
                    var (sok, sraw, _) = await DaemonClient.SendCommandAsync("auto-classify-status", 3000);
                    if (!sok) continue;
                    try
                    {
                        using var sdoc = JsonDocument.Parse(sraw);
                        if (sdoc.RootElement.TryGetProperty("last_scan", out var last)
                            && last.ValueKind == JsonValueKind.Object
                            && last.TryGetProperty("scan_id", out var lid)
                            && lid.ValueKind == JsonValueKind.Number
                            && lid.GetInt32() >= scanId)
                        {
                            finished = true;
                            if (last.TryGetProperty("updated_count", out var luc) && luc.ValueKind == JsonValueKind.Number)
                                updatedCount = luc.GetInt32();
                        }
                    }
                    catch { }
                }
                if (!finished)
                {
                    FooterSyncText.Text = "Auto-classify scan is still running in the background";
                    return;
                }
            }

            if (GamingModeConfig.TryLoad(out var fresh, out _)) AdoptConfig(fresh);
            int idx = LstInstalledGames.SelectedIndex;
            await RefreshInstalledGamesAsync();
            if (idx >= 0 && idx < _installedGames.Count)
                LstInstalledGames.SelectedIndex = idx;
            FooterSyncText.Text = updatedCount > 0
                ? $"Auto-classified {updatedCount} game(s) · Steam metadata refresh queued in background"
                : "All installed games already classified · Steam metadata refresh queued in background";
        }
        finally { BtnAutoClassifyScan.IsEnabled = true; }
    }

    private async void ProfPresetMultitask_Click(object sender, RoutedEventArgs e) =>
        await ApplyProfileForSelectedAsync(
            "Light Multitask (Keep Desktop + Telemetry)",
            "balance", false, false, false, false, false, false, 0, 0,
            customCpu: false, multitask: true, skipLockdown: false);

    private async void ProfPresetExtreme_Click(object sender, RoutedEventArgs e) =>
        await ApplyProfileForSelectedAsync(
            "Max Extreme AAA",
            "extreme", true, true, true, true, true, false, 0, 0,
            customCpu: false, multitask: false, skipLockdown: false);

    private async void ProfPresetCpu_Click(object sender, RoutedEventArgs e) =>
        await ApplyProfileForSelectedAsync(
            "CPU Cross-Load Boost",
            "godmode", true, true, true, true, false, false, 0, 0,
            customCpu: true, multitask: false, skipLockdown: false);

    private async void ProfPresetBypass_Click(object sender, RoutedEventArgs e) =>
        await ApplyProfileForSelectedAsync(
            "Bypass Completely (Ignore Game)",
            "", false, false, false, false, false, false, 0, 0,
            customCpu: false, multitask: false, skipLockdown: true);

    private async void ProfClear_Click(object sender, RoutedEventArgs e)
    {
        var g = SelectedCatalogGame();
        if (g == null) return;
        _cfg.Profiles.Remove(g.Key);
        await SaveAndSyncAsync();
        int idx = LstInstalledGames.SelectedIndex;
        await RefreshInstalledGamesAsync();
        LstInstalledGames.SelectedIndex = idx;
    }

    /// <summary>Reads a per-game clock offset. Anything that is not a whole number inside the hardware limits
    /// is rejected with a message instead of being saved as 0 or beyond the limits.</summary>
    private bool TryReadOffsetMhz(System.Windows.Controls.TextBox box, string key, string label, out int value)
    {
        var (min, max) = HardwareLimits.Get(key);
        string text = (box.Text ?? "").Trim();
        bool parsed = int.TryParse(text, System.Globalization.NumberStyles.AllowLeadingSign,
            System.Globalization.CultureInfo.InvariantCulture, out value);
        if (parsed && value >= min && value <= max) return true;
        MessageBox.Show(
            $"{label} must be a whole number from {min:+#;-#;0} to {max:+#;-#;0} (you entered \"{text}\"). The profile was not saved.",
            "Per-Game GPU OC", MessageBoxButton.OK, MessageBoxImage.Warning);
        box.Focus();
        box.SelectAll();
        return false;
    }

    private async void SaveGameProfile_Click(object sender, RoutedEventArgs e)
    {
        bool isSkip = ChkProfSkipLockdown.IsChecked == true;
        bool isMt = ChkProfMultitask.IsChecked == true && !isSkip;
        string pwr = (CmbProfPower.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? (isMt ? "balance" : "extreme");
        if (!TryReadOffsetMhz(TxtProfCoreMhz, "gpu_core_offset_mhz", "Core MHz", out int cMhz)
            || !TryReadOffsetMhz(TxtProfMemMhz, "gpu_mem_offset_mhz", "VRAM MHz", out int mMhz))
            return;
        string lbl = isSkip
            ? "Bypass Completely (Ignore Game)"
            : (isMt ? "Light Multitask (Custom)" : "Custom");
        await ApplyProfileForSelectedAsync(
            lbl,
            pwr,
            ChkProfDisableDisp.IsChecked == true,
            ChkProfHeadphones.IsChecked == true,
            ChkProfStopChrome.IsChecked == true,
            ChkProfStopAntigravity.IsChecked == true,
            ChkProfFullFan.IsChecked == true,
            ChkProfGpuOc.IsChecked == true,
            cMhz, mMhz,
            customCpu: !isSkip && pwr == "godmode",
            multitask: isMt,
            skipLockdown: isSkip);
    }

    // Apps Presets
    private async void PresetAllOn_Click(object sender, RoutedEventArgs e)
    {
        _cfg.Actions.StopBeam = _cfg.Actions.StopWarpKm = _cfg.Actions.StopKeySight = _cfg.Actions.StopDeskLux =
        _cfg.Actions.StopPixelWin = _cfg.Actions.PauseHex = _cfg.Actions.StopAntigravity = _cfg.Actions.StopChrome =
        _cfg.Actions.StopPowerToys = _cfg.Actions.StopSpaceWin = _cfg.Actions.StopRaycast = _cfg.Actions.Stop1Password =
        _cfg.Actions.StopBeeper = _cfg.Actions.StopApollo = _cfg.Actions.StopWSearch = _cfg.Actions.StopAdb = _cfg.Actions.StopCrossDevice = true;
        BindConfigToUi();
        await SaveAndSyncAsync();
    }

    private async void PresetKeepBrowser_Click(object sender, RoutedEventArgs e)
    {
        _cfg.Actions.StopChrome = false;
        _cfg.Actions.StopRaycast = false;
        BindConfigToUi();
        await SaveAndSyncAsync();
    }

    // Telemetry & Antigravity AI Handlers
    private async void RefreshSessions_Click(object sender, RoutedEventArgs e)
    {
        await RefreshTelemetryAsync();
        await RefreshSessionsAsync();
    }

    private async void SaveSessionNow_Click(object sender, RoutedEventArgs e)
    {
        var (ok, _, err) = await DaemonClient.SendCommandAsync("save-session-now", 5000);
        FooterSyncText.Text = ok ? "Saved live Flight Recorder checkpoint to sessions folder." : $"No active recording to save yet ({err})";
        await RefreshSessionsAsync();
    }

    private void LstSessions_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        _selectedSession = LstSessions.SelectedItem as GameSessionReportDto;
        if (_selectedSession?.Summary == null) return;
        var s = _selectedSession.Summary;
        string durText = s.DurationSec >= 60 ? $"{s.DurationSec / 60.0:F1} min" : $"{s.DurationSec:F0}s";
        int totalErrs = s.NvlddmkmErrors + s.TdrResets + s.WheaErrors;
        if (_selectedSession.IsLive)
        {
            LblSessTitle.Text = $"● LIVE · {_selectedSession.GameName} · {durText} ({_selectedSession.ProfileUsed})";
            LblSessBottleneck.Text = $"● RECORDING ({s.SampleCount}s)";
            SessBotBadge.Background = (System.Windows.Media.Brush)FindResource("GreenSoftBrush");
            LblSessBottleneck.Foreground = (System.Windows.Media.Brush)FindResource("GreenBrush");
        }
        else
        {
            LblSessTitle.Text = $"{_selectedSession.GameName} · {durText} ({_selectedSession.ProfileUsed})";
            LblSessBottleneck.Text = _selectedSession.Diagnosis?.PrimaryBottleneck ?? "Recorded";
            SessBotBadge.Background = (System.Windows.Media.Brush)FindResource(totalErrs > 0 ? "DangerSoftBrush" : "AccentSoftBrush");
            LblSessBottleneck.Foreground = (System.Windows.Media.Brush)FindResource(totalErrs > 0 ? "DangerBrush" : "AccentBrush");
        }

        if (s.HasFps && s.AvgFps > 0)
        {
            SessFpsStrip.Visibility = Visibility.Visible;
            KpiAvgFps.Text = $"{s.AvgFps:F1} FPS";
            KpiDispFps.Text = s.DlssFgDetected
                ? $"Disp {s.AvgDisplayedFps:F0} FPS (DLSS FG)"
                : (s.AvgDisplayedFps > 0 ? $"Disp {s.AvgDisplayedFps:F0} · {s.TrackedExe}" : $"{s.TrackedExe}");
            KpiLowFps.Text = $"{s.Fps1Low:F0} / {s.Fps01Low:F0}";
            KpiP99Ft.Text = $"P99 {s.P99FrametimeMs:F1} ms · {s.StutterCount} hitches";
            KpiGpuBusy.Text = s.GpuBusyPct > 0 ? $"{s.GpuBusyPct:F0}% Busy" : $"{s.AvgFrametimeMs:F1} ms FT";
            KpiLatency.Text = s.AvgPcLatencyMs > 0
                ? $"PC {s.AvgPcLatencyMs:F1}ms · Disp {s.AvgDisplayLatencyMs:F1}ms"
                : $"Disp {s.AvgDisplayLatencyMs:F1}ms · CPU {s.CpuBusyPct:F0}%";
            bool healthyFlip = s.PctIndependentFlip >= 70.0;
            bool healthyDrv = totalErrs == 0;
            KpiFlipMode.Text = healthyFlip ? $"Indep Flip {s.PctIndependentFlip:F0}%" : (string.IsNullOrEmpty(s.DominantPresentMode) ? "Composed" : s.DominantPresentMode);
            KpiFlipMode.Foreground = (System.Windows.Media.Brush)FindResource(healthyDrv && healthyFlip ? "GreenBrush" : (!healthyDrv ? "DangerBrush" : "AmberBrush"));
            KpiHealthBorder.Background = (System.Windows.Media.Brush)FindResource(healthyDrv && healthyFlip ? "GreenSoftBrush" : (!healthyDrv ? "DangerSoftBrush" : "AmberSoftBrush"));
            KpiDriverErrs.Text = healthyDrv
                ? $"0 TDR · 0 WHEA · {s.DroppedFrames} drp"
                : $"{s.NvlddmkmErrors} nvlddmkm · {s.TdrResets} TDR · {s.WheaErrors} WHEA";
        }
        else
        {
            SessFpsStrip.Visibility = Visibility.Collapsed;
        }

        string coreTxt = s.ActiveGpuCoreMhz > 0 && Math.Abs(s.ActiveGpuCoreMhz - s.AvgGpuCoreMhz) >= 30
            ? $"{s.ActiveGpuCoreMhz:F0} MHz act ({s.MaxGpuCoreMhz:F0} pk)"
            : $"{s.AvgGpuCoreMhz:F0} MHz avg ({s.MaxGpuCoreMhz:F0} pk)";
        string pwrTxt = s.ActiveGpuPowerW > 0 && Math.Abs(s.ActiveGpuPowerW - s.AvgGpuPowerW) >= 8
            ? $"{s.ActiveGpuPowerW:F0}W act ({s.MaxGpuPowerW:F0}W pk)"
            : $"{s.AvgGpuPowerW:F0}W ({s.MaxGpuPowerW:F0}W pk)";
        string fanTxt = s.MaxFan3Rpm > 0 ? $"{s.MaxFan1Rpm}/{s.MaxFan2Rpm}/{s.MaxFan3Rpm}" : $"{s.MaxFan1Rpm}/{s.MaxFan2Rpm}";
        string pCoreTxt = s.MaxPCorePct > 0 ? $" · P-Pk {s.MaxPCorePct:F0}% · DPC {s.MaxDpcIsrPct:F1}%" : "";
        string memCtrlTxt = s.AvgGpuMemUtilPct > 0 ? $" · MC {s.AvgGpuMemUtilPct:F0}%" : "";
        string effTxt = s.FpsPerWatt > 0 ? $" · {s.FpsPerWatt:F2} FPS/W ({s.TotalGpuWh:F1} Wh)" : (s.TotalGpuWh > 0 ? $" · {s.TotalGpuWh:F1} Wh" : "");
        string errTxt = totalErrs > 0 ? $" · ⚠ {s.NvlddmkmErrors} nvlddmkm/{s.TdrResets} TDR" : " · 0 GPU Errs";

        LblSessStats.Text =
            $"GPU: {coreTxt} · {pwrTxt} · {s.AvgGpuTempC:F0}°C ({s.MaxGpuTempC:F0}°C pk) · VRAM {s.PeakVramGb:F1}/24G{memCtrlTxt}{effTxt}\n" +
            $"CPU: {s.AvgCpuTempC:F0}°C ({s.MaxCpuTempC:F0}°C pk){pCoreTxt} · Fans {fanTxt} RPM · PowerCap {s.PctPowerCapped:F0}% / Therm {s.PctThermalThrottled:F0}%{errTxt} · +{_selectedSession.RamFreedMb / 1024.0:F1}G RAM";
        LblSessHint.Text = _selectedSession.Diagnosis?.Recommendations?.Count > 0
            ? "Coach Hint: " + string.Join(" ", _selectedSession.Diagnosis.Recommendations)
            : "";
        DrawSparkline(_selectedSession);
    }

    /// <summary>
    /// The AI Coach sends the telemetry brief to a cloud AI model, so it runs only after the user confirms
    /// exactly what is sent (default answer: No).
    /// </summary>
    private static bool ConfirmAiCoachSend(string destination, bool viaClipboard)
    {
        string msg =
            $"The AI Coach sends a telemetry brief to a cloud AI model ({destination}). It contains:\n\n" +
            "  • hardware readings: GPU/CPU temperatures, clocks, power, fan speeds, GPU OC and EC power limits\n" +
            "  • the selected session: game name, profile, duration, FPS and frame-time statistics, driver errors\n" +
            "  • the power mode and the local diagnosis\n\n" +
            "It does not contain your computer name, account name, config file contents or tokens.\n" +
            (viaClipboard
                ? "\nThe brief is placed on the clipboard; Windows clipboard history or cloud clipboard sync may keep a copy.\n"
                : "") +
            "\nA copy is saved locally as latest_ai_brief.md ('gaming-mode clear-history' deletes it).\n\nSend it?";
        return MessageBox.Show(msg, "AI Coach: send telemetry to a cloud model?", MessageBoxButton.YesNo,
            MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes;
    }

    private void CopyBriefAndOpenAntigravity_Click(object sender, RoutedEventArgs e)
    {
        if (!ConfirmAiCoachSend("Antigravity / Gemini", viaClipboard: true)) return;
        var brief = DaemonClient.BuildAntigravityBrief(_cfg, _lastTelemetry, _selectedSession);
        try { Clipboard.SetText(brief); } catch { }
        TxtAiOutput.Text = brief;
        DaemonClient.OpenAntigravityApp();
        FooterSyncText.Text = "Telemetry brief copied to clipboard & saved to latest_ai_brief.md — paste in Antigravity (Ctrl+V)!";
    }

    private async void RunAgyAnalysis_Click(object sender, RoutedEventArgs e)
    {
        if (!ConfirmAiCoachSend("Gemini via the agy CLI", viaClipboard: false)) return;
        BtnRunAgy.IsEnabled = false;
        TxtAiOutput.Text = "Generating telemetry brief & querying Gemini via agy CLI (this takes ~10–25s)...";
        try
        {
            DaemonClient.BuildAntigravityBrief(_cfg, _lastTelemetry, _selectedSession);  // writes BriefPath
            var (ok, output) = await DaemonClient.RunAgyAnalysisAsync(GamingModeConfig.BriefPath);
            TxtAiOutput.Text = ok ? output : $"agy CLI note: {output}\n\nTip: Click 'Copy Telemetry Brief & Open Antigravity' to analyze directly in the Antigravity app.";
        }
        finally { BtnRunAgy.IsEnabled = true; }
    }

    private void OpenBriefFile_Click(object sender, RoutedEventArgs e)
    {
        DaemonClient.BuildAntigravityBrief(_cfg, _lastTelemetry, _selectedSession);
        try { Process.Start(new ProcessStartInfo(GamingModeConfig.BriefPath) { UseShellExecute = true }); } catch { }
    }

    // Detection & Logs Handlers
    private void BrowseGameRoot_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select a game library root folder" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
            TxtNewRoot.Text = (dlg.SelectedPath.TrimEnd('\\') + "\\").ToLowerInvariant();
    }

    private async void AddGameRoot_Click(object sender, RoutedEventArgs e)
    {
        var val = (TxtNewRoot.Text ?? "").Trim().ToLowerInvariant();
        if (string.IsNullOrWhiteSpace(val) || _cfg.GamePathRoots.Contains(val, StringComparer.OrdinalIgnoreCase)) return;
        _cfg.GamePathRoots.Add(val); TxtNewRoot.Text = ""; BindConfigToUi(); await SaveAndSyncAsync();
    }

    private async void RemoveGameRoot_Click(object sender, RoutedEventArgs e)
    {
        if (LstGameRoots.SelectedItem is string s) { _cfg.GamePathRoots.RemoveAll(x => x.Equals(s, StringComparison.OrdinalIgnoreCase)); BindConfigToUi(); await SaveAndSyncAsync(); }
    }

    private async void AddExtraExe_Click(object sender, RoutedEventArgs e)
    {
        var val = (TxtNewExe.Text ?? "").Trim().ToLowerInvariant();
        if (string.IsNullOrWhiteSpace(val)) return;
        if (!val.EndsWith(".exe")) val += ".exe";
        if (_cfg.ExtraGameExes.Contains(val, StringComparer.OrdinalIgnoreCase)) return;
        _cfg.ExtraGameExes.Add(val); TxtNewExe.Text = ""; BindConfigToUi(); await SaveAndSyncAsync();
    }

    private async void RemoveExtraExe_Click(object sender, RoutedEventArgs e)
    {
        if (LstExtraExes.SelectedItem is string s) { _cfg.ExtraGameExes.RemoveAll(x => x.Equals(s, StringComparison.OrdinalIgnoreCase)); BindConfigToUi(); await SaveAndSyncAsync(); }
    }

    private async void AddIgnoreAppId_Click(object sender, RoutedEventArgs e)
    {
        if (int.TryParse((TxtNewAppId.Text ?? "").Trim(), out int id) && id > 0 && !_cfg.IgnoreSteamAppIds.Contains(id))
        { _cfg.IgnoreSteamAppIds.Add(id); TxtNewAppId.Text = ""; BindConfigToUi(); await SaveAndSyncAsync(); }
    }

    private async void RemoveIgnoreAppId_Click(object sender, RoutedEventArgs e)
    {
        if (LstIgnoreAppIds.SelectedItem is string s && int.TryParse(s, out int id)) { _cfg.IgnoreSteamAppIds.Remove(id); BindConfigToUi(); await SaveAndSyncAsync(); }
    }

    private void RefreshLog_Click(object sender, RoutedEventArgs e) => TxtLog.Text = DaemonClient.TailLog();
    private void OpenConfig_Click(object sender, RoutedEventArgs e)
    {
        var path = GamingModeConfig.ConfigPath;
        if (!File.Exists(path)) { ShowResult(ResultLevel.Warning, $"config.json does not exist yet ({path}); change any setting to create it."); return; }
        try { Process.Start(new ProcessStartInfo(path) { UseShellExecute = true }); }
        catch (Exception ex) { ShowResult(ResultLevel.Error, $"Could not open config.json: {ex.Message}"); }
    }

    private void OpenLogFolder_Click(object sender, RoutedEventArgs e)
    {
        var dir = Path.GetDirectoryName(GamingModeConfig.LogPath)!;
        if (!Directory.Exists(dir)) { ShowResult(ResultLevel.Warning, $"The log folder does not exist yet ({dir}); the daemon creates it on start."); return; }
        try { Process.Start(new ProcessStartInfo("explorer.exe", dir) { UseShellExecute = true }); }
        catch (Exception ex) { ShowResult(ResultLevel.Error, $"Could not open the log folder: {ex.Message}"); }
    }

    private async void RestartDaemon_Click(object sender, RoutedEventArgs e)
    {
        ShowResult(ResultLevel.Warning, $"Restarting {DaemonClient.DaemonTaskName}...");
        int oldPid = (await DaemonClient.GetStatusAsync())?.DaemonPid ?? 0;
        var (started, note) = await Task.Run(DaemonClient.RestartDaemonTask);
        if (!started)
        {
            ShowResult(ResultLevel.Error, $"Daemon not restarted: {note}");
            return;
        }
        // schtasks accepted the run; success only once a new daemon process answers on the pipe.
        DaemonStatusDto? status = null;
        for (int i = 0; i < 16; i++)
        {
            await Task.Delay(500);
            status = await DaemonClient.GetStatusAsync();
            if (status != null && (oldPid == 0 || status.DaemonPid != oldPid)) break;
            status = null;
        }
        await RefreshLiveStateAsync(includeDryRun: true);
        await RefreshTelemetryAsync();
        TxtLog.Text = DaemonClient.TailLog();
        if (status != null)
            ShowResult(ResultLevel.Success, "Daemon restarted & connected.");
        else
            ShowResult(ResultLevel.Warning, $"The task was started but no new daemon answered within 8 s{(note != "" ? $" ({note})" : "")}. Check the log below.");
    }
}
