"""panel.py — what an operator panel shows and does, as plain functions any panel uses (the browser panel
webpanel.py, `ls6t ui`, the SSH feed).

- state(): the instrument and the current request as one JSON-able dict (read only; the bridge's `status` is read
  only while nothing holds the instrument, else the last reading is shown again, marked as such).
- act(cmd): the two things a panel may do: {"op": "stop"} stops the current request as `ls6t cancel` does, and
  {"op": "answer", "answer": "yes"|"no", "seq": ...} answers the operator's question the request waits for (only
  with operator.panel_answers in the profile, a person's setting; the seq must be the question's own).
- feed(): `ls6t panel-feed`, for a panel on another computer over one SSH connection: one JSON line per second with
  state() on stdout, commands as JSON lines on stdin, each answered by a {"reply": ...} line.
- LocalSource / RemoteSource: what a panel reads from: this PC, or `ssh USER@PC ls6t panel-feed` (reconnects every
  few seconds when the connection drops, and says so in the state).
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import __version__, config, runner

FINAL = runner.FINAL


def _active_request(lock: dict | None) -> Path | None:
    """The request a panel acts on: the lock's, else the newest one not finished."""
    if lock and lock.get("request") and (Path(str(lock["request"])) / "request.json").exists():
        return Path(str(lock["request"]))
    base = config.out_dir()
    if base.exists():
        for f in sorted(base.glob("run_*"), reverse=True)[:20]:
            if (f / "request.json").exists() and \
                    (runner.read_json(f / "state.json", {}) or {}).get("state") not in FINAL:
                return f
    return None


def question(req: Path | None, hb: dict | None) -> dict | None:
    """The operator's question the request waits for (waiting.json), with the bridge command's seq when the bridge
    is in that question now (an answer names it, so it can only answer this one)."""
    if req is None:
        return None
    w = runner.read_json(req / "waiting.json", None)
    if not w:
        return None
    prof_ok = chat_ok = False
    try:
        from . import profile as P
        op_ = P.load().get("operator") or {}             # cached by the profile file's signature
        prof_ok, chat_ok = bool(op_.get("panel_answers")), bool(op_.get("chat_answers"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass                                # a profile that cannot be read: the question shows, answered in LabSpec
    q = {"verb": w.get("verb"), "text": w.get("text"), "since": w.get("since"),
         "waiting_s": round(time.time() - float(w.get("since") or time.time()), 1),
         "choices": w.get("choices") or (["yes", "no"] if w.get("verb") == "confirm" else ["ok", "cancel"]),
         "answer_in": w.get("answer_in") or "LabSpec", "panel_answers": prof_ok and "panel" in str(w.get("answer_in")),
         "chat_answers": chat_ok and "the chat" in str(w.get("answer_in")),
         # asked in LabSpec's non-blocking window (an answer file is read): the windows at the PC answer it too
         "remote": str(w.get("answer_in") or "LabSpec") != "LabSpec"}
    if hb and hb.get("verb") == w.get("verb") and hb.get("seq"):
        q["seq"] = str(hb["seq"])
    if not q["chat_answers"]:
        q["why_not_in_chat"] = ("answer it in LabSpec or the panel (answers from the chat are off: a person turns them "
                                "on with `ls6t profile set operator.chat_answers true`)" if not chat_ok else
                                "answer it in LabSpec (this question was asked before chat answers were turned on)")
    if not q["panel_answers"]:
        q["why_not_here"] = ("answer it in LabSpec (answers from the panel are off: a person turns them on with "
                             "`ls6t profile set operator.panel_answers true`)" if not prof_ok else
                             "answer it in LabSpec (this question was asked before panel answers were turned on)")
    return q


def state(read_status: bool = True, last_status: dict | None = None) -> dict:
    """What every panel shows (read only)."""
    from .status_ui import collect
    c = collect(read_status=read_status, last_status=last_status, include_spectrum=False)
    lock = c["_lock"] if "_lock" in c else runner.current_lock()
    req = c["_active_req"] if "_active_req" in c else _active_request(lock)
    if "_hb" in c:
        hb = c["_hb"]
    else:
        try:
            from .bridge import Bridge
            hb = Bridge().heartbeat()
        except Exception:  # noqa: BLE001
            hb = None
    q = c["question"] if "question" in c else question(req, hb)
    st = c.get("status") or {}
    inst = {k: st.get(k) for k in ("laser_nm", "grating", "filter", "objective", "hole_um", "slit_um", "x_um", "y_um",
                                   "z_um", "x_abs_um", "y_abs_um", "xy_coordinates", "laser_shutter_label",
                                   "detector_temp_c", "live_video", "illumination") if st.get(k) not in (None, "")}
    # LabSpec busy (a request holds the bridge): its set-up from the running request, the shutter from the bridge's
    # heartbeat (T9.53, 2 Dec: "Laser ? nm · shutter ? ..." while the shutter was held open)
    b_ = c.get("bridge") or {}
    live_ = str(c.get("status_from") or "").startswith("read at")
    if req is not None and (not inst.get("laser_nm") or not live_):
        # not read now (LabSpec busy with the request): the request's own set-up, not an older read (T9.54: the
        # values showed without saying where they came from)
        try:
            sts_ = runner.read_json(Path(req) / "studies.json", {}) or {}
            cur_ = str((c.get("request") or {}).get("study") or "")
            st_ = sts_.get(cur_) or next(iter(sts_.values()), {}) if isinstance(sts_, dict) else {}
            su_ = (st_ or {}).get("setup") or {}
            for k_ in ("laser_nm", "grating", "filter", "objective", "hole_um"):
                if su_.get(k_) not in (None, ""):
                    inst[k_] = su_[k_]
            if su_:
                inst["from"] = "the running request's set-up (LabSpec is busy with it)"
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    if str(b_.get("shutter_held")) == "1":
        inst["laser_shutter_label"] = f"held open by {Path(req).name if req is not None else 'ls6t'}"
    r = c.get("request") or {}
    request = None
    if r:
        request = {k: r.get(k) for k in ("request", "state", "reason", "study", "stage", "point", "points",
                                          "running_min", "estimate_min", "studies_done") if r.get(k) is not None}
        request["studies"] = len(r.get("studies") or [])
        request["active"] = r.get("state") not in FINAL
    warnings = []
    if c.get("restart_note"):
        warnings.append(c["restart_note"])
    h = c.get("holder")
    if h and not h.get("alive"):
        warnings.append("the instrument lock's holder is gone: the next request takes the instrument")
    b = c.get("bridge") or {}
    if not b.get("running"):
        warnings.append("the bridge is not running: start ls6t_bridge.vbs in LabSpec")
    if str(b.get("shutter_held")) == "1":
        warnings.append("ls6t holds the laser shutter open (a study's spectra)")
    sf = c.get("shutter_found_closed")
    return {"time": c.get("time"), "translator": __version__, "mode": c.get("mode"),
            "bridge": {k: b.get(k) for k in ("running", "state", "verb", "age_s", "shutter_held", "version",
                                             "labspec_started", "bridge_started") if b.get(k) is not None},
            "instrument": inst, "status_from": c.get("status_from"), "holder": h, "request": request,
            "question": q, "warnings": warnings,
            "laser_check": {k: (c.get("laser_check") or {}).get(k) for k in ("verdict", "laser_nm", "time")}
            if c.get("laser_check") else None,
            "shutter_found_closed": {k: sf.get(k) for k in ("time", "when", "was_label")} if sf else None,
            "_status": st}


def act(cmd: dict) -> dict:
    """STOP (as `ls6t cancel`) or an answer to the question the request waits for ({"op": "answer", "answer", "seq",
    "by": "panel" (default) or "chat"}: each needs its own setting, operator.panel_answers / chat_answers)."""
    op = str((cmd or {}).get("op") or "")
    lock = runner.current_lock()
    req = _active_request(lock)
    if op == "stop":
        if req is None:
            return {"ok": False, "error": "no request is running"}
        from . import api
        src_ = {"session": "STOP in the ls6t session window", "chat": "the chat",
                "ui": "STOP in the ls6t status window"}.get(str((cmd or {}).get("by") or ""), "STOP in the ls6t panel")
        try:
            r = api.cancel(str(req), by=src_)
        except OSError as exc:
            # another account's request on a facility PC: its folder is that account's (Nicola, 4 Dec, ls6t ui)
            return {"ok": False, "error": f"could not stop {req.name} from this account ({type(exc).__name__}): "
                                          "stop it in LabSpec, or in the session window of the account running it"}
        return {"ok": True, "stopped": req.name, **{k: r.get(k) for k in ("state", "note", "lock_released")
                                                       if r.get(k) is not None}}
    if op == "answer":
        from .bridge import Bridge, _write_atomic, encode
        b = Bridge()
        q = question(req, b.heartbeat())
        ans = str(cmd.get("answer") or "").lower()
        if not q:
            return {"ok": False, "error": "no question is waiting"}
        by = str(cmd.get("by") or "panel")
        by = by if by in ("chat", "session", "ui") else "panel"
        if by in ("session", "ui") and not q.get("remote"):
            # at the PC (the facility session's window, `ls6t ui`): any question asked remotely (panel or chat answers
            # on: LabSpec then shows it in a window that does not block the bridge, which reads the answer file); one
            # asked in LabSpec's own dialog is answered there (the bridge waits inside that dialog)
            return {"ok": False, "error": "answer it in LabSpec (this question was not asked remotely)"}
        if by == "panel" and not q.get("panel_answers"):
            return {"ok": False, "error": q.get("why_not_here") or "answer it in LabSpec"}
        if by == "chat" and not q.get("chat_answers"):
            return {"ok": False, "error": q.get("why_not_in_chat") or "answer it in LabSpec"}
        if ans not in (q.get("choices") or ("yes", "no", "ok", "cancel")):
            return {"ok": False, "error": "answer: " + " or ".join(q.get("choices") or ("yes", "no"))}
        if not q.get("seq") or str(cmd.get("seq") or "") != q["seq"]:
            return {"ok": False, "error": "that question is no longer the one waiting: look again"}
        # written as the bridge's other files (UTF-16 with a BOM: LabSpec's script reads them in Unicode mode)
        _write_atomic(b.dir / "answer.txt", encode({"seq": q["seq"], "answer": ans, "by": by,
                                                       "time": f"{time.time():.3f}"}))
        return {"ok": True, "answered": ans, "question": q.get("text"), "request": req.name}
    return {"ok": False, "error": f"unknown op {op!r}: stop or answer"}


def page_state(s: dict) -> dict:
    """The page's copy of state(): without the raw status (kept for local panels)."""
    return {k: v for k, v in s.items() if not k.startswith("_")}


# --------------------------------------------------------------------------------------------- the SSH feed

def feed(inp=None, out=None, interval: float = 1.0, max_lines: int | None = None) -> int:
    """`ls6t panel-feed`: a state line every `interval` s on stdout; commands as JSON lines on stdin ({"id": ...,
    "op": ...}), each answered by {"reply": ..., "id": ...}. Ends when stdin closes (the SSH connection dropped)."""
    inp = inp or sys.stdin
    out = out or sys.stdout
    lk = threading.Lock()
    done = threading.Event()

    def send(obj):
        with lk:
            out.write(json.dumps(obj, default=str) + "\n")
            out.flush()

    def reader():
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
                send({"reply": act(cmd), "id": cmd.get("id")})
            except Exception as exc:  # noqa: BLE001
                send({"reply": {"ok": False, "error": f"{type(exc).__name__}: {exc}"}})
        done.set()

    threading.Thread(target=reader, daemon=True).start()
    last, n, next_status, was_held = None, 0, 0.0, False
    while not done.is_set():
        try:
            now = time.monotonic()
            want_status = last is None or was_held or now >= next_status
            s = state(read_status=want_status, last_status=last)
            if want_status and str(s.get("status_from") or "").startswith("read at"):
                next_status = now + 5.0
            was_held = bool(s.get("holder"))
            last = s.get("_status") or last
            send({"state": page_state(s)})
        except (BrokenPipeError, OSError):
            return 0
        except Exception as exc:  # noqa: BLE001
            send({"state": None, "error": f"{type(exc).__name__}: {exc}"})
        n += 1
        if max_lines is not None and n >= max_lines:
            return 0
        done.wait(interval)
    return 0


# --------------------------------------------------------------------------------------------- sources

class LocalSource:
    """This PC: state() refreshed about once a second in a background thread (HTTP handlers return at once)."""

    def __init__(self, interval: float = 1.0):
        self.interval = interval
        self._state = {"time": None, "connection": {"ok": True, "where": "this PC"}}
        self._last = None
        self._stop = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        next_status, was_held = 0.0, False
        while not self._stop.is_set():
            try:
                now = time.monotonic()
                want_status = self._last is None or was_held or now >= next_status
                s = state(read_status=want_status, last_status=self._last)
                if want_status and str(s.get("status_from") or "").startswith("read at"):
                    next_status = now + 5.0
                was_held = bool(s.get("holder"))
                self._last = s.get("_status") or self._last
                self._state = dict(page_state(s), connection={"ok": True, "where": "this PC"})
            except Exception as exc:  # noqa: BLE001
                self._state = dict(self._state, connection={"ok": False, "where": "this PC",
                                                            "error": f"{type(exc).__name__}: {exc}"})
            self._stop.wait(self.interval)

    def get(self) -> dict:
        return self._state

    def act(self, cmd: dict) -> dict:
        return act(cmd)

    def close(self):
        self._stop.set()


class RemoteSource:
    """Another computer's panel fed over SSH: one `ssh -T USER@PC ls6t panel-feed` connection (nothing new listens on
    the PC); reconnects every `retry_s` s when it drops, and says so in the state."""

    def __init__(self, target: str, remote_cmd: str = "ls6t panel-feed", retry_s: float = 5.0,
                 argv: list | None = None):
        self.target, self.remote_cmd, self.retry_s = target, remote_cmd, retry_s
        self.argv = argv or ["ssh", "-T", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", target,
                             remote_cmd]
        self._state = {"time": None, "connection": {"ok": False, "where": target, "note": "connecting"}}
        self._proc = None
        self._lk = threading.Lock()
        self._replies: dict = {}
        self._late: set = set()                     # ids whose waiter gave up: their replies are dropped
        self._cv = threading.Condition()
        self._n = 0
        self._stop = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self._stop.is_set():
            t0 = time.time()
            try:
                p = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, bufsize=1)
                with self._lk:
                    self._proc = p
                # ssh's stderr read as it comes, its last lines kept: a full pipe would block ssh (audit, 3 Dec)
                err: list = []

                def drain(f=p.stderr, keep=err):
                    for ln in f:
                        keep.append(ln)
                        del keep[:-20]
                dt = threading.Thread(target=drain, daemon=True)
                dt.start()
                for line in p.stdout:
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if "state" in msg and msg["state"] is not None:
                        self._state = dict(msg["state"], connection={"ok": True, "where": self.target,
                                                                     "since": time.strftime("%H:%M:%S",
                                                                                            time.localtime(t0))})
                    elif "reply" in msg:
                        with self._cv:
                            if msg.get("id") in self._late:
                                self._late.discard(msg.get("id"))
                            else:
                                self._replies[msg.get("id")] = msg["reply"]
                            self._cv.notify_all()
                p.wait(timeout=5)
                dt.join(timeout=2)
                err = [ln.strip() for ln in err if ln.strip()]
                why = (err[-1] if err else f"the connection ended (exit {p.returncode})")
            except Exception as exc:  # noqa: BLE001
                why = f"{type(exc).__name__}: {exc}"
            with self._lk:
                self._proc = None
            self._state = dict(self._state, connection={
                "ok": False, "where": self.target,
                "note": f"connection lost ({why}); reconnecting every {self.retry_s:g} s",
                "lost_at": time.strftime("%H:%M:%S")})
            self._stop.wait(self.retry_s)

    def get(self) -> dict:
        return self._state

    def act(self, cmd: dict, timeout_s: float = 15.0) -> dict:
        with self._lk:
            p = self._proc
        if p is None or p.poll() is not None:
            return {"ok": False, "error": f"not connected to {self.target}: nothing was sent"}
        with self._lk:
            self._n += 1
            cid = f"{time.time():.3f}-{self._n}"
        try:
            with self._lk:
                p.stdin.write(json.dumps(dict(cmd, id=cid)) + "\n")
                p.stdin.flush()
        except OSError as exc:
            return {"ok": False, "error": f"could not send: {exc}"}
        end = time.time() + timeout_s
        with self._cv:
            while cid not in self._replies:
                left = end - time.time()
                if left <= 0:
                    self._late.add(cid)            # its reply, if it comes, is dropped (no orphans kept)
                    return {"ok": False, "error": f"no reply from {self.target} within {timeout_s:g} s: it may or may "
                                                  "not have been done: look at the state"}
                self._cv.wait(left)
            return self._replies.pop(cid)

    def close(self):
        self._stop.set()
        with self._lk:
            p = self._proc
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass
