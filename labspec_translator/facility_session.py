"""facility_session.py: `ls6t session` on a facility PC, through labt (ADOPTING_LABT steps 4-5, 2026.12.09.6).

labt's session (lab_translator.sessions.Session) serves ls6t's own MCP tools to the paired chat over HTTPS (its
`/mcp`, ls6t's port 8643 and certificate), and labt's window (lab_translator.sessionui) shows whose session it is,
the line to type in the chat with its QR code, End session and Always on top; its HTTPS server also serves ls6t's
browser panel to other computers (webpanel.NetPanel, through panel_access's one-time link). This module is ls6t's part
of that window (`Panel`): the Raman now (laser, shutter, set-up, the bridge), the request with the operator's question (No /
Yes, when the question was asked where the window can answer it) and STOP, all through ls6t's operator panel
(panel.py: the same state and actions as the browser panel and the status window).

End session: the chat loses access at once; a running request runs on in its own runner process (nothing it needs
lives in the session's process) and puts the Raman back as it always does.
"""
from __future__ import annotations

from . import panel as PN

WHERE = "session"               # panel.act's word for the session window ("STOP in the ls6t session window")


class Panel:
    """ls6t's part of labt's session window: view, stop, answer, close."""

    def __init__(self, source=None):
        self.source = source or PN.LocalSource()

    def view(self) -> dict:
        st = self.source.get() or {}
        ins = st.get("instrument") or {}
        b = st.get("bridge") or {}
        rows = [["Laser", f"{ins.get('laser_nm') or '?'} nm · shutter {ins.get('laser_shutter_label') or '?'}"],
                ["Set-up", f"grating {ins.get('grating') or '?'} · filter {ins.get('filter') or '?'} · objective "
                           f"{ins.get('objective') or '?'}" + (" (as the running request set it)" if ins.get("from")
                                                                else "")],
                ["Bridge", "running" if b.get("running") else "NOT running: start ls6t_bridge.vbs in LabSpec"]]
        warnings = [w for w in (st.get("warnings") or []) if "bridge is not running" not in w]
        r = st.get("request") or {}
        q = st.get("question") or {}
        out = {"rows": rows, "warnings": warnings, "request": {}}
        if r:
            out["request"] = {
                "request": r.get("request"),
                # the study and stage only when there are some (T9.73, 10 Dec: "cancelled ·" for a finished request)
                "line": " · ".join([f"{r.get('request')}: {r.get('state')}"]
                                   + ([" ".join(x for x in (r.get("study"), r.get("stage")) if x)]
                                      if r.get("study") or r.get("stage") else [])),
                "question": q.get("text") or "",
                "seq": q.get("seq"),            # the question shown: labt's window passes this dict back with a click
                "verb": q.get("verb"),
                # answerable here only when asked where an answer file is read (LabSpec's non-blocking window): one
                # asked in LabSpec's own dialog is answered there (the bridge waits inside it)
                "can_answer": bool(q.get("seq")) and bool(q.get("remote")),
                "can_stop": bool(r.get("active"))}
        return out

    def stop(self, request=None, body: dict | None = None) -> dict:
        """STOP at once, no question first (T9.53)."""
        return self.source.act({"op": "stop", "by": WHERE})

    def answer(self, request, yes: bool, body: dict | None = None) -> dict:
        """The question the window showed (its seq, in the request dict labt's window passes back since labt .24): a
        question that changed since is refused (the source: "no longer the one waiting"), and the window says so."""
        shown = body or {}
        a = "yes" if yes else "no"
        if shown.get("verb") == "notice":
            a = "ok" if yes else "cancel"
        return self.source.act({"op": "answer", "answer": a, "seq": shown.get("seq"), "by": WHERE})

    def close(self) -> None:
        ev = getattr(self.source, "_stop", None)          # PN.LocalSource's refresh thread
        if ev is not None:
            ev.set()


def _session(port, network_host, source=None):
    """labt's session serving ls6t's tools and, for other computers, ls6t's browser panel (webpanel.NetPanel, over
    the same source as the window's part: one refresh of the Raman's state for both)."""
    from lab_translator import sessions
    from .facility import FAC, with_instructions
    from .webpanel import NetPanel
    with_instructions()
    return sessions.Session(FAC, port=port, network_host=network_host, panel=NetPanel(source))


def main(port: int | None = None, network_host: str | None = None) -> int:
    """`ls6t session`: labt's window with ls6t's panel (Tcl/Tk set up first for the installer's Python)."""
    from . import lifecycle, status_ui
    lifecycle.watch_exit(on_exit=lifecycle.end_session_for_update)     # the installer's request (labt step 8)
    status_ui._tcl_env()
    try:
        from lab_translator import sessionui
        import tkinter  # noqa: F401
    except ImportError:
        print(status_ui.TK_MISSING)
        return 2
    win = Panel()
    return sessionui.main(lambda: _session(port, network_host, win.source), win)


def console(port: int | None = None, network_host: str | None = None) -> int:
    """`ls6t session --no-window`: the line in the console; Enter for a new code; Ctrl+C or closed stdin ends it."""
    from lab_translator import sessions
    from . import lifecycle
    from .facility import FAC, with_instructions
    from .webpanel import NetPanel
    lifecycle.watch_exit(on_exit=lifecycle.end_session_for_update)     # the installer's request (labt step 8)
    with_instructions()
    return sessions.run_console(FAC, port, network_host, panel=NetPanel())
