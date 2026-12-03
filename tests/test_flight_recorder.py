"""Flight recorder sampling thread: stop/start race and per-sample error handling (COR-19).

Stdlib unittest only (also collected by pytest). NVML, the CPU sampler and the EC sensor read are stand-ins;
no hardware, PowerShell or PresentMon is touched.
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-recorder-test-")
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


def tearDownModule():
    _TMP.cleanup()


NV_OK = {
    "ok": True, "gpu_temp_c": 60, "enforced_power_limit_w": 150.0, "gpu_power_w": 120.0, "gpu_core_mhz": 2500,
    "gpu_mem_mhz": 10000, "gpu_util_pct": 95, "gpu_mem_util_pct": 40, "pstate": 0, "vram_used_mb": 4096,
    "is_power_cap": False, "is_thermal": False, "is_hw_slowdown": False, "nvenc_util_pct": 0, "pcie_gen": 4,
    "pcie_width": 16,
}
CPU = {"cpu_pct": 30.0, "p_avg_pct": 40.0, "p_max_pct": 80.0, "e_avg_pct": 10.0, "dpc_isr_pct": 0.5}


def _recorder(nvml_sample):
    rec = hw.SessionFlightRecorder.__new__(hw.SessionFlightRecorder)
    rec._nvml = mock.Mock()
    rec._nvml.sample.side_effect = nvml_sample
    rec._cpu = mock.Mock()
    rec._cpu.sample_detailed.return_value = dict(CPU)
    rec._pm = mock.Mock()
    rec._lock = threading.RLock()
    rec._stop_ev = threading.Event()
    rec._stop_ev.set()
    rec._run_gen = 0
    rec._thread = None
    rec._interval = 0.01
    rec._samples = []
    rec._t_offset = 0.0
    rec._wmi_cache = {"cpu_temp": 0, "ic_temp": 0, "fan1_rpm": 0, "fan2_rpm": 0, "fan3_rpm": 0}
    rec._last_wmi_ts = time.monotonic()  # no EC read unless a test asks for one
    rec._last_ckpt_ts = time.monotonic()
    rec._etw_enabled = False
    rec._meta = {}
    return rec


def _start_thread(rec):
    with rec._lock:
        rec._run_gen += 1
        rec._stop_ev = threading.Event()
        rec._thread = threading.Thread(target=rec._loop, args=(rec._stop_ev, rec._run_gen), daemon=True)
        rec._thread.start()


def _wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.005)
    return False


class FlightRecorderThreadTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(hw, "get_ram_info", return_value={"used_mb": 8192})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_failing_sample_does_not_end_the_recording(self):
        calls = {"n": 0}

        def sample():
            calls["n"] += 1
            if calls["n"] <= 2:
                raise RuntimeError("driver hiccup")
            return dict(NV_OK)

        rec = _recorder(sample)
        logged = []
        with mock.patch.object(hw, "_log_sink", logged.append):
            _start_thread(rec)
            self.assertTrue(_wait_for(lambda: len(rec._samples) >= 3), "sampler stopped after an exception")
            rec.stop_sampling()
        self.assertTrue(any("flight recorder sample failed" in m for m in logged))

    def test_a_sampler_that_outlives_the_stop_timeout_never_rejoins_the_next_run(self):
        release = threading.Event()
        entered = threading.Event()

        def slow_sensor_read():
            entered.set()
            release.wait(5.0)
            return {"ok": True, "cpu_temp": 70, "ic_temp": 50, "fan1_rpm": 1, "fan2_rpm": 1, "fan3_rpm": 1}

        rec = _recorder(lambda: dict(NV_OK))
        rec._last_wmi_ts = 0.0  # force the (slow) EC read on the first tick
        with mock.patch.object(hw, "read_wmi_sensors_fast", side_effect=slow_sensor_read), \
                mock.patch.object(hw.SessionFlightRecorder, "STOP_JOIN_TIMEOUT_SEC", 0.05):
            _start_thread(rec)
            self.assertTrue(entered.wait(5.0))
            old_thread = rec._thread
            rec.stop_sampling()  # join times out: the old sampler is still inside the sensor read
            self.assertTrue(old_thread.is_alive())

            # The next run starts while the old sampler is still blocked.
            rec._samples = []
            _start_thread(rec)
            new_thread = rec._thread
            self.assertTrue(_wait_for(lambda: len(rec._samples) >= 3))
            release.set()
            old_thread.join(5.0)
            self.assertFalse(old_thread.is_alive(), "the old sampler was revived by the new run")
            rec.stop_sampling()
            new_thread.join(5.0)

        # The old sampler's sample carries the slow read's CPU temperature; none of it reached the new run.
        self.assertTrue(rec._samples)
        self.assertNotIn(70, [s["ct"] for s in rec._samples])

    def test_stop_sampling_blocks_late_appends_from_the_current_run(self):
        rec = _recorder(lambda: dict(NV_OK))
        with rec._lock:
            rec._run_gen = 1
            rec._stop_ev = ev = threading.Event()
        rec._sample_once(time.monotonic(), ev, 1)
        self.assertEqual(len(rec._samples), 1)
        rec.stop_sampling()
        rec._sample_once(time.monotonic(), ev, 1)
        self.assertEqual(len(rec._samples), 1)
        self.assertFalse(rec.is_recording())


if __name__ == "__main__":
    unittest.main()
