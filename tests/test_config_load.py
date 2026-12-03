"""Loading config.json in the daemon (COR-2 / COR-27).

A file that cannot be parsed is never replaced, a byte-exact copy is kept, the error is reported through
`status`, and a reload keeps the config in use. Values of the wrong type fall back to their defaults and
the numbers the engine uses directly are kept inside safe ranges, so a hand edit cannot crash or spin the
main loop. Stdlib unittest only; the config lives in a temporary folder and the engine runs on the fake
Effects.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_TMP = tempfile.TemporaryDirectory(prefix="gme-config-load-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_mode_watcher as w  # noqa: E402
    import gaming_telemetry_hw as hw  # noqa: E402
    import gme_agent_server as agent  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

from gme_fakes import RecordingEffects  # noqa: E402


def tearDownModule():
    _TMP.cleanup()


class _Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP.name))
        self.path = self.dir / "config.json"
        self.logs = []
        for p in (mock.patch.object(w, "CONFIG_FILE", self.path), mock.patch.object(w, "CONFIG_DIR", self.dir),
                  mock.patch.object(w, "STATE_FILE", self.dir / "state.json"),
                  mock.patch.object(w, "log", lambda msg: self.logs.append(msg))):
            p.start()
            self.addCleanup(p.stop)

    def make_engine(self, config, report=None):
        fx = RecordingEffects(hw)
        fx.config = config
        if report is not None:
            fx.config_report = report
        return fx, w.GamingModeEngine(effects=fx)

    def write(self, obj):
        self.path.write_text(json.dumps(obj), encoding="utf-8")


class UnreadableConfigTests(_Base):
    def test_parse_error_keeps_the_file_and_a_copy_and_reports_it(self):
        broken = b'{"profiles": {"steam:1": {"name": "Mine"}},}'  # trailing comma
        self.path.write_bytes(broken)
        cfg = w.load_config()
        self.assertEqual(cfg["profiles"], {})
        self.assertEqual(self.path.read_bytes(), broken, "the unreadable file was changed")
        report = w.config_load_report()
        self.assertIn("cannot be read", report["error"])
        backup = Path(report["backup"])
        self.assertTrue(backup.name.startswith("config.json.corrupt-"))
        self.assertEqual(backup.read_bytes(), broken)
        # Loading the same broken file again does not pile up copies.
        w.load_config()
        self.assertEqual(len(list(self.dir.glob("config.json.corrupt-*"))), 1)

    def test_writers_refuse_while_the_file_is_unreadable(self):
        self.path.write_text("{ broken", encoding="utf-8")
        w.load_config()
        self.assertIsNone(w.patch_config_file([("set", ("enabled",), False)]))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ broken")

    def test_non_object_document_is_an_error(self):
        self.path.write_text("[1, 2]", encoding="utf-8")
        w.load_config()
        self.assertIn("JSON object", w.config_load_report()["error"])

    def test_a_good_load_clears_the_error(self):
        self.path.write_text("{ broken", encoding="utf-8")
        w.load_config()
        self.write({"enabled": False})
        self.assertFalse(w.load_config()["enabled"])
        self.assertIsNone(w.config_load_report()["error"])


class EngineReportTests(_Base):
    def test_reload_keeps_the_config_in_use_when_the_file_breaks(self):
        good = w._merge_with_defaults({"enabled": False, "auto_classify": {"enabled": False},
                                       "profiles": {"steam:1": {"name": "Mine"}}})
        fx, eng = self.make_engine(good)
        fx.config = w._default_config()
        fx.config_report = {"error": "config.json cannot be read: test", "rejected": [], "backup": ""}
        res = eng.reload_config()
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "config_unreadable")
        self.assertIn("steam:1", eng.cfg["profiles"], "reload fell back to the defaults")
        self.assertFalse(eng.cfg["enabled"])

    def test_status_shows_the_config_error_and_warnings(self):
        cfg = w._merge_with_defaults({"auto_classify": {"enabled": False}})
        _fx, eng = self.make_engine(cfg, {"error": "config.json cannot be read: test",
                                          "rejected": ["poll_interval_sec: outside 0.5..30.0; using 0.5"],
                                          "backup": ""})
        st = eng.handle_command("status")
        self.assertEqual(st["config_error"], "config.json cannot be read: test")
        self.assertEqual(st["config_warnings"], ["poll_interval_sec: outside 0.5..30.0; using 0.5"])

    def test_status_is_clean_for_a_good_config(self):
        _fx, eng = self.make_engine(w._merge_with_defaults({"auto_classify": {"enabled": False}}))
        st = eng.handle_command("status")
        self.assertEqual(st["config_error"], "")
        self.assertEqual(st["config_warnings"], [])


class AgentStatusTests(_Base):
    def test_offline_status_reports_an_unreadable_config(self):
        self.path.write_text("{ broken", encoding="utf-8")
        with mock.patch.dict(os.environ, {"GME_CONFIG_DIR": str(self.dir)}),                 mock.patch.object(agent, "send_named_pipe_command", return_value=None):
            self.assertIn("cannot be read", agent.config_file_problem())
            ok, out = agent.GmeAgentController(engine=None).tool_status({})
        self.assertTrue(ok)
        self.assertIn("cannot be read", out["config_error"])

    def test_embedded_status_passes_the_daemon_report_through(self):
        _fx, eng = self.make_engine(w._merge_with_defaults({"auto_classify": {"enabled": False}}),
                                    {"error": "config.json cannot be read: test",
                                     "rejected": ["enabled: expected true or false; using the default"],
                                     "backup": ""})
        ok, out = agent.GmeAgentController(engine=eng).tool_status({})
        self.assertTrue(ok)
        self.assertEqual(out["config_error"], "config.json cannot be read: test")
        self.assertEqual(out["config_warnings"], ["enabled: expected true or false; using the default"])


class ValidationTests(_Base):
    def load(self, raw):
        self.write(raw)
        cfg = w.load_config()
        return cfg, w.config_load_report()["rejected"]

    def test_poll_interval_is_clamped(self):
        for raw, expected in ((0, 0.5), (-1, 0.5), (1000, 30.0), (3, 3.0)):
            cfg, notes = self.load({"poll_interval_sec": raw})
            self.assertEqual(cfg["poll_interval_sec"], expected)
            self.assertIsInstance(cfg["poll_interval_sec"], float)
            self.assertEqual(bool(notes), raw != 3)

    def test_wrong_types_fall_back_to_defaults(self):
        cfg, notes = self.load({
            "poll_interval_sec": "fast",
            "game_exit_debounce_sec": True,
            "enabled": "yes",
            "actions": "none",
            "tuning": {"gpu_core_offset_mhz": "a lot", "fan_full_speed": 1},
            "telemetry": {"sample_interval_sec": None},
            "game_path_roots": "d:\\games\\",
            "extra_game_exes": ["ok.exe", 5],
        })
        d = w._default_config()
        self.assertEqual(cfg["poll_interval_sec"], d["poll_interval_sec"])
        self.assertEqual(cfg["game_exit_debounce_sec"], d["game_exit_debounce_sec"])
        self.assertIs(cfg["enabled"], True)
        self.assertEqual(cfg["actions"], d["actions"])
        self.assertEqual(cfg["tuning"]["gpu_core_offset_mhz"], 0)
        self.assertIs(cfg["tuning"]["fan_full_speed"], False)
        self.assertEqual(cfg["telemetry"]["sample_interval_sec"], 1.0)
        self.assertEqual(cfg["game_path_roots"], d["game_path_roots"])
        self.assertEqual(cfg["extra_game_exes"], ["ok.exe"])
        self.assertGreaterEqual(len(notes), 8)
        self.assertTrue(all("a lot" not in n and "fast" not in n for n in notes), "notes must not echo values")

    def test_numbers_given_as_text_are_converted(self):
        cfg, notes = self.load({"game_start_confirm_sec": "3", "tuning": {"cpu_pl2_watts": "120"},
                                "ignore_steam_appids": ["10", 20, "x"]})
        self.assertEqual(cfg["game_start_confirm_sec"], 3.0)
        self.assertEqual(cfg["tuning"]["cpu_pl2_watts"], 120)
        self.assertEqual(cfg["ignore_steam_appids"], [10, 20])
        self.assertTrue(notes)

    def test_profiles_are_checked_but_overrides_stay_optional(self):
        cfg, notes = self.load({"profiles": {
            "steam:1": "bad",
            "steam:2": {"name": "G", "actions": [], "tuning": {"gpu_core_offset_mhz": "x", "cpu_pl2_watts": None,
                                                                 "fan_full_speed": True}},
        }})
        self.assertNotIn("steam:1", cfg["profiles"])
        prof = cfg["profiles"]["steam:2"]
        self.assertNotIn("actions", prof)
        self.assertEqual(prof["tuning"], {"fan_full_speed": True})
        self.assertEqual(len(notes), 3)

    def test_validation_never_rewrites_the_file(self):
        raw = {"poll_interval_sec": 0, "tuning": {"gpu_core_offset_mhz": "x"}}
        self.write(raw)
        w.load_config()
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), raw)

    def test_valid_config_has_no_notes(self):
        cfg, notes = self.load(w._default_config())
        self.assertEqual(notes, [])
        self.assertEqual(cfg, w._default_config())


if __name__ == "__main__":
    unittest.main()
