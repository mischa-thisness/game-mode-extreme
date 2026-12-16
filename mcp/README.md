# MCP & AI Agent Integration (`game-mode-extreme` v3.2.2)

**Game Mode Extreme** ships with an embedded **Streamable HTTP MCP, REST v1, OpenAPI 3.1, and SSE telemetry & lockdown control server** (`127.0.0.1:18440`). Whenever the background daemon (`\LegionGamingModeWatcher`) or standalone HTTP bridge is running, it exposes:

- **Embedded Streamable HTTP MCP:** `POST http://127.0.0.1:18440/mcp` (pure Python stdlib, zero pip dependencies)
- **Universal Stdio & HTTP MCP:** `python mcp/game_mode_extreme_mcp.py` (Python 3.9+ stdlib, proxies `:18440/mcp` with full Named Pipe & offline config/session/classifier fallback; supports `--http`, `--print-config`, and isolated `--self-test`)
- **Windows Native Zero-Python Stdio MCP:** `GameModeExtreme.exe --mcp` (built right into the `.NET 8` WPF executable)
- **Local REST API v1 + OpenAPI 3.1:** `GET http://127.0.0.1:18440/openapi.json` & `/api/v1/*`
- **Live Server-Sent Events (SSE):** `GET http://127.0.0.1:18440/api/v1/events`
- **Agent Discovery Manifest:** `GET http://127.0.0.1:18440/.well-known/agent.json`

Override the port or auth token anytime via `GME_MCP_PORT`, `GME_MCP_HOST`, and `GME_MCP_TOKEN` environment variables or the `"agent"` section in `%USERPROFILE%\.config\gaming-mode\config.json`.

---

## 1-Step MCP Client Setup

### Option A — Embedded Streamable HTTP MCP (Recommended · Zero Dependencies)
Works with **Antigravity, Cursor, Claude Code, Codex, Windsurf, and OpenAI Agents SDK**:
```json
{
  "mcpServers": {
    "game-mode-extreme": {
      "url": "http://127.0.0.1:18440/mcp"
    }
  }
}
```

**VS Code (`.vscode/mcp.json`):**
```json
{
  "servers": {
    "game-mode-extreme": {
      "type": "http",
      "url": "http://127.0.0.1:18440/mcp"
    }
  }
}
```

### Option B — Stdio MCP (Claude Desktop / Offline Fallback / Zero-Python Windows)

**Python 3.9+ stdlib (zero pip packages, works even when daemon is stopped):**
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

**Windows native binary (zero Python required):**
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

**Config Generators:**
```powershell
python mcp\game_mode_extreme_mcp.py --print-config http
python mcp\game_mode_extreme_mcp.py --print-config claude
python mcp\game_mode_extreme_mcp.py --print-config vscode
GameModeExtreme.exe --mcp-config native
```

---

## MCP Capabilities (Protocol `2024-11-05` .. `2026-01-26`)

All tools declare MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) and return both human-readable JSON `content` and machine-typed `structuredContent`.

### 10 Tools

| Tool | Read-Only | Destructive | Controls |
|---|---|---|---|
| `gme_status` | Yes | No | Active mode (`off` / `full` / `light_multitask` / `bypass`), detected games, active profile, paused apps/services, display topology, Apollo guard, watcher health, and safety guardrails |
| `gme_telemetry` | Yes | No | Live/latest PresentMon ETW FPS, 1%-low, 0.1%-low, GPU busy, flip health, NVML temp/power/clocks/VRAM, hybrid CPU P/E/DPC utilization, and Lenovo EC triple-fan RPM |
| `gme_mode` | No | No | Switch lockdown mode (`engage_full`, `engage_light_multitask`, `bypass`, `disengage`, `reload_watcher`), optionally persisting a profile for `game_key` |
| `gme_profiles` | No | No | `list`, `get`, `upsert`, or `delete` per-game profiles in `config.json` with full schema and OC guardrail validation |
| `gme_classify_game` | Yes | No | Run the real 3-Layer Auto-Classifier on any `exe_path`, `steam_appid`, or `process_name` to explain why it triggers `full`, `light_multitask`, `bypass`, or `ignore` |
| `gme_live_session` | Yes | No | Inspect current live or historical session summaries, PresentMon frame pacing stats, and automated bottleneck diagnoses (`current`, `latest`, `list`, `get`) |
| `gme_health_audit` | Yes | No | Audit Windows System Event Log and saved sessions for `nvlddmkm` (Event 13/14/153), Display TDR (Event 4101), and WHEA hardware stability errors |
| `gme_services_policy` | No | No | Inspect or update which background apps, companion tray tools, overlays, displays, audio routes, and Windows services are paused in Full vs Light Multitask mode |
| `gme_oc_profile` | No | Yes | Inspect or update NVAPI GPU Core/VRAM clock offsets, flat VF voltage cap (mV), and Lenovo EC power/fan limits — **strictly gated by `agent_allow_oc: false` default + `confirm: true` + hard ceilings** |
| `gme_config` | No | No | Read (`agent_remote_token` redacted) or update safe watcher, telemetry, detection, and auto-classifier settings (blocks self-escalation of `agent_allow_oc`) |

### 4 Live Resources (`resources/list`, `resources/read`)
- `gme://status` — Unified live lockdown mode, active games, displays, watcher health & guardrails
- `gme://telemetry` — PresentMon ETW FPS/latency + NVML GPU + CPU P/E/DPC + Lenovo EC sensors
- `gme://profiles` — All configured per-game profiles + discovered Steam/Epic catalog
- `gme://config` — Full `~/.config/gaming-mode/config.json` with all secrets automatically redacted (`***REDACTED***`)

### 3 Built-In Prompts (`prompts/list`, `prompts/get`)
- `tune-game-profile` (`game`, optional `goal`) — Classify a title, review prior sessions, and build an optimal Full Lockdown or Light Multitask profile
- `diagnose-frame-pacing` (optional `session_id`) — Analyze PresentMon ETW frametimes, 1%/0.1% lows, GPU/CPU Busy, Independent Flip %, and DPC/ISR spikes
- `audit-session-stability` (optional `hours`) — Audit `nvlddmkm`, Display-4101 TDR, WHEA counts, thermals, and enforced TGP

---

## Local REST API v1, OpenAPI 3.1 & Live SSE

Every tool is also available over standard local HTTP on `http://127.0.0.1:18440`:

```bash
# Discover capabilities & OpenAPI 3.1 schema
curl -s http://127.0.0.1:18440/.well-known/agent.json
curl -s http://127.0.0.1:18440/openapi.json

# Read live status & telemetry
curl -s http://127.0.0.1:18440/api/v1/status
curl -s http://127.0.0.1:18440/api/v1/telemetry

# Classify an executable through the 3-Layer Auto-Classifier
curl -s -X POST http://127.0.0.1:18440/api/v1/classify \
  -H "Content-Type: application/json" \
  -d '{"steam_appid": 2379780, "game_name": "Balatro"}'

# Keep Chrome open during Full Lockdown
curl -s -X POST http://127.0.0.1:18440/api/v1/services \
  -H "Content-Type: application/json" \
  -d '{"action":"set","updates":{"stop_chrome":false}}'

# Subscribe to real-time mode & state updates (SSE)
curl -N http://127.0.0.1:18440/api/v1/events
```

---

## Security & Hardware Safety Guardrails

1. **Loopback-Only by Default (`127.0.0.1:18440`):** Non-loopback requests are rejected (`403 loopback_only`) unless you explicitly configure `agent.agent_remote_token` (or `GME_MCP_TOKEN`) and bind a non-loopback host, in which case requests must pass constant-time `Authorization: Bearer <token>`.
2. **Browser CSRF / DNS-Rebinding Protection:** Every HTTP endpoint rejects requests carrying a browser `Origin:` header (`403 browser_origin_forbidden`), enforces a strict `Host:` header allowlist (`127.0.0.1`, `localhost`, `::1` on loopback; IP literals / `*.ts.net` on authenticated remote peers) rejecting duplicate or untrusted `Host:` headers (`403 invalid_host_header`), and returns `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
3. **Master Kill Switch (`agent_mcp_enabled`):** Setting `"agent_mcp_enabled": false` immediately disables `/mcp` and `/api/v1/*` with `503 Service Unavailable` (while leaving `/.well-known/agent.json` readable with `"mcp_enabled": false`).
4. **Hardware OC Double-Gate (`agent_allow_oc: false` by Default):**
   - Any OC/EC mutation via `gme_oc_profile` OR OC tuning keys inside `gme_profiles` is blocked (`agent_oc_disabled`) unless the human explicitly edits `config.json` to set `"agent_allow_oc": true`.
   - Agents **cannot** self-enable `agent_allow_oc` via `gme_config` (`403 human_edit_required`).
   - Even when opted in, every OC write requires `confirm: true` and enforces hard hardware ceilings (`Core -250..+450 MHz`, `VRAM -500..+2000 MHz`, `VF Cap 750..1050 mV` or `0`, `CPU PL2 60..210 W`, `PL1 50..165 W`, `Cross-Load 30..105 W`, `CPU Temp 85..105 C`, `GPU Temp 75..87 C`).
   - Setting `lock_vram_p0: true` is additionally guarded behind `acknowledge_vram_p0_tgp_warning: true` because it triggers a `-50 W` (125 W TGP fallback) on RTX 5090 Laptop (`GB203`).
5. **Automatic Secret Redaction:** `gme://config`, `gme_config`, and `GET /api/v1/config` automatically replace any configured tokens/secrets with `***REDACTED***`.

---

## Self-Test & Standalone HTTP Server

```powershell
# Run isolated verification suite (temp dir only — zero mutation to real config or hardware!)
python mcp\game_mode_extreme_mcp.py --self-test

# Run standalone HTTP MCP/REST/SSE server without the elevated daemon
python mcp\game_mode_extreme_mcp.py --http --port 18440
```
