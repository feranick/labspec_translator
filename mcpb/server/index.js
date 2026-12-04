#!/usr/bin/env node
// ls6t client as a Claude Desktop extension (.mcpb), user-mode brief step 3: the same client as
// labspec_translator/client.py, in Node with no packages (Claude Desktop ships its own Node), so users need no Python.
// The same file, built as one standalone script (dist/ls6t-client.js), is the client for the other chat apps
// (ChatGPT / Codex, Gemini CLI, LM Studio Bionic): `node ls6t-client.js` in their MCP settings.
//
//   * A stdio MCP server for the chat app on one side; the session's /mcp over HTTPS on the Raman PC on the other.
//   * pair(address, code, fingerprint): connects, checks the PC's certificate against the fingerprint digits BEFORE
//     anything is sent (the code goes to the PC on the screen, not to whoever answers), then sends the code; keeps
//     the session token. check_connection(address): the certificate check without a code.
//   * After pairing it lists and forwards the PC's tools (new ls6t tools need no new client). Before pairing it lists
//     the last list it saw, else the list shipped with it (client_tools.json); they answer "pair first".
//   * Keeps, in ~/.ls6t-client (LS6T_CLIENT_DIR; shared with the Python client), the token while the session lasts
//     (dropped on any 401) and each address's certificate fingerprint (a later change is refused).
//   * Plain messages: unreachable, the name not found (DNS), a silent PC once paired (the session has probably ended).
//   * `node index.js check ADDRESS`: the certificate check from a terminal.
'use strict';

const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const net = require('net');
const os = require('os');
const path = require('path');
const readline = require('readline');
const tls = require('tls');

const PROTOCOL = '2025-06-18';
const RELEASE = 'https://github.com/feranick/labspec_translator/releases/latest';
const TIMEOUT_S = 70;          // a call, once connected (the PC's tools wait up to 40 s)
const CONNECT_S = 10;          // the connection itself (an ended session's port is silent: the firewall drops it)
const VERSION = (() => {
  const v = '__LS6T_VERSION__';                 // filled in by installer/build_mcpb.py
  if (!v.startsWith('__')) return v;
  try {                                         // the source tree (tests)
    const t = fs.readFileSync(path.join(__dirname, '..', '..', 'labspec_translator', '__init__.py'), 'utf8');
    return (t.match(/__version__\s*=\s*["']([^"']+)/) || [])[1] || 'dev';
  } catch (e) { return 'dev'; }
})();

const INSTRUCTIONS = `ls6t client for a shared Raman (HORIBA XploRA). To start, the person runs 'ls6t session' at the
Raman PC; its window shows a line: the PC's address, a one-time code and fingerprint digits. Call pair with those
three exactly as the person typed them; never guess, reuse or invent a code. If pairing fails, check_connection
(the address only) says whether the PC answers and shows its fingerprint. The PC's tools are listed before pairing
too: they answer "pair first" until then; after pairing, study_format first. A question waiting (study_status
awaiting_confirmation): show it word for word; confirm only with the person's own answer.`;

const PAIR_TOOL = {
  name: 'pair', description: (
    "Connects this chat to a Raman session the person started at the instrument PC ('ls6t session'). Give the three " +
    'parts of the line the session window shows, as the person typed them: address (e.g. raman-pc.mit.edu:8643), ' +
    'code (e.g. K7QM-3XRA) and fingerprint (e.g. 3AF9-C046-B2BF-E618). The certificate is checked against the ' +
    'fingerprint before the code is sent. Only with the person\'s own line; never guess a code.'),
  inputSchema: {
    type: 'object', properties: { address: { type: 'string' }, code: { type: 'string' }, fingerprint: { type: 'string' } },
    required: ['address', 'code', 'fingerprint'],
  },
};
const CHECK_TOOL = {
  name: 'check_connection', description: (
    "Checks the connection to the Raman PC without pairing and without a code: reads the PC's certificate " +
    'fingerprint (the person compares it with the third part of the session window\'s line) and shows that a wrong ' +
    'fingerprint is refused before anything is sent. address: the first part of the line (e.g. ' +
    'raman-pc.mit.edu:8643). Use it when pairing fails, or when the person asks to check the connection.'),
  inputSchema: { type: 'object', properties: { address: { type: 'string' } }, required: ['address'] },
};
const LOCAL_TOOLS = [PAIR_TOOL, CHECK_TOOL];
const LOCAL_NAMES = new Set([undefined, null, '', 'pair', 'check_connection']);
// the PC's tool list shipped with the client: put in by installer/build_mcpb.py; in the source tree, the Python
// client's file
const EMBEDDED_TOOLS = /*__LS6T_TOOLS__*/null;
const SHIPPED_TOOLS = path.join(__dirname, '..', '..', 'labspec_translator', 'client_tools.json');

// -- the data folder (user-only)
function dataDir() {
  const d = process.env.LS6T_CLIENT_DIR || path.join(os.homedir(), '.ls6t-client');
  fs.mkdirSync(d, { recursive: true, mode: 0o700 });
  try { fs.chmodSync(d, 0o700); } catch (e) { /* Windows: the home folder is the user's own */ }
  return d;
}

function load(name) {
  try {
    const v = JSON.parse(fs.readFileSync(path.join(dataDir(), name), 'utf8'));
    return v && typeof v === 'object' ? v : {};
  } catch (e) { return {}; }
}

function save(name, data) {
  const p = path.join(dataDir(), name);
  const tmp = `${p}.${process.pid}.tmp`;          // the Python client may share this folder
  fs.writeFileSync(tmp, JSON.stringify(data, null, 1), { encoding: 'utf8', mode: 0o600 });
  fs.renameSync(tmp, p);
}

function knownTools() {
  // the PC's tools as last listed, with the shipped ones the last list did not have (T9.55)
  const out = [];
  const lists = [path.join(dataDir(), 'tools.json'), EMBEDDED_TOOLS || SHIPPED_TOOLS];
  for (const p of lists) {
    let t = p;
    if (typeof p === 'string') {
      try { t = JSON.parse(fs.readFileSync(p, 'utf8')); } catch (e) { continue; }
    }
    if (!Array.isArray(t)) continue;
    const have = new Set(out.map((x) => x.name));
    for (const x of t) {
      if (x && typeof x === 'object' && !LOCAL_NAMES.has(x.name) && !have.has(x.name)) out.push(x);
    }
  }
  return out;
}

// -- text helpers (as client.py)
function errText(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return '';
  const e = body.error;
  if (e && typeof e === 'object') return String(e.message || '');
  return e ? String(e) : '';
}

function refusal(address, status, body) {
  const why = errText(body);
  if (why.startsWith('no ls6t session runs')) return `${address}: ${why}`;
  if (status === 401 && why.startsWith('no session')) {
    return `${address} answered, but no ls6t session runs there (its network panel answered): start ` +
      "'ls6t session' at the Raman (close the network panel first: they share the port)";
  }
  return why ? `${address} refused (HTTP ${status}): ${why}` : `unexpected answer from ${address} (HTTP ${status})`;
}

function hex(s) { return String(s || '').toUpperCase().replace(/[^0-9A-F]/g, ''); }

function fmtFp(fp) { return (hex(fp).slice(0, 16).match(/.{1,4}/g) || []).join('-'); }

function split(address) {
  let a = String(address || '').trim();
  for (const pre of ['https://', 'http://']) if (a.toLowerCase().startsWith(pre)) a = a.slice(pre.length);
  a = a.split('/')[0];
  let host = a; let port = 443;
  if (a.startsWith('[')) {
    const i = a.indexOf(']');
    host = a.slice(1, i < 0 ? undefined : i);
    const rest = i < 0 ? '' : a.slice(i + 1);
    if (rest.startsWith(':')) port = Number(rest.slice(1));
  } else if ((a.match(/:/g) || []).length === 1) {
    [host, port] = [a.split(':')[0], Number(a.split(':')[1])];
  }
  if (!host || !Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Unreachable(`${address}: not an address; give the first part of the line, e.g. raman-pc.mit.edu:8643`);
  }
  return [host, port];
}

function pinKey(address) {
  // host:port, lower case, whatever scheme or path was typed (audit, 3 Dec)
  try {
    const [h, p] = split(address);
    return `${h.toLowerCase()}:${p}`;
  } catch (e) { return String(address || '').trim().toLowerCase(); }
}

class Unreachable extends Error {
  constructor(message, cause) { super(message); this.cause = cause; }
  get dns() { return !!this.cause && ['ENOTFOUND', 'EAI_AGAIN', 'EAI_NONAME', 'EAI_FAIL'].includes(this.cause.code); }
}

class Mismatch extends Error {}   // the PC's certificate is not the one the line (or an earlier pairing) names

function why(e) { return e && (e.code ? `${e.code}: ${e.message}` : e.message) || String(e); }

// -- HTTPS with a pinned certificate
function connect(address, timeoutS = TIMEOUT_S) {
  // {sock, fp}: TLS only, nothing sent yet
  const [host, port] = split(address);
  return new Promise((resolve, reject) => {
    let done = false;
    const fail = (e) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      sock.destroy();
      reject(new Unreachable(`cannot reach the Raman PC at ${address}: on campus or VPN? Is 'ls6t session' ` +
        `running there? (${why(e)})`, e));
    };
    const opts = { host, port, rejectUnauthorized: false };   // self-signed: the fingerprint is the check
    if (!net.isIP(host)) opts.servername = host;
    const sock = tls.connect(opts);
    const timer = setTimeout(() => fail(Object.assign(new Error('timed out'), { code: 'ETIMEDOUT' })),
      Math.min(CONNECT_S, timeoutS) * 1000);
    sock.once('error', fail);
    sock.once('secureConnect', () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      sock.removeListener('error', fail);
      const cert = sock.getPeerCertificate(true);
      if (!cert || !cert.raw) {
        sock.destroy();
        reject(new Unreachable(`cannot reach the Raman PC at ${address}: it sent no certificate`));
        return;
      }
      resolve({ sock, fp: crypto.createHash('sha256').update(cert.raw).digest('hex').toUpperCase() });
    });
  });
}

class Client {
  constructor() {
    this.state = load('session.json');   // {address, token, user}
    this.pins = load('pins.json');       // {address: fingerprint (64 hex)}
    this.mid = 0;
  }

  async check(address) {
    // the PC's fingerprint, then the same connection with a wrong one, which must be refused before anything is sent
    let fp;
    try {
      const c = await connect(address, 15);
      fp = c.fp;
      c.sock.destroy();
    } catch (e) {
      return { ok: false, error: e.message };
    }
    const wrong = (fp[0] !== '0' ? '0' : '1') + fp.slice(1, 16);
    let sent = true;
    try {
      await this.post(address, { jsonrpc: '2.0', id: 0, method: 'ping' }, null, wrong);
    } catch (e) {
      if (e instanceof Mismatch) sent = false;
      else return { ok: false, error: e.message };
    }
    const pinned = this.pins[pinKey(address)] || this.pins[String(address).toLowerCase()];
    return {
      ok: !sent, address, fingerprint: fmtFp(fp),
      compare: 'the same 16 digits as the third part of the line in the session window',
      wrong_fingerprint_tried: fmtFp(wrong),
      wrong_fingerprint_refused: !sent,
      sent_with_the_wrong_fingerprint: sent ? 'something (a fault: report it)' : 'nothing',
      pinned_here: pinned ? pinned === fp : null,
    };
  }

  async post(address, msg, token, expectFp = null) {
    const { sock, fp } = await connect(address);
    const [host, port] = split(address);
    const key = String(address).toLowerCase();
    const pinned = this.pins[pinKey(address)] || this.pins[key];
    if (expectFp !== null) {
      if (hex(expectFp).length < 16 || !fp.startsWith(hex(expectFp))) {
        sock.destroy();
        throw new Mismatch(`the certificate of ${address} does not match the fingerprint digits ${expectFp}: the code ` +
          'was NOT sent. Check the address and the line in the session window');
      }
    } else if (pinned && pinned !== fp) {
      sock.destroy();
      throw new Mismatch(`the certificate of ${address} changed since this computer last paired with it: refused. ` +
        'If the PC\'s certificate was renewed, pair again with the line from the session window');
    }
    const h = host.includes(':') ? `[${host}]` : host;
    const body = Buffer.from(JSON.stringify(msg), 'utf8');
    const headers = {
      Host: port !== 443 ? `${h}:${port}` : h, 'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream', 'Content-Length': body.length, Connection: 'close',
    };
    if (token) headers.Authorization = `Bearer ${token}`;
    const [status, raw] = await new Promise((resolve, reject) => {
      const bad = (e) => {
        sock.destroy();
        reject(new Unreachable(`cannot reach the Raman PC at ${address}: on campus or VPN? (${why(e)})`, e));
      };
      const req = http.request({ method: 'POST', path: '/mcp', headers, createConnection: () => sock }, (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => { sock.destroy(); resolve([res.statusCode, Buffer.concat(chunks)]); });
        res.on('error', bad);
      });
      req.setTimeout(TIMEOUT_S * 1000, () => req.destroy(Object.assign(new Error('timed out'), { code: 'ETIMEDOUT' })));
      req.on('error', bad);
      req.end(body);
    });
    let parsed;
    try {
      parsed = raw.length ? JSON.parse(raw.toString('utf8')) : {};
    } catch (e) {
      parsed = { error: { message: raw.slice(0, 300).toString('utf8') } };
    }
    if (expectFp !== null && status === 200) {
      delete this.pins[key];
      this.pins[pinKey(address)] = fp;
      save('pins.json', this.pins);
    }
    return [status, parsed];
  }

  rpc(address, method, params, token, expectFp = null) {
    this.mid += 1;
    return this.post(address, { jsonrpc: '2.0', id: this.mid, method, params }, token, expectFp);
  }

  // -- what the chat app sees
  paired() { return !!(this.state.address && this.state.token); }

  drop() {
    this.state = {};
    save('session.json', this.state);
  }

  async tools() {
    // pair + the PC's tools; unpaired or unreachable: the tools last seen (they answer "pair first")
    if (!this.paired()) return LOCAL_TOOLS.concat(knownTools());
    let st; let body;
    try {
      [st, body] = await this.rpc(this.state.address, 'tools/list', {}, this.state.token);
    } catch (e) {
      return LOCAL_TOOLS.concat(knownTools());
    }
    if (st === 401) {
      this.drop();
      return LOCAL_TOOLS.concat(knownTools());
    }
    const remote = (((body || {}).result || {}).tools || []).filter((t) => t && !LOCAL_NAMES.has(t.name));
    if (remote.length) {
      try { save('tools.json', remote); } catch (e) { /* only a cache */ }
    }
    return LOCAL_TOOLS.concat(remote.length ? remote : knownTools());
  }

  async pair(address, code, fingerprint) {
    if (hex(fingerprint).length < 16) {
      return { ok: false, error: 'the fingerprint is the third part of the line: 16 hex digits' };
    }
    let st; let body;
    try {
      [st, body] = await this.rpc(address, 'tools/call', { name: 'pair', arguments: { code } }, null, fingerprint);
    } catch (e) {
      if (e instanceof Unreachable || e instanceof Mismatch) return { ok: false, error: e.message };
      throw e;
    }
    let out;
    try {
      out = JSON.parse(body.result.content[0].text);
    } catch (e) {
      return { ok: false, error: refusal(address, st, body) };
    }
    if (out && out.ok && out.token) {
      this.state = { address: String(address).toLowerCase(), token: out.token, user: out.user };
      delete out.token;
      save('session.json', this.state);
      out.paired_with = address;
    }
    return out;
  }

  async call(name, args) {
    // a tools/call result for the app
    if (name === 'pair') {
      const out = await this.pair(args.address || '', args.code || '', args.fingerprint || '');
      return text(out, !out.ok);
    }
    if (name === 'check_connection') {
      const out = await this.check(args.address || '');
      return text(out, !out.ok);
    }
    if (!this.paired()) {
      return text({ ok: false, error: "pair first: start 'ls6t session' at the Raman PC and give me the line it shows" },
        true);
    }
    let st; let body;
    const addr = this.state.address;
    try {
      [st, body] = await this.rpc(addr, 'tools/call', { name, arguments: args }, this.state.token);
    } catch (e) {
      if (e instanceof Mismatch) return text({ ok: false, error: e.message }, true);
      if (!(e instanceof Unreachable)) throw e;
      if (e.dns) {
        // the PC's name does not resolve: the network, not the session (T9.53)
        return text({ ok: false, error: `cannot find the Raman PC's name (${addr}): this computer is not on the ` +
          `campus network or VPN, or its DNS fails; the session may still be running (${why(e.cause)})` }, true);
      }
      // paired, and the PC is silent: most often the session ended, which closes its port (T9.46)
      return text({ ok: false, error: `the Raman PC at ${addr} does not answer: the session has probably ended (at ` +
        'the Raman, or from the admin page): pair again with the line from a new session. If no session was ' +
        `ended: on campus or VPN? (${why(e.cause || e)})` }, true);
    }
    if (st === 401) {
      const w = errText(body);
      this.drop();
      return text({ ok: false, error: w.startsWith('no session') ? refusal(addr, st, body)
        : (w || 'the session ended: pair again') }, true);
    }
    if (body && body.error !== undefined) return text({ ok: false, error: errText(body) || `HTTP ${st}` }, true);
    return (body && body.result) || text({ ok: false, error: `HTTP ${st}` }, true);
  }
}

function text(obj, isError) {
  return { content: [{ type: 'text', text: JSON.stringify(obj) }], isError: !!isError };
}

// -- the stdio MCP server (newline-delimited JSON-RPC), requests answered as they finish
function serve() {
  const cl = new Client();
  const send = (obj) => process.stdout.write(JSON.stringify(obj) + '\n');

  async function handle(msg) {
    const mid = msg.id; const method = msg.method; const params = msg.params || {};
    try {
      let res;
      if (method === 'initialize') {
        res = {
          protocolVersion: params.protocolVersion || PROTOCOL,
          capabilities: { tools: { listChanged: true } },
          serverInfo: { name: 'ls6t-client', title: 'ls6t: XploRA Raman', version: VERSION },
          instructions: INSTRUCTIONS,
        };
      } else if (method === 'ping') {
        res = {};
      } else if (method === 'tools/list') {
        res = { tools: await cl.tools() };
      } else if (method === 'tools/call') {
        const was = cl.paired();
        res = await cl.call(params.name, params.arguments || {});
        if (cl.paired() !== was) send({ jsonrpc: '2.0', method: 'notifications/tools/list_changed' });
      } else {
        send({ jsonrpc: '2.0', id: mid, error: { code: -32601, message: `${method}: not found` } });
        return;
      }
      send({ jsonrpc: '2.0', id: mid, result: res });
    } catch (e) {
      send({ jsonrpc: '2.0', id: mid, result: text({ ok: false, error: `${e.name || 'Error'}: ${e.message}` }, true) });
    }
  }

  const rl = readline.createInterface({ input: process.stdin, terminal: false });
  rl.on('line', (line) => {
    let msg;
    try { msg = JSON.parse(line); } catch (e) { return; }
    if (!msg || typeof msg !== 'object' || !('id' in msg)) return;   // notifications (initialized, cancelled...)
    handle(msg);
  });
}

// ---------------------------------------------------------------- install / uninstall / status
// The client installs itself into the other chat apps' settings (as phnt's client does, phnt 2026.12.03.16): the
// Windows setup and the one-line shell script only put the file in place and run `install`. Written once, the same in
// the single executable and in the plain .js.
//   ls6t-client install [--apps codex,gemini,bionic,lmstudio,claude-code,cursor,claude | all] [--no-copy] [--json]
//   ls6t-client uninstall [--apps ...] [--json]
//   ls6t-client status [--json]
// (--home DIR points everything at another home folder: for the tests.)
const ENTRY = 'ls6t-raman';
const APP_ORDER = ['codex', 'gemini', 'bionic', 'lmstudio', 'claude-code', 'cursor', 'claude'];

function isSea() {
  try { return require('node:sea').isSea(); } catch (e) { return false; }
}

function claudeDir(home, env) {
  if (process.platform === 'darwin') return path.join(home, 'Library', 'Application Support', 'Claude');
  if (process.platform === 'win32') return path.join(env.appdata, 'Claude');
  return path.join(home, '.config', 'Claude');
}

function appTable(home, env) {
  const j = (...p) => path.join(home, ...p);
  return {
    codex: { label: 'ChatGPT desktop / Codex', file: j('.codex', 'config.toml'), marker: j('.codex'), kind: 'toml' },
    gemini: { label: 'Gemini CLI', file: j('.gemini', 'settings.json'), marker: j('.gemini'), kind: 'json' },
    bionic: { label: 'LM Studio Bionic', file: j('.lmstudio', 'apps', 'bionic', '.internal', 'ng-mcp.json'),
      marker: j('.lmstudio', 'apps', 'bionic'), kind: 'bionic' },
    lmstudio: { label: 'LM Studio', file: j('.lmstudio', 'mcp.json'), marker: j('.lmstudio'), kind: 'json' },
    'claude-code': { label: 'Claude Code', file: j('.claude.json'), marker: j('.claude.json'), alt: j('.claude'),
      kind: 'json', extra: { type: 'stdio' }, env: true },
    cursor: { label: 'Cursor', file: j('.cursor', 'mcp.json'), marker: j('.cursor'), kind: 'json' },
    claude: { label: 'Claude desktop', file: path.join(claudeDir(home, env), 'claude_desktop_config.json'),
      marker: claudeDir(home, env), kind: 'json', optIn: true },
  };
}

function exists(p) { try { fs.statSync(p); return true; } catch (e) { return false; } }

function writeWhole(file, text, mode) {
  // written whole or not at all: a temporary file, then a rename; the file's mode kept
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.ls6t-tmp`;
  fs.writeFileSync(tmp, text, { encoding: 'utf8', mode: mode || 0o644 });
  if (mode) { try { fs.chmodSync(tmp, mode); } catch (e) { /* Windows */ } }
  fs.renameSync(tmp, file);
}

function backupOnce(file) {
  // one backup, of the file as it was before the client first changed it; never overwritten (a backup per run could
  // replace the user's original with the client's own version: phnt, 3 Dec)
  const b = `${file}.ls6t-backup`;
  if (exists(file) && !exists(b)) fs.copyFileSync(file, b);
  return exists(b) ? b : null;
}

function tomlHeader(line) {
  const m = /^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$/.exec(line);
  return m ? m[1] : null;
}

function tomlOurs(name) {
  // [mcp_servers.ls6t-raman], [mcp_servers."ls6t-raman"], and their sub-tables ([mcp_servers.ls6t-raman.env])
  const n = name.replace(/\s*\.\s*/g, '.');
  return n === `mcp_servers.${ENTRY}` || n === `mcp_servers."${ENTRY}"` ||
    n.startsWith(`mcp_servers.${ENTRY}.`) || n.startsWith(`mcp_servers."${ENTRY}".`);
}

function tomlWithout(text) {
  // our table and its sub-tables removed as text, from their header to the next header; everything else as it was
  const out = []; let ours = false;
  for (const line of text.split(/\r?\n/)) {
    const h = tomlHeader(line);
    if (h !== null) ours = tomlOurs(h);
    if (!ours) out.push(line);
  }
  return out.join('\n').replace(/\s+$/, '');
}

function tomlBlock(prog) {
  // strings as JSON writes them: valid TOML basic strings, Windows backslashes included
  return [`[mcp_servers.${ENTRY}]`, `command = ${JSON.stringify(prog.command)}`,
    `args = [${prog.args.map((a) => JSON.stringify(a)).join(', ')}]`, 'tool_timeout_sec = 120'].join('\n');
}

function editApp(name, app, prog, remove) {
  const res = { app: name, label: app.label, file: app.file };
  const had = exists(app.file);
  let mode = null;
  let raw = '';
  if (had) {
    raw = fs.readFileSync(app.file, 'utf8');
    try { mode = fs.statSync(app.file).mode & 0o777; } catch (e) { mode = null; }
  }
  let next;
  if (app.kind === 'toml') {
    const hasOurs = raw.split(/\r?\n/).some((l) => { const h = tomlHeader(l); return h !== null && tomlOurs(h); });
    if (remove && !hasOurs) return Object.assign(res, { result: 'nothing to remove' });
    const nl = raw.includes('\r\n') ? '\r\n' : '\n';            // the file's own line ends kept
    const base = tomlWithout(raw);
    next = remove ? (base ? base + '\n' : '') : (base ? base + '\n\n' : '') + tomlBlock(prog) + '\n';
    next = next.replace(/\r?\n/g, nl);
  } else {
    let data = {};
    if (had && raw.trim()) {
      try { data = JSON.parse(raw); } catch (e) {
        return Object.assign(res, { result: 'refused', why: `not plain JSON (comments?): left exactly as it is (${e.message})` });
      }
      if (!data || typeof data !== 'object' || Array.isArray(data)) {
        return Object.assign(res, { result: 'refused', why: 'not a JSON object: left exactly as it is' });
      }
    } else if (app.kind === 'bionic' && !remove) {
      return Object.assign(res, { result: 'refused', why: 'no ng-mcp.json yet: start Bionic once, quit it, and install again' });
    } else if (remove) {
      return Object.assign(res, { result: 'nothing to remove' });
    }
    const before = JSON.stringify(data);
    if (app.kind === 'bionic') {
      const servers = Array.isArray(data.servers) ? data.servers : [];
      const i = servers.findIndex((s) => s && s.name === ENTRY);
      if (remove) {
        if (i >= 0) servers.splice(i, 1);
      } else {
        const want = { id: i >= 0 && servers[i].id ? servers[i].id : crypto.randomUUID(), name: ENTRY, enabled: true,
          connection: { type: 'stdio', command: prog.command, args: prog.args } };
        if (i >= 0) servers[i] = want; else servers.push(want);
      }
      data.servers = servers;
    } else {
      const ms = data.mcpServers && typeof data.mcpServers === 'object' && !Array.isArray(data.mcpServers)
        ? data.mcpServers : {};
      if (remove) {
        delete ms[ENTRY];
      } else {
        ms[ENTRY] = Object.assign({}, app.extra || {}, { command: prog.command, args: prog.args },
          app.env ? { env: {} } : {});
      }
      data.mcpServers = ms;
    }
    if (JSON.stringify(data) === before && had) {
      return Object.assign(res, { result: remove ? 'nothing to remove' : 'already there' });
    }
    next = JSON.stringify(data, null, 2) + '\n';
  }
  if (had && next === raw) return Object.assign(res, { result: remove ? 'nothing to remove' : 'already there' });
  const backup = backupOnce(app.file);
  writeWhole(app.file, next, mode);
  return Object.assign(res, { result: remove ? 'removed' : (had ? 'added' : 'added (a new file)'),
    ...(backup ? { backup } : {}) });
}

function readEntry(name, app) {
  // the entry as the app's file has it now (status)
  if (!exists(app.file)) return null;
  const raw = fs.readFileSync(app.file, 'utf8');
  if (app.kind === 'toml') {
    let ours = false; let cmd = null;
    for (const line of raw.split(/\r?\n/)) {
      const h = tomlHeader(line);
      if (h !== null) ours = tomlOurs(h);
      const m = ours && /^\s*command\s*=\s*(".*")\s*$/.exec(line);
      if (m) { try { cmd = JSON.parse(m[1]); } catch (e) { cmd = m[1]; } }
    }
    return cmd === null ? null : { command: cmd };
  }
  let data;
  try { data = JSON.parse(raw); } catch (e) { return { unreadable: true }; }
  if (app.kind === 'bionic') {
    const s = (data.servers || []).find((x) => x && x.name === ENTRY);
    return s ? { command: (s.connection || {}).command, args: (s.connection || {}).args } : null;
  }
  const e = (data.mcpServers || {})[ENTRY];
  return e ? { command: e.command, args: e.args } : null;
}

function placeProgram(home, noCopy) {
  // the program the entries run: the single executable itself, or node with this script; copied to
  // ~/.ls6t-client/bin unless it is already there (or --no-copy: the Windows setup keeps it in its own folder)
  const sea = isSea();
  const src = sea ? process.execPath : __filename;
  const binDir = path.join(home, '.ls6t-client', 'bin');
  const target = path.join(binDir, sea ? (process.platform === 'win32' ? 'ls6t-client.exe' : 'ls6t-client')
    : 'ls6t-client.js');
  let where = src;
  let copied = false;
  const real = (p) => { try { return fs.realpathSync(p); } catch (e) { return path.resolve(p); } };
  if (!noCopy && real(src) !== real(target)) {
    fs.mkdirSync(binDir, { recursive: true });
    const tmp = `${target}.ls6t-tmp`;
    fs.copyFileSync(src, tmp);
    try { fs.chmodSync(tmp, 0o755); } catch (e) { /* Windows */ }
    fs.renameSync(tmp, target);
    where = target;
    copied = true;
  } else if (!noCopy) {
    where = target;
  }
  return { sea, copied, command: sea ? where : process.execPath, args: sea ? [] : [where], program: where };
}

function parseInstallArgs(argv) {
  const o = { apps: null, noCopy: false, json: false, home: null };
  for (let i = 1; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--no-copy') o.noCopy = true;
    else if (a === '--json') o.json = true;
    else if (a === '--apps') o.apps = String(argv[++i] || '');
    else if (a.startsWith('--apps=')) o.apps = a.slice(7);
    else if (a === '--home') o.home = argv[++i];
    else if (a.startsWith('--home=')) o.home = a.slice(7);
    else return { error: `unknown option ${a}` };
  }
  return o;
}

function installCmd(argv) {
  const action = argv[0];
  const o = parseInstallArgs(argv);
  if (o.error) {
    console.log(`${o.error}\nusage: ls6t-client ${action} [--apps ${APP_ORDER.join(',')} | all] [--no-copy] [--json]`);
    return 2;
  }
  const home = o.home ? path.resolve(o.home) : os.homedir();
  const env = { appdata: o.home ? path.join(home, 'AppData', 'Roaming')
    : (process.env.APPDATA || path.join(home, 'AppData', 'Roaming')) };
  const table = appTable(home, env);
  const found = (n) => exists(table[n].marker) || (table[n].alt ? exists(table[n].alt) : false);
  const out = { action, version: VERSION, home, apps: [] };
  if (action === 'status') {
    for (const n of APP_ORDER) {
      const e = found(n) ? readEntry(n, table[n]) : null;
      const prog = e && e.command ? (e.args && e.args.length ? e.args[e.args.length - 1] : e.command) : null;
      out.apps.push({ app: n, label: table[n].label, found: found(n), file: table[n].file, entry: e,
        ...(prog && !exists(prog) ? { missing: `MISSING: ${prog}: install again` } : {}) });
    }
    return say(out, o.json, 0);
  }
  let chosen;
  if (o.apps === null) {
    chosen = APP_ORDER.filter((n) => !table[n].optIn && found(n));
  } else if (o.apps.trim() === 'all') {
    chosen = APP_ORDER.filter(found);
  } else {
    chosen = o.apps.split(',').map((s) => s.trim()).filter(Boolean);
    const bad = chosen.filter((n) => !table[n]);
    if (bad.length) {
      console.log(`unknown app ${bad.join(', ')} (apps: ${APP_ORDER.join(', ')}, or all)`);
      return 2;
    }
  }
  if (action === 'install') {
    const prog = placeProgram(home, o.noCopy);
    out.program = { command: prog.command, args: prog.args, copied: prog.copied, sea: prog.sea };
    if (chosen.includes('claude')) {
      const ext = path.join(claudeDir(home, env), 'Claude Extensions');
      let names = [];
      try { names = fs.readdirSync(ext); } catch (e) { names = []; }
      if (names.some((d) => /ls6t/i.test(d))) {
        out.warning = ('Claude desktop also has the ls6t extension (.mcpb): its tools would be listed twice; remove '
          + 'one of the two');
      }
    }
    for (const n of chosen) {
      try { out.apps.push(editApp(n, table[n], prog, false)); } catch (e) {
        out.apps.push({ app: n, label: table[n].label, file: table[n].file, result: 'failed', why: e.message });
      }
    }
  } else {
    for (const n of chosen) {
      try { out.apps.push(editApp(n, table[n], null, true)); } catch (e) {
        out.apps.push({ app: n, label: table[n].label, file: table[n].file, result: 'failed', why: e.message });
      }
    }
  }
  if (!chosen.length) {
    out.note = ('no chat app found here (ChatGPT / Codex, Gemini CLI, LM Studio, Bionic, Claude Code, Cursor). For the '
      + 'Claude desktop app, install the extension instead: ' + RELEASE + '/download/ls6t-client.mcpb');
  }
  const bad = out.apps.some((a) => a.result === 'refused' || a.result === 'failed');
  return say(out, o.json, bad ? 1 : 0);
}

function say(out, json, rc) {
  if (json) {
    console.log(JSON.stringify(out, null, 1));
    return rc;
  }
  const lines = [`ls6t client ${out.version}: ${out.action}`];
  if (out.program) {
    lines.push(`program: ${[out.program.command].concat(out.program.args).join(' ')}`
      + (out.program.copied ? ' (copied there)' : ''));
  }
  for (const a of out.apps) {
    if (out.action === 'status') {
      lines.push(`  ${a.label}: ${a.found ? (a.entry ? (a.entry.unreadable ? 'its file is not plain JSON'
        : `entry '${ENTRY}': ${[a.entry.command].concat(a.entry.args || []).join(' ')}`) : 'found, no entry')
        : 'not found'}`
        + (a.missing ? `  ${a.missing}` : ''));
    } else {
      lines.push(`  ${a.label}: ${a.result}${a.why ? ` (${a.why})` : ''}  [${a.file}]`);
    }
  }
  if (out.warning) lines.push(`WARNING: ${out.warning}`);
  if (out.note) lines.push(out.note);
  if (out.action !== 'status' && out.apps.some((a) => /added|removed/.test(a.result))) {
    lines.push('Quit those apps completely and open them again: the ls6t tools '
      + (out.action === 'install' ? 'appear in a new chat.' : 'are gone.'));
  }
  console.log(lines.join('\n'));
  return rc;
}

async function main(argv) {
  if (argv[0] === 'check') {
    if (argv.length !== 2) {
      console.log('usage: node index.js check ADDRESS   (e.g. raman-pc.mit.edu:8643)');
      return 2;
    }
    const r = await new Client().check(argv[1]);
    console.log(JSON.stringify(r, null, 1));
    return r.ok ? 0 : 1;
  }
  if (argv[0] === '--version') {
    console.log(VERSION);
    return 0;
  }
  if (['install', 'uninstall', 'status'].includes(argv[0])) return installCmd(argv);
  if (argv.length) {
    console.log('usage: ls6t-client [check ADDRESS | --version | install | uninstall | status]');
    return 2;
  }
  serve();
  return null;
}

// Started as a program: by `node index.js` (require.main is this module), or by Claude desktop's built-in Node
// (Electron's UtilityProcess), where require.main is Claude's own wrapper and only argv[1] names this file (found on
// phnt's extension, 3 Dec: it loaded and never answered). Not when another module only requires it.
function startedAsProgram() {
  if (require.main === module || isSea()) return true;           // the single executable: always the program
  if (!process.argv[1]) return false;
  const real = (p) => { try { return fs.realpathSync(path.resolve(p)); } catch (e) { return path.resolve(p); } };
  return real(process.argv[1]) === real(__filename);
}

if (startedAsProgram()) {
  main(process.argv.slice(2)).then((rc) => { if (rc !== null) process.exitCode = rc; });
}

module.exports = { Client, split, pinKey, hex, fmtFp, refusal, knownTools, VERSION, CONNECT_S };
