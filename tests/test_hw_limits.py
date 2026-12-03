"""The shared hardware limit table and the admin-only hardware policy (daemon/gme_hw_limits.py).

Stdlib unittest only (also collected by pytest). Nothing here touches hardware: the helper script is only
read as text, and the agent server runs against a temp config dir with GME_SKIP_* set.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "daemon"))

import gme_hw_limits as hl  # noqa: E402


class _PolicyFileMixin:
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory(prefix="gme-hwlimits-test-")
        self.addCleanup(self._tmp.cleanup)
        self.policy_file = Path(self._tmp.name) / hl.POLICY_FILE_NAME
        p = mock.patch.object(hl, "POLICY_FILE", self.policy_file)
        p.start()
        self.addCleanup(p.stop)

    def write_policy(self, data):
        text = data if isinstance(data, str) else json.dumps(data)
        self.policy_file.write_text(text, encoding="utf-8")
        # A rewrite within the same mtime tick and size must still be seen by the tests.
        hl._policy_cache["key"] = None


class ClampTests(unittest.TestCase):
    def test_clamps_to_the_table(self):
        self.assertEqual(hl.clamp("gpu_core_offset_mhz", 4500), 450)
        self.assertEqual(hl.clamp("gpu_core_offset_mhz", -900), -250)
        self.assertEqual(hl.clamp("gpu_mem_offset_mhz", 2200), 2000)
        self.assertEqual(hl.clamp("cpu_pl2_watts", 400), 210)
        self.assertEqual(hl.clamp("gpu_temp_limit_c", 95), 87)
        self.assertEqual(hl.clamp("gpu_core_offset_mhz", "120"), 120)
        self.assertIsNone(hl.clamp("gpu_core_offset_mhz", "fast"))
        self.assertIsNone(hl.clamp("gpu_core_offset_mhz", True))

    def test_voltage_cap_outside_its_range_means_no_cap(self):
        self.assertEqual(hl.clamp("gpu_volt_cap_mv", 0), 0)
        self.assertEqual(hl.clamp("gpu_volt_cap_mv", 950), 950)
        self.assertEqual(hl.clamp("gpu_volt_cap_mv", 1200), 0)
        self.assertEqual(hl.clamp("gpu_volt_cap_mv", 500), 0)

    def test_effective_limits_intersect_the_driver_range(self):
        eff = hl.effective_limits({"ok": True, "core_min": -200, "core_max": 350, "mem_min": -1000, "mem_max": 3000})
        self.assertEqual(eff["gpu_core_offset_mhz"], [-200, 350])
        self.assertEqual(eff["gpu_mem_offset_mhz"], [-500, 2000])
        self.assertEqual(hl.effective_limits(None)["gpu_core_offset_mhz"], [-250, 450])
        # A nonsensical driver range (not containing 0) is ignored.
        eff = hl.effective_limits({"ok": True, "core_min": 100, "core_max": 50})
        self.assertEqual(eff["gpu_core_offset_mhz"], [-250, 450])


class SanitizeTuningTests(_PolicyFileMixin, unittest.TestCase):
    def test_out_of_range_values_are_clamped_and_reported(self):
        tun = {"gpu_oc_enabled": True, "gpu_core_offset_mhz": 4500, "gpu_mem_offset_mhz": 2200,
               "gpu_volt_cap_mv": 1300, "cpu_pl2_watts": 300, "lock_win_key": True}
        out, notes = hl.sanitize_tuning(tun)
        self.assertEqual((out["gpu_core_offset_mhz"], out["gpu_mem_offset_mhz"], out["gpu_volt_cap_mv"]), (450, 2000, 0))
        self.assertEqual(out["cpu_pl2_watts"], 210)
        self.assertTrue(out["gpu_oc_enabled"])
        self.assertTrue(out["lock_win_key"])
        self.assertEqual(len(notes), 4)
        self.assertEqual(tun["gpu_core_offset_mhz"], 4500, "the input is not modified")

    def test_values_in_range_pass_unchanged(self):
        tun = {"gpu_core_offset_mhz": 150, "gpu_mem_offset_mhz": 500, "gpu_volt_cap_mv": 0, "cpu_pl1_watts": 115}
        out, notes = hl.sanitize_tuning(tun)
        self.assertEqual(out, tun)
        self.assertEqual(notes, [])

    def test_non_numbers_are_dropped(self):
        out, notes = hl.sanitize_tuning({"gpu_core_offset_mhz": "150 MHz"})
        self.assertNotIn("gpu_core_offset_mhz", out)
        self.assertEqual(len(notes), 1)

    def test_policy_can_switch_hardware_tuning_off(self):
        self.write_policy({"allow_hardware_tuning": False})
        out, notes = hl.sanitize_tuning({"gpu_oc_enabled": True, "custom_power_limits_enabled": True,
                                         "fan_full_speed": True, "lock_vram_p0": True, "lock_touchpad": True})
        for k in hl.HW_SWITCH_KEYS:
            self.assertFalse(out[k], k)
        self.assertTrue(out["lock_touchpad"])
        self.assertEqual(len(notes), 4)


class PolicyFileTests(_PolicyFileMixin, unittest.TestCase):
    def test_missing_file_gives_safe_defaults(self):
        pol = hl.load_policy()
        self.assertIs(pol["agent_allow_oc"], False)
        self.assertIs(pol["allow_hardware_tuning"], True)
        self.assertEqual(pol["ec_machine_types"], ["83F5"])

    def test_valid_file_is_read(self):
        self.write_policy({"agent_allow_oc": True, "allow_hardware_tuning": False, "ec_machine_types": ["83F5", "82WM"]})
        pol = hl.load_policy()
        self.assertEqual((pol["agent_allow_oc"], pol["allow_hardware_tuning"]), (True, False))
        self.assertEqual(pol["ec_machine_types"], ["83F5", "82WM"])

    def test_bad_values_fall_back_to_defaults(self):
        self.write_policy({"agent_allow_oc": "yes", "allow_hardware_tuning": 0, "ec_machine_types": ["8*", "", 5, "83F5"]})
        pol = hl.load_policy()
        self.assertIs(pol["agent_allow_oc"], False)
        self.assertIs(pol["allow_hardware_tuning"], True)
        self.assertEqual(pol["ec_machine_types"], ["83F5"], "wildcards and non-strings are dropped")
        self.write_policy("{not json")
        self.assertIs(hl.load_policy()["agent_allow_oc"], False)

    def test_callers_cannot_mutate_the_cached_policy(self):
        self.write_policy({"ec_machine_types": ["83F5"]})
        hl.load_policy()["ec_machine_types"].append("XXXX")
        self.assertEqual(hl.load_policy()["ec_machine_types"], ["83F5"])

    def test_default_file_outside_an_admin_only_directory_is_ignored(self):
        # Next to a checkout or a per-user copy (standalone MCP server run from the repo), any user-level
        # process could plant agent_allow_oc=true; only the admin-only install directory is trusted.
        self.write_policy({"agent_allow_oc": True, "ec_machine_types": ["82WM"]})
        with mock.patch.object(hl, "_DEFAULT_POLICY_FILE", self.policy_file):
            hl._policy_cache["key"] = None
            pol = hl.load_policy()
        hl._policy_cache["key"] = None
        self.assertIs(pol["agent_allow_oc"], False)
        self.assertEqual(pol["ec_machine_types"], ["83F5"])


class HelperUsesTheSameLimitsTests(unittest.TestCase):
    """gaming_hw_helper.ps1 is the last clamp before NVAPI / the EC; its literals must equal HW_LIMITS."""

    @classmethod
    def setUpClass(cls):
        cls.ps1 = (REPO / "daemon" / "gaming_hw_helper.ps1").read_text(encoding="utf-8-sig")

    def block(self, action):
        start = self.ps1.index(f'if ($Action -eq "{action}")')
        end = self.ps1.find("\nif ($Action -eq", start + 10)
        return self.ps1[start:end if end > 0 else None]

    def test_gpu_oc_set_clamp(self):
        blk = self.block("gpu-oc-set")
        lo, hi = hl.HW_LIMITS["gpu_core_offset_mhz"]
        self.assertIn(f"[Math]::Max({lo}, [Math]::Min({hi}, $CoreMhz))", blk)
        lo, hi = hl.HW_LIMITS["gpu_mem_offset_mhz"]
        self.assertIn(f"[Math]::Max({lo}, [Math]::Min({hi}, $MemMhz))", blk)
        lo, hi = hl.HW_LIMITS["gpu_volt_cap_mv"]
        self.assertIn(f"$VoltCapMv -ge {lo} -and $VoltCapMv -le {hi}", blk)
        # A restored VF curve (from the user-writable state file) never raises a point above the core limit.
        self.assertIn(f"[Math]::Min([Math]::Min($maxKHz, {hl.HW_LIMITS['gpu_core_offset_mhz'][1] * 1000}), [int]$wantVf[$i])", blk)

    def test_wmi_custom_set_ranges(self):
        blk = self.block("wmi-custom-set")
        for key, var in (("cpu_pl2_watts", "CpuPl2"), ("cpu_pl1_watts", "CpuPl1"), ("cpu_cross_load_watts", "CpuCross"),
                         ("cpu_temp_limit_c", "CpuTemp"), ("gpu_temp_limit_c", "GpuTemp")):
            lo, hi = hl.HW_LIMITS[key]
            with self.subTest(key=key):
                self.assertRegex(blk, rf"\${var} -ge {lo} -and \${var} -le {hi}\b")

    def test_wmi_restore_never_exceeds_the_maximum(self):
        blk = self.block("wmi-restore")
        for key, name, var in (("cpu_pl2_watts", "cpu_pl2", "CpuPl2"), ("cpu_pl1_watts", "cpu_pl1", "CpuPl1"),
                               ("cpu_cross_load_watts", "cpu_cross", "CpuCross"),
                               ("cpu_temp_limit_c", "cpu_temp_lim", "CpuTemp"), ("gpu_temp_limit_c", "gpu_temp_lim", "GpuTemp")):
            with self.subTest(key=key):
                self.assertRegex(blk, rf"{name}\s*=\s*@\(\${var}, {hl.HW_LIMITS[key][1]}\)")

    def test_ec_writes_need_an_allowed_machine_type(self):
        blk = self.block("wmi-custom-set")
        self.assertIn("ec_model_not_allowed", blk)
        self.assertLess(blk.index("ec_model_not_allowed"), blk.index("Set-Restorable cpu_pl2"))
        default = re.search(r'\[string\]\$EcMachineTypes = "([^"]*)"', self.ps1).group(1)
        self.assertEqual(default.split(","), list(hl.DEFAULT_EC_MACHINE_TYPES))


class UiUsesTheSameLimitsTests(unittest.TestCase):
    """The Control Center's defaults (before the first telemetry reply) and slider bounds match HW_LIMITS."""

    def test_csharp_defaults(self):
        cs = (REPO / "Services" / "DaemonClient.cs").read_text(encoding="utf-8-sig")
        block = cs[cs.index("public static class HardwareLimits"):]
        block = block[:block.index("};")]
        found = {k: (int(lo), int(hi)) for k, lo, hi in re.findall(r'\["(\w+)"\] = \((-?\d+), (-?\d+)\)', block)}
        self.assertEqual(found, dict(hl.HW_LIMITS))

    def test_xaml_slider_bounds(self):
        xaml = (REPO / "UI" / "MainWindow.xaml").read_text(encoding="utf-8-sig")
        for name, key in (("SldGpuCoreOc", "gpu_core_offset_mhz"), ("SldGpuMemOc", "gpu_mem_offset_mhz"),
                          ("SldCpuPl2", "cpu_pl2_watts"), ("SldCpuPl1", "cpu_pl1_watts"),
                          ("SldCpuCross", "cpu_cross_load_watts"), ("SldCpuTempLim", "cpu_temp_limit_c"),
                          ("SldGpuTempLim", "gpu_temp_limit_c")):
            m = re.search(rf'x:Name="{name}"[^>]*Minimum="(-?\d+)" Maximum="(-?\d+)"', xaml)
            with self.subTest(slider=name):
                self.assertIsNotNone(m)
                self.assertEqual((int(m.group(1)), int(m.group(2))), hl.HW_LIMITS[key])

    def test_per_game_offsets_are_validated_before_saving(self):
        cs = (REPO / "UI" / "MainWindow.xaml.cs").read_text(encoding="utf-8-sig")
        handler = cs[cs.index("private async void SaveGameProfile_Click"):]
        handler = handler[:handler.index("\n    }\n")]
        self.assertNotIn("int.TryParse(TxtProf", handler, "a parse failure must not silently become 0")
        self.assertIn('TryReadOffsetMhz(TxtProfCoreMhz, "gpu_core_offset_mhz"', handler)
        self.assertIn('TryReadOffsetMhz(TxtProfMemMhz, "gpu_mem_offset_mhz"', handler)
        self.assertLess(handler.index("TryReadOffsetMhz"), handler.index("ApplyProfileForSelectedAsync"))


class TelemetryHwArgumentTests(unittest.TestCase):
    def test_only_in_range_ec_values_reach_the_helper(self):
        import gaming_telemetry_hw as hw
        with mock.patch.object(hw, "_call_hw_helper", return_value={"ok": True}) as call:
            hw.set_wmi_custom_limits(pl2=400, pl1=150, cross=10, cpu_temp=100, gpu_temp=87, ec_machine_types=["83F5", "82WM"])
        args = call.call_args[0][0]
        self.assertIn("-CpuPl1", args)
        self.assertNotIn("-CpuPl2", args)
        self.assertNotIn("-CpuCross", args)
        self.assertEqual(args[args.index("-EcMachineTypes") + 1], "83F5,82WM")

    def test_empty_machine_type_list_writes_nothing(self):
        import gaming_telemetry_hw as hw
        with mock.patch.object(hw, "_call_hw_helper") as call:
            res = hw.set_wmi_custom_limits(pl2=150, ec_machine_types=[])
        call.assert_not_called()
        self.assertEqual(res["error"], "ec_model_not_allowed")


_AGENT_TMP = tempfile.TemporaryDirectory(prefix="gme-hwlimits-agent-")
_AGENT_ENV = {
    "GME_CONFIG_DIR": str(Path(_AGENT_TMP.name) / "config"),
    "GME_STATE_DIR": str(Path(_AGENT_TMP.name) / "state"),
    "GME_SKIP_PIPE": "1",
    "GME_SKIP_HARDWARE": "1",
    "GME_SKIP_PROXY": "1",
}


def tearDownModule():
    _AGENT_TMP.cleanup()


class AgentGateTests(_PolicyFileMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, _AGENT_ENV)
        p.start()
        self.addCleanup(p.stop)
        import gme_agent_server as agent
        self.agent = agent
        Path(_AGENT_ENV["GME_CONFIG_DIR"]).mkdir(parents=True, exist_ok=True)
        self.ctrl = agent.GmeAgentController(engine=None)

    def test_agent_server_uses_the_shared_table(self):
        self.assertIs(self.agent.OC_SAFETY_CEILINGS, hl.HW_LIMITS)

    def test_config_json_cannot_opt_in(self):
        cfg = {"agent": {"agent_allow_oc": True}, "agent_allow_oc": True}
        self.assertFalse(self.agent.get_agent_cfg(cfg)["agent_allow_oc"])
        self.write_policy({"agent_allow_oc": True})
        self.assertTrue(self.agent.get_agent_cfg({"agent": {"agent_allow_oc": False}})["agent_allow_oc"])

    def test_top_level_agent_keys_are_not_honoured(self):
        ag = self.agent.get_agent_cfg({"agent": {"agent_mcp_enabled": True}, "agent_mcp_enabled": False}, honor_env=False)
        self.assertTrue(ag["agent_mcp_enabled"])

    def test_godmode_needs_the_opt_in_and_confirm(self):
        ok, _, err = self.ctrl._validate_actions_patch({"power_mode": "godmode"}, {}, confirm=True)
        self.assertFalse(ok)
        self.assertIn("agent_allow_oc", err)
        self.write_policy({"agent_allow_oc": True})
        ok, _, err = self.ctrl._validate_actions_patch({"power_mode": "godmode"}, {}, confirm=False)
        self.assertFalse(ok)
        ok, clean, _ = self.ctrl._validate_actions_patch({"power_mode": "godmode"}, {}, confirm=True)
        self.assertTrue(ok)
        self.assertEqual(clean["power_mode"], "godmode")
        ok, _, _ = self.ctrl._validate_actions_patch({"power_mode": "extreme"}, {})
        self.assertTrue(ok, "other power modes stay ungated")

    def test_gme_config_cannot_change_policy_keys(self):
        for updates in ({"agent": {"agent_allow_oc": False}}, {"agent": {"agent_allow_oc": True}},
                        {"allow_hardware_tuning": True}, {"ec_machine_types": ["ABCD"]}):
            with self.subTest(updates=updates):
                ok, res = self.ctrl.tool_config({"action": "set", "updates": updates})
                self.assertFalse(ok)
                self.assertEqual(res["error"], "human_edit_required")


class _FakeEngine:
    """Stands in for the daemon engine behind GmeAgentController: records pipe commands, never touches hardware."""

    def __init__(self, live_oc):
        self.cfg = {}
        self.live_oc = live_oc
        self.commands = []

    def handle_command(self, cmd):
        self.commands.append(cmd)
        if cmd == "gpu-oc-get":
            return self.live_oc
        return {"ok": True}


class LiveOcMergeTests(_PolicyFileMixin, unittest.TestCase):
    """gme_oc_profile target=live keeps the live value of every offset it was not given (COR-13)."""

    def setUp(self):
        super().setUp()
        env = dict(_AGENT_ENV)
        env.pop("GME_SKIP_HARDWARE")
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("GME_SKIP_HARDWARE", None)
        import gme_agent_server as agent
        self.agent = agent
        self.write_policy({"agent_allow_oc": True})

    def call(self, live_oc, **args):
        eng = _FakeEngine(live_oc)
        ctrl = self.agent.GmeAgentController(engine=eng)
        ok, res = ctrl.tool_oc_profile(dict({"action": "set", "target": "live", "confirm": True}, **args))
        return ok, res, eng.commands

    def test_unspecified_offsets_keep_their_live_values(self):
        ok, res, cmds = self.call({"ok": True, "core_mhz": 120, "mem_mhz": 800, "volt_cap_mv": 950},
                                  gpu_core_offset_mhz=150)
        self.assertTrue(ok, res)
        self.assertEqual(cmds, ["gpu-oc-get", "gpu-oc-set 150 800 950"])
        self.assertEqual(res["kept_from_live"], {"gpu_mem_offset_mhz": 800, "gpu_volt_cap_mv": 950})

    def test_all_values_given_needs_no_read(self):
        ok, _, cmds = self.call(None, gpu_core_offset_mhz=100, gpu_mem_offset_mhz=0, gpu_volt_cap_mv=0)
        self.assertTrue(ok)
        self.assertEqual(cmds, ["gpu-oc-set 100 0 0"])

    def test_unreadable_live_state_writes_nothing(self):
        ok, res, cmds = self.call({"ok": False, "error": "NvAPIWrapper.dll not found"}, gpu_mem_offset_mhz=500)
        self.assertFalse(ok)
        self.assertEqual(res["error"], "live_oc_state_unavailable")
        self.assertEqual(cmds, ["gpu-oc-get"])

    def test_reset_writes_stock_without_reading(self):
        eng = _FakeEngine(None)
        ok, _ = self.agent.GmeAgentController(engine=eng).tool_oc_profile(
            {"action": "reset", "target": "live", "confirm": True})
        self.assertTrue(ok)
        self.assertIn("gpu-oc-set 0 0 0", eng.commands)
        self.assertNotIn("gpu-oc-get", eng.commands)


class HelperVfCapTests(unittest.TestCase):
    def test_no_cap_always_means_an_uncapped_curve(self):
        ps1 = (REPO / "daemon" / "gaming_hw_helper.ps1").read_text(encoding="utf-8-sig")
        blk = ps1[ps1.index('if ($Action -eq "gpu-oc-set")'):]
        # The reset branch must not depend on the offsets being zero (a stale cap would stay active).
        self.assertNotIn("elseif ($safeCore -eq 0 -and $safeMem -eq 0)", blk)
        cap_branch = blk.index("} elseif ($safeCap -gt 0) {")
        self.assertIn("} else {", blk[cap_branch:])
        self.assertIn("vf_reset = $vfReset", blk)


if __name__ == "__main__":
    unittest.main()
