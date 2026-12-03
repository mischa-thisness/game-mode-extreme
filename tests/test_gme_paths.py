"""Checks for the trusted-path layer of the elevated daemon (SEC-1).

Stdlib unittest only (also collected by pytest). Nothing here starts the daemon, touches hardware or
imports gaming_mode_watcher.
"""
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

import gme_paths  # noqa: E402

DAEMON_SOURCES = sorted(DAEMON.glob("*.py"))


class TrustedPathTests(unittest.TestCase):
    def test_helpers_resolve_beside_the_daemon(self):
        self.assertEqual(Path(gme_paths.AUDIO_HELPER_PS1).parent, gme_paths.INSTALL_DIR)
        self.assertEqual(Path(gme_paths.HW_HELPER_PS1).parent, gme_paths.INSTALL_DIR)
        self.assertEqual(gme_paths.INSTALL_DIR, DAEMON)

    def test_system_tools_are_absolute_system32_paths(self):
        for tool in (
            gme_paths.POWERSHELL_EXE,
            gme_paths.CMD_EXE,
            gme_paths.SC_EXE,
            gme_paths.SCHTASKS_EXE,
            gme_paths.TASKKILL_EXE,
            gme_paths.WEVTUTIL_EXE,
            gme_paths.DISPLAYSWITCH_EXE,
        ):
            self.assertTrue(os.path.isabs(tool), tool)
            self.assertTrue(gme_paths.is_protected_location(tool), tool)
            if os.name == "nt":
                self.assertTrue(os.path.isfile(tool), tool)

    def test_protected_location_classification(self):
        self.assertTrue(gme_paths.is_protected_location(gme_paths.PROGRAM_FILES / "GameModeExtreme"))
        self.assertTrue(gme_paths.is_protected_location(gme_paths.SYSTEM32))
        self.assertFalse(gme_paths.is_protected_location(Path.home() / ".local" / "bin"))
        # A sibling that merely shares the prefix is not inside Program Files.
        self.assertFalse(gme_paths.is_protected_location(str(gme_paths.PROGRAM_FILES) + "Evil"))

    def test_powershell_command_and_environment_are_pinned(self):
        cmd = gme_paths.powershell_file_command(gme_paths.HW_HELPER_PS1, "-Action", "wmi-sensors")
        self.assertEqual(cmd[0], gme_paths.POWERSHELL_EXE)
        self.assertIn("-NoProfile", cmd)
        self.assertEqual(cmd[-3:], [gme_paths.HW_HELPER_PS1, "-Action", "wmi-sensors"])

        env = gme_paths.powershell_child_env()
        home = os.path.normcase(str(Path.home()))
        for var in ("PSModulePath", "PATH"):
            for entry in env[var].split(os.pathsep):
                self.assertTrue(gme_paths.is_protected_location(entry), f"{var}: {entry}")
                self.assertFalse(os.path.normcase(entry).startswith(home), f"{var}: {entry}")
        # System module directory first: Windows PowerShell then keeps the list as given.
        self.assertEqual(Path(env["PSModulePath"].split(os.pathsep)[0]), gme_paths.POWERSHELL_DIR / "Modules")

    def test_elevated_children_do_not_inherit_user_overrides(self):
        planted = {
            "COR_ENABLE_PROFILING": "1",
            "COR_PROFILER": "{00000000-0000-0000-0000-000000000000}",
            "COR_PROFILER_PATH": r"C:\placeholder\profiler.dll",
            "CORECLR_PROFILER_PATH": r"C:\placeholder\profiler.dll",
            "DOTNET_STARTUP_HOOKS": r"C:\placeholder\hook.dll",
            "COMPlus_EnableDiagnostics": "1",
            "SystemRoot": r"C:\placeholder\win",
            "windir": r"C:\placeholder\win",
            "ComSpec": r"C:\placeholder\cmd.exe",
            "ProgramFiles": r"C:\placeholder\pf",
            "PSModulePath": r"C:\placeholder\modules",
            "PATH": r"C:\placeholder\bin",
        }
        with mock.patch.dict(os.environ, planted):
            for env in (gme_paths.elevated_child_env(), gme_paths.powershell_child_env()):
                keys = {k.upper() for k in env}
                for name in ("COR_ENABLE_PROFILING", "COR_PROFILER", "COR_PROFILER_PATH",
                             "CORECLR_PROFILER_PATH", "DOTNET_STARTUP_HOOKS", "COMPLUS_ENABLEDIAGNOSTICS"):
                    self.assertNotIn(name, keys)
                for value in env.values():
                    self.assertNotIn("placeholder", value)
                self.assertEqual(Path(env["SystemRoot"]), gme_paths.WINDOWS_DIR)
                self.assertEqual(env["ComSpec"], gme_paths.CMD_EXE)
        self.assertNotIn("PSModulePath", gme_paths.elevated_child_env())

    def test_every_elevated_child_gets_the_pinned_environment(self):
        text = (DAEMON / "gaming_mode_watcher.py").read_text(encoding="utf-8")
        self.assertIn("env=env if env is not None else gme_paths.elevated_child_env()", text)
        text = (DAEMON / "gaming_telemetry_hw.py").read_text(encoding="utf-8")
        self.assertIn("env = gme_paths.elevated_child_env()", text)
        # The persistent sensor helper takes its env from a factory that defaults to powershell_child_env.
        self.assertIn("self._env_factory = env_factory or gme_paths.powershell_child_env", text)
        self.assertEqual(
            text.count("subprocess.Popen("),
            text.count("env=gme_paths.elevated_child_env(),") + text.count("env=self._env_factory(),"),
        )
        text = (DAEMON / "gaming_auto_classifier.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("subprocess.Popen("), text.count("env=gme_paths.powershell_child_env(),"))

    def test_nvml_is_only_loaded_from_trusted_directories(self):
        for cand in gme_paths.nvml_dll_candidates():
            self.assertTrue(cand.is_absolute())
            self.assertTrue(gme_paths.is_protected_location(cand), cand)


class DaemonSourceTests(unittest.TestCase):
    """Static guards: the elevated modules must not regress to PATH- or profile-resolved code."""

    BARE_TOOL = re.compile(
        r"""\[\s*r?["'](?:sc|schtasks|taskkill|wevtutil|powershell|pwsh|cmd|reg|wmic|tasklist|net|netsh|powercfg)(?:\.exe)?["']\s*,""",
        re.IGNORECASE,
    )

    def test_no_bare_executable_names_in_command_lists(self):
        for src in DAEMON_SOURCES:
            for lineno, line in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(self.BARE_TOOL.search(line), f"{src.name}:{lineno}: {line.strip()}")

    def test_no_code_is_resolved_from_the_user_bin_directory(self):
        pat = re.compile(r"""["']\.local["']\s*/\s*["']bin["']|\.local[\\/]+bin""")
        for src in DAEMON_SOURCES:
            for lineno, line in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(pat.search(line), f"{src.name}:{lineno}: {line.strip()}")

    def test_nvml_is_not_loaded_by_bare_name(self):
        text = (DAEMON / "gaming_telemetry_hw.py").read_text(encoding="utf-8")
        self.assertNotIn('WinDLL("nvml.dll")', text)

    def test_profile_binaries_are_not_run_elevated(self):
        text = (DAEMON / "gaming_mode_watcher.py").read_text(encoding="utf-8")
        self.assertNotIn("run_hidden([SPACEWIN_EXE", text)
        self.assertNotIn("run_hidden([SPACEWIN_DAEMON_EXE", text)


class InstallerSourceTests(unittest.TestCase):
    def test_task_is_registered_isolated_from_the_install_dir(self):
        text = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn('-Argument "-I `"$watcher`""', text)
        self.assertIn("-WorkingDirectory $InstallDir", text)
        self.assertIn("Resolve-GmePython", text)
        self.assertNotIn("Get-Command pythonw.exe", text)

    def _listed(self, variable):
        text = (REPO / "scripts" / "GmeInstall.Common.ps1").read_text(encoding="utf-8")
        block = text[text.index(f"${variable} = @("):]
        block = block[: block.index(")")]
        return set(re.findall(r'"([\w.-]+\.(?:py|ps1|cmd))"', block))

    def test_every_deployed_python_module_exists(self):
        listed = self._listed("script:GmeDaemonFiles")
        for src in DAEMON_SOURCES:
            self.assertIn(src.name, listed, f"{src.name} is not deployed by the installer")
        for name in listed:
            self.assertTrue((DAEMON / name).is_file(), name)

    def test_python_mcp_server_is_deployed_next_to_the_daemon(self):
        self.assertEqual(self._listed("script:GmeMcpFiles"), {"game_mode_extreme_mcp.py"})
        self.assertTrue((REPO / "mcp" / "game_mode_extreme_mcp.py").is_file())
        sync = (REPO / "scripts" / "sync-daemon.ps1").read_text(encoding="utf-8")
        self.assertIn('-McpSourceDir (Join-Path $repoRoot "mcp")', sync)
        # The deployed script must find the daemon modules beside it before anything else.
        mcp = (REPO / "mcp" / "game_mode_extreme_mcp.py").read_text(encoding="utf-8")
        candidates = mcp[mcp.index("_CANDIDATE_DIRS = ["):]
        self.assertTrue(candidates.split("\n")[1].strip().startswith("_THIS_FILE.parent,"), candidates[:200])

    def test_every_deployed_file_is_checked_after_the_copy(self):
        text = (REPO / "scripts" / "GmeInstall.Common.ps1").read_text(encoding="utf-8")
        body = text[text.index("function Copy-GmeDaemonFiles"):text.index("function Get-GmeLegacyFiles")]
        self.assertLess(body.index("Copy-Item -LiteralPath $src -Destination $dst -Force"),
                        body.index('Assert-GmeAdminOnlyPath -Path $dst -What "Deployed file"'))
        self.assertIn("Assert-GmeAdminOnlyPath -Path $tmp", body)

    def test_acl_check_covers_inherited_rights_and_the_interpreter_tree(self):
        text = (REPO / "scripts" / "GmeInstall.Common.ps1").read_text(encoding="utf-8")
        # Inherit-only write grants reach files created later (pyc caches, Add-Type output): never skip them.
        self.assertNotIn("PropagationFlags]::InheritOnly) { continue }", text)
        body = text[text.index("function Resolve-GmePython"):text.index("function Copy-GmeDaemonFiles")]
        for part in ('"python3*.dll"', '"DLLs"', '"Lib"', '"Lib\\site-packages"'):
            self.assertIn(part, body)


if __name__ == "__main__":
    unittest.main()
