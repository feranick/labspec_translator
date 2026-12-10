"""lifecycle.py: ls6t's processes ending when they should, through labt's (ADOPTING_LABT step 8, 2026.12.10.2).

- The installer's request: before it replaces the files, the setup (installer/ls6t-end.ps1) writes
  `<this Python's folder>\\ls6t-exit` (sys.prefix: only the installed Python's folder; with a pip install nobody
  writes it). Every long-running ls6t process started before it ends by itself within a second or two
  (`watch_exit`), also when the setup cannot see or end it (processes Windows' SSH server started elevated): the MCP
  server, the session (window or console: it ends the session first, its end in the usage log), the status window,
  the browser panels, the admin page and the SSH feeds. LabSpec's bridge is a script inside LabSpec, not a Python
  process: the setup ends it as before (winsetup.end_running_bridge).
- A request being run does not just end: its runner sees the request between commands as a STOP
  (`stop_for_update`: the request's own 'cancel' file, from "the ls6t installer"), so it closes the laser shutter,
  ends a hold and puts the instrument back as for any STOP.
- The MCP server over stdio outliving its connection (dsxt, 2026-12-09: four servers left by the Claude app over SSH,
  holding files pip had to replace): `watch_parents` ends it when a process above it is gone.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from lab_translator.lifecycle import STARTED, Lifecycle

LIFE = Lifecycle("ls6t")
BY = "the ls6t installer (it is replacing ls6t's files)"
SESSION_END = "ended by the ls6t installer (it is replacing ls6t's files)"


def exit_requested(since: float = STARTED) -> bool:
    return LIFE.exit_requested(since)


def watch_exit(every_s: float = 1.0, on_exit=None):
    return LIFE.watch_exit(every_s, on_exit)


def watch_parents(every_s: float = 5.0, on_gone=None, chain=None):
    return LIFE.watch_parents(every_s, on_gone, chain)


def stop_for_update(folder, since: float = STARTED) -> bool:
    """A runner's check between commands: when the setup asked ls6t's processes to end, the request gets its STOP
    (its 'cancel' file, as `ls6t cancel`, unless one is there already) and True; else False."""
    if not exit_requested(since):
        return False
    f = Path(folder) / "cancel"
    if not f.exists():
        try:
            f.write_text(json.dumps({"time": time.time(), "by": BY}), encoding="utf-8")
        except OSError:
            pass
    return True


def end_session_for_update() -> None:
    """watch_exit's on_exit in `ls6t session`: the session ends as at End session (the chat's token revoked, its end in
    the usage log); a running request runs on in its own runner, which stops for the update itself."""
    try:
        from lab_translator import sessions
        s = sessions.active()
        if s is not None and not s.ended:
            s.end(SESSION_END)
    except Exception:  # noqa: BLE001 - best effort: the process ends anyway
        pass
