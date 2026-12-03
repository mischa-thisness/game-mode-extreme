"""Apollo/Sunshine active-stream guard: IPv6 sockets and the socket-table size race (COR-34).

The GetExtended*Table calls are replaced by fakes that fill the caller's buffer, so nothing here reads the
real socket tables. The watcher is imported with USERPROFILE/LOCALAPPDATA pointed at a temporary folder.
"""
import ctypes
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-apollo-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_mode_watcher as w  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v


def tearDownModule():
    _TMP.cleanup()


SUN_PID = 4242


def _port(p: int) -> int:
    return w._ntohs_port(p)  # the swap is its own inverse


class FakeTable:
    """GetExtended*Table stand-in: rows per address family; `grow` extra rows appear after the size probe."""

    def __init__(self, rows_by_family, grow=0, fail_family=None):
        self.rows = {k: list(v) for k, v in rows_by_family.items()}
        self.grow = grow
        self.fail_family = fail_family
        self.calls = []

    def __call__(self, buf, size_ref, order, family, table_class, reserved):
        size = size_ref._obj
        self.calls.append((family, buf is not None, size.value))
        if family == self.fail_family:
            return 87  # ERROR_INVALID_PARAMETER
        rows = self.rows.get(family, [])
        if buf is None:
            needed = 4 + sum(ctypes.sizeof(r) for r in rows)
            if self.grow:  # the table grows right after the probe
                rows.extend(type(rows[0])() for _ in range(self.grow))
                self.grow = 0
            size.value = needed
            return w.ERROR_INSUFFICIENT_BUFFER
        needed = 4 + sum(ctypes.sizeof(r) for r in rows)
        if size.value < needed:
            size.value = needed
            return w.ERROR_INSUFFICIENT_BUFFER
        ctypes.memmove(buf, ctypes.byref(ctypes.c_uint32(len(rows))), 4)
        off = 4
        for r in rows:
            ctypes.memmove(ctypes.addressof(buf) + off, ctypes.addressof(r), ctypes.sizeof(r))
            off += ctypes.sizeof(r)
        return 0


def udp4(pid, port):
    return w.MIB_UDPROW_OWNER_PID(dwLocalPort=_port(port), dwOwningPid=pid)


def udp6(pid, port):
    return w.MIB_UDP6ROW_OWNER_PID(dwLocalPort=_port(port), dwOwningPid=pid)


def tcp6(pid, port, state=w.MIB_TCP_STATE_ESTAB):
    return w.MIB_TCP6ROW_OWNER_PID(dwLocalPort=_port(port), dwOwningPid=pid, dwState=state)


class ReadTableTests(unittest.TestCase):
    def test_growth_between_probe_and_fetch_is_retried(self):
        rows = [udp4(1, 53)] * 3
        fetch = FakeTable({w.AF_INET: rows}, grow=500)
        got = w._read_owner_pid_table(fetch, w.AF_INET, w.UDP_TABLE_OWNER_PID, w.MIB_UDPROW_OWNER_PID)
        self.assertEqual(len(got), 503)
        self.assertGreaterEqual(len(fetch.calls), 3, "probe, short fetch, retried fetch")

    def test_unreadable_table_is_none_not_empty(self):
        fetch = FakeTable({}, fail_family=w.AF_INET)
        self.assertIsNone(w._read_owner_pid_table(fetch, w.AF_INET, w.UDP_TABLE_OWNER_PID, w.MIB_UDPROW_OWNER_PID))


class GuardTests(unittest.TestCase):
    def guard(self, udp, tcp):
        procs = {SUN_PID: {"name": "sunshine.exe", "ppid": 4}}
        with (mock.patch.object(w.iphlpapi, "GetExtendedUdpTable", udp),
              mock.patch.object(w.iphlpapi, "GetExtendedTcpTable", tcp),
              mock.patch.object(w, "pids_by_name", lambda procs, names: {SUN_PID}),
              mock.patch.object(w, "log", lambda msg: None)):
            return w.is_apollo_actively_streaming(procs, [])

    def test_ipv6_udp_stream_counts(self):
        streaming, reason = self.guard(FakeTable({w.AF_INET: [udp4(1, 53)], w.AF_INET6: [udp6(SUN_PID, 47998)]}),
                                       FakeTable({}))
        self.assertTrue(streaming)
        self.assertIn("IPv6", reason)

    def test_ipv6_rtsp_session_counts(self):
        streaming, reason = self.guard(FakeTable({}), FakeTable({w.AF_INET6: [tcp6(SUN_PID, 48010)]}))
        self.assertTrue(streaming)
        self.assertIn("RTSP", reason)

    def test_racing_ipv4_table_still_finds_the_stream(self):
        rows = [udp4(1, 53)] * 10 + [udp4(SUN_PID, 48000)]
        streaming, _ = self.guard(FakeTable({w.AF_INET: rows}, grow=300), FakeTable({}))
        self.assertTrue(streaming)

    def test_idle_when_no_stream_socket(self):
        streaming, reason = self.guard(FakeTable({w.AF_INET6: [udp6(SUN_PID, 5353)]}),
                                       FakeTable({w.AF_INET6: [tcp6(SUN_PID, 48010, state=2)]}))
        self.assertFalse(streaming)
        self.assertEqual(reason, "idle")


if __name__ == "__main__":
    unittest.main()
