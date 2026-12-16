# Security Policy

## Architecture & Threat Model

**Game Mode Extreme** is a standalone native Windows 11 daemon with loopback-bound MCP and local Named Pipe IPC. It does not phone home to any proprietary backend (the optional Layer 2 auto-classifier queries only Steam's public unauthenticated `store.steampowered.com/api/appdetails` endpoint and can be disabled via `"fetch_steam_metadata": false`).

### Privilege Boundaries
- **Elevated Background Daemon (`\LegionGamingModeWatcher`):** Runs with `InteractiveToken` + `HighestAvailable` because Win32 `SetDisplayConfig`, Windows services (`WSearch`, `ApolloService`), Kernel ETW PresentMon, Standby RAM purge (`SeProfileSingleProcessPrivilege`), and Lenovo EC WMI require elevation.
- **Medium-Integrity App Restore:** Desktop applications relaunched after a game session (e.g., Chrome, 1Password, Beeper, Antigravity) are explicitly spawned at **Medium Integrity** by duplicating `explorer.exe`'s primary desktop token (`CreateProcessWithTokenW`), never inheriting Administrator privileges.
- **Named Pipe IPC (`\\.\pipe\LegionGamingMode_v2`):** Protected by an explicit SDDL (`D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;AU)`) scoped to local authenticated users with zero UAC prompts.

### Embedded MCP / REST / SSE Security Controls (`127.0.0.1:18440`)
- **Loopback-Only Default:** Binds strictly to `127.0.0.1` by default and rejects non-loopback peers (`403 loopback_only`).
- **Browser CSRF & DNS-Rebinding Defense:** Every HTTP endpoint rejects requests carrying an `Origin:` header (`403 browser_origin_forbidden`), enforces a strict `Host:` header allowlist (`127.0.0.1`, `localhost`, `::1` on loopback; IP literals / `*.ts.net` on authenticated remote peers) rejecting duplicate or untrusted `Host:` headers (`403 invalid_host_header`), and emits `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- **Constant-Time Remote Auth:** Optional remote access requires configuring `agent.agent_remote_token` (or `GME_MCP_TOKEN`) and sending `Authorization: Bearer <token>`, compared with `hmac.compare_digest`.
- **Master Kill Switch:** Setting `agent.agent_mcp_enabled: false` immediately returns `503 Service Unavailable` for `/mcp` and `/api/v1/*`.
- **Anti-Escalation & Hardware OC Guardrails:**
  - `agent.agent_allow_oc` defaults to `false`.
  - AI agents cannot self-enable `agent_allow_oc` or modify `agent_remote_token` through `gme_config` (`403 human_edit_required`).
  - Even when opted in, OC/EC mutations require explicit `confirm: true`, enforce hard clock/voltage/wattage ceilings, and block `lock_vram_p0: true` without explicit `acknowledge_vram_p0_tgp_warning: true`.
- **Secret Redaction:** `gme://config`, `gme_config`, and `GET /api/v1/config` automatically mask any secret/token fields as `***REDACTED***`.

## Supported Versions

| Version | Supported |
|---|---|
| `3.2.x` | Yes |
| `< 3.2` | Please upgrade to the latest release |

## Reporting a Vulnerability

If you discover a security issue (privilege escalation, IPC/HTTP authentication bypass, CSRF bypass, or unsafe hardware write path), please **do not** open a public issue with exploit details.

Instead, report it privately via [GitHub Security Advisories](https://github.com/mischa-thisness/game-mode-extreme/security/advisories/new). Include reproduction steps, affected version, and suggested remediation if available.
