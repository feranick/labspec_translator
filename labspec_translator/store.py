"""store.py — the small JSON files ls6t remembers between sessions (performance, spectral corrections, beam offsets,
background index, video scale and orientation, grating windows).

One place for where they live (LS6T_HOME, or the simulator's own copy in LS6T_OUT, prefixed sim_, so practice runs
never touch the instrument's records) and how they are written (a temporary file, then an atomic replace that is
retried while Windows holds the file for a moment). A missing or unreadable file reads as empty.
"""
from __future__ import annotations

import copy
import threading
from pathlib import Path

from . import config
from .io_util import read_json, write_json

_CACHE: dict[str, tuple[tuple[int, int, int], dict]] = {}
_CACHE_LOCK = threading.Lock()


def path(name: str) -> Path:
    """LS6T_HOME/<name> on the instrument; LS6T_OUT/sim_<name> in simulator mode."""
    return (config.out_dir() / f"sim_{name}") if config.mode() == "sim" else (config.home() / name)


def clear_cache() -> None:
    """Drop all cached store reads (used by tests or after external bulk changes)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def read(name: str) -> dict:
    """Read a JSON store dict, cached by (ino, mtime_ns, size) and returned as a deep copy."""
    p = path(name)
    key = str(p)
    try:
        st = p.stat()
    except OSError:
        with _CACHE_LOCK:
            _CACHE.pop(key, None)
        return {}
    sig = (st.st_ino, st.st_mtime_ns, st.st_size)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and hit[0] == sig:
            return copy.deepcopy(hit[1])
    d = read_json(p, {})
    if not isinstance(d, dict):
        d = {}
    with _CACHE_LOCK:
        if len(_CACHE) > 32:
            _CACHE.clear()
        _CACHE[key] = (sig, copy.deepcopy(d))
    return d


def write(name: str, data: dict) -> dict:
    """Atomic: never a half-written file for a reader (the runner, the MCP server, another app)."""
    p = path(name)
    write_json(p, data, indent=1, default=str)
    with _CACHE_LOCK:
        _CACHE.pop(str(p), None)
    return data
