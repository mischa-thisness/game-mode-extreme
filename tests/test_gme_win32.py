"""Typed Win32 bindings (ENG-9).

Without argtypes, ctypes passes every argument as a C int, which truncates 64-bit handles and pointers.
Stdlib unittest only (also collected by pytest); only gme_win32 is imported, nothing is called.
"""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

import gme_win32 as win32  # noqa: E402


class Win32BindingTests(unittest.TestCase):
    def test_previously_untyped_functions_are_declared(self):
        for dll, name in (
            (win32.kernel32, "Process32FirstW"),
            (win32.kernel32, "Process32NextW"),
            (win32.user32, "EnumWindows"),
            (win32.ntdll, "NtSetSystemInformation"),
        ):
            fn = getattr(dll, name)
            self.assertIsNotNone(fn.argtypes, name)
            self.assertIsNotNone(fn.restype, name)

    def test_daemon_modules_share_one_instance_per_dll(self):
        # A second WinDLL instance would carry its own, possibly different, prototypes.
        own = re.compile(r'WinDLL\(\s*"(kernel32|advapi32|user32|ntdll)"')
        for name in ("gaming_mode_watcher.py", "gaming_telemetry_hw.py"):
            text = (DAEMON / name).read_text(encoding="utf-8")
            self.assertIsNone(own.search(text), f"{name} loads its own DLL instance; use gme_win32")


if __name__ == "__main__":
    unittest.main()
