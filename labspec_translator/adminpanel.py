"""adminpanel.py — the facility's admin page (`ls6t admin`), standard library only.

On the instrument PC, in a console run as Administrator: `ls6t admin` serves one page on 127.0.0.1 (a random key in
the address, the Host checked, POSTs need the header X-Ls6t: 1 and a same-address Origin, as the local panel). From
the admin's own computer: `ls6t admin --ssh USER@PC` serves the page there, fed by `ls6t admin-feed` on the PC over one
SSH connection (nothing new listens on the PC).

The page is the only writer of the facility policy (facility.save_policy: a Windows Administrator, a valid policy,
an atomic write, a log line). Sections: Limits (the policy's next to the instrument's own, the profile's), Defaults,
Users (every account the policy lists or that ran a request; allowed, kinds, unsupervised, longest request and
session, lower caps, contact), Admins, Sessions (the session server of step 2), Usage (filter, CSV for billing), For
users (this PC's address, the panel's port and certificate fingerprint), Changes (the policy log).
Accounts listed as admins but not elevated see the page read-only; everybody else is refused ("ask the instrument's
admin").
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import __version__, config, facility as FA
from .io_util import read_json

LOCAL_HOSTS = ("127.0.0.1", "localhost")


# ---------------------------------------------------------------- what the page asks for (here, or over SSH)

def _can_view() -> tuple[bool, str]:
    if not config.facility_active():
        return False, ("this PC has no facility folder yet: in a console run as Administrator, `ls6t admin init` "
                       "makes it (it copies this account's profile and learned data there)")
    a = FA.access()
    if a["mode"] != "admin":
        return False, f"the admin page is for the instrument's admins: {FA.NOT_ADMIN}"
    return True, ""


def _policy_raw() -> dict:
    """The policy as stored (also when invalid, so the admin can fix it), else a new one from the profile."""
    from . import profile as P
    pol = read_json(FA.policy_path())
    return pol if isinstance(pol, dict) else FA.default_policy(P.load())


def _for_users() -> dict:
    from . import client as CL
    out = {"client_link": CL.MCPB_LINK, "client_script": CL.SCRIPT_LINK, "client_python": CL.ZIP_LINK,
           "client_note": "USER_GUIDE.md, section 1"}
    try:
        from . import netpanel as NP
        nm = NP.names()
        out.update(hostname=nm["hostname"], fqdn=nm["fqdn"], address=nm.get("primary_ip"), ips=nm["ips"])
        w = read_json(NP.web_json()) or {}
        out["port"] = w.get("port") or NP.DEFAULT_PORT
        out["panel_running"] = NP.running() is not None
        fp = w.get("fingerprint")
        if not fp:
            for c in (NP.tls_dir() / "cert.pem", NP.tls_dir() / "ls6t-cert.pem"):
                if c.exists():
                    fp = NP.fingerprint_of(c.read_text(encoding="ascii", errors="replace"))
                    break
        out["fingerprint"] = fp
    except Exception as exc:  # noqa: BLE001 - only shown
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def data(since: str | None = None, until: str | None = None, user: str | None = None) -> dict:
    ok, why = _can_view()
    if not ok:
        return {"ok": False, "error": why}
    from . import profile as P
    from .format import KINDS
    prof = P.load()
    pol = _policy_raw()
    users = FA.known_users(pol)
    admins = {FA.norm(a) for a in (pol.get("admins") or []) if isinstance(a, str)}
    for u in users:
        u["admin"] = FA.norm(u["user"]) in admins
        e = FA.effective(pol, u["user"], prof)
        u.update(settings=FA._user_entry(pol, u["user"]), effective={k: e.get(k) for k in (
            "allowed", "kinds", "unsupervised", "request_hours_max", "session_hours_max", "limits", "email")})
    rows = FA.read_usage(since or None, until or None, user or None)
    return {"ok": True, "translator": __version__, "access": FA.access(pol), "writable": FA.is_windows_admin() and not FA.forced_user(),
            "facility": str(config.facility_dir()), "policy": pol, "policy_problems": FA.check_policy(pol, prof),
            "instrument_max": FA.instrument_max(prof), "limit_text": FA.LIMIT_TEXT, "kinds": list(KINDS),
            "users": users, "session": _session(), "usage": rows[:1000], "usage_count": len(rows),
            "for_users": _for_users(), "log": FA.policy_log(30)}


def _session() -> dict | None:
    from . import sessions as SS
    return SS.current()


def _end_session(stop_request: bool) -> dict:
    """Asks the running session to end (session_end.json; it sees it within a second or two and revokes its token)."""
    from . import sessions as SS
    if not FA.is_windows_admin() or FA.forced_user():
        return {"ok": False, "error": f"only a Windows Administrator (elevated) ends a session: {FA.NOT_ADMIN}"}
    cur = SS.current()
    if not cur:
        return {"ok": False, "error": "no session is running"}
    # a file of its own, not session.json, which the session rewrites (audit, 3 Dec)
    SS.request_end(FA.current_user(), bool(stop_request), cur.get("pid"))
    try:
        with open(FA.policy_path().with_name("policy_log.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": FA.current_user(),
                                 "change": f"ended {cur.get('user')}'s session"
                                           + (" and stopped its request" if stop_request else "")}) + "\n")
    except OSError:
        pass
    return {"ok": True, "ended": cur.get("user"), "stop_request": bool(stop_request),
            "note": "the session ends within a few seconds"}


def _num(v):
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return v                     # left as given: the policy check names it


def _clean_settings(s: dict) -> dict:
    """A user's (or the defaults') settings from the page: empty fields left out."""
    out = {}
    for k, v in (s or {}).items():
        if k not in FA.USER_KEYS or v is None or v == "":
            continue
        if k in ("request_hours_max", "session_hours_max"):
            v = _num(v)
        elif k == "limits":
            v = {lk: _num(lv) for lk, lv in (v or {}).items() if lv not in (None, "")}
            if not v:
                continue
        out[k] = v
    return out


def act(cmd: dict) -> dict:
    """A change from the page: set_limits, set_defaults, set_user, remove_user, set_admins, end_session."""
    op = str((cmd or {}).get("op") or "")
    if op == "data":
        return data(cmd.get("since"), cmd.get("until"), cmd.get("user"))
    if op == "csv":
        ok, why = _can_view()                       # not the whole page's data again (audit, 3 Dec)
        if not ok:
            return {"ok": False, "error": why}
        return {"ok": True, "csv": FA.usage_csv(FA.read_usage(cmd.get("since") or None, cmd.get("until") or None,
                                                              cmd.get("user") or None))}
    ok, why = _can_view()
    if not ok:
        return {"ok": False, "error": why}
    pol = _policy_raw()
    try:
        if op == "set_limits":
            pol["limits"] = {k: _num(v) for k, v in (cmd.get("limits") or {}).items() if v not in (None, "")}
            change = f"limits: {json.dumps(pol['limits'])}"
        elif op == "set_defaults":
            pol["defaults"] = _clean_settings(cmd.get("defaults") or {})
            change = f"defaults: {json.dumps(pol['defaults'])}"
        elif op == "set_user":
            name = str(cmd.get("user") or "").strip()
            if not name:
                return {"ok": False, "error": "the account (DOMAIN\\user)"}
            users = dict(pol.get("users") or {})
            for k in list(users):
                if FA.norm(k) == FA.norm(name):
                    del users[k]
            users[name] = _clean_settings(cmd.get("settings") or {})
            pol["users"] = users
            change = f"user {name}: {json.dumps(users[name])}"
        elif op == "remove_user":
            name = str(cmd.get("user") or "").strip()
            pol["users"] = {k: v for k, v in (pol.get("users") or {}).items() if FA.norm(k) != FA.norm(name)}
            change = f"user {name} removed (the defaults apply)"
        elif op == "set_admins":
            adm = cmd.get("admins")
            if isinstance(adm, str):
                adm = [a.strip() for a in adm.replace(",", "\n").splitlines() if a.strip()]
            pol["admins"] = adm
            change = f"admins: {json.dumps(adm)}"
        elif op == "end_session":
            return _end_session(bool(cmd.get("stop_request")))
        else:
            return {"ok": False, "error": f"unknown op {op!r}"}
        return FA.save_policy(pol, change)
    except PermissionError as exc:
        return {"ok": False, "error": str(exc)}


class LocalAdmin:
    def act(self, cmd: dict) -> dict:
        return act(cmd)

    def close(self):
        pass


class RemoteAdmin:
    """The page on the admin's computer, fed by `ls6t admin-feed` on the PC over SSH (panel.RemoteSource)."""

    def __init__(self, target: str, remote_cmd: str = "ls6t admin-feed", argv: list | None = None):
        from .panel import RemoteSource
        self.src = RemoteSource(target, remote_cmd, argv=argv)

    def act(self, cmd: dict) -> dict:
        for _ in range(100):                          # the first call waits for the connection
            if self.src.get().get("connection", {}).get("ok"):
                break
            time.sleep(0.1)
        r = self.src.act(cmd, timeout_s=30.0)
        if not r.get("ok") and "not connected" in str(r.get("error")):
            r["error"] += f" ({self.src.get().get('connection', {}).get('note', '')})"
        return r

    def close(self):
        self.src.close()


def feed(inp=None, out=None, hello_s: float = 10.0) -> int:
    """`ls6t admin-feed`: commands as JSON lines on stdin, each answered by {"reply", "id"}; a {"state"} line at
    the start and every hello_s s (the connection's sign of life). Ends when stdin closes."""
    inp = inp or sys.stdin
    out = out or sys.stdout
    lk = threading.Lock()
    done = threading.Event()

    def say(obj):
        with lk:
            out.write(json.dumps(obj, default=str) + "\n")
            out.flush()

    def hello():
        while not done.is_set():
            try:
                say({"state": {"admin_feed": __version__, "time": time.strftime("%H:%M:%S")}})
            except (OSError, ValueError):
                done.set()
                return
            done.wait(hello_s)

    threading.Thread(target=hello, daemon=True).start()
    try:
        for line in inp:
            try:
                cmd = json.loads(line)
            except ValueError:
                continue
            try:
                r = act(cmd)
            except Exception as exc:  # noqa: BLE001
                r = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            say({"reply": r, "id": cmd.get("id")})
    finally:
        done.set()
    return 0


# ---------------------------------------------------------------- the page

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>ls6t admin</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d1d1f;--mute:#667;--line:#dde;--ok:#1b7f3b;--bad:#b00020;--warn:#a15c00;--acc:#2456c8}
@media (prefers-color-scheme: dark){:root{--bg:#15171a;--card:#1f2226;--ink:#e8e8ea;--mute:#9aa;--line:#333a;
--ok:#4cc27a;--bad:#ff6b7f;--warn:#e0a24a;--acc:#7aa2ff}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--ink)}
header{display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;align-items:center;padding:12px 16px;
border-bottom:1px solid var(--line)}h1{font-size:18px;margin:0}main{display:grid;gap:12px;padding:12px 16px;
max-width:1200px}section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;
overflow-x:auto}h2{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--mute);margin:0 0 8px}
table{border-collapse:collapse;width:100%}th,td{padding:4px 6px;border-bottom:1px solid var(--line);text-align:left;
vertical-align:top}th{color:var(--mute);font-weight:600}input[type=number]{width:7em}input[type=text]{width:16em}
button{padding:6px 14px;border-radius:7px;border:1px solid var(--line);background:var(--card);color:var(--ink);
cursor:pointer}button.primary{border-color:var(--acc);color:var(--acc)}button:disabled{opacity:.4;cursor:default}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}.mute{color:var(--mute)}#msg{min-height:1.3em}
.kinds label{margin-right:10px;white-space:nowrap}fieldset{border:1px solid var(--line);border-radius:8px;margin:8px 0}
textarea{width:100%;min-height:4em;font:inherit}code{font-size:12px}
</style></head><body>
<header><h1>ls6t &middot; facility admin</h1><span id="who" class="mute"></span></header>
<main>
<div id="msg"></div>
<section><h2>Limits (every account; a user's own caps can only be lower)</h2><table id="limits"></table>
<p><button class="primary" id="saveLimits">Save limits</button></p></section>
<section><h2>Defaults (accounts without their own settings)</h2><div id="defaults"></div>
<p><button class="primary" id="saveDefaults">Save defaults</button></p></section>
<section><h2>Users</h2><table id="users"></table>
<fieldset id="ued" style="display:none"><legend id="uedTitle"></legend><div id="uform"></div>
<p><button class="primary" id="saveUser">Save account</button> <button id="removeUser">Remove its own settings</button>
<button id="cancelUser">Close</button></p></fieldset>
<p><input type="text" id="newUser" placeholder="DOMAIN\\user"> <button id="addUser">Add an account</button></p></section>
<section><h2>Admins (accounts with every tool, e.g. over SSH)</h2><textarea id="admins"></textarea>
<p><button class="primary" id="saveAdmins">Save admins</button></p></section>
<section><h2>Session</h2><div id="session"></div></section>
<section><h2>Usage</h2><p>From <input type="date" id="since"> to <input type="date" id="until">
account <input type="text" id="uuser" placeholder="all"> <button id="filter">Show</button>
<a id="csv" href="#">Download CSV</a> <span id="ucount" class="mute"></span></p><table id="usage"></table></section>
<section><h2>For users</h2><table id="forusers"></table></section>
<section><h2>Changes</h2><table id="log"></table></section>
</main>
<script>
const base = location.pathname.replace(/\\/$/, "");
let D = null, editing = null;
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const $ = id => document.getElementById(id);
async function post(body){
  const r = await fetch(base + "/act", {method:"POST", headers:{"Content-Type":"application/json", "X-Ls6t":"1"},
                        body: JSON.stringify(body)});
  return r.json();
}
function say(r, okText){
  $("msg").innerHTML = r.ok ? `<span class="ok">${esc(okText)}</span>`
    : `<span class="bad">${esc(r.error || "")}${(r.errors||[]).map(e => "<br>" + esc(e)).join("")}</span>`;
  if (r.ok) load();
}
function q(){ return new URLSearchParams({since:$("since").value, until:$("until").value, user:$("uuser").value}); }
function kindBoxes(prefix, chosen){
  return '<span class="kinds">' + D.kinds.map(k => `<label><input type="checkbox" data-k="${prefix}" value="${k}"
    ${(chosen||[]).includes(k) ? "checked" : ""}> ${k}</label>`).join("") + "</span>";
}
function settingsForm(prefix, s, withLimits){
  s = s || {};
  let h = `<table>
   <tr><td>Allowed</td><td><input type="checkbox" id="${prefix}allowed" ${s.allowed ? "checked" : ""}></td></tr>
   <tr><td>Study kinds</td><td>${kindBoxes(prefix, s.kinds)}</td></tr>
   <tr><td>Unsupervised runs</td><td><input type="checkbox" id="${prefix}unsupervised" ${s.unsupervised ? "checked" : ""}></td></tr>
   <tr><td>Longest request (h)</td><td><input type="number" step="any" id="${prefix}request_hours_max" value="${esc(s.request_hours_max)}"></td></tr>
   <tr><td>Longest session (h)</td><td><input type="number" step="any" id="${prefix}session_hours_max" value="${esc(s.session_hours_max)}"></td></tr>`;
  if (withLimits) {
    const L = s.limits || {};
    for (const k of Object.keys(D.limit_text)) if (k !== "request_hours_max")
      h += `<tr><td>Own cap: ${esc(D.limit_text[k])}</td><td><input type="number" step="any" id="${prefix}L_${k}" value="${esc(L[k])}"
             placeholder="as the limits"></td></tr>`;
    h += `<tr><td>Contact email</td><td><input type="text" id="${prefix}email" value="${esc(s.email)}"></td></tr>
          <tr><td>Name</td><td><input type="text" id="${prefix}name" value="${esc(s.name)}"></td></tr>`;
  }
  return h + "</table>";
}
function readForm(prefix, withLimits){
  const s = {allowed: $(prefix + "allowed").checked, unsupervised: $(prefix + "unsupervised").checked,
             kinds: [...document.querySelectorAll(`input[data-k="${prefix}"]:checked`)].map(x => x.value),
             request_hours_max: $(prefix + "request_hours_max").value, session_hours_max: $(prefix + "session_hours_max").value};
  if (withLimits) {
    s.limits = {};
    for (const k of Object.keys(D.limit_text)) if (k !== "request_hours_max") s.limits[k] = $(prefix + "L_" + k).value;
    s.email = $(prefix + "email").value; s.name = $(prefix + "name").value;
  }
  return s;
}
function edit(name){
  editing = name; const u = (D.users.find(x => x.user.toLowerCase() === name.toLowerCase()) || {});
  $("uedTitle").textContent = name; $("uform").innerHTML = settingsForm("u_", u.settings || {}, true);
  $("ued").style.display = "block";
}
function show(d){
  D = d;
  if (!d.ok) { $("msg").innerHTML = `<span class="bad">${esc(d.error)}</span>`; document.querySelector("main")
      .querySelectorAll("section").forEach(s => s.style.display = "none"); return; }
  $("who").innerHTML = `${esc(d.access.user)} &middot; ${d.writable ? '<span class="ok">can change</span>'
      : '<span class="warn">read only: open ls6t admin as Administrator to change</span>'} &middot; ${esc(d.facility)}`;
  if ((d.policy_problems || []).length) $("msg").innerHTML = '<span class="bad">The policy is not valid (no user '
      + 'request runs until it is): ' + d.policy_problems.map(esc).join("; ") + "</span>";
  document.querySelectorAll("button.primary, #removeUser, #addUser").forEach(b => b.disabled = !d.writable);
  const P = d.policy || {}, PL = P.limits || {};
  $("limits").innerHTML = "<tr><th>Limit</th><th>Policy</th><th>Instrument (profile)</th></tr>" +
    Object.keys(d.limit_text).map(k => `<tr><td>${esc(d.limit_text[k])} <code>${k}</code></td>
      <td><input type="number" step="any" id="L_${k}" value="${esc(PL[k])}"></td>
      <td class="mute">${esc(d.instrument_max[k])}</td></tr>`).join("");
  $("defaults").innerHTML = settingsForm("d_", P.defaults || {}, false);
  $("users").innerHTML = "<tr><th>Account</th><th>Allowed</th><th>Kinds</th><th>Unsup.</th><th>Request / session h</th>"
    + "<th>Power cap %</th><th>Contact</th><th>Last use</th><th>Requests</th><th></th></tr>" +
    d.users.map(u => { const e = u.effective || {}; return `<tr><td>${esc(u.user)}${u.settings && Object.keys(u.settings).length ? "" : ' <span class="mute">(defaults)</span>'}${u.admin ? '<br><span class="ok">admin: not limited by the policy</span>' : ""}</td>
      <td>${e.allowed ? '<span class="ok">yes</span>' : '<span class="bad">no</span>'}</td><td>${esc((e.kinds||[]).join(", "))}</td>
      <td>${e.unsupervised ? "yes" : "no"}</td><td>${esc(e.request_hours_max)} / ${esc(e.session_hours_max)}</td>
      <td>${esc((e.limits||{}).laser_power_pct_max)}</td><td>${esc(e.email)}</td><td>${esc(u.last_use || "")}</td>
      <td>${esc(u.requests)}</td><td><button data-u="${esc(u.user)}">Edit</button></td></tr>`; }).join("");
  document.querySelectorAll("button[data-u]").forEach(b => b.onclick = () => edit(b.dataset.u));
  $("admins").value = (P.admins || []).join("\\n");
  const s = d.session;
  $("session").innerHTML = s ? `<table>${[["Account", s.display && s.display !== s.user ? s.display + " (" + s.user + ")" : s.user],
      ["Since", s.started_at], ["Until", s.until], ["Paired with a chat", s.paired ? "yes, " + (s.paired_at || "") : "not yet"],
      ["Request running", s.request || "none"], ["Requests in this session", s.requests], ["Unsupervised runs", s.unsupervised ? "yes" : "no"],
      ["Contact", s.contact || ""], ["PC", (s.host || "") + " (process " + s.pid + ")"]].map(([k, v]) =>
      `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</table>
      <p><button id="endSession" ${d.writable ? "" : "disabled"}>End this session</button></p>`
    : '<span class="mute">No session.</span>';
  if (s && $("endSession")) $("endSession").onclick = async () => {
    if (!confirm("End " + s.user + "'s session? Its chat loses access at once.")) return;
    const stop = !!s.request && confirm("Also stop the request that is running (" + s.request + ")? Cancel keeps it running.");
    say(await post({op:"end_session", stop_request: stop}), "session ended"); };
  $("ucount").textContent = `${d.usage_count} rows`;
  $("usage").innerHTML = "<tr><th>Account</th><th>Request</th><th>Start</th><th>End</th><th>min</th><th>Acquiring s</th>"
    + "<th>Kinds</th><th>Outcome</th></tr>" + d.usage.map(r => `<tr><td>${esc(r.user)}</td><td>${esc(r.request)}</td>
      <td>${esc(r.start)}</td><td>${esc(r.end)}</td><td>${esc(r.minutes)}</td><td>${esc(r.acquisition_s)}</td>
      <td>${esc((r.kinds||[]).join(", "))}</td><td>${esc(r.outcome)}</td></tr>`).join("");
  $("csv").href = base + "/usage.csv?" + q().toString();
  const f = d.for_users || {};
  $("forusers").innerHTML = [["Address", f.address], ["Names", [f.hostname, f.fqdn].filter(Boolean).join(", ")],
    ["Network panel port", f.port], ["Panel running", f.panel_running ? "yes" : "no"],
    ["Certificate SHA-256", f.fingerprint || "none yet (made when the network panel first starts)"],
    ["Client: Claude desktop (extension)", f.client_link], ["Client: ChatGPT / Gemini / Bionic (node)", f.client_script],
    ["Client: without Node (Python)", f.client_python], ["Setting up a user's computer", f.client_note]].map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
  $("log").innerHTML = "<tr><th>When</th><th>Who</th><th>Change</th></tr>" + (d.log || []).map(r =>
    `<tr><td>${esc(r.time)}</td><td>${esc(r.by)}</td><td><code>${esc(r.change)}</code></td></tr>`).join("");
  if (editing) edit(editing);
}
async function load(){
  try { const r = await fetch(base + "/data?" + q().toString(), {cache:"no-store"}); show(await r.json()); }
  catch(e){ $("msg").innerHTML = '<span class="bad">the admin page server is not answering</span>'; }
}
$("saveLimits").onclick = async () => { const L = {};
  for (const k of Object.keys(D.limit_text)) L[k] = $("L_" + k).value;
  say(await post({op:"set_limits", limits:L}), "limits saved"); };
$("saveDefaults").onclick = async () => say(await post({op:"set_defaults", defaults: readForm("d_", false)}), "defaults saved");
$("saveUser").onclick = async () => say(await post({op:"set_user", user: editing, settings: readForm("u_", true)}), editing + " saved");
$("removeUser").onclick = async () => { if (!confirm("Remove " + editing + "'s own settings (the defaults then apply)?")) return;
  const n = editing; editing = null; $("ued").style.display = "none"; say(await post({op:"remove_user", user:n}), n + " removed"); };
$("cancelUser").onclick = () => { editing = null; $("ued").style.display = "none"; };
$("addUser").onclick = () => { const n = $("newUser").value.trim(); if (n) edit(n); };
$("saveAdmins").onclick = async () => say(await post({op:"set_admins", admins: $("admins").value}), "admins saved");
$("filter").onclick = load;
load();
</script></body></html>
"""


class AdminServer(ThreadingHTTPServer):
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
    server: AdminServer
    server_version = f"ls6t-admin/{__version__}"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json", extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj, default=str).encode("utf-8"))

    def _route(self) -> tuple[str, dict] | None:
        host = (self.headers.get("Host") or "").strip().lower()
        hn, _, hp = host.partition(":") if host.count(":") == 1 else (host, "", "")
        if hn not in LOCAL_HOSTS or (hp and hp != str(self.server.port)):
            self._json(403, {"error": "forbidden"})
            return None
        u = urlsplit(self.path)
        parts = u.path.split("/", 2)
        key = parts[1] if len(parts) > 1 else ""
        if not hmac.compare_digest(key.encode("utf-8"), self.server.key.encode("utf-8")):
            self._json(403, {"error": "forbidden"})
            return None
        if self.command == "POST":
            if self.headers.get("X-Ls6t") != "1":
                self._json(403, {"error": "forbidden"})
                return None
            origin = self.headers.get("Origin")
            if origin is not None and origin.lower() not in (f"http://127.0.0.1:{self.server.port}",
                                                             f"http://localhost:{self.server.port}"):
                self._json(403, {"error": "forbidden"})
                return None
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        return (parts[2] if len(parts) > 2 else ""), q

    def do_GET(self):
        r = self._route()
        if r is None:
            return
        path, q = r
        f = {k: q.get(k) for k in ("since", "until", "user")}
        if path in ("", "index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "data":
            self._json(200, self.server.source.act(dict(op="data", **f)))
        elif path == "usage.csv":
            res = self.server.source.act(dict(op="csv", **f))
            if not res.get("ok"):
                return self._json(403, res)
            # the dates from the address, only digits and dashes in the header (audit, 3 Dec: CR/LF injection)
            d1, d2 = (re.sub(r"[^0-9-]", "", str(f.get(k) or ""))[:10] for k in ("since", "until"))
            name = "ls6t_usage" + (f"_{d1}" if d1 else "") + (f"_to_{d2}" if d2 else "") + ".csv"
            self._send(200, res["csv"].encode("utf-8-sig"), "text/csv; charset=utf-8",
                       {"Content-Disposition": f'attachment; filename="{name}"'})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        r = self._route()
        if r is None:
            return
        path, _ = r
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                raise ValueError("negative Content-Length")           # it would read until the connection closes
            n = min(n, 262144)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, OSError):
            return self._json(400, {"ok": False, "error": "a JSON body"})
        if path != "act" or body.get("op") in ("data", "csv"):
            return self._json(404, {"ok": False, "error": "not found"})
        self._json(200, self.server.source.act(body))


def serve(source, port: int = 0, open_browser: bool = True) -> int:
    srv = AdminServer(source, port)
    print(f"ls6t {__version__} admin page: {srv.url}")
    print("Open that address (it includes its key: keep it to yourself). Close this window or press Ctrl-C to stop "
          "the page.", flush=True)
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
        source.close()
    return 0
