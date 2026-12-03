---
name: game-mode-extreme
description: Inspect and control Game Mode Extreme on Windows 11 — switch Full Lockdown / Light Multitask / Bypass modes, read PresentMon ETW FPS/1%-low/latency & NVML/EC telemetry, classify games with the 3-Layer Auto-Classifier, manage per-game profiles & service pause policies, and audit nvlddmkm/TDR/WHEA driver stability via embedded MCP (127.0.0.1:18440/mcp), stdio MCP, or REST/SSE.
---

# Game Mode Extreme — Portable AI Agent Skill

Use this skill whenever the user wants to inspect or control Windows 11 gaming lockdown, analyze PresentMon ETW FPS/frame-pacing/latency telemetry, classify or profile games (Full Lockdown vs Light Multitask vs Bypass), customize which background apps pause during gaming, or audit GPU driver TDR / WHEA stability.

## Preferred Control Ladder

1. **MCP First (Fastest & Richest):**
   - Connect via stdio with `GameModeExtreme.exe --mcp` / `python mcp/game_mode_extreme_mcp.py` (they authenticate for you), OR Streamable HTTP at `http://127.0.0.1:18440/mcp` (embedded in `\LegionGamingModeWatcher`) with `Authorization: Bearer <token>`.
   - Call `gme_status` (or read `gme://status`) first whenever active mode or guardrails are unknown.
2. **Local REST API / SSE (Non-MCP Agents):**
   - Inspect live schema at `GET http://127.0.0.1:18440/openapi.json`.
   - Every route except discovery needs `Authorization: Bearer <token>` with the per-user token from `%USERPROFILE%\.config\gaming-mode\agent_token`.
   - Read state via `GET http://127.0.0.1:18440/api/v1/status`, subscribe to live state changes via `GET http://127.0.0.1:18440/api/v1/events`, or invoke any tool via `POST http://127.0.0.1:18440/api/v1/tool/<tool_name>`.
3. **CLI Fallback:**
   - `gaming-mode status`, `gaming-mode dry-run`, `gaming-mode telemetry`, `gaming-mode sessions`, `gaming-mode classify-preview`, `gaming-mode on|light-multitask|bypass|off|reload`.

## High-Signal Tool Selection

- **Live state & guardrails:** `gme_status(include_dry_run=true)`
- **Hardware & ETW FPS snapshot:** `gme_telemetry(include_live_session_fps=true)`
- **Session frame-pacing & bottleneck analysis:** `gme_live_session(mode="current")` or `mode="list"`
- **Classify any title before editing profiles:** `gme_classify_game(exe_path=..., steam_appid=..., process_name=...)`
- **Switch modes live:** `gme_mode(action="engage_full" | "engage_light_multitask" | "bypass" | "disengage" | "reload_watcher")`
- **Create/update per-game profiles:** `gme_profiles(action="upsert", profile_key="steam:...", tier="full" | "light_multitask" | "bypass")`
- **Customize paused apps/services:** `gme_services_policy(action="get" | "set", updates={...})`
- **Driver/OC stability audit:** `gme_health_audit(hours=24, include_recent_sessions=true)`

## Hardware Safety & Security Rules

- **Respect `agent_allow_oc: false` (default):** Never attempt to bypass OC protection. If the user wants GPU Core/VRAM offsets, VF voltage caps, or EC power limits adjusted, first check `gme_oc_profile(action="get")`. If `agent_allow_oc` is `false`, tell the user that only an administrator can opt in (`scripts\install.ps1 -AllowAgentOc` from an elevated PowerShell, which writes the admin-only `hardware-policy.json`; `config.json` is ignored for this), then ask for explicit confirmation before calling `gme_oc_profile(action="set", ..., confirm=true)`.
- **Never enable `lock_vram_p0: true`** on RTX 5090 Laptop (`GB203`) — it triggers a mobile driver 125 W TGP fallback (`-50 W`).
- **Always audit stability after OC changes:** Run `gme_health_audit` after benchmark/game sessions to verify `0` `nvlddmkm`, `0` Display-4101 TDR, and `0` WHEA errors.
- **No secret leakage:** Never print, log or store the API token (`agent_token` file, legacy `agent_remote_token`) anywhere but the request header; `gme://config` and `gme_config` redact it automatically.
