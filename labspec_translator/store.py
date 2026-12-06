"""store.py — the small JSON files ls6t remembers between sessions (performance, spectral corrections, beam offsets,
background index, video scale and orientation, grating windows).

One place for where they live (LS6T_HOME, or the simulator's own copy in LS6T_OUT, prefixed sim_, so practice runs
never touch the instrument's records) and how they are written (a temporary file, then an atomic replace that is
retried while Windows holds the file for a moment). A missing or unreadable file reads as empty.
"""
from __future__ import annotations

import copy
import json
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .io_util import write_json

_CACHE: dict[str, tuple[tuple[int, int, int], dict]] = {}
_CACHE_LOCK = threading.Lock()


@dataclass
class AnalysisContext:
    """Per-thread / per-task isolated state for in-process re-analysis.

    When active, store.write() records into store_overlay instead of disk,
    store.read() checks store_overlay before disk, and xcal / runner_core honor
    optional correction, clock, and LabSpec-start overrides without mutating any
    module globals.
    """
    store_overlay: dict[str, dict] | None = field(default_factory=dict)
    xcal_override_set: bool = False
    xcal_override: dict | None = None
    now_ts: float | None = None
    labspec_started_set: bool = False
    labspec_started: tuple[str | None, float | None] = (None, None)


_CTX: ContextVar[AnalysisContext | None] = ContextVar("ls6t_analysis_ctx", default=None)


def current_context() -> AnalysisContext | None:
    """Return the active AnalysisContext for this thread/task, or None."""
    return _CTX.get()


@contextmanager
def analysis_context(**kwargs):
    """Activate an isolated AnalysisContext for the current thread/task."""
    ctx = AnalysisContext(**kwargs)
    tok = _CTX.set(ctx)
    try:
        yield ctx
    finally:
        _CTX.reset(tok)


def path(name: str) -> Path:
    """LS6T_HOME/<name> on the instrument; LS6T_OUT/sim_<name> in simulator mode."""
    return (config.out_dir() / f"sim_{name}") if config.mode() == "sim" else (config.home() / name)


def clear_cache() -> None:
    """Drop all cached store reads (used by tests or after external bulk changes)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def _load(p: Path) -> dict | None:
    """The file's dict ({} for JSON that is not an object), or None when it could not be read or parsed."""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else {}


def read(name: str) -> dict:
    """Read a JSON store dict, cached by (ino, mtime_ns, size) and returned as a deep copy."""
    ctx = _CTX.get()
    if ctx is not None and ctx.store_overlay is not None and name in ctx.store_overlay:
        return copy.deepcopy(ctx.store_overlay[name])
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
    # only a successful read is cached (review of 2026.12.05.1, 5 Dec): a failed one (Windows holding the file during a
    # replace, an antivirus scan) returned {} and was kept under the file's real signature, so the learned values read
    # as missing until the file next changed
    d = _load(p)
    if d is None:
        return {}
    with _CACHE_LOCK:
        if len(_CACHE) > 32:
            _CACHE.clear()
        _CACHE[key] = (sig, copy.deepcopy(d))
    return d


def write(name: str, data: dict) -> dict:
    """Atomic: never a half-written file for a reader (the runner, the MCP server, another app)."""
    ctx = _CTX.get()
    if ctx is not None and ctx.store_overlay is not None:
        ctx.store_overlay[name] = copy.deepcopy(data)
        return data
    p = path(name)
    write_json(p, data, indent=1, default=str)
    with _CACHE_LOCK:
        _CACHE.pop(str(p), None)
    return data
