# Game Mode Extreme — Workspace Context (`AGENTS.md`)

Read [README.md](README.md), [SECURITY.md](SECURITY.md), and [mcp/README.md](mcp/README.md) for architecture, MCP/REST/SSE protocols, security guardrails, and setup details.

## Quick Orientation
- **Public Repo (MIT):** `https://github.com/mischa-thisness/game-mode-extreme` (v3.2.2)
- **Components:**
  - **Native Win11 Fluent/Mica WPF Control Center & CLI (`App.xaml.cs`, `UI/`, `Models/`, `Services/`):** `.NET 8` (`net8.0-windows`) 7-page desktop app + native zero-Python stdio MCP CLI (`GameModeExtreme.exe --mcp` and `--mcp-config`).
  - **Elevated Lockdown Daemon (`daemon/gaming_mode_watcher.py`):** `OFF <-> MULTITASK <-> LOCKDOWN` state machine running under `\LegionGamingModeWatcher` (`InteractiveToken` + `Highest`), exposing Named Pipe IPC (`\\.\pipe\LegionGamingMode_v2`, Authenticated Users R/W ACL) and an embedded Streamable HTTP MCP / REST v1 / OpenAPI 3.1 / SSE server (`daemon/gme_agent_server.py`, default `127.0.0.1:18440`). Enforces Arrow Lake helper-only E-core pinning (`steamwebhelper.exe`, `epicwebhelper.exe`, `epiconlineserviceshost.exe`, `epiconlineservicesuserhelper.exe` — never parent launcher EXEs like `steam.exe` / `epicgameslauncher.exe` / `eosbootstrapper.exe` so child games never inherit E-core-only masks), active `ensure_pids_full_affinity` repair guard for running game PIDs, live mid-session GPU TDR (`nvlddmkm` 13/14/153 & Display 4101) automatic OC pullback to stock (`0/0/0`), and Epic Online Services (`EOSOverlayRenderer`) / redist helper detection exclusions.
  - **3-Layer Auto-Classifier (`daemon/gaming_auto_classifier.py`):** Layer 1 offline disk/binary fingerprinting (< 5 ms), Layer 2 async Steam Store metadata cache, Layer 3 post-session telemetry self-correction + WinRT Toast.
  - **Hardware & ETW Telemetry (`daemon/gaming_telemetry_hw.py`):** In-process `nvml.dll`, `NtQuerySystemInformation` hybrid P/E-core + DPC sampler, zero-injection E-core-pinned PresentMon ETW collector, dynamic Steam library discovery, and `wevtutil` TDR/WHEA stability audit.
  - **Hardware & Audio Helpers (`daemon/gaming_hw_helper.ps1`, `daemon/gaming_audio_helper.ps1`):** Lenovo `LENOVO_OTHER_METHOD` WMI triple-fan/power limits, NVAPI `SetClockBoostTable` flat VF-curve voltage cap, and COM CoreAudio multi-role switching.
  - **AI / MCP (`mcp/game_mode_extreme_mcp.py`, `mcp/README.md`, `skills/game-mode-extreme/SKILL.md`, `llms.txt`):** Universal zero-dependency Python 3.9+ stdio & `--http` MCP server (`v3.2.2`) with full offline/IPC fallback, `--print-config`, and isolated `--self-test`.
- **Runtime Paths (Never Commit):**
  - Config: `%USERPROFILE%\.config\gaming-mode\config.json` (template: `config/config.example.json`)
  - State & Telemetry: `%USERPROFILE%\.local\state\gaming-mode\` (`watcher.log`, `active_live_session.json`, `steam_meta_cache.json`, `sessions/*.json`)
  - Deployed Scripts: `%USERPROFILE%\.local\bin\` (synced via `scripts/sync-daemon.ps1`)
- **Build & Test Commands:**
  - `dotnet build GameModeExtremeWin.csproj -c Release`
  - `python -m py_compile daemon/gaming_mode_watcher.py daemon/gaming_telemetry_hw.py daemon/gaming_auto_classifier.py daemon/gme_agent_server.py mcp/game_mode_extreme_mcp.py`
  - `python mcp/game_mode_extreme_mcp.py --self-test` (100% isolated temp directory — zero mutation to user config or live hardware!)
- **Security & Hardware Safety Rules:**
  - Never commit personal hostnames, IPs, serials, tokens, or hardcoded user paths.
  - Embedded HTTP server (`daemon/gme_agent_server.py`) rejects browser `Origin:` headers (`403 browser_origin_forbidden`) and enforces a strict `Host:` header allowlist (`127.0.0.1`, `localhost`, `::1` on loopback; IP literals / `*.ts.net` on authenticated remote peers; rejects duplicate/untrusted `Host:` with `403 invalid_host_header`) against localhost DNS rebinding.
  - Keep `agent.agent_allow_oc: false` by default; OC mutations require explicit human opt-in in `config.json` + `confirm: true` + hard safety ceilings.
  - Keep `lock_vram_p0: false` (setting it true triggers a `-50 W` / 125 W TGP fallback on RTX 5090 Laptop `GB203`).
