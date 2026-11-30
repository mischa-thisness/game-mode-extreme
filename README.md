# Game Mode Extreme v3.1

> **Windows 11 game-only lockdown daemon, Light Multitask Mode, 3-Layer Auto-Classifier, zero-injection PresentMon ETW FPS/latency Flight Recorder, NVAPI VF-curve overclocking, Lenovo EC power/fan control, and a native Win11 Fluent/Mica WPF Control Center.**

Unlike Windows' built-in Game Mode (which defers updates and gives OS scheduling hints), **Game Mode Extreme** leaves your desktop completely untouched while game launchers stay open all day—then automatically engages either **Full Extreme Lockdown** for demanding 3D/AAA/competitive games or **Light Multitask Mode** for lightweight indie, roguelike, deckbuilder, puzzle, and tactics games where you want Chrome, dual monitors, voice dictation, and desktop apps to stay open.

> **Built for Lenovo Legion Pro 7 (16IAX10H / 83F5 BIOS, Core Ultra 9 275HX, RTX 5090 Laptop), portable to Windows 11:** The core game watcher, Win32 CCD display isolation, CoreAudio endpoint switching, NVML telemetry, PresentMon ETW capture, Light Multitask Mode, and 3-Layer Auto-Classifier work on standard Windows 11 x64 PCs. Lenovo EC WMI power/fan tuning, `llt.exe` power-mode switches, and `NvAPIWrapper.dll` OC are auto-detected and gracefully skipped on non-Legion systems; some WPF labels still reflect the reference Legion Pro 7 hardware.

---

## How It Works

### 1. Three Per-Game Execution Tiers & Multi-Game Precedence
- **Full Extreme Lockdown (AAA / Competitive / Heavy 3D):**
  - **Display Isolation:** Snapshots your exact active Win32 CCD display topology (`QueryDisplayConfig`), isolates your primary external physical monitor (disabling built-in laptop panels and idle virtual displays), guards against mid-session display wakeups, and restores the exact multi-monitor layout on exit. Automatically skipped when undocked or when Apollo/Sunshine is actively streaming (checked via live UDP/RTSP socket ownership).
  - **App & Service Pause + Medium-Integrity Restore:** Gracefully shuts down selected desktop apps and services—Chrome (via Windows Restart Manager `WM_QUERYENDSESSION`/`WM_ENDSESSION` so tabs restore with `--restore-last-session`), PowerToys, Raycast, 1Password, Beeper Desktop, Windows Search (`WSearch`), `adb.exe`, `CrossDeviceResume.exe`, Apollo (`ApolloService`), Tailscale exit node, plus optional companion tray utilities (`Antigravity`, `Hex`, `BeamWin`, `WarpKMWin`, `KeySightWin`, `DeskLuxWin`, `PixelWin`, `SpaceWin`). Any app not running/installed is skipped, and stopped desktop apps are relaunched at **Medium Integrity** on exit by duplicating `explorer.exe`'s primary token (`CreateProcessWithTokenW`).
  - **CoreAudio Routing:** Switches all three Windows audio roles (`Console`, `Multimedia`, `Communications`) to your configured headset/mic (skipped if unplugged) and restores exact per-role defaults on exit.
  - **Hardware & OS Tuning:** Optional Lenovo Legion Toolkit power mode (`extreme` / `godmode` / `performance` / `balance` / `quiet`), Lenovo WMI custom CPU power limits & triple-fan boost, NVIDIA NVAPI P0 core/VRAM OC + flat VF-curve voltage cap, Windows key & touchpad locks, one-shot Windows Standby RAM purge (`NtSetSystemInformation`), game `HIGH_PRIORITY_CLASS`, and pinning Steam/Epic launcher processes to hybrid CPU Efficiency Cores (when E-cores are present).
- **Light Multitask Mode (`multitask_mode: true`):**
  - Starts from a clean non-disruptive base (`LIGHT_MULTITASK_ACTIONS` / `LIGHT_MULTITASK_TUNING`) that keeps **all desktop apps, Chrome, dual displays, desktop audio, Tailscale exit node, Windows key, touchpad, and `GameModeExtreme.exe` itself 100% open and untouched**, with no GPU OC, standby RAM purge, or priority changes.
  - Switches Lenovo thermal power mode (default `balance`, restoring your prior mode on quit) and records full 1 Hz NVML + PresentMon ETW telemetry.
- **Bypass Completely (`skip_lockdown: true`):**
  - Completely ignores a game (no power switch, no lockdown, no telemetry).
- **Automatic Multi-Game Precedence (`Full Lockdown > Light Multitask > Bypass`):**
  - Launching a heavy game while a Light Multitask game is open automatically saves the light telemetry session and upgrades to **Full Lockdown**. When the heavy game exits, your full desktop restores and the daemon transitions smoothly back into **Light Multitask** for any remaining light game.

### 2. 3-Layer Auto-Classifier (For Newly Installed / Unprofiled Games)
When a game has no manual entry in `config.json`:
1. **Layer 1 — Instant Offline Static Fingerprint (< 5 ms, Day 1):**
   - **Full Extreme:** Install size **≥ 10 GB**, OR exact heavy binary markers (`nvngx_dlss*.dll`, `sl.dlss*.dll`, `amd_fidelityfx*.dll`, `ffx_fsr*.dll`, `libxess*.dll`, `nvrtum64.dll`, `sl.reflex.dll`, `*-Win64-Shipping.exe`, `EasyAntiCheat*`, `BEService.exe`, `battleye.dll`, `vgc.exe`), OR DirectStorage (`dstorage.dll` / `dstoragecore.dll`) at **≥ 1.5 GB**.
   - **Light Multitask:** Install size **≤ 4 GB** with zero heavy markers (unless cached Steam metadata indicates a high-tier GPU requirement). Detected lightweight engines (LÖVE2D, Godot `.pck`, GameMaker, RPG Maker, Ren'Py, Unity, FNA/MonoGame, Java/LWJGL) are logged in the provenance reason.
   - **Borderline (4–10 GB, no hard heavy markers) or unknown size:** Uses cached Layer 2 Steam metadata if available; otherwise defaults **safe-first to Light Multitask** so a new game never disrupts your desktop on first launch.
2. **Layer 2 — Async Background Steam Store Metadata Cache (Zero Launch Blocking):**
   - Runs in a background thread at daemon startup and every 30 minutes (or via `gaming-mode auto-classify`), querying Steam's public `store.steampowered.com/api/appdetails` endpoint once per uncached AppID (30-day TTL) and caching `min_gpu_tier` (`high`/`mid`/`low`/`integrated`), `min_ram_gb`, genres, and categories in `%USERPROFILE%\.local\state\gaming-mode\steam_meta_cache.json`.
3. **Layer 3 — Closed-Loop Post-Session Telemetry + Windows 11 Toast:**
   - On game exit, if an auto-classified session recorded **≥ 45 seconds** of telemetry, the daemon checks measured hardware load:
     - **Full Extreme:** Active GPU **≥ 95 W**, OR active GPU util **≥ 70%**, OR peak VRAM **≥ 6 GB**.
     - **CPU Sim Boost (Full Lockdown, stock GPU):** Active GPU util **< 60%**, peak single P-core **≥ 85%**, AND avg P-core **≥ 35%**.
     - **Light Multitask:** Active GPU **< 50 W**, active GPU util **< 40%**, peak VRAM **< 4 GB**, AND peak P-core **< 75%**.
     - **Gray zone** (values in between): leaves the current classification untouched to prevent thrashing.
   - When the tier **changes**, the daemon updates `config.json` for the **next launch** and dispatches a non-intrusive Windows 11 Toast (Medium Integrity via `explorer.exe` token, zero focus hijack). Same-tier confirmations silently upgrade provenance to Layer 3 without toast spam.
   - **Manual Ownership Lock:** Clicking any preset or saving a profile manually in **Per-Game Profiles** writes `auto_classified: false` and permanently locks that game against auto-overwrites.

### 3. Zero-Injection Kernel ETW Telemetry & Black Box Flight Recorder
- **Frame & Latency Capture:** Launches Intel-signed PresentMon via Windows Kernel ETW (**no DLL injection**, anti-cheat safe), pinned dynamically to hybrid Efficiency Cores (via `GetLogicalProcessorInformationEx`, skipped on non-hybrid CPUs) at `BELOW_NORMAL_PRIORITY_CLASS`, streaming CSV directly over stdout (PresentMon writes no CSV files; desktop/tray apps are excluded so FPS locks onto the game).
- **1 Hz Hardware Polling + 5s EC Polling:** Samples `nvml.dll` in-process (GPU temp, watts, enforced TGP limit, core/VRAM clocks, GPU & GDDR7 memory-controller util, P-state, PCIe Gen/Width, NVENC/NVDEC, energy Wh / `FPS/W`, throttle flags) and `NtQuerySystemInformation` (per-core P/E-core utilization & kernel DPC+ISR %) at 1 Hz, plus Lenovo EC WMI (`LENOVO_OTHER_METHOD` triple-fan RPM + CPU/IC temps) every 5 seconds.
- **Crash-Safe Buffering & Driver Health Audit:** Checkpoints a lightweight live buffer (`active_live_session.json`) every 15 seconds while recording, saves a complete session report JSON to `%USERPROFILE%\.local\state\gaming-mode\sessions\` on exit, and runs a one-shot post-session `wevtutil` audit counting `nvlddmkm` (Event 13/14/153), Display TDR (4101), and WHEA hardware errors strictly inside the session window.

---

## Game Detection vs. Profile Catalog Scope

- **Runtime Game Detection (`detect_active_games_detailed`):** Watches Steam's `HKCU\Software\Valve\Steam\RunningAppID` plus running executables under `game_path_roots` (`\steamapps\common\`, `\epic games\`, `\xboxgames\`, `\gog galaxy\games\`, `\ubisoft game launcher\games\`, `\ea games\`, plus any custom folders or `extra_game_exes` you add in **Detection & Logs**). Also maps running process paths back to installed Steam game directories so ignored AppIDs never slip through and non-obvious executables (e.g., `Lightning.exe` for Opus Magnum) resolve to the right Steam profile.
- **Per-Game Profiles Catalog (`discover_installed_games`):** Auto-discovers all installed **Steam** libraries across drives via `HKCU\Software\Valve\Steam\SteamPath` + `libraryfolders.vdf` (plus `D:\Games\Epic` if present). Non-Steam games can also be matched via `exe:<name>.exe` or `dir:<folder>` keys in `config.json`.

---

## Architecture

| Layer | Location | Role |
|---|---|---|
| **Native WPF Control Center** | `App.xaml`, `UI/`, `Models/`, `Services/` | 7-page Windows 11 Fluent/Mica settings, OC, per-game profiles, live telemetry sparklines & AI brief exporter (`GameModeExtreme.exe`) |
| **Elevated Lockdown Daemon** | `daemon/gaming_mode_watcher.py` | `OFF <-> MULTITASK <-> LOCKDOWN` state machine via `\LegionGamingModeWatcher` (`InteractiveToken`, Named Pipe `\\.\pipe\LegionGamingMode_v2` with Authenticated Users R/W ACL for zero-UAC CLI/UI control) |
| **3-Layer Auto-Classifier** | `daemon/gaming_auto_classifier.py` | Offline disk/binary fingerprinting, async Steam Store metadata cache, Layer 3 telemetry self-correction & WinRT Toast helper |
| **Hardware & ETW Telemetry** | `daemon/gaming_telemetry_hw.py` | Direct `nvml.dll`, `NtQuerySystemInformation` hybrid P/E-core + DPC sampler, PresentMon ETW collector, dynamic Steam library discovery & post-session TDR/WHEA audit |
| **Lenovo EC & NVAPI Helper** | `daemon/gaming_hw_helper.ps1` | `LENOVO_OTHER_METHOD` WMI triple-fan/power-limit control + NVAPI `SetClockBoostTable` flat VF-curve voltage capping |
| **CoreAudio Endpoint Helper** | `daemon/gaming_audio_helper.ps1` | COM `IMMDeviceEnumerator` / `IPolicyConfig` multi-role switch & exact restore |
| **CLI & Installer** | `daemon/gaming-mode.ps1`, `daemon/gaming-mode.cmd`, `scripts/install.ps1` | Named Pipe CLI & setup scripts |

---

## Requirements

- **OS:** Windows 11 (x64)
- **Runtime:** Python 3.10+ (`pythonw.exe` on `PATH`) and [.NET 8 Desktop Runtime](https://dotnet.microsoft.com/en-us/download/dotnet/8.0) (.NET 8 SDK to build from source)
- **Elevation (for the background daemon):** Required for Win32 `SetDisplayConfig`, Windows service/task control, Kernel ETW PresentMon, Standby RAM purge, and Lenovo WMI EC access. Registering `\LegionGamingModeWatcher` with `RunLevel Highest` lets both the WPF UI and `gaming-mode` CLI control the daemon over Named Pipe with **zero UAC prompts**.
- **Optional Integrations (auto-detected, skipped cleanly if not installed):**
  - **NVIDIA Driver (`nvml.dll`)** — GPU telemetry.
  - **[Lenovo Legion Toolkit](https://github.com/BartoszCichecki/LenovoLegionToolkit)** (`C:\Program Files\LenovoLegionToolkit\llt.exe` & `NvAPIWrapper.dll`) — power-mode switching, Win-key/touchpad locks, and NVAPI GPU OC.
  - **PresentMon** — auto-detected at:
    - `C:\Program Files (x86)\RivaTuner Statistics Server\Plugins\Client\PresentMonDataProvider\PresentMon-2.3.1-x64.exe` (or `PresentMon-1.10.0-x64.exe`)
    - `C:\Program Files\NVIDIA Corporation\FrameViewSDK\bin\PresentMon_x64.exe`

---

## Quickstart

```powershell
# 1. Clone the repository
git clone https://github.com/mischa-thisness/game-mode-extreme.git
cd game-mode-extreme

# 2. Deploy daemon scripts to %USERPROFILE%\.local\bin, seed a safe stock config.json, and build publish\GameModeExtreme.exe
.\scripts\install.ps1

# 3. Register & start the elevated background daemon (run in Administrator PowerShell)
.\scripts\install.ps1 -SkipBuild -RegisterTask
```

> Or grab the prebuilt bundle from [Releases](https://github.com/mischa-thisness/game-mode-extreme/releases), extract it, and run `.\scripts\install.ps1 -SkipBuild -RegisterTask` from an elevated PowerShell window.

Add `%USERPROFILE%\.local\bin` to your User `PATH`, then use the UI or CLI:

```powershell
gaming-mode ui                 # Open native Windows 11 Control Center
gaming-mode status             # Live state (OFF / MULTITASK / LOCKDOWN), games & displays
gaming-mode dry-run            # Preview what Full Lockdown & Light Multitask will do (no changes)
gaming-mode auto-classify      # Run 3-Layer Auto-Classifier across unprofiled installed games
gaming-mode classify-preview   # Preview heuristic classifications across your library (read-only)
gaming-mode telemetry          # Live NVML GPU, CPU/EC fans, RAM & GPU OC readout
gaming-mode sessions           # List recorded sessions & bottleneck diagnoses
gaming-mode purge-ram          # Run one-shot Windows Standby RAM purge right now
gaming-mode toggle | on | off  # Manual lockdown override / desktop restore
gaming-mode reload             # Live-reload %USERPROFILE%\.config\gaming-mode\config.json
gaming-mode log                # Tail recent watcher daemon log entries
gaming-mode json <cmd>         # Raw JSON output for any IPC command
```

### Developer Sync & Build Commands

```powershell
# Build single-file WPF Control Center -> publish\GameModeExtreme.exe
dotnet publish -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -o publish

# Sync daemon scripts between repo (daemon\) and live runtime (%USERPROFILE%\.local\bin)
.\scripts\sync-daemon.ps1 -Direction pull                  # live -> repo (daemon scripts only; add -IncludeConfig to pull config)
.\scripts\sync-daemon.ps1 -Direction deploy -RestartDaemon # repo -> live & restart \LegionGamingModeWatcher
```

---

## Hardware Guardrails & Disclaimers

- **Overclocking & EC Power Limits Are Optional and Off by Default in `config.example.json`:** GPU NVAPI OC offsets (`gaming_hw_helper.ps1`, clamped to `-250..+550 MHz` core / `-500..+2200 MHz` mem / `750..1050 mV` cap) and Lenovo WMI custom limits were tuned on a **Lenovo Legion Pro 7 16IAX10H (83F5 BIOS, Core Ultra 9 275HX, RTX 5090 Laptop 175 W)**. Silicon and BIOS IDs vary—keep `gpu_oc_enabled: false` and `custom_power_limits_enabled: false` until you test incrementally and watch the post-session `nvlddmkm`/TDR/WHEA error counters.
- **RTX 5090 Laptop (`GB203`) Note:** Keep `lock_vram_p0: false` — calling `nvmlDeviceSetMemoryLockedClocks` triggers a mobile driver 125 W TGP fallback (`-50 W`). Disable Lenovo Legion Toolkit's `gpu_oc.json` if using Game Mode Extreme's per-game NVAPI VF curve.
- **Lenovo `83F5` BIOS Note:** `godmode` (`0xFF`) defaults GPU cTGP/DB to `95 W + 15 W`; `gaming_hw_helper.ps1` unlocks `150 W cTGP + 25 W DB` (`175 W`) + `135 W` cross-power (`0x02040000`) automatically when Custom EC Power Limits are enabled. Full-Speed Fan Boost (`0x04020000=1`) requires `godmode` (`0xFF`); normal gaming uses native `extreme` (`0xE0`).
- **Audio Defaults:** `config.example.json` defaults headphone routing to `"Headphones (Realtek(R) Audio)"` and `"Microphone (Realtek(R) Audio)"` (pick your own devices in **Display, Audio & Power**; switching is skipped automatically if the configured device isn't active/plugged in).

---

## License

Released under the [MIT License](LICENSE).
