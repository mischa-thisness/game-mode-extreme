"""Importing the daemon modules must not touch the user profile (ENG-1).

Stdlib unittest only (also collected by pytest). Each import runs in a fresh interpreter whose USERPROFILE
and LOCALAPPDATA point at an empty temporary folder; afterwards that folder must still be empty.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"


class ImportSideEffectTests(unittest.TestCase):
    def _import_in_clean_profile(self, module: str) -> list:
        with tempfile.TemporaryDirectory(prefix="gme-import-test-") as tmp:
            env = dict(os.environ)
            env["USERPROFILE"] = tmp
            env["LOCALAPPDATA"] = str(Path(tmp) / "AppData" / "Local")
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            subprocess.run(
                [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(DAEMON)!r}); import {module}"],
                env=env, cwd=tmp, check=True, timeout=60, capture_output=True,
            )
            return sorted(str(p.relative_to(tmp)) for p in Path(tmp).rglob("*"))

    def test_watcher_import_creates_nothing(self):
        self.assertEqual(self._import_in_clean_profile("gaming_mode_watcher"), [])

    def test_telemetry_import_creates_nothing(self):
        self.assertEqual(self._import_in_clean_profile("gaming_telemetry_hw"), [])

    def test_main_creates_the_user_folders_first(self):
        src = (DAEMON / "gaming_mode_watcher.py").read_text(encoding="utf-8")
        main = src[src.index("\ndef main():"):]
        self.assertLess(main.index("ensure_user_dirs()"), main.index("CreateMutexW"))


if __name__ == "__main__":
    unittest.main()
