"""Reparse-point safety of the elevated daemon's file writes (SEC-6).

Everything happens inside a temporary directory. Junctions and hard links need no privileges;
the symbolic-link cases are skipped when the account may not create symlinks.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

import gme_safe_io as sio  # noqa: E402

WINDOWS = os.name == "nt"


def _junction(link: Path, target: Path) -> None:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


class SafeIoBasics(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="gme_safe_io_")
        self.root = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_atomic_write_creates_and_replaces_without_leftovers(self):
        target = self.root / "config.json"
        sio.write_text_atomic(target, '{"a": 1}\n')
        self.assertEqual(target.read_text(encoding="utf-8"), '{"a": 1}\n')
        sio.write_text_atomic(target, '{"a": 2, "name": "café"}\n')
        self.assertEqual(target.read_text(encoding="utf-8"), '{"a": 2, "name": "café"}\n')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["config.json"])

    def test_atomic_write_into_missing_directory_fails(self):
        with self.assertRaises(OSError):
            sio.write_text_atomic(self.root / "missing" / "x.json", "{}")

    def test_append_and_rotation_keep_the_tail_on_a_line_boundary(self):
        log = self.root / "watcher.log"
        for i in range(200):
            sio.append_text(log, f"line {i:04d}\n", rotate_bytes=1000, keep_bytes=300)
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-1], "line 0199")
        self.assertTrue(all(len(ln) == 9 and ln.startswith("line ") for ln in lines), lines[:3])
        self.assertLessEqual(log.stat().st_size, 1000 + 10)
        self.assertGreater(len(lines), 10)

    def test_unlink(self):
        f = self.root / "old.json"
        f.write_text("{}", encoding="utf-8")
        self.assertTrue(sio.unlink(f))
        self.assertFalse(f.exists())
        self.assertFalse(sio.unlink(f))
        with self.assertRaises(OSError):
            sio.unlink(f, missing_ok=False)
        self.assertFalse(sio.unlink(self.root / "no-such-dir" / "x.json"))

    def test_ensure_dir_creates_nested_directories(self):
        deep = self.root / "state" / "gaming-mode" / "sessions"
        sio.ensure_dir(deep)
        sio.ensure_dir(deep)
        self.assertTrue(deep.is_dir())
        sio.write_text_atomic(deep / "s.json", "{}")
        self.assertTrue((deep / "s.json").is_file())

    def test_leaf_names_cannot_escape_or_address_streams(self):
        (self.root / "a").write_text("plain", encoding="utf-8")
        for bad in ("a:stream", "x?y"):
            with self.assertRaises(OSError):
                sio.write_text_atomic(str(self.root) + os.sep + bad, "x")
            with self.assertRaises(OSError):
                sio.append_text(str(self.root) + os.sep + bad, "x")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a"])
        self.assertEqual((self.root / "a").read_text(encoding="utf-8"), "plain")

    def test_nothing_is_written_relative_to_the_working_directory(self):
        before = set(os.listdir(os.getcwd()))
        sio.write_text_atomic(self.root / "cwd-check.json", "{}")
        self.assertTrue((self.root / "cwd-check.json").is_file())
        self.assertEqual(set(os.listdir(os.getcwd())), before)


@unittest.skipUnless(WINDOWS, "reparse points are a Windows concern")
class ReparsePointTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="gme_safe_io_")
        self.root = Path(self._td.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.protected = self.root / "protected"  # stands in for a directory the user cannot write
        self.protected.mkdir()
        self.victim = self.protected / "important.json"
        self.victim.write_text("KEEP", encoding="utf-8")

    def tearDown(self):
        self._td.cleanup()

    def assert_protected_untouched(self):
        self.assertEqual(sorted(p.name for p in self.protected.iterdir()), ["important.json"])
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "KEEP")

    def test_junctioned_sessions_directory_is_refused(self):
        sessions = self.state / "sessions"
        _junction(sessions, self.protected)
        with self.assertRaises(sio.UnsafePathError):
            sio.write_text_atomic(sessions / "20260101_game.json", "{}")
        with self.assertRaises(sio.UnsafePathError):
            sio.unlink(sessions / "important.json")
        with self.assertRaises(sio.UnsafePathError):
            sio.append_text(sessions / "watcher.log", "x\n")
        with self.assertRaises(sio.UnsafePathError):
            sio.ensure_dir(sessions / "sub")
        self.assert_protected_untouched()

    def test_junction_higher_up_the_path_is_refused(self):
        (self.protected / "gaming-mode").mkdir()
        link = self.state / "link"
        _junction(link, self.protected)
        with self.assertRaises(sio.UnsafePathError):
            sio.write_text_atomic(link / "gaming-mode" / "config.json", "{}")
        with self.assertRaises(sio.UnsafePathError):
            sio.ensure_dir(link / "gaming-mode" / "sessions")
        self.assertEqual(sorted(p.name for p in (self.protected / "gaming-mode").iterdir()), [])
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "KEEP")

    def test_hard_linked_log_is_replaced_not_written_through(self):
        log = self.state / "watcher.log"
        os.link(self.victim, log)
        sio.append_text(log, "entry\n")
        self.assertEqual(log.read_text(encoding="utf-8"), "entry\n")
        self.assert_protected_untouched()
        self.assertEqual(os.stat(self.victim).st_nlink, 1)

    def test_hard_linked_config_is_replaced_not_written_through(self):
        cfg = self.state / "config.json"
        os.link(self.victim, cfg)
        sio.write_text_atomic(cfg, '{"new": true}')
        self.assertEqual(cfg.read_text(encoding="utf-8"), '{"new": true}')
        self.assert_protected_untouched()

    def test_junction_planted_as_log_file_is_removed_not_followed(self):
        log = self.state / "watcher.log"
        _junction(log, self.protected)
        sio.append_text(log, "entry\n")
        self.assertTrue(log.is_file())
        self.assertEqual(log.read_text(encoding="utf-8"), "entry\n")
        self.assert_protected_untouched()

    def test_symlinked_files_are_never_followed(self):
        log = self.state / "watcher.log"
        cfg = self.state / "config.json"
        old = self.state / "old.json"
        try:
            os.symlink(self.victim, log)
            os.symlink(self.victim, cfg)
            os.symlink(self.victim, old)
        except OSError:
            self.skipTest("creating symbolic links requires Developer Mode or elevation")
        sio.append_text(log, "entry\n", rotate_bytes=1, keep_bytes=1)
        self.assertFalse(log.is_symlink())
        self.assertEqual(log.read_text(encoding="utf-8"), "entry\n")
        sio.write_text_atomic(cfg, "{}")
        self.assertFalse(cfg.is_symlink())
        self.assertTrue(sio.unlink(old))
        self.assertFalse(os.path.lexists(old))
        self.assert_protected_untouched()

    def test_real_directory_in_place_of_a_file_is_an_error(self):
        (self.state / "watcher.log").mkdir()
        with self.assertRaises(OSError):
            sio.append_text(self.state / "watcher.log", "x\n")
        with self.assertRaises(OSError):
            sio.unlink(self.state / "watcher.log")
        self.assertTrue((self.state / "watcher.log").is_dir())

    def test_short_8dot3_spelling_of_the_same_directory_is_accepted(self):
        long_dir = self.state / "a directory with a long name"
        long_dir.mkdir()
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(long_dir), buf, 1024)
        if not n or buf.value.lower() == str(long_dir).lower():
            self.skipTest("8.3 short names are disabled on this volume")
        sio.write_text_atomic(os.path.join(buf.value, "x.json"), "{}")
        self.assertEqual((long_dir / "x.json").read_text(encoding="utf-8"), "{}")


if __name__ == "__main__":
    unittest.main()
