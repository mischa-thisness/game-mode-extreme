"""Scheduled-task state is read from the Task Scheduler enum, not from localized schtasks text (COR-28).

The COM query and schtasks are replaced by fakes; nothing here queries the real Task Scheduler.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-task-test-")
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


GERMAN_LIST = "Aufgabenname: \\Example-Tray\nStatus:       Wird ausgeführt\n"


class TaskStateTests(unittest.TestCase):
    def run_with(self, com_state, schtasks_out=GERMAN_LIST):
        calls = []

        def fake_run(cmd, timeout=15, env=None):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=schtasks_out, stderr="")

        with (mock.patch.object(w, "_task_state_via_com", lambda name: com_state),
              mock.patch.object(w, "run_hidden", fake_run)):
            return w.is_scheduled_task_running(r"\Example-Tray"), calls

    def test_running_state_from_com_regardless_of_language(self):
        running, calls = self.run_with(w.TASK_STATE_RUNNING)
        self.assertTrue(running)
        self.assertEqual(calls, [], "schtasks is not needed when COM answered")

    def test_ready_and_missing_tasks_are_not_running(self):
        self.assertFalse(self.run_with(3)[0])
        self.assertFalse(self.run_with(0)[0])

    def test_schtasks_is_only_a_fallback(self):
        running, calls = self.run_with(None, "TaskName: \\Example-Tray\nStatus:   Running\n")
        self.assertTrue(running)
        self.assertEqual(len(calls), 1)

    def test_variant_matches_the_platform_abi(self):
        self.assertEqual(ctypes.sizeof(w._VARIANT), 24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 16)

    def test_guid_layout(self):
        g = w._guid("0F87369F-A4E5-4CFC-BD3E-73E6154572DD")
        self.assertEqual((g.Data1, g.Data2, g.Data3), (0x0F87369F, 0xA4E5, 0x4CFC))
        self.assertEqual(bytes(g.Data4), bytes.fromhex("BD3E73E6154572DD"))


if __name__ == "__main__":
    unittest.main()
