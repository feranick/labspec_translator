"""User mode, step 3: the Claude Desktop extension (mcpb/server/index.js, Node, no packages) against the simulator's
session server over real HTTPS, as Claude Desktop runs it (stdio): the PC's tools before pairing answer "pair first";
a wrong fingerprint sends no code; pairing; forwarding; the token kept across a restart; a changed certificate
refused; a 401 drops the token; plain messages for an unreachable PC, a name that does not resolve and a silent PC;
and the .mcpb built from it (manifest, the shipped tool list, the version)."""
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from test_session import ME, _pair, fac, sess  # noqa: F401 - fixtures

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "mcpb" / "server" / "index.js"


class Ext:
    """The extension as Claude Desktop runs it: newline-delimited JSON-RPC on stdin/stdout."""

    def __init__(self, cdir, index=INDEX):
        env = dict(os.environ, LS6T_CLIENT_DIR=str(cdir))
        self.p = subprocess.Popen([NODE, str(index)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  env=env)
        self.mid = 0
        self.notes = []
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})

    def ask(self, method, params=None):
        self.mid += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.mid, "method": method,
                                       "params": params or {}}) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            assert line, "the extension ended"
            m = json.loads(line)
            if m.get("id") == self.mid:
                return m
            self.notes.append(m)

    def tools(self):
        return [t["name"] for t in self.ask("tools/list")["result"]["tools"]]

    def call(self, name, args=None):
        r = self.ask("tools/call", {"name": name, "arguments": args or {}})["result"]
        out = json.loads(r["content"][0]["text"])
        return out | {"_isError": r["isError"]} if isinstance(out, dict) else out

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)


def test_initialize_and_the_tools_before_pairing(tmp_path):
    x = Ext(tmp_path / "c")
    try:
        x.mid = 0
        init = x.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
        info = init["result"]["serverInfo"]
        from labspec_translator import __version__
        assert info["name"] == "ls6t-client" and info["title"] == "ls6t: XploRA Raman" and info["version"] == __version__
        assert "never guess, reuse or invent a code" in init["result"]["instructions"]
        assert init["result"]["capabilities"]["tools"]["listChanged"] is True
        names = x.tools()
        assert names[:2] == ["pair", "check_connection"] and "study_format" in names and "reanalyse" in names
        r = x.call("jobs")
        assert r["_isError"] and r["error"].startswith("pair first")
        assert x.ask("nope")["error"]["code"] == -32601
    finally:
        x.close()


def test_the_extension_pairs_and_forwards(sess, tmp_path):  # noqa: F811
    cdir = tmp_path / "c"
    host, code, fp = sess.line().split()
    x = Ext(cdir)
    try:
        wrong = ("0" if fp[0] != "0" else "1") + fp[1:]
        r = x.call("pair", {"address": host, "code": code, "fingerprint": wrong})
        assert not r["ok"] and "NOT sent" in r["error"] and sess.code_state()["live"]        # the code still unused
        assert not (cdir / "session.json").exists()
        r = x.call("pair", {"address": f"https://{host}/", "code": code.lower(), "fingerprint": fp})
        assert r["ok"] and r["user"] == ME and "token" not in r and r["paired_with"] == f"https://{host}/", r
        assert any(n.get("method") == "notifications/tools/list_changed" for n in x.notes)
        names = x.tools()
        assert names[0] == "pair" and "run_studies" in names and names.count("pair") == 1
        assert (cdir / "tools.json").exists()
        r = x.call("jobs")
        assert not r["_isError"] and "requests" in r, r
        st = json.loads((cdir / "session.json").read_text())
        assert st["address"] == f"https://{host}/".lower() and st["token"] and st["user"] == ME
        # the pin under host:port, whatever was typed (audit, 3 Dec)
        assert list(json.loads((cdir / "pins.json").read_text())) == [host.lower()]
        pins = json.loads((cdir / "pins.json").read_text())
        assert pins[host.lower()] == sess.fingerprint.replace(":", "").upper()
        if os.name != "nt":
            assert (cdir.stat().st_mode & 0o777) == 0o700
            assert ((cdir / "session.json").stat().st_mode & 0o777) == 0o600
    finally:
        x.close()
    # an app restart: the token is kept (and the Python client reads the same folder)
    x = Ext(cdir)
    try:
        assert not x.call("jobs")["_isError"]
        r = x.call("check_connection", {"address": host})
        assert r["ok"] and r["fingerprint"] == fp and r["wrong_fingerprint_refused"] and r["pinned_here"] is True, r
        assert r["sent_with_the_wrong_fingerprint"] == "nothing"
    finally:
        x.close()
    # a changed certificate (another PC answering at that address): refused, the token not sent
    real = (cdir / "pins.json").read_text()
    pins = json.loads(real)
    pins[host.lower()] = "0" * 64
    (cdir / "pins.json").write_text(json.dumps(pins))
    x = Ext(cdir)
    try:
        r = x.call("jobs")
        assert r["_isError"] and "changed since this computer last paired" in r["error"], r
        assert json.loads((cdir / "session.json").read_text())["token"]       # kept: not this session's fault
    finally:
        x.close()
    (cdir / "pins.json").write_text(real)
    # a new pairing elsewhere replaces this chat's token: the PC answers 401 and the extension drops it
    _pair(sess)
    x = Ext(cdir)
    try:
        r = x.call("jobs")
        assert r["_isError"] and "pair" in r["error"], r
        assert json.loads((cdir / "session.json").read_text()) == {}
        assert x.call("jobs")["error"].startswith("pair first")
        assert "study_format" in x.tools()                                 # the last list, answering "pair first"
    finally:
        x.close()


def test_an_ended_session_says_pair_again(sess, tmp_path):  # noqa: F811
    cdir = tmp_path / "c"
    host, code, fp = sess.line().split()
    x = Ext(cdir)
    try:
        assert x.call("pair", {"address": host, "code": code, "fingerprint": fp})["ok"]
        sess.end("ended at the Raman")
        r = x.call("jobs")
        assert r["_isError"] and "pair again" in r["error"], r
    finally:
        x.close()


def test_plain_messages_when_the_pc_does_not_answer(tmp_path):
    cdir = tmp_path / "c"
    x = Ext(cdir)
    try:
        r = x.call("pair", {"address": "127.0.0.1:1", "code": "K7QM-3XRA", "fingerprint": "3AF9-C046-B2BF-E618"})
        assert not r["ok"] and r["error"].startswith("cannot reach the Raman PC at 127.0.0.1:1: on campus or VPN?"), r
        r = x.call("pair", {"address": "127.0.0.1:1", "code": "K7QM-3XRA", "fingerprint": "3AF9"})
        assert "16 hex digits" in r["error"]
        r = x.call("check_connection", {"address": "127.0.0.1:1"})
        assert not r["ok"] and "Is 'ls6t session' running there?" in r["error"]
        r = x.call("check_connection", {"address": "raman-pc:notaport"})
        assert not r["ok"] and "not an address" in r["error"]
    finally:
        x.close()
    # paired, then a silent PC: the session has probably ended (the token kept); a name that does not resolve: the
    # network, not the session
    cdir.mkdir(exist_ok=True)
    for addr, want, not_want in (("127.0.0.1:1", "the session has probably ended (at the Raman, or from the admin "
                                                 "page): pair again", None),
                                 ("no-such-raman.invalid:8643", "cannot find the Raman PC's name", "probably ended")):
        (cdir / "session.json").write_text(json.dumps({"address": addr, "token": "t"}))
        x = Ext(cdir)
        try:
            r = x.call("jobs")
            assert r["_isError"] and want in r["error"], r
            if not_want:
                assert not_want not in r["error"], r
            assert json.loads((cdir / "session.json").read_text())["token"] == "t"
        finally:
            x.close()


def test_the_cli_check(sess, tmp_path):  # noqa: F811
    host, code, fp = sess.line().split()
    env = dict(os.environ, LS6T_CLIENT_DIR=str(tmp_path / "c"))
    p = subprocess.run([NODE, str(INDEX), "check", host], capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    assert json.loads(p.stdout)["fingerprint"] == fp
    assert sess.code_state()["live"]


def test_the_mcpb(tmp_path):
    """The built extension: a zip with manifest.json (MCPB 0.3, Node, nothing asked at install), the server with this
    version filled in, and the session's tool list (the same file the Python client ships)."""
    sys.path.insert(0, str(ROOT / "installer"))
    import build_mcpb as B
    from labspec_translator import __version__
    from labspec_translator import client as CL
    p = B.build(tmp_path)
    assert p.name == "ls6t-client.mcpb"
    assert (B.LINK, B.SCRIPT_LINK) == (CL.MCPB_LINK, CL.SCRIPT_LINK)     # what the session window and admin page show
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        m = json.loads(z.read("manifest.json"))
        assert {"manifest.json", "server/index.js", "icon.png"} <= names and m["icon"] == "icon.png"
        z.extractall(tmp_path / "x")
    js = (tmp_path / "ls6t-client.js").read_text(encoding="utf-8")
    assert js == (tmp_path / "x" / "server" / "index.js").read_text(encoding="utf-8")      # one client, two forms
    assert json.dumps(json.loads(CL.SHIPPED_TOOLS.read_text(encoding="utf-8"))) in js
    assert m["manifest_version"] == "0.3" and m["name"] == "ls6t-client" and m["display_name"] == "ls6t: XploRA Raman"
    assert m["server"]["type"] == "node" and m["server"]["entry_point"] in names
    assert m["server"]["mcp_config"] == {"command": "node", "args": ["${__dirname}/server/index.js"], "env": {}}
    assert "user_config" not in m and m["tools_generated"] is True
    assert [t["name"] for t in m["tools"]][:2] == ["pair", "check_connection"]
    assert m["author"]["name"] and "email" not in m["author"]
    y, md, n = (int(v) for v in m["version"].split("."))
    yy, mm, dd, nn = (int(v) for v in __version__.split("."))
    assert (y, md, n) == (yy, mm * 100 + dd, nn)
    assert B.semver("2026.12.03.6") == "2026.1203.6" and B.semver("2027.01.15.1") == "2027.115.1"
    # the built client runs on its own (no source tree around it: the standalone script copied alone to a folder, as
    # a ChatGPT / Gemini / Bionic user keeps it) and reports this version and the shipped tools
    alone = tmp_path / "alone"
    alone.mkdir()
    shutil.copy(tmp_path / "ls6t-client.js", alone / "ls6t-client.js")
    for index in (tmp_path / "x" / "server" / "index.js", alone / "ls6t-client.js"):
        x = Ext(tmp_path / "c", index=index)
        try:
            x.mid = 0
            assert x.ask("initialize", {})["result"]["serverInfo"]["version"] == __version__
            assert "reanalyse" in x.tools() and x.call("jobs")["error"].startswith("pair first")
        finally:
            x.close()


def test_started_as_claude_desktop_starts_it(tmp_path):
    """Found on phnt's extension (3 Dec): under Claude desktop's built-in Node (Electron's UtilityProcess)
    require.main is Claude's wrapper, so a `require.main === module` guard alone never started the server: it loaded
    and never answered. It also starts when argv[1] names this file; only requiring it (no argv[1]) still does not."""
    env = dict(os.environ, LS6T_CLIENT_DIR=str(tmp_path / "c"))
    msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
    # a wrapper module that requires the file, with argv[1] naming it (as the UtilityProcess runs it)
    p = subprocess.run([NODE, "-e", "require(process.argv[1])", str(INDEX)], input=msg, capture_output=True,
                       text=True, env=env, timeout=20)
    first = json.loads(p.stdout.splitlines()[0])
    assert first["id"] == 1 and first["result"]["serverInfo"]["name"] == "ls6t-client", p.stdout + p.stderr
    # only required (argv[1] is not the file): nothing starts, nothing is read from stdin
    p = subprocess.run([NODE, "-e", f"require({json.dumps(str(INDEX))})"], input=msg, capture_output=True, text=True,
                       env=env, timeout=20)
    assert p.stdout == "" and p.returncode == 0, p.stdout + p.stderr
    src = INDEX.read_text(encoding="utf-8")
    assert "real(process.argv[1]) === real(__filename)" in src
