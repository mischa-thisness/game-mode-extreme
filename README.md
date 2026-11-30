# Game Mode Extreme v3

> **Game-only Windows 11 lockdown daemon, Light Multitask Mode, 3-Layer Auto-Classifier, zero-injection PresentMon ETW FPS/latency Flight Recorder, NVAPI VF-curve overclocking, Lenovo EC power/fan control, and a native Win11 Fluent/Mica WPF Control Center.**

Unlike Windows' built-in Game Mode (which mostly defers updates and tweaks OS scheduling hints), **Game Mode Extreme** leaves your desktop completely untouched while Steam/Epic/GOG/Xbox launchers sit open all day—then automatically applies either **Full Extreme Lockdown** for demanding AAA/competitive titles or **Light Multitask Mode** for lightweight indie/strategy/roguelike games where you want Chrome, IDEs, dual monitors, and desktop audio to stay open.

---

## Key Features

### 1. Three Per-Game Execution Tiers (With Automatic Multi-Game Precedence)
- **Full Extreme Lockdown (AAA / Competitive / Heavy 3D):**
  - Isolates your primary external monitor via Win32 CCD (saving & faithfully restoring exact 2- or 3-display layouts on quit, guarded against active Apollo/Sunshine remote streams).
  - Gracefully closes selected heavy desktop apps (Chrome with Restart Manager `--restore-last-session`, Electron apps, IDEs, tray overlays, WSearch, VPN exit node) and restores them cleanly at Medium Integrity on exit.
  - Switches all CoreAudio roles (`Console`, `Multimedia`, `Communications`) to your gaming headset/mic and restores your desktop audio on quit.
  - Applies NVIDIA NVAPI P0 core/VRAM offsets + flat VF-curve voltage capping, optional Lenovo EC power limits/fans, Arrow Lake E-core launcher pinning, game `HIGH_PRIORITY_CLASS`, Windows key / touchpad locks, and a one-shot Standby RAM purge.
- **Light Multitask Mode (Indies / Deckbuilders / Puzzle / Tactics):**
  - Keeps **all desktop apps, Chrome, IDEs, voice dictation, dual displays, desktop audio, VPN exit node, Windows key, and touchpad 100% open and untouched**.
  - Switches thermal power mode (default `balance`, restoring your prior mode on exit) and records full 1 Hz NVML + E-core PresentMon ETW telemetry.
- **Bypass Completely (`skip_lockdown`):**
  - Completely ignores a game (zero power change, zero lockdown, zero telemetry).
- **Live Tier Switching:** If you launch a heavy AAA title while a Light Multitask game is open, the daemon saves the light session and automatically upgrades to **Full Lockdown**, then restores your desktop and returns to **Light Multitask** once the heavy game exits.

### 2. 3-Layer Auto-Classifier (Zero-Maintenance Future Games)
When you install and launch a brand-new unprofiled game:
1. **Layer 1 — Instant Offline Static Fingerprint (< 5 ms, Day 1):**
   - **Full Extreme:** Install size **≥ 10 GB**, or exact heavy markers (`nvngx_dlss*.dll`, `sl.dlss*.dll`, `amd_fidelityfx*.dll`, `ffx_fsr*.dll`, `libxess*.dll`, `*-Win64-Shipping.exe`, `EasyAntiCheat`/`BattlEye`/`vgc`, or `dstorage.dll` ≥ 1.5 GB).
   - **Light Multitask:** Install size **≤ 4 GB** with zero heavy markers (or lightweight 2D engines: LÖVE2D, Godot `.pck`, GameMaker, RPG Maker, Ren'Py).
   - **Borderline (4–10 GB):** Safe-first **Light Multitask** so new games never kill your desktop on first launch.
2. **Layer 2 — Async Background Steam Store Metadata Cache:**
   - Queries Steam Store `appdetails` asynchronously in the background (never blocking launch) and caches `min_gpu_tier`, `min_ram_gb`, and genres/categories locally in `%USERPROFILE%\.local\state\gaming-mode\steam_meta_cache.json`.
3. **Layer 3 — Closed-Loop Post-Session Telemetry + Windows 11 Toast:**
   - After **≥ 45 seconds** of active recorded gameplay, actual NVML GPU wattage/utilization/VRAM + Arrow Lake P-core utilization empirically confirms or promotes auto-classified profiles (`Full Extreme`, `CPU Sim Boost`, or `Light Multitask`) for the **next launch** and notifies you via a non-intrusive Windows 11 Toast.
   - **Manual Ownership Lock:** Selecting any preset or saving manually in **Per-Game Profiles** sets `auto_classified: false` and permanently prevents auto-overwrites.

### 3. Zero-FPS-Cost, Anti-Cheat-Safe Kernel ETW Telemetry
- Uses Intel-signed `PresentMon-2.3.1-x64.exe` via Windows Kernel ETW (**no DLL injection**), pinned strictly to Efficiency Cores at `BELOW_NORMAL_PRIORITY_CLASS`, streaming CSV over stdout (zero disk writes during gameplay).
- Captures: Avg & Displayed FPS (with DLSS Frame Gen detection), 1% & 0.1% Lows, P95/P99/P99.9 frametimes, stutter/hitch count, animation error, GPU Busy % vs CPU Busy %, Display / Render / Reflex PC / Click-to-Photon latency, `PresentMode` / Independent Flip %, direct `nvml.dll` (`0.017 ms/sample`) temps/clocks/TGP/GDDR7 MemCtrl%/PCIe/Wh energy (`FPS/W`), `NtQuerySystemInformation` per-core P/E-core & DPC/ISR %, triple-fan EC telemetry, and post-session `wevtutil` `nvlddmkm` / Display 4101 TDR / WHEA error counts.

---

## Architecture

| Layer | Location | Role |
|---|---|---|
| **Native WPF Control Center** | `App.xaml`, `UI/`, `Models/`, `Services/` | 7-page Windows 11 Fluent/Mica settings, OC, per-game profiles, live telemetry & AI Coach (`GameModeExtreme.exe`) |
| **Elevated Lockdown Daemon** | `daemon/gaming_mode_watcher.py` | `OFF <-> MULTITASK <-> LOCKDOWN` state machine via `\LegionGamingModeWatcher` (`InteractiveToken`, Named Pipe `\\.\pipe\LegionGamingMode_v2`) |
| **3-Layer Auto-Classifier** | `daemon/gaming_auto_classifier.py` | Offline disk/binary fingerprinting, async Steam Store metadata cache, Layer 3 telemetry promotion & WinRT Toast helper |
| **Hardware & ETW Telemetry** | `daemon/gaming_telemetry_hw.py` | Direct `nvml.dll`, `NtQuerySystemInformation` hybrid P/E-core + DPC sampler, PresentMon ETW collector, dynamic Steam library discovery, post-session TDR/WHEA audit |
| **Lenovo EC & NVAPI Helper** | `daemon/gaming_hw_helper.ps1` | `LENOVO_OTHER_METHOD` WMI triple-fan/power-limit control + NVAPI `SetClockBoostTable` flat VF-curve voltage capping |
| **CoreAudio Endpoint Helper** | `daemon/gaming_audio_helper.ps1` | Multi-role Console/Multimedia/Communications switch & exact restore |
| **CLI & Installer** | `daemon/gaming-mode.ps1`, `daemon/gaming-mode.cmd`, `scripts/install.ps1` | Zero-UAC Named Pipe CLI & one-command setup |

---

## Requirements

- **OS:** Windows 11 (x64)
- **Runtime:** Python 3.10+ (`pythonw.exe` on PATH) and [.NET 8 Desktop Runtime](https://dotnet.microsoft.com/en-us/download/dotnet/8.0) (.NET 8 SDK to build from source)
- **Optional Integrations (auto-detected, gracefully skipped if absent):**
  - **NVIDIA Driver (`nvml.dll`)** — GPU telemetry; NVAPI OC uses `NvAPIWrapper.dll` (bundled with Lenovo Legion Toolkit)
  - **[Lenovo Legion Toolkit](https://github.com/BartoszCichecki/LenovoLegionToolkit)** (`llt.exe`) — power mode switching, Win-key/touchpad locks, and Legion EC WMI sensor/power-limit control
  - **PresentMon 2.3.1** (via RTSS `PresentMonDataProvider` or NVIDIA FrameView SDK) — zero-injection ETW FPS/frametime/latency capture

---

## Quickstart

```powershell
# 1. Clone the repository
git clone https://github.com/mischa-thisness/game-mode-extreme.git
cd game-mode-extreme

# 2. Deploy daemon scripts, seed config.json, and build publish\GameModeExtreme.exe
.\scripts\install.ps1

# 3. (Optional, Administrator PowerShell) Register & start the elevated background daemon
.\scripts\install.ps1 -SkipBuild -RegisterTask
```

Add `%USERPROFILE%\.local\bin` to your User `PATH`, then launch the Control Center or use the CLI:

```powershell
gaming-mode ui                 # Open native Windows 11 Control Center
gaming-mode status             # Live state (OFF / MULTITASK / LOCKDOWN), games & displays
gaming-mode dry-run            # Preview what Full Lockdown & Light Multitask will do (no changes)
gaming-mode auto-classify      # Run 3-Layer Auto-Classifier across unprofiled installed games
gaming-mode classify-preview   # Preview heuristic classifications across your library (read-only)
gaming-mode telemetry          # Live NVML GPU, CPU/EC fans, RAM & GPU OC readout
gaming-mode sessions           # List recorded sessions & bottleneck diagnoses
gaming-mode toggle | on | off  # Manual lockdown override / desktop restore
gaming-mode reload             # Live-reload %USERPROFILE%\.config\gaming-mode\config.json
```

### Developer Sync & Build Commands

```powershell
# Build single-file WPF Control Center -> publish\GameModeExtreme.exe
dotnet publish -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -o publish

# Sync daemon scripts between repo (daemon\) and live runtime (%USERPROFILE%\.local\bin)
.\scripts\sync-daemon.ps1 -Direction pull                  # live -> repo (before committing)
.\scripts\sync-daemon.ps1 -Direction deploy -RestartDaemon # repo -> live & restart task
```

---

## Hardware Guardrails & Disclaimers

- **Overclocking & EC Power Limits Are Optional and Hardware-Specific:** GPU NVAPI OC offsets and Lenovo WMI custom power limits (`gaming_hw_helper.ps1`) are tested on a **Lenovo Legion Pro 7 16IAX10H (83F5 BIOS, Core Ultra 9 275HX, RTX 5090 Laptop 175 W)** and include hard driver safety clamps, but silicon varies per unit. Start with `gpu_oc_enabled: false` and `custom_power_limits_enabled: false` and tune incrementally using the built-in telemetry & `nvlddmkm`/TDR/WHEA error audit.
- **RTX 5090 Laptop (`GB203`) Note:** Keep `lock_vram_p0: false` — calling `nvmlDeviceSetMemoryLockedClocks` triggers a mobile driver 125 W TGP fallback (`-50 W`). Disable Lenovo Legion Toolkit's `gpu_oc.json` if using Game Mode Extreme's per-game NVAPI VF curve.
- **Lenovo `83F5` BIOS Note:** `godmode` (`0xFF`) defaults GPU cTGP/DB to `95 W + 15 W`; `gaming_hw_helper.ps1` unlocks full `150 W cTGP + 25 W DB` (`175 W`) + `135 W` cross-power (`0x02040000`) automatically. Full-Speed Fan Boost (`0x04020000=1`) requires `godmode` (`0xFF`); normal gaming uses native `extreme` (`0xE0`).
- **Optional Sovereign Desktop App Toggles:** Apps & Services includes toggles for third-party and companion tray tools (Chrome, PowerToys, Raycast, 1Password, Beeper, Apollo/Sunshine, Tailscale exit node, plus optional companion utilities); any app not installed on your system is silently skipped.

---

## License

Released under the [MIT License](LICENSE).
