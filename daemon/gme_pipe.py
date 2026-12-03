"""
Game Mode Extreme -- the named pipe between the elevated daemon and its clients.

The daemon runs with the interactive user's full administrator token; the Control Center, the
`gaming-mode` CLI and the MCP fallbacks talk to it over \\\\.\\pipe\\LegionGamingMode_v2.

Server side (PipeServer):
  * The DACL grants read/write to the interactive user's SID only (plus SYSTEM and Administrators),
    and denies NETWORK logons. No other local account can open or add instances to the pipe.
  * PIPE_REJECT_REMOTE_CLIENTS refuses SMB clients; FILE_FLAG_FIRST_PIPE_INSTANCE makes the daemon
    refuse to join a pipe somebody else created first (squatting); a listening instance is always
    kept, so the name never disappears while the daemon runs.
  * A client from another logon session is refused (GetNamedPipeClientSessionId).
  * Several clients are served at once (one worker thread per connection, up to MAX_INSTANCES), and
    every read and write has a timeout, so an idle or stuck client cannot block anyone else.

Client side (request):
  * Opens the pipe with SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, so a rogue server can never
    impersonate the caller's token.
  * Accepts the server only if the pipe is owned by SYSTEM, Administrators or the caller's own account
    and the server runs in the caller's logon session; anything else is treated as "daemon offline".
  * Retries while every instance is busy or the pipe is being re-created, until the timeout.

Stdlib only. Windows only: importing this module elsewhere raises (callers import it lazily).
"""
from __future__ import annotations

import ctypes
import json
import threading
import time
from ctypes import wintypes
from typing import Any, Callable, Dict, Optional

import gme_win32 as win32

PIPE_NAME = r"\\.\pipe\LegionGamingMode_v2"
MAX_INSTANCES = 8
BUFFER_SIZE = 65536
MAX_REQUEST_BYTES = 4096
READ_TIMEOUT_MS = 5000
WRITE_TIMEOUT_MS = 30000

# Owners a client accepts for the pipe object: the elevated daemon creates it as Administrators (or
# SYSTEM); a daemon started unelevated from the checkout owns it as the user, who is the caller anyway.
SID_SYSTEM = "S-1-5-18"
SID_ADMINISTRATORS = "S-1-5-32-544"

PIPE_ACCESS_DUPLEX = 0x00000003
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
FILE_FLAG_OVERLAPPED = 0x40000000
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
SDDL_REVISION_1 = 1

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
SECURITY_SQOS_PRESENT = 0x00100000
SECURITY_IDENTIFICATION = 0x00010000  # SecurityIdentification << 16

ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_BROKEN_PIPE = 109
ERROR_PIPE_BUSY = 231
ERROR_MORE_DATA = 234
ERROR_PIPE_CONNECTED = 535
ERROR_OPERATION_ABORTED = 995
ERROR_IO_PENDING = 997
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
INFINITE = 0xFFFFFFFF
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

TOKEN_QUERY = 0x0008
TOKEN_USER_CLASS = 1
SE_KERNEL_OBJECT = 6
OWNER_SECURITY_INFORMATION = 0x00000001

kernel32 = win32.kernel32
advapi32 = win32.advapi32


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


kernel32.CreateNamedPipeW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(SECURITY_ATTRIBUTES),
]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.ConnectNamedPipe.restype = wintypes.BOOL
kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.WriteFile.restype = wintypes.BOOL
kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
kernel32.GetOverlappedResult.restype = wintypes.BOOL
kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.CancelIoEx.restype = wintypes.BOOL
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.SetEvent.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD]
kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
kernel32.WaitNamedPipeW.restype = wintypes.BOOL
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.GetNamedPipeClientSessionId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
kernel32.GetNamedPipeClientSessionId.restype = wintypes.BOOL
kernel32.GetNamedPipeClientProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
kernel32.GetNamedPipeClientProcessId.restype = wintypes.BOOL
kernel32.GetNamedPipeServerSessionId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
kernel32.GetNamedPipeServerSessionId.restype = wintypes.BOOL
kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
kernel32.GetCurrentProcessId.argtypes = []
kernel32.GetCurrentProcessId.restype = wintypes.DWORD
kernel32.LocalFree.argtypes = [ctypes.c_void_p]
kernel32.LocalFree.restype = ctypes.c_void_p

advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.ULONG),
]
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
advapi32.GetTokenInformation.restype = wintypes.BOOL
advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
advapi32.GetSecurityInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
]
advapi32.GetSecurityInfo.restype = wintypes.DWORD


# ---------------------------------------------------------------------------
# Identity helpers
# ---------------------------------------------------------------------------


def _sid_to_string(psid: int) -> str:
    out = wintypes.LPWSTR()
    if not psid or not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(out)):
        return ""
    try:
        return out.value or ""
    finally:
        kernel32.LocalFree(ctypes.cast(out, ctypes.c_void_p))


def current_user_sid() -> str:
    """String SID of the account this process runs as ('' if it cannot be read)."""
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        return ""
    try:
        need = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, TOKEN_USER_CLASS, None, 0, ctypes.byref(need))
        if not need.value:
            return ""
        buf = ctypes.create_string_buffer(need.value)
        if not advapi32.GetTokenInformation(token, TOKEN_USER_CLASS, buf, need.value, ctypes.byref(need)):
            return ""
        # TOKEN_USER starts with SID_AND_ATTRIBUTES, whose first member is the PSID.
        psid = ctypes.c_void_p.from_buffer(buf).value
        return _sid_to_string(psid)
    finally:
        kernel32.CloseHandle(token)


def current_session_id() -> int:
    sid = wintypes.DWORD(0)
    if not kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(sid)):
        return -1
    return int(sid.value)


def server_sddl(user_sid: str) -> str:
    """DACL of the daemon's pipe: NETWORK logons denied; SYSTEM, Administrators and the interactive
    user (`user_sid`) allowed. GRGW lets the user's unelevated tools connect; other accounts get nothing."""
    aces = ["(D;;GA;;;NU)", "(A;;GA;;;SY)", "(A;;GA;;;BA)"]
    if user_sid and user_sid != SID_SYSTEM:
        aces.append(f"(A;;GRGW;;;{user_sid})")
    return "D:" + "".join(aces)


def pipe_owner_sid(handle: int) -> str:
    owner = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    rc = advapi32.GetSecurityInfo(
        handle, SE_KERNEL_OBJECT, OWNER_SECURITY_INFORMATION, ctypes.byref(owner), None, None, None, ctypes.byref(sd)
    )
    if rc != 0:
        return ""
    try:
        return _sid_to_string(owner.value)
    finally:
        if sd.value:
            kernel32.LocalFree(sd)


def trusted_server_owners(user_sid: Optional[str] = None) -> set:
    owners = {SID_SYSTEM, SID_ADMINISTRATORS}
    own = current_user_sid() if user_sid is None else user_sid
    if own:
        owners.add(own)
    return owners


def verify_server(handle: int) -> str:
    """'' when the pipe behind `handle` belongs to a trusted server in our session, else the reason."""
    owner = pipe_owner_sid(handle)
    if owner not in trusted_server_owners():
        return f"pipe owned by untrusted account {owner or '?'}"
    srv_session = wintypes.ULONG(0)
    if not kernel32.GetNamedPipeServerSessionId(handle, ctypes.byref(srv_session)):
        return f"server session unknown (err={ctypes.get_last_error()})"
    if int(srv_session.value) != current_session_id():
        return f"server runs in logon session {srv_session.value}, not ours"
    return ""


# ---------------------------------------------------------------------------
# Overlapped I/O with timeouts
# ---------------------------------------------------------------------------


class _Io:
    """One OVERLAPPED + manual-reset event, reused for the operations on one handle."""

    def __init__(self) -> None:
        self.ov = OVERLAPPED()
        self.ov.hEvent = kernel32.CreateEventW(None, True, False, None)
        if not self.ov.hEvent:
            raise OSError(ctypes.get_last_error(), "CreateEventW failed")

    def close(self) -> None:
        if self.ov.hEvent:
            kernel32.CloseHandle(self.ov.hEvent)
            self.ov.hEvent = None

    def finish(self, handle: int, started_ok: bool, timeout_ms: int, extra_wait: Optional[int] = None):
        """Completes an operation started with this OVERLAPPED. Returns (ok, bytes, error).

        On timeout (or when `extra_wait` is signalled first) the operation is cancelled and waited for,
        so the buffers it uses are never released while the kernel may still write to them."""
        n = wintypes.DWORD(0)
        if started_ok:
            kernel32.GetOverlappedResult(handle, ctypes.byref(self.ov), ctypes.byref(n), False)
            return True, int(n.value), 0
        err = ctypes.get_last_error()
        if err != ERROR_IO_PENDING:
            return False, 0, err
        if extra_wait:
            handles = (wintypes.HANDLE * 2)(self.ov.hEvent, extra_wait)
            rc = kernel32.WaitForMultipleObjects(2, handles, False, timeout_ms)
        else:
            rc = kernel32.WaitForSingleObject(self.ov.hEvent, timeout_ms)
        if rc != WAIT_OBJECT_0:
            kernel32.CancelIoEx(handle, ctypes.byref(self.ov))
            kernel32.GetOverlappedResult(handle, ctypes.byref(self.ov), ctypes.byref(n), True)
            return False, 0, WAIT_TIMEOUT if rc == WAIT_TIMEOUT else ERROR_OPERATION_ABORTED
        if kernel32.GetOverlappedResult(handle, ctypes.byref(self.ov), ctypes.byref(n), False):
            return True, int(n.value), 0
        return False, int(n.value), ctypes.get_last_error()


def _read_request(handle: int, io: _Io, timeout_ms: int) -> Optional[bytes]:
    """Reads one request: up to the first newline, MAX_REQUEST_BYTES, or until the client stops writing."""
    buf = ctypes.create_string_buffer(MAX_REQUEST_BYTES)
    data = b""
    deadline = time.monotonic() + timeout_ms / 1000.0
    while len(data) < MAX_REQUEST_BYTES and b"\n" not in data:
        remaining = int((deadline - time.monotonic()) * 1000)
        if data:
            # A request without a trailing newline: take what arrived once the client pauses.
            remaining = min(remaining, 200)
        if remaining <= 0:
            break
        started = kernel32.ReadFile(handle, buf, MAX_REQUEST_BYTES - len(data), None, ctypes.byref(io.ov))
        ok, n, err = io.finish(handle, bool(started), remaining)
        if not ok and err != ERROR_MORE_DATA:
            break
        if n <= 0:
            break
        data += buf.raw[:n]
    return data or None


def _write_all(handle: int, io: _Io, payload: bytes, timeout_ms: int) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000.0
    view = memoryview(payload)
    while len(view):
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining <= 0:
            return False
        chunk = bytes(view[:BUFFER_SIZE])
        started = kernel32.WriteFile(handle, chunk, len(chunk), None, ctypes.byref(io.ov))
        ok, n, _err = io.finish(handle, bool(started), remaining)
        if not ok or n <= 0:
            return False
        view = view[n:]
    return True


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


class PipeServer:
    """Multi-instance, timeout-bounded named pipe server for the daemon (see module docstring).

    `handler(request_text) -> dict` is called on a worker thread per connection; it must be thread-safe.
    """

    def __init__(
        self,
        handler: Callable[[str], Dict[str, Any]],
        log: Callable[[str], None],
        name: str = PIPE_NAME,
        max_instances: int = MAX_INSTANCES,
        read_timeout_ms: int = READ_TIMEOUT_MS,
        write_timeout_ms: int = WRITE_TIMEOUT_MS,
        user_sid: Optional[str] = None,
        session_id: Optional[int] = None,
        squat_retry_sec: float = 10.0,
    ) -> None:
        self.handler = handler
        self.log = log
        self.name = name
        self.max_instances = max(2, int(max_instances))
        self.read_timeout_ms = int(read_timeout_ms)
        self.write_timeout_ms = int(write_timeout_ms)
        self.user_sid = current_user_sid() if user_sid is None else user_sid
        self.session_id = current_session_id() if session_id is None else int(session_id)
        self.squat_retry_sec = float(squat_retry_sec)
        # One listening instance plus at most (max_instances - 1) clients being served.
        self._slots = threading.BoundedSemaphore(self.max_instances - 1)
        self._live_lock = threading.Lock()
        self._live = 0
        self._stop_event = kernel32.CreateEventW(None, True, False, None)
        self._stopped = False
        self._sd = ctypes.c_void_p()
        self._sa = None
        self.ready = threading.Event()

    # -- lifecycle --------------------------------------------------------

    def stop(self) -> None:
        self._stopped = True
        if self._stop_event:
            kernel32.SetEvent(self._stop_event)

    def _security_attributes(self) -> Optional[SECURITY_ATTRIBUTES]:
        if self._sa is not None:
            return self._sa
        sddl = server_sddl(self.user_sid)
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, ctypes.byref(self._sd), None):
            self.log(f"ERROR IPC SDDL parse failed err={ctypes.get_last_error()}")
            return None
        sa = SECURITY_ATTRIBUTES()
        sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
        sa.lpSecurityDescriptor = self._sd
        sa.bInheritHandle = False
        self._sa = sa
        return sa

    def _create_instance(self) -> tuple:
        """Returns (handle or None, error). The first instance -- and any instance created while none of
        ours is alive -- uses FILE_FLAG_FIRST_PIPE_INSTANCE, so a pipe someone else created is never joined."""
        sa = self._security_attributes()
        if sa is None:
            return None, ERROR_ACCESS_DENIED
        with self._live_lock:
            first = self._live == 0
            open_mode = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | (FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
            h = kernel32.CreateNamedPipeW(
                self.name,
                open_mode,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                self.max_instances,
                BUFFER_SIZE,
                BUFFER_SIZE,
                0,
                ctypes.byref(sa),
            )
            if not h or h == INVALID_HANDLE_VALUE:
                return None, ctypes.get_last_error()
            self._live += 1
            return h, 0

    def _close_instance(self, h: int) -> None:
        kernel32.CloseHandle(h)
        with self._live_lock:
            self._live -= 1

    def serve_forever(self) -> None:
        if not self._security_attributes():
            return
        if not self.user_sid or self.user_sid == SID_SYSTEM:
            self.log("WARN IPC: could not determine the interactive user; only elevated clients can connect")
        self.log(f"IPC server listening on {self.name}")
        squat_logged = False
        pending = None
        try:
            while not self._stopped:
                if pending is None:
                    pending, err = self._create_instance()
                    if pending is None:
                        if err == ERROR_ACCESS_DENIED and not squat_logged:
                            # Another process (another user's daemon, or a squatter) owns the name.
                            self.log(
                                f"WARN IPC: {self.name} already exists and is not ours; refusing to share it. "
                                f"Retrying every {self.squat_retry_sec:.0f}s."
                            )
                            squat_logged = True
                        elif err != ERROR_ACCESS_DENIED:
                            self.log(f"WARN CreateNamedPipeW failed err={err}")
                        wait_sec = self.squat_retry_sec if err == ERROR_ACCESS_DENIED else 1.0
                        if kernel32.WaitForSingleObject(self._stop_event, int(wait_sec * 1000)) == WAIT_OBJECT_0:
                            break
                        continue
                    if squat_logged:
                        self.log(f"IPC: {self.name} acquired")
                        squat_logged = False
                    self.ready.set()
                connected = self._wait_for_client(pending)
                if connected is None:  # stopping
                    break
                if not connected:
                    self._close_instance(pending)
                    pending = None
                    continue
                client = pending
                pending = None
                # Keep at most max_instances alive: wait for a free worker slot, then create the next
                # listening instance *before* handing this client off, so the name never disappears.
                self._slots.acquire()
                pending, _err = self._create_instance()
                try:
                    threading.Thread(target=self._serve_client, args=(client,), name="GmeIpcClient", daemon=True).start()
                except Exception as e:
                    self.log(f"WARN IPC worker start failed: {e}")
                    self._slots.release()
                    self._close_instance(client)
        finally:
            if pending is not None:
                self._close_instance(pending)
            if self._sd.value:
                kernel32.LocalFree(self._sd)
                self._sd = ctypes.c_void_p()
                self._sa = None

    def _wait_for_client(self, h: int) -> Optional[bool]:
        io = _Io()
        try:
            started = kernel32.ConnectNamedPipe(h, ctypes.byref(io.ov))
            if not started and ctypes.get_last_error() == ERROR_PIPE_CONNECTED:
                return True
            ok, _n, err = io.finish(h, bool(started), INFINITE, extra_wait=self._stop_event)
            if ok:
                return True
            if self._stopped:
                return None
            if err not in (ERROR_OPERATION_ABORTED, ERROR_BROKEN_PIPE):
                self.log(f"WARN IPC ConnectNamedPipe failed err={err}")
            return False
        finally:
            io.close()

    def _client_allowed(self, h: int) -> bool:
        sess = wintypes.ULONG(0)
        if not kernel32.GetNamedPipeClientSessionId(h, ctypes.byref(sess)):
            self.log(f"WARN IPC: refused a client whose session could not be read (err={ctypes.get_last_error()})")
            return False
        if self.session_id >= 0 and int(sess.value) != self.session_id:
            pid = wintypes.ULONG(0)
            kernel32.GetNamedPipeClientProcessId(h, ctypes.byref(pid))
            self.log(f"WARN IPC: refused client pid={pid.value} from logon session {sess.value} (daemon session {self.session_id})")
            return False
        return True

    def _serve_client(self, h: int) -> None:
        io = None
        try:
            if not self._client_allowed(h):
                return
            io = _Io()
            raw = _read_request(h, io, self.read_timeout_ms)
            if not raw:
                return
            req = raw.decode("utf-8", errors="ignore").strip()
            try:
                resp = self.handler(req)
            except Exception as e:
                self.log(f"ERROR handling IPC cmd {req!r}: {e}")
                resp = {"ok": False, "error": str(e)}
            payload = (json.dumps(resp) + "\n").encode("utf-8")
            if not _write_all(h, io, payload, self.write_timeout_ms):
                self.log(f"WARN IPC: client did not read the reply to {req!r} in time")
            # Closing (not DisconnectNamedPipe) keeps the written reply readable by the client.
        except Exception as e:
            self.log(f"WARN IPC loop error: {e}")
        finally:
            if io is not None:
                io.close()
            self._close_instance(h)
            self._slots.release()


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def pipe_exists(name: str = PIPE_NAME) -> bool:
    """True when a server has the pipe open, even if every instance is busy right now."""
    if kernel32.WaitNamedPipeW(name, 1):
        return True
    return ctypes.get_last_error() != ERROR_FILE_NOT_FOUND


# How long a missing pipe is retried: covers a daemon that is re-creating its pipe (older daemons had a
# gap between instances); an absent daemon is reported quickly instead of after the whole timeout.
MISSING_PIPE_RETRY_SEC = 0.25


def _open_client(name: str, deadline: float) -> tuple:
    """Opens the pipe, retrying while every instance is busy (until `deadline`) or briefly while it is
    missing."""
    missing_deadline = min(deadline, time.monotonic() + MISSING_PIPE_RETRY_SEC)
    last_err = 0
    while True:
        h = kernel32.CreateFileW(
            name,
            GENERIC_READ | GENERIC_WRITE,
            0,
            None,
            OPEN_EXISTING,
            SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION,
            None,
        )
        if h and h != INVALID_HANDLE_VALUE:
            return h, 0
        last_err = ctypes.get_last_error()
        if last_err == ERROR_FILE_NOT_FOUND:
            remaining = int((missing_deadline - time.monotonic()) * 1000)
        else:
            remaining = int((deadline - time.monotonic()) * 1000)
        if last_err not in (ERROR_PIPE_BUSY, ERROR_FILE_NOT_FOUND) or remaining <= 0:
            return None, last_err
        if last_err == ERROR_PIPE_BUSY:
            kernel32.WaitNamedPipeW(name, max(1, min(remaining, 500)))
        else:
            time.sleep(min(0.05, remaining / 1000.0))


def request(command: str, timeout_ms: int = 2500, name: str = PIPE_NAME, reply_timeout_ms: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Sends one command and returns the parsed JSON reply, or None (daemon absent, untrusted or silent).

    `timeout_ms` bounds finding a free instance; `reply_timeout_ms` (default timeout_ms + 30 s) bounds
    waiting for the reply, which can legitimately take seconds for lockdown transitions."""
    deadline = time.monotonic() + max(1, int(timeout_ms)) / 1000.0
    h, _err = _open_client(name, deadline)
    if h is None:
        return None
    try:
        if verify_server(h):
            return None
        req_bytes = (command.strip() + "\n").encode("utf-8")
        written = wintypes.DWORD(0)
        if not kernel32.WriteFile(h, req_bytes, len(req_bytes), ctypes.byref(written), None):
            return None
        # The handle is synchronous: bound the blocking reads with a watchdog that cancels them.
        reply_ms = int(timeout_ms) + 30000 if reply_timeout_ms is None else int(reply_timeout_ms)
        guard = threading.Lock()
        reading = [True]

        def _cancel_read() -> None:
            with guard:  # never touch the handle value after it was closed (and possibly reused)
                if reading[0]:
                    kernel32.CancelIoEx(h, None)

        timer = threading.Timer(reply_ms / 1000.0, _cancel_read)
        timer.daemon = True
        timer.start()
        try:
            chunks = []
            buf = ctypes.create_string_buffer(BUFFER_SIZE)
            read_n = wintypes.DWORD(0)
            total = 0
            while kernel32.ReadFile(h, buf, BUFFER_SIZE, ctypes.byref(read_n), None) and read_n.value > 0:
                chunks.append(buf.raw[: read_n.value])
                total += read_n.value
                if total > 64 * 1024 * 1024:
                    return None
        finally:
            with guard:
                reading[0] = False
            timer.cancel()
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return None
        return json.loads(raw)
    except Exception:
        return None
    finally:
        kernel32.CloseHandle(h)
