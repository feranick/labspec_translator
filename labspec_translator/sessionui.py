"""sessionui.py — the facility session's window (`ls6t session`, Start > ls6t > ls6t session), tkinter.

It shows whose session it is and until when; the line to type in the chat (the PC's address, the one-time code, the
certificate's fingerprint digits), with Copy, New code and, when `segno` is installed, the same line as a QR code (to
scan with a phone and paste on the computer); whether a chat is paired; the live panel (the instrument, the request,
the operator's question with No / Yes, STOP); End session. Closing the window asks whether to end the session (a
running request keeps running). The session's server runs in this process: the window must stay open (minimized is
fine) while the session lasts. Lock the screen when leaving; logging off ends the session and its measurements.
"""
from __future__ import annotations

import time

from . import __version__
from . import sessions as SS
from .client import RELEASE

CLIENT_HINT = (f"First time? Your chat needs the ls6t client: {RELEASE} (Claude desktop: ls6t-client.mcpb; "
               "ChatGPT, Gemini, Bionic: ls6t-client.js). The user's guide, section 1, says how.")

LEAVE = ("Leaving the Raman: lock the screen (Windows + L), do not log off or switch user: that ends this "
         "session and stops your measurements.")


def _qr_image(tk, text: str):
    """The line as a QR code (a Tk PhotoImage), or None without segno."""
    try:
        import segno
    except ImportError:
        return None
    try:
        uri = segno.make(text, error="m").png_data_uri(scale=4, border=2)
        return tk.PhotoImage(data=uri.split(",", 1)[1])
    except Exception:  # noqa: BLE001
        return None


class SessionWindow:
    def __init__(self, tk, ttk, session: SS.Session):
        self.tk, self.ttk, self.s = tk, ttk, session
        self.root = tk.Tk()
        self.root.title(f"ls6t session · {session.user}")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.qr = None
        self.closed = False
        pad = {"padx": 10, "pady": 4}
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        ttk.Label(top, text=f"Raman session for {session.display}", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        self.until = ttk.Label(top, text="")
        self.until.pack(anchor="w")
        box = ttk.LabelFrame(self.root, text="Type this line in the chat (Claude)")
        box.pack(fill="x", **pad)
        self.line_var = tk.StringVar(value=session.line())
        e = ttk.Entry(box, textvariable=self.line_var, font=("Consolas", 16), state="readonly", width=48)
        e.pack(fill="x", padx=8, pady=6)
        row = ttk.Frame(box)
        row.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Button(row, text="Copy", command=self.copy).pack(side="left")
        ttk.Button(row, text="New code", command=self.new_code).pack(side="left", padx=6)
        self.code_left = ttk.Label(row, text="")
        self.code_left.pack(side="left", padx=8)
        self.qr_label = ttk.Label(box)
        self.qr_label.pack(pady=4)
        self.paired = ttk.Label(box, text="")
        self.paired.pack(anchor="w", padx=8, pady=(0, 6))
        ttk.Label(box, text=CLIENT_HINT, foreground="#667", wraplength=600, justify="left").pack(anchor="w", padx=8,
                                                                                                pady=(0, 6))
        pan = ttk.LabelFrame(self.root, text="The Raman now")
        pan.pack(fill="both", expand=True, **pad)
        self.inst = ttk.Label(pan, text="", justify="left")
        self.inst.pack(anchor="w", padx=8, pady=4)
        self.req = ttk.Label(pan, text="", justify="left")
        self.req.pack(anchor="w", padx=8, pady=4)
        self.qbox = ttk.Frame(pan)
        self.qtext = ttk.Label(self.qbox, text="", wraplength=560, justify="left")
        self.qtext.pack(anchor="w", pady=4)
        qb = ttk.Frame(self.qbox)
        qb.pack(fill="x")
        # both side by side on the left, Yes first (T9.54, 2 Dec: the Yes button, packed at the right edge, was not
        # seen)
        self.yes = ttk.Button(qb, text="Yes, go ahead", command=lambda: self.answer("yes"))
        self.yes.pack(side="left", padx=(0, 12))
        self.no = ttk.Button(qb, text="No, do not run", command=lambda: self.answer("no"))
        self.no.pack(side="left")
        self.msg = ttk.Label(pan, text="")
        self.msg.pack(anchor="w", padx=8)
        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", **pad)
        self.stop = tk.Button(bottom, text="STOP", bg="#b00020", fg="white", font=("Segoe UI", 12, "bold"),
                              command=self.do_stop)
        self.stop.pack(side="left")
        ttk.Button(bottom, text="End session", command=self.on_close).pack(side="right")
        ttk.Label(self.root, text=LEAVE, wraplength=600, foreground="#a15c00").pack(fill="x", **pad)
        ttk.Label(self.root, text=f"ls6t {__version__}", foreground="#667").pack(anchor="e", padx=10, pady=(0, 6))
        self.show_qr()
        self.root.after(200, self.refresh)

    def show_qr(self):
        self.qr = _qr_image(self.tk, self.s.line())
        if self.qr is not None:
            self.qr_label.configure(image=self.qr)

    def copy(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.s.line())
        self.msg.configure(text="The line is on the clipboard.")

    def new_code(self):
        self.s.new_code()
        self.line_var.set(self.s.line())
        self.show_qr()

    def answer(self, a: str):
        st = self.s.source.get()
        q = st.get("question") or {}
        if q.get("verb") == "notice":
            a = "ok" if a == "yes" else "cancel"
        from . import panel as PN
        r = PN.act({"op": "answer", "answer": a, "seq": q.get("seq"), "by": "session"})
        self.msg.configure(text=f"answered {a}" if r.get("ok") else (r.get("error") or "not sent"))
        self._msg_t = time.time()

    def do_stop(self):
        # at once, no question first (T9.53, 2 Dec: a STOP pressed during the settling wait acted 15-25 s later,
        # after a confirmation dialog): as LabSpec's own stop
        r = self.s.source.act({"op": "stop", "by": "session"})
        self.msg.configure(text="STOP sent: the current command stops and the shutter closes" if r.get("ok")
                           else (r.get("error") or "not sent"))
        self._msg_t = time.time()

    def on_close(self):
        from tkinter import messagebox
        if self.s.ended or messagebox.askyesno(
                "ls6t", "End this session? The chat loses access at once. A request that is running keeps "
                        "running; its results stay in your folder.", parent=self.root):
            self.closed = True
            self.s.close()
            self.root.destroy()

    def refresh(self):
        if self.closed:
            return
        ended = self.s.tick()
        if ended:
            from tkinter import messagebox
            messagebox.showinfo("ls6t", f"The session ended: {ended}.", parent=self.root)
            self.closed = True
            self.s.close()
            self.root.destroy()
            return
        i = self.s.info()
        until = "your running request ends, plus 30 min" if i.get("request") else str(i["until"])[11:16]
        self.until.configure(text=f"Since {str(i['started_at'])[11:16]} · until {until}"
                                  + (" · unsupervised runs allowed" if i["unsupervised"] else
                                     " · your requests must end within the session"))
        left = self.s.code_left_s()
        self.code_left.configure(text=f"code valid {int(left // 60)}:{int(left % 60):02d}" if left > 0 else
                                 "code expired or used: press New code for another chat")
        self.paired.configure(text=f"Paired with a chat at {str(i['paired_at'])[11:16]}" if i["paired"] else
                              "No chat paired yet")
        st = self.s.source.get()
        ins = st.get("instrument") or {}
        b = st.get("bridge") or {}
        self.inst.configure(text=(f"Laser {ins.get('laser_nm') or '?'} nm · shutter {ins.get('laser_shutter_label') or '?'}"
                                  f" · grating {ins.get('grating') or '?'} · filter {ins.get('filter') or '?'} · "
                                  f"objective {ins.get('objective') or '?'}"
                                  + (" (as the running request set it)" if ins.get("from") else "") + "\nBridge "
                                  + ("running" if b.get("running") else "NOT running: start ls6t_bridge.vbs in LabSpec")))
        r = st.get("request") or {}
        self.req.configure(text=(f"Request {r.get('request')}: {r.get('state')} · {r.get('study') or ''} "
                                 f"{r.get('stage') or ''}" if r else "No request running"))
        self.stop.configure(state="normal" if r.get("active") else "disabled")
        if getattr(self, "_msg_t", None) and time.time() - self._msg_t > 15:
            self.msg.configure(text="")          # a STOP or an answer said for a while, then cleared (T9.54)
            self._msg_t = None
        q = st.get("question")
        if q:
            self.qtext.configure(text=q.get("text") or "")
            ok = bool(q.get("seq")) and ("panel" in str(q.get("answer_in")) or "chat" in str(q.get("answer_in")))
            self.yes.configure(state="normal" if ok else "disabled")
            self.no.configure(state="normal" if ok else "disabled")
            self.qbox.pack(fill="x", padx=8, pady=4)
        else:
            self.qbox.pack_forget()
        self.root.after(1000, self.refresh)

    def run(self):
        self.root.mainloop()


def main(port: int | None = None, link_host: str | None = None) -> int:
    from .status_ui import TK_MISSING, _say, _tcl_env
    from . import netpanel as NP
    _tcl_env()
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError as exc:
        _say(TK_MISSING + f" ({exc})")
        return 1
    try:
        s = SS.Session(port if port is not None else NP.DEFAULT_PORT, link_host)
    except (SS.Refused, OSError, RuntimeError) as exc:
        _say(f"The ls6t session cannot start: {exc}")
        return 1
    try:
        SessionWindow(tk, ttk, s).run()
    except Exception as exc:  # noqa: BLE001
        _say(f"the ls6t session window failed: {type(exc).__name__}: {exc}")
        return 1
    finally:
        s.close()
    return 0
