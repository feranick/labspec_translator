"""webpanel.py — the operator panel in a web browser (`ls6t panel --web`), standard library only.

On the instrument PC: `ls6t panel --web` serves one page on 127.0.0.1 only, fed by this PC (panel.LocalSource).
On another computer: `ls6t panel --web --ssh USER@PC` serves the same page there, fed by `ls6t panel-feed` on the PC
over one SSH connection (panel.RemoteSource): nothing new listens on the PC.

The page polls the state about once a second (its own connection), shows the instrument and the current request,
STOP (as `ls6t cancel`), and, when a request waits for the operator, the question with "No, do not run" and "Yes, go
ahead" well apart (answerable here only with operator.panel_answers, a person's setting).
The same page is served to other computers over HTTPS by netpanel.py (`ls6t panel --web --network`); its POSTs carry
the header X-Ls6t: 1, which that server requires.

Security: the page can stop a request and answer it, so every request must carry the random key in the address (new
at each start, compared in constant time) and a Host header naming localhost or 127.0.0.1 (DNS rebinding); a POST
with an Origin must come from that same address. Anything else gets 403. The console window keeps the server
running and prints the address.
"""
from __future__ import annotations

import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import __version__

LOCAL_HOSTS = ("127.0.0.1", "localhost")

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>ls6t panel</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d1d1f;--mute:#667;--line:#dde;--ok:#1b7f3b;--bad:#b00020;--warn:#a15c00}
@media (prefers-color-scheme: dark){:root{--bg:#15171a;--card:#1f2226;--ink:#e8e8ea;--mute:#9aa;--line:#333a;
--ok:#4cc27a;--bad:#ff6b7f;--warn:#e0a24a}}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--ink)}
header{display:flex;justify-content:space-between;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
h1{font-size:18px;margin:0}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px;
padding:12px 16px}section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--mute);margin:0 0 8px}
table{width:100%;border-collapse:collapse}td{padding:3px 0;vertical-align:top}td:first-child{color:var(--mute);
width:45%}.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}#conn{font-size:13px}
#stop{background:var(--bad);color:#fff;border:0;border-radius:8px;padding:10px 22px;font-size:16px;font-weight:700;
cursor:pointer}#stop:disabled{opacity:.35;cursor:default}
#q{display:none;border:2px solid var(--warn)}#qtext{white-space:pre-wrap;margin:6px 0 14px}
.answers{display:flex;justify-content:space-between;gap:48px}.answers button{flex:0 0 auto;padding:12px 20px;
font-size:16px;border-radius:8px;border:2px solid var(--line);cursor:pointer;background:var(--card);color:var(--ink)}
#no{border-color:var(--bad)}#yes{border-color:var(--ok)}.answers button:disabled{opacity:.35;cursor:default}
#warn{grid-column:1/-1;display:none;color:var(--warn)}#msg{font-size:13px;color:var(--mute);min-height:1.2em}
</style></head><body>
<header><h1>ls6t &middot; Raman</h1><span id="conn">connecting...</span>
<button id="stop" disabled>STOP</button></header>
<main>
<section id="warn"></section>
<section id="q"><h2>The request waits for the operator</h2><div id="qtext"></div>
<div class="answers"><button id="no">No, do not run</button><button id="yes">Yes, go ahead</button></div>
<div id="qnote"></div></section>
<section><h2>Request</h2><table id="req"></table><div id="msg"></div></section>
<section><h2>Instrument</h2><table id="inst"></table></section>
<section><h2>Bridge (inside LabSpec)</h2><table id="bridge"></table></section>
</main>
<script>
const base = location.pathname.replace(/\\/$/, "");
let S = null, qseq = null;
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const v = (x, u) => (x === null || x === undefined || x === "") ? "&mdash;" : esc(x) + (u ? " " + u : "");
function rows(id, list){ document.getElementById(id).innerHTML =
  list.map(([k, x]) => `<tr><td>${esc(k)}</td><td>${x}</td></tr>`).join(""); }
async function post(path, body){
  const r = await fetch(base + "/" + path, {method:"POST", headers:{"Content-Type":"application/json", "X-Ls6t":"1"},
                        body: JSON.stringify(body || {})});
  return r.json();
}
function show(s){
  S = s; const c = s.connection || {};
  const conn = document.getElementById("conn");
  conn.innerHTML = c.ok ? `<span class="ok">live</span> &middot; ${esc(c.where || "")} &middot; ${esc(s.time || "")}`
                        : `<span class="bad">${esc(c.note || c.error || "not connected")}</span>`;
  const r = s.request || null, i = s.instrument || {}, b = s.bridge || {}, h = s.holder;
  document.getElementById("stop").disabled = !(r && r.active);
  rows("req", r ? [["Request", v(r.request)], ["State", v(r.state)], ["Study", v(r.study)], ["Stage", v(r.stage)],
                   ["Point", r.point !== undefined ? v(r.point + " / " + (r.points ?? "?")) : "&mdash;"],
                   ["Elapsed / estimate", v(r.running_min, "min") + " / " + v(r.estimate_min, "min")],
                   ["Studies done", v((r.studies_done ?? 0) + " of " + (r.studies ?? 0))],
                   ["Held by", h ? v(h.request ? "this request" : (h.action + " (process " + h.pid + ")")) : "nobody"]]
                : [["Request", "none"]]);
  rows("inst", [["Laser", v(i.laser_nm, "nm")], ["Laser shutter", v(i.laser_shutter_label)],
                ["Grating", v(i.grating, "gr/mm")], ["Filter", v(i.filter)], ["Objective", v(i.objective)],
                ["Hole / slit", v(i.hole_um, "&micro;m") + " / " + v(i.slit_um, "&micro;m")],
                ["Stage X / Y / Z", [i.x_um, i.y_um, i.z_um].map(x => v(x)).join(" / ") + " &micro;m"],
                ["Absolute X / Y", [i.x_abs_um, i.y_abs_um].map(x => v(x)).join(" / ")],
                ["XY coordinates", v(i.xy_coordinates)], ["Detector", v(i.detector_temp_c, "&deg;C")],
                ["Read", v(s.status_from)]]);
  rows("bridge", [["Running", b.running ? '<span class="ok">yes</span>' : '<span class="bad">NO</span>'],
                  ["State / command", v(b.state) + (b.verb ? " &middot; " + esc(b.verb) : "")],
                  ["Shutter held by ls6t", String(b.shutter_held) === "1" ? '<span class="warn">YES</span>' : "no"],
                  ["Heartbeat", v(b.age_s, "s ago")], ["LabSpec started", v(b.labspec_started)],
                  ["ls6t", v(s.translator)]]);
  const w = document.getElementById("warn"), ws = s.warnings || [];
  w.style.display = ws.length ? "block" : "none"; w.innerHTML = ws.map(esc).join("<br>");
  const q = s.question, qs = document.getElementById("q");
  if (q) {
    qs.style.display = "block"; qseq = q.seq || null;
    document.getElementById("qtext").textContent = q.text || "";
    const can = !!(q.panel_answers && q.seq && c.ok);
    document.getElementById("yes").disabled = !can; document.getElementById("no").disabled = !can;
    document.getElementById("yes").textContent = q.verb === "notice" ? "OK, go ahead" : "Yes, go ahead";
    document.getElementById("no").textContent = q.verb === "notice" ? "Cancel" : "No, do not run";
    document.getElementById("qnote").innerHTML = can ? `waiting ${esc(Math.round(q.waiting_s))} s`
                                                      : esc(q.why_not_here || "answer it in LabSpec");
  } else { qs.style.display = "none"; qseq = null; }
}
async function tick(){
  try { const r = await fetch(base + "/state", {cache:"no-store"});
        if (r.status === 401) { document.getElementById("conn").innerHTML =
          '<span class="bad">the session ended (the panel restarted?): ask Claude for panel access again</span>';
          document.getElementById("stop").disabled = true; return; }
        show(await r.json()); }
  catch(e){ document.getElementById("conn").innerHTML = '<span class="bad">the panel server is not answering</span>'; }
}
document.getElementById("stop").onclick = async () => {
  if (!confirm("Stop the request? (as ls6t cancel: the runner ends the current command and closes the shutter)")) return;
  const r = await post("stop"); document.getElementById("msg").textContent = r.ok ? "STOP sent" : (r.error || "not sent");
};
async function answer(a){
  const r = await post("answer", {answer: a, seq: qseq});
  document.getElementById("qnote").textContent = r.ok ? ("answered: " + a) : (r.error || "not sent");
}
document.getElementById("yes").onclick = () => answer(S && S.question && S.question.verb === "notice" ? "ok" : "yes");
document.getElementById("no").onclick = () => answer(S && S.question && S.question.verb === "notice" ? "cancel" : "no");
tick(); setInterval(tick, 1000);
</script></body></html>
"""


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, source, port: int = 0, key: str | None = None):
        self.source = source
        self.key = key or secrets.token_urlsafe(24)
        super().__init__(("127.0.0.1", int(port)), _Handler)

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/{self.key}/"


class _Handler(BaseHTTPRequestHandler):
    server: PanelServer
    server_version = f"ls6t-panel/{__version__}"

    def log_message(self, fmt, *args):          # quiet console: the address and errors only
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj, default=str).encode("utf-8"))

    def _route(self) -> str | None:
        """The path after the key, or None (403 sent) when the Host, the key or the Origin is wrong."""
        host = (self.headers.get("Host") or "").strip().lower()
        hn = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        hp = host.rsplit(":", 1)[1] if host.count(":") == 1 else ""
        if hn not in LOCAL_HOSTS or (hp and hp != str(self.server.port)):
            self._json(403, {"error": "forbidden"})
            return None
        parts = urlsplit(self.path).path.split("/", 2)
        key = parts[1] if len(parts) > 1 else ""
        if not hmac.compare_digest(key.encode("utf-8"), self.server.key.encode("utf-8")):
            self._json(403, {"error": "forbidden"})
            return None
        if self.command == "POST":
            origin = self.headers.get("Origin")
            if origin is not None and origin.lower() not in (f"http://127.0.0.1:{self.server.port}",
                                                             f"http://localhost:{self.server.port}"):
                self._json(403, {"error": "forbidden"})
                return None
        return parts[2] if len(parts) > 2 else ""

    def do_GET(self):
        r = self._route()
        if r is None:
            return
        if r in ("", "index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif r == "state":
            self._json(200, self.server.source.get())
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        r = self._route()
        if r is None:
            return
        if self.headers.get("X-Ls6t") != "1":
            # the page sends it; a form on another site cannot (as the network panel and the admin page; audit, 3 Dec)
            self._json(403, {"error": "forbidden"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                raise ValueError("negative Content-Length")
            n = min(n, 65536)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except (ValueError, OSError):
            self._json(400, {"ok": False, "error": "a JSON body"})
            return
        if r == "stop":
            self._json(200, self.server.source.act({"op": "stop"}))
        elif r == "answer":
            self._json(200, self.server.source.act({"op": "answer", "answer": body.get("answer"),
                                                    "seq": body.get("seq")}))
        else:
            self._json(404, {"error": "not found"})


def serve(source, port: int = 0, open_browser: bool = True) -> int:
    """Runs the panel until Ctrl-C (the console window keeps it running)."""
    srv = PanelServer(source, port)
    print(f"ls6t {__version__} browser panel: {srv.url}")
    print("Open that address (it includes its key: keep it to yourself). Close this window or press Ctrl-C to stop "
          "the panel.", flush=True)
    if open_browser:
        try:
            import webbrowser
            threading.Timer(0.5, webbrowser.open, args=(srv.url,)).start()
        except Exception:  # noqa: BLE001
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        try:
            source.close()
        except Exception:  # noqa: BLE001
            pass
    return 0
