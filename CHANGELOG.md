# Changelog

All notable changes to **Game Mode Extreme** are documented in this file.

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
