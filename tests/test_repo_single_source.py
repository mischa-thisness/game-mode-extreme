"""The checkout is the only source of truth (ENG-13) and live config never lands in tracked files (SEC-13)."""
import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _code(path: Path) -> str:
    """Script text without comment-based help, so prose may mention what was removed."""
    text = path.read_text(encoding="utf-8-sig")
    return re.sub(r"<#.*?#>", "", text, flags=re.S)


class SyncScriptTests(unittest.TestCase):
    def setUp(self):
        self.code = _code(REPO / "scripts" / "sync-daemon.ps1")

    def test_no_copy_back_into_the_repository(self):
        self.assertNotIn("IncludeConfig", self.code)
        self.assertNotIn('"pull"', self.code)
        # Nothing is copied towards daemon\ or over the tracked example config.
        self.assertIsNone(re.search(r"Copy-Item[^\n]*\$daemonDir\s+\$f\)", self.code))
        self.assertIsNone(re.search(r"(Copy-Item|Set-Content|Out-File)[^\n]*config\.example\.json", self.code))

    def test_config_export_is_scrubbed_and_ignored(self):
        self.assertIn("Clear-GmeSecrets $cfg", self.code)
        self.assertIn(r"config\config.local.json", self.code)
        ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("config/config.local.json", ignored)


class PathTests(unittest.TestCase):
    def test_cli_has_no_developer_specific_exe_path(self):
        code = _code(REPO / "daemon" / "gaming-mode.ps1")
        self.assertNotIn("Projects\\game-mode-extreme", code)
        self.assertIn('Join-Path $PSScriptRoot "GameModeExtreme.exe"', code)

    def test_mcp_script_prefers_the_checkout_over_an_installed_copy(self):
        text = (REPO / "mcp" / "game_mode_extreme_mcp.py").read_text(encoding="utf-8")
        self.assertNotIn('".local"', text)
        block = text[text.index("_CANDIDATE_DIRS = ["):text.index("import gme_agent_server")]
        self.assertLess(block.index('"daemon"'), block.index('"GameModeExtreme"'))
        self.assertIn("break", block)


class ExampleConfigTests(unittest.TestCase):
    def test_example_config_carries_no_secret_and_safe_defaults(self):
        cfg = json.loads((REPO / "config" / "config.example.json").read_text(encoding="utf-8-sig"))
        agent = cfg["agent"]
        self.assertEqual(agent["agent_remote_token"], "")
        self.assertIs(agent["agent_allow_oc"], False)
        self.assertEqual(agent["agent_mcp_host"], "127.0.0.1")


class SecretHygieneTests(unittest.TestCase):
    def test_ci_scans_for_secrets_and_checks_the_example_config(self):
        ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("gitleaks/gitleaks-action", ci)
        self.assertIn("non-empty agent_remote_token", ci)
        self.assertIn("must ship an empty agent_remote_token", ci)
        # The inline audit sits inside a double-quoted pwsh string.
        m = re.search(r'python -c "\n(.*?)\n\s*"', ci, re.S)
        self.assertIsNotNone(m)
        for ch in ('"', "$", "`"):
            self.assertNotIn(ch, m.group(1))

    def test_release_builds_do_not_embed_local_paths(self):
        csproj = (REPO / "GameModeExtremeWin.csproj").read_text(encoding="utf-8-sig")
        self.assertIn("<PathMap>$(MSBuildProjectDirectory)=/_/</PathMap>", csproj)


if __name__ == "__main__":
    unittest.main()
