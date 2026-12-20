"""The facility session through labt (ADOPTING_LABT steps 4-5, 2026.12.09.6): labt's Session serves ls6t's own MCP
tools over real HTTPS with this account's limits; ls6t's parts: a request names its session and is checked against
its end, another account's requests and the facility folder out of reach, the instrument status only, waits capped,
the admin's end, a request that outlived its session, ls6t's part of the session window (facility_session.Panel), the
console session. labt's own tests cover pairing, codes, tokens and the HTTP checks."""
import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from helpers import SETUP, hold_lock
from labspec_translator import api, config, facility as FA, facility_session as FS
from labspec_translator import profile as P, runner
from labspec_translator import sim as S
from labspec_translator.labt_instrument import INSTRUMENT
from lab_translator.facility import norm

pytest.importorskip("cryptography")
sessions = pytest.importorskip("lab_translator.sessions")
try:                    # a session serves ls6t's MCP tools: the SDK (the Linux CI job runs without it)
    from labspec_translator import mcp_server as M
except ImportError:
    M = None


def _need_mcp():
    if M is None:
        pytest.skip("the MCP SDK is not installed: a session serves ls6t's MCP tools")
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
                         "session_hours_max": 4, "limits": {"acq_s_max": 10}}}
    assert FA.save_policy(pol, "test")["ok"]
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: False)
    assert FA.access()["mode"] == "user"
    S.ensure(config.active_bridge_dir())
    monkeypatch.setattr(sessions, "END_ANSWER_S", 0.1)
    monkeypatch.setattr(INSTRUMENT, "port", 0)
    yield tmp_path / "facility"
    s = sessions.active()
    if s is not None:
        s.end("test over")
        s.close(wait=False)
        _close_panel(s)


@pytest.fixture
def sess(fac):
    _need_mcp()
    s = FS._session(None, "127.0.0.1")
    s.serve_in_background()
    yield s
    if not s.ended:
        s.end("test over")
    s.close(wait=False)
    _close_panel(s)


def _close_panel(s):
    """The session's browser panel's refresh thread (its LocalSource), which a session's process ends with."""
    p = getattr(getattr(s, "server", None), "panel", None)
    if p is not None:
        p.close()


def _rpc(s, method, params=None, token=None, mid=1):
    req = urllib.request.Request(f"https://127.0.0.1:{s.port}/mcp", method="POST",
                                 data=json.dumps({"jsonrpc": "2.0", "id": mid, "method": method,
                                                  "params": params or {}}).encode(),
                                 headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{s.port}",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def _call(s, name, args=None, token=None):
    st, msg = _rpc(s, "tools/call", {"name": name, "arguments": args or {}}, token=token)
    if st != 200 or "error" in msg:
        return st, msg
    res = msg["result"]
    item = res["content"][0]
    if item["type"] != "text":
        return st, {"_content": res["content"], "_isError": res.get("isError", False)}
    try:
        body = json.loads(item["text"])
    except ValueError:
        body = {"error": item["text"]}
    if not isinstance(body, dict):
        body = {"value": body}
    return st, body | {"_isError": res.get("isError", False)}


def _pair(s):
    s.new_code()
    st, r = _call(s, "pair", {"code": s.code})
    assert st == 200 and r["ok"], r
    return r["token"]


def test_a_session_serves_ls6ts_tools_with_the_users_limits(sess):
    """The step 4 check (as dsxt's): ls6t's tools through labt's /mcp; this account's cap refuses; a request within
    it runs, counts in the session and names it."""
    st, msg = _rpc(sess, "initialize", {"protocolVersion": "2025-06-18"})
    init = msg["result"]
    assert init["serverInfo"]["name"] == "ls6t-session" and "labspec-translator" in init["instructions"]
    tools = _rpc(sess, "tools/list")[1]["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names[0] == "pair" and set(M.USER_TOOLS) <= set(names), names
    assert not set(names) & {"snapshot", "hardware_test", "run_benchmarks", "get_inputs"}
    by = {t["name"]: t for t in tools}
    assert by["run_studies"]["inputSchema"]["required"] == ["studies"]
    assert f"(<= {sessions.TOOL_WAIT_S:g}) s" in by["run_studies"]["description"]
    assert "only action 'status'" in by["instrument"]["description"]
    # before pairing: study_format answers (this account's kinds and limits), the rest says pair first
    st, r = _call(sess, "study_format")
    assert st == 200 and r["status"]["facility"]["mode"] == "user"
    assert _call(sess, "jobs")[1]["error"].startswith("pair first")
    tok = _pair(sess)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP), "acquire": {"center_cm1": 520.7}}
    r = _call(sess, "run_studies", {"studies": {"s": {**sp, "acquire": {**sp["acquire"], "exposure_s": 30}}},
                                    "wait_s": 0}, token=tok)[1]
    assert r["ok"] is False and "exposure" in json.dumps(r), r
    assert sess.requests == 0
    r = _call(sess, "run_studies", {"studies": {"s": {**sp, "acquire": {**sp["acquire"], "exposure_s": 0.2}}},
                                    "wait_s": 0}, token=tok)[1]
    assert r.get("request"), r
    assert sess.requests == 1 and sess.request == Path(r["request"]).name
    req = json.loads((Path(r["request"]) / "request.json").read_text())
    assert req["session"]["id"] == sess.id and req["session"]["user"] == ME
    done = api.status(r["request"], wait_s=120)
    assert done["state"] == "done", done.get("state")


def test_only_the_accounts_own_requests(sess, tmp_path):
    tok = _pair(sess)
    other = tmp_path / "other_account_runs" / "run_29991231_235959_x"
    other.mkdir(parents=True)
    (other / "request.json").write_text("{}")
    (other / "data.txt").write_text("secret")
    r = _call(sess, "study_status", {"request": str(other)}, token=tok)[1]
    assert "not a request under" in json.dumps(r), r
    assert "secret" not in json.dumps(_call(sess, "get_file", {"path": str(other / "data.txt")}, token=tok)[1])
    # the shared folder (policy, usage of every account) is not reachable either
    r = _call(sess, "get_file", {"path": str(FA.policy_path())}, token=tok)[1]
    assert "users" not in r and (r.get("_isError") or r.get("ok") is False or r.get("error")), r


def test_the_instrument_is_status_only_in_a_session(sess):
    tok = _pair(sess)
    r = _call(sess, "instrument", {"action": "set", "laser_nm": 532}, token=tok)[1]
    assert "not available to a facility user or in a facility session" in json.dumps(r), r
    r = _call(sess, "instrument", {"action": "status"}, token=tok)[1]
    assert "not available" not in json.dumps(r)


def test_waits_are_capped_in_a_session(sess):
    assert M._in_session() and M._wait(90) == sessions.TOOL_WAIT_S
    assert M._flat_wait() == {"wait_total_s": sessions.TOOL_WAIT_S}
    sess.end("ended at the Raman")
    assert not M._in_session() and M._wait(90) == 50.0 and M._flat_wait() == {}


def test_panel_access_in_a_session_opens_ls6ts_page(sess):
    """The session's own server serves ls6t's browser panel (webpanel.NetPanel): panel_access gives its one-time
    link, the page polls labt's /view (labt step 6, 2026.12.09.9)."""
    import http.client
    a = M.panel_access()
    assert a["ok"] and a["fingerprint"] == sess.fingerprint and f":{sess.port}/" in a["link"], a
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

    def get(path, cookie=None):
        c = http.client.HTTPSConnection("127.0.0.1", sess.port, context=ctx, timeout=15)
        c.request("GET", path, headers={"Host": f"127.0.0.1:{sess.port}", **({"Cookie": cookie} if cookie else {})})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r, raw
    r, _ = get("/" + a["link"].split("/", 3)[3])
    assert r.status == 303
    cookie = r.getheader("Set-Cookie").split(";")[0]
    r, raw = get("/", cookie)
    assert r.status == 200 and b'const STATE = "view"' in raw
    for _ in range(50):                         # the panel's first refresh of the Raman's state
        r, raw = get("/view", cookie)
        if "instrument" in json.loads(raw):
            break
        time.sleep(0.2)
    assert r.status == 200 and "instrument" in json.loads(raw), raw


def _png(w=8, h=8, rgb=(200, 10, 10)) -> bytes:
    """A small PNG with the standard library (Pillow is not a dependency: the client job has none)."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def test_get_image_is_the_image_and_a_line_of_text(sess, tmp_path):
    f = config.out_dir() / "run_29991231_235959_img"
    f.mkdir(parents=True)
    (f / "request.json").write_text("{}")
    (f / "a.png").write_bytes(_png())
    tok = _pair(sess)
    st, r = _call(sess, "get_image", {"path": str(f / "a.png")}, token=tok)
    assert st == 200 and not r["_isError"], r
    kinds = [c["type"] for c in r["_content"]]
    assert kinds[0] == "image" and "text" in kinds, kinds
    assert json.loads([c for c in r["_content"] if c["type"] == "text"][0]["text"])["path"].endswith("a.png")


def test_runs_within_the_session_and_outliving_it(sess):
    tok = _pair(sess)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    series = {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP),
              "acquire": {"center_cm1": 520.7, "exposure_s": 10, "accumulations": 10},
              "series": {"count": 10, "interval_s": 0}}
    # without unsupervised runs: a request past the session's end is refused
    sess.expires = time.time() + 60
    r = _call(sess, "run_studies", {"studies": {"long": series}, "wait_s": 0}, token=tok)[1]
    assert r["ok"] is False and "facility session" in json.dumps(r) and "unsupervised" in json.dumps(r), r
    # a short one runs, and its runner outlives the session (ended at once)
    sess.expires = time.time() + 3600
    r = _call(sess, "run_studies", {"studies": {"s": sp}, "wait_s": 0}, token=tok)[1]
    assert r.get("request"), r
    sess.end("ended at the Raman")
    assert _call(sess, "study_status", {"request": r["request"]}, token=tok)[0] == 401
    done = api.status(r["request"], wait_s=120)
    assert done["state"] == "done" and done["studies"]["s"]["reliable"], done.get("studies")
    rows = FA.read_usage()
    assert any(x.get("type") == "request" and x["request"] == Path(r["request"]).name for x in rows)
    assert any(x.get("type") == "session" and x["requests"] == 1 for x in rows)


def test_another_accounts_request_holds_the_raman(fac):
    _need_mcp()
    with hold_lock("x", user="LAB\\other"):          # another account's request holds the instrument
        with pytest.raises(sessions.Refused) as e:
            FS._session(None, "127.0.0.1")
        assert "LAB\\other's request is running on the Raman" in str(e.value)
    # labt 2026.12.15.4: a refused start is recorded too, with why (the admin page's Users)
    rec = FA.FAC.read_seen()[norm(ME)]
    assert rec["refused"] == 1 and rec["sessions"] == 0 and "LAB\\other's request" in rec["last_refused"]["why"]


def test_a_session_records_its_account(sess):
    """labt 2026.12.15.4: every account that starts an ls6t session is recorded at once (usage\\<account>.seen.json),
    before any request: the admin page's Users lists it, new until an admin marks the accounts reviewed."""
    rec = FA.FAC.read_seen()[norm(ME)]
    assert rec["sessions"] == 1 and rec["first_seen"] and rec["refused"] == 0
    assert FA.FAC.seen_path(ME).parent == FA.FAC.usage_dir()
    u = {norm(x["user"]): x for x in FA.FAC.known_users(FA.FAC.load_policy(P.load())[0])}[norm(ME)]
    assert u["sessions"] >= 1 and u["first_seen"] == rec["first_seen"]


def test_the_longest_session_waits_for_a_running_request(sess):
    now = time.time()
    sess.expires = now - 1
    f = config.out_dir() / "run_29991231_235959_long"
    f.mkdir(parents=True)
    (f / "request.json").write_text("{}")
    (f / "state.json").write_text(json.dumps({"state": "running", "pid": os.getpid()}))
    (f / "runner.json").write_text(json.dumps({"time": now, "pid": os.getpid()}))          # its runner's heartbeat
    held = hold_lock(f, user=ME)
    assert sess.tick(now) is None and sess.own_running()                # held open by this account's request
    held.release()
    (f / "state.json").write_text(json.dumps({"state": "done"}))
    assert sess.tick(now + 1) is None and sess.grace_until == pytest.approx(now + 1 + sessions.GRACE_S)
    assert sess.tick(now + sessions.GRACE_S + 5) == "the longest session for this account ended"


def test_admin_ends_the_session(sess, monkeypatch):
    tok = _pair(sess)
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())          # the admin, elevated
    from lab_translator import adminpanel as LAP
    L = LAP.Local(FA.FAC)                                         # labt's admin page (step 7)
    d = L.state()
    assert d["session"]["user"] == ME and d["session"]["paired"]
    r = L.act("end_session", {"stop_request": False})
    assert r["ok"], r
    for _ in range(20):
        if sess.tick():
            break
        time.sleep(0.1)
    assert sess.ended.startswith("ended by the admin")
    assert _call(sess, "jobs", token=tok)[0] == 401
    assert FA.session() is None
    rows = [r for r in FA.read_usage() if r.get("type") == "session"]
    assert rows and rows[-1]["outcome"].startswith("ended by the admin")


def test_a_user_sees_no_other_accounts_details(sess):
    """jobs and study_format: another account's request is named by its account, not its folder; only this
    account's refused calls; no instrument action log."""
    tok = _pair(sess)
    held = hold_lock(r"C:\Users\other\ls6t_runs\run_x", user="LAB\\other")
    try:
        api.log_rejected("run_studies", {"x": 1}, ["mine"])
        rows = Path(config.home() / "rejected_log.jsonl")
        with open(rows, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"tool": "run_studies", "errors": ["theirs"], "user": "LAB\\other"}) + "\n")
        j = _call(sess, "jobs", token=tok)[1]
        assert j["instrument_busy"] == "another account's request (LAB\\other)" and "instrument_actions" not in j
        assert ["theirs"] not in [r["errors"] for r in j["rejected_calls"]] and ["mine"] in \
            [r["errors"] for r in j["rejected_calls"]]
        st = _call(sess, "study_format", token=tok)[1]["status"]
        assert "other\\ls6t_runs" not in json.dumps(st) and "LAB\\\\other" in json.dumps(st)
    finally:
        held.release()


def test_a_request_that_outlived_its_session_says_so(sess):
    """T9.53, 2 Dec: the runner keeps the session it started in; at its end, when that session is gone, the request's
    state and each study's result say when it ended and how (from labt's session record)."""
    from labspec_translator import runner_core as RC
    se0 = RC._session_now()
    assert se0 and se0["id"] == sess.id and se0["pid"] == os.getpid() and se0["started_at"], se0
    assert RC._session_outlived(se0) is None                     # still open
    sess.end("ended at the Raman")
    o = RC._session_outlived(se0)
    assert o and o["how"] == "ended at the Raman" and o["ended"], o
    assert o["note"].startswith("the session this request started in ended at ") and "ran on to its end" in o["note"]


class _Source:
    def __init__(self, st):
        self.st, self.acts = st, []

    def get(self):
        return self.st

    def act(self, a):
        self.acts.append(a)
        return {"ok": True}


def test_the_session_windows_ls6t_part():
    """labt's window shows ls6t's rows, the request with its question (answerable where the question was asked in an
    answer-file window) and STOP (facility_session.Panel, on the operator panel's state)."""
    idle = _Source({"instrument": {"laser_nm": 532, "laser_shutter_label": "closed", "grating": "1200",
                                   "filter": "10%", "objective": "x100"},
                    "bridge": {"running": False}, "warnings": ["the bridge is not running", "detector warm"]})
    v = FS.Panel(idle).view()
    assert [r[0] for r in v["rows"]] == ["Laser", "Set-up", "Bridge"] and v["request"] == {}
    assert "532 nm" in v["rows"][0][1] and "NOT running" in v["rows"][2][1] and v["warnings"] == ["detector warm"]
    busy = _Source({"instrument": {}, "bridge": {"running": True},
                    "request": {"request": "run_x", "state": "running", "study": "s", "active": True},
                    "question": {"text": "Open the shutter?", "seq": 4, "remote": True, "verb": "confirm"}})
    p = FS.Panel(busy)
    v = p.view()
    assert v["request"]["question"] == "Open the shutter?" and v["request"]["can_answer"] and v["request"]["can_stop"]
    assert v["request"]["line"] == "run_x: running · s"
    done = FS.Panel(_Source({"request": {"request": "run_y", "state": "cancelled"}})).view()
    assert done["request"]["line"] == "run_y: cancelled" and not done["request"]["can_stop"]
    shown = v["request"]
    assert shown["seq"] == 4
    # labt .24's window: Yes, No and STOP with the request dict it showed (the seq of the question on screen), through
    # labt's own helpers, which return the line the window shows
    from lab_translator import sessionui
    sessionui.answer(p, "run_x", True, shown)
    sessionui.stop_request(p, "run_x", shown)
    assert busy.acts == [{"op": "answer", "answer": "yes", "seq": 4, "by": "session"}, {"op": "stop", "by": "session"}]
    # the question changed after the window drew it: the click still names the one shown (the source refuses it)
    busy.st["question"] = {"text": "Bridge notice", "seq": 5, "remote": False, "verb": "notice"}
    sessionui.answer(p, "run_x", False, shown)
    assert busy.acts[-1] == {"op": "answer", "answer": "no", "seq": 4, "by": "session"}
    v = p.view()
    assert not v["request"]["can_answer"]                        # asked in LabSpec's own dialog: answered there
    p.answer("run_x", False, v["request"])
    assert busy.acts[-1]["answer"] == "cancel" and busy.acts[-1]["seq"] == 5
    # a refusal is what the window shows
    busy.act = lambda a: {"ok": False, "error": "that question is no longer the one waiting: look again"}
    assert "no longer" in sessionui.answer(p, "run_x", True, shown)
    p.close()


def test_the_session_ends_when_the_installer_asks(fac, tmp_path):
    """Step 8: `ls6t session` (here --no-window) ends as at End session when the installer writes ls6t-exit: the
    chat's access revoked, its end in the usage log saying it was the ls6t installer; the process ends by itself."""
    _need_mcp()
    import subprocess
    import sys
    from lab_translator.lifecycle import Lifecycle
    from labspec_translator import lifecycle as LC
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(root)] + [p for p in sys.path if p])
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    (tmp_path / "py").mkdir()
    code = ("import sys\nfrom lab_translator.lifecycle import Lifecycle\nfrom labspec_translator import lifecycle, cli\n"
            "lifecycle.LIFE = Lifecycle('ls6t', prefix=sys.argv[1])\n"
            f"sys.exit(cli.main(['session', '--no-window', '--port', '{port}', '--network-host', '127.0.0.1']))\n")
    p = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "py")], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=str(root))
    try:
        line = ""
        for _ in range(60):
            line = p.stdout.readline()
            if "Type this line" in line or not line:
                break
        assert "Type this line" in line, line + p.stderr.read()
        assert FA.session() is not None
        Lifecycle("ls6t", prefix=tmp_path / "py").request_exit()
        p.wait(20)
        assert p.returncode == 0
    finally:
        if p.poll() is None:
            p.kill()
    assert FA.session() is None
    rows = [r for r in FA.read_usage() if r.get("type") == "session"]
    assert rows and rows[-1]["outcome"] == LC.SESSION_END, rows


def test_the_session_window_on_a_display(fac, tmp_path):
    """Step 12, item 4: `ls6t session` (labt's window with ls6t's part) on a real display: CI runs it under xvfb-run
    (a Python with Tk). The window opens and the session runs (its record, the line's port); the admin page's End
    session ends it, with its usage line. Skipped without a display or Tk (this sandbox)."""
    _need_mcp()
    import importlib.util
    import subprocess
    import sys
    if not os.environ.get("DISPLAY") or importlib.util.find_spec("tkinter") is None:
        pytest.skip("no display or no Tk: CI runs this under xvfb-run")
    from lab_translator.sessions import Files
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(root)] + [p for p in sys.path if p])
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    p = subprocess.Popen([sys.executable, "-m", "labspec_translator.cli", "session", "--port", str(port),
                          "--network-host", "127.0.0.1"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env=env, cwd=str(root))
    try:
        cur = None
        for _ in range(150):
            cur = FA.session()
            if cur and cur.get("pid") == p.pid:
                break
            assert p.poll() is None, p.stderr.read()
            time.sleep(0.2)
        assert cur and cur["pid"] == p.pid and cur["port"] == port and cur["user"] == ME, cur
        assert Files(FA.FAC).request_end("the test (End this session)")["ok"]
        for _ in range(100):
            rows = [r for r in FA.read_usage() if r.get("type") == "session"]
            if rows:
                break
            time.sleep(0.2)
        assert rows and rows[-1]["outcome"].startswith("ended by the admin the test"), rows
        # labt's Session.end writes the usage line, then marks session.json ended: wait for that too (CI, 2026-12-20:
        # checked between the two writes, the record still read as running)
        for _ in range(50):
            if FA.session() is None:
                break
            time.sleep(0.1)
        assert FA.session() is None
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


def test_console_session(fac, tmp_path):
    """`ls6t session --no-window`: labt's console session with ls6t's tools; stdin closed ends it (its usage line)."""
    _need_mcp()
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(root)] + [p for p in sys.path if p])
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.run([sys.executable, "-m", "labspec_translator.cli", "session", "--no-window", "--port", str(port),
                        "--network-host", "raman-pc.lab.example"], input="", capture_output=True, text=True,
                       env=env, cwd=str(root), timeout=90)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "Type this line in the chat" in p.stdout and f"raman-pc.lab.example:{port}" in p.stdout, p.stdout
    assert "session ended" in p.stdout
    assert FA.session() is None
    assert any(r.get("type") == "session" for r in FA.read_usage())


def test_ls6t_client_says_where_labt_client_is(capsys):
    """The old ls6t-client was removed in 2026.12.10.6 (ADOPTING_LABT step 10): `ls6t client` says where labt-client
    is, and that it keeps the PCs the old one trusted."""
    from labspec_translator import cli
    assert cli.main(["client"]) == 2
    out = capsys.readouterr().out
    assert "labt-client" in out and "lab_translator/releases/latest" in out and "labt-client-ls6t" in out
    assert "~/.ls6t-client" in out


def test_a_users_session_serves_the_certificate_it_cannot_renew(fac, monkeypatch):
    """labt 2026.12.19.5: the facility's tls\\ is read-only for users, so a user's session cannot remake the
    certificate (here: an address it does not list). It serves the current one, the same fingerprint users paired
    with, and records why it should be renewed (an admin's Save on the admin page renews it)."""
    _need_mcp()
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("read-only by chmod: POSIX, not as root")
    from lab_translator import tls
    tdir = FA.FAC.tls_dir()
    before = tls.ensure_cert(tdir, INSTRUMENT.tool)
    pol = json.loads(FA.policy_path().read_text(encoding="utf-8"))
    pol["address"] = "10.53.7.131"                                     # not in the certificate
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: True)      # the admin sets it ...
    assert FA.save_policy(pol, "test")["ok"]
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: False)     # ... a user starts the session
    files = [p for p in tdir.iterdir() if p.is_file()]
    try:
        for p in files:
            p.chmod(0o444)
        tdir.chmod(0o555)
        s = FS._session(None, "10.53.7.131")
        s.serve_in_background()
        try:
            assert s.fingerprint == before["fingerprint"]
            assert "10.53.7.131" in (s.server.cert.get("renew") or ""), s.server.cert
        finally:
            s.end("test over")
            s.close(wait=False)
            _close_panel(s)
    finally:
        tdir.chmod(0o755)
        for p in files:
            p.chmod(0o644)
