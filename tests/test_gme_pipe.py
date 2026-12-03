"""Named pipe IPC hardening (SEC-2, SEC-10, COR-32, PERF-9, SEC-15, COR-17).

Runs a real gme_pipe.PipeServer on a private, randomly named pipe with a fake handler: it never opens
the daemon's pipe, never starts the daemon and never touches hardware. Windows only.
"""
import ctypes
import os
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

if os.name == "nt":
    import gme_pipe  # noqa: E402
    from ctypes import wintypes  # noqa: E402


def _test_pipe_name() -> str:
    return "\\\\.\\pipe\\GmeTest_" + uuid.uuid4().hex


@unittest.skipUnless(os.name == "nt", "named pipes are Windows-only")
class SddlTests(unittest.TestCase):
    def test_dacl_grants_only_the_interactive_user_and_denies_network(self):
        sddl = gme_pipe.server_sddl("S-1-5-21-1-2-3-1001")
        self.assertTrue(sddl.startswith("D:(D;;GA;;;NU)"), sddl)  # deny first
        self.assertIn("(A;;GRGW;;;S-1-5-21-1-2-3-1001)", sddl)
        self.assertNotIn(";AU)", sddl)
        self.assertNotIn(";WD)", sddl)

    def test_system_daemon_grants_no_user_ace(self):
        self.assertEqual(gme_pipe.server_sddl(gme_pipe.SID_SYSTEM), "D:(D;;GA;;;NU)(A;;GA;;;SY)(A;;GA;;;BA)")

    def test_current_user_sid_is_a_sid(self):
        self.assertRegex(gme_pipe.current_user_sid(), r"^S-1-5-")
        self.assertGreaterEqual(gme_pipe.current_session_id(), 0)


@unittest.skipUnless(os.name == "nt", "named pipes are Windows-only")
class PipeServerTests(unittest.TestCase):
    def setUp(self):
        self.name = _test_pipe_name()
        self.logs = []
        self.release_slow = threading.Event()
        self.server = None

    def tearDown(self):
        self.release_slow.set()
        if self.server is not None:
            self.server.stop()
            self.thread.join(timeout=5)
            self.assertFalse(self.thread.is_alive(), "server did not stop")

    def handler(self, req):
        if req == "slow":
            self.release_slow.wait(10)
            return {"ok": True, "cmd": "slow"}
        if req == "big":
            return {"ok": True, "blob": "x" * 300_000}
        if req == "boom":
            raise RuntimeError("handler failed")
        return {"ok": True, "cmd": req}

    def start(self, **kw):
        self.server = gme_pipe.PipeServer(self.handler, self.logs.append, name=self.name, **kw)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.assertTrue(self.server.ready.wait(5), self.logs)

    def req(self, cmd, **kw):
        return gme_pipe.request(cmd, name=self.name, **kw)

    def test_round_trip(self):
        self.start()
        self.assertEqual(self.req("status"), {"ok": True, "cmd": "status"})

    def test_handler_error_is_reported(self):
        self.start()
        self.assertEqual(self.req("boom"), {"ok": False, "error": "handler failed"})

    def test_large_reply_arrives_complete(self):
        self.start()
        self.assertEqual(len(self.req("big")["blob"]), 300_000)

    def test_slow_command_does_not_block_other_clients(self):
        self.start()
        slow = {}
        t = threading.Thread(target=lambda: slow.update(r=self.req("slow")))
        t.start()
        time.sleep(0.2)
        t0 = time.monotonic()
        self.assertEqual(self.req("status", timeout_ms=1000), {"ok": True, "cmd": "status"})
        self.assertLess(time.monotonic() - t0, 1.0)
        self.release_slow.set()
        t.join(5)
        self.assertEqual(slow["r"], {"ok": True, "cmd": "slow"})

    def test_idle_client_is_dropped_and_does_not_block(self):
        self.start(read_timeout_ms=300)
        k32 = gme_pipe.kernel32
        idle = k32.CreateFileW(self.name, gme_pipe.GENERIC_READ | gme_pipe.GENERIC_WRITE, 0, None, gme_pipe.OPEN_EXISTING, 0, None)
        self.assertNotEqual(idle, gme_pipe.INVALID_HANDLE_VALUE)
        try:
            self.assertEqual(self.req("status", timeout_ms=1000), {"ok": True, "cmd": "status"})
            # The server gives up on the silent client: its read sees the pipe closed.
            time.sleep(0.6)
            buf = ctypes.create_string_buffer(16)
            n = wintypes.DWORD(0)
            self.assertFalse(k32.ReadFile(idle, buf, 16, ctypes.byref(n), None))
        finally:
            k32.CloseHandle(idle)

    def test_request_without_newline_is_served(self):
        self.start()
        k32 = gme_pipe.kernel32
        h = k32.CreateFileW(self.name, gme_pipe.GENERIC_READ | gme_pipe.GENERIC_WRITE, 0, None, gme_pipe.OPEN_EXISTING, 0, None)
        try:
            n = wintypes.DWORD(0)
            self.assertTrue(k32.WriteFile(h, b"status", 6, ctypes.byref(n), None))
            buf = ctypes.create_string_buffer(4096)
            self.assertTrue(k32.ReadFile(h, buf, 4096, ctypes.byref(n), None))
            self.assertIn(b'"cmd": "status"', buf.raw[: n.value])
        finally:
            k32.CloseHandle(h)

    def test_all_instances_busy_then_client_waits_for_a_free_one(self):
        self.start(max_instances=2)  # one listener + one worker
        slow = {}
        t = threading.Thread(target=lambda: slow.update(r=self.req("slow")))
        t.start()
        time.sleep(0.2)
        threading.Timer(0.3, self.release_slow.set).start()
        self.assertEqual(self.req("status", timeout_ms=5000), {"ok": True, "cmd": "status"})
        t.join(5)

    def test_client_from_another_session_is_refused(self):
        self.start(session_id=gme_pipe.current_session_id() + 1000)
        self.assertIsNone(self.req("status", timeout_ms=500))
        self.assertTrue(any("refused client" in m for m in self.logs), self.logs)

    def test_squatted_name_is_not_joined_until_released(self):
        k32 = gme_pipe.kernel32
        squat = k32.CreateNamedPipeW(self.name, gme_pipe.PIPE_ACCESS_DUPLEX, 0, 8, 4096, 4096, 0, None)
        self.assertNotEqual(squat, gme_pipe.INVALID_HANDLE_VALUE)
        try:
            self.server = gme_pipe.PipeServer(self.handler, self.logs.append, name=self.name, squat_retry_sec=0.2)
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.thread.start()
            self.assertFalse(self.server.ready.wait(0.6))
            self.assertTrue(any("already exists" in m for m in self.logs), self.logs)
        finally:
            k32.CloseHandle(squat)
        self.assertTrue(self.server.ready.wait(5), self.logs)
        self.assertEqual(self.req("status"), {"ok": True, "cmd": "status"})

    def test_client_rejects_untrusted_owner(self):
        self.start()
        with mock.patch.object(gme_pipe, "pipe_owner_sid", return_value="S-1-5-21-9-9-9-1234"):
            self.assertIsNone(self.req("status", timeout_ms=500))

    def test_client_trusts_own_account_and_admins(self):
        owners = gme_pipe.trusted_server_owners()
        self.assertIn(gme_pipe.SID_SYSTEM, owners)
        self.assertIn(gme_pipe.SID_ADMINISTRATORS, owners)
        self.assertIn(gme_pipe.current_user_sid(), owners)
        self.assertNotIn("S-1-5-11", owners)  # Authenticated Users

    def test_missing_pipe_is_reported_quickly(self):
        # An absent daemon answers "offline" fast, not after the whole busy-wait timeout.
        t0 = time.monotonic()
        self.assertIsNone(self.req("status", timeout_ms=5000))
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertFalse(gme_pipe.pipe_exists(self.name))

    def test_pipe_exists_while_every_instance_is_busy(self):
        self.start(max_instances=2)
        self.assertTrue(gme_pipe.pipe_exists(self.name))
        t = threading.Thread(target=lambda: self.req("slow"))
        t.start()
        time.sleep(0.2)
        self.assertTrue(gme_pipe.pipe_exists(self.name))
        self.release_slow.set()
        t.join(5)

    def test_server_appearing_shortly_after_the_request_is_reached(self):
        threading.Timer(0.1, self.start).start()
        self.assertEqual(self.req("status", timeout_ms=2000), {"ok": True, "cmd": "status"})

    def test_silent_server_reply_times_out(self):
        self.start()
        t0 = time.monotonic()
        self.assertIsNone(self.req("slow", timeout_ms=500, reply_timeout_ms=400))
        self.assertLess(time.monotonic() - t0, 3.0)


if __name__ == "__main__":
    unittest.main()
