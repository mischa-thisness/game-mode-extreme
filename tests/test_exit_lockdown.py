"""Crash-safe lockdown exit (ENG-V3 / COR-1) and reboot recovery (COR-4).

Stdlib unittest only (also collected by pytest). The watcher is imported with USERPROFILE and LOCALAPPDATA
pointed at a temporary folder, the state file is redirected there too, and every function that would touch
the machine (display, audio, power, services, scheduled tasks, Tailscale, hardware) is replaced by a fake.
Nothing here starts the daemon or changes the real system.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

_TMP = tempfile.TemporaryDirectory(prefix="gme-exit-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_mode_watcher as w  # noqa: E402
    import gaming_telemetry_hw as hw  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v


def tearDownModule():
    _TMP.cleanup()


def _ok(cmd=None):
    return subprocess.CompletedProcess(cmd or [], 0, "", "")


def _full_snapshot():
    return {
        "game_name": "Test Game",
        "multitask_mode": False,
        "prior_power_mode": "balance",
        "exit_node": "exit-node-placeholder",
        "display_switched_external": True,
        "prior_display_ccd": {"paths": []},
        "audio_switched_headphones": True,
        "prior_audio": {"default_render": {"role0": {"name": "Speakers"}}},
        "fan_fullspeed_set": True,
        "gpu_oc_applied": True,
        "apollo_stopped": True,
        "warpkm_stopped": True,
        "spacewin_stopped": True,
        "raycast_stopped": True,
        "antigravity_stopped": True,
    }


class _EngineTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_TMP.name))
        self.ts_exe = self.tmp / "tailscale.exe"
        self.ts_exe.write_text("", encoding="utf-8")
        self.calls = []
        self.logs = []
        self.failing = set()
        self.toasts = []

        def rec(name, result=True):
            def fn(*args, **kwargs):
                self.calls.append(name)
                if name in self.failing:
                    raise OSError(f"simulated {name} failure")
                return result
            return fn

        self.power = "extreme"

        def set_power(mode):
            rec("power")(mode)
            if "power_ignored" not in self.failing:
                self.power = mode

        def run_hidden(cmd, timeout=15, env=None):
            self.calls.append("run_hidden:" + " ".join(str(c) for c in cmd[1:3]))
            if "run_hidden_none" in self.failing and "/Query" in cmd:
                return None
            return _ok(cmd)

        patches = [
            mock.patch.object(w, "STATE_FILE", self.tmp / "state.json"),
            mock.patch.object(w, "TS_EXE", str(self.ts_exe)),
            mock.patch.object(w, "log", lambda msg: self.logs.append(msg)),
            mock.patch.object(w, "set_display_extend", rec("display")),
            mock.patch.object(w, "restore_audio_endpoints", rec("audio")),
            mock.patch.object(w, "get_power_mode", lambda: self.power),
            mock.patch.object(w, "set_power_mode", set_power),
            mock.patch.object(w, "run_hidden", run_hidden),
            mock.patch.object(w, "start_service", rec("service")),
            mock.patch.object(w, "start_scheduled_task", rec("task")),
            mock.patch.object(w, "launch_unelevated", rec("launch")),
            mock.patch.object(w, "notify_vpn_change", lambda title, body: self.toasts.append(title)),
            mock.patch.object(w, "notify_recovery", lambda title, body: self.toasts.append(title)),
            mock.patch.object(w, "BOOT_RECOVERY_RETRY_DELAY_SEC", 0.0),
            mock.patch.object(w, "get_current_exit_node", lambda: ""),
            mock.patch.object(w.hw, "set_gpu_oc", rec("gpu_oc", {"ok": True})),
            mock.patch.object(w.hw, "set_fan_fullspeed", rec("fan", {"ok": True})),
            mock.patch.object(w.hw, "set_llt_feature", rec("llt")),
            mock.patch.object(w.hw, "get_core_topology", lambda: {}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        eng = w.GamingModeEngine.__new__(w.GamingModeEngine)
        eng.lock = threading.RLock()
        eng.cfg = {"actions": {"restore_all_on_exit": True, "restore_power_mode": True}, "telemetry": {}}
        eng.boot_epoch = 1
        eng.boot_id = 7
        eng.manual_suppressed = False
        eng.on_state_change = None
        eng.nvml = mock.Mock()
        eng.recorder = mock.Mock()
        eng.recorder.stop_and_save.return_value = ""
        eng.state = eng._default_state()
        eng.state.update({"active": True, "source": "auto", "trigger_games": ["exe:test.exe"],
                          "snapshot": _full_snapshot()})
        self.eng = eng

    def persisted(self):
        return json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))


class ExitLockdownTests(_EngineTestBase):

    def test_full_restore_clears_state(self):
        failed = self.eng._exit_lockdown("test")
        self.assertEqual(failed, [])
        self.assertFalse(self.eng.state["active"])
        self.assertEqual(self.eng.state["snapshot"], {})
        self.assertFalse(self.persisted()["active"])
        for name in ("display", "audio", "power", "gpu_oc", "fan", "service", "task"):
            self.assertIn(name, self.calls)
        self.assertIn("run_hidden:set --exit-node=exit-node-placeholder", self.calls)

    def test_failing_step_does_not_abandon_the_rest_and_is_kept_for_retry(self):
        self.failing = {"display"}
        failed = self.eng._exit_lockdown("test")
        self.assertEqual(failed, ["displays"])
        # Every later step still ran.
        for name in ("audio", "power", "service", "task"):
            self.assertIn(name, self.calls)
        # Only the failed step is still outstanding, on disk as well as in memory.
        snap = self.persisted()["snapshot"]
        self.assertTrue(self.persisted()["active"])
        self.assertTrue(snap["display_switched_external"])
        self.assertEqual(snap["prior_display_ccd"], {"paths": []})
        for key in ("audio_switched_headphones", "prior_power_mode", "exit_node", "apollo_stopped",
                    "warpkm_stopped", "spacewin_stopped", "antigravity_stopped"):
            self.assertFalse(snap[key], key)
        self.assertEqual(self.persisted()["restore_attempts"], 1)

        # The retry restores only what is outstanding and then releases the lockdown.
        self.failing = set()
        self.calls.clear()
        self.assertEqual(self.eng._exit_lockdown("retry"), [])
        self.assertEqual(self.calls, ["display"])
        self.assertFalse(self.persisted()["active"])
        self.assertNotIn("restore_attempts", self.persisted())

    def test_gives_up_after_max_attempts_and_records_the_remainder(self):
        self.failing = {"display"}
        for _ in range(w.MAX_RESTORE_ATTEMPTS - 1):
            self.eng._exit_lockdown("test")
            self.assertTrue(self.eng.state["active"])
        self.eng._exit_lockdown("test")
        state = self.persisted()
        self.assertFalse(state["active"])
        self.assertEqual(state["unrestored"]["failed_steps"], ["displays"])
        self.assertTrue(state["unrestored"]["snapshot"]["display_switched_external"])

    def test_telemetry_save_failure_never_blocks_exit(self):
        self.eng.recorder.stop_and_save.side_effect = OSError("disk full")
        self.assertEqual(self.eng._exit_lockdown("test"), [])
        self.assertFalse(self.persisted()["active"])
        self.assertTrue(any("telemetry report" in m for m in self.logs))
        # Sampling stops before anything is restored.
        self.eng.recorder.stop_sampling.assert_called_once()

    def test_schtasks_query_returning_none_is_handled(self):
        self.failing = {"run_hidden_none"}
        self.assertEqual(self.eng._exit_lockdown("test"), [])
        self.assertFalse(self.eng.state["active"])

    def test_audio_helper_reporting_failure_is_kept_for_retry(self):
        # restore_audio_endpoints() returns False on failure rather than raising.
        with mock.patch.object(w, "restore_audio_endpoints", lambda saved: False):
            failed = self.eng._exit_lockdown("test")
        self.assertEqual(failed, ["audio"])
        snap = self.persisted()["snapshot"]
        self.assertTrue(snap["audio_switched_headphones"])
        self.assertTrue(snap["prior_audio"])

    def test_failed_exit_node_restore_is_retried(self):
        with mock.patch.object(w, "run_hidden", lambda cmd, timeout=15, env=None: None):
            failed = self.eng._exit_lockdown("test")
        self.assertIn("vpn", failed)
        self.assertEqual(self.persisted()["snapshot"]["exit_node"], "exit-node-placeholder")

    def test_off_command_reports_incomplete_restore(self):
        self.failing = {"display"}
        with mock.patch.object(w, "snapshot_processes", lambda: {}), \
                mock.patch.object(w, "detect_active_games_detailed", lambda procs, cfg: ([], {})):
            res = self.eng.handle_command("off")
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "restoring")
        self.assertEqual(res["failed_steps"], ["displays"])


    def test_exit_node_is_restored_first_and_announced(self):
        self.eng._exit_lockdown("test")
        self.assertEqual(self.calls[0], "run_hidden:set --exit-node=exit-node-placeholder")
        self.assertTrue(any("restored" in t for t in self.toasts))

    def test_give_up_on_exit_node_warns_the_user(self):
        with mock.patch.object(w, "run_hidden", lambda cmd, timeout=15, env=None: None):
            for _ in range(w.MAX_RESTORE_ATTEMPTS):
                self.eng._exit_lockdown("test")
        self.assertFalse(self.eng.state["active"])
        self.assertTrue(any("NOT restored" in t for t in self.toasts))
        self.assertEqual(w._unrestored_exit_node(self.persisted()), "exit-node-placeholder")

    def test_later_give_up_keeps_an_earlier_pending_exit_node(self):
        # A second session that also gives up (on another step) must not erase the exit node still pending.
        self.eng.state["unrestored"] = {"failed_steps": ["vpn"], "snapshot": {"exit_node": "exit-node-placeholder"}}
        self.eng.state["snapshot"] = {"display_switched_external": True, "prior_display_ccd": {"paths": []}}
        self.failing = {"display"}
        for _ in range(w.MAX_RESTORE_ATTEMPTS):
            self.eng._exit_lockdown("test")
        state = self.persisted()
        self.assertFalse(state["active"])
        self.assertEqual(w._unrestored_exit_node(state), "exit-node-placeholder")
        self.assertEqual(state["unrestored"]["failed_steps"], ["displays", "vpn"])

    def test_llt_reporting_failure_is_kept_for_retry(self):
        # set_llt_feature() returns False (Legion Toolkit not running yet) rather than raising.
        self.eng.state["snapshot"].update({"win_key_prior": "off", "touchpad_prior": "off"})
        with mock.patch.object(w.hw, "set_llt_feature", lambda name, value: False):
            failed = self.eng._exit_lockdown("test")
        self.assertEqual(failed, ["win-key", "touchpad"])
        snap = self.persisted()["snapshot"]
        self.assertEqual((snap["win_key_prior"], snap["touchpad_prior"]), ("off", "off"))

    def test_power_mode_not_taking_effect_is_kept_for_retry(self):
        self.failing = {"power_ignored"}
        failed = self.eng._exit_lockdown("test")
        self.assertEqual(failed, ["power"])
        self.assertEqual(self.persisted()["snapshot"]["prior_power_mode"], "balance")

    def test_startup_reapplies_an_unrestored_exit_node(self):
        state = self.eng._default_state()
        state["unrestored"] = {"failed_steps": ["vpn"], "snapshot": {"exit_node": "exit-node-placeholder"}}
        (self.tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")
        loaded = self.eng._load_or_recover_state()
        self.assertIn("run_hidden:set --exit-node=exit-node-placeholder", self.calls)
        self.assertEqual(loaded["unrestored"]["snapshot"]["exit_node"], "")
        self.assertEqual(self.persisted()["unrestored"]["snapshot"]["exit_node"], "")

    def test_startup_keeps_an_exit_node_the_user_set_since(self):
        state = self.eng._default_state()
        state["unrestored"] = {"failed_steps": ["vpn"], "snapshot": {"exit_node": "exit-node-placeholder"}}
        (self.tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")
        with mock.patch.object(w, "get_current_exit_node", lambda: "other-node-placeholder"):
            self.eng._load_or_recover_state()
        self.assertNotIn("run_hidden:set --exit-node=exit-node-placeholder", self.calls)


class RebootRecoveryTests(_EngineTestBase):
    def write_state(self, **changes):
        state = self.eng._default_state()
        state.update({"active": True, "source": "auto", "trigger_games": ["exe:test.exe"]})
        snap = _full_snapshot()
        snap.update({"win_key_prior": "on", "touchpad_prior": "off", "vram_p0_locked": True,
                     "ecore_pinned_pids": [1234], "prior_gpu_core_mhz": 150})
        state["snapshot"] = snap
        state.update(changes)
        (self.tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")
        return state

    def test_reboot_restores_every_setting_that_survives_a_reboot(self):
        self.write_state(boot_id=6)
        loaded = self.eng._load_or_recover_state()
        self.assertFalse(loaded["active"])
        for name in ("display", "audio", "power", "fan", "llt"):
            self.assertIn(name, self.calls)
        self.assertEqual(self.calls.count("llt"), 2)  # Win key and touchpad lock
        self.assertIn("run_hidden:set --exit-node=exit-node-placeholder", self.calls)
        # What the reboot already reset is not "restored": no GPU OC reset, no service/app relaunch.
        for name in ("gpu_oc", "service", "task", "launch"):
            self.assertNotIn(name, self.calls)
        self.eng.nvml.reset_memory_lock.assert_not_called()
        state = self.persisted()
        self.assertFalse(state["active"])
        self.assertEqual(state["snapshot"], {})
        self.assertNotIn("recovery_pending", state)
        self.assertNotIn("unrestored", state)
        self.assertEqual(state["boot_id"], 7)
        self.assertTrue(any("restored after restart" in t for t in self.toasts))

    def test_failing_step_is_retried_then_recorded_and_announced(self):
        self.write_state(boot_id=6)
        self.failing = {"audio"}
        self.eng._load_or_recover_state()
        self.assertEqual(self.calls.count("audio"), w.BOOT_RECOVERY_ATTEMPTS)
        self.assertEqual(self.calls.count("display"), 1)  # successful steps are not repeated
        state = self.persisted()
        self.assertFalse(state["active"])
        self.assertNotIn("recovery_pending", state)
        self.assertEqual(state["unrestored"]["failed_steps"], ["audio"])
        self.assertEqual(state["unrestored"]["reason"], "reboot recovery")
        self.assertTrue(state["unrestored"]["snapshot"]["audio_switched_headphones"])
        self.assertFalse(state["unrestored"]["snapshot"]["prior_power_mode"])
        self.assertTrue(any("NOT fully restored" in t for t in self.toasts))

    def test_reboot_keeps_an_exit_node_the_user_set_since(self):
        self.write_state(boot_id=6)
        with mock.patch.object(w, "get_current_exit_node", lambda: "other-node-placeholder"):
            self.eng._load_or_recover_state()
        self.assertNotIn("run_hidden:set --exit-node=exit-node-placeholder", self.calls)
        self.assertIn("audio", self.calls)

    def test_clock_change_in_the_same_boot_is_not_a_reboot(self):
        self.write_state(boot_id=7, boot_epoch=1 + 86400)
        loaded = self.eng._load_or_recover_state()
        self.assertTrue(loaded["active"])
        self.assertEqual(self.calls, [])

    def test_state_without_boot_id_falls_back_to_the_boot_epoch(self):
        state = self.write_state(boot_epoch=1 + 3600)
        state.pop("boot_id")
        (self.tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")
        loaded = self.eng._load_or_recover_state()
        self.assertFalse(loaded["active"])
        self.assertIn("audio", self.calls)

    def test_inactive_state_after_reboot_restores_nothing(self):
        self.write_state(boot_id=6, active=False, snapshot={})
        self.eng._load_or_recover_state()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.toasts, [])

    def test_recovery_interrupted_by_a_crash_resumes_at_next_start(self):
        self.write_state(boot_id=7, active=False, snapshot={},
                         recovery_pending={"since": "x", "snapshot": {"audio_switched_headphones": True,
                                                                       "prior_audio": {"default_render": {}}}})
        self.eng._load_or_recover_state()
        self.assertEqual(self.calls, ["audio"])
        self.assertNotIn("recovery_pending", self.persisted())


class RestoreFromSnapshotTests(_EngineTestBase):
    def test_works_without_an_engine(self):
        snap = _full_snapshot()
        snap["vram_p0_locked"] = True
        nvml = mock.Mock()
        saves = []
        with mock.patch.object(w.hw, "NvmlMonitor", lambda: nvml):
            restored, failed = w.restore_from_snapshot(snap, {"actions": {}}, persist=lambda: saves.append(1))
        self.assertEqual(failed, [])
        nvml.reset_memory_lock.assert_called_once()
        self.assertIn("audio(Speakers)", restored)
        self.assertTrue(saves)
        for key in ("exit_node", "display_switched_external", "audio_switched_headphones", "prior_power_mode",
                    "vram_p0_locked", "apollo_stopped"):
            self.assertFalse(snap[key], key)

    def test_is_new_boot(self):
        self.assertTrue(w.is_new_boot({"boot_id": 6, "boot_epoch": 100}, 7, 100))
        self.assertFalse(w.is_new_boot({"boot_id": 7, "boot_epoch": 100}, 7, 100 + 86400))
        self.assertTrue(w.is_new_boot({"boot_epoch": 100}, 7, 100 + 600))
        self.assertFalse(w.is_new_boot({"boot_epoch": 100}, 7, 160))
        self.assertTrue(w.is_new_boot({"boot_id": 6, "boot_epoch": 100}, 0, 100 + 600))
        self.assertFalse(w.is_new_boot({"boot_id": "bad"}, 7, 100))
        self.assertGreaterEqual(w.get_boot_id(), 0)


class GpuOcPriorValueTests(unittest.TestCase):
    """ENG-V2 / COR-12: a per-game GPU OC is undone to the captured prior values, not to stock."""

    def setUp(self):
        self.sets = []
        self.result = {"ok": True, "vf_restored": True}
        p = mock.patch.object(w.hw, "set_gpu_oc", self.fake_set)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(w, "log", lambda msg: None)
        p.start()
        self.addCleanup(p.stop)

    def fake_set(self, core, mem, cap=0, vf_deltas_khz=None):
        self.sets.append((core, mem, cap, vf_deltas_khz))
        return self.result

    def test_capture_reads_offsets_and_vf_curve(self):
        rec = {}
        live = {"ok": True, "core_mhz": 120, "mem_mhz": 800, "vf_deltas_khz": [0, -15000, 30000]}
        with mock.patch.object(w.hw, "get_gpu_oc", lambda with_vf_curve=False: live if with_vf_curve else {}):
            self.assertTrue(w.capture_prior_gpu_oc(rec))
        self.assertEqual(rec, {"prior_gpu_core_mhz": 120, "prior_gpu_mem_mhz": 800,
                               "prior_gpu_vf_deltas_khz": [0, -15000, 30000], "prior_gpu_oc_known": True})

    def test_capture_failure_leaves_the_snapshot_unchanged(self):
        rec = {}
        with mock.patch.object(w.hw, "get_gpu_oc", lambda with_vf_curve=False: {"ok": False, "error": "helper timeout"}):
            self.assertFalse(w.capture_prior_gpu_oc(rec))
        self.assertEqual(rec, {})

    def test_exit_restores_the_captured_curve(self):
        snap = {"gpu_oc_applied": True, "prior_gpu_core_mhz": 120, "prior_gpu_mem_mhz": 800,
                "prior_gpu_oc_known": True, "prior_gpu_vf_deltas_khz": [0, -15000, 30000]}
        restored, failed = w.restore_from_snapshot(snap, {"actions": {}})
        self.assertEqual(failed, [])
        self.assertEqual(self.sets, [(120, 800, 0, [0, -15000, 30000])])
        self.assertIn("gpu-oc(prior +120/+800)", restored)
        for key in w.GPU_OC_KEYS:
            self.assertFalse(snap[key], key)

    def test_snapshot_without_prior_values_resets_to_stock(self):
        # Snapshots written before prior values were captured (or when the read failed).
        snap = {"gpu_oc_applied": True, "prior_gpu_core_mhz": 0, "prior_gpu_mem_mhz": 0}
        restored, failed = w.restore_from_snapshot(snap, {"actions": {}})
        self.assertEqual(self.sets, [(0, 0, 0, None)])
        self.assertIn("gpu-oc(0/0)", restored)

    def test_unconfirmed_restore_is_kept_for_retry(self):
        self.result = {"ok": False, "error": "helper timeout"}
        snap = {"gpu_oc_applied": True, "prior_gpu_oc_known": True, "prior_gpu_core_mhz": 50,
                "prior_gpu_mem_mhz": 0, "prior_gpu_vf_deltas_khz": []}
        restored, failed = w.restore_from_snapshot(snap, {"actions": {}})
        self.assertEqual(failed, ["gpu-oc"])
        self.assertTrue(snap["gpu_oc_applied"])
        self.assertEqual(snap["prior_gpu_core_mhz"], 50)

    def test_reboot_clears_gpu_oc_without_writing(self):
        snap = {"gpu_oc_applied": True, "prior_gpu_oc_known": True, "prior_gpu_core_mhz": 50,
                "prior_gpu_mem_mhz": 0, "prior_gpu_vf_deltas_khz": [1, 2]}
        w.restore_from_snapshot(snap, {"actions": {}}, after_reboot=True)
        self.assertEqual(self.sets, [])
        self.assertEqual(snap["prior_gpu_vf_deltas_khz"], [])


class EcTuningPriorValueTests(unittest.TestCase):
    """ENG-V2 / COR-11: EC limits are captured and restored; fan full speed is decoupled from them."""

    PRIOR = {"cpu_pl2": 140, "cpu_pl1": 90, "cpu_cross": -1, "cpu_temp_lim": 95, "gpu_temp_lim": 80,
             "gpu_ctgp": 95, "gpu_dyn_boost": 15, "gpu_cross_pwr": 40, "gpu_pwr_off": 0, "cpu_boost_en": 1,
             "gpu_boost_en": 1, "fan_fullspeed": 0}
    REAL_RESTORE_WMI_LIMITS = staticmethod(hw.restore_wmi_limits)

    def setUp(self):
        self.calls = []
        self.saves = 0
        self.limits = {"ok": True, "limits": dict(self.PRIOR)}
        patches = [
            mock.patch.object(w, "log", lambda msg: None),
            mock.patch.object(w.hw, "read_wmi_limits", lambda: self.limits),
            mock.patch.object(w.hw, "set_wmi_custom_limits", self.fake("custom", {"ok": True})),
            mock.patch.object(w.hw, "set_fan_fullspeed", self.fake("fan", {"ok": True})),
            mock.patch.object(w.hw, "restore_wmi_limits", self.fake("restore", {"ok": True})),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def fake(self, name, result):
        def fn(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return result
        return fn

    def save(self):
        self.saves += 1

    def names(self):
        return [c[0] for c in self.calls]

    def test_fan_full_speed_alone_writes_no_power_limits(self):
        rec = {}
        w.apply_ec_tuning({"fan_full_speed": True, "custom_power_limits_enabled": False}, rec, self.save)
        self.assertEqual(self.names(), ["fan"])
        self.assertTrue(rec["fan_fullspeed_set"])
        self.assertEqual(rec["prior_fan_fullspeed"], 0)
        self.assertNotIn("ec_limits_written", rec)

    def test_fan_already_at_full_speed_is_left_alone(self):
        self.limits["limits"]["fan_fullspeed"] = 1
        rec = {}
        w.apply_ec_tuning({"fan_full_speed": True}, rec, self.save)
        self.assertEqual(self.names(), [])
        self.assertNotIn("fan_fullspeed_set", rec)

    def test_custom_limits_capture_readable_prior_values_before_writing(self):
        rec = {}
        captured = []
        self.save = lambda: captured.append(dict(rec))
        w.apply_ec_tuning({"custom_power_limits_enabled": True, "cpu_pl2_watts": 180}, rec, self.save)
        self.assertEqual(self.names(), ["custom"])
        self.assertEqual(self.calls[0][2]["pl2"], 180)
        expected = {k: v for k, v in self.PRIOR.items() if v >= 0 and k != "fan_fullspeed"}
        self.assertEqual(rec["prior_ec_limits"], expected)
        # Persisted before the helper ran, so a crash or timeout mid-write is still undone.
        self.assertTrue(captured and captured[0]["ec_limits_written"])

    def test_custom_limits_are_not_written_when_prior_values_are_unreadable(self):
        self.limits = {"ok": False, "error": "helper timeout"}
        rec = {}
        w.apply_ec_tuning({"custom_power_limits_enabled": True}, rec, self.save)
        self.assertEqual(self.names(), [])
        self.assertNotIn("ec_limits_written", rec)

    def test_exit_writes_prior_ec_values_back_before_the_power_mode(self):
        order = []
        power = ["godmode"]
        snap = {"ec_limits_written": True, "prior_ec_limits": {"cpu_pl2": 140, "gpu_ctgp": 95},
                "fan_fullspeed_set": True, "prior_power_mode": "balance"}
        with mock.patch.object(w.hw, "restore_wmi_limits", lambda prior: order.append(("ec", prior)) or {"ok": True}), \
                mock.patch.object(w, "get_power_mode", lambda: power[0]), \
                mock.patch.object(w, "set_power_mode", lambda m: order.append(("power", m)) or power.__setitem__(0, m)):
            restored, failed = w.restore_from_snapshot(snap, {"actions": {}})
        self.assertEqual(failed, [])
        self.assertEqual(order, [("ec", {"cpu_pl2": 140, "gpu_ctgp": 95}), ("power", "balance")])
        self.assertIn("ec-limits(prior)", restored)
        self.assertIn("fan-auto", restored)
        self.assertFalse(snap["ec_limits_written"])
        self.assertEqual(snap["prior_ec_limits"], {})

    def test_unconfirmed_ec_restore_is_kept_for_retry(self):
        snap = {"ec_limits_written": True, "prior_ec_limits": {"cpu_pl2": 140}}
        with mock.patch.object(w.hw, "restore_wmi_limits", lambda prior: {"ok": False, "error": "helper timeout"}):
            restored, failed = w.restore_from_snapshot(snap, {"actions": {}})
        self.assertEqual(failed, ["ec-limits"])
        self.assertEqual(snap["prior_ec_limits"], {"cpu_pl2": 140})

    def test_restore_wmi_limits_passes_only_known_non_negative_values(self):
        seen = []
        with mock.patch.object(hw, "_call_hw_helper", lambda args, timeout=12: seen.append(args) or {"ok": True}):
            self.REAL_RESTORE_WMI_LIMITS({"cpu_pl2": 140, "gpu_ctgp": 95, "cpu_cross": -1, "bogus": 5,
                                   "gpu_boost_en": True}, ec_machine_types=["83F5"])
        self.assertEqual(seen, [["-Action", "wmi-restore", "-CpuPl2", "140", "-GpuCtgp", "95",
                                 "-EcMachineTypes", "83F5"]])

    def test_restore_wmi_limits_obeys_the_ec_machine_type_policy(self):
        # The prior values come from the user-writable state file: a planted snapshot must not write EC
        # limits on a machine type the hardware policy does not list.
        with mock.patch.object(hw, "_call_hw_helper") as call:
            res = self.REAL_RESTORE_WMI_LIMITS({"gpu_ctgp": 175}, ec_machine_types=[])
        call.assert_not_called()
        self.assertEqual(res["error"], "ec_model_not_allowed")
        src = (DAEMON / "gaming_hw_helper.ps1").read_text(encoding="utf-8")
        block = src.split('if ($Action -eq "wmi-restore")', 1)[1].split("\nif ($Action -eq", 1)[0]
        self.assertLess(block.index("Test-EcMachineTypeAllowed"), block.index("Set-WmiFeature"))

    def test_helper_gates_fixed_gpu_wattages_on_the_83f5_machine_type(self):
        src = (DAEMON / "gaming_hw_helper.ps1").read_text(encoding="utf-8")
        self.assertIn("-like '83F5*'", src)
        block = src.split('if ($Action -eq "wmi-custom-set")', 1)[1]
        self.assertLess(block.index("if ($gpuUnlock)"), block.index("Set-Restorable gpu_ctgp 150"))


class HelperTimeoutTests(unittest.TestCase):
    """COR-V2: a write is recorded before the helper runs, so a timeout after the write is still undone."""

    TIMEOUT = {"ok": False, "error": "helper timeout", "indeterminate": True}
    REFUSED = {"ok": False, "error": "NvAPIWrapper.dll not found"}

    def setUp(self):
        self.snapshots = []
        for p in (mock.patch.object(w, "log", lambda msg: None),
                  mock.patch.object(w.hw, "get_gpu_oc", lambda with_vf_curve=False: {"ok": False}),
                  mock.patch.object(w.hw, "read_wmi_limits", lambda: {"ok": True, "limits": {"fan_fullspeed": 0}})):
            p.start()
            self.addCleanup(p.stop)

    def run_gpu(self, result):
        rec = {"gpu_oc_applied": False}
        save = lambda: self.snapshots.append(dict(rec))  # noqa: E731
        with mock.patch.object(w.hw, "set_gpu_oc", lambda *a, **k: result):
            w.apply_gpu_oc({"gpu_oc_enabled": True, "gpu_core_offset_mhz": 150}, rec, save)
        return rec

    def run_fan(self, result):
        rec = {}
        save = lambda: self.snapshots.append(dict(rec))  # noqa: E731
        with mock.patch.object(w.hw, "set_fan_fullspeed", lambda enabled: result):
            w.apply_ec_tuning({"fan_full_speed": True}, rec, save)
        return rec

    def test_gpu_oc_intent_is_persisted_before_the_helper_runs(self):
        rec = self.run_gpu({"ok": True})
        self.assertTrue(self.snapshots[0]["gpu_oc_applied"])
        self.assertTrue(rec["gpu_oc_applied"])

    def test_gpu_oc_helper_timeout_is_still_reverted(self):
        self.assertTrue(self.run_gpu(self.TIMEOUT)["gpu_oc_applied"])

    def test_gpu_oc_definite_refusal_is_not_reverted(self):
        self.assertFalse(self.run_gpu(self.REFUSED)["gpu_oc_applied"])

    def test_fan_helper_timeout_is_still_reverted(self):
        rec = self.run_fan(self.TIMEOUT)
        self.assertTrue(self.snapshots[0]["fan_fullspeed_set"])
        self.assertTrue(rec["fan_fullspeed_set"])

    def test_fan_definite_failure_is_not_reverted(self):
        self.assertFalse(self.run_fan({"ok": False, "fan_fullspeed": 0})["fan_fullspeed_set"])

    def test_call_hw_helper_marks_timeouts_and_crashes_indeterminate(self):
        with mock.patch.object(hw.os.path, "exists", lambda p: True):
            with mock.patch.object(hw, "_run_hidden", lambda *a, **k: None):
                self.assertTrue(hw._call_hw_helper(["-Action", "x"])["indeterminate"])
            crashed = subprocess.CompletedProcess([], 1, "", "boom")
            with mock.patch.object(hw, "_run_hidden", lambda *a, **k: crashed):
                self.assertTrue(hw._call_hw_helper(["-Action", "x"])["indeterminate"])
            refused = subprocess.CompletedProcess([], 0, '{"ok": false, "error": "no GPU"}\n', "")
            with mock.patch.object(hw, "_run_hidden", lambda *a, **k: refused):
                res = hw._call_hw_helper(["-Action", "x"])
        self.assertFalse(hw.helper_write_may_have_applied(res))
        self.assertTrue(hw.helper_write_may_have_applied(self.TIMEOUT))
        self.assertTrue(hw.helper_write_may_have_applied({"ok": True}))


class ExitNodeDefaultTests(unittest.TestCase):
    def test_exit_node_pause_is_opt_in_everywhere(self):
        self.assertFalse(w.DEFAULT_CONFIG["actions"]["pause_tailscale_exit_node"])
        example = json.loads((REPO / "config" / "config.example.json").read_text(encoding="utf-8"))
        self.assertFalse(example["actions"]["pause_tailscale_exit_node"])
        agent_src = (DAEMON / "gme_agent_server.py").read_text(encoding="utf-8")
        self.assertNotIn('"pause_tailscale_exit_node": True', agent_src)
        model_src = (REPO / "Models" / "GamingModeConfig.cs").read_text(encoding="utf-8")
        self.assertIn("PauseTailscaleExitNode { get; set; } = false;", model_src)


class RecorderSaveTests(unittest.TestCase):
    def test_samples_are_dropped_even_when_the_save_fails(self):
        rec = hw.SessionFlightRecorder.__new__(hw.SessionFlightRecorder)
        rec._lock = threading.RLock()
        rec._stop_ev = threading.Event()
        rec._run_gen = 0
        rec._thread = None
        rec._interval = 1.0
        rec._pm = mock.Mock()
        rec._samples = [{"t": float(i)} for i in range(10)]
        with mock.patch.object(hw, "LIVE_CHECKPOINT_FILE", Path(_TMP.name) / "live.json"), \
                mock.patch.object(rec, "save_checkpoint", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                rec.stop_and_save(max_saved=5)
        self.assertEqual(rec._samples, [])
        rec._pm.stop.assert_called_once()
        # A second exit attempt has nothing left to save, so it cannot fail or write again.
        self.assertEqual(rec.stop_and_save(max_saved=5), "")


if __name__ == "__main__":
    unittest.main()
