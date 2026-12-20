"""status_ui.py — a small window showing the Raman's state (`ls6t ui`), with STOP and the operator's Yes / No.

What it shows, refreshed every few seconds:
- the bridge inside LabSpec: running or not, idle / busy / halted, the command it is in, the heartbeat's age, the
  laser shutter held by ls6t, LabSpec's and the bridge's start, a possible LabSpec restart;
- who holds the instrument: a request (its state, the study running, its stage and point, the estimate) or a direct
  action (instrument set, shutter_verify...) and from which ls6t process;
- the instrument's set-up as last read (laser, grating, filter, objective, hole, slit, stage X/Y/Z, absolute XY and
  the coordinate frame, detector temperature, laser shutter): read from the bridge only while nothing holds the
  instrument (a status read between a request's spectra is more bridge traffic), or with the button;
- the latest spectrum of the running (or last) request, drawn on a canvas;
- the last laser check and the last held shutter found closed;
- the operator's question a request waits for, with "No, do not run" and "Yes, go ahead" (far apart), and STOP
  (Nicola, 4 Dec: as phnt's window). STOP acts at once, as `ls6t cancel` (panel.act). While the window is open it
  says so in `<home>/panel/status_window.json`, so a request asks its questions in LabSpec's non-blocking window and
  these buttons answer them (LabSpec's own window then has No only); a question asked in LabSpec's blocking dialog
  (the window opened after it was asked) is answered there.

Apart from STOP and the answers, nothing here moves, fires or changes anything: the only bridge command it sends is
the quick `status` read. `collect()` gathers everything without tkinter (tested); the window is a thin layer over it.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from . import __version__, config, runner, spectra
from .io_util import tail_jsonl

FINAL = ("done", "failed", "cancelled", "stopped")

_CACHE_LIMIT = 256
_JSON_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}
_SP_DIR_CACHE: dict[str, tuple[int, str | None, float]] = {}


def _stat_sig(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _dir_mtime_ns(p: Path) -> int | None:
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return None


def _read_json_cached(p: Path, default=None):
    """Read a JSON dict cached by (mtime_ns, size); never caches missing or failed reads. Callers must not mutate."""
    sig = _stat_sig(p)
    key = str(p)
    if sig is None:
        _JSON_CACHE.pop(key, None)
        return default
    hit = _JSON_CACHE.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    val = runner.read_json(p, None)
    if isinstance(val, dict):
        if len(_JSON_CACHE) >= _CACHE_LIMIT:
            _JSON_CACHE.clear()
        _JSON_CACHE[key] = (sig, val)
        return val
    return default


def _recent_runs(base: Path) -> list[Path]:
    """Request folders (run_*) under base, newest first, via os.scandir."""
    try:
        with os.scandir(base) as it:
            names = sorted((e.name for e in it if e.name.startswith("run_")), reverse=True)
        return [base / n for n in names]
    except OSError:
        return []


def _latest_spectrum(folder: Path, names: list[str], final: bool) -> str | None:
    """Newest p*.txt across a request's studies using os.scandir; finished studies cache by spectra/ dir mtime."""
    newest, newest_mt = None, -1.0
    for n in names:
        sp_dir = folder / n / "spectra"
        dir_mt = _dir_mtime_ns(sp_dir)
        if dir_mt is None:
            continue
        key = str(sp_dir)
        done_study = final or (folder / n / f"{n}.json").exists()
        if done_study:
            hit = _SP_DIR_CACHE.get(key)
            if hit is not None and hit[0] == dir_mt:
                if hit[1] is not None and hit[2] > newest_mt:
                    newest, newest_mt = hit[1], hit[2]
                continue
        best_p, best_mt = None, -1.0
        try:
            with os.scandir(sp_dir) as it:
                for e in it:
                    if e.name.startswith("p") and e.name.endswith(".txt"):
                        try:
                            mt = e.stat().st_mtime
                        except OSError:
                            continue
                        if mt > best_mt:
                            best_p, best_mt = e.path, mt
        except OSError:
            continue
        if done_study:
            if len(_SP_DIR_CACHE) >= _CACHE_LIMIT:
                _SP_DIR_CACHE.clear()
            _SP_DIR_CACHE[key] = (dir_mt, best_p, best_mt)
        if best_p is not None and best_mt > newest_mt:
            newest, newest_mt = best_p, best_mt
    return newest


def _tail_jsonl(p: Path, n: int = 1) -> list:
    return tail_jsonl(p, n)


def _request_view(folder: Path, include_spectrum: bool = True, *,
                  _state: dict | None = None, _studies: dict | None = None) -> dict:
    """A request's state, its studies, the one running (stage, point / points, estimate) and its newest spectrum."""
    st = _state if _state is not None else (_read_json_cached(folder / "state.json", {}) or {})
    studies_map = _studies if _studies is not None else (_read_json_cached(folder / "studies.json", {}) or {})
    names = list(studies_map)
    cur, prog = None, {}
    done_n = 0
    for n in names:
        if (folder / n / f"{n}.json").exists():
            done_n += 1
            continue
        cur, prog = n, _read_json_cached(folder / n / "progress.json", {}) or {}
        break
    out = {"request": folder.name, "path": str(folder), "state": st.get("state"), "reason": st.get("reason"),
           "studies": names, "studies_done": done_n, "study": cur}
    if prog:
        out.update({k: prog.get(k) for k in ("stage", "point", "points", "estimate_min", "settle_s")
                    if prog.get(k) is not None})
        if prog.get("started"):
            out["running_min"] = round((time.time() - float(prog["started"])) / 60, 1)
    # the newest spectrum written by any study of the request
    if include_spectrum:
        newest = _latest_spectrum(folder, names, st.get("state") in FINAL)
        if newest is not None:
            out["latest_spectrum"] = newest
    return out


_SPEC_CACHE: dict = {"key": None, "value": None}


def _spectrum_xy(path: str, laser_nm) -> dict | None:
    try:
        st = Path(path).stat()
        key = (path, st.st_mtime_ns, st.st_size, None if laser_nm is None else float(laser_nm))
        if _SPEC_CACHE["key"] == key:
            return _SPEC_CACHE["value"]
        sp = spectra.read(path)
        x = sp["x"]
        unit = sp["meta"].get("x_unit", "nm")
        if laser_nm:
            x, unit = spectra.to_shift(x, unit, float(laser_nm))
        xs, ys = spectra.sort_xy(x, sp["y"])
        res = {"x": [float(v) for v in xs], "y": [float(v) for v in ys], "unit": unit, "file": Path(path).name,
               "time": time.strftime("%H:%M:%S", time.localtime(st.st_mtime))}
        _SPEC_CACHE["key"], _SPEC_CACHE["value"] = key, res
        return res
    except Exception:  # noqa: BLE001 - a half-written file: next refresh
        return None


def collect(read_status: bool = True, last_status: dict | None = None, include_spectrum: bool = True) -> dict:
    """Everything the window shows, read only. read_status: read the instrument's set-up from the bridge (only when
    nothing holds the instrument); otherwise last_status is shown again, marked as such."""
    from .bridge import Bridge, hb_alive, session_context
    out: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "translator": __version__, "mode": config.mode()}
    hb = None
    try:
        hb = Bridge().heartbeat()
    except Exception:  # noqa: BLE001
        hb = None
    # running: as everywhere else (a blocking move or a question in LabSpec is silent for a while, not stopped)
    out["bridge"] = ({"running": hb_alive(hb), **{k: hb.get(k) for k in (
        "state", "verb", "age_s", "version", "shutter_held", "blocking", "labspec_started", "bridge_started")}}
        if hb else {"running": False})
    try:
        out["session"] = session_context()
    except Exception:  # noqa: BLE001
        out["session"] = {}
    try:
        try:
            out["restart_note"] = runner.labspec_restart_note(out["session"])
        except TypeError:
            out["restart_note"] = runner.labspec_restart_note()
    except Exception:  # noqa: BLE001
        out["restart_note"] = None
    lock = runner.current_lock()          # labt's lock: only a live holder (2026.12.10.8)
    holder = None
    if lock:
        alive = True
        holder = {"request": lock.get("request"), "action": lock.get("action"), "pid": lock.get("pid"),
                  "host": lock.get("host"), "alive": alive}
    out["holder"] = holder
    # the request: the lock's, else the newest one not finished, else the newest
    req_dir, req_st = None, None
    if holder and holder.get("request") and Path(str(holder["request"])).exists():
        req_dir = Path(str(holder["request"]))
    else:
        runs = _recent_runs(config.out_dir())
        for f in runs[:20]:
            st_ = _read_json_cached(f / "state.json", {}) or {}
            if st_.get("state") not in FINAL:
                req_dir, req_st = f, st_
                break
        if req_dir is None and runs:
            req_dir = runs[0]
            req_st = _read_json_cached(req_dir / "state.json", {}) or {}
    out["request"] = (_request_view(req_dir, include_spectrum=include_spectrum, _state=req_st)
                      if req_dir is not None else None)
    # the set-up
    status, status_from = last_status, "the last read"
    # only with the bridge idle: a status read queued behind a command (an operator question, a long move) would
    # hold the panel until it ends
    if read_status and out["bridge"].get("running") and not lock and out["bridge"].get("state") == "idle":
        try:
            from . import api
            r = api.instrument("status")
            if r.get("status") and r["status"].get("ok", True):
                status, status_from = r["status"], f"read at {time.strftime('%H:%M:%S')}"
        except Exception as exc:  # noqa: BLE001
            status_from = f"not read ({type(exc).__name__}: {exc})"
    elif lock:
        status_from = "the last read (not read while the instrument is held: no extra bridge traffic)"
    elif out["bridge"].get("running"):
        status_from = f"the last read (the bridge is busy: {out['bridge'].get('verb') or out['bridge'].get('state')})"
    out["status"] = status
    out["status_from"] = status_from if status else "not read yet"
    laser_nm = (status or {}).get("laser_nm")
    if include_spectrum and out["request"] and out["request"].get("latest_spectrum"):
        out["spectrum"] = _spectrum_xy(out["request"]["latest_spectrum"], laser_nm)
    active_req = None
    try:
        from . import panel as PN
        active_req = PN._active_request(lock)
        out["question"] = PN.question(active_req, hb)
    except Exception:  # noqa: BLE001 - the buttons stay off
        out["question"] = None
    out["_hb"] = hb
    out["_lock"] = lock
    out["_active_req"] = active_req
    out["laser_check"] = (_tail_jsonl(config.home() / "laser_log.jsonl") or [None])[0]
    out["shutter_found_closed"] = (_tail_jsonl(config.home() / "shutter_found_closed.jsonl") or [None])[0]
    return out


# --------------------------------------------------------------------------------------------- the window

def _fmt(v, unit: str = "", nd: int | None = None) -> str:
    if v in (None, ""):
        return "—"
    try:
        f = float(v)
        s = f"{f:.{nd}f}" if nd is not None else f"{f:g}"
        return f"{s} {unit}".strip()
    except (TypeError, ValueError):
        return f"{v} {unit}".strip()


class StatusWindow:
    """The tkinter window over collect(): refreshed in a background thread every `interval` s."""

    def __init__(self, tk, ttk, interval: float = 3.0, read_status: bool = True):
        self.tk, self.ttk = tk, ttk
        self.interval = max(1.0, float(interval))
        self.root = tk.Tk()
        self.root.title(f"ls6t — Raman status ({__version__})")
        self.root.geometry("980x800")
        self.read_status = tk.BooleanVar(value=read_status)
        self.last_status = None
        self.snapshot = None
        self._busy = False
        self._force_status = False
        self._build()
        self.root.after(100, self._tick)

    # layout ------------------------------------------------------------------------------------------------
    def _panel(self, parent, title, rows, col, row):
        tk, ttk = self.tk, self.ttk
        f = ttk.LabelFrame(parent, text=title, padding=6)
        f.grid(row=row, column=col, sticky="nsew", padx=4, pady=4)
        f.columnconfigure(1, weight=1)
        vals, labels, values = {}, [], []
        for i, (key, label) in enumerate(rows):
            lb = ttk.Label(f, text=label)
            lb.grid(row=i, column=0, sticky="nw", padx=(0, 8))
            v = tk.StringVar(value="—")
            val = ttk.Label(f, textvariable=v, font=("TkDefaultFont", 10, "bold"), wraplength=260, justify="left")
            val.grid(row=i, column=1, sticky="nw")
            vals[key] = v
            labels.append(lb)
            values.append(val)

        # long values wrap inside the box instead of being cut off (Nicola, 4 Dec: "NO: start ls6t_bridge.vbs in
        # La", "(507.1 min", "hol"): the wrap width follows the box's width
        def rewrap(event=None, f=f, labels=labels, values=values):
            try:
                lw = max(lb.winfo_reqwidth() for lb in labels) if labels else 0
                w = max(120, int(f.winfo_width()) - int(lw) - 30)
            except (TypeError, ValueError):
                return
            for val in values:
                val.configure(wraplength=w)
        f.bind("<Configure>", rewrap)
        return vals

    def _build(self):
        tk, ttk = self.tk, self.ttk
        top = ttk.Frame(self.root, padding=6)
        top.pack(fill="both", expand=True)
        for c in range(3):
            top.columnconfigure(c, weight=1)
        self.v_bridge = self._panel(top, "Bridge (inside LabSpec)", [
            ("running", "Running"), ("state", "State"), ("verb", "Command"), ("age", "Heartbeat"),
            ("held", "Shutter held by ls6t"), ("labspec", "LabSpec started"), ("bstart", "Bridge started"),
            ("version", "Bridge version")], 0, 0)
        self.v_holder = self._panel(top, "Instrument held by", [
            ("who", "Holder"), ("state", "Request state"), ("study", "Study"), ("stage", "Stage"),
            ("point", "Point"), ("time", "Running / estimate"), ("done", "Studies done")], 1, 0)
        self.v_setup = self._panel(top, "Set-up", [
            ("laser", "Laser"), ("grating", "Grating"), ("filter", "Filter"), ("objective", "Objective"),
            ("hole", "Hole"), ("slit", "Slit"), ("temp", "Detector")], 2, 0)
        self.v_stage = self._panel(top, "Stage", [
            ("xyz", "X / Y / Z"), ("abs", "Absolute X / Y"), ("frame", "XY coordinates"),
            ("shutter", "Laser shutter"), ("video", "Live video"), ("from", "Read")], 0, 1)
        self.v_checks = self._panel(top, "Last checks", [
            ("lc", "Laser check"), ("lc_t", "  at"), ("sfc", "Held shutter found closed"), ("sfc_t", "  idle")],
            1, 1)
        ctl = ttk.LabelFrame(top, text="Window", padding=6)
        ctl.grid(row=1, column=2, sticky="nsew", padx=4, pady=4)
        ttk.Checkbutton(ctl, text="Read the set-up while idle", variable=self.read_status).pack(anchor="w")
        ttk.Button(ctl, text="Read the set-up now", command=self._read_now).pack(anchor="w", pady=4)
        self.v_updated = tk.StringVar(value="—")
        ttk.Label(ctl, textvariable=self.v_updated).pack(anchor="w")
        self.v_note = tk.StringVar(value="")
        note = ttk.Label(top, textvariable=self.v_note, foreground="#b00020", wraplength=940, justify="left")
        note.grid(row=2, column=0, columnspan=3, sticky="w", padx=6)
        top.bind("<Configure>", lambda e: note.configure(wraplength=max(300, int(top.winfo_width()) - 20)))
        # the request's question and the buttons (Nicola, 4 Dec: as phnt's window): No and Yes far apart, STOP apart
        qf = ttk.LabelFrame(top, text="Request", padding=6)
        qf.grid(row=3, column=0, columnspan=3, sticky="nsew", padx=4, pady=4)
        qf.columnconfigure(1, weight=1)
        self.v_question = tk.StringVar(value="No question waiting")
        ql = ttk.Label(qf, textvariable=self.v_question, wraplength=900, justify="left")
        ql.grid(row=0, column=0, columnspan=4, sticky="w")
        qf.bind("<Configure>", lambda e: ql.configure(wraplength=max(300, int(qf.winfo_width()) - 20)))
        self.b_no = ttk.Button(qf, text="No, do not run", command=lambda: self.answer("no"))
        self.b_no.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.b_yes = ttk.Button(qf, text="Yes, go ahead", command=lambda: self.answer("yes"))
        self.b_yes.grid(row=1, column=1, sticky="w", padx=(80, 0), pady=(6, 0))
        self.b_stop = tk.Button(qf, text="STOP", command=self.stop, bg="#b00020", fg="white",
                                activebackground="#7a0016", activeforeground="white", disabledforeground="#e8a0aa",
                                font=("TkDefaultFont", 12, "bold"), width=12)
        self.b_stop.grid(row=1, column=3, sticky="e", pady=(6, 0))
        self.v_msg = tk.StringVar(value="")
        ttk.Label(qf, textvariable=self.v_msg).grid(row=2, column=0, columnspan=4, sticky="w")
        self._msg_t = 0.0
        self._enable(self.b_no, False)
        self._enable(self.b_yes, False)
        self._enable(self.b_stop, False)
        sp = ttk.LabelFrame(top, text="Latest spectrum", padding=4)
        sp.grid(row=4, column=0, columnspan=3, sticky="nsew", padx=4, pady=4)
        top.rowconfigure(4, weight=1)
        self.canvas = tk.Canvas(sp, background="white", height=280, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self._draw_spectrum())

    # refresh -----------------------------------------------------------------------------------------------
    def _read_now(self):
        self._force_status = True               # taken by the next refresh (now, unless one is running)
        self._tick(reschedule=False)

    def _mark_open(self) -> None:
        """`<home>/panel/status_window.json`: this window is open (a request then asks in LabSpec's non-blocking
        window, so the Yes / No here answer it)."""
        try:
            from .io_util import write_json
            p = config.home() / "panel" / runner.STATUS_WINDOW_FILE
            p.parent.mkdir(parents=True, exist_ok=True)
            write_json(p, {"pid": os.getpid(), "time": time.time(), "version": __version__})
        except Exception:  # noqa: BLE001 - only where questions are answered
            pass

    def _mark_closed(self) -> None:
        try:
            p = config.home() / "panel" / runner.STATUS_WINDOW_FILE
            d = runner.read_json(p, None) or {}
            if d.get("pid") == os.getpid():
                p.unlink()
        except Exception:  # noqa: BLE001
            pass

    def _tick(self, reschedule: bool = True):
        if reschedule:
            self._mark_open()
        if not self._busy:
            self._busy = True
            rs = bool(self.read_status.get()) or self._force_status
            self._force_status = False

            def work():
                try:
                    snap = collect(read_status=rs, last_status=self.last_status)
                except Exception as exc:  # noqa: BLE001
                    snap = {"error": f"{type(exc).__name__}: {exc}"}
                self.root.after(0, lambda: self._show(snap))
            threading.Thread(target=work, daemon=True).start()
        if reschedule:
            self.root.after(int(self.interval * 1000), self._tick)

    def _show(self, s: dict):
        self._busy = False
        self.snapshot = s
        if s.get("error"):
            self.v_note.set(f"could not read the state: {s['error']}")
            return
        if s.get("status"):
            self.last_status = s["status"]
        b = s.get("bridge") or {}
        self.v_bridge["running"].set("yes" if b.get("running") else "NO: start ls6t_bridge.vbs in LabSpec")
        self.v_bridge["state"].set(_fmt(b.get("state")))
        self.v_bridge["verb"].set(_fmt(b.get("verb")) + (f"  (blocking: {b['blocking']})" if b.get("blocking") else ""))
        self.v_bridge["age"].set(_fmt(b.get("age_s"), "s ago", 1))
        self.v_bridge["held"].set("YES" if str(b.get("shutter_held")) == "1" else "no")
        se = s.get("session") or {}
        if se.get("labspec_started_stale"):
            # from a bridge that stopped: what was, not what is (Nicola, 4 Dec)
            self.v_bridge["labspec"].set(_fmt(se.get("labspec_started")) + "  (at the bridge's last heartbeat)")
        else:
            self.v_bridge["labspec"].set(_fmt(se.get("labspec_started"))
                                         + (f"  ({se['labspec_running_min']:g} min)"
                                            if se.get("labspec_running_min") else ""))
        bst = b.get("bridge_started") or se.get("bridge_started")
        # a stopped bridge's start is what was (Nicola, 7 Dec: 4 Dec's start shown after LabSpec's restart, unmarked)
        self.v_bridge["bstart"].set(_fmt(bst) + ("  (at the bridge's last heartbeat)" if bst and not b.get("running")
                                                 else ""))
        self.v_bridge["version"].set(_fmt(b.get("version")))
        h = s.get("holder")
        r = s.get("request") or {}
        if h:
            who = (f"request {Path(str(h['request'])).name}" if h.get("request") else
                   f"{h.get('action')} (ls6t process {h.get('pid')} on {h.get('host')})")
            self.v_holder["who"].set(who + ("" if h.get("alive") else "  [stale: its holder is gone]"))
        else:
            self.v_holder["who"].set("nobody: the instrument is free")
        self.v_holder["state"].set(f"{r.get('request', '—')}: {_fmt(r.get('state'))}" if r else "—")
        self.v_holder["study"].set(_fmt(r.get("study")))
        self.v_holder["stage"].set(_fmt(r.get("stage")))
        self.v_holder["point"].set(f"{r['point']} / {r.get('points', '?')}" if r.get("point") is not None else "—")
        self.v_holder["time"].set((_fmt(r.get("running_min"), "min") + " / " + _fmt(r.get("estimate_min"), "min"))
                                  if r.get("running_min") is not None else "—")
        self.v_holder["done"].set(f"{r.get('studies_done', 0)} of {len(r.get('studies') or [])}" if r else "—")
        st = s.get("status") or {}
        self.v_setup["laser"].set(_fmt(st.get("laser_nm"), "nm"))
        self.v_setup["grating"].set(_fmt(st.get("grating"), "gr/mm"))
        self.v_setup["filter"].set(_fmt(st.get("filter")))
        self.v_setup["objective"].set(_fmt(st.get("objective")))
        self.v_setup["hole"].set(_fmt(st.get("hole_um"), "µm"))
        self.v_setup["slit"].set(_fmt(st.get("slit_um"), "µm"))
        self.v_setup["temp"].set(_fmt(st.get("detector_temp_c"), "°C", 1))
        self.v_stage["xyz"].set(" / ".join(_fmt(st.get(k), nd=1) for k in ("x_um", "y_um", "z_um")) + " µm"
                                if st else "—")
        self.v_stage["abs"].set(" / ".join(_fmt(st.get(k), nd=1) for k in ("x_abs_um", "y_abs_um")) + " µm"
                                if st.get("x_abs_um") not in (None, "") else "—")
        self.v_stage["frame"].set(_fmt(st.get("xy_coordinates")))
        self.v_stage["shutter"].set(_fmt(st.get("laser_shutter_label")))
        self.v_stage["video"].set("on" if str(st.get("live_video")) == "1" else ("off" if st else "—"))
        self.v_stage["from"].set(_fmt(s.get("status_from")))
        lc = s.get("laser_check") or {}
        self.v_checks["lc"].set(f"{lc.get('verdict', '—')}  ({_fmt(lc.get('laser_nm'), 'nm')}, "
                                f"{_fmt(lc.get('objective'))}, hole {_fmt(lc.get('hole_um'))})" if lc else "—")
        self.v_checks["lc_t"].set(_fmt(lc.get("time")))
        sf = s.get("shutter_found_closed") or {}
        self.v_checks["sfc"].set(f"{_fmt(sf.get('time'))}  ({_fmt(sf.get('when'))}, read '{sf.get('was_label', '?')}')"
                                 if sf else "none logged")
        self.v_checks["sfc_t"].set(f"{_fmt(sf.get('since_last_cmd_s'), 's', 0)} after a command, held "
                                   f"{_fmt(sf.get('hold_age_s'), 's', 0)}" if sf else "—")
        notes = []
        if s.get("restart_note"):
            notes.append(s["restart_note"])
        if h and not h.get("alive"):
            notes.append("the instrument lock's holder is gone: the next request takes the instrument")
        if r and r.get("reason"):
            notes.append(f"request: {r['reason']}")
        self.v_note.set("\n".join(notes))
        self.v_updated.set(f"updated {s.get('time', '')[11:]}  ·  ls6t {s.get('translator')} ({s.get('mode')})")
        self._show_request(s, r, h)
        self._draw_spectrum()

    # the buttons -------------------------------------------------------------------------------------------
    STOP_ON, STOP_OFF = "#b00020", "#b8b8b8"

    def _enable(self, button, on: bool) -> None:
        try:
            button.configure(state=("normal" if on else "disabled"))
            if button is getattr(self, "b_stop", None):
                # a disabled tk.Button keeps its red background: it looked pressable with nothing to stop (Nicola,
                # 7 Dec); grey while there is no request
                button.configure(bg=self.STOP_ON if on else self.STOP_OFF)
        except Exception:  # noqa: BLE001 - a stand-in in the tests
            pass

    def _show_request(self, s: dict, r: dict, h: dict | None) -> None:
        q = s.get("question") or {}
        running = bool(r and r.get("state") not in FINAL) or bool(h and h.get("request") and h.get("alive"))
        self._enable(self.b_stop, running)
        can = bool(q and q.get("remote") and q.get("seq"))
        self._enable(self.b_no, can)
        self._enable(self.b_yes, can)
        notice = q.get("verb") == "notice"
        try:
            self.b_yes.configure(text="OK, go ahead" if notice else "Yes, go ahead")
            self.b_no.configure(text="Cancel" if notice else "No, do not run")
        except Exception:  # noqa: BLE001
            pass
        if q:
            where = ("" if can else
                     "  —  answer it in LabSpec's dialog (it was asked there: the bridge waits inside it)"
                     if not q.get("remote") else "  —  waiting for the bridge to show it")
            self.v_question.set(f"{r.get('request', '')}: {q.get('text') or q.get('verb')}{where}")
        elif running:
            self.v_question.set(f"{r.get('request', '')}: running, no question waiting")
        else:
            self.v_question.set("No request running")
        if self._msg_t and time.time() - self._msg_t > 20:
            self.v_msg.set("")
            self._msg_t = 0.0

    def stop(self) -> dict:
        """STOP at once, no question first (T9.53, 2 Dec: a STOP behind a confirmation acted 15-25 s late)."""
        from . import panel as PN
        r = PN.act({"op": "stop", "by": "ui"})
        self.v_msg.set("STOP sent: the current command stops and the shutter closes" if r.get("ok")
                       else (r.get("error") or "not sent"))
        self._msg_t = time.time()
        return r

    def answer(self, a: str) -> dict:
        from . import panel as PN
        q = (self.snapshot or {}).get("question") or {}
        if q.get("verb") == "notice":
            a = "ok" if a == "yes" else "cancel"
        r = PN.act({"op": "answer", "answer": a, "seq": q.get("seq"), "by": "ui"})
        self.v_msg.set(f"answered {a}" if r.get("ok") else (r.get("error") or "not sent"))
        self._msg_t = time.time()
        if r.get("ok"):
            self._enable(self.b_no, False)          # until the next refresh shows the next question
            self._enable(self.b_yes, False)
        return r

    def _draw_spectrum(self):
        c = self.canvas
        c.delete("all")
        sp = (self.snapshot or {}).get("spectrum")
        w, h = max(c.winfo_width(), 50), max(c.winfo_height(), 50)
        if not sp or len(sp.get("x") or []) < 2:
            c.create_text(w / 2, h / 2, text="no spectrum yet", fill="#888")
            return
        x, y = sp["x"], sp["y"]
        x0, x1, y0, y1 = min(x), max(x), min(y), max(y)
        if x1 == x0 or y1 == y0:
            return
        L, R, T, B = 60, 15, 20, 35
        sx = (w - L - R) / (x1 - x0)
        sy = (h - T - B) / (y1 - y0)
        step = max(1, len(x) // 2000)
        pts = []
        for i in range(0, len(x), step):
            pts += [L + (x[i] - x0) * sx, h - B - (y[i] - y0) * sy]
        c.create_rectangle(L, T, w - R, h - B, outline="#bbb")
        c.create_line(*pts, fill="#1f5fbf", width=1)
        for k in range(5):
            xv = x0 + k * (x1 - x0) / 4
            c.create_text(L + (xv - x0) * sx, h - B + 12, text=f"{xv:.0f}", fill="#444")
        c.create_text(L - 6, T, text=f"{y1:.0f}", anchor="e", fill="#444")
        c.create_text(L - 6, h - B, text=f"{y0:.0f}", anchor="e", fill="#444")
        c.create_text(w - R, T - 8, anchor="e", fill="#444",
                      text=f"{sp.get('file')}  ({sp.get('time')})  ·  {sp.get('unit')}")
        iy = max(range(len(y)), key=lambda i: y[i])
        c.create_text(L + (x[iy] - x0) * sx, h - B - (y[iy] - y0) * sy - 10, text=f"{x[iy]:.1f}", fill="#b00020")

    def run(self):
        try:
            self.root.mainloop()
        finally:
            self._mark_closed()


def _tcl_env() -> None:
    """The installer's Python is python.org's embeddable build with Tcl/Tk added beside it (python\\tcl): Tcl is told
    where its library is when it would not find it by itself."""
    import os
    import sys
    base = Path(sys.prefix) / "tcl"
    # tcl8.6 / tk8.6 (Python 3.12), or tcl9.0 / tk9.0 if the bundled Python's Tcl/Tk is 9 (2026.12.09.1, Python 3.14)
    for var, prefix, marker in (("TCL_LIBRARY", "tcl", "init.tcl"), ("TK_LIBRARY", "tk", "tk.tcl")):
        found = [d for d in sorted(base.glob(prefix + "[89].*")) if d.is_dir() and (d / marker).exists()]
        if not os.environ.get(var) and found:
            os.environ[var] = str(found[-1])


TK_MISSING = ("ls6t ui needs tkinter, which this Python does not have. The Windows installer's Python is python.org's "
              "embeddable build: installers from 2026.12.01.3 add Tcl/Tk to it (update ls6t). Otherwise: install "
              "Python 3.14 from python.org (its tkinter is included), then `py -3.14 -m pip install "
              "labspec-translator` (or the wheel) and run `py -3.14 -m labspec_translator.cli ui`. On Linux: "
              "apt install python3-tk")


def check() -> int:
    """`ls6t ui --check`: tkinter imports in this Python, Tcl and Tk find their libraries, and a window can be made
    (and destroyed at once). Prints what it found; 0 when all of it works."""
    import sys
    _tcl_env()
    try:
        import tkinter
    except ImportError as exc:
        print(TK_MISSING + f" ({exc})")
        return 1
    print(f"python {sys.executable} {sys.version.split()[0]}; tkinter {tkinter.__file__}")
    try:
        t = tkinter.Tcl()
        print(f"Tcl {t.eval('info patchlevel')} at {t.eval('info library')}")
        r = tkinter.Tk()
        r.withdraw()
        print(f"Tk {r.eval('info patchlevel')}: a window was made and destroyed")
        r.destroy()
    except Exception as exc:  # noqa: BLE001
        print(f"tkinter is there but Tcl/Tk failed: {type(exc).__name__}: {exc}")
        return 1
    print("ok: `ls6t ui` can run")
    return 0


def _say(msg: str) -> None:
    """Printed, or, without a console (the Start menu's shortcut runs pythonw), shown in a Windows message box: a
    shortcut that fails silently would just seem broken."""
    import sys
    if sys.stdout is not None:
        print(msg)
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, "ls6t status panel", 0x10)
    except Exception:  # noqa: BLE001
        pass


def main(interval: float = 3.0, read_status: bool = True) -> int:
    from . import lifecycle
    lifecycle.watch_exit()                      # the installer's request to end (labt step 8)
    _tcl_env()
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError as exc:
        _say(TK_MISSING + f" ({exc})")
        return 1
    try:
        StatusWindow(tk, ttk, interval=interval, read_status=read_status).run()
    except Exception as exc:  # noqa: BLE001
        _say(f"the ls6t status panel could not start: {type(exc).__name__}: {exc}")
        return 1
    return 0
