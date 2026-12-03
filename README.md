<!-- sovereign-studio:hero:start -->
<p align="center">
  <img src="docs/assets/hero-banner.png" alt="Game Mode Extreme — WINDOWS 11 PERFORMANCE DAEMON" width="100%" />
</p>
<!-- sovereign-studio:hero:end -->

# Game Mode Extreme (v3.2.0)

[![Release](https://img.shields.io/github/v/release/mischa-thisness/game-mode-extreme?style=flat-square)](https://github.com/mischa-thisness/game-mode-extreme/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/mischa-thisness/game-mode-extreme/ci.yml?style=flat-square&label=CI)](https://github.com/mischa-thisness/game-mode-extreme/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%2011%20x64-0078D4?style=flat-square)](#quick-start)
[![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP%20%26%20Stdio-6E56CF?style=flat-square)](#ai-agent--mcp-integration)
[![Local-first](https://img.shields.io/badge/Data-Local--first-16A34A?style=flat-square)](#safety--security-model)

**Windows 11 game-only lockdown daemon, Light Multitask Mode, 3-Layer Auto-Classifier, zero-injection PresentMon ETW FPS/latency Flight Recorder, NVAPI VF-curve overclocking, Lenovo EC power/fan control, native Fluent/Mica WPF Control Center, and an embedded Streamable HTTP + stdio MCP / REST v1 / OpenAPI 3.1 / SSE AI agent server.**

[Highlights](#highlights) · [What Your AI Agent Can Do](#what-your-ai-agent-can-do-example-prompts) · [AI Agent & MCP](#ai-agent--mcp-integration) · [How It Works](#how-it-works) · [Architecture](#architecture--repository-layout) · [Quick Start](#quick-start) · [Configuration](#configuration) · [Safety & Security](#safety--security-model) · [Documentation](#documentation)

Unlike Windows' built-in Game Mode (which defers updates and gives OS scheduling hints), **Game Mode Extreme** leaves your desktop completely untouched while game launchers stay open all day—then automatically engages either **Full Extreme Lockdown** for demanding 3D/AAA/competitive games or **Light Multitask Mode** for lightweight indie, roguelike, deckbuilder, puzzle, and tactics games where you want Chrome, dual monitors, voice dictation, and desktop apps to stay open.

> **Built for Lenovo Legion Pro 7 (16IAX10H / 83F5 BIOS, Core Ultra 9 275HX, RTX 5090 Laptop), portable to Windows 11:** The core game watcher, embedded MCP/REST/SSE server, Win32 CCD display isolation, CoreAudio endpoint switching, NVML telemetry, PresentMon ETW capture, Light Multitask Mode, and 3-Layer Auto-Classifier work on standard Windows 11 x64 PCs. Lenovo EC WMI power/fan tuning, `llt.exe` power-mode switches, and `NvAPIWrapper.dll` OC are auto-detected and gracefully skipped on non-Legion systems.

---

<!-- sovereign-studio:showcase:start -->
## Visual Showcase

<p align="center">
  <img src="docs/assets/showcase-desktop.png" alt="Game Mode Extreme Visual Showcase" width="100%" />
</p>

<details>
<summary><strong>More Views: Overclocking, EC Fan Curves &amp; PresentMon ETW Flight Recorder</strong></summary>

<p align="center">
  <img src="docs/assets/showcase-telemetry.png" alt="Overclocking and Telemetry Control Center Tabs" width="100%" />
</p>
</details>
<!-- sovereign-studio:showcase:end -->

---

## Highlights

- **AI-Native / Full MCP Controllability (Zero Dependencies):**
  - **Embedded Streamable HTTP MCP (`http://127.0.0.1:18440/mcp`):** Built directly into `\LegionGamingModeWatcher` (`daemon/gme_agent_server.py`, pure Python stdlib, zero pip installs) — connect Claude Code, Cursor, Antigravity, Codex, VS Code, Windsurf, or OpenAI Agents in one line.
  - **Universal Stdio & Standalone HTTP MCP (`mcp/game_mode_extreme_mcp.py`):** Zero-dependency Python 3.12+ stdlib server with full Named Pipe & offline fallback (`config.json`, live/historical sessions, and real 3-Layer Auto-Classifier), `--http`, `--print-config`, and isolated 34-check `--self-test` — PLUS native zero-Python `GameModeExtreme.exe --mcp` & `--mcp-config` on Windows.
  - **10 Read & Write Tools + 4 Live Resources + 3 Prompts:** Inspect live PresentMon ETW FPS/1%-lows/flip health & NVML/EC telemetry, switch modes (`full` / `light_multitask` / `bypass` / `disengage`), manage per-game profiles, classify executables through the real 3-Layer Auto-Classifier, customize service pause policies, and audit `nvlddmkm` / Display-4101 TDR / WHEA driver stability.
  - **Local REST API v1 + OpenAPI 3.1 + Live SSE + AI Discovery:** `/api/v1/*`, `/openapi.json`, `/.well-known/agent.json`, `/api/v1/events` SSE stream, repo-root [llms.txt](llms.txt), [AGENTS.md](AGENTS.md), and portable [skills/game-mode-extreme/SKILL.md](skills/game-mode-extreme/SKILL.md).
  - **Defense-in-Depth Hardware Safety Guardrails:** Loopback-only (`127.0.0.1`) default, browser `Origin:` CSRF rejection (`403`), `Cache-Control: no-store`, constant-time Bearer token auth, master kill switch (`agent_mcp_enabled` -> `503`), automatic secret redaction, and strict `agent_allow_oc: false` default + `confirm: true` + hard clock/voltage/wattage ceilings.
- **3 Per-Game Execution Tiers & Automatic Multi-Game Precedence:**
  - **Full Extreme Lockdown** (AAA / Competitive / Heavy 3D): Win32 CCD single-external display isolation (with exact multi-monitor restore and Apollo active-stream guard), graceful Chrome Restart Manager session save + Medium-Integrity app restore (`CreateProcessWithTokenW`), CoreAudio multi-role headset switching, Lenovo EC / NVAPI VF-curve tuning, Standby RAM purge, game `HIGH_PRIORITY_CLASS`, and hybrid E-core launcher pinning.
  - **Light Multitask Mode** (`multitask_mode: true`): Keeps Chrome, dual monitors, desktop audio, VPN, Win-key, touchpad, and desktop apps 100% open while setting quiet power mode (`balance`) and recording full 1 Hz NVML + PresentMon ETW telemetry.
  - **Bypass Completely** (`skip_lockdown: true`) + seamless live transitions (`Full Lockdown > Light Multitask > Bypass`).
- **3-Layer Auto-Classifier:** Instant < 5 ms offline binary/size fingerprinting (DLSS/FSR/XeSS/RT/Unreal/AntiCheat/DirectStorage vs LÖVE2D/Godot/GameMaker/RPGMaker/Ren'Py/Unity), async background Steam Store metadata cache, and Layer 3 closed-loop post-session telemetry self-correction with Windows 11 Toast notifications (manual profiles are permanently locked).
- **Zero-Injection Kernel ETW Flight Recorder:** E-core-pinned Intel PresentMon stdout streaming (anti-cheat safe, zero DLL injection) + 1 Hz in-process `nvml.dll` & `NtQuerySystemInformation` per-core P/E/DPC sampling + 5s Lenovo EC WMI triple-fan polling + post-session `wevtutil` `nvlddmkm`/TDR/WHEA audit.

---

## What Your AI Agent Can Do (Example Prompts)

Once connected via MCP, ask Claude, Cursor, Antigravity, Codex, or any MCP-compatible assistant in plain English:

- *"Check my last Cyberpunk 2077 session — why were my 1% lows dipping, and did PresentMon stay in Hardware Independent Flip?"*
- *"Classify `D:\Games\Steam\steamapps\common\Balatro\Balatro.exe` with the 3-Layer Auto-Classifier and create a Light Multitask profile so Chrome and dual monitors stay open."*
- *"Audit my Windows Event Log for any `nvlddmkm`, Display-4101 TDR, or WHEA errors over the last 48 hours before I test a higher GPU offset."*
- *"Update my Full Lockdown policy so Google Chrome stays open, while still pausing PowerToys, Beeper, and Windows Search, then reload the watcher."*
- *"Switch into Light Multitask Mode right now and stream live NVML GPU watts, temp, and P-core peak utilization."*
- *"Compare my last 5 recorded sessions by FPS/W, 0.1% lows, and primary bottleneck, and tell me which games should move from Full Lockdown to Light Multitask."*

---

## AI Agent & MCP Integration

Whenever `\LegionGamingModeWatcher` (or `python mcp/game_mode_extreme_mcp.py --http`) is running, Game Mode Extreme exposes **Streamable HTTP MCP**, **stdio MCP**, **REST API v1**, **OpenAPI 3.1**, and **live SSE** on `http://127.0.0.1:18440` (override via `GME_MCP_PORT`, `GME_MCP_HOST`, `GME_MCP_TOKEN`).

Every request except discovery needs `Authorization: Bearer <token>`, from loopback too. The daemon generates the token on its first start into the owner-only file `%USERPROFILE%\.config\gaming-mode\agent_token`. The stdio servers (Option B) read it themselves; HTTP clients and `curl` must send it.

### 1-Step MCP Connection

**Option A — Embedded Streamable HTTP MCP (Zero Dependencies):**
Works with Antigravity, Cursor, Claude Code, Codex, Windsurf, and OpenAI Agents SDK. Replace `<agent_token>` with the content of `%USERPROFILE%\.config\gaming-mode\agent_token`, and keep this config out of shared or committed project files (Option B needs no token in the config):
```json
{
  "mcpServers": {
    "game-mode-extreme": {
      "url": "http://127.0.0.1:18440/mcp",
      "headers": { "Authorization": "Bearer <agent_token>" }
    }
  }
}
```
For **VS Code** (`.vscode/mcp.json`), use:
```json
{
  "servers": {
    "game-mode-extreme": {
      "type": "http",
      "url": "http://127.0.0.1:18440/mcp",
      "headers": { "Authorization": "Bearer <agent_token>" }
    }
  }
}
```

**Option B — Stdio MCP (Claude Desktop / Offline Fallback / Zero-Python Windows):**
- **Python 3.12+ stdlib** (zero pip packages; proxies `:18440/mcp` with full Named Pipe & offline fallback):
  ```json
  {
    "mcpServers": {
      "game-mode-extreme": {
        "command": "python",
        "args": ["C:\\path\\to\\game-mode-extreme\\mcp\\game_mode_extreme_mcp.py"]
      }
    }
  }
  ```
- **Windows native binary (zero Python required):**
  ```json
  {
    "mcpServers": {
      "game-mode-extreme": {
        "command": "C:\\path\\to\\GameModeExtreme.exe",
        "args": ["--mcp"]
      }
    }
  }
  ```
- **CLI Config Generators:** Run `python mcp\game_mode_extreme_mcp.py --print-config [http|stdio|claude|cursor|antigravity|codex|vscode]` or `GameModeExtreme.exe --mcp-config [http|native|claude|cursor|antigravity|codex|vscode|python]`.

### MCP Tools (10), Resources (4) & Prompts (3)

| Tool | Read-Only | Destructive | Controls |
|---|---|---|---|
| `gme_status` | Yes | No | Active mode (`off`/`full`/`light_multitask`/`bypass`), detected games, active profile, paused apps/services, displays, Apollo guard, watcher health & guardrails |
| `gme_telemetry` | Yes | No | Live/latest PresentMon ETW FPS, 1%-low, 0.1%-low, GPU busy, flip health, NVML temp/power/clocks/VRAM, hybrid CPU P/E/DPC utilization & triple-fan EC RPM |
| `gme_mode` | No | Yes | Switch mode (`engage_full`, `engage_light_multitask`, `bypass`, `disengage`, `reload_watcher`), optionally persisting a profile for `game_key` |
| `gme_profiles` | No | Yes | `list`, `get`, `upsert`, or `delete` per-game profiles in `config.json` with schema & hardware bounds validation |
| `gme_classify_game` | Yes | No | Run the real 3-Layer Auto-Classifier on any `exe_path`, `steam_appid`, or `process_name` (`full` / `light_multitask` / `bypass` / `ignore`) |
| `gme_live_session` | Yes | No | Read active live or historical session performance summaries, frame pacing stats, and post-session bottleneck diagnoses |
| `gme_health_audit` | Yes | No | Audit Windows Event Log & saved sessions for `nvlddmkm` (Event 13/14/153), Display TDR (4101), and WHEA hardware errors |
| `gme_services_policy` | No | Yes | Inspect or update which background apps, tray tools, overlays, displays, audio routes & services pause in Full vs Light Multitask mode (`restore_all_on_exit` is user-only) |
| `gme_oc_profile` | No | Yes | Inspect or update NVAPI GPU Core/VRAM offsets, VF voltage cap (mV), and Lenovo EC limits — **gated by `agent_allow_oc: false` default + `confirm: true` + hard ceilings** |
| `gme_config` | No | Yes | Read (`agent_remote_token` redacted) or update safe watcher, telemetry, detection & auto-classifier settings (each `game_path_roots` entry must name a folder) |

- **4 Live Resources (`resources/read`):** `gme://status`, `gme://telemetry`, `gme://profiles`, `gme://config` *(secret tokens automatically redacted)*.
- **3 Built-In Prompts (`prompts/get`):** `tune-game-profile`, `diagnose-frame-pacing`, `audit-session-stability`.

### Local REST API v1, OpenAPI 3.1 & Live SSE

All capabilities are also exposed over standard JSON HTTP on `http://127.0.0.1:18440`:
- **Discovery & Live Stream:** `GET /.well-known/agent.json`, `GET /openapi.json` (OpenAPI 3.1.0), `GET /api/v1/status`, `GET /api/v1/telemetry`, `GET /api/v1/session`, `GET /api/v1/health`, `GET /api/v1/profiles`, `GET /api/v1/services`, `GET /api/v1/oc`, `GET /api/v1/config`, `GET /api/v1/events` (`text/event-stream` SSE).
- **Control (`POST`):** `/api/v1/mode`, `/api/v1/profiles`, `/api/v1/classify`, `/api/v1/services`, `/api/v1/oc`, `/api/v1/config`, `/api/v1/tool/<tool_name>`.

```bash
# Per-user API token (created by the daemon on first start)
AUTH="Authorization: Bearer $(cat "$USERPROFILE/.config/gaming-mode/agent_token")"

# Inspect live status & safety guardrails
curl -s -H "$AUTH" http://127.0.0.1:18440/api/v1/status

# Read live/latest PresentMon ETW FPS + NVML + CPU/EC telemetry
curl -s -H "$AUTH" http://127.0.0.1:18440/api/v1/telemetry

# Classify an executable via the 3-Layer Auto-Classifier
curl -s -X POST http://127.0.0.1:18440/api/v1/classify \
  -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"steam_appid": 2379780, "game_name": "Balatro"}'

# Subscribe to real-time mode & status transitions (SSE)
curl -N -H "$AUTH" http://127.0.0.1:18440/api/v1/events
```

See [mcp/README.md](mcp/README.md) for full schemas, remote Bearer auth, and self-test instructions (`python mcp/game_mode_extreme_mcp.py --self-test`).

---

## How It Works

### 1. Three Per-Game Execution Tiers & Multi-Game Precedence
- **Full Extreme Lockdown (AAA / Competitive / Heavy 3D):**
  - **Display Isolation:** Snapshots your exact active Win32 CCD display topology (`QueryDisplayConfig`), isolates your primary external physical monitor (the one Windows has as main display; with several external monitors, make the gaming monitor the main display) while disabling built-in laptop panels, other monitors and idle virtual displays, guards against mid-session display wakeups, and restores the exact multi-monitor layout on exit. Automatically skipped when undocked or when Apollo/Sunshine is actively streaming (verified via live UDP/RTSP socket ownership).
  - **App & Service Pause + Medium-Integrity Restore:** Gracefully shuts down selected desktop apps and services—Chrome (via Windows Restart Manager `WM_QUERYENDSESSION`/`WM_ENDSESSION` so tabs restore with `--restore-last-session`), PowerToys, Raycast, 1Password, Beeper Desktop, Windows Search (`WSearch`), `adb.exe`, `CrossDeviceResume.exe`, Apollo (`ApolloService`), the Tailscale exit node (opt-in, off by default: set `actions.pause_tailscale_exit_node: true` globally or in a per-game profile's `actions`; while paused, traffic leaves without the VPN, and every pause/restore shows a Windows notification), plus optional companion tray utilities (`Antigravity`, `Hex`, `BeamWin`, `WarpKMWin`, `KeySightWin`, `DeskLuxWin`, `PixelWin`, `SpaceWin`). Any app not running/installed is skipped, and stopped desktop apps relaunch at **Medium Integrity** on exit via `explorer.exe`'s primary token (`CreateProcessWithTokenW`).
  - **CoreAudio Routing:** Switches `Console`, `Multimedia`, and `Communications` roles to your configured headset/mic (skipped if unplugged) and restores exact per-role defaults on exit. When installed under `%ProgramFiles%\GameModeExtreme`, the helper's C# CoreAudio wrapper is compiled once into the admin-only `tmp\helper-cache` folder (keyed by a hash of its source) instead of on every call, and the dry-run preview reuses an audio inspection up to 20 s old.
  - **Hardware & OS Tuning:** Optional Lenovo Legion Toolkit power mode (`extreme` / `godmode` / `performance` / `balance` / `quiet`), Lenovo WMI custom CPU power limits & triple-fan boost, NVIDIA NVAPI P0 core/VRAM OC + flat VF-curve voltage cap, Windows key & touchpad locks, one-shot Standby RAM purge (`NtSetSystemInformation`), game `HIGH_PRIORITY_CLASS`, and pinning Steam/Epic launcher processes to hybrid CPU Efficiency Cores.
- **Light Multitask Mode (`multitask_mode: true`):**
  - Starts from a clean non-disruptive base (`LIGHT_MULTITASK_ACTIONS` / `LIGHT_MULTITASK_TUNING`) that keeps **all desktop apps, Chrome, dual displays, desktop audio, Tailscale exit node, Windows key, touchpad, and `GameModeExtreme.exe` 100% open and untouched**, with no GPU OC, standby RAM purge, or priority changes.
  - Applies your configured quiet power mode (default `balance`, restoring prior mode on quit) and records full 1 Hz NVML + PresentMon ETW telemetry.
- **Bypass Completely (`skip_lockdown: true`):** Ignores a title completely (no power switch, no lockdown, no telemetry).
- **Automatic Multi-Game Precedence (`Full Lockdown > Light Multitask > Bypass`):** Launching a heavy game alongside a Light Multitask game saves the light session and upgrades cleanly to Full Lockdown, then transitions smoothly back to Light Multitask when the heavy game exits.

### 2. 3-Layer Auto-Classifier (For Newly Installed / Unprofiled Games)
1. **Layer 1 — Instant Offline Static Fingerprint (< 5 ms, Day 1):**
   - **Full Extreme:** Install size **≥ 10 GB**, OR exact heavy binary markers (`nvngx_dlss*.dll`, `sl.dlss*.dll`, `amd_fidelityfx*.dll`, `ffx_fsr*.dll`, `libxess*.dll`, `nvrtum64.dll`, `sl.reflex.dll`, `*-Win64-Shipping.exe`, `EasyAntiCheat*`, `BEService.exe`, `battleye.dll`, `vgc.exe`), OR DirectStorage (`dstorage.dll` / `dstoragecore.dll`) at **≥ 1.5 GB**.
   - **Light Multitask:** Install size **≤ 4 GB** with zero heavy markers (unless cached Steam metadata indicates a high-tier GPU requirement). Detects LÖVE2D, Godot `.pck`, GameMaker, RPG Maker, Ren'Py, Unity, FNA/MonoGame, and Java/LWJGL.
   - **Borderline (4–10 GB) or unknown size:** Uses cached Layer 2 Steam metadata if available; otherwise defaults **safe-first to Light Multitask**.
   - **Fingerprint cache:** Each install folder is walked once; the result is kept in `%USERPROFILE%\.local\state\gaming-mode\fingerprint_cache.json`, keyed by install path and validated against Steam `SizeOnDisk`/`buildid` and the folder's modification time, so unchanged games are never re-walked.
   - **Background scan:** The daemon rescans the catalog only when a Steam `appmanifest_*.acf` or Epic install folder appears, disappears or changes (checked every minute from a directory listing), plus a safety-net rescan every 30 minutes, and **never while a lockdown is active**. Fingerprinting runs outside the engine lock, so game detection and the pipe are never stalled by a scan.
2. **Layer 2 — Async Background Steam Store Metadata Cache (Zero Launch Blocking):**
   - Queries Steam's public `store.steampowered.com/api/appdetails` once per uncached AppID (30-day TTL) in a background thread and caches `min_gpu_tier`, `min_ram_gb`, genres, and categories in `%USERPROFILE%\.local\state\gaming-mode\steam_meta_cache.json`.
   - A tier it changes for a game that is already running applies from the **next launch**: a session keeps every game at the tier it started with, so the display, apps and audio are never switched mid-game.
3. **Layer 3 — Closed-Loop Post-Session Telemetry + Windows 11 Toast:**
   - After **≥ 45 seconds** of active play on an auto-classified profile, promotes/verifies based on real NVML watts/util/VRAM and peak P-core load (`Full Extreme`, `CPU Sim Boost`, or `Light Multitask`) for the **next launch**, dispatching a non-intrusive Medium-Integrity Windows 11 Toast when the tier changes.
   - **Manual Ownership Lock:** Any manually saved or agent-upserted profile writes `auto_classified: false` and is permanently locked against auto-overwrites.

### 3. Zero-Injection Kernel ETW Telemetry & Flight Recorder
- Launches Intel-signed PresentMon via Windows Kernel ETW (**no DLL injection**, anti-cheat safe), pinned dynamically to hybrid Efficiency Cores at `BELOW_NORMAL_PRIORITY_CLASS`, streaming CSV directly over stdout.
- Samples `nvml.dll` in-process and `NtQuerySystemInformation` (per-core P/E-core utilization & kernel DPC+ISR %) at 1 Hz, plus Lenovo EC WMI triple-fan RPM & temps every 5 seconds. The EC values come from one long-lived, read-only `gaming_hw_helper.ps1 -Action serve` process (E-core-pinned, `BELOW_NORMAL_PRIORITY_CLASS`, exits after 60 s without requests) instead of a new PowerShell per reading.
- Checkpoints `active_live_session.json` every 15s, saves full session JSON reports to `%USERPROFILE%\.local\state\gaming-mode\sessions\`, and runs a one-shot post-session `wevtutil` audit counting `nvlddmkm` (Event 13/14/153), Display TDR (4101), and WHEA hardware errors strictly inside the session window.
- Keeps the newest `telemetry.max_saved_sessions` reports (default 40, at least 5); set `telemetry.session_retention_days` (default `0` = no age limit) to also delete reports older than that. `gaming-mode clear-history` deletes all saved sessions, the Steam metadata and fingerprint caches and the AI Coach brief (a session being recorded right now is kept).

---

<!-- sovereign-studio:arch:start -->
## Architecture & Signal Flow

<p align="center">
  <img src="docs/assets/architecture.png" alt="Game Mode Extreme Architecture & Signal Flow" width="100%" />
</p>
<!-- sovereign-studio:arch:end -->

---

## Architecture & Repository Layout

```text
game-mode-extreme/
├── App.xaml / App.xaml.cs          # WPF entry point + native --mcp / --mcp-config CLI dispatch
├── GameModeExtremeWin.csproj       # .NET 8 (net8.0-windows) Win11 Fluent/Mica WPF app (v3.2.0)
├── Models/
│   └── GamingModeConfig.cs         # Typed config schema (actions, tuning, telemetry, auto_classify, agent, profiles)
├── Services/
│   ├── DaemonClient.cs             # Named Pipe IPC client, CoreAudio COM helper & AI brief builder
│   ├── GameModeAgentCli.cs         # Zero-Python Windows stdio MCP server & client config generator
│   └── IconGenerator.cs            # Fluent app icon generator
├── UI/
│   └── MainWindow.xaml(.cs)        # 7-page Windows 11 Fluent/Mica Control Center
├── daemon/
│   ├── gaming_mode_watcher.py      # Elevated OFF <-> MULTITASK <-> LOCKDOWN state machine & Named Pipe server
│   ├── gme_agent_server.py         # Embedded Streamable HTTP MCP, REST API v1, OpenAPI 3.1 & SSE server
│   ├── gaming_auto_classifier.py   # 3-Layer Auto-Classifier & WinRT Toast notifier
│   ├── gaming_telemetry_hw.py      # NVML, NtQuerySystemInformation P/E/DPC, PresentMon ETW & wevtutil audit
│   ├── gaming_hw_helper.ps1        # Lenovo EC WMI power/fan helper + NVAPI SetClockBoostTable VF voltage cap
│   ├── gaming_audio_helper.ps1     # COM IMMDeviceEnumerator / IPolicyConfig multi-role audio helper
│   ├── gme_config_patch.py         # Field-level config.json updates shared by every writer (no stale whole-file saves)
│   ├── gme_paths.py                # Trusted install-dir / System32 paths for everything the daemon executes
│   ├── gme_pipe.py                 # Named pipe server/client: interactive-user ACL, server checks, concurrent clients
│   ├── gme_safe_io.py              # Junction/symlink-safe writes into the user-owned config & state folders
│   ├── gme_win32.py                # Shared Win32 ctypes bindings (one typed prototype per function)
│   └── gaming-mode.ps1 / .cmd      # Zero-UAC Named Pipe CLI wrapper
├── mcp/
│   ├── game_mode_extreme_mcp.py    # Universal zero-dep Python 3.12+ stdio & --http MCP server + --self-test
│   └── README.md                   # MCP client setup, tool/resource/prompt specs, REST/SSE & guardrails
├── skills/
│   └── game-mode-extreme/SKILL.md  # Drop-in portable cross-agent skill definition
├── config/
│   └── config.example.json         # Complete safe default ~/.config/gaming-mode/config.json template
├── scripts/
│   ├── install.ps1                 # Elevated installer: admin-only deploy, stock config, WPF build & task registration
│   ├── sync-daemon.ps1             # One-way deploy of daemon\ to %ProgramFiles%\GameModeExtreme (+ scrubbed config export)
│   ├── dev-run.ps1                 # Development mode: run the watcher straight from the checkout
│   └── GmeInstall.Common.ps1       # Shared installer helpers (file list, admin-only ACL check, Python lookup)
├── tests/                          # Stdlib unittest checks (python -m unittest discover -s tests)
├── .github/workflows/ci.yml        # Windows .NET 8 zero-warning build, Python syntax, tests, --self-test, PII/secret audit & gitleaks
├── .gitleaks.toml                  # Gitleaks configuration (default rules + self-test fixture allowlist)
├── llms.txt                        # Machine-readable AI discovery index
├── AGENTS.md                       # Developer & coding-agent workspace context
├── SECURITY.md                     # Threat model & vulnerability reporting policy
├── CONTRIBUTING.md                 # Build/test checklist & contribution standards
├── CHANGELOG.md                    # Release history
└── LICENSE                         # MIT License
```

---

## Quick Start

### Requirements
- **OS:** Windows 11 (x64)
- **Runtime:** Python 3.12 or newer **installed for all users** (e.g. `C:\Program Files\Python312`; zero pip packages; the installer refuses older versions, and after upgrading or removing that Python you re-run `scripts\install.ps1 -RegisterTask` so the task points at the new interpreter) and [.NET 8 Desktop Runtime](https://dotnet.microsoft.com/en-us/download/dotnet/8.0) (.NET 8 SDK to build from source)
- **Elevation (background daemon):** Registering `\LegionGamingModeWatcher` with `RunLevel Highest` lets the WPF UI, `gaming-mode` CLI, and MCP server control display isolation, services, ETW telemetry, and hardware tuning with **zero UAC prompts**. Because that task runs as administrator, the installer puts the daemon in `%ProgramFiles%\GameModeExtreme` and rejects a per-user Python or any other location that can be modified without elevation (see [SECURITY.md](SECURITY.md)).
- **Optional Integrations (auto-detected, gracefully skipped if absent):**
  - **NVIDIA Driver (`nvml.dll`)** — GPU telemetry.
  - **[Lenovo Legion Toolkit](https://github.com/BartoszCichecki/LenovoLegionToolkit)** (`C:\Program Files\LenovoLegionToolkit\llt.exe` & `NvAPIWrapper.dll`) — power modes, Win-key/touchpad locks & NVAPI GPU OC.
  - **PresentMon** — auto-detected in RTSS (`PresentMon-2.3.1-x64.exe` / `1.10.0`) or NVIDIA FrameViewSDK (`PresentMon_x64.exe`).

### Install & Run

```powershell
# 1. Clone the repository
git clone https://github.com/mischa-thisness/game-mode-extreme.git
cd game-mode-extreme

# 2. In an Administrator PowerShell: build publish\GameModeExtreme.exe, deploy the daemon to
#    %ProgramFiles%\GameModeExtreme, seed a safe stock config.json, then register & start the elevated daemon
.\scripts\install.ps1 -RegisterTask
```

`install.ps1` options: `-SkipBuild` (use an existing `publish\GameModeExtreme.exe`), `-PythonPath <...\pythonw.exe>` (pick the all-users interpreter yourself), `-InstallDir <dir>` (must be admin-only), `-RemoveLegacy` (delete the copies that 3.2.0 and earlier deployed to `%USERPROFILE%\.local\bin`). Re-running it upgrades in place and re-registers an existing task.

> Or grab the prebuilt bundle from [Releases](https://github.com/mischa-thisness/game-mode-extreme/releases), extract it, and run `.\scripts\install.ps1 -SkipBuild -RegisterTask` from an elevated PowerShell window.

Add `%ProgramFiles%\GameModeExtreme` to your `PATH`, then use the UI, CLI, or MCP:

```powershell
gaming-mode ui                 # Open native Windows 11 Control Center
gaming-mode status             # Live state (OFF / MULTITASK / LOCKDOWN), games & displays
gaming-mode dry-run            # Preview what Full Lockdown & Light Multitask will do (no changes)
gaming-mode auto-classify      # Run 3-Layer Auto-Classifier across unprofiled installed games (background scan; the CLI waits for the result)
gaming-mode classify-preview   # Preview heuristic classifications across your library (read-only)
gaming-mode telemetry          # Live NVML GPU, CPU/EC fans, RAM & GPU OC readout
gaming-mode sessions           # List recorded sessions & bottleneck diagnoses
gaming-mode clear-history      # Delete saved sessions, Steam/fingerprint caches & the AI Coach brief
gaming-mode purge-ram          # Run one-shot Windows Standby RAM purge right now
gaming-mode toggle | on | off  # Manual lockdown override / desktop restore
gaming-mode light-multitask    # Engage Light Multitask Mode manually
gaming-mode bypass             # Suppress auto-lockdown for the running game (needs a game running)
gaming-mode reload             # Live-reload %USERPROFILE%\.config\gaming-mode\config.json
gaming-mode log                # Tail recent watcher daemon log entries
gaming-mode json <cmd>         # Raw JSON output for any IPC command
```

### Developer Build, Sync & Test Commands

```powershell
# Build & verify .NET 8 WPF Control Center + native --mcp CLI (0 warnings, 0 errors)
dotnet build GameModeExtremeWin.csproj -c Release

# Build single-file executable -> publish\GameModeExtreme.exe
dotnet publish -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -o publish

# Run isolated 34-check MCP / REST / SSE / security self-test (zero mutation to real config or hardware)
python mcp\game_mode_extreme_mcp.py --self-test

# Trusted-path and link-safe file I/O checks for the elevated daemon (stdlib unittest, temp dirs only)
python -m unittest discover -s tests

# The repo is the only source of truth: never edit the installed copy.
# Deploy daemon\ to the installed copy (%ProgramFiles%\GameModeExtreme) and restart the task (Administrator PowerShell)
.\scripts\sync-daemon.ps1 -RestartDaemon

# Development mode (Administrator PowerShell): stop the installed task and run the watcher straight from
# this checkout in the foreground -- no copy step. Ctrl+C stops it and restarts the installed task.
.\scripts\dev-run.ps1

# Optional: copy your live config.json, with tokens/secrets blanked, to the git-ignored config\config.local.json
.\scripts\sync-daemon.ps1 -ExportConfig
```

---

## Configuration

All user settings live outside the repo at `%USERPROFILE%\.config\gaming-mode\config.json` (complete template in [config/config.example.json](config/config.example.json)).

After editing the file by hand, run `gaming-mode reload` so the running daemon picks the change up. Every writer (daemon, Control Center, CLI, MCP agents) saves only the fields it changed into the file as it is on disk at that moment, so a hand edit is never overwritten by another component's stale copy; a `config.json` that is not valid JSON is never overwritten, saves are refused until it is fixed or deleted.

### AI Agent & MCP Settings (`"agent"` block)
```json
{
  "agent": {
    "agent_mcp_enabled": true,
    "agent_mcp_host": "127.0.0.1",
    "agent_mcp_port": 18440,
    "agent_remote_token": "",
    "agent_allow_oc": false
  }
}
```
- `agent_mcp_enabled` (default `true`): Master kill switch; setting `false` returns `503` on `/mcp` and `/api/v1/*`.
- `agent_mcp_host` / `agent_mcp_port` (default `127.0.0.1:18440`): Bind address and TCP port. The elevated daemon ignores the `GME_MCP_HOST` / `GME_MCP_PORT` environment variables (only clients and the standalone `mcp --http` server use them). A non-loopback host is refused unless TLS is configured.
- Bearer token: not a config field. Every request except discovery must send `Authorization: Bearer <token>` with the per-user token from `%USERPROFILE%\.config\gaming-mode\agent_token` (owner-only file, generated on first start; delete it and restart the daemon to rotate). `GME_MCP_TOKEN` overrides it for clients only.
- `agent_remote_token` (legacy, default `""`): a value here is still accepted; on the next start it is moved into the token file (when none exists yet) and cleared from `config.json`.
- `agent_tls_cert_file` / `agent_tls_key_file` (optional, PEM paths): serve HTTPS; required for a non-loopback `agent_mcp_host`.
- `agent_allowed_hosts` (optional list): extra DNS names accepted in the `Host` header (for example the name remote clients use with TLS). `localhost` and IP literals are always accepted; anything else is refused (`421`) as a DNS-rebinding guard.
- `agent_allow_oc`: **ignored in `config.json`**. Whether agents may write GPU OC / EC power limits is set by an administrator in `hardware-policy.json` next to the installed daemon (`scripts\install.ps1 -AllowAgentOc` / `-DenyAgentOc`, elevated); writes still require `confirm: true`. The same file holds `allow_hardware_tuning` and `ec_machine_types`, see [SECURITY.md](SECURITY.md). Agent keys outside the `"agent"` block are no longer read.

---

## Safety & Security Model

- **Local-First, No Backend:** All lockdown control, telemetry, Named Pipe IPC, and MCP/REST/SSE traffic stays local, and there is no Game Mode Extreme server. Two features reach the internet: the Layer 2 classifier fetches public Steam `appdetails` per AppID (on by default; turn off with `"fetch_steam_metadata": false`), and the Control Center's **AI Coach** sends a telemetry brief (hardware readings, the selected session's game name and FPS/frame-time/thermal statistics) to a cloud AI model (Gemini via Antigravity or the `agy` CLI) only when you click it and confirm the dialog that lists what is sent. The brief carries no computer name, account name, config contents or tokens; "Copy Brief" also puts it on the clipboard (clipboard history or cloud clipboard may keep it). See [SECURITY.md](SECURITY.md#ai-coach-data-flow).
- **Mandatory Token, Host Allow-List & Browser CSRF Defense:** Every endpoint on `:18440` except discovery requires the per-user Bearer token (loopback included), refuses a `Host` header that is not `localhost`, an IP literal or an `agent_allowed_hosts` entry (`421`, DNS-rebinding guard), rejects requests containing an `Origin:` header (`403 browser_origin_forbidden`) and emits `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. See [SECURITY.md](SECURITY.md).
- **Anti-Escalation & Secret Redaction:** `gme://config`, `gme_config`, and `GET /api/v1/config` automatically redact `agent_remote_token`, and agents cannot change `agent_allow_oc`, which only an administrator can set in `hardware-policy.json`.
- **Hardware Overclocking & EC Disclaimers:**
  - `gpu_oc_enabled`, `custom_power_limits_enabled`, and `agent_allow_oc` are **all `false` by default**. Silicon and BIOS IDs vary—test incrementally and monitor `gme_health_audit` (`nvlddmkm` / Display-4101 TDR / WHEA).
  - **One set of hardware limits** (`daemon/gme_hw_limits.py`) applies to every path: agent tools, profiles in `config.json` and the Named Pipe commands are clamped by the daemon, and the helper clamps to the same numbers. Custom EC power limits are only written on machine types listed in `hardware-policy.json` (default `83F5`); add your model's machine type there as administrator after checking the limits suit it.
  - **RTX 5090 Laptop (`GB203`) Note:** Keep `lock_vram_p0: false` — `nvmlDeviceSetMemoryLockedClocks` triggers a mobile driver 125 W TGP fallback (`-50 W`). Disable Lenovo Legion Toolkit's `gpu_oc.json` when using per-game NVAPI VF curves.
  - **Lenovo `83F5` BIOS Note:** `godmode` (`0xFF`) defaults GPU cTGP/DB to `95 W + 15 W`; when Custom EC Power Limits are enabled, `gaming_hw_helper.ps1` unlocks `150 W cTGP + 25 W DB` (`175 W`) + `135 W` cross-power (`0x02040000`) only if the machine type (`Win32_ComputerSystem.Model`) is `83F5`. Other models get only the CPU/temperature limits from the profile.
  - **EC values are restored, not reset:** before writing custom EC limits, the daemon reads the current values and puts exactly those back at exit (while God Mode is still active, before the power mode is restored); a value that cannot be read is not written. `fan_full_speed` only switches the EC fan boost: it no longer forces God Mode or writes any power limit, and a fan that was already at full speed is left on at exit.
  - **Audio Defaults:** `config.example.json` defaults headphone routing to `"Headphones (Realtek(R) Audio)"` and `"Microphone (Realtek(R) Audio)"` (skipped automatically if unplugged). When no device has that name (for example on non-English Windows, where device names are translated), the helper picks the endpoint whose form factor is Headphones / Microphone instead.

---

## AI Authorship & Provenance

This project — including its native platform implementations, embedded & stdio MCP/REST/OpenAPI/SSE server, CLI tooling, test suites, CI workflows, and documentation — was generated and built by **Gemini 4 Neon (Extra High / XHigh reasoning effort)** in **Google Antigravity**, under the direction, testing, and architectural review of Mischa.

---

## Documentation

- [mcp/README.md](mcp/README.md) — MCP Streamable HTTP & stdio setup, 10 tools, 4 resources, 3 prompts, REST/SSE API, and guardrails.
- [skills/game-mode-extreme/SKILL.md](skills/game-mode-extreme/SKILL.md) — Drop-in portable cross-agent skill definition.
- [llms.txt](llms.txt) — Concise machine-readable index for LLMs and autonomous coding agents.
- [AGENTS.md](AGENTS.md) — Developer & coding-agent quick workspace context.
- [config/config.example.json](config/config.example.json) — Complete safe default configuration schema.
- [SECURITY.md](SECURITY.md) — Security model, privilege boundaries, and vulnerability reporting.
- [CONTRIBUTING.md](CONTRIBUTING.md) — Build/test checklist and coding standards.
- [CHANGELOG.md](CHANGELOG.md) — Release history.

---

## License

Released under the [MIT License](LICENSE).
