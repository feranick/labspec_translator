"""ci_session_check.py — the CI's end-to-end check of a per-machine install (user-mode brief, step 4), run with the
installed Python on the simulator (LS6T_MODE=sim):

    "C:\\Program Files\\ls6t\\python\\python.exe" tools\\ci_session_check.py

A session on port 8643 (as `ls6t session` starts it), the client paired with its line over real HTTPS (the
certificate checked against the line's fingerprint first), one spectrum through the session's tools (the go-ahead
answered as the person would), the session ended, and its end in the usage log. Prints one JSON line; exit 0 when
everything passed.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time


def main() -> int:
    os.environ.setdefault("LS6T_MODE", "sim")
    os.environ.setdefault("LABT_CLIENT_DIR", tempfile.mkdtemp(prefix="labt-client-"))
    # labt's session serving ls6t's tools, and labt-client (2026.12.09.6: the move onto labt)
    from lab_translator import client as CL
    from labspec_translator import __version__, config, facility as FA, facility_session as FS
    out: dict = {"version": __version__, "facility": str(config.facility_dir()), "user": FA.current_user(),
                 "access": FA.access().get("mode"), "steps": {}}
    ok = True

    def step(name, cond, detail=None):
        nonlocal ok
        out["steps"][name] = {"pass": bool(cond), **({"detail": detail} if detail is not None else {})}
        ok = ok and bool(cond)
        return bool(cond)

    if not step("facility_active", config.facility_active()):
        print(json.dumps(out))
        return 1
    try:
        s = FS._session(None, None)
        s.serve_in_background()         # labt's Session binds the port; it answers once served (as run_console does)
    except Exception as exc:  # noqa: BLE001
        step("session_started", False, f"{type(exc).__name__}: {exc}")
        print(json.dumps(out))
        return 1
    stop = threading.Event()

    def ticks():
        while not stop.is_set():
            s.tick()
            stop.wait(1.0)
    threading.Thread(target=ticks, daemon=True).start()
    try:
        line = s.line()
        host, code, fp = line.split()
        step("session_started", True, line.replace(code, "<code>"))
        try:
            import socket
            socket.getaddrinfo(host.rsplit(":", 1)[0], None)
        except OSError:
            # a CI machine whose own name does not resolve: the same server through the loopback
            host = "127.0.0.1:" + host.rsplit(":", 1)[1]
            out["paired_through"] = host
        cl = CL.Client()
        wrong = ("0" if fp[0] != "0" else "1") + fp[1:]
        r = cl.pair(host, code, wrong)
        step("wrong_fingerprint_refused", not r.get("ok") and "NOT sent" in str(r.get("error")), r.get("error"))
        r = cl.pair(host, code, fp)
        step("paired", r.get("ok"), {k: r.get(k) for k in ("user", "mode", "error") if r.get(k) is not None})
        names = [t["name"] for t in cl.tools()]
        step("tools_listed", "measure_spectrum" in names and "study_status" in names, len(names))
        res = cl.call("measure_spectrum", {"laser_nm": 532, "center_cm1": 520.7, "peak_cm1": 520.7,
                                           "exposure_s": 1, "accumulations": 1, "sample": "Si"})
        body = json.loads(res["content"][0]["text"])
        req = body.get("request")
        step("request_started", bool(req) and not res.get("isError"), body.get("error"))
        t0, state = time.time(), body
        while req and time.time() - t0 < 240:
            if state.get("awaiting_confirmation"):
                q = state["awaiting_confirmation"]
                cl.call("confirm", {"request": req, "answer": "yes", "question_id": q.get("question_id")})
            if state.get("done") or state.get("state") in ("done", "failed", "cancelled", "refused"):
                break
            r_ = cl.call("study_status", {"request": req, "wait_s": 20})
            state = json.loads(r_["content"][0]["text"])
        studies = state.get("studies") or {}
        st = next(iter(studies.values()), {}) if studies else {}
        pk = st.get("peaks_by_name") or st.get("peaks") or {}
        si = (pk.get("Si") or next(iter(pk.values()), {})) if isinstance(pk, dict) else (pk[0] if pk else {})
        step("request_done", state.get("state") == "done" or state.get("done"), state.get("state"))
        step("si_found", bool(si.get("ok")) and abs(float(si.get("position_cm1") or 0) - 520.7) < 5,
             si.get("position_cm1"))
    except Exception as exc:  # noqa: BLE001
        step("exception", False, f"{type(exc).__name__}: {exc}")
    finally:
        stop.set()
        s.end("ended by the CI check")
        s.close()
    rows = FA.read_usage(user=FA.current_user())
    step("session_in_usage_log", any(r.get("type") == "session" and r.get("outcome") == "ended by the CI check"
                                     for r in rows), len(rows))
    print(json.dumps(out, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
