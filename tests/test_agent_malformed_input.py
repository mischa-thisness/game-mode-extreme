"""Malformed HTTP input gets an error response and unexpected failures are logged (COR-31).

Runs the standalone agent HTTP server on an ephemeral loopback port with a temporary config/state folder
and GME_SKIP_PIPE / GME_SKIP_HARDWARE / GME_SKIP_PROXY set, so it never talks to the live daemon, its
port or the hardware.
"""
import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-http-malformed-test-")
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


class MalformedInputTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, _ENV)
        env.start()
        self.addCleanup(env.stop)
        self.logged = []
        self.srv = agent.GmeAgentHttpServer(engine=None, host="127.0.0.1", port=0, log_fn=self.logged.append)
        ok, info = self.srv.start()
        self.assertTrue(ok, info)
        self.addCleanup(self.srv.stop)

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.bound_port, timeout=10)
        try:
            conn.request("GET", path, headers={"Authorization": f"Bearer {self.srv.local_token}"})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    def test_non_numeric_limit_is_a_400(self):
        status, body = self.get("/api/v1/session?mode=list&limit=abc")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "invalid_query_parameter")
        self.assertEqual(body["parameter"], "limit")

    def test_non_numeric_or_non_finite_hours_is_a_400(self):
        for value in ("abc", "nan", "inf"):
            status, body = self.get(f"/api/v1/health?hours={value}")
            self.assertEqual(status, 400, value)
            self.assertEqual(body["parameter"], "hours")

    def test_valid_numbers_still_work(self):
        status, _ = self.get("/api/v1/health?hours=12.5")
        self.assertEqual(status, 200)
        status, _ = self.get("/api/v1/session?mode=list&limit=5")
        self.assertIn(status, (200, 404))

    def test_unexpected_exception_is_answered_and_logged(self):
        with mock.patch.object(self.srv.controller, "call_tool", side_effect=RuntimeError("boom")):
            status, body = self.get("/api/v1/status")
        self.assertEqual(status, 500)
        self.assertEqual(body["error"], "internal_error")
        self.assertTrue(any("RuntimeError" in m and "/api/v1/status" in m for m in self.logged), self.logged)

    def test_server_log_falls_back_to_stderr_and_never_raises(self):
        httpd = self.srv._httpd
        with mock.patch.object(httpd, "log_fn", side_effect=OSError("disk full")):
            httpd.log("message")  # must not raise
        with mock.patch.object(httpd, "log_fn", None), mock.patch.object(agent.sys, "stderr", None):
            httpd.log("message")  # pythonw.exe: no stderr


if __name__ == "__main__":
    unittest.main()
