"""The three web servers' shared part (http_util.py; audit of 2026-12-03: they had drifted): one set of response
headers, one bounded JSON body reader, one set of local checks, in the local panel, the admin page and the network
panel alike."""
import http.client
import json
import ssl
import threading

import pytest

from labspec_translator import adminpanel as AP, http_util as HU, webpanel as WP


class _H(dict):
    def get(self, k, d=None):
        return super().get(k, d)


def test_content_length_and_json_rules():
    assert HU.content_length(_H(), 10) == 0
    assert HU.content_length(_H({"Content-Length": " 7 "}), 10) == 7
    for bad, status in (("-1", 400), ("x", 400), ("11", 413)):
        with pytest.raises(HU.BodyError) as ei:
            HU.content_length(_H({"Content-Length": bad}), 10)
        assert ei.value.status == status, bad
    assert HU.json_object(b"") == {} and HU.json_object(b'{"a": 1}') == {"a": 1}
    for bad in (b"[]", b'"x"', b"{"):
        with pytest.raises(HU.BodyError):
            HU.json_object(bad)
    assert HU.local_host_ok("127.0.0.1:8000", 8000) and HU.local_host_ok("localhost", 8000)
    assert not HU.local_host_ok("127.0.0.1:8001", 8000) and not HU.local_host_ok("evil.example:8000", 8000)
    assert HU.local_origin_ok(None, 5) and HU.local_origin_ok("http://localhost:5", 5)
    assert not HU.local_origin_ok("http://evil.example", 5)
    assert HU.key_of("/abc/state?x=1") == ("abc", "state") and HU.key_of("/abc") == ("abc", "")


def _req(port, method, path, body=None, headers=None, tls=None):
    c = (http.client.HTTPSConnection("127.0.0.1", port, context=tls, timeout=10) if tls
         else http.client.HTTPConnection("127.0.0.1", port, timeout=10))
    h = {"Host": f"127.0.0.1:{port}"}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r, raw


def test_the_local_servers_share_headers_and_body_rules(tmp_path):
    from labspec_translator import panel as PN
    web = WP.PanelServer(PN.LocalSource(), 0)
    adm = AP.AdminServer(AP.LocalAdmin(), 0)
    for s in (web, adm):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        for s, post in ((web, f"/{web.key}/stop"), (adm, f"/{adm.key}/act")):
            r, _ = _req(s.port, "GET", f"/{s.key}/")
            assert r.status == 200
            for k, v in HU.SECURITY_HEADERS.items():
                assert r.getheader(k) == v, (type(s).__name__, k)
            # a body over the limit: 413, not a truncated read (its rest would have been the next request)
            big = b"{" + b" " * (300000) + b"}"
            r, _ = _req(s.port, "POST", post, big, {"X-Ls6t": "1", "Content-Type": "application/json"})
            assert r.status == 413, type(s).__name__
            r, _ = _req(s.port, "POST", post, b"[]", {"X-Ls6t": "1", "Content-Type": "application/json"})
            assert r.status == 400
            r, _ = _req(s.port, "POST", post, b"{}", {"Content-Type": "application/json"})
            assert r.status == 403                                    # no X-Ls6t
    finally:
        for s in (web, adm):
            s.shutdown()
            s.server_close()
    pytest.importorskip("cryptography")


def test_the_network_panel_sends_the_same_headers(tmp_path):
    pytest.importorskip("cryptography")
    from labspec_translator import netpanel as NP, panel as PN
    srv = NP.NetPanelServer(PN.LocalSource(), 0, "127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        tls = ssl.create_default_context(cafile=srv.tls["cert"])
        r, _ = _req(srv.port, "GET", "/", tls=tls)
        assert r.status == 401
        for k, v in HU.SECURITY_HEADERS.items():
            assert r.getheader(k) == v, k
        r, raw = _req(srv.port, "POST", "/stop", b"{}", {"Content-Length": "-1"}, tls=tls)
        assert r.status == 400
        r, raw = _req(srv.port, "POST", "/stop", b"x" * 70000, {"Content-Type": "application/json"}, tls=tls)
        assert r.status == 413
        assert json.loads(raw)["error"] == "too large"
    finally:
        srv.shutdown()
        srv.server_close()
