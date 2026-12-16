# Changelog

All notable changes to **Game Mode Extreme** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [v3.2.2] — 2026-12-16

### Security
- **Localhost DNS-Rebinding Guard (`89bdc91`, `daemon/gme_agent_server.py`):** Enforced strict `Host` header allowlist validation (`127.0.0.1`, `localhost`, `::1` on loopback; IP literals / `*.ts.net` on authenticated remote peers) and duplicate-`Host` header rejection (`403 invalid_host_header`) alongside existing browser `Origin:` rejection.

### Changed
- **OLED × Google Neon Visual Rebrand & Technical Copy Polish (`README.md`, `docs/assets/`, `llms.txt`, `SECURITY.md`, `mcp/README.md`, `skills/`):** Regenerated hero banner, GitHub social preview, luminous vector icon, architecture blueprint, and showcase frames in true `#000000` OLED Neon styling, and refined repo descriptions, badges, and docs to focus on concrete engineering specifications and technical differentiators.
- **Documentation & MCP Metadata Parity (`README.md`, `SECURITY.md`, `mcp/README.md`, `llms.txt`, `AGENTS.md`, `daemon/gme_agent_server.py`, `mcp/game_mode_extreme_mcp.py`):** Documented the `Host` header DNS-rebinding allowlist alongside `Origin:` CSRF rejection, synced `llms.txt`, `AGENTS.md`, `mcp/README.md`, and `SERVER_VERSION` to `v3.2.2` (covering parent-launcher affinity protection, live mid-session GPU TDR OC pullback, and EOS overlay exclusion), and updated `README.md` with `v3.2.1`–`v3.2.2` hardening details.

## [v3.2.1] — 2026-12-04

### Highlights
- **CI & Repo Hygiene:** Upgraded CI to Node 24-compatible Actions (`@v7`/`@v6`) with concurrency/timeouts, normalized `.gitattributes`, and added Dependabot & Issue/PR templates.

### Fixed & Hardened
- **Arrow Lake Parent-Launcher Affinity Protection & Game Affinity Guard (`daemon/gaming_mode_watcher.py`, `daemon/gaming_telemetry_hw.py`):** Restricted E-core pinning strictly to background web/service helper processes (`steamwebhelper.exe`, `epicwebhelper.exe`, `epiconlineserviceshost.exe`, `epiconlineservicesuserhelper.exe`) instead of parent launcher EXEs (`steam.exe`, `epicgameslauncher.exe`, `eosbootstrapper.exe`) so child games never inherit an E-core-only CPU affinity mask via `CreateProcess`, and added an active `ensure_pids_full_affinity` repair guard restoring full P+E affinity for running game PIDs.
- **Live Mid-Session GPU TDR Safety Net (`daemon/gaming_mode_watcher.py`, `daemon/gaming_telemetry_hw.py`):** Periodically monitors `nvlddmkm` (Event 13/14/153) and Display TDR (Event 4101) during active OC sessions and automatically pulls GPU OC offsets back to stock (`0/0/0`) if a driver reset fires mid-game.
- **False-Positive Detection Exclusion (`46e3866`):** Ignored Epic Online Services (`EOSOverlayRenderer`), EOS helpers, and redistributable installers during automatic game detection and classification (37/37 self-test checks passing).

## [v3.2.0] — 2026-11-30

### Added
- **Embedded Streamable HTTP MCP, REST API v1, OpenAPI 3.1, Agent Discovery Manifest & Live SSE (`daemon/gme_agent_server.py`):**
  - Runs automatically as a non-blocking loopback daemon thread (`http://127.0.0.1:18440`, configurable via `agent.agent_mcp_port` / `GME_MCP_PORT` and `agent.agent_remote_token` / `GME_MCP_TOKEN`) using pure Python stdlib with zero external packages.
  - Exposes Streamable HTTP MCP (`POST/GET/DELETE /mcp`, JSON-RPC 2.0 protocol versions `2024-11-05`..`2026-01-26`), `GET /.well-known/agent.json`, `GET /openapi.json` (OpenAPI 3.1.0), `/api/v1/*` REST routes, and real-time Server-Sent Events (`GET /api/v1/events`).
  - **10 Read & Write MCP Tools** (with MCP annotations & `structuredContent`): `gme_status`, `gme_telemetry`, `gme_mode`, `gme_profiles`, `gme_classify_game`, `gme_live_session`, `gme_health_audit`, `gme_services_policy`, `gme_oc_profile`, and `gme_config`.
  - **4 Live Resources:** `gme://status`, `gme://telemetry`, `gme://profiles`, and `gme://config` (secrets redacted).
  - **3 Built-In Prompts:** `tune-game-profile`, `diagnose-frame-pacing`, and `audit-session-stability`.
- **Universal Zero-Dependency Python Stdio & HTTP MCP Server (`mcp/game_mode_extreme_mcp.py`):**
  - Fast-path proxies live `http://127.0.0.1:18440/mcp` with full Named Pipe & standalone offline fallback (`config.json`, `active_live_session.json`, `sessions/*.json`, and the real 3-Layer Auto-Classifier).
  - Supports `--http`, `--print-config [http|stdio|claude|cursor|antigravity|codex|vscode]`, and a 34-check isolated `--self-test` (temporary directory only — never touches live config or hardware).
- **Native Zero-Python Windows MCP CLI (`Services/GameModeAgentCli.cs`, `App.xaml.cs`):**
  - Added `GameModeExtreme.exe --mcp` (native Windows stdio MCP server), `GameModeExtreme.exe --mcp-config [target]`, and `--help`.
  - Added typed `AgentConfig` (`agent` section) to `Models/GamingModeConfig.cs` and `config/config.example.json` so WPF saves preserve all MCP guardrails cleanly.
- **Daemon IPC Mode Commands:** Added `light-multitask` and `bypass` Named Pipe IPC commands in `daemon/gaming_mode_watcher.py` and updated `scripts/sync-daemon.ps1` + `daemon/gaming-mode.ps1`.
- **Defense-in-Depth Security & Hardware Guardrails:**
  - Loopback-only (`127.0.0.1`) default, strict browser `Origin:` CSRF rejection (`403`), `Cache-Control: no-store`, constant-time Bearer token auth (`hmac.compare_digest`), master kill switch (`agent_mcp_enabled` -> `503`), automatic secret redaction, anti-escalation check in `gme_config`, and strict `agent_allow_oc: false` default + `confirm: true` + hard clock/voltage/wattage ceilings + `lock_vram_p0` TGP warning guard.
- **Public Open-Source Packaging, AI Discovery & CI:**
  - Added `llms.txt`, `AGENTS.md`, `mcp/README.md`, `skills/game-mode-extreme/SKILL.md`, `SECURITY.md`, `CONTRIBUTING.md`, and `.github/workflows/ci.yml` (Windows `.NET 8` zero-warning Release build + Python syntax + `--self-test` + native CLI check + Zero-PII audit).

### Changed
- Sanitized remaining reference display/host comments in `daemon/gaming_mode_watcher.py` and `UI/MainWindow.xaml` for clean public release.
- Upgraded `README.md` with AI-native quickstart, example agent prompts, full MCP/REST/SSE documentation, and badges.

## [v3.1.0] — 2026-11-29

### Added
- **Light Multitask Mode (`multitask_mode: true`)**: First-class per-game mode for lightweight indie, roguelike, deckbuilder, puzzle, and tactics games. Keeps Chrome, Antigravity, voice dictation, Beeper, 1Password, Raycast, PowerToys, dual monitors, desktop audio, Tailscale exit node, Windows key, and touchpad completely untouched while applying a quiet power mode (`balance`, restored on quit) and recording 1 Hz NVML + E-core PresentMon ETW telemetry.
- **Bypass Completely Mode (`skip_lockdown: true`)**: Optional per-game bypass that ignores a title completely (no power switch, no lockdown, no telemetry) while still allowing heavy titles launched alongside it to engage Full Lockdown.
- **3-Layer Auto-Classifier (`daemon/gaming_auto_classifier.py`)**:
  - **Layer 1 (Instant Offline Fingerprint, < 5 ms):** Evaluates install size (`SizeOnDisk`) and exact binary/engine signatures (DLSS, FSR, XeSS, Ray Tracing, Unreal shipping builds, Anti-Cheat, DirectStorage vs LÖVE2D, Godot, GameMaker, RPG Maker, Ren'Py, Unity) on Day 1 launch.
  - **Layer 2 (Async Background Steam Store Metadata Cache):** Fetches and caches minimum GPU tier, minimum RAM, and genres/categories from Steam Store `appdetails` in the background without ever blocking launch.
  - **Layer 3 (Closed-Loop Post-Session Telemetry + Windows 11 Toast):** After ≥ 45s of active play, automatically promotes or verifies auto-classified profiles for the next launch (`Full Extreme`, `CPU Sim Boost`, or `Light Multitask`) and sends a non-intrusive Windows 11 Toast notification. Manual user overrides (`auto_classified: false`) are permanently locked and never overwritten.
- **Smart Multi-Game Precedence & Live Transitions:** Automatically resolves Full Lockdown > Light Multitask > Bypass when multiple games run simultaneously, upgrading cleanly from Light Multitask to Full Lockdown if a heavy game launches and transitioning smoothly back when the heavy game exits.
- **Dynamic Steam Library Discovery:** Reads `HKCU\Software\Valve\Steam\SteamPath` and parses `libraryfolders.vdf` across all drives automatically.
- **Public Installer & Portability:** Added `scripts/install.ps1`, `LICENSE` (MIT), and removed all hardcoded user paths/mutexes/task names in favor of dynamic `%USERPROFILE%` / `%USERNAME%` / `Environment.MachineName`.
- **WPF Control Center & CLI Upgrades:**
  - New **3-Layer Auto-Classifier** banner bar (`Auto-Classify`, `Telemetry+Toast`, `Scan & Auto-Classify Unprofiled Games`) on the Per-Game Profiles tab.
  - New **Light Multitask (Keep Desktop)** and **Bypass Completely** 1-click presets, `◇` / `★` / `⊘` + `(Auto)` badges, `Auto L1/L2/L3` provenance display, `Close Antigravity & MCP Fleet` toggle, and `(unchanged)` power mode option.
  - Live `LIGHT MULTITASK ACTIVE` Overview state badge and new `gaming-mode auto-classify` & `gaming-mode classify-preview` CLI commands.

### Fixed
- Fixed Windows PowerShell 5.1 parse error in `daemon/gaming-mode.ps1` caused by non-ASCII em-dashes in UTF-8 without BOM.
- Fixed path-matching fallback bug where games in `ignore_steam_appids` or games with non-matching executable names (e.g., `Lightning.exe` for Opus Magnum) failed to resolve to their Steam profile.
- Expanded `PresentMon` exclude list with desktop/tray utilities so FPS capture stays locked onto games during Light Multitask sessions.

## [v3.0.0] — 2026-11-28

- Initial release of Game Mode Extreme v3: elevated game-only lockdown daemon (`\LegionGamingModeWatcher`), Named Pipe IPC (`\\.\pipe\LegionGamingMode_v2`), Win32 CCD single-external display isolation with exact layout restore, CoreAudio multi-role headphone routing, zero-injection E-core pinned PresentMon 2.3.1 ETW FPS/latency Flight Recorder, NVAPI P0 flat VF-curve OC, Lenovo EC WMI power/triple-fan tuning, and native Windows 11 Fluent/Mica WPF Control Center.
