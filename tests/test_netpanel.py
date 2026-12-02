"""The browser panel for other computers (`ls6t panel --web --network`), over real HTTPS with the certificate ls6t
makes: the one-time link (303 + cookie, then 403), an expired code, the 5-try limit, 401 without a session, the
X-Ls6t header on POSTs, the Host check, a Yes from the page reaching the request, STOP, panel_access and
`ls6t panel-code`; a headless browser when Playwright and its Chromium are installed."""
import hashlib
import http.client
import json
import os
import socket
import ssl
import threading
import time

import pytest

from labspec_translator import api, config, netpanel as NP, panel as PN, sim as S
from labspec_translator.bridge import Bridge
from labspec_translator.io_util import read_json, write_json

pytest.importorskip("cryptography")


@pytest.fixture
def net():
    S.ensure(config.active_bridge_dir())
    src = PN.LocalSource(interval=0.2)
    srv = NP.NetPanelServer(src, 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    time.sleep(0.6)
    yield srv
    srv.shutdown()
    srv.server_close()
    src.close()


def _https(srv, method, path, body=None, host=None, cookie=None, headers=None, peer=None):
    """One HTTPS request to 127.0.0.1, the certificate checked against the one the panel serves."""
    ctx = ssl.create_default_context(cafile=srv.tls["cert"])
    c = http.client.HTTPSConnection("127.0.0.1", srv.port, context=ctx, timeout=15)
    h = {"Host": host or f"127.0.0.1:{srv.port}"}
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
    if peer is not None:
        peer["der"] = c.sock.getpeercert(binary_form=True)
    c.close()
    return r, raw


def _path_of(link: str) -> str:
    return "/" + link.split("/", 3)[3]


def _login(srv) -> str:
    a = NP.access()
    assert a["ok"], a
    r, _ = _https(srv, "GET", _path_of(a["link"]))
    assert r.status == 303, r.status
    return r.getheader("Set-Cookie").split(";")[0]


def test_the_link_works_once(net):
    a = NP.access()
    assert a["ok"], a
    assert a["link"].startswith(a["url"].rstrip("/") + "/?code=") and a["link_valid_s"] == 300
    code = a["link"].rsplit("=", 1)[1]
    assert len(code) == 8 and set(code) <= set(NP.CODE_ALPHABET)
    assert "never open" in a["note"] and a["fingerprint"] in a["note"]
    # only the code's SHA-256 is kept
    raw = NP.pairing_json().read_text()
    assert code not in raw and hashlib.sha256(code.encode()).hexdigest() in raw
    peer = {}
    r, body = _https(net, "GET", _path_of(a["link"]), peer=peer)
    assert r.status == 303 and r.getheader("Location") == "/" and body == b""
    fp = hashlib.sha256(peer["der"]).hexdigest().upper()
    assert ":".join(fp[i:i + 2] for i in range(0, 64, 2)) == a["fingerprint"] == net.tls["fingerprint"]
    sc = r.getheader("Set-Cookie")
    for flag in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"):
        assert flag in sc, sc
    cookie = sc.split(";")[0]
    r, page = _https(net, "GET", "/", cookie=cookie)
    assert r.status == 200 and b"ls6t" in page and b'"X-Ls6t":"1"' in page
    r, st = _https(net, "GET", "/state", cookie=cookie)
    assert r.status == 200 and "connection" in json.loads(st)
    # the same link again: 403 after a 1 s wait, a plain page
    t0 = time.time()
    r, body = _https(net, "GET", _path_of(a["link"]))
    assert r.status == 403 and time.time() - t0 >= 0.9
    assert b"This link was used already or has expired: ask Claude for panel access again." in body
    assert b"instrument" not in body.lower()


def test_expired_code_and_five_wrong_tries(net):
    a = NP.access()
    p = read_json(NP.pairing_json())
    p["expires"] = time.time() - 1
    write_json(NP.pairing_json(), p)
    assert _https(net, "GET", _path_of(a["link"]))[0].status == 403          # expired
    a = NP.access()                                                           # a new code
    good = a["link"].rsplit("=", 1)[1]
    bad = ("A" if good[0] != "A" else "B") + good[1:]
    for _ in range(NP.MAX_WRONG):
        assert _https(net, "GET", f"/?code={bad}")[0].status == 403
    assert _https(net, "GET", _path_of(a["link"]))[0].status == 403          # void after 5 wrong tries
    assert read_json(NP.pairing_json())["wrong"] == NP.MAX_WRONG
    a = NP.access()                                                           # asking again works
    assert _https(net, "GET", _path_of(a["link"]))[0].status == 303
    # a new code replaces the previous one
    a1, a2 = NP.access(), NP.access()
    assert _https(net, "GET", _path_of(a1["link"]))[0].status == 403
    assert _https(net, "GET", _path_of(a2["link"]))[0].status == 303


def test_nothing_without_a_session(net):
    for path in ("/", "/index.html", "/state", "/stop", "/answer", "/favicon.ico", "/x/y"):
        r, body = _https(net, "GET", path)
        assert r.status == 401, path
        assert b"laser" not in body.lower() and b"instrument" not in body.lower(), path
    r, body = _https(net, "GET", "/")
    assert b"Open the panel with the link from the chat" in body
    f = _fake_request()
    for path in ("/stop", "/answer", "/state"):
        assert _https(net, "POST", path, {}, headers={"X-Ls6t": "1"})[0].status == 401
    assert _https(net, "POST", "/stop", {}, headers={"X-Ls6t": "1"},
                  cookie=f"{NP.COOKIE}=forged")[0].status == 401
    assert not (f / "cancel").exists()


def test_posts_need_the_header_and_hosts_are_checked(net):
    cookie = _login(net)
    f = _fake_request()
    # a POST without X-Ls6t (a form on another site cannot add it), or from another origin
    assert _https(net, "POST", "/stop", {}, cookie=cookie)[0].status == 403
    assert _https(net, "POST", "/stop", {}, cookie=cookie,
                  headers={"X-Ls6t": "1", "Origin": "https://evil.example"})[0].status == 403
    assert not (f / "cancel").exists()
    # another Host (DNS rebinding), the right name on another port: refused, even with the session
    for host in ("evil.example", f"evil.example:{net.port}", f"127.0.0.1:{net.port + 1}", "127.0.0.1"):
        assert _https(net, "GET", "/state", host=host, cookie=cookie)[0].status == 403, host
        assert _https(net, "POST", "/stop", {}, host=host, cookie=cookie, headers={"X-Ls6t": "1"})[0].status == 403
    assert not (f / "cancel").exists()
    # a code sent under a wrong Host is not used up
    a = NP.access()
    assert _https(net, "GET", _path_of(a["link"]), host=f"evil.example:{net.port}")[0].status == 403
    assert _https(net, "GET", _path_of(a["link"]))[0].status == 303
    # the PC's own names are accepted
    assert _https(net, "GET", "/state", host=f"localhost:{net.port}", cookie=cookie)[0].status == 200
    assert socket.gethostname().lower() in net.allowed
    # STOP from the page (as ls6t cancel)
    r, raw = _https(net, "POST", "/stop", {}, cookie=cookie,
                    headers={"X-Ls6t": "1", "Origin": f"https://127.0.0.1:{net.port}"})
    assert r.status == 200 and json.loads(raw)["ok"] and (f / "cancel").exists()


def _fake_request(waiting=None):
    f = config.out_dir() / "run_29991231_235959_netpanel"
    f.mkdir(parents=True, exist_ok=True)
    (f / "request.json").write_text(json.dumps({"studies": ["s"], "created": time.time()}))
    (f / "studies.json").write_text(json.dumps({"s": {"kind": "spectrum"}}))
    (f / "state.json").write_text(json.dumps({"state": "running", "pid": os.getpid()}))
    if waiting:
        (f / "waiting.json").write_text(json.dumps(waiting))
    return f


def test_a_yes_from_the_page_reaches_the_request(net):
    cookie = _login(net)
    assert api.profile_set("operator.panel_answers", "true")["ok"]
    w = {"for": "operator", "verb": "confirm", "text": "ls6t: about to expose ... Continue?", "since": time.time(),
         "answer_in": "the ls6t panel or LabSpec", "choices": ["yes", "no"]}
    _fake_request(w)
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")      # the sim operator is away from LabSpec
    got = {}
    th = threading.Thread(target=lambda: got.update(Bridge().call("confirm", timeout_s=60, remote=1,
                                                                  text=w["text"])), daemon=True)
    th.start()
    q = None
    for _ in range(50):
        q = json.loads(_https(net, "GET", "/state", cookie=cookie)[1]).get("question")
        if q and q.get("seq") and q.get("panel_answers"):
            break
        time.sleep(0.2)
    assert q and q["seq"] and q["panel_answers"], q
    r, raw = _https(net, "POST", "/answer", {"answer": "yes", "seq": q["seq"]}, cookie=cookie,
                    headers={"X-Ls6t": "1"})
    assert r.status == 200 and json.loads(raw)["ok"], raw
    th.join(10)
    assert got.get("answer") == "yes" and got.get("answered_in") == "the ls6t panel", got
    api.profile_set("operator.panel_answers", "false")


def test_panel_access_when_the_panel_is_not_running():
    a = NP.access()
    assert not a["ok"] and not a["running"] and "ls6t panel --web --network" in a["start"]
    assert "netsh advfirewall firewall add rule" in a["firewall_once"] and "localport=8643" in a["firewall_once"]
    assert not NP.pairing_json().exists()                         # no code made
    write_json(NP.web_json(), {"url": "https://x:8643/", "port": 8643, "fingerprint": "AA", "pid": 2 ** 22 + 12345})
    assert not NP.access()["ok"]                                  # web.json left by a panel that ended


def test_web_json_and_cli_panel_code(net, capsys):
    w = read_json(NP.web_json())
    assert w["pid"] == os.getpid() and w["port"] == net.port and w["fingerprint"] == net.tls["fingerprint"]
    assert w["url"] == net.url
    from labspec_translator import cli
    assert cli.main(["panel-code"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["link"].startswith(net.url) and out["fingerprint"] == net.tls["fingerprint"]


def test_certificates_own_and_made_again():
    d = NP.tls_dir()
    nm = NP.names()
    t1 = NP.ensure_cert(nm)
    assert t1["made"] and not t1["own"] and "127.0.0.1" in t1["ips"] and nm["dns"][0] in t1["dns"]
    assert not NP.ensure_cert(nm)["made"]                          # kept while it covers the names
    t2 = NP.ensure_cert(nm, extra=["raman-pc.lab.example"])        # a name missing: made again
    assert t2["made"] and "raman-pc.lab.example" in t2["made_because"] and t2["fingerprint"] != t1["fingerprint"]
    # a person's own cert.pem + key.pem are used as they are
    NP.make_cert(d / "cert.pem", d / "key.pem", ["raman.it.example"], ["10.9.8.7"])
    own = NP.ensure_cert(nm)
    assert own["own"] and own["fingerprint"] == NP.fingerprint_of((d / "cert.pem").read_text())
    S.ensure(config.active_bridge_dir())
    src = PN.LocalSource(interval=60)
    srv = NP.NetPanelServer(src, 0)
    try:
        assert srv.tls["own"] and "raman.it.example" in srv.allowed and "10.9.8.7" in srv.allowed
        assert read_json(NP.web_json())["own_certificate"]
    finally:
        srv.server_close()
        src.close()
    assert not NP.web_json().exists()                              # the panel's web.json goes with it


def test_a_browser_opens_the_link_and_lands_on_the_panel(net):
    """A headless Chromium: the link clicked on another page lands on the panel at "/" (the code gone from the
    address bar), the page fills itself, and STOP is there."""
    sync = pytest.importorskip("playwright.sync_api")
    a = NP.access()
    try:
        pw = sync.sync_playwright().start()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"playwright: {exc}")
    try:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no Chromium for Playwright here: {exc}")
        ctx = browser.new_context(ignore_https_errors=True)
        page = ctx.new_page()
        link = f"https://127.0.0.1:{net.port}" + _path_of(a["link"])
        page.set_content(f'<a id="go" href="{link}">open the panel</a>')
        page.click("#go")
        page.wait_for_url(f"https://127.0.0.1:{net.port}/", timeout=15000)
        assert "code=" not in page.url
        page.wait_for_function("document.querySelector('#inst').innerText.includes('Laser')", timeout=15000)
        assert page.is_visible("#stop")
        assert any(c["name"] == NP.COOKIE and c["httpOnly"] and c["secure"] for c in ctx.cookies())
        browser.close()
    finally:
        pw.stop()


def test_the_port_is_one_programs_and_mcp_without_a_session_says_so(net):
    """2026-12-02 (T9.46): a network panel started at login kept port 8643 while a session also listened on it
    (Windows' SO_REUSEADDR), and took the session client's pairing calls as its own 401. A second server on a port in
    use is refused, naming who has it; the panel alone answers /mcp in words."""
    src = PN.LocalSource(interval=0.2)
    try:
        with pytest.raises(OSError) as ei:
            NP.NetPanelServer(src, net.port)
    finally:
        src.close()
    m = str(ei.value)
    assert f"port {net.port} is in use by the ls6t network panel (pid {os.getpid()})" in m and "close it first" in m, m
    assert NP.port_in_use(0) is None
    r, body = _https(net, "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    msg = json.loads(body)["error"]["message"]
    assert r.status == 404 and msg.startswith("no ls6t session runs on this PC"), (r.status, body)
    from labspec_translator import client as CL
    assert "no ls6t session runs on this PC" in CL._refusal("pc:8643", 404, json.loads(body))
