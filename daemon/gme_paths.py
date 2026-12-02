"""
Game Mode Extreme -- trusted locations for everything the elevated daemon executes or loads.

The watcher runs with the full administrator token (Scheduled Task, RunLevel Highest), so nothing it
executes may be resolved through a location a medium-integrity process can write to:

  - Helper scripts are resolved from the daemon's own install directory (admin-only when installed
    by scripts/install.ps1 under %ProgramFiles%\\GameModeExtreme), never from the user profile.
  - Windows tools are called by absolute path. The System32 directory comes from the Win32 API, not
    from %SystemRoot% / %windir% / %ComSpec% / PATH, which a user can override per-user.
  - Elevated PowerShell children get a pinned PSModulePath / PATH (no per-user module directory) and,
    when the install directory is protected, a TEMP directory below it, so Add-Type never compiles
    through the user's writable %TEMP%.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional

INSTALL_DIR = Path(__file__).resolve().parent

# Oldest Python the daemon and the MCP server support, and the oldest one CI runs. Keep in sync with
# $script:GmeMinPython (scripts/GmeInstall.Common.ps1), requires-python (pyproject.toml), the CI matrix
# and the docs; tests/test_python_floor.py compares them.
MIN_PYTHON = (3, 12)


def python_floor_problem(version_info=None) -> str:
    """Empty string when the interpreter is supported, otherwise a one-line explanation."""
    vi = tuple(sys.version_info if version_info is None else version_info)
    if vi[:2] >= MIN_PYTHON:
        return ""
    return (
        f"Python {vi[0]}.{vi[1]} is not supported: Game Mode Extreme needs Python "
        f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer (running {sys.executable})."
    )

_CSIDL_PROGRAM_FILES = 0x0026
_CSIDL_PROGRAM_FILESX86 = 0x002A


def _system_directory() -> Path:
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(260)
            n = ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)
            if 0 < n < 260:
                return Path(buf.value)
        except Exception:
            pass
    return Path(r"C:\Windows\System32")


def _shell_folder(csidl: int, fallback: str) -> Path:
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path(fallback)


SYSTEM32 = _system_directory()
WINDOWS_DIR = SYSTEM32.parent
PROGRAM_FILES = _shell_folder(_CSIDL_PROGRAM_FILES, r"C:\Program Files")
PROGRAM_FILES_X86 = _shell_folder(_CSIDL_PROGRAM_FILESX86, r"C:\Program Files (x86)")

POWERSHELL_DIR = SYSTEM32 / "WindowsPowerShell" / "v1.0"
POWERSHELL_EXE = str(POWERSHELL_DIR / "powershell.exe")
CMD_EXE = str(SYSTEM32 / "cmd.exe")
SC_EXE = str(SYSTEM32 / "sc.exe")
SCHTASKS_EXE = str(SYSTEM32 / "schtasks.exe")
TASKKILL_EXE = str(SYSTEM32 / "taskkill.exe")
WEVTUTIL_EXE = str(SYSTEM32 / "wevtutil.exe")
DISPLAYSWITCH_EXE = str(SYSTEM32 / "DisplaySwitch.exe")

AUDIO_HELPER_PS1 = str(INSTALL_DIR / "gaming_audio_helper.ps1")
HW_HELPER_PS1 = str(INSTALL_DIR / "gaming_hw_helper.ps1")


def _is_under(path: Path, root: Path) -> bool:
    p = os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")
    r = os.path.normcase(os.path.abspath(str(root))).rstrip("\\/")
    return p == r or p.startswith(r + os.sep)


def is_protected_location(path=None) -> bool:
    """True when `path` (default: the install directory) lies below Program Files or the Windows
    directory, whose default ACLs let only administrators / SYSTEM / TrustedInstaller write."""
    target = Path(path) if path is not None else INSTALL_DIR
    return any(_is_under(target, root) for root in (PROGRAM_FILES, PROGRAM_FILES_X86, WINDOWS_DIR))


def powershell_file_command(script: str, *args: str) -> List[str]:
    """Command line for running one of the bundled helper scripts with Windows PowerShell 5.1.

    -ExecutionPolicy Bypass stays until the helpers are Authenticode-signed: the scripts are only ever
    taken from INSTALL_DIR, so the policy is not what protects them -- the directory ACL is."""
    return [POWERSHELL_EXE, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script, *args]


def _private_temp_dir() -> Optional[Path]:
    if not is_protected_location(INSTALL_DIR):
        return None
    tmp = INSTALL_DIR / "tmp"
    try:
        tmp.mkdir(exist_ok=True)
    except Exception:
        return None
    return tmp if tmp.is_dir() else None


def helper_cache_dir() -> str:
    """Directory where helpers may cache compiled code that the elevated daemon later loads (the
    CoreAudio wrapper DLL). Only offered when it lies inside the protected install directory; from a
    user-writable checkout it is empty and the helper compiles in memory as before."""
    tmp = _private_temp_dir()
    if tmp is None:
        return ""
    cache = tmp / "helper-cache"
    try:
        cache.mkdir(exist_ok=True)
    except Exception:
        return ""
    return str(cache) if cache.is_dir() else ""


# Per-user values an elevated child may legitimately read (identity, profile and data folders).
# Everything else the logged-on user can set in HKCU\Environment is dropped, because the elevated
# child would honour it: COR_PROFILER / CORECLR_PROFILER / DOTNET_STARTUP_HOOKS / COMPlus_* load a
# DLL or assembly into any .NET process (Windows PowerShell, llt.exe), PSModulePath shadows modules,
# and SystemRoot / windir / ComSpec / ProgramFiles can be redefined per user.
_CHILD_ENV_PASSTHROUGH = (
    "USERNAME", "USERDOMAIN", "USERDNSDOMAIN", "COMPUTERNAME", "LOGONSERVER", "SESSIONNAME",
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL",
    "PROCESSOR_REVISION", "OS",
)
_CSIDL_COMMON_APPDATA = 0x0023
_CSIDL_PROGRAM_FILES_COMMON = 0x002B
_CSIDL_PROGRAM_FILES_COMMONX86 = 0x002C


def elevated_child_env() -> Dict[str, str]:
    """Environment for every process the elevated daemon starts with its own (admin) token.

    Built from an allow-list rather than a copy of os.environ; system locations come from the Win32
    API, not from variables the user controls."""
    env: Dict[str, str] = {}
    for name in _CHILD_ENV_PASSTHROUGH:
        val = os.environ.get(name)
        if val:
            env[name] = val
    program_data = str(_shell_folder(_CSIDL_COMMON_APPDATA, r"C:\ProgramData"))
    env.update({
        "SystemRoot": str(WINDOWS_DIR),
        "windir": str(WINDOWS_DIR),
        "SystemDrive": WINDOWS_DIR.drive or "C:",
        "ComSpec": CMD_EXE,
        "PATHEXT": ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC",
        "ProgramData": program_data,
        "ALLUSERSPROFILE": program_data,
        "ProgramFiles": str(PROGRAM_FILES),
        "ProgramW6432": str(PROGRAM_FILES),
        "ProgramFiles(x86)": str(PROGRAM_FILES_X86),
        "CommonProgramFiles": str(_shell_folder(_CSIDL_PROGRAM_FILES_COMMON, r"C:\Program Files\Common Files")),
        "CommonProgramW6432": str(_shell_folder(_CSIDL_PROGRAM_FILES_COMMON, r"C:\Program Files\Common Files")),
        "CommonProgramFiles(x86)": str(
            _shell_folder(_CSIDL_PROGRAM_FILES_COMMONX86, r"C:\Program Files (x86)\Common Files")
        ),
        "PATH": os.pathsep.join([str(SYSTEM32), str(WINDOWS_DIR), str(SYSTEM32 / "Wbem"), str(POWERSHELL_DIR)]),
    })
    tmp = _private_temp_dir()
    if tmp is not None:
        env["TEMP"] = str(tmp)
        env["TMP"] = str(tmp)
    return env


def powershell_child_env() -> Dict[str, str]:
    """Environment for elevated PowerShell helper processes.

    Windows PowerShell keeps a process-level PSModulePath that differs from the machine default, so
    listing the system directory first drops the per-user Documents\\WindowsPowerShell\\Modules entry
    that module auto-loading would otherwise search first."""
    env = elevated_child_env()
    env["PSModulePath"] = os.pathsep.join(
        [str(POWERSHELL_DIR / "Modules"), str(PROGRAM_FILES / "WindowsPowerShell" / "Modules")]
    )
    return env


def nvml_dll_candidates() -> List[Path]:
    """Absolute locations of NVIDIA's nvml.dll (current drivers: System32; legacy drivers: NVSMI)."""
    return [SYSTEM32 / "nvml.dll", PROGRAM_FILES / "NVIDIA Corporation" / "NVSMI" / "nvml.dll"]


def find_nvml_dll() -> str:
    for cand in nvml_dll_candidates():
        if cand.is_file():
            return str(cand)
    return ""
