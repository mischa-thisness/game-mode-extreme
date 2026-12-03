"""The stdio proxy falls back offline only when nothing was sent, and never replays a possibly-applied request."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-proxy-retry-test-")
_ENV = {
    "GME_CONFIG_DIR": str(Path(_TMP.name) / "config"),
    "GME_STATE_DIR": str(Path(_TMP.name) / "state"),
    "GME_SKIP_PIPE": "1",
    "GME_SKIP_HARDWARE": "1",
}

import gme_agent_server as agent  # noqa: E402

_spec = importlib.util.spec_from_file_location("gme_mcp_proxy_retry_under_test", REPO / "mcp" / "game_mode_extreme_mcp.py")
proxy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proxy)

TOKEN = "proxy-retry-token-0123456789abcdef"
INTL_NAME = "Zażółć · 東京 °C"  # outside cp1252: used to raise UnicodeEncodeError on a piped stdout
WRITE_LINE = json.dumps(
    {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "gme_profiles", "arguments": {"action": "upsert"}}}
)


def tearDownModule():
    _TMP.cleanup()


class _Daemon(BaseHTTPRequestHandler):
    """Proves the token like the real server; /mcp behaves as `mode` says and counts the POSTs it receives."""

    mode = "ok"
    posts = 0

    def log_message(self, *args):
        return

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the slow case: the client already gave up

    def do_GET(self):
        nonce = parse_qs(urlparse(self.path).query).get("nonce", [""])[0]
        self._json(200, {"ok": True, "proof": agent.server_proof(TOKEN, nonce)})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
        type(self).posts += 1
        if self.mode == "slow":
            time.sleep(1.0)
        if self.mode == "error":
            body = b"Internal Server Error"
            self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.mode == "intl":
            body = json.dumps({"jsonrpc": "2.0", "id": 7, "result": {"name": INTL_NAME}}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._json(200, {"jsonrpc": "2.0", "id": 7, "result": {}})


class ProxyRetryTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {**_ENV, "GME_MCP_TOKEN": TOKEN})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("GME_SKIP_PROXY", None)
        proxy._http_skip_until.clear()
        _Daemon.posts = 0

    def start_daemon(self, mode):
        _Daemon.mode = mode
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Daemon)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        os.environ["GME_MCP_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"

    def test_timeout_after_sending_is_reported_not_replayed(self):
        self.start_daemon("slow")
        with mock.patch.object(proxy, "read_timeout_for", return_value=0.3):
            result = proxy.proxy_to_embedded_mcp(WRITE_LINE)
        self.assertIsNotNone(result, "a sent request must never go to the offline fallback")
        status, detail = result
        self.assertEqual(status, proxy.PROXY_RESULT_UNKNOWN)
        self.assertEqual(_Daemon.posts, 1)
        out = json.loads(proxy.render_proxied_response(WRITE_LINE, status, detail))
        self.assertEqual(out["id"], 7)
        self.assertEqual(out["error"]["code"], proxy.RESULT_UNKNOWN_CODE)
        self.assertEqual(out["error"]["data"]["error"], "daemon_busy_result_unknown")

    def test_unknown_result_for_a_notification_writes_nothing(self):
        note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(proxy.render_proxied_response(note, proxy.PROXY_RESULT_UNKNOWN, "timed out"))

    def test_server_error_is_surfaced_not_replayed(self):
        self.start_daemon("error")
        status, body = proxy.proxy_to_embedded_mcp(WRITE_LINE)
        self.assertEqual(status, 500)
        out = json.loads(proxy.render_proxied_response(WRITE_LINE, status, body))
        self.assertEqual(out["id"], 7)
        self.assertEqual(out["error"]["code"], -32500)

    def test_success_passes_through(self):
        self.start_daemon("ok")
        status, body = proxy.proxy_to_embedded_mcp(WRITE_LINE)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(proxy.render_proxied_response(WRITE_LINE, status, body))["result"], {})

    def test_unreachable_daemon_opens_the_circuit_breaker(self):
        os.environ["GME_MCP_URL"] = "http://127.0.0.1:9"  # discard port, nothing listens
        started = time.monotonic()
        self.assertIsNone(proxy.proxy_to_embedded_mcp(WRITE_LINE))
        self.assertLess(time.monotonic() - started, 3.0)
        with mock.patch.object(proxy, "check_server_proof") as proof:
            self.assertIsNone(proxy.proxy_to_embedded_mcp(WRITE_LINE))
        proof.assert_not_called()

    def test_breaker_expires_and_http_is_tried_again(self):
        self.start_daemon("ok")
        base = os.environ["GME_MCP_URL"]
        proxy._http_skip_until[base] = time.monotonic() + 60
        self.assertIsNone(proxy.proxy_to_embedded_mcp(WRITE_LINE))
        proxy._http_skip_until[base] = time.monotonic() - 1
        status, _ = proxy.proxy_to_embedded_mcp(WRITE_LINE)
        self.assertEqual(status, 200)
        self.assertNotIn(base, proxy._http_skip_until)

    def test_connect_failure_raises_daemon_unreachable(self):
        with self.assertRaises(proxy.DaemonUnreachable):
            proxy.http_exchange("http://127.0.0.1:9", "GET", "/", None, {}, 1.0)

    def test_proxied_utf8_reaches_a_piped_client_intact(self):
        self.start_daemon("intl")
        env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}
        env["PYTHONUTF8"] = "0"  # the ANSI code page, as for any MCP client on Windows
        child = subprocess.run(
            [sys.executable, str(REPO / "mcp" / "game_mode_extreme_mcp.py")],
            input=(WRITE_LINE + "\n").encode("utf-8"),
            capture_output=True,
            env=env,
            timeout=60,
        )
        self.assertEqual(child.returncode, 0, child.stderr.decode("utf-8", "replace"))
        self.assertEqual(json.loads(child.stdout.decode("utf-8"))["result"]["name"], INTL_NAME)

    def test_mode_changes_get_a_longer_read_timeout(self):
        def call(args):
            return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "gme_mode", "arguments": args}})

        self.assertEqual(proxy.read_timeout_for(call({"action": "engage_full", "sync": True})), proxy.READ_TIMEOUT_MODE_SYNC_SEC)
        self.assertEqual(proxy.read_timeout_for(call({"action": "disengage"})), proxy.READ_TIMEOUT_MODE_SEC)
        self.assertEqual(proxy.read_timeout_for(WRITE_LINE), proxy.READ_TIMEOUT_DEFAULT_SEC)
        self.assertEqual(proxy.read_timeout_for("not json"), proxy.READ_TIMEOUT_DEFAULT_SEC)


if __name__ == "__main__":
    unittest.main()
