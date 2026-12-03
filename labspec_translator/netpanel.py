"""netpanel.py — the browser panel for other computers (`ls6t panel --web --network`), with a one-time link.

On the instrument PC, `ls6t panel --web --network` serves the same page as the local panel (webpanel.PAGE) over HTTPS
on all interfaces (port 8643 unless --network-port), next to the local 127.0.0.1 panel, which stays as it is. A person
on another computer (a Mac, say) asks Claude for panel access: the MCP tool panel_access (or `ls6t panel-code` on the
PC) makes a one-time code and returns the link https://<pc>:<port>/?code=XXXXXXXX with the certificate's SHA-256
fingerprint. There is no login page.

Certificate: <home>/panel/tls. A person's own cert.pem + key.pem there (from IT, say) are used as they are; otherwise
ls6t makes a self-signed EC P-256 certificate (ls6t-cert.pem, ls6t-key.pem) for the PC's names (hostname, FQDN, LAN
IPs), valid 820 days (Apple's limit is 825), made again when a name is missing or it ends within 30 days. Not Let's
Encrypt: it cannot prove the name of a lab PC without public DNS or an open port 80, and it renews every 90 days.

Codes: 8 characters from an alphabet without look-alikes, valid 5 minutes, one use, at most 5 wrong tries (then the
code is void: ask again); a new code replaces the previous one. Only the code's SHA-256 is stored
(<home>/panel/pairing.json), so the MCP server and the panel (two processes) share it.

Requests: the Host must name this PC (its names and IPs; DNS rebinding) or the request gets 403. GET /?code=: a valid
code sets the session cookie (Secure, HttpOnly, SameSite=Lax: Strict is dropped on the redirect after a link opened
from the chat app; Path=/; 12 h or until the panel restarts) and redirects 303 to / so the code leaves the address
bar; any other code waits 1 s and gets a plain 403 page. Without a session, / says to open the link from the chat
(401) and every other path is 401: nothing about the instrument is shown or accepted. With a session: the page, its
state, STOP and the Yes/No answer, as the local panel; POSTs also need the header X-Ls6t: 1 (a form on another site
cannot send it) and, when the browser sends an Origin, this same address.

<home>/panel/web.json {url, port, fingerprint, pid, ...} tells panel_access that the panel runs and where.
Windows: the firewall must allow the port once (as administrator):
    netsh advfirewall firewall add rule name="ls6t panel (network)" dir=in action=allow protocol=TCP localport=8643
          profile=domain,private
"""
from __future__ import annotations

import datetime as _dt
import errno
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import ssl
import subprocess
import threading
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__, config
from .io_util import pid_alive, read_json, write_json

DEFAULT_PORT = 8643
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # no I, L, O, 0, 1
CODE_LEN = 8
CODE_TTL_S = 300
MAX_WRONG = 5
SESSION_S = 12 * 3600
COOKIE = "ls6t_session"
CERT_DAYS = 820
CERT_RENEW_DAYS = 30
FIREWALL_RULE = "ls6t panel (network)"
SESSION_FIREWALL_RULE = "ls6t session"          # the per-machine installer's rule (2026.12.03.10)
START_HINT = ("On the Raman PC: Start menu > ls6t > 'ls6t panel (network)', or in a console: ls6t panel --web "
              "--network")

NO_SESSION_MCP = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": (
    "no ls6t session runs on this PC: its network panel answered. Start 'ls6t session' at the Raman (close the "
    "network panel first: they share the port)")}}).encode("utf-8")
USED_PAGE = ("<!doctype html><html lang=en><meta charset=utf-8><title>ls6t panel</title>"
             "<body style='font:16px system-ui,sans-serif;margin:40px'>"
             "<p>This link was used already or has expired: ask Claude for panel access again.</p></body></html>")
NO_SESSION_PAGE = ("<!doctype html><html lang=en><meta charset=utf-8><title>ls6t panel</title>"
                   "<body style='font:16px system-ui,sans-serif;margin:40px'>"
                   "<p>Open the panel with the link from the chat.</p></body></html>")


# ---------------------------------------------------------------- folders, names

def panel_dir() -> Path:
    return config.home() / "panel"


def tls_dir() -> Path:
    return panel_dir() / "tls"


def web_json() -> Path:
    return panel_dir() / "web.json"


def _ip_ok(s: str) -> bool:
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        return False
    return not (ip.is_unspecified or ip.is_multicast)


def primary_ip() -> str | None:
    """The address other computers reach this PC at: the one the system would send from (a UDP 'connect' sends
    nothing)."""
    for target in ("192.0.2.1", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 9))
                ip = s.getsockname()[0]
            if _ip_ok(ip) and not ip.startswith("127."):
                return ip
        except OSError:
            continue
    return None


def names() -> dict:
    """This PC's names and IPv4 addresses (loopback included: the PC's own browser)."""
    host = socket.gethostname()
    try:
        fqdn = socket.getfqdn()
    except OSError:
        fqdn = host
    ips: list[str] = []
    p = primary_ip()
    if p:
        ips.append(p)
    for n in {host, fqdn}:
        try:
            for fam, _, _, _, sa in socket.getaddrinfo(n, None, socket.AF_INET):
                if sa[0] not in ips and _ip_ok(sa[0]):
                    ips.append(sa[0])
        except OSError:
            pass
    if "127.0.0.1" not in ips:
        ips.append("127.0.0.1")
    dns = []
    for n in (host, fqdn, "localhost"):
        n = (n or "").strip().lower().rstrip(".")
        if n and n not in dns and not _ip_ok(n):
            dns.append(n)
    return {"hostname": host, "fqdn": fqdn, "dns": dns, "ips": ips, "primary_ip": p}


def _url_host(h: str) -> str:
    try:
        return f"[{h}]" if ipaddress.ip_address(h).version == 6 else h
    except ValueError:
        return h


def firewall_command(port: int = DEFAULT_PORT) -> str:
    return (f'netsh advfirewall firewall add rule name="{FIREWALL_RULE}" dir=in action=allow protocol=TCP '
            f'localport={int(port)} profile=domain,private')


def firewall_rule_present(port: int) -> bool | None:
    """Windows: whether an inbound rule of ours allows the port (None: cannot tell, or not Windows)."""
    if os.name != "nt":
        return None
    import re
    found = False
    # the per-machine installer's rule, then the one the guides used before it
    for name in (SESSION_FIREWALL_RULE, FIREWALL_RULE):
        try:
            r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"],
                               capture_output=True, text=True, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return None
        # the port as a number of its own (audit, 3 Dec: '8643' in '18643' counted)
        if r.returncode == 0 and re.search(rf"(?<!\d){int(port)}(?!\d)", r.stdout or ""):
            found = True
            break
    return found


# ---------------------------------------------------------------- certificate

def fingerprint_of(cert_pem: str) -> str:
    der = ssl.PEM_cert_to_DER_cert(cert_pem)
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def _cert_info(cert_pem: bytes) -> dict:
    """The SANs and the end of validity (needs `cryptography`; {} without it)."""
    try:
        from cryptography import x509
    except ImportError:
        return {}
    c = x509.load_pem_x509_certificate(cert_pem)
    dns, ips = [], []
    try:
        san = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        dns = [d.lower() for d in san.get_values_for_type(x509.DNSName)]
        ips = [str(i) for i in san.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        pass
    try:
        end = c.not_valid_after_utc
    except AttributeError:      # cryptography < 42
        end = c.not_valid_after.replace(tzinfo=_dt.timezone.utc)
    return {"dns": dns, "ips": ips, "not_after": end}


def make_cert(cert_path: Path, key_path: Path, dns: list, ips: list, days: int = CERT_DAYS) -> None:
    """A self-signed EC P-256 server certificate for these names (SANs, serverAuth: what browsers check)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    cn = (dns[0] if dns else (ips[0] if ips else "ls6t"))[:64]
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ls6t panel (self-signed)")])
    now = _dt.datetime.now(_dt.timezone.utc)
    sans = [x509.DNSName(d) for d in dns] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - _dt.timedelta(minutes=5))
            .not_valid_after(now + _dt.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=True, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key_bytes = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption())
    tmp = key_path.with_name(key_path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key_bytes)
    os.replace(tmp, key_path)
    tmp_c = cert_path.with_name(cert_path.name + ".tmp")       # atomic, as the key (audit, 3 Dec)
    tmp_c.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    os.replace(tmp_c, cert_path)


def ensure_cert(nm: dict | None = None, extra: list | None = None) -> dict:
    """The certificate the panel serves: the person's own (tls/cert.pem + key.pem) when both are there, else ls6t's
    self-signed one, made (again) when missing, when a name of this PC is not in it, or when it ends soon."""
    d = tls_dir()
    own_c, own_k = d / "cert.pem", d / "key.pem"
    if own_c.exists() and own_k.exists():
        pem = own_c.read_bytes()
        info = _cert_info(pem)
        return {"cert": str(own_c), "key": str(own_k), "own": True, "made": False,
                "fingerprint": fingerprint_of(pem.decode("ascii", "replace")),
                "dns": info.get("dns", []), "ips": info.get("ips", []),
                "not_after": str(info.get("not_after") or "")}
    nm = nm or names()
    dns = list(nm["dns"])
    ips = list(nm["ips"])
    for x in extra or []:
        x = str(x).strip().lower().rstrip(".")
        if not x:
            continue
        if _ip_ok(x):
            if x not in ips:
                ips.append(x)
        elif x not in dns:
            dns.append(x)
    c, k = d / "ls6t-cert.pem", d / "ls6t-key.pem"
    made, why = False, None
    if not _have_cryptography():
        if not (c.exists() and k.exists()):
            raise RuntimeError("the 'cryptography' package is needed to make the panel's certificate")
        why = None                                  # kept as it is: its names cannot be read here
    elif c.exists() and k.exists():
        try:
            info = _cert_info(c.read_bytes())
            missing = [x for x in dns if x not in info["dns"]] + [x for x in ips if x not in info["ips"]]
            left = info["not_after"] - _dt.datetime.now(_dt.timezone.utc)
            if missing:
                why = "names not in it: " + ", ".join(missing)
            elif left < _dt.timedelta(days=CERT_RENEW_DAYS):
                why = f"it ends {info['not_after']:%Y-%m-%d}"
        except Exception as exc:  # noqa: BLE001
            why = f"unreadable ({type(exc).__name__})"
    else:
        why = "none yet"
    if why is not None:
        make_cert(c, k, dns, ips)
        made = True
    pem = c.read_bytes()
    info = _cert_info(pem) or {"dns": dns, "ips": ips}
    return {"cert": str(c), "key": str(k), "own": False, "made": made, "made_because": why,
            "fingerprint": fingerprint_of(pem.decode("ascii")), "dns": info.get("dns", dns),
            "ips": info.get("ips", ips), "not_after": str(info.get("not_after") or "")}


def _have_cryptography() -> bool:
    try:
        import cryptography
        return bool(cryptography.__version__)
    except ImportError:
        return False


# ---------------------------------------------------------------- one-time codes

def _sha(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode("utf-8")).hexdigest()


def pairing_json() -> Path:
    return panel_dir() / "pairing.json"


_plock = threading.Lock()


@contextmanager
def _pairing_locked(wait_s: float = 5.0):
    """pairing.json is shared by the MCP server (makes codes) and the panel (takes them): a lock file between them."""
    lk = panel_dir() / "pairing.lock"
    lk.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with _plock:
        while True:
            try:
                fd = os.open(str(lk), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                break
            except FileExistsError:
                try:
                    if time.time() - lk.stat().st_mtime > 10:       # left by a process that ended
                        lk.unlink()
                        continue
                except OSError:
                    pass
                if time.time() - t0 > wait_s:
                    raise TimeoutError("pairing.json is locked")
                time.sleep(0.02)
        try:
            yield
        finally:
            try:
                lk.unlink()
            except OSError:
                pass


def new_code(now: float | None = None) -> str:
    """A new one-time code (it replaces the previous one). Only its SHA-256 is stored."""
    now = time.time() if now is None else now
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
    with _pairing_locked():
        write_json(pairing_json(), {"code_sha256": _sha(code), "created": now, "expires": now + CODE_TTL_S,
                                    "used": False, "wrong": 0, "max_wrong": MAX_WRONG})
    return code


def redeem(code: str, now: float | None = None) -> tuple[bool, str]:
    """(True, 'ok') once for the current code within its 5 minutes; else (False, why): used, expired, void after
    too many wrong tries, wrong, none."""
    now = time.time() if now is None else now
    with _pairing_locked():
        p = read_json(pairing_json())
        if not isinstance(p, dict) or not p.get("code_sha256"):
            return False, "none"
        if p.get("used"):
            return False, "used"
        if int(p.get("wrong") or 0) >= MAX_WRONG:
            return False, "too many wrong tries"
        if now > float(p.get("expires") or 0):
            return False, "expired"
        if hmac.compare_digest(_sha(str(code or "")), str(p["code_sha256"])):
            p["used"], p["used_at"] = True, now
            write_json(pairing_json(), p)
            return True, "ok"
        p["wrong"] = int(p.get("wrong") or 0) + 1
        write_json(pairing_json(), p)
        return False, "wrong"


# ---------------------------------------------------------------- panel_access / ls6t panel-code

def running() -> dict | None:
    """web.json when its panel process still runs, else None."""
    w = read_json(web_json())
    if not isinstance(w, dict) or not w.get("url"):
        return None
    if pid_alive(w.get("pid")) is False:
        return None
    return w


def port_in_use(port: int, force: bool = False) -> str | None:
    """Why the panel or a session cannot take this port (something already listens on it), or None."""
    if not port:
        return None
    if not force:
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=1.0):
                pass
        except OSError:
            return None
    w = read_json(web_json())
    who = "another program"
    if isinstance(w, dict) and int(w.get("port") or 0) == int(port) and pid_alive(w.get("pid")) is not False:
        who = (f"{'an ls6t session' if w.get('kind') == 'session' else 'the ls6t network panel'} "
               f"(pid {w.get('pid')})")
    return (f"port {port} is in use by {who}: close it first, then start this again. A session includes the network "
            "panel, so the two cannot run together (a 'network panel' shortcut in the Startup folder starts the panel "
            "at login)")


def access(now: float | None = None) -> dict:
    """What panel_access returns: a one-time link to the running network panel, with its certificate fingerprint."""
    w = running()
    if not w:
        return {"ok": False, "running": False,
                "error": "The browser panel for other computers is not running on the Raman PC.",
                "start": START_HINT, "firewall_once": firewall_command(DEFAULT_PORT),
                "note": "Ask the person to start it on the PC (the firewall command is needed once, as "
                        "administrator), then call panel_access again."}
    code = new_code(now)
    link = f"{w['url'].rstrip('/')}/?code={code}"
    others = [f"{u.rstrip('/')}/?code={code}" for u in w.get("other_urls") or []]
    fp = w.get("fingerprint")
    out = {"ok": True, "link": link, "url": w["url"], "link_valid_s": CODE_TTL_S, "fingerprint": fp,
           "note": ("Give the person this link and the fingerprint as they are; never open, fetch or test the link "
                    "yourself (it works once and is theirs). They open it in a browser on their own computer within "
                    "5 minutes; it works once, then the browser keeps the panel until it restarts or for 12 h. "
                    + ("The first time, the browser warns that the certificate is not trusted: accept it only if its "
                       f"SHA-256 fingerprint is {fp}. " if not w.get("own_certificate") else "")
                    + "Their computer must reach the PC (same network or VPN); if the page does not load, the "
                    "Windows firewall needs the port allowed once on the PC, as administrator: "
                    + firewall_command(int(w.get("port") or DEFAULT_PORT)))}
    if others:
        out["other_links"] = others
        out["note"] += " If the link's address does not load, the same code works once in other_links."
    return out


# ---------------------------------------------------------------- the server

class NetPanelServer(ThreadingHTTPServer):
    """HTTPS on all interfaces; the TLS handshake happens in each request's thread (a slow client cannot block
    the others)."""
    daemon_threads = True
    # Windows: SO_REUSEADDR lets a second program listen on a port already in use, and the first keeps the
    # connections (2026-12-02: a network panel started at login took a session's pairing calls). Exclusive there.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, source, port: int = DEFAULT_PORT, link_host: str | None = None, bind: str = "0.0.0.0",
                 write_state: bool = True, mcp=None):
        self.source = source
        self.mcp = mcp                      # a facility session (sessions.Session): /mcp, its MCP server
        self.nm = names()
        extra = [link_host] if link_host else []
        self.tls = ensure_cert(self.nm, extra)
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self.ctx.load_cert_chain(self.tls["cert"], self.tls["key"])
        self.sessions: dict[str, float] = {}
        self._slk = threading.Lock()
        self.allowed = {x.lower() for x in (self.nm["dns"] + self.nm["ips"] + list(self.tls.get("dns") or [])
                                            + list(self.tls.get("ips") or []) + extra) if x}
        self.link_host = link_host or self.nm.get("primary_ip") or self.nm["fqdn"] or "127.0.0.1"
        self._write_state = write_state
        busy = port_in_use(int(port))
        if busy:
            raise OSError(busy)
        try:
            super().__init__((bind, int(port)), _NetHandler)
        except OSError as exc:
            if getattr(exc, "errno", None) in (errno.EADDRINUSE, 10048, 10013) or \
                    getattr(exc, "winerror", None) in (10048, 10013):
                raise OSError(port_in_use(int(port), force=True)) from exc
            raise
        if write_state:
            write_json(web_json(), self.state_info())

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def url(self) -> str:
        return f"https://{_url_host(self.link_host)}:{self.port}/"

    def other_urls(self) -> list:
        out = []
        for h in [self.nm["fqdn"], self.nm["hostname"]] + [i for i in self.nm["ips"] if not i.startswith("127.")]:
            u = f"https://{_url_host(h)}:{self.port}/"
            if h and h.lower() != self.link_host.lower() and u not in out:
                out.append(u)
        return out

    def state_info(self) -> dict:
        return {"url": self.url, "port": self.port, "fingerprint": self.tls["fingerprint"], "pid": os.getpid(),
                "host": socket.gethostname(), "other_urls": self.other_urls(), "own_certificate": self.tls["own"],
                "certificate": self.tls["cert"], "started": time.time(), "version": __version__,
                "kind": "session" if self.mcp is not None else "panel"}

    # sessions: only their SHA-256 kept, in memory (a restart ends them)
    def new_session(self) -> str:
        tok = secrets.token_urlsafe(32)
        with self._slk:
            now = time.time()
            for h in [h for h, t in self.sessions.items() if t < now]:
                del self.sessions[h]
            self.sessions[hashlib.sha256(tok.encode()).hexdigest()] = now + SESSION_S
        return tok

    def session_ok(self, tok: str | None) -> bool:
        if not tok:
            return False
        with self._slk:
            t = self.sessions.get(hashlib.sha256(tok.encode()).hexdigest())
        return bool(t and t > time.time())

    def finish_request(self, request, client_address):
        request.settimeout(30)
        try:
            tls = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):       # a browser refusing the certificate, a port scan
            return
        try:
            self.RequestHandlerClass(tls, client_address, self)
        finally:
            try:
                tls.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            tls.close()

    def server_close(self):
        super().server_close()
        if self._write_state:
            w = read_json(web_json())
            if isinstance(w, dict) and w.get("pid") == os.getpid():
                try:
                    web_json().unlink()
                except OSError:
                    pass


def _split_host(host: str) -> tuple[str, str]:
    host = host.strip().lower()
    if host.startswith("["):
        name, _, rest = host[1:].partition("]")
        return name, rest[1:] if rest.startswith(":") else ""
    if host.count(":") == 1:
        a, b = host.rsplit(":", 1)
        return a, b
    return host, ""


class _NetHandler(BaseHTTPRequestHandler):
    server: NetPanelServer
    server_version = f"ls6t-panel/{__version__}"
    protocol_version = "HTTP/1.1"          # keep-alive: one TLS handshake, not one per second
    timeout = 60

    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes = b"", ctype: str = "application/json", extra: dict | None = None):
        self.send_response(code)
        if body or code != 303:
            self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj, default=str).encode("utf-8"))

    def _host_ok(self) -> bool:
        name, port = _split_host(self.headers.get("Host") or "")
        if not name or name.rstrip(".") not in self.server.allowed:
            return False
        return port == str(self.server.port) if port else self.server.port == 443

    def _token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            c = SimpleCookie()
            c.load(raw)
        except Exception:  # noqa: BLE001
            return None
        m = c.get(COOKIE)
        return m.value if m else None

    def _refuse_host(self):
        self.close_connection = True
        self._send(403, b"forbidden: this address does not name this PC", "text/plain; charset=utf-8")

    def do_GET(self):
        if not self._host_ok():
            return self._refuse_host()
        u = urlsplit(self.path)
        if u.path == "/mcp":                # no server-sent event stream: POST only (allowed by the MCP spec)
            return self._send(405, b"", extra={"Allow": "POST"})
        q = parse_qs(u.query)
        if u.path == "/" and "code" in q:
            ok, _why = redeem(q["code"][0])
            if ok:
                tok = self.server.new_session()
                return self._send(303, b"", extra={
                    "Location": "/",
                    "Set-Cookie": f"{COOKIE}={tok}; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_S}"})
            time.sleep(1.0)
            return self._send(403, USED_PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if not self.server.session_ok(self._token()):
            if u.path in ("/", "/index.html"):
                return self._send(401, NO_SESSION_PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return self._json(401, {"error": "no session: open the panel with the link from the chat"})
        if u.path in ("/", "/index.html"):
            from .webpanel import PAGE
            return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if u.path == "/state":
            return self._json(200, self.server.source.get())
        return self._json(404, {"error": "not found"})

    def do_DELETE(self):
        if not self._host_ok():
            return self._refuse_host()
        self._send(405 if urlsplit(self.path).path == "/mcp" else 404, b"")

    def do_HEAD(self):
        if not self._host_ok():
            return self._refuse_host()
        self._send(401 if not self.server.session_ok(self._token()) else 200, b"")

    def do_POST(self):
        if not self._host_ok():
            return self._refuse_host()
        p = urlsplit(self.path).path
        limit = 4 * 1024 * 1024 if p == "/mcp" else 65536
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                # a negative length would read until the connection closes (audit, 3 Dec)
                raise ValueError("negative Content-Length")
            if n > limit:
                self.close_connection = True
                return self._json(413, {"ok": False, "error": "too large"})
            raw = self.rfile.read(n) if n else b""
        except (ValueError, OSError):
            self.close_connection = True
            return self._json(400, {"ok": False, "error": "a JSON body"})
        if p == "/mcp" and self.server.mcp is None:
            # the network panel alone: say so to a session client (2026-12-02: it got the panel's 401)
            return self._send(404, NO_SESSION_MCP, "application/json")
        if p == "/mcp" and self.server.mcp is not None:
            # the facility session's MCP server (Streamable HTTP, JSON responses): its own auth (a bearer token
            # from pairing; never the panel's cookie)
            code, hdrs, body = self.server.mcp.handle_mcp(dict(self.headers.items()), raw)
            return self._send(code, body, hdrs.pop("Content-Type", "application/json"), hdrs)
        if not self.server.session_ok(self._token()):
            return self._json(401, {"ok": False, "error": "no session: open the panel with the link from the chat"})
        if self.headers.get("X-Ls6t") != "1":
            return self._json(403, {"ok": False, "error": "forbidden"})
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() != "https://" + (self.headers.get("Host") or "").strip().lower():
            return self._json(403, {"ok": False, "error": "forbidden"})
        try:
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json(400, {"ok": False, "error": "a JSON body"})
        if p == "/stop":
            return self._json(200, self.server.source.act({"op": "stop"}))
        if p == "/answer":
            return self._json(200, self.server.source.act({"op": "answer", "answer": body.get("answer"),
                                                           "seq": body.get("seq")}))
        return self._json(404, {"ok": False, "error": "not found"})


def serve(source, port: int = DEFAULT_PORT, link_host: str | None = None, local_port: int = 0,
          open_browser: bool = True) -> int:
    """The network panel in a background thread, and the local panel (as `ls6t panel --web`) until Ctrl-C."""
    from . import webpanel as WP
    if not _have_cryptography() and not ((tls_dir() / "cert.pem").exists() and (tls_dir() / "key.pem").exists()):
        print("ls6t: the network panel needs the 'cryptography' package to make its certificate "
              "(pip install cryptography; the Windows installer includes it), or your own cert.pem and key.pem in "
              f"{tls_dir()}", flush=True)
        return 2
    try:
        srv = NetPanelServer(source, port, link_host)
    except OSError as exc:
        w = read_json(web_json()) or {}
        print(f"ls6t: cannot serve the network panel on port {port}: {exc}"
              + (f" (web.json says process {w.get('pid')} serves it already)" if w.get("pid") else ""), flush=True)
        return 2
    t = srv.tls
    print(f"ls6t {__version__} browser panel for other computers: {srv.url}"
          + (f"  (also {', '.join(srv.other_urls())})" if srv.other_urls() else ""))
    print(f"Certificate ({'yours' if t['own'] else 'self-signed by ls6t'}, {t['cert']}): SHA-256 {t['fingerprint']}"
          + (f"  [made now: {t.get('made_because')}]" if t.get("made") else ""))
    print("To open it on another computer: ask Claude for panel access (or run `ls6t panel-code` here) and open "
          "that link there; the first time, accept the certificate only if its SHA-256 fingerprint matches.")
    if os.name == "nt" and not firewall_rule_present(srv.port):
        print("The Windows firewall must allow the port once. In a console run as administrator:\n  "
              + firewall_command(srv.port))
    print("", flush=True)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        return WP.serve(source, local_port, open_browser)
    finally:
        srv.shutdown()
        srv.server_close()
