"""Field-level config.json writes (ENG-V1 / COR-3 / SEC-16 / COR-7).

Stdlib unittest only (also collected by pytest). The watcher is imported with USERPROFILE and LOCALAPPDATA
pointed at a temporary folder and every test writes config.json into its own temporary directory. Nothing
here starts the daemon, opens the named pipe or touches hardware.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

_TMP = tempfile.TemporaryDirectory(prefix="gme-cfgpatch-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gme_config_patch as cp  # noqa: E402
    import gaming_mode_watcher as w  # noqa: E402
    import gme_agent_server as agent  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v


def tearDownModule():
    _TMP.cleanup()


def _write(path, doc):
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class DiffApplyTests(unittest.TestCase):
    def test_diff_reports_only_changed_leaves(self):
        before = {"enabled": True, "actions": {"stop_chrome": True, "power_mode": "extreme"}, "profiles": {"a": {"x": 1}}}
        after = {"enabled": True, "actions": {"stop_chrome": False, "power_mode": "extreme"}, "profiles": {"a": {"x": 1}}}
        self.assertEqual(cp.diff(before, after), [("set", ("actions", "stop_chrome"), False)])

    def test_diff_distinguishes_bool_and_int_and_handles_add_remove(self):
        before = {"t": {"v": 1}, "profiles": {"old": {"k": 1}}}
        after = {"t": {"v": True}, "profiles": {"new": {"k": 2}}}
        ops = cp.diff(before, after)
        self.assertIn(("set", ("t", "v"), True), ops)
        self.assertIn(("set", ("profiles", "new"), {"k": 2}), ops)
        self.assertIn(("del", ("profiles", "old"), None), ops)

    def test_apply_creates_parents_setdefault_and_delete(self):
        doc = {"profiles": {"keep": {"label": "manual"}}}
        cp.apply(doc, [
            ("set", ("agent", "agent_allow_oc"), False),
            ("setdefault", ("profiles", "keep"), {"label": "auto"}),
            ("setdefault", ("profiles", "fresh"), {"label": "auto"}),
            ("del", ("profiles", "missing"), None),
            ("del", ("nothing", "here"), None),
        ])
        self.assertEqual(doc, {
            "profiles": {"keep": {"label": "manual"}, "fresh": {"label": "auto"}},
            "agent": {"agent_allow_oc": False},
        })


class PatchFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP.name))
        self.path = self.dir / "config.json"

    def test_patch_keeps_changes_written_by_others(self):
        _write(self.path, {"agent": {"agent_mcp_enabled": False}, "profiles": {"steam:1": {"label": "auto"}},
                           "unknown_future_key": [1, 2]})
        doc = cp.patch_file(self.path, [("set", ("actions", "stop_chrome"), False)])
        on_disk = _read(self.path)
        self.assertEqual(doc, on_disk)
        self.assertFalse(on_disk["agent"]["agent_mcp_enabled"])
        self.assertIn("steam:1", on_disk["profiles"])
        self.assertEqual(on_disk["unknown_future_key"], [1, 2])
        self.assertFalse(on_disk["actions"]["stop_chrome"])

    def test_unreadable_file_is_never_overwritten(self):
        self.path.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(cp.ConfigUnreadableError):
            cp.patch_file(self.path, [("set", ("enabled", ), False)], seed=lambda: {"enabled": True})
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ not json")

    def test_missing_file_is_seeded(self):
        cp.patch_file(self.path, [("set", ("enabled",), False)], seed=lambda: {"enabled": True, "mode": "x"})
        self.assertEqual(_read(self.path), {"enabled": False, "mode": "x"})

    def test_no_ops_does_not_write(self):
        _write(self.path, {"enabled": True})
        before = self.path.stat().st_mtime_ns
        cp.patch_file(self.path, [])
        self.assertEqual(self.path.stat().st_mtime_ns, before)


class _ConfigFileTestBase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP.name))
        self.path = self.dir / "config.json"
        for p in (mock.patch.object(w, "CONFIG_FILE", self.path), mock.patch.object(w, "CONFIG_DIR", self.dir),
                  mock.patch.dict(os.environ, {"GME_CONFIG_DIR": str(self.dir)})):
            p.start()
            self.addCleanup(p.stop)

    def make_engine(self, cfg):
        eng = w.GamingModeEngine.__new__(w.GamingModeEngine)
        eng.lock = threading.RLock()
        eng.cfg = cfg
        return eng


class EngineWriteTests(_ConfigFileTestBase):
    def test_layer3_keeps_unreloaded_hand_edit(self):
        # The daemon loaded the config before the user hand-edited agent_allow_oc (without a reload).
        _write(self.path, {"agent": {"agent_allow_oc": False}, "profiles": {}})
        eng = self.make_engine(w.load_config())
        hand = _read(self.path)
        hand["agent"]["agent_allow_oc"] = True
        _write(self.path, hand)

        report = self.dir / "session.json"
        _write(report, {"profile_key": "steam:42"})
        new_prof = {"name": "Game", "auto_classified": True, "auto_layer": 3, "multitask_mode": True}
        with mock.patch.object(w.auto_clf, "evaluate_session_telemetry", return_value={"profile": new_prof, "changed": False, "game_name": "Game",
                                             "new_archetype": "light", "reason": "test"}):
            eng._run_layer3_telemetry_refine(str(report))

        on_disk = _read(self.path)
        self.assertTrue(on_disk["agent"]["agent_allow_oc"], "hand edit was reverted by the Layer 3 save")
        self.assertEqual(on_disk["profiles"]["steam:42"], new_prof)
        self.assertTrue(eng.cfg["agent"]["agent_allow_oc"])

    def test_unreadable_config_is_left_alone(self):
        self.path.write_text("{ broken", encoding="utf-8")
        eng = self.make_engine(w.load_config())
        ok = eng.persist_config_changes([("setdefault", ("profiles", "exe:a.exe"), {"label": "auto"})])
        self.assertFalse(ok)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ broken")
        self.assertIn("exe:a.exe", eng.cfg["profiles"])

    def test_day1_setdefault_does_not_replace_a_profile_saved_meanwhile(self):
        _write(self.path, {"profiles": {}})
        eng = self.make_engine(w.load_config())
        manual = {"label": "Custom", "auto_classified": False}
        _write(self.path, {"profiles": {"exe:a.exe": manual}})
        eng.persist_config_changes([("setdefault", ("profiles", "exe:a.exe"), {"label": "auto", "auto_classified": True})])
        self.assertEqual(_read(self.path)["profiles"]["exe:a.exe"], manual)
        self.assertEqual(eng.cfg["profiles"]["exe:a.exe"], manual)


class AgentControllerWriteTests(_ConfigFileTestBase):
    def test_embedded_save_keeps_concurrent_classifier_write(self):
        _write(self.path, {"profiles": {}, "agent": {"agent_allow_oc": False}})
        eng = self.make_engine(w.load_config())
        ctrl = agent.GmeAgentController(engine=eng)
        with mock.patch.object(ctrl, "_emit_status_event"):
            cfg = ctrl._load_cfg()
            cfg["profiles"]["steam:1"] = {"label": "Bypass", "skip_lockdown": True}
            # The classifier persists another profile between the agent's load and save.
            eng.persist_config_changes([("set", ("profiles", "steam:2"), {"label": "auto"})])
            self.assertTrue(ctrl._save_cfg(cfg, reload_watcher=False))

        on_disk = _read(self.path)
        self.assertEqual(set(on_disk["profiles"]), {"steam:1", "steam:2"})
        self.assertEqual(set(eng.cfg["profiles"]), {"steam:1", "steam:2"})

    def test_config_reads_do_not_take_the_engine_lock(self):
        # Every HTTP request's security check reads the agent settings; a lockdown holding the engine
        # lock must not stall it (PERF-9 / SEC-15).
        _write(self.path, {"agent": {"agent_mcp_enabled": True}})
        eng = self.make_engine(w.load_config())
        ctrl = agent.GmeAgentController(engine=eng)
        out = []
        with eng.lock:
            t = threading.Thread(target=lambda: out.extend([ctrl._agent_cfg(), ctrl._load_cfg()]))
            t.start()
            t.join(2.0)
            self.assertFalse(t.is_alive(), "config read waited for the engine lock")
        self.assertTrue(out[0]["agent_mcp_enabled"])
        self.assertIs(out[1].baseline, eng.cfg)
        out[1]["enabled"] = False
        self.assertTrue(eng.cfg["enabled"], "the tool's copy is not the engine's config")

    def test_standalone_reload_is_verified_and_retried(self):
        # COR-17: a busy pipe used to drop the reload, leaving the daemon on the old config.
        replies = iter([None, {"ok": True}])
        with mock.patch.object(agent, "send_named_pipe_command", side_effect=lambda *a, **k: next(replies)) as send, \
                mock.patch.object(agent, "_daemon_pipe_present", return_value=True), \
                mock.patch.object(agent.time, "sleep"):
            self.assertTrue(agent.GmeAgentController._reload_watcher())
        self.assertEqual(send.call_count, 2)

    def test_standalone_reload_without_a_daemon_gives_up_at_once(self):
        with mock.patch.object(agent, "send_named_pipe_command", return_value=None) as send, \
                mock.patch.object(agent, "_daemon_pipe_present", return_value=False):
            self.assertFalse(agent.GmeAgentController._reload_watcher())
        self.assertEqual(send.call_count, 1)

    def test_standalone_save_keeps_kill_switch_set_elsewhere(self):
        _write(self.path, {"profiles": {"steam:1": {"label": "x"}}, "agent": {"agent_mcp_enabled": True}})
        ctrl = agent.GmeAgentController(engine=None)
        with mock.patch.object(ctrl, "_emit_status_event"), \
                mock.patch.object(agent, "send_named_pipe_command", return_value=None):
            cfg = ctrl._load_cfg()
            del cfg["profiles"]["steam:1"]
            killed = _read(self.path)
            killed["agent"]["agent_mcp_enabled"] = False
            _write(self.path, killed)
            self.assertTrue(ctrl._save_cfg(cfg, reload_watcher=False))

        on_disk = _read(self.path)
        self.assertFalse(on_disk["agent"]["agent_mcp_enabled"], "the kill switch was silently re-enabled")
        self.assertEqual(on_disk["profiles"], {})


if __name__ == "__main__":
    unittest.main()
