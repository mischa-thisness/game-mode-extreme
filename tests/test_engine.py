"""GamingModeEngine driven end to end through the Effects seam (ENG-1 / COR-37).

Stdlib unittest only (also collected by pytest). The watcher is imported with USERPROFILE and LOCALAPPDATA
pointed at a temporary folder, the state and config files live there too, and every machine call goes to
tests/gme_fakes.RecordingEffects, so nothing here touches processes, services, displays, audio, power, the
VPN or the hardware.

Covers: restore completeness (every change recorded on entry is undone on exit, and a raising step never
stops the rest), tick() transitions on a fake clock, _load_or_recover_state for legacy / same-boot restart /
reboot / corrupt state, and handle_command argument parsing.
"""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_TMP = tempfile.TemporaryDirectory(prefix="gme-engine-test-")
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

from gme_fakes import FakeHw, RecordingEffects  # noqa: E402


def tearDownModule():
    _TMP.cleanup()


EXIT_NODE = "exit-node-placeholder"

EXTERNAL = {"name": "External", "gdi": r"\\.\DISPLAY1", "hz": 240, "is_internal": False, "is_virtual": False,
            "is_external": True}
INTERNAL = {"name": "Built-in", "gdi": r"\\.\DISPLAY2", "hz": 240, "is_internal": True, "is_virtual": False,
            "is_external": False}

AUDIO_OK = {
    "ok": True,
    "target_output": {"id": "out-id", "name": "Headphones"},
    "target_input": {"id": "in-id", "name": "Headset Mic"},
    "default_render": {"role0": {"name": "Speakers"}},
    "default_capture": {"role0": {"name": "Array Mic"}},
}

# Every process, service and scheduled task a full lockdown pauses.
ALL_APPS = (
    "hex.exe", "sunshine.exe", "warpkmwin.exe", "keysightwin.exe", "deskluxwin.exe", "pixelwin.exe",
    "beamwin.exe", "powertoys.exe", "powertoys.awake.exe", "spacewin-daemon.exe", "raycast.exe",
    "1password.exe", "beeper.exe", "chrome.exe", "adb.exe", "crossdeviceresume.exe", "antigravity.exe",
    "steam.exe", "game.exe",
)


class _EngineTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_TMP.name))
        self.logs = []
        self.fx = RecordingEffects(hw)
        self.fx.config = w._merge_with_defaults({"auto_classify": {"enabled": False}})

        exes = {}
        for attr in ("TS_EXE", "CHROME_EXE", "ONEPASSWORD_EXE", "BEEPER_EXE", "SPACEWIN_EXE",
                     "SPACEWIN_DAEMON_EXE", "ANTIGRAVITY_EXE"):
            path = self.tmp / f"{attr.lower()}.exe"
            path.write_text("", encoding="utf-8")
            exes[attr] = str(path)
        self.exes = exes

        patches = [
            mock.patch.object(w, "STATE_FILE", self.tmp / "state.json"),
            mock.patch.object(w, "CONFIG_FILE", self.tmp / "config.json"),
            mock.patch.object(w, "log", lambda msg: self.logs.append(msg)),
            mock.patch.object(w, "BOOT_RECOVERY_RETRY_DELAY_SEC", 0.0),
        ] + [mock.patch.object(w, attr, path) for attr, path in exes.items()]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # -- helpers ----------------------------------------------------------------------------------------
    def configure(self, **sections):
        raw = {"auto_classify": {"enabled": False}}
        raw.update(sections)
        self.fx.config = w._merge_with_defaults(raw)

    def write_state(self, state: dict):
        (self.tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")

    def persisted(self):
        return json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))

    def engine(self):
        return w.GamingModeEngine(effects=self.fx)

    def busy_machine(self):
        """A machine where every app, service and task the lockdown pauses is running."""
        self.fx.add_procs(*ALL_APPS)
        self.fx.services = {"ApolloService", "WSearch"}
        self.fx.tasks = {r"\AntigravityPeerMesh", r"\Antigravity-Tray", r"\SpaceWin-Tray"}
        self.fx.displays = [EXTERNAL, INTERNAL]
        self.fx.audio = dict(AUDIO_OK)
        self.fx.power = "balance"
        self.fx.exit_node = EXIT_NODE


class FakeContractTests(unittest.TestCase):
    def test_fake_implements_every_effect(self):
        effects = {n for n in dir(w.Effects) if not n.startswith("_")}
        missing = sorted(n for n in effects if not hasattr(RecordingEffects, n) and n != "hw")
        self.assertEqual(missing, [])

    def test_fake_hw_refuses_unknown_calls(self):
        fake = FakeHw(RecordingEffects(hw), hw)
        with self.assertRaises(AttributeError):
            fake.some_new_hardware_write

    def test_default_effects_call_the_module_functions_at_call_time(self):
        with mock.patch.object(w, "get_power_mode", lambda: "patched"):
            self.assertEqual(w.DEFAULT_EFFECTS.get_power_mode(), "patched")
        self.assertIs(w.DEFAULT_EFFECTS.hw, hw)

    def test_engine_without_effects_uses_the_default(self):
        eng = w.GamingModeEngine.__new__(w.GamingModeEngine)
        self.assertIs(eng.fx, w.DEFAULT_EFFECTS)

    def test_constructor_starts_background_work_through_effects(self):
        base = _EngineTestBase("run")
        base.setUp()
        try:
            base.engine()
            self.assertIn(("spawn", ("_background_auto_classify_loop",), {}), base.fx.calls)
        finally:
            base.doCleanups()


# Inverse action expected on exit for every change flag that _enter_lockdown can record.
def _inverses(fx_called, exes):
    def launched(path_attr):
        return lambda fx: any(c[0] == "launch_unelevated" and exes[path_attr] in " ".join(map(str, c[1]))
                              for c in fx.calls)

    def task(name):
        return lambda fx: fx.called("start_scheduled_task", name)

    return {
        "exit_node": lambda fx: fx.called("set_exit_node", EXIT_NODE),
        "prior_power_mode": lambda fx: fx.called("set_power_mode", "balance"),
        "gpu_oc_applied": lambda fx: fx.called("hw.set_gpu_oc", 0, 0, 0),
        "ec_limits_written": lambda fx: fx.called("hw.restore_wmi_limits", {"cpu_pl1": 55, "cpu_pl2": 115}),
        "fan_fullspeed_set": lambda fx: fx.called("hw.set_fan_fullspeed", False),
        "vram_p0_locked": lambda fx: fx.called("nvml.reset_memory_lock"),
        "win_key_prior": lambda fx: fx.called("hw.set_llt_feature", "win-key", "off"),
        "touchpad_prior": lambda fx: fx.called("hw.set_llt_feature", "touchpad-lock", "off"),
        "ecore_pinned_pids": lambda fx: any(c[0] == "hw.pin_pids_to_mask" and c[1][1] == 0xFF for c in fx.calls),
        "display_switched_external": lambda fx: fx.called("set_display_extend", {"paths": ["saved-layout"]}),
        "display_change_attempted": lambda fx: fx.called("set_display_extend", {"paths": ["saved-layout"]}),
        "audio_switched_headphones": lambda fx: fx.called("restore_audio_endpoints"),
        "hex_stopped": task(r"\Hex-Elevated"),
        "apollo_stopped": lambda fx: fx.called("start_service", "ApolloService"),
        "wsearch_stopped": lambda fx: fx.called("start_service", "WSearch"),
        "warpkm_stopped": task(r"\WarpKM-Peer"),
        "keysight_stopped": task(r"\KeySightWin-Tray"),
        "desklux_stopped": task(r"\DeskLuxWin-Tray"),
        "pixelwin_stopped": task(r"\PixelWin-Tray"),
        "beam_stopped": task(r"\BeamWin-Tray"),
        "powertoys_stopped": task(rf"\PowerToys\Autorun for {w.USERNAME}"),
        "spacewin_stopped": task(r"\SpaceWin-Tray"),
        "raycast_stopped": task(r"\Raycast\Raycast Open at Login"),
        "onepassword_stopped": launched("ONEPASSWORD_EXE"),
        "beeper_stopped": launched("BEEPER_EXE"),
        "chrome_stopped": launched("CHROME_EXE"),
        "peermesh_stopped": task(r"\AntigravityPeerMesh"),
        "antigravity_stopped": task(r"\Antigravity-Tray"),
        "antigravity_tray_stopped": task(r"\Antigravity-Tray"),
    }


# Change flags deliberately not undone at exit (documented behaviour, not an oversight).
NO_INVERSE = {
    "adb_stopped": "adb.exe is restarted on demand by the tools that use it",
    "cross_device_stopped": "Windows restarts CrossDeviceResume.exe itself",
}

CHANGE_SUFFIXES = ("_stopped", "_set", "_applied", "_locked", "_written", "_prior")
CHANGE_KEYS = ("exit_node", "prior_power_mode", "ecore_pinned_pids", "display_switched_external",
               "display_change_attempted", "audio_switched_headphones")


# Snapshot entries that match the pattern but only describe the session (the change itself is prior_power_mode).
INFORMATIONAL = {"power_mode_applied"}


def _change_flags(snapshot: dict) -> set:
    return {k for k, v in snapshot.items()
            if v and k not in INFORMATIONAL and (k.endswith(CHANGE_SUFFIXES) or k in CHANGE_KEYS)}


class RestoreCompletenessTests(_EngineTestBase):
    FULL_TUNING = {
        "gpu_oc_enabled": True, "gpu_core_offset_mhz": 100, "gpu_mem_offset_mhz": 200, "gpu_volt_cap_mv": 950,
        "lock_vram_p0": True, "custom_power_limits_enabled": True, "fan_full_speed": True,
        "lock_win_key": True, "lock_touchpad": True,
    }

    def setUp(self):
        super().setUp()
        self.configure(actions={"pause_tailscale_exit_node": True}, tuning=dict(self.FULL_TUNING))
        self.busy_machine()
        self.eng = self.engine()

    def enter(self):
        self.eng._enter_lockdown(["exe:game.exe"], source="manual")
        return dict(self.eng.state["snapshot"])

    def test_every_change_recorded_on_entry_is_undone_on_exit(self):
        snap = self.enter()
        flags = _change_flags(snap)
        inverses = _inverses(None, self.exes)
        unknown = flags - set(inverses) - set(NO_INVERSE)
        self.assertEqual(unknown, set(), "a lockdown change has no restore step; add one or document it in NO_INVERSE")
        self.assertGreaterEqual(len(flags), 25, f"the busy machine should trigger nearly every change: {sorted(flags)}")

        self.fx.calls.clear()
        failed = self.eng._exit_lockdown("test")
        self.assertEqual(failed, [])
        for flag in sorted(flags - set(NO_INVERSE)):
            with self.subTest(flag=flag):
                self.assertTrue(inverses[flag](self.fx), f"exit did not undo {flag}")
        self.assertFalse(self.persisted()["active"])
        self.assertEqual(self.fx.power, "balance")
        self.assertEqual(self.fx.exit_node, EXIT_NODE)

    def test_entry_persists_the_snapshot_before_changing_anything(self):
        # The first machine-changing call must come after the snapshot naming the session was written.
        seen = []
        orig = self.fx.set_power_mode

        def spy(mode):
            seen.append(self.persisted().get("active"))
            return orig(mode)

        self.fx.set_power_mode = spy
        self.enter()
        self.assertEqual(seen, [True])

    def test_a_raising_step_never_stops_the_others(self):
        for failing in ("set_exit_node", "hw.set_gpu_oc", "set_display_extend", "start_service",
                        "start_scheduled_task", "launch_unelevated", "nvml.reset_memory_lock"):
            with self.subTest(failing=failing):
                self.setUp()
                snap = self.enter()
                flags = _change_flags(snap) - set(NO_INVERSE)
                inverses = _inverses(None, self.exes)
                self.fx.calls.clear()
                self.fx.failing = {failing}
                failed = self.eng._exit_lockdown("test")
                self.assertTrue(failed)
                self.assertTrue(self.eng.state["active"], "a failed step keeps the lockdown for a retry")
                done = [f for f in flags if inverses[f](self.fx)]
                # Everything except the steps that go through the failing call was still restored.
                self.assertGreater(len(done), len(flags) // 2, f"{failing}: only {sorted(done)}")
                self.fx.failing = set()
                self.fx.calls.clear()
                self.assertEqual(self.eng._exit_lockdown("retry"), [])
                self.assertFalse(self.eng.state["active"])
                self.doCleanups()

    def test_restore_all_off_leaves_apps_alone_but_still_restores_the_machine(self):
        self.eng.cfg["actions"]["restore_all_on_exit"] = False
        self.enter()
        self.fx.calls.clear()
        self.assertEqual(self.eng._exit_lockdown("test"), [])
        self.assertFalse(any(c[0] in ("start_service", "launch_unelevated") for c in self.fx.calls))
        self.assertTrue(self.fx.called("set_power_mode", "balance"))
        self.assertTrue(self.fx.called("set_exit_node", EXIT_NODE))

    def test_apollo_streaming_guard_keeps_display_audio_and_apollo(self):
        self.fx.apollo_streaming = True
        snap = self.enter()
        self.assertFalse(snap["display_switched_external"])
        self.assertFalse(snap["audio_switched_headphones"])
        self.assertFalse(snap["apollo_stopped"])
        self.assertNotIn("set_display_external_only", self.fx.names())


class _TickTestBase(_EngineTestBase):
    def setUp(self):
        super().setUp()
        self.configure(profiles={
            "exe:heavy.exe": {"name": "Heavy Game"},
            "exe:light.exe": {"name": "Light Game", "multitask_mode": True},
            "exe:skip.exe": {"name": "Skipped Game", "skip_lockdown": True},
        })
        self.eng = self.engine()

    def run_games(self, *exes):
        self.fx.games = [f"exe:{e}" for e in exes]

    def tick(self, advance=0.0):
        self.fx.advance(advance)
        self.eng.tick()
        return self.eng.state

    def state(self):
        st = self.eng.state
        if not st.get("active"):
            return "off"
        return "multitask" if st["snapshot"].get("multitask_mode") else "lockdown"


class TickTransitionTests(_TickTestBase):
    def test_lockdown_waits_for_the_start_confirm_delay(self):
        self.run_games("heavy.exe")
        self.tick()
        self.assertEqual(self.state(), "off")
        self.tick(1.0)
        self.assertEqual(self.state(), "off")
        self.tick(1.5)
        self.assertEqual(self.state(), "lockdown")
        self.assertEqual(self.eng.state["source"], "auto")
        self.assertEqual(self.eng.state["trigger_games"], ["exe:heavy.exe"])

    def test_game_seen_only_briefly_never_triggers(self):
        self.run_games("heavy.exe")
        self.tick()
        self.run_games()
        self.tick(1.0)
        self.run_games("heavy.exe")
        self.tick(1.5)
        self.assertEqual(self.state(), "off", "the confirm delay restarts when the game disappears")

    def test_exit_waits_for_the_debounce(self):
        self.run_games("heavy.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")
        self.run_games()
        self.tick(5.0)
        self.tick(9.0)
        self.assertEqual(self.state(), "lockdown")
        self.tick(2.0)
        self.assertEqual(self.state(), "off")

    def test_game_back_within_the_debounce_keeps_the_session(self):
        self.run_games("heavy.exe")
        self.tick()
        self.tick(2.0)
        self.run_games()
        self.tick(10.0)
        self.run_games("heavy.exe")
        self.tick(1.0)
        self.run_games()
        self.tick(10.0)
        self.assertEqual(self.state(), "lockdown")

    def test_light_game_enters_multitask(self):
        self.run_games("light.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "multitask")

    def test_multitask_upgrades_to_lockdown_after_the_confirm_delay(self):
        self.run_games("light.exe")
        self.tick()
        self.tick(2.0)
        self.run_games("light.exe", "heavy.exe")
        self.tick(1.0)
        self.assertEqual(self.state(), "multitask")
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")
        self.assertEqual(self.eng.state["trigger_games"], ["exe:heavy.exe", "exe:light.exe"])

    def test_lockdown_returns_to_multitask_after_the_heavy_game_debounce(self):
        self.run_games("light.exe", "heavy.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")
        self.run_games("light.exe")
        self.tick(10.0)
        self.assertEqual(self.state(), "lockdown")
        self.tick(6.0)
        self.assertEqual(self.state(), "multitask")

    def test_reclassifying_the_running_light_game_does_not_flip_the_session(self):
        # COR-8: the async Steam metadata fetch rewrites the Day-1 profile of the game being played.
        self.run_games("light.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "multitask")
        self.eng.cfg["profiles"]["exe:light.exe"]["multitask_mode"] = False
        for _ in range(5):
            self.tick(2.0)
        self.assertEqual(self.state(), "multitask")
        self.assertTrue(any("keeping tier 1" in m for m in self.logs))
        # The new tier applies to the next session.
        self.run_games()
        self.tick(1.0)
        self.tick(20.0)
        self.assertEqual(self.state(), "off")
        self.run_games("light.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")

    def test_reclassifying_the_running_heavy_game_does_not_downgrade_the_session(self):
        self.run_games("heavy.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")
        self.eng.cfg["profiles"]["exe:heavy.exe"]["multitask_mode"] = True
        for _ in range(5):
            self.tick(10.0)
        self.assertEqual(self.state(), "lockdown")

    def test_bypassed_game_never_triggers(self):
        self.run_games("skip.exe")
        for _ in range(5):
            self.tick(5.0)
        self.assertEqual(self.state(), "off")
        self.assertNotIn("set_power_mode", self.fx.names())

    def test_bypassed_game_does_not_veto_a_heavy_one(self):
        self.run_games("skip.exe", "heavy.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")

    def test_manual_suppression_blocks_and_clears_when_games_close(self):
        self.eng.manual_suppressed = True
        self.run_games("heavy.exe")
        self.tick()
        self.tick(5.0)
        self.assertEqual(self.state(), "off")
        self.assertTrue(self.eng.manual_suppressed)
        self.run_games()
        self.tick(1.0)
        self.assertFalse(self.eng.manual_suppressed)
        self.assertFalse(self.persisted()["manual_suppressed"])
        self.run_games("heavy.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")

    def test_disabling_auto_trigger_ends_an_auto_session_only(self):
        self.run_games("heavy.exe")
        self.tick()
        self.tick(2.0)
        self.eng.cfg["enabled"] = False
        self.tick(1.0)
        self.assertEqual(self.state(), "off")
        self.tick(5.0)
        self.assertEqual(self.state(), "off", "no new session while disabled")

    def test_disabled_auto_trigger_keeps_a_manual_session(self):
        self.eng.cfg["enabled"] = False
        self.eng._enter_lockdown([], source="manual", force_full_lockdown=True)
        self.tick(30.0)
        self.assertEqual(self.state(), "lockdown")

    def test_manual_lockdown_is_not_ended_by_the_watcher(self):
        self.eng.handle_command("lockdown --sync")
        self.assertEqual(self.state(), "lockdown")
        self.run_games()
        for _ in range(5):
            self.tick(20.0)
        self.assertEqual(self.state(), "lockdown")

    def test_display_guard_reisolates_a_woken_panel(self):
        self.fx.displays = [EXTERNAL, INTERNAL]
        self.run_games("heavy.exe")
        self.tick()
        self.tick(2.0)
        self.assertTrue(self.eng.state["snapshot"]["display_switched_external"])
        self.fx.calls.clear()
        self.tick(5.0)
        self.assertIn("set_display_external_only", self.fx.names())
        self.fx.calls.clear()
        self.tick(1.0)
        self.assertNotIn("set_display_external_only", self.fx.names(), "guard runs at most every 4 s")


class DisplayRestoreTests(_TickTestBase):
    """The display restore follows the attempt, not the post-switch check (COR-9)."""

    def start_heavy(self):
        self.fx.displays = [EXTERNAL, INTERNAL]
        self.run_games("heavy.exe")
        self.tick()
        self.tick(2.0)
        self.assertEqual(self.state(), "lockdown")
        return self.eng.state["snapshot"]

    def end_session(self):
        self.run_games()
        self.tick(1.0)
        self.tick(20.0)
        self.assertEqual(self.state(), "off")

    def test_unconfirmed_switch_is_still_restored(self):
        self.fx.display_switch_confirmed = False
        snap = self.start_heavy()
        self.assertTrue(snap["display_change_attempted"])
        self.assertFalse(snap["display_switched_external"])
        self.fx.calls.clear()
        self.end_session()
        self.assertTrue(self.fx.called("set_display_extend", {"paths": ["saved-layout"]}))

    def test_unchanged_layout_is_not_reapplied(self):
        self.fx.display_switch_confirmed = False
        self.start_heavy()
        self.fx.display_layout_unchanged = True
        self.fx.calls.clear()
        self.end_session()
        self.assertTrue(self.fx.called("display_layout_matches"))
        self.assertNotIn("set_display_extend", self.fx.names())

    def test_attempt_is_persisted_before_the_switch(self):
        seen = {}
        real = self.fx.set_display_external_only

        def spy():
            seen.update(self.persisted()["snapshot"])
            return real()

        self.fx.set_display_external_only = spy
        self.start_heavy()
        self.assertTrue(seen["display_change_attempted"])
        self.assertEqual(seen["prior_display_ccd"], {"paths": ["saved-layout"]})

    def test_late_switch_is_adopted_and_guarded(self):
        self.fx.display_switch_confirmed = False
        self.start_heavy()
        self.fx.displays = [EXTERNAL]  # the asynchronous switch landed after the check
        self.tick(5.0)
        self.assertTrue(self.eng.state["snapshot"]["display_switched_external"])
        self.fx.displays = [EXTERNAL, INTERNAL]
        self.fx.calls.clear()
        self.tick(5.0)
        self.assertIn("set_display_external_only", self.fx.names())

    def test_unconfirmed_switch_does_not_start_the_guard(self):
        self.fx.display_switch_confirmed = False
        self.start_heavy()
        self.fx.calls.clear()
        self.tick(5.0)
        self.tick(5.0)
        self.assertNotIn("set_display_external_only", self.fx.names())

    def test_snapshot_from_an_older_version_is_restored(self):
        snap = {"display_switched_external": True, "prior_display_ccd": {"paths": ["old"]}}
        restored, failed = w.restore_from_snapshot(snap, self.eng.cfg, fx=self.fx)
        self.assertEqual(failed, [])
        self.assertTrue(self.fx.called("set_display_extend", {"paths": ["old"]}))
        self.assertFalse(snap.get("display_switched_external"))


class WaitForDisplaysTests(unittest.TestCase):
    # Only the watcher's own reference to the time module is replaced, never the shared module.
    def fake_time(self):
        clock = iter(range(0, 100))
        return types.SimpleNamespace(sleep=lambda s: None, monotonic=lambda: float(next(clock)))

    def test_polls_until_the_change_lands(self):
        seq = iter([[EXTERNAL, INTERNAL], [EXTERNAL, INTERNAL], [EXTERNAL]])
        with (mock.patch.object(w, "query_active_displays", lambda: next(seq)),
              mock.patch.object(w, "time", self.fake_time())):
            after = w._wait_for_displays(lambda ds: not any(d["is_internal"] for d in ds), timeout_sec=60)
        self.assertEqual(after, [EXTERNAL])

    def test_gives_up_after_the_timeout(self):
        with (mock.patch.object(w, "query_active_displays", lambda: [EXTERNAL, INTERNAL]),
              mock.patch.object(w, "time", self.fake_time())):
            after = w._wait_for_displays(lambda ds: False, timeout_sec=3.0)
        self.assertEqual(after, [EXTERNAL, INTERNAL])


class IsolationTargetTests(unittest.TestCase):
    """Which external monitor display isolation keeps (COR-10)."""
    SECOND = dict(EXTERNAL, name="Second External", gdi=r"\\.\DISPLAY3")

    def test_primary_external_wins_over_ccd_order(self):
        displays = [self.SECOND, INTERNAL, EXTERNAL]
        self.assertEqual(w._pick_isolation_target(displays, [(-3840, 0), (3840, 0), (0, 0)]), 2)

    def test_first_external_when_the_primary_is_not_external(self):
        displays = [INTERNAL, self.SECOND, EXTERNAL]
        self.assertEqual(w._pick_isolation_target(displays, [(0, 0), (2560, 0), (-3840, 0)]), 1)

    def test_unknown_origins_fall_back_to_the_first_external(self):
        self.assertEqual(w._pick_isolation_target([INTERNAL, EXTERNAL, self.SECOND], [None, None]), 1)

    def test_no_external_display(self):
        self.assertIsNone(w._pick_isolation_target([INTERNAL], [(0, 0)]))


class LoadOrRecoverStateTests(_EngineTestBase):
    def test_missing_or_corrupt_state_starts_clean(self):
        eng = self.engine()
        self.assertFalse(eng.state["active"])
        (self.tmp / "state.json").write_text("{not json", encoding="utf-8")
        eng = self.engine()
        self.assertFalse(eng.state["active"])
        self.assertFalse(any(c[0].startswith(("set_", "start_", "hw.set")) for c in self.fx.calls))

    def test_legacy_light_tier_restores_exit_node_and_hex(self):
        self.write_state({"tier": "light", "light": {"exit_node": EXIT_NODE, "hex_was_running": True}})
        eng = self.engine()
        self.assertTrue(any(c[0] == "run_hidden" and f"--exit-node={EXIT_NODE}" in c[1][0] for c in self.fx.calls))
        self.assertTrue(self.fx.called("start_scheduled_task", r"\Hex-Elevated"))
        self.assertFalse(eng.state["active"])
        self.assertEqual(self.persisted()["version"], 2)

    def test_legacy_v1_active_state_is_cleared(self):
        self.fx.add_procs("hex.exe")
        self.write_state({"version": 1, "active": True, "exit_node": "", "hex_was_running": True})
        eng = self.engine()
        self.assertFalse(self.fx.called("start_scheduled_task", r"\Hex-Elevated"), "Hex is already running")
        self.assertFalse(eng.state["active"])

    def test_restart_in_the_same_boot_keeps_the_session(self):
        snap = {"game_name": "Heavy Game", "prior_power_mode": "balance", "apollo_stopped": True}
        self.write_state({"version": 2, "mode": "game_only_lockdown", "active": True, "source": "auto",
                          "boot_id": self.fx.boot_id, "boot_epoch": self.fx.boot_epoch,
                          "trigger_games": ["exe:heavy.exe"], "snapshot": snap})
        eng = self.engine()
        self.assertTrue(eng.state["active"])
        self.assertEqual(eng.state["snapshot"], snap)
        self.assertNotIn("set_power_mode", self.fx.names())
        self.assertNotIn("start_service", self.fx.names())
        self.assertEqual(eng.recorder.started[0]["game_name"], "Heavy Game")

    def test_reboot_mid_session_restores_what_survives_a_reboot(self):
        self.fx.power = "extreme"
        snap = {"game_name": "Heavy Game", "prior_power_mode": "balance", "apollo_stopped": True,
                "win_key_prior": "off", "display_switched_external": True, "prior_display_ccd": {"paths": []}}
        self.write_state({"version": 2, "mode": "game_only_lockdown", "active": True, "source": "auto",
                          "boot_id": self.fx.boot_id - 1, "boot_epoch": 0, "snapshot": snap})
        eng = self.engine()
        self.assertFalse(eng.state["active"])
        self.assertTrue(self.fx.called("set_power_mode", "balance"))
        self.assertTrue(self.fx.called("hw.set_llt_feature", "win-key", "off"))
        self.assertTrue(self.fx.called("set_display_extend"))
        self.assertFalse(self.fx.called("start_service", "ApolloService"), "the reboot restarted the service")
        self.assertIn("notify_recovery", self.fx.names())


class HandleCommandTests(_EngineTestBase):
    def setUp(self):
        super().setUp()
        self.eng = self.engine()
        self.fx.calls.clear()

    def test_gpu_oc_set_parses_two_or_three_integers(self):
        self.eng.handle_command("gpu-oc-set 100 -200")
        self.assertTrue(self.fx.called("hw.set_gpu_oc", 100, -200, 0))
        self.eng.handle_command("  GPU-OC-SET 50 60 900  ")
        self.assertTrue(self.fx.called("hw.set_gpu_oc", 50, 60, 900))

    def test_gpu_oc_set_rejects_bad_arguments(self):
        res = self.eng.handle_command("gpu-oc-set 100")
        self.assertFalse(res["ok"])
        self.assertIn("Usage", res["error"])
        res = self.eng.handle_command("gpu-oc-set fast faster")
        self.assertFalse(res["ok"])
        self.assertNotIn("hw.set_gpu_oc", self.fx.names())

    def test_fan_fullspeed_values(self):
        for word, expected in (("on", True), ("1", True), ("TRUE", True), ("off", False), ("0", False)):
            with self.subTest(word=word):
                self.fx.calls.clear()
                self.eng.handle_command(f"fan-fullspeed {word}")
                self.assertTrue(self.fx.called("hw.set_fan_fullspeed", expected))

    def test_fan_fullspeed_during_a_session_marks_it_for_restore(self):
        self.eng._enter_lockdown(["exe:game.exe"], source="manual", force_full_lockdown=True)
        self.eng.handle_command("fan-fullspeed on")
        self.assertTrue(self.eng.state["snapshot"]["fan_fullspeed_set"])
        self.eng.state["snapshot"]["prior_fan_fullspeed"] = 1
        self.eng.handle_command("fan-fullspeed on")
        self.assertFalse(self.eng.state["snapshot"]["fan_fullspeed_set"], "it was already on before the session")

    def fan_calls(self):
        return [c[1][0] for c in self.fx.calls if c[0] == "hw.set_fan_fullspeed"]

    def test_fan_test_is_restored_by_the_daemon(self):
        # COR-29 / FEAT-12: the daemon switches the fans back itself, whatever happens to the UI.
        res = self.eng.handle_command("fan-test 5")
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.fan_calls(), [True])
        self.assertTrue(self.eng.handle_command("fan-test-status")["running"])
        self.assertTrue(self.fx.called("spawn", "_finish_fan_test", 5.0))
        self.eng._finish_fan_test(5.0, self.eng._fan_test_gen)
        self.assertEqual(self.fan_calls(), [True, False])
        status = self.eng.handle_command("fan-test-status")
        self.assertFalse(status["running"])
        self.assertTrue(status["restored"])

    def test_fan_test_duration_is_bounded(self):
        self.eng.handle_command("fan-test 999")
        self.assertTrue(self.fx.called("spawn", "_finish_fan_test", w.FAN_TEST_MAX_SEC))
        self.assertFalse(self.eng.handle_command("fan-test soon")["ok"])
        self.assertFalse(self.eng.handle_command("fan-test 5")["ok"], "a second test while one is running")

    def test_fan_test_refused_when_fans_are_already_at_full_speed(self):
        self.fx.hw.results["read_wmi_limits"] = {"ok": True, "limits": {"fan_fullspeed": 1}}
        res = self.eng.handle_command("fan-test 5")
        self.assertEqual(res["error"], "already_full_speed")
        self.fx.hw.results["read_wmi_limits"] = {"ok": False, "error": "wmi unavailable"}
        self.assertEqual(self.eng.handle_command("fan-test 5")["error"], "fan_state_unreadable")
        self.assertEqual(self.fan_calls(), [])

    def test_fan_test_reports_a_failed_restore_after_retries(self):
        self.fx.hw.results["set_fan_fullspeed"] = lambda on: {"ok": bool(on), "error": "" if on else "wmi busy"}
        self.fx.run_spawned = True
        res = self.eng.handle_command("fan-test 5")
        self.assertTrue(res["ok"])
        self.assertEqual(self.fan_calls(), [True, False, False, False])
        status = self.eng.handle_command("fan-test-status")
        self.assertFalse(status["restored"])
        self.assertIn("wmi busy", status["error"])
        self.assertTrue(any("could not switch full-speed fans off" in m for m in self.logs))

    def test_fan_test_hands_the_fans_to_a_lockdown_that_wants_them(self):
        self.assertTrue(self.eng.handle_command("fan-test 5")["ok"])
        self.eng._enter_lockdown(["exe:game.exe"], source="manual", force_full_lockdown=True)
        snap = self.eng.state["snapshot"]
        snap["prior_fan_fullspeed"], snap["fan_fullspeed_set"] = 1, False  # the profile saw them already on
        self.fx.calls.clear()
        self.eng._finish_fan_test(5.0, self.eng._fan_test_gen)
        self.assertEqual(self.fan_calls(), [], "switched off fans the running session wants")
        self.assertTrue(self.eng.state["snapshot"]["fan_fullspeed_set"], "the session's exit must switch them off")

    def test_vram_p0_lock(self):
        self.eng.handle_command("vram-p0-lock on")
        self.assertIn("nvml.lock_memory_p0", self.fx.names())
        self.eng.handle_command("vram-p0-lock off")
        self.assertIn("nvml.reset_memory_lock", self.fx.names())

    def test_unknown_and_argumentless_commands(self):
        for cmd in ("bogus", "fan-fullspeed", "gpu-oc-set", "vram-p0-lock"):
            with self.subTest(cmd=cmd):
                res = self.eng.handle_command(cmd)
                self.assertFalse(res["ok"])
                self.assertIn("Unknown command", res["error"])

    def test_status_reports_detected_games_and_state(self):
        self.fx.games = ["exe:game.exe"]
        res = self.eng.handle_command("")
        self.assertTrue(res["ok"])
        self.assertEqual(res["state"], "off")
        self.assertEqual(res["active_games"], ["exe:game.exe"])

    def _while_engine_lock_held(self, fn):
        """Runs fn() while another thread holds the engine lock; returns its result (None if it blocked)."""
        import threading
        held, release = threading.Event(), threading.Event()

        def holder():
            with self.eng.lock:
                held.set()
                release.wait(10)

        t = threading.Thread(target=holder)
        t.start()
        held.wait(5)
        out = []
        worker = threading.Thread(target=lambda: out.append(fn()))
        worker.start()
        worker.join(2.0)
        blocked = worker.is_alive()
        release.set()
        t.join(5)
        worker.join(5)
        return None if blocked else out[0]

    def test_read_only_commands_do_not_wait_for_the_engine_lock(self):
        # A lockdown transition holds the lock for seconds; status/telemetry polls must still answer (PERF-9).
        self.eng.handle_command("lockdown --sync")
        for cmd in ("status", "telemetry", "sessions", "gpu-oc-get", "dry-run", "auto-classify-status"):
            with self.subTest(cmd=cmd):
                res = self._while_engine_lock_held(lambda: self.eng.handle_command(cmd))
                self.assertIsNotNone(res, f"{cmd} blocked on the engine lock")
        res = self._while_engine_lock_held(lambda: self.eng.handle_command("status"))
        self.assertEqual(res["state"], "lockdown")  # the published state, as last persisted
        self.assertTrue(res["active"])

    def test_write_commands_still_take_the_engine_lock(self):
        self.assertIsNone(self._while_engine_lock_held(lambda: self.eng.handle_command("off")))

    def test_status_reflects_each_persisted_change(self):
        self.eng.handle_command("lockdown --sync")
        self.assertEqual(self.eng.handle_command("status")["state"], "lockdown")
        self.eng.handle_command("off")
        self.assertEqual(self.eng.handle_command("status")["state"], "off")

    def test_config_is_replaced_not_mutated_when_the_file_cannot_be_written(self):
        before = self.eng.cfg
        snapshot = json.dumps(before, sort_keys=True)
        with mock.patch.object(w, "patch_config_file", return_value=None):
            self.assertFalse(self.eng.persist_config_changes([("set", ("enabled",), False)]))
        self.assertIsNot(self.eng.cfg, before)
        self.assertFalse(self.eng.cfg["enabled"])
        self.assertEqual(json.dumps(before, sort_keys=True), snapshot, "a reader's reference changed under it")

    def test_light_multitask_keeps_the_custom_name_as_typed(self):
        res = self.eng.handle_command("light-multitask  My Indie Game ")
        self.assertEqual(res["state"], "multitask")
        self.assertEqual(self.eng.state["snapshot"]["game_name"], "My Indie Game")

    def test_lockdown_sync_enters_now_and_on_is_scheduled(self):
        res = self.eng.handle_command("lockdown --sync")
        self.assertEqual(res["state"], "lockdown")
        self.assertTrue(self.eng.state["active"])
        self.assertEqual(self.eng.state["source"], "manual")
        self.eng.handle_command("off")
        res = self.eng.handle_command("on")
        self.assertTrue(res["scheduled"])
        self.assertFalse(self.eng.state["active"])
        spawned = [c for c in self.fx.calls if c[0] == "spawn"]
        self.assertEqual(spawned[-1][1][:3], ("_delayed_lockdown", [], "manual"))

    def test_off_with_a_game_running_suppresses_auto_lockdown(self):
        self.fx.games = ["exe:game.exe"]
        self.eng.handle_command("lockdown --sync")
        res = self.eng.handle_command("off")
        self.assertEqual(res["state"], "off")
        self.assertTrue(self.eng.manual_suppressed)

    def test_bypass_without_a_running_game_is_refused_not_reported_active(self):
        res = self.eng.handle_command("bypass")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "no_active_game")
        self.assertFalse(self.eng.manual_suppressed)

    def test_bypass_without_a_game_ends_a_manual_lockdown_without_suppressing(self):
        self.eng.handle_command("lockdown --sync")
        res = self.eng.handle_command("bypass")
        self.assertTrue(res["ok"])
        self.assertEqual(res["state"], "off")
        self.assertFalse(self.eng.state["active"])
        self.assertFalse(self.eng.manual_suppressed)

    def test_bypass_with_a_running_game_suppresses_until_it_exits(self):
        self.fx.games = ["exe:game.exe"]
        res = self.eng.handle_command("bypass")
        self.assertTrue(res["ok"])
        self.assertEqual(res["state"], "bypass")
        self.assertTrue(self.eng.manual_suppressed)
        self.eng.tick()
        self.assertTrue(self.eng.manual_suppressed, "kept while the game runs")

    def test_delayed_lockdown_failure_is_logged_with_its_traceback(self):
        with mock.patch.object(self.eng, "_enter_lockdown", side_effect=RuntimeError("boom-in-entry")):
            self.eng._delayed_lockdown([], "manual", 0.0, {}, True)  # must not raise on its thread
        errors = [m for m in self.logs if m.startswith("ERROR delayed manual lockdown failed")]
        self.assertEqual(len(errors), 1)
        self.assertIn("RuntimeError: boom-in-entry", errors[0])

    def test_thread_excepthook_logs_instead_of_writing_to_stderr(self):
        import threading
        with mock.patch.object(threading, "excepthook", w._log_thread_exception):
            t = threading.Thread(target=lambda: 1 / 0, name="gme-test-thread")
            t.start()
            t.join()
        self.assertTrue(any("unhandled exception in thread gme-test-thread" in m and "ZeroDivisionError" in m
                            for m in self.logs))

    def test_toggle_off_reports_an_incomplete_restore(self):
        self.eng.handle_command("lockdown --sync")
        self.eng.state["snapshot"]["apollo_stopped"] = True
        self.fx.failing = {"start_service"}
        res = self.eng.handle_command("toggle")
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "restoring")
        self.assertIn("apollo", res["failed_steps"])


class HardwareLimitTests(_EngineTestBase):
    """config.json and the pipe are user-writable: the engine clamps OC/EC values to gme_hw_limits and honours
    the admin-only hardware policy before anything reaches the helpers."""

    def setUp(self):
        super().setUp()
        self.policy_file = self.tmp / "hardware-policy.json"
        p = mock.patch.object(w.hw_limits, "POLICY_FILE", self.policy_file)
        p.start()
        self.addCleanup(p.stop)

    def write_policy(self, data):
        self.policy_file.write_text(json.dumps(data), encoding="utf-8")
        w.hw_limits._policy_cache["key"] = None

    def calls_of(self, name):
        return [c for c in self.fx.calls if c[0] == name]

    def test_out_of_range_profile_values_are_clamped_at_lockdown(self):
        self.configure(tuning={"gpu_oc_enabled": True, "gpu_core_offset_mhz": 4500, "gpu_mem_offset_mhz": 2200,
                               "gpu_volt_cap_mv": 1300, "custom_power_limits_enabled": True, "cpu_pl2_watts": 400,
                               "cpu_temp_limit_c": 120})
        self.engine()._enter_lockdown(["exe:game.exe"], source="manual")
        oc = self.calls_of("hw.set_gpu_oc")
        self.assertEqual(oc[0][1], (450, 2000, 0))
        ec = self.calls_of("hw.set_wmi_custom_limits")[0][2]
        self.assertEqual((ec["pl2"], ec["cpu_temp"]), (210, 105))
        self.assertEqual(ec["ec_machine_types"], ["83F5"])
        self.assertTrue(any("Hardware limits" in m for m in self.logs))

    def test_policy_can_disable_hardware_tuning(self):
        self.write_policy({"allow_hardware_tuning": False})
        self.configure(tuning={"gpu_oc_enabled": True, "gpu_core_offset_mhz": 100, "custom_power_limits_enabled": True,
                               "fan_full_speed": True, "lock_vram_p0": True})
        eng = self.engine()
        eng._enter_lockdown(["exe:game.exe"], source="manual")
        for name in ("hw.set_gpu_oc", "hw.set_wmi_custom_limits", "hw.set_fan_fullspeed", "nvml.lock_memory_p0"):
            self.assertEqual(self.calls_of(name), [], name)
        self.assertNotEqual(eng.state["snapshot"]["power_mode_applied"], "godmode")

    def test_ec_limits_refused_for_an_unlisted_machine_type(self):
        self.fx.hw.results["set_wmi_custom_limits"] = {"ok": False, "error": "ec_model_not_allowed", "machine_type": "82XX"}
        self.configure(tuning={"custom_power_limits_enabled": True})
        eng = self.engine()
        eng._enter_lockdown(["exe:game.exe"], source="manual")
        snap = eng.state["snapshot"]
        self.assertFalse(snap["ec_limits_written"])
        self.assertEqual(snap["prior_ec_limits"], {})

    def test_telemetry_reports_the_effective_limits(self):
        self.fx.hw.results["get_gpu_oc"] = {"ok": True, "core_min": -200, "core_max": 300, "mem_min": -1000, "mem_max": 3000}
        res = self.engine().handle_command("telemetry")
        self.assertEqual(res["hw_limits"]["gpu_core_offset_mhz"], [-200, 300])
        self.assertEqual(res["hw_limits"]["gpu_mem_offset_mhz"], [-500, 2000])
        self.assertEqual(res["hw_limits"]["cpu_pl2_watts"], [60, 210])

    def test_pipe_gpu_oc_set_is_clamped(self):
        eng = self.engine()
        eng.handle_command("gpu-oc-set 900 3000 1200")
        self.assertTrue(self.fx.called("hw.set_gpu_oc", 450, 2000, 0))

    def test_pipe_hardware_commands_obey_the_policy(self):
        self.write_policy({"allow_hardware_tuning": False})
        eng = self.engine()
        for cmd in ("gpu-oc-set 100 0", "fan-fullspeed on", "fan-test 5", "vram-p0-lock on"):
            with self.subTest(cmd=cmd):
                res = eng.handle_command(cmd)
                self.assertEqual(res["error"], "hardware_tuning_disabled")
        self.assertEqual(self.calls_of("hw.set_gpu_oc") + self.calls_of("hw.set_fan_fullspeed"), [])
        # Going back to stock stays possible.
        eng.handle_command("gpu-oc-set 0 0 0")
        eng.handle_command("fan-fullspeed off")
        eng.handle_command("vram-p0-lock off")
        self.assertTrue(self.fx.called("hw.set_gpu_oc", 0, 0, 0))
        self.assertTrue(self.fx.called("hw.set_fan_fullspeed", False))
        self.assertIn("nvml.reset_memory_lock", self.fx.names())


class SessionRestoreFlagTests(_EngineTestBase):
    """COR-24: the exit honours the restore_* switches the session started with, not the global ones now."""

    def setUp(self):
        super().setUp()
        self.busy_machine()

    def enter_and_exit(self, change_config=None, **enter_kwargs):
        eng = self.engine()
        eng._enter_lockdown(["exe:game.exe"], source="manual", **enter_kwargs)
        self.session_power = self.fx.power
        if change_config:
            change_config(eng.cfg)
        self.fx.calls.clear()
        self.assertEqual(eng._exit_lockdown("test"), [])
        return eng

    def test_light_multitask_restores_power_even_when_the_global_switch_is_off(self):
        self.configure(actions={"restore_power_mode": False, "power_mode": "performance"})
        self.fx.power = "quiet"
        self.enter_and_exit(force_light_multitask=True)
        self.assertEqual(self.session_power, "balance")
        self.assertEqual(self.fx.power, "quiet")

    def test_a_profile_override_keeps_its_power_mode(self):
        self.configure(profiles={"exe:game.exe": {"name": "Game", "actions": {"restore_power_mode": False}}})
        self.enter_and_exit()
        self.assertEqual(self.session_power, "extreme")
        self.assertNotIn("set_power_mode", self.fx.names())

    def test_a_config_change_during_the_session_does_not_change_the_restore(self):
        def flip(cfg):
            cfg["actions"]["restore_all_on_exit"] = False
            cfg["actions"]["restore_power_mode"] = False
        self.enter_and_exit(change_config=flip)
        self.assertTrue(self.fx.called("set_power_mode", "balance"))
        self.assertTrue(any(c[0] in ("start_service", "launch_unelevated") for c in self.fx.calls))

    def test_old_snapshots_fall_back_to_the_global_switches(self):
        self.assertEqual(w.session_restore_flags({}, {"actions": {"restore_power_mode": False}}),
                         {"restore_all_on_exit": True, "restore_power_mode": False})


class AntigravityTrayTests(_EngineTestBase):
    """COR-V1: the tray task ended on entry is restarted on exit even when Antigravity.exe was not running."""

    def test_tray_task_alone_is_recorded_and_restarted(self):
        self.fx.tasks = {r"\Antigravity-Tray"}
        eng = self.engine()
        eng._enter_lockdown(["exe:game.exe"], source="manual")
        snap = eng.state["snapshot"]
        self.assertTrue(snap["antigravity_tray_stopped"])
        self.assertFalse(snap["antigravity_stopped"])
        self.fx.calls.clear()
        self.assertEqual(eng._exit_lockdown("test"), [])
        starts = [c for c in self.fx.calls if c[0] == "start_scheduled_task" and c[1][0] == r"\Antigravity-Tray"]
        self.assertEqual(len(starts), 1)

    def test_tray_and_app_restart_the_tray_once(self):
        self.busy_machine()
        eng = self.engine()
        eng._enter_lockdown(["exe:game.exe"], source="manual")
        snap = eng.state["snapshot"]
        self.assertTrue(snap["antigravity_tray_stopped"] and snap["antigravity_stopped"])
        self.fx.calls.clear()
        self.assertEqual(eng._exit_lockdown("test"), [])
        starts = [c for c in self.fx.calls if c[0] == "start_scheduled_task" and c[1][0] == r"\Antigravity-Tray"]
        self.assertEqual(len(starts), 1)


class ControlCenterKillTests(_EngineTestBase):
    """COR-6: a full lockdown closes the Control Center window but never an agent's `--mcp` stdio server."""

    def setUp(self):
        super().setUp()
        self.busy_machine()
        self.fx.procs[900] = {"name": "gamemodeextreme.exe", "ppid": 4, "cmdline": '"GameModeExtreme.exe"'}
        self.fx.procs[904] = {"name": "gamemodeextreme.exe", "ppid": 4, "cmdline": '"GameModeExtreme.exe" --mcp'}
        self.eng = self.engine()

    def taskkills(self):
        return [c[1][0] for c in self.fx.calls if c[0] == "run_hidden" and c[1] and "taskkill" in str(c[1][0][0]).lower()]

    def test_full_lockdown_kills_only_the_window(self):
        self.eng._enter_lockdown(["exe:game.exe"], source="manual")
        kills = self.taskkills()
        self.assertIn([w.gme_paths.TASKKILL_EXE, "/F", "/PID", "900"], kills)
        self.assertFalse(any("904" in k or "GameModeExtreme.exe" in k for k in kills), kills)

    def test_light_multitask_kills_nothing(self):
        self.eng._enter_lockdown(["exe:game.exe"], source="manual", force_light_multitask=True)
        self.assertEqual(self.taskkills(), [])

    def test_command_line_rules(self):
        ui = w.is_control_center_command_line
        self.assertTrue(ui(r'"C:\Program Files\GameModeExtreme\GameModeExtreme.exe"'))
        self.assertTrue(ui("GameModeExtreme.exe"))
        for args in ("--mcp", "--MCP", "--mcp-config http", "--help", "-h", "--export-icon x.ico",
                     "--render-preview out.png"):
            with self.subTest(args=args):
                self.assertFalse(ui(rf'"C:\Apps\GameModeExtreme.exe" {args}'))
                self.assertFalse(ui(f"GameModeExtreme.exe {args}"))
        self.assertFalse(ui(None), "an unreadable command line must not be killed")

    def test_command_line_of_this_process_can_be_read(self):
        # Read-only Win32 query on the test runner itself.
        cmd = w.get_process_command_line(os.getpid())
        self.assertTrue(cmd)
        self.assertIn("python", cmd.lower())
        self.assertIsNone(w.get_process_command_line(0))


if __name__ == "__main__":
    unittest.main()
