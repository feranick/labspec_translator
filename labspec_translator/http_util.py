"""http_util.py — what ls6t's three small web servers share (audit of 2026-12-03: they had drifted).

The local browser panel (webpanel.py, 127.0.0.1), the admin page (adminpanel.py, 127.0.0.1) and the network panel
with the session's /mcp (netpanel.py, HTTPS on the LAN) each have their own routes and their own way in (a key in the
address; a cookie from a one-time link; a bearer token). What they share is here, so a check fixed in one is fixed in
all three:

  * the response headers: no caching, no sniffing, no framing, no referrer, and a Content-Security-Policy that lets
    the pages run their own inline script and style and talk only to their own address;
  * the request body: a Content-Length that is a non-negative number within the route's limit (a negative one made
    `rfile.read(-1)` read until the connection closed; a larger one is refused with 413 and the connection closed,
    so its unread bytes are never taken for the next request), and JSON that is an object;
  * the checks of the local servers: Host is 127.0.0.1 or localhost on this port (DNS rebinding), the key in the
    path (constant time), and for POSTs the header `X-Ls6t: 1` (a form on another site cannot send it) and an Origin,
    when the browser sends one, of this same address.
"""
from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit

LOCAL_HOSTS = ("127.0.0.1", "localhost")
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
SECURITY_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                    "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP}
JSON_LIMIT = 65536


class BodyError(ValueError):
    """A request body refused: `status` is the HTTP status to answer."""

    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status = status


def content_length(headers, limit: int) -> int:
    """The request's Content-Length: missing is 0; not a number or negative: 400; above the limit: 413."""
    raw = headers.get("Content-Length")
    if raw in (None, ""):
        return 0
    try:
        n = int(str(raw).strip())
    except ValueError:
        raise BodyError(400, "Content-Length: a number") from None
    if n < 0:
        raise BodyError(400, "Content-Length: not negative")
    if n > limit:
        raise BodyError(413, "too large")
    return n


def json_object(raw: bytes) -> dict:
    """The body as a JSON object ({} when empty); anything else: 400."""
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise BodyError(400, "a JSON body") from None
    if not isinstance(body, dict):
        raise BodyError(400, "a JSON object")
    return body


def local_host_ok(host_header: str | None, port: int) -> bool:
    """Host is 127.0.0.1 or localhost (on this port when one is given)."""
    host = (host_header or "").strip().lower()
    if host.count(":") == 1:
        name, _, p = host.partition(":")
    else:
        name, p = host, ""
    return name in LOCAL_HOSTS and (not p or p == str(port))


def local_origin_ok(origin: str | None, port: int) -> bool:
    """No Origin (not a browser's cross-site request), or this same local address."""
    return origin is None or origin.lower() in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")


def key_of(path: str) -> tuple[str, str]:
    """(the key, the rest) of a path /<key>/<rest>."""
    parts = urlsplit(path).path.split("/", 2)
    return (parts[1] if len(parts) > 1 else ""), (parts[2] if len(parts) > 2 else "")


def key_ok(given: str, key: str) -> bool:
    return hmac.compare_digest(str(given).encode("utf-8"), str(key).encode("utf-8"))


class Handler(BaseHTTPRequestHandler):
    """The shared base: quiet log, the response headers, JSON answers, the bounded JSON body."""

    def log_message(self, fmt, *args):          # quiet console: each server prints its address and errors only
        pass

    def send_body(self, code: int, body: bytes = b"", ctype: str = "application/json", extra: dict | None = None):
        self.send_response(code)
        if body or code not in (204, 303, 304):
            self.send_header("Content-Type", ctype)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, code: int, obj):
        self.send_body(code, json.dumps(obj, default=str).encode("utf-8"))

    def read_body(self, limit: int = JSON_LIMIT) -> bytes | None:
        """The raw body within the limit, or None after answering 400 / 413 (the connection then closed)."""
        try:
            n = content_length(self.headers, limit)
            return self.rfile.read(n) if n else b""
        except BodyError as exc:
            self.close_connection = True
            self.send_json(exc.status, {"ok": False, "error": str(exc)})
        except OSError:
            self.close_connection = True
        return None

    def read_json(self, limit: int = JSON_LIMIT) -> dict | None:
        """The body as a JSON object, or None after answering 400 / 413."""
        raw = self.read_body(limit)
        if raw is None:
            return None
        try:
            return json_object(raw)
        except BodyError as exc:
            self.send_json(exc.status, {"ok": False, "error": str(exc)})
            return None

    def local_post_ok(self, port: int) -> bool:
        """A POST to a local server: the page's header and its own origin (403 sent otherwise)."""
        if self.headers.get("X-Ls6t") != "1" or not local_origin_ok(self.headers.get("Origin"), port):
            self.send_json(403, {"error": "forbidden"})
            return False
        return True
