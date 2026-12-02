"""PresentMon CSV stream -> per-process frame buckets -> session FPS summary (ENG-1).

Stdlib unittest only (also collected by pytest). The collector's reader loop is fed canned PresentMon 2.x
and 1.x CSV through a stand-in process object; PresentMon itself is never started.
"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-presentmon-test-")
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


HEADER_2X = (
    "Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,PresentMode,"
    "FrameType,CPUStartTime,MsBetweenSimulationStart,MsBetweenPresents,MsBetweenDisplayChange,MsInPresentAPI,"
    "MsRenderPresentLatency,MsUntilDisplayed,MsPCLatency,MsCPUBusy,MsCPUWait,MsGPULatency,MsGPUTime,MsGPUBusy,"
    "MsGPUWait,MsVideoBusy,MsAnimationError,AnimationTime,MsFlipDelay,MsAllInputToPhotonLatency,"
    "MsClickToPhotonLatency"
)

HEADER_1X = (
    "Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,AllowsTearing,PresentMode,"
    "WasBatched,DwmNotified,Dropped,TimeInSeconds,MsInPresentAPI,MsBetweenPresents,MsBetweenDisplayChange,"
    "MsUntilRenderComplete,MsUntilDisplayed"
)


def _row_2x(app, ft, disp=None, gpu_busy=6.0, cpu_busy=4.0):
    disp = ft if disp is None else disp
    cols = [app, "1234", "0x0", "DXGI", "0", "0", "1", "Hardware: Independent Flip", "Application", "0", "NA",
            f"{ft}", "NA" if disp == "NA" else f"{disp}", "0.2", "12.0", "15.0", "20.0", f"{cpu_busy}", "1.0",
            "0.5", "6.5", f"{gpu_busy}", "0.5", "0", "0.25", "0", "0", "NA", "NA"]
    return ",".join(cols)


def _row_1x(app, ft, dropped=False):
    cols = [app, "1234", "0x0", "DXGI", "1", "0", "0", "Composed: Flip", "0", "0", "1" if dropped else "0", "1.0",
            "0.2", f"{ft}", "NA" if dropped else f"{ft}", "5.0", "16.0"]
    return ",".join(cols)


def _collect(lines, targets=("game.exe",)):
    c = hw.PresentMonCollector()
    c.set_target_exes(set(targets))
    c._proc = SimpleNamespace(stdout=io.StringIO("\n".join(lines) + "\n"))
    c._reader_loop()
    return c


class PresentMonParsingTests(unittest.TestCase):
    def test_presentmon_2x_stream(self):
        lines = ["PresentMon starting...", HEADER_2X]
        lines += [_row_2x("Game.exe", 10.0) for _ in range(95)]
        lines += [_row_2x("Game.exe", 40.0) for _ in range(5)]  # hitches
        lines += [_row_2x("dwm.exe", 16.6) for _ in range(500)]  # excluded system process
        s = _collect(lines).get_summary()
        self.assertTrue(s["has_fps"])
        self.assertEqual(s["tracked_exe"], "Game.exe")
        self.assertEqual(s["total_frames"], 100)
        self.assertEqual(s["present_runtime"], "DXGI")
        self.assertAlmostEqual(s["avg_fps"], round(1000.0 / 11.5, 1))
        self.assertEqual(s["median_frametime_ms"], 10.0)
        self.assertEqual(s["stutter_count"], 5)
        self.assertEqual(s["pct_stutter_frames"], 5.0)
        self.assertEqual(s["fps_1_low"], 25.0)
        self.assertEqual(s["dropped_frames"], 0)
        self.assertEqual(s["pct_independent_flip"], 100.0)
        self.assertEqual(s["pct_tearing_allowed"], 100.0)
        self.assertEqual(s["avg_gpu_busy_ms"], 6.0)
        self.assertEqual(s["avg_pc_latency_ms"], 20.0)
        self.assertFalse(s["dlss_fg_detected"])

    def test_presentmon_2x_frame_generation_and_missing_values(self):
        lines = [HEADER_2X]
        # Displayed twice as often as presented: frame generation. NA display change counts as dropped.
        lines += [_row_2x("game.exe", 10.0, disp=5.0) for _ in range(50)]
        lines += [_row_2x("game.exe", 10.0, disp="NA") for _ in range(10)]
        lines += ["game.exe,1,0x0,DXGI,0,0,1,Composed,App,0,NA,NA"]  # no frame time: ignored
        s = _collect(lines).get_summary()
        self.assertEqual(s["total_frames"], 60)
        self.assertEqual(s["dropped_frames"], 10)
        self.assertTrue(s["dlss_fg_detected"])

    def test_presentmon_1x_stream_uses_the_dropped_column(self):
        lines = [HEADER_1X]
        lines += [_row_1x("game.exe", 8.0) for _ in range(40)]
        lines += [_row_1x("game.exe", 8.0, dropped=True) for _ in range(10)]
        s = _collect(lines).get_summary()
        self.assertEqual(s["total_frames"], 50)
        self.assertEqual(s["dropped_frames"], 10)
        self.assertEqual(s["pct_dropped_frames"], 20.0)
        self.assertEqual(s["avg_fps"], 125.0)
        self.assertEqual(s["avg_gpu_busy_ms"], 0.0, "1.x has no GPU busy column")

    def test_target_game_wins_over_a_busier_launcher(self):
        lines = [HEADER_2X]
        lines += [_row_2x("launcher.exe", 5.0) for _ in range(300)]
        lines += [_row_2x("game.exe", 10.0) for _ in range(20)]
        self.assertEqual(_collect(lines).get_summary()["tracked_exe"], "game.exe")
        self.assertEqual(_collect(lines, targets=()).get_summary()["tracked_exe"], "launcher.exe")

    def test_too_few_frames_or_no_header_reports_no_fps(self):
        self.assertFalse(_collect([HEADER_2X] + [_row_2x("game.exe", 10.0)] * 4).get_summary()["has_fps"])
        self.assertFalse(_collect([_row_2x("game.exe", 10.0)] * 50).get_summary()["has_fps"])

    def test_interval_snapshot_resets_per_second_counters(self):
        c = _collect([HEADER_2X] + [_row_2x("game.exe", 10.0)] * 10)
        first = c.pop_interval_metrics()
        self.assertEqual(first["fps"], 100.0)
        self.assertEqual(c.pop_interval_metrics()["fps"], 0.0)


if __name__ == "__main__":
    unittest.main()
