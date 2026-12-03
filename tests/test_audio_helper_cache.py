"""Audio helper start-up cost (PERF-10): cached CoreAudio wrapper and cached dry-run inspect.

The audio helper itself is never run here; run_hidden is replaced by a fake that counts spawns.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
DAEMON = REPO / "daemon"
sys.path.insert(0, str(DAEMON))

_TMP = tempfile.TemporaryDirectory(prefix="gme-audio-test-")
_saved_env = {k: os.environ.get(k) for k in ("USERPROFILE", "LOCALAPPDATA")}
os.environ["USERPROFILE"] = _TMP.name
os.environ["LOCALAPPDATA"] = str(Path(_TMP.name) / "AppData" / "Local")
try:
    import gaming_mode_watcher as w  # noqa: E402
    import gme_paths  # noqa: E402
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

INSPECT = {"ok": True, "default_render": {"role0": {"id": "out-placeholder", "name": "Speakers"}}}


def tearDownModule():
    _TMP.cleanup()


class InspectCacheTests(unittest.TestCase):
    def setUp(self):
        self.cmds = []
        self.reply = INSPECT

        def fake_run(cmd, timeout=15, env=None):
            self.cmds.append(list(cmd))
            out = json.dumps(self.reply) if "inspect" in cmd else '{"ok": true, "out_ok": true, "in_ok": true}'
            return subprocess.CompletedProcess(cmd, 0, out + "\n", "")

        for p in (mock.patch.object(w, "run_hidden", fake_run),
                  mock.patch.object(w, "log", lambda msg: None),
                  mock.patch.object(w.os.path, "exists", lambda p: True),
                  mock.patch.object(gme_paths, "helper_cache_dir", lambda: "")):
            p.start()
            self.addCleanup(p.stop)
        w._invalidate_audio_inspect_cache()
        self.addCleanup(w._invalidate_audio_inspect_cache)

    def inspects(self):
        return sum(1 for c in self.cmds if "inspect" in c)

    def test_dry_run_reuses_a_recent_inspect(self):
        cfg = {"actions": {}}
        first = w.inspect_audio_endpoints(cfg, max_age_sec=20)
        first["mutated"] = True  # callers get their own copy
        second = w.inspect_audio_endpoints(cfg, max_age_sec=20)
        self.assertEqual(second, INSPECT)
        self.assertEqual(self.inspects(), 1)

    def test_lockdown_entry_always_inspects_afresh(self):
        w.inspect_audio_endpoints({"actions": {}}, max_age_sec=20)
        w.inspect_audio_endpoints({"actions": {}})
        self.assertEqual(self.inspects(), 2)

    def test_cache_is_keyed_by_the_match_strings(self):
        w.inspect_audio_endpoints({"actions": {}}, max_age_sec=20)
        w.inspect_audio_endpoints({"actions": {"gaming_audio_output_match": "Other"}}, max_age_sec=20)
        self.assertEqual(self.inspects(), 2)

    def test_switch_and_restore_clear_the_cache(self):
        w.inspect_audio_endpoints({"actions": {}}, max_age_sec=20)
        w.set_audio_endpoints("out-placeholder", "")
        w.inspect_audio_endpoints({"actions": {}}, max_age_sec=20)
        w.restore_audio_endpoints({"default_render": {"role0": {"id": "out-placeholder"}}})
        w.inspect_audio_endpoints({"actions": {}}, max_age_sec=20)
        self.assertEqual(self.inspects(), 3)

    def test_failed_inspect_is_not_cached(self):
        self.reply = {"ok": False, "error": "no endpoints"}
        w.inspect_audio_endpoints({"actions": {}}, max_age_sec=20)
        w.inspect_audio_endpoints({"actions": {}}, max_age_sec=20)
        self.assertEqual(self.inspects(), 2)

    def test_dry_run_command_asks_for_a_cached_inspect(self):
        src = (DAEMON / "gaming_mode_watcher.py").read_text(encoding="utf-8")
        self.assertIn("inspect_audio_endpoints(self.cfg, max_age_sec=AUDIO_INSPECT_CACHE_SEC)", src)


class CacheDirTests(unittest.TestCase):
    def test_cache_dir_is_passed_only_when_available(self):
        with mock.patch.object(gme_paths, "helper_cache_dir", lambda: r"C:\placeholder\cache"):
            cmd = w.audio_helper_command("-Action", "inspect")
        self.assertEqual(cmd[-2:], ["-CacheDir", r"C:\placeholder\cache"])
        with mock.patch.object(gme_paths, "helper_cache_dir", lambda: ""):
            self.assertNotIn("-CacheDir", w.audio_helper_command("-Action", "inspect"))

    def test_no_cache_dir_outside_the_protected_install(self):
        with mock.patch.object(gme_paths, "_private_temp_dir", lambda: None):
            self.assertEqual(gme_paths.helper_cache_dir(), "")

    def test_cache_dir_lives_below_the_private_temp_dir(self):
        root = Path(_TMP.name) / "install-tmp"
        root.mkdir(exist_ok=True)
        with mock.patch.object(gme_paths, "_private_temp_dir", lambda: root):
            self.assertEqual(Path(gme_paths.helper_cache_dir()), root / "helper-cache")
        self.assertTrue((root / "helper-cache").is_dir())

    def test_every_audio_helper_call_goes_through_the_command_builder(self):
        src = (DAEMON / "gaming_mode_watcher.py").read_text(encoding="utf-8")
        compact = "".join(src.split())
        # Only audio_helper_command() itself builds the raw command line.
        self.assertEqual(compact.count("powershell_file_command(AUDIO_HELPER_PS1"), 1)


class HelperScriptTests(unittest.TestCase):
    SRC = (DAEMON / "gaming_audio_helper.ps1").read_text(encoding="utf-8")

    def test_wrapper_is_compiled_once_into_a_hash_named_dll(self):
        self.assertIn("[string]$CacheDir", self.SRC)
        self.assertIn("-OutputAssembly $tmp", self.SRC)
        self.assertIn('"GamingAudioCtl-" + $hash.Substring(0, 16) + ".dll"', self.SRC)
        self.assertIn("Add-Type -Path $dll", self.SRC)
        self.assertIn("Import-GamingAudioCtl $GamingAudioCtlSource $CacheDir", self.SRC)
        # Exactly one top-level in-memory compile remains: the fallback inside the function.
        self.assertEqual(self.SRC.count("Add-Type -TypeDefinition $src\n"), 1)

    def test_propvariant_has_the_native_size(self):
        # COR-21: GetValue copies and PropVariantClear zeroes a full 24-byte PROPVARIANT on x64.
        for src in (self.SRC, (REPO / "Services" / "DaemonClient.cs").read_text(encoding="utf-8")):
            decl = src[:src.index("struct PropVariant")].rsplit("[StructLayout", 1)[1]
            self.assertIn("Size = 24", decl)

    @unittest.skipUnless(shutil.which("powershell.exe"), "Windows PowerShell not available")
    def test_compiled_propvariant_is_24_bytes(self):
        start = self.SRC.index('$GamingAudioCtlSource = @"')
        end = self.SRC.index('\n"@', start) + 3
        script = self.SRC[start:end] + (
            "\n$ErrorActionPreference = 'Stop'\n"
            "Add-Type -TypeDefinition $GamingAudioCtlSource\n"
            "$t = [GamingAudioCtl].GetNestedType('PropVariant', [Reflection.BindingFlags]'NonPublic')\n"
            "[Runtime.InteropServices.Marshal]::SizeOf([Activator]::CreateInstance($t))\n"
        )
        # A script file, not -Command -: stdin is read line by line and would split the here-string.
        ps1 = Path(_TMP.name) / "propvariant_size.ps1"
        ps1.write_text(script, encoding="utf-8-sig")
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-File", str(ps1)], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "24", r.stdout + r.stderr)



@unittest.skipUnless(shutil.which("powershell.exe"), "Windows PowerShell not available")
class TargetSelectionTests(unittest.TestCase):
    """Find-TargetOutput / Find-TargetInput run on in-memory endpoint lists (COR-28): no CoreAudio call."""

    FUNCS = HelperScriptTests.SRC[HelperScriptTests.SRC.index("function Find-TargetOutput"):
                                  HelperScriptTests.SRC.index('if ($Action -eq "inspect")')]

    def pick(self, kind, endpoints, match=""):
        script = self.FUNCS + (
            "$list = @($env:GME_TEST_ENDPOINTS | ConvertFrom-Json | ForEach-Object { [pscustomobject]$_ })\n"
            f"$t = Find-Target{kind} $list $env:GME_TEST_MATCH\n"
            "if ($t) { $t.Id } else { '<none>' }\n"
        )
        env = dict(os.environ, GME_TEST_ENDPOINTS=json.dumps(endpoints), GME_TEST_MATCH=match)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "-"], input=script,
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_localized_headphones_are_found_by_form_factor(self):
        eps = [{"Id": "spk", "Name": "Lautsprecher (Realtek(R) Audio)", "FormFactor": 1},
               {"Id": "hp", "Name": "Kopfhörer (Realtek(R) Audio)", "FormFactor": 3}]
        self.assertEqual(self.pick("Output", eps, "Headphones (Realtek(R) Audio)"), "hp")

    def test_configured_name_still_wins(self):
        eps = [{"Id": "hp", "Name": "Kopfhörer (Realtek(R) Audio)", "FormFactor": 3},
               {"Id": "usb", "Name": "USB DAC", "FormFactor": 1}]
        self.assertEqual(self.pick("Output", eps, "USB DAC"), "usb")

    def test_english_name_fallback_without_form_factor(self):
        eps = [{"Id": "hp", "Name": "Headphones (Realtek(R) Audio)", "FormFactor": -1}]
        self.assertEqual(self.pick("Output", eps, "no such device"), "hp")

    def test_localized_jack_microphone_by_form_factor(self):
        eps = [{"Id": "arr", "Name": "Mikrofonarray (Realtek(R) Audio)", "FormFactor": 4},
               {"Id": "mic", "Name": "Mikrofon (Realtek(R) Audio)", "FormFactor": 4}]
        self.assertEqual(self.pick("Input", eps, "Microphone (Realtek(R) Audio)"), "mic")

    def test_nothing_matching_selects_nothing(self):
        eps = [{"Id": "spk", "Name": "Speakers", "FormFactor": 1}]
        self.assertEqual(self.pick("Output", eps, "Headphones (Realtek(R) Audio)"), "<none>")


if __name__ == "__main__":
    unittest.main()
