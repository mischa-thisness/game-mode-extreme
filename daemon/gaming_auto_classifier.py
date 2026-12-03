"""
Game Mode Extreme v3 — 3-Layer Sovereign Game Auto-Classifier

Automatically classifies newly installed or unprofiled games into:
  - Light Multitask (keep Chrome, Antigravity, Hex, dual displays, Beam audio & VPN open + power/telemetry)
  - CPU Sim Boost   (full lockdown + Arrow Lake CPU Cross-Load headroom, stock GPU)
  - Full Extreme    (full lockdown + global RTX 5090 OC / display isolation / headphone mode)

Layers:
  1. Instant Offline Static Disk & Binary Fingerprint (< 5 ms, Day 1):
       Install size + exact binary/engine markers (DLSS/FSR/XeSS/RayTracing/Unreal/AntiCheat/DirectStorage
       vs LÖVE2D/Godot/GameMaker/RPGMaker/Ren'Py/lightweight Unity).
  2. Background Steam Store Metadata Cache (async, never blocks launch):
       Minimum GPU/RAM requirement + genres/categories cached in ~/.local/state/gaming-mode/steam_meta_cache.json.
  3. Closed-Loop Telemetry Self-Correction (ground truth on session exit):
       Uses actual recorded NVML GPU power/util/VRAM + Arrow Lake P-core load to auto-promote/verify
       auto-classified profiles for the next launch + sends a non-intrusive Windows 11 Toast.

Hard Ownership Rule:
  Profiles created or edited manually by the user have `auto_classified: false` (default) and are
  NEVER modified by any auto-classification layer.
"""

import base64
from datetime import datetime
import html
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import urllib.request

import gme_paths
import gme_safe_io as safe_io

USERPROFILE = Path(os.environ.get("USERPROFILE") or str(Path.home()))
STATE_DIR = USERPROFILE / ".local" / "state" / "gaming-mode"
STEAM_META_CACHE_FILE = STATE_DIR / "steam_meta_cache.json"
FINGERPRINT_CACHE_FILE = STATE_DIR / "fingerprint_cache.json"
FINGERPRINT_CACHE_VERSION = 1
FINGERPRINT_CACHE_MAX_ENTRIES = 2000
CREATE_NO_WINDOW = 0x08000000

DEFAULT_AUTO_CLASSIFY_CONFIG = {
    "enabled": True,
    "fetch_steam_metadata": True,
    "telemetry_auto_promote": True,
    "notify_on_change": True,
    "light_max_gb": 4.0,
    "heavy_min_gb": 10.0,
    "telemetry_min_active_sec": 45.0,
    "telemetry_heavy_gpu_w": 95.0,
    "telemetry_heavy_gpu_util": 70.0,
    "telemetry_heavy_vram_gb": 6.0,
    "telemetry_cpu_sim_pcore_peak": 85.0,
    "telemetry_light_max_gpu_w": 50.0,
    "telemetry_light_max_gpu_util": 40.0,
    "telemetry_light_max_vram_gb": 4.0,
}

SKIP_SCAN_DIRS = {
    "doc", "docs", "documentation", "manual", "manuals", "soundtrack", "ost",
    "artbook", "art", "localization", "locale", "locales", "movies", "videos",
    "saves", "savegames", "logs", "crashdumps", "__pycache__", ".git",
    "_commonredist", "redist", "directx", "vcredist",
}

HARD_HEAVY_MARKERS = {"DLSS", "FSR", "XeSS", "RayTracing", "Unreal", "AntiCheat"}

LIGHT_GENRE_KEYWORDS = {
    "casual", "card", "deckbuilder", "board", "puzzle", "turn-based",
    "visual novel", "point & click", "tabletop", "word", "trivia",
}

HEAVY_GENRE_KEYWORDS = {
    "fps", "first-person shooter", "competitive", "vr", "ray tracing",
    "benchmark", "racing", "open world", "action rpg",
}

_meta_lock = threading.RLock()
_meta_cache = None

_fp_lock = threading.RLock()
_fp_cache = None
_fp_dirty = False


def get_auto_cfg(cfg: dict) -> dict:
    out = dict(DEFAULT_AUTO_CLASSIFY_CONFIG)
    raw = (cfg or {}).get("auto_classify")
    if isinstance(raw, dict):
        out.update(raw)
    return out


# ---------------------------------------------------------------------------
# Layer 1: Instant Offline Static Disk & Binary Fingerprint (< 5 ms)
# ---------------------------------------------------------------------------

def _norm_install_path(install_path: str) -> str:
    return os.path.normcase(os.path.normpath(str(install_path))).rstrip("\\/")


def _load_fingerprint_cache() -> dict:
    global _fp_cache
    with _fp_lock:
        if _fp_cache is not None:
            return _fp_cache
        entries = {}
        try:
            if FINGERPRINT_CACHE_FILE.exists():
                raw = json.loads(FINGERPRINT_CACHE_FILE.read_text(encoding="utf-8-sig"))
                if (
                    isinstance(raw, dict)
                    and raw.get("version") == FINGERPRINT_CACHE_VERSION
                    and isinstance(raw.get("entries"), dict)
                ):
                    entries = {k: v for k, v in raw["entries"].items() if isinstance(v, dict)}
        except Exception:
            entries = {}
        _fp_cache = entries
        return _fp_cache


def flush_fingerprint_cache() -> None:
    """Writes the fingerprint cache to disk if it changed since the last write (atomic replace)."""
    global _fp_dirty
    with _fp_lock:
        if not _fp_dirty or _fp_cache is None:
            return
        entries = _fp_cache
        if len(entries) > FINGERPRINT_CACHE_MAX_ENTRIES:
            keep = sorted(entries.items(), key=lambda kv: float(kv[1].get("ts", 0.0) or 0.0), reverse=True)
            entries = dict(keep[:FINGERPRINT_CACHE_MAX_ENTRIES])
            _fp_cache.clear()
            _fp_cache.update(entries)
        try:
            safe_io.ensure_dir(STATE_DIR)
            safe_io.write_text_atomic(
                FINGERPRINT_CACHE_FILE,
                json.dumps({"version": FINGERPRINT_CACHE_VERSION, "entries": entries}, indent=1, ensure_ascii=False),
            )
            _fp_dirty = False
        except Exception:
            pass


def clear_caches() -> list:
    """Forgets the Steam Store metadata and disk fingerprint caches (memory and file); returns the files removed.

    Both rebuild on demand: fingerprints on the next classification, Steam data on the next background fetch.
    """
    global _meta_cache, _fp_cache, _fp_dirty
    removed = []
    with _meta_lock:
        _meta_cache = {}
        try:
            if safe_io.unlink(STEAM_META_CACHE_FILE):
                removed.append(STEAM_META_CACHE_FILE.name)
        except Exception:
            pass
    with _fp_lock:
        _fp_cache = {}
        _fp_dirty = False
        try:
            if safe_io.unlink(FINGERPRINT_CACHE_FILE):
                removed.append(FINGERPRINT_CACHE_FILE.name)
        except Exception:
            pass
    return removed


def _fingerprint_signature(install_path: str, size_bytes: int, build_id: str, heavy_min_gb: float):
    """
    What must be unchanged for a cached fingerprint to stay valid: the Steam SizeOnDisk / build id
    (both change on every Steam update) and the install folder's own modification time (changes when
    top-level files or folders are added, removed or renamed, which covers most non-Steam updates).
    Returns None when the folder cannot be stat'ed, so nothing is cached for it.
    """
    try:
        mtime_ns = os.stat(install_path).st_mtime_ns
    except OSError:
        return None
    return {
        "size_bytes": int(size_bytes or 0),
        "build_id": str(build_id or ""),
        "dir_mtime_ns": int(mtime_ns),
        "heavy_min_gb": float(heavy_min_gb),
    }


def fingerprint_game_on_disk(
    install_path: str = "",
    size_bytes: int = 0,
    heavy_min_gb: float = 10.0,
    build_id: str = "",
    use_cache: bool = True,
    persist: bool = True,
) -> dict:
    """
    Read-only disk & binary fingerprint, memoized persistently in fingerprint_cache.json keyed by the
    install path and validated against (SizeOnDisk, Steam build id, install folder mtime), so an
    unchanged game costs one stat() instead of a directory walk. `persist=False` defers the disk
    write to a later flush_fingerprint_cache() (used by batch scans).
    """
    if not (use_cache and install_path and os.path.isdir(install_path)):
        return _fingerprint_walk(install_path, size_bytes, heavy_min_gb)

    global _fp_dirty
    key = _norm_install_path(install_path)
    sig = _fingerprint_signature(install_path, size_bytes, build_id, heavy_min_gb)
    if sig is not None:
        with _fp_lock:
            entry = _load_fingerprint_cache().get(key)
            if isinstance(entry, dict) and entry.get("sig") == sig and isinstance(entry.get("fp"), dict):
                return _copy_fingerprint(entry["fp"])

    fp = _fingerprint_walk(install_path, size_bytes, heavy_min_gb)
    if sig is not None:
        with _fp_lock:
            _load_fingerprint_cache()[key] = {"sig": sig, "fp": _copy_fingerprint(fp), "ts": time.time()}
            _fp_dirty = True
        if persist:
            flush_fingerprint_cache()
    return fp


def _copy_fingerprint(fp: dict) -> dict:
    return {
        "size_gb": float(fp.get("size_gb", 0.0) or 0.0),
        "heavy_markers": list(fp.get("heavy_markers") or []),
        "light_engines": list(fp.get("light_engines") or []),
        "has_directstorage": bool(fp.get("has_directstorage", False)),
    }


def _fingerprint_walk(install_path: str = "", size_bytes: int = 0, heavy_min_gb: float = 10.0) -> dict:
    """
    Fast, read-only local disk & binary fingerprint.
    Uses Steam SizeOnDisk when provided (0 disk stat overhead for size) and walks up to depth 5
    to detect upscaler/RT/Unreal/AntiCheat/DirectStorage DLLs and lightweight 2D engines.
    """
    heavy_markers = set()
    light_engines = set()
    has_directstorage = False
    computed_bytes = int(size_bytes or 0)
    need_size_walk = computed_bytes <= 0
    size_cap_bytes = int((heavy_min_gb + 1.0) * (1024 ** 3))

    if install_path and os.path.isdir(install_path):
        root_p = Path(install_path)
        files_seen = 0
        try:
            for cur_root, dirs, files in os.walk(root_p):
                rel_parts = Path(cur_root).relative_to(root_p).parts
                depth = len(rel_parts)
                # Prune noisy asset/doc folders and deep subtrees
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_SCAN_DIRS]
                if depth >= 5:
                    dirs[:] = []

                for f in files:
                    files_seen += 1
                    fl = f.lower()

                    if need_size_walk and files_seen <= 4000 and computed_bytes < size_cap_bytes:
                        try:
                            computed_bytes += os.path.getsize(os.path.join(cur_root, f))
                        except OSError:
                            pass

                    # Hard Heavy Markers (exact filenames / prefixes — zero substring false positives)
                    if fl.endswith(".dll"):
                        if fl.startswith(("nvngx_dlss", "sl.dlss")):
                            if fl in ("nvngx_dlssd.dll", "sl.dlss_g.dll"):
                                heavy_markers.add("RayTracing")
                            heavy_markers.add("DLSS")
                        elif fl.startswith(("amd_fidelityfx", "ffx_fsr")) or "fidelityfx_dx12" in fl:
                            heavy_markers.add("FSR")
                        elif fl.startswith("libxess"):
                            heavy_markers.add("XeSS")
                        elif fl in ("sl.reflex.dll", "nvrtum64.dll"):
                            heavy_markers.add("RayTracing")
                        elif fl in ("dstorage.dll", "dstoragecore.dll"):
                            has_directstorage = True
                        elif fl in ("easyanticheat_x64.dll", "easyanticheat_x86.dll", "battleye.dll"):
                            heavy_markers.add("AntiCheat")
                        elif fl == "love.dll":
                            light_engines.add("LOVE2D")
                        elif fl == "unityplayer.dll":
                            light_engines.add("Unity")
                        elif fl in ("nw.dll", "rgss301.dll", "rgss202e.dll", "rgss104e.dll"):
                            light_engines.add("RPGMaker")
                        elif fl in ("fna.dll", "monogame.framework.dll"):
                            light_engines.add("FNA/MonoGame")
                        elif fl == "jvm.dll" or fl.startswith("lwjgl"):
                            light_engines.add("Java/LWJGL")
                    elif fl.endswith(".exe"):
                        if fl.endswith("-win64-shipping.exe") or fl in ("ue4prereqsetup_x64.exe", "ueprereqsetup_x64.exe"):
                            heavy_markers.add("Unreal")
                        elif fl in (
                            "easyanticheat.exe", "easyanticheat_eos.exe", "easyanticheat_setup.exe",
                            "easyanticheat_eos_setup.exe", "beservice.exe", "vgc.exe", "vgtray.exe",
                        ) or fl.startswith("easyanticheat"):
                            heavy_markers.add("AntiCheat")
                    else:
                        if fl.endswith(".pck") and depth <= 1:
                            light_engines.add("Godot")
                        elif fl == "data.win" and depth <= 1:
                            light_engines.add("GameMaker")
                        elif fl.endswith(".rpa") and depth <= 2:
                            light_engines.add("RenPy")

                if files_seen >= 6000:
                    break
        except Exception:
            pass

    size_gb = round(computed_bytes / (1024 ** 3), 2) if computed_bytes > 0 else 0.0
    return {
        "size_gb": size_gb,
        "heavy_markers": sorted(heavy_markers),
        "light_engines": sorted(light_engines),
        "has_directstorage": has_directstorage,
    }


# ---------------------------------------------------------------------------
# Layer 2: Cached Background Steam Store Metadata Enricher
# ---------------------------------------------------------------------------

def _load_steam_meta_cache() -> dict:
    global _meta_cache
    with _meta_lock:
        if _meta_cache is not None:
            return _meta_cache
        if STEAM_META_CACHE_FILE.exists():
            try:
                raw = json.loads(STEAM_META_CACHE_FILE.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    _meta_cache = raw
                    return _meta_cache
            except Exception:
                pass
        _meta_cache = {}
        return _meta_cache


def _save_steam_meta_cache(cache: dict):
    with _meta_lock:
        try:
            safe_io.ensure_dir(STATE_DIR)
            safe_io.write_text_atomic(STEAM_META_CACHE_FILE, json.dumps(cache, indent=2, ensure_ascii=False))
        except Exception:
            pass


def get_cached_steam_meta(appid: int):
    if not appid or int(appid) <= 0:
        return None
    cache = _load_steam_meta_cache()
    entry = cache.get(str(int(appid)))
    if not isinstance(entry, dict) or not entry.get("ok"):
        return None
    return entry


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.IGNORECASE)
    txt = re.sub(r"</li>", "\n", txt, flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    return re.sub(r"[ \t]+", " ", txt).strip()


def _parse_pc_requirements(min_html: str) -> dict:
    plain = _strip_html(min_html)
    min_ram_gb = 0.0
    min_gpu_raw = ""

    m_ram = re.search(r"(?:Memory|RAM)\s*:?\s*(\d+(?:\.\d+)?)\s*(GB|MB)", plain, flags=re.IGNORECASE)
    if m_ram:
        val = float(m_ram.group(1))
        unit = m_ram.group(2).upper()
        min_ram_gb = round(val / 1024.0, 2) if unit == "MB" else val

    m_gpu = re.search(r"(?:Graphics|Video Card|GPU)\s*:?\s*([^\n\r]+)", plain, flags=re.IGNORECASE)
    if m_gpu:
        min_gpu_raw = m_gpu.group(1).strip()[:140]

    gl = min_gpu_raw.lower()
    tier = "unknown"
    if gl:
        if (
            re.search(r"\brtx\s*[2345]\d{3}\b", gl)
            or re.search(r"\brx\s*[6789]\d{3}\b", gl)
            or re.search(r"\bgtx\s*(?:10[78]0|16[6]0|980\s*ti)\b", gl)
            or re.search(r"\barc\s*a7\d0\b", gl)
            or re.search(r"\b(?:8|10|12|16)\s*gb\b", gl)
            or min_ram_gb >= 16.0
        ):
            tier = "high"
        elif (
            re.search(r"\bgtx\s*(?:9[678]0|10[56]0|1650)\b", gl)
            or re.search(r"\brx\s*(?:470|480|570|580|5500|5600|5700)\b", gl)
            or re.search(r"\b(?:4|6)\s*gb\b", gl)
            or min_ram_gb >= 12.0
        ):
            tier = "mid"
        elif (
            re.search(r"\b(?:gtx|rtx|radeon\s*(?:rx|hd|r9|r7)|geforce\s*gtx|arc\s*a)\b", gl)
        ):
            tier = "low"
        elif (
            any(k in gl for k in (
                "intel hd", "intel uhd", "intel iris", "integrated", "opengl",
                "shader model", "directx 9", "dx9", "dx10", "any gpu", "512 mb", "256 mb",
                "1 gb", "1gb", "2 gb", "2gb", "geforce 8", "geforce 9", "gt 4", "gt 5", "gt 6", "gt 7",
            ))
            or (0 < min_ram_gb <= 4.0)
        ):
            tier = "integrated"
        else:
            tier = "low"
    elif min_ram_gb >= 16.0:
        tier = "high"
    elif 0 < min_ram_gb <= 4.0:
        tier = "integrated"

    return {
        "min_ram_gb": min_ram_gb,
        "min_gpu_tier": tier,
        "min_gpu_raw": min_gpu_raw,
    }


def fetch_steam_app_metadata(appid: int, force: bool = False, timeout: float = 5.0):
    """
    Fetches public Steam Store appdetails once and caches compact hardware/genre metadata locally.
    Safe to run in background threads; never raises.
    """
    if not appid or int(appid) <= 0:
        return None
    key = str(int(appid))
    cache = _load_steam_meta_cache()
    now_ts = time.time()

    if not force and key in cache and isinstance(cache[key], dict):
        prev = cache[key]
        age = now_ts - float(prev.get("fetched_epoch", 0.0) or 0.0)
        # 30-day TTL on successful hits, 6-hour retry backoff on failed fetches
        if prev.get("ok") and age < 30 * 86400:
            return prev
        if (not prev.get("ok")) and age < 6 * 3600:
            return None

    url = f"https://store.steampowered.com/api/appdetails?appids={int(appid)}&l=english"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "GameModeExtreme/3.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        node = payload.get(key) or {}
        if not node.get("success") or not isinstance(node.get("data"), dict):
            with _meta_lock:
                cache[key] = {"ok": False, "fetched_epoch": now_ts, "fetched_at": datetime.now().isoformat()}
                _save_steam_meta_cache(cache)
            return None

        data = node["data"]
        genres = [g.get("description", "") for g in (data.get("genres") or []) if isinstance(g, dict) and g.get("description")]
        cats = [c.get("description", "") for c in (data.get("categories") or []) if isinstance(c, dict) and c.get("description")]
        pc_req = data.get("pc_requirements")
        min_html = pc_req.get("minimum", "") if isinstance(pc_req, dict) else ""
        parsed = _parse_pc_requirements(min_html)

        entry = {
            "ok": True,
            "appid": int(appid),
            "name": data.get("name", ""),
            "type": data.get("type", ""),
            "genres": genres,
            "categories": cats,
            "min_ram_gb": parsed["min_ram_gb"],
            "min_gpu_tier": parsed["min_gpu_tier"],
            "min_gpu_raw": parsed["min_gpu_raw"],
            "fetched_epoch": now_ts,
            "fetched_at": datetime.now().isoformat(),
        }
        with _meta_lock:
            cache[key] = entry
            _save_steam_meta_cache(cache)
        return entry
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Profile Builders & Layer 1 + Layer 2 Combined Classifier
# ---------------------------------------------------------------------------

def build_auto_profile(name: str, archetype: str, reason: str, layer: int, label: str = "") -> dict:
    """
    Constructs a clean PerGameProfile dict marked `auto_classified: True`.
    """
    if archetype == "light_multitask":
        return {
            "enabled": True,
            "name": name,
            "label": label or "Auto: Light Multitask (Keep Desktop + Telemetry)",
            "multitask_mode": True,
            "skip_lockdown": False,
            "auto_classified": True,
            "auto_layer": int(layer),
            "auto_reason": reason,
            "actions": {
                "power_mode": "balance",
                "disable_internal_display": False,
                "switch_audio_to_headphones": False,
                "stop_beam": False,
                "stop_chrome": False,
                "stop_antigravity": False,
            },
            "tuning": {
                "custom_power_limits_enabled": False,
                "fan_full_speed": False,
                "gpu_oc_enabled": False,
                "gpu_core_offset_mhz": 0,
                "gpu_mem_offset_mhz": 0,
                "lock_vram_p0": False,
                "lock_win_key": False,
                "lock_touchpad": False,
            },
        }

    if archetype == "cpu_sim":
        return {
            "enabled": True,
            "name": name,
            "label": label or "Auto: CPU Sim Boost (Telemetry)",
            "multitask_mode": False,
            "skip_lockdown": False,
            "auto_classified": True,
            "auto_layer": int(layer),
            "auto_reason": reason,
            "actions": {
                "power_mode": "extreme",
                "disable_internal_display": True,
                "switch_audio_to_headphones": True,
                "stop_beam": True,
            },
            "tuning": {
                "custom_power_limits_enabled": False,
                "cpu_pl2_watts": 195,
                "cpu_pl1_watts": 145,
                "cpu_cross_load_watts": 95,
                "cpu_temp_limit_c": 100,
                "fan_full_speed": False,
                "gpu_oc_enabled": False,
                "gpu_core_offset_mhz": 0,
                "gpu_mem_offset_mhz": 0,
                "lock_vram_p0": False,
            },
        }

    # full_lockdown: inherits global OC/app lockdown settings cleanly
    return {
        "enabled": True,
        "name": name,
        "label": label or "Auto: Full Extreme Lockdown",
        "multitask_mode": False,
        "skip_lockdown": False,
        "auto_classified": True,
        "auto_layer": int(layer),
        "auto_reason": reason,
        "actions": {
            "power_mode": "extreme",
            "disable_internal_display": True,
            "switch_audio_to_headphones": True,
            "stop_beam": True,
        },
        "tuning": {},
    }


def classify_game(game_info: dict, cfg: dict, steam_meta: dict = None, persist_fingerprint: bool = True) -> dict:
    """
    Combines Layer 1 (offline static disk/binary fingerprint) + optional Layer 2 (cached Steam Store metadata)
    to classify an unprofiled or auto-classified game.
    """
    ac = get_auto_cfg(cfg)
    light_max_gb = float(ac.get("light_max_gb", 4.0))
    heavy_min_gb = float(ac.get("heavy_min_gb", 10.0))

    name = game_info.get("name") or game_info.get("key") or "Unknown Game"
    install_path = game_info.get("install_path") or ""
    size_bytes = int(game_info.get("size_bytes") or 0)
    appid = int(game_info.get("appid") or 0)
    build_id = str(game_info.get("build_id") or "")

    if steam_meta is None and appid > 0:
        steam_meta = get_cached_steam_meta(appid)

    fp = fingerprint_game_on_disk(
        install_path=install_path,
        size_bytes=size_bytes,
        heavy_min_gb=heavy_min_gb,
        build_id=build_id,
        persist=persist_fingerprint,
    )
    size_gb = fp["size_gb"]
    heavy_markers = fp["heavy_markers"]
    light_engines = fp["light_engines"]
    has_ds = fp["has_directstorage"]

    gpu_tier = (steam_meta or {}).get("min_gpu_tier", "unknown")
    min_ram = float((steam_meta or {}).get("min_ram_gb", 0.0) or 0.0)
    genres = [g.lower() for g in ((steam_meta or {}).get("genres") or [])]
    cats = [c.lower() for c in ((steam_meta or {}).get("categories") or [])]
    all_tags = genres + cats

    has_light_tag = any(any(k in t for k in LIGHT_GENRE_KEYWORDS) for t in all_tags)
    has_heavy_tag = any(any(k in t for k in HEAVY_GENRE_KEYWORDS) for t in all_tags)
    has_meta = bool(steam_meta and steam_meta.get("ok"))

    # Rule 1: Hard Heavy binary markers or >= 10 GB install
    if size_gb >= heavy_min_gb or any(m in HARD_HEAVY_MARKERS for m in heavy_markers):
        bits = []
        if size_gb > 0:
            bits.append(f"{size_gb:.1f} GB")
        if heavy_markers:
            bits.append("/".join(heavy_markers))
        if has_meta and gpu_tier in ("high", "mid"):
            bits.append(f"Steam min GPU: {gpu_tier}")
        reason = "Static: " + " · ".join(bits) if bits else "Static: heavy engine markers"
        layer = 2 if (has_meta and gpu_tier in ("high", "mid")) else 1
        prof = build_auto_profile(name, "full_lockdown", reason, layer)
        return {
            "archetype": "full_lockdown",
            "multitask_mode": False,
            "layer": layer,
            "confidence": "high",
            "reason": reason,
            "profile": prof,
            "signals": {"fingerprint": fp, "steam_meta": steam_meta},
        }

    # Rule 2: DirectStorage 3D streaming >= 1.5 GB (e.g. modern 3D Unity builders)
    if has_ds and size_gb >= 1.5:
        reason = f"Static: {size_gb:.2f} GB · DirectStorage 3D"
        prof = build_auto_profile(name, "full_lockdown", reason, 1)
        return {
            "archetype": "full_lockdown",
            "multitask_mode": False,
            "layer": 1,
            "confidence": "high",
            "reason": reason,
            "profile": prof,
            "signals": {"fingerprint": fp, "steam_meta": steam_meta},
        }

    # Rule 3: Small install (<= 4 GB) with zero heavy markers
    if 0.0 < size_gb <= light_max_gb:
        if has_meta and gpu_tier == "high":
            reason = f"Steam+Static: {size_gb:.2f} GB but requires high-tier GPU ({min_ram:.0f}GB RAM)"
            prof = build_auto_profile(name, "full_lockdown", reason, 2)
            return {
                "archetype": "full_lockdown",
                "multitask_mode": False,
                "layer": 2,
                "confidence": "medium",
                "reason": reason,
                "profile": prof,
                "signals": {"fingerprint": fp, "steam_meta": steam_meta},
            }
        bits = [f"{size_gb:.2f} GB"]
        if light_engines:
            bits.append("/".join(light_engines))
        if has_meta and gpu_tier == "integrated":
            bits.append("Integrated GPU min")
        elif has_meta and genres:
            bits.append("/".join((steam_meta.get("genres") or [])[:2]))
        layer = 2 if has_meta else 1
        prefix = "Steam+Static: " if has_meta else "Static: "
        reason = prefix + " · ".join(bits)
        prof = build_auto_profile(name, "light_multitask", reason, layer)
        return {
            "archetype": "light_multitask",
            "multitask_mode": True,
            "layer": layer,
            "confidence": "high",
            "reason": reason,
            "profile": prof,
            "signals": {"fingerprint": fp, "steam_meta": steam_meta},
        }

    # Rule 4: Borderline size (4 GB < size < 10 GB) and no hard heavy markers -> use Layer 2 Steam metadata, else safe-first Light Multitask
    if size_gb > light_max_gb:
        if has_meta and (gpu_tier in ("high", "mid") or has_heavy_tag):
            bits = [f"{size_gb:.1f} GB"]
            if gpu_tier in ("high", "mid"):
                bits.append(f"Steam min GPU: {gpu_tier}")
            if has_heavy_tag and genres:
                bits.append("/".join((steam_meta.get("genres") or [])[:2]))
            reason = "Steam+Static: " + " · ".join(bits)
            prof = build_auto_profile(name, "full_lockdown", reason, 2)
            return {
                "archetype": "full_lockdown",
                "multitask_mode": False,
                "layer": 2,
                "confidence": "medium",
                "reason": reason,
                "profile": prof,
                "signals": {"fingerprint": fp, "steam_meta": steam_meta},
            }
        if has_meta and (gpu_tier == "integrated" or has_light_tag):
            reason = f"Steam+Static: {size_gb:.1f} GB · lightweight genre/GPU req"
            prof = build_auto_profile(name, "light_multitask", reason, 2)
            return {
                "archetype": "light_multitask",
                "multitask_mode": True,
                "layer": 2,
                "confidence": "medium",
                "reason": reason,
                "profile": prof,
                "signals": {"fingerprint": fp, "steam_meta": steam_meta},
            }
        reason = f"Borderline ({size_gb:.1f} GB) · Safe-First Light Multitask (telemetry will verify)"
        prof = build_auto_profile(name, "light_multitask", reason, 1, label="Auto: Light Multitask (Pending Telemetry)")
        return {
            "archetype": "light_multitask",
            "multitask_mode": True,
            "layer": 1,
            "confidence": "safe_default",
            "reason": reason,
            "profile": prof,
            "signals": {"fingerprint": fp, "steam_meta": steam_meta},
        }

    # Rule 5: Unknown install size (e.g., standalone exe outside Steam/Epic) -> Safe-First Light Multitask
    eng = "/".join(light_engines) if light_engines else "Unknown size"
    reason = f"Safe-First Light Multitask ({eng} · telemetry will verify)"
    prof = build_auto_profile(name, "light_multitask", reason, 1, label="Auto: Light Multitask (Pending Telemetry)")
    return {
        "archetype": "light_multitask",
        "multitask_mode": True,
        "layer": 1,
        "confidence": "safe_default",
        "reason": reason,
        "profile": prof,
        "signals": {"fingerprint": fp, "steam_meta": steam_meta},
    }


# ---------------------------------------------------------------------------
# Layer 3: Closed-Loop Post-Session Telemetry Self-Correction
# ---------------------------------------------------------------------------

def evaluate_session_telemetry(report: dict, current_profile: dict, cfg: dict):
    """
    Evaluates a completed session telemetry report to promote, demote, or confirm
    an auto-classified game profile for future launches.

    Hard rule: NEVER touches profiles that were created/edited manually (`auto_classified != True`).
    Returns None if no update applies, or a dict with `changed`, `profile`, and optional Toast text.
    """
    ac = get_auto_cfg(cfg)
    if not ac.get("enabled", True) or not ac.get("telemetry_auto_promote", True):
        return None
    if not isinstance(report, dict):
        return None

    profile_key = report.get("profile_key") or ""
    game_name = report.get("game_name") or profile_key
    if not profile_key or game_name == "Manual Lockdown":
        return None

    # Ownership guard: if an existing profile is manual (auto_classified is False or absent), NEVER overwrite it!
    if isinstance(current_profile, dict) and not current_profile.get("auto_classified", False):
        return None

    s = report.get("summary") or {}
    dur = float(s.get("duration_sec", 0.0) or 0.0)
    min_sec = float(ac.get("telemetry_min_active_sec", 45.0))
    if dur < min_sec:
        return None

    pwr = float(s.get("active_gpu_power_w", 0.0) or s.get("avg_gpu_power_w", 0.0) or 0.0)
    util = float(s.get("active_gpu_util_pct", 0.0) or s.get("avg_gpu_util_pct", 0.0) or 0.0)
    vram = float(s.get("peak_vram_gb", 0.0) or 0.0)
    p_pk = float(s.get("max_p_core_pct", 0.0) or 0.0)
    p_avg = float(s.get("avg_p_core_pct", 0.0) or 0.0)

    heavy_w = float(ac.get("telemetry_heavy_gpu_w", 95.0))
    heavy_u = float(ac.get("telemetry_heavy_gpu_util", 70.0))
    heavy_v = float(ac.get("telemetry_heavy_vram_gb", 6.0))
    cpu_sim_p = float(ac.get("telemetry_cpu_sim_pcore_peak", 85.0))
    light_w = float(ac.get("telemetry_light_max_gpu_w", 50.0))
    light_u = float(ac.get("telemetry_light_max_gpu_util", 40.0))
    light_v = float(ac.get("telemetry_light_max_vram_gb", 4.0))

    new_arch = None
    reason = ""
    label = ""

    if pwr >= heavy_w or util >= heavy_u or vram >= heavy_v:
        new_arch = "full_lockdown"
        label = "Auto: Full Extreme (Telemetry)"
        reason = f"Telemetry: {pwr:.0f}W GPU · {util:.0f}% util · {vram:.1f} GB VRAM"
    elif util < 60.0 and p_pk >= cpu_sim_p and p_avg >= 35.0:
        new_arch = "cpu_sim"
        label = "Auto: CPU Sim Boost (Telemetry)"
        reason = f"Telemetry: P-Core peak {p_pk:.0f}% (avg {p_avg:.0f}%) · GPU {pwr:.0f}W"
    elif pwr < light_w and util < light_u and vram < light_v and p_pk < 75.0:
        new_arch = "light_multitask"
        label = "Auto: Light Multitask (Telemetry Verified)"
        reason = f"Telemetry: {pwr:.0f}W GPU · {util:.0f}% util · {vram:.1f} GB VRAM"
    else:
        return None  # Gray zone — avoid thrashing

    cur_mt = bool(current_profile.get("multitask_mode", False)) if isinstance(current_profile, dict) else False
    cur_lbl = (current_profile.get("label", "") if isinstance(current_profile, dict) else "").lower()
    if not isinstance(current_profile, dict):
        old_arch = "none"
    elif cur_mt:
        old_arch = "light_multitask"
    elif "cpu sim" in cur_lbl or "cpu cross" in cur_lbl:
        old_arch = "cpu_sim"
    else:
        old_arch = "full_lockdown"

    new_prof = build_auto_profile(game_name, new_arch, reason, layer=3, label=label)

    if old_arch == new_arch:
        # Silently upgrade provenance to Layer 3 verified if not already Layer 3
        if isinstance(current_profile, dict) and int(current_profile.get("auto_layer", 0) or 0) >= 3:
            return None
        return {
            "changed": False,
            "confirmed": True,
            "old_archetype": old_arch,
            "new_archetype": new_arch,
            "profile_key": profile_key,
            "game_name": game_name,
            "profile": new_prof,
            "reason": reason,
        }

    friendly = {
        "full_lockdown": "Full Extreme Lockdown",
        "cpu_sim": "CPU Sim Boost (Full Lockdown)",
        "light_multitask": "Light Multitask (Keep Desktop)",
    }
    toast_title = f"Game Mode Extreme: {game_name}"
    toast_body = (
        f"Next launch auto-updated to {friendly[new_arch]} ({reason}). "
        f"Override anytime in Per-Game Profiles."
    )
    return {
        "changed": True,
        "confirmed": False,
        "old_archetype": old_arch,
        "new_archetype": new_arch,
        "profile_key": profile_key,
        "game_name": game_name,
        "profile": new_prof,
        "reason": reason,
        "toast_title": toast_title,
        "toast_body": toast_body,
    }


# ---------------------------------------------------------------------------
# Non-Intrusive Windows 11 Toast Notification (Zero Focus Hijack)
# ---------------------------------------------------------------------------

def send_windows_toast(title: str, body: str, launch_unelevated_fn=None) -> bool:
    """
    Sends a native Windows 11 Toast notification without stealing window focus.
    When called from an elevated daemon, uses launch_unelevated_fn (explorer.exe token)
    so WinRT ToastNotificationManager delivers cleanly into the user's desktop session.
    """
    safe_title = html.escape(str(title or "Game Mode Extreme"))
    safe_body = html.escape(str(body or ""))
    xml = (
        "<toast>"
        "<visual><binding template='ToastGeneric'>"
        f"<text>{safe_title}</text>"
        f"<text>{safe_body}</text>"
        "</binding></visual>"
        "</toast>"
    )
    xml_b64 = base64.b64encode(xml.encode("utf-8")).decode("ascii")
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
        f"$xmlStr = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{xml_b64}'))\n"
        "$doc = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        "$doc.LoadXml($xmlStr)\n"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)\n"
        "$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'\n"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)\n"
    )
    enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    ps_exe = gme_paths.POWERSHELL_EXE
    cmd_line = f'"{ps_exe}" -NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand {enc}'

    if launch_unelevated_fn is not None:
        try:
            if launch_unelevated_fn(ps_exe, cmd_line, hide_window=True):
                return True
        except Exception:
            pass

    try:
        subprocess.Popen(
            [ps_exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", enc],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            # Elevated fallback: pinned PSModulePath / PATH, no per-user .NET or PowerShell overrides.
            env=gme_paths.powershell_child_env(),
        )
        return True
    except Exception:
        return False
