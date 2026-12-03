# Contributing to Game Mode Extreme

Contributions, bug reports, hardware compatibility improvements, and documentation PRs are welcome!

## Development Prerequisites (Windows 11 x64)

- [.NET 8 SDK](https://dotnet.microsoft.com/en-us/download/dotnet/8.0) (for building `GameModeExtremeWin.csproj`)
- Python 3.12+ (zero third-party `pip` packages at runtime — pure standard library only; CI runs every check on 3.12 and 3.13). pytest and ruff are optional dev-only tools (`[dependency-groups] dev` in `pyproject.toml`)
- PowerShell 5.1+ / PowerShell 7+

## Local Build & Verification Checklist

Before opening a pull request, run all checks below and ensure zero warnings and zero errors:

```powershell
# 1. Build WPF Control Center & native MCP CLI in Release mode (0 warnings, 0 errors)
dotnet build GameModeExtremeWin.csproj -c Release

# 2. Verify Python syntax across daemon and MCP server
python -m py_compile daemon\gaming_mode_watcher.py daemon\gaming_telemetry_hw.py daemon\gaming_auto_classifier.py daemon\gme_agent_server.py daemon\gme_config_patch.py daemon\gme_hw_limits.py daemon\gme_paths.py daemon\gme_pipe.py daemon\gme_safe_io.py daemon\gme_win32.py mcp\game_mode_extreme_mcp.py

# 3. Run isolated 34-check MCP/REST/SSE/security self-test (never touches your real config or GPU)
python mcp\game_mode_extreme_mcp.py --self-test

# 4. Run the unit tests: trusted paths, link-safe file I/O, config patches, and the lockdown engine itself
#    (enter / exit / restore, tick() transitions, reboot recovery, commands) against recorded fakes
python -m unittest discover -s tests
#    The same tests also run under pytest, a dev-only tool that is never needed at runtime:
#    uv run --group dev pytest tests -q
```

### Testing the lockdown engine

`GamingModeEngine` reaches the machine only through an `Effects` object (`daemon/gaming_mode_watcher.py`):
processes, services, scheduled tasks, displays, audio, power mode, the Tailscale exit node, hardware
(`fx.hw`), the clock and background threads. Tests build the engine with
`GamingModeEngine(effects=RecordingEffects(hw))` from `tests/gme_fakes.py`, which models a small machine,
records every call and never falls through to real hardware. When the engine gains a new machine call, add
it to `Effects` and to `RecordingEffects` (`tests/test_engine.py` checks that the two agree), and when
`_enter_lockdown` records a new change flag in the snapshot, give it a restore step (the restore-completeness
test fails until it has one or is listed in `NO_INVERSE` with a reason). Importing the daemon modules must
not create files: user folders are created in `main()`.

## Coding & Safety Standards

1. **Zero External Python Dependencies:** Keep `daemon/*.py` and `mcp/*.py` strictly on the Python stdlib so installation stays instant and self-contained. The floor is Python 3.12 (`MIN_PYTHON` in `daemon/gme_paths.py`): do not use newer syntax or APIs, and raise the floor in one commit across `gme_paths.py`, `scripts/GmeInstall.Common.ps1`, `pyproject.toml`, the CI matrix and the docs (`tests/test_python_floor.py` checks that they agree).
2. **Never Commit Live Config or Secrets:** `config/config.example.json` must keep an empty `agent_remote_token` and `agent_allow_oc: false`; CI asserts this, scans every file for token/key patterns and runs gitleaks on the pushed commits. Use `scripts\sync-daemon.ps1 -ExportConfig` if you need a (scrubbed, git-ignored) copy of your own config next to the repo.
3. **Never Hardcode Personal Data:** Do not commit personal hostnames, LAN/Tailscale IPs, device serial numbers, emails, tokens, or `C:\Users\<name>` paths. Always derive runtime paths from `%USERPROFILE%` / `Path.home()` and externalize user settings to `~/.config/gaming-mode/config.json`.
4. **Preserve Hardware Safety Ceilings:** Keep `gpu_oc_enabled: false`, `custom_power_limits_enabled: false`, `lock_vram_p0: false`, and `agent.agent_allow_oc: false` as defaults in `config/config.example.json` and code defaults.
5. **PowerShell 5.1 Compatibility:** Avoid unescaped non-ASCII punctuation in `.ps1` files without UTF-8 BOM so Windows PowerShell 5.1 parses them cleanly.
6. **Nothing User-Writable Runs Elevated:** The daemon runs as administrator. Resolve helper scripts and Windows tools through `daemon/gme_paths.py` (install directory and absolute System32 paths), never through `PATH`, `%USERPROFILE%` or a bare executable name, and start anything that lives in the user profile with `launch_unelevated`. Write, rename or delete files in the user-owned config/state directories only through `daemon/gme_safe_io.py`, which never follows junctions or symbolic links.
7. **Non-Destructive Testing:** Tests must run inside isolated temporary directories (`GME_CONFIG_DIR`, `GME_STATE_DIR`, `GME_SKIP_PIPE=1`, `GME_SKIP_HARDWARE=1`) without mutating live system state or hardware.

## License

By contributing, you agree that your contributions will be licensed under the [MIT License](LICENSE).
