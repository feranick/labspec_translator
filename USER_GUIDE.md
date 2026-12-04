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
PC. Use the first row that fits your app; none of them needs Node.js or Python.

| Your app | Client | How |
|---|---|---|
| Claude desktop app | **ls6t-client.mcpb**, the one-click extension | 1a |
| ChatGPT desktop app / Codex, Gemini CLI, LM Studio and LM Studio Bionic, Claude Code, Cursor | the client installer: **ls6t-client-setup.exe** (Windows) or one line in Terminal (Mac, Linux) | 1b |
| Any MCP app, set up by hand | the client alone (one executable), or `ls6t-client.js` with Node.js, or the Python client | 1c |

All of them are the same client and keep their data (the session's token, each PC's fingerprint) in the same folder,
`~/.ls6t-client` (Windows: `C:\Users\you\.ls6t-client`). The entry is named `ls6t-raman` in every app.

### 1a. Claude desktop app: the extension

1. Download **<https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client.mcpb>**.
2. Open the file (double-click it), or drag it onto the Claude app's *Settings > Extensions* page, then *Install*.
   It asks for nothing: the PC's address and the code come later, through the chat.
3. It shows as **ls6t: XploRA Raman**. Claude runs it with its own Node.js: nothing else to install.

To update: download the file again and open it. If you had added the client to `claude_desktop_config.json` by hand
before, remove that `ls6t-raman` entry so the tools are not listed twice.

### 1b. The other chat apps: the client installer

The installer puts the client on your computer as one program (no Node.js, no Python) and adds the `ls6t-raman` entry
to every chat app it finds: ChatGPT desktop / Codex (`~/.codex/config.toml`), Gemini CLI (`~/.gemini/settings.json`),
LM Studio (`~/.lmstudio/mcp.json`), LM Studio Bionic (`~/.lmstudio/apps/bionic/.internal/ng-mcp.json`), Claude Code
(`~/.claude.json`) and Cursor (`~/.cursor/mcp.json`). It changes only its own entry, keeps a copy of each file as it
was before the first change (`<file>.ls6t-backup`, never overwritten), and leaves a file it cannot read safely (JSON
with comments, say) exactly as it is and tells you. The Claude desktop app is left alone: it has the extension (1a).

**Quit the chat apps first** (some write their settings again when they quit), and open them again after.

- **Windows**: download and run **<https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client-setup.exe>**. It installs for your account only (no
  administrator) in `C:\Users\you\AppData\Local\Programs\ls6t-client\ls6t-client.exe` and lists each app it changed.
  To remove it: *Settings > Apps > ls6t client*, which also takes the entries out of the apps.
- **Mac or Linux**: in Terminal,

  ```sh
  curl -fsSL https://github.com/feranick/labspec_translator/releases/latest/download/install-ls6t-client.sh | sh
  ```

  It picks the program for your computer (Apple Silicon, Intel Mac or Linux x64), checks its SHA-256 against the
  release, puts it in **`~/.ls6t-client/bin/ls6t-client`** and adds the entries. To choose apps:
  `... | sh -s -- --apps codex,gemini`.

An app installed later, or an update: run the installer again (it replaces the program and leaves correct entries as
they are). From a terminal, the program itself does the same and more:

```sh
~/.ls6t-client/bin/ls6t-client status                  # each app: found, entry, the program it points to
~/.ls6t-client/bin/ls6t-client install --apps cursor   # apps: codex, gemini, lmstudio, bionic, claude-code, cursor, claude, all
~/.ls6t-client/bin/ls6t-client uninstall               # the ls6t-raman entries out of every app
```

(Windows: `& "$env:LOCALAPPDATA\Programs\ls6t-client\ls6t-client.exe" status` in PowerShell.) `--apps claude` adds
the entry to the Claude desktop app's own file too, for a computer that cannot use the extension; with the extension
installed as well, the tools would be listed twice.

### 1c. By hand

**The client alone (one executable, nothing else needed).** The release has it built for each computer:
`ls6t-client-windows-x64.exe`, `ls6t-client-macos-arm64.gz` (Apple Silicon), `ls6t-client-macos-x64.gz` (Intel Mac),
`ls6t-client-linux-x64.gz`, each with its `.sha256`. Save it **where the installers put it**, so that running an
installer later replaces it in place and `status` finds it:

| Computer | Save it as |
|---|---|
| Windows | `C:\Users\you\AppData\Local\Programs\ls6t-client\ls6t-client.exe` (`%LOCALAPPDATA%\Programs\ls6t-client\ls6t-client.exe`) |
| Mac, Linux | `/Users/you/.ls6t-client/bin/ls6t-client` (Linux: `/home/you/.ls6t-client/bin/ls6t-client`) |

On a Mac or Linux, unzip it there and make it runnable (Mac, Apple Silicon shown):

```sh
mkdir -p ~/.ls6t-client/bin && cd ~/.ls6t-client/bin
curl -fsSLO https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client-macos-arm64.gz
curl -fsSLO https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client-macos-arm64.sha256
gunzip -f ls6t-client-macos-arm64.gz && shasum -a 256 -c ls6t-client-macos-arm64.sha256
mv ls6t-client-macos-arm64 ls6t-client && chmod 755 ls6t-client && xattr -d com.apple.quarantine ls6t-client 2>/dev/null
rm -f ls6t-client-macos-arm64.sha256
```

Then either run `~/.ls6t-client/bin/ls6t-client install` (1b), or write the entries yourself with the program's
**full path** as the `command` and **no `args`** (apps started from the Dock or Start menu do not expand `~` or
`%LOCALAPPDATA%`: write the path out).

**ChatGPT desktop app (and Codex CLI / IDE)**: `~/.codex/config.toml` (Windows: `%USERPROFILE%\.codex\config.toml`):

```toml
[mcp_servers.ls6t-raman]
command = "/Users/you/.ls6t-client/bin/ls6t-client"
args = []
tool_timeout_sec = 120
```

On Windows use single quotes, which keep backslashes as they are:
`command = 'C:\Users\you\AppData\Local\Programs\ls6t-client\ls6t-client.exe'`.

**Gemini CLI** (`~/.gemini/settings.json`), **Cursor** (`~/.cursor/mcp.json`), **LM Studio** (`~/.lmstudio/mcp.json`),
**Claude Code** (`~/.claude.json`, add `"type": "stdio"`), inside `"mcpServers": { ... }`:

```json
"ls6t-raman": {
  "command": "/Users/you/.ls6t-client/bin/ls6t-client",
  "args": []
}
```

On Windows, double the backslashes in JSON:
`"command": "C:\\Users\\you\\AppData\\Local\\Programs\\ls6t-client\\ls6t-client.exe"`. Mind the commas between
entries, and none after the last.

**LM Studio Bionic** (its own list, not LM Studio's `mcp.json`): quit Bionic, then add to the `"servers": [ ... ]`
list of `~/.lmstudio/apps/bionic/.internal/ng-mcp.json`:

```json
{
  "id": "3f2b8c1e-7a4d-4e9b-9c55-2d6f1a0b7e42",
  "name": "ls6t-raman",
  "enabled": true,
  "connection": {"type": "stdio", "command": "/Users/you/.ls6t-client/bin/ls6t-client", "args": []}
}
```

The `id` must be unique in that list: any new UUID will do (`uuidgen` on a Mac, `[guid]::NewGuid()` in PowerShell).
If the file does not exist yet, start Bionic once, quit it, and look again.

**With Node.js instead**: `ls6t-client.js` (<https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client.js>) is the same client as one script. Keep it at
`~/.ls6t-client/bin/ls6t-client.js` (Windows: `C:\Users\you\.ls6t-client\bin\ls6t-client.js`, where
`node ls6t-client.js install` copies itself); the `command` is node's full path (`which node` on a Mac, e.g.
`/opt/homebrew/bin/node`; `where.exe node` on Windows, e.g. `C:\Program Files\nodejs\node.exe`) and the `args` the
script's full path, e.g. `["/Users/you/.ls6t-client/bin/ls6t-client.js"]`.

**The Python client** (Python 3.8 or newer, no packages): download
<https://github.com/feranick/labspec_translator/archive/refs/heads/main.zip> and unzip it somewhere permanent, e.g.
`~/Software/labspec_translator-main` (the outer folder, with a `labspec_translator` folder inside). The `command` is
Python's full path (Mac `/usr/bin/python3`; Windows `py -3 -c "import sys; print(sys.executable)"`), the `args`
`["-m", "labspec_translator.client"]`, and an environment variable **`PYTHONPATH` set to the outer folder**:
`"env": {"PYTHONPATH": "/Users/you/Software/labspec_translator-main"}` (Codex: a `[mcp_servers.ls6t-raman.env]`
table; Bionic: `"env"` inside `"connection"`).

### 1d. Check

Open the app again, start a new chat: the `ls6t-raman` tools (pair, check_connection and the Raman's tools) are
listed. If they are not, `ls6t-client status` (1b) shows each app's entry and says MISSING when the program it points
to is not there; by hand, the full paths are the usual cause. `~/.ls6t-client/bin/ls6t-client --version` prints the
client's version.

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
| The tools don't appear in the chat | Quit the chat app completely and reopen it. Claude desktop: check that *ls6t: XploRA Raman* is installed and switched on in *Settings > Extensions*. Other apps: run `ls6t-client status` (section 1b): it shows each app's entry and the program it points to; by hand, check the full paths and the commas (Python client: `PYTHONPATH` is the `labspec_translator-main` folder). |
| Claude desktop: the extension is installed but *Unable to connect to extension* (or it never answers) | Update to the extension from 2026.12.03.15 or later (earlier ones never started under Claude desktop's own Node). Its error messages go to the Claude app's main log as `[UtilityProcess stderr]`, not to the extension's own log: on a Mac `~/Library/Logs/Claude/main.log`, on Windows the Claude app's `logs` folder (`%APPDATA%\Claude\logs`). |
| After updating the client, nothing changed | Quit the chat app completely and reopen it: the client loads its code when the app starts. |
| "not reliable" results | Read the reason. Most often: calibrate the zero on Si again, refocus, or use a lower filter if saturated. |

To check the connection without using a code: ask the chat to *"check the connection to raman-pc.example.edu:8643"*.
It shows the PC's fingerprint (compare it with the window) and confirms a wrong one would be refused.
