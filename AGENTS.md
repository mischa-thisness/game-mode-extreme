# Game Mode Extreme — Workspace Context (`AGENTS.md`)

Read [README.md](README.md) and [mcp/README.md](mcp/README.md) for architecture, MCP/REST/SSE protocols, and setup details.

## Quick Orientation
- **Public Repo (MIT):** `https://github.com/mischa-thisness/game-mode-extreme` (v3.2.0)
- **Components:**
  - **Native Win11 Fluent/Mica WPF Control Center & CLI (`App.xaml.cs`, `UI/`, `Models/`, `Services/`):** `.NET 8` (`net8.0-windows`) 7-page desktop app + native zero-Python stdio MCP CLI (`GameModeExtreme.exe --mcp` and `--mcp-config`).
  - **Elevated Lockdown Daemon (`daemon/gaming_mode_watcher.py`):** `OFF <-> MULTITASK <-> LOCKDOWN` state machine running under `\LegionGamingModeWatcher` (`InteractiveToken` + `Highest`), exposing Named Pipe IPC (`\\.\pipe\LegionGamingMode_v2`, interactive user's own session only, see `daemon/gme_pipe.py`) and an embedded Streamable HTTP MCP / REST v1 / OpenAPI 3.1 / SSE server (`daemon/gme_agent_server.py`, default `127.0.0.1:18440`).
  - **3-Layer Auto-Classifier (`daemon/gaming_auto_classifier.py`):** Layer 1 offline disk/binary fingerprinting (< 5 ms), Layer 2 async Steam Store metadata cache, Layer 3 post-session telemetry self-correction + WinRT Toast.
  - **Hardware & ETW Telemetry (`daemon/gaming_telemetry_hw.py`):** In-process `nvml.dll`, `NtQuerySystemInformation` hybrid P/E-core + DPC sampler, zero-injection E-core-pinned PresentMon ETW collector, dynamic Steam library discovery, and `wevtutil` TDR/WHEA stability audit.
  - **Hardware & Audio Helpers (`daemon/gaming_hw_helper.ps1`, `daemon/gaming_audio_helper.ps1`):** Lenovo `LENOVO_OTHER_METHOD` WMI triple-fan/power limits, NVAPI `SetClockBoostTable` flat VF-curve voltage cap, and COM CoreAudio multi-role switching.
  - **AI / MCP (`mcp/game_mode_extreme_mcp.py`, `mcp/README.md`, `skills/game-mode-extreme/SKILL.md`, `llms.txt`):** Universal zero-dependency Python 3.12+ stdio & `--http` MCP server with full offline/IPC fallback, `--print-config`, and isolated `--self-test`.
- **Runtime Paths (Never Commit):**
  - Config: `%USERPROFILE%\.config\gaming-mode\config.json` (template: `config/config.example.json`)
  - State & Telemetry: `%USERPROFILE%\.local\state\gaming-mode\` (`watcher.log`, `active_live_session.json`, `steam_meta_cache.json`, `fingerprint_cache.json`, `sessions/*.json`)
  - Deployed Scripts: `%ProgramFiles%\GameModeExtreme\` (admin-only; deployed by `scripts/install.ps1` / `scripts/sync-daemon.ps1` from an elevated shell). The elevated daemon must never execute or import anything from a user-writable location; The repo is the only source of truth (`sync-daemon.ps1` is deploy-only; `scripts/dev-run.ps1` runs the watcher from the checkout); never copy installed files or a live `config.json` back into tracked files. Use `daemon/gme_paths.py` for helper and tool paths, and write into the user-owned config/state folders only through `daemon/gme_safe_io.py`.
- **Build & Test Commands:**
  - `dotnet build GameModeExtremeWin.csproj -c Release`
  - `python -m py_compile daemon/gaming_mode_watcher.py daemon/gaming_telemetry_hw.py daemon/gaming_auto_classifier.py daemon/gme_agent_server.py daemon/gme_config_patch.py daemon/gme_hw_limits.py daemon/gme_paths.py daemon/gme_pipe.py daemon/gme_safe_io.py daemon/gme_win32.py mcp/game_mode_extreme_mcp.py`
  - `python -m unittest discover -s tests` (engine tests use `tests/gme_fakes.py` through the `Effects` seam; never the real machine)
  - `python mcp/game_mode_extreme_mcp.py --self-test` (100% isolated temp directory — zero mutation to user config or live hardware!)
- **Security & Hardware Safety Rules:**
  - Never commit personal hostnames, IPs, serials, tokens, or hardcoded user paths.
  - Keep `agent_allow_oc: false` by default; agent OC mutations require an administrator's opt-in in the admin-only `hardware-policy.json` (never `config.json`) + `confirm: true` + the shared limits in `daemon/gme_hw_limits.py`, which the daemon also enforces for `config.json` profiles and the pipe. Change limits only there (the helper's literals are checked against it by `tests/test_hw_limits.py`).
  - Keep `lock_vram_p0: false` (setting it true triggers a `-50 W` / 125 W TGP fallback on RTX 5090 Laptop `GB203`).
