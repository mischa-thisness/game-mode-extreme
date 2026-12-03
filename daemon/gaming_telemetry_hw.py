"""
Game Mode Extreme v3 — Hardware Telemetry, Overclocking, Arrow Lake Core Scheduling,
Standby RAM Purge, Per-Game Profile Resolution, Zero-Injection Kernel ETW PresentMon
FPS/Latency Collector & Black Box Session Flight Recorder.
"""

from array import array
from collections import Counter, deque
import ctypes
from ctypes import wintypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gme_hw_limits as hw_limits
import gme_paths
import gme_safe_io as safe_io
import gme_win32 as win32
import gaming_auto_classifier as auto_clf

USERPROFILE = Path(os.environ.get("USERPROFILE") or str(Path.home()))
SESSIONS_DIR = USERPROFILE / ".local" / "state" / "gaming-mode" / "sessions"
LIVE_CHECKPOINT_FILE = USERPROFILE / ".local" / "state" / "gaming-mode" / "active_live_session.json"
HW_HELPER_PS1 = gme_paths.HW_HELPER_PS1
LLT_EXE = r"C:\Program Files\LenovoLegionToolkit\llt.exe"

CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
HIGH_PRIORITY_CLASS = 0x00000080
PROCESS_SET_INFORMATION = 0x0200

PRESENTMON_CANDIDATES = [
    r"C:\Program Files (x86)\RivaTuner Statistics Server\Plugins\Client\PresentMonDataProvider\PresentMon-2.3.1-x64.exe",
    r"C:\Program Files\NVIDIA Corporation\FrameViewSDK\bin\PresentMon_x64.exe",
    r"C:\Program Files (x86)\RivaTuner Statistics Server\Plugins\Client\PresentMonDataProvider\PresentMon-1.10.0-x64.exe",
]
PRESENTMON_SESSION_NAME = "LegionGameModeExtreme"
PRESENTMON_EXCLUDES = [
    "dwm.exe",
    "explorer.exe",
    "csrss.exe",
    "SearchHost.exe",
    "ShellExperienceHost.exe",
    "StartMenuExperienceHost.exe",
    "ApplicationFrameHost.exe",
    "TextInputHost.exe",
    "SystemSettings.exe",
    "LockApp.exe",
    "GameModeExtreme.exe",
    "steam.exe",
    "steamwebhelper.exe",
    "GameOverlayUI.exe",
    "EpicGamesLauncher.exe",
    "EpicWebHelper.exe",
    "Antigravity.exe",
    "Code.exe",
    "WindowsTerminal.exe",
    "chrome.exe",
    "msedge.exe",
    "Beeper.exe",
    "Raycast.exe",
    "1Password.exe",
    "Lenovo Legion Toolkit.exe",
    "Hex.exe",
    "SpaceWin.exe",
    "spacewin-daemon.exe",
    "BeamWin.exe",
    "WarpKMWin.exe",
    "KeySightWin.exe",
    "DeskLuxWin.exe",
    "PixelWin.exe",
    "PowerToys.exe",
    "PowerToys.Peek.UI.exe",
    "PowerToys.PowerLauncher.exe",
    "PresentMon-2.3.1-x64.exe",
    "PresentMon_x64.exe",
]
PRESENTMON_EXCLUDE_SET = {e.lower() for e in PRESENTMON_EXCLUDES}

# Background telemetry threads report failures through this sink. The daemon installs its own log()
# with set_log_sink(); without one (tests, the agent server's self-test) messages are dropped.
_log_sink = None


def set_log_sink(fn):
    global _log_sink
    _log_sink = fn


def _tlog(msg: str):
    sink = _log_sink
    if sink is None:
        return
    try:
        sink(msg)
    except Exception:
        pass

# Clean non-disruptive base for Light Multitask profiles: keeps Chrome, Antigravity,
# Hex, Beeper, 1Password, Raycast, SpaceWin, PowerToys, dual monitors, Beam audio,
# Tailscale VPN, Windows key & touchpad untouched, while applying power mode + telemetry.
LIGHT_MULTITASK_ACTIONS = {
    "power_mode": "balance",
    "restore_power_mode": True,
    "pause_tailscale_exit_node": False,
    "pause_hex": False,
    "disable_internal_display": False,
    "stop_apollo": False,
    "stop_warpkm": False,
    "stop_keysight": False,
    "stop_desklux": False,
    "stop_pixelwin": False,
    "stop_beam": False,
    "switch_audio_to_headphones": False,
    "stop_antigravity": False,
    "stop_powertoys": False,
    "stop_spacewin": False,
    "stop_raycast": False,
    "stop_1password": False,
    "stop_beeper": False,
    "stop_chrome": False,
    "stop_wsearch": False,
    "stop_adb": False,
    "stop_cross_device": False,
    "restore_all_on_exit": True,
}

LIGHT_MULTITASK_TUNING = {
    "gpu_oc_enabled": False,
    "gpu_core_offset_mhz": 0,
    "gpu_mem_offset_mhz": 0,
    "gpu_volt_cap_mv": 0,
    "lock_vram_p0": False,
    "custom_power_limits_enabled": False,
    "fan_full_speed": False,
    "lock_win_key": False,
    "lock_touchpad": False,
    "purge_standby_ram": False,
    "boost_game_priority": False,
    "pin_launchers_to_ecores": False,
}

# Shared DLL instances and common prototypes (OpenProcess, token privileges, NtSet/QuerySystemInformation).
kernel32 = win32.kernel32
advapi32 = win32.advapi32
ntdll = win32.ntdll

kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.SetPriorityClass.restype = wintypes.BOOL
kernel32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
kernel32.SetProcessAffinityMask.restype = wintypes.BOOL
kernel32.GetLogicalProcessorInformationEx.argtypes = [wintypes.INT, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetLogicalProcessorInformationEx.restype = wintypes.BOOL
kernel32.GetSystemTimes.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
kernel32.GetSystemTimes.restype = wintypes.BOOL
kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.c_void_p]
kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL

LUID_HW = win32.LUID
LUID_AND_ATTR_HW = win32.LUID_AND_ATTRIBUTES
TOKEN_PRIVS_HW = win32.TOKEN_PRIVILEGES


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("IdleTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("DpcTime", ctypes.c_longlong),
        ("InterruptTime", ctypes.c_longlong),
        ("InterruptCount", ctypes.c_ulong),
    ]


def _run_hidden(cmd, timeout=12, env=None):
    try:
        if env is None:
            env = gme_paths.elevated_child_env()  # never the user's own environment in an elevated child
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW, env=env)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# RAM & One-Shot Standby List Purge + Arrow Lake Per-Core CPU & DPC Telemetry
# ---------------------------------------------------------------------------

def get_ram_info() -> dict:
    ms = MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
        total_mb = round(ms.ullTotalPhys / (1024 * 1024), 1)
        avail_mb = round(ms.ullAvailPhys / (1024 * 1024), 1)
        return {
            "total_mb": total_mb,
            "avail_mb": avail_mb,
            "used_mb": round(total_mb - avail_mb, 1),
            "load_pct": int(ms.dwMemoryLoad),
        }
    return {"total_mb": 0.0, "avail_mb": 0.0, "used_mb": 0.0, "load_pct": 0}


def purge_standby_ram() -> dict:
    """One-shot Windows Standby List purge right at game launch (NtSetSystemInformation 80, cmd=4)."""
    before = get_ram_info()
    h_tok = wintypes.HANDLE()
    if advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0028, ctypes.byref(h_tok)):
        try:
            luid = LUID_HW()
            if advapi32.LookupPrivilegeValueW(None, "SeProfileSingleProcessPrivilege", ctypes.byref(luid)):
                tp = TOKEN_PRIVS_HW(1, (LUID_AND_ATTR_HW(luid, 2),))
                advapi32.AdjustTokenPrivileges(h_tok, False, ctypes.byref(tp), 0, None, None)
        finally:
            kernel32.CloseHandle(h_tok)

    cmd = ctypes.c_int(4)  # MemoryPurgeStandbyList
    status = ntdll.NtSetSystemInformation(80, ctypes.byref(cmd), ctypes.sizeof(cmd))
    after = get_ram_info()
    freed = max(0.0, round(after["avail_mb"] - before["avail_mb"], 1))
    return {
        "ok": (status == 0),
        "ntstatus": f"0x{status & 0xFFFFFFFF:08X}",
        "freed_mb": freed,
        "avail_before_mb": before["avail_mb"],
        "avail_after_mb": after["avail_mb"],
    }


# ---------------------------------------------------------------------------
# Arrow Lake Hybrid Core Topology (P-Cores vs E-Cores) & Scheduling
# ---------------------------------------------------------------------------

_cached_topology = None


def get_core_topology() -> dict:
    global _cached_topology
    if _cached_topology is not None:
        return _cached_topology
    length = wintypes.DWORD(0)
    kernel32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(length))
    if length.value == 0:
        return {"p_count": 0, "e_count": 0, "p_mask": 0, "e_mask": 0, "all_mask": 0}
    buf = (ctypes.c_byte * length.value)()
    if not kernel32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(length)):
        return {"p_count": 0, "e_count": 0, "p_mask": 0, "e_mask": 0, "all_mask": 0}
    raw = bytes(buf)
    p_mask = 0
    e_mask = 0
    p_cnt = 0
    e_cnt = 0
    off = 0
    while off + 40 <= len(raw):
        rel = int.from_bytes(raw[off:off + 4], "little")
        sz = int.from_bytes(raw[off + 4:off + 8], "little")
        if sz <= 0:
            break
        if rel == 0:
            eff = raw[off + 9]
            mask = int.from_bytes(raw[off + 32:off + 40], "little")
            if eff > 0:
                p_mask |= mask
                p_cnt += 1
            else:
                e_mask |= mask
                e_cnt += 1
        off += sz
    _cached_topology = {
        "p_count": p_cnt,
        "e_count": e_cnt,
        "p_mask": p_mask,
        "e_mask": e_mask,
        "all_mask": p_mask | e_mask,
    }
    return _cached_topology


class CpuUtilSampler:
    """
    Zero-cost (<0.02 ms) per-core CPU sampler via NtQuerySystemInformation(SPPI).
    Computes total CPU%, Arrow Lake P-core avg & peak single-P-core %, E-core avg %, and kernel DPC+ISR %.
    """
    def __init__(self):
        self._prev_sppi = None
        self._prev_sys = None
        self._ncpu = max(1, os.cpu_count() or 24)
        self._topo = get_core_topology()

    @staticmethod
    def _ft(ft: FILETIME) -> int:
        return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)

    def sample_detailed(self) -> dict:
        arr = (SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION * self._ncpu)()
        ret = wintypes.ULONG(0)
        st = ntdll.NtQuerySystemInformation(8, arr, ctypes.sizeof(arr), ctypes.byref(ret))
        if st == 0 and ret.value >= ctypes.sizeof(SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION):
            n = min(self._ncpu, ret.value // ctypes.sizeof(SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION))
            cur = [
                (arr[i].IdleTime, arr[i].KernelTime, arr[i].UserTime, arr[i].DpcTime, arr[i].InterruptTime)
                for i in range(n)
            ]
            if self._prev_sppi is None or len(self._prev_sppi) != n:
                self._prev_sppi = cur
                return {"cpu_pct": 0.0, "p_avg_pct": 0.0, "p_max_pct": 0.0, "e_avg_pct": 0.0, "dpc_isr_pct": 0.0}
            p_mask = self._topo.get("p_mask", 0)
            e_mask = self._topo.get("e_mask", 0)
            all_loads = []
            p_loads = []
            e_loads = []
            tot_all = 0
            tot_dpc_isr = 0
            for i in range(n):
                di = cur[i][0] - self._prev_sppi[i][0]
                dk = cur[i][1] - self._prev_sppi[i][1]
                du = cur[i][2] - self._prev_sppi[i][2]
                dd = cur[i][3] - self._prev_sppi[i][3]
                dirq = cur[i][4] - self._prev_sppi[i][4]
                tot = dk + du
                if tot > 0:
                    busy = max(0, tot - di)
                    pct = min(100.0, max(0.0, (busy * 100.0) / tot))
                    tot_all += tot
                    tot_dpc_isr += max(0, dd) + max(0, dirq)
                else:
                    pct = 0.0
                all_loads.append(pct)
                if p_mask & (1 << i):
                    p_loads.append(pct)
                elif e_mask & (1 << i):
                    e_loads.append(pct)
            self._prev_sppi = cur
            cpu_pct = round(sum(all_loads) / len(all_loads), 1) if all_loads else 0.0
            p_avg = round(sum(p_loads) / len(p_loads), 1) if p_loads else cpu_pct
            p_max = round(max(p_loads), 1) if p_loads else cpu_pct
            e_avg = round(sum(e_loads) / len(e_loads), 1) if e_loads else 0.0
            dpc_pct = round(min(100.0, (tot_dpc_isr * 100.0) / tot_all), 2) if tot_all > 0 else 0.0
            return {
                "cpu_pct": cpu_pct,
                "p_avg_pct": p_avg,
                "p_max_pct": p_max,
                "e_avg_pct": e_avg,
                "dpc_isr_pct": dpc_pct,
            }

        # Fallback to GetSystemTimes
        idle, kern, user = FILETIME(), FILETIME(), FILETIME()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            return {"cpu_pct": 0.0, "p_avg_pct": 0.0, "p_max_pct": 0.0, "e_avg_pct": 0.0, "dpc_isr_pct": 0.0}
        cur = (self._ft(idle), self._ft(kern), self._ft(user))
        if self._prev_sys is None:
            self._prev_sys = cur
            return {"cpu_pct": 0.0, "p_avg_pct": 0.0, "p_max_pct": 0.0, "e_avg_pct": 0.0, "dpc_isr_pct": 0.0}
        d_idle = cur[0] - self._prev_sys[0]
        d_kern = cur[1] - self._prev_sys[1]
        d_user = cur[2] - self._prev_sys[2]
        self._prev_sys = cur
        total = d_kern + d_user
        pct = round(min(100.0, max(0.0, (max(0, total - d_idle) * 100.0) / total)), 1) if total > 0 else 0.0
        return {"cpu_pct": pct, "p_avg_pct": pct, "p_max_pct": pct, "e_avg_pct": 0.0, "dpc_isr_pct": 0.0}

    def sample_pct(self) -> float:
        return self.sample_detailed()["cpu_pct"]


def set_process_priority_high(pids: list) -> list:
    boosted = []
    for pid in pids:
        h = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, int(pid))
        if h:
            try:
                if kernel32.SetPriorityClass(h, HIGH_PRIORITY_CLASS):
                    boosted.append(int(pid))
            finally:
                kernel32.CloseHandle(h)
    return boosted


def pin_pids_to_mask(pids: list, mask: int) -> list:
    if not mask:
        return []
    pinned = []
    for pid in pids:
        h = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, int(pid))
        if h:
            try:
                if kernel32.SetProcessAffinityMask(h, ctypes.c_size_t(mask)):
                    pinned.append(int(pid))
            finally:
                kernel32.CloseHandle(h)
    return pinned


# ---------------------------------------------------------------------------
# Native Direct NVML Monitor (Zero Subprocesses, 0.017 ms per sample!)
# ---------------------------------------------------------------------------

class _NvmlMemInfo(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _NvmlMemInfoV2(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint),
        ("total", ctypes.c_ulonglong),
        ("reserved", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


class _NvmlUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class NvmlMonitor:
    def __init__(self):
        self._nvml = None
        self._handle = ctypes.c_void_p()
        self._ok = False
        self._has_mem_v2 = False
        self._init()

    def _init(self):
        try:
            # Load by absolute path: a bare name would also be searched next to the interpreter.
            nvml_path = gme_paths.find_nvml_dll()
            if not nvml_path:
                raise OSError("nvml.dll not found in System32 or the NVIDIA NVSMI directory")
            nv = ctypes.WinDLL(nvml_path)
            nv.nvmlInit_v2.restype = ctypes.c_int
            nv.nvmlShutdown.restype = ctypes.c_int
            nv.nvmlDeviceGetHandleByIndex_v2.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
            nv.nvmlDeviceGetHandleByIndex_v2.restype = ctypes.c_int
            nv.nvmlDeviceGetTemperature.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetTemperature.restype = ctypes.c_int
            nv.nvmlDeviceGetPowerUsage.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetPowerUsage.restype = ctypes.c_int
            nv.nvmlDeviceGetEnforcedPowerLimit.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetEnforcedPowerLimit.restype = ctypes.c_int
            nv.nvmlDeviceGetTotalEnergyConsumption.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulonglong)]
            nv.nvmlDeviceGetTotalEnergyConsumption.restype = ctypes.c_int
            nv.nvmlDeviceGetClockInfo.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetClockInfo.restype = ctypes.c_int
            nv.nvmlDeviceGetMaxClockInfo.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetMaxClockInfo.restype = ctypes.c_int
            nv.nvmlDeviceSetMemoryLockedClocks.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
            nv.nvmlDeviceSetMemoryLockedClocks.restype = ctypes.c_int
            nv.nvmlDeviceResetMemoryLockedClocks.argtypes = [ctypes.c_void_p]
            nv.nvmlDeviceResetMemoryLockedClocks.restype = ctypes.c_int
            nv.nvmlDeviceGetMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_NvmlMemInfo)]
            nv.nvmlDeviceGetMemoryInfo.restype = ctypes.c_int
            if hasattr(nv, "nvmlDeviceGetMemoryInfo_v2"):
                nv.nvmlDeviceGetMemoryInfo_v2.argtypes = [ctypes.c_void_p, ctypes.POINTER(_NvmlMemInfoV2)]
                nv.nvmlDeviceGetMemoryInfo_v2.restype = ctypes.c_int
                self._has_mem_v2 = True
            nv.nvmlDeviceGetUtilizationRates.argtypes = [ctypes.c_void_p, ctypes.POINTER(_NvmlUtil)]
            nv.nvmlDeviceGetUtilizationRates.restype = ctypes.c_int
            nv.nvmlDeviceGetCurrentClocksEventReasons.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulonglong)]
            nv.nvmlDeviceGetCurrentClocksEventReasons.restype = ctypes.c_int
            nv.nvmlDeviceGetPerformanceState.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetPerformanceState.restype = ctypes.c_int
            nv.nvmlDeviceGetCurrPcieLinkGeneration.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetCurrPcieLinkGeneration.restype = ctypes.c_int
            nv.nvmlDeviceGetCurrPcieLinkWidth.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetCurrPcieLinkWidth.restype = ctypes.c_int
            nv.nvmlDeviceGetEncoderUtilization.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetEncoderUtilization.restype = ctypes.c_int
            nv.nvmlDeviceGetDecoderUtilization.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
            nv.nvmlDeviceGetDecoderUtilization.restype = ctypes.c_int
            if nv.nvmlInit_v2() == 0 and nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self._handle)) == 0:
                self._nvml = nv
                self._ok = True
        except Exception:
            self._ok = False

    def _read_raw(self):
        temp = ctypes.c_uint(0)
        pwr = ctypes.c_uint(0)
        pl = ctypes.c_uint(0)
        gr = ctypes.c_uint(0)
        mem_clk = ctypes.c_uint(0)
        ut = _NvmlUtil()
        reasons = ctypes.c_ulonglong(0)
        pstate = ctypes.c_uint(15)
        pcie_gen = ctypes.c_uint(0)
        pcie_wid = ctypes.c_uint(0)
        enc = ctypes.c_uint(0)
        enc_p = ctypes.c_uint(0)
        dec = ctypes.c_uint(0)
        dec_p = ctypes.c_uint(0)

        rc_t = self._nvml.nvmlDeviceGetTemperature(self._handle, 0, ctypes.byref(temp))
        rc_p = self._nvml.nvmlDeviceGetPowerUsage(self._handle, ctypes.byref(pwr))
        rc_g = self._nvml.nvmlDeviceGetClockInfo(self._handle, 0, ctypes.byref(gr))
        self._nvml.nvmlDeviceGetClockInfo(self._handle, 2, ctypes.byref(mem_clk))
        rc_u = self._nvml.nvmlDeviceGetUtilizationRates(self._handle, ctypes.byref(ut))
        self._nvml.nvmlDeviceGetCurrentClocksEventReasons(self._handle, ctypes.byref(reasons))
        self._nvml.nvmlDeviceGetPerformanceState(self._handle, ctypes.byref(pstate))
        self._nvml.nvmlDeviceGetEnforcedPowerLimit(self._handle, ctypes.byref(pl))
        self._nvml.nvmlDeviceGetCurrPcieLinkGeneration(self._handle, ctypes.byref(pcie_gen))
        self._nvml.nvmlDeviceGetCurrPcieLinkWidth(self._handle, ctypes.byref(pcie_wid))
        self._nvml.nvmlDeviceGetEncoderUtilization(self._handle, ctypes.byref(enc), ctypes.byref(enc_p))
        self._nvml.nvmlDeviceGetDecoderUtilization(self._handle, ctypes.byref(dec), ctypes.byref(dec_p))

        vram_used_mb = 0.0
        vram_rsvd_mb = 0.0
        vram_total_mb = 0.0
        if self._has_mem_v2:
            mv2 = _NvmlMemInfoV2()
            mv2.version = (2 << 24) | ctypes.sizeof(_NvmlMemInfoV2)
            if self._nvml.nvmlDeviceGetMemoryInfo_v2(self._handle, ctypes.byref(mv2)) == 0:
                vram_used_mb = round(mv2.used / (1024 * 1024), 1)
                vram_rsvd_mb = round(mv2.reserved / (1024 * 1024), 1)
                vram_total_mb = round(mv2.total / (1024 * 1024), 1)
        if vram_total_mb == 0.0:
            mi = _NvmlMemInfo()
            if self._nvml.nvmlDeviceGetMemoryInfo(self._handle, ctypes.byref(mi)) == 0:
                vram_used_mb = round(mi.used / (1024 * 1024), 1)
                vram_total_mb = round(mi.total / (1024 * 1024), 1)

        return (rc_t, rc_p, rc_g, rc_u, temp.value, pwr.value, pl.value, gr.value, mem_clk.value,
                ut.gpu, ut.memory, vram_used_mb, vram_rsvd_mb, vram_total_mb, reasons.value,
                pstate.value, pcie_gen.value, pcie_wid.value, enc.value, dec.value)

    def get_energy_mj(self) -> int:
        if not self._ok:
            return 0
        en = ctypes.c_ulonglong(0)
        try:
            if self._nvml.nvmlDeviceGetTotalEnergyConsumption(self._handle, ctypes.byref(en)) == 0:
                return int(en.value)
        except Exception:
            pass
        return 0

    def sample(self) -> dict:
        if not self._ok:
            return {"ok": False}
        try:
            vals = self._read_raw()
            rc_t, rc_p, rc_g, rc_u = vals[0], vals[1], vals[2], vals[3]
            # Auto-heal stale NVML handle after a GPU driver TDR reset
            if rc_t != 0 or (rc_p != 0 and rc_u != 0) or rc_g != 0:
                try:
                    self._nvml.nvmlShutdown()
                except Exception:
                    pass
                self._ok = False
                self._init()
                if not self._ok:
                    return {"ok": False}
                vals = self._read_raw()
            (_, _, _, _, temp, pwr, pl, gr, mem_clk, gpu_u, mem_u,
             vram_used, vram_rsvd, vram_total, r, pstate, pcie_gen, pcie_wid, enc, dec) = vals
            r = int(r)
            return {
                "ok": True,
                "gpu_temp_c": int(temp),
                "gpu_power_w": round(pwr / 1000.0, 1),
                "enforced_power_limit_w": round(pl / 1000.0, 1),
                "gpu_core_mhz": int(gr),
                "gpu_mem_mhz": int(mem_clk),
                "gpu_util_pct": int(gpu_u),
                "gpu_mem_util_pct": int(mem_u),
                "vram_used_mb": vram_used,
                "vram_reserved_mb": vram_rsvd,
                "vram_total_mb": vram_total,
                "pstate": int(pstate),
                "pcie_gen": int(pcie_gen),
                "pcie_width": int(pcie_wid),
                "nvenc_util_pct": int(enc),
                "nvdec_util_pct": int(dec),
                "throttle_mask": r,
                "is_idle": bool(r & 0x0001),
                "is_power_cap": bool(r & 0x0004),
                "is_hw_slowdown": bool(r & 0x0008) or bool(r & 0x0080),
                "is_sw_thermal": bool(r & 0x0020),
                "is_hw_thermal": bool(r & 0x0040),
                "is_thermal": bool(r & 0x0020) or bool(r & 0x0040),
                "is_sync_boost": bool(r & 0x0010),
            }
        except Exception:
            return {"ok": False}

    def lock_memory_p0(self) -> dict:
        """Locks GDDR7 memory clock to full P0 speed (WARNING: causes 125W fallback on RTX 5090 Laptop)."""
        if not self._ok:
            return {"ok": False, "error": "nvml unavailable"}
        try:
            max_mem = ctypes.c_uint(0)
            rc_m = self._nvml.nvmlDeviceGetMaxClockInfo(self._handle, 2, ctypes.byref(max_mem))
            target = int(max_mem.value) if (rc_m == 0 and max_mem.value >= 10000) else 14001
            rc = self._nvml.nvmlDeviceSetMemoryLockedClocks(self._handle, target, target)
            return {"ok": rc == 0, "locked_mhz": target, "rc": int(rc)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def reset_memory_lock(self) -> dict:
        if not self._ok:
            return {"ok": False, "error": "nvml unavailable"}
        try:
            rc = self._nvml.nvmlDeviceResetMemoryLockedClocks(self._handle)
            return {"ok": rc == 0, "rc": int(rc)}
        except Exception as e:
            return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# Zero-Injection Kernel ETW PresentMon Collector (E-Core Pinned, Pipe-Streamed)
# ---------------------------------------------------------------------------

def find_presentmon_exe() -> str:
    for p in PRESENTMON_CANDIDATES:
        if os.path.exists(p):
            return p
    return ""


def _parse_float(val: str):
    if not val or val == "NA" or val == "nan" or val == "NaN":
        return None
    try:
        v = float(val)
        return v if v == v else None  # guard NaN
    except Exception:
        return None


def _percentile_sorted(sorted_vals, pct: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    idx = min(n - 1, max(0, int(round((pct / 100.0) * (n - 1)))))
    return float(sorted_vals[idx])


class _ProcFrameBucket:
    """Compact per-process frame accumulator using C float arrays (<2 MB RAM even for hours of 240 FPS)."""
    MAX_STORED = 480000

    def __init__(self, app_name: str):
        self.app_name = app_name
        self.runtime = ""
        self.total_frames = 0
        self.sum_ft_ms = 0.0
        self.sum_disp_ft_ms = 0.0
        self.disp_frames = 0
        self.dropped_frames = 0
        self.sum_gpu_busy_ms = 0.0
        self.gpu_busy_n = 0
        self.sum_gpu_wait_ms = 0.0
        self.gpu_wait_n = 0
        self.sum_gpu_time_ms = 0.0
        self.gpu_time_n = 0
        self.sum_cpu_busy_ms = 0.0
        self.cpu_busy_n = 0
        self.sum_cpu_wait_ms = 0.0
        self.cpu_wait_n = 0
        self.sum_render_lat_ms = 0.0
        self.render_lat_n = 0
        self.sum_disp_lat_ms = 0.0
        self.disp_lat_n = 0
        self.sum_pc_lat_ms = 0.0
        self.pc_lat_n = 0
        self.sum_click_lat_ms = 0.0
        self.click_lat_n = 0
        self.sum_anim_err_ms = 0.0
        self.anim_err_n = 0
        self.tearing_allowed_n = 0
        self.indep_flip_n = 0
        self.present_modes = Counter()
        self.sync_intervals = Counter()

        # Compact C float arrays for exact percentiles
        self.fts = array("f")
        self.disp_lats = array("f")
        self.anim_errs = array("f")
        # Rolling window for instant (<3 ms) live 1s & live percentile readouts
        self.recent_fts = deque(maxlen=12000)
        self.sec_ft_sum = 0.0
        self.sec_ft_n = 0
        self.sec_disp_sum = 0.0
        self.sec_disp_n = 0
        self.sec_gpu_busy_sum = 0.0
        self.sec_gpu_busy_n = 0
        self.sec_cpu_busy_sum = 0.0
        self.sec_cpu_busy_n = 0
        self.sec_disp_lat_sum = 0.0
        self.sec_disp_lat_n = 0
        self.sec_pc_lat_sum = 0.0
        self.sec_pc_lat_n = 0
        self.sec_dropped = 0
        self.sec_fps_history = []  # 1s rolling FPS values for min/max FPS
        self._downsample_stride = 1
        self._sample_counter = 0

    def add_frame(
        self,
        runtime: str,
        present_mode: str,
        sync_interval: str,
        allows_tearing: str,
        ft_ms: float,
        disp_ft_ms,
        render_lat_ms,
        disp_lat_ms,
        pc_lat_ms,
        cpu_busy_ms,
        cpu_wait_ms,
        gpu_time_ms,
        gpu_busy_ms,
        gpu_wait_ms,
        anim_err_ms,
        click_lat_ms,
    ):
        if ft_ms <= 0.05 or ft_ms > 10000.0:
            return
        if runtime and not self.runtime:
            self.runtime = runtime
        self.total_frames += 1
        self.sum_ft_ms += ft_ms
        self.sec_ft_sum += ft_ms
        self.sec_ft_n += 1
        self.recent_fts.append(ft_ms)

        self._sample_counter += 1
        if len(self.fts) >= self.MAX_STORED:
            # Halve stored array cleanly and double stride to stay bounded <2 MB RAM
            self.fts = array("f", self.fts[::2])
            if self.disp_lats:
                self.disp_lats = array("f", self.disp_lats[::2])
            if self.anim_errs:
                self.anim_errs = array("f", self.anim_errs[::2])
            self._downsample_stride *= 2
        if (self._sample_counter % self._downsample_stride) == 0:
            self.fts.append(ft_ms)
            if disp_lat_ms is not None and 0.0 <= disp_lat_ms <= 5000.0:
                self.disp_lats.append(disp_lat_ms)
            if anim_err_ms is not None and abs(anim_err_ms) <= 5000.0:
                self.anim_errs.append(abs(anim_err_ms))

        if disp_ft_ms is not None and disp_ft_ms > 0.05 and disp_ft_ms <= 10000.0:
            self.disp_frames += 1
            self.sum_disp_ft_ms += disp_ft_ms
            self.sec_disp_sum += disp_ft_ms
            self.sec_disp_n += 1
        else:
            self.dropped_frames += 1
            self.sec_dropped += 1

        if present_mode:
            self.present_modes[present_mode] += 1
            if "Independent Flip" in present_mode or "Legacy Flip" in present_mode:
                self.indep_flip_n += 1
        if sync_interval:
            self.sync_intervals[sync_interval] += 1
        if allows_tearing == "1":
            self.tearing_allowed_n += 1

        if render_lat_ms is not None and 0.0 <= render_lat_ms <= 5000.0:
            self.sum_render_lat_ms += render_lat_ms
            self.render_lat_n += 1
        if disp_lat_ms is not None and 0.0 <= disp_lat_ms <= 5000.0:
            self.sum_disp_lat_ms += disp_lat_ms
            self.disp_lat_n += 1
            self.sec_disp_lat_sum += disp_lat_ms
            self.sec_disp_lat_n += 1
        if pc_lat_ms is not None and 0.0 < pc_lat_ms <= 5000.0:
            self.sum_pc_lat_ms += pc_lat_ms
            self.pc_lat_n += 1
            self.sec_pc_lat_sum += pc_lat_ms
            self.sec_pc_lat_n += 1
        if click_lat_ms is not None and 0.0 < click_lat_ms <= 5000.0:
            self.sum_click_lat_ms += click_lat_ms
            self.click_lat_n += 1
        if cpu_busy_ms is not None and 0.0 <= cpu_busy_ms <= 5000.0:
            self.sum_cpu_busy_ms += cpu_busy_ms
            self.cpu_busy_n += 1
            self.sec_cpu_busy_sum += cpu_busy_ms
            self.sec_cpu_busy_n += 1
        if cpu_wait_ms is not None and 0.0 <= cpu_wait_ms <= 5000.0:
            self.sum_cpu_wait_ms += cpu_wait_ms
            self.cpu_wait_n += 1
        if gpu_time_ms is not None and 0.0 <= gpu_time_ms <= 5000.0:
            self.sum_gpu_time_ms += gpu_time_ms
            self.gpu_time_n += 1
        if gpu_busy_ms is not None and 0.0 <= gpu_busy_ms <= 5000.0:
            self.sum_gpu_busy_ms += gpu_busy_ms
            self.gpu_busy_n += 1
            self.sec_gpu_busy_sum += gpu_busy_ms
            self.sec_gpu_busy_n += 1
        if gpu_wait_ms is not None and 0.0 <= gpu_wait_ms <= 5000.0:
            self.sum_gpu_wait_ms += gpu_wait_ms
            self.gpu_wait_n += 1
        if anim_err_ms is not None and abs(anim_err_ms) <= 5000.0:
            self.sum_anim_err_ms += abs(anim_err_ms)
            self.anim_err_n += 1

    def pop_interval_snapshot(self) -> dict:
        if self.sec_ft_n == 0 or self.sec_ft_sum <= 0:
            return {"fps": 0.0, "disp_fps": 0.0, "ft": 0.0, "gb": 0.0, "cb": 0.0, "dl": 0.0, "pl": 0.0, "drp": 0}
        avg_ft = self.sec_ft_sum / self.sec_ft_n
        fps = round(1000.0 / avg_ft, 1) if avg_ft > 0 else 0.0
        disp_fps = round(1000.0 / (self.sec_disp_sum / self.sec_disp_n), 1) if (self.sec_disp_n > 0 and self.sec_disp_sum > 0) else 0.0
        gb = round(self.sec_gpu_busy_sum / self.sec_gpu_busy_n, 2) if self.sec_gpu_busy_n > 0 else 0.0
        cb = round(self.sec_cpu_busy_sum / self.sec_cpu_busy_n, 2) if self.sec_cpu_busy_n > 0 else 0.0
        dl = round(self.sec_disp_lat_sum / self.sec_disp_lat_n, 1) if self.sec_disp_lat_n > 0 else 0.0
        pl = round(self.sec_pc_lat_sum / self.sec_pc_lat_n, 1) if self.sec_pc_lat_n > 0 else 0.0
        drp = self.sec_dropped
        if self.sec_ft_n >= 4 and fps > 1.0:
            self.sec_fps_history.append(fps)
        self.sec_ft_sum = 0.0
        self.sec_ft_n = 0
        self.sec_disp_sum = 0.0
        self.sec_disp_n = 0
        self.sec_gpu_busy_sum = 0.0
        self.sec_gpu_busy_n = 0
        self.sec_cpu_busy_sum = 0.0
        self.sec_cpu_busy_n = 0
        self.sec_disp_lat_sum = 0.0
        self.sec_disp_lat_n = 0
        self.sec_pc_lat_sum = 0.0
        self.sec_pc_lat_n = 0
        self.sec_dropped = 0
        return {
            "fps": fps,
            "disp_fps": disp_fps,
            "ft": round(avg_ft, 2),
            "gb": gb,
            "cb": cb,
            "dl": dl,
            "pl": pl,
            "drp": drp,
        }

    def summarize(self, fast_live: bool = False) -> dict:
        if self.total_frames < 5 or self.sum_ft_ms <= 0:
            return {"has_fps": False}
        avg_ft = self.sum_ft_ms / self.total_frames
        avg_fps = round(1000.0 / avg_ft, 1) if avg_ft > 0 else 0.0
        avg_disp_fps = round(1000.0 / (self.sum_disp_ft_ms / self.disp_frames), 1) if (self.disp_frames > 0 and self.sum_disp_ft_ms > 0) else 0.0

        src_fts = list(self.recent_fts) if (fast_live and len(self.fts) > 15000) else list(self.fts)
        src_fts.sort()
        med_ft = _percentile_sorted(src_fts, 50.0)
        p95_ft = _percentile_sorted(src_fts, 95.0)
        p99_ft = _percentile_sorted(src_fts, 99.0)
        p999_ft = _percentile_sorted(src_fts, 99.9)
        fps_1_low = round(1000.0 / p99_ft, 1) if p99_ft > 0 else 0.0
        fps_01_low = round(1000.0 / p999_ft, 1) if p999_ft > 0 else 0.0

        hitch_thresh = max(25.0, 2.0 * med_ft) if med_ft > 0 else 33.3
        # Binary-ish tail scan since src_fts is sorted!
        stutter_n = 0
        for v in reversed(src_fts):
            if v > hitch_thresh:
                stutter_n += 1
            else:
                break
        pct_stutter = round(100.0 * stutter_n / len(src_fts), 2) if src_fts else 0.0
        scaled_stutter_count = stutter_n * (1 if (fast_live and len(self.fts) > 15000) else self._downsample_stride)

        avg_gb = round(self.sum_gpu_busy_ms / self.gpu_busy_n, 2) if self.gpu_busy_n > 0 else 0.0
        avg_gw = round(self.sum_gpu_wait_ms / self.gpu_wait_n, 2) if self.gpu_wait_n > 0 else 0.0
        avg_cb = round(self.sum_cpu_busy_ms / self.cpu_busy_n, 2) if self.cpu_busy_n > 0 else 0.0
        gpu_busy_pct = round(min(100.0, (avg_gb / avg_ft) * 100.0), 1) if (avg_gb > 0 and avg_ft > 0) else 0.0
        cpu_busy_pct = round(min(100.0, (avg_cb / avg_ft) * 100.0), 1) if (avg_cb > 0 and avg_ft > 0) else 0.0

        avg_rl = round(self.sum_render_lat_ms / self.render_lat_n, 1) if self.render_lat_n > 0 else 0.0
        avg_dl = round(self.sum_disp_lat_ms / self.disp_lat_n, 1) if self.disp_lat_n > 0 else 0.0
        p95_dl = 0.0
        if self.disp_lats and not fast_live:
            s_dl = sorted(self.disp_lats)
            p95_dl = round(_percentile_sorted(s_dl, 95.0), 1)
        avg_pl = round(self.sum_pc_lat_ms / self.pc_lat_n, 1) if self.pc_lat_n > 0 else 0.0
        avg_cl = round(self.sum_click_lat_ms / self.click_lat_n, 1) if self.click_lat_n > 0 else 0.0
        avg_ae = round(self.sum_anim_err_ms / self.anim_err_n, 2) if self.anim_err_n > 0 else 0.0
        p95_ae = 0.0
        if self.anim_errs and not fast_live:
            s_ae = sorted(self.anim_errs)
            p95_ae = round(_percentile_sorted(s_ae, 95.0), 2)

        dom_mode = self.present_modes.most_common(1)[0][0] if self.present_modes else ""
        dom_sync = self.sync_intervals.most_common(1)[0][0] if self.sync_intervals else ""
        pct_indep = round(100.0 * self.indep_flip_n / self.total_frames, 1)
        pct_tear = round(100.0 * self.tearing_allowed_n / self.total_frames, 1)
        pct_drop = round(100.0 * self.dropped_frames / self.total_frames, 2)
        dlss_fg = bool(avg_disp_fps > 0 and avg_fps > 0 and avg_disp_fps >= avg_fps * 1.35)

        min_fps = round(min(self.sec_fps_history), 1) if self.sec_fps_history else fps_1_low
        max_fps = round(max(self.sec_fps_history), 1) if self.sec_fps_history else avg_fps

        return {
            "has_fps": True,
            "tracked_exe": self.app_name,
            "present_runtime": self.runtime or "DXGI",
            "total_frames": self.total_frames,
            "avg_fps": avg_fps,
            "avg_displayed_fps": avg_disp_fps,
            "fps_1_low": fps_1_low,
            "fps_0_1_low": fps_01_low,
            "min_fps": min_fps,
            "max_fps": max_fps,
            "avg_frametime_ms": round(avg_ft, 2),
            "median_frametime_ms": round(med_ft, 2),
            "p95_frametime_ms": round(p95_ft, 2),
            "p99_frametime_ms": round(p99_ft, 2),
            "p99_9_frametime_ms": round(p999_ft, 2),
            "stutter_count": int(scaled_stutter_count),
            "pct_stutter_frames": pct_stutter,
            "avg_anim_error_ms": avg_ae,
            "p95_anim_error_ms": p95_ae,
            "avg_gpu_busy_ms": avg_gb,
            "avg_gpu_wait_ms": avg_gw,
            "gpu_busy_pct": gpu_busy_pct,
            "avg_cpu_busy_ms": avg_cb,
            "cpu_busy_pct": cpu_busy_pct,
            "avg_render_latency_ms": avg_rl,
            "avg_display_latency_ms": avg_dl,
            "p95_display_latency_ms": p95_dl,
            "avg_pc_latency_ms": avg_pl,
            "avg_click_to_photon_ms": avg_cl,
            "dominant_present_mode": dom_mode,
            "pct_independent_flip": pct_indep,
            "pct_tearing_allowed": pct_tear,
            "sync_interval_mode": dom_sync,
            "dropped_frames": self.dropped_frames,
            "pct_dropped_frames": pct_drop,
            "dlss_fg_detected": dlss_fg,
        }


def _decode_presentmon_line(raw) -> str:
    """PresentMon prints CSV in UTF-8 (2.x) or the ANSI code page (1.x). Try UTF-8 first, then the
    ANSI code page, and never raise: undecodable bytes become U+FFFD."""
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("mbcs", errors="replace")
    except LookupError:  # not Windows (tests on other hosts)
        return raw.decode("latin-1")


class PresentMonCollector:
    """
    Zero-injection kernel ETW PresentMon collector pinned to Arrow Lake E-Cores (0x3FC3FC)
    at BELOW_NORMAL_PRIORITY_CLASS, streaming CSV via stdout pipe (zero disk I/O).
    """
    def __init__(self):
        self._lock = threading.RLock()
        self._proc = None
        self._thread = None
        self._stop_ev = threading.Event()
        self._exe_path = find_presentmon_exe()
        self._target_exes = set()
        self._buckets = {}  # lower_app_name -> _ProcFrameBucket
        self._pinned_ecores = False
        self._allow_all_apps = False  # True only during synthetic self-test

    def set_target_exes(self, exes: set):
        with self._lock:
            self._target_exes = {e.lower() for e in (exes or ()) if e}

    def is_running(self) -> bool:
        return bool(self._proc is not None and self._proc.poll() is None and not self._stop_ev.is_set())

    def start(self, target_exes: set = None, allow_all_apps: bool = False) -> bool:
        self.stop()
        self._exe_path = find_presentmon_exe()
        if not self._exe_path:
            return False
        with self._lock:
            self._buckets = {}
            self._target_exes = {e.lower() for e in (target_exes or ()) if e}
            self._allow_all_apps = bool(allow_all_apps)
            self._pinned_ecores = False
            self._stop_ev.clear()

        cmd = [
            self._exe_path,
            "--output_stdout",
            "--no_console_stats",
            "--stop_existing_session",
            "--session_name",
            PRESENTMON_SESSION_NAME,
        ]
        if not allow_all_apps:
            for ex in PRESENTMON_EXCLUDES:
                cmd += ["--exclude", ex]

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                # Raw bytes: each line is decoded in _decode_presentmon_line, so a process name that is not
                # valid in the locale code page cannot end the reader with a UnicodeDecodeError.
                creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS,
                env=gme_paths.elevated_child_env(),
            )
            topo = get_core_topology()
            if topo.get("e_mask") and self._proc.pid:
                self._pinned_ecores = bool(pin_pids_to_mask([self._proc.pid], topo["e_mask"]))
            self._thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._thread.start()
            return True
        except Exception:
            self._proc = None
            return False

    def _reader_loop(self):
        proc = self._proc
        if not proc or not proc.stdout:
            return
        idx = {}
        bad_lines = 0
        try:
            for raw in proc.stdout:
                if self._stop_ev.is_set():
                    break
                try:
                    raw = _decode_presentmon_line(raw)
                    line = raw.strip()
                    if not line:
                        continue
                    if not idx:
                        if line.startswith("Application,"):
                            cols = [c.strip() for c in line.split(",")]
                            idx = {name: i for i, name in enumerate(cols)}
                        continue
                    parts = line.split(",")
                    i_app = idx.get("Application", 0)
                    if len(parts) <= i_app:
                        continue
                    app = parts[i_app].strip()
                    if not app:
                        continue
                    app_l = app.lower()
                    if not self._allow_all_apps and app_l in PRESENTMON_EXCLUDE_SET:
                        continue

                    def _col(name):
                        k = idx.get(name)
                        return parts[k].strip() if (k is not None and k < len(parts)) else ""

                    ft = _parse_float(_col("MsBetweenPresents"))
                    if ft is None:
                        continue

                    disp_ft = _parse_float(_col("MsBetweenDisplayChange"))
                    # PresentMon 1.x fallback used "Dropped" column (0/1)
                    if "Dropped" in idx and _col("Dropped") == "1":
                        disp_ft = None
                    rl = _parse_float(_col("MsRenderPresentLatency"))
                    dl = _parse_float(_col("MsUntilDisplayed"))
                    pl = _parse_float(_col("MsPCLatency"))
                    cb = _parse_float(_col("MsCPUBusy"))
                    cw = _parse_float(_col("MsCPUWait"))
                    gt = _parse_float(_col("MsGPUTime"))
                    gb = _parse_float(_col("MsGPUBusy"))
                    gw = _parse_float(_col("MsGPUWait"))
                    ae = _parse_float(_col("MsAnimationError"))
                    cl = _parse_float(_col("MsClickToPhotonLatency"))
                    runtime = _col("PresentRuntime") or _col("Runtime")
                    pmode = _col("PresentMode")
                    sync_i = _col("SyncInterval")
                    tear = _col("AllowsTearing")

                    with self._lock:
                        b = self._buckets.get(app_l)
                        if b is None:
                            b = _ProcFrameBucket(app)
                            self._buckets[app_l] = b
                        b.add_frame(runtime, pmode, sync_i, tear, ft, disp_ft, rl, dl, pl, cb, cw, gt, gb, gw, ae, cl)
                except Exception as e:
                    # One malformed row must not end FPS capture for the rest of the session.
                    bad_lines += 1
                    if bad_lines == 1 or bad_lines % 1000 == 0:
                        _tlog(f"WARN PresentMon: skipped {bad_lines} unparsable line(s): {type(e).__name__}: {e}")
        except Exception as e:
            _tlog(f"WARN PresentMon reader stopped: {type(e).__name__}: {e}")
            return
        if not self._stop_ev.is_set():
            _tlog("WARN PresentMon output ended before the session did; FPS capture stopped")

    def _pick_primary_bucket(self):
        if not self._buckets:
            return None
        # Prefer active target game exes if any have frames; otherwise pick highest-frame-count 3D process
        # (seamlessly handles launcher -> game child exes like 3DMark -> 3DMarkSteelNomad.exe!)
        best_target = None
        if self._target_exes:
            for k, b in self._buckets.items():
                if k in self._target_exes and (best_target is None or b.total_frames > best_target.total_frames):
                    best_target = b
            if best_target is not None and best_target.total_frames >= 10:
                return best_target
        return max(self._buckets.values(), key=lambda b: b.total_frames)

    def pop_interval_metrics(self) -> dict:
        with self._lock:
            b = self._pick_primary_bucket()
            if b is None:
                return {"fps": 0.0, "disp_fps": 0.0, "ft": 0.0, "gb": 0.0, "cb": 0.0, "dl": 0.0, "pl": 0.0, "drp": 0}
            snap = b.pop_interval_snapshot()
            # Clear interval counters on secondary buckets too so they stay fresh
            for other in self._buckets.values():
                if other is not b:
                    other.pop_interval_snapshot()
            return snap

    def get_summary(self, fast_live: bool = False) -> dict:
        with self._lock:
            b = self._pick_primary_bucket()
            if b is None:
                return {"has_fps": False}
            out = b.summarize(fast_live=fast_live)
            out["presentmon_ecore_pinned"] = self._pinned_ecores
            return out

    def stop(self):
        self._stop_ev.set()
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    _run_hidden([gme_paths.TASKKILL_EXE, "/F", "/PID", str(proc.pid)], timeout=4)
                except Exception:
                    pass
        if self._exe_path:
            _run_hidden(
                [self._exe_path, "--terminate_existing_session", "--session_name", PRESENTMON_SESSION_NAME],
                timeout=4,
            )
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None


# ---------------------------------------------------------------------------
# Zero-Runtime-Cost Post-Session Driver & Hardware Error Audit (wevtutil)
# ---------------------------------------------------------------------------

def query_session_driver_errors(started_at_iso: str, ended_at_iso: str = "") -> dict:
    """
    Runs ONCE at session save/checkpoint (~40 ms, 0 ms during gaming) to count
    NVIDIA nvlddmkm (Event 13/14/153), Display TDR (4101), and WHEA hardware errors
    strictly inside the session time window.
    """
    if not started_at_iso:
        return {"nvlddmkm_errors": 0, "tdr_resets": 0, "whea_errors": 0}
    try:
        t_start = datetime.fromisoformat(started_at_iso)
        if t_start.tzinfo is None:
            t_start = t_start.astimezone()
        start_utc = t_start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        if ended_at_iso:
            t_end = datetime.fromisoformat(ended_at_iso)
            if t_end.tzinfo is None:
                t_end = t_end.astimezone()
        else:
            t_end = datetime.now().astimezone()
        end_utc = t_end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.999Z")

        q_gpu = (
            f"*[System[(Provider[@Name='nvlddmkm'] and (EventID=13 or EventID=14 or EventID=153)) "
            f"or (Provider[@Name='Display'] and EventID=4101)] "
            f"and System[TimeCreated[@SystemTime>='{start_utc}' and @SystemTime<='{end_utc}']]]"
        )
        r_gpu = _run_hidden([gme_paths.WEVTUTIL_EXE, "qe", "System", f"/q:{q_gpu}", "/f:xml"], timeout=5)
        nv_cnt = 0
        tdr_cnt = 0
        if r_gpu and r_gpu.returncode == 0 and r_gpu.stdout:
            xml = r_gpu.stdout
            nv_cnt = len(re.findall(r"Name='nvlddmkm'", xml))
            tdr_cnt = len(re.findall(r"Name='Display'", xml))

        q_whea = (
            f"*[System[Provider[@Name='Microsoft-Windows-WHEA-Logger'] and (Level=1 or Level=2 or Level=3) "
            f"and TimeCreated[@SystemTime>='{start_utc}' and @SystemTime<='{end_utc}']]]"
        )
        r_wh = _run_hidden([gme_paths.WEVTUTIL_EXE, "qe", "System", f"/q:{q_whea}", "/f:xml"], timeout=5)
        whea_cnt = 0
        if r_wh and r_wh.returncode == 0 and r_wh.stdout:
            whea_cnt = len(re.findall(r"<Event ", r_wh.stdout))

        return {
            "nvlddmkm_errors": int(nv_cnt),
            "tdr_resets": int(tdr_cnt),
            "whea_errors": int(whea_cnt),
        }
    except Exception:
        return {"nvlddmkm_errors": 0, "tdr_resets": 0, "whea_errors": 0}


# ---------------------------------------------------------------------------
# Lenovo WMI + NVAPI Hardware Helper Bridges
# ---------------------------------------------------------------------------

def _call_hw_helper(args: list, timeout: int = 12) -> dict:
    if not os.path.exists(HW_HELPER_PS1):
        return {"ok": False, "error": "gaming_hw_helper.ps1 missing"}
    cmd = gme_paths.powershell_file_command(HW_HELPER_PS1, *args)
    r = _run_hidden(cmd, timeout=timeout, env=gme_paths.powershell_child_env())
    if r and r.returncode == 0 and r.stdout.strip():
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except Exception as e:
            return {"ok": False, "error": str(e), "indeterminate": True}
    # Timed out, crashed or printed no result: a write may already have reached the hardware.
    return {"ok": False, "error": (r.stderr.strip() if r else "helper timeout"), "indeterminate": True}


def helper_write_may_have_applied(res) -> bool:
    """False only when the helper ran to completion and reported that it did not write (ok: false).
    A timeout or crash ('indeterminate') may have happened after the write, so it counts as applied."""
    return not isinstance(res, dict) or bool(res.get("ok") or res.get("indeterminate"))


class PersistentSensorHelper:
    """One long-lived `gaming_hw_helper.ps1 -Action serve` process for read-only sensor requests.

    Starting Windows PowerShell costs a few hundred ms of CPU, so the flight recorder (every 5 s during
    play) and the telemetry command share this process instead of spawning one per reading. It runs at
    below-normal priority, pinned to the E-cores when the CPU has them (like PresentMon), exits on its
    own after IDLE_EXIT_SEC without requests, and is restarted on demand. Only read requests go through
    it; EC/GPU writes keep their one-shot helper call. request() returns None when the process cannot
    be started or does not answer in time; that process is then killed and not restarted for
    RESTART_BACKOFF_SEC."""

    IDLE_EXIT_SEC = 60.0
    RESTART_BACKOFF_SEC = 30.0
    STARTUP_GRACE_SEC = 10.0
    REAPER_INTERVAL_SEC = 5.0

    def __init__(self, command_factory=None, env_factory=None):
        self._cmd_factory = command_factory or (
            lambda: gme_paths.powershell_file_command(HW_HELPER_PS1, "-Action", "serve")
        )
        self._env_factory = env_factory or gme_paths.powershell_child_env
        self._lock = threading.Lock()
        self._proc = None
        self._lines = None
        self._last_use = 0.0
        self._retry_at = 0.0
        self._reaper = None

    @property
    def pid(self):
        proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    @staticmethod
    def _pump(stream, lines):
        try:
            for line in stream:
                lines.put(line)
        except Exception:
            pass
        finally:
            lines.put(None)

    def _pin(self, pid: int):
        try:
            e_mask = get_core_topology().get("e_mask")
            if e_mask:
                pin_pids_to_mask([pid], e_mask)
        except Exception:
            pass

    def _start_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._kill_locked()
        if time.monotonic() < self._retry_at:
            return False
        try:
            proc = subprocess.Popen(
                self._cmd_factory(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS,
                env=self._env_factory(),
            )
        except Exception:
            self._retry_at = time.monotonic() + self.RESTART_BACKOFF_SEC
            return False
        self._pin(proc.pid)
        lines = queue.Queue()
        threading.Thread(target=self._pump, args=(proc.stdout, lines), daemon=True).start()
        self._proc, self._lines = proc, lines
        if self._reaper is None:
            self._reaper = threading.Thread(target=self._reap_idle, daemon=True)
            self._reaper.start()
        return True

    def _kill_locked(self):
        proc, self._proc, self._lines = self._proc, None, None
        if proc is None:
            return
        try:
            proc.stdin.close()  # the serve loop ends on EOF
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=3)
            except Exception:
                pass

    def _reap_idle(self):
        while True:
            time.sleep(self.REAPER_INTERVAL_SEC)
            with self._lock:
                if self._proc is not None and (time.monotonic() - self._last_use) >= self.IDLE_EXIT_SEC:
                    self._kill_locked()
                if self._proc is None:
                    self._reaper = None  # cleared under the lock, so the next start launches a new reaper
                    return

    def request(self, action: str, timeout: float = 6.0):
        with self._lock:
            fresh = self._proc is None or self._proc.poll() is not None
            if not self._start_locked():
                return None
            self._last_use = time.monotonic()
            proc, lines = self._proc, self._lines
            deadline = time.monotonic() + timeout + (self.STARTUP_GRACE_SEC if fresh else 0.0)
            try:
                proc.stdin.write(action + "\n")
                proc.stdin.flush()
                while True:
                    line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
                    if line is None:
                        raise EOFError("sensor helper exited")
                    line = line.strip()
                    if line.startswith("{"):
                        res = json.loads(line)
                        if isinstance(res, dict):
                            return res
            except Exception:
                # A late answer would be read as the reply to the next request, so never reuse this process.
                self._kill_locked()
                self._retry_at = time.monotonic() + self.RESTART_BACKOFF_SEC
                return None
            finally:
                self._last_use = time.monotonic()

    def stop(self):
        with self._lock:
            self._kill_locked()


_SENSOR_HELPER = PersistentSensorHelper()
# When the persistent helper is unavailable, a cold one-shot helper runs at most this often.
SENSOR_FALLBACK_MIN_INTERVAL_SEC = 30.0
_sensor_fallback_lock = threading.Lock()
_sensor_fallback_at = None


def _read_sensors(action: str) -> dict:
    global _sensor_fallback_at
    if not os.path.exists(HW_HELPER_PS1):
        return {"ok": False, "error": "gaming_hw_helper.ps1 missing"}
    res = _SENSOR_HELPER.request(action)
    if isinstance(res, dict):
        return res
    with _sensor_fallback_lock:
        now = time.monotonic()
        if _sensor_fallback_at is not None and (now - _sensor_fallback_at) < SENSOR_FALLBACK_MIN_INTERVAL_SEC:
            return {"ok": False, "error": "sensor helper unavailable"}
        _sensor_fallback_at = now
    return _call_hw_helper(["-Action", action], timeout=6)


def read_wmi_sensors() -> dict:
    """All Lenovo EC sensor and limit values (telemetry command), from the persistent sensor helper."""
    return _read_sensors("wmi-sensors")


def read_wmi_sensors_fast() -> dict:
    """Only cpu_temp, ic_temp and fan1-3_rpm: what the session flight recorder samples."""
    return _read_sensors("wmi-sensors-fast")


def stop_sensor_helper():
    _SENSOR_HELPER.stop()


def set_wmi_custom_limits(pl2=-1, pl1=-1, cross=-1, cpu_temp=-1, gpu_temp=-1, full_speed=-1,
                          ec_machine_types=None) -> dict:
    """Custom EC limits. The helper writes them only when the machine type starts with one of
    `ec_machine_types` (default: gme_hw_limits.DEFAULT_EC_MACHINE_TYPES); an empty list writes nothing."""
    types = list(hw_limits.DEFAULT_EC_MACHINE_TYPES if ec_machine_types is None else ec_machine_types)
    if not types:
        return {"ok": False, "error": "ec_model_not_allowed", "machine_type": "", "applied": {}}
    args = ["-Action", "wmi-custom-set", "-EcMachineTypes", ",".join(types)]
    # Only values inside the shared hardware limits are passed; the helper skips anything not given.
    for key, param, val in (("cpu_pl2_watts", "-CpuPl2", pl2), ("cpu_pl1_watts", "-CpuPl1", pl1),
                            ("cpu_cross_load_watts", "-CpuCross", cross), ("cpu_temp_limit_c", "-CpuTemp", cpu_temp),
                            ("gpu_temp_limit_c", "-GpuTemp", gpu_temp)):
        iv = hw_limits.clamp(key, val)
        if iv is not None and iv == val:
            args += [param, str(iv)]
    if full_speed >= 0: args += ["-FullSpeed", str(int(full_speed))]
    return _call_hw_helper(args, timeout=10)


# EC values that wmi-custom-set may write (key in wmi-limits-get's 'limits' -> wmi-restore parameter).
EC_LIMIT_PARAMS = {
    "cpu_pl2": "-CpuPl2",
    "cpu_pl1": "-CpuPl1",
    "cpu_cross": "-CpuCross",
    "cpu_temp_lim": "-CpuTemp",
    "gpu_temp_lim": "-GpuTemp",
    "gpu_ctgp": "-GpuCtgp",
    "gpu_dyn_boost": "-GpuDynBoost",
    "gpu_cross_pwr": "-GpuCrossPwr",
    "gpu_pwr_off": "-GpuPwrOff",
    "cpu_boost_en": "-CpuBoostEn",
    "gpu_boost_en": "-GpuBoostEn",
}


def read_wmi_limits() -> dict:
    """Current Lenovo EC power/temperature limits, boost flags and fan full-speed state ('limits';
    -1 = not readable). Read before a session writes them, so the exit can put them back."""
    return _call_hw_helper(["-Action", "wmi-limits-get"], timeout=8)


def restore_wmi_limits(prior: dict, ec_machine_types=None) -> dict:
    """Writes back EC values captured by read_wmi_limits() (keys of EC_LIMIT_PARAMS; others ignored).

    The prior values come from the user-writable state file, so the helper writes them only on the machine
    types of the hardware policy (`ec_machine_types`, default: hardware-policy.json), like wmi-custom-set.
    Sessions on other machine types never write EC limits, so they have nothing to restore."""
    types = list(hw_limits.load_policy()["ec_machine_types"] if ec_machine_types is None else ec_machine_types)
    if not types:
        return {"ok": False, "error": "ec_model_not_allowed", "machine_type": "", "applied": {}}
    args = ["-Action", "wmi-restore"]
    for key, param in EC_LIMIT_PARAMS.items():
        val = prior.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            args += [param, str(val)]
    args += ["-EcMachineTypes", ",".join(types)]
    return _call_hw_helper(args, timeout=10)


def set_fan_fullspeed(enabled: bool) -> dict:
    return _call_hw_helper(["-Action", "fan-fullspeed", "-FullSpeed", "1" if enabled else "0"], timeout=8)


def get_gpu_oc(with_vf_curve: bool = False) -> dict:
    """Live GPU OC state. The full VF-curve delta table ('vf_deltas_khz') is only kept when asked for,
    so status, telemetry and agent replies stay small."""
    res = _call_hw_helper(["-Action", "gpu-oc-get"], timeout=10)
    if not with_vf_curve and isinstance(res, dict):
        res.pop("vf_deltas_khz", None)
    return res


def set_gpu_oc(core_mhz: int, mem_mhz: int, volt_cap_mv: int = 0, vf_deltas_khz=None) -> dict:
    """Sets the P0 core/memory offsets. With vf_deltas_khz (a list from get_gpu_oc()'s 'vf_deltas_khz'),
    the graphics VF curve is set back to exactly those deltas instead of being capped or reset to stock."""
    args = [
        "-Action", "gpu-oc-set",
        "-CoreMhz", str(int(core_mhz)),
        "-MemMhz", str(int(mem_mhz)),
        "-VoltCapMv", str(int(volt_cap_mv)),
    ]
    if vf_deltas_khz:
        args += ["-VfDeltasKhz", ",".join(str(int(d)) for d in vf_deltas_khz)]
    # A cold start (Add-Type NvAPIWrapper) can be slow; a premature timeout leaves the outcome unknown.
    return _call_hw_helper(args, timeout=20)


def get_llt_feature(name: str) -> str:
    if not os.path.exists(LLT_EXE):
        return ""
    r = _run_hidden([LLT_EXE, "feature", "get", name], timeout=8)
    if r and r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip().splitlines()[-1].strip().lower()
    return ""


def set_llt_feature(name: str, value: str) -> bool:
    if not os.path.exists(LLT_EXE) or not value:
        return False
    r = _run_hidden([LLT_EXE, "feature", "set", name, value], timeout=10)
    return bool(r and r.returncode == 0)


# ---------------------------------------------------------------------------
# Installed Games Catalog & Per-Game Profile Merging
# ---------------------------------------------------------------------------

_catalog_cache = {"ts": 0.0, "games": []}


def _discover_steamapps_dirs() -> list:
    """Dynamically discovers all Steam library steamapps folders via Registry + libraryfolders.vdf."""
    roots = []
    seen = set()

    def _add(p: Path):
        try:
            norm = str(p.resolve()).lower()
        except Exception:
            norm = str(p).lower()
        if norm not in seen and p.exists():
            seen.add(norm)
            roots.append(p)

    # 1. Read SteamPath from Windows Registry
    steam_base = None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            sp, _ = winreg.QueryValueEx(k, "SteamPath")
            if sp:
                steam_base = Path(str(sp).replace("/", "\\"))
    except Exception:
        pass

    candidates = []
    if steam_base:
        candidates.append(steam_base / "steamapps")
    candidates.extend([
        Path(r"C:\Program Files (x86)\Steam\steamapps"),
        Path(r"C:\Program Files\Steam\steamapps"),
        Path(r"D:\Games\Steam\steamapps"),
        Path(r"D:\SteamLibrary\steamapps"),
    ])

    vdf_paths = []
    for c in candidates:
        _add(c)
        vdf = c / "libraryfolders.vdf"
        if vdf.exists():
            vdf_paths.append(vdf)

    # 2. Parse libraryfolders.vdf to pick up every custom drive/library path automatically
    for vdf in vdf_paths:
        try:
            txt = vdf.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                lib = Path(m.group(1).replace("\\\\", "\\"))
                _add(lib / "steamapps")
        except Exception:
            pass

    return roots


def installed_catalog_signature() -> tuple:
    """
    Cheap fingerprint of the installed-game catalog: every Steam appmanifest name + mtime and every Epic
    install folder name, from directory listings only (no manifest is read). Changes when a game is
    installed, removed or updated, so the background auto-classifier only rescans when something moved.
    """
    items = []
    for sdir in _discover_steamapps_dirs():
        try:
            with os.scandir(sdir) as it:
                for e in it:
                    n = e.name.lower()
                    if n.startswith("appmanifest_") and n.endswith(".acf"):
                        try:
                            items.append((str(sdir).lower(), n, e.stat().st_mtime_ns))
                        except OSError:
                            items.append((str(sdir).lower(), n, 0))
        except OSError:
            pass
    epic_dir = Path(r"D:\Games\Epic")
    try:
        if epic_dir.exists():
            for sub in epic_dir.iterdir():
                if sub.is_dir():
                    items.append(("epic", sub.name.lower(), 0))
    except OSError:
        pass
    return tuple(sorted(items))


def discover_installed_games(use_cache: bool = False) -> list:
    now = time.monotonic()
    if use_cache and _catalog_cache["games"] and (now - _catalog_cache["ts"]) < 10.0:
        return _catalog_cache["games"]

    games = []
    seen = set()
    steam_dirs = _discover_steamapps_dirs()
    for sdir in steam_dirs:
        if not sdir.exists():
            continue
        for acf in sdir.glob("appmanifest_*.acf"):
            try:
                txt = acf.read_text(encoding="utf-8", errors="ignore")
                m_id = re.search(r'"appid"\s+"(\d+)"', txt)
                m_nm = re.search(r'"name"\s+"([^"]+)"', txt)
                m_dr = re.search(r'"installdir"\s+"([^"]+)"', txt)
                m_sz = re.search(r'"SizeOnDisk"\s+"(\d+)"', txt)
                m_bd = re.search(r'"buildid"\s+"(\d+)"', txt) or re.search(r'"LastUpdated"\s+"(\d+)"', txt)
                if m_id and m_nm:
                    appid = int(m_id.group(1))
                    if appid in (228980,):
                        continue
                    key = f"steam:{appid}"
                    if key not in seen:
                        seen.add(key)
                        inst_dir = m_dr.group(1) if m_dr else ""
                        inst_path = ""
                        if inst_dir:
                            cand = sdir / "common" / inst_dir
                            inst_path = str(cand).lower().rstrip("\\") + "\\"
                        sz_bytes = int(m_sz.group(1)) if m_sz else 0
                        games.append({
                            "key": key,
                            "name": m_nm.group(1),
                            "appid": appid,
                            "source": "Steam",
                            "install_dir": inst_dir,
                            "install_path": inst_path,
                            "size_bytes": sz_bytes,
                            "build_id": m_bd.group(1) if m_bd else "",
                            "size_gb": round(sz_bytes / (1024 ** 3), 2) if sz_bytes > 0 else 0.0,
                        })
            except Exception:
                pass

    epic_dir = Path(r"D:\Games\Epic")
    if epic_dir.exists():
        for sub in epic_dir.iterdir():
            if sub.is_dir():
                key = f"dir:{sub.name.lower()}"
                if key not in seen:
                    seen.add(key)
                    games.append({
                        "key": key,
                        "name": sub.name,
                        "appid": 0,
                        "source": "Epic",
                        "install_dir": sub.name,
                        "install_path": str(sub).lower().rstrip("\\") + "\\",
                    })

    games.sort(key=lambda g: g["name"].lower())
    _catalog_cache["ts"] = now
    _catalog_cache["games"] = games
    return games


def _match_path_to_catalog_game(full_path: str, catalog: list):
    if not full_path:
        return None
    pl = full_path.lower()
    # Check exact install_path first, then fallback to \steamapps\common\<install_dir>\
    for g in catalog:
        ip = g.get("install_path") or ""
        if ip and pl.startswith(ip):
            return g
    for g in catalog:
        idir = (g.get("install_dir") or "").lower()
        if idir and (f"\\steamapps\\common\\{idir}\\" in pl or f"\\epic\\{idir}\\" in pl):
            return g
    return None


def _build_profile_resolution(
    game_name: str,
    profile_key: str,
    appid: int,
    cfg: dict,
    game_info: dict = None,
    allow_auto_classify: bool = True,
) -> dict:
    profiles = cfg.get("profiles") or {}
    matched_profile = None
    auto_generated_profile = None

    if profile_key and profile_key in profiles and isinstance(profiles[profile_key], dict):
        cand = profiles[profile_key]
        if cand.get("enabled", True):
            matched_profile = cand

    # Day-1 Layer 1 (+ cached Layer 2) Auto-Classification for unprofiled games (< 5 ms, zero network blocking)
    ac_cfg = auto_clf.get_auto_cfg(cfg)
    if (
        matched_profile is None
        and allow_auto_classify
        and profile_key
        and ac_cfg.get("enabled", True)
    ):
        g_info = dict(game_info or {})
        g_info.setdefault("key", profile_key)
        g_info.setdefault("name", game_name)
        g_info.setdefault("appid", appid)
        cls_res = auto_clf.classify_game(g_info, cfg)
        matched_profile = cls_res["profile"]
        auto_generated_profile = {
            "profile_key": profile_key,
            "profile": matched_profile,
            "archetype": cls_res["archetype"],
            "reason": cls_res["reason"],
            "layer": cls_res["layer"],
            "appid": appid,
        }

    skip_lockdown = bool(matched_profile.get("skip_lockdown", False)) if matched_profile else False
    multitask_mode = bool(matched_profile.get("multitask_mode", False)) if (matched_profile and not skip_lockdown) else False

    global_actions = dict(cfg.get("actions") or {})
    global_tuning = dict(cfg.get("tuning") or {})

    if multitask_mode:
        eff_actions = dict(LIGHT_MULTITASK_ACTIONS)
        eff_actions["gaming_audio_output_match"] = global_actions.get(
            "gaming_audio_output_match", "Headphones (Realtek(R) Audio)"
        )
        eff_actions["gaming_audio_input_match"] = global_actions.get(
            "gaming_audio_input_match", "Microphone (Realtek(R) Audio)"
        )
        eff_tuning = dict(LIGHT_MULTITASK_TUNING)
    else:
        eff_actions = dict(global_actions)
        eff_tuning = dict(global_tuning)

    if matched_profile:
        for k, v in (matched_profile.get("actions") or {}).items():
            if v is not None:
                eff_actions[k] = v
        for k, v in (matched_profile.get("tuning") or {}).items():
            if v is not None:
                eff_tuning[k] = v
        if matched_profile.get("name"):
            game_name = matched_profile["name"]

    tier = 0 if skip_lockdown else (1 if multitask_mode else 2)
    return {
        "game_name": game_name,
        "profile_key": profile_key,
        "appid": appid,
        "matched_profile_name": (
            (matched_profile.get("label") or matched_profile.get("name") or profile_key)
            if matched_profile
            else "Global Defaults"
        ),
        "multitask_mode": multitask_mode,
        "skip_lockdown": skip_lockdown,
        "auto_classified": bool(matched_profile.get("auto_classified", False)) if matched_profile else False,
        "auto_generated_profile": auto_generated_profile,
        "tier": tier,  # 0=bypass, 1=light_multitask, 2=full_lockdown
        "actions": eff_actions,
        "tuning": eff_tuning,
    }


def resolve_game_identity_and_profile(
    active_games: list, cfg: dict, game_paths: dict = None, allow_auto_classify: bool = True
) -> dict:
    """
    Resolves all active games (via Steam AppID AND executable full path -> catalog install_path),
    auto-classifies any unprofiled game using Layer 1/2 heuristics, and selects the highest-precedence
    active profile:
      Tier 2 (Full Lockdown) > Tier 1 (Light Multitask) > Tier 0 (Bypass / Skip Lockdown).
    With allow_auto_classify=False unprofiled games resolve to the global defaults without touching the
    disk; callers that only need explicit profiles (bypass list, suppressed/disabled ticks) use that.
    """
    catalog = discover_installed_games(use_cache=True)
    by_appid = {g["appid"]: g for g in catalog if g["appid"]}
    profiles = cfg.get("profiles") or {}
    game_paths = game_paths or {}

    if not active_games:
        return _build_profile_resolution("Manual Lockdown", "", 0, cfg, allow_auto_classify=False)

    candidates = []
    seen_keys = set()

    # 1. Explicit Steam RunningAppID entries
    for g in active_games:
        if g.startswith("steam:appid:"):
            try:
                appid = int(g.split(":")[-1])
                pkey = f"steam:{appid}"
                if pkey not in seen_keys:
                    seen_keys.add(pkey)
                    cat_g = by_appid.get(appid)
                    gname = cat_g["name"] if cat_g else f"Steam App {appid}"
                    candidates.append(
                        _build_profile_resolution(
                            gname, pkey, appid, cfg, game_info=cat_g, allow_auto_classify=allow_auto_classify
                        )
                    )
            except Exception:
                pass

    # 2. Path / exe entries — map back to installed Steam/Epic catalog via full_path when possible!
    for g in active_games:
        if g.startswith(("path:", "exe:")):
            exe = g.split(":", 1)[-1]
            full_path = game_paths.get(exe.lower(), "")
            cat_match = _match_path_to_catalog_game(full_path, catalog)
            if cat_match:
                pkey = cat_match["key"]
                if pkey not in seen_keys:
                    seen_keys.add(pkey)
                    candidates.append(
                        _build_profile_resolution(
                            cat_match["name"], pkey, int(cat_match.get("appid") or 0), cfg, game_info=cat_match,
                            allow_auto_classify=allow_auto_classify,
                        )
                    )
                continue

            # If a Steam AppID was already resolved and this exe has no distinct catalog match,
            # avoid overriding a matched Steam profile with an unmatched generic exe fallback.
            if candidates and g.startswith("path:"):
                continue

            pkey = ""
            for k in profiles.keys():
                if k.lower() == f"exe:{exe.lower()}" or (k.lower().startswith("dir:") and k.lower()[4:] in exe.lower()):
                    pkey = k
                    break
            if not pkey:
                pkey = f"exe:{exe.lower()}"
            if pkey not in seen_keys:
                seen_keys.add(pkey)
                inst_dir = str(Path(full_path).parent) if full_path else ""
                standalone_info = {"key": pkey, "name": exe.replace(".exe", ""), "appid": 0, "install_path": inst_dir, "size_bytes": 0}
                candidates.append(
                    _build_profile_resolution(
                        exe.replace(".exe", ""), pkey, 0, cfg, game_info=standalone_info,
                        allow_auto_classify=allow_auto_classify,
                    )
                )

    if not candidates:
        return _build_profile_resolution("Manual Lockdown", "", 0, cfg, allow_auto_classify=False)

    # Pick highest-precedence candidate: Full Lockdown (2) > Light Multitask (1) > Bypass (0)
    best = max(candidates, key=lambda c: c["tier"])
    best["all_candidates"] = [
        {
            "game_name": c["game_name"],
            "profile_key": c["profile_key"],
            "tier": c["tier"],
            "multitask_mode": c["multitask_mode"],
            "skip_lockdown": c["skip_lockdown"],
            "auto_classified": c.get("auto_classified", False),
        }
        for c in candidates
    ]
    best["has_lockdown_game"] = any(c["tier"] == 2 for c in candidates)
    best["has_multitask_game"] = any(c["tier"] == 1 for c in candidates)
    best["bypassed_games"] = [c["game_name"] for c in candidates if c["tier"] == 0]
    return best


# ---------------------------------------------------------------------------
# Zero-FPS-Cost Session Flight Recorder & AI Bottleneck Diagnostics
# ---------------------------------------------------------------------------

def _percentile(vals: list, pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(float(s[idx]), 1)


def diagnose_session(summary: dict) -> dict:
    """Evidence-based bottleneck diagnosis combining PresentMon GPU Busy/CPU Busy, NVML throttle, P-core peak & driver TDRs."""
    pwr_cap_pct = summary.get("active_pct_power_capped", summary.get("pct_power_capped", 0.0))
    therm_pct = summary.get("pct_thermal_throttled", 0.0)
    avg_gpu_u = summary.get("active_gpu_util_pct", summary.get("avg_gpu_util_pct", 0.0))
    max_gpu_t = summary.get("max_gpu_temp_c", 0.0)
    max_cpu_t = summary.get("max_cpu_temp_c", 0.0)
    avg_pwr = summary.get("active_gpu_power_w", summary.get("avg_gpu_power_w", 0.0))
    peak_vram = summary.get("peak_vram_gb", 0.0)
    enforced_pl = summary.get("min_enforced_power_limit_w", 175.0)
    p_max_peak = summary.get("max_p_core_pct", 0.0)
    dpc_max = summary.get("max_dpc_isr_pct", 0.0)
    nv_errs = int(summary.get("nvlddmkm_errors", 0)) + int(summary.get("tdr_resets", 0))
    whea_errs = int(summary.get("whea_errors", 0))

    has_fps = bool(summary.get("has_fps", False))
    gpu_busy_pct = summary.get("gpu_busy_pct", 0.0)
    pct_indep = summary.get("pct_independent_flip", 100.0)
    pct_stutter = summary.get("pct_stutter_frames", 0.0)
    avg_fps = summary.get("avg_fps", 0.0)
    fps_1 = summary.get("fps_1_low", 0.0)
    avg_mem_u = summary.get("avg_gpu_mem_util_pct", 0.0)

    hints = []
    if nv_errs > 0 or whea_errs > 0:
        primary = f"Unstable OC ({nv_errs} GPU / {whea_errs} WHEA Err)"
        hints.append(
            f"Detected {nv_errs} NVIDIA driver/TDR error(s) and {whea_errs} WHEA error(s) during this session — dial back Core OC by -15 to -30 MHz or tighten VF cap."
        )
    elif therm_pct >= 5.0 or max_gpu_t >= 85:
        primary = "Thermal-Limited"
        hints.append(f"GPU hit thermal limit ({max_gpu_t:.0f}°C peak, {therm_pct:.0f}% throttled). Enable Full-Speed Fan Boost or raise rear laptop clearance.")
    elif enforced_pl > 0 and enforced_pl < 165.0 and avg_pwr > 90.0:
        primary = f"Power-Limit Clamped ({enforced_pl:.0f}W)"
        hints.append(f"Enforced GPU TGP dropped to {enforced_pl:.0f}W (expected 175W) — verify EC custom limits and keep lock_vram_p0 disabled.")
    elif pwr_cap_pct >= 35.0 and max_gpu_t < 82:
        primary = "Power-Capped (175W)"
        hints.append(
            f"RTX 5090 was 175W power-capped {pwr_cap_pct:.0f}% of active play with {87 - max_gpu_t:.0f}°C thermal headroom — higher Core OC at the same 850 mV undervolt yields free clocks."
        )
    elif (has_fps and gpu_busy_pct > 0 and gpu_busy_pct < 70.0 and p_max_peak >= 85.0) or (not has_fps and avg_gpu_u < 72.0 and p_max_peak >= 85.0):
        primary = "CPU P-Core Bound"
        hints.append(
            f"Single P-core load peaked at {p_max_peak:.0f}% while GPU Busy was {gpu_busy_pct:.0f}% (CPU {max_cpu_t:.0f}°C pk) — raise CPU Cross-Loading PL (95–105W) or use DLSS Frame Gen."
        )
    elif (has_fps and gpu_busy_pct >= 82.0) or avg_gpu_u >= 78.0:
        primary = "GPU-Bound (Optimal)"
        hints.append(
            f"Clean RTX 5090 saturation ({gpu_busy_pct:.0f}% GPU Busy, {avg_pwr:.0f}W active, {max_gpu_t:.0f}°C peak, 0% thermal throttle)."
            if has_fps and gpu_busy_pct > 0
            else f"Clean RTX 5090 saturation ({avg_gpu_u:.0f}% active util, {avg_pwr:.0f}W, {max_gpu_t:.0f}°C peak)."
        )
    else:
        primary = "CPU-Bound / Lightweight"
        hints.append(f"Lightweight or frame-capped workload ({avg_gpu_u:.0f}% active GPU, {avg_pwr:.0f}W). A quieter profile (Balance) keeps full FPS with lower fan noise.")

    if has_fps and pct_indep < 50.0 and summary.get("dominant_present_mode"):
        hints.append(
            f"Direct Flip missed ({summary['dominant_present_mode']}, only {pct_indep:.0f}% Independent Flip) — switch to Borderless/Exclusive Fullscreen and disable overlays to cut DWM latency."
        )
    if has_fps and pct_stutter >= 1.5:
        hints.append(f"Frame-pacing hitches: {summary.get('stutter_count', 0)} stutters ({pct_stutter:.1f}% of frames, 1% Low {fps_1:.0f} vs {avg_fps:.0f} Avg FPS).")
    if avg_mem_u >= 75.0:
        hints.append(f"High GDDR7 bandwidth pressure ({avg_mem_u:.0f}% mem ctrl util) — +1250 MHz VRAM OC is actively boosting frame rates.")
    if dpc_max >= 6.0:
        hints.append(f"Elevated kernel DPC/ISR spike ({dpc_max:.1f}% peak) — check background USB/network/audio drivers if micro-stutters occurred.")
    if peak_vram >= 20.0:
        hints.append(f"High VRAM usage ({peak_vram:.1f} / 24 GB) — keeping Hex & Chrome paused is preventing VRAM spillover.")

    return {"primary_bottleneck": primary, "recommendations": hints}


class SessionFlightRecorder:
    STOP_JOIN_TIMEOUT_SEC = 3.0

    def __init__(self, nvml: NvmlMonitor, sample_interval_sec: float = 1.0):
        self._nvml = nvml
        self._interval = max(0.5, float(sample_interval_sec))
        self._cpu = CpuUtilSampler()
        self._pm = PresentMonCollector()
        self._lock = threading.RLock()
        # A fresh Event per recording run: a sampler that outlives stop_sampling()'s join timeout keeps
        # seeing its own (set) event and exits, instead of being revived when the next run starts.
        self._stop_ev = threading.Event()
        self._stop_ev.set()
        self._run_gen = 0  # bumped per run; a sampler only appends while its generation is current
        self._thread = None
        self._meta = {}
        self._samples = []
        self._t_offset = 0.0
        self._start_energy_mj = 0
        self._wmi_cache = {"cpu_temp": 0, "ic_temp": 0, "fan1_rpm": 0, "fan2_rpm": 0, "fan3_rpm": 0}
        self._last_wmi_ts = 0.0
        self._last_ckpt_ts = 0.0
        self._etw_enabled = True

    def is_recording(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop_ev.is_set())

    def update_target_exes(self, target_exes: set):
        self._pm.set_target_exes(target_exes)

    def start(self, meta: dict, resume_if_recent: bool = False, record_fps_etw: bool = True, target_exes: set = None):
        self.stop_and_save(discard=True)
        try:
            # Created here rather than at import: the live checkpoint and the reports are written below it.
            safe_io.ensure_dir(SESSIONS_DIR)  # user-owned directory: never created through a junction / symlink
        except OSError:
            pass
        with self._lock:
            self._meta = dict(meta)
            self._meta["started_at"] = datetime.now().isoformat()
            self._samples = []
            self._t_offset = 0.0
            self._etw_enabled = bool(record_fps_etw)
            self._start_energy_mj = self._nvml.get_energy_mj()
            if resume_if_recent and LIVE_CHECKPOINT_FILE.exists():
                try:
                    age = time.time() - LIVE_CHECKPOINT_FILE.stat().st_mtime
                    if age < 1800:
                        raw = json.loads(LIVE_CHECKPOINT_FILE.read_text(encoding="utf-8"))
                        if raw.get("game_name") == self._meta.get("game_name") and raw.get("samples"):
                            self._samples = list(raw["samples"])
                            self._meta["started_at"] = raw.get("started_at", self._meta["started_at"])
                            self._t_offset = float(self._samples[-1].get("t", 0.0)) + self._interval
                except Exception:
                    pass
            self._run_gen += 1
            stop_ev = threading.Event()
            self._stop_ev = stop_ev
            self._cpu.sample_detailed()  # prime baseline
            self._last_ckpt_ts = time.monotonic()
            if self._etw_enabled:
                self._pm.start(target_exes=target_exes)
            self._thread = threading.Thread(target=self._loop, args=(stop_ev, self._run_gen), daemon=True)
            self._thread.start()

    def _persist_live_buffer(self):
        try:
            with self._lock:
                payload = {
                    "game_name": self._meta.get("game_name", "Unknown Game"),
                    "started_at": self._meta.get("started_at", ""),
                    "samples": self._samples[-3600:],
                }
            safe_io.write_text_atomic(LIVE_CHECKPOINT_FILE, json.dumps(payload))
        except Exception:
            pass

    def _is_current_run(self, stop_ev, gen) -> bool:
        return not stop_ev.is_set() and gen == self._run_gen

    def _loop(self, stop_ev=None, gen=None):
        if stop_ev is None:
            stop_ev, gen = self._stop_ev, self._run_gen
        t0 = time.monotonic()
        failures = 0
        while self._is_current_run(stop_ev, gen):
            try:
                self._sample_once(t0, stop_ev, gen)
                failures = 0
            except Exception as e:
                # One bad sample (a driver hiccup, an unexpected sensor value) must not end the recording.
                failures += 1
                if failures in (1, 10) or failures % 300 == 0:
                    _tlog(f"WARN flight recorder sample failed ({failures} in a row): {type(e).__name__}: {e}")
            stop_ev.wait(self._interval)

    def _sample_once(self, t0, stop_ev, gen):
        now = time.monotonic()
        nv = self._nvml.sample()
        ram = get_ram_info()
        cpu = self._cpu.sample_detailed()
        pm_tick = self._pm.pop_interval_metrics() if self._etw_enabled else {}

        # Sample Lenovo EC WMI every 5s through the persistent, E-core-pinned sensor helper
        if (now - self._last_wmi_ts) >= 5.0:
            self._last_wmi_ts = now
            w = read_wmi_sensors_fast()
            if w.get("ok"):
                self._wmi_cache = {
                    "cpu_temp": max(0, int(w.get("cpu_temp", 0))),
                    "ic_temp": max(0, int(w.get("ic_temp", 0))),
                    "fan1_rpm": max(0, int(w.get("fan1_rpm", 0))),
                    "fan2_rpm": max(0, int(w.get("fan2_rpm", 0))),
                    "fan3_rpm": max(0, int(w.get("fan3_rpm", 0))),
                }

        if nv.get("ok"):
            sample = {
                "t": round(self._t_offset + (now - t0), 1),
                "gt": nv["gpu_temp_c"],
                "ct": self._wmi_cache["cpu_temp"],
                "it": self._wmi_cache["ic_temp"],
                "gp": nv["gpu_power_w"],
                "pl": nv["enforced_power_limit_w"],
                "gc": nv["gpu_core_mhz"],
                "gm": nv["gpu_mem_mhz"],
                "gu": nv["gpu_util_pct"],
                "mu": nv["gpu_mem_util_pct"],
                "ps": nv["pstate"],
                "cu": cpu["cpu_pct"],
                "pa": cpu["p_avg_pct"],
                "pm": cpu["p_max_pct"],
                "ea": cpu["e_avg_pct"],
                "dp": cpu["dpc_isr_pct"],
                "vr": round(nv["vram_used_mb"] / 1024.0, 2),
                "rm": round(ram["used_mb"] / 1024.0, 2),
                "f1": self._wmi_cache["fan1_rpm"],
                "f2": self._wmi_cache["fan2_rpm"],
                "f3": self._wmi_cache["fan3_rpm"],
                "pc": 1 if nv["is_power_cap"] else 0,
                "th": 1 if nv["is_thermal"] else 0,
                "hw": 1 if nv["is_hw_slowdown"] else 0,
                "en": nv["nvenc_util_pct"],
                "pg": nv["pcie_gen"],
                "pw": nv["pcie_width"],
                "fps": pm_tick.get("fps", 0.0),
                "dfps": pm_tick.get("disp_fps", 0.0),
                "ft": pm_tick.get("ft", 0.0),
                "gb": pm_tick.get("gb", 0.0),
                "dl": pm_tick.get("dl", 0.0),
            }
            with self._lock:
                # A sampler from an earlier run (stuck in a slow sensor read past the stop timeout)
                # must not add its sample to the new run's series.
                if not self._is_current_run(stop_ev, gen):
                    return
                self._samples.append(sample)
            if (now - self._last_ckpt_ts) >= 15.0:
                self._last_ckpt_ts = now
                self._persist_live_buffer()

    def _build_report(self, samples: list, is_live: bool = False) -> dict:
        if not samples:
            return {}
        n = len(samples)
        dur = round(samples[-1]["t"], 1) if n > 1 else round(n * self._interval, 1)
        gts = [s["gt"] for s in samples]
        cts = [s["ct"] for s in samples if s.get("ct", 0) > 0]
        its = [s["it"] for s in samples if s.get("it", 0) > 0]
        gps = [s["gp"] for s in samples]
        pls = [s["pl"] for s in samples if s.get("pl", 0) > 0]
        gcs = [s["gc"] for s in samples]
        gms = [s["gm"] for s in samples]
        gus = [s["gu"] for s in samples]
        mus = [s.get("mu", 0) for s in samples]
        cus = [s["cu"] for s in samples]
        pas = [s.get("pa", 0.0) for s in samples]
        pms = [s.get("pm", 0.0) for s in samples]
        eas = [s.get("ea", 0.0) for s in samples]
        dps = [s.get("dp", 0.0) for s in samples]
        vrs = [s["vr"] for s in samples]
        rms = [s["rm"] for s in samples]
        f1s = [s["f1"] for s in samples if s.get("f1", 0) > 0]
        f2s = [s["f2"] for s in samples if s.get("f2", 0) > 0]
        f3s = [s["f3"] for s in samples if s.get("f3", 0) > 0]
        ens = [s.get("en", 0) for s in samples]
        p0_cnt = sum(1 for s in samples if s.get("ps", 99) == 0)

        # Active gameplay subset (excludes 0-FPS title/pause/idle tails)
        active = [s for s in samples if s.get("gu", 0) >= 20 or s.get("fps", 0.0) >= 15.0]
        if len(active) < 3:
            active = samples
        na = len(active)

        # Energy consumption & FPS/W
        end_energy_mj = self._nvml.get_energy_mj()
        energy_wh = 0.0
        if self._start_energy_mj > 0 and end_energy_mj > self._start_energy_mj:
            energy_wh = round((end_energy_mj - self._start_energy_mj) / 3_600_000.0, 2)

        # PCIe link peak/mode
        pg_max = max((s.get("pg", 0) for s in samples), default=0)
        pw_max = max((s.get("pw", 0) for s in samples), default=0)
        pcie_str = f"Gen {pg_max} x{pw_max}" if pg_max > 0 and pw_max > 0 else ""

        # PresentMon ETW FPS/Latency/Frametime stats
        pm_sum = self._pm.get_summary(fast_live=is_live) if self._etw_enabled else {"has_fps": False}

        # Driver TDR & WHEA errors (ONLY on final/checkpoint saves — 0 ms during live polling)
        ended_iso = "" if is_live else datetime.now().isoformat()
        errs = {"nvlddmkm_errors": 0, "tdr_resets": 0, "whea_errors": 0}
        if not is_live:
            errs = query_session_driver_errors(self._meta.get("started_at", ""), ended_iso)

        active_pwr_avg = round(sum(s["gp"] for s in active) / na, 1)
        fps_per_w = round(pm_sum["avg_fps"] / active_pwr_avg, 2) if (pm_sum.get("has_fps") and active_pwr_avg > 10.0) else 0.0

        summary = {
            "duration_sec": dur,
            "sample_count": n,
            "avg_gpu_temp_c": round(sum(gts) / n, 1),
            "max_gpu_temp_c": max(gts),
            "p95_gpu_temp_c": _percentile(gts, 95),
            "avg_cpu_temp_c": round(sum(cts) / len(cts), 1) if cts else 0.0,
            "max_cpu_temp_c": max(cts) if cts else 0,
            "max_ic_temp_c": max(its) if its else 0,
            "avg_gpu_power_w": round(sum(gps) / n, 1),
            "max_gpu_power_w": max(gps),
            "active_gpu_power_w": active_pwr_avg,
            "min_enforced_power_limit_w": min(pls) if pls else 0.0,
            "total_gpu_wh": energy_wh,
            "fps_per_watt": fps_per_w,
            "avg_gpu_core_mhz": round(sum(gcs) / n, 0),
            "active_gpu_core_mhz": round(sum(s["gc"] for s in active) / na, 0),
            "max_gpu_core_mhz": max(gcs),
            "avg_gpu_mem_mhz": round(sum(gms) / n, 0),
            "avg_gpu_util_pct": round(sum(gus) / n, 1),
            "active_gpu_util_pct": round(sum(s["gu"] for s in active) / na, 1),
            "avg_gpu_mem_util_pct": round(sum(mus) / n, 1),
            "pct_p0_state": round(100.0 * p0_cnt / n, 1),
            "pcie_link": pcie_str,
            "max_nvenc_util_pct": max(ens) if ens else 0,
            "avg_cpu_util_pct": round(sum(cus) / n, 1),
            "avg_p_core_pct": round(sum(pas) / n, 1),
            "max_p_core_pct": round(max(pms), 1) if pms else 0.0,
            "avg_e_core_pct": round(sum(eas) / n, 1),
            "avg_dpc_isr_pct": round(sum(dps) / n, 2),
            "max_dpc_isr_pct": round(max(dps), 2) if dps else 0.0,
            "peak_vram_gb": max(vrs),
            "peak_ram_gb": max(rms),
            "max_fan1_rpm": max(f1s) if f1s else 0,
            "max_fan2_rpm": max(f2s) if f2s else 0,
            "max_fan3_rpm": max(f3s) if f3s else 0,
            "pct_power_capped": round(100.0 * sum(s["pc"] for s in samples) / n, 1),
            "active_pct_power_capped": round(100.0 * sum(s["pc"] for s in active) / na, 1),
            "pct_thermal_throttled": round(100.0 * sum(s["th"] for s in samples) / n, 1),
            "pct_hw_slowdown": round(100.0 * sum(s["hw"] for s in samples) / n, 1),
            "nvlddmkm_errors": errs["nvlddmkm_errors"],
            "tdr_resets": errs["tdr_resets"],
            "whea_errors": errs["whea_errors"],
        }
        summary.update(pm_sum)

        diag = diagnose_session(summary)
        step = max(1, n // 160)
        series = samples[::step]
        return {
            "id": "LIVE" if is_live else datetime.now().strftime("%Y%m%d_%H%M%S"),
            "is_live": is_live,
            "game_name": self._meta.get("game_name", "Unknown Game"),
            "profile_key": self._meta.get("profile_key", ""),
            "profile_used": self._meta.get("matched_profile_name", "Global Defaults"),
            "source": self._meta.get("source", "auto"),
            "started_at": self._meta.get("started_at", ""),
            "ended_at": ended_iso,
            "ram_freed_mb": self._meta.get("ram_freed_mb", 0.0),
            "vram_freed_mb": self._meta.get("vram_freed_mb", 0.0),
            "tuning_applied": self._meta.get("tuning_applied", {}),
            "summary": summary,
            "diagnosis": diag,
            "series": series,
        }

    def get_live_report(self) -> dict:
        if not self.is_recording():
            return {}
        with self._lock:
            samples = list(self._samples)
        if not samples:
            return {}
        return self._build_report(samples, is_live=True)

    def save_checkpoint(self, max_saved: int = 40, retention_days: float = 0.0) -> str:
        with self._lock:
            samples = list(self._samples)
        if len(samples) < 2:
            return ""
        report = self._build_report(samples, is_live=False)
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", report["game_name"]).strip("_")[:40] or "session"
        out_path = SESSIONS_DIR / f"{report['id']}_{slug}.json"
        safe_io.ensure_dir(SESSIONS_DIR)
        safe_io.write_text_atomic(out_path, json.dumps(report, indent=2))
        prune_saved_sessions(max_saved=max_saved, retention_days=retention_days)
        return str(out_path)

    def stop_sampling(self):
        """Stops the sampling thread but keeps the samples for a later stop_and_save()."""
        with self._lock:
            self._stop_ev.set()
            self._run_gen += 1
            thread = self._thread
            self._thread = None
        if thread and thread.is_alive():
            thread.join(timeout=self.STOP_JOIN_TIMEOUT_SEC)
            if thread.is_alive():
                # It exits after its current sensor read; its generation is stale, so nothing it
                # samples is recorded and the next start() gives the new sampler its own stop event.
                _tlog("WARN flight recorder sampler did not stop in time; it will exit after its current read")

    def stop_and_save(self, max_saved: int = 40, discard: bool = False, retention_days: float = 0.0) -> str:
        self.stop_sampling()
        # Save BEFORE wiping PresentMon buckets, then stop PresentMon cleanly!
        # The samples are dropped after every attempt, successful or not, so a failing save is never
        # retried on each caller tick (which would keep writing new session files and pruning history).
        try:
            with self._lock:
                samples = list(self._samples)
            if not discard:
                try:
                    safe_io.unlink(LIVE_CHECKPOINT_FILE)
                except Exception:
                    pass
            if discard or not samples:
                return ""
            n = len(samples)
            dur = round(samples[-1]["t"], 1) if n > 1 else round(n * self._interval, 1)
            if dur < 5.0 and n < 5:
                return ""  # ignore accidental 2-second blips
            return self.save_checkpoint(max_saved=max_saved, retention_days=retention_days)
        finally:
            with self._lock:
                self._samples = []
            self._pm.stop()


# Saved session reports are kept by count (telemetry.max_saved_sessions, never fewer than this) and, when
# telemetry.session_retention_days is above 0, also by age.
MIN_SAVED_SESSIONS = 5


def prune_saved_sessions(max_saved: int = 40, retention_days: float = 0.0) -> int:
    """Deletes session reports beyond the newest `max_saved` and, with retention_days > 0, older than that.

    The age limit applies to every report (the count floor only bounds the count limit). Returns how many
    files were deleted.
    """
    try:
        files = sorted(SESSIONS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return 0
    doomed = list(files[max(MIN_SAVED_SESSIONS, int(max_saved)):])
    try:
        days = float(retention_days or 0.0)
    except (TypeError, ValueError):
        days = 0.0
    if days > 0:
        cutoff = time.time() - days * 86400.0
        for p in files:
            try:
                if p not in doomed and p.stat().st_mtime < cutoff:
                    doomed.append(p)
            except OSError:
                pass
    removed = 0
    for old in doomed:
        try:
            # Deletes only inside the real sessions directory; a junctioned one is refused.
            if safe_io.unlink(old):
                removed += 1
        except Exception:
            pass
    return removed


def clear_saved_sessions(include_live_checkpoint: bool = True) -> int:
    """Deletes every saved session report (and the live checkpoint unless told not to); returns the count."""
    removed = 0
    try:
        files = list(SESSIONS_DIR.glob("*.json"))
    except OSError:
        files = []
    if include_live_checkpoint:
        files.append(LIVE_CHECKPOINT_FILE)
    for p in files:
        try:
            if safe_io.unlink(p):
                removed += 1
        except Exception:
            pass
    return removed


def list_saved_sessions(limit: int = 25) -> list:
    out = []
    for p in sorted(SESSIONS_DIR.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            d["file_path"] = str(p)
            out.append(d)
        except Exception:
            pass
    return out
