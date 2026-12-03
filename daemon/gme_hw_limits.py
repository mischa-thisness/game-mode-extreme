"""
Game Mode Extreme -- the one table of hardware tuning limits, and the admin-only hardware policy.

Every path that can change GPU clocks or Lenovo EC limits goes through these limits: the agent API
(gme_agent_server), the lockdown engine when it applies a profile from config.json, and the Named Pipe
commands (gpu-oc-set, fan-fullspeed, vram-p0-lock). gaming_hw_helper.ps1 clamps to the same numbers as
a last line of defence; tests/test_hw_limits.py checks that its literals match this table.

config.json lives in the user profile, so any process running as the user can write it. Whether agents
may change OC/EC values at all, whether the daemon applies hardware tuning from config.json and the
pipe, and on which machine types EC power limits may be written are therefore read from
hardware-policy.json in the daemon's install directory (admin-only under %ProgramFiles%, written by
scripts\\install.ps1), never from config.json.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# (min, max) per tuning key. gpu_volt_cap_mv also accepts 0 (no cap / stock curve).
HW_LIMITS: Dict[str, Tuple[int, int]] = {
    "gpu_core_offset_mhz": (-250, 450),
    "gpu_mem_offset_mhz": (-500, 2000),
    "gpu_volt_cap_mv": (750, 1050),
    "cpu_pl2_watts": (60, 210),
    "cpu_pl1_watts": (50, 165),
    "cpu_cross_load_watts": (30, 105),
    "cpu_temp_limit_c": (85, 105),
    "gpu_temp_limit_c": (75, 87),
}

GPU_OC_KEYS = ("gpu_core_offset_mhz", "gpu_mem_offset_mhz", "gpu_volt_cap_mv")
EC_LIMIT_KEYS = ("cpu_pl2_watts", "cpu_pl1_watts", "cpu_cross_load_watts", "cpu_temp_limit_c", "gpu_temp_limit_c")
# Switches that make the daemon write GPU or EC state when a session starts.
HW_SWITCH_KEYS = ("gpu_oc_enabled", "custom_power_limits_enabled", "fan_full_speed", "lock_vram_p0")

POLICY_FILE_NAME = "hardware-policy.json"
# Lenovo machine types (Win32_ComputerSystem.Model prefix) on which EC power limits have been verified.
DEFAULT_EC_MACHINE_TYPES: Tuple[str, ...] = ("83F5",)
DEFAULT_POLICY: Dict[str, Any] = {
    # Agents (MCP / REST) may change GPU OC and EC limits, still only with confirm=true and within HW_LIMITS.
    "agent_allow_oc": False,
    # The daemon applies GPU OC, EC limits, fan full speed and the VRAM P0 lock from config.json profiles
    # and from the pipe commands. false: it never does (resetting to stock stays allowed).
    "allow_hardware_tuning": True,
    # Machine types on which custom EC power/temperature limits may be written.
    "ec_machine_types": list(DEFAULT_EC_MACHINE_TYPES),
}
_MACHINE_TYPE_RE = re.compile(r"^[A-Za-z0-9]{2,16}$")

# Tests point this at a temporary file. Never derived from an environment variable: the elevated
# daemon inherits the user's environment.
POLICY_FILE: Path = Path(__file__).resolve().parent / POLICY_FILE_NAME
# The file next to the modules is only trusted where only administrators can write it (the install directory
# under Program Files). Next to a checkout or a per-user copy (e.g. the standalone MCP server run from the repo)
# any process running as the user could plant agent_allow_oc=true there, so the safe defaults apply instead.
_DEFAULT_POLICY_FILE: Path = POLICY_FILE
_policy_cache: Dict[str, Any] = {"key": None, "policy": None}


def _policy_location_trusted(path: Path) -> bool:
    if Path(path) != _DEFAULT_POLICY_FILE:
        return True  # explicitly configured (tests, self-test)
    try:
        import gme_paths
        return bool(gme_paths.is_protected_location(Path(path).parent))
    except Exception:
        return False


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and abs(value) < 1e9:
        return int(round(value))
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def clamp(key: str, value: Any) -> Optional[int]:
    """`value` limited to HW_LIMITS[key]. A voltage cap outside its range means no cap (0), the safe
    direction; None when the value is not a number."""
    iv = _as_int(value)
    if iv is None:
        return None
    lo, hi = HW_LIMITS[key]
    if key == "gpu_volt_cap_mv":
        return iv if lo <= iv <= hi else 0
    return max(lo, min(hi, iv))


def in_range(key: str, value: int) -> bool:
    lo, hi = HW_LIMITS[key]
    if key == "gpu_volt_cap_mv" and value == 0:
        return True
    return lo <= value <= hi


def sanitize_tuning(tuning: Dict[str, Any], policy: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], List[str]]:
    """Copy of a resolved tuning block that respects the hardware policy and HW_LIMITS.

    Out-of-range numbers are clamped and unusable ones dropped (the daemon's defaults then apply);
    with allow_hardware_tuning=false every switch in HW_SWITCH_KEYS is turned off. Returns the copy and
    one note per change, for the log."""
    pol = policy if policy is not None else load_policy()
    out = dict(tuning or {})
    notes: List[str] = []
    if not pol.get("allow_hardware_tuning", True):
        for k in HW_SWITCH_KEYS:
            if out.get(k):
                out[k] = False
                notes.append(f"{k} ignored (hardware policy: allow_hardware_tuning=false)")
    for k in HW_LIMITS:
        if k not in out or out[k] is None:
            continue
        raw = out[k]
        v = clamp(k, raw)
        if v is None:
            out.pop(k)
            notes.append(f"{k}={raw!r} is not a number; ignored")
            continue
        if v != _as_int(raw):
            notes.append(f"{k} {raw!r} -> {v} (limit {HW_LIMITS[k][0]}..{HW_LIMITS[k][1]})")
        out[k] = v
    return out, notes


def effective_limits(driver_oc: Optional[Dict[str, Any]] = None) -> Dict[str, List[int]]:
    """HW_LIMITS narrowed to the delta range the NVIDIA driver reports (gpu-oc-get core_min/core_max,
    mem_min/mem_max), as [min, max] lists for JSON."""
    out = {k: [lo, hi] for k, (lo, hi) in HW_LIMITS.items()}
    if isinstance(driver_oc, dict) and driver_oc.get("ok"):
        for key, lo_name, hi_name in (("gpu_core_offset_mhz", "core_min", "core_max"),
                                      ("gpu_mem_offset_mhz", "mem_min", "mem_max")):
            d_lo, d_hi = _as_int(driver_oc.get(lo_name)), _as_int(driver_oc.get(hi_name))
            if d_lo is None or d_hi is None or d_lo > d_hi:
                continue
            lo, hi = max(out[key][0], d_lo), min(out[key][1], d_hi)
            if lo <= 0 <= hi:
                out[key] = [lo, hi]
    return out


def _clean_policy(raw: Any) -> Dict[str, Any]:
    pol = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULT_POLICY.items()}
    if not isinstance(raw, dict):
        return pol
    if isinstance(raw.get("agent_allow_oc"), bool):
        pol["agent_allow_oc"] = raw["agent_allow_oc"]
    if isinstance(raw.get("allow_hardware_tuning"), bool):
        pol["allow_hardware_tuning"] = raw["allow_hardware_tuning"]
    types = raw.get("ec_machine_types")
    if isinstance(types, list):
        pol["ec_machine_types"] = [t.strip() for t in types if isinstance(t, str) and _MACHINE_TYPE_RE.match(t.strip())]
    return pol


def load_policy() -> Dict[str, Any]:
    """The hardware policy (defaults when the file is missing, unreadable or not in an admin-only location).
    Cached by mtime/size, so the
    per-request HTTP check does not re-parse it."""
    path = POLICY_FILE
    try:
        st = os.stat(path)
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        key = (str(path), None, None)
    if _policy_cache["key"] == key and _policy_cache["policy"] is not None:
        return dict(_policy_cache["policy"], ec_machine_types=list(_policy_cache["policy"]["ec_machine_types"]))
    raw = None
    if key[1] is not None and _policy_location_trusted(path):
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except Exception:
            raw = None
    pol = _clean_policy(raw)
    _policy_cache["key"] = key
    _policy_cache["policy"] = pol
    return dict(pol, ec_machine_types=list(pol["ec_machine_types"]))


def policy_location() -> str:
    return str(POLICY_FILE)
