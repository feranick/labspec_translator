"""labt_instrument.py: ls6t described to labt (lab_translator), the facility layer shared with phnt and dsxt.

Step 2 of the move onto labt (ADOPTING_LABT.md): the description and `FAC`, imported from nowhere yet; facility.py
becomes this in step 3. labt never imports ls6t: ls6t hands it what it needs as callables, called when needed (so the
environment and the tests' fixtures apply as they change).

  Limits      the policy's keys are ls6t's own (every policy.json stays valid); each maps to the profile's limit in
              the profile's units (hours in the policy, minutes in the profile: factor 60). The highest filter also
              lowers the cap for samples marked sensitive; each laser's own cap needs no lowering: every check takes
              the lowest of limits.max_filter_pct, the laser's and (sensitive) the sensitive one.
  Live files  what changes while the Raman runs, written by whoever measures: on a facility PC in live\\, the one
              folder users may write (labt's permissions). ls6t learns into many JSON and JSONL files, so patterns:
              every *.json and *.jsonl at the top, the lock, the bridge folder, the panels' files, LabSpec's saved
              configurations, the tests' and the shutter checks' folders, the discovery's files. Never live: the
              profile and its proposal (a person's), the facility's own files (labt), the bridge scripts (vbs\\,
              the installer's).
"""
from __future__ import annotations

from pathlib import Path

from lab_translator.facility import Facility
from lab_translator.instrument import Instrument, Limit

from . import __version__, config, profile

LIMITS = [
    Limit("laser_power_pct_max", "highest filter (laser power)", "%", "max_filter_pct",
          lowers=("sensitive_max_filter_pct",)),
    Limit("acq_s_max", "longest exposure", "s", "max_exposure_s"),
    Limit("accumulations_max", "most accumulations", "", "max_accumulations", integer=True),
    Limit("map_points_max", "most points in a study", "", "max_points", integer=True),
    Limit("request_hours_max", "longest request", "h", "max_minutes", factor=60.0),
]
DEFAULT_KINDS = ("spectrum", "calibration")
LIVE_NAMES = ("*.json", "*.jsonl", "*.lock", "bridge", "panel", "configs", "testing", "shutter_verify",
              "discovery_*.txt")
LIVE_EXCLUDE = ("profile.proposed.json",)
INIT_SKIP = ("instrument.lock",)            # a single-mode lock is never carried over


def _kinds() -> tuple:
    from .format import KINDS
    return tuple(KINDS)


def _holder() -> dict | None:
    """The request holding the instrument lock now, or None (a lock left by a process that is gone holds nothing)."""
    from . import runner
    lk = runner.read_json(runner.lock_path(), None)
    if not lk or not lk.get("request") or not runner.lock_alive(lk):
        return None
    return {"request": Path(str(lk["request"])).name, "user": lk.get("user"), "since": lk.get("time"),
            "pid": lk.get("pid")}


def _cancel(request: str, by: str) -> dict:
    from . import api
    return api.cancel(request, by=by)


def _reach() -> dict:
    """Can this account reach the Raman now? The bridge runs inside LabSpec; its heartbeat says."""
    try:
        from .bridge import Bridge, diagnose
        b = Bridge(config.active_bridge_dir())
        if b.alive():
            return {"ok": True}
        return {"ok": False, "error": diagnose(b.heartbeat(), b.dir),
                "note": "Start ls6t_bridge.vbs in LabSpec (Processing > Scripts)"}
    except Exception as e:  # noqa: BLE001 - only what the window says
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "note": "the bridge could not be read"}


def _system() -> str:
    try:
        return str((profile.load().get("system") or "XploRA Plus"))
    except Exception:  # noqa: BLE001
        return "XploRA Plus"


class _LazyTools:
    """The MCP server's tools, imported when a session first lists them (importing this never imports the MCP SDK)."""

    def __init__(self):
        self._t = None

    def _get(self):
        if self._t is None:
            from lab_translator.sessions import MCPTools
            from . import mcp_server
            self._t = MCPTools(mcp_server.server, names=mcp_server.USER_TOOLS)
        return self._t

    def list(self) -> list:
        return self._get().list()

    def call(self, name: str, args: dict) -> dict:
        return self._get().call(name, args)


INSTRUMENT = Instrument(
    tool="ls6t", title="the Raman", prefix="LS6T", port=8643, version=__version__,
    home=config.account_home, facility_dir=config.facility_dir,
    profile=profile.load, profile_path=config.profile_path,
    limits=LIMITS, kinds=_kinds(), default_kinds=DEFAULT_KINDS,
    live_names=LIVE_NAMES, live_exclude=LIVE_EXCLUDE, init_skip=INIT_SKIP,
    tools=_LazyTools(), instrument_name=_system,
    lock_holder=_holder, cancel=_cancel, reach_check=_reach)
FAC = Facility(INSTRUMENT)


def with_instructions() -> Instrument:
    """INSTRUMENT with the MCP server's instructions (imported only where a session serves them)."""
    if not INSTRUMENT.instructions:
        from . import mcp_server
        INSTRUMENT.instructions = mcp_server.INSTRUCTIONS
    return INSTRUMENT
