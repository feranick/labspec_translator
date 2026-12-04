"""client.py — `ls6t client`: the facility session's client for the chat app, in Python (user-mode brief).

The brief's client for facility users is a Node Claude Desktop extension (.mcpb, step 3: mcpb/server/index.js,
also built as one script, ls6t-client.js, for ChatGPT / Gemini / Bionic), so users need no Python. This is the same
client in Python, for computers without Node and for an admin's own computer: a stdio MCP server for the chat app on
one side, the session's /mcp over HTTPS on the other. Change both together (tests/test_mcpb.py runs the Node one
through the same cases).

  * Before pairing it offers only `pair(address, code, fingerprint)`: the line the person types from the session
    window ("raman-pc.mit.edu:8643 K7QM-3XRA 3AF9-C046-B2BF-E618"). It connects to the address, checks the PC's
    certificate against the fingerprint digits (so the code goes to the PC on the screen, not to whoever answers),
    then sends the code; the session token it gets back is kept for the session.
  * After pairing it lists and forwards the tools the PC offers (new ls6t tools need no new client), and tells the
    app that the tool list changed.
  * It keeps, in ~/.ls6t-client (only for this user), the token while the session lasts (an app restart keeps it;
    dropped on any 401) and the certificate's fingerprint per address (a later change is refused, clearly).
  * An unreachable PC gives one plain message, not a stack trace; a refusal gives the PC's own reason.
  * It lists the PC's tools even before pairing (the last list it saw, else the list shipped with it,
    client_tools.json): the Claude app does not always refresh a server's tools when told the list changed
    (2026-12-02: only `pair` showed after pairing until the app restarted). Before pairing they answer "pair first".
  * `python -m labspec_translator.client check ADDRESS` checks the certificate check itself, with no code: it reads
    the PC's fingerprint (compare it with the session window) and shows that a wrong one is refused before anything
    is sent (T9.46 without editing a line by hand).
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import ssl
import sys
import threading
from pathlib import Path

from . import __version__

REPO = "https://github.com/feranick/labspec_translator"
RELEASE = f"{REPO}/releases/latest"                          # the page with both files below
MCPB_LINK = f"{RELEASE}/download/ls6t-client.mcpb"         # Claude desktop: the extension (step 3)
SCRIPT_LINK = f"{RELEASE}/download/ls6t-client.js"         # the other chat apps with Node.js, by hand
SETUP_LINK = f"{RELEASE}/download/ls6t-client-setup.exe"   # the other chat apps, Windows: the client installer
SH_LINK = f"{RELEASE}/download/install-ls6t-client.sh"     # the other chat apps, Mac / Linux: `curl -fsSL ... | sh`
ZIP_LINK = f"{REPO}/archive/refs/heads/main.zip"           # this Python client (unzips to labspec_translator-main)

PROTOCOL = "2025-06-18"
TIMEOUT_S = 70.0            # a call, once connected (the PC's tools wait up to 40 s)
CONNECT_S = 10.0            # the connection itself (an ended session's port is silent: the firewall drops it)
INSTRUCTIONS = """ls6t client for a shared Raman (HORIBA XploRA). To start, the person runs 'ls6t session' at the
Raman PC; its window shows a line: the PC's address, a one-time code and fingerprint digits. Call pair with those
three exactly as the person typed them; never guess, reuse or invent a code. If pairing fails, check_connection
(the address only) says whether the PC answers and shows its fingerprint. The PC's tools are listed before pairing
too: they answer "pair first" until then; after pairing, study_format first. A question waiting (study_status
awaiting_confirmation): show it word for word; confirm only with the person's own answer."""

PAIR_TOOL = {"name": "pair", "description": (
    "Connects this chat to a Raman session the person started at the instrument PC ('ls6t session'). Give the three "
    "parts of the line the session window shows, as the person typed them: address (e.g. raman-pc.mit.edu:8643), "
    "code (e.g. K7QM-3XRA) and fingerprint (e.g. 3AF9-C046-B2BF-E618). The certificate is checked against the "
    "fingerprint before the code is sent. Only with the person's own line; never guess a code."),
    "inputSchema": {"type": "object", "properties": {"address": {"type": "string"}, "code": {"type": "string"},
                                                     "fingerprint": {"type": "string"}},
                    "required": ["address", "code", "fingerprint"]}}

CHECK_TOOL = {"name": "check_connection", "description": (
    "Checks the connection to the Raman PC without pairing and without a code: reads the PC's certificate "
    "fingerprint (the person compares it with the third part of the session window's line) and shows that a wrong "
    "fingerprint is refused before anything is sent. address: the first part of the line (e.g. "
    "raman-pc.mit.edu:8643). Use it when pairing fails, or when the person asks to check the connection."),
    "inputSchema": {"type": "object", "properties": {"address": {"type": "string"}}, "required": ["address"]}}
LOCAL_TOOLS = (PAIR_TOOL, CHECK_TOOL)
LOCAL_NAMES = (None, "", "pair", "check_connection")


def data_dir() -> Path:
    d = Path(os.environ.get("LS6T_CLIENT_DIR") or Path.home() / ".ls6t-client")
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _load(name: str) -> dict:
    try:
        return json.loads((data_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_SAVE_LK = threading.Lock()


def _save(name: str, data) -> None:
    """Atomic, one writer at a time (the stdio server answers each request in a thread of its own; audit, 3 Dec)."""
    p = data_dir() / name
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _SAVE_LK:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, p)


SHIPPED_TOOLS = Path(__file__).with_name("client_tools.json")


def known_tools() -> list:
    """The PC's tools as last listed (kept after each pairing), with the ones shipped with this client that the last
    list did not have (T9.55, 2 Dec: an older cached list hid a new tool until the next pairing)."""
    out: list = []
    for p in (data_dir() / "tools.json", SHIPPED_TOOLS):
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(t, list):
            have = {x.get("name") for x in out}
            out += [x for x in t if isinstance(x, dict) and x.get("name") not in LOCAL_NAMES
                    and x.get("name") not in have]
    return out


def _err_text(body) -> str:
    """The PC's reason in an answer: a JSON-RPC error's message, or a page's {"error": "..."}."""
    if not isinstance(body, dict):
        return ""
    e = body.get("error")
    if isinstance(e, dict):
        return str(e.get("message") or "")
    return str(e or "")


def _refusal(address: str, status: int, body) -> str:
    why = _err_text(body)
    if why.startswith("no ls6t session runs"):             # the network panel of 2026.12.02.2 on, alone on the port
        return f"{address}: {why}"
    if status == 401 and why.startswith("no session"):
        return (f"{address} answered, but no ls6t session runs there (its network panel answered): start "
                "'ls6t session' at the Raman (close the network panel first: they share the port)")
    return f"{address} refused (HTTP {status}): {why}" if why else f"unexpected answer from {address} (HTTP {status})"


def _fmt_fp(fp: str) -> str:
    h = _hex(fp)[:16]
    return "-".join(h[i:i + 4] for i in range(0, len(h), 4))


def _hex(s: str) -> str:
    return "".join(ch for ch in str(s or "").upper() if ch in "0123456789ABCDEF")


def _split(address: str) -> tuple[str, int]:
    """(host, port) of an address as typed (a scheme or a path are dropped); not an address: Unreachable, said as
    the Node client says it (audit, 3 Dec: a ValueError came out of pair and check)."""
    a = str(address or "").strip()
    for pre in ("https://", "http://"):
        if a.lower().startswith(pre):
            a = a[len(pre):]
    a = a.split("/", 1)[0]
    h, port = a, "443"
    if a.startswith("["):
        h, _, rest = a[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else "443"
    elif a.count(":") == 1:
        h, port = a.split(":")
    if not h or not port.isdigit() or not 0 < int(port) < 65536:
        raise Unreachable(f"{address}: not an address; give the first part of the line, e.g. raman-pc.mit.edu:8643")
    return h, int(port)


def _pin_key(address: str) -> str:
    """The pins' key: host:port, lower case, whatever scheme or path was typed (audit, 3 Dec)."""
    try:
        h, p = _split(address)
    except Unreachable:
        return str(address or "").strip().lower()
    return f"{h.lower()}:{p}"


class Unreachable(Exception):
    pass


class Mismatch(Exception):
    """The PC's certificate is not the one the line (or an earlier pairing) names."""


class Client:
    def __init__(self):
        self.state = _load("session.json")          # {address, token}
        self.pins = _load("pins.json")              # {address: fingerprint (64 hex)}
        self._mid = 0
        self._lk = threading.Lock()

    # -- HTTPS with a pinned certificate
    @staticmethod
    def _connect(address: str, timeout: float = TIMEOUT_S):
        """(connection, the certificate's SHA-256 in hex): TLS only, nothing sent yet."""
        host, port = _split(address)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE             # self-signed: the fingerprint is the check (pinned below)
        try:
            c = http.client.HTTPSConnection(host, port, context=ctx, timeout=min(CONNECT_S, timeout))
            c.connect()
            c.sock.settimeout(timeout)
        except (OSError, ssl.SSLError) as exc:
            raise Unreachable(f"cannot reach the Raman PC at {address}: on campus or VPN? Is 'ls6t session' "
                              f"running there? ({exc})") from exc
        return c, hashlib.sha256(c.sock.getpeercert(binary_form=True)).hexdigest().upper()

    def check(self, address: str) -> dict:
        """The certificate check, without a code: the PC's fingerprint, then the same connection with a wrong one,
        which must be refused before anything is sent."""
        try:
            c, fp = self._connect(address, timeout=15)
            c.close()
        except Unreachable as exc:
            return {"ok": False, "error": str(exc)}
        wrong = ("0" if fp[0] != "0" else "1") + fp[1:16]
        sent = True
        try:
            self._post(address, {"jsonrpc": "2.0", "id": 0, "method": "ping"}, None, expect_fp=wrong)
        except Mismatch:
            sent = False
        except Unreachable as exc:
            return {"ok": False, "error": str(exc)}
        pinned = self.pins.get(_pin_key(address)) or self.pins.get(address.lower())
        return {"ok": not sent, "address": address, "fingerprint": _fmt_fp(fp),
                "compare": "the same 16 digits as the third part of the line in the session window",
                "wrong_fingerprint_tried": _fmt_fp(wrong),
                "wrong_fingerprint_refused": not sent,
                "sent_with_the_wrong_fingerprint": "something (a fault: report it)" if sent else "nothing",
                "pinned_here": None if not pinned else (pinned == fp)}

    def _post(self, address: str, msg: dict, token: str | None, expect_fp: str | None = None) -> tuple[int, dict]:
        c, fp = self._connect(address)
        host, port = _split(address)
        try:
            pinned = self.pins.get(_pin_key(address)) or self.pins.get(address.lower())
            if expect_fp is not None:
                if not fp.startswith(_hex(expect_fp)) or len(_hex(expect_fp)) < 16:
                    raise Mismatch(f"the certificate of {address} does not match the fingerprint digits "
                                          f"{expect_fp}: the code was NOT sent. Check the address and the line in the "
                                          "session window")
            elif pinned and pinned != fp:
                raise Mismatch(f"the certificate of {address} changed since this computer last paired with "
                                      "it: refused. If the PC's certificate was renewed, pair again with the line "
                                      "from the session window")
            h = {"Host": f"{host}:{port}" if port != 443 else host, "Content-Type": "application/json",
                 "Accept": "application/json, text/event-stream"}
            if token:
                h["Authorization"] = f"Bearer {token}"
            c.request("POST", "/mcp", body=json.dumps(msg).encode("utf-8"), headers=h)
            r = c.getresponse()
            raw = r.read()
            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                body = {"error": {"message": raw[:300].decode("utf-8", "replace")}}
            if expect_fp is not None and r.status == 200:
                with self._lk:
                    self.pins.pop(address.lower(), None)
                    self.pins[_pin_key(address)] = fp
                    _save("pins.json", dict(self.pins))
            return r.status, body
        except (OSError, http.client.HTTPException) as exc:
            raise Unreachable(f"cannot reach the Raman PC at {address}: on campus or VPN? ({exc})") from exc
        finally:
            c.close()

    def _rpc(self, address, method, params, token, expect_fp=None):
        with self._lk:
            self._mid += 1
            mid = self._mid
        return self._post(address, {"jsonrpc": "2.0", "id": mid, "method": method, "params": params}, token,
                          expect_fp)

    # -- what the chat app sees
    def paired(self) -> bool:
        return bool(self.state.get("address") and self.state.get("token"))

    def tools(self) -> list:
        """pair + the PC's tools; unpaired or unreachable: the tools last seen (they answer "pair first")."""
        if not self.paired():
            return list(LOCAL_TOOLS) + known_tools()
        try:
            st, body = self._rpc(self.state["address"], "tools/list", {}, self.state["token"])
        except (Unreachable, Mismatch):
            return list(LOCAL_TOOLS) + known_tools()
        if st == 401:
            self._drop()
            return list(LOCAL_TOOLS) + known_tools()
        remote = [t for t in (body.get("result") or {}).get("tools", []) if t.get("name") not in LOCAL_NAMES]
        if remote:
            try:
                _save("tools.json", remote)
            except OSError:
                pass
        return list(LOCAL_TOOLS) + (remote or known_tools())

    def _drop(self):
        with self._lk:
            self.state = {}
            _save("session.json", {})

    def pair(self, address: str, code: str, fingerprint: str) -> dict:
        if len(_hex(fingerprint)) < 16:
            return {"ok": False, "error": "the fingerprint is the third part of the line: 16 hex digits"}
        try:
            st, body = self._rpc(address, "tools/call", {"name": "pair", "arguments": {"code": code}}, None,
                                 expect_fp=fingerprint)
        except (Unreachable, Mismatch) as exc:
            return {"ok": False, "error": str(exc)}
        try:
            out = json.loads(body["result"]["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError):
            return {"ok": False, "error": _refusal(address, st, body)}
        if out.get("ok") and out.get("token"):
            with self._lk:
                self.state = {"address": address.lower(), "token": out.pop("token"), "user": out.get("user")}
                _save("session.json", dict(self.state))
            out["paired_with"] = address
        return out

    def call(self, name: str, args: dict) -> dict:
        """A tools/call result for the app."""
        if name == "pair":
            out = self.pair(args.get("address", ""), args.get("code", ""), args.get("fingerprint", ""))
            return _text(out, not out.get("ok"))
        if name == "check_connection":
            out = self.check(args.get("address", ""))
            return _text(out, not out.get("ok"))
        if not self.paired():
            return _text({"ok": False, "error": "pair first: start 'ls6t session' at the Raman PC and give me the "
                                                "line it shows"}, True)
        try:
            st, body = self._rpc(self.state["address"], "tools/call", {"name": name, "arguments": args},
                                 self.state["token"])
        except Unreachable as exc:
            if isinstance(exc.__cause__, socket.gaierror):
                # the PC's name does not resolve: the network, not the session (T9.53, 2 Dec: [Errno 8] led with
                # "the session has probably ended")
                return _text({"ok": False, "error": (
                    f"cannot find the Raman PC's name ({self.state['address']}): this computer is not on the "
                    f"campus network or VPN, or its DNS fails; the session may still be running ({exc})")}, True)
            # paired, and the PC is silent: most often the session ended, which closes its port (T9.46, 2 Dec:
            # "on campus or VPN?" after the admin ended it, and only after a full timeout)
            return _text({"ok": False, "error": (
                f"the Raman PC at {self.state['address']} does not answer: the session has probably ended (at the "
                "Raman, or from the admin page): pair again with the line from a new session. If no session was "
                f"ended: on campus or VPN? ({exc})")}, True)
        except Mismatch as exc:
            return _text({"ok": False, "error": str(exc)}, True)
        if st == 401:
            why, addr = _err_text(body), self.state.get("address") or "the PC"
            self._drop()
            return _text({"ok": False, "error": _refusal(addr, st, body)
                          if why.startswith("no session") else (why or "the session ended: pair again")}, True)
        if "error" in body:
            return _text({"ok": False, "error": _err_text(body) or f"HTTP {st}"}, True)
        return body.get("result") or _text({"ok": False, "error": f"HTTP {st}"}, True)


def _text(obj, is_error: bool) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(obj, default=str)}], "isError": bool(is_error)}


def serve(inp=None, out=None) -> int:
    """The stdio MCP server (newline-delimited JSON-RPC), each request in its own thread."""
    inp = inp or sys.stdin
    out = out or sys.stdout
    cl = Client()
    wlk = threading.Lock()

    def send(obj):
        with wlk:
            out.write(json.dumps(obj, default=str) + "\n")
            out.flush()

    def handle(msg):
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        try:
            if method == "initialize":
                res = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                       "capabilities": {"tools": {"listChanged": True}},
                       "serverInfo": {"name": "ls6t-client", "title": "ls6t: XploRA Raman", "version": __version__},
                       "instructions": INSTRUCTIONS}
            elif method == "ping":
                res = {}
            elif method == "tools/list":
                res = {"tools": cl.tools()}
            elif method == "tools/call":
                was = cl.paired()
                res = cl.call(params.get("name"), params.get("arguments") or {})
                if cl.paired() != was:
                    send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"{method}: not found"}})
                return
            send({"jsonrpc": "2.0", "id": mid, "result": res})
        except Exception as exc:  # noqa: BLE001
            send({"jsonrpc": "2.0", "id": mid, "result": _text({"ok": False, "error": f"{type(exc).__name__}: "
                                                                                     f"{exc}"}, True)})

    for line in inp:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg:          # notifications (initialized, cancelled...)
            continue
        threading.Thread(target=handle, args=(msg,), daemon=True).start()
    return 0


def main(argv=None) -> int:
    """`python -m labspec_translator.client`: the stdio MCP server (no packages needed, any Python 3.8+);
    `... client check ADDRESS`: the certificate check without a code."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["check"]:
        if len(argv) != 2:
            print("usage: python -m labspec_translator.client check ADDRESS   (e.g. raman-pc.mit.edu:8643)")
            return 2
        r = Client().check(argv[1])
        print(json.dumps(r, indent=1))
        return 0 if r.get("ok") else 1
    if argv:
        print("usage: python -m labspec_translator.client [check ADDRESS]")
        return 2
    return serve()


if __name__ == "__main__":
    sys.exit(main())

