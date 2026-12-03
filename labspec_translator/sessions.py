"""sessions.py — a facility session: one Windows account's chat drives the Raman (user-mode brief, step 2).

`ls6t session` (Start > ls6t > ls6t session), at the Raman, as the logged-in Windows user:
  * it reads the facility policy: an account not allowed, a missing or invalid policy, another account's session or
    running request: refused, saying who has the Raman and until when;
  * it serves, on the network panel's port with the PC's certificate (netpanel.NetPanelServer), the panel pages and
    /mcp: an MCP server over Streamable HTTP (JSON responses, POST only) with the user-mode tools;
  * its window (sessionui.py) shows the line to type in the chat: the PC's address, a one-time code (8 characters
    without look-alikes, 5 minutes, one use, 5 wrong tries) and the first 16 hex digits of the certificate's SHA-256
    (the client on the user's computer checks the certificate against them before it sends the code);
  * `pair(code)` (the only tool besides study_format that answers without a token) returns a session token (32
    random bytes; only its SHA-256 is kept); the client sends it as `Authorization: Bearer` on every call; a new
    pairing replaces the previous token (one chat at a time); an invalid token gets HTTP 401 (the client drops it);
  * it ends at End session, from the admin page, at the account's longest session, or when its process ends (a
    log-off): the token is revoked at once. While a request of the account runs, the longest session does not end
    it: it ends when the request ends plus a grace period (30 min) to fetch the results. A running request is never
    stopped by the session ending (unless the admin asks), and an account without unsupervised runs cannot start a
    request whose estimate runs past the session's end (api.start).

<facility>/session.json {user, pid, host, started, expires, paired_at, port, line_host, contact} says who has the
Raman; a stale one (its process gone) is cleared, with a usage line. The admin page ends a session by writing
`end_requested` there; the session sees it within a second or two.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import inspect
import json
import os
import secrets
import socket
import threading
import time
import types
import typing
from pathlib import Path

from . import __version__, api, config, facility as FA, runner
from . import netpanel as NP
from .io_util import pid_alive, read_json, write_json

GRACE_S = 30 * 60
DEFAULT_SESSION_H = 4.0
ADMIN_SESSION_H = 12.0
CODE_TTL_S = 300
MAX_WRONG = 5
TOOL_WAIT_S = 40.0          # a tool call answers within this (MCP clients give up after about 60 s)
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
PAIR_FIRST = ("pair first: start 'ls6t session' on the Raman PC (Start > ls6t > ls6t session) and give me the line "
              "it shows (address, code, fingerprint)")

INSTRUCTIONS = """ls6t on a shared Raman (HORIBA XploRA, LabSpec 6), in a facility session of one Windows account.
Pairing: the person starts 'ls6t session' at the Raman; its window shows a line (address, one-time code,
fingerprint) that the person types in the chat; the client checks the PC's certificate against the fingerprint and
calls pair with the code. Never guess, reuse or invent a code: only the person's own line.
Workflow: study_format once (this instrument's choices, and status.facility: this account's limits and study kinds);
write {name: study}; validate_studies and fix every error (refusals naming the facility policy: tell the person to
ask the instrument's admin); run_studies, then study_status until done. A question waiting (study_status
awaiting_confirmation): show it word for word; confirm only with the person's own answer, never on your own.
Before trusting numbers check 'reliable', 'warnings' and 'checks'. Only this account's requests and files are
reachable. panel_access only when the person asks: give its link and fingerprint as they are; never open it.
Polling costs tokens: past about 5 minutes, tell the person when a run should finish and stop."""


class Refused(Exception):
    """The session cannot start: the message says why (and who has the Raman)."""


def _sha(x: str) -> str:
    return hashlib.sha256(x.encode("utf-8")).hexdigest()


def session_path() -> Path:
    return (config.facility_dir() or config.home()) / "session.json"


def end_request_path() -> Path:
    """Where the admin page and the installer ask the running session to end: a file of its own, written only by
    them, read and removed only by the session (audit of 2026-12-03: an `end_requested` written into session.json
    could be lost when the session rewrote that file between its own read and write)."""
    return session_path().with_name("session_end.json")


def request_end(by: str, stop_request: bool = False, pid: int | None = None) -> None:
    """Asks the session (its pid, when known) to end; it sees it within a second or two."""
    write_json(end_request_path(), {"by": by, "time": time.time(), "stop_request": bool(stop_request),
                                    **({"pid": int(pid)} if pid else {})})


def _iso(t: float | None) -> str | None:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)) if t else None


def current() -> dict | None:
    """session.json when its process still runs; a stale one is cleared (with its usage line)."""
    s = read_json(session_path())
    if not isinstance(s, dict) or not s.get("user"):
        return None
    if pid_alive(s.get("pid")) is False:
        FA.record_usage({"type": "session", "user": s.get("user"), "start": _iso(s.get("started")),
                         "end": _iso(time.time()), "minutes": None, "requests": s.get("requests"),
                         "outcome": "ended without closing (a log-off, or its process was ended)"})
        try:
            session_path().unlink()
        except OSError:
            pass
        return None
    return s


def other_holder(me: str) -> dict | None:
    """The instrument lock when another account's request (or action) holds it."""
    lock = runner.read_json(runner.lock_path(), None)
    if not lock:
        return None
    try:
        from .runner_core import lock_alive
        if not lock_alive(lock):
            return None
    except (OSError, ValueError, TypeError):
        # the holder could not be checked: taken as alive (a running request is never ignored); any other fault is
        # a bug and shows (audit, 3 Dec: it was swallowed)
        pass
    u = lock.get("user")
    if u and FA.norm(u) != FA.norm(me):
        return lock
    return None


def own_running() -> Path | None:
    """This account's request that holds the instrument now, if any."""
    lock = runner.read_json(runner.lock_path(), None)
    if not lock or not lock.get("request"):
        return None
    f = Path(str(lock["request"]))
    try:
        base = config.out_dir().resolve()
        if base in f.resolve().parents and (f / "request.json").exists():
            st = (runner.read_json(f / "state.json", {}) or {}).get("state")
            if st not in runner.FINAL:
                return f
    except OSError:
        pass
    return None


def line_host(nm: dict, link_host: str | None = None) -> str:
    """The PC's address in the line: a given one, else its full name when it has a domain, else its LAN IP."""
    if link_host:
        return link_host
    if nm.get("fqdn") and "." in nm["fqdn"]:
        return nm["fqdn"].lower()
    return nm.get("primary_ip") or nm.get("hostname") or "127.0.0.1"


# ---------------------------------------------------------------- the tools (adapters over api)

def _t_pair(code: str) -> dict:
    """Pairs this chat with the facility session that the person started at the Raman: code is the one-time code from
    the session window's line (8 characters; dashes and case do not matter). Returns the session token (the client
    keeps it) and the account. Only with the person's own line."""
    raise AssertionError("handled by the session")


def _t_study_format() -> dict:
    """The study format (kinds, keys, units, an example), this instrument's choices and limits, and 'status' (the
    bridge, who holds the instrument, and status.facility: this account's limits and allowed kinds)."""
    return api.study_format()


def _t_validate_studies(studies: dict | str) -> dict:
    """Static checks of {name: study} with this account's facility limits: per study ok, errors (each says the
    fix), warnings, the time estimate. studies may also be its JSON text."""
    return api.validate(api.coerce_studies(studies, "validate_studies"))


def _t_run_studies(studies: dict | str, wait_s: float = 40, order: list | None = None) -> dict:
    """Starts a request (validated first, with this account's limits) and returns after at most wait_s (<= 40) s:
    {request, state, done, studies, pending, progress, next}. Studies run in the order of the keys, or `order`."""
    return api.run(api.coerce_studies(studies, "run_studies"), _w(wait_s), order=order)


def _t_measure_spectrum(laser_nm: float = 637.75, center_cm1: float | None = None, from_cm1: float | None = None,
                        to_cm1: float | None = None, exposure_s: float = 1.0, accumulations: int = 2,
                        grating: float = 1200, filter: str | None = None, objective: str = "x100_VIS",
                        peak_cm1: float | None = None, sample: str = "sample", hole_um: float | None = None) -> dict:
    """One Raman spectrum from flat arguments (all optional), waiting up to about 40 s: laser_nm, center_cm1 (one
    window) or from_cm1 + to_cm1, exposure_s, accumulations, grating, filter, objective, peak_cm1 (the peak to fit,
    e.g. 520.7 for silicon), sample, hole_um. If it is still running, call study_status with its request."""
    return api.measure_spectrum(laser_nm, center_cm1, from_cm1, to_cm1, exposure_s, accumulations, grating, filter,
                                objective, peak_cm1, sample, wait_total_s=TOOL_WAIT_S, hole_um=hole_um)


def _t_calibrate_si(laser_nm: float = 637.75, grating: float = 1200, repeats: int = 5,
                    center_cm1: float | None = None, from_cm1: float | None = None, to_cm1: float | None = None,
                    hole_um: float | None = None, refocus: bool = False) -> dict:
    """Calibrates the spectral zero on silicon (520.7 cm-1) for this laser and grating, waiting up to about 40 s
    (then study_status with its request). The correction holds for its objective, confocal hole and window."""
    return api.calibrate_si(laser_nm, grating, repeats, center_cm1=center_cm1, from_cm1=from_cm1, to_cm1=to_cm1,
                            wait_total_s=TOOL_WAIT_S, hole_um=hole_um, refocus=refocus)


def _t_laser_check(laser_nm: float = 637.75, grating: float = 1200, hole_um: float | None = None,
                   center_cm1: float | None = None) -> dict:
    """A quick laser health check on the silicon wafer, compared with the last good state (verdict healthy |
    mode_change | multimode | low_signal), waiting up to about 40 s. It measures at the calibration's own window (no
    spectrometer move before calibrate_si); center_cm1 for another. laser_health.drift_pairs says whether the laser
    is steady enough to start a pair of calibrations for the zero's drift, and if not, what it waits for."""
    return api.laser_check(laser_nm, grating, wait_total_s=TOOL_WAIT_S, hole_um=hole_um, center_cm1=center_cm1)


def _t_study_status(request: str, wait_s: float = 30) -> dict:
    """A request's results and progress (this account's requests only), after waiting up to wait_s (<= 40) s."""
    return api.status(request, _w(wait_s))


def _t_confirm(request: str, answer: str, question_id: str) -> dict:
    """The person's own answer to the question a request waits for (study_status awaiting_confirmation): show the
    question word for word and call this only with the answer they gave (yes or no; ok or cancel), never on your
    own."""
    return api.confirm(request, answer, question_id)


def _t_cancel(request: str) -> dict:
    """Stops a request of this account: the acquisition or move in progress stops; partial results stay."""
    return api.cancel(request)


def _t_jobs(limit: int = 20, active: bool = False) -> dict:
    """This account's recent requests with their state, and the request that holds the instrument now."""
    return api.jobs(limit, active)


def _t_instrument(action: str = "status") -> dict:
    """The instrument's state now (action 'status' only in a facility session: laser, grating, filter, objective,
    stage, detector temperature). Changes go through studies."""
    if action != "status":
        return {"ok": False, "error": f"instrument {action!r} is not available in a facility session (status only): "
                                      "measure and move with studies"}
    return api.instrument("status")


def _t_references() -> dict:
    """The spectral corrections, white-light backgrounds, beam offsets and alignment state ls6t keeps (read-only)."""
    return api.references()


def _t_get_file(path: str, max_mb: float = 20) -> dict:
    """A file of this account's requests (spectrum, map data), as base64."""
    try:
        return api.read_file(path, max_mb)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def _t_reanalyse(request: str, study: str | None = None, correction: str = "as used",
                 tolerance_cm1: float | None = None) -> dict:
    """One of this account's finished requests analysed again with this version (nothing on the instrument; learned
    data unchanged; the new result next to the original): the original's and the new outcomes side by side.
    correction: "as used" (default) or "current"; tolerance_cm1: the zero tolerance for this re-analysis only."""
    return api.reanalyse(request, study, correction, tolerance_cm1)


def _t_get_image(path: str):
    """An image written by one of this account's studies, as an image."""
    data, fmt, _ = api.image_for_view(path)
    return {"_image": base64.b64encode(data).decode("ascii"), "mime": f"image/{fmt}"}


def _t_panel_access() -> dict:
    """Only when the person asks to open the ls6t panel in a browser on their own computer: a one-time link (5
    minutes, one use) to this session's panel and the certificate's fingerprint. Give both to the person as they are;
    never open the link yourself."""
    return NP.access()


TOOLS = {n[3:]: f for n, f in list(globals().items()) if n.startswith("_t_") and callable(f)}
OPEN = ("pair", "study_format")


def _w(w) -> float:
    try:
        return min(max(float(w), 0.0), TOOL_WAIT_S)
    except (TypeError, ValueError):
        return TOOL_WAIT_S


def _schema_of(tp) -> dict:
    if tp is None or tp is type(None):
        return {"type": "null"}
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        parts = [a for a in typing.get_args(tp) if a is not type(None)]
        if len(parts) == 1:
            return _schema_of(parts[0])
        return {"anyOf": [_schema_of(a) for a in parts]}
    base = origin or tp
    return {float: {"type": "number"}, int: {"type": "integer"}, str: {"type": "string"}, bool: {"type": "boolean"},
            dict: {"type": "object"}, list: {"type": "array"}}.get(base, {})


def tool_list() -> list:
    out = []
    for name, fn in TOOLS.items():
        hints = typing.get_type_hints(fn)
        props, required = {}, []
        for pn, p in inspect.signature(fn).parameters.items():
            props[pn] = _schema_of(hints.get(pn))
            if p.default is inspect.Parameter.empty:
                required.append(pn)
            elif p.default is not None:
                props[pn]["default"] = p.default
        out.append({"name": name, "description": " ".join((fn.__doc__ or "").split()),
                    "inputSchema": {"type": "object", "properties": props, "required": required}})
    return out


# ---------------------------------------------------------------- the session

class Session:
    def __init__(self, port: int = NP.DEFAULT_PORT, link_host: str | None = None, source=None,
                 serve: bool = True):
        if not config.facility_active():
            raise Refused("this PC has no facility folder (an admin makes it with `ls6t admin init`)")
        a = FA.access()
        self.user, self.mode = a["user"], a["mode"]
        from . import profile as P
        prof = P.load()
        pol, probs = FA.load_policy(prof)
        if pol is None:
            raise Refused("the facility policy is missing or invalid (" + "; ".join(probs[:3]) + f"): {FA.NOT_ADMIN}")
        eff = FA.effective(pol, self.user, prof)
        if self.mode == "user" and not eff.get("allowed"):
            raise Refused(f"the account {self.user} is not allowed to use the Raman through ls6t: {FA.NOT_ADMIN}")
        cur = current()
        if cur:
            raise Refused(f"{cur.get('user')} has the Raman (a session since {str(cur.get('started_at', ''))[11:16]}, "
                          f"until {str(cur.get('expires_at', ''))[11:16]}"
                          + (f"; contact {cur['contact']}" if cur.get("contact") else "") + "): ask them, or the admin")
        h = other_holder(self.user)
        if h:
            raise Refused(f"{h.get('user')}'s request is running on the Raman (since "
                          f"{time.strftime('%H:%M', time.localtime(h.get('time') or time.time()))}): wait for it to "
                          "end, or ask them or the admin")
        hours = float(eff.get("session_hours_max") or DEFAULT_SESSION_H)
        if self.mode == "admin":
            hours = max(hours, ADMIN_SESSION_H)
        self.unsupervised = self.mode == "admin" or bool(eff.get("unsupervised"))
        self.contact = eff.get("email") or None
        self.display = eff.get("name") or self.user
        self.started = time.time()
        self.expires = self.started + hours * 3600
        self.ended: str | None = None
        self.paired_at = None
        self.requests = 0
        self._lk = threading.RLock()
        self._token_hash = None
        self._code = None
        self._was_running = None
        self.grace_until = None
        self.events: list = []
        self.server = None
        self.nm = NP.names()
        self.link_host = link_host
        self.code = self.new_code()
        if serve:
            from . import panel as PN
            self.source = source or PN.LocalSource()
            try:
                self.server = NP.NetPanelServer(self.source, port, link_host or line_host(self.nm), mcp=self)
            except OSError as exc:
                self.source.close()
                msg = str(exc)
                if "in use" not in msg:
                    msg = NP.port_in_use(int(port), force=True) or f"port {port}: {exc}"
                raise Refused(msg) from exc
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        FA.SESSION = self
        try:
            er = read_json(end_request_path())
            if not isinstance(er, dict) or er.get("pid") != os.getpid():
                end_request_path().unlink(missing_ok=True)   # left from an earlier session: not for this one
        except OSError:
            pass
        self._write()

    # -- the line and the code
    @property
    def port(self) -> int:
        return self.server.port if self.server else NP.DEFAULT_PORT

    @property
    def fingerprint(self) -> str:
        return self.server.tls["fingerprint"] if self.server else ""

    def line(self) -> str:
        host = line_host(self.nm, self.link_host)
        if self.port != 443:
            host = f"{host}:{self.port}"
        fp = self.fingerprint.replace(":", "")[:16]
        fp = "-".join(fp[i:i + 4] for i in range(0, len(fp), 4))
        c = self.code or ""
        return f"{host} {c[:4]}-{c[4:]} {fp}"

    def new_code(self) -> str:
        code = "".join(secrets.choice(NP.CODE_ALPHABET) for _ in range(NP.CODE_LEN))
        with self._lk:
            self._code = {"sha": _sha(code), "expires": time.time() + CODE_TTL_S, "wrong": 0, "used": False}
            self.code = code
        return code

    def code_left_s(self) -> float:
        c = self._code or {}
        return 0.0 if c.get("used") or c.get("wrong", 0) >= MAX_WRONG else max(0.0, c.get("expires", 0) - time.time())

    # -- pairing and tokens
    def pair(self, code: str) -> dict:
        norm = "".join(ch for ch in str(code or "").upper() if ch.isalnum())
        with self._lk:
            c = self._code
            if self.ended:
                return {"ok": False, "error": f"the session ended ({self.ended}): start a new one at the Raman"}
            if not c or c["used"]:
                return {"ok": False, "error": "this code was used already: press New code in the session window and "
                                              "give me the new line"}
            if c["wrong"] >= MAX_WRONG:
                return {"ok": False, "error": "too many wrong codes: press New code in the session window"}
            if time.time() > c["expires"]:
                return {"ok": False, "error": "the code has expired (5 minutes): press New code in the session "
                                              "window and give me the new line"}
            wrong = None
            if not hmac.compare_digest(_sha(norm), c["sha"]):
                c["wrong"] += 1
                wrong = {"ok": False, "error": f"wrong code ({MAX_WRONG - c['wrong']} tries left for it): check the "
                                               "line in the session window"}
            else:
                c["used"] = True
                tok = secrets.token_urlsafe(32)
                self._token_hash = _sha(tok)            # a new pairing replaces the previous chat's token
                self.paired_at = time.time()
                self.events.append(("paired", self.paired_at))
        if wrong is not None:
            # the pause against guessing, outside the lock: token checks and New code go on meanwhile (audit, 3 Dec)
            time.sleep(0.5)
            return wrong
        self._write()
        return {"ok": True, "token": tok, "user": self.user, "account_name": self.display, "mode": self.mode,
                "expires": _iso(self.expires), "unsupervised": self.unsupervised,
                "next": "call study_format (status.facility gives this account's limits and study kinds)"}

    def token_ok(self, tok: str | None) -> bool:
        with self._lk:
            return bool(tok and self._token_hash and not self.ended and
                        hmac.compare_digest(_sha(tok), self._token_hash))

    # -- life
    def tick(self, now: float | None = None) -> str | None:
        """Called every second or so: the admin's end, the longest session (held while a request runs, then a grace
        period). Returns why it ended, or None."""
        if self.ended:
            return self.ended
        now = time.time() if now is None else now
        er = read_json(end_request_path())
        if isinstance(er, dict) and er.get("pid") not in (None, os.getpid()):
            er = None                                   # meant for another (an older) session
        if isinstance(er, dict):
            try:
                end_request_path().unlink()
            except OSError:
                pass
        else:
            s = read_json(session_path()) or {}         # an older admin page or installer wrote it here
            er = s.get("end_requested") if isinstance(s, dict) else None
        if er:
            self.end(f"ended by the admin {er.get('by', '')}".strip(), stop_request=bool(er.get("stop_request")))
            return self.ended
        running = own_running()
        if running is not None:
            self._was_running = running
            self.grace_until = None
        elif self._was_running is not None:
            self.grace_until = now + GRACE_S              # the request ended: time to fetch the results
            self._was_running = None
        if now > self.expires and running is None and (self.grace_until is None or now > self.grace_until):
            self.end("the longest session for this account ended")
        elif now - getattr(self, "_last_write", 0.0) >= 10.0:
            self._write()
        return self.ended

    def end(self, reason: str = "ended at the Raman", stop_request: bool = False) -> None:
        with self._lk:
            if self.ended:
                return
            self.ended = reason
            self._token_hash = None
            self._code = None
        if stop_request:
            r = own_running()
            if r is not None:
                try:
                    api.cancel(str(r), by="the admin page (End this session, with its request)")
                except Exception:  # noqa: BLE001
                    pass
        FA.record_usage({"type": "session", "user": self.user, "start": _iso(self.started), "end": _iso(time.time()),
                         "minutes": round((time.time() - self.started) / 60, 2), "requests": self.requests,
                         "outcome": reason})
        s = read_json(session_path())
        if isinstance(s, dict) and s.get("pid") == os.getpid():
            try:
                session_path().unlink()
            except OSError:
                pass
        if FA.SESSION is self:
            FA.SESSION = None

    def close(self) -> None:
        if not self.ended:
            self.end()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        try:
            self.source.close()
        except Exception:  # noqa: BLE001
            pass

    def info(self) -> dict:
        running = own_running()
        until = max(self.expires, self.grace_until or 0)
        return {"user": self.user, "display": self.display, "mode": self.mode, "pid": os.getpid(),
                "host": socket.gethostname(), "started": self.started, "started_at": _iso(self.started),
                "expires": self.expires, "expires_at": _iso(self.expires),
                "until": "the running request ends, plus 30 min" if running is not None else _iso(until),
                "paired": self._token_hash is not None, "paired_at": _iso(self.paired_at),
                "request": running.name if running is not None else None, "requests": self.requests,
                "unsupervised": self.unsupervised, "contact": self.contact, "port": self.port,
                "line_host": line_host(self.nm, self.link_host), "fingerprint": self.fingerprint,
                "version": __version__, "ended": self.ended}

    def _write(self) -> None:
        if self.ended:
            return
        try:
            cur = read_json(session_path())
            d = self.info()
            if isinstance(cur, dict) and cur.get("pid") == os.getpid() and cur.get("end_requested"):
                d["end_requested"] = cur["end_requested"]       # an older admin page's way, kept
            write_json(session_path(), d)
            self._last_write = time.time()
        except OSError:
            pass

    # -- /mcp: JSON-RPC over HTTP POST (Streamable HTTP with JSON responses)
    def handle_mcp(self, headers: dict, raw: bytes) -> tuple[int, dict, bytes]:
        h = {k.lower(): v for k, v in headers.items()}
        if not str(h.get("content-type", "")).lower().startswith("application/json"):
            return 415, {}, b'{"error": "Content-Type: application/json"}'
        origin = h.get("origin")
        if origin is not None and origin.lower() != "https://" + str(h.get("host", "")).strip().lower():
            return 403, {}, b'{"error": "forbidden"}'
        try:
            msg = json.loads(raw or b"null")
        except ValueError:
            return 400, {}, _rpc_err(None, -32700, "parse error")
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            return 400, {}, _rpc_err(None, -32600, "one JSON-RPC 2.0 request per POST")
        mid, method, params = msg.get("id"), msg["method"], msg.get("params")
        params = {} if params is None else params
        if "id" not in msg:                                     # a notification
            return 202, {}, b""
        if not isinstance(method, str) or not isinstance(params, dict):
            # the network can reach /mcp before any token: a malformed call gets an answer, not a dropped connection
            # (audit, 3 Dec)
            return 200, {}, _rpc_err(mid, -32602, "params: a JSON object")
        auth = str(h.get("authorization") or "")
        tok = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        if tok is not None and not self.token_ok(tok):
            return 401, {"WWW-Authenticate": "Bearer"}, _rpc_err(
                mid, -32001, f"this session token is not valid any more ({self.ended or 'replaced or unknown'}): "
                             "pair again with a new line from the session window")
        if method == "initialize":
            pv = params.get("protocolVersion")
            res = {"protocolVersion": pv if pv in PROTOCOLS else PROTOCOLS[1],
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "ls6t-session", "title": "ls6t: XploRA Raman", "version": __version__},
                   "instructions": INSTRUCTIONS}
            return 200, {"Mcp-Session-Id": secrets.token_hex(16)}, _rpc_ok(mid, res)
        if method == "ping":
            return 200, {}, _rpc_ok(mid, {})
        if method == "tools/list":
            return 200, {}, _rpc_ok(mid, {"tools": tool_list()})
        if method != "tools/call":
            return 200, {}, _rpc_err(mid, -32601, f"method {method!r} not found")
        name, args = params.get("name"), params.get("arguments")
        args = {} if args is None else args
        if not isinstance(name, str) or not isinstance(args, dict):
            return 200, {}, _rpc_err(mid, -32602, "tools/call: name (a string) and arguments (a JSON object)")
        if name not in TOOLS:
            return 200, {}, _rpc_err(mid, -32602, f"unknown tool {name!r}")
        if name not in OPEN and tok is None:
            return 200, {}, _rpc_ok(mid, _content({"ok": False, "error": PAIR_FIRST}, True))
        try:
            if name == "pair":
                out = self.pair(args.get("code", ""))
            else:
                sig = inspect.signature(TOOLS[name])
                bad = [k for k in args if k not in sig.parameters]
                if bad:
                    return 200, {}, _rpc_ok(mid, _content({"ok": False, "error": f"unknown arguments {bad}"}, True))
                out = TOOLS[name](**args)
                if name in ("run_studies", "measure_spectrum", "calibrate_si", "laser_check") and \
                        isinstance(out, dict) and out.get("request"):
                    self.requests += 1
        except Exception as exc:  # noqa: BLE001
            return 200, {}, _rpc_ok(mid, _content({"ok": False, "error": f"{name} failed: {type(exc).__name__}: "
                                                                       f"{exc}"[:2000]}, True))
        return 200, {}, _rpc_ok(mid, _content(out, isinstance(out, dict) and out.get("ok") is False))


def _content(out, is_error: bool) -> dict:
    if isinstance(out, dict) and "_image" in out:
        return {"content": [{"type": "image", "data": out["_image"], "mimeType": out["mime"]}], "isError": False}
    return {"content": [{"type": "text", "text": json.dumps(out, default=str)}], "isError": bool(is_error)}


def _rpc_ok(mid, result) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}, default=str).encode("utf-8")


def _rpc_err(mid, code: int, message: str) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}).encode("utf-8")


def run_console(port: int = NP.DEFAULT_PORT, link_host: str | None = None) -> int:
    """`ls6t session --no-window`: the line in the console; Enter for a new code; Ctrl-C ends the session."""
    try:
        s = Session(port, link_host)
    except (Refused, OSError, RuntimeError) as exc:
        print(f"ls6t session: {exc}", flush=True)
        return 1
    print(f"ls6t {__version__} session for {s.user} (until {_iso(s.expires)}; a running request keeps it open).")
    print("Lock the screen when you leave; do not log off (that ends your measurements).")
    print(f"\nType this line in the chat:\n\n    {s.line()}\n\n(the code is valid 5 minutes, once; press Enter for a "
          "new one; Ctrl-C ends the session)", flush=True)
    stop = threading.Event()

    def ticks():
        while not stop.is_set():
            if s.tick():
                print(f"\nThe session ended: {s.ended}", flush=True)
                stop.set()
                s.close()
                os._exit(0)
            stop.wait(1.0)
    threading.Thread(target=ticks, daemon=True).start()
    try:
        while not stop.is_set():
            input()
            s.new_code()
            print(f"\nNew line:\n\n    {s.line()}\n", flush=True)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        stop.set()
        s.close()
    print(f"The session ended ({s.ended}).", flush=True)
    return 0
