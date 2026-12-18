"""webpanel.py — the operator panel in a web browser (`ls6t panel --web`), and its page for other computers.

On the instrument PC: `ls6t panel --web` serves one page on 127.0.0.1 only, fed by this PC (panel.LocalSource).
On another computer: `ls6t panel --web --ssh USER@PC` serves the same page there, fed by `ls6t panel-feed` on the PC
over one SSH connection (panel.RemoteSource): nothing new listens on the PC.

The page polls the state about once a second (its own connection), shows the instrument and the current request,
STOP (as `ls6t cancel`), and, when a request waits for the operator, the question with "No, do not run" and "Yes, go
ahead" well apart (answerable here only with operator.panel_answers, a person's setting).

Security (lab_translator.web, labt's shared checks since 2026.12.09.9): the page can stop a request and answer it, so
every request must carry the random key in the address (new at each start, compared in constant time) and a Host
header naming localhost or 127.0.0.1 (DNS rebinding); a POST needs the page's header X-Ls6t: 1 and, when the browser
sends an Origin, this same address. Anything else gets 403.

For other computers (labt step 6): labt's HTTPS server (lab_translator.netpanel) serves the same page through a
one-time link, with `NetPanel` (page, view, stop, answer) over the same source: in a facility session (the session's
own server, port 8643) and with `ls6t panel --web --network` (that server alone, next to the local panel). Its files:
web.json and the one-time codes in live\\ on a facility PC (sessions.panel_link reads the same ones), else in
<home>\\panel; the certificate in the facility folder's tls\\ (else <home>\\panel\\tls). `access()` is panel_access and
`ls6t panel-code`.
"""
from __future__ import annotations

import secrets
import threading
from pathlib import Path

from lab_translator import web

from . import __version__, config

LOCAL_HOSTS = ("127.0.0.1", "localhost")
DEFAULT_PORT = 8643
FIREWALL_RULE = "ls6t panel (network)"
SESSION_FIREWALL_RULE = "ls6t session"          # the per-machine installer's rule (2026.12.03.10)
START_HINT = ("On the Raman PC: Start menu > ls6t > 'ls6t panel (network)', or in a console: ls6t panel --web "
              "--network (a facility session serves it itself: start 'ls6t session')")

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
const STATE = "__STATE__";      // "state" here; "view" on labt's server for other computers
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
  try { const r = await fetch(base + "/" + STATE, {cache:"no-store"});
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
  // the question answered is named by its seq (here and on labt's server, which passes the body on): a click never
  // answers a newer question than the one shown
  const req = (S && S.request && S.request.request) || "";
  const r = await post("answer", {answer: a, seq: qseq, yes: (a === "yes" || a === "ok"), request: req});
  document.getElementById("qnote").textContent = r.ok ? ("answered: " + a) : (r.error || "not sent");
}
document.getElementById("yes").onclick = () => answer(S && S.question && S.question.verb === "notice" ? "ok" : "yes");
document.getElementById("no").onclick = () => answer(S && S.question && S.question.verb === "notice" ? "cancel" : "no");
tick(); setInterval(tick, 1000);
</script></body></html>
"""


def page(state: str = "state") -> str:
    """The page, polling `state` (the local server's route) or `view` (labt's network server)."""
    return PAGE.replace("__STATE__", state)


class PanelServer(web.LocalServer):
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


class _Handler(web.Handler):
    """The local panel's routes; the headers, the body and the local checks are labt's (lab_translator.web, shared
    with the admin page and the network server)."""
    server: PanelServer
    tool = "Ls6t"                               # the page's header X-Ls6t: 1
    server_version = f"ls6t-panel/{__version__}"
    _send = web.Handler.send_body
    _json = web.Handler.send_json

    def _route(self) -> str | None:
        """The path after the key, or None (403 sent) when the Host, the key or (POST) the header or Origin is wrong."""
        key, rest = web.key_of(self.path)
        if not web.local_host_ok(self.headers.get("Host"), self.server.port) or not web.key_ok(key, self.server.key):
            self._json(403, {"error": "forbidden"})
            return None
        if self.command == "POST" and not self.post_ok():
            return None
        return rest

    def do_GET(self):
        r = self._route()
        if r is None:
            return
        if r in ("", "index.html"):
            self._send(200, page().encode("utf-8"), "text/html; charset=utf-8")
        elif r == "state":
            self._json(200, self.server.source.get())
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        r = self._route()
        if r is None:
            return
        body = self.read_json()
        if body is None:
            return
        if r == "stop":
            self._json(200, self.server.source.act({"op": "stop"}))
        elif r == "answer":
            self._json(200, self.server.source.act({"op": "answer", "answer": body.get("answer"),
                                                    "seq": body.get("seq")}))
        else:
            self._json(404, {"error": "not found"})


def serve(source, port: int = 0, open_browser: bool = True) -> int:
    """Runs the panel until Ctrl-C (the console window keeps it running), or until the installer asks ls6t's
    processes to end (lifecycle)."""
    from . import lifecycle
    lifecycle.watch_exit()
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


# ---------------------------------------------------------------- for other computers (labt's HTTPS server)

class NetPanel:
    """ls6t's browser panel for labt's server (lab_translator.netpanel): page(), view(query), stop(request),
    answer(request, yes), over a panel source (panel.LocalSource): the same state and actions as the local page, the
    status window and the session window."""

    def __init__(self, source=None):
        if source is None:
            from . import panel as PN
            source = PN.LocalSource()
        self.source = source

    def page(self) -> str:
        return page("view")

    def view(self, query: dict | None = None) -> dict:
        return self.source.get() or {}

    def stop(self, request=None, body: dict | None = None) -> dict:
        return self.source.act({"op": "stop"})

    def answer(self, request, yes: bool, body: dict | None = None) -> dict:
        """The question the page showed (its seq, in the body labt passes on since labt .24): yes or no (ok or cancel
        for a notice). A click without its seq, or on a question no longer waiting, is refused by the source, and the
        page shows why."""
        seq = (body or {}).get("seq")
        q = (self.source.get() or {}).get("question") or {}
        if q.get("verb") == "notice":
            a = "ok" if yes else "cancel"
        else:
            a = "yes" if yes else "no"
        return self.source.act({"op": "answer", "answer": a, "seq": str(seq) if seq else None})

    def close(self) -> None:
        try:
            self.source.close()
        except Exception:  # noqa: BLE001
            pass


def net_dirs() -> tuple[Path, Path]:
    """(the folder of web.json, the file of the one-time codes): live\\ on a facility PC (where a session's server
    and sessions.panel_link keep them), else <home>\\panel."""
    if config.facility_active():
        from lab_translator.sessions import Files
        from .facility import FAC
        return FAC.live_dir(), Files(FAC).panel_codes_path()
    d = config.home() / "panel"
    return d, d / "panel_codes.json"


def tls_dir() -> Path:
    """The certificate's folder: the facility folder's tls\\ (made by `ls6t admin init`), else <home>\\panel\\tls
    (a person's own cert.pem + key.pem there are used as they are; else ls6t-cert.pem, made by labt)."""
    if config.facility_active():
        from .facility import FAC
        return FAC.tls_dir()
    return config.home() / "panel" / "tls"


def firewall_command(port: int = DEFAULT_PORT) -> str:
    """The command that lets other computers reach this port. On the session's port: the admin page's and the
    installer's own (the rule 'ls6t session', on every network, tied to the setup's Python; labt 2026.12.18.2). On
    another port: a rule for that port alone, on every network (never tied to the programs: that would first delete
    their rules, the session's among them)."""
    from lab_translator import tls
    if int(port) == DEFAULT_PORT:
        return tls.firewall_command(SESSION_FIREWALL_RULE, DEFAULT_PORT, tls.setup_programs())
    return tls.firewall_command(FIREWALL_RULE, int(port))


def running() -> dict | None:
    """web.json of the server for other computers (a session's or the network panel's), when it runs."""
    from lab_translator import netpanel as LNP
    return LNP.running(net_dirs()[0])


def access() -> dict:
    """panel_access and `ls6t panel-code`: a one-time link to the panel for other computers (a session's server or
    the network panel) with its certificate's fingerprint, or how to start it."""
    from lab_translator import netpanel as LNP
    status_dir, code_file = net_dirs()
    st = LNP.running(status_dir)
    port = int((st or {}).get("port") or DEFAULT_PORT)
    if not st:
        return {"ok": False, "running": False,
                "error": "The browser panel for other computers is not running on the Raman PC.",
                "start": START_HINT, "firewall_once": firewall_command(DEFAULT_PORT),
                "note": "Ask the person to start it on the PC (the firewall command is needed once, as "
                        "administrator), then call panel_access again."}
    r = LNP.access(status_dir, code_file)
    if r.get("ok"):
        r["note"] = ("Give the person this link and the fingerprint as they are; never open, fetch or test the link "
                     "yourself (it works once and is theirs). " + str(r.get("note") or "")
                     + ". Their computer must reach the PC (same network or VPN); if the page does not load, the "
                     "Windows firewall needs the port allowed once on the PC, as administrator: "
                     + firewall_command(port))
    return r


def network_server(source, port: int = DEFAULT_PORT, link_host: str | None = None, bind: str = "0.0.0.0"):
    """labt's HTTPS server with ls6t's page for other computers (no /mcp: a session's server has that), bound and
    ready: serve_forever in a thread. On a facility PC with no --network-host, its links use the admin's address. RuntimeError when the port is taken (it says by whom) or no certificate can be
    made."""
    from lab_translator import netpanel as LNP
    status_dir, code_file = net_dirs()
    if not link_host and config.facility_active():       # the admin page's "For users" address, as the sessions use
        from .facility import address
        link_host = address()
    return LNP.make_server("ls6t", tls_dir(), status_dir, int(port), bind=bind, panel=NetPanel(source),
                           code_file=code_file, link_host=link_host)


def serve_network(source, port: int = DEFAULT_PORT, link_host: str | None = None, local_port: int = 0,
                  open_browser: bool = True) -> int:
    """`ls6t panel --web --network`: labt's HTTPS server with ls6t's page for other computers, in a background
    thread, and the local panel (as `ls6t panel --web`) until Ctrl-C."""
    from lab_translator import netpanel as LNP, tls
    status_dir = net_dirs()[0]
    try:
        srv = network_server(source, port, link_host)
    except (RuntimeError, OSError) as exc:
        print(f"ls6t: cannot serve the browser panel for other computers on port {port}: {exc}", flush=True)
        return 2
    c = srv.cert
    print(f"ls6t {__version__} browser panel for other computers: {srv.url}")
    print(f"Certificate ({'yours' if c.get('own') else 'self-signed by ls6t'}, {c['cert']}): SHA-256 {c['fingerprint']}"
          + (f"  [made now: {c.get('made_because')}]" if c.get("made") else ""))
    print("To open it on another computer: ask Claude for panel access (or run `ls6t panel-code` here) and open "
          "that link there; the first time, accept the certificate only if its SHA-256 fingerprint matches.")
    if tls.firewall_rule_present(srv.port, (SESSION_FIREWALL_RULE, FIREWALL_RULE), tls.setup_programs()) is False:
        print("The Windows firewall must allow the port once. In a console run as administrator:\n  "
              + firewall_command(srv.port))
    print("", flush=True)
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
    th.start()
    try:
        return serve(source, local_port, open_browser)
    finally:
        srv.shutdown()
        srv.server_close()
        LNP.clear_status(status_dir)
