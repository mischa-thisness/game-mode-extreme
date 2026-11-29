# Game Mode Extreme v3 (`m-legion-win`)

Sovereign Windows 11 game-only lockdown daemon, hardware overclocking & Lenovo EC power controller, zero-injection PresentMon ETW FPS/latency Flight Recorder, and native Win11 Fluent/Mica WPF Control Center for **Lenovo Legion Pro 7 16IAX10H** (Core Ultra 9 275HX, 64 GB DDR5-6400, RTX 5090 Laptop 24 GB GDDR7 175 W, ASUS PG32UCDP 4K@240Hz OLED).

## Architecture

| Layer | Location | Role |
|---|---|---|
| **Native WPF Control Center** | `App.xaml`, `UI/`, `Models/`, `Services/` | 7-page Fluent/Mica settings, OC, per-game profiles, live telemetry & Antigravity AI Coach (`GameModeExtreme.exe`) |
| **Elevated Lockdown Daemon** | `daemon/gaming_mode_watcher.py` | Binary `OFF <-> LOCKDOWN` state machine via `\LegionGamingModeWatcher` (InteractiveToken, Named Pipe `\\.\pipe\LegionGamingMode_v2`) |
| **Hardware & ETW Telemetry Engine** | `daemon/gaming_telemetry_hw.py` | Direct `nvml.dll` (`0.017 ms/sample`), `NtQuerySystemInformation` Arrow Lake P/E-core + DPC sampler, Intel `PresentMon-2.3.1` E-core pinned stdout ETW collector (`0x3FC3FC`, `BELOW_NORMAL`), post-session `wevtutil` `nvlddmkm`/TDR/WHEA audit |
| **Lenovo EC & NVAPI Helper** | `daemon/gaming_hw_helper.ps1` | `LENOVO_OTHER_METHOD` WMI triple-fan/power-limit control (full 175 W God Mode unlock) + NVAPI `SetClockBoostTable` flat VF-curve voltage capping |
| **CoreAudio Endpoint Helper** | `daemon/gaming_audio_helper.ps1` | Multi-role Console/Multimedia/Communications switch to Headphone Jack + Sonos Beam restore |
| **CLI** | `daemon/gaming-mode.ps1`, `daemon/gaming-mode.cmd` | `gaming-mode status \| dry-run \| telemetry \| sessions \| toggle \| on \| off \| reload \| ui` |
| **Profile Config Template** | `config/config.example.json` | Global defaults + 17 tailored per-game Steam/Epic profiles |

## Key Hardware & Telemetry Engineering Notes

- **Zero-FPS-Cost, 100% Anti-Cheat Safe Capture:** Uses Intel-signed `PresentMon-2.3.1-x64.exe` via Windows Kernel ETW (no DLL injection), pinned strictly to the 16 Arrow Lake E-Cores (`0x3FC3FC`) at `BELOW_NORMAL_PRIORITY_CLASS`, streaming CSV over stdout (zero disk writes).
- **Captures:** Avg FPS, Displayed FPS (DLSS Frame Gen detection), 1% & 0.1% Lows, P95/P99/P99.9 frame times, stutter/hitch count, animation error, GPU Busy % vs CPU Busy %, Display / Render / Reflex PC / Click-to-Photon latency, `PresentMode` / Independent Flip %, GDDR7 Memory Controller util %, enforced TGP limit, PCIe Gen/Width, Arrow Lake P-core avg/peak vs E-core & DPC %, all 3 Legion cooling fans (`0x04030001/02/04`) + IC temp (`0x05010000`), Wh energy (`FPS/W`), and post-session `nvlddmkm` / Display 4101 / WHEA error counts.
- **RTX 5090 Laptop (`GB203`) Guardrails:**
  - Keep `lock_vram_p0: false` — `nvmlDeviceSetMemoryLockedClocks` triggers a mobile driver 125 W TGP fallback (`-50 W`).
  - Disable Lenovo Legion Toolkit `gpu_oc.json` (`Enabled: false`) and restart LLT so it does not overwrite Game Mode Extreme's NVAPI VF curve.
  - Verified silicon bullseye on this unit: `+435 MHz Core / +1250 MHz GDDR7 @ 850 mV` (`2722 MHz` flat VF cap).
- **Lenovo `83F5` BIOS Guardrails:**
  - `godmode` (`0xFF`) defaults GPU cTGP/DB to `95 W + 15 W`; `gaming_hw_helper.ps1` unlocks full `150 W cTGP + 25 W DB` (`175 W`) + `135 W` cross-power (`0x02040000`) automatically.
  - Full-Speed Fan Boost (`0x04020000=1`) requires `godmode` (`0xFF`); normal quiet gaming uses native `extreme` (`0xE0`).

## Build & Sync

```powershell
# Build single-file WPF app -> publish\GameModeExtreme.exe
dotnet publish -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -o publish

# Sync daemon scripts between repo (daemon\) and live runtime (~/.local/bin)
.\scripts\sync-daemon.ps1 -Direction pull   # live -> repo (before committing)
.\scripts\sync-daemon.ps1 -Direction deploy # repo -> live (and restart daemon)
```
