"""The operator panel in a browser (`ls6t panel --web`, `ls6t panel-feed`), tested without a browser: the JSON, the
key and Host refusals, an answer and a STOP through the HTTP calls, the feed through a local process."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from labspec_translator import api, config, panel as PN, profile as P, webpanel as WP
from labspec_translator import sim as S
from labspec_translator.bridge import Bridge

ROOT = Path(__file__).resolve().parents[1]


def _fake_request(waiting: dict | None = None) -> Path:
    """A request folder that looks running (as a runner leaves it), optionally waiting for the operator."""
    f = config.out_dir() / "run_29991231_235959_panel"
    f.mkdir(parents=True, exist_ok=True)
    (f / "request.json").write_text(json.dumps({"studies": ["s"], "created": time.time()}))
    (f / "studies.json").write_text(json.dumps({"s": {"kind": "spectrum"}}))
    (f / "state.json").write_text(json.dumps({"state": "running", "pid": os.getpid()}))
    if waiting:
        (f / "waiting.json").write_text(json.dumps(waiting))
    return f


def _http(srv, method, path, body=None, host=None, origin=None, xh=True, raw_body=None, length=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    h = {"Host": host or f"127.0.0.1:{srv.port}"}
    if xh and method == "POST":
        h["X-Ls6t"] = "1"                       # what the page sends
    if origin:
        h["Origin"] = origin
    data = raw_body
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    if length is not None:
        h["Content-Length"] = str(length)
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, raw


@pytest.fixture
def server():
    S.ensure(config.active_bridge_dir())
    src = PN.LocalSource(interval=0.2)
    srv = WP.PanelServer(src, 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    time.sleep(0.6)
    yield srv
    srv.shutdown()
    srv.server_close()
    src.close()


def test_state_json_is_what_the_page_shows():
    S.ensure(config.active_bridge_dir())
    s = PN.state()
    for k in ("bridge", "instrument", "request", "question", "warnings", "holder"):
        assert k in s, k
    assert s["bridge"]["running"] and s["instrument"].get("laser_nm")
    ps = PN.page_state(s)
    assert "_status" not in ps and json.dumps(ps)


def test_key_and_host_refused(server):
    k = server.key
    assert _http(server, "GET", f"/{k}/")[0] == 200
    st, raw = _http(server, "GET", f"/{k}/state")
    assert st == 200 and "instrument" in json.loads(raw)
    assert _http(server, "GET", f"/{k}/state", host=f"localhost:{server.port}")[0] == 200
    # wrong key, no key, another host (DNS rebinding), another port, a POST from another origin
    assert _http(server, "GET", f"/{k[:-1]}{'A' if k[-1] != 'A' else 'B'}/state")[0] == 403
    assert _http(server, "GET", "/state")[0] == 403
    assert _http(server, "GET", f"/{k}/state", host=f"evil.example:{server.port}")[0] == 403
    assert _http(server, "GET", f"/{k}/state", host="127.0.0.1:1")[0] == 403
    assert _http(server, "POST", f"/{k}/stop", {}, origin="http://evil.example")[0] == 403
    # audit, 3 Dec: without the page's header; a body that is not an object; a negative length
    assert _http(server, "POST", f"/{k}/stop", {}, xh=False)[0] == 403
    assert _http(server, "POST", f"/{k}/answer", [])[0] == 400
    assert _http(server, "POST", f"/{k}/answer", raw_body=b"{}", length=-1)[0] == 400
    assert server.key != WP.PanelServer(PN.LocalSource(interval=60), 0).key        # a new key at each start


def test_stop_and_answer_through_http(server):
    k = server.key
    # STOP: as ls6t cancel (the request's 'cancel' file)
    f = _fake_request()
    st, raw = _http(server, "POST", f"/{k}/stop", {})
    assert st == 200 and json.loads(raw)["ok"] and (f / "cancel").exists()
    (f / "cancel").unlink()
    # a question the request waits for: answers from the panel only with operator.panel_answers
    w = {"for": "operator", "verb": "confirm", "text": "ls6t: about to expose ... Continue?", "since": time.time(),
         "answer_in": "the ls6t panel or LabSpec", "choices": ["yes", "no"]}
    _fake_request(w)
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")      # the sim operator is away from LabSpec
    got = {}
    th = threading.Thread(target=lambda: got.update(Bridge().call("confirm", timeout_s=60, remote=1,
                                                                  text=w["text"])), daemon=True)
    th.start()
    time.sleep(1.0)
    s = json.loads(_http(server, "GET", f"/{k}/state")[1])
    q = s["question"]
    assert q and q["seq"] and not q["panel_answers"] and "panel_answers" in q["why_not_here"], q
    r = json.loads(_http(server, "POST", f"/{k}/answer", {"answer": "yes", "seq": q["seq"]})[1])
    assert not r["ok"] and "operator.panel_answers" in r["error"]
    assert api.profile_set("operator.panel_answers", "true")["ok"]
    time.sleep(0.5)
    q = json.loads(_http(server, "GET", f"/{k}/state")[1])["question"]
    assert q["panel_answers"], q
    r = json.loads(_http(server, "POST", f"/{k}/answer", {"answer": "yes", "seq": "0"})[1])
    assert not r["ok"] and "no longer" in r["error"]                    # another question's seq
    r = json.loads(_http(server, "POST", f"/{k}/answer", {"answer": "yes", "seq": q["seq"]})[1])
    assert r["ok"], r
    th.join(10)
    assert got.get("answer") == "yes" and got.get("answered_in") == "the ls6t panel", got
    api.profile_set("operator.panel_answers", "false")


def test_the_runner_asks_in_the_panel_when_enabled():
    """With operator.panel_answers the request's go-ahead goes to the bridge as a remote question (LabSpec shows it in
    a non-blocking window), waiting.json says it can be answered in the panel, and the panel's Yes lets it run."""
    from helpers import SETUP, run_inline
    assert api.profile_set("operator.panel_answers", "true")["ok"]
    S.ensure(config.active_bridge_dir())
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")      # the sim operator is away from LabSpec
    res = {}
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    th = threading.Thread(target=lambda: res.update(run_inline({"s": sp})), daemon=True)
    th.start()
    q = None
    for _ in range(200):
        q = PN.state(read_status=False)["question"]
        if q and q.get("seq"):
            break
        time.sleep(0.1)
    assert q and q["panel_answers"] and q["verb"] == "confirm", q
    r = PN.act({"op": "answer", "answer": "yes", "seq": q["seq"]})
    assert r["ok"], r
    th.join(90)
    s = res["studies"]["s"]
    assert s["reliable"] and s.get("ok", True), s.get("unreliable_because")
    log_ = (Path(res["request"]) / "runner.log").read_text()
    assert "-> confirm" in log_
    api.profile_set("operator.panel_answers", "false")


def test_feed_through_a_local_process():
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT)] + [p for p in sys.path if p])
    S.ensure(config.active_bridge_dir())
    argv = [sys.executable, "-m", "labspec_translator.cli", "panel-feed", "--interval", "0.3"]
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, cwd=str(ROOT))
    line = json.loads(p.stdout.readline())
    assert "state" in line and "instrument" in line["state"], line
    f = _fake_request()
    p.stdin.write(json.dumps({"op": "stop", "id": "a1"}) + "\n")
    p.stdin.flush()
    for _ in range(20):
        msg = json.loads(p.stdout.readline())
        if "reply" in msg:
            break
    assert msg["id"] == "a1" and msg["reply"]["ok"] and (f / "cancel").exists(), msg
    p.stdin.close()
    p.wait(10)
    assert p.returncode == 0                     # stdin closed (the SSH connection dropped): the feed ends
    # the remote source over that same process (as over ssh), reconnecting when it drops
    (f / "cancel").unlink()
    src = PN.RemoteSource("test-pc", argv=argv, retry_s=0.5)
    try:
        for _ in range(50):
            if src.get().get("connection", {}).get("ok"):
                break
            time.sleep(0.1)
        assert src.get()["connection"]["ok"] and "instrument" in src.get()
        r = src.act({"op": "stop"})
        assert r["ok"] and (f / "cancel").exists(), r
        with src._lk:
            src._proc.kill()
        for _ in range(30):
            c = src.get()["connection"]
            if not c["ok"]:
                break
            time.sleep(0.05)
        assert not c["ok"] and "reconnecting" in c["note"], c
        for _ in range(60):
            if src.get()["connection"].get("ok"):
                break
            time.sleep(0.1)
        assert src.get()["connection"]["ok"]                              # reconnected
    finally:
        src.close()


def test_the_panel_shows_the_held_shutter_while_labspec_is_busy(tmp_path, monkeypatch):
    """T9.53, 2 Dec: during a held series the session window read "Laser ? nm · shutter ? · grating ? ...": LabSpec
    could not be queried while the request held the bridge. The running request's set-up and the bridge's
    shutter_held fill it in."""
    from labspec_translator import panel as PN, status_ui as SU
    req = tmp_path / "run_29991231_235959_held"
    req.mkdir()
    (req / "studies.json").write_text(json.dumps({"s": {"kind": "series", "setup": {
        "laser_nm": 637.75, "grating": 1200, "filter": "1%", "objective": "x100_VIS"}}}))
    monkeypatch.setattr(SU, "collect", lambda **k: {"status": {"laser_nm": 532, "grating": 600},
                                                     "status_from": "the last read (the bridge is busy: acquire)",
                                                     "bridge": {"running": True, "shutter_held": "1"},
                                                     "request": {"request": req.name, "state": "running",
                                                                 "study": "s"}})
    monkeypatch.setattr(PN, "_active_request", lambda lock: req)
    ins = PN.state()["instrument"]
    assert ins["laser_nm"] == 637.75 and ins["grating"] == 1200 and ins["filter"] == "1%", ins
    assert ins["laser_shutter_label"] == f"held open by {req.name}" and "running request" in ins["from"], ins


def test_a_chatty_ssh_does_not_block_the_remote_panel():
    """Audit, 3 Dec: the SSH child's stderr was read only after its stdout ended; a long session writing to stderr
    would fill the pipe and block it. It is drained as it comes: a feed that writes 400 kB to stderr first still
    delivers its state."""
    import sys
    import time
    from labspec_translator import panel as PN
    code = ("import sys, json, time\n"
            "sys.stderr.write('x' * 400000 + '\\n'); sys.stderr.flush()\n"
            "print(json.dumps({'state': {'time': 1, 'instrument': {}}}), flush=True)\n"
            "time.sleep(30)\n")
    src = PN.RemoteSource("test", argv=[sys.executable, "-c", code], retry_s=60)
    try:
        t0 = time.time()
        while time.time() - t0 < 15 and not (src.get().get("connection") or {}).get("ok"):
            time.sleep(0.1)
        assert (src.get().get("connection") or {}).get("ok"), src.get()
    finally:
        src.close()


class _Var:
    def __init__(self, value=None):
        self.v = value

    def set(self, v):
        self.v = v

    def get(self):
        return self.v


class _W:
    """A stand-in tkinter widget: remembers its state (configure) for the buttons."""
    def __init__(self, *a, **k):
        self.state = k.get("state", "normal")
        self.text = k.get("text")

    def configure(self, **k):
        self.state = k.get("state", self.state)
        self.text = k.get("text", self.text)
        self.bg = k.get("bg", getattr(self, "bg", None))

    def __getattr__(self, name):
        return lambda *a, **k: None

    def winfo_width(self):
        return 800

    def winfo_height(self):
        return 300

    def winfo_reqwidth(self):
        return 100


def _status_window():
    import types
    from labspec_translator import status_ui as SU
    tk = types.SimpleNamespace(Tk=_W, StringVar=_Var, BooleanVar=_Var, Canvas=_W, Button=_W)
    ttk = types.SimpleNamespace(Frame=_W, LabelFrame=_W, Label=_W, Button=_W, Checkbutton=_W)
    return SU, SU.StatusWindow(tk, ttk, interval=2)


def test_the_status_window_answers_and_stops():
    """Nicola, 4 Dec (as phnt's window): `ls6t ui` has No / Yes and STOP. While it is open (status_window.json), a
    request asks in LabSpec's non-blocking window even with panel answers off, and its Yes lets the request run
    (answered in 'the ls6t status window'); STOP stops a running request at once."""
    from helpers import SETUP, run_inline
    import labspec_translator.runner_core as RC
    assert api.profile_set("operator.panel_answers", "false")["ok"]
    S.ensure(config.active_bridge_dir())
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")      # the sim operator is away from LabSpec
    SU, win = _status_window()
    win._tick()                                           # the window says it is open
    assert RC._status_window_open()
    res = {}
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    th = threading.Thread(target=lambda: res.update(run_inline({"s": sp})), daemon=True)
    th.start()
    snap = None
    for _ in range(200):
        snap = SU.collect(read_status=False)
        if (snap.get("question") or {}).get("seq"):
            break
        time.sleep(0.1)
    q = snap["question"]
    assert q and q["remote"] and "status window" in q["answer_in"] and not q["panel_answers"], q
    win._show(snap)
    assert win.b_yes.state == "normal" and win.b_no.state == "normal" and win.b_stop.state == "normal"
    assert win.answer("yes")["ok"]
    th.join(90)
    s = res["studies"]["s"]
    ga = (s.get("checks") or {}).get("go_ahead") or {}
    assert s["reliable"] and ga.get("answered_in") == "the ls6t status window", ga
    win._show(SU.collect(read_status=False))
    assert win.b_yes.state == "disabled" and win.b_stop.state == "disabled"
    # a question asked in LabSpec's own dialog: the window shows it, its buttons stay off, an answer is refused
    f = _fake_request({"for": "operator", "verb": "confirm", "text": "Go?", "since": time.time(),
                       "answer_in": "LabSpec"})
    snap = SU.collect(read_status=False)
    win._show(snap)
    assert win.b_yes.state == "disabled" and win.b_stop.state == "normal" and "LabSpec's dialog" in win.v_question.get()
    assert not PN.act({"op": "answer", "answer": "yes", "seq": "1", "by": "ui"})["ok"]
    r = win.stop()
    assert r["ok"] and json.loads((f / "cancel").read_text())["by"] == "STOP in the ls6t status window"
    (f / "state.json").write_text(json.dumps({"state": "cancelled"}))
    # closed: no longer a place to answer
    win._mark_closed()
    assert not RC._status_window_open()
    (config.active_bridge_dir() / "sim_remote_wait").unlink()


def test_stop_is_grey_without_a_request_and_a_stopped_bridges_start_is_marked():
    """Nicola, 7 Dec at the instrument: STOP, disabled, still looked red and pressable; *Bridge started* showed a
    stopped bridge's start (4 Dec) with nothing to say so."""
    SU, win = _status_window()
    snap = {"time": "2026-12-07 10:00:00", "translator": "x", "mode": "labspec",
            "bridge": {"running": False, "state": "stopped", "bridge_started": "2026-12-04 10:44:27"},
            "session": {}, "holder": None, "request": None, "question": None}
    win._show(snap)
    assert win.b_stop.state == "disabled" and win.b_stop.bg == SU.StatusWindow.STOP_OFF
    assert win.v_bridge["bstart"].get() == "2026-12-04 10:44:27  (at the bridge's last heartbeat)"
    snap["bridge"] = {"running": True, "state": "busy", "bridge_started": "2026-12-07 09:47:35"}
    snap["request"] = {"request": "run_x", "state": "running", "studies": ["s"]}
    win._show(snap)
    assert win.b_stop.state == "normal" and win.b_stop.bg == SU.StatusWindow.STOP_ON
    assert win.v_bridge["bstart"].get() == "2026-12-07 09:47:35"


# ---- the local servers on labt's web layer, and the page for other computers on labt's HTTPS server (labt step 6)

def _req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}"}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r, raw


def test_the_local_servers_use_labts_headers_and_body_rules():
    """The local panel and the admin page on lab_translator.web (http_util.py is gone): labt's response headers, a
    body over the limit 413 (not a truncated read), a body that is not an object 400, no X-Ls6t 403."""
    from lab_translator import adminpanel as LAP, web
    from labspec_translator.facility import FAC
    srv = WP.PanelServer(PN.LocalSource(interval=60), 0)
    adm = LAP.make_server(LAP.Local(FAC), "ls6t", "the Raman")           # labt's admin page (step 7)
    adm.port = adm.server_address[1]
    for s in (srv, adm):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        for s, get, post in ((srv, f"/{srv.key}/", f"/{srv.key}/stop"), (adm, f"/?k={adm.key}", f"/act?k={adm.key}")):
            r, _ = _req(s.port, "GET", get)
            assert r.status == 200
            for k, v in web.SECURITY_HEADERS.items():
                assert r.getheader(k) == v, (type(s).__name__, k)
            big = b"{" + b" " * 300000 + b"}"
            assert _req(s.port, "POST", post, big, {"X-Ls6t": "1", "Content-Type": "application/json"})[0].status == 413
            assert _req(s.port, "POST", post, b"[]", {"X-Ls6t": "1", "Content-Type": "application/json"})[0].status == 400
            assert _req(s.port, "POST", post, b"{}", {"Content-Type": "application/json"})[0].status == 403
    finally:
        for s in (srv, adm):
            s.shutdown()
            s.server_close()


class _Src:
    def __init__(self, st):
        self.st, self.acts = st, []

    def get(self):
        return self.st

    def act(self, a):
        self.acts.append(a)
        return {"ok": True}


def test_the_network_page_names_the_question_it_answers():
    """The page sends the seq of the question it showed; labt (.24) passes the body on: the panel answers that question
    only (the source refuses another seq); a notice is ok / cancel; the page polls labt's /view."""
    src = _Src({"question": {"seq": "12", "verb": "confirm"}})
    p = WP.NetPanel(src)
    p.answer("run_x", True, {"request": "run_x", "yes": True, "seq": "12"})
    p.answer("run_x", False, {"seq": 12})
    src.st = {"question": {"seq": "13", "verb": "notice"}}
    p.answer("run_x", True, {"seq": "13"})
    p.answer("run_x", True)                                     # no body (an older labt): no seq, so refused
    p.stop("run_x", {"request": "run_x"})
    assert src.acts == [{"op": "answer", "answer": "yes", "seq": "12"}, {"op": "answer", "answer": "no", "seq": "12"},
                        {"op": "answer", "answer": "ok", "seq": "13"}, {"op": "answer", "answer": "ok", "seq": None},
                        {"op": "stop"}]
    assert 'const STATE = "view"' in p.page() and 'const STATE = "state"' in WP.page() and "#" + '"' not in p.page()
    assert p.view({"have": "x"}) == src.st


@pytest.fixture
def net():
    pytest.importorskip("cryptography")
    from lab_translator import netpanel as LNP
    S.ensure(config.active_bridge_dir())
    src = PN.LocalSource(interval=0.2)
    srv = WP.network_server(src, 0, "127.0.0.1", bind="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.6)
    yield srv
    srv.shutdown()
    srv.server_close()
    LNP.clear_status(WP.net_dirs()[0])
    src.close()


def _https(srv, method, path, body=None, cookie=None, headers=None):
    import ssl
    ctx = ssl.create_default_context(cafile=srv.cert["cert"])
    c = http.client.HTTPSConnection("127.0.0.1", srv.port, context=ctx, timeout=15)
    h = {"Host": f"127.0.0.1:{srv.port}"}
    if cookie:
        h["Cookie"] = cookie
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r, raw


def _login(srv) -> str:
    a = WP.access()
    assert a["ok"] and a["fingerprint"] == srv.cert["fingerprint"], a
    assert "never open" in a["note"] and "netsh advfirewall" in a["note"]
    path = "/" + a["link"].split("/", 3)[3]
    r, _ = _https(srv, "GET", path)
    assert r.status == 303, r.status
    assert _https(srv, "GET", path)[0].status == 403                     # once
    return r.getheader("Set-Cookie").split(";")[0]


def test_the_page_for_other_computers_through_a_one_time_link(net, capsys):
    assert _https(net, "GET", "/view")[0].status == 401                  # nothing without the link
    cookie = _login(net)
    r, raw = _https(net, "GET", "/", cookie=cookie)
    assert r.status == 200 and b'const STATE = "view"' in raw and b"STOP" in raw
    s = json.loads(_https(net, "GET", "/view", cookie=cookie)[1])
    assert s["bridge"]["running"] and s["instrument"].get("laser_nm")
    # STOP from the page (as ls6t cancel): the page's header needed
    f = _fake_request()
    assert _https(net, "POST", "/stop", {}, cookie=cookie)[0].status == 403
    r, _ = _https(net, "POST", "/stop", {"request": f.name}, cookie=cookie, headers={"X-Ls6t": "1"})
    assert r.status == 200 and (f / "cancel").exists()
    # `ls6t panel-code` is the same link
    from labspec_translator import cli
    assert cli.main(["panel-code"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["link"].startswith(net.url)


def test_a_yes_from_the_page_for_other_computers_reaches_the_request(net):
    cookie = _login(net)
    assert api.profile_set("operator.panel_answers", "true")["ok"]
    w = {"for": "operator", "verb": "confirm", "text": "ls6t: about to expose ... Continue?", "since": time.time(),
         "answer_in": "the ls6t panel or LabSpec", "choices": ["yes", "no"]}
    f = _fake_request(w)
    (f / "runner.json").write_text(json.dumps({"time": time.time(), "pid": os.getpid()}))
    # the request holds the instrument while it waits (as a real one does): the panel's refresh then reads no status,
    # which would queue behind the question in the bridge
    from helpers import hold_lock
    held = hold_lock(f)
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")      # the sim operator is away from LabSpec
    got = {}
    th = threading.Thread(target=lambda: got.update(Bridge().call("confirm", timeout_s=60, remote=1,
                                                                  text=w["text"])), daemon=True)
    th.start()
    q = None
    for _ in range(50):
        q = json.loads(_https(net, "GET", "/view", cookie=cookie)[1]).get("question")
        if q and q.get("seq") and q.get("panel_answers"):
            break
        time.sleep(0.2)
    assert q and q["seq"] and q["panel_answers"], q
    hdr = {"X-Ls6t": "1"}
    # another question's seq (the page showed an older one): not taken, and the page is told why (labt .24)
    r, raw = _https(net, "POST", "/answer", {"request": f.name, "yes": True, "seq": "0"}, cookie=cookie, headers=hdr)
    assert r.status == 200 and json.loads(raw)["ok"] is False and "no longer" in json.loads(raw)["error"], raw
    time.sleep(1.0)
    assert not got
    r, raw = _https(net, "POST", "/answer", {"request": f.name, "yes": True, "seq": q["seq"]}, cookie=cookie,
                    headers=hdr)
    assert r.status == 200 and json.loads(raw)["ok"], raw
    th.join(10)
    assert got.get("answer") == "yes" and got.get("answered_in") == "the ls6t panel", got
    api.profile_set("operator.panel_answers", "false")
    held.release()


def test_panel_access_when_nothing_serves_the_page():
    from lab_translator import store
    a = WP.access()
    assert not a["ok"] and not a["running"] and "ls6t panel --web --network" in a["start"]
    assert "netsh advfirewall firewall add rule" in a["firewall_once"] and "localport=8643" in a["firewall_once"]
    d, codes = WP.net_dirs()
    assert not codes.exists()                                            # no code made
    store.write_json(d / "web.json", {"url": "https://x:8643/", "port": 8643, "fingerprint": "AA",
                                      "pid": 2 ** 22 + 12345})
    assert not WP.access()["ok"]                                         # web.json left by a server that ended


def test_the_firewall_command_is_the_admin_page_s(monkeypatch):
    """labt 2026.12.18.2: on the session's port, the same command as the admin page and the installer (the rule
    'ls6t session', every network, tied to the setup's Python, its earlier rules deleted first); on another port a
    rule for that port alone (never tied to the programs: that would delete the session's rules first)."""
    from lab_translator import tls
    progs = [r"C:\Program Files\ls6t\python\pythonw.exe", r"C:\Program Files\ls6t\python\python.exe"]
    monkeypatch.setattr(tls, "setup_programs", lambda *a, **k: progs)
    cmd = WP.firewall_command()
    assert cmd == tls.firewall_command("ls6t session", 8643, progs)
    assert cmd.count("profile=any") == 2 and "domain,private" not in cmd
    assert cmd.startswith(f'netsh advfirewall firewall delete rule name=all dir=in program="{progs[0]}"')
    other = WP.firewall_command(9443)
    assert other == tls.firewall_command("ls6t panel (network)", 9443) and "program=" not in other
    assert "profile=any" in other
