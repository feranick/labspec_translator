# Using the shared Raman from your chat: the user's guide

This guide is for people who use the shared Raman microscope (the XploRA with LabSpec 6) through ls6t. You start a
**session** at the Raman PC, connect your chat to it with a one-line code, and then ask for measurements in plain
words from your own computer. The admin's guide is [ADMIN_GUIDE.md](ADMIN_GUIDE.md).

**Before you start:** ask the instrument's admin to add your Windows account (as it appears on the Raman PC, e.g.
`WIN\jdoe`) and tell you what you are allowed to run. Your limits (laser power, kinds of measurement, how long) come
from the admin; ls6t refuses anything beyond them and says why.

---

## 1. One-time set-up on your own computer

You need a chat app that runs MCP tools and the **ls6t client**, which connects your chat to a session at the Raman
PC. The client comes in three forms; use the first that fits your app.

| Your app | Client | You install |
|---|---|---|
| Claude desktop app | **ls6t-client.mcpb**, the one-click extension (1a) | nothing else |
| ChatGPT desktop app / Codex, Gemini CLI, LM Studio Bionic | **ls6t-client.js**, the same client as one script (1b) | Node.js (Gemini CLI and Codex CLI already need it) |
| Any of them, without Node.js | the Python client (1c) | Python 3.8 or newer |

All three are the same client and keep their data (the session's token, each PC's fingerprint) in the same folder,
`~/.ls6t-client` (Windows: `C:\Users\you\.ls6t-client`). Use the name `ls6t-raman` in your app.

### 1a. Claude desktop app: the extension

1. Download **<https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client.mcpb>**.
2. Open the file (double-click it), or drag it onto the Claude app's *Settings > Extensions* page, then *Install*.
   It asks for nothing: the PC's address and the code come later, through the chat.
3. It shows as **ls6t: XploRA Raman**. Claude runs it with its own Node.js: nothing else to install.

To update: download the file again and open it. If you had added the Python client to `claude_desktop_config.json`
before, remove that entry so the tools are not listed twice.

### 1b. ChatGPT / Codex, Gemini CLI, LM Studio Bionic: the client script

These apps don't install `.mcpb` files; they run the same client as one script with Node.js.

1. **Node.js** (version 18 or newer). Gemini CLI and Codex CLI need it already; otherwise install the LTS version
   from <https://nodejs.org>. Its full path: on a Mac `which node` in Terminal (e.g. `/opt/homebrew/bin/node` or
   `/usr/local/bin/node`); on Windows `where.exe node` in PowerShell (e.g. `C:\Program Files\nodejs\node.exe`).
   Use the full path in the entries below: apps started from the Dock or Start menu may not find a bare `node`.
2. Download **<https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client.js>** and keep it
   somewhere permanent, e.g. `~/Software/ls6t-client.js` (Windows: `C:\Users\you\Software\ls6t-client.js`). To
   update, download it again over the same file and restart the app.
3. Add it to your app. Quit the app before editing its file, and start it again after.

**ChatGPT desktop app (and Codex CLI / IDE)**: they share `~/.codex/config.toml` (Windows:
`%USERPROFILE%\.codex\config.toml`). Add:

```toml
[mcp_servers.ls6t-raman]
command = "/opt/homebrew/bin/node"
args = ["/Users/you/Software/ls6t-client.js"]
tool_timeout_sec = 120
```

On Windows use single quotes for paths, which keep backslashes as they are:
`command = 'C:\Program Files\nodejs\node.exe'`, `args = ['C:\Users\you\Software\ls6t-client.js']`.

**Gemini CLI**: `~/.gemini/settings.json` (Windows: `%USERPROFILE%\.gemini\settings.json`), inside
`"mcpServers": { ... }`:

```json
"ls6t-raman": {
  "command": "/opt/homebrew/bin/node",
  "args": ["/Users/you/Software/ls6t-client.js"]
}
```

On Windows, double the backslashes in JSON: `"command": "C:\\Program Files\\nodejs\\node.exe"`,
`"args": ["C:\\Users\\you\\Software\\ls6t-client.js"]`. Mind the commas between entries, and none after the last.

**LM Studio Bionic** (LM Studio's agent app; its own list, not LM Studio's `mcp.json`): quit Bionic, then edit
`~/.lmstudio/apps/bionic/.internal/ng-mcp.json` (Windows: `%USERPROFILE%\.lmstudio\apps\bionic\.internal\ng-mcp.json`),
adding to its `"servers": [ ... ]` list:

```json
{
  "id": "3f2b8c1e-7a4d-4e9b-9c55-2d6f1a0b7e42",
  "name": "ls6t-raman",
  "enabled": true,
  "connection": {
    "type": "stdio",
    "command": "/opt/homebrew/bin/node",
    "args": ["/Users/you/Software/ls6t-client.js"]
  }
}
```

The `id` must be unique in that list: any new UUID will do (`uuidgen` on a Mac, `[guid]::NewGuid()` in PowerShell).
If the file does not exist yet, start Bionic once, quit it, and look again. Check that `ls6t-raman` is switched on in
Bionic's Settings > MCP.

### 1c. Without Node.js: the Python client

The same client as a small Python program that needs no extra packages: Python 3.8 or newer (macOS has
`/usr/bin/python3`; on Windows, install Python 3 from python.org).

1. Download ls6t: **<https://github.com/feranick/labspec_translator/archive/refs/heads/main.zip>** and unzip it. It
   makes a folder named **`labspec_translator-main`** (note the `-main`), with a `labspec_translator` folder inside.
   Move it somewhere permanent, e.g. `~/Software/labspec_translator-main`.
2. In each entry of 1b, replace the command and arguments: the command is your Python's full path (Mac
   `/usr/bin/python3`; Windows, in PowerShell, `py -3 -c "import sys; print(sys.executable)"`), the arguments
   `["-m", "labspec_translator.client"]`, and add an environment variable **`PYTHONPATH` set to the outer folder,
   `…/labspec_translator-main`** (not the inner `labspec_translator` folder). For Claude desktop, the entry goes in
   `claude_desktop_config.json` (Mac `~/Library/Application Support/Claude/`, Windows `%APPDATA%\Claude\`):

   ```json
   "ls6t-raman": {
     "command": "/usr/bin/python3",
     "args": ["-m", "labspec_translator.client"],
     "env": {"PYTHONPATH": "/Users/you/Software/labspec_translator-main"}
   }
   ```

   Codex: `args = ["-m", "labspec_translator.client"]` and a `[mcp_servers.ls6t-raman.env]` table with `PYTHONPATH`;
   Bionic: `"env": {"PYTHONPATH": "..."}` inside `"connection"`.
3. To update, download and unzip again over the same folder, then restart your chat app.

### 1d. Check

Start the app, open a new chat: the `ls6t-raman` tools (pair, check_connection and the Raman's tools) are listed. If
they are not, the path is the usual cause: the full path of `node` (or Python) and of `ls6t-client.js` (or
`PYTHONPATH`, the `labspec_translator-main` folder itself). From a terminal, `node ~/Software/ls6t-client.js
--version` prints the client's version.

---

## 2. At the Raman PC: start a session

1. **Log in to the Raman PC with your own Windows account.**
2. **Start LabSpec**, then start the ls6t script in LabSpec (`ls6t_bridge.vbs`, from LabSpec's scripts) if it isn't
   already running.
3. **Put your sample under the microscope and focus on it** in LabSpec. ls6t measures where you leave the stage and
   uses your focus.
4. **Start the session:** *Start > ls6t > ls6t session*. A window opens with a **line** like:

   ```
   raman-pc.example.edu:8643 K7QM-3XRA 3AF9-C046-B2BF-E618
   ```

   That is the PC's address, a **one-time code** (valid 5 minutes, usable once; *New code* gives another) and the
   PC's **fingerprint** (16 digits that prove you're talking to this PC).

   If it refuses, it says why: you're not allowed yet, someone else has the Raman (who, and until when), or the
   network panel is running (tell the admin).
5. **Keep the session window open** (minimized is fine). When you step away, **lock the screen** (Win+L); don't log
   off: logging off ends the session and stops your measurements.

---

## 3. In your chat: connect and measure

1. **Connect.** In a new chat, type: *Connect to the Raman:* followed by the line from the session window, exactly
   as shown. The session window then says *Paired with a chat at ...*.
2. **Ask for what you want, in plain words.** For example:
   - *"Take a Si spectrum at 637.75 nm, 1200 gr/mm, 1 % filter, centred at 520.7, and tell me the peak position."*
   - *"Calibrate the spectral zero on the Si wafer."* (worth doing at the start of a session)
   - *"Take 10 spectra 30 s apart at this spot."*
   - *"What am I allowed to run?"* (shows your limits)
3. **The go-ahead.** Before the laser first fires, ls6t asks: *"ls6t is about to expose '...' with laser ... filter
   .... Objective ... is that lens on the turret? Continue?"* The chat shows it to you word for word. **Check the
   objective on the turret**, then answer *yes* or *no* yourself, in the chat, in the session window, or in LabSpec.
   The chat only passes on your own answer.
4. **Read the results.** The chat reports the numbers and whether they're **reliable**. If not, it says why (for
   example, the zero needs a fresh calibration, or the signal is saturated) and what to change. Spectra and files are
   saved in your own `ls6t_runs` folder on the Raman PC.

**Stop at any time:** ask the chat to *stop* (cancel), or press STOP in the session window or LabSpec.

---

## 4. Ending

- **When you're done:** press *End session* in the session window, then log off or lock the PC as your facility
  asks.
- **A measurement still running is not stopped** when the session ends. To read its results later, start a new
  session, connect again, and ask the chat for the result (*"show me the result of my last request"*).
- Unless the admin allows unsupervised runs for you, ls6t refuses a request that would run past your session's end.

---

## 5. If something goes wrong

| The chat or the window says... | What to do |
|---|---|
| "this code was used already" / "the code has expired" | Press *New code* in the session window and give the chat the new line. |
| "too many wrong codes" | Press *New code*, and copy the line carefully. |
| "the certificate ... does not match the fingerprint ... the code was NOT sent" | Check the address and the line. If they're right, tell the admin: something else is answering at that address. |
| "cannot reach the Raman PC ... on campus or VPN?" | Connect to the campus network or VPN. If you are, the session may not be running: check the window. |
| "the session has probably ended ... pair again" | The session was ended (by you, by time, or by the admin). Start a new one and connect again. |
| "this session token is not valid any more ... pair again" | Another chat paired with your session (only one at a time). Connect again with a new code. |
| "no ls6t session runs on this PC" | The network panel is running instead of a session: tell the admin. |
| "... not allowed ... ask the instrument's admin" | That's beyond your limits (power, kind of measurement, time). Ask for less, or ask the admin. |
| The tools don't appear in the chat | Quit the chat app completely and reopen it. Claude desktop: check that *ls6t: XploRA Raman* is installed and switched on in *Settings > Extensions*. Other apps: check the full paths of `node` and `ls6t-client.js` (Python client: `PYTHONPATH` is the `labspec_translator-main` folder) and the commas. |
| Claude desktop: the extension is installed but *Unable to connect to extension* (or it never answers) | Update to the extension from 2026.12.03.15 or later (earlier ones never started under Claude desktop's own Node). Its error messages go to the Claude app's main log as `[UtilityProcess stderr]`, not to the extension's own log: on a Mac `~/Library/Logs/Claude/main.log`, on Windows the Claude app's `logs` folder (`%APPDATA%\Claude\logs`). |
| After updating the client, nothing changed | Quit the chat app completely and reopen it: the client loads its code when the app starts. |
| "not reliable" results | Read the reason. Most often: calibrate the zero on Si again, refocus, or use a lower filter if saturated. |

To check the connection without using a code: ask the chat to *"check the connection to raman-pc.example.edu:8643"*.
It shows the PC's fingerprint (compare it with the window) and confirms a wrong one would be refused.
