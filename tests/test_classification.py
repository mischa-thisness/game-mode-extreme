"""Profile tier resolution, the auto-classifier rule table and Layer 3 telemetry thresholds (ENG-1).

Stdlib unittest only (also collected by pytest). Modules are imported with USERPROFILE pointed at a temporary
folder; the installed-games catalog, the disk fingerprint and the Steam metadata cache are replaced by
canned values, so nothing reads the real disk or network.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

_TMP = tempfile.TemporaryDirectory(prefix="gme-classify-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_auto_classifier as clf  # noqa: E402
    import gaming_telemetry_hw as hw  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v


def tearDownModule():
    _TMP.cleanup()


CATALOG = [
    {"key": "steam:100", "name": "Steam Heavy", "appid": 100, "install_path": r"c:\games\steamapps\common\heavy",
     "install_dir": "heavy", "size_bytes": 0},
    {"key": "steam:200", "name": "Steam Cards", "appid": 200, "install_path": r"c:\games\steamapps\common\cards",
     "install_dir": "cards", "size_bytes": 0},
]

BASE_CFG = {
    "auto_classify": {"enabled": False},
    "actions": {"power_mode": "extreme", "stop_chrome": True},
    "tuning": {"gpu_oc_enabled": False, "purge_standby_ram": True},
}


def _cfg(**profiles):
    cfg = {k: (dict(v) if isinstance(v, dict) else v) for k, v in BASE_CFG.items()}
    cfg["profiles"] = profiles
    return cfg


class ResolveTierTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(hw, "discover_installed_games", lambda use_cache=True: [dict(g) for g in CATALOG])
        p.start()
        self.addCleanup(p.stop)

    def resolve(self, games, cfg, paths=None):
        return hw.resolve_game_identity_and_profile(games, cfg, game_paths=paths, allow_auto_classify=False)

    def test_no_games_is_a_manual_full_lockdown_on_global_defaults(self):
        r = self.resolve([], _cfg())
        self.assertEqual((r["game_name"], r["tier"], r["matched_profile_name"]), ("Manual Lockdown", 2, "Global Defaults"))

    def test_tier_precedence_table(self):
        light = {"name": "Light", "multitask_mode": True}
        skip = {"name": "Skip", "skip_lockdown": True}
        cases = [
            # (active games, profiles, expected tier, expected game, has_lockdown, has_multitask, bypassed)
            (["exe:a.exe"], {}, 2, "a", True, False, []),
            (["exe:light.exe"], {"exe:light.exe": light}, 1, "Light", False, True, []),
            (["exe:skip.exe"], {"exe:skip.exe": skip}, 0, "Skip", False, False, ["Skip"]),
            (["exe:skip.exe", "exe:light.exe"], {"exe:skip.exe": skip, "exe:light.exe": light}, 1, "Light", False, True, ["Skip"]),
            (["exe:light.exe", "exe:a.exe"], {"exe:light.exe": light}, 2, "a", True, True, []),
            (["exe:skip.exe", "exe:a.exe"], {"exe:skip.exe": skip}, 2, "a", True, False, ["Skip"]),
        ]
        for games, profiles, tier, name, has_ld, has_mt, bypassed in cases:
            with self.subTest(games=games):
                r = self.resolve(games, _cfg(**profiles))
                self.assertEqual(r["tier"], tier)
                self.assertEqual(r["game_name"], name)
                self.assertEqual(r["has_lockdown_game"], has_ld)
                self.assertEqual(r["has_multitask_game"], has_mt)
                self.assertEqual(r["bypassed_games"], bypassed)
                self.assertEqual(r["multitask_mode"], tier == 1)
                self.assertEqual(r["skip_lockdown"], tier == 0)

    def test_steam_appid_resolves_to_the_catalog_name_and_key(self):
        r = self.resolve(["steam:appid:100"], _cfg())
        self.assertEqual((r["profile_key"], r["game_name"], r["appid"]), ("steam:100", "Steam Heavy", 100))
        r = self.resolve(["steam:appid:999"], _cfg())
        self.assertEqual((r["profile_key"], r["game_name"]), ("steam:999", "Steam App 999"))

    def test_exe_path_maps_back_to_its_catalog_game(self):
        paths = {"cards.exe": r"c:\games\steamapps\common\cards\bin\cards.exe"}
        r = self.resolve(["path:cards.exe"], _cfg(**{"steam:200": {"name": "Cards", "multitask_mode": True}}), paths)
        self.assertEqual((r["profile_key"], r["tier"]), ("steam:200", 1))

    def test_unmatched_path_does_not_override_a_resolved_steam_game(self):
        r = self.resolve(["steam:appid:200", "path:launcher.exe"],
                         _cfg(**{"steam:200": {"name": "Cards", "multitask_mode": True}}),
                         {"launcher.exe": r"c:\elsewhere\launcher.exe"})
        self.assertEqual([c["profile_key"] for c in r["all_candidates"]], ["steam:200"])

    def test_dir_profile_key_matches_the_exe_name(self):
        r = self.resolve(["exe:mygame-win64.exe"], _cfg(**{"dir:mygame": {"name": "My Game", "multitask_mode": True}}))
        self.assertEqual((r["profile_key"], r["tier"]), ("dir:mygame", 1))

    def test_disabled_profile_falls_back_to_global_defaults(self):
        r = self.resolve(["exe:skip.exe"], _cfg(**{"exe:skip.exe": {"skip_lockdown": True, "enabled": False}}))
        self.assertEqual((r["tier"], r["matched_profile_name"]), (2, "Global Defaults"))

    def test_profile_overrides_merge_onto_the_right_base(self):
        prof = {"name": "Tuned", "label": "My Label", "actions": {"stop_chrome": False, "power_mode": None},
                "tuning": {"gpu_oc_enabled": True}}
        r = self.resolve(["exe:t.exe"], _cfg(**{"exe:t.exe": prof}))
        self.assertEqual(r["matched_profile_name"], "My Label")
        self.assertFalse(r["actions"]["stop_chrome"])
        self.assertEqual(r["actions"]["power_mode"], "extreme", "None values do not override")
        self.assertTrue(r["tuning"]["gpu_oc_enabled"])
        light = self.resolve(["exe:l.exe"], _cfg(**{"exe:l.exe": {"multitask_mode": True}}))
        self.assertEqual(light["tuning"], hw.LIGHT_MULTITASK_TUNING, "multitask starts from the light base")

    def test_auto_classify_only_when_allowed_and_enabled(self):
        cfg = _cfg()
        cfg["auto_classify"] = {"enabled": True}
        fake = {"profile": {"name": "x", "multitask_mode": True, "auto_classified": True},
                "archetype": "light_multitask", "reason": "r", "layer": 1}
        with mock.patch.object(clf, "classify_game", return_value=fake) as classify:
            r = hw.resolve_game_identity_and_profile(["exe:new.exe"], cfg, allow_auto_classify=False)
            classify.assert_not_called()
            self.assertIsNone(r["auto_generated_profile"])
            r = hw.resolve_game_identity_and_profile(["exe:new.exe"], cfg)
            classify.assert_called_once()
            self.assertEqual(r["tier"], 1)
            self.assertEqual(r["auto_generated_profile"]["profile_key"], "exe:new.exe")


def _fp(size_gb=0.0, heavy=(), light=(), ds=False):
    return {"size_gb": size_gb, "heavy_markers": list(heavy), "light_engines": list(light), "has_directstorage": ds}


def _meta(gpu="unknown", genres=(), ok=True):
    return {"ok": ok, "min_gpu_tier": gpu, "min_ram_gb": 8, "genres": list(genres), "categories": []}


class ClassifyGameRuleTests(unittest.TestCase):
    def classify(self, fp, meta=None, cfg=None):
        with mock.patch.object(clf, "fingerprint_game_on_disk", return_value=fp), \
             mock.patch.object(clf, "get_cached_steam_meta", return_value=None):
            return clf.classify_game({"key": "exe:g.exe", "name": "G", "appid": 0}, cfg or {}, steam_meta=meta)

    def test_rule_table(self):
        cases = [
            # (fingerprint, steam meta, cfg, archetype, layer, confidence)
            (_fp(12.0), None, None, "full_lockdown", 1, "high"),
            (_fp(12.0), _meta("high"), None, "full_lockdown", 2, "high"),
            (_fp(2.0, heavy=["Unreal"]), None, None, "full_lockdown", 1, "high"),
            (_fp(2.0, heavy=["Vulkan"]), None, None, "light_multitask", 1, "high"),
            (_fp(2.0, ds=True), None, None, "full_lockdown", 1, "high"),
            (_fp(1.0, ds=True), None, None, "light_multitask", 1, "high"),
            (_fp(2.0, light=["Unity"]), None, None, "light_multitask", 1, "high"),
            (_fp(2.0), _meta("high"), None, "full_lockdown", 2, "medium"),
            (_fp(2.0), _meta("integrated"), None, "light_multitask", 2, "high"),
            (_fp(6.0), None, None, "light_multitask", 1, "safe_default"),
            (_fp(6.0), _meta("mid"), None, "full_lockdown", 2, "medium"),
            (_fp(6.0), _meta("low", genres=["Action RPG"]), None, "full_lockdown", 2, "medium"),
            (_fp(6.0), _meta("low", genres=["Card Game"]), None, "light_multitask", 2, "medium"),
            (_fp(6.0), _meta("mid", ok=False), None, "light_multitask", 1, "safe_default"),
            (_fp(0.0), None, None, "light_multitask", 1, "safe_default"),
            (_fp(6.0), None, {"auto_classify": {"heavy_min_gb": 5.0}}, "full_lockdown", 1, "high"),
            (_fp(3.0), None, {"auto_classify": {"light_max_gb": 2.0}}, "light_multitask", 1, "safe_default"),
        ]
        for fp, meta, cfg, arch, layer, conf in cases:
            with self.subTest(fp=fp, meta=meta, cfg=cfg):
                r = self.classify(fp, meta, cfg)
                self.assertEqual((r["archetype"], r["layer"], r["confidence"]), (arch, layer, conf))
                self.assertEqual(r["multitask_mode"], arch == "light_multitask")
                self.assertEqual(r["profile"]["multitask_mode"], arch == "light_multitask")
                self.assertTrue(r["profile"]["auto_classified"])


class EvaluateSessionTelemetryTests(unittest.TestCase):
    def report(self, **summary):
        s = {"duration_sec": 600.0}
        s.update(summary)
        return {"profile_key": "steam:100", "game_name": "Steam Heavy", "summary": s}

    def auto_profile(self, archetype, layer=1, label=""):
        return clf.build_auto_profile("Steam Heavy", archetype, "r", layer, label=label)

    def test_threshold_table(self):
        light_prof = self.auto_profile("light_multitask")
        full_prof = self.auto_profile("full_lockdown")
        cases = [
            # (summary, current profile, expected new archetype or None, changed)
            ({"active_gpu_power_w": 120.0}, light_prof, "full_lockdown", True),
            ({"active_gpu_util_pct": 75.0}, light_prof, "full_lockdown", True),
            ({"peak_vram_gb": 7.0}, light_prof, "full_lockdown", True),
            ({"active_gpu_util_pct": 30.0, "max_p_core_pct": 90.0, "avg_p_core_pct": 40.0}, light_prof, "cpu_sim", True),
            ({"active_gpu_power_w": 30.0, "active_gpu_util_pct": 20.0, "peak_vram_gb": 2.0}, full_prof, "light_multitask", True),
            ({"active_gpu_power_w": 30.0, "active_gpu_util_pct": 20.0, "peak_vram_gb": 2.0}, light_prof, "light_multitask", False),
            ({"active_gpu_power_w": 70.0, "active_gpu_util_pct": 50.0}, light_prof, None, None),
            ({"active_gpu_power_w": 120.0}, None, "full_lockdown", True),
        ]
        for summary, prof, arch, changed in cases:
            with self.subTest(summary=summary):
                ev = clf.evaluate_session_telemetry(self.report(**summary), prof, {})
                if arch is None:
                    self.assertIsNone(ev)
                    continue
                self.assertEqual(ev["new_archetype"], arch)
                self.assertEqual(ev["changed"], changed)
                self.assertEqual(ev["profile"]["auto_layer"], 3)
                if changed:
                    self.assertIn("toast_title", ev)

    def test_nothing_changes_when_guarded(self):
        heavy = {"active_gpu_power_w": 120.0}
        manual = {"name": "Mine", "multitask_mode": True}
        cases = [
            ("manual profile", self.report(**heavy), manual, {}),
            ("short session", self.report(duration_sec=30.0, **{k: v for k, v in heavy.items()}), None, {}),
            ("promotion off", self.report(**heavy), None, {"auto_classify": {"telemetry_auto_promote": False}}),
            ("classifier off", self.report(**heavy), None, {"auto_classify": {"enabled": False}}),
            ("manual lockdown", dict(self.report(**heavy), game_name="Manual Lockdown"), None, {}),
            ("no profile key", dict(self.report(**heavy), profile_key=""), None, {}),
            ("already verified", self.report(**heavy), self.auto_profile("full_lockdown", layer=3), {}),
        ]
        for label, report, prof, cfg in cases:
            with self.subTest(label):
                self.assertIsNone(clf.evaluate_session_telemetry(report, prof, cfg))


if __name__ == "__main__":
    unittest.main()
