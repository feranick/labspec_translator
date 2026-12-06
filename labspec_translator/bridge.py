"""bridge.py — the Python side of the LabSpec bridge: commands as files in a folder the bridge script watches.

Protocol 1 (the same for ls6t_bridge.vbs inside LabSpec and for sim.py):

  <bridge>/inbox/<seq>.cmd     a command: key=value lines; 'verb' and 'seq' first. Written as .tmp, then renamed.
  <bridge>/outbox/<seq>.res    its result: 'seq', 'ok' (1/0), 'error', then the verb's keys. Same rename.
  <bridge>/heartbeat.txt       rewritten by the bridge about once a second: state=idle|busy|halted, verb, seq,
                               protocol, version. Its age (file time) tells whether the bridge still runs.
  <bridge>/stop.flag           written here to stop the current command (cancel); the bridge removes it.

Values: numbers with a '.' decimal point (the bridge never uses the Windows locale), lists comma-separated,
booleans 1/0, a line end as %0A and '%' as %25. Commands are UTF-16 (what LabSpec's FSO reads in Unicode mode);
results come back UTF-16 from LabSpec, UTF-8 from the simulator. <seq> is a 20-digit number: the bridge runs the
lowest first. stop.flag names the command it stops (seq=...); the bridge drops a flag for any other command.
While the bridge waits for the operator (confirm, resume) it cannot write its heartbeat: that state never counts
as gone.
Spectra never travel in a result: the bridge writes them to the file named by the command's 'out' key.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import config
from .io_util import read_text, replace_retry
from .profile import escape, parse_kv


def labspec_windows() -> dict | None:
    """LabSpec's visible top-level windows on this PC (Windows only; None elsewhere or when they cannot be listed):
    {"running": bool, "dialogs": [titles of its dialog boxes], "windows": [other titles]}. A dialog box of LabSpec's
    (class #32770: message boxes, About boxes...) blocks every LabSpec script while it is open."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        out = {"running": False, "dialogs": [], "windows": [], "started": None, "all": []}
        names: dict = {}

        def exe(pid):
            if pid not in names:
                h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
                name, started = "", None
                if h:
                    buf = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(1024)
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        name = os.path.basename(buf.value).lower()
                    c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
                    if k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
                        ft = (c.dwHighDateTime << 32) | c.dwLowDateTime        # 100 ns since 1601
                        started = ft / 1e7 - 11644473600.0
                    k32.CloseHandle(h)
                names[pid] = name
                if name.startswith("labspec") and started:
                    out["started"] = started                     # LabSpec's process start (Unix time)
            return names[pid]

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            if not u32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            name = exe(pid.value)
            # LabSpec itself, and its helper processes (OLServer32, OLLabServer, OLExtern32), which may own its windows
            if not (name.startswith("labspec") or name.startswith("ol")):
                return True
            title = ctypes.create_unicode_buffer(512)
            u32.GetWindowTextW(hwnd, title, 512)
            cls = ctypes.create_unicode_buffer(256)
            u32.GetClassNameW(hwnd, cls, 256)
            out["all"].append({"title": title.value or "(no title)", "class": cls.value, "exe": name,
                               "hwnd": int(hwnd or 0)})
            if not name.startswith("labspec"):
                return True
            out["running"] = True
            (out["dialogs"] if cls.value == "#32770" else out["windows"]).append(title.value or "(no title)")
            return True

        u32.EnumWindows(each, 0)
        return out
    except Exception:          # noqa: BLE001 - a hint only
        return None


STUCK_ADVICE = ("the bridge cannot react to anything while it waits inside LabSpec, not even the ls6t window's "
                "Cancel (on 2026-11-20 LabSpec froze after a Cancel in this state). Wait a minute; if it stays "
                "stuck, save what you can, close LabSpec (Task Manager if it does not respond), start LabSpec again, "
                "then ls6t_bridge.vbs. Tell the ls6t maintainer the command it was in.")


from .io_util import num_val

num_um = num_val


def session_context() -> dict:
    """When LabSpec started and how long Windows has been up (Windows only): the context of a bridge start, for the
    slow first grating status (36, 51 s after bridge restarts in a running session; 0 s after a fresh login)."""
    out: dict = {}
    w = labspec_windows()
    if w and w.get("started"):
        out["labspec_started"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(w["started"]))
        out["labspec_running_min"] = round((time.time() - w["started"]) / 60, 1)
        out["labspec_started_from"] = "LabSpec's windows on this Windows session"
    # the bridge's heartbeat: LabSpec's start as the bridge read it inside LabSpec (WMI), and the bridge's own start;
    # from any Windows session (Nicola, 2026-12-01: an MCP server over SSH could not see LabSpec's windows)
    try:
        hb = Bridge().heartbeat() or {}
    except Exception:  # noqa: BLE001
        hb = {}
    # a heartbeat that stopped (the bridge or LabSpec ended) tells what was, not what is (Nicola, 4 Dec: a bridge
    # silent for 8 h gave LabSpec's start of the afternoon, and a LabSpec seen started later counted as "restarted"
    # back to it)
    live = hb_alive(hb) if hb else False
    if hb:
        out["bridge_live"] = live
    if hb.get("bridge_started"):
        out["bridge_started"] = hb["bridge_started"]
    if not out.get("labspec_started") and hb.get("labspec_started"):
        out["labspec_started"] = hb["labspec_started"]
        out["labspec_started_from"] = ("the bridge (inside LabSpec)" if live else
                                       f"the bridge's last heartbeat, {hb.get('age_s', '?')} s ago (the bridge is not "
                                       "running now: LabSpec may have closed or started again since)")
        if not live:
            out["labspec_started_stale"] = True
        try:
            t0 = time.mktime(time.strptime(str(hb["labspec_started"])[:19], "%Y-%m-%d %H:%M:%S"))
            out["labspec_running_min"] = round((time.time() - t0) / 60, 1)
        except (TypeError, ValueError):
            pass
    if not out.get("labspec_started"):
        out["labspec_started"] = None
        out["labspec_started_from"] = ("unknown: LabSpec's windows are not visible from this Windows session and the "
                                       "bridge does not report it (install this version's bridge)")
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
            out["windows_up_min"] = round(ctypes.windll.kernel32.GetTickCount64() / 60000, 1)
        except (OSError, AttributeError, ValueError):       # only an extra in the status
            pass
    return out


def labspec_hint(verb: str | None = None) -> str:
    """What to tell the operator when the bridge does not answer while busy: LabSpec's open dialog by its title,
    that LabSpec is not running any more, or (no dialog) that the bridge is stuck inside a LabSpec call."""
    w = labspec_windows()
    what = f"'{verb}'" if verb else "a command"
    if w is not None and not w["running"]:
        return ("LabSpec is not running any more (it closed or crashed): start it again, then ls6t_bridge.vbs. If it "
                f"crashed, send {config.home() / 'discovery_progress.txt'} (when a discovery ran) and the request's "
                "runner.log to the ls6t maintainer.")
    if w and w["dialogs"]:
        return ("LabSpec shows a dialog that blocks its scripts: " + "; ".join(f"'{t}'" for t in w["dialogs"]) +
                ". The operator closes it; the bridge then goes on.")
    if w is not None:
        return f"LabSpec runs and shows no dialog: the bridge is stuck inside LabSpec, in {what}: " + STUCK_ADVICE
    return (f"the bridge is in {what} and LabSpec does not let it go on: if LabSpec shows a dialog or message box, "
            "the operator closes it (scripts wait while one is open); if there is none, " + STUCK_ADVICE)


def other_accounts(folder) -> list:
    """Bridges of other Windows accounts on this PC beating now (their heartbeat under C:\\Users\\<other>\\ls6t\\bridge,
    when readable): LabSpec ran that account's ls6t_bridge.vbs (its script list is shared by all accounts)."""
    out = []
    try:
        here = Path(folder).resolve()
        users = here.parents[2] if len(here.parents) > 2 else None   # ...\Users\<me>\ls6t\bridge -> ...\Users
    except (OSError, IndexError):
        return out
    if users is None or not users.is_dir():
        return out
    try:
        candidates = list(users.glob("*/ls6t/bridge/heartbeat.txt"))
    except OSError:
        return out
    for hb in candidates:
        try:
            if hb.parent.resolve() == here:
                continue
            age = time.time() - hb.stat().st_mtime
            if age <= 30:
                d = decode(read_text(hb))
                out.append({"account": hb.parents[2].name, "heartbeat": str(hb), "age_s": round(age, 1),
                            "version": d.get("version"), "state": d.get("state")})
        except OSError:
            continue
    return out


def hb_alive(hb: dict | None) -> bool:
    """A heartbeat from a bridge that is running now: fresh, or silent for a reason (an operator question in LabSpec,
    a blocking move or acquisition) within its allowance."""
    if not hb or hb.get("state") == "stopped":
        return False
    if hb.get("state") == "busy" and hb.get("verb") in MODAL_VERBS:
        # a modal question in LabSpec, or LabSpec's own script running: no beats meanwhile. Unless LabSpec itself
        # is gone (its process, from the bridge's heartbeat), or longer than any operator question can last
        # (2026-12-01: LabSpec closed during a confirm; the frozen 'busy in confirm' heartbeat made every setup
        # wait 30 s for a bridge that no longer existed and call it working)
        return not modal_dead(hb)
    if hb.get("state") == "busy" and hb.get("blocking"):
        # a blocking move (the grating), or LabSpec's Acq holding the script (an extended range: blocking_s is
        # how long the bridge allows it, 2026-11-23): no beats until it returns
        return hb["age_s"] <= blocking_allowance(hb)
    return hb["age_s"] <= config.heartbeat_s()


def blocking_allowance(hb: dict) -> float:
    """How long a heartbeat may stay silent while LabSpec holds the bridge: the bridge's own blocking_s (an
    acquisition: its timeout) plus a margin, else the blocking-move allowance."""
    try:
        s = float(hb.get("blocking_allowance_s") or hb.get("blocking_s") or 0)    # blocking_s: before 2026.11.24.5
    except (TypeError, ValueError):
        s = 0.0
    return s + 30.0 if s > 0 else config.blocking_move_s()


def diagnose(hb: dict | None, folder=None) -> str:
    """One explanation of a bridge that does not answer, from its heartbeat; first, if its last heartbeat says the
    laser shutter was held open by ls6t, that the laser may still reach the sample (2026-11-24)."""
    msg = _diagnose(hb, folder)
    if hb and str(hb.get("shutter_held", "0")) == "1":
        from .io_util import LASER_MAY_BE_ON
        return LASER_MAY_BE_ON + " " + msg
    return msg


def _diagnose(hb: dict | None, folder=None) -> str:
    """never started, ended normally, ended by LabSpec (last heartbeat idle), or stuck in a command (last heartbeat
    busy); the same whether a call was about to be sent or was waiting."""
    others = other_accounts(folder) if folder else []
    if others and (not hb or hb.get("state") == "stopped" or hb.get("age_s", 0) > 30):
        o = others[0]
        return (f"a bridge is running in LabSpec for the Windows account '{o['account']}' (version {o['version']}, "
                f"heartbeat {o['age_s']:.0f} s ago in {o['heartbeat']}), not for this one: LabSpec started that "
                "account's ls6t_bridge.vbs. Stop it in LabSpec, then start this account's own copy (Processing > "
                f"Scripts, {Path(folder).parent / 'vbs' / 'ls6t_bridge.vbs'})")
    if not hb:
        return (f"the LabSpec bridge has not run here (no heartbeat in {folder}): start ls6t_bridge.vbs in LabSpec "
                "(Processing > Scripts)")
    age = f"{hb.get('age_s', 0):.0f} s ago"
    state, verb = hb.get("state"), hb.get("verb") or None
    if state == "stopped":
        return f"the LabSpec bridge was stopped ({age}): start ls6t_bridge.vbs in LabSpec (Processing > Scripts)"
    if state == "halted":
        # 2026-11-23: a bridge halted 67 h earlier; LabSpec still listed the script as running
        return (f"the LabSpec bridge was halted by the operator and has not run since (last heartbeat {age}): start "
                "ls6t_bridge.vbs in LabSpec (Processing > Scripts); if LabSpec says a script is already running, "
                "save your work and start LabSpec again first")
    if state == "busy" and hb.get("blocking") == "acquire":
        return (f"LabSpec's acquisition has held the bridge for {age[:-4]} (longer than the "
                f"{blocking_allowance(hb):.0f} s it may take). " + labspec_hint("acquire"))
    if state == "busy" and hb.get("blocking"):
        return (f"LabSpec's blocking move of the {hb['blocking']} has not returned for {age[:-4]} (longer than "
                f"{config.blocking_move_s():.0f} s; such a move usually takes seconds). "
                + labspec_hint(f"move {hb['blocking']}"))
    if state == "busy":
        return (f"the LabSpec bridge stopped answering {age}, busy in {verb or 'its start-up inventory'}. "
                + labspec_hint(verb or "its start-up inventory"))
    return (f"the LabSpec bridge ended without stopping (last heartbeat {state} {age}): LabSpec ended the script, as "
            "it does when the live video is started or stopped in LabSpec's interface. Start ls6t_bridge.vbs again "
            "(Processing > Scripts); if it then does not answer, start LabSpec again first.")


STARTUP_VERBS = ("inventory", "warmup")      # what the bridge does after it starts, before taking commands
STARTUP_MAX_S = 600.0                          # the longest a command waits for that (on top of its own time)


# commands during which the bridge cannot beat (a modal question in LabSpec, LabSpec's own script): alive while LabSpec
# runs, at most MODAL_MAX_S (the longest operator question is a 2 h notice)
MODAL_VERBS = ("confirm", "resume", "notice", "guide", "run_vbs", "autocal")
MODAL_MAX_S = 7500.0


def modal_dead(hb: dict) -> bool:
    """A heartbeat frozen in a modal command whose LabSpec is gone (the pid the bridge recorded no longer runs), or
    older than any operator question."""
    if hb.get("age_s", 0) > MODAL_MAX_S:
        return True
    pid = hb.get("labspec_pid")
    if pid not in (None, "") and hb.get("age_s", 0) > config.heartbeat_s():
        from .io_util import pid_alive
        return pid_alive(pid) is False
    return False


class BridgeError(RuntimeError):
    pass


class BridgeGone(BridgeError):
    """The bridge script is not running in LabSpec (no heartbeat)."""


class BridgeTimeout(BridgeError):
    pass


def encode(params: dict) -> str:
    lines = []
    for k, v in params.items():
        if v is None:
            continue
        if isinstance(v, bool):
            v = "1" if v else "0"
        elif isinstance(v, float):
            v = repr(v)
        elif isinstance(v, (list, tuple)):
            v = ",".join(repr(x) if isinstance(x, float) else str(x) for x in v)
        lines.append(f"{k}={escape(str(v))}")
    return "\n".join(lines) + "\n"


def decode(text: str) -> dict:
    return parse_kv(text)


# replace_retry is imported from .io_util and re-exported here for callers


def _write_atomic(path: Path, text: str):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(text.encode("utf-16"))      # with a BOM; LabSpec's FSO reads it in Unicode mode
    replace_retry(tmp, path)


class Bridge:
    def __init__(self, folder: Path | None = None):
        self.dir = Path(folder) if folder else config.active_bridge_dir()
        self.inbox = self.dir / "inbox"
        self.outbox = self.dir / "outbox"
        self.inbox.mkdir(parents=True, exist_ok=True)
        self.outbox.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ state
    def heartbeat(self) -> dict | None:
        """The bridge's heartbeat with its age. The bridge rewrites the file in place about once a second: a read
        that catches it empty or half written is tried again (up to 5 times, 20 ms apart)."""
        hb = self.dir / "heartbeat.txt"
        d, st = {}, None
        missing = 0
        for _ in range(10):
            try:
                st = hb.stat()
                d = decode(read_text(hb))
            except FileNotFoundError:
                missing += 1
                if missing >= 3:                # really absent (a rename is over within milliseconds)
                    return None
                d = {}
            except OSError:
                # Windows: the bridge is replacing the file this instant (PermissionError): a moment's lock, not a
                # missing bridge (the CI's graphene_map 'ended without stopping, last heartbeat idle 0 s ago')
                d = {}
            if d.get("state") and st is not None:
                break
            time.sleep(0.02)
        if st is None or not d.get("state"):
            return None
        d["age_s"] = round(max(0.0, time.time() - st.st_mtime), 2)
        return d

    def alive(self) -> bool:
        return hb_alive(self.heartbeat())

    def stuck_note(self) -> str | None:
        """Why a frozen heartbeat is frozen, in words: LabSpec gone, or a question waiting at the PC since when."""
        hb = self.heartbeat() or {}
        if hb.get("state") != "busy" or hb.get("age_s", 0) <= config.heartbeat_s():
            return None
        since = time.strftime("%H:%M", time.localtime(time.time() - hb.get("age_s", 0)))
        if modal_dead(hb):
            return (f"the bridge stopped in '{hb.get('verb')}' at {since} and LabSpec is no longer running (or the "
                    "question is far older than any operator question): start LabSpec and the bridge again")
        if hb.get("verb") in MODAL_VERBS:
            return (f"the bridge has been waiting in '{hb.get('verb')}' since {since}: most likely a question in "
                    "LabSpec waiting for a person at the PC; answer it there (or Halt, then End bridge)")
        return None

    def request_stop(self, seq: str = ""):
        _write_atomic(self.dir / "stop.flag", encode({"seq": seq, "time": time.time()}))

    def clear_stop(self):
        try:
            (self.dir / "stop.flag").unlink()
        except FileNotFoundError:
            pass

    # ------------------------------------------------------------------ calls
    def queue(self, verb: str, **params) -> str:
        """Leaves a command in the inbox without waiting for it (the bridge runs it when it is free): for a safety
        command when the bridge does not answer right now (2026-11-25: a runner that gave up left the shutter held)."""
        seq = f"{time.time_ns():020d}"
        _write_atomic(self.inbox / f"{seq}.cmd", encode({"verb": verb, "seq": seq, "timeout_s": 30, **params}))
        return seq

    def wait_alive(self, max_s: float, on_wait=None, poll_s: float = 1.0) -> bool:
        """True as soon as the bridge answers again (a fresh heartbeat), within max_s."""
        end = time.monotonic() + max_s
        while True:
            if self.alive():
                return True
            if time.monotonic() >= end:
                return False
            if on_wait:
                on_wait()
            time.sleep(poll_s)

    def call(self, verb: str, timeout_s: float = 30.0, should_stop=None, on_wait=None, poll_s: float = 0.1,
             keep_queued: bool | None = None, **params) -> dict:
        """Sends one command and waits for its result (a dict with 'ok' as bool). Raises BridgeGone when the
        bridge is not running (before or during the call) and BridgeTimeout after timeout_s; should_stop() true
        asks the bridge to stop the command (its result then says so)."""
        if not self.alive():
            time.sleep(0.3)                     # one more look before calling it gone (a file being rewritten)
            if not self.alive():
                raise BridgeGone(f"{verb}: " + diagnose(self.heartbeat(), self.dir))
        seq = f"{time.time_ns():020d}"
        cmd = self.inbox / f"{seq}.cmd"
        # a command that makes the instrument safe stays queued when the bridge does not answer in time: the bridge
        # carries it out as soon as it is free (2026-11-24: a shutter release sent while LabSpec's map held the
        # bridge was withdrawn, and the shutter stayed open)
        if keep_queued is None:
            keep_queued = verb == "safe" or (verb in ("shutter_hold", "laser") and params.get("state") == "off")
        res = self.outbox / f"{seq}.res"
        # the bridge gets a slightly shorter limit, so it stops the command itself and answers before we give up
        _write_atomic(cmd, encode({"verb": verb, "seq": seq, "timeout_s": round(0.95 * timeout_s, 1), **params}))
        t0 = time.monotonic()
        hb_every = max(poll_s, min(0.5, max(timeout_s / 2.0, poll_s)))
        next_hb = t0 + hb_every
        stop_sent = None
        startup_wait = 0.0
        while True:
            if res.exists():
                try:
                    d = decode(read_text(res))
                except OSError:
                    time.sleep(poll_s)
                    continue
                try:
                    res.unlink()
                except OSError:
                    pass
                d["ok"] = d.get("ok") == "1"
                if verb == "status":
                    # normalize numeric motor read-backs ('300', '500 µm', '1200', '637.75') to int/float
                    for k_ in ("hole_um", "slit_um", "grating", "laser_nm", "x_abs_um", "y_abs_um"):
                        if d.get(k_) not in (None, ""):
                            d[k_] = num_val(d[k_])
                    # LabSpec's "XY coordinates: Relative / Absolute" setting is not readable by scripts under the
                    # name tried (2026-12-01: empty on the XploRA): said "unknown", and the mode derived from X / Y
                    # against Xabs / Yabs instead
                    if "xy_coordinates_raw" in d and d.get("xy_coordinates_raw") in (None, ""):
                        d["xy_coordinates_raw"] = "unknown"
                    try:
                        ox_ = float(d["x_abs_um"]) - float(d["x_um"])
                        oy_ = float(d["y_abs_um"]) - float(d["y_um"])
                        d["xy_coordinates"] = ("absolute" if abs(ox_) < 0.05 and abs(oy_) < 0.05 else
                                               "relative") + " (X / Y against Xabs / Yabs)"
                    except (KeyError, TypeError, ValueError):
                        if "x_um" in d:
                            d["xy_coordinates"] = "unknown (no absolute position read)"
                d["seconds"] = round(time.monotonic() - t0, 3)
                if startup_wait:
                    d["waited_for_bridge_start_s"] = round(startup_wait, 1)
                return d
            now = time.monotonic()
            if on_wait:
                on_wait()
            if should_stop and stop_sent is None and should_stop():
                self.request_stop(seq)
                stop_sent = now
            if stop_sent is not None and now - stop_sent > 30:
                self._withdraw(cmd)
                raise BridgeTimeout(f"{verb}: no answer 30 s after the stop request")
            if now - t0 > timeout_s + startup_wait:
                hb = self.heartbeat()
                if hb is None and self.alive():
                    time.sleep(poll_s)              # the heartbeat being rewritten this instant: look again
                    continue
                hb = hb or {}
                if hb.get("state") == "busy" and hb.get("verb") in STARTUP_VERBS and startup_wait < STARTUP_MAX_S:
                    # the bridge is still starting (inventory, motor warm-up): the command waits its turn, its own
                    # time counts from when the bridge is free (2026-11-20: status timed out during a 51 s warm-up)
                    startup_wait = (now - t0) - timeout_s + 1.0        # the deadline moves on while it starts
                    time.sleep(poll_s)
                    continue
                if not keep_queued:
                    self.request_stop(seq)
                    self._withdraw(cmd)
                raise BridgeTimeout(self._timeout_text(verb, timeout_s)
                                    + (" (left queued: the bridge carries it out when it is free)" if keep_queued
                                       else ""))
            if now >= next_hb:
                next_hb = now + hb_every
                if not self.alive():
                    time.sleep(0.3)                 # one more look before calling it gone (a file being rewritten)
                    if not self.alive() and not res.exists():
                        if not keep_queued:
                            self._withdraw(cmd)
                        raise BridgeGone(f"{verb}: " + diagnose(self.heartbeat(), self.dir))
            time.sleep(poll_s)

    def _timeout_text(self, verb: str, timeout_s: float) -> str:
        """Why a command gave no result in time, in the same words as diagnose(): stuck inside LabSpec (the heartbeat
        stopped while busy in it) or still working; and what ls6t did (asked the bridge to drop the command)."""
        hb = self.heartbeat() or {}
        dropped = ("ls6t asked the bridge to drop it (a stop request, which the bridge sees only between LabSpec "
                   "calls)")
        if hb.get("state") == "busy" and hb.get("blocking"):
            extra = (" If LabSpec shows a message (e.g. 'The required ICS correction file does not exist ... Error "
                     "Code=2070'), press OK there: the acquisition waits for it. For that one, list the grating and "
                     "laser in the profile's ics.off_for (ls6t profile set ics.off_for '[\"2400@637.75\"]')"
                     if hb["blocking"] == "acquire" else "")
            what = "acquisition" if hb["blocking"] == "acquire" else f"blocking move of the {hb['blocking']}"
            return (f"{verb}: no result within {timeout_s:g} s; {dropped}. LabSpec is still in the {what} "
                    f"({hb.get('age_s', 0):.0f} s): the bridge answers when LabSpec returns." + extra)
        if hb.get("state") == "busy" and hb.get("verb") == verb and hb.get("age_s", 0) > 5:
            return (f"{verb}: no result within {timeout_s:g} s; {dropped}. The bridge is stuck inside LabSpec in "
                    f"'{verb}' (no heartbeat for {hb['age_s']:.0f} s). " + labspec_hint(verb))
        note = self.stuck_note()
        if note:
            return f"{verb}: no result within {timeout_s:g} s; {dropped}. {note[0].upper()}{note[1:]}"
        return (f"{verb}: no result within {timeout_s:g} s; {dropped}. The bridge still works (heartbeat "
                f"{hb.get('age_s', 0):.0f} s ago, {hb.get('state')} in {hb.get('verb') or '-'}): ask again later")

    def _withdraw(self, cmd: Path):
        try:
            cmd.unlink()
        except OSError:
            pass
