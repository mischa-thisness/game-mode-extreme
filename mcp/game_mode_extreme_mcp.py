#!/usr/bin/env python3
"""
game_mode_extreme_mcp.py — Universal Zero-Dependency Stdio & HTTP MCP Server
for Game Mode Extreme v3.2 (pure Python 3.12+ stdlib, zero pip packages).

Modes:
  1. Default (stdio MCP):
       Fast-path proxies JSON-RPC 2.0 to the embedded Streamable HTTP MCP server
       at http://127.0.0.1:18440/mcp (override via GME_MCP_URL / GME_MCP_PORT / GME_MCP_TOKEN), sending
       the per-user Bearer token from the agent_token file in the config folder.
       When the daemon HTTP server is offline, seamlessly falls back to local Named Pipe IPC
       and direct ~/.config/gaming-mode/config.json + session telemetry + 3-Layer Auto-Classifier.
  2. --http [--host 127.0.0.1] [--port 18440]:
       Runs standalone Streamable HTTP MCP (/mcp), REST API v1 (/api/v1/*),
       OpenAPI 3.1 (/openapi.json), Agent Discovery Manifest (/.well-known/agent.json),
       and live SSE (/api/v1/events).
  3. --print-config [http|stdio|claude|cursor|antigravity|codex|vscode]:
       Prints a ready-to-paste MCP client configuration snippet.
  4. --self-test:
       Runs a comprehensive, 100% isolated end-to-end verification suite using a temporary
       directory (NEVER touches ~/.config/gaming-mode/, Named Pipe, or live GPU/EC hardware).
"""
from __future__ import annotations

import argparse
import hmac
import http.client
import ipaddress
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.parse

# Locate the daemon modules: next to this script (the install directory scripts\sync-daemon.ps1 deploys it
# to), the sibling daemon/ folder (repo checkout), or the default installed copy (%ProgramFiles%\GameModeExtreme)
_THIS_FILE = Path(__file__).resolve()
_CANDIDATE_DIRS = [
    _THIS_FILE.parent,
    _THIS_FILE.parent.parent / "daemon",
    Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files") / "GameModeExtreme",
]
for _d in _CANDIDATE_DIRS:
    # First match wins, so a checkout always runs its own daemon modules rather than an installed copy.
    if (_d / "gme_agent_server.py").exists():
        if str(_d) not in sys.path:
            sys.path.insert(0, str(_d))
        break

import gme_paths  # noqa: E402

_floor_problem = gme_paths.python_floor_problem()
if _floor_problem:
    # Checked before the agent server is imported, so an old interpreter gets this line, not a traceback.
    sys.stderr.write(f"game_mode_extreme_mcp: {_floor_problem}\n")
    sys.exit(2)

import gme_agent_server as core  # noqa: E402

SERVER_VERSION = core.SERVER_VERSION


def _mcp_base_url() -> str:
    explicit = os.environ.get("GME_MCP_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    host = os.environ.get("GME_MCP_HOST", core.DEFAULT_MCP_HOST).strip() or core.DEFAULT_MCP_HOST
    port = os.environ.get("GME_MCP_PORT", str(core.DEFAULT_MCP_PORT)).strip() or str(core.DEFAULT_MCP_PORT)
    return f"http://{host}:{port}"


def _client_token() -> str:
    """GME_MCP_TOKEN when set (e.g. for a remote daemon), else the per-user token file the server created."""
    return os.environ.get("GME_MCP_TOKEN", "").strip() or core.read_local_token()


_warned: set = set()


def _warn_once(message: str) -> None:
    if message not in _warned:
        _warned.add(message)
        sys.stderr.write(f"game_mode_extreme_mcp: {message}\n")
        sys.stderr.flush()


def token_allowed_for(base_url: str) -> bool:
    """The token only travels over HTTPS or to a loopback address, never in clear text over a network."""
    try:
        parsed = urllib.parse.urlsplit(base_url)
    except ValueError:
        return False
    if parsed.scheme == "https":
        return True
    host = (parsed.hostname or "").rstrip(".").lower()
    if parsed.scheme != "http" or not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


PROOF_OK, PROOF_UNREACHABLE, PROOF_MISMATCH = "ok", "unreachable", "mismatch"

# proxy_to_embedded_mcp status when the request reached the daemon but no answer came back: it may or may
# not have been applied, so it must never be replayed through the offline fallback.
PROXY_RESULT_UNKNOWN = -1
RESULT_UNKNOWN_CODE = -32001

# Connecting is the only step that proves the daemon is down; keep it short so a missing listener costs
# well under a second (Windows retries a refused loopback SYN for about 2 s).
CONNECT_TIMEOUT_LOOPBACK_SEC = 0.5
CONNECT_TIMEOUT_REMOTE_SEC = 5.0
# Waiting for the answer: long enough for the daemon's own 12 s pipe/engine timeouts, longer for mode changes.
READ_TIMEOUT_DEFAULT_SEC = 30.0
READ_TIMEOUT_MODE_SEC = 60.0
READ_TIMEOUT_MODE_SYNC_SEC = 120.0
PROOF_TIMEOUT_SEC = 5.0
# After the daemon was unreachable, go straight to the fallback for this long before trying HTTP again.
HTTP_RETRY_AFTER_SEC = 30.0

_http_skip_until: Dict[str, float] = {}


class DaemonUnreachable(Exception):
    """No connection could be made, so nothing was sent: the offline fallback is safe."""


def _connect_timeout(host: str) -> float:
    h = (host or "").rstrip(".").lower()
    if h == "localhost":
        return CONNECT_TIMEOUT_LOOPBACK_SEC
    try:
        return CONNECT_TIMEOUT_LOOPBACK_SEC if ipaddress.ip_address(h).is_loopback else CONNECT_TIMEOUT_REMOTE_SEC
    except ValueError:
        return CONNECT_TIMEOUT_REMOTE_SEC


def http_exchange(
    base_url: str,
    method: str,
    path: str,
    body: Optional[bytes],
    headers: Dict[str, str],
    read_timeout: float,
) -> Tuple[int, str]:
    """One request on a fresh connection. Raises DaemonUnreachable when the connection (TCP, and TLS for
    https) fails, i.e. before any byte of the request was sent; any later failure propagates as is.

    http.client follows no redirects (an impostor could otherwise bounce the proof nonce to the real server)
    and uses no system/env proxy (it would receive loopback requests, Bearer token included)."""
    try:
        parsed = urllib.parse.urlsplit(base_url)
        host, port = parsed.hostname or "", parsed.port
    except ValueError as e:
        raise DaemonUnreachable(f"invalid URL {base_url!r}: {e}") from e
    if parsed.scheme not in ("http", "https") or not host:
        raise DaemonUnreachable(f"invalid URL {base_url!r}")
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=_connect_timeout(host))
    try:
        try:
            conn.connect()
        except OSError as e:  # refused, connect timeout, TLS handshake failure
            raise DaemonUnreachable(str(e) or type(e).__name__) from e
        if conn.sock is not None:
            conn.sock.settimeout(read_timeout)
        conn.request(method, parsed.path.rstrip("/") + path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()


def read_timeout_for(raw_line: str) -> float:
    """Mode changes wait on the engine (a synchronous Full Lockdown takes tens of seconds)."""
    try:
        req = json.loads(raw_line)
    except ValueError:
        return READ_TIMEOUT_DEFAULT_SEC
    if not isinstance(req, dict) or req.get("method") != "tools/call":
        return READ_TIMEOUT_DEFAULT_SEC
    params = req.get("params")
    if not isinstance(params, dict) or params.get("name") != "gme_mode":
        return READ_TIMEOUT_DEFAULT_SEC
    args = params.get("arguments")
    return READ_TIMEOUT_MODE_SYNC_SEC if isinstance(args, dict) and args.get("sync") else READ_TIMEOUT_MODE_SEC


def check_server_proof(base_url: str, token: str, timeout: float = PROOF_TIMEOUT_SEC) -> str:
    """Ask the server for HMAC(token, nonce) before the token is sent, so a process squatting on the port
    while the daemon is down never receives it. Returns PROOF_OK, PROOF_UNREACHABLE or PROOF_MISMATCH."""
    nonce = secrets.token_hex(16)
    try:
        status, text = http_exchange(
            base_url, "GET", f"{core.TOKEN_PROOF_ROUTE}?nonce={nonce}", None, {"Accept": "application/json"}, timeout
        )
    except Exception:
        return PROOF_UNREACHABLE  # nothing sent but the nonce, so the fallback is safe
    if not 200 <= status < 300:
        return PROOF_MISMATCH  # something answers (a redirect included), but it cannot prove it knows the token
    try:
        body = json.loads(text)
    except ValueError:
        return PROOF_MISMATCH
    proof = body.get("proof") if isinstance(body, dict) else None
    if isinstance(proof, str) and hmac.compare_digest(proof.encode("ascii", "replace"), core.server_proof(token, nonce).encode("ascii")):
        return PROOF_OK
    return PROOF_MISMATCH


def proxy_to_embedded_mcp(raw_line: str) -> Optional[Tuple[int, str]]:
    """(status, body) from the daemon; (PROXY_RESULT_UNKNOWN, reason) when the request was sent but no
    answer arrived; None only when nothing was sent and the offline fallback may handle the line."""
    if os.environ.get("GME_SKIP_PROXY", "").strip() in ("1", "true", "yes"):
        return None
    base_url = _mcp_base_url()
    token = _client_token()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    # A real server always has a token and only serves plain HTTP on loopback. Without a token, or for a
    # plain-HTTP network URL, whatever answers is not the daemon: never let it feed results to the agent.
    if not token:
        return None
    if not token_allowed_for(base_url):
        _warn_once(f"not sending the API token to {base_url}: use https:// or a loopback address.")
        return None
    # Circuit breaker: the daemon was unreachable a moment ago, so skip the connect attempt for a while.
    if time.monotonic() < _http_skip_until.get(base_url, 0.0):
        return None
    proof = check_server_proof(base_url, token)
    if proof == PROOF_UNREACHABLE:
        _http_skip_until[base_url] = time.monotonic() + HTTP_RETRY_AFTER_SEC
        return None  # daemon offline: Named Pipe / offline fallback
    if proof == PROOF_MISMATCH:
        _warn_once(
            f"the server at {base_url} could not prove it holds the API token; "
            "not sending it there and using the local fallback instead."
        )
        return None
    headers["Authorization"] = f"Bearer {token}"
    read_timeout = read_timeout_for(raw_line)
    try:
        status, body = http_exchange(base_url, "POST", "/mcp", raw_line.encode("utf-8"), headers, read_timeout)
    except DaemonUnreachable:
        _http_skip_until[base_url] = time.monotonic() + HTTP_RETRY_AFTER_SEC
        return None  # nothing was sent: the fallback cannot apply anything twice
    except Exception as e:
        # The request went out; the daemon may have applied it. Never replay it through the fallback.
        reason = "timed out" if isinstance(e, TimeoutError) else (str(e) or type(e).__name__)
        return PROXY_RESULT_UNKNOWN, f"no answer from {base_url}/mcp within {read_timeout:g} s ({reason})"
    _http_skip_until.pop(base_url, None)
    return status, body


def render_proxied_response(raw_line: str, status: int, body: str) -> Optional[str]:
    """The JSON-RPC line to write for a proxied request, or None when nothing is owed (202, notifications)."""
    try:
        parsed_req = json.loads(raw_line)
    except ValueError:
        parsed_req = None
    rid = parsed_req.get("id") if isinstance(parsed_req, dict) else None
    is_request = isinstance(parsed_req, dict) and "id" in parsed_req
    if status == PROXY_RESULT_UNKNOWN:
        if not is_request:
            return None
        return json.dumps(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {
                    "code": RESULT_UNKNOWN_CODE,
                    "message": "daemon busy, result unknown: the request reached the Game Mode Extreme daemon but "
                    "no answer arrived, so it may or may not have been applied. Check gme_status before retrying.",
                    "data": {"error": "daemon_busy_result_unknown", "detail": body},
                },
            },
            ensure_ascii=False,
        )
    if status == 202 or not body.strip():
        return None
    if 200 <= status < 300:
        return body.strip()
    # Any other HTTP answer came from the daemon itself (auth, kill switch, a server error after a partial
    # write): surface it and never retry through the fallback.
    try:
        err_body = json.loads(body)
    except ValueError:
        err_body = {"error": body}
    if isinstance(err_body, dict) and "jsonrpc" in err_body:
        return body.strip()
    if not is_request:
        return None
    msg = err_body.get("error", f"HTTP {status}") if isinstance(err_body, dict) else str(err_body)
    return json.dumps(
        {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000 - status, "message": str(msg), "data": err_body}},
        ensure_ascii=False,
    )


# HTTP clients must send the per-user token; the printed config never contains the secret itself.
TOKEN_HEADER_PLACEHOLDER = {"Authorization": "Bearer REPLACE_WITH_CONTENTS_OF_%USERPROFILE%\\.config\\gaming-mode\\agent_token"}


def print_client_config(client: str, host: str = core.DEFAULT_MCP_HOST, port: int = core.DEFAULT_MCP_PORT) -> None:
    script_path = str(_THIS_FILE)
    c = client.lower().strip()
    url = f"http://{host}:{port}/mcp"
    if c == "vscode":
        out: Dict[str, Any] = {
            "servers": {
                "game-mode-extreme": {
                    "type": "http",
                    "url": url,
                    "headers": dict(TOKEN_HEADER_PLACEHOLDER),
                }
            }
        }
    elif c in ("claude", "stdio"):
        out = {
            "mcpServers": {
                "game-mode-extreme": {
                    "command": "python",
                    "args": [script_path],
                }
            }
        }
    else:
        # http, cursor, antigravity, codex
        out = {
            "mcpServers": {
                "game-mode-extreme": {
                    "url": url,
                    "headers": dict(TOKEN_HEADER_PLACEHOLDER),
                }
            }
        }
    print(json.dumps(out, indent=2))


def _use_utf8_stdio() -> None:
    """MCP stdio is UTF-8. Piped stdio on Windows otherwise uses the ANSI code page: '·' or '°C' from the
    daemon would arrive as invalid UTF-8 and a CJK or Polish game name would kill the server."""
    for stream, errors in ((sys.stdin, "replace"), (sys.stdout, "replace")):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors=errors, newline="\n" if stream is sys.stdout else None)
            except (ValueError, OSError):
                pass


def serve_stdio() -> int:
    _use_utf8_stdio()
    ctrl = core.GmeAgentController(engine=None)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue

        proxied = proxy_to_embedded_mcp(line)
        if proxied is not None:
            out = render_proxied_response(line, *proxied)
            if out is not None:
                sys.stdout.write(out + "\n")
                sys.stdout.flush()
            continue

        try:
            req = json.loads(line)
        except Exception as e:
            sys.stdout.write(
                json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}})
                + "\n"
            )
            sys.stdout.flush()
            continue

        code, resp = ctrl.handle_jsonrpc(req)
        if code != 202 and resp is not None:
            sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    return 0


def serve_http(host: str, port: int) -> int:
    srv = core.GmeAgentHttpServer(engine=None, host=host, port=port)
    ok, info = srv.start()
    if not ok:
        sys.stderr.write(f"ERROR: Failed to start Game Mode Extreme HTTP MCP server on {host}:{port}: {info}\n")
        return 1
    sys.stderr.write(f"Game Mode Extreme v{SERVER_VERSION} MCP/REST/SSE listening on {info}/mcp\n")
    sys.stderr.flush()

    stop = False

    def _sig(_signum: int, _frame: Any) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _sig)

    try:
        while not stop:
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


# ---------------------------------------------------------------------------
# Isolated Self-Test Suite (Zero Mutation to User Config or Hardware)
# ---------------------------------------------------------------------------


def _http_req(
    port: int,
    method: str,
    path: str,
    body: Optional[Any] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6.0)
    try:
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8") if not isinstance(body, (bytes, str)) else (
                body.encode("utf-8") if isinstance(body, str) else body
            )
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", errors="replace")
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_hdrs, data
    finally:
        conn.close()


def run_self_test() -> int:
    checks: List[Tuple[str, bool, str]] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))
        status = "PASS" if cond else "FAIL"
        suffix = f" ({detail})" if detail else ""
        print(f"[{status}] {name}{suffix}")

    env_keys = (
        "GME_CONFIG_DIR",
        "GME_STATE_DIR",
        "GME_SKIP_PIPE",
        "GME_SKIP_HARDWARE",
        "GME_SKIP_PROXY",
        "GME_MCP_TOKEN",
        "GME_MCP_HOST",
        "GME_MCP_PORT",
    )
    saved_env = {k: os.environ.get(k) for k in env_keys}
    saved_policy_file = core.hw_limits.POLICY_FILE

    try:
        with tempfile.TemporaryDirectory(prefix="gme_mcp_selftest_") as td:
            tmp_root = Path(td)
            # Isolated admin hardware policy (absent = safe defaults), never the installed one.
            policy_file = tmp_root / "hardware-policy.json"
            core.hw_limits.POLICY_FILE = policy_file
            cfg_dir = tmp_root / "config"
            state_dir = tmp_root / "state"
            sess_dir = state_dir / "sessions"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            sess_dir.mkdir(parents=True, exist_ok=True)

            os.environ["GME_CONFIG_DIR"] = str(cfg_dir)
            os.environ["GME_STATE_DIR"] = str(state_dir)
            os.environ["GME_SKIP_PIPE"] = "1"
            os.environ["GME_SKIP_HARDWARE"] = "1"
            os.environ["GME_SKIP_PROXY"] = "1"
            os.environ.pop("GME_MCP_TOKEN", None)
            os.environ.pop("GME_MCP_HOST", None)
            os.environ.pop("GME_MCP_PORT", None)

            # Seed isolated config with a secret token to test redaction & auth
            seed_cfg = core._default_config_dict()
            seed_cfg["agent"]["agent_remote_token"] = "test-secret-token-12345"
            seed_cfg["agent"]["agent_allow_oc"] = False
            seed_cfg["profiles"]["steam:2379780"] = {
                "enabled": True,
                "name": "Balatro",
                "label": "Light Multitask",
                "multitask_mode": True,
                "skip_lockdown": False,
                "auto_classified": False,
                "actions": {"power_mode": "balance"},
                "tuning": {},
            }
            core.save_config_file(seed_cfg)

            # Seed synthetic game folders for real 3-Layer Classifier verification. They sit under a default
            # game_path_roots entry: the classifier only scans folders inside a game root or the catalog.
            heavy_game_dir = tmp_root / "steamapps" / "common" / "CyberDemo"
            heavy_game_dir.mkdir(parents=True, exist_ok=True)
            (heavy_game_dir / "nvngx_dlss.dll").write_bytes(b"MZ")
            (heavy_game_dir / "CyberDemo.exe").write_bytes(b"MZ")

            light_game_dir = tmp_root / "steamapps" / "common" / "IndieCards"
            light_game_dir.mkdir(parents=True, exist_ok=True)
            (light_game_dir / "love.dll").write_bytes(b"MZ")
            (light_game_dir / "IndieCards.exe").write_bytes(b"MZ" * 1024)

            # Seed synthetic recorded session JSON with PresentMon ETW stats
            fake_session = {
                "id": "20261130_120000",
                "is_live": False,
                "game_name": "CyberDemo",
                "profile_key": "steam:1091500",
                "profile_used": "4K AAA Full Lockdown",
                "started_at": "2026-11-30T11:30:00",
                "ended_at": "2026-11-30T12:00:00",
                "ram_freed_mb": 4200.0,
                "vram_freed_mb": 2950.0,
                "summary": {
                    "duration_sec": 1800.0,
                    "sample_count": 1800,
                    "has_fps": True,
                    "tracked_exe": "CyberDemo.exe",
                    "present_runtime": "DXGI",
                    "total_frames": 216000,
                    "avg_fps": 120.4,
                    "avg_displayed_fps": 120.1,
                    "fps_1_low": 98.2,
                    "fps_0_1_low": 84.5,
                    "avg_frametime_ms": 8.31,
                    "p99_frametime_ms": 10.18,
                    "stutter_count": 3,
                    "pct_stutter_frames": 0.01,
                    "avg_gpu_busy_ms": 7.6,
                    "gpu_busy_pct": 91.5,
                    "avg_cpu_busy_ms": 4.1,
                    "cpu_busy_pct": 49.3,
                    "dominant_present_mode": "Hardware: Independent Flip",
                    "pct_independent_flip": 99.8,
                    "pct_tearing_allowed": 100.0,
                    "max_gpu_temp_c": 73,
                    "avg_gpu_power_w": 168.5,
                    "nvlddmkm_errors": 0,
                    "tdr_resets": 0,
                    "whea_errors": 0,
                },
                "diagnosis": {
                    "primary_bottleneck": "GPU-Bound (Optimal)",
                    "recommendations": ["Clean GPU saturation with zero driver/WHEA errors."],
                },
                "series": [{"t": 1.0, "fps": 120.0, "gt": 72}],
            }
            (sess_dir / "20261130_120000_CyberDemo.json").write_text(json.dumps(fake_session, indent=2), encoding="utf-8")

            # 1. Direct JSON-RPC protocol tests across versions
            ctrl = core.GmeAgentController(engine=None)
            for ver in ("2024-11-05", "2026-01-26"):
                code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": ver}})
                check(f"initialize ({ver})", code == 200 and resp["result"]["protocolVersion"] == ver)

            code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
            check("notifications/initialized -> 202", code == 202 and resp is None)

            code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "ping"})
            check("ping", code == 200 and resp["result"] == {})

            code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
            tool_names = [t["name"] for t in resp["result"]["tools"]]
            expected_tools = {
                "gme_status", "gme_telemetry", "gme_mode", "gme_profiles", "gme_classify_game",
                "gme_live_session", "gme_health_audit", "gme_services_policy", "gme_oc_profile", "gme_config",
            }
            check("tools/list (10 tools + annotations)", set(tool_names) == expected_tools and all("annotations" in t for t in resp["result"]["tools"]))

            code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
            res_uris = [r["uri"] for r in resp["result"]["resources"]]
            check("resources/list (4 resources)", set(res_uris) == {"gme://status", "gme://telemetry", "gme://profiles", "gme://config"})

            code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "gme://config"}})
            cfg_txt = resp["result"]["contents"][0]["text"]
            check("resources/read gme://config redacts secrets", "***REDACTED***" in cfg_txt and "test-secret-token-12345" not in cfg_txt)

            code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "id": 6, "method": "prompts/list"})
            prompt_names = [p["name"] for p in resp["result"]["prompts"]]
            check("prompts/list (3 prompts)", set(prompt_names) == {"tune-game-profile", "diagnose-frame-pacing", "audit-session-stability"})

            code, resp = ctrl.handle_jsonrpc({"jsonrpc": "2.0", "id": 7, "method": "prompts/get", "params": {"name": "tune-game-profile", "arguments": {"game": "CyberDemo"}}})
            check("prompts/get tune-game-profile", code == 200 and len(resp["result"]["messages"]) == 1)

            # 2. Functional tool verification (all 10 tools)
            ok, st = ctrl.call_tool("gme_status", {})
            check("gme_status", ok and st["safety_guardrails"]["agent_allow_oc"] is False)

            ok, tel = ctrl.call_tool("gme_telemetry", {"include_live_session_fps": True})
            check("gme_telemetry (merges ETW FPS)", ok and tel["presentmon_etw"]["avg_fps"] == 120.4)

            ok, clf_h = ctrl.call_tool("gme_classify_game", {"exe_path": str(heavy_game_dir / "CyberDemo.exe")})
            check("gme_classify_game (DLSS -> full)", ok and clf_h["recommended_mode"] == "full" and "DLSS" in clf_h["classifier"]["fingerprint"]["heavy_markers"])

            ok, clf_l = ctrl.call_tool("gme_classify_game", {"exe_path": str(light_game_dir / "IndieCards.exe")})
            check("gme_classify_game (LOVE2D -> light_multitask)", ok and clf_l["recommended_mode"] == "light_multitask" and "LOVE2D" in clf_l["classifier"]["fingerprint"]["light_engines"])

            ok, sess = ctrl.call_tool("gme_live_session", {"mode": "current"})
            check("gme_live_session (current)", ok and sess["session"]["summary"]["fps_1_low"] == 98.2)

            ok, aud = ctrl.call_tool("gme_health_audit", {"hours": 24})
            check("gme_health_audit", ok and aud["health_status"] == "healthy")

            ok, up = ctrl.call_tool("gme_profiles", {"action": "upsert", "profile_key": "exe:indiecards.exe", "name": "Indie Cards", "tier": "light_multitask"})
            ok_g, got = ctrl.call_tool("gme_profiles", {"action": "get", "profile_key": "exe:indiecards.exe"})
            ok_d, _ = ctrl.call_tool("gme_profiles", {"action": "delete", "profile_key": "exe:indiecards.exe"})
            check("gme_profiles CRUD", ok and ok_g and got["tier"] == "light_multitask" and ok_d)

            ok, sp = ctrl.call_tool("gme_services_policy", {"action": "set", "updates": {"stop_chrome": False}})
            check("gme_services_policy update", ok and sp["full_lockdown_policy"]["stop_chrome"] is False)

            ok, m_res = ctrl.call_tool("gme_mode", {"action": "reload_watcher"})
            check("gme_mode reload_watcher", ok and m_res["action"] == "reload_watcher")

            # Security gate matrix for OC & config anti-escalation
            ok_oc_blk, err_oc = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_core_offset_mhz": 100, "confirm": True})
            check("gme_oc_profile blocked when agent_allow_oc=false", (not ok_oc_blk) and err_oc.get("error") == "agent_oc_disabled")

            ok_prof_blk, err_prof = ctrl.call_tool("gme_profiles", {"action": "upsert", "profile_key": "steam:999", "tuning": {"gpu_oc_enabled": True}, "confirm": True})
            check("gme_profiles blocks OC bypass when agent_allow_oc=false", (not ok_prof_blk) and err_prof.get("error") == "agent_oc_disabled")

            ok_esc, err_esc = ctrl.call_tool("gme_config", {"action": "set", "updates": {"agent": {"agent_allow_oc": True}}})
            check("gme_config blocks self-escalation of agent_allow_oc", (not ok_esc) and err_esc.get("error") == "human_edit_required")

            ok_gm, err_gm = ctrl.call_tool("gme_services_policy", {"action": "set", "updates": {"power_mode": "godmode"}, "confirm": True})
            check("gme_services_policy gates power_mode=godmode like OC", (not ok_gm) and err_gm.get("error") == "invalid_policy_updates")

            # agent_allow_oc in the user-writable config.json is ignored (any local process could set it)
            c_now = core.load_config_file()
            c_now["agent"]["agent_allow_oc"] = True
            c_now["agent_allow_oc"] = True
            core.save_config_file(c_now)
            ok_cfg_oc, err_cfg_oc = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_core_offset_mhz": 100, "confirm": True})
            check("agent_allow_oc in config.json does not unlock OC", (not ok_cfg_oc) and err_cfg_oc.get("error") == "agent_oc_disabled")

            # Simulate the administrator opting in through the admin-only hardware policy
            policy_file.write_text(json.dumps({"agent_allow_oc": True}), encoding="utf-8")

            ok_noconf, err_nc = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_core_offset_mhz": 120})
            check("gme_oc_profile requires confirm=true", (not ok_noconf) and err_nc.get("error") == "confirmation_required")

            ok_ceil, err_cl = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_core_offset_mhz": 900, "confirm": True})
            check("gme_oc_profile enforces hardware safety ceiling", (not ok_ceil) and err_cl.get("error") == "safety_ceiling_exceeded")

            ok_p0, err_p0 = ctrl.call_tool("gme_oc_profile", {"action": "set", "lock_vram_p0": True, "confirm": True})
            check("gme_oc_profile guards lock_vram_p0 TGP warning", (not ok_p0) and err_p0.get("error") == "vram_p0_warning_unacknowledged")

            ok_oc_good, res_oc = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_oc_enabled": True, "gpu_core_offset_mhz": 150, "gpu_mem_offset_mhz": 500, "gpu_volt_cap_mv": 925, "confirm": True})
            check("gme_oc_profile allows safe confirmed write when opted in", ok_oc_good and res_oc["global_tuning"]["gpu_core_offset_mhz"] == 150)

            ok_gm2, _ = ctrl.call_tool("gme_services_policy", {"action": "set", "updates": {"power_mode": "godmode"}, "confirm": True, "reload": False})
            check("power_mode=godmode allowed with the policy opt-in and confirm=true", ok_gm2)

            # Piped stdio speaks UTF-8 whatever the ANSI code page (text outside cp1252 used to be garbled or
            # kill the server): a non-ASCII name must survive the output, a non-ASCII argument the input.
            intl_name = "Zażółć Gęślą · 東京 °C"
            intl_key = "exe:zażółć_東京.exe"  # not a valid key: the error echoes it back unchanged
            c_intl = core.load_config_file()
            c_intl["profiles"]["exe:intl.exe"] = {"enabled": True, "name": intl_name, "label": "Light Multitask", "actions": {}, "tuning": {}}
            core.save_config_file(c_intl)
            child_env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}
            child_env["PYTHONUTF8"] = "0"
            lines_in = "".join(
                json.dumps(
                    {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": "gme_profiles", "arguments": {"action": "get", "profile_key": key}}},
                    ensure_ascii=False,
                )
                + "\n"
                for rid, key in ((21, "exe:intl.exe"), (22, intl_key))
            )
            try:
                child = subprocess.run(
                    [sys.executable, str(_THIS_FILE)], input=lines_in.encode("utf-8"), capture_output=True, env=child_env, timeout=60
                )
                outs = [json.loads(ln) for ln in child.stdout.decode("utf-8").splitlines() if ln.strip()]
                got_name = outs[0]["result"]["structuredContent"]["profile"]["name"]
                got_key = outs[1]["result"]["structuredContent"]["profile_key"]
                stdio_detail = f"exit {child.returncode}"
            except Exception as e:  # noqa: BLE001 - reported as a failed check
                got_name = got_key = None
                stdio_detail = f"{type(e).__name__}: {e}"
            check("stdio MCP reads and writes UTF-8 (non-ASCII names)", got_name == intl_name and got_key == intl_key, stdio_detail)

            # 3. Live ephemeral HTTP server tests (port 0 on 127.0.0.1)
            srv = core.GmeAgentHttpServer(engine=None, host="127.0.0.1", port=0)
            started, _ = srv.start()
            port = srv.bound_port
            check("HTTP server binds loopback ephemeral port", started and port > 0, f"127.0.0.1:{port}")
            try:
                auth_ok = {"Authorization": "Bearer test-secret-token-12345"}
                auth_bad = {"Authorization": "Bearer wrong-token"}

                # Legacy plaintext agent_remote_token moved into the owner-only token file (same value)
                cfg_after = core.load_config_file()
                check(
                    "Legacy config token migrated to token file",
                    core.read_local_token() == "test-secret-token-12345"
                    and srv.local_token == "test-secret-token-12345"
                    and cfg_after["agent"]["agent_remote_token"] == "",
                )

                # Browser Origin rejection (403)
                sc, hdrs, _ = _http_req(port, "GET", "/api/v1/status", headers={**auth_ok, "Origin": "https://evil.example"})
                check("HTTP rejects browser Origin header (403)", sc == 403 and hdrs.get("cache-control") == "no-store")

                # DNS-rebinding guard: foreign Host header (421), discovery included
                sc_h1, _, _ = _http_req(port, "GET", "/api/v1/status", headers={**auth_ok, "Host": "rebind.example:18440"})
                sc_h2, _, _ = _http_req(port, "GET", "/.well-known/agent.json", headers={"Host": "rebind.example"})
                check("HTTP rejects foreign Host header (421)", sc_h1 == 421 and sc_h2 == 421)

                # Bearer token enforcement on loopback (401 none / 401 bad / 200 good)
                sc_none, _, _ = _http_req(port, "GET", "/api/v1/status")
                sc_none_rpc, _, _ = _http_req(port, "POST", "/mcp", body={"jsonrpc": "2.0", "id": 9, "method": "ping"})
                check("HTTP requires Bearer token on loopback (401 without)", sc_none == 401 and sc_none_rpc == 401)
                sc_bad, _, _ = _http_req(port, "GET", "/api/v1/status", headers=auth_bad)
                sc_good, hdrs_g, body_g = _http_req(port, "GET", "/api/v1/status", headers=auth_ok)
                check("HTTP constant-time Bearer auth (401 bad / 200 good)", sc_bad == 401 and sc_good == 200 and hdrs_g.get("cache-control") == "no-store")

                # Server proof (no token needed; HMAC of the nonce, never the token itself)
                nonce = "0123456789abcdef0123456789abcdef"
                sc_p, _, body_p = _http_req(port, "GET", f"{core.TOKEN_PROOF_ROUTE}?nonce={nonce}")
                check(
                    "GET server proof (HMAC-SHA256 over nonce)",
                    sc_p == 200
                    and json.loads(body_p).get("proof") == core.server_proof("test-secret-token-12345", nonce)
                    and "test-secret-token-12345" not in body_p,
                )

                # Client side: proof accepted from the real server, refused from an impostor, token only to loopback/https
                base = f"http://127.0.0.1:{port}"
                check(
                    "Proxy verifies server proof before sending the token",
                    check_server_proof(base, "test-secret-token-12345") == PROOF_OK
                    and check_server_proof(base, "some-other-token-0123456789") == PROOF_MISMATCH
                    and token_allowed_for(base)
                    and token_allowed_for("https://gaming-pc.example:18440")
                    and not token_allowed_for("http://192.0.2.10:18440"),
                )

                # Discovery manifest & OpenAPI 3.1 (served without a token)
                sc_m, _, body_m = _http_req(port, "GET", "/.well-known/agent.json")
                sc_o, _, body_o = _http_req(port, "GET", "/openapi.json")
                check("GET /.well-known/agent.json", sc_m == 200 and json.loads(body_m)["name"] == "game-mode-extreme")
                check("GET /openapi.json (OpenAPI 3.1.0)", sc_o == 200 and json.loads(body_o)["openapi"] == "3.1.0")

                # Streamable HTTP /mcp POST + session header
                sc_rpc, hdrs_rpc, body_rpc = _http_req(
                    port,
                    "POST",
                    "/mcp",
                    body={"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "gme_status", "arguments": {}}},
                    headers=auth_ok,
                )
                rpc_j = json.loads(body_rpc)
                check("POST /mcp tools/call + Mcp-Session-Id", sc_rpc == 200 and "mcp-session-id" in hdrs_rpc and rpc_j["result"]["structuredContent"]["ok"] is True)

                # SSE /api/v1/events?once=1
                sc_sse, hdrs_sse, body_sse = _http_req(port, "GET", "/api/v1/events?once=1", headers=auth_ok)
                check("GET /api/v1/events SSE", sc_sse == 200 and "text/event-stream" in hdrs_sse.get("content-type", "") and "event: status" in body_sse)

                # Config redaction over REST
                sc_cfg, _, body_cfg = _http_req(port, "GET", "/api/v1/config", headers=auth_ok)
                check("GET /api/v1/config never returns the token", sc_cfg == 200 and "test-secret-token-12345" not in body_cfg)

                # Master kill switch -> 503 on /mcp & /api/v1/status, 200 on manifest
                c_kill = core.load_config_file()
                c_kill["agent"]["agent_mcp_enabled"] = False
                core.save_config_file(c_kill)
                sc_k1, _, _ = _http_req(port, "POST", "/mcp", body={"jsonrpc": "2.0", "id": 11, "method": "ping"}, headers=auth_ok)
                sc_k2, _, _ = _http_req(port, "GET", "/api/v1/status", headers=auth_ok)
                sc_k3, _, body_k3 = _http_req(port, "GET", "/.well-known/agent.json", headers=auth_ok)
                check("Master kill switch (503 /mcp & /api/v1/*, 200 manifest)", sc_k1 == 503 and sc_k2 == 503 and sc_k3 == 200 and json.loads(body_k3)["mcp_enabled"] is False)
            finally:
                srv.stop()
    finally:
        core.hw_limits.POLICY_FILE = saved_policy_file
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    failed = [c for c in checks if not c[1]]
    print(f"\nSelf-test summary: {len(checks) - len(failed)}/{len(checks)} passed.")
    return 0 if not failed else 1


def main() -> None:
    parser = argparse.ArgumentParser(
        description=f"Game Mode Extreme v{SERVER_VERSION} Universal MCP Server (stdio & Streamable HTTP)"
    )
    parser.add_argument("--http", action="store_true", help="Run standalone Streamable HTTP MCP + REST API v1 + SSE server")
    parser.add_argument("--host", default=os.environ.get("GME_MCP_HOST", core.DEFAULT_MCP_HOST), help="Bind host for --http (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("GME_MCP_PORT", str(core.DEFAULT_MCP_PORT))), help="Bind port for --http (default 18440)")
    parser.add_argument(
        "--print-config",
        choices=["http", "stdio", "claude", "cursor", "antigravity", "codex", "vscode"],
        help="Print ready-to-paste MCP client JSON configuration snippet",
    )
    parser.add_argument("--self-test", action="store_true", help="Run isolated self-test suite (zero mutation to real config/hardware)")
    args = parser.parse_args()

    if args.print_config:
        print_client_config(args.print_config, host=args.host, port=args.port)
        return
    if args.self_test:
        sys.exit(run_self_test())
    if args.http:
        sys.exit(serve_http(args.host, args.port))
    sys.exit(serve_stdio())


if __name__ == "__main__":
    main()
