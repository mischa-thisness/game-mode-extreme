"""
Game Mode Extreme Daemon v3.2 (Game-Only Full Lockdown + Light Multitask + Embedded MCP) for Windows 11.

Runs hidden under pythonw.exe via elevated Scheduled Task \\LegionGamingModeWatcher
(InteractiveToken + HighestAvailable in WinSta0\\Default, ~21 MB RAM, <0.1% CPU).

State machine (game-only, 3-tier: Bypass / Light Multitask / Full Lockdown):
  - OFF: Normal desktop. Steam / Epic / Xbox / Battle.net / GOG / Ubisoft / EA / Playnite
    may stay open all day with ZERO changes to displays, VPN, Hex, power mode, or desktop apps.
  - LIGHT MULTITASK: Keeps desktop apps, Chrome, dual displays, desktop audio, VPN, Win-key,
    and touchpad untouched while applying power mode and recording 1 Hz NVML + PresentMon ETW telemetry.
  - LOCKDOWN: Triggered automatically 2s after an actual heavy game launches (Steam RunningAppID or
    game executable under configured game roots) OR via manual toggle.
      Applies configured power mode (restoring prior mode on exit), pauses Tailscale exit node,
      pauses Hex, isolates primary external display (disabling built-in panel & idle virtual displays
      via Win32 CCD), stops Apollo (guarded against active Artemis/SudoVDA remote streaming), companion
      tray utilities, Antigravity (+ child MCP/LS tree + PeerMesh), PowerToys, Raycast, 1Password,
      Google Chrome (graceful Restart Manager session save), WSearch, adb, and CrossDeviceResume.
  - AUTO-RESTORE: 15s after the game process exits, restores everything straight back to normal
    desktop even while Steam/launchers remain open.

Exposes local Named Pipe IPC (\\\\.\\pipe\\LegionGamingMode_v2), open to the interactive user's own logon session only,
and an embedded loopback Streamable HTTP MCP / REST v1 / OpenAPI 3.1 / SSE server (127.0.0.1:18440).
"""

import base64
import contextlib
import copy
import ctypes
from ctypes import wintypes
import json
import os
import struct
import subprocess
import sys
import threading
import time
import traceback
import uuid
import winreg
from datetime import datetime
from pathlib import Path

# The scheduled task starts Python isolated (-I), which keeps the script directory, PYTHON* variables
# and the per-user site-packages off sys.path. Sibling modules are imported from the daemon's own
# install directory only.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gme_config_patch as cfg_patch
import gme_hw_limits as hw_limits
import gme_paths
import gme_pipe
import gme_safe_io as safe_io
import gme_win32 as win32
import gaming_telemetry_hw as hw
import gaming_auto_classifier as auto_clf
_AGENT_IMPORT_ERROR = ""
try:
    import gme_agent_server as agent_srv
except Exception:
    # The daemon keeps running without MCP/REST/SSE; main() writes the reason to watcher.log.
    agent_srv = None
    _AGENT_IMPORT_ERROR = traceback.format_exc()

# ---------------------------------------------------------------------------
# Paths & Constants
# ---------------------------------------------------------------------------

USERPROFILE = Path(os.environ.get("USERPROFILE") or str(Path.home()))
USERNAME = os.environ.get("USERNAME", "User")
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA", str(USERPROFILE / "AppData" / "Local")))
CONFIG_DIR = USERPROFILE / ".config" / "gaming-mode"
CONFIG_FILE = CONFIG_DIR / "config.json"
STATE_FILE = LOCALAPPDATA / "legion-gaming-mode.state"
LOG_DIR = USERPROFILE / ".local" / "state" / "gaming-mode"
LOG_FILE = LOG_DIR / "watcher.log"
AI_BRIEF_FILE = LOG_DIR / "latest_ai_brief.md"  # written by the Control Center's AI Coach

PIPE_NAME = gme_pipe.PIPE_NAME
MUTEX_NAME = rf"Global\LegionGamingModeWatcherMutex_{USERNAME}"

TS_EXE = r"C:\Program Files\Tailscale\tailscale.exe"
LLT_EXE = r"C:\Program Files\LenovoLegionToolkit\llt.exe"
CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
ONEPASSWORD_EXE = str(LOCALAPPDATA / "Microsoft" / "WindowsApps" / "1Password.exe")
BEEPER_EXE = str(LOCALAPPDATA / "Programs" / "BeeperTexts" / "Beeper.exe")
SPACEWIN_EXE = str(USERPROFILE / "Projects" / "spacewin" / "publish" / "spacewin.exe")
SPACEWIN_DAEMON_EXE = str(USERPROFILE / "Projects" / "spacewin" / "publish" / "spacewin-daemon.exe")
ANTIGRAVITY_EXE = str(LOCALAPPDATA / "Programs" / "Antigravity" / "Antigravity.exe")
ANTIGRAVITY_TRAY_PYW = str(USERPROFILE / ".gemini" / "antigravity" / "Start-AntigravityTray.pyw")
AUDIO_HELPER_PS1 = gme_paths.AUDIO_HELPER_PS1

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200

# Background auto-classify: cheap change check (directory listing only) and a slow safety-net rescan.
AUTO_CLASSIFY_POLL_SEC = 60.0
AUTO_CLASSIFY_FALLBACK_SEC = 1800.0

# Pipe commands that only read. They run without the engine lock (against the last persisted state and
# the current config reference), so a lockdown transition, a tick or a slow probe never blocks them and
# they never block each other.
READ_ONLY_COMMANDS = frozenset({
    "", "status", "dry-run", "inspect", "telemetry", "sessions", "games-catalog",
    "classify-preview", "gpu-oc-get", "auto-classify-status", "fan-test-status",
})

FAN_TEST_MAX_SEC = 30.0

DEFAULT_CONFIG = {
    "version": 2,
    "mode": "game_only_lockdown",
    "enabled": True,
    "poll_interval_sec": 2.0,
    "game_start_confirm_sec": 2.0,
    "game_exit_debounce_sec": 15.0,
    "game_path_roots": [
        "d:\\games\\",
        "\\steamapps\\common\\",
        "\\epic games\\",
        "\\xboxgames\\",
        "\\gog galaxy\\games\\",
        "\\ubisoft game launcher\\games\\",
        "\\ea games\\",
    ],
    "ignore_game_path_substrings": [
        "\\steamworks shared\\",
        "\\steam controller configs\\",
        "\\_commonredist\\",
        "\\directx\\",
        "\\vcredist\\",
        "\\epic games\\launcher\\",
        "\\ubisoft game launcher\\cache\\",
    ],
    "ignore_game_exes": [
        "steam.exe",
        "steamwebhelper.exe",
        "steamservice.exe",
        "steamerrorreporter.exe",
        "steamerrorreporter64.exe",
        "gameoverlayui.exe",
        "gameoverlayui64.exe",
        "streaming_client.exe",
        "write_minidump.exe",
        "epicgameslauncher.exe",
        "epicwebhelper.exe",
        "crashreportclient.exe",
        "crashpad_handler.exe",
        "unitycrashhandler64.exe",
        "unitycrashhandler32.exe",
        "unrealcefsubprocess.exe",
        "easyanticheat_eos_setup.exe",
        "easyanticheat_setup.exe",
        "vcredist_x64.exe",
        "vcredist_x86.exe",
        "vc_redist.x64.exe",
        "vc_redist.x86.exe",
        "dxsetup.exe",
        "ueprereqsetup_x64.exe",
        "setup.exe",
        "unins000.exe",
        "installscript.exe",
        "systeminfosetupassistant.exe",
    ],
    "ignore_steam_appids": [228980, 431960, 1070560, 1391110, 1493710, 1628350],
    "extra_game_exes": [],
    "actions": {
        "power_mode": "extreme",
        "restore_power_mode": True,
        # Off by default: pausing the exit node sends traffic out without the VPN while gaming (opt-in, or per profile).
        "pause_tailscale_exit_node": False,
        "pause_hex": True,
        "disable_internal_display": True,
        "stop_apollo": True,
        "stop_warpkm": True,
        "stop_keysight": True,
        "stop_desklux": True,
        "stop_pixelwin": True,
        "stop_beam": True,
        "switch_audio_to_headphones": True,
        "gaming_audio_output_match": "Headphones (Realtek(R) Audio)",
        "gaming_audio_input_match": "Microphone (Realtek(R) Audio)",
        "stop_antigravity": True,
        "stop_powertoys": True,
        "stop_spacewin": True,
        "stop_raycast": True,
        "stop_1password": True,
        "stop_beeper": True,
        "stop_chrome": True,
        "stop_wsearch": True,
        "stop_adb": True,
        "stop_cross_device": True,
        "restore_all_on_exit": True,
    },
    "tuning": {
        "gpu_oc_enabled": False,
        "gpu_core_offset_mhz": 0,
        "gpu_mem_offset_mhz": 0,
        "gpu_volt_cap_mv": 950,
        "lock_vram_p0": False,
        "custom_power_limits_enabled": False,
        "cpu_pl2_watts": 195,
        "cpu_pl1_watts": 150,
        "cpu_cross_load_watts": 90,
        "cpu_temp_limit_c": 100,
        "gpu_temp_limit_c": 87,
        "fan_full_speed": False,
        "lock_win_key": False,
        "lock_touchpad": False,
        "purge_standby_ram": True,
        "boost_game_priority": True,
        "pin_launchers_to_ecores": True,
    },
    "telemetry": {
        "record_sessions": True,
        "record_fps_etw": True,
        "sample_interval_sec": 1.0,
        "max_saved_sessions": 40,
        "session_retention_days": 0,  # 0 = no age limit; otherwise reports older than this are deleted
    },
    "auto_classify": dict(auto_clf.DEFAULT_AUTO_CLASSIFY_CONFIG),
    "agent": {
        "agent_mcp_enabled": True,
        "agent_mcp_host": "127.0.0.1",
        "agent_mcp_port": 18440,
        "agent_remote_token": "",
        "agent_allow_oc": False,
    },
    "profiles": {},
}

# Win32 DLL bindings (shared instances and common prototypes live in gme_win32)
kernel32 = win32.kernel32
user32 = win32.user32
advapi32 = win32.advapi32
iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)

kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetTickCount64.argtypes = []
kernel32.GetTickCount64.restype = ctypes.c_uint64
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE

user32.GetShellWindow.argtypes = []
user32.GetShellWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_size_t),
]
user32.SendMessageTimeoutW.restype = ctypes.c_size_t
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL

advapi32.DuplicateTokenEx.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(wintypes.HANDLE),
]
advapi32.DuplicateTokenEx.restype = wintypes.BOOL

iphlpapi.GetExtendedUdpTable.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.BOOL,
    wintypes.ULONG,
    wintypes.INT,
    wintypes.ULONG,
]
iphlpapi.GetExtendedUdpTable.restype = wintypes.DWORD
iphlpapi.GetExtendedTcpTable.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.BOOL,
    wintypes.ULONG,
    wintypes.INT,
    wintypes.ULONG,
]
iphlpapi.GetExtendedTcpTable.restype = wintypes.DWORD

_log_lock = threading.Lock()


def ensure_user_dirs():
    """Creates the log and config folders. Called from main(), never at import, so importing this module
    (tests, the agent server's self-test) does not touch the user profile.

    These directories belong to the user while this process runs elevated: every write goes through
    gme_safe_io, which refuses junctions / symbolic links instead of following them."""
    for user_dir in (LOG_DIR, CONFIG_DIR):
        try:
            safe_io.ensure_dir(user_dir)
        except OSError:
            pass


def log(msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    with _log_lock:
        try:
            safe_io.append_text(LOG_FILE, line, rotate_bytes=512 * 1024, keep_bytes=128 * 1024)
        except Exception:
            pass


def _default_config() -> dict:
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _merge_with_defaults(raw: dict) -> dict:
    cfg = _default_config()
    for k, v in raw.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


# Numeric settings the engine uses directly: (low, high) per key, inclusive. Values outside are clamped.
CONFIG_NUMERIC_RANGES = {
    ("poll_interval_sec",): (0.5, 30.0),
    ("game_start_confirm_sec",): (0.0, 120.0),
    ("game_exit_debounce_sec",): (0.0, 600.0),
    ("telemetry", "sample_interval_sec"): (0.5, 60.0),
    ("telemetry", "max_saved_sessions"): (1, 10000),
    ("telemetry", "session_retention_days"): (0, 3650),
    ("agent", "agent_mcp_port"): (1, 65535),
}

_STR_LIST_KEYS = ("game_path_roots", "ignore_game_path_substrings", "ignore_game_exes", "extra_game_exes")


def _coerce_number(value, default):
    """`value` as the numeric type of `default` (int or float), or None when it is not a usable number.
    Booleans, NaN / infinity and non-numeric strings are not numbers here."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, (int, float)) or value != value or value in (float("inf"), float("-inf")):
        return None
    return int(round(value)) if isinstance(default, int) else float(value)


def _validate_block(block: dict, defaults: dict, prefix: tuple, rejected: list, fill_missing: bool = True) -> dict:
    """Copy of `block` in which every key known in `defaults` has the default's type.

    A value of the wrong type falls back to the default (or is dropped when `fill_missing` is False, as for
    per-profile overrides that fall back to the global setting); numbers given as strings are converted.
    Each correction adds one note to `rejected` (key names and expected types only, never the value)."""
    out = dict(block)
    for key, dflt in defaults.items():
        if key not in out:
            continue
        val = out[key]
        if val is None and not fill_missing:
            out.pop(key)  # an override left empty: the global setting applies
            continue
        name = ".".join(prefix + (key,))
        if isinstance(dflt, bool):
            ok = isinstance(val, bool)
            expected = "true or false"
        elif isinstance(dflt, (int, float)):
            num = _coerce_number(val, dflt)
            ok = num is not None
            expected = "a number"
            if ok:
                if num != val or type(num) is not type(val):
                    if isinstance(val, str):
                        rejected.append(f"{name}: number given as text; using it as a number")
                    out[key] = num
        elif isinstance(dflt, str):
            ok = isinstance(val, str)
            expected = "text"
        elif isinstance(dflt, list):
            ok = isinstance(val, list)
            expected = "a list"
        elif isinstance(dflt, dict):
            ok = isinstance(val, dict)
            expected = "an object"
        else:
            ok = True
            expected = ""
        if not ok:
            if fill_missing:
                out[key] = copy.deepcopy(dflt)
                rejected.append(f"{name}: expected {expected}; using the default")
            else:
                out.pop(key, None)
                rejected.append(f"{name}: expected {expected}; ignored")
    return out


def validate_config(cfg: dict) -> "tuple[dict, list]":
    """Type-checks and range-limits a merged config (see _merge_with_defaults).

    Returns the corrected copy and a list of notes, one per value that was replaced, converted or clamped.
    Only the in-memory config is corrected: config.json keeps what the user wrote, so the notes stay
    visible (log, `status`) until the file is fixed."""
    defaults = _default_config()
    rejected: list = []
    out = _validate_block(cfg, {k: v for k, v in defaults.items() if k != "profiles"}, (), rejected)
    for key in ("actions", "tuning", "telemetry", "auto_classify", "agent"):
        out[key] = _validate_block(out[key], defaults[key], (key,), rejected)
    for key in _STR_LIST_KEYS:
        items = out[key]
        kept = [s for s in items if isinstance(s, str)]
        if len(kept) != len(items):
            rejected.append(f"{key}: {len(items) - len(kept)} entr{'y' if len(items) - len(kept) == 1 else 'ies'} "
                            "that are not text ignored")
        out[key] = kept
    ids = []
    for item in out["ignore_steam_appids"]:
        num = _coerce_number(item, 0)
        if num is None:
            rejected.append("ignore_steam_appids: an entry that is not a number ignored")
        else:
            ids.append(num)
    out["ignore_steam_appids"] = ids
    for path, (lo, hi) in CONFIG_NUMERIC_RANGES.items():
        holder = out
        for part in path[:-1]:
            holder = holder[part]
        val = holder[path[-1]]
        clamped = max(lo, min(hi, val))
        if clamped != val:
            rejected.append(f"{'.'.join(path)}: outside {lo}..{hi}; using {clamped}")
            holder[path[-1]] = clamped
    profiles = out.get("profiles")
    if not isinstance(profiles, dict):
        if profiles is not None:
            rejected.append("profiles: expected an object; no per-game profiles are used")
        out["profiles"] = {}
    else:
        clean = {}
        for pkey, prof in profiles.items():
            if not isinstance(prof, dict):
                rejected.append(f"profiles.{pkey}: expected an object; profile ignored")
                continue
            prof = dict(prof)
            for sect in ("actions", "tuning"):
                if sect in prof and prof[sect] is not None:
                    if not isinstance(prof[sect], dict):
                        rejected.append(f"profiles.{pkey}.{sect}: expected an object; ignored")
                        prof.pop(sect)
                    else:
                        prof[sect] = _validate_block(prof[sect], defaults[sect], ("profiles", pkey, sect), rejected,
                                                     fill_missing=False)
            clean[pkey] = prof
        out["profiles"] = clean
    return out, rejected


# Outcome of the most recent load_config(): the parse error (None when the file was usable), the
# validation notes and the path of the copy kept of an unreadable file. Exposed through `status`.
_config_report = {"error": None, "rejected": [], "backup": ""}
_config_report_lock = threading.Lock()


def config_load_report() -> dict:
    with _config_report_lock:
        return copy.deepcopy(_config_report)


def _keep_unreadable_copy(data: bytes) -> str:
    """Keeps a byte-exact copy of an unreadable config.json next to it (config.json.corrupt-<hash>), once
    per distinct content, and returns its path ('' when the copy could not be written)."""
    import hashlib

    target = CONFIG_FILE.with_name(f"{CONFIG_FILE.name}.corrupt-{hashlib.sha256(data).hexdigest()[:12]}")
    try:
        if not target.exists():
            # latin-1 maps every byte to one character and back, so the copy is exact.
            safe_io.write_text_atomic(target, data.decode("latin-1"), encoding="latin-1")
        return str(target)
    except Exception as e:
        log(f"WARN could not keep a copy of the unreadable config.json: {e}")
        return ""


def load_config() -> dict:
    """config.json merged over the defaults and validated (see validate_config).

    A file that cannot be parsed is never replaced: the defaults are returned, a copy of the file is kept,
    and config_load_report() carries the error so callers can keep their last good config and `status`
    can show it. Writers (gme_config_patch) refuse to overwrite such a file until it is fixed."""
    cfg = _default_config()
    report = {"error": None, "rejected": [], "backup": ""}
    if CONFIG_FILE.exists():
        data = b""
        try:
            data = CONFIG_FILE.read_bytes()
            raw = json.loads(data.decode("utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("config.json does not contain a JSON object")
            cfg, report["rejected"] = validate_config(_merge_with_defaults(raw))
            for note in report["rejected"]:
                log(f"WARN config.json {note}")
        except Exception as e:
            report["error"] = f"config.json cannot be read: {e}"
            if data:
                report["backup"] = _keep_unreadable_copy(data)
            log(f"ERROR {report['error']}. It is left untouched and nothing is saved to it until it is fixed"
                + (f"; a copy is kept at {report['backup']}" if report["backup"] else "") + ".")
    else:
        try:
            safe_io.write_text_atomic(CONFIG_FILE, json.dumps(cfg, indent=2))
        except Exception:
            pass
    with _config_report_lock:
        _config_report.clear()
        _config_report.update(report)
    return cfg


def patch_config_file(ops) -> "dict | None":
    """Write only `ops` into config.json as it is on disk now and return the merged result.

    Other writers (Control Center, agents, hand edits) keep whatever they changed elsewhere in the
    file. Returns None when the file is unreadable (it is then left untouched) or cannot be written.
    """
    try:
        raw = cfg_patch.patch_file(CONFIG_FILE, ops, seed=_default_config)
    except cfg_patch.ConfigUnreadableError as e:
        log(f"WARN not saving config.json because it cannot be parsed (fix or delete it): {e}")
        return None
    except Exception as e:
        log(f"WARN failed to save config.json: {e}")
        return None
    return validate_config(_merge_with_defaults(raw))[0]


def get_boot_epoch() -> int:
    """Wall-clock boot time (now minus GetTickCount64). Shifts with clock corrections; fallback only."""
    uptime_sec = kernel32.GetTickCount64() / 1000.0
    return int((time.time() - uptime_sec) // 60) * 60


_BOOT_ID_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"


def get_boot_id() -> int:
    """Windows' boot counter (BootId, incremented on every boot); 0 when it cannot be read.

    Unlike get_boot_epoch it does not move when the wall clock is corrected, so a time sync is never
    mistaken for a reboot.
    """
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _BOOT_ID_KEY) as key:
            value, value_type = winreg.QueryValueEx(key, "BootId")
        return int(value) if value_type == winreg.REG_DWORD else 0
    except (OSError, ValueError, TypeError):
        return 0


def is_new_boot(raw_state: dict, boot_id: int, boot_epoch: int) -> bool:
    """True when the saved state was written during an earlier Windows boot.

    Compares boot IDs when both sides have one; state files written before boot IDs were recorded (or a
    machine where BootId cannot be read) fall back to the wall-clock boot epoch with a 180 s tolerance.
    """
    try:
        saved_id = int(raw_state.get("boot_id") or 0)
    except (TypeError, ValueError):
        saved_id = 0
    if saved_id and boot_id:
        return saved_id != boot_id
    try:
        saved_epoch = int(raw_state.get("boot_epoch") or 0)
    except (TypeError, ValueError):
        saved_epoch = 0
    return bool(saved_epoch and abs(saved_epoch - boot_epoch) > 180)


def run_hidden(cmd, timeout=15, env=None):
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
            # Never hand the user's own environment to an elevated child (see gme_paths.elevated_child_env).
            env=env if env is not None else gme_paths.elevated_child_env(),
        )
    except Exception as e:
        log(f"WARN cmd failed {cmd}: {e}")
        return None


# ---------------------------------------------------------------------------
# Process Enumeration & Tree Helpers (Zero-Subprocess Win32 Toolhelp)
# ---------------------------------------------------------------------------

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


PROCESSENTRY32W = win32.PROCESSENTRY32W


def snapshot_processes() -> dict:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    procs = {}
    if not snap or snap == INVALID_HANDLE_VALUE:
        return procs
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                procs[int(pe.th32ProcessID)] = {
                    "name": pe.szExeFile.lower(),
                    "ppid": int(pe.th32ParentProcessID),
                }
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return procs


def get_process_path(pid: int) -> str:
    if pid <= 4:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


_PROCESS_COMMAND_LINE_INFORMATION = 60  # PROCESSINFOCLASS, Windows 8.1 and later


def get_process_command_line(pid: int) -> "str | None":
    """The command line `pid` was started with, or None when it cannot be read."""
    if pid <= 4:
        return None
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        size = wintypes.ULONG(0)
        win32.ntdll.NtQueryInformationProcess(h, _PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(size))
        if not size.value or size.value > 1 << 20:
            return None
        buf = ctypes.create_string_buffer(size.value)
        status = win32.ntdll.NtQueryInformationProcess(
            h, _PROCESS_COMMAND_LINE_INFORMATION, buf, size.value, ctypes.byref(size)
        )
        if status < 0:
            return None
        us = win32.UNICODE_STRING.from_buffer(buf)
        if not us.Buffer or not us.Length:
            return ""
        return ctypes.wstring_at(us.Buffer, us.Length // 2)
    finally:
        kernel32.CloseHandle(h)


# GameModeExtreme.exe arguments that run a console tool (the stdio MCP server agents stay connected to, the
# client-config printer, icon export, preview render) instead of the Control Center window.
GME_NON_UI_ARGS = frozenset({"--mcp", "--mcp-config", "--help", "-h", "--export-icon", "--render-preview"})


def _command_line_args(cmdline: str) -> list:
    """The arguments after the program name, split on white space (quotes removed)."""
    s = cmdline.strip()
    if s.startswith('"'):
        end = s.find('"', 1)
        rest = s[end + 1:] if end >= 0 else ""
    else:
        parts = s.split(None, 1)
        rest = parts[1] if len(parts) > 1 else ""
    return [t.strip('"') for t in rest.split()]


def is_control_center_command_line(cmdline: "str | None") -> bool:
    """True when a GameModeExtreme.exe command line starts the Control Center window. An unreadable
    command line counts as not the Control Center, so a process that might be an agent's MCP server is
    never killed."""
    if cmdline is None:
        return False
    return not any(a.lower() in GME_NON_UI_ARGS for a in _command_line_args(cmdline))


def control_center_pids(procs: dict) -> set:
    """PIDs of running Control Center windows (GameModeExtreme.exe without a console-tool argument)."""
    return {
        pid for pid in pids_by_name(procs, {"gamemodeextreme.exe"})
        if is_control_center_command_line(get_process_command_line(pid))
    }


def collect_descendants(procs: dict, root_pids: set) -> set:
    children_map = {}
    for pid, info in procs.items():
        children_map.setdefault(info["ppid"], []).append(pid)
    visited = set(root_pids)
    stack = list(root_pids)
    while stack:
        cur = stack.pop()
        for child in children_map.get(cur, ()):
            if child not in visited:
                visited.add(child)
                stack.append(child)
    return visited


def pids_by_name(procs: dict, names: set) -> set:
    return {pid for pid, info in procs.items() if info["name"] in names}


# ---------------------------------------------------------------------------
# Unelevated (Medium-Integrity) Process Launcher via explorer.exe Token
# ---------------------------------------------------------------------------

TOKEN_DUPLICATE = 0x0002
TOKEN_QUERY = 0x0008
TOKEN_ASSIGN_PRIMARY = 0x0001
TOKEN_ADJUST_DEFAULT = 0x0080
TOKEN_ADJUST_SESSIONID = 0x0100
TOKEN_ADJUST_PRIVILEGES = 0x0020
SE_PRIVILEGE_ENABLED = 0x00000002
SecurityImpersonation = 2
TokenPrimary = 1


LUID_PRIV = win32.LUID
LUID_AND_ATTRIBUTES = win32.LUID_AND_ATTRIBUTES
TOKEN_PRIVILEGES = win32.TOKEN_PRIVILEGES


def _enable_current_privilege(priv_name: str):
    h_tok = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(h_tok)
    ):
        return
    try:
        luid = LUID_PRIV()
        if advapi32.LookupPrivilegeValueW(None, priv_name, ctypes.byref(luid)):
            tp = TOKEN_PRIVILEGES()
            tp.PrivilegeCount = 1
            tp.Privileges[0].Luid = luid
            tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
            advapi32.AdjustTokenPrivileges(h_tok, False, ctypes.byref(tp), 0, None, None)
    finally:
        kernel32.CloseHandle(h_tok)


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


advapi32.CreateProcessWithTokenW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    ctypes.POINTER(STARTUPINFOW),
    ctypes.POINTER(PROCESS_INFORMATION),
]
advapi32.CreateProcessWithTokenW.restype = wintypes.BOOL


def launch_unelevated(app_path: str, cmd_line: str, cwd: str = None, hide_window: bool = False) -> bool:
    """
    Launches a process at Medium Integrity (non-elevated) from an elevated daemon
    by duplicating explorer.exe's primary desktop token.
    """
    _enable_current_privilege("SeImpersonatePrivilege")
    _enable_current_privilege("SeIncreaseQuotaPrivilege")
    hwnd = user32.GetShellWindow()
    shell_pid = wintypes.DWORD(0)
    if hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(shell_pid))
    if not shell_pid.value:
        procs = snapshot_processes()
        exp = pids_by_name(procs, {"explorer.exe"})
        if exp:
            shell_pid = wintypes.DWORD(next(iter(exp)))
    if not shell_pid.value:
        log(f"WARN launch_unelevated: explorer.exe not found for {app_path}")
        return False

    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, shell_pid.value)
    if not h_proc:
        log(f"WARN launch_unelevated: OpenProcess(explorer) failed err={ctypes.get_last_error()}")
        return False

    h_tok = wintypes.HANDLE()
    h_dup = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(h_proc, TOKEN_DUPLICATE | TOKEN_QUERY, ctypes.byref(h_tok)):
            log(f"WARN launch_unelevated: OpenProcessToken failed err={ctypes.get_last_error()}")
            return False
        access = TOKEN_QUERY | TOKEN_DUPLICATE | TOKEN_ASSIGN_PRIMARY | TOKEN_ADJUST_DEFAULT | TOKEN_ADJUST_SESSIONID
        if not advapi32.DuplicateTokenEx(h_tok, access, None, SecurityImpersonation, TokenPrimary, ctypes.byref(h_dup)):
            log(f"WARN launch_unelevated: DuplicateTokenEx failed err={ctypes.get_last_error()}")
            return False

        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.lpDesktop = "winsta0\\default"
        if hide_window:
            si.dwFlags = 0x00000001  # STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
        pi = PROCESS_INFORMATION()
        cmd_buf = ctypes.create_unicode_buffer(cmd_line)
        flags = CREATE_NEW_PROCESS_GROUP | (CREATE_NO_WINDOW if hide_window else 0)
        ok = advapi32.CreateProcessWithTokenW(
            h_dup,
            0,
            app_path,
            cmd_buf,
            flags,
            None,
            cwd,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            log(f"WARN launch_unelevated({app_path}) failed err={ctypes.get_last_error()}")
            return False
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(pi.hProcess)
        return True
    finally:
        if h_dup:
            kernel32.CloseHandle(h_dup)
        if h_tok:
            kernel32.CloseHandle(h_tok)
        kernel32.CloseHandle(h_proc)


# ---------------------------------------------------------------------------
# Win32 CCD Display Topology Engine (PG32UCDP vs Built-In SDC420B)
# ---------------------------------------------------------------------------

QDC_ONLY_ACTIVE_PATHS = 0x00000002
SDC_TOPOLOGY_EXTEND = 0x00000004
SDC_TOPOLOGY_EXTERNAL = 0x00000008
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x00000020
SDC_VALIDATE = 0x00000040
SDC_APPLY = 0x00000080
SDC_ALLOW_CHANGES = 0x00000400

DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2

INTERNAL_TECHS = {0x80000000, 6, 11, 13}  # INTERNAL, LVDS, eDP (11), UDI_EMBEDDED
VIRTUAL_TECHS = {15, 16, 17}  # MIRACAST, INDIRECT_WIRED (SudoVDA=16), INDIRECT_VIRTUAL


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class DISPLAYCONFIG_RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", wintypes.UINT), ("Denominator", wintypes.UINT)]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("statusFlags", wintypes.UINT),
    ]


class DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("rotation", wintypes.UINT),
        ("scaling", wintypes.UINT),
        ("refreshRate", DISPLAYCONFIG_RATIONAL),
        ("scanLineOrdering", wintypes.UINT),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", wintypes.UINT),
    ]


class DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", wintypes.UINT),
    ]


class DISPLAYCONFIG_MODE_INFO(ctypes.Structure):
    _fields_ = [
        ("infoType", wintypes.UINT),
        ("id", wintypes.UINT),
        ("adapterId", LUID),
        ("data", ctypes.c_byte * 48),
    ]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("size", wintypes.UINT),
        ("adapterId", LUID),
        ("id", wintypes.UINT),
    ]


class DISPLAYCONFIG_TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("flags", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("edidManufactureId", wintypes.USHORT),
        ("edidProductCodeId", wintypes.USHORT),
        ("connectorInstance", wintypes.UINT),
        ("monitorFriendlyDeviceName", ctypes.c_wchar * 64),
        ("monitorDevicePath", ctypes.c_wchar * 128),
    ]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("viewGdiDeviceName", ctypes.c_wchar * 32),
    ]


user32.GetDisplayConfigBufferSizes.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(wintypes.UINT),
    ctypes.POINTER(wintypes.UINT),
]
user32.GetDisplayConfigBufferSizes.restype = wintypes.LONG
user32.QueryDisplayConfig.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(wintypes.UINT),
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT),
    ctypes.c_void_p,
    ctypes.c_void_p,
]
user32.QueryDisplayConfig.restype = wintypes.LONG
user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.c_void_p]
user32.DisplayConfigGetDeviceInfo.restype = wintypes.LONG
user32.SetDisplayConfig.argtypes = [
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.UINT,
]
user32.SetDisplayConfig.restype = wintypes.LONG


def query_active_displays() -> list:
    np = wintypes.UINT(0)
    nm = wintypes.UINT(0)
    rc = user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np), ctypes.byref(nm))
    if rc != 0 or np.value == 0:
        return []
    paths = (DISPLAYCONFIG_PATH_INFO * np.value)()
    modes = (DISPLAYCONFIG_MODE_INFO * max(1, nm.value))()
    rc = user32.QueryDisplayConfig(
        QDC_ONLY_ACTIVE_PATHS,
        ctypes.byref(np),
        paths,
        ctypes.byref(nm),
        modes,
        None,
    )
    if rc != 0:
        return []
    out = []
    for i in range(np.value):
        p = paths[i]
        tn = DISPLAYCONFIG_TARGET_DEVICE_NAME()
        tn.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
        tn.header.size = ctypes.sizeof(tn)
        tn.header.adapterId = p.targetInfo.adapterId
        tn.header.id = p.targetInfo.id
        user32.DisplayConfigGetDeviceInfo(ctypes.byref(tn))

        sn = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
        sn.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
        sn.header.size = ctypes.sizeof(sn)
        sn.header.adapterId = p.sourceInfo.adapterId
        sn.header.id = p.sourceInfo.id
        user32.DisplayConfigGetDeviceInfo(ctypes.byref(sn))

        tech = int(p.targetInfo.outputTechnology)
        dpath = tn.monitorDevicePath or ""
        fname = tn.monitorFriendlyDeviceName or ""
        dpath_u = dpath.upper()
        fname_u = fname.upper()
        is_virtual = (
            (tech in VIRTUAL_TECHS)
            or ("SUDO" in dpath_u)
            or ("SMK" in dpath_u)
            or ("ROOT\\DISPLAY" in dpath_u)
            or ("SUDOMAKER" in fname_u)
            or ("VIRTUAL" in fname_u)
        )
        is_internal = (not is_virtual) and ((tech in INTERNAL_TECHS) or ("SDC420B" in dpath_u))
        is_external = (not is_virtual) and (not is_internal)
        hz = 0.0
        if p.targetInfo.refreshRate.Denominator:
            hz = round(p.targetInfo.refreshRate.Numerator / p.targetInfo.refreshRate.Denominator, 2)
        out.append({
            "gdi": sn.viewGdiDeviceName,
            "name": fname or ("Legion Internal OLED" if is_internal else "Unknown"),
            "tech": tech,
            "hz": hz,
            "path": dpath,
            "is_internal": is_internal,
            "is_external": is_external,
            "is_virtual": is_virtual,
        })
    return out


def capture_display_config_snapshot() -> dict:
    """Captures exact active CCD paths + modes so 2- or 3-display layouts (incl. virtual displays) restore faithfully."""
    np = wintypes.UINT(0)
    nm = wintypes.UINT(0)
    rc = user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np), ctypes.byref(nm))
    if rc != 0 or np.value == 0:
        return {}
    paths = (DISPLAYCONFIG_PATH_INFO * np.value)()
    modes = (DISPLAYCONFIG_MODE_INFO * max(1, nm.value))()
    rc = user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np), paths, ctypes.byref(nm), modes, None)
    if rc != 0:
        return {}
    return {
        "num_paths": int(np.value),
        "num_modes": int(nm.value),
        "paths_b64": base64.b64encode(ctypes.string_at(paths, ctypes.sizeof(paths))).decode("ascii"),
        "modes_b64": base64.b64encode(ctypes.string_at(modes, ctypes.sizeof(modes))).decode("ascii"),
    }


def display_layout_matches(saved_ccd: dict) -> bool:
    """True only when the active CCD paths are byte-for-byte the ones in saved_ccd (nothing to restore).
    Any doubt (no snapshot, query failure, a different path set) answers False, so the restore runs."""
    if not saved_ccd or not saved_ccd.get("paths_b64"):
        return False
    cur = capture_display_config_snapshot()
    return (bool(cur) and cur.get("num_paths") == saved_ccd.get("num_paths")
            and cur.get("paths_b64") == saved_ccd.get("paths_b64"))


def _wait_for_displays(done, timeout_sec: float = 3.0, interval_sec: float = 0.25) -> list:
    """Polls query_active_displays() until done(displays) is true or timeout_sec passes; returns the last
    result. A topology change can land after a fixed short sleep (DisplaySwitch.exe is asynchronous)."""
    deadline = time.monotonic() + timeout_sec
    while True:
        time.sleep(interval_sec)
        after = query_active_displays()
        if done(after) or time.monotonic() >= deadline:
            return after


def _pick_isolation_target(displays: list, origins: list):
    """Index of the external display to keep: the primary one (source at desktop origin 0,0) when it is
    external, else the first external one in CCD order. origins[i] is path i's source position or None."""
    externals = [i for i, d in enumerate(displays) if d.get("is_external")]
    if not externals:
        return None
    for i in externals:
        if i < len(origins) and origins[i] == (0, 0):
            return i
    return externals[0]


def _build_single_external_ccd():
    """
    Builds a clean compacted 1-path + 2-mode CCD payload keeping ONLY the primary external
    physical monitor (PG32UCDP) at desktop origin (0,0), removing internal & virtual paths.
    With several external monitors the one Windows has as primary (source at 0,0) is kept; the first
    external path in CCD order only when the primary display is not external.
    """
    np = wintypes.UINT(0)
    nm = wintypes.UINT(0)
    rc = user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np), ctypes.byref(nm))
    if rc != 0 or np.value == 0:
        return None
    paths = (DISPLAYCONFIG_PATH_INFO * np.value)()
    modes = (DISPLAYCONFIG_MODE_INFO * max(1, nm.value))()
    rc = user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np), paths, ctypes.byref(nm), modes, None)
    if rc != 0:
        return None
    displays = query_active_displays()
    origins = []
    for i in range(min(len(displays), int(np.value))):
        m_idx = paths[i].sourceInfo.modeInfoIdx
        if m_idx < nm.value and modes[m_idx].infoType == DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE:
            origins.append(struct.unpack_from("<ii", bytes(modes[m_idx].data), 12))
        else:
            origins.append(None)
    ext_idx = _pick_isolation_target(displays, origins)
    if ext_idx is None or ext_idx >= np.value:
        return None

    src_idx = paths[ext_idx].sourceInfo.modeInfoIdx
    tgt_idx = paths[ext_idx].targetInfo.modeInfoIdx
    c_path = (DISPLAYCONFIG_PATH_INFO * 1)()
    c_path[0] = paths[ext_idx]

    # Compact to only the surviving monitor's source + target modes and force origin (0,0)
    if src_idx < nm.value and tgt_idx < nm.value:
        c_modes = (DISPLAYCONFIG_MODE_INFO * 2)()
        c_modes[0] = modes[src_idx]
        c_modes[1] = modes[tgt_idx]
        raw_d = bytearray(bytes(c_modes[0].data))
        struct.pack_into("<ii", raw_d, 12, 0, 0)
        ctypes.memmove(c_modes[0].data, bytes(raw_d), 48)
        c_path[0].sourceInfo.modeInfoIdx = 0
        c_path[0].targetInfo.modeInfoIdx = 1
        return c_path, 2, c_modes, paths, int(np.value), modes, int(nm.value), displays[ext_idx]

    return c_path, int(nm.value), modes, paths, int(np.value), modes, int(nm.value), displays[ext_idx]


def validate_display_isolation() -> dict:
    """Zero-flicker read-only Win32 SDC_VALIDATE check inside the live interactive daemon."""
    built = _build_single_external_ccd()
    if not built:
        return {"ok": False, "error": "No external display active"}
    c_path, c_nm, c_modes, orig_paths, orig_np, orig_modes, orig_nm, ext_disp = built
    rc_compact = int(user32.SetDisplayConfig(
        1, c_path, c_nm, c_modes,
        SDC_VALIDATE | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES,
    ))
    rc_topo_ext = int(user32.SetDisplayConfig(0, None, 0, None, SDC_VALIDATE | SDC_TOPOLOGY_EXTERNAL))
    rc_restore = int(user32.SetDisplayConfig(
        orig_np, orig_paths, orig_nm, orig_modes,
        SDC_VALIDATE | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES,
    ))
    return {
        "ok": (rc_compact == 0 or rc_topo_ext == 0) and rc_restore == 0,
        "external_display": ext_disp.get("name", ""),
        "rc_isolate_single_external": rc_compact,
        "rc_topology_external_fallback": rc_topo_ext,
        "rc_restore_exact_snapshot": rc_restore,
    }


def set_display_external_only() -> bool:
    """
    Isolates strictly the primary physical external monitor, disabling BOTH the
    built-in laptop panel and any idle virtual displays (e.g. SudoMaker Virtual Display)
    at the Win32 CCD / WDDM VidPN level (zero DWM composition / zero GPU scanout waste).
    """
    def _isolated(ds):
        return any(d["is_external"] for d in ds) and not any(d["is_internal"] or d["is_virtual"] for d in ds)

    built = _build_single_external_ccd()
    if built:
        c_path, c_nm, c_modes, _op, _onp, _om, _onm, ext_disp = built
        rc_iso = user32.SetDisplayConfig(
            1, c_path, c_nm, c_modes,
            SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES
        )
        if rc_iso == 0:
            after = _wait_for_displays(_isolated, timeout_sec=2.0)
            ext_active = any(d["is_external"] for d in after)
            others_active = any(d["is_internal"] or d["is_virtual"] for d in after)
            log(f"Display isolate {ext_disp.get('name', 'PG32UCDP')} -> ext={ext_active}, others={others_active}, rc={rc_iso}")
            if ext_active and not others_active:
                return True
        else:
            log(f"WARN SetDisplayConfig(single external) rc={rc_iso}, falling back to SDC_TOPOLOGY_EXTERNAL")

    rc = user32.SetDisplayConfig(0, None, 0, None, SDC_APPLY | SDC_TOPOLOGY_EXTERNAL)
    if rc != 0:
        log(f"WARN SetDisplayConfig(EXTERNAL) rc={rc}, trying DisplaySwitch /external")
        run_hidden([gme_paths.DISPLAYSWITCH_EXE, "/external"], timeout=10)
    after = _wait_for_displays(
        lambda ds: any(d["is_external"] for d in ds) and not any(d["is_internal"] for d in ds), timeout_sec=3.0)
    ext_active = any(d["is_external"] for d in after)
    int_active = any(d["is_internal"] for d in after)
    log(f"Display switch EXTERNAL -> ext_active={ext_active}, int_active={int_active}, rc={rc}")
    return ext_active and not int_active


def set_display_extend(saved_ccd: dict = None) -> bool:
    if saved_ccd and saved_ccd.get("paths_b64") and saved_ccd.get("modes_b64"):
        try:
            np = int(saved_ccd["num_paths"])
            nm = int(saved_ccd["num_modes"])
            p_bytes = base64.b64decode(saved_ccd["paths_b64"])
            m_bytes = base64.b64decode(saved_ccd["modes_b64"])
            paths = (DISPLAYCONFIG_PATH_INFO * np)()
            modes = (DISPLAYCONFIG_MODE_INFO * max(1, nm))()
            ctypes.memmove(paths, p_bytes, min(len(p_bytes), ctypes.sizeof(paths)))
            ctypes.memmove(modes, m_bytes, min(len(m_bytes), ctypes.sizeof(modes)))
            rc_snap = user32.SetDisplayConfig(
                np, paths, nm, modes,
                SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES
            )
            if rc_snap == 0:
                time.sleep(0.8)
                after = query_active_displays()
                log(f"Display restore exact CCD snapshot -> active={len(after)} displays")
                if len(after) >= 2:
                    return True
            else:
                log(f"WARN CCD snapshot restore rc={rc_snap}, falling back to SDC_TOPOLOGY_EXTEND")
        except Exception as e:
            log(f"WARN CCD snapshot decode failed: {e}")

    rc = user32.SetDisplayConfig(0, None, 0, None, SDC_APPLY | SDC_TOPOLOGY_EXTEND)
    if rc != 0:
        log(f"WARN SetDisplayConfig(EXTEND) rc={rc}, trying DisplaySwitch /extend")
        run_hidden([gme_paths.DISPLAYSWITCH_EXE, "/extend"], timeout=10)
    time.sleep(0.8)
    after = query_active_displays()
    ext_active = any(d["is_external"] for d in after)
    int_active = any(d["is_internal"] for d in after)
    log(f"Display switch EXTEND -> ext_active={ext_active}, int_active={int_active}, rc={rc}")
    return ext_active and int_active


# ---------------------------------------------------------------------------
# Apollo Active-Stream Guard & Smart BeamWin Local-SPDIF Check
# ---------------------------------------------------------------------------

AF_INET = 2
AF_INET6 = 23
ERROR_INSUFFICIENT_BUFFER = 122
UDP_TABLE_OWNER_PID = 1
TCP_TABLE_OWNER_PID_ALL = 5
MIB_TCP_STATE_ESTAB = 5
APOLLO_STREAM_UDP_PORTS = {47998, 47999, 48000, 48002, 48010}
APOLLO_RTSP_PORT = 48010


class MIB_UDPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwLocalAddr", wintypes.DWORD),
        ("dwLocalPort", wintypes.DWORD),
        ("dwOwningPid", wintypes.DWORD),
    ]


class MIB_TCPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwState", wintypes.DWORD),
        ("dwLocalAddr", wintypes.DWORD),
        ("dwLocalPort", wintypes.DWORD),
        ("dwRemoteAddr", wintypes.DWORD),
        ("dwRemotePort", wintypes.DWORD),
        ("dwOwningPid", wintypes.DWORD),
    ]


class MIB_UDP6ROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("ucLocalAddr", ctypes.c_ubyte * 16),
        ("dwLocalScopeId", wintypes.DWORD),
        ("dwLocalPort", wintypes.DWORD),
        ("dwOwningPid", wintypes.DWORD),
    ]


class MIB_TCP6ROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("ucLocalAddr", ctypes.c_ubyte * 16),
        ("dwLocalScopeId", wintypes.DWORD),
        ("dwLocalPort", wintypes.DWORD),
        ("ucRemoteAddr", ctypes.c_ubyte * 16),
        ("dwRemoteScopeId", wintypes.DWORD),
        ("dwRemotePort", wintypes.DWORD),
        ("dwState", wintypes.DWORD),
        ("dwOwningPid", wintypes.DWORD),
    ]


def _ntohs_port(dw_port: int) -> int:
    return ((dw_port & 0xFF) << 8) | ((dw_port >> 8) & 0xFF)


def _read_owner_pid_table(fetch, family: int, table_class: int, row_type, attempts: int = 4):
    """Rows of a GetExtendedUdpTable / GetExtendedTcpTable owner-PID table, or None when it cannot be read.

    The table can grow between the size probe and the fetch (ERROR_INSUFFICIENT_BUFFER); the fetch is then
    retried with the size Windows reported plus some slack instead of the table being treated as empty."""
    size = wintypes.DWORD(0)
    rc = fetch(None, ctypes.byref(size), False, family, table_class, 0)
    for _ in range(attempts):
        if rc not in (0, ERROR_INSUFFICIENT_BUFFER) or size.value == 0:
            break
        cap = size.value + 16 * ctypes.sizeof(row_type)
        size.value = cap
        buf = (ctypes.c_byte * cap)()
        rc = fetch(buf, ctypes.byref(size), False, family, table_class, 0)
        if rc == 0:
            count = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD)).contents.value
            row_size = ctypes.sizeof(row_type)
            count = min(count, max(0, (cap - 4) // row_size))
            base_addr = ctypes.addressof(buf) + 4  # dwNumEntries, then the rows (all DWORD-aligned)
            return [row_type.from_buffer_copy(ctypes.string_at(base_addr + i * row_size, row_size))
                    for i in range(count)]
    if rc == 0 and size.value == 0:
        return []
    return None


def is_apollo_actively_streaming(procs: dict, displays: list) -> tuple:
    """
    Detects a live Apollo/Artemis remote stream via sunshine.exe's bound UDP streaming sockets
    (47998-48010) or established RTSP TCP session (48010). Does NOT false-positive on an idle
    persistent SudoMaker virtual display when no client is actually streaming.
    """
    sun_pids = pids_by_name(procs, {"sunshine.exe", "apollo.exe"})
    if not sun_pids:
        return False, "sunshine not running"

    # IPv4 and IPv6: a client connected over IPv6 binds the same ports on the v6 socket only.
    for family, row_type in ((AF_INET, MIB_UDPROW_OWNER_PID), (AF_INET6, MIB_UDP6ROW_OWNER_PID)):
        try:
            rows = _read_owner_pid_table(iphlpapi.GetExtendedUdpTable, family, UDP_TABLE_OWNER_PID, row_type)
            if rows is None:
                log(f"WARN UDP table (family {family}) could not be read")
                continue
            for row in rows:
                if row.dwOwningPid in sun_pids:
                    port = _ntohs_port(row.dwLocalPort)
                    if port in APOLLO_STREAM_UDP_PORTS:
                        return True, f"apollo UDP stream port {port} bound" + (" (IPv6)" if family == AF_INET6 else "")
        except Exception as e:
            log(f"WARN UDP table check failed: {e}")

    for family, row_type in ((AF_INET, MIB_TCPROW_OWNER_PID), (AF_INET6, MIB_TCP6ROW_OWNER_PID)):
        try:
            rows = _read_owner_pid_table(iphlpapi.GetExtendedTcpTable, family, TCP_TABLE_OWNER_PID_ALL, row_type)
            if rows is None:
                log(f"WARN TCP table (family {family}) could not be read")
                continue
            for row in rows:
                if row.dwOwningPid in sun_pids and row.dwState == MIB_TCP_STATE_ESTAB:
                    port = _ntohs_port(row.dwLocalPort)
                    if port == APOLLO_RTSP_PORT:
                        return True, "apollo RTSP session established" + (" (IPv6)" if family == AF_INET6 else "")
        except Exception as e:
            log(f"WARN TCP table check failed: {e}")

    return False, "idle"


def audio_helper_command(*args: str) -> list:
    """gaming_audio_helper.ps1 command line. When the install directory is admin-only, the helper may
    cache its compiled CoreAudio wrapper there instead of compiling it on every start."""
    cmd = gme_paths.powershell_file_command(AUDIO_HELPER_PS1, *args)
    cache_dir = gme_paths.helper_cache_dir()
    if cache_dir:
        cmd.extend(["-CacheDir", cache_dir])
    return cmd


# Dry-run previews (UI load, every Overview save, gme_status include_dry_run) may reuse an inspect result
# this young instead of starting the audio helper again. Lockdown entry always inspects afresh, and any
# switch or restore through the helper clears the cache.
AUDIO_INSPECT_CACHE_SEC = 20.0
_audio_inspect_lock = threading.Lock()
_audio_inspect_cache = {"key": None, "at": 0.0, "result": None}


def _invalidate_audio_inspect_cache():
    with _audio_inspect_lock:
        _audio_inspect_cache.update(key=None, at=0.0, result=None)


def inspect_audio_endpoints(cfg: dict, max_age_sec: float = 0.0) -> dict:
    act = cfg.get("actions", {})
    out_match = act.get("gaming_audio_output_match", "Headphones (Realtek(R) Audio)")
    in_match = act.get("gaming_audio_input_match", "Microphone (Realtek(R) Audio)")
    if not os.path.exists(AUDIO_HELPER_PS1):
        return {"ok": False, "error": "gaming_audio_helper.ps1 missing"}
    key = (out_match, in_match)
    if max_age_sec > 0:
        with _audio_inspect_lock:
            c = _audio_inspect_cache
            if c["key"] == key and c["result"] is not None and (time.monotonic() - c["at"]) <= max_age_sec:
                return json.loads(c["result"])
    r = run_hidden(
        audio_helper_command("-Action", "inspect", "-OutMatch", out_match, "-InMatch", in_match),
        timeout=10,
        env=gme_paths.powershell_child_env(),
    )
    if r and r.returncode == 0 and r.stdout.strip():
        try:
            res = json.loads(r.stdout.strip().splitlines()[-1])
            if isinstance(res, dict) and res.get("ok"):
                with _audio_inspect_lock:
                    _audio_inspect_cache.update(key=key, at=time.monotonic(), result=json.dumps(res))
            return res
        except Exception as e:
            log(f"WARN audio inspect parse failed: {e}")
    return {"ok": False, "error": (r.stderr.strip() if r else "helper failed")}


def set_audio_endpoints(out_id: str, in_id: str) -> dict:
    if not os.path.exists(AUDIO_HELPER_PS1) or (not out_id and not in_id):
        return {"ok": False, "out_ok": False, "in_ok": False}
    _invalidate_audio_inspect_cache()
    cmd = audio_helper_command("-Action", "set")
    if out_id:
        cmd.extend(["-OutId", out_id])
    if in_id:
        cmd.extend(["-InId", in_id])
    r = run_hidden(cmd, timeout=10, env=gme_paths.powershell_child_env())
    _invalidate_audio_inspect_cache()
    if r and r.returncode == 0 and r.stdout.strip():
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except Exception as e:
            log(f"WARN audio set parse failed: {e}")
    return {"ok": False, "out_ok": False, "in_ok": False}


def restore_audio_endpoints(saved_audio: dict) -> bool:
    if not saved_audio or not os.path.exists(AUDIO_HELPER_PS1):
        return False
    dr = saved_audio.get("default_render") or {}
    dc = saved_audio.get("default_capture") or {}
    _invalidate_audio_inspect_cache()
    cmd = audio_helper_command(
        "-Action",
        "restore",
        "-R0", (dr.get("role0") or {}).get("id", ""),
        "-R1", (dr.get("role1") or {}).get("id", ""),
        "-R2", (dr.get("role2") or {}).get("id", ""),
        "-C0", (dc.get("role0") or {}).get("id", ""),
        "-C1", (dc.get("role1") or {}).get("id", ""),
        "-C2", (dc.get("role2") or {}).get("id", ""),
    )
    r = run_hidden(cmd, timeout=10, env=gme_paths.powershell_child_env())
    _invalidate_audio_inspect_cache()
    return bool(r and r.returncode == 0)


# ---------------------------------------------------------------------------
# Active Game Detection (Game-Only; Launchers Alone Never Trigger)
# ---------------------------------------------------------------------------

def get_steam_running_appid() -> int:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            val, _ = winreg.QueryValueEx(k, "RunningAppID")
            return int(val)
    except Exception:
        return 0


def detect_active_games_detailed(procs: dict, cfg: dict) -> tuple:
    """
    Returns (sorted_game_ids, exe_to_full_path_map).
    Also respects ignore_steam_appids for process-path matches inside ignored Steam game folders
    so an ignored AppID never slips through via game_path_roots.
    """
    games = []
    game_paths = {}
    ignore_appids = set(cfg.get("ignore_steam_appids", []))
    appid = get_steam_running_appid()
    if appid > 0 and appid not in ignore_appids:
        games.append(f"steam:appid:{appid}")

    catalog = hw.discover_installed_games(use_cache=True)
    ignored_install_paths = [
        g["install_path"]
        for g in catalog
        if g.get("appid") in ignore_appids and g.get("install_path")
    ]

    roots = [r.lower() for r in cfg.get("game_path_roots", [])]
    ignore_subs = [s.lower() for s in cfg.get("ignore_game_path_substrings", [])]
    ignore_exes = {e.lower() for e in cfg.get("ignore_game_exes", [])}
    extra_exes = {e.lower() for e in cfg.get("extra_game_exes", [])}

    fast_skip = {
        "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
        "lsass.exe", "svchost.exe", "fontdrvhost.exe", "dwm.exe", "winlogon.exe",
        "explorer.exe", "chrome.exe", "msedgewebview2.exe", "antigravity.exe",
        "language_server.exe", "node.exe", "python.exe", "pythonw.exe", "conhost.exe",
        "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "searchhost.exe",
        "searchindexer.exe", "runtimebroker.exe", "audiodg.exe", "taskhostw.exe",
        "sihost.exe", "ctfmon.exe", "wmiprvse.exe", "wudfhost.exe", "tailscaled.exe",
        "tailscale-ipn.exe", "nvdisplay.container.exe", "msmpeng.exe", "nissrv.exe",
        "1password.exe", "beeper.exe", "raycast.exe", "powertoys.exe", "beamwin.exe", "warpkmwin.exe",
        "keysightwin.exe", "deskluxwin.exe", "pixelwin.exe", "gamemodeextreme.exe",
        "sunshine.exe", "sunshinesvc.exe",
        "lenovo legion toolkit.exe", "hex.exe", "adb.exe", "steam.exe", "steamwebhelper.exe",
    }

    seen_game_exes = set()
    for pid, info in procs.items():
        name = info["name"]
        if name in extra_exes and name not in seen_game_exes:
            seen_game_exes.add(name)
            path = get_process_path(pid)
            if path:
                game_paths[name] = path
            games.append(f"exe:{name}")
            continue
        if name in fast_skip or name in ignore_exes or name in seen_game_exes:
            continue
        path = get_process_path(pid)
        if not path:
            continue
        pl = path.lower()
        if any(sub in pl for sub in ignore_subs):
            continue
        if any(pl.startswith(ip) for ip in ignored_install_paths):
            continue
        if any(root in pl for root in roots):
            seen_game_exes.add(name)
            game_paths[name] = path
            games.append(f"path:{name}")

    return sorted(games), game_paths


# ---------------------------------------------------------------------------
# Service, Scheduled Task, Window & App Control Helpers
# ---------------------------------------------------------------------------

WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
ENDSESSION_CLOSEAPP = 0x00000001
SMTO_ABORTIFHUNG = 0x0002

WNDENUMPROC = win32.WNDENUMPROC


def enum_windows_for_pids(target_pids: set, visible_only: bool = True, class_filter: str = None) -> list:
    matched = []

    def cb(hwnd, _lparam):
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) not in target_pids:
            return True
        if class_filter:
            cbuf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cbuf, 128)
            if cbuf.value != class_filter:
                return True
        matched.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return matched


def is_service_running(svc_name: str) -> bool:
    r = run_hidden([gme_paths.SC_EXE, "query", svc_name], timeout=8)
    return bool(r and r.returncode == 0 and "RUNNING" in (r.stdout or ""))


def stop_service(svc_name: str, wait_sec: float = 8.0) -> bool:
    if not is_service_running(svc_name):
        return False
    run_hidden([gme_paths.SC_EXE, "stop", svc_name], timeout=10)
    deadline = time.monotonic() + wait_sec
    while time.monotonic() < deadline:
        r = run_hidden([gme_paths.SC_EXE, "query", svc_name], timeout=5)
        if r and "STOPPED" in (r.stdout or ""):
            return True
        time.sleep(0.35)
    return True


def start_service(svc_name: str):
    if not is_service_running(svc_name):
        run_hidden([gme_paths.SC_EXE, "start", svc_name], timeout=12)


# Task Scheduler 2.0 COM API (taskschd.h), called through raw vtables: the state is an enum, whereas the
# Status column of `schtasks /Query` is translated ("Running" is "Wird ausgeführt" on German Windows).
_ole32 = ctypes.WinDLL("ole32")
_oleaut32 = ctypes.WinDLL("oleaut32")
_HRESULT = ctypes.c_long


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _VARIANT(ctypes.Structure):
    # 16 bytes on 32-bit, 24 bytes on 64-bit Windows; an all-zero VARIANT is VT_EMPTY.
    _fields_ = [("vt", wintypes.USHORT), ("wReserved1", wintypes.WORD), ("wReserved2", wintypes.WORD),
                ("wReserved3", wintypes.WORD), ("data", ctypes.c_void_p * 2)]


def _guid(text: str) -> _GUID:
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


_CLSID_TaskScheduler = _guid("0F87369F-A4E5-4CFC-BD3E-73E6154572DD")
_IID_ITaskService = _guid("2FABA4C7-4DA9-4013-9697-20CC3FD40F85")
_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_ole32.CoInitializeEx.restype = _HRESULT
_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None
_ole32.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
                                    ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
_ole32.CoCreateInstance.restype = _HRESULT
_oleaut32.SysAllocString.argtypes = [wintypes.LPCWSTR]
_oleaut32.SysAllocString.restype = ctypes.c_void_p
_oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
_oleaut32.SysFreeString.restype = None

TASK_STATE_RUNNING = 4
# Vtable slots after IUnknown (0-2) and IDispatch (3-6).
_ITASKSERVICE_GETFOLDER, _ITASKSERVICE_CONNECT = 7, 10
_ITASKFOLDER_GETTASK = 13
_IREGISTEREDTASK_GET_STATE = 9
_HR_NOT_FOUND = {0x80070002, 0x80070003}  # HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND / ERROR_PATH_NOT_FOUND)


def _com_call(obj, slot: int, argtypes: list, *args) -> int:
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, *argtypes)(vtbl[slot])
    return int(fn(obj, *args)) & 0xFFFFFFFF


def _task_state_via_com(task_name: str):
    """TASK_STATE of a registered task (4 = running, 3 = ready, ...), 0 when no such task exists, or None
    when the Task Scheduler COM API could not answer (the caller then falls back to schtasks)."""
    hr_init = int(_ole32.CoInitializeEx(None, 0)) & 0xFFFFFFFF  # COINIT_MULTITHREADED
    uninit = hr_init in (0, 1)  # S_OK / S_FALSE; RPC_E_CHANGED_MODE: COM is already up on this thread
    svc, folder, task = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    bstrs = []
    try:
        if _ole32.CoCreateInstance(ctypes.byref(_CLSID_TaskScheduler), None, 1,  # CLSCTX_INPROC_SERVER
                                   ctypes.byref(_IID_ITaskService), ctypes.byref(svc)) != 0 or not svc:
            return None
        empty = _VARIANT()
        if _com_call(svc, _ITASKSERVICE_CONNECT, [_VARIANT] * 4, empty, empty, empty, empty):
            return None
        path = task_name if task_name.startswith("\\") else "\\" + task_name
        folder_path, _, name = path.rpartition("\\")
        bstrs = [_oleaut32.SysAllocString(folder_path or "\\"), _oleaut32.SysAllocString(name)]
        if not all(bstrs):
            return None
        out = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        hr = _com_call(svc, _ITASKSERVICE_GETFOLDER, out, bstrs[0], ctypes.byref(folder))
        if not hr:
            hr = _com_call(folder, _ITASKFOLDER_GETTASK, out, bstrs[1], ctypes.byref(task))
        if hr:
            return 0 if hr in _HR_NOT_FOUND else None
        state = ctypes.c_int(0)
        if _com_call(task, _IREGISTEREDTASK_GET_STATE, [ctypes.POINTER(ctypes.c_int)], ctypes.byref(state)):
            return None
        return int(state.value)
    except Exception:
        return None
    finally:
        for obj in (task, folder, svc):
            if obj:
                try:
                    _com_call(obj, 2, [])  # IUnknown::Release
                except Exception:
                    pass
        for b in bstrs:
            if b:
                _oleaut32.SysFreeString(b)
        if uninit:
            _ole32.CoUninitialize()


def is_scheduled_task_running(task_name: str) -> bool:
    state = _task_state_via_com(task_name)
    if state is not None:
        return state == TASK_STATE_RUNNING
    # Fallback only: the Status text of schtasks is localized, so this works on English Windows alone.
    r = run_hidden([gme_paths.SCHTASKS_EXE, "/Query", "/TN", task_name, "/FO", "LIST"], timeout=6)
    return bool(r and r.returncode == 0 and "Running" in (r.stdout or ""))


def stop_scheduled_task_and_exes(task_name: str, exe_names: set, procs: dict) -> bool:
    present = bool(pids_by_name(procs, exe_names))
    if not present and not is_scheduled_task_running(task_name):
        return False
    run_hidden([gme_paths.SCHTASKS_EXE, "/End", "/TN", task_name], timeout=8)
    time.sleep(0.3)
    for exe in exe_names:
        run_hidden([gme_paths.TASKKILL_EXE, "/F", "/IM", exe], timeout=6)
    return True


def start_scheduled_task(task_name: str):
    run_hidden([gme_paths.SCHTASKS_EXE, "/Run", "/TN", task_name], timeout=10)


def kill_process_tree_by_names(root_names: set, procs: dict, graceful_close: bool = False, wait_sec: float = 2.0) -> bool:
    my_pid = os.getpid()
    roots = pids_by_name(procs, root_names) - {my_pid}
    if not roots:
        return False
    all_pids = collect_descendants(procs, roots) - {my_pid}

    if graceful_close:
        for hwnd in enum_windows_for_pids(roots, visible_only=True):
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            cur = snapshot_processes()
            if not (roots & set(cur.keys())):
                break
            time.sleep(0.25)

    cur = snapshot_processes()
    for pid in (roots & set(cur.keys())):
        run_hidden([gme_paths.TASKKILL_EXE, "/F", "/T", "/PID", str(pid)], timeout=8)
    cur2 = snapshot_processes()
    for pid in (all_pids & set(cur2.keys())):
        run_hidden([gme_paths.TASKKILL_EXE, "/F", "/PID", str(pid)], timeout=5)
    return True


def stop_chrome_gracefully(procs: dict) -> dict:
    chrome_pids = pids_by_name(procs, {"chrome.exe"})
    if not chrome_pids:
        return {"was_running": False, "had_visible_windows": False}

    vis_hwnds = [
        h for h in enum_windows_for_pids(chrome_pids, visible_only=True, class_filter="Chrome_WidgetWin_1")
        if user32.GetWindowTextLengthW(h) > 0
    ]
    had_visible = len(vis_hwnds) > 0
    root_pids = {pid for pid in chrome_pids if procs[pid]["ppid"] not in chrome_pids}
    target_hwnds = enum_windows_for_pids(root_pids or chrome_pids, visible_only=False, class_filter="Chrome_WidgetWin_1")

    sent = False
    for hwnd in (vis_hwnds[:1] or target_hwnds[:1]):
        res = ctypes.c_size_t(0)
        user32.SendMessageTimeoutW(
            hwnd, WM_QUERYENDSESSION, 0, ENDSESSION_CLOSEAPP, SMTO_ABORTIFHUNG, 2000, ctypes.byref(res)
        )
        user32.SendMessageTimeoutW(
            hwnd, WM_ENDSESSION, 1, ENDSESSION_CLOSEAPP, SMTO_ABORTIFHUNG, 3000, ctypes.byref(res)
        )
        sent = True

    if not sent:
        for hwnd in vis_hwnds:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not pids_by_name(snapshot_processes(), {"chrome.exe"}):
            break
        time.sleep(0.25)

    if pids_by_name(snapshot_processes(), {"chrome.exe"}):
        run_hidden([gme_paths.TASKKILL_EXE, "/F", "/IM", "chrome.exe"], timeout=8)

    return {"was_running": True, "had_visible_windows": had_visible}


def get_power_mode() -> str:
    if not os.path.exists(LLT_EXE):
        return ""
    r = run_hidden([LLT_EXE, "feature", "get", "power-mode"], timeout=8)
    if r and r.returncode == 0:
        lines = (r.stdout or "").strip().splitlines()
        if lines:
            return lines[-1].strip().lower()
    return ""


def set_power_mode(mode: str):
    if mode and os.path.exists(LLT_EXE):
        run_hidden([LLT_EXE, "feature", "set", "power-mode", mode], timeout=10)


def notify_vpn_change(title: str, body: str):
    """Logs and toasts every change of VPN egress, so it never changes silently."""
    log(f"VPN egress: {title} -- {body}")
    try:
        threading.Thread(
            target=auto_clf.send_windows_toast, args=(title, body, launch_unelevated), daemon=True
        ).start()
    except Exception as e:
        log(f"WARN VPN toast failed: {e!r}")


def notify_recovery(title: str, body: str):
    """Logs and toasts the outcome of a restore the user did not start (reboot or crash recovery)."""
    log(f"Recovery: {title} -- {body}")
    try:
        threading.Thread(
            target=auto_clf.send_windows_toast, args=(title, body, launch_unelevated), daemon=True
        ).start()
    except Exception as e:
        log(f"WARN recovery toast failed: {e!r}")


def set_exit_node(exit_node: str) -> bool:
    """`tailscale set --exit-node=<exit_node>` ("" clears it). True only when tailscale reported success."""
    if not os.path.exists(TS_EXE):
        return False
    res = run_hidden([TS_EXE, "set", f"--exit-node={exit_node}"], timeout=12)
    return bool(res is not None and res.returncode == 0)


def get_current_exit_node() -> str:
    if not os.path.exists(TS_EXE):
        return ""
    r_prefs = run_hidden([TS_EXE, "debug", "prefs"], timeout=8)
    if r_prefs and r_prefs.returncode == 0:
        try:
            prefs = json.loads(r_prefs.stdout)
            auto_en = prefs.get("AutoExitNode", "")
            if auto_en:
                return f"auto:{auto_en}"
        except Exception:
            pass
    r = run_hidden([TS_EXE, "status", "--json"], timeout=8)
    if r and r.returncode == 0:
        try:
            j = json.loads(r.stdout)
            en = j.get("ExitNodeStatus") or {}
            en_id = en.get("ID")
            if en_id:
                for p in (j.get("Peer") or {}).values():
                    if p.get("ID") == en_id:
                        return str(p.get("DNSName", "")).rstrip(".")
        except Exception:
            pass
    return ""


# ---------------------------------------------------------------------------
# Effects: the lockdown engine's single seam to the machine
# ---------------------------------------------------------------------------

def _effect(name: str):
    """An Effects method that calls the module-level function `name`. The function is looked up at call
    time, so code (and tests) that replace the module function keep working unchanged."""
    def call(self, *args, **kwargs):
        return globals()[name](*args, **kwargs)
    call.__name__ = name
    call.__qualname__ = f"Effects.{name}"
    call.__doc__ = f"Calls {name}()."
    return call


class Effects:
    """Every call through which GamingModeEngine and the restore path read or change the machine.

    The engine (GamingModeEngine(effects=...)) and the module-level apply / restore helpers (fx=...) call
    these instead of the module functions, so tests can pass a recording fake (tests/gme_fakes.py) and drive
    enter, exit, tick, commands and reboot recovery without touching processes, services, scheduled tasks,
    displays, audio, power, the VPN or the hardware. This default implementation calls the module functions
    exactly as before, so the daemon's behaviour does not change.
    """

    # Commands, processes and windows
    run_hidden = _effect("run_hidden")
    snapshot_processes = _effect("snapshot_processes")
    kill_process_tree_by_names = _effect("kill_process_tree_by_names")
    stop_chrome_gracefully = _effect("stop_chrome_gracefully")
    launch_unelevated = _effect("launch_unelevated")
    enum_windows_for_pids = _effect("enum_windows_for_pids")
    control_center_pids = _effect("control_center_pids")
    detect_active_games_detailed = _effect("detect_active_games_detailed")

    # Windows services and scheduled tasks
    is_service_running = _effect("is_service_running")
    stop_service = _effect("stop_service")
    start_service = _effect("start_service")
    is_scheduled_task_running = _effect("is_scheduled_task_running")
    stop_scheduled_task_and_exes = _effect("stop_scheduled_task_and_exes")
    start_scheduled_task = _effect("start_scheduled_task")

    # Displays and the Apollo streaming guard
    query_active_displays = _effect("query_active_displays")
    capture_display_config_snapshot = _effect("capture_display_config_snapshot")
    display_layout_matches = _effect("display_layout_matches")
    set_display_external_only = _effect("set_display_external_only")
    set_display_extend = _effect("set_display_extend")
    validate_display_isolation = _effect("validate_display_isolation")
    is_apollo_actively_streaming = _effect("is_apollo_actively_streaming")

    # Audio endpoints
    inspect_audio_endpoints = _effect("inspect_audio_endpoints")
    set_audio_endpoints = _effect("set_audio_endpoints")
    restore_audio_endpoints = _effect("restore_audio_endpoints")

    # Legion power mode, Tailscale exit node and user notifications
    get_power_mode = _effect("get_power_mode")
    set_power_mode = _effect("set_power_mode")
    get_current_exit_node = _effect("get_current_exit_node")
    set_exit_node = _effect("set_exit_node")
    notify_vpn_change = _effect("notify_vpn_change")
    notify_recovery = _effect("notify_recovery")

    # Config and boot identity
    load_config = _effect("load_config")
    config_load_report = _effect("config_load_report")
    get_boot_epoch = _effect("get_boot_epoch")
    get_boot_id = _effect("get_boot_id")

    # Clock and threads
    def monotonic(self) -> float:
        return time.monotonic()

    def wall_time(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def spawn(self, target, *args) -> None:
        """Runs target(*args) on a daemon thread."""
        threading.Thread(target=target, args=args, daemon=True).start()

    def window_text_length(self, hwnd) -> int:
        return user32.GetWindowTextLengthW(hwnd)

    @property
    def hw(self):
        """Hardware, telemetry and game-catalog calls (NVML, EC/WMI helper, GPU OC, Legion Toolkit features,
        RAM purge, CPU affinity, profile resolution): the gaming_telemetry_hw module."""
        return hw


DEFAULT_EFFECTS = Effects()


# ---------------------------------------------------------------------------
# Game-Only Full Lockdown Engine (OFF <-> LOCKDOWN)
# ---------------------------------------------------------------------------

# Exit retries a failed restore step on each later attempt (tick / 'off'); after this many attempts the
# remainder is recorded under state['unrestored'] and the lockdown is released anyway.
MAX_RESTORE_ATTEMPTS = 5

# Snapshot keys restored only when actions.restore_all_on_exit is on (services, tray tools, desktop apps).
APP_RESTORE_KEYS = (
    "apollo_stopped", "wsearch_stopped", "warpkm_stopped", "beam_stopped", "keysight_stopped",
    "desklux_stopped", "pixelwin_stopped", "hex_stopped", "powertoys_stopped", "spacewin_stopped",
    "raycast_stopped", "onepassword_stopped", "beeper_stopped", "chrome_stopped",
    "chrome_had_visible_windows", "peermesh_stopped", "antigravity_tray_stopped", "antigravity_stopped",
)


def _unrestored_exit_node(raw_state: dict) -> str:
    """Exit node left behind in state['unrestored'] by an exit that gave up retrying."""
    unrestored = raw_state.get("unrestored")
    if not isinstance(unrestored, dict) or not isinstance(unrestored.get("snapshot"), dict):
        return ""
    return str(unrestored["snapshot"].get("exit_node") or "")


# Snapshot fields the `status` command returns. The rest (VPN exit node name, prior audio endpoint IDs, the
# saved display topology, prior hardware values, pinned PIDs) stays in the state file for the restore only.
PUBLIC_SNAPSHOT_KEYS = (
    "enabled_at", "game_name", "profile_key", "profile_used", "multitask_mode", "power_mode_applied",
    "apollo_streaming_guard", "display_switched_external", "audio_switched_headphones", "gpu_oc_applied",
    "vram_p0_locked", "fan_fullspeed_set", "ec_limits_written",
)


def _candidate_tiers(resolved: dict) -> dict:
    """{profile key: tier} for every game in a profile resolution (0 bypass, 1 light, 2 full)."""
    out = {}
    for c in (resolved or {}).get("all_candidates") or [resolved or {}]:
        key = c.get("profile_key") or c.get("game_name") or ""
        if key:
            out[key] = int(c.get("tier", 0) or 0)
    return out


def public_snapshot(snap) -> dict:
    """The parts of a lockdown snapshot that status readers need: names and flags, no identifiers."""
    if not isinstance(snap, dict):
        return {}
    out = {k: snap[k] for k in PUBLIC_SNAPSHOT_KEYS if k in snap}
    for k, v in snap.items():
        if k.endswith("_stopped") and isinstance(v, bool):
            out[k] = v
    if snap:
        out["exit_node_paused"] = bool(snap.get("exit_node"))
    return out


def public_unrestored(unrestored) -> dict:
    """state['unrestored'] for status readers: when and what failed, without the snapshot's identifiers."""
    if not isinstance(unrestored, dict) or not unrestored:
        return {}
    out = {k: unrestored[k] for k in ("at", "reason", "failed_steps") if k in unrestored}
    if isinstance(unrestored.get("snapshot"), dict):
        out["snapshot"] = public_snapshot(unrestored["snapshot"])
    return out


def _display_names_only(displays) -> list:
    """Display records without the monitor device path (it carries EDID-derived instance IDs)."""
    keep = ("name", "gdi", "hz", "is_internal", "is_virtual", "is_external")
    return [{k: d[k] for k in keep if k in d} for d in (displays or []) if isinstance(d, dict)]


def _audio_names_only(info):
    """audio_info without endpoint IDs: every 'id' becomes a has_id flag so callers can still tell a match."""
    if isinstance(info, dict):
        out = {}
        for k, v in info.items():
            if k.lower() == "id":
                out["has_id"] = bool(v)
            elif k.lower().endswith("_id") or k.endswith("Id"):
                continue
            else:
                out[k] = _audio_names_only(v)
        return out
    if isinstance(info, list):
        return [_audio_names_only(v) for v in info]
    return info


def _raise(message: str):
    """Raises from inside a lambda restore step, so a step that reports failure is kept for retry."""
    raise RuntimeError(message)


def _cleared_snapshot_value(value):
    """The 'nothing to restore' value of a snapshot entry, keeping its JSON type."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return 0
    if isinstance(value, str):
        return ""
    if isinstance(value, list):
        return []
    if isinstance(value, dict):
        return {}
    return None


# Snapshot entries a reboot undoes by itself: the NVML memory-clock lock and NVAPI GPU offsets reset with
# the driver, pinned PIDs no longer exist, and the stopped services and tray apps come back through their
# own startup entries. After a reboot they are cleared without action, because "restoring" them would
# overwrite settings re-applied at boot or start apps a second time.
REBOOT_RESETS_KEYS = (
    "vram_p0_locked", "gpu_oc_applied", "prior_gpu_core_mhz", "prior_gpu_mem_mhz", "prior_gpu_oc_known",
    "prior_gpu_vf_deltas_khz", "ecore_pinned_pids",
) + APP_RESTORE_KEYS

# Snapshot keys of one GPU OC restore step (gpu_oc_applied first: it decides whether the step runs).
GPU_OC_KEYS = ("gpu_oc_applied", "prior_gpu_core_mhz", "prior_gpu_mem_mhz", "prior_gpu_oc_known",
               "prior_gpu_vf_deltas_khz")


def capture_prior_gpu_oc(rec: dict, *, fx: Effects = None) -> bool:
    """Reads the live P0 core/memory offsets and VF-curve deltas into the snapshot before a per-game OC
    overwrites them, so the exit restores the user's own state (an LLT/Afterburner curve or undervolt)
    instead of stock. Returns False when they could not be read; the exit then falls back to stock."""
    fx = fx or DEFAULT_EFFECTS
    prior = fx.hw.get_gpu_oc(with_vf_curve=True)
    if not isinstance(prior, dict) or not prior.get("ok"):
        log(f"WARNING: could not read the current GPU OC before applying one ({(prior or {}).get('error')}); "
            "it will be reset to stock at exit")
        return False
    vf = prior.get("vf_deltas_khz")
    rec["prior_gpu_core_mhz"] = int(prior.get("core_mhz") or 0)
    rec["prior_gpu_mem_mhz"] = int(prior.get("mem_mhz") or 0)
    rec["prior_gpu_vf_deltas_khz"] = [int(d) for d in vf] if isinstance(vf, list) else []
    rec["prior_gpu_oc_known"] = True
    return True


def apply_gpu_oc(tun: dict, rec: dict, save, *, fx: Effects = None) -> None:
    """Applies the profile's GPU OC after capturing the prior state. The intent is persisted before the
    helper runs, so a helper that times out after NVAPI accepted the offsets is still reverted at exit;
    it is cleared only when the helper ran to completion and reported that it wrote nothing."""
    fx = fx or DEFAULT_EFFECTS
    if not tun.get("gpu_oc_enabled", False):
        return
    core_off = int(tun.get("gpu_core_offset_mhz", 0))
    mem_off = int(tun.get("gpu_mem_offset_mhz", 0))
    volt_cap = int(tun.get("gpu_volt_cap_mv", 0) or 0)
    if core_off == 0 and mem_off == 0 and volt_cap <= 0:
        return
    capture_prior_gpu_oc(rec, fx=fx)
    rec["gpu_oc_applied"] = True
    save()
    res_oc = fx.hw.set_gpu_oc(core_off, mem_off, volt_cap)
    if res_oc.get("ok"):
        log(
            f"GPU OC applied: core={res_oc.get('applied_core_mhz')} MHz, "
            f"mem={res_oc.get('applied_mem_mhz')} MHz, "
            f"volt_cap={res_oc.get('applied_volt_cap_mv')} mV (max={res_oc.get('capped_max_mhz')} MHz)"
        )
    elif hw.helper_write_may_have_applied(res_oc):
        log(f"WARNING: GPU OC outcome unknown ({res_oc.get('error')}); it will be reverted at exit")
    else:
        rec["gpu_oc_applied"] = False
        save()
        log(f"GPU OC not applied: {res_oc.get('error')}")


def apply_ec_tuning(tun: dict, rec: dict, save, *, fx: Effects = None, ec_machine_types=None) -> None:
    """Custom EC power limits and fan full speed, each only when the profile asks for it.

    The current EC values are read first and stored in the snapshot (prior_ec_limits / prior_fan_fullspeed)
    so the exit puts back exactly what was there. Fan full speed alone no longer forces God Mode or writes
    any power limit. Limits are not written at all when the prior values cannot be read, because they could
    not be restored. `save` persists the snapshot. EC limits are only written on the machine types the
    hardware policy lists (`ec_machine_types`, default: hardware-policy.json)."""
    fx = fx or DEFAULT_EFFECTS
    if ec_machine_types is None:
        ec_machine_types = hw_limits.load_policy()["ec_machine_types"]
    want_limits = bool(tun.get("custom_power_limits_enabled", False))
    want_fan = bool(tun.get("fan_full_speed", False))
    if not (want_limits or want_fan):
        return
    cur = fx.hw.read_wmi_limits()
    limits = cur.get("limits") if isinstance(cur, dict) and cur.get("ok") else None
    if not isinstance(limits, dict):
        limits = {}
        log(f"WARNING: could not read the current EC limits/fan state ({(cur or {}).get('error')})")

    if want_limits:
        prior = {k: int(v) for k, v in limits.items()
                 if k in hw.EC_LIMIT_PARAMS and isinstance(v, int) and not isinstance(v, bool) and v >= 0}
        if not prior:
            log("Custom EC power limits NOT applied: the current values could not be read, so they could not "
                "be restored after the session")
        else:
            rec["prior_ec_limits"] = prior
            rec["ec_limits_written"] = True  # recorded before the write: a helper timeout is still undone
            save()
            res = fx.hw.set_wmi_custom_limits(
                pl2=tun.get("cpu_pl2_watts", 195),
                pl1=tun.get("cpu_pl1_watts", 150),
                cross=tun.get("cpu_cross_load_watts", 90),
                cpu_temp=tun.get("cpu_temp_limit_c", 100),
                gpu_temp=tun.get("gpu_temp_limit_c", 87),
                ec_machine_types=ec_machine_types,
            )
            if isinstance(res, dict) and res.get("error") == "ec_model_not_allowed":
                # Refused before anything was written: nothing to restore at exit.
                rec["ec_limits_written"] = False
                rec["prior_ec_limits"] = {}
                save()
                log(f"Custom EC power limits NOT applied: machine type {res.get('machine_type')!r} is not in "
                    f"ec_machine_types of {hw_limits.policy_location()}")
            else:
                log(f"Custom EC power limits: applied={res.get('applied')} skipped={res.get('skipped')} "
                    f"gpu_unlock={res.get('gpu_unlock')} machine_type={res.get('machine_type')!r} "
                    f"ok={res.get('ok')} (prior values saved for restore)")

    if want_fan:
        prior_fan = limits.get("fan_fullspeed", -1)
        rec["prior_fan_fullspeed"] = prior_fan if isinstance(prior_fan, int) and not isinstance(prior_fan, bool) else -1
        if rec["prior_fan_fullspeed"] == 1:
            log("Fan full speed was already on; leaving it as it is")
            save()
        else:
            rec["fan_fullspeed_set"] = True  # recorded before the write: a helper timeout is still undone
            save()
            res = fx.hw.set_fan_fullspeed(True)
            if not res.get("ok"):
                if hw.helper_write_may_have_applied(res):
                    log(f"WARNING: fan full speed outcome unknown ({res.get('error')}); it will be switched off at exit")
                else:
                    rec["fan_fullspeed_set"] = False
                    save()
                    log(f"Fan full speed not applied: {res.get('error')}")


def restore_ec_limits(snap: dict, *, fx: Effects = None):
    """Writes the EC values captured by apply_ec_tuning() back. Raises when the helper does not confirm."""
    fx = fx or DEFAULT_EFFECTS
    prior = snap.get("prior_ec_limits")
    if not isinstance(prior, dict) or not prior:
        return None
    res = fx.hw.restore_wmi_limits(prior)
    if not isinstance(res, dict) or not res.get("ok"):
        raise RuntimeError(f"wmi-restore failed: {res}")
    return "ec-limits(prior)"


def restore_fan_fullspeed(snap: dict, *, fx: Effects = None) -> bool:
    """Fan full speed is only ever switched on when it was off before, so restoring means switching it off."""
    fx = fx or DEFAULT_EFFECTS
    res = fx.hw.set_fan_fullspeed(False)
    if not isinstance(res, dict) or not res.get("ok"):
        raise RuntimeError(f"fan-fullspeed 0 failed: {res}")
    return True


def restore_gpu_oc(snap: dict, *, fx: Effects = None) -> str:
    """Puts the GPU OC back to what capture_prior_gpu_oc() recorded (stock when nothing was recorded).
    Raises when the helper does not confirm, so the step stays in the snapshot for a retry."""
    fx = fx or DEFAULT_EFFECTS
    if snap.get("prior_gpu_oc_known"):
        core = int(snap.get("prior_gpu_core_mhz") or 0)
        mem = int(snap.get("prior_gpu_mem_mhz") or 0)
        vf = snap.get("prior_gpu_vf_deltas_khz")
        vf = [int(d) for d in vf] if isinstance(vf, list) else []
        res = fx.hw.set_gpu_oc(core, mem, 0, vf_deltas_khz=vf or None)
        label = f"gpu-oc(prior {core:+d}/{mem:+d})"
        if isinstance(res, dict) and res.get("ok") and vf and not res.get("vf_restored"):
            log("WARNING: GPU VF curve layout changed since it was captured; only the core/memory offsets "
                "were restored")
    else:
        res = fx.hw.set_gpu_oc(0, 0, 0)
        label = "gpu-oc(0/0)"
    if not isinstance(res, dict) or not res.get("ok"):
        raise RuntimeError(f"gpu-oc-set failed: {(res or {}).get('error') if isinstance(res, dict) else res}")
    return label

# Reboot recovery runs at daemon start, when audio, display and Legion Toolkit may still be coming up:
# failed steps are retried this many times in total, this far apart, before they are recorded as unrestored.
BOOT_RECOVERY_ATTEMPTS = 3
BOOT_RECOVERY_RETRY_DELAY_SEC = 10.0


RESTORE_FLAG_KEYS = ("restore_all_on_exit", "restore_power_mode")


def session_restore_flags(snap: dict, cfg: dict) -> dict:
    """The restore_* switches for undoing `snap`: the session's effective values recorded at entry
    (snapshot "restore_flags": global actions with the per-game profile or Light Multitask applied), so a
    profile override is honoured and a config reloaded mid-session does not change what is undone.
    Snapshots written before these were recorded fall back to the current global actions."""
    act = (cfg or {}).get("actions", {}) or {}
    recorded = (snap or {}).get("restore_flags")
    recorded = recorded if isinstance(recorded, dict) else {}
    return {k: bool(recorded[k]) if k in recorded else bool(act.get(k, True)) for k in RESTORE_FLAG_KEYS}


def restore_from_snapshot(snap: dict, cfg: dict, *, nvml=None, persist=None, after_reboot: bool = False,
                          fx: Effects = None) -> tuple:
    """Undoes everything recorded in a lockdown snapshot. Returns (restored_labels, failed_labels).

    Needs no engine: `snap` is modified in place, `persist` (optional) is called after every change so a
    crash never loses track of what is outstanding, and `nvml` is created on demand when a VRAM lock has
    to be reset. Every step is isolated; a step's keys are cleared only once it succeeded, so failed
    steps stay in `snap` for a retry. With after_reboot=True, the entries a reboot already reset
    (REBOOT_RESETS_KEYS) are cleared without action and an exit node the user has set since is kept.
    Every machine call goes through `fx` (default: DEFAULT_EFFECTS).
    """
    fx = fx or DEFAULT_EFFECTS
    act = session_restore_flags(snap, cfg)
    restore_apps = act["restore_all_on_exit"] and not after_reboot
    save = persist or (lambda: None)
    restored = []
    failed = []

    if after_reboot:
        reset = [k for k in REBOOT_RESETS_KEYS if snap.get(k)]
        for k in reset:
            snap[k] = _cleared_snapshot_value(snap[k])
        if reset:
            save()
            log(f"Reboot recovery: not restoring entries the reboot already reset: {', '.join(reset)}")

    def step(keys: tuple, label: str, fn):
        """fn returns the text for the restored=[...] log (a str), True to use label, or a falsy value
        when there was nothing to restore."""
        if not snap.get(keys[0]):
            return
        try:
            done = fn()
        except Exception as e:
            log(f"ERROR restore step {label!r} failed: {e!r} (kept in the snapshot for retry)")
            failed.append(label)
            return
        for k in keys:
            snap[k] = _cleared_snapshot_value(snap.get(k))
        save()
        if done:
            restored.append(done if isinstance(done, str) else label)

    def task(name: str):
        return lambda: fx.start_scheduled_task(name) or True

    # 0a. VPN egress first: the exit node is the one item whose loss exposes the user's real IP.
    def _restore_exit_node():
        exit_node = snap.get("exit_node", "")
        if not os.path.exists(TS_EXE):
            return None
        if after_reboot:
            current = fx.get_current_exit_node()
            if current:
                log(f"Reboot recovery: Tailscale already uses exit node {current!r}; not replacing it with {exit_node!r}")
                return f"vpn(kept {current})"
        if not fx.set_exit_node(exit_node):
            raise RuntimeError(f"tailscale set --exit-node={exit_node} failed")
        fx.notify_vpn_change("Game Mode Extreme: VPN exit node restored", f"Traffic uses the exit node {exit_node} again.")
        return f"vpn({exit_node})"

    step(("exit_node",), "vpn", _restore_exit_node)

    # 0b. Restore Hardware Tuning (VRAM P0 Lock, GPU OC, Fan Full-Speed, Win-Key/Touchpad, Launcher E-Core Affinity)
    step(("vram_p0_locked",), "vram-p0-reset", lambda: (nvml or fx.hw.NvmlMonitor()).reset_memory_lock() or True)
    step(GPU_OC_KEYS, "gpu-oc", lambda: restore_gpu_oc(snap, fx=fx))
    # EC limits go back while the session's God Mode is still active (the power mode is restored below).
    step(("ec_limits_written", "prior_ec_limits"), "ec-limits", lambda: restore_ec_limits(snap, fx=fx))
    step(("fan_fullspeed_set",), "fan-auto", lambda: restore_fan_fullspeed(snap, fx=fx))
    def llt_feature(name: str, value: str):
        # set_llt_feature reports failure instead of raising (for example while Legion Toolkit is still
        # starting during reboot recovery); keep the step for a retry instead of dropping it.
        return lambda: fx.hw.set_llt_feature(name, value) or _raise(f"llt feature set {name} {value} failed")

    step(("win_key_prior",), "win-key", llt_feature("win-key", snap.get("win_key_prior")))
    step(("touchpad_prior",), "touchpad", llt_feature("touchpad-lock", snap.get("touchpad_prior")))

    def _restore_affinity():
        topo = fx.hw.get_core_topology()
        if not topo.get("all_mask"):
            return None
        fx.hw.pin_pids_to_mask(snap.get("ecore_pinned_pids") or [], topo["all_mask"])
        return True

    step(("ecore_pinned_pids",), "cpu-affinity", _restore_affinity)

    # 1. Restore Dual/Multi Display Layout & Prior Audio Endpoints FIRST (before BeamWin/WarpKM start).
    #    set_display_extend falls back to SDC_TOPOLOGY_EXTEND when the saved CCD paths no longer apply
    #    (adapter LUIDs change across reboots).
    #    Keyed on the attempt, not on the post-switch check, so a switch that finished late is undone too;
    #    a layout that never changed (byte-identical CCD paths) is left alone.
    if snap.get("display_switched_external") and not snap.get("display_change_attempted"):
        snap["display_change_attempted"] = True  # snapshot written by an older version

    def _restore_displays():
        prior = snap.get("prior_display_ccd")
        if prior and fx.display_layout_matches(prior):
            return "displays(unchanged)"
        return fx.set_display_extend(prior) or True

    step(("display_change_attempted", "display_switched_external", "prior_display_ccd"), "displays",
         _restore_displays)

    def _restore_audio():
        prior_audio = snap.get("prior_audio")
        if not prior_audio:
            return None
        if not fx.restore_audio_endpoints(prior_audio):
            # The helper reports failure instead of raising; keep the step for a retry (the audio service
            # may still be starting during reboot recovery).
            raise RuntimeError("audio helper did not confirm the restore")
        prev_out = ((prior_audio.get("default_render") or {}).get("role0") or {}).get("name", "prior")
        return f"audio({prev_out})"

    step(("audio_switched_headphones", "prior_audio", "audio_target_output", "audio_target_input"),
         "audio", _restore_audio)

    # 2. Power Mode
    def _restore_power():
        prior_power = snap.get("prior_power_mode", "")
        if act["restore_power_mode"] and prior_power != fx.get_power_mode():
            fx.set_power_mode(prior_power)
            # set_power_mode reports nothing; read it back so an unready Legion Toolkit is retried.
            if fx.get_power_mode() != prior_power:
                raise RuntimeError(f"power mode is not {prior_power!r} after llt set")
            return f"power({prior_power})"
        return None

    step(("prior_power_mode",), "power", _restore_power)

    if restore_apps:
        # 3. Windows Services
        step(("apollo_stopped",), "apollo", lambda: fx.start_service("ApolloService") or True)
        step(("wsearch_stopped",), "wsearch", lambda: fx.start_service("WSearch") or True)

        # 4. Elevated Tray Tools via Scheduled Tasks
        step(("warpkm_stopped",), "warpkm", task(r"\WarpKM-Peer"))
        step(("beam_stopped",), "beamwin", task(r"\BeamWin-Tray"))
        step(("keysight_stopped",), "keysight", task(r"\KeySightWin-Tray"))
        step(("desklux_stopped",), "desklux", task(r"\DeskLuxWin-Tray"))
        step(("pixelwin_stopped",), "pixelwin", task(r"\PixelWin-Tray"))
        step(("hex_stopped",), "hex", task(r"\Hex-Elevated"))

        # 5. Desktop Productivity Apps (Medium Integrity)
        step(("powertoys_stopped",), "powertoys", task(rf"\PowerToys\Autorun for {USERNAME}"))

        def _restore_spacewin():
            rc_task = fx.run_hidden([gme_paths.SCHTASKS_EXE, "/Query", "/TN", r"\SpaceWin-Tray"], timeout=5)
            if rc_task and rc_task.returncode == 0:
                fx.start_scheduled_task(r"\SpaceWin-Tray")
            elif os.path.exists(SPACEWIN_DAEMON_EXE):
                fx.launch_unelevated(SPACEWIN_DAEMON_EXE, f'"{SPACEWIN_DAEMON_EXE}"')
            return True

        step(("spacewin_stopped",), "spacewin", _restore_spacewin)
        step(("raycast_stopped",), "raycast", task(r"\Raycast\Raycast Open at Login"))

        def _restore_1password():
            if not os.path.exists(ONEPASSWORD_EXE):
                return None
            fx.launch_unelevated(gme_paths.CMD_EXE, f'cmd.exe /c start "" "{ONEPASSWORD_EXE}" --silent', hide_window=True)
            return True

        step(("onepassword_stopped",), "1password", _restore_1password)

        def _restore_beeper():
            if not os.path.exists(BEEPER_EXE):
                return None
            fx.launch_unelevated(
                gme_paths.CMD_EXE,
                f'cmd.exe /c start "" "{BEEPER_EXE}"',
                cwd=os.path.dirname(BEEPER_EXE),
                hide_window=True,
            )
            return True

        step(("beeper_stopped",), "beeper", _restore_beeper)

        def _restore_chrome():
            if not os.path.exists(CHROME_EXE):
                return None
            if snap.get("chrome_had_visible_windows"):
                fx.launch_unelevated(CHROME_EXE, f'"{CHROME_EXE}" --restore-last-session')
                return "chrome(session)"
            fx.launch_unelevated(CHROME_EXE, f'"{CHROME_EXE}" --no-startup-window /prefetch:5')
            return "chrome(bg)"

        step(("chrome_stopped", "chrome_had_visible_windows"), "chrome", _restore_chrome)

        # 6. Antigravity Ecosystem (PeerMesh + Antigravity silent to tray via \Antigravity-Tray)
        step(("peermesh_stopped",), "peermesh", task(r"\AntigravityPeerMesh"))

        # The tray task is recorded on its own: it can be running while Antigravity.exe is closed.
        tray_restarted = []

        def _restore_antigravity_tray():
            fx.start_scheduled_task(r"\Antigravity-Tray")
            tray_restarted.append(True)
            return "antigravity-tray"

        step(("antigravity_tray_stopped",), "antigravity-tray", _restore_antigravity_tray)

        def _restore_antigravity():
            if tray_restarted:
                return "antigravity(tray)"  # the tray task just started brings Antigravity back
            rc_ag = fx.run_hidden([gme_paths.SCHTASKS_EXE, "/Query", "/TN", r"\Antigravity-Tray"], timeout=5)
            if rc_ag and rc_ag.returncode == 0:
                fx.start_scheduled_task(r"\Antigravity-Tray")
                return "antigravity(tray)"
            if os.path.exists(ANTIGRAVITY_EXE):
                fx.launch_unelevated(ANTIGRAVITY_EXE, f'"{ANTIGRAVITY_EXE}"', cwd=os.path.dirname(ANTIGRAVITY_EXE))
                return "antigravity"
            return None

        step(("antigravity_stopped",), "antigravity", _restore_antigravity)
    else:
        # restore_all_on_exit is off (or a reboot restarted them): nothing is outstanding for the apps.
        cleared = False
        for k in APP_RESTORE_KEYS:
            if snap.get(k):
                snap[k] = _cleared_snapshot_value(snap[k])
                cleared = True
        if cleared:
            save()

    return restored, failed


class GamingModeEngine:
    # Machine access (see Effects). Instances built with __new__ (tests) fall back to the real one.
    fx = DEFAULT_EFFECTS
    # Last persisted state, published by _save_state() for lock-free readers (None: copy self.state).
    _state_view = None
    _telemetry_lock = threading.Lock()
    # `cfg` is never mutated in place: every change builds a new dict and swaps the reference, so readers
    # (lock-free pipe commands, the agent server) can use the current reference without the engine lock.

    def __init__(self, effects: Effects = None):
        self.fx = effects or DEFAULT_EFFECTS
        self.lock = threading.RLock()
        # Auto-classify scans: one at a time (mutex), and the state of the last requested scan for
        # `auto-classify-status`. Neither is the engine lock, so a scan never stalls tick() or the pipe.
        self._auto_scan_mutex = threading.Lock()
        self._auto_scan_state_lock = threading.Lock()
        self._auto_scan_running = False
        self._auto_scan_steam_running = False
        self._auto_scan_seq = 0
        self._auto_scan_last = None
        # Timed fan test ('fan-test <sec>'): the daemon switches the fans back itself, so a closed or killed
        # UI cannot leave them at full speed. _fan_test_gen invalidates a pending restore.
        self._fan_test_gen = 0
        self._fan_test = {"running": False, "restored": None, "error": "", "seconds": 0.0}
        self.cfg = self.fx.load_config()
        self.config_report = self.fx.config_load_report()
        self.boot_epoch = self.fx.get_boot_epoch()
        self.boot_id = self.fx.get_boot_id()
        self.started_at = self.fx.monotonic()
        self.manual_suppressed = False
        self.last_seen_game_ts = 0.0
        self.game_first_seen_ts = 0.0
        self.last_seen_lockdown_game_ts = 0.0
        self.lockdown_upgrade_first_seen_ts = 0.0
        self.last_display_guard_ts = 0.0
        self._tier_change_logged = set()
        self.nvml = self.fx.hw.NvmlMonitor()
        self.cpu_sampler = self.fx.hw.CpuUtilSampler()
        self.cpu_sampler.sample_pct()
        # Serialises the 'telemetry' probes among themselves (the CPU sampler keeps deltas) without
        # taking the engine lock.
        self._telemetry_lock = threading.Lock()
        self.on_state_change = None
        self.recorder = self.fx.hw.SessionFlightRecorder(
            self.nvml, float((self.cfg.get("telemetry") or {}).get("sample_interval_sec", 1.0))
        )
        self.state = self._load_or_recover_state()
        self.manual_suppressed = bool(self.state.get("manual_suppressed", False))
        self._publish_state()
        # Resume Flight Recorder if daemon restarted while a game lockdown was already active
        if self.state.get("active") and (self.cfg.get("telemetry") or {}).get("record_sessions", True):
            snap = self.state.get("snapshot") or {}
            trig = self.state.get("trigger_games") or []
            target_exes = {g.split(":", 1)[-1].lower() for g in trig if g.startswith(("path:", "exe:"))}
            self.recorder.start({
                "game_name": snap.get("game_name", "Game Session"),
                "profile_key": snap.get("profile_key", ""),
                "matched_profile_name": snap.get("profile_used", "Global Defaults"),
                "source": self.state.get("source", "auto"),
                "ram_freed_mb": float(snap.get("ram_freed_mb", 0.0) or 0.0),
                "vram_freed_mb": float(snap.get("vram_freed_mb", 0.0) or 0.0),
                "tuning_applied": {},
            }, resume_if_recent=True, record_fps_etw=bool((self.cfg.get("telemetry") or {}).get("record_fps_etw", True)), target_exes=target_exes)
        # Background Layer 1 + Layer 2 auto-classifier for newly installed games (zero launch blocking)
        self.fx.spawn(self._background_auto_classify_loop)

    def _background_auto_classify_loop(self):
        """
        Rescans the installed catalog when the set of Steam appmanifests / Epic folders changes (checked
        every AUTO_CLASSIFY_POLL_SEC with a directory listing only), plus a slow safety-net rescan every
        AUTO_CLASSIFY_FALLBACK_SEC. Never scans while a lockdown is active: the scan waits for the session
        to end. Unchanged games cost one stat() thanks to the persistent fingerprint cache.
        """
        self.fx.sleep(3.0)
        last_sig = None
        last_scan = 0.0
        while True:
            try:
                ac = auto_clf.get_auto_cfg(self.cfg)
                if ac.get("enabled", True) and not self.state.get("active"):
                    sig = self.fx.hw.installed_catalog_signature()
                    now = self.fx.monotonic()
                    if sig != last_sig or last_scan == 0.0 or (now - last_scan) >= AUTO_CLASSIFY_FALLBACK_SEC:
                        res = self.scan_and_auto_classify_catalog(
                            fetch_steam=bool(ac.get("fetch_steam_metadata", True)), skip_if_active=True
                        )
                        if not res.get("skipped"):
                            last_sig = sig
                            last_scan = self.fx.monotonic()
            except Exception as e:
                log(f"WARN background auto-classify failed: {e}")
            self.fx.sleep(AUTO_CLASSIFY_POLL_SEC)

    def start_auto_classify_scan(self) -> dict:
        """
        Starts one requested catalog scan in the background and returns at once (the pipe and tick() are
        never held for a disk walk). Pass 1 is offline (Layer 1 + cached Layer 2) and its result is
        published for `auto-classify-status`; pass 2 then refreshes uncached Steam metadata if enabled.
        """
        with self._auto_scan_state_lock:
            if self._auto_scan_running:
                return {"ok": True, "enabled": True, "started": False, "running": True, "scan_id": self._auto_scan_seq}
            self._auto_scan_running = True
            self._auto_scan_seq += 1
            scan_id = self._auto_scan_seq
        self.fx.spawn(self._run_requested_auto_classify_scan, scan_id)
        return {"ok": True, "enabled": True, "started": True, "running": True, "scan_id": scan_id}

    def _run_requested_auto_classify_scan(self, scan_id: int):
        try:
            res = self.scan_and_auto_classify_catalog(fetch_steam=False)
        except Exception as e:
            log(f"WARN requested auto-classify failed: {e}")
            res = {"ok": False, "error": str(e), "updated_count": 0, "updated": []}
        ac = auto_clf.get_auto_cfg(self.cfg)
        want_steam = bool(res.get("ok") and ac.get("enabled", True) and ac.get("fetch_steam_metadata", True))
        with self._auto_scan_state_lock:
            self._auto_scan_last = dict(res, scan_id=scan_id, finished_at=self.fx.wall_time())
            self._auto_scan_running = False
            self._auto_scan_steam_running = want_steam
        if not want_steam:
            return
        try:
            self.scan_and_auto_classify_catalog(fetch_steam=True)
        except Exception as e:
            log(f"WARN auto-classify Steam metadata refresh failed: {e}")
        finally:
            with self._auto_scan_state_lock:
                self._auto_scan_steam_running = False

    def auto_classify_status(self) -> dict:
        with self._auto_scan_state_lock:
            return {
                "ok": True,
                "enabled": bool(auto_clf.get_auto_cfg(self.cfg).get("enabled", True)),
                "running": self._auto_scan_running,
                "steam_refresh_running": self._auto_scan_steam_running,
                "scan_id": self._auto_scan_seq,
                "last_scan": dict(self._auto_scan_last) if self._auto_scan_last else None,
            }

    def _fetch_steam_meta_async_for_appid(self, appid: int):
        if not appid or int(appid) <= 0:
            return
        try:
            ac = auto_clf.get_auto_cfg(self.cfg)
            if not ac.get("enabled", True) or not ac.get("fetch_steam_metadata", True):
                return
            meta = auto_clf.fetch_steam_app_metadata(appid)
            if meta:
                self.scan_and_auto_classify_catalog(fetch_steam=False, only_appid=appid)
        except Exception as e:
            log(f"WARN async Steam meta fetch for {appid} failed: {e}")

    def scan_and_auto_classify_catalog(self, fetch_steam: bool = True, only_appid: int = 0, skip_if_active: bool = False) -> dict:
        """
        Scans installed Steam/Epic games and auto-classifies any unprofiled game
        (or updates auto_classified profiles that have not yet been telemetry-verified).
        NEVER overwrites manual user profiles (`auto_classified != True`).
        Disk fingerprinting and Steam fetches run outside the engine lock; the lock is taken only to
        snapshot the config and to merge + persist the results. Scans are serialised by a separate mutex.
        """
        with self._auto_scan_mutex:
            return self._scan_and_auto_classify_catalog_locked(fetch_steam, only_appid, skip_if_active)

    def _scan_and_auto_classify_catalog_locked(self, fetch_steam: bool, only_appid: int, skip_if_active: bool) -> dict:
        with self.lock:
            ac = auto_clf.get_auto_cfg(self.cfg)
            if not ac.get("enabled", True):
                return {"ok": True, "enabled": False, "updated_count": 0, "updated": []}
            if skip_if_active and self.state.get("active"):
                return {"ok": True, "enabled": True, "skipped": "lockdown_active", "updated_count": 0, "updated": []}
            profiles_snap = dict(self.cfg.get("profiles") or {})

        catalog = self.fx.hw.discover_installed_games(use_cache=False)
        candidates = []
        for g in catalog:
            key = g["key"]
            if only_appid and int(g.get("appid") or 0) != int(only_appid):
                continue
            existing = profiles_snap.get(key)
            if existing is None:
                candidates.append(g)
            elif isinstance(existing, dict) and existing.get("auto_classified", False) and int(existing.get("auto_layer", 0) or 0) < 3:
                candidates.append(g)

        fetched_meta = {}
        if fetch_steam and ac.get("fetch_steam_metadata", True):
            for g in candidates:
                appid = int(g.get("appid") or 0)
                if appid > 0:
                    cached = auto_clf.get_cached_steam_meta(appid)
                    if cached:
                        fetched_meta[appid] = cached
                    else:
                        m = auto_clf.fetch_steam_app_metadata(appid)
                        if m:
                            fetched_meta[appid] = m
                        self.fx.sleep(0.35)

        # Classify (disk fingerprint, cached per install path + build) without holding the engine lock.
        classify_cfg = {"auto_classify": dict(ac)}
        results = {}
        for g in candidates:
            appid = int(g.get("appid") or 0)
            meta = fetched_meta.get(appid) if appid > 0 else None
            try:
                results[g["key"]] = auto_clf.classify_game(g, classify_cfg, steam_meta=meta, persist_fingerprint=False)
            except Exception as e:
                log(f"WARN auto-classify of {g.get('name')!r} failed: {e}")
        auto_clf.flush_fingerprint_cache()

        updated = []
        with self.lock:
            # Decide against the file as it is now, so a profile the user or an agent saved since the last
            # reload is seen (and its ownership guard honoured) instead of being overwritten.
            self._refresh_cfg_from_disk()
            profs = dict(self.cfg.get("profiles") or {})  # local copy: self.cfg is never mutated in place
            dirty = False
            for g in candidates:
                key = g["key"]
                existing = profs.get(key)
                # Re-check ownership guard under lock
                if isinstance(existing, dict) and not existing.get("auto_classified", False):
                    continue
                if isinstance(existing, dict) and int(existing.get("auto_layer", 0) or 0) >= 3:
                    continue
                res = results.get(key)
                if res is None:
                    continue
                new_prof = res["profile"]

                changed = (
                    existing is None
                    or existing.get("multitask_mode") != new_prof.get("multitask_mode")
                    or existing.get("label") != new_prof.get("label")
                    or existing.get("auto_layer") != new_prof.get("auto_layer")
                    or existing.get("auto_reason") != new_prof.get("auto_reason")
                )
                if changed:
                    profs[key] = new_prof
                    dirty = True
                    updated.append({
                        "key": key,
                        "name": g["name"],
                        "archetype": res["archetype"],
                        "layer": res["layer"],
                        "reason": res["reason"],
                    })

            if dirty:
                self.persist_config_changes([("set", ("profiles", u["key"]), profs[u["key"]]) for u in updated])
                summary = ", ".join(f"{u['name']} -> {u['archetype']} (L{u['layer']})" for u in updated)
                log(f"AUTO-CLASSIFY SCAN: updated {len(updated)} profile(s): {summary}")

        return {"ok": True, "enabled": True, "updated_count": len(updated), "updated": updated}

    def _run_layer3_telemetry_refine(self, report_path: str):
        if not report_path or not os.path.exists(report_path):
            return
        try:
            report = json.loads(Path(report_path).read_text(encoding="utf-8-sig"))
        except Exception as e:
            log(f"WARN Layer 3 telemetry read failed: {e}")
            return

        pkey = report.get("profile_key") or ""
        if not pkey:
            return
        with self.lock:
            # Re-read first: a hand edit or agent change made since the last reload must not be reverted.
            self._refresh_cfg_from_disk()
            cur_prof = (self.cfg.get("profiles") or {}).get(pkey)
            ev = auto_clf.evaluate_session_telemetry(report, cur_prof, self.cfg)
            if not ev:
                return
            self.persist_config_changes([("set", ("profiles", pkey), ev["profile"])])

        if ev.get("changed"):
            log(
                f"AUTO-CLASSIFY LAYER 3 UPDATE: game={ev['game_name']!r} "
                f"{ev['old_archetype']} -> {ev['new_archetype']} ({ev['reason']})"
            )
            ac = auto_clf.get_auto_cfg(self.cfg)
            if ac.get("notify_on_change", True):
                t_title = ev.get("toast_title", f"Game Mode Extreme: {ev['game_name']}")
                t_body = ev.get("toast_body", ev["reason"])
                self.fx.spawn(auto_clf.send_windows_toast, t_title, t_body, self.fx.launch_unelevated)
        else:
            log(
                f"AUTO-CLASSIFY LAYER 3 VERIFIED: game={ev['game_name']!r} "
                f"confirmed {ev['new_archetype']} ({ev['reason']})"
            )

    def _default_state(self) -> dict:
        return {
            "version": 2,
            "mode": "game_only_lockdown",
            "active": False,
            "source": "",  # auto | manual
            "boot_epoch": self.boot_epoch,
            "boot_id": self.boot_id,
            "manual_suppressed": False,
            "trigger_games": [],
            "snapshot": {},
            "updated_at": datetime.now().isoformat(),
        }

    def _save_state(self):
        self.state["boot_epoch"] = self.boot_epoch
        self.state["boot_id"] = self.boot_id
        self.state["manual_suppressed"] = self.manual_suppressed
        self.state["updated_at"] = datetime.now().isoformat()
        text = json.dumps(self.state, indent=2)
        self._state_view = json.loads(text)
        try:
            safe_io.write_text_atomic(STATE_FILE, text)
        except Exception as e:
            log(f"WARN failed to write state: {e}")

    def _publish_state(self) -> None:
        self._state_view = json.loads(json.dumps(self.state))

    def published_state(self) -> dict:
        """The state as last persisted, readable without the engine lock. The view is shared by all
        readers and replaced (never mutated) on every save: callers must treat it as read-only."""
        view = self._state_view
        if view is None:
            return json.loads(json.dumps(self.state))
        return view

    def _reapply_exit_node(self, saved_en: str, why: str) -> bool:
        """Re-applies a pending exit node unless the user has set one since. True when nothing is pending."""
        if not os.path.exists(TS_EXE):
            return False
        current = self.fx.get_current_exit_node()
        if current:
            log(f"{why}: Tailscale already uses exit node {current!r}; not replacing it with {saved_en!r}")
            return True
        log(f"{why}: restoring Tailscale exit node {saved_en!r}")
        if self.fx.set_exit_node(saved_en):
            self.fx.notify_vpn_change("Game Mode Extreme: VPN exit node restored", f"Traffic uses the exit node {saved_en} again.")
            return True
        self.fx.notify_vpn_change(
            "Game Mode Extreme: VPN exit node NOT restored",
            f"Could not re-enable the exit node {saved_en}; set it again in Tailscale.",
        )
        return False

    def _recover_after_reboot(self, raw: dict, rebooted: bool) -> dict:
        """Restores what a lockdown left changed when Windows restarted (shutdown, crash or BSOD) mid-session.

        Audio defaults, power mode, Win-key/touchpad locks, fan full speed, the display topology and the
        exit node survive a reboot, so they are restored from the saved snapshot; what the reboot reset
        itself is cleared (REBOOT_RESETS_KEYS). Progress is persisted under 'recovery_pending' after every
        step, so a daemon crash during recovery resumes it at the next start. Steps that still fail after
        BOOT_RECOVERY_ATTEMPTS are recorded under 'unrestored' and announced.
        """
        pending = raw.get("recovery_pending")
        if isinstance(pending, dict) and isinstance(pending.get("snapshot"), dict):
            snap = dict(pending["snapshot"])
        elif raw.get("active") and isinstance(raw.get("snapshot"), dict):
            snap = dict(raw["snapshot"])
        else:
            snap = {}
        if not snap.get("exit_node"):
            unrestored_en = _unrestored_exit_node(raw)
            if unrestored_en:
                snap["exit_node"] = unrestored_en

        if rebooted:
            log(
                f"Detected fresh Windows boot (saved boot_id={raw.get('boot_id')} boot_epoch={raw.get('boot_epoch')}; "
                f"now boot_id={self.boot_id} boot_epoch={self.boot_epoch}); restoring what the last session left changed."
            )
        else:
            log("Resuming a reboot recovery that was interrupted.")

        st = self._default_state()
        self.state = st
        if not snap:
            self._save_state()
            return st
        st["recovery_pending"] = {"since": datetime.now().isoformat(), "snapshot": snap}
        self._save_state()

        restored = []
        failed = []
        for attempt in range(1, BOOT_RECOVERY_ATTEMPTS + 1):
            done, failed = restore_from_snapshot(
                snap, self.cfg, nvml=self.nvml, persist=self._save_state, after_reboot=True, fx=self.fx
            )
            restored += done
            if not failed or attempt == BOOT_RECOVERY_ATTEMPTS:
                break
            log(f"WARN reboot recovery attempt {attempt}/{BOOT_RECOVERY_ATTEMPTS} failed=[{', '.join(failed)}]; retrying")
            self.fx.sleep(BOOT_RECOVERY_RETRY_DELAY_SEC)

        st.pop("recovery_pending", None)
        if failed:
            st["unrestored"] = {
                "at": datetime.now().isoformat(),
                "reason": "reboot recovery",
                "failed_steps": list(failed),
                "snapshot": dict(snap),
            }
        self._save_state()

        if failed:
            log(f"ERROR reboot recovery: restored=[{', '.join(restored)}] | NOT restored=[{', '.join(failed)}]")
            self.fx.notify_recovery(
                "Game Mode Extreme: settings NOT fully restored after restart",
                f"Windows restarted during gaming mode. Restored: {', '.join(restored) or 'nothing'}. "
                f"Not restored: {', '.join(failed)}; change these back by hand (details in watcher.log).",
            )
        elif restored:
            log(f"Reboot recovery complete | restored=[{', '.join(restored)}]")
            self.fx.notify_recovery(
                "Game Mode Extreme: settings restored after restart",
                f"Windows restarted during gaming mode. Restored: {', '.join(restored)}.",
            )
        return st

    def _load_or_recover_state(self) -> dict:
        if not STATE_FILE.exists():
            return self._default_state()
        try:
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8-sig"))
        except Exception:
            return self._default_state()

        # If transitioning from legacy Light tier (Steam open, no game), restore VPN/Hex cleanly right away
        if raw.get("tier") == "light" or (raw.get("version") != 2 and raw.get("active")):
            light_info = raw.get("light") or raw
            saved_en = light_info.get("exit_node", "")
            saved_hex = bool(light_info.get("hex_was_running", False))
            if saved_en and os.path.exists(TS_EXE):
                log(f"Clearing legacy Light tier: restoring Tailscale exit node {saved_en!r}")
                self.fx.run_hidden([TS_EXE, "set", f"--exit-node={saved_en}"], timeout=12)
            if saved_hex and not pids_by_name(self.fx.snapshot_processes(), {"hex.exe"}):
                log("Clearing legacy Light tier: relaunching Hex via \\Hex-Elevated")
                self.fx.start_scheduled_task(r"\Hex-Elevated")
            st = self._default_state()
            self.state = st
            self._save_state()
            return st

        # Reboot recovery (also resumes a recovery that a daemon crash interrupted in this boot)
        rebooted = is_new_boot(raw, self.boot_id, self.boot_epoch)
        if rebooted or isinstance(raw.get("recovery_pending"), dict):
            return self._recover_after_reboot(raw, rebooted)

        # Preserve active lockdown state if daemon restarted mid-lockdown
        if raw.get("mode") == "game_only_lockdown":
            # Startup check: an exit node that an earlier exit gave up restoring is re-applied now.
            pending_en = "" if raw.get("active") else _unrestored_exit_node(raw)
            if pending_en and self._reapply_exit_node(pending_en, "startup check"):
                raw["unrestored"]["snapshot"]["exit_node"] = ""
                self.state = raw
                self._save_state()
            return raw

        st = self._default_state()
        self.state = st
        self._save_state()
        return st

    def reload_config(self) -> dict:
        with self.lock:
            fresh = self.fx.load_config()
            report = self.fx.config_load_report()
            self.config_report = report
            if report.get("error"):
                # Keep the config in use rather than falling back to the defaults mid-session.
                log("Reload skipped: config.json cannot be read; keeping the config in use")
                return {"ok": False, "error": "config_unreadable", "message": report["error"],
                        "config_path": str(CONFIG_FILE)}
            self.cfg = fresh
            log("Reloaded config.json")
            return {"ok": True, "config_path": str(CONFIG_FILE),
                    "config_warnings": list(report.get("rejected") or [])}

    def _refresh_cfg_from_disk(self) -> None:
        """Adopt config.json as it is on disk (hand edits, UI and agent saves) before a read-modify-write.

        An unreadable file keeps the in-memory config; it is never overwritten from here.
        """
        try:
            raw = cfg_patch.read_document(CONFIG_FILE)
        except Exception as e:
            log(f"WARN config.json could not be re-read; keeping the loaded config: {e}")
            return
        if raw is not None:
            with self.lock:
                self.cfg = validate_config(_merge_with_defaults(raw))[0]

    def persist_config_changes(self, ops) -> bool:
        """Persist only `ops` (see gme_config_patch) and adopt the merged config that is now on disk.

        This is the single write path for the daemon and the embedded agent server: it never rewrites
        the whole file from memory, so concurrent edits by the Control Center, the CLI, agents or the
        user's editor survive. If the file cannot be written the change is still applied in memory.
        """
        ops = list(ops)
        with self.lock:
            merged = patch_config_file(ops)
            if merged is None:
                updated = copy.deepcopy(self.cfg)
                cfg_patch.apply(updated, ops)
                self.cfg = updated
                return False
            self.cfg = merged
            return True

    def _enter_lockdown(
        self,
        games: list,
        source: str,
        game_paths: dict = None,
        resolved: dict = None,
        force_full_lockdown: bool = False,
        force_light_multitask: bool = False,
        override_game_name: str = "",
    ):
        if self.state.get("active"):
            self.state["trigger_games"] = sorted(games)
            if source == "manual":
                self.state["source"] = "manual"
            self._save_state()
            return

        # Resolve game name & merge any matching per-game profile overrides onto global or Light Multitask base
        if resolved is None:
            resolved = self.fx.hw.resolve_game_identity_and_profile(games, self.cfg, game_paths=game_paths)
        if force_light_multitask:
            global_actions = dict(self.cfg.get("actions") or {})
            mt_actions = dict(hw.LIGHT_MULTITASK_ACTIONS)
            mt_actions["gaming_audio_output_match"] = global_actions.get(
                "gaming_audio_output_match", "Headphones (Realtek(R) Audio)"
            )
            mt_actions["gaming_audio_input_match"] = global_actions.get(
                "gaming_audio_input_match", "Microphone (Realtek(R) Audio)"
            )
            resolved = {
                "game_name": override_game_name or resolved.get("game_name") or "Manual Light Multitask",
                "profile_key": resolved.get("profile_key", ""),
                "appid": int(resolved.get("appid", 0) or 0),
                "matched_profile_name": "Manual Light Multitask",
                "multitask_mode": True,
                "skip_lockdown": False,
                "auto_classified": False,
                "auto_generated_profile": None,
                "tier": 1,
                "actions": mt_actions,
                "tuning": dict(hw.LIGHT_MULTITASK_TUNING),
            }
        elif force_full_lockdown and (resolved.get("multitask_mode") or resolved.get("skip_lockdown")):
            resolved = hw._build_profile_resolution(
                override_game_name or resolved.get("game_name", "Manual Lockdown"), "", 0, self.cfg
            )
            resolved["matched_profile_name"] = "Manual Full Lockdown"
        is_multitask = (bool(resolved.get("multitask_mode", False)) and not force_full_lockdown) or force_light_multitask
        # Persist Day-1 auto-classified profile immediately & queue async Steam Store metadata fetch
        auto_gen = resolved.get("auto_generated_profile")
        if auto_gen and not force_full_lockdown:
            ag_key = auto_gen["profile_key"]
            if ag_key not in (self.cfg.get("profiles") or {}):
                # setdefault: a profile for this game saved on disk meanwhile (UI, agent) wins over Day-1.
                self.persist_config_changes([("setdefault", ("profiles", ag_key), auto_gen["profile"])])
                log(
                    f"AUTO-CLASSIFY DAY-1 (L{auto_gen['layer']}): game={resolved['game_name']!r} "
                    f"-> {auto_gen['archetype']} ({auto_gen['reason']})"
                )
            if auto_gen.get("appid"):
                self.fx.spawn(self._fetch_steam_meta_async_for_appid, int(auto_gen["appid"]))
        act = resolved["actions"]
        # config.json is user-writable: clamp the profile's OC/EC values to the shared hardware limits and
        # honour the admin-only hardware policy before anything is applied.
        hw_policy = hw_limits.load_policy()
        tun, tun_notes = hw_limits.sanitize_tuning(resolved["tuning"], hw_policy)
        for note in tun_notes:
            log(f"Hardware limits: {note}")
        procs = self.fx.snapshot_processes()
        displays = self.fx.query_active_displays()
        apollo_streaming, apollo_reason = self.fx.is_apollo_actively_streaming(procs, displays)
        audio_info = self.fx.inspect_audio_endpoints({"actions": act}) if act.get("switch_audio_to_headphones", True) else {}

        ram_before = self.fx.hw.get_ram_info()
        nv_before = self.nvml.sample()

        has_ext = any(d["is_external"] for d in displays)

        prior_power = self.fx.get_power_mode()
        exit_node = self.fx.get_current_exit_node() if act.get("pause_tailscale_exit_node", False) else ""
        hex_running = bool(pids_by_name(procs, {"hex.exe"})) if act.get("pause_hex", True) else False

        rec = {
            "enabled_at": datetime.now().isoformat(),
            "game_name": resolved["game_name"],
            "profile_key": resolved["profile_key"],
            "profile_used": resolved["matched_profile_name"],
            "multitask_mode": is_multitask,
            # Tier of every game in the session as it started (see _session_has_lockdown_game).
            "session_tiers": _candidate_tiers(resolved),
            # The session's effective restore_* switches, used at exit (see session_restore_flags).
            "restore_flags": {k: bool(act.get(k, True)) for k in RESTORE_FLAG_KEYS},
            "prior_power_mode": prior_power,
            "power_mode_applied": "",
            "exit_node": exit_node,
            "apollo_streaming_guard": apollo_streaming,
            "apollo_guard_reason": apollo_reason,
            "display_change_attempted": False,
            "display_switched_external": False,
            "prior_display_ccd": {},
            "audio_switched_headphones": False,
            "audio_target_output": "",
            "audio_target_input": "",
            "prior_audio": {},
            "gpu_oc_applied": False,
            "prior_gpu_core_mhz": 0,
            "prior_gpu_mem_mhz": 0,
            "prior_gpu_oc_known": False,
            "prior_gpu_vf_deltas_khz": [],
            "vram_p0_locked": False,
            "fan_fullspeed_set": False,
            "prior_fan_fullspeed": -1,
            "ec_limits_written": False,
            "prior_ec_limits": {},
            "win_key_prior": "",
            "touchpad_prior": "",
            "ecore_pinned_pids": [],
            "boosted_game_pids": [],
            "standby_purged_mb": 0.0,
            "hex_stopped": False,
            "apollo_stopped": False,
            "warpkm_stopped": False,
            "keysight_stopped": False,
            "desklux_stopped": False,
            "pixelwin_stopped": False,
            "beam_stopped": False,
            "antigravity_stopped": False,
            "antigravity_tray_stopped": False,
            "peermesh_stopped": False,
            "powertoys_stopped": False,
            "spacewin_stopped": False,
            "raycast_stopped": False,
            "onepassword_stopped": False,
            "beeper_stopped": False,
            "chrome_stopped": False,
            "chrome_had_visible_windows": False,
            "wsearch_stopped": False,
            "adb_stopped": False,
            "cross_device_stopped": False,
        }

        self.state["active"] = True
        self.state["source"] = source
        self.state["trigger_games"] = sorted(games)
        self.state["snapshot"] = rec
        self._save_state()
        self._tier_change_logged = set()
        # Reset exit-debounce clock AFTER lockdown completes so app shutdown time never eats exit debounce
        self.last_seen_game_ts = self.fx.monotonic()
        self.last_display_guard_ts = self.last_seen_game_ts

        # 1. Power Mode, Custom EC Limits, Fan Full-Speed, GPU OC, Gaming Locks & VPN Pause
        target_power = act.get("power_mode", "balance" if is_multitask else "extreme")
        # Only custom EC power limits need God Mode; fan full speed is an independent EC switch.
        need_godmode = bool(tun.get("custom_power_limits_enabled", False))
        if need_godmode:
            target_power = "godmode"
        rec["power_mode_applied"] = target_power or prior_power
        if target_power and prior_power != target_power:
            self.fx.set_power_mode(target_power)
        apply_ec_tuning(tun, rec, self._save_state, fx=self.fx, ec_machine_types=hw_policy["ec_machine_types"])

        apply_gpu_oc(tun, rec, self._save_state, fx=self.fx)

        if tun.get("lock_vram_p0", False):
            res_p0 = self.nvml.lock_memory_p0()
            if res_p0.get("ok"):
                rec["vram_p0_locked"] = True
                self._save_state()
                log(f"GDDR7 P0 memory clock locked at {res_p0.get('locked_mhz')} MHz base (+OC)")

        if tun.get("lock_win_key", False):
            prior_wk = self.fx.hw.get_llt_feature("win-key")
            if prior_wk and prior_wk != "on":
                rec["win_key_prior"] = prior_wk
                self._save_state()
                self.fx.hw.set_llt_feature("win-key", "on")
        if tun.get("lock_touchpad", False):
            prior_tp = self.fx.hw.get_llt_feature("touchpad-lock")
            if prior_tp and prior_tp != "on":
                rec["touchpad_prior"] = prior_tp
                self._save_state()
                self.fx.hw.set_llt_feature("touchpad-lock", "on")

        if exit_node and os.path.exists(TS_EXE):
            if self.fx.set_exit_node(""):
                self.fx.notify_vpn_change(
                    "Game Mode Extreme: VPN exit node paused",
                    f"Traffic leaves without the exit node {exit_node} until gaming mode ends "
                    "(actions.pause_tailscale_exit_node).",
                )
            else:
                log(f"WARN could not pause Tailscale exit node {exit_node!r}")

        # 2. Display Topology: disable built-in laptop panel & idle virtual displays keeping primary external monitor only
        has_non_ext = any(d["is_internal"] or d["is_virtual"] for d in displays)
        if act.get("disable_internal_display", True):
            if apollo_streaming:
                log(f"Display guard: skipping display switch ({apollo_reason})")
            elif has_ext and has_non_ext:
                # Recorded before the switch and independently of its verification: a slow or asynchronous
                # change (DisplaySwitch.exe) can land after set_display_external_only() gave up checking,
                # and the exit must still put the saved layout back.
                rec["prior_display_ccd"] = self.fx.capture_display_config_snapshot()
                rec["display_change_attempted"] = True
                self._save_state()
                rec["display_switched_external"] = self.fx.set_display_external_only()
                self._save_state()
            else:
                log(f"Display guard: skipping switch (has_ext={has_ext}, has_non_ext={has_non_ext})")

        # 3. Hex (~3 GB VRAM)
        if hex_running:
            self.fx.run_hidden([gme_paths.SCHTASKS_EXE, "/End", "/TN", r"\Hex-Elevated"], timeout=6)
            self.fx.run_hidden([gme_paths.TASKKILL_EXE, "/F", "/IM", "hex.exe"], timeout=6)
            rec["hex_stopped"] = True
            self._save_state()

        # 4. ApolloService (guarded against active Artemis/SudoVDA stream)
        if act.get("stop_apollo", True):
            if apollo_streaming:
                log(f"Apollo guard: keeping ApolloService alive ({apollo_reason})")
            elif self.fx.is_service_running("ApolloService"):
                rec["apollo_stopped"] = self.fx.stop_service("ApolloService")
                self._save_state()
                if pids_by_name(self.fx.snapshot_processes(), {"sunshine.exe"}):
                    self.fx.run_hidden([gme_paths.TASKKILL_EXE, "/F", "/IM", "sunshine.exe"], timeout=6)

        # 5. Elevated Tray Tools (via schtasks /End to suppress RestartOnFailure)
        if act.get("stop_warpkm", True):
            rec["warpkm_stopped"] = self.fx.stop_scheduled_task_and_exes(r"\WarpKM-Peer", {"warpkmwin.exe"}, procs)
            self._save_state()

        if act.get("stop_keysight", True):
            rec["keysight_stopped"] = self.fx.stop_scheduled_task_and_exes(r"\KeySightWin-Tray", {"keysightwin.exe"}, procs)
            self._save_state()

        if act.get("stop_desklux", True):
            rec["desklux_stopped"] = self.fx.stop_scheduled_task_and_exes(r"\DeskLuxWin-Tray", {"deskluxwin.exe"}, procs)
            self._save_state()

        if act.get("stop_pixelwin", True):
            rec["pixelwin_stopped"] = self.fx.stop_scheduled_task_and_exes(r"\PixelWin-Tray", {"pixelwin.exe"}, procs)
            self._save_state()

        if not is_multitask:
            # Only the Control Center window: `GameModeExtreme.exe --mcp` stdio servers run from the same
            # image and agents stay connected to them through the session.
            for ui_pid in sorted(self.fx.control_center_pids(procs)):
                self.fx.run_hidden([gme_paths.TASKKILL_EXE, "/F", "/PID", str(ui_pid)], timeout=5)

        if act.get("stop_beam", True):
            rec["beam_stopped"] = self.fx.stop_scheduled_task_and_exes(r"\BeamWin-Tray", {"beamwin.exe"}, procs)
            self._save_state()

        # 5b. Switch default audio output + input to headphone jack (guarded against Apollo remote streaming)
        if act.get("switch_audio_to_headphones", True):
            if apollo_streaming:
                log(f"Audio guard: skipping headphone switch ({apollo_reason})")
            elif audio_info.get("ok"):
                t_out = audio_info.get("target_output") or {}
                t_in = audio_info.get("target_input") or {}
                out_id = t_out.get("id", "")
                in_id = t_in.get("id", "")
                if out_id or in_id:
                    rec["prior_audio"] = {
                        "default_render": audio_info.get("default_render", {}),
                        "default_capture": audio_info.get("default_capture", {}),
                    }
                    sw = self.fx.set_audio_endpoints(out_id, in_id)
                    if sw.get("out_ok") or sw.get("in_ok"):
                        rec["audio_switched_headphones"] = True
                        rec["audio_target_output"] = t_out.get("name", "") if sw.get("out_ok") else ""
                        rec["audio_target_input"] = t_in.get("name", "") if sw.get("in_ok") else ""
                        self._save_state()
                        log(f"Audio switched -> out={rec['audio_target_output']!r}, in={rec['audio_target_input']!r}")
                else:
                    log("Audio guard: headphone jack output/mic not currently plugged in (ACTIVE); leaving audio unchanged")

        # 6. Desktop Productivity Apps
        if act.get("stop_powertoys", True):
            pt_exes = {info["name"] for info in procs.values() if info["name"].startswith("powertoys")}
            if pt_exes:
                self.fx.run_hidden([gme_paths.SCHTASKS_EXE, "/End", "/TN", rf"\PowerToys\Autorun for {USERNAME}"], timeout=6)
                rec["powertoys_stopped"] = self.fx.kill_process_tree_by_names(pt_exes, procs)
                self._save_state()

        if act.get("stop_spacewin", True):
            if pids_by_name(procs, {"spacewin-daemon.exe", "spacewin.exe"}) or self.fx.is_scheduled_task_running(r"\SpaceWin-Tray"):
                if os.path.exists(SPACEWIN_EXE):
                    # SpaceWin lives in the user profile: ask it to quit at medium integrity, never elevated.
                    self.fx.launch_unelevated(SPACEWIN_EXE, f'"{SPACEWIN_EXE}" quit', hide_window=True)
                    self.fx.sleep(0.3)
                self.fx.stop_scheduled_task_and_exes(r"\SpaceWin-Tray", {"spacewin-daemon.exe", "spacewin.exe"}, self.fx.snapshot_processes())
                rec["spacewin_stopped"] = True
                self._save_state()

        if act.get("stop_raycast", True):
            if pids_by_name(procs, {"raycast.exe", "raycast.uiaccess.exe"}):
                self.fx.run_hidden([gme_paths.SCHTASKS_EXE, "/End", "/TN", r"\Raycast\Raycast Open at Login"], timeout=6)
                rec["raycast_stopped"] = self.fx.kill_process_tree_by_names({"raycast.exe", "raycast.uiaccess.exe"}, procs)
                self._save_state()

        if act.get("stop_1password", True):
            op_exes = {"1password.exe", "1password-browsersupport.exe", "1password-crash-handler.exe"}
            if pids_by_name(procs, op_exes):
                rec["onepassword_stopped"] = self.fx.kill_process_tree_by_names(op_exes, procs)
                self._save_state()

        if act.get("stop_beeper", True):
            if pids_by_name(procs, {"beeper.exe"}):
                rec["beeper_stopped"] = self.fx.kill_process_tree_by_names(
                    {"beeper.exe"}, procs, graceful_close=True, wait_sec=2.5
                )
                self._save_state()

        if act.get("stop_chrome", True):
            c_res = self.fx.stop_chrome_gracefully(procs)
            rec["chrome_stopped"] = c_res["was_running"]
            rec["chrome_had_visible_windows"] = c_res["had_visible_windows"]
            self._save_state()

        # 7. Background Noise & Services
        if act.get("stop_wsearch", True) and self.fx.is_service_running("WSearch"):
            rec["wsearch_stopped"] = self.fx.stop_service("WSearch")
            self._save_state()

        if act.get("stop_adb", True) and pids_by_name(procs, {"adb.exe"}):
            self.fx.run_hidden([gme_paths.TASKKILL_EXE, "/F", "/IM", "adb.exe"], timeout=6)
            rec["adb_stopped"] = True
            self._save_state()

        if act.get("stop_cross_device", True) and pids_by_name(procs, {"crossdeviceresume.exe"}):
            self.fx.run_hidden([gme_paths.TASKKILL_EXE, "/F", "/IM", "CrossDeviceResume.exe"], timeout=6)
            rec["cross_device_stopped"] = True
            self._save_state()

        # 8. Antigravity Ecosystem LAST
        if act.get("stop_antigravity", True):
            if self.fx.is_scheduled_task_running(r"\Antigravity-Tray"):
                self.fx.run_hidden([gme_paths.SCHTASKS_EXE, "/End", "/TN", r"\Antigravity-Tray"], timeout=6)
                rec["antigravity_tray_stopped"] = True
                self._save_state()
            if self.fx.is_scheduled_task_running(r"\AntigravityPeerMesh"):
                self.fx.run_hidden([gme_paths.SCHTASKS_EXE, "/End", "/TN", r"\AntigravityPeerMesh"], timeout=8)
                rec["peermesh_stopped"] = True
                self._save_state()
            procs_now = self.fx.snapshot_processes()
            if pids_by_name(procs_now, {"antigravity.exe"}):
                rec["antigravity_stopped"] = self.fx.kill_process_tree_by_names(
                    {"antigravity.exe"}, procs_now, graceful_close=True, wait_sec=2.5
                )
                self._save_state()

        # 9. CPU & RAM Optimizations (Arrow Lake E-core launcher offload + Game High Priority + 1-shot Standby RAM purge)
        procs_after = self.fx.snapshot_processes()
        topo = self.fx.hw.get_core_topology()
        if tun.get("pin_launchers_to_ecores", True) and topo.get("e_mask"):
            launcher_pids = list(pids_by_name(procs_after, {"steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "epicwebhelper.exe"}))
            if launcher_pids:
                rec["ecore_pinned_pids"] = self.fx.hw.pin_pids_to_mask(launcher_pids, topo["e_mask"])
                self._save_state()

        if tun.get("boost_game_priority", True):
            game_exes = {g.split(":", 1)[-1].lower() for g in games if g.startswith(("path:", "exe:"))}
            if game_exes:
                gpids = list(pids_by_name(procs_after, game_exes))
                rec["boosted_game_pids"] = self.fx.hw.set_process_priority_high(gpids)

        if tun.get("purge_standby_ram", True):
            p_res = self.fx.hw.purge_standby_ram()
            rec["standby_purged_mb"] = p_res.get("freed_mb", 0.0)

        # Measure net RAM & VRAM reclaimed & launch Zero-Cost 1 Hz Session Flight Recorder
        ram_after = self.fx.hw.get_ram_info()
        nv_after = self.nvml.sample()
        ram_freed = max(0.0, round(ram_after["avail_mb"] - ram_before["avail_mb"], 1))
        vram_freed = 0.0
        if nv_before.get("ok") and nv_after.get("ok"):
            vram_freed = max(0.0, round(nv_before["vram_used_mb"] - nv_after["vram_used_mb"], 1))
        rec["ram_freed_mb"] = ram_freed
        rec["vram_freed_mb"] = vram_freed

        self.state["snapshot"] = rec
        self._save_state()
        # Reset exit-debounce clock AFTER lockdown completes so app shutdown time never eats exit debounce
        self.last_seen_game_ts = self.fx.monotonic()
        self.last_display_guard_ts = self.last_seen_game_ts

        tel_cfg = self.cfg.get("telemetry") or {}
        if tel_cfg.get("record_sessions", True):
            target_exes = {g.split(":", 1)[-1].lower() for g in games if g.startswith(("path:", "exe:"))}
            self.recorder.start({
                "game_name": resolved["game_name"],
                "profile_key": resolved["profile_key"],
                "matched_profile_name": resolved["matched_profile_name"],
                "source": source,
                "ram_freed_mb": ram_freed,
                "vram_freed_mb": vram_freed,
                "tuning_applied": {
                    "power_mode": target_power,
                    "gpu_oc_applied": rec["gpu_oc_applied"],
                    "gpu_core_mhz": tun.get("gpu_core_offset_mhz", 0) if rec["gpu_oc_applied"] else 0,
                    "gpu_mem_mhz": tun.get("gpu_mem_offset_mhz", 0) if rec["gpu_oc_applied"] else 0,
                    "gpu_volt_cap_mv": tun.get("gpu_volt_cap_mv", 0) if rec["gpu_oc_applied"] else 0,
                    "fan_full_speed": rec["fan_fullspeed_set"],
                    "custom_power_limits": bool(tun.get("custom_power_limits_enabled", False)),
                },
            }, record_fps_etw=bool(tel_cfg.get("record_fps_etw", True)), target_exes=target_exes)

        paused = []
        if rec["display_switched_external"]:
            paused.append("internal-display")
        if rec["audio_switched_headphones"]:
            paused.append("audio->headphones")
        if rec["gpu_oc_applied"]:
            paused.append(f"gpu-oc({tun.get('gpu_core_offset_mhz',0):+d}/{tun.get('gpu_mem_offset_mhz',0):+d})")
        if rec["vram_p0_locked"]:
            paused.append("vram-p0-lock")
        if rec["fan_fullspeed_set"]:
            paused.append("fan-max")
        if exit_node:
            paused.append(f"vpn({exit_node})")
        paused.extend(k.replace("_stopped", "") for k, v in rec.items() if k.endswith("_stopped") and v)
        if is_multitask:
            extra_txt = f" | overrides=[{', '.join(paused)}]" if paused else " | desktop/displays/apps untouched"
            log(
                f"LIGHT MULTITASK ON ({source}) game={resolved['game_name']!r} profile={resolved['matched_profile_name']!r} | "
                f"power={prior_power}->{target_power or prior_power}{extra_txt} | telemetry={'on' if tel_cfg.get('record_sessions', True) else 'off'}"
            )
        else:
            log(
                f"GAMING LOCKDOWN ON ({source}) game={resolved['game_name']!r} profile={resolved['matched_profile_name']!r} | "
                f"power={prior_power}->{target_power} | freed={ram_freed:.0f}MB RAM / {vram_freed:.0f}MB VRAM | paused=[{', '.join(paused)}]"
            )
        if self.on_state_change:
            try:
                self.on_state_change("mode_changed")
            except Exception:
                pass

    def _session_retention(self) -> tuple:
        """(max_saved_sessions, session_retention_days) from the telemetry config, with safe fallbacks."""
        tel = self.cfg.get("telemetry") or {}
        try:
            max_sess = int(tel.get("max_saved_sessions", 40))
        except (TypeError, ValueError):
            max_sess = 40
        try:
            keep_days = max(0.0, float(tel.get("session_retention_days", 0) or 0))
        except (TypeError, ValueError):
            keep_days = 0.0
        return max_sess, keep_days

    def clear_history(self) -> dict:
        """Deletes the play history kept on disk: saved session reports, the live checkpoint (unless a session
        is recording right now), the Steam metadata / fingerprint caches and the AI Coach brief."""
        recording = bool(self.recorder.get_live_report())
        sessions = self.fx.hw.clear_saved_sessions(include_live_checkpoint=not recording)
        caches = auto_clf.clear_caches()
        brief = False
        try:
            brief = safe_io.unlink(AI_BRIEF_FILE)
        except Exception as e:
            log(f"WARN clear-history: could not delete the AI brief: {e!r}")
        log(f"clear-history: removed {sessions} session file(s), caches={caches}, brief={brief}")
        return {
            "ok": True,
            "sessions_removed": sessions,
            "live_session_kept": recording,
            "caches_removed": caches,
            "brief_removed": bool(brief),
        }

    def _save_session_report(self):
        """Writes the session report and runs Layer 3; any failure is logged and never blocks exit."""
        max_sess, keep_days = self._session_retention()
        try:
            saved_report = self.recorder.stop_and_save(max_saved=max_sess, discard=False, retention_days=keep_days)
        except Exception as e:
            log(f"ERROR saving the game session telemetry report: {e!r}")
            return
        if saved_report:
            log(f"Saved game session telemetry report: {saved_report}")
            try:
                self._run_layer3_telemetry_refine(saved_report)
            except Exception as e:
                log(f"WARN Layer 3 telemetry refinement failed: {e!r}")

    def _exit_lockdown(self, reason: str) -> list:
        """Restores everything recorded in the persisted snapshot.

        Every step is isolated and removed from the snapshot only once it succeeded; `active` is cleared
        only when nothing is outstanding (or after MAX_RESTORE_ATTEMPTS, when the remainder is kept in
        state['unrestored']). Returns the labels of the steps that failed in this attempt.
        """
        if not self.state.get("active"):
            return []

        snap = self.state.get("snapshot")
        if not isinstance(snap, dict):
            snap = {}
        self.state["snapshot"] = snap

        # 0. Stop sampling first so the session report covers the game rather than the restore. The report
        #    itself (and Layer 3) is written after the restore and can never block it.
        try:
            self.recorder.stop_sampling()
        except Exception as e:
            log(f"WARN stopping the session flight recorder failed: {e!r}")

        restored, failed = restore_from_snapshot(snap, self.cfg, nvml=self.nvml, persist=self._save_state, fx=self.fx)

        self._save_session_report()

        was_multitask = bool(snap.get("multitask_mode", False))
        mode_tag = "LIGHT MULTITASK OFF" if was_multitask else "GAMING LOCKDOWN OFF"
        if failed:
            attempts = int(self.state.get("restore_attempts", 0) or 0) + 1
            if attempts < MAX_RESTORE_ATTEMPTS:
                self.state["restore_attempts"] = attempts
                self._save_state()
                log(
                    f"WARN {mode_tag} incomplete ({reason}), attempt {attempts}/{MAX_RESTORE_ATTEMPTS} | "
                    f"restored=[{', '.join(restored)}] | failed=[{', '.join(failed)}] -- kept active for retry"
                )
                self._notify_state_change()
                return failed
            # Give up rather than retrying forever, but keep a record of what is still outstanding.
            # An exit node an earlier give-up left pending is carried over, so this record cannot erase it.
            left = dict(snap)
            failed_steps = list(failed)
            prev_en = _unrestored_exit_node(self.state)
            if prev_en and not left.get("exit_node"):
                left["exit_node"] = prev_en
                if "vpn" not in failed_steps:
                    failed_steps.append("vpn")
            self.state["unrestored"] = {
                "at": datetime.now().isoformat(),
                "reason": reason,
                "failed_steps": failed_steps,
                "snapshot": left,
            }
            log(
                f"ERROR {mode_tag}: giving up after {attempts} attempts; NOT restored=[{', '.join(failed)}] "
                f"(recorded under 'unrestored' in {STATE_FILE})"
            )
            if "vpn" in failed:
                self.fx.notify_vpn_change(
                    "Game Mode Extreme: VPN exit node NOT restored",
                    f"Could not re-enable the exit node {snap.get('exit_node', '')}; set it again in Tailscale. "
                    "The daemon retries at its next start.",
                )

        self.state["active"] = False
        self.state["source"] = ""
        self.state["trigger_games"] = []
        self.state["snapshot"] = {}
        self.state.pop("restore_attempts", None)
        self._save_state()

        log(f"{mode_tag} ({reason}) | restored=[{', '.join(restored)}]")
        self._notify_state_change()
        return failed

    def _notify_state_change(self):
        if self.on_state_change:
            try:
                self.on_state_change("mode_changed")
            except Exception:
                pass

    def _restore_incomplete_response(self, failed: list) -> dict:
        still_active = bool(self.state.get("active"))
        return {
            "ok": False,
            "state": "restoring" if still_active else "off",
            "failed_steps": list(failed),
            "error": (
                f"Restore incomplete, not restored: {', '.join(failed)}. "
                + ("Run 'off' again to retry." if still_active else "Gave up retrying; see watcher.log.")
            ),
        }

    def _delayed_lockdown(self, games: list, source: str, delay_sec: float, game_paths: dict = None, force_full_lockdown: bool = False):
        # Runs on its own thread (manual 'on' / 'toggle'): nothing above it would ever see an exception, and
        # under pythonw sys.stderr is None, so a failure partway through entry must be logged here.
        try:
            self.fx.sleep(delay_sec)
            with self.lock:
                self._enter_lockdown(games, source=source, game_paths=game_paths, force_full_lockdown=force_full_lockdown)
        except Exception:
            log(f"ERROR delayed {source} lockdown failed partway (active={bool(self.state.get('active'))}); "
                f"run 'gaming-mode off' to restore what was applied:\n{traceback.format_exc()}")
            self._notify_state_change()

    # --- Public Commands (from IPC / CLI / Raycast / Start Menu) ---
    @staticmethod
    def _hardware_tuning_refused(cmd: str) -> dict:
        log(f"Refused {cmd}: allow_hardware_tuning is false in {hw_limits.policy_location()}")
        return {
            "ok": False,
            "error": "hardware_tuning_disabled",
            "message": "GPU OC, fan boost and VRAM P0 changes are disabled by the hardware policy "
                       "(allow_hardware_tuning=false). Resetting to stock is still allowed.",
            "policy_file": hw_limits.policy_location(),
        }

    def start_fan_test(self, seconds: float) -> dict:
        """Full-speed fans for `seconds`, then back to the automatic curve by the daemon itself. Caller holds
        the engine lock. Refused when the fans are already at full speed (a profile or the user set it), so
        the test never switches off something it did not switch on."""
        if not hw_limits.load_policy()["allow_hardware_tuning"]:
            return self._hardware_tuning_refused("fan-test")
        if self._fan_test.get("running"):
            return {"ok": False, "error": "fan_test_running", "message": "A fan test is already running."}
        cur = self.fx.hw.read_wmi_limits()
        limits = cur.get("limits") if isinstance(cur, dict) and cur.get("ok") else None
        if not isinstance(limits, dict) or not isinstance(limits.get("fan_fullspeed"), int):
            return {"ok": False, "error": "fan_state_unreadable",
                    "message": "Could not read the current fan mode from the Lenovo WMI interface "
                               f"({(cur or {}).get('error') or 'no value'}); nothing was changed."}
        if limits.get("fan_fullspeed") == 1:
            return {"ok": False, "error": "already_full_speed",
                    "message": "Fans are already at full speed (set by a profile or by hand); nothing to test."}
        res = self.fx.hw.set_fan_fullspeed(True)
        if not (isinstance(res, dict) and res.get("ok")) and not hw.helper_write_may_have_applied(res):
            log(f"Fan test: full speed not applied -> {res}")
            return {"ok": False, "error": "fan_fullspeed_failed",
                    "message": f"Full-speed fans could not be switched on: {(res or {}).get('error') or res}"}
        self._fan_test_gen += 1
        self._fan_test = {"running": True, "restored": None, "error": "", "seconds": float(seconds)}
        self.fx.spawn(self._finish_fan_test, float(seconds), self._fan_test_gen)
        log(f"Fan test: full speed for {seconds:g} s -> {res}")
        return {"ok": True, "seconds": float(seconds),
                "message": f"Fans at full speed for {seconds:g} s; the daemon restores the automatic curve."}

    def _finish_fan_test(self, seconds: float, gen: int):
        # Own thread: nothing above it sees an exception, so every outcome is logged and kept for fan-test-status.
        try:
            self.fx.sleep(seconds)
            with self.lock:
                if gen != self._fan_test_gen:
                    return
                snap = self.state.get("snapshot") if self.state.get("active") else None
                if (isinstance(snap, dict) and snap.get("prior_fan_fullspeed") == 1
                        and not snap.get("fan_fullspeed_set")):
                    # A lockdown whose profile wants full-speed fans began during the test and recorded them as
                    # already on. Hand them to that session so its exit switches them off.
                    snap["prior_fan_fullspeed"] = 0
                    snap["fan_fullspeed_set"] = True
                    self._save_state()
                    self._fan_test = {"running": False, "restored": True, "error": "", "seconds": seconds,
                                      "handed_to_session": True}
                    log("Fan test ended during a lockdown that uses full-speed fans; they stay on until it ends")
                    return
                last = None
                for attempt in range(3):
                    last = self.fx.hw.set_fan_fullspeed(False)
                    if isinstance(last, dict) and last.get("ok") and last.get("fan_fullspeed", 0) != 1:
                        self._fan_test = {"running": False, "restored": True, "error": "", "seconds": seconds}
                        log(f"Fan test: automatic fan curve restored -> {last}")
                        return
                    if attempt < 2:
                        self.fx.sleep(1.0)
                err = (last or {}).get("error") if isinstance(last, dict) else str(last)
                self._fan_test = {"running": False, "restored": False, "error": str(err or last), "seconds": seconds}
                log(f"ERROR fan test: could not switch full-speed fans off after 3 attempts -> {last}. "
                    "Run 'fan-fullspeed 0' or toggle the fan mode in Lenovo Legion Toolkit.")
        except Exception as e:
            self._fan_test = {"running": False, "restored": False, "error": f"{type(e).__name__}: {e}",
                              "seconds": seconds}
            log(f"ERROR fan test restore failed:\n{traceback.format_exc()}")

    def handle_command(self, raw_cmd: str) -> dict:
        cmd = (raw_cmd or "").strip().lower()
        read_only = cmd in READ_ONLY_COMMANDS
        with (contextlib.nullcontext() if read_only else self.lock):
            state = self.published_state() if read_only else self.state
            procs = self.fx.snapshot_processes()
            games, game_paths = self.fx.detect_active_games_detailed(procs, self.cfg)
            # Only the bypass list is needed here, and that comes from explicit profiles alone (auto
            # profiles never set skip_lockdown), so never fingerprint a game's folder per command.
            resolved_now = (
                self.fx.hw.resolve_game_identity_and_profile(games, self.cfg, game_paths=game_paths, allow_auto_classify=False)
                if games
                else None
            )
            bypassed_games = (resolved_now.get("bypassed_games") or []) if resolved_now else []
            is_active = bool(state.get("active"))
            snap = state.get("snapshot") or {}
            is_multitask_active = bool(is_active and snap.get("multitask_mode", False))
            cur_state = ("multitask" if is_multitask_active else "lockdown") if is_active else "off"

            if cmd in ("status", ""):
                displays = self.fx.query_active_displays()
                apollo_s, apollo_r = self.fx.is_apollo_actively_streaming(procs, displays)
                return {
                    "ok": True,
                    "version": 2,
                    "mode": "game_only_lockdown",
                    "enabled": bool(self.cfg.get("enabled", True)),
                    "active": is_active,
                    "multitask_active": is_multitask_active,
                    "state": cur_state,
                    "source": state.get("source", ""),
                    "manual_suppressed": self.manual_suppressed,
                    "active_games": games,
                    "bypassed_games": bypassed_games,
                    "daemon_pid": os.getpid(),
                    "displays": [
                        {"name": d["name"], "gdi": d["gdi"], "hz": d["hz"], "internal": d["is_internal"], "virtual": d["is_virtual"]}
                        for d in displays
                    ],
                    "apollo_streaming": apollo_s,
                    "apollo_status": apollo_r,
                    # Names and flags only: the exit node, endpoint IDs and display topology stay private.
                    "snapshot": public_snapshot(snap),
                    "restore_attempts": int(state.get("restore_attempts", 0) or 0),
                    "unrestored": public_unrestored(state.get("unrestored")),
                    "uptime_sec": round(self.fx.monotonic() - self.started_at, 1),
                    # config.json problems: a parse error (the file is then left untouched and not saved
                    # to) and the values replaced by defaults or clamped while loading it.
                    "config_error": (getattr(self, "config_report", None) or {}).get("error") or "",
                    "config_warnings": list((getattr(self, "config_report", None) or {}).get("rejected") or []),
                }

            if cmd in ("dry-run", "inspect"):
                act = self.cfg.get("actions", {})
                displays = self.fx.query_active_displays()
                apollo_s, apollo_r = self.fx.is_apollo_actively_streaming(procs, displays)
                audio = self.fx.inspect_audio_endpoints(self.cfg, max_age_sec=AUDIO_INSPECT_CACHE_SEC)
                has_ext = any(d["is_external"] for d in displays)
                cur_power = self.fx.get_power_mode()
                cur_en = self.fx.get_current_exit_node()

                profs = self.cfg.get("profiles") or {}
                mt_names = sorted(
                    p.get("name") or k for k, p in profs.items()
                    if isinstance(p, dict) and p.get("enabled", True) and p.get("multitask_mode") and not p.get("skip_lockdown")
                )
                bp_names = sorted(
                    p.get("name") or k for k, p in profs.items()
                    if isinstance(p, dict) and p.get("enabled", True) and p.get("skip_lockdown")
                )

                would_stop = []
                if mt_names:
                    would_stop.append(
                        f"Light Multitask ({len(mt_names)} games: {', '.join(mt_names)}): keeps Chrome, Antigravity, Hex, dual displays & Beam open; sets power mode + records telemetry"
                    )
                if bp_names:
                    would_stop.append(f"Bypassed Completely ({len(bp_names)} games: {', '.join(bp_names)}): Game Mode stays OFF")
                target_pwr = act.get("power_mode", "extreme")
                if target_pwr:
                    if cur_power and cur_power != target_pwr:
                        would_stop.append(f"Legion Power Mode: {cur_power} -> {target_pwr} (restores {cur_power} on exit)")
                    else:
                        would_stop.append(f"Legion Power Mode: {target_pwr} (already {cur_power or target_pwr})")
                if act.get("pause_tailscale_exit_node", False) and cur_en:
                    would_stop.append("Tailscale exit node -> paused (restored on exit)")
                if act.get("disable_internal_display", True) and has_ext and any(d["is_internal"] or d["is_virtual"] for d in displays) and not apollo_s:
                    extra_names = [d["name"] for d in displays if d["is_internal"] or d["is_virtual"]]
                    would_stop.append(f"Secondary/Virtual Displays ({', '.join(extra_names)} -> PG32UCDP only)")
                if act.get("switch_audio_to_headphones", True) and audio.get("ok") and not apollo_s:
                    t_out = audio.get("target_output") or {}
                    t_in = audio.get("target_input") or {}
                    cur_out = ((audio.get("default_render") or {}).get("role0") or {}).get("name", "?")
                    cur_in = ((audio.get("default_capture") or {}).get("role0") or {}).get("name", "?")
                    if t_out.get("id"):
                        would_stop.append(f"Audio Output: '{cur_out}' -> '{t_out.get('name')}' (restores on exit)")
                    else:
                        would_stop.append("Audio Output: Headphones jack not plugged in (will skip)")
                    if t_in.get("id"):
                        would_stop.append(f"Audio Input : '{cur_in}' -> '{t_in.get('name')}' (restores on exit)")
                    else:
                        would_stop.append("Audio Input : Headphone jack mic not plugged in (will skip)")
                if act.get("stop_apollo", True) and self.fx.is_service_running("ApolloService") and not apollo_s:
                    would_stop.append("ApolloService (sunshine.exe)")
                if act.get("pause_hex", True) and pids_by_name(procs, {"hex.exe"}):
                    would_stop.append("Hex (\\Hex-Elevated, +3 GB VRAM)")
                if act.get("stop_warpkm", True) and pids_by_name(procs, {"warpkmwin.exe"}):
                    would_stop.append("WarpKMWin (\\WarpKM-Peer)")
                if act.get("stop_keysight", True) and pids_by_name(procs, {"keysightwin.exe"}):
                    would_stop.append("KeySightWin (\\KeySightWin-Tray)")
                if act.get("stop_desklux", True) and pids_by_name(procs, {"deskluxwin.exe"}):
                    would_stop.append("DeskLuxWin (\\DeskLuxWin-Tray)")
                if act.get("stop_pixelwin", True) and pids_by_name(procs, {"pixelwin.exe"}):
                    would_stop.append("PixelWin (\\PixelWin-Tray)")
                if act.get("stop_beam", True) and pids_by_name(procs, {"beamwin.exe"}):
                    would_stop.append("BeamWin (\\BeamWin-Tray — Beam disabled during gaming)")
                if act.get("stop_antigravity", True) and pids_by_name(procs, {"antigravity.exe"}):
                    ag_roots = pids_by_name(procs, {"antigravity.exe"})
                    ag_tree = collect_descendants(procs, ag_roots)
                    would_stop.append(f"Antigravity.exe + {len(ag_tree) - len(ag_roots)} child MCP/LS procs")
                if act.get("stop_antigravity", True) and self.fx.is_scheduled_task_running(r"\AntigravityPeerMesh"):
                    would_stop.append("AntigravityPeerMesh (peer_daemon.py)")
                pt_cnt = len([1 for p in procs.values() if p["name"].startswith("powertoys")])
                if act.get("stop_powertoys", True) and pt_cnt:
                    would_stop.append(f"PowerToys ({pt_cnt} procs)")
                if act.get("stop_spacewin", True) and pids_by_name(procs, {"spacewin-daemon.exe", "spacewin.exe"}):
                    would_stop.append("SpaceWin (virtual workspace daemon)")
                if act.get("stop_raycast", True) and pids_by_name(procs, {"raycast.exe"}):
                    would_stop.append("Raycast (+ Node helper)")
                if act.get("stop_1password", True) and pids_by_name(procs, {"1password.exe"}):
                    would_stop.append("1Password")
                if act.get("stop_beeper", True) and pids_by_name(procs, {"beeper.exe"}):
                    b_cnt = len(pids_by_name(procs, {"beeper.exe"}))
                    would_stop.append(f"Beeper Desktop ({b_cnt} Electron procs, ~1 GB RAM + GPU)")
                if act.get("stop_chrome", True) and pids_by_name(procs, {"chrome.exe"}):
                    vis = [
                        h for h in self.fx.enum_windows_for_pids(pids_by_name(procs, {"chrome.exe"}), True, "Chrome_WidgetWin_1")
                        if self.fx.window_text_length(h) > 0
                    ]
                    would_stop.append(f"Google Chrome ({len(pids_by_name(procs, {'chrome.exe'}))} procs, {len(vis)} visible windows -> session saved)")
                if act.get("stop_wsearch", True) and self.fx.is_service_running("WSearch"):
                    would_stop.append("WSearch (Windows Search service)")
                if act.get("stop_adb", True) and pids_by_name(procs, {"adb.exe"}):
                    would_stop.append("adb.exe")
                if act.get("stop_cross_device", True) and pids_by_name(procs, {"crossdeviceresume.exe"}):
                    would_stop.append("CrossDeviceResume.exe")
                return {
                    "ok": True,
                    "state": cur_state,
                    "active_games": games,
                    "bypassed_games": bypassed_games,
                    "multitask_profiles": mt_names,
                    "bypass_profiles": bp_names,
                    "displays": _display_names_only(displays),
                    "apollo_streaming": apollo_s,
                    "apollo_reason": apollo_r,
                    "audio_info": _audio_names_only(audio),
                    "would_stop_on_lockdown": would_stop,
                }

            if cmd == "reload":
                return self.reload_config()

            if cmd == "validate-display":
                return self.fx.validate_display_isolation()

            if cmd == "telemetry":
                with self._telemetry_lock:
                    nv = self.nvml.sample()
                    wmi = self.fx.hw.read_wmi_sensors()
                    ram = self.fx.hw.get_ram_info()
                    topo = self.fx.hw.get_core_topology()
                    oc = self.fx.hw.get_gpu_oc()
                    cpu_det = self.cpu_sampler.sample_detailed()
                    pm_bin = self.fx.hw.find_presentmon_exe()
                return {
                    "ok": True,
                    "nvml": nv,
                    "wmi": wmi,
                    "ram": ram,
                    "cpu_util_pct": cpu_det["cpu_pct"],
                    "cpu_detailed": cpu_det,
                    "cpu_topology": topo,
                    "gpu_oc": oc,
                    # Shared hardware limits narrowed to the driver's delta range; the UI sizes its controls from it.
                    "hw_limits": hw_limits.effective_limits(oc),
                    "power_mode": self.fx.get_power_mode(),
                    "presentmon_available": bool(pm_bin),
                    "presentmon_exe": pm_bin,
                }

            if cmd == "sessions":
                saved_list = self.fx.hw.list_saved_sessions(limit=25)
                live_rep = self.recorder.get_live_report()
                if live_rep:
                    saved_list = [live_rep] + saved_list
                return {"ok": True, "recording": bool(live_rep), "sessions": saved_list}

            if cmd == "save-session-now":
                max_sess, keep_days = self._session_retention()
                path = self.recorder.save_checkpoint(max_saved=max_sess, retention_days=keep_days)
                return {"ok": bool(path), "path": path}

            if cmd == "clear-history":
                return self.clear_history()

            if cmd == "games-catalog":
                return {"ok": True, "games": self.fx.hw.discover_installed_games()}

            if cmd in ("auto-classify", "rescan-auto"):
                # Starts one background scan and returns at once; poll `auto-classify-status` for the result.
                if not auto_clf.get_auto_cfg(self.cfg).get("enabled", True):
                    return {"ok": True, "enabled": False, "started": False, "running": False, "updated_count": 0, "updated": []}
                return self.start_auto_classify_scan()

            if cmd == "auto-classify-status":
                return self.auto_classify_status()

            if cmd == "classify-preview":
                catalog = self.fx.hw.discover_installed_games(use_cache=False)
                profs = self.cfg.get("profiles") or {}
                items = []
                for g in catalog:
                    res = auto_clf.classify_game(g, self.cfg)
                    existing = profs.get(g["key"])
                    ownership = (
                        "manual"
                        if (isinstance(existing, dict) and not existing.get("auto_classified", False))
                        else ("auto" if isinstance(existing, dict) else "unprofiled")
                    )
                    items.append({
                        "key": g["key"],
                        "name": g["name"],
                        "size_gb": res["signals"]["fingerprint"]["size_gb"],
                        "markers": res["signals"]["fingerprint"]["heavy_markers"],
                        "engines": res["signals"]["fingerprint"]["light_engines"],
                        "suggested": res["archetype"],
                        "layer": res["layer"],
                        "reason": res["reason"],
                        "ownership": ownership,
                    })
                return {"ok": True, "games": items}

            if cmd == "purge-ram":
                res = self.fx.hw.purge_standby_ram()
                log(f"Manual Standby RAM purge: freed={res.get('freed_mb')} MB (status={res.get('ntstatus')})")
                return res

            if cmd == "gpu-oc-get":
                return self.fx.hw.get_gpu_oc()

            if cmd.startswith("gpu-oc-set "):
                parts = cmd.split()
                if len(parts) >= 3:
                    try:
                        c_mhz = int(parts[1])
                        m_mhz = int(parts[2])
                        v_cap = int(parts[3]) if len(parts) >= 4 else 0
                        if (c_mhz or m_mhz or v_cap > 0) and not hw_limits.load_policy()["allow_hardware_tuning"]:
                            return self._hardware_tuning_refused("gpu-oc-set")
                        req = (c_mhz, m_mhz, v_cap)
                        c_mhz = hw_limits.clamp("gpu_core_offset_mhz", c_mhz)
                        m_mhz = hw_limits.clamp("gpu_mem_offset_mhz", m_mhz)
                        v_cap = hw_limits.clamp("gpu_volt_cap_mv", v_cap)
                        if (c_mhz, m_mhz, v_cap) != req:
                            log(f"Manual GPU OC request {req} clamped to the hardware limits: {(c_mhz, m_mhz, v_cap)}")
                        res = self.fx.hw.set_gpu_oc(c_mhz, m_mhz, v_cap)
                        log(f"Manual GPU OC set ({c_mhz:+d}/{m_mhz:+d} MHz @ {v_cap} mV) -> {res}")
                        return res
                    except Exception as e:
                        return {"ok": False, "error": str(e)}
                return {"ok": False, "error": "Usage: gpu-oc-set <core_mhz> <mem_mhz> [volt_cap_mv]"}

            if cmd.startswith("fan-fullspeed "):
                parts = cmd.split()
                val = parts[1] in ("1", "on", "true")
                if val and not hw_limits.load_policy()["allow_hardware_tuning"]:
                    return self._hardware_tuning_refused("fan-fullspeed")
                res = self.fx.hw.set_fan_fullspeed(val)
                if self.state.get("active") and isinstance(self.state.get("snapshot"), dict):
                    snap = self.state["snapshot"]
                    # Only undo at exit what this session turned on: not a fan that was already at full speed.
                    snap["fan_fullspeed_set"] = bool(val and hw.helper_write_may_have_applied(res)
                                                     and snap.get("prior_fan_fullspeed", -1) != 1)
                    self._save_state()
                log(f"Manual Fan FullSpeed={val} -> {res}")
                return res

            if cmd == "fan-test-status":
                return {"ok": True, **dict(self._fan_test)}

            if cmd == "fan-test" or cmd.startswith("fan-test "):
                parts = cmd.split()
                try:
                    secs = float(parts[1]) if len(parts) > 1 else 5.0
                except ValueError:
                    return {"ok": False, "error": f"Usage: fan-test [seconds 1..{FAN_TEST_MAX_SEC:g}]"}
                if not (secs == secs):  # NaN
                    return {"ok": False, "error": f"Usage: fan-test [seconds 1..{FAN_TEST_MAX_SEC:g}]"}
                return self.start_fan_test(max(1.0, min(FAN_TEST_MAX_SEC, secs)))

            if cmd.startswith("vram-p0-lock "):
                parts = cmd.split()
                val = parts[1] in ("1", "on", "true")
                if val and not hw_limits.load_policy()["allow_hardware_tuning"]:
                    return self._hardware_tuning_refused("vram-p0-lock")
                res = self.nvml.lock_memory_p0() if val else self.nvml.reset_memory_lock()
                if self.state.get("active") and isinstance(self.state.get("snapshot"), dict):
                    self.state["snapshot"]["vram_p0_locked"] = bool(val and res.get("ok"))
                    self._save_state()
                log(f"Manual VRAM P0 Lock={val} -> {res}")
                return res

            if cmd in ("on", "lockdown", "lockdown --sync"):
                self.manual_suppressed = False
                if is_active and is_multitask_active:
                    self._exit_lockdown("manual upgrade to full lockdown")
                if cmd == "lockdown --sync":
                    self._enter_lockdown(games, source="manual", game_paths=game_paths, force_full_lockdown=True)
                    return {"ok": True, "state": "lockdown", "message": "Gaming Mode LOCKDOWN ON (PG32UCDP Only + All Desktop Apps Paused)"}
                self.fx.spawn(self._delayed_lockdown, games, "manual", 0.45, game_paths, True)
                return {"ok": True, "state": "lockdown", "scheduled": True, "message": "Gaming Mode LOCKDOWN engaging (PG32UCDP Only + Pausing Desktop Apps)..."}

            if cmd.startswith("light-multitask"):
                self.manual_suppressed = False
                custom_name = (raw_cmd or "").strip()[len("light-multitask"):].strip()
                if is_active and not is_multitask_active:
                    self._exit_lockdown("manual switch to light multitask")
                if not self.state.get("active"):
                    self._enter_lockdown(
                        games,
                        source="manual",
                        game_paths=game_paths,
                        force_light_multitask=True,
                        override_game_name=custom_name,
                    )
                return {
                    "ok": True,
                    "state": "multitask",
                    "message": "Light Multitask Mode ON (Desktop/Displays/Apps Untouched + Telemetry Active)",
                }

            if cmd == "bypass":
                # tick() drops manual_suppressed as soon as no triggerable game runs, so a bypass issued with
                # no game running would be gone before the next launch while the reply claimed it was active.
                if not games or (resolved_now and resolved_now.get("skip_lockdown")):
                    failed = self._exit_lockdown("manual bypass (no game running)") if is_active else []
                    self._save_state()
                    if failed:
                        return self._restore_incomplete_response(failed)
                    if is_active:
                        self._notify_state_change()
                        return {
                            "ok": True,
                            "state": "off",
                            "message": "No game is running to bypass: lockdown ended, auto-lockdown not suppressed",
                        }
                    return {
                        "ok": False,
                        "error": "no_active_game",
                        "message": "No game is running to bypass. Start the game first, or give it a Bypass "
                                   "profile to skip lockdown on every launch.",
                    }
                self.manual_suppressed = True
                if is_active:
                    self._exit_lockdown("manual bypass")
                self._save_state()
                if self.on_state_change:
                    try:
                        self.on_state_change("mode_changed")
                    except Exception:
                        pass
                return {
                    "ok": True,
                    "state": "bypass",
                    "message": "Gaming Mode BYPASS active (auto-lockdown suppressed for current session)",
                }

            if cmd in ("off", "restore"):
                self.manual_suppressed = bool(games)
                failed = self._exit_lockdown("manual restore") if is_active else []
                self._save_state()
                if failed:
                    return self._restore_incomplete_response(failed)
                return {"ok": True, "state": "off", "message": "Gaming Mode OFF -- Full Desktop Restored"}

            if cmd == "toggle":
                if is_active:
                    self.manual_suppressed = bool(games)
                    failed = self._exit_lockdown("manual toggle off")
                    self._save_state()
                    if failed:
                        return self._restore_incomplete_response(failed)
                    return {"ok": True, "state": "off", "message": "Gaming Mode OFF -- Full Desktop Restored"}
                else:
                    self.manual_suppressed = False
                    self.fx.spawn(self._delayed_lockdown, games, "manual", 0.45, game_paths, True)
                    return {"ok": True, "state": "lockdown", "scheduled": True, "message": "Gaming Mode LOCKDOWN engaging (PG32UCDP Only + Pausing Desktop Apps)..."}

            return {"ok": False, "error": f"Unknown command: {cmd!r}"}

    def _session_has_lockdown_game(self, resolved: dict) -> bool:
        """has_lockdown_game for the running session, with every game kept at the tier it had when it joined.

        The auto-classifier can rewrite a running game's profile mid-session (the async Steam metadata
        fetch started by _enter_lockdown, the background scan). Without pinning, a Day-1 Light Multitask game
        whose metadata then says "heavy" would flip the session to Full Lockdown a few seconds into play
        (displays, apps and audio switched mid-game), and the reverse. The new tier applies from the next
        session; only a game that was not part of the session yet can upgrade or downgrade it. Bypass
        (tier 0) is never pinned, so marking a game as bypassed still takes effect at once."""
        snap = self.state.get("snapshot") or {}
        tiers = snap.get("session_tiers")
        if not isinstance(tiers, dict):
            return bool(resolved.get("has_lockdown_game", False))  # session started by an older version
        logged = self.__dict__.setdefault("_tier_change_logged", set())
        changed = False
        heavy = False
        for c in resolved.get("all_candidates") or [resolved]:
            key = c.get("profile_key") or c.get("game_name") or ""
            cur = int(c.get("tier", 0) or 0)
            if cur == 0 or not key:
                heavy = heavy or cur == 2
                continue
            if key not in tiers:
                tiers[key] = cur
                changed = True
            elif tiers[key] != cur and key not in logged:
                logged.add(key)
                log(f"Profile tier of {c.get('game_name') or key!r} changed to {cur} during the session; "
                    f"keeping tier {tiers[key]} until the session ends")
            heavy = heavy or tiers[key] == 2
        if changed:
            self._save_state()
        return heavy

    # --- Automatic Watcher Tick (Game-Only, Profile-Tiered: Bypass / Light Multitask / Full Lockdown) ---
    def tick(self):
        with self.lock:
            now = self.fx.monotonic()
            procs = self.fx.snapshot_processes()
            raw_games, game_paths = self.fx.detect_active_games_detailed(procs, self.cfg)
            is_active = bool(self.state.get("active"))
            source = self.state.get("source", "")
            # Auto-classify unprofiled games only when this tick can act on the result: with auto-trigger
            # disabled, manual suppression or a manual lockdown it returns early, and the only thing it
            # needs (skip_lockdown) comes from explicit profiles.
            allow_auto_classify = (
                bool(self.cfg.get("enabled", True))
                and not self.manual_suppressed
                and not (source == "manual" and is_active)
            )
            resolved = (
                self.fx.hw.resolve_game_identity_and_profile(
                    raw_games, self.cfg, game_paths=game_paths, allow_auto_classify=allow_auto_classify
                )
                if raw_games
                else None
            )

            # If all detected games are explicitly bypassed (skip_lockdown: true), treat as no triggerable games
            trigger_games = raw_games if (resolved and not resolved.get("skip_lockdown", False)) else []
            has_lockdown_game = bool(resolved and resolved.get("has_lockdown_game", False))
            if is_active and resolved:
                has_lockdown_game = self._session_has_lockdown_game(resolved)

            snap = self.state.get("snapshot") or {}
            is_multitask_active = bool(is_active and snap.get("multitask_mode", False))

            if trigger_games:
                if self.game_first_seen_ts == 0.0:
                    self.game_first_seen_ts = now
                self.last_seen_game_ts = now
            else:
                self.game_first_seen_ts = 0.0

            if has_lockdown_game:
                self.last_seen_lockdown_game_ts = now
                if is_multitask_active:
                    if self.lockdown_upgrade_first_seen_ts == 0.0:
                        self.lockdown_upgrade_first_seen_ts = now
                else:
                    self.lockdown_upgrade_first_seen_ts = 0.0
            else:
                self.lockdown_upgrade_first_seen_ts = 0.0

            # Clear manual suppression once all triggerable games have exited
            if not trigger_games and self.manual_suppressed:
                self.manual_suppressed = False
                self._save_state()
                log("Cleared manual_suppressed (all games closed)")

            # Respect master enabled switch for automatic triggers (manual toggle still works)
            if not bool(self.cfg.get("enabled", True)):
                if is_active and source == "auto":
                    self._exit_lockdown("auto-trigger disabled")
                return

            if self.manual_suppressed:
                return

            # Respect explicit manual lockdown until toggled off by user
            if source == "manual" and is_active:
                return

            game_confirm = float(self.cfg.get("game_start_confirm_sec", 2.0))
            game_debounce = float(self.cfg.get("game_exit_debounce_sec", 15.0))

            if trigger_games:
                if not is_active:
                    if (now - self.game_first_seen_ts) >= game_confirm:
                        self._enter_lockdown(trigger_games, source="auto", game_paths=game_paths, resolved=resolved)
                        if not resolved.get("multitask_mode", False):
                            self.last_seen_lockdown_game_ts = self.fx.monotonic()
                    return

                # Currently active in auto mode: handle Light Multitask <-> Full Lockdown transitions seamlessly!
                if is_multitask_active and has_lockdown_game:
                    if (now - self.lockdown_upgrade_first_seen_ts) >= game_confirm:
                        log(f"Heavy game detected ({resolved['game_name']}) during Light Multitask -- upgrading to Full Lockdown")
                        self._exit_lockdown("upgrading to full lockdown")
                        self._enter_lockdown(trigger_games, source="auto", game_paths=game_paths, resolved=resolved)
                        self.last_seen_lockdown_game_ts = self.fx.monotonic()
                        self.lockdown_upgrade_first_seen_ts = 0.0
                    return

                if (not is_multitask_active) and (not has_lockdown_game):
                    # Heavy game exited while a Light Multitask game is still open:
                    # wait exit debounce, restore full desktop, then re-enter Light Multitask cleanly.
                    if self.last_seen_lockdown_game_ts == 0.0:
                        self.last_seen_lockdown_game_ts = now
                    elif (now - self.last_seen_lockdown_game_ts) >= game_debounce:
                        self._exit_lockdown("heavy game exited -- switching to light multitask")
                        self._enter_lockdown(trigger_games, source="auto", game_paths=game_paths, resolved=resolved)
                    return

                if sorted(trigger_games) != self.state.get("trigger_games"):
                    self.state["trigger_games"] = sorted(trigger_games)
                    self._save_state()
                    self.recorder.update_target_exes(
                        {g.split(":", 1)[-1].lower() for g in trigger_games if g.startswith(("path:", "exe:"))}
                    )

                # Active-Lockdown Display Isolation Guard:
                # If exclusive-fullscreen exit (e.g. 3DMark/DX12) or a GPU driver reset wakes the
                # built-in OLED mid-session, automatically re-isolate PG32UCDP within 4s.
                if (snap.get("display_change_attempted") and not snap.get("display_switched_external")
                        and (now - self.last_display_guard_ts) >= 4.0):
                    # The entry switch was not confirmed in time; adopt it once it has landed so the guard
                    # below protects the rest of the session.
                    self.last_display_guard_ts = now
                    cur_disp = self.fx.query_active_displays()
                    if (any(d["is_external"] for d in cur_disp)
                            and not any(d["is_internal"] or d["is_virtual"] for d in cur_disp)):
                        snap["display_switched_external"] = True
                        self._save_state()
                        log("Display isolation confirmed after entry; isolation guard active")
                elif snap.get("display_switched_external") and (now - self.last_display_guard_ts) >= 4.0:
                    self.last_display_guard_ts = now
                    cur_disp = self.fx.query_active_displays()
                    if any(d["is_external"] for d in cur_disp) and any(d["is_internal"] or d["is_virtual"] for d in cur_disp):
                        apollo_s, _ = self.fx.is_apollo_actively_streaming(procs, cur_disp)
                        if not apollo_s:
                            log("Display isolation guard: secondary/internal display woke mid-lockdown -- re-isolating PG32UCDP")
                            self.fx.set_display_external_only()
                return

            # No triggerable game running -- auto-restore after exit debounce
            if is_active and source == "auto":
                if self.last_seen_game_ts == 0.0:
                    self.last_seen_game_ts = now
                elif (now - self.last_seen_game_ts) >= game_debounce:
                    self._exit_lockdown("game exited")


# ---------------------------------------------------------------------------
# Elevated Named Pipe IPC Server (interactive user only, Zero UAC; see gme_pipe)
# ---------------------------------------------------------------------------


def _log_thread_exception(args) -> None:
    """threading.excepthook: the default hook writes to sys.stderr, which is None under pythonw."""
    if args.exc_type is SystemExit:
        return
    name = getattr(args.thread, "name", "?")
    tb = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
    log(f"ERROR unhandled exception in thread {name}:\n{tb}")


def run_ipc_server(engine: GamingModeEngine):
    gme_pipe.PipeServer(engine.handle_command, log, name=PIPE_NAME).serve_forever()


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------

def main():
    try:
        ensure_user_dirs()
        threading.excepthook = _log_thread_exception
        hw.set_log_sink(log)  # telemetry threads (flight recorder, PresentMon reader) report failures here
        _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)  # held for the process lifetime
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return

        if not gme_paths.is_protected_location():
            log(
                f"WARN daemon code runs from {gme_paths.INSTALL_DIR}, which is outside Program Files. "
                "Anything able to write there runs with this process's privileges; "
                "install with scripts\\install.ps1 (see SECURITY.md)."
            )
        if not sys.flags.isolated:
            log("WARN Python is not running in isolated mode (-I); re-run scripts\\install.ps1 to update the task.")
        floor_problem = gme_paths.python_floor_problem()
        if floor_problem:
            log(f"WARN {floor_problem} Install a newer Python for all users and re-run scripts\\install.ps1.")
        if agent_srv is None:
            log(
                "ERROR embedded MCP / REST / SSE agent server is disabled: importing gme_agent_server failed.\n"
                + (_AGENT_IMPORT_ERROR or "(no traceback captured)")
            )

        engine = GamingModeEngine()
        ipc_thread = threading.Thread(target=run_ipc_server, args=(engine,), daemon=True)
        ipc_thread.start()

        http_agent = None
        if agent_srv is not None:
            http_agent = agent_srv.start_embedded_agent_server(engine, log_fn=log)
            if http_agent is not None:
                engine.on_state_change = http_agent.notify_state_change

        log("Game Mode Extreme Daemon v3.2 started (Game-Only Lockdown + Light Multitask + Embedded MCP).")
        while True:
            poll = 2.0
            try:
                engine.tick()
                poll = float(engine.cfg.get("poll_interval_sec", 2.0))
            except Exception as e:
                log(f"ERROR in watcher tick: {e}\n{traceback.format_exc()}")
            # load_config clamps the interval; this guards against a value set some other way.
            time.sleep(min(30.0, max(0.5, poll)) if poll == poll else 2.0)
    except Exception:
        log(f"FATAL daemon startup error:\n{traceback.format_exc()}")
        raise


if __name__ == "__main__":
    main()
