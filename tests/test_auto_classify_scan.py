"""Auto-classifier hot paths (PERF-4): persistent fingerprint cache and lock-free background scans.

Stdlib unittest only (also collected by pytest). Modules are imported with USERPROFILE and LOCALAPPDATA
pointed at a temporary folder; config, state and cache files are redirected there, and the game catalog
is a fake. Nothing here starts the daemon, reads a real game library or changes the real system.
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

_TMP = tempfile.TemporaryDirectory(prefix="gme-autoclf-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_auto_classifier as auto_clf  # noqa: E402
    import gaming_mode_watcher as w  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v


def tearDownModule():
    _TMP.cleanup()


class _CacheTestBase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(prefix="gme-fp-")
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp = Path(self._tmpdir.name)
        self.state_dir = self.tmp / "state"
        self.cache_file = self.state_dir / "fingerprint_cache.json"
        for p in (
            mock.patch.object(auto_clf, "STATE_DIR", self.state_dir),
            mock.patch.object(auto_clf, "FINGERPRINT_CACHE_FILE", self.cache_file),
            mock.patch.object(auto_clf, "_fp_cache", None),
            mock.patch.object(auto_clf, "_fp_dirty", False),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.game = self.tmp / "Game"
        self.game.mkdir()
        (self.game / "nvngx_dlss.dll").write_bytes(b"x")
        self.walks = []
        real_walk = auto_clf._fingerprint_walk

        def counting_walk(*a, **kw):
            self.walks.append(a)
            return real_walk(*a, **kw)

        p = mock.patch.object(auto_clf, "_fingerprint_walk", counting_walk)
        p.start()
        self.addCleanup(p.stop)

    def fp(self, **kw):
        args = {"install_path": str(self.game), "size_bytes": 5 * 1024 ** 3, "build_id": "100"}
        args.update(kw)
        return auto_clf.fingerprint_game_on_disk(**args)


class FingerprintCacheTests(_CacheTestBase):

    def test_unchanged_game_is_walked_once(self):
        first = self.fp()
        second = self.fp()
        self.assertEqual(len(self.walks), 1)
        self.assertEqual(first, second)
        self.assertIn("DLSS", second["heavy_markers"])

    def test_cache_survives_restart(self):
        self.fp()
        self.assertTrue(self.cache_file.exists())
        auto_clf._fp_cache = None  # simulate a daemon restart
        self.fp()
        self.assertEqual(len(self.walks), 1)

    def test_build_or_size_change_invalidates(self):
        self.fp()
        self.fp(build_id="101")
        self.fp(build_id="101", size_bytes=6 * 1024 ** 3)
        self.assertEqual(len(self.walks), 3)

    def test_top_level_change_invalidates(self):
        self.fp()
        st = os.stat(self.game)
        (self.game / "sl.dlss_g.dll").write_bytes(b"x")
        os.utime(self.game, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000_000))
        res = self.fp()
        self.assertEqual(len(self.walks), 2)
        self.assertIn("RayTracing", res["heavy_markers"])

    def test_deferred_persist_writes_once_on_flush(self):
        other = self.tmp / "Other"
        other.mkdir()
        self.fp(persist=False)
        self.fp(install_path=str(other), persist=False)
        self.assertFalse(self.cache_file.exists())
        auto_clf.flush_fingerprint_cache()
        entries = json.loads(self.cache_file.read_text(encoding="utf-8"))["entries"]
        self.assertEqual(len(entries), 2)

    def test_missing_folder_is_not_cached(self):
        res = self.fp(install_path=str(self.tmp / "missing"))
        self.assertEqual(res["heavy_markers"], [])
        self.assertEqual(auto_clf._load_fingerprint_cache(), {})

    def test_corrupt_cache_file_is_ignored(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file.write_text("{not json", encoding="utf-8")
        self.assertIn("DLSS", self.fp()["heavy_markers"])
        self.assertEqual(len(self.walks), 1)


def _fake_game(key, name, appid=0):
    return {"key": key, "name": name, "appid": appid, "install_path": "", "size_bytes": 0, "build_id": ""}


class _EngineTestBase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(prefix="gme-scan-")
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp = Path(self._tmpdir.name)
        self.catalog = [_fake_game("steam:1", "Game One", 1), _fake_game("exe:two.exe", "Game Two")]
        self.classified = []
        self.logs = []
        patches = [
            mock.patch.object(w, "CONFIG_FILE", self.tmp / "config.json"),
            mock.patch.object(w, "STATE_FILE", self.tmp / "state.json"),
            mock.patch.object(w, "log", lambda msg: self.logs.append(msg)),
            mock.patch.object(w.hw, "discover_installed_games", lambda use_cache=False: list(self.catalog)),
            mock.patch.object(w.auto_clf, "classify_game", self.fake_classify),
            mock.patch.object(w.auto_clf, "flush_fingerprint_cache", lambda: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        eng = w.GamingModeEngine.__new__(w.GamingModeEngine)
        eng.lock = threading.RLock()
        eng._auto_scan_mutex = threading.Lock()
        eng._auto_scan_state_lock = threading.Lock()
        eng._auto_scan_running = False
        eng._auto_scan_steam_running = False
        eng._auto_scan_seq = 0
        eng._auto_scan_last = None
        eng.cfg = w._merge_with_defaults({"auto_classify": {"fetch_steam_metadata": False}})
        eng.boot_epoch = 1
        eng.boot_id = 7
        eng.manual_suppressed = False
        eng.on_state_change = None
        eng.state = eng._default_state()
        self.eng = eng
        self.lock_free_during_classify = []

    def engine_lock_free(self):
        """True when no thread holds the engine lock (probed from another thread)."""
        out = []

        def probe():
            got = self.eng.lock.acquire(timeout=0.5)
            out.append(got)
            if got:
                self.eng.lock.release()

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        return out[0]

    def fake_classify(self, g, cfg, steam_meta=None, persist_fingerprint=True):
        self.classified.append(g["key"])
        self.lock_free_during_classify.append(self.engine_lock_free())
        prof = auto_clf.build_auto_profile(g["name"], "full_lockdown", "test", 1)
        return {"archetype": "full_lockdown", "multitask_mode": False, "layer": 1, "confidence": "high",
                "reason": "test", "profile": prof, "signals": {}}


class ScanTests(_EngineTestBase):

    def test_classify_runs_outside_engine_lock_and_persists(self):
        res = self.eng.scan_and_auto_classify_catalog(fetch_steam=False)
        self.assertEqual(res["updated_count"], 2)
        self.assertEqual(sorted(self.classified), ["exe:two.exe", "steam:1"])
        self.assertTrue(all(self.lock_free_during_classify))
        on_disk = json.loads((self.tmp / "config.json").read_text(encoding="utf-8"))
        self.assertTrue(on_disk["profiles"]["steam:1"]["auto_classified"])

    def test_manual_profile_saved_during_scan_is_not_overwritten(self):
        def classify_then_user_saves(g, cfg, steam_meta=None, persist_fingerprint=True):
            if g["key"] == "steam:1":
                (self.tmp / "config.json").write_text(json.dumps({"profiles": {"steam:1": {
                    "name": "Game One", "auto_classified": False, "multitask_mode": True}}}), encoding="utf-8")
            return self.fake_classify(g, cfg, steam_meta, persist_fingerprint)

        with mock.patch.object(w.auto_clf, "classify_game", classify_then_user_saves):
            res = self.eng.scan_and_auto_classify_catalog(fetch_steam=False)
        self.assertEqual([u["key"] for u in res["updated"]], ["exe:two.exe"])
        on_disk = json.loads((self.tmp / "config.json").read_text(encoding="utf-8"))
        self.assertFalse(on_disk["profiles"]["steam:1"]["auto_classified"])

    def test_periodic_scan_skips_active_lockdown(self):
        self.eng.state["active"] = True
        res = self.eng.scan_and_auto_classify_catalog(fetch_steam=False, skip_if_active=True)
        self.assertEqual(res.get("skipped"), "lockdown_active")
        self.assertEqual(self.classified, [])

    def test_command_returns_before_scan_finishes(self):
        release = threading.Event()
        entered = threading.Event()

        def slow_classify(g, cfg, steam_meta=None, persist_fingerprint=True):
            entered.set()
            release.wait(5)
            return self.fake_classify(g, cfg, steam_meta, persist_fingerprint)

        with mock.patch.object(w.auto_clf, "classify_game", slow_classify), \
                mock.patch.object(w, "snapshot_processes", lambda: {}), \
                mock.patch.object(w, "detect_active_games_detailed", lambda procs, cfg: ([], {})):
            started = self.eng.handle_command("auto-classify")
            self.assertTrue(started["ok"])
            self.assertTrue(started["started"])
            self.assertTrue(entered.wait(5))
            again = self.eng.handle_command("auto-classify")
            self.assertFalse(again["started"])
            self.assertEqual(again["scan_id"], started["scan_id"])
            self.assertTrue(self.eng.handle_command("auto-classify-status")["running"])
            release.set()
            deadline = time.monotonic() + 5
            status = {}
            while time.monotonic() < deadline:
                status = self.eng.handle_command("auto-classify-status")
                if not status["running"] and status["last_scan"]:
                    break
                time.sleep(0.02)
        self.assertEqual(status["last_scan"]["scan_id"], started["scan_id"])
        self.assertEqual(status["last_scan"]["updated_count"], 2)


class TickResolutionTests(_EngineTestBase):
    """PERF-6: unprofiled games are fingerprinted only where the result can be used."""

    def setUp(self):
        super().setUp()
        self.calls = []

        def counting_classify(g, cfg, steam_meta=None, persist_fingerprint=True):
            self.calls.append(g["key"])
            prof = auto_clf.build_auto_profile(g["name"], "full_lockdown", "test", 1)
            return {"archetype": "full_lockdown", "multitask_mode": False, "layer": 1, "confidence": "high",
                    "reason": "test", "profile": prof, "signals": {}}

        game_dir = self.tmp / "Indie"
        game_dir.mkdir()
        patches = [
            mock.patch.object(w.auto_clf, "classify_game", counting_classify),
            mock.patch.object(w, "snapshot_processes", lambda: {}),
            mock.patch.object(w, "detect_active_games_detailed",
                              lambda procs, cfg: (["path:indie.exe"], {"indie.exe": str(game_dir / "indie.exe")})),
            mock.patch.object(w, "query_active_displays", lambda: []),
            mock.patch.object(w, "is_apollo_actively_streaming", lambda procs, displays: (False, "")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.eng.last_seen_game_ts = 0.0
        self.eng.game_first_seen_ts = 0.0
        self.eng.last_seen_lockdown_game_ts = 0.0
        self.eng.lockdown_upgrade_first_seen_ts = 0.0
        self.eng.last_display_guard_ts = 0.0
        self.eng.started_at = time.monotonic()

    def test_enabled_tick_classifies_unprofiled_game(self):
        self.eng.tick()
        self.assertEqual(self.calls, ["exe:indie.exe"])

    def test_disabled_tick_does_not_classify(self):
        self.eng.cfg["enabled"] = False
        self.eng.tick()
        self.assertEqual(self.calls, [])

    def test_suppressed_tick_does_not_classify(self):
        self.eng.manual_suppressed = True
        self.eng.tick()
        self.assertEqual(self.calls, [])
        self.assertTrue(self.eng.manual_suppressed)  # a game is still running

    def test_manual_lockdown_tick_does_not_classify(self):
        self.eng.state.update({"active": True, "source": "manual"})
        self.eng.tick()
        self.assertEqual(self.calls, [])

    def test_status_command_does_not_classify(self):
        res = self.eng.handle_command("status")
        self.assertTrue(res["ok"])
        self.assertEqual(res["bypassed_games"], [])
        self.assertEqual(self.calls, [])

    def test_bypass_profile_still_honoured_without_classify(self):
        self.eng.cfg["profiles"] = {"exe:indie.exe": {"name": "Indie", "skip_lockdown": True}}
        res = self.eng.handle_command("status")
        self.assertEqual(res["bypassed_games"], ["Indie"])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
