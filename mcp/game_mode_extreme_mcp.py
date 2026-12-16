#!/usr/bin/env python3
"""
game_mode_extreme_mcp.py — Universal Zero-Dependency Stdio & HTTP MCP Server
for Game Mode Extreme v3.2.2 (pure Python 3.9+ stdlib, zero pip packages).

Modes:
  1. Default (stdio MCP):
       Fast-path proxies JSON-RPC 2.0 to the embedded Streamable HTTP MCP server
       at http://127.0.0.1:18440/mcp (override via GME_MCP_URL / GME_MCP_PORT / GME_MCP_TOKEN).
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
import http.client
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.request

# Locate sibling daemon/ module (repo checkout) or deployed ~/.local/bin
_THIS_FILE = Path(__file__).resolve()
_CANDIDATE_DIRS = [
    _THIS_FILE.parent.parent / "daemon",
    Path(os.environ.get("USERPROFILE") or str(Path.home())) / ".local" / "bin",
]
for _d in reversed(_CANDIDATE_DIRS):
    if _d.exists() and str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

import gme_agent_server as core  # noqa: E402

SERVER_VERSION = core.SERVER_VERSION


def _mcp_base_url() -> str:
    explicit = os.environ.get("GME_MCP_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    host = os.environ.get("GME_MCP_HOST", core.DEFAULT_MCP_HOST).strip() or core.DEFAULT_MCP_HOST
    port = os.environ.get("GME_MCP_PORT", str(core.DEFAULT_MCP_PORT)).strip() or str(core.DEFAULT_MCP_PORT)
    return f"http://{host}:{port}"


def proxy_to_embedded_mcp(raw_line: str) -> Optional[Tuple[int, str]]:
    if os.environ.get("GME_SKIP_PROXY", "").strip() in ("1", "true", "yes"):
        return None
    base_url = _mcp_base_url()
    token = os.environ.get("GME_MCP_TOKEN", "").strip()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base_url}/mcp",
        data=raw_line.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        # Surface explicit server policy/auth/kill-switch errors instead of bypassing them
        if e.code in (400, 401, 403, 503):
            return e.code, body
        return None
    except Exception:
        return None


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
                }
            }
        }
    print(json.dumps(out, indent=2))


def serve_stdio() -> int:
    ctrl = core.GmeAgentController(engine=None)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue

        proxied = proxy_to_embedded_mcp(line)
        if proxied is not None:
            status, body = proxied
            if status == 202 or not body.strip():
                continue
            if status in (401, 403, 503):
                # Wrap non-JSON-RPC HTTP security errors into valid JSON-RPC error response
                try:
                    parsed_req = json.loads(line)
                    rid = parsed_req.get("id") if isinstance(parsed_req, dict) else None
                except Exception:
                    rid = None
                try:
                    err_body = json.loads(body)
                except Exception:
                    err_body = {"error": body}
                if isinstance(err_body, dict) and "jsonrpc" in err_body:
                    sys.stdout.write(body.strip() + "\n")
                else:
                    msg = err_body.get("error", f"HTTP {status}") if isinstance(err_body, dict) else str(err_body)
                    sys.stdout.write(
                        json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000 - status, "message": msg, "data": err_body}})
                        + "\n"
                    )
                sys.stdout.flush()
                continue
            sys.stdout.write(body.strip() + "\n")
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

    try:
        with tempfile.TemporaryDirectory(prefix="gme_mcp_selftest_") as td:
            tmp_root = Path(td)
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

            # Seed synthetic game folders for real 3-Layer Classifier verification
            heavy_game_dir = tmp_root / "games" / "CyberDemo"
            heavy_game_dir.mkdir(parents=True, exist_ok=True)
            (heavy_game_dir / "nvngx_dlss.dll").write_bytes(b"MZ")
            (heavy_game_dir / "CyberDemo.exe").write_bytes(b"MZ")

            light_game_dir = tmp_root / "games" / "IndieCards"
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

            # Regression checks: Epic Online Services & EOS Overlay Renderer must never trigger lockdown
            eos_overlay_dir = tmp_root / "Epic Games" / "Epic Online Services" / "managedArtifacts" / "abc"
            eos_overlay_dir.mkdir(parents=True, exist_ok=True)
            (eos_overlay_dir / "EOSOverlayRenderer-Win64-Shipping.exe").write_bytes(b"MZ")
            ok_eos1, clf_eos1 = ctrl.call_tool("gme_classify_game", {"exe_path": str(eos_overlay_dir / "EOSOverlayRenderer-Win64-Shipping.exe")})
            check(
                "gme_classify_game ignores EOSOverlayRenderer & excludes Unreal marker",
                ok_eos1
                and clf_eos1["recommended_mode"] == "ignore"
                and clf_eos1["detection_checks"]["would_ignore"] is True
                and "Unreal" not in clf_eos1["classifier"]["fingerprint"]["heavy_markers"],
            )
            ok_eos2, clf_eos2 = ctrl.call_tool(
                "gme_classify_game",
                {"exe_path": r"C:\Program Files (x86)\Epic Games\Epic Online Services\EpicOnlineServicesUserHelper.exe"},
            )
            check(
                "gme_classify_game ignores EpicOnlineServicesUserHelper",
                ok_eos2 and clf_eos2["recommended_mode"] == "ignore" and clf_eos2["detection_checks"]["would_ignore"] is True,
            )
            # Even with a legacy config missing EOS ignore entries, built-in safety rules still ignore EOS
            c_legacy = core.load_config_file()
            saved_subs = list(c_legacy["ignore_game_path_substrings"])
            saved_exes = list(c_legacy["ignore_game_exes"])
            c_legacy["ignore_game_path_substrings"] = [r"\epic games\launcher\\".rstrip("\\") + "\\"]
            c_legacy["ignore_game_exes"] = ["epicgameslauncher.exe"]
            core.save_config_file(c_legacy)
            ok_eos3, clf_eos3 = ctrl.call_tool(
                "gme_classify_game",
                {"exe_path": r"C:\Program Files (x86)\Epic Games\Epic Online Services\service\EpicOnlineServicesHost.exe"},
            )
            ok_epic_real, clf_epic_real = ctrl.call_tool(
                "gme_classify_game",
                {"exe_path": r"C:\Program Files\Epic Games\Fortnite\FortniteGame\Binaries\Win64\FortniteClient-Win64-Shipping.exe"},
            )
            c_legacy["ignore_game_path_substrings"] = saved_subs
            c_legacy["ignore_game_exes"] = saved_exes
            core.save_config_file(c_legacy)
            check(
                "Built-in ignore rules protect legacy config from EOS while keeping real Epic games",
                ok_eos3
                and clf_eos3["recommended_mode"] == "ignore"
                and ok_epic_real
                and clf_epic_real["recommended_mode"] != "ignore"
                and clf_epic_real["detection_checks"]["matches_game_path_root"] is True,
            )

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

            # Simulate human manually enabling agent_allow_oc in config.json
            c_now = core.load_config_file()
            c_now["agent"]["agent_allow_oc"] = True
            core.save_config_file(c_now)

            ok_noconf, err_nc = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_core_offset_mhz": 120})
            check("gme_oc_profile requires confirm=true", (not ok_noconf) and err_nc.get("error") == "confirmation_required")

            ok_ceil, err_cl = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_core_offset_mhz": 900, "confirm": True})
            check("gme_oc_profile enforces hardware safety ceiling", (not ok_ceil) and err_cl.get("error") == "safety_ceiling_exceeded")

            ok_p0, err_p0 = ctrl.call_tool("gme_oc_profile", {"action": "set", "lock_vram_p0": True, "confirm": True})
            check("gme_oc_profile guards lock_vram_p0 TGP warning", (not ok_p0) and err_p0.get("error") == "vram_p0_warning_unacknowledged")

            ok_oc_good, res_oc = ctrl.call_tool("gme_oc_profile", {"action": "set", "gpu_oc_enabled": True, "gpu_core_offset_mhz": 150, "gpu_mem_offset_mhz": 500, "gpu_volt_cap_mv": 925, "confirm": True})
            check("gme_oc_profile allows safe confirmed write when opted in", ok_oc_good and res_oc["global_tuning"]["gpu_core_offset_mhz"] == 150)

            # 3. Live ephemeral HTTP server tests (port 0 on 127.0.0.1)
            srv = core.GmeAgentHttpServer(engine=None, host="127.0.0.1", port=0, require_token_on_loopback=True)
            started, _ = srv.start()
            port = srv.bound_port
            check("HTTP server binds loopback ephemeral port", started and port > 0, f"127.0.0.1:{port}")
            try:
                auth_ok = {"Authorization": "Bearer test-secret-token-12345"}
                auth_bad = {"Authorization": "Bearer wrong-token"}

                # Browser Origin rejection (403)
                sc, hdrs, _ = _http_req(port, "GET", "/api/v1/status", headers={**auth_ok, "Origin": "https://evil.example"})
                check("HTTP rejects browser Origin header (403)", sc == 403 and hdrs.get("cache-control") == "no-store")

                # Bearer token enforcement (401 vs 200)
                sc_bad, _, _ = _http_req(port, "GET", "/api/v1/status", headers=auth_bad)
                sc_good, hdrs_g, body_g = _http_req(port, "GET", "/api/v1/status", headers=auth_ok)
                check("HTTP constant-time Bearer auth (401 bad / 200 good)", sc_bad == 401 and sc_good == 200 and hdrs_g.get("cache-control") == "no-store")

                # Discovery manifest & OpenAPI 3.1
                sc_m, _, body_m = _http_req(port, "GET", "/.well-known/agent.json", headers=auth_ok)
                sc_o, _, body_o = _http_req(port, "GET", "/openapi.json", headers=auth_ok)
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
                check("GET /api/v1/config redacts secrets", sc_cfg == 200 and "***REDACTED***" in body_cfg and "test-secret-token-12345" not in body_cfg)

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
