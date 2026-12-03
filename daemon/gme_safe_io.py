"""
Game Mode Extreme -- reparse-point-safe file writes for the elevated daemon.

Config, state, log and session files live in directories the logged-on user owns, while the daemon
writes them with the administrator token. Plain open()/replace()/unlink() follow junctions and
symbolic links, so a medium-integrity process could point `sessions\\` or `watcher.log` somewhere
else and have the daemon create, overwrite or delete files there.

Every mutating operation here therefore:

  1. opens the parent directory itself (FILE_FLAG_OPEN_REPARSE_POINT) and checks, on that handle,
     that it is a real directory whose final path is exactly the path that was asked for -- so no
     junction or symbolic link was crossed anywhere on the way;
  2. opens / creates / renames / deletes the leaf *relative to that directory handle* (NtCreateFile
     with RootDirectory), never by re-walking the path, so swapping a directory afterwards changes
     nothing;
  3. never follows a reparse point at the leaf and never writes through a hard link. A planted link
     is removed (the link, not its target) and replaced by a fresh file.

A profile that legitimately lives behind a junction (e.g. C:\\Users relocated to another volume) keeps
working: the real location of %USERPROFILE% is resolved once and used as the expected prefix.
Directories reached through `subst` or mapped network drives are refused.

On non-Windows platforms (used only by tests of the pure-Python parts) plain file APIs are used.
"""
from __future__ import annotations

import ctypes
import os
import secrets
import threading
from typing import List, Optional, Tuple

__all__ = [
    "UnsafePathError",
    "ensure_dir",
    "write_text_atomic",
    "append_text",
    "unlink",
]


class UnsafePathError(OSError):
    """The path crosses a junction / symbolic link or is otherwise not what was asked for."""


_IS_NT = os.name == "nt"

if _IS_NT:
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _advapi = ctypes.WinDLL("advapi32", use_last_error=True)

    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    # Access rights
    _FILE_LIST_DIRECTORY = 0x0001
    _FILE_WRITE_DATA = 0x0002
    _FILE_APPEND_DATA = 0x0004
    _FILE_TRAVERSE = 0x0020
    _FILE_READ_ATTRIBUTES = 0x0080
    _DELETE = 0x00010000
    _SYNCHRONIZE = 0x00100000
    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _DIR_ACCESS = _FILE_LIST_DIRECTORY | _FILE_TRAVERSE | _FILE_READ_ATTRIBUTES | _SYNCHRONIZE

    # Share modes
    _SHARE_READ = 0x1
    _SHARE_WRITE = 0x2
    _SHARE_DELETE = 0x4
    _SHARE_ALL = _SHARE_READ | _SHARE_WRITE | _SHARE_DELETE

    # CreateFileW
    _OPEN_EXISTING = 3
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000

    # NtCreateFile dispositions / options
    _NT_FILE_OPEN = 1
    _NT_FILE_CREATE = 2
    _NT_FILE_OPEN_IF = 3
    _NT_DIRECTORY_FILE = 0x00000001
    _NT_SYNCHRONOUS_IO_NONALERT = 0x00000020
    _NT_NON_DIRECTORY_FILE = 0x00000040
    _NT_OPEN_REPARSE_POINT = 0x00200000
    _OBJ_CASE_INSENSITIVE = 0x40

    _FILE_ATTRIBUTE_DIRECTORY = 0x10
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _FILE_ATTRIBUTE_REPARSE_POINT = 0x400

    _FILE_BEGIN = 0
    _FILE_END = 2
    _FileDispositionInfo = 4  # SetFileInformationByHandle class
    _NtFileRenameInformation = 10  # NtSetInformationFile class

    _ERROR_FILE_NOT_FOUND = 2
    _ERROR_PATH_NOT_FOUND = 3
    _ERROR_SHARING_VIOLATION = 32

    class _UNICODE_STRING(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", ctypes.c_void_p),
        ]

    class _OBJECT_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.ULONG),
            ("RootDirectory", wintypes.HANDLE),
            ("ObjectName", ctypes.POINTER(_UNICODE_STRING)),
            ("Attributes", wintypes.ULONG),
            ("SecurityDescriptor", ctypes.c_void_p),
            ("SecurityQualityOfService", ctypes.c_void_p),
        ]

    class _IO_STATUS_BLOCK(ctypes.Structure):
        _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_size_t)]

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    class _FILE_RENAME_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("ReplaceIfExists", wintypes.BOOLEAN),
            ("RootDirectory", wintypes.HANDLE),
            ("FileNameLength", wintypes.DWORD),
            ("FileName", ctypes.c_wchar * 1),
        ]

    class _FILE_DISPOSITION_INFO(ctypes.Structure):
        _fields_ = [("DeleteFile", wintypes.BOOLEAN)]

    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION)]
    _k32.GetFileInformationByHandle.restype = wintypes.BOOL
    _k32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    _k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    _k32.GetLongPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    _k32.GetLongPathNameW.restype = wintypes.DWORD
    _k32.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    _k32.WriteFile.restype = wintypes.BOOL
    _k32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    _k32.ReadFile.restype = wintypes.BOOL
    _k32.SetFilePointerEx.argtypes = [
        wintypes.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD,
    ]
    _k32.SetFilePointerEx.restype = wintypes.BOOL
    _k32.SetEndOfFile.argtypes = [wintypes.HANDLE]
    _k32.SetEndOfFile.restype = wintypes.BOOL
    _k32.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong)]
    _k32.GetFileSizeEx.restype = wintypes.BOOL
    _k32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.SetFileInformationByHandle.restype = wintypes.BOOL

    _ntdll.NtCreateFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.ULONG, ctypes.POINTER(_OBJECT_ATTRIBUTES),
        ctypes.POINTER(_IO_STATUS_BLOCK), ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG,
        wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
    ]
    _ntdll.NtCreateFile.restype = ctypes.c_long
    _ntdll.NtSetInformationFile.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_IO_STATUS_BLOCK), ctypes.c_void_p, wintypes.ULONG, ctypes.c_int,
    ]
    _ntdll.NtSetInformationFile.restype = ctypes.c_long
    _ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]
    _ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG
    _advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG),
    ]
    _advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _k32.LocalFree.argtypes = [ctypes.c_void_p]
    _k32.LocalFree.restype = ctypes.c_void_p

    _anchor_lock = threading.Lock()
    _anchor_cache: Optional[List[Tuple[str, str]]] = None

    def _close(handle) -> None:
        if handle and handle != _INVALID_HANDLE:
            _k32.CloseHandle(handle)

    def _oserror(code: int, path: str) -> OSError:
        err = ctypes.WinError(code)
        err.filename = path
        return err

    def _long_path(path: str) -> str:
        """Absolute path with 8.3 components expanded (as far as the path exists)."""
        full = os.path.abspath(path)
        tail: List[str] = []
        cur = full
        while True:
            buf = ctypes.create_unicode_buffer(32768)
            n = _k32.GetLongPathNameW(cur, buf, 32768)
            if 0 < n < 32768:
                return os.path.join(buf.value, *reversed(tail)) if tail else buf.value
            parent = os.path.dirname(cur)
            if parent == cur:
                return full
            tail.append(os.path.basename(cur))
            cur = parent

    def _norm(path: str) -> str:
        return os.path.normcase(path).rstrip("\\")

    def _strip_nt_prefix(path: str) -> str:
        if path.startswith("\\\\?\\UNC\\"):
            return "\\\\" + path[8:]
        if path.startswith("\\\\?\\"):
            return path[4:]
        return path

    def _anchors() -> List[Tuple[str, str]]:
        """(literal, real) prefixes for the profile root. Resolved once: the profile directory itself
        cannot be swapped by its owner while logged on, but anything below it can."""
        global _anchor_cache
        with _anchor_lock:
            if _anchor_cache is None:
                out: List[Tuple[str, str]] = []
                lit = os.environ.get("USERPROFILE", "").strip()
                if lit and os.path.isdir(lit):
                    lit_long = _long_path(lit)
                    try:
                        real = _strip_nt_prefix(os.path.realpath(lit_long))
                    except OSError:
                        real = lit_long
                    if _norm(real) != _norm(lit_long):
                        out.append((_norm(lit_long), real.rstrip("\\")))
                _anchor_cache = out
            return _anchor_cache

    def _expected(path: str) -> str:
        """Normalised final path this directory must have if no link is crossed below the profile."""
        long_path = _long_path(path)
        norm = _norm(long_path)
        for lit, real in _anchors():
            if norm == lit or norm.startswith(lit + "\\"):
                return _norm(real + long_path[len(lit):])
        return norm

    def _file_info(handle) -> "_BY_HANDLE_FILE_INFORMATION":
        info = _BY_HANDLE_FILE_INFORMATION()
        if not _k32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise _oserror(ctypes.get_last_error(), "")
        return info

    def _final_path(handle) -> str:
        buf = ctypes.create_unicode_buffer(32768)
        n = _k32.GetFinalPathNameByHandleW(handle, buf, 32768, 0)
        if n == 0 or n >= 32768:
            raise UnsafePathError("cannot resolve the final path of an opened directory")
        return _strip_nt_prefix(buf.value)

    def _open_dir(path: str):
        """Open `path` itself (not what a link there points to) and prove it is the real directory."""
        full = os.path.abspath(path)
        flags = _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT
        # No FILE_SHARE_DELETE: while the handle is open, neither this directory nor any parent can be
        # renamed away and replaced.
        handle = _k32.CreateFileW(full, _DIR_ACCESS, _SHARE_READ | _SHARE_WRITE, None, _OPEN_EXISTING, flags, None)
        if handle is None or handle == _INVALID_HANDLE:
            code = ctypes.get_last_error()
            if code != _ERROR_SHARING_VIOLATION:
                raise _oserror(code, full)
            handle = _k32.CreateFileW(full, _DIR_ACCESS, _SHARE_ALL, None, _OPEN_EXISTING, flags, None)
            if handle is None or handle == _INVALID_HANDLE:
                raise _oserror(ctypes.get_last_error(), full)
        try:
            info = _file_info(handle)
            if info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
                raise UnsafePathError(f"{full} is a junction or symbolic link")
            if not info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY:
                raise NotADirectoryError(f"{full} is not a directory")
            final = _norm(_final_path(handle))
            if final != _expected(full):
                raise UnsafePathError(f"{full} resolves to {final}: a junction or symbolic link is on the path")
        except BaseException:
            _close(handle)
            raise
        return handle

    def _check_leaf_name(name: str) -> str:
        if not name or name in (".", "..") or any(ch in name for ch in '\\/:*?"<>|'):
            raise UnsafePathError(f"invalid file name: {name!r}")
        return name

    def _nt_open(dir_handle, name: str, access: int, disposition: int, options: int, share: int = _SHARE_ALL,
                 security_descriptor=None):
        """NtCreateFile relative to an already verified directory handle. Returns (handle, created).

        `security_descriptor` (a pointer) is applied only when the call creates the file."""
        buf = ctypes.create_unicode_buffer(name)
        ustr = _UNICODE_STRING()
        ustr.Length = len(name) * 2
        ustr.MaximumLength = (len(name) + 1) * 2
        ustr.Buffer = ctypes.cast(buf, ctypes.c_void_p)
        oa = _OBJECT_ATTRIBUTES()
        oa.Length = ctypes.sizeof(_OBJECT_ATTRIBUTES)
        oa.RootDirectory = dir_handle
        oa.ObjectName = ctypes.pointer(ustr)
        oa.Attributes = _OBJ_CASE_INSENSITIVE
        oa.SecurityDescriptor = security_descriptor
        iosb = _IO_STATUS_BLOCK()
        handle = wintypes.HANDLE()
        status = _ntdll.NtCreateFile(
            ctypes.byref(handle), access, ctypes.byref(oa), ctypes.byref(iosb), None,
            _FILE_ATTRIBUTE_NORMAL, share, disposition, options | _NT_OPEN_REPARSE_POINT, None, 0,
        )
        if status < 0:
            raise _oserror(_ntdll.RtlNtStatusToDosError(status), name)
        return handle.value, int(iosb.Information or 0) == 2  # FILE_CREATED

    def _leaf_problem(handle) -> str:
        info = _file_info(handle)
        if info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            return "is a symbolic link or junction"
        if info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY:
            return "is a directory"
        if info.nNumberOfLinks > 1:
            return "is a hard link"
        return ""

    def _delete_by_handle(handle) -> None:
        disp = _FILE_DISPOSITION_INFO(True)
        if not _k32.SetFileInformationByHandle(handle, _FileDispositionInfo, ctypes.byref(disp), ctypes.sizeof(disp)):
            raise _oserror(ctypes.get_last_error(), "")

    def _remove_planted_link(dir_handle, name: str) -> None:
        """Delete a link sitting where a data file belongs. Only the link goes, never its target."""
        handle, _ = _nt_open(dir_handle, name, _DELETE | _FILE_READ_ATTRIBUTES | _SYNCHRONIZE, _NT_FILE_OPEN,
                             _NT_SYNCHRONOUS_IO_NONALERT)
        try:
            info = _file_info(handle)
            is_link = bool(info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT)
            is_dir = bool(info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY)
            if is_dir and not is_link:
                raise UnsafePathError(f"{name} is a directory")
            if is_link or info.nNumberOfLinks > 1:
                _delete_by_handle(handle)
        finally:
            _close(handle)

    def _open_data_file(dir_handle, name: str, access: int):
        """Open or create a regular file by name inside a verified directory, replacing planted links."""
        options = _NT_SYNCHRONOUS_IO_NONALERT
        for attempt in (0, 1):
            handle, _created = _nt_open(dir_handle, name, access | _FILE_READ_ATTRIBUTES | _SYNCHRONIZE,
                                        _NT_FILE_OPEN_IF, options)
            problem = _leaf_problem(handle)
            if not problem:
                return handle
            _close(handle)
            if attempt == 0:
                _remove_planted_link(dir_handle, name)
        raise UnsafePathError(f"{name} {problem}")

    def _write_all(handle, data: bytes) -> None:
        view = memoryview(data)
        offset = 0
        while offset < len(view):
            chunk = bytes(view[offset:offset + 0x100000])
            written = wintypes.DWORD(0)
            if not _k32.WriteFile(handle, chunk, len(chunk), ctypes.byref(written), None) or written.value == 0:
                raise _oserror(ctypes.get_last_error(), "")
            offset += written.value

    def _read_exact(handle, count: int) -> bytes:
        out = bytearray()
        while len(out) < count:
            buf = ctypes.create_string_buffer(min(0x100000, count - len(out)))
            got = wintypes.DWORD(0)
            if not _k32.ReadFile(handle, buf, len(buf), ctypes.byref(got), None):
                raise _oserror(ctypes.get_last_error(), "")
            if got.value == 0:
                break
            out += buf.raw[:got.value]
        return bytes(out)

    def _seek(handle, offset: int, whence: int) -> None:
        if not _k32.SetFilePointerEx(handle, offset, None, whence):
            raise _oserror(ctypes.get_last_error(), "")

    def _rename_within_dir(handle, new_name: str) -> None:
        """Rename an open file to `new_name` in the same directory, replacing an existing entry.

        Uses NtSetInformationFile directly: with a bare name and no RootDirectory the kernel renames
        inside the file's own directory. (The Win32 wrapper would resolve a bare name against the
        process working directory instead.)"""
        name_bytes = _check_leaf_name(new_name).encode("utf-16-le")
        size = _FILE_RENAME_INFORMATION.FileName.offset + len(name_bytes) + 2
        buf = ctypes.create_string_buffer(max(size, ctypes.sizeof(_FILE_RENAME_INFORMATION)))
        info = _FILE_RENAME_INFORMATION.from_buffer(buf)
        info.ReplaceIfExists = 1
        info.RootDirectory = None
        info.FileNameLength = len(name_bytes)
        ctypes.memmove(ctypes.addressof(buf) + _FILE_RENAME_INFORMATION.FileName.offset, name_bytes, len(name_bytes))
        iosb = _IO_STATUS_BLOCK()
        status = _ntdll.NtSetInformationFile(handle, ctypes.byref(iosb), buf, len(buf), _NtFileRenameInformation)
        if status < 0:
            raise _oserror(_ntdll.RtlNtStatusToDosError(status), new_name)

    def _split(path) -> Tuple[str, str]:
        full = os.path.abspath(os.fspath(path))
        return os.path.dirname(full), _check_leaf_name(os.path.basename(full))

    def ensure_dir(path) -> None:
        """mkdir -p that refuses to create anything through a junction or symbolic link."""
        full = os.path.abspath(os.fspath(path))
        missing: List[str] = []
        cur = full
        while not os.path.isdir(cur):
            parent = os.path.dirname(cur)
            if parent == cur:
                raise FileNotFoundError(full)
            missing.append(_check_leaf_name(os.path.basename(cur)))
            cur = parent
        handle = _open_dir(cur)
        try:
            for name in reversed(missing):
                child, _ = _nt_open(handle, name, _DIR_ACCESS, _NT_FILE_OPEN_IF, _NT_DIRECTORY_FILE,
                                    share=_SHARE_READ | _SHARE_WRITE)
                try:
                    info = _file_info(child)
                    if info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
                        raise UnsafePathError(f"{name} is a junction or symbolic link")
                except BaseException:
                    _close(child)
                    raise
                _close(handle)
                handle = child
        finally:
            _close(handle)

    def _security_descriptor(sddl: str) -> ctypes.c_void_p:
        """Self-relative security descriptor for an SDDL string; free it with _k32.LocalFree."""
        sd = ctypes.c_void_p()
        if not _advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
            raise _oserror(ctypes.get_last_error(), "security descriptor")
        return sd

    def write_text_atomic(path, text: str, encoding: str = "utf-8", security_descriptor: Optional[str] = None) -> None:
        """Write `text` to a new temporary file beside `path` and rename it over `path`.

        `security_descriptor` (SDDL) is set on the file as it is created, so it is never readable with
        the folder's inherited permissions, and the rename carries it over to `path`."""
        parent, leaf = _split(path)
        data = text.encode(encoding)
        sd = _security_descriptor(security_descriptor) if security_descriptor else None
        try:
            dir_handle = _open_dir(parent)
        except BaseException:
            if sd is not None:
                _k32.LocalFree(sd)
            raise
        try:
            # FILE_CREATE with a random name: nothing can be planted where the temp file goes.
            tmp_name = f"{leaf}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
            handle, _ = _nt_open(dir_handle, tmp_name, _GENERIC_WRITE | _DELETE | _SYNCHRONIZE, _NT_FILE_CREATE,
                                 _NT_SYNCHRONOUS_IO_NONALERT | _NT_NON_DIRECTORY_FILE, share=_SHARE_READ,
                                 security_descriptor=sd.value if sd is not None else None)
            try:
                _write_all(handle, data)
                _rename_within_dir(handle, leaf)
            except BaseException:
                try:
                    _delete_by_handle(handle)
                except OSError:
                    pass
                raise
            finally:
                _close(handle)
        finally:
            _close(dir_handle)
            if sd is not None:
                _k32.LocalFree(sd)

    def append_text(path, text: str, encoding: str = "utf-8", rotate_bytes: int = 0, keep_bytes: int = 0) -> None:
        """Append to a log file; when it exceeds `rotate_bytes`, keep only the last `keep_bytes`."""
        parent, leaf = _split(path)
        data = text.encode(encoding)
        dir_handle = _open_dir(parent)
        try:
            handle = _open_data_file(dir_handle, leaf, _FILE_APPEND_DATA)
            try:
                if rotate_bytes > 0:
                    size = ctypes.c_longlong(0)
                    if _k32.GetFileSizeEx(handle, ctypes.byref(size)) and size.value > rotate_bytes:
                        _close(handle)
                        handle = None
                        handle = _open_data_file(dir_handle, leaf, _GENERIC_READ | _GENERIC_WRITE)
                        keep = max(0, min(int(keep_bytes), size.value))
                        _seek(handle, -keep, _FILE_END)
                        tail = _read_exact(handle, keep)
                        nl = tail.find(b"\n")
                        if 0 <= nl < len(tail) - 1:
                            tail = tail[nl + 1:]  # start on a line boundary (and a whole UTF-8 character)
                        _seek(handle, 0, _FILE_BEGIN)
                        if not _k32.SetEndOfFile(handle):
                            raise _oserror(ctypes.get_last_error(), leaf)
                        _write_all(handle, tail)
                _seek(handle, 0, _FILE_END)
                _write_all(handle, data)
            finally:
                _close(handle)
        finally:
            _close(dir_handle)

    def unlink(path, missing_ok: bool = True) -> bool:
        """Delete one directory entry (a link is removed, never its target). False if it did not exist."""
        parent, leaf = _split(path)
        try:
            dir_handle = _open_dir(parent)
        except OSError as e:
            if missing_ok and getattr(e, "winerror", None) in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND):
                return False
            raise
        try:
            try:
                handle, _ = _nt_open(dir_handle, leaf, _DELETE | _FILE_READ_ATTRIBUTES | _SYNCHRONIZE, _NT_FILE_OPEN,
                                     _NT_SYNCHRONOUS_IO_NONALERT)
            except OSError as e:
                if missing_ok and getattr(e, "winerror", None) in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND):
                    return False
                raise
            try:
                info = _file_info(handle)
                is_link = bool(info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT)
                if info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY and not is_link:
                    raise IsADirectoryError(f"{leaf} is a directory")
                _delete_by_handle(handle)
            finally:
                _close(handle)
            return True
        finally:
            _close(dir_handle)

else:  # pragma: no cover - the daemon only runs on Windows

    def ensure_dir(path) -> None:
        os.makedirs(os.fspath(path), exist_ok=True)

    def write_text_atomic(path, text: str, encoding: str = "utf-8", security_descriptor: Optional[str] = None) -> None:
        # security_descriptor is Windows-only; the 0o600 mode below already keeps other users out.
        full = os.path.abspath(os.fspath(path))
        tmp = f"{full}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(text.encode(encoding))
            os.replace(tmp, full)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def append_text(path, text: str, encoding: str = "utf-8", rotate_bytes: int = 0, keep_bytes: int = 0) -> None:
        full = os.path.abspath(os.fspath(path))
        if rotate_bytes > 0 and os.path.isfile(full) and not os.path.islink(full) and os.path.getsize(full) > rotate_bytes:
            with open(full, "rb") as f:
                f.seek(-min(int(keep_bytes), os.path.getsize(full)), os.SEEK_END)
                tail = f.read()
            write_text_atomic(full, tail.decode(encoding, errors="ignore"), encoding)
        fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "ab") as f:
            f.write(text.encode(encoding))

    def unlink(path, missing_ok: bool = True) -> bool:
        try:
            os.unlink(os.fspath(path))
            return True
        except FileNotFoundError:
            if missing_ok:
                return False
            raise
