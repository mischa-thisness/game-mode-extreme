"""Recording fakes for the lockdown engine's Effects seam (daemon/gaming_mode_watcher.py, class Effects).

RecordingEffects stands in for every call through which GamingModeEngine and restore_from_snapshot read or
change the machine. It keeps a tiny model of the machine (running processes, services, scheduled tasks,
power mode, exit node, displays, audio, a fake clock) so enter / exit / tick / command code paths behave
realistically, and records every call in `calls` as (name, args, kwargs). Hardware calls are recorded with
an "hw." prefix, the NVML monitor's with "nvml.".

Nothing here touches the real system: a hardware call the fake does not know raises AttributeError instead
of falling through to gaming_telemetry_hw. Put a call name in `failing` to make it raise.
"""
import copy
import functools
import subprocess
from unittest import mock


def _recorded(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        name = fn.__name__
        self.calls.append((name, args, kwargs))
        if name in self.failing:
            raise OSError(f"simulated {name} failure")
        return fn(self, *args, **kwargs)
    return wrapper


class FakeNvml:
    def __init__(self, fx):
        self._fx = fx

    def _rec(self, name, result):
        self._fx.calls.append(("nvml." + name, (), {}))
        if "nvml." + name in self._fx.failing:
            raise OSError(f"simulated nvml.{name} failure")
        return result

    def sample(self):
        return {"ok": False}

    def lock_memory_p0(self):
        return self._rec("lock_memory_p0", {"ok": True, "locked_mhz": 1000})

    def reset_memory_lock(self):
        return self._rec("reset_memory_lock", {"ok": True})

    def get_energy_mj(self):
        return 0


class FakeCpuSampler:
    def sample_pct(self):
        return 0.0

    def sample_detailed(self):
        return {"cpu_pct": 0.0}


class FakeRecorder:
    def __init__(self):
        self.started = []

    def start(self, meta, **kwargs):
        self.started.append(dict(meta, **kwargs))

    def stop_sampling(self):
        pass

    def stop_and_save(self, max_saved=40, discard=False, retention_days=0.0):
        return ""

    def update_target_exes(self, exes):
        pass

    def get_live_report(self):
        return None

    def save_checkpoint(self, max_saved=40, retention_days=0.0):
        return ""


class FakeHw:
    """The hardware / telemetry / catalog calls the engine makes through fx.hw.

    `results[name]` overrides a default: a value is returned as is, a callable is called with the arguments.
    resolve_game_identity_and_profile runs the real (pure) resolution against `catalog` instead of a disk scan.
    """

    def __init__(self, fx, real_hw):
        self._fx = fx
        self._real = real_hw
        self.catalog = []
        self.results = {}
        self.defaults = {
            "get_gpu_oc": {"ok": True, "core_mhz": 0, "mem_mhz": 0, "vf_deltas_khz": []},
            "set_gpu_oc": {"ok": True},
            "read_wmi_limits": {"ok": True, "limits": {"cpu_pl1": 55, "cpu_pl2": 115, "fan_fullspeed": 0}},
            "set_wmi_custom_limits": {"ok": True},
            "restore_wmi_limits": {"ok": True},
            "set_fan_fullspeed": {"ok": True},
            "get_llt_feature": "off",
            "set_llt_feature": True,
            "get_core_topology": {"e_mask": 0xF0, "all_mask": 0xFF},
            "pin_pids_to_mask": lambda pids, mask: list(pids),
            "set_process_priority_high": lambda pids: list(pids),
            "purge_standby_ram": {"ok": True, "freed_mb": 0.0},
            "get_ram_info": {"avail_mb": 1000.0},
            "read_wmi_sensors": {"ok": True},
            "find_presentmon_exe": "",
            "list_saved_sessions": [],
            "clear_saved_sessions": 0,
            "installed_catalog_signature": "",
            "discover_installed_games": lambda use_cache=True: list(self.catalog),
            "resolve_game_identity_and_profile": self._resolve,
            "NvmlMonitor": lambda: FakeNvml(fx),
            "CpuUtilSampler": FakeCpuSampler,
            "SessionFlightRecorder": lambda *a, **k: FakeRecorder(),
        }

    def _resolve(self, games, cfg, game_paths=None, allow_auto_classify=True):
        with mock.patch.object(self._real, "discover_installed_games", lambda use_cache=True: list(self.catalog)):
            return self._real.resolve_game_identity_and_profile(
                games, cfg, game_paths=game_paths, allow_auto_classify=allow_auto_classify
            )

    def __getattr__(self, name):
        if name.startswith("_") or name not in self.defaults:
            raise AttributeError(f"FakeHw has no {name!r}: add it to the fake before the engine may call it")

        def call(*args, **kwargs):
            self._fx.calls.append(("hw." + name, args, kwargs))
            if "hw." + name in self._fx.failing:
                raise OSError(f"simulated hw.{name} failure")
            res = self.results.get(name, self.defaults[name])
            return res(*args, **kwargs) if callable(res) else copy.deepcopy(res)

        return call


class RecordingEffects:
    """A fake gaming_mode_watcher.Effects with a small machine model. See the module docstring."""

    def __init__(self, real_hw):
        self.calls = []
        self.failing = set()
        self.clock = 1000.0
        self.run_spawned = False  # True: spawn() runs the target synchronously instead of only recording it
        self.config = {}
        self.config_report = {"error": None, "rejected": [], "backup": ""}
        self.boot_epoch = 1
        self.boot_id = 7
        self.procs = {}  # pid -> {"name": lower-case exe name}
        self.games = []
        self.game_paths = {}
        self.services = set()
        self.tasks = set()
        self.displays = []
        self.display_switch_confirmed = True  # what set_display_external_only() reports
        self.display_layout_unchanged = False  # what display_layout_matches() reports
        self.apollo_streaming = False
        self.audio = {"ok": False}
        self.power = "balance"
        self.exit_node = ""
        self.hw = FakeHw(self, real_hw)

    # -- helpers for tests ------------------------------------------------------------------------------
    def add_procs(self, *names):
        for name in names:
            self.procs[max(self.procs, default=100) + 4] = {"name": name.lower(), "ppid": 4}

    def names(self):
        return [c[0] for c in self.calls]

    def called(self, name, *prefix):
        """True when `name` was called with positional arguments starting with `prefix`."""
        return any(c[0] == name and tuple(c[1][:len(prefix)]) == prefix for c in self.calls)

    def _drop_procs(self, names):
        names = {n.lower() for n in names}
        for pid in [p for p, info in self.procs.items() if info["name"] in names]:
            del self.procs[pid]

    # -- commands, processes, windows -------------------------------------------------------------------
    @_recorded
    def run_hidden(self, cmd, timeout=15, env=None):
        return subprocess.CompletedProcess(cmd, 0, "", "")

    @_recorded
    def snapshot_processes(self):
        return copy.deepcopy(self.procs)

    def control_center_pids(self, procs):
        """Like the real one: GameModeExtreme.exe processes whose "cmdline" (default: no arguments) does not
        start a console tool such as --mcp."""
        out = set()
        for pid, info in procs.items():
            if info["name"] != "gamemodeextreme.exe":
                continue
            args = (info.get("cmdline") or "GameModeExtreme.exe").lower().split()[1:]
            if not any(a in ("--mcp", "--mcp-config", "--help", "-h", "--export-icon", "--render-preview") for a in args):
                out.add(pid)
        return out

    @_recorded
    def kill_process_tree_by_names(self, root_names, procs, graceful_close=False, wait_sec=2.0):
        self._drop_procs(root_names)
        return True

    @_recorded
    def stop_chrome_gracefully(self, procs):
        was = any(info["name"] == "chrome.exe" for info in self.procs.values())
        self._drop_procs({"chrome.exe"})
        return {"was_running": was, "had_visible_windows": was}

    @_recorded
    def launch_unelevated(self, app_path, cmd_line, cwd=None, hide_window=False):
        return True

    @_recorded
    def enum_windows_for_pids(self, target_pids, visible_only=True, class_filter=None):
        return []

    @_recorded
    def detect_active_games_detailed(self, procs, cfg):
        return list(self.games), dict(self.game_paths)

    # -- services and scheduled tasks -------------------------------------------------------------------
    @_recorded
    def is_service_running(self, svc_name):
        return svc_name in self.services

    @_recorded
    def stop_service(self, svc_name, wait_sec=8.0):
        self.services.discard(svc_name)
        return True

    @_recorded
    def start_service(self, svc_name):
        self.services.add(svc_name)

    @_recorded
    def is_scheduled_task_running(self, task_name):
        return task_name in self.tasks

    @_recorded
    def stop_scheduled_task_and_exes(self, task_name, exe_names, procs):
        was = task_name in self.tasks or any(info["name"] in exe_names for info in self.procs.values())
        self.tasks.discard(task_name)
        self._drop_procs(exe_names)
        return was

    @_recorded
    def start_scheduled_task(self, task_name):
        self.tasks.add(task_name)

    # -- displays and audio -----------------------------------------------------------------------------
    @_recorded
    def query_active_displays(self):
        return copy.deepcopy(self.displays)

    @_recorded
    def capture_display_config_snapshot(self):
        return {"paths": ["saved-layout"]}

    @_recorded
    def display_layout_matches(self, saved_ccd):
        return self.display_layout_unchanged

    @_recorded
    def set_display_external_only(self):
        return self.display_switch_confirmed

    @_recorded
    def set_display_extend(self, saved_ccd=None):
        return True

    @_recorded
    def validate_display_isolation(self):
        return {"ok": True}

    @_recorded
    def is_apollo_actively_streaming(self, procs, displays):
        return self.apollo_streaming, ("streaming" if self.apollo_streaming else "idle")

    @_recorded
    def inspect_audio_endpoints(self, cfg, max_age_sec=0.0):
        return copy.deepcopy(self.audio)

    @_recorded
    def set_audio_endpoints(self, out_id, in_id):
        return {"out_ok": bool(out_id), "in_ok": bool(in_id)}

    @_recorded
    def restore_audio_endpoints(self, saved_audio):
        return True

    # -- power, VPN, notifications ----------------------------------------------------------------------
    @_recorded
    def get_power_mode(self):
        return self.power

    @_recorded
    def set_power_mode(self, mode):
        self.power = mode

    @_recorded
    def get_current_exit_node(self):
        return self.exit_node

    @_recorded
    def set_exit_node(self, exit_node):
        self.exit_node = exit_node
        return True

    @_recorded
    def notify_vpn_change(self, title, body):
        pass

    @_recorded
    def notify_recovery(self, title, body):
        pass

    # -- config and boot --------------------------------------------------------------------------------
    @_recorded
    def load_config(self):
        return copy.deepcopy(self.config)

    def config_load_report(self):
        return copy.deepcopy(self.config_report)

    def get_boot_epoch(self):
        return self.boot_epoch

    def get_boot_id(self):
        return self.boot_id

    # -- clock and threads ------------------------------------------------------------------------------
    def monotonic(self):
        return self.clock

    def wall_time(self):
        return 1_700_000_000.0 + self.clock

    def sleep(self, seconds):
        self.clock += float(seconds)

    def advance(self, seconds):
        self.clock += float(seconds)

    def spawn(self, target, *args):
        self.calls.append(("spawn", (getattr(target, "__name__", repr(target)),) + args, {}))
        if self.run_spawned:
            target(*args)

    def window_text_length(self, hwnd):
        return 0
