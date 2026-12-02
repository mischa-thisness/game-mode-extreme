# Changelog

All notable changes to **Game Mode Extreme** are documented in this file.

## [Unreleased]

### Security
- **Elevated daemon moved to an admin-only install (breaking for existing installs):** `scripts/install.ps1` now must run elevated, deploys the daemon, helpers and CLI to `%ProgramFiles%\GameModeExtreme` instead of `%USERPROFILE%\.local\bin`, verifies that the target and the Python interpreter are writable by administrators only, and registers `\LegionGamingModeWatcher` with the interpreter's absolute path, `-I` and the install directory as working directory. A per-user Python is rejected; install Python for all users. An existing task is re-registered automatically; old copies in `.local\bin` are reported (delete them or pass `-RemoveLegacy`) and the `PATH` entry must be changed to the new directory.
- The daemon resolves its helpers from its own directory (`daemon/gme_paths.py`), calls Windows tools and `nvml.dll` by absolute path, runs PowerShell helpers with a system-only `PSModulePath`/`PATH` and a private `TEMP`, and no longer runs the SpaceWin `quit` command elevated.
- **Link-safe writes in user-owned folders (`daemon/gme_safe_io.py`):** the elevated daemon no longer follows junctions, symbolic links or hard links when it writes `config.json`, the state file, `watcher.log`, the live checkpoint, session reports and the Steam metadata cache, or when it prunes old sessions. A config or state directory that is itself a junction/symlink (or sits on a `subst`/mapped drive) is now refused instead of written through.

- **Tailscale exit-node pause is opt-in (behaviour change):** `actions.pause_tailscale_exit_node` now defaults to `false` in the daemon, the agent server, the C# model and `config/config.example.json`, because pausing it sends all traffic out without the VPN. Existing `config.json` files that already contain `"pause_tailscale_exit_node": true` (every config seeded from the old example) keep pausing it; set it to `false` there, or enable it only in the `actions` of the per-game profiles that need the lower ping. Every pause and restore of the exit node now logs and shows a Windows notification, the exit node is restored first on exit, a failed restore is retried and announced, and an exit node an earlier exit could not restore is re-applied at daemon start (unless another exit node has been set since).
- **Secret hygiene in CI:** the audit step now fails on token/private-key patterns and on a non-empty `agent_remote_token` (or `agent_allow_oc: true`) in `config/config.example.json`, and a `gitleaks` job scans the pushed commits. Release builds map the project directory to `/_/` (`PathMap`), so the exe no longer embeds the build machine's user-profile path.

### Fixed
- **Crash-safe lockdown exit:** leaving gaming mode no longer erases the saved snapshot before anything is restored. Each restore step runs on its own, is removed from the persisted snapshot only once it succeeded, and a failing step no longer aborts the rest; failed steps stay recorded and are retried on the next tick or `off` (which now answers `ok: false` with `failed_steps` while anything is outstanding). After 5 attempts the lockdown is released and the remainder is kept under `unrestored` in the state file and in `status`. Entering lockdown persists the snapshot after every change, so a daemon crash mid-entry still knows what to undo. A session-report or Layer 3 failure (for example a full disk) is logged and can no longer keep the machine locked down, and the report is written after the restore. An unguarded `rc_task.returncode` on a timed-out `schtasks /Query` is fixed.
- **Reboot recovery restores everything, not just the VPN exit node:** when Windows restarts during gaming mode (shutdown from a game, a crash or a BSOD), the daemon now restores at its next start what survives a reboot (default audio devices, Legion power mode, Win-key and touchpad locks, fan full speed, the display layout with an extend-topology fallback, and the exit node unless another one has been set since) through the same `restore_from_snapshot` routine the normal exit uses. What the reboot reset by itself (GPU OC offsets, VRAM clock lock, pinned PIDs, stopped services and tray apps) is not touched. Failed steps are retried 3 times, then kept under `unrestored` in the state file, and a Windows notification says what was and was not restored. A reboot is now detected by Windows' boot counter (`BootId`) instead of the wall-clock boot time, so a clock correction is no longer mistaken for one (state files from older versions fall back to the old check once).
- **Per-game GPU OC is undone to your own curve, not to stock:** before a profile's GPU OC is applied, the daemon reads the current P0 core/memory offsets and the full VF-curve deltas (`gpu-oc-get` now reports `vf_deltas_khz`) into the lockdown snapshot, and the exit sets exactly those back (`gpu-oc-set -VfDeltasKhz`), so an existing Legion Toolkit `gpu_oc.json` curve, Afterburner undervolt or manual OC survives a session. If the prior state cannot be read the exit still resets to stock as before, and a restore the helper does not confirm is kept for a retry.
- **Fan full speed no longer rewrites your God Mode preset; EC limits are restored (behaviour change):** `fan_full_speed` used to force God Mode and write the profile's CPU limits plus fixed 83F5 GPU wattages (cTGP 150 W, Dynamic Boost 25 W, cross-power 135 W) even with `custom_power_limits_enabled: false`, and none of it was ever undone. Now fan full speed only switches the fan boost (the power mode follows `actions.power_mode`; enable Custom EC Power Limits in profiles that relied on God Mode). With custom limits enabled, the current EC limits and boost flags are read first (new helper actions `wmi-limits-get` / `wmi-restore`), kept in the snapshot and written back at exit and after a reboot; values that cannot be read are not written, the fixed GPU wattages are only written on machine type `83F5`, and a fan that was already at full speed stays on.
- **Typed Win32 calls:** `Process32FirstW`/`Process32NextW`, `EnumWindows` and `NtSetSystemInformation` were called without `argtypes`, so 64-bit handles were passed as C `int`. The watcher and the telemetry module now share one set of DLL instances and prototypes (`daemon/gme_win32.py`, deployed by the installer) instead of two diverging copies. Dead code (`detect_active_games`, `set_gpu_max_clock`/`reset_gpu_max_clock`, `BRIEF_FILE`, `NORMAL_PRIORITY_CLASS`) and unused imports are removed.
- **AI Coach "Run agy analysis" could hang:** it read stdout to the end before stderr, so a chatty stderr deadlocked it and the 60 s timeout never applied. Both pipes are now drained concurrently and a timed-out `agy.exe` is stopped; the method takes the brief path it actually uses.
- **Python 3.12 is the one supported floor (was documented as 3.9+/3.10+):** on older interpreters `daemon/gme_agent_server.py` failed to compile, the watcher swallowed that error and ran without MCP / REST / SSE, and `mcp/game_mode_extreme_mcp.py` crashed on import. Now `scripts/install.ps1` refuses an interpreter older than 3.12 (existing installs on 3.10/3.11: install Python 3.12+ for all users, then re-run `scripts\install.ps1 -RegisterTask`), the watcher writes the import traceback and an unsupported-version warning to `watcher.log`, the MCP script exits with a one-line version message, the offending f-string is gone, CI runs on Python 3.12 and 3.13, and `pyproject.toml` declares `requires-python`.

### Changed
- **`scripts/sync-daemon.ps1` is deploy-only:** `-Direction pull` and `-IncludeConfig` are gone, so installed files and the live `config.json` can no longer overwrite tracked files (`config/config.example.json` in particular). `-ExportConfig` writes a copy with tokens/secrets blanked to the git-ignored `config/config.local.json`.
- **Development mode:** `scripts/dev-run.ps1` runs the watcher straight from the checkout (helpers are resolved beside the Python modules), so no copy step or second source of truth is needed.
- `gaming-mode ui` looks for `GameModeExtreme.exe` beside the script, in the checkout's `publish\` folder and in the install directory; the hard-coded developer path is removed.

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
- **3-Layer Sovereign Auto-Classifier (`daemon/gaming_auto_classifier.py`)**:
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
