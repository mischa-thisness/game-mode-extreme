"""Authentication and Host checks of the agent HTTP server (isolated: temp config/state, ephemeral port)."""
from __future__ import annotations

import http.client
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-auth-test-")
_ENV = {
    "GME_CONFIG_DIR": str(Path(_TMP.name) / "config"),
    "GME_STATE_DIR": str(Path(_TMP.name) / "state"),
    "GME_SKIP_PIPE": "1",
    "GME_SKIP_HARDWARE": "1",
    "GME_SKIP_PROXY": "1",
}

import gme_agent_server as agent  # noqa: E402


def tearDownModule():
    _TMP.cleanup()


class _Base(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, _ENV)
        env.start()
        self.addCleanup(env.stop)
        for k in ("GME_MCP_HOST", "GME_MCP_PORT", "GME_MCP_TOKEN"):
            os.environ.pop(k, None)
        cfg_dir = Path(_ENV["GME_CONFIG_DIR"])
        cfg_dir.mkdir(parents=True, exist_ok=True)
        for f in cfg_dir.iterdir():
            f.unlink()
        self.srv = None

    def tearDown(self):
        if self.srv is not None:
            self.srv.stop()

    def start(self, engine=None):
        self.srv = agent.GmeAgentHttpServer(engine=engine, host="127.0.0.1", port=0)
        ok, info = self.srv.start()
        self.assertTrue(ok, info)
        return self.srv.bound_port

    def req(self, port, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
        try:
            raw = json.dumps(body).encode() if body is not None else None
            hdrs = dict(headers or {})
            if raw is not None:
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    def auth(self):
        return {"Authorization": f"Bearer {self.srv.local_token}"}


class TokenTests(_Base):
    def test_loopback_request_without_token_is_rejected(self):
        port = self.start()
        for method, path in (("GET", "/api/v1/status"), ("GET", "/api/v1/config"), ("GET", "/mcp")):
            status, _ = self.req(port, method, path)
            self.assertEqual(status, 401, path)
        status, _ = self.req(port, "POST", "/api/v1/mode", body={"action": "disengage"})
        self.assertEqual(status, 401)
        status, _ = self.req(port, "POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(status, 401)

    def test_wrong_token_is_rejected_and_file_token_accepted(self):
        port = self.start()
        self.assertEqual(self.req(port, "GET", "/api/v1/status", {"Authorization": "Bearer " + "x" * 43})[0], 401)
        self.assertEqual(self.req(port, "GET", "/api/v1/status", self.auth())[0], 200)
        self.assertEqual(agent.read_local_token(), self.srv.local_token)
        self.assertGreaterEqual(len(self.srv.local_token), 40)

    def test_token_persists_across_restarts(self):
        self.start()
        first = self.srv.local_token
        self.srv.stop()
        self.start()
        self.assertEqual(self.srv.local_token, first)

    def test_discovery_and_proof_need_no_token(self):
        port = self.start()
        self.assertEqual(self.req(port, "GET", "/.well-known/agent.json")[0], 200)
        self.assertEqual(self.req(port, "GET", "/openapi.json")[0], 200)
        nonce = secrets.token_hex(16)
        status, body = self.req(port, "GET", f"{agent.TOKEN_PROOF_ROUTE}?nonce={nonce}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["proof"], agent.server_proof(self.srv.local_token, nonce))
        self.assertNotIn(self.srv.local_token, body)
        self.assertEqual(self.req(port, "GET", f"{agent.TOKEN_PROOF_ROUTE}?nonce=xyz")[0], 400)

    def test_legacy_config_token_is_moved_into_the_token_file(self):
        legacy = "legacy-remote-token-0123456789"
        cfg = agent._default_config_dict()
        cfg["agent"]["agent_remote_token"] = legacy
        agent.save_config_file(cfg)
        port = self.start()
        self.assertEqual(self.srv.local_token, legacy)
        self.assertTrue(self.srv.migrated_legacy_token)
        self.assertEqual(agent.load_config_file()["agent"]["agent_remote_token"], "")
        self.assertEqual(self.req(port, "GET", "/api/v1/status", {"Authorization": f"Bearer {legacy}"})[0], 200)

    def test_daemon_ignores_environment_overrides(self):
        os.environ["GME_MCP_HOST"] = "0.0.0.0"
        os.environ["GME_MCP_PORT"] = "1"
        os.environ["GME_MCP_TOKEN"] = "planted-token-0123456789abcdef"
        daemon_view = agent.get_agent_cfg(agent._default_config_dict(), honor_env=False)
        self.assertEqual(daemon_view["agent_mcp_host"], "127.0.0.1")
        self.assertEqual(daemon_view["agent_mcp_port"], agent.DEFAULT_MCP_PORT)
        self.assertEqual(daemon_view["agent_remote_token"], "")
        # GME_MCP_TOKEN never configures a server, standalone or embedded.
        self.assertEqual(agent.get_agent_cfg(agent._default_config_dict())["agent_remote_token"], "")

    def test_non_loopback_bind_without_tls_is_refused(self):
        srv = agent.GmeAgentHttpServer(engine=None, host="0.0.0.0", port=0)
        ok, info = srv.start()
        if ok:
            srv.stop()
        self.assertFalse(ok)
        self.assertIn("without TLS", info)

    def test_agent_cannot_change_tls_or_host_settings(self):
        ctrl = agent.GmeAgentController(engine=None)
        for key in ("agent_tls_cert_file", "agent_tls_key_file", "agent_allowed_hosts", "agent_mcp_host"):
            ok, err = ctrl.call_tool("gme_config", {"action": "set", "updates": {"agent": {key: "x"}}})
            self.assertFalse(ok, key)
            self.assertEqual(err.get("error"), "human_edit_required", key)

    @unittest.skipUnless(os.name == "nt", "Windows ACL")
    def test_token_file_is_owner_only(self):
        self.start()
        out = subprocess.run(
            ["icacls", str(agent.get_local_token_file())], capture_output=True, text=True, check=True
        ).stdout
        self.assertNotIn("Everyone", out)
        self.assertNotIn("BUILTIN\\Users", out)
        self.assertNotIn("(I)", out)  # nothing inherited from the folder
        self.assertIn("(NW,NR)", out)  # low-integrity processes cannot read it


class HostTests(_Base):
    def test_foreign_host_header_is_rejected(self):
        port = self.start()
        for host in ("evil.example:18440", "attacker.test", "localhost.evil.example"):
            status, body = self.req(port, "GET", "/api/v1/status", {**self.auth(), "Host": host})
            self.assertEqual(status, 421, host)
            self.assertIn("host_not_allowed", body)
        # Discovery documents are behind the Host check too (DNS rebinding reads them otherwise).
        self.assertEqual(self.req(port, "GET", "/.well-known/agent.json", {"Host": "evil.example"})[0], 421)

    def test_loopback_names_and_ip_literals_are_allowed(self):
        port = self.start()
        for host in (f"127.0.0.1:{port}", "localhost", f"LOCALHOST:{port}", "[::1]:9", "localhost.", "10.1.2.3:443"):
            self.assertEqual(self.req(port, "GET", "/api/v1/status", {**self.auth(), "Host": host})[0], 200, host)

    def test_owner_listed_host_is_allowed(self):
        cfg = agent._default_config_dict()
        cfg["agent"]["agent_allowed_hosts"] = ["Gaming-PC.example."]
        agent.save_config_file(cfg)
        port = self.start()
        self.assertEqual(self.req(port, "GET", "/api/v1/status", {**self.auth(), "Host": "gaming-pc.example:18440"})[0], 200)

    def test_host_helper(self):
        self.assertTrue(agent._host_allowed(None, []))
        self.assertFalse(agent._host_allowed("", []))
        self.assertFalse(agent._host_allowed("[::1", []))
        self.assertFalse(agent._host_allowed("rebind.example", []))


if __name__ == "__main__":
    unittest.main()
