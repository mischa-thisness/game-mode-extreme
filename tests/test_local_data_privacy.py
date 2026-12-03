"""Status / dry-run return names, not identifiers; session retention and clear-history (SEC-11).

Same isolation as test_engine: the watcher is imported with USERPROFILE / LOCALAPPDATA in a temp folder and
every machine call goes to tests/gme_fakes.RecordingEffects.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_TMP = tempfile.TemporaryDirectory(prefix="gme-privacy-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_auto_classifier as auto_clf  # noqa: E402
    import gaming_mode_watcher as w  # noqa: E402
    import gaming_telemetry_hw as hw  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

from gme_fakes import RecordingEffects  # noqa: E402


def tearDownModule():
    _TMP.cleanup()


EXIT_NODE = "exit-node-placeholder"
DEVICE_PATH = r"\\?\DISPLAY#ABC1234#5&placeholder&0&UID1#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}"
EXTERNAL = {"name": "External", "gdi": r"\\.\DISPLAY1", "hz": 240, "is_internal": False, "is_virtual": False,
            "is_external": True, "path": DEVICE_PATH}
INTERNAL = {"name": "Built-in", "gdi": r"\\.\DISPLAY2", "hz": 240, "is_internal": True, "is_virtual": False,
            "is_external": False, "path": DEVICE_PATH + "2"}
AUDIO = {
    "ok": True,
    "target_output": {"id": "{0.0.0.00000000}.{out-placeholder}", "name": "Headphones"},
    "target_input": {"id": "{0.0.1.00000000}.{in-placeholder}", "name": "Headset Mic"},
    "default_render": {"role0": {"id": "{0.0.0.00000000}.{spk-placeholder}", "name": "Speakers"}},
    "default_capture": {"role0": {"id": "{0.0.1.00000000}.{mic-placeholder}", "name": "Array Mic"}},
    "RenderRole0Id": "{0.0.0.00000000}.{spk-placeholder}",
}


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_TMP.name))
        self.fx = RecordingEffects(hw)
        self.fx.config = w._merge_with_defaults({
            "auto_classify": {"enabled": False},
            "actions": {"pause_tailscale_exit_node": True},
        })
        self.fx.add_procs("game.exe")
        self.fx.displays = [EXTERNAL, INTERNAL]
        self.fx.audio = dict(AUDIO)
        self.fx.exit_node = EXIT_NODE
        ts = self.tmp / "tailscale.exe"
        ts.write_text("", encoding="utf-8")
        patches = [
            mock.patch.object(w, "STATE_FILE", self.tmp / "state.json"),
            mock.patch.object(w, "CONFIG_FILE", self.tmp / "config.json"),
            mock.patch.object(w, "TS_EXE", str(ts)),
            mock.patch.object(w, "log", lambda msg: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.eng = w.GamingModeEngine(effects=self.fx)


class StatusAndDryRunTests(_Base):
    def test_status_snapshot_has_names_and_flags_only(self):
        self.eng._enter_lockdown(["exe:game.exe"], source="manual", force_full_lockdown=True)
        self.assertEqual(self.eng.state["snapshot"]["exit_node"], EXIT_NODE)  # still kept for the restore
        res = self.eng.handle_command("status")
        text = json.dumps(res)
        self.assertNotIn(EXIT_NODE, text)
        self.assertNotIn("placeholder}", text)
        snap = res["snapshot"]
        self.assertTrue(snap["exit_node_paused"])
        for key in ("exit_node", "prior_audio", "prior_display_ccd", "prior_ec_limits", "ecore_pinned_pids"):
            self.assertNotIn(key, snap)
        self.assertIn("game_name", snap)
        self.assertTrue(any(k.endswith("_stopped") for k in snap))

    def test_status_unrestored_drops_snapshot_identifiers(self):
        self.eng.state["unrestored"] = {"at": "t", "reason": "r", "failed_steps": ["vpn"],
                                        "snapshot": {"exit_node": EXIT_NODE, "prior_audio": {"x": 1}}}
        self.eng._save_state()
        res = self.eng.handle_command("status")
        self.assertEqual(res["unrestored"]["failed_steps"], ["vpn"])
        self.assertNotIn(EXIT_NODE, json.dumps(res))
        self.assertTrue(res["unrestored"]["snapshot"]["exit_node_paused"])

    def test_dry_run_has_no_device_paths_endpoint_ids_or_exit_node(self):
        res = self.eng.handle_command("dry-run")
        text = json.dumps(res)
        self.assertNotIn("DISPLAY#", text)
        self.assertNotIn("placeholder}", text)
        self.assertNotIn(EXIT_NODE, text)
        self.assertEqual([d["name"] for d in res["displays"]], ["External", "Built-in"])
        self.assertTrue(res["audio_info"]["target_output"]["has_id"])
        self.assertEqual(res["audio_info"]["target_output"]["name"], "Headphones")
        self.assertNotIn("RenderRole0Id", res["audio_info"])
        self.assertTrue(any("Tailscale exit node" in s for s in res["would_stop_on_lockdown"]))


class ClearHistoryTests(_Base):
    def test_clear_history_removes_sessions_caches_and_brief(self):
        brief = self.tmp / "latest_ai_brief.md"
        brief.write_text("brief", encoding="utf-8")
        meta = self.tmp / "steam_meta_cache.json"
        meta.write_text("{}", encoding="utf-8")
        fpc = self.tmp / "fingerprint_cache.json"
        fpc.write_text("{}", encoding="utf-8")
        self.fx.hw.results["clear_saved_sessions"] = 3
        with mock.patch.object(w, "AI_BRIEF_FILE", brief), \
                mock.patch.object(auto_clf, "STEAM_META_CACHE_FILE", meta), \
                mock.patch.object(auto_clf, "FINGERPRINT_CACHE_FILE", fpc):
            res = self.eng.handle_command("clear-history")
        self.assertTrue(res["ok"])
        self.assertEqual(res["sessions_removed"], 3)
        self.assertTrue(res["brief_removed"])
        self.assertEqual(sorted(res["caches_removed"]), ["fingerprint_cache.json", "steam_meta_cache.json"])
        self.assertFalse(brief.exists() or meta.exists() or fpc.exists())
        kw = next(c[2] for c in self.fx.calls if c[0] == "hw.clear_saved_sessions")
        self.assertEqual(kw, {"include_live_checkpoint": True})

    def test_clear_history_keeps_a_live_recording(self):
        self.eng.recorder.get_live_report = lambda: {"is_live": True}
        with mock.patch.object(w, "AI_BRIEF_FILE", self.tmp / "none.md"), \
                mock.patch.object(auto_clf, "STEAM_META_CACHE_FILE", self.tmp / "m.json"), \
                mock.patch.object(auto_clf, "FINGERPRINT_CACHE_FILE", self.tmp / "f.json"):
            res = self.eng.handle_command("clear-history")
        self.assertTrue(res["live_session_kept"])
        kw = next(c[2] for c in self.fx.calls if c[0] == "hw.clear_saved_sessions")
        self.assertEqual(kw, {"include_live_checkpoint": False})

    def test_clear_history_is_not_a_read_only_command(self):
        self.assertNotIn("clear-history", w.READ_ONLY_COMMANDS)


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP.name)) / "sessions"
        self.dir.mkdir()
        self.live = self.dir.parent / "active_live_session.json"
        for p in (mock.patch.object(hw, "SESSIONS_DIR", self.dir), mock.patch.object(hw, "LIVE_CHECKPOINT_FILE", self.live)):
            p.start()
            self.addCleanup(p.stop)
        now = time.time()
        self.files = []
        for i in range(10):
            f = self.dir / f"s{i}.json"
            f.write_text("{}", encoding="utf-8")
            age_days = i * 10  # s0 newest ... s9 is 90 days old
            os.utime(f, (now - age_days * 86400, now - age_days * 86400))
            self.files.append(f)

    def remaining(self):
        return sorted(p.name for p in self.dir.glob("*.json"))

    def test_count_limit_alone_keeps_the_newest(self):
        self.assertEqual(hw.prune_saved_sessions(max_saved=7), 3)
        self.assertEqual(self.remaining(), [f"s{i}.json" for i in range(7)])

    def test_count_floor_is_five(self):
        hw.prune_saved_sessions(max_saved=1)
        self.assertEqual(len(self.remaining()), hw.MIN_SAVED_SESSIONS)

    def test_age_limit_applies_to_every_report(self):
        hw.prune_saved_sessions(max_saved=40, retention_days=25)
        self.assertEqual(self.remaining(), ["s0.json", "s1.json", "s2.json"])

    def test_zero_retention_days_means_no_age_limit(self):
        self.assertEqual(hw.prune_saved_sessions(max_saved=40, retention_days=0), 0)
        self.assertEqual(len(self.remaining()), 10)

    def test_clear_saved_sessions(self):
        self.live.write_text("{}", encoding="utf-8")
        self.assertEqual(hw.clear_saved_sessions(include_live_checkpoint=False), 10)
        self.assertTrue(self.live.exists())
        self.assertEqual(hw.clear_saved_sessions(), 1)
        self.assertFalse(self.live.exists())


if __name__ == "__main__":
    unittest.main()
