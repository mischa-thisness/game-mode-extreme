"""Persistent read-only sensor helper (PERF-1).

The real helper is Windows PowerShell talking to Lenovo WMI, which must not run here. The process
handling in gaming_telemetry_hw.PersistentSensorHelper is exercised against a small Python stand-in
that speaks the same protocol (one request per stdin line, one JSON line back).
"""
import inspect
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

_TMP = tempfile.TemporaryDirectory(prefix="gme-sensor-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_telemetry_hw as hw  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

FAKE_SERVER = textwrap.dedent(
    """
    import json, sys, time
    for line in sys.stdin:
        req = line.strip()
        if not req:
            continue
        if req == "hang":
            time.sleep(60)
        elif req == "die":
            sys.exit(3)
        elif req == "noise":
            print("WARNING: not json")
        print(json.dumps({"ok": True, "req": req}))
        sys.stdout.flush()
    """
)


def tearDownModule():
    _TMP.cleanup()


class PersistentSensorHelperTests(unittest.TestCase):
    def setUp(self):
        self.script = Path(_TMP.name) / "fake_serve.py"
        self.script.write_text(FAKE_SERVER, encoding="utf-8")
        self.starts = 0

        def command():
            self.starts += 1
            return [sys.executable, "-u", str(self.script)]

        self.helper = hw.PersistentSensorHelper(command_factory=command, env_factory=lambda: dict(os.environ))
        self.addCleanup(self.helper.stop)

    def test_requests_reuse_one_process(self):
        self.assertEqual(self.helper.request("wmi-sensors-fast"), {"ok": True, "req": "wmi-sensors-fast"})
        pid = self.helper.pid
        self.assertEqual(self.helper.request("wmi-sensors"), {"ok": True, "req": "wmi-sensors"})
        self.assertEqual(self.helper.pid, pid)
        self.assertEqual(self.starts, 1)

    def test_non_json_lines_are_skipped(self):
        self.assertEqual(self.helper.request("noise"), {"ok": True, "req": "noise"})

    def test_timeout_kills_process_and_backs_off(self):
        self.assertTrue(self.helper.request("ping")["ok"])
        self.assertIsNone(self.helper.request("hang", timeout=0.5))
        self.assertIsNone(self.helper.pid)
        # Within the back-off window no new process is started.
        self.assertIsNone(self.helper.request("ping"))
        self.assertEqual(self.starts, 1)

    def test_restarts_after_back_off(self):
        self.helper.RESTART_BACKOFF_SEC = 0.0
        self.assertIsNone(self.helper.request("die"))
        self.assertEqual(self.helper.request("ping"), {"ok": True, "req": "ping"})
        self.assertEqual(self.starts, 2)

    def test_idle_process_exits_and_restarts_on_demand(self):
        self.helper.IDLE_EXIT_SEC = 0.2
        self.helper.REAPER_INTERVAL_SEC = 0.05
        self.assertTrue(self.helper.request("ping")["ok"])
        deadline = time.monotonic() + 5
        while self.helper.pid is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIsNone(self.helper.pid)
        self.assertTrue(self.helper.request("ping")["ok"])
        self.assertEqual(self.starts, 2)

    def test_start_failure_returns_none(self):
        helper = hw.PersistentSensorHelper(command_factory=lambda: [str(Path(_TMP.name) / "missing.exe")],
                                           env_factory=lambda: dict(os.environ))
        self.assertIsNone(helper.request("ping"))


class SensorReadTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        patches = [
            mock.patch.object(hw.os.path, "exists", lambda p: True),
            mock.patch.object(hw, "_sensor_fallback_at", None),
            mock.patch.object(hw, "_call_hw_helper",
                              lambda args, timeout=12: self.calls.append(args) or {"ok": True, "cold": True}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_persistent_answer_needs_no_spawn(self):
        fake = mock.Mock()
        fake.request.return_value = {"ok": True, "cpu_temp": 61}
        with mock.patch.object(hw, "_SENSOR_HELPER", fake):
            self.assertEqual(hw.read_wmi_sensors_fast()["cpu_temp"], 61)
        fake.request.assert_called_once_with("wmi-sensors-fast")
        self.assertEqual(self.calls, [])

    def test_fallback_spawn_is_rate_limited(self):
        fake = mock.Mock()
        fake.request.return_value = None
        with mock.patch.object(hw, "_SENSOR_HELPER", fake):
            self.assertTrue(hw.read_wmi_sensors()["cold"])
            self.assertFalse(hw.read_wmi_sensors()["ok"])
        self.assertEqual(self.calls, [["-Action", "wmi-sensors"]])

    def test_flight_recorder_uses_the_fast_read(self):
        src = inspect.getsource(hw.SessionFlightRecorder._sample_once)
        self.assertIn("read_wmi_sensors_fast()", src)
        self.assertNotIn("read_wmi_sensors()", src)


class HelperScriptTests(unittest.TestCase):
    SRC = (DAEMON / "gaming_hw_helper.ps1").read_text(encoding="utf-8")

    def test_serve_is_read_only(self):
        block = self.SRC.split('if ($Action -eq "serve")', 1)[1].split("\nif ($Action", 1)[0]
        self.assertIn("[Console]::In", block)
        self.assertNotIn("Set-WmiFeature", block)
        self.assertNotIn("SetFeatureValue", block)

    def test_fast_set_is_what_the_recorder_reads(self):
        fast = self.SRC.split("$FastSensorKeys = @(", 1)[1].split(")", 1)[0]
        keys = [k.strip().strip('"') for k in fast.split(",")]
        self.assertEqual(keys, ["cpu_temp", "ic_temp", "fan1_rpm", "fan2_rpm", "fan3_rpm"])
        loop = inspect.getsource(hw.SessionFlightRecorder._sample_once)
        for key in keys:
            self.assertIn(json.dumps(key), loop)


if __name__ == "__main__":
    unittest.main()
