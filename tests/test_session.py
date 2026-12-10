"""User mode, step 2: the facility session (sessions.py) over real HTTPS: /mcp (JSON-RPC, Streamable HTTP with JSON
responses), pairing (valid, reused, expired, 5 wrong tries), no token, a stale token (401), another account's
requests out of reach, one session at a time, the admin's end, the longest session held by a running request,
a request past the session's end refused without unsupervised runs, a running request outliving the session."""
import http.client
import json
import os
import ssl
import time
from pathlib import Path

import pytest

from helpers import SETUP
from labspec_translator import adminpanel as AP, api, config, facility as FA, profile as P, runner
from labspec_translator import sessions as SS
from labspec_translator import sim as S

pytest.importorskip("cryptography")
ME = FA.current_user()


@pytest.fixture
def fac(tmp_path, monkeypatch):
    home = Path(os.environ["LS6T_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    P.save(P.load())
    monkeypatch.setenv("LS6T_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    assert FA.init()["ok"]
    pol = json.loads(FA.policy_path().read_text())
    pol["admins"] = []
    pol["users"] = {ME: {"allowed": True, "kinds": ["spectrum", "calibration", "series"], "unsupervised": False,
                         "session_hours_max": 4}}
    assert FA.save_policy(pol, "test")["ok"]
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: False)
    assert FA.access()["mode"] == "user"
    S.ensure(config.active_bridge_dir())
    yield tmp_path / "facility"
    if FA.SESSION is not None:
        FA.SESSION.close()


@pytest.fixture
def sess(fac):
    s = SS.Session(port=0, link_host="127.0.0.1")
    yield s
    s.close()


def _rpc(s, method, params=None, token=None, host=None, ctype="application/json", origin=None, mid=1):
    ctx = ssl.create_default_context(cafile=s.server.tls["cert"])
    c = http.client.HTTPSConnection("127.0.0.1", s.port, context=ctx, timeout=60)
    h = {"Host": host or f"127.0.0.1:{s.port}", "Content-Type": ctype, "Accept": "application/json, text/event-stream"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if origin:
        h["Origin"] = origin
    msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if mid is not None:
        msg["id"] = mid
    c.request("POST", "/mcp", body=json.dumps(msg).encode(), headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, (json.loads(raw) if raw and r.getheader("Content-Type", "").startswith("application/json")
                      else raw)


def _call(s, name, args=None, token=None):
    st, msg = _rpc(s, "tools/call", {"name": name, "arguments": args or {}}, token=token)
    if st != 200 or "error" in msg:
        return st, msg
    res = msg["result"]
    item = res["content"][0]
    return st, (json.loads(item["text"]) if item["type"] == "text" else item) | {"_isError": res["isError"]}


def _pair(s):
    s.new_code()
    st, r = _call(s, "pair", {"code": s.code})
    assert st == 200 and r["ok"], r
    return r["token"]


def test_line_initialize_and_tools(sess):
    line = sess.line()
    host, code, fp = line.split()
    assert host == f"127.0.0.1:{sess.port}" and len(code) == 9 and code[4] == "-"
    assert fp.replace("-", "") == sess.fingerprint.replace(":", "")[:16] and len(fp) == 19
    st, msg = _rpc(sess, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "t", "version": "0"}})
    assert st == 200 and msg["result"]["serverInfo"]["name"] == "ls6t-session"
    assert "Never guess" in msg["result"]["instructions"]
    assert _rpc(sess, "notifications/initialized", mid=None)[0] == 202
    st, msg = _rpc(sess, "tools/list")
    names = {t["name"] for t in msg["result"]["tools"]}
    assert {"pair", "study_format", "run_studies", "study_status", "confirm", "panel_access", "get_image"} <= names
    assert not names & {"snapshot", "hardware_test", "run_benchmarks", "get_inputs"}
    rs = [t for t in msg["result"]["tools"] if t["name"] == "run_studies"][0]["inputSchema"]
    assert rs["required"] == ["studies"] and rs["properties"]["wait_s"]["type"] == "number"
    # refusals at the HTTP level: another Host, not JSON (a form on another site), another Origin, GET
    assert _rpc(sess, "ping", host=f"evil.example:{sess.port}")[0] == 403
    assert _rpc(sess, "ping", ctype="text/plain")[0] == 415
    assert _rpc(sess, "ping", origin="https://evil.example")[0] == 403
    ctx = ssl.create_default_context(cafile=sess.server.tls["cert"])
    c = http.client.HTTPSConnection("127.0.0.1", sess.port, context=ctx, timeout=10)
    c.request("GET", "/mcp", headers={"Host": f"127.0.0.1:{sess.port}"})
    assert c.getresponse().status == 405
    c.close()


def test_pairing(sess):
    # before pairing: study_format answers, everything else says to pair first
    st, r = _call(sess, "study_format")
    assert st == 200 and r["status"]["facility"]["mode"] == "user"
    st, r = _call(sess, "jobs")
    assert r["_isError"] and r["error"].startswith("pair first")
    # 5 wrong tries, then the right code is refused too
    good = sess.code
    bad = ("A" if good[0] != "A" else "B") + good[1:]
    for _ in range(SS.MAX_WRONG):
        assert not _call(sess, "pair", {"code": bad})[1]["ok"]
    r = _call(sess, "pair", {"code": good})[1]
    assert not r["ok"] and "too many wrong codes" in r["error"]
    # expired
    sess.new_code()
    sess._code["expires"] = time.time() - 1
    assert "expired" in _call(sess, "pair", {"code": sess.code})[1]["error"]
    # valid (dashes and case do not matter), then used
    sess.new_code()
    typed = (sess.code[:4] + "-" + sess.code[4:]).lower()
    r = _call(sess, "pair", {"code": typed})[1]
    assert r["ok"] and r["user"] == ME and r["token"] and r["mode"] == "user"
    tok = r["token"]
    assert "used already" in _call(sess, "pair", {"code": typed})[1]["error"]
    assert tok not in SS.session_path().read_text() and SS.current()["paired"]
    st, r = _call(sess, "jobs", token=tok)
    assert st == 200 and not r["_isError"] and "requests" in json.dumps(r) or "jobs" in json.dumps(r)
    # a new pairing replaces the previous chat's token: the old one gets 401
    tok2 = _pair(sess)
    st, msg = _call(sess, "jobs", token=tok)
    assert st == 401 and "pair again" in msg["error"]["message"]
    assert _call(sess, "jobs", token=tok2)[0] == 200
    assert _call(sess, "jobs", token="forged")[0] == 401


def test_only_the_accounts_own_requests(sess, tmp_path):
    tok = _pair(sess)
    other = tmp_path / "other_account_runs" / "run_29991231_235959_x"
    other.mkdir(parents=True)
    (other / "request.json").write_text("{}")
    (other / "data.txt").write_text("secret")
    st, r = _call(sess, "study_status", {"request": str(other)}, token=tok)
    assert r["_isError"] and "not a request under" in r["error"]
    assert _call(sess, "get_file", {"path": str(other / "data.txt")}, token=tok)[1]["_isError"]
    # the shared folder (policy, usage of every account) is not reachable either
    assert _call(sess, "get_file", {"path": str(FA.policy_path())}, token=tok)[1]["_isError"]
    assert _call(sess, "instrument", {"action": "set"}, token=tok)[1]["_isError"]


def test_one_session_at_a_time_and_who_has_it(fac):
    write = {"user": "LAB\\other", "pid": os.getppid(), "started": time.time(), "started_at": "2026-12-01T10:00:00",
             "expires_at": "2026-12-01T14:00:00", "contact": "other@lab.example"}
    SS.session_path().write_text(json.dumps(write))
    with pytest.raises(SS.Refused) as e:
        SS.Session(port=0, serve=False)
    assert "LAB\\other has the Raman" in str(e.value) and "14:00" in str(e.value) and "other@lab" in str(e.value)
    # a stale entry (its process gone) is cleared, with a usage line
    write["pid"] = 2 ** 22 + 12345
    SS.session_path().write_text(json.dumps(write))
    s = SS.Session(port=0, serve=False)
    assert s.user == ME and SS.current()["user"] == ME
    assert any(r.get("type") == "session" and "without closing" in r["outcome"] for r in FA.read_usage())
    s.end()
    # another account's request holds the instrument
    runner.write_json(runner.lock_path(), {"request": "x", "pid": os.getpid(), "time": time.time(),
                                           "user": "LAB\\other"})
    with pytest.raises(SS.Refused) as e:
        SS.Session(port=0, serve=False)
    assert "LAB\\other's request is running" in str(e.value)
    runner.lock_path().unlink()
    # not allowed
    pol = json.loads(FA.policy_path().read_text())
    pol["users"][ME]["allowed"] = False
    FA.policy_path().write_text(json.dumps(pol))
    with pytest.raises(SS.Refused) as e:
        SS.Session(port=0, serve=False)
    assert "not allowed" in str(e.value)


def test_admin_ends_the_session(sess, monkeypatch):
    tok = _pair(sess)
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())          # the admin, elevated
    d = AP.data()
    assert d["session"]["user"] == ME and d["session"]["paired"]
    r = AP.act({"op": "end_session", "stop_request": False})
    assert r["ok"], r
    for _ in range(20):
        if sess.tick():
            break
        time.sleep(0.1)
    assert sess.ended.startswith("ended by the admin")
    assert _call(sess, "jobs", token=tok)[0] == 401
    assert SS.current() is None
    rows = [r for r in FA.read_usage() if r.get("type") == "session"]
    assert rows and rows[0]["outcome"].startswith("ended by the admin")


def test_the_longest_session_waits_for_a_running_request(sess):
    now = time.time()
    sess.expires = now - 1
    # this account's request runs: the session stays
    f = config.out_dir() / "run_29991231_235959_long"
    f.mkdir(parents=True)
    (f / "request.json").write_text("{}")
    (f / "state.json").write_text(json.dumps({"state": "running", "pid": os.getpid()}))
    runner.write_json(runner.lock_path(), {"request": str(f), "pid": os.getpid(), "time": now, "user": ME})
    assert sess.tick(now) is None and "running request ends" in sess.info()["until"]
    # it ends: a grace period to fetch the results, then the session ends
    runner.lock_path().unlink()
    (f / "state.json").write_text(json.dumps({"state": "done"}))
    assert sess.tick(now + 1) is None and sess.grace_until == pytest.approx(now + 1 + SS.GRACE_S)
    assert sess.tick(now + 10) is None
    assert sess.tick(now + SS.GRACE_S + 5) == "the longest session for this account ended"


def test_runs_within_the_session_and_outliving_it(sess):
    tok = _pair(sess)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    series = {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP),
              "acquire": {"center_cm1": 520.7, "exposure_s": 30, "accumulations": 10},
              "series": {"count": 10, "interval_s": 0}}
    # without unsupervised runs: a request past the session's end is refused
    sess.expires = time.time() + 60
    st, r = _call(sess, "run_studies", {"studies": {"long": series}, "wait_s": 0}, token=tok)
    assert r["ok"] is False and "facility session" in json.dumps(r) and "unsupervised" in json.dumps(r), r
    # a short one runs, and its runner outlives the session (ended at once)
    sess.expires = time.time() + 3600
    st, r = _call(sess, "run_studies", {"studies": {"s": sp}, "wait_s": 0}, token=tok)
    assert st == 200 and r.get("request"), r
    sess.end("ended at the Raman")
    assert _call(sess, "study_status", {"request": r["request"]}, token=tok)[0] == 401
    done = api.status(r["request"], wait_s=120)
    assert done["state"] == "done" and done["studies"]["s"]["reliable"], done.get("studies")
    rows = FA.read_usage()
    assert any(x.get("type") == "request" and x["request"] == Path(r["request"]).name for x in rows)
    assert any(x.get("type") == "session" and x["requests"] == 1 for x in rows)


def test_the_window_logic_with_a_stand_in_tk(sess):
    """No display here: tkinter replaced by mocks, to run the window's code (layout, refresh, answers, codes)."""
    from unittest import mock
    from labspec_translator import sessionui as SU
    tk, ttk = mock.MagicMock(), mock.MagicMock()
    w = SU.SessionWindow(tk, ttk, sess)
    w.refresh()
    w.new_code()
    assert w.line_var.set.call_args[0][0] == sess.line()
    w.answer("yes")                                           # no question waiting: refused, said in the window
    w.copy()
    w.root.clipboard_append.assert_called_with(sess.line())
    import importlib.util
    if importlib.util.find_spec("segno") is not None:
        assert tk.PhotoImage.called                               # the QR code (segno)


def test_console_session(fac, tmp_path):
    """`ls6t session --no-window`: the line in the console; stdin closed ends the session (and its usage line)."""
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(root)] + [p for p in sys.path if p])
    p = subprocess.run([sys.executable, "-m", "labspec_translator.cli", "session", "--no-window", "--port", "0",
                        "--network-host", "raman-pc.lab.example"], input="", capture_output=True, text=True,
                       env=env, cwd=str(root), timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "Type this line in the chat" in p.stdout and "raman-pc.lab.example:" in p.stdout, p.stdout
    assert "do not log off" in p.stdout and "The session ended" in p.stdout
    assert SS.current() is None


def test_a_user_sees_no_other_accounts_details(sess):
    """jobs and study_format: another account's request is named by its account, not its folder; only this
    account's refused calls; no instrument action log."""
    tok = _pair(sess)
    runner.write_json(runner.lock_path(), {"request": r"C:\Users\other\ls6t_runs\run_x", "pid": os.getpid(),
                                           "time": time.time(), "user": "LAB\\other"})
    api.log_rejected("run_studies", {"x": 1}, ["mine"])
    rows = Path(config.home() / "rejected_log.jsonl")
    with open(rows, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"tool": "run_studies", "errors": ["theirs"], "user": "LAB\\other"}) + "\n")
    j = _call(sess, "jobs", token=tok)[1]
    assert j["instrument_busy"] == "another account's request (LAB\\other)" and "instrument_actions" not in j
    assert [r["errors"] for r in j["rejected_calls"]] == [["mine"]]
    st = _call(sess, "study_format", token=tok)[1]["status"]
    assert "other\\ls6t_runs" not in json.dumps(st) and "LAB\\\\other" in json.dumps(st)
    runner.lock_path().unlink()


def test_the_python_client(sess, tmp_path, monkeypatch):
    """`ls6t client` (stdio, as the chat app runs it): only pair before pairing; a wrong fingerprint sends no code;
    pairing, the PC's tools listed and forwarded; the token kept across a restart; a 401 drops it; an unreachable PC
    is one plain message."""
    from labspec_translator import client as CL
    monkeypatch.setenv("LS6T_CLIENT_DIR", str(tmp_path / "client"))
    host, code, fp = sess.line().split()
    cl = CL.Client()
    names = [t["name"] for t in cl.tools()]                        # the PC's tools are listed before pairing too
    assert names[:2] == ["pair", "check_connection"] and "study_format" in names, names
    r = json.loads(cl.call("jobs", {})["content"][0]["text"])
    assert r["error"].startswith("pair first")
    wrong = ("0" if fp[0] != "0" else "1") + fp[1:]
    r = cl.pair(host, code, wrong)
    assert not r["ok"] and "NOT sent" in r["error"] and sess.code_left_s() > 0       # the code still unused
    r = cl.pair(host, code.lower(), fp)
    assert r["ok"] and r["user"] == ME, r
    names = [t["name"] for t in cl.tools()]
    assert names[0] == "pair" and "run_studies" in names and names.count("pair") == 1
    assert (tmp_path / "client" / "tools.json").exists()            # kept for the next start
    res = cl.call("jobs", {})
    assert not res["isError"] and "requests" in json.loads(res["content"][0]["text"])
    cl2 = CL.Client()                                              # an app restart: the token is kept
    assert cl2.paired() and not cl2.call("jobs", {})["isError"]
    assert (tmp_path / "client" / "pins.json").exists()
    sess.end("ended at the Raman")
    res = cl2.call("jobs", {})
    assert res["isError"] and "pair again" in res["content"][0]["text"] and not cl2.paired()
    bad = CL.Client()
    r = bad.pair("127.0.0.1:1", code, fp)
    assert not r["ok"] and r["error"].startswith("cannot reach the Raman PC at 127.0.0.1:1: on campus or VPN?")


def test_the_client_over_stdio(sess, tmp_path):
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LS6T_CLIENT_DIR=str(tmp_path / "c2"))
    env["PYTHONPATH"] = os.pathsep.join([str(root)] + [p for p in sys.path if p])
    host, code, fp = sess.line().split()
    p = subprocess.Popen([sys.executable, "-m", "labspec_translator.cli", "client"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, env=env, cwd=str(root))

    def ask(mid, method, params=None):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}) + "\n")
        p.stdin.flush()
        while True:
            m = json.loads(p.stdout.readline())
            if m.get("id") == mid:
                return m

    init = ask(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert init["result"]["serverInfo"]["name"] == "ls6t-client"
    assert [t["name"] for t in ask(2, "tools/list")["result"]["tools"]][:2] == ["pair", "check_connection"]
    r = ask(3, "tools/call", {"name": "pair", "arguments": {"address": host, "code": code, "fingerprint": fp}})
    assert json.loads(r["result"]["content"][0]["text"])["ok"]
    assert "study_format" in [t["name"] for t in ask(4, "tools/list")["result"]["tools"]]
    p.stdin.close()
    p.wait(10)


def test_the_shipped_tool_list_is_the_sessions():
    """client_tools.json (what the client lists before pairing) is the session's own list: regenerate it with
    sessions.tool_list() when a tool changes."""
    from labspec_translator import client as CL
    shipped = json.loads(CL.SHIPPED_TOOLS.read_text(encoding="utf-8"))
    assert shipped == [t for t in SS.tool_list() if t["name"] not in ("pair", "check_connection")]


def test_check_connection_needs_no_code(sess, tmp_path, monkeypatch):
    """check_connection (and `python -m labspec_translator.client check ADDRESS`): the PC's fingerprint as the window
    shows it, and a wrong one refused with nothing sent; the code stays unused (T9.46 without editing a line)."""
    from labspec_translator import client as CL
    monkeypatch.setenv("LS6T_CLIENT_DIR", str(tmp_path / "client"))
    host, code, fp = sess.line().split()
    cl = CL.Client()
    r = json.loads(cl.call("check_connection", {"address": host})["content"][0]["text"])
    assert r["ok"] and r["fingerprint"] == fp and r["wrong_fingerprint_refused"], r
    assert r["sent_with_the_wrong_fingerprint"] == "nothing" and r["wrong_fingerprint_tried"] != fp
    assert sess.code_left_s() > 0 and not cl.paired()
    assert CL.main(["check", host]) == 0
    r = cl.check("127.0.0.1:1")
    assert not r["ok"] and "Is 'ls6t session' running there?" in r["error"]


def test_a_refusal_says_why():
    """The PC's reason, not "unexpected answer (HTTP 401)"; the network panel answering instead of a session is
    named (2026-12-02: the panel held port 8643)."""
    from labspec_translator import client as CL
    t = CL._refusal("pc:8643", 401, {"ok": False, "error": "no session: open the panel with the link from the chat"})
    assert "no ls6t session runs there" in t and "network panel" in t
    assert CL._refusal("pc:8643", 403, {"error": {"code": 1, "message": "forbidden"}}) == \
        "pc:8643 refused (HTTP 403): forbidden"
    assert CL._refusal("pc:8643", 500, {}) == "unexpected answer from pc:8643 (HTTP 500)"


def test_a_silent_pc_after_pairing_says_pair_again(tmp_path, monkeypatch):
    """An ended session closes its port and the PC's firewall stays silent: with a token held, the client says the
    session has probably ended and to pair again, after a short connection timeout (T9.46, 2 Dec: "on campus or
    VPN?" after a full timeout)."""
    from labspec_translator import client as CL
    monkeypatch.setenv("LS6T_CLIENT_DIR", str(tmp_path / "client"))
    assert CL.CONNECT_S <= 10
    cl = CL.Client()
    cl.state = {"address": "127.0.0.1:1", "token": "t"}
    r = json.loads(cl.call("jobs", {})["content"][0]["text"])
    assert "the session has probably ended" in r["error"] and "pair again" in r["error"], r
    assert cl.paired()                                  # kept: a network blip must not unpair the chat


def test_a_session_refuses_a_port_in_use(fac, monkeypatch):
    """A session does not start on a port something else listens on: it says who has it (T9.46, 2 Dec)."""
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        with pytest.raises(SS.Refused) as ei:
            SS.Session(s.getsockname()[1])
    finally:
        s.close()
    assert "is in use by another program" in str(ei.value) and "close it first" in str(ei.value)


def test_a_request_that_outlived_its_session_says_so(sess):
    """T9.53, 2 Dec: a series ran on after its session ended and nothing in the result said so. The runner keeps the
    session it started in; at its end, when that session is gone, the request's state and each study's result say
    when it ended and how (from the usage log)."""
    from labspec_translator import runner_core as RC
    se0 = RC._session_now()
    assert se0 and se0["pid"] == os.getpid() and se0["started_at"], se0
    assert RC._session_outlived(se0) is None                     # still open
    sess.end("ended at the Raman")
    o = RC._session_outlived(se0)
    assert o and o["how"] == "ended at the Raman" and o["ended"], o
    assert o["note"].startswith("the session this request started in ended at ") and "ran on to its end" in o["note"]


def test_a_name_that_does_not_resolve_is_the_network(tmp_path, monkeypatch):
    """T9.53, 2 Dec: [Errno 8] (the PC's name not resolved) led with "the session has probably ended"."""
    from labspec_translator import client as CL
    monkeypatch.setenv("LS6T_CLIENT_DIR", str(tmp_path / "client"))
    cl = CL.Client()
    cl.state = {"address": "no-such-raman.invalid:8643", "token": "t"}
    r = json.loads(cl.call("jobs", {})["content"][0]["text"])
    assert r["error"].startswith("cannot find the Raman PC's name") and "probably ended" not in r["error"], r


def test_an_older_cached_tool_list_gains_the_new_tools(tmp_path, monkeypatch):
    """T9.55, 2 Dec: the paired-before client listed its cached tools without reanalyse until it paired again."""
    from labspec_translator import client as CL
    monkeypatch.setenv("LS6T_CLIENT_DIR", str(tmp_path / "client"))
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "tools.json").write_text(json.dumps([{"name": "study_format", "description": "old"}]))
    names = [t["name"] for t in CL.known_tools()]
    assert names[0] == "study_format" and "reanalyse" in names and names.count("study_format") == 1


def test_the_admins_end_has_a_file_of_its_own(sess, monkeypatch):
    """Audit, 3 Dec: `end_requested` written into session.json could be lost when the session rewrote that file
    between its own read and write. The admin page (and the installer) write session_end.json, which only the session
    reads and removes; a stale one for another session is ignored and cleared; the older way still works."""
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    assert AP.act({"op": "end_session", "stop_request": False})["ok"]
    e = json.loads(SS.end_request_path().read_text())
    assert e["pid"] == os.getpid() and e["by"] == ME
    assert "end_requested" not in json.loads(SS.session_path().read_text())
    sess._write()                                            # the session's own rewrite no longer drops it
    assert sess.tick() and sess.ended.startswith(f"ended by the admin {ME}") and not SS.end_request_path().exists()


def test_a_stale_end_request_is_not_for_a_new_session(fac):
    SS.request_end("LAB\\admin", pid=999999)                  # left by an earlier session's end
    s = SS.Session(port=0, link_host="127.0.0.1")
    try:
        assert not SS.end_request_path().exists() and s.tick() is None
        SS.request_end("LAB\\admin", pid=999999)              # another session's: ignored
        assert s.tick() is None
        # the older way (an admin page or installer of an earlier version): end_requested in session.json
        cur = json.loads(SS.session_path().read_text())
        cur["end_requested"] = {"by": "(the ls6t installer, for an update)"}
        SS.session_path().write_text(json.dumps(cur))
        assert s.tick() == "ended by the admin (the ls6t installer, for an update)"
    finally:
        s.close()


def test_malformed_calls_get_an_answer(sess):
    """Audit, 3 Dec: /mcp is reachable before any token; params or arguments that are not objects got a dropped
    connection (an AttributeError), not a JSON-RPC error."""
    ctx = ssl.create_default_context(cafile=sess.server.tls["cert"])
    for msg in ({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": []},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": "x"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "pair", "arguments": []}},
                {"jsonrpc": "2.0", "id": 4, "method": 5}):
        c = http.client.HTTPSConnection("127.0.0.1", sess.port, context=ctx, timeout=10)
        c.request("POST", "/mcp", body=json.dumps(msg).encode(),
                  headers={"Host": f"127.0.0.1:{sess.port}", "Content-Type": "application/json"})
        r = c.getresponse()
        body = json.loads(r.read())
        c.close()
        assert r.status == 200 and body["error"]["code"] == -32602 and body["id"] == msg["id"], body
    # a negative length is refused, not read until the connection closes
    c = http.client.HTTPSConnection("127.0.0.1", sess.port, context=ctx, timeout=10)
    c.putrequest("POST", "/mcp", skip_host=True)
    for k, v in (("Host", f"127.0.0.1:{sess.port}"), ("Content-Type", "application/json"), ("Content-Length", "-1")):
        c.putheader(k, v)
    c.endheaders()
    assert c.getresponse().status == 400
    c.close()


def test_a_wrong_code_does_not_hold_the_session(sess):
    """Audit, 3 Dec: the half-second pause after a wrong code was taken while holding the session's lock: every
    token check waited. It now waits outside it."""
    import threading
    bad = ("A" if sess.code[0] != "A" else "B") + sess.code[1:]
    th = threading.Thread(target=sess.pair, args=(bad,))
    th.start()
    time.sleep(0.05)
    t0 = time.time()
    assert sess.token_ok("nope") is False and sess.code_left_s() > 0
    assert time.time() - t0 < 0.2
    th.join()


def test_the_client_says_a_bad_address_and_pins_by_host_and_port(sess, tmp_path, monkeypatch):
    """Audit, 3 Dec: an address with a port that is not a number raised a ValueError out of pair and check; the pins
    were kept under the address as typed (https://pc:8643/ and pc:8643 twice)."""
    from labspec_translator import client as CL
    monkeypatch.setenv("LS6T_CLIENT_DIR", str(tmp_path / "client"))
    cl = CL.Client()
    assert "not an address" in cl.pair("raman-pc:abc", "K7QM3XRA", "3AF9C046B2BF E618")["error"]
    assert "not an address" in cl.check("raman-pc:abc")["error"]
    host, code, fp = sess.line().split()
    r = cl.pair(f"https://{host}/", code, fp)
    assert r["ok"], r
    pins = json.loads((tmp_path / "client" / "pins.json").read_text())
    assert list(pins) == [host.lower()], pins
    assert cl.check(host)["pinned_here"] is True
