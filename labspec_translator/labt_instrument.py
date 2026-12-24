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
# a single-mode lock (its record and labt's operating-system lock): never carried over
INIT_SKIP = ("instrument.lock", "instrument.lock.lock")


def _kinds() -> tuple:
    from .format import KINDS
    return tuple(KINDS)


def _holder() -> dict | None:
    """The request holding the instrument lock now, or None (a lock left by a process that is gone holds nothing)."""
    from . import runner_core
    lk = runner_core.current_lock()             # labt's lock: only a live holder (2026.12.10.8)
    if not lk or not lk.get("request"):
        return None
    return {"request": Path(str(lk["request"])).name, "user": lk.get("user"),
            "since": lk.get("since") or lk.get("time"),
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


# Said to a facility session's chat, after a tool's own description.
SESSION_NOTES = {
    "instrument": "In a facility session only action 'status' answers: change the set-up through studies.",
    "jobs": "In a facility session: this account's requests; another account's is named by its account only.",
    "study_status": "In a facility session: this account's requests only.",
    "get_file": "In a facility session: files of this account's requests only.",
    "get_image": "In a facility session: images of this account's requests only.",
    "cancel": "In a facility session: this account's requests only.",
    "reanalyse": "In a facility session: this account's requests only.",
    "match_spectrum": "In a facility session: this account's requests only.",
    "study_format": "In a facility session status.facility gives this account's limits and allowed kinds.",
}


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
        """The tools as a session serves them: the waits as capped there (sessions.TOOL_WAIT_S) and what a facility
        user's chat may do (the old ls6t session's own descriptions said so: 2026.12.09.6 keeps that)."""
        from lab_translator.sessions import TOOL_WAIT_S
        cap = f"{TOOL_WAIT_S:g}"
        out = []
        for t in self._get().list():
            if t.get("name") == "instrument":
                desc = ("The LabSpec bridge and instrument state now (laser, grating, filter, objective, stage, "
                        "detector temperature, live_video, active camera, laser_open). "
                        + SESSION_NOTES["instrument"])
                schema = {"type": "object", "title": "instrumentArguments",
                          "properties": {"action": {"default": "status", "title": "Action", "type": "string"}}}
                out.append({**t, "description": desc, "inputSchema": schema})
                continue
            d = " ".join((t.get("description") or "").split())
            d = d.replace("(<= 50) s", f"(<= {cap}) s").replace("up to about 90 s", f"up to about {cap} s")
            note = SESSION_NOTES.get(t.get("name"))
            out.append({**t, "description": f"{d} {note}" if note else d})
        return out

    def call(self, name: str, args: dict) -> dict:
        return self._get().call(name, args)


INSTRUMENT = Instrument(
    tool="ls6t", title="the Raman", prefix="LS6T", port=8643, version=__version__,
    home=config.account_home, facility_dir=config.facility_dir,
    profile=profile.load, profile_path=config.profile_path,
    limits=LIMITS, kinds=_kinds(), default_kinds=DEFAULT_KINDS,
    live_names=LIVE_NAMES, live_exclude=LIVE_EXCLUDE, init_skip=INIT_SKIP,
    tools=_LazyTools(), instrument_name=_system,
    lock_holder=_holder, cancel=_cancel, reach_check=_reach,
    repo="https://github.com/feranick/labspec_translator")    # its releases hold labt-client-ls6t (labt step 10)
FAC = Facility(INSTRUMENT)


def with_instructions() -> Instrument:
    """INSTRUMENT with the MCP server's instructions (imported only where a session serves them)."""
    if not INSTRUMENT.instructions:
        from . import mcp_server
        INSTRUMENT.instructions = mcp_server.INSTRUCTIONS
    return INSTRUMENT
