r"""config.py — settings (environment variables only) and the folders ls6t writes to.

| Variable | Meaning | Default |
|---|---|---|
| LS6T_OUT | request folders | ~/ls6t_runs |
| LS6T_HOME | profile, bridge folder, instrument lock | ~/ls6t |
| LS6T_ACCESS | "user": on a facility PC, this process is a user whatever its rights (only lowers them) | unset |
| LS6T_FACILITY | the shared folder of a facility PC (user mode): it replaces LS6T_HOME once `ls6t admin init` made it; "" turns it off | Windows: %ProgramData%\ls6t |
| LS6T_BRIDGE_DIR | the folder the LabSpec bridge script watches (ignored on a facility PC) | $LS6T_HOME/bridge |
| LS6T_PROFILE | the machine profile (a person edits its limits; ignored on a facility PC) | $LS6T_HOME/profile.json |
| LS6T_MODE | labspec (the instrument) or sim (the built-in simulator) | labspec |
| LS6T_CONFIRM | ask the operator before the first laser exposure: request, study or never | request |
| LS6T_HEARTBEAT_S | the bridge counts as gone when its heartbeat is older than this | 20 |
| LS6T_MAX_MINUTES | ceiling for one request's estimated time (overrides the profile when lower) | unset |
| LS6T_LIBRARIES | offline ScienceScripts .h5 Raman spectral libraries (`os.pathsep`-separated files or folders) | Windows: %ProgramData%\ls6t\libraries, ~/ls6t/libraries |
"""
from __future__ import annotations

import os
from pathlib import Path

MODES = ("labspec", "sim")
CONFIRM = ("request", "study", "never")


def _path(var: str, default: Path) -> Path:
    v = os.environ.get(var, "").strip()
    return Path(v).expanduser() if v else default


def facility_dir() -> Path | None:
    """Where a facility PC keeps what belongs to the instrument (the profile, the instrument lock, the bridge folder,
    the learned corrections and references, the policy, the usage logs): one folder for every Windows account
    (2026-12-01, the user-mode brief). None: no facility folder configured."""
    v = os.environ.get("LS6T_FACILITY")
    if v is not None:
        return Path(v).expanduser() if v.strip() else None
    if os.name == "nt":
        return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "ls6t"
    return None


def facility_active() -> bool:
    """A facility folder made by `ls6t admin init` (its facility.json): ls6t then runs in facility mode."""
    f = facility_dir()
    return f is not None and (f / "facility.json").exists()


def account_home() -> Path:
    """This account's own ls6t folder (LS6T_HOME, else ~/ls6t), whatever the mode: single mode's home, and what
    `ls6t admin init` copies into the facility folder (labt's Instrument.home, 2026.12.09.4)."""
    return _path("LS6T_HOME", Path.home() / "ls6t")


def home() -> Path:
    """The instrument's folder: the facility folder in facility mode (LS6T_HOME is then ignored: every account must
    share the lock, the profile and the learned data), else LS6T_HOME (~/ls6t). Requests stay per account (out_dir)."""
    if facility_active():
        # labt (2026.12.09.5): what changes while the Raman runs, written by whoever measures, is in the facility
        # folder's live\, the one folder users may write; the profile stays in the folder itself (profile_path)
        return facility_dir() / "live"
    return account_home()


def install_home() -> Path:
    """Where the LabSpec scripts (vbs\\) are written: the facility folder itself on a facility PC (users read them, only
    Administrators change them: a script anyone could change would run in the next account's LabSpec), else home()."""
    if facility_active():
        return facility_dir()
    return home()


def out_dir() -> Path:
    return _path("LS6T_OUT", Path.home() / "ls6t_runs")


FACILITY_IGNORED = ("LS6T_HOME", "LS6T_BRIDGE_DIR", "LS6T_PROFILE")


def bridge_dir() -> Path:
    """The folder the bridge watches. On a facility PC always the facility folder's (LS6T_BRIDGE_DIR ignored, as
    LS6T_HOME: an LLM app's entry, or an older per-user one, must not point one account's ls6t at another folder
    than the bridge's; audit of 2026-12-03)."""
    if facility_active():
        return home() / "bridge"                 # live\bridge (2026.12.09.5, labt)
    return _path("LS6T_BRIDGE_DIR", home() / "bridge")


def profile_path() -> Path:
    if facility_active():
        return facility_dir() / "profile.json"
    return _path("LS6T_PROFILE", home() / "profile.json")


def ignored_settings() -> list:
    """The folder variables set in this process but ignored on a facility PC (said in `ls6t status`)."""
    if not facility_active():
        return []
    return [v for v in FACILITY_IGNORED if os.environ.get(v, "").strip()]


def mode() -> str:
    m = os.environ.get("LS6T_MODE", "labspec").strip().lower() or "labspec"
    if m not in MODES:
        raise ValueError(f"LS6T_MODE={m!r}: use one of {', '.join(MODES)}")
    return m


def confirm_policy() -> str:
    c = os.environ.get("LS6T_CONFIRM", "request").strip().lower() or "request"
    c = {"off": "never", "on": "request"}.get(c, c)       # 'off' and 'on' as documented aliases (2026-11-27)
    if c not in CONFIRM:
        raise ValueError(f"LS6T_CONFIRM={c!r}: use one of {', '.join(CONFIRM)}")
    return c


def remote_session() -> bool:
    """True when this Windows session is a Remote Desktop session (GetSystemMetrics SM_REMOTESESSION, or
    SESSIONNAME RDP-...): LabSpec's prompts are then answered by someone who may not be at the instrument. Other
    remote tools (TeamViewer, Quick Assist) are not detected. LS6T_REMOTE_SESSION=1/0 overrides (tests)."""
    v = os.environ.get("LS6T_REMOTE_SESSION")
    if v in ("0", "1"):
        return v == "1"
    if os.environ.get("SESSIONNAME", "").upper().startswith("RDP"):
        return True
    if os.name == "nt":
        try:
            import ctypes
            return bool(ctypes.windll.user32.GetSystemMetrics(0x1000))
        except Exception:  # noqa: BLE001
            return False
    return False


def blocking_move_s() -> float:
    """How long a blocking LabSpec move (the grating, moved HORIBA's way) may hold the bridge without a heartbeat
    before ls6t calls it stuck: LS6T_BLOCKING_MOVE_S, default 180 s."""
    try:
        return max(heartbeat_s(), float(os.environ.get("LS6T_BLOCKING_MOVE_S", "180")))
    except ValueError:
        return 180.0


def heartbeat_s() -> float:
    try:
        return max(2.0, float(os.environ.get("LS6T_HEARTBEAT_S", "20")))
    except ValueError:
        return 20.0


def max_minutes_env() -> float | None:
    v = os.environ.get("LS6T_MAX_MINUTES", "").strip()
    try:
        return float(v) if v else None
    except ValueError:
        return None


def sim_bridge_dir() -> Path:
    """The simulator's own bridge folder, so a simulated run never talks to the instrument's bridge."""
    return out_dir() / "sim_bridge"


def active_bridge_dir() -> Path:
    return sim_bridge_dir() if mode() == "sim" else bridge_dir()


def alignment_log() -> Path:
    """Every alignment check, one JSON line each (the simulator keeps its own)."""
    return (out_dir() / "sim_alignment_log.jsonl") if mode() == "sim" else (home() / "alignment_log.jsonl")


def shared_library_dir() -> Path | None:
    """All-users folder for offline ScienceScripts .h5 Raman libraries (%ProgramData%\\ls6t\\libraries on Windows,
    or $LS6T_FACILITY/libraries when set), whether or not facility.json exists yet."""
    f = facility_dir()
    return (f / "libraries") if f is not None else None


def library_paths() -> list[Path]:
    """Folders or .h5 files searched for offline ScienceScripts Raman spectral libraries.

    When LS6T_LIBRARIES is set (os.pathsep-separated paths), uses only those. Otherwise searches the shared
    all-users folder at the facility root (never under live\\) ahead of this account's own libraries folder
    (account_home() / "libraries")."""
    raw = os.environ.get("LS6T_LIBRARIES", "").strip()
    if raw:
        return [Path(p.strip()).expanduser() for p in raw.split(os.pathsep) if p.strip()]
    out: list[Path] = []
    seen: set[str] = set()
    for cand in (shared_library_dir(), account_home() / "libraries"):
        if cand is None:
            continue
        key = os.path.normcase(str(cand.expanduser()))
        if key not in seen:
            seen.add(key)
            out.append(cand)
    return out


def settings() -> dict:
    return {"LS6T_MODE": mode(), "LS6T_OUT": str(out_dir()), "LS6T_HOME": str(home()),
            "LS6T_BRIDGE_DIR": str(active_bridge_dir()), "LS6T_PROFILE": str(profile_path()),
            "LS6T_CONFIRM": confirm_policy(), "LS6T_HEARTBEAT_S": heartbeat_s(),
            "LS6T_MAX_MINUTES": max_minutes_env(), "LS6T_FACILITY": str(facility_dir()) if facility_active() else None,
            "LS6T_LIBRARIES": os.pathsep.join(str(p) for p in library_paths()),
            **({"ignored_on_this_facility_pc": ignored_settings()} if ignored_settings() else {})}
