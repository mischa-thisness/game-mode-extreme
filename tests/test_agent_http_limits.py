"""HTTP server denial-of-service bounds and exclusive port binding (SEC-15, COR-32).

Runs the standalone agent HTTP server on an ephemeral loopback port with a temporary config/state folder
and GME_SKIP_PIPE / GME_SKIP_HARDWARE / GME_SKIP_PROXY set, so it never talks to the live daemon, its
port or the hardware.
"""
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-http-test-")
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


class HttpLimitTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, _ENV)
        env.start()
        self.addCleanup(env.stop)
        self.srv = None

    def tearDown(self):
        if self.srv is not None:
            self.srv.stop()

    def start(self, **patches):
        for name, value in patches.items():
            p = mock.patch.object(agent, name, value)
            p.start()
            self.addCleanup(p.stop)
        # Class attributes read the module constants at import time; patch the live ones too.
        if "HTTP_SOCKET_TIMEOUT_SEC" in patches:
            p = mock.patch.object(agent._GmeRequestHandler, "timeout", patches["HTTP_SOCKET_TIMEOUT_SEC"])
            p.start()
            self.addCleanup(p.stop)
        self.srv = agent.GmeAgentHttpServer(engine=None, host="127.0.0.1", port=0)
        if "MAX_SSE_SUBSCRIBERS" in patches:
            self.srv.sse_hub.max_subscribers = patches["MAX_SSE_SUBSCRIBERS"]
        ok, info = self.srv.start()
        self.assertTrue(ok, info)
        if "MAX_HTTP_CONNECTIONS" in patches:
            self.srv._httpd._conn_slots = agent.threading.BoundedSemaphore(patches["MAX_HTTP_CONNECTIONS"])
        return self.srv.bound_port

    def connect(self, port):
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(s.close)
        return s

    def get(self, port, path):
        s = self.connect(port)
        auth = f"Authorization: Bearer {self.srv.local_token}\r\n"
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n{auth}\r\n".encode())
        return s

    def test_silent_connection_is_dropped_after_the_socket_timeout(self):
        port = self.start(HTTP_SOCKET_TIMEOUT_SEC=0.5)
        s = self.connect(port)
        t0 = time.monotonic()
        self.assertEqual(s.recv(1024), b"")  # server closed it
        self.assertLess(time.monotonic() - t0, 4.0)

    def test_connections_beyond_the_cap_are_closed(self):
        port = self.start(MAX_HTTP_CONNECTIONS=2)
        self.connect(port)
        self.connect(port)
        time.sleep(0.3)
        extra = self.connect(port)
        extra.settimeout(3)
        self.assertEqual(extra.recv(1024), b"")

    def test_event_streams_beyond_the_cap_get_503(self):
        port = self.start(MAX_SSE_SUBSCRIBERS=1)
        first = self.get(port, "/api/v1/events")
        self.assertIn(b"200", first.recv(64))
        second = self.get(port, "/api/v1/events")
        self.assertIn(b"503", second.recv(64))

    @unittest.skipUnless(os.name == "nt", "SO_EXCLUSIVEADDRUSE is Windows-only")
    def test_port_is_bound_exclusively(self):
        port = self.start()
        intruder = socket.socket()
        self.addCleanup(intruder.close)
        intruder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with self.assertRaises(OSError):
            intruder.bind(("127.0.0.1", port))
        second = agent.GmeAgentHttpServer(engine=None, host="127.0.0.1", port=port)
        ok, _info = second.start()
        if ok:
            second.stop()
        self.assertFalse(ok, "a second server could bind the same port")


if __name__ == "__main__":
    unittest.main()
