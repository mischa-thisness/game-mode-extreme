"""
Game Mode Extreme -- field-level updates of config.json.

Several writers share config.json: the daemon (Day-1 auto profiles, Layer 3 promotions, background
scans), the embedded and standalone agent server, the WPF Control Center, the native CLI fallback
and the user's own editor. Rewriting the whole file from an in-memory copy silently reverts whatever
another writer saved since that copy was loaded.

Every writer therefore describes *what it changed* as a list of operations and applies them to the
file as it is on disk right now:

    ("set", ("profiles", "steam:123"), {...})   replace the value at that path (creates parents)
    ("setdefault", ("profiles", "k"), {...})    only add the value when nothing is there yet
    ("del", ("profiles", "steam:123"), None)    remove the key if present

`diff(before, after)` turns "the config as I loaded it" and "the config after my edits" into such a
list, so callers can keep mutating plain dicts. `patch_file` re-reads the file, applies the
operations, re-checks that nobody replaced the file in the meantime (retrying if so) and writes it
atomically through gme_safe_io. A file that cannot be parsed is never overwritten.

The C# twin lives in Models/ConfigPatch.cs and follows the same rules.
"""
from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import gme_safe_io as safe_io

__all__ = [
    "ConfigUnreadableError",
    "diff",
    "apply",
    "read_document",
    "patch_file",
]

Op = Tuple[str, Tuple[str, ...], Any]

_OP_KINDS = ("set", "setdefault", "del")
_RETRIES = 5
# Serialises writers inside one process (watcher engine, agent server threads).
_lock = threading.RLock()


class ConfigUnreadableError(ValueError):
    """config.json exists but is not a JSON object; it is left untouched instead of being overwritten."""


def _canonical(value: Any) -> str:
    # Distinguishes True / 1 / 1.0 and compares lists and nested values structurally.
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def diff(before: Any, after: Any, _prefix: Tuple[str, ...] = ()) -> List[Op]:
    """Operations that turn `before` into `after`, descending into nested objects.

    Lists and scalars are replaced as a whole when they differ; keys missing from `after` are deleted.
    """
    if isinstance(before, dict) and isinstance(after, dict):
        ops: List[Op] = []
        for key, value in after.items():
            path = _prefix + (str(key),)
            if key not in before:
                ops.append(("set", path, copy.deepcopy(value)))
            else:
                ops.extend(diff(before[key], value, path))
        for key in before:
            if key not in after:
                ops.append(("del", _prefix + (str(key),), None))
        return ops
    if not _prefix:
        raise TypeError("config diff needs two JSON objects at the top level")
    if _canonical(before) == _canonical(after):
        return []
    return [("set", _prefix, copy.deepcopy(after))]


def apply(doc: Dict[str, Any], ops: Iterable[Op]) -> Dict[str, Any]:
    """Apply `ops` to `doc` in place (and return it). Unknown operation kinds raise ValueError."""
    for kind, path, value in ops:
        if kind not in _OP_KINDS:
            raise ValueError(f"unknown config operation {kind!r}")
        if not path:
            raise ValueError("config operation needs a non-empty path")
        node: Optional[Dict[str, Any]] = doc
        for key in path[:-1]:
            child = node.get(key)
            if not isinstance(child, dict):
                if kind == "del":
                    node = None
                    break
                child = {}
                node[key] = child
            node = child
        if node is None:
            continue
        leaf = path[-1]
        if kind == "del":
            node.pop(leaf, None)
        elif kind == "setdefault":
            if leaf not in node:
                node[leaf] = copy.deepcopy(value)
        else:
            node[leaf] = copy.deepcopy(value)
    return doc


def _stamp(path: Path) -> Optional[Tuple[int, int]]:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


def read_document(path: Path) -> Optional[Dict[str, Any]]:
    """The raw JSON object stored in `path`, or None when the file does not exist."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise ConfigUnreadableError(f"{path.name} is not valid JSON: {e}") from e
    if not isinstance(doc, dict):
        raise ConfigUnreadableError(f"{path.name} does not contain a JSON object")
    return doc


def patch_file(
    path: Path,
    ops: Sequence[Op],
    seed: Optional[Callable[[], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Re-read `path`, apply `ops`, write it back atomically and return the resulting raw document.

    `seed` provides the starting document when the file does not exist yet. With no operations the
    file is only read. Raises ConfigUnreadableError (file kept as is) or OSError.
    """
    path = Path(path)
    ops = list(ops)
    with _lock:
        for _attempt in range(_RETRIES):
            before = _stamp(path)
            doc = read_document(path) if before is not None else None
            if doc is None:
                doc = copy.deepcopy(seed()) if seed is not None else {}
                if not ops and before is None:
                    return doc
            apply(doc, ops)
            if not ops:
                return doc
            if _stamp(path) != before:
                # Another process replaced the file between our read and now: start over on its version.
                time.sleep(0.02)
                continue
            safe_io.ensure_dir(path.parent)
            safe_io.write_text_atomic(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
            return doc
    raise OSError(f"{path.name} kept changing while it was being saved; nothing was written")
