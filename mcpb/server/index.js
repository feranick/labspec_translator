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
  if (argv.length) {
    console.log('usage: node index.js [check ADDRESS | --version]');
    return 2;
  }
  serve();
  return null;
}

// Started as a program: by `node index.js` (require.main is this module), or by Claude desktop's built-in Node
// (Electron's UtilityProcess), where require.main is Claude's own wrapper and only argv[1] names this file (found on
// phnt's extension, 3 Dec: it loaded and never answered). Not when another module only requires it.
function startedAsProgram() {
  if (require.main === module) return true;
  if (!process.argv[1]) return false;
  const real = (p) => { try { return fs.realpathSync(path.resolve(p)); } catch (e) { return path.resolve(p); } };
  return real(process.argv[1]) === real(__filename);
}

if (startedAsProgram()) {
  main(process.argv.slice(2)).then((rc) => { if (rc !== null) process.exitCode = rc; });
}

module.exports = { Client, split, pinKey, hex, fmtFp, refusal, knownTools, VERSION, CONNECT_S };
