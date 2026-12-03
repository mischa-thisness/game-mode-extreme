"""The stdio proxy only sends the API token to a server that proves it knows it (isolated, ephemeral ports)."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-proxy-test-")
_ENV = {
    "GME_CONFIG_DIR": str(Path(_TMP.name) / "config"),
    "GME_STATE_DIR": str(Path(_TMP.name) / "state"),
    "GME_SKIP_PIPE": "1",
    "GME_SKIP_HARDWARE": "1",
}

import gme_agent_server as agent  # noqa: E402

_spec = importlib.util.spec_from_file_location("gme_mcp_proxy_under_test", REPO / "mcp" / "game_mode_extreme_mcp.py")
proxy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proxy)

TOKEN = "proxy-test-token-0123456789abcdef"


def tearDownModule():
    _TMP.cleanup()


class _Impostor(BaseHTTPRequestHandler):
    """Squats on the port and answers everything, recording the Authorization headers it receives."""

    seen_auth: list = []

    def log_message(self, *args):
        return

    def _reply(self):
        self.seen_auth.append(self.headers.get("Authorization"))
        body = json.dumps({"ok": True, "proof": "0" * 64, "jsonrpc": "2.0", "id": 1, "result": {}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
        self._reply()


class ProxyAuthTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {**_ENV, "GME_MCP_TOKEN": TOKEN})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("GME_SKIP_PROXY", None)

    def serve(self, server):
        t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def test_token_is_not_sent_to_an_impostor(self):
        _Impostor.seen_auth = []
        squatter = HTTPServer(("127.0.0.1", 0), _Impostor)
        self.serve(squatter)
        os.environ["GME_MCP_URL"] = f"http://127.0.0.1:{squatter.server_address[1]}"
        self.assertIsNone(proxy.proxy_to_embedded_mcp('{"jsonrpc":"2.0","id":1,"method":"ping"}'))
        self.assertTrue(_Impostor.seen_auth, "the proof request should have reached the squatter")
        self.assertEqual([a for a in _Impostor.seen_auth if a], [])

    def test_without_a_token_nothing_is_sent_to_whatever_answers(self):
        _Impostor.seen_auth = []
        squatter = HTTPServer(("127.0.0.1", 0), _Impostor)
        self.serve(squatter)
        os.environ["GME_MCP_URL"] = f"http://127.0.0.1:{squatter.server_address[1]}"
        os.environ.pop("GME_MCP_TOKEN", None)
        with mock.patch.object(proxy.core, "read_local_token", return_value=""):
            self.assertIsNone(proxy.proxy_to_embedded_mcp('{"jsonrpc":"2.0","id":1,"method":"tools/list"}'))
        self.assertEqual(_Impostor.seen_auth, [], "no request may reach a server when there is no token")

    def test_plain_http_network_url_is_not_used(self):
        os.environ["GME_MCP_URL"] = "http://192.0.2.10:18440"
        with mock.patch.object(proxy, "check_server_proof") as proof:
            self.assertIsNone(proxy.proxy_to_embedded_mcp('{"jsonrpc":"2.0","id":1,"method":"ping"}'))
        proof.assert_not_called()

    def test_proof_redirect_to_the_real_server_is_not_followed(self):
        cfg = agent._default_config_dict()
        cfg["agent"]["agent_remote_token"] = TOKEN
        Path(_ENV["GME_CONFIG_DIR"]).mkdir(parents=True, exist_ok=True)
        agent.save_config_file(cfg)
        real = agent.GmeAgentHttpServer(engine=None, host="127.0.0.1", port=0)
        ok, info = real.start()
        self.assertTrue(ok, info)
        self.addCleanup(real.stop)
        real_base = f"http://127.0.0.1:{real.bound_port}"
        seen: list = []

        class _Bouncer(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                self.send_response(307)
                self.send_header("Location", real_base + self.path)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                seen.append(self.headers.get("Authorization"))
                self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        bouncer = HTTPServer(("127.0.0.1", 0), _Bouncer)
        self.serve(bouncer)
        bounce_base = f"http://127.0.0.1:{bouncer.server_address[1]}"
        self.assertEqual(proxy.check_server_proof(bounce_base, TOKEN), proxy.PROOF_MISMATCH)
        os.environ["GME_MCP_URL"] = bounce_base
        self.assertIsNone(proxy.proxy_to_embedded_mcp('{"jsonrpc":"2.0","id":1,"method":"ping"}'))
        self.assertEqual(seen, [])

    def test_real_server_gets_the_token(self):
        cfg = agent._default_config_dict()
        cfg["agent"]["agent_remote_token"] = TOKEN
        Path(_ENV["GME_CONFIG_DIR"]).mkdir(parents=True, exist_ok=True)
        agent.save_config_file(cfg)
        srv = agent.GmeAgentHttpServer(engine=None, host="127.0.0.1", port=0)
        ok, info = srv.start()
        self.assertTrue(ok, info)
        self.addCleanup(srv.stop)
        os.environ["GME_MCP_URL"] = f"http://127.0.0.1:{srv.bound_port}"
        status, body = proxy.proxy_to_embedded_mcp('{"jsonrpc":"2.0","id":1,"method":"ping"}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["result"], {})

    def test_offline_server_falls_back(self):
        os.environ["GME_MCP_URL"] = "http://127.0.0.1:9"  # discard port, nothing listens
        self.assertIsNone(proxy.proxy_to_embedded_mcp('{"jsonrpc":"2.0","id":1,"method":"ping"}'))

    def test_token_only_to_loopback_or_https(self):
        self.assertTrue(proxy.token_allowed_for("http://127.0.0.1:18440"))
        self.assertTrue(proxy.token_allowed_for("http://localhost:18440"))
        self.assertTrue(proxy.token_allowed_for("http://[::1]:18440"))
        self.assertTrue(proxy.token_allowed_for("https://gaming-pc.example:18440"))
        self.assertFalse(proxy.token_allowed_for("http://192.0.2.10:18440"))
        self.assertFalse(proxy.token_allowed_for("http://gaming-pc.example:18440"))


if __name__ == "__main__":
    unittest.main()
