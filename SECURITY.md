# Security Policy

## Architecture & Threat Model

**Game Mode Extreme** is a zero-cloud, local-first Windows 11 system utility. It does not phone home to any proprietary backend (the optional Layer 2 auto-classifier queries only Steam's public unauthenticated `store.steampowered.com/api/appdetails` endpoint and can be disabled via `"fetch_steam_metadata": false`).

### Privilege Boundaries
- **Elevated Background Daemon (`\LegionGamingModeWatcher`):** Runs with `InteractiveToken` + `HighestAvailable` because Win32 `SetDisplayConfig`, Windows services (`WSearch`, `ApolloService`), Kernel ETW PresentMon, Standby RAM purge (`SeProfileSingleProcessPrivilege`), and Lenovo EC WMI require elevation.
- **Admin-Only Code Location:** Because that task runs with the full administrator token and can be restarted on demand by the unelevated UI and CLI, everything it executes must be writable by administrators only. Otherwise any program running as the user could gain administrator rights without a UAC prompt.
  - `scripts/install.ps1` (run elevated) installs the daemon modules, both PowerShell helpers and the CLI to `%ProgramFiles%\GameModeExtreme` and refuses any target directory or Python interpreter that a non-administrator can modify (owner, ACL and junction check on the file and every parent directory). A per-user Python (`%LOCALAPPDATA%\Programs\Python`, Microsoft Store alias) is rejected; install Python for all users.
  - The task is registered with the interpreter's absolute path, `-I` (isolated mode: no `PYTHON*` variables, no per-user `site-packages`, no working directory on `sys.path`) and the install directory as working directory.
  - The daemon resolves its helper scripts from its own directory and calls Windows tools (`sc.exe`, `schtasks.exe`, `taskkill.exe`, `wevtutil.exe`, `powershell.exe`, `cmd.exe`) by absolute System32 path obtained from the Win32 API, not from `PATH` or `%SystemRoot%`. `nvml.dll` is loaded by absolute path.
  - Elevated PowerShell helpers run with `-NoProfile`, a `PSModulePath`/`PATH` limited to system directories, and a private `TEMP` below the install directory.
  - Every process the daemon starts with its own token gets an environment built from an allow-list (`gme_paths.elevated_child_env`), never a copy of the user's: per-user variables such as `COR_PROFILER`, `DOTNET_STARTUP_HOOKS`, `COMPlus_*`, `PSModulePath`, `SystemRoot` or `ComSpec` would otherwise load user code into an elevated .NET or PowerShell child.
  - The installer's ACL check also counts inherit-only grants (they reach files created later, such as `__pycache__` and the helpers' compiled output) and checks the interpreter's `python3*.dll`, `DLLs`, `Lib` and `Lib\site-packages`.
  - Nothing under `%USERPROFILE%` is executed elevated. Third-party tools that live in the user profile are started or signalled through the medium-integrity launcher described below.
  - **Not covered:** the helper scripts are not Authenticode-signed yet, so they still run with `-ExecutionPolicy Bypass`; their integrity rests on the install directory ACL. Running the watcher from a source checkout (development only) puts you back outside this boundary, and the daemon logs a warning when it starts from a location outside Program Files.
  - **Upgrading from 3.2.0 or earlier:** re-run `scripts\install.ps1` from an elevated PowerShell. It re-registers the existing task against the new location. Then delete the old copies in `%USERPROFILE%\.local\bin` (or pass `-RemoveLegacy`).
- **User-Owned Data Directories:** Config, state, log and session files stay in the user profile (`%USERPROFILE%\.config\gaming-mode`, `%USERPROFILE%\.local\state\gaming-mode`, `%LOCALAPPDATA%`) so the unelevated UI can read and edit them, but the daemon writes them as administrator. All daemon writes, renames and deletes there go through `daemon/gme_safe_io.py`: the parent directory is opened without following links and its final path must equal the requested path, the file is then opened, renamed or deleted relative to that directory handle, a link planted in place of a data file is removed rather than followed, and hard-linked files are never written through. A `sessions` folder or `watcher.log` that has been turned into a junction or symbolic link is refused, so the daemon cannot be steered into creating, overwriting or deleting files elsewhere.
  - Consequence: these directories must be real directories. If one of them is itself a junction or symbolic link, or is reached through a `subst` or mapped network drive, the daemon stops writing config, state, logs and sessions there. A relocated profile root (`%USERPROFILE%` behind a junction) keeps working.
  - The runtime-compiled CoreAudio wrapper (`Add-Type` in `gaming_audio_helper.ps1`) compiles in the private `TEMP` below the install directory instead of the user's `%TEMP%`. Shipping it as a precompiled, signed DLL is still open.
  - Files are still *read* from these directories with ordinary file APIs; their content is treated as untrusted input.
- **Medium-Integrity App Restore:** Desktop applications relaunched after a game session (e.g., Chrome, 1Password, Beeper, Antigravity) are explicitly spawned at **Medium Integrity** by duplicating `explorer.exe`'s primary desktop token (`CreateProcessWithTokenW`), never inheriting Administrator privileges.
- **Named Pipe IPC (`\\.\pipe\LegionGamingMode_v2`, `daemon/gme_pipe.py`):** Reachable by the interactive user's own unelevated tools with zero UAC prompts, and by nobody else.
  - The DACL is `D:(D;;GA;;;NU)(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;<interactive user SID>)`: network logons are denied and no other local account has any access (earlier releases granted read/write to every Authenticated User, including remote SMB logons).
  - The pipe is created with `PIPE_REJECT_REMOTE_CLIENTS`, and the daemon refuses clients from another logon session (`GetNamedPipeClientSessionId`), so with fast user switching a second user's tools cannot drive this user's daemon.
  - The first instance uses `FILE_FLAG_FIRST_PIPE_INSTANCE` and a listening instance is always kept: the daemon never joins a pipe somebody else created first, and the name does not disappear while it runs. If another process owns the name, the daemon logs it and retries instead of sharing it.
  - Clients (Control Center, `gaming-mode` CLI, MCP fallbacks) open the pipe at `SecurityIdentification` level, so a rogue server cannot impersonate them, and only talk to a pipe owned by SYSTEM, Administrators or their own account and served from their own logon session (the PowerShell CLI checks the owner only). A pipe squatted by another account while the daemon is down is treated as "daemon offline".
  - Several clients are served concurrently and every read and write has a timeout, so a client that connects and stays silent cannot block the UI, the CLI or the agents.
  - **Not covered here:** the interactive user can send any pipe command, including `gpu-oc-set`, `fan-fullspeed` and `vram-p0-lock`; these are clamped only by `gaming_hw_helper.ps1` today. One shared ceiling table enforced in the daemon is a separate change.

### Embedded MCP / REST / SSE Security Controls (`127.0.0.1:18440`)
- **Mandatory Bearer Token, Loopback Included:** Every route except the discovery documents (`/.well-known/agent.json`, `/openapi.json`) and the server proof (`/api/v1/auth/proof`) requires `Authorization: Bearer <token>`, compared in constant time (`hmac.compare_digest`). Loopback is not trusted on its own: other Windows accounts, WSL/container guests and port forwards (`ssh -R`, `tailscale serve`, dev tunnels) all arrive from `127.0.0.1`.
  - The token is per user: 256 random bits generated on the first start into `%USERPROFILE%\.config\gaming-mode\agent_token`. The file is created with its own DACL (SYSTEM, Administrators and the user; nothing inherited) and a `NO_READ_UP` medium integrity label, so other accounts and low-integrity sandboxes (browser, AppContainer) cannot read it. It is created through `gme_safe_io` (no link following), never with the folder's inherited permissions.
  - `GameModeExtreme.exe --mcp` and `python mcp/game_mode_extreme_mcp.py` read the file themselves. HTTP MCP clients and `curl` must send the header (see `mcp/README.md`).
  - To rotate it, delete the file and restart the daemon (for example sign out and back in); clients that copied the value then need the new one.
  - **Upgrade:** a non-empty `agent.agent_remote_token` in `config.json` is still accepted. On the first start it seeds the token file (when there is none yet) and is then removed from `config.json`, so the value stops being stored in plain text while remote clients that use it keep working.
- **DNS-Rebinding Guard (Host allow-list):** Requests whose `Host` header is not `localhost`, an IP literal (`127.0.0.1`, `[::1]`, a LAN address) or a name listed in `agent.agent_allowed_hosts` are refused with `421 host_not_allowed`, discovery documents included. A rebinding page always sends its own DNS name as `Host`, so it can no longer read status, sessions, config or SSE. Together with the token (which a web page cannot read) this closes the rebinding read path.
- **Browser CSRF Defense:** Every endpoint rejects requests carrying an `Origin:` header (`403 browser_origin_forbidden`) and emits `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- **Loopback-Only Default, TLS for Anything Else:** The server binds to `127.0.0.1`. A non-loopback `agent.agent_mcp_host` (for example `0.0.0.0`) is refused at start unless `agent.agent_tls_cert_file` and `agent.agent_tls_key_file` point to a PEM certificate and key; then the server speaks HTTPS (TLS 1.2+). Peers that are not on loopback are rejected (`403 loopback_only`) when TLS is off. These keys, `agent_mcp_host`/`agent_mcp_port` and `agent_allowed_hosts` can only be changed by a human (`gme_config` answers `403 human_edit_required`).
- **No Environment Overrides in the Elevated Daemon:** The daemon inherits the user's environment, so `GME_MCP_HOST` / `GME_MCP_PORT` are ignored there (only the standalone `mcp --http` server and clients honour them), and `GME_MCP_TOKEN` never configures a server; it is a client-side override only.
- **Exclusive Port & Resource Bounds:** The port is bound with `SO_EXCLUSIVEADDRUSE` (no `SO_REUSEADDR`), so a second server cannot share or steal it, and a bind failure is logged. At most 32 connections are served at once (more are closed), at most 8 SSE streams are open (`503 too_many_event_streams`), and every socket read or write times out after 10 s, so a stalled or flooding local client cannot exhaust threads. The per-request security check reads the agent settings without the daemon's engine lock.
- **Master Kill Switch:** Setting `agent.agent_mcp_enabled: false` immediately returns `503 Service Unavailable` for `/mcp` and `/api/v1/*`.
- **Anti-Escalation & Hardware OC Guardrails:**
  - `agent.agent_allow_oc` defaults to `false`.
  - AI agents cannot self-enable `agent_allow_oc` or modify `agent_remote_token`, the bind address or the TLS / Host settings through `gme_config` (`403 human_edit_required`).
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
