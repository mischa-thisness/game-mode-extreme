"""One Python floor everywhere (ENG-3 / COR-5), and no silent loss of the agent server.

Stdlib unittest only (also collected by pytest). Nothing here starts the daemon, touches hardware or
imports gaming_mode_watcher.
"""
import io
import re
import subprocess
import sys
import tokenize
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

import gme_paths  # noqa: E402

FLOOR = "%d.%d" % gme_paths.MIN_PYTHON
PY_SOURCES = sorted(DAEMON.glob("*.py")) + sorted((REPO / "mcp").glob("*.py"))
DOCS = ["README.md", "CONTRIBUTING.md", "AGENTS.md", "llms.txt", "SECURITY.md", "mcp/README.md",
        "skills/game-mode-extreme/SKILL.md"]


def _read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8-sig")


class FloorFunctionTests(unittest.TestCase):
    def test_running_interpreter_is_supported(self):
        self.assertEqual(gme_paths.python_floor_problem(), "")

    def test_floor_and_newer_are_accepted(self):
        major, minor = gme_paths.MIN_PYTHON
        self.assertEqual(gme_paths.python_floor_problem((major, minor, 0)), "")
        self.assertEqual(gme_paths.python_floor_problem((major, minor + 1, 0, "final", 0)), "")
        self.assertEqual(gme_paths.python_floor_problem((major + 1, 0, 0)), "")

    def test_older_interpreters_get_an_explanation(self):
        major, minor = gme_paths.MIN_PYTHON
        for old in ((major, minor - 1, 9), (major, 9, 0), (major - 1, 99, 0)):
            msg = gme_paths.python_floor_problem(old)
            self.assertIn("%d.%d is not supported" % old[:2], msg)
            self.assertIn(FLOOR, msg)


class SingleFloorTests(unittest.TestCase):
    def test_installer_uses_the_same_floor(self):
        common = _read("scripts/GmeInstall.Common.ps1")
        m = re.search(r'\$script:GmeMinPython\s*=\s*\[version\]"([0-9.]+)"', common)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), FLOOR)
        # The resolver must apply it, not only define it.
        resolver = common[common.index("function Resolve-GmePython"):]
        self.assertIn("Test-GmePythonVersion", resolver)

    def test_pyproject_requires_the_same_floor(self):
        m = re.search(r'^requires-python\s*=\s*">=([0-9.]+)"', _read("pyproject.toml"), re.M)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), FLOOR)

    def test_ci_matrix_starts_at_the_floor(self):
        m = re.search(r"python-version:\s*\[([^\]]+)\]", _read(".github/workflows/ci.yml"))
        self.assertIsNotNone(m)
        versions = [v.strip().strip("\"'") for v in m.group(1).split(",")]
        self.assertEqual(versions[0], FLOOR)
        self.assertEqual(versions, sorted(versions, key=lambda v: tuple(int(x) for x in v.split("."))))

    def test_docs_and_docstrings_name_no_other_floor(self):
        # "Python 3.9+", "Python 3.10+", "Python 3.12 or newer" ... -> every claimed floor must be the real one.
        claim = re.compile(r"Python\s+(3\.\d+)\s*(?:\+|or newer|or later)")
        for rel in DOCS + [str(p.relative_to(REPO)).replace("\\", "/") for p in PY_SOURCES] + ["scripts/install.ps1"]:
            path = REPO / rel
            if not path.exists():
                continue
            for found in claim.findall(path.read_text(encoding="utf-8-sig")):
                self.assertEqual(found, FLOOR, f"{rel} claims Python {found}+")
        self.assertIn(f"Python {FLOOR} or newer", _read("README.md"))


class OldInterpreterReachesTheMessageTests(unittest.TestCase):
    """Before 3.12 a quote or backslash inside an f-string replacement field is a SyntaxError, which
    would replace the version message with a traceback (or, in the watcher, with nothing at all)."""

    def test_no_pep701_only_fstring_syntax(self):
        if not hasattr(tokenize, "FSTRING_START"):
            self.skipTest("needs the Python 3.12+ tokenizer")
        for path in PY_SOURCES:
            src = path.read_text(encoding="utf-8")
            quotes = []  # quote character of each open f-string
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.FSTRING_START:
                    quotes.append(tok.string.lstrip("rRfFbBuU"))
                elif tok.type == tokenize.FSTRING_END:
                    quotes.pop()
                elif quotes and tok.type != tokenize.FSTRING_MIDDLE:
                    where = f"{path.name}:{tok.start[0]}"
                    self.assertNotIn("\\", tok.string, f"{where}: backslash inside an f-string expression")
                    self.assertNotIn("\n", tok.string, f"{where}: line break inside an f-string expression")
                    if tok.type == tokenize.STRING and len(quotes[-1]) == 1:
                        self.assertNotIn(quotes[-1], tok.string, f"{where}: reuses the f-string's own quote")

    def test_mcp_script_checks_the_floor_before_importing_the_agent_server(self):
        src = _read("mcp/game_mode_extreme_mcp.py")
        self.assertLess(src.index("gme_paths.python_floor_problem()"), src.index("import gme_agent_server as core"))

    def test_mcp_script_still_starts_on_a_supported_interpreter(self):
        out = subprocess.run(
            [sys.executable, str(REPO / "mcp" / "game_mode_extreme_mcp.py"), "--print-config", "http"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("is not supported", out.stderr)


class WatcherImportFailureIsLoggedTests(unittest.TestCase):
    def setUp(self):
        self.src = _read("daemon/gaming_mode_watcher.py")

    def test_import_failure_keeps_its_traceback(self):
        block = self.src[self.src.index("import gme_agent_server as agent_srv"):][:400]
        self.assertIn("agent_srv = None", block)
        self.assertIn("_AGENT_IMPORT_ERROR = traceback.format_exc()", block)

    def test_main_logs_the_failure_and_the_floor(self):
        main = self.src[self.src.index("def main():"):]
        self.assertRegex(main, r"if agent_srv is None:\s+log\(")
        self.assertIn("_AGENT_IMPORT_ERROR", main)
        self.assertIn("gme_paths.python_floor_problem()", main)


if __name__ == "__main__":
    unittest.main()
