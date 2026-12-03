# ls6t on a shared Raman: the admin's guide

This guide is for the person who runs the Raman PC (the XploRA with LabSpec 6) and lets other people use it through
ls6t from their own chat. It covers the one-time set-up, the admin page, and what to do when something goes wrong.
Users have their own guide: [USER_GUIDE.md](USER_GUIDE.md).

**In short:** ls6t keeps one shared folder on the PC (`C:\ProgramData\ls6t`) with the instrument's profile, the
learned calibrations and a **policy**. The policy says who may use the Raman through ls6t, which kinds of
measurement, how much laser power and how long. You edit it on the **admin page**. A user starts a **session** at
the PC and pairs their chat with it; everything they run is checked against their policy and logged.

The limits are guardrails on what a chat can do through ls6t. They are not a security boundary: anyone with a
Windows login on the PC can still use LabSpec directly.

---

## 1. One-time set-up (on the Raman PC)

You need: ls6t installed on the PC (the installer from <https://github.com/feranick/labspec_translator/releases>), LabSpec working, and a Windows account
that is an Administrator.

1. **Make the facility folder.** Open PowerShell **as Administrator** and run:

   ```powershell
   ls6t admin init
   ```

   It makes `C:\ProgramData\ls6t` with `facility.json` and `policy.json`, and copies your profile, learned
   corrections, references and logs there (nothing is overwritten). In the new policy nobody is allowed yet and your
   account is an admin.

   If you had renamed or moved your own `C:\Users\<you>\ls6t` folder, put it back first: `init` copies from it.

2. **Let the shared folder be written.** Each account that will use ls6t needs to write the shared folder (the
   instrument lock, learned data). Until the per-machine installer does this for you, grant it in PowerShell
   (as Administrator):

   ```powershell
   icacls C:\ProgramData\ls6t /grant "${env:USERDOMAIN}\${env:USERNAME}:(OI)(CI)M"
   icacls C:\ProgramData\ls6t /grant "BUILTIN\Users:(OI)(CI)M"
   ```

   The first line is your own account; the second, every local user account. Use PowerShell's `${env:...}`
   form, not `%USERDOMAIN%`.

3. **Point LabSpec's script at the shared folder.** In PowerShell (not elevated needed):

   ```powershell
   ls6t bridge install
   ```

   Then in LabSpec start `ls6t_bridge.vbs` from the scripts menu as usual.

4. **Open the firewall port for sessions** (once, as Administrator). Users' chats reach the PC on port 8643:

   ```powershell
   netsh advfirewall firewall add rule name="ls6t panel (network)" dir=in action=allow protocol=TCP localport=8643 profile=domain,private
   ```

5. **Don't run the network panel at login.** A session serves the panel itself on the same port, so the two can't
   run together. If you ticked the *network panel* option in the installer, delete its shortcut: press Win+R, type
   `shell:startup`, and remove the *ls6t network panel* shortcut. (ls6t refuses to start a session while the panel
   holds the port and names its process.)

6. **Check it.** `ls6t status` should show the facility folder in use, and `ls6t admin` (as Administrator) should
   open the admin page.

---

## 1b. Chat apps: on the PC, from your own computer, and for users

ls6t works with the Claude desktop app, the ChatGPT desktop app (and Codex CLI / IDE, which share its settings),
Gemini CLI, LM Studio and LM Studio Bionic. Each app runs ls6t as an MCP server under the name you give it.

**On the Raman PC.** The installer's *Connect ls6t to the LLM apps found* option adds `ls6t` to each app it finds.
For an app installed later, in PowerShell: `ls6t connect` (which apps are there and which run ls6t),
`ls6t connect auto` (add it to all of them), `ls6t connect check` (start each entry as the app would). Restart the app
afterwards. These run with your account's rights (an admin's).

**From your own computer, over SSH** (an admin's rights; SSH logs in with a key, no password prompt): the entry runs
ls6t on the PC through `ssh`. Use the PC's Python path from the installer (`C:/Users/<you>/AppData/Local/Programs/
ls6t/python/python.exe`).

- Claude desktop app (`claude_desktop_config.json`, in `"mcpServers"`) and Gemini CLI (`~/.gemini/settings.json`,
  in `"mcpServers"`):

  ```json
  "ls6t": {
    "command": "ssh",
    "args": ["-T", "you@raman-pc.example.edu",
             "C:/Users/you/AppData/Local/Programs/ls6t/python/python.exe -m labspec_translator.mcp_server"]
  }
  ```

- ChatGPT desktop app / Codex (`~/.codex/config.toml`):

  ```toml
  [mcp_servers.ls6t]
  command = "ssh"
  args = ["-T", "you@raman-pc.example.edu",
          "C:/Users/you/AppData/Local/Programs/ls6t/python/python.exe -m labspec_translator.mcp_server"]
  tool_timeout_sec = 3600
  ```

- LM Studio Bionic (`~/.lmstudio/apps/bionic/.internal/ng-mcp.json`, quit Bionic first): a `"servers"` entry with
  `"connection": {"type": "stdio", "command": "ssh", "args": [...the same...]}`, a unique `"id"` (a new UUID),
  `"name": "ls6t"`, `"enabled": true`.

To try what a user sees, add a second entry (e.g. `ls6t-user`) whose remote command ends in
`-m labspec_translator.mcp_server --access user`: it runs with the policy applied, whatever your rights.

**For users.** They connect to a **session** they start at the PC, not over SSH, with the ls6t client on their own
computer. Send them [USER_GUIDE.md](USER_GUIDE.md) (section 1); the client comes from each release
(<https://github.com/feranick/labspec_translator/releases/latest>) in three forms, all the same client:

- **Claude desktop app:** `ls6t-client.mcpb`, a one-click extension
  (<https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client.mcpb>). Claude runs it with
  its own Node.js; it asks nothing at install, and the same file serves every PC and every user.
- **ChatGPT / Codex, Gemini CLI, LM Studio Bionic:** these apps don't install `.mcpb` files; they run
  `ls6t-client.js` (<https://github.com/feranick/labspec_translator/releases/latest/download/ls6t-client.js>) with
  Node.js (`node ls6t-client.js` in their MCP settings).
- **Without Node.js:** the Python client from <https://github.com/feranick/labspec_translator/archive/refs/heads/main.zip>
  (it unzips to `labspec_translator-main`, which is their `PYTHONPATH`).

The session window and the admin page (*For users*) show the links too. The CI workflow builds the `.mcpb` and the
`.js` for each version tag and attaches them to the release.

---

## 2. Opening the admin page

Only an admin can change the policy. Two ways to open the page:

- **At the PC:** PowerShell **as Administrator**, then `ls6t admin`. The page opens in the browser on the PC
  itself (nothing is reachable from the network).
- **From your own computer, over SSH:** `ls6t admin --ssh you@raman-pc.example.edu`. The page opens on your computer,
  fed by the PC over the SSH connection; nothing new listens on the PC. An SSH login counts as Administrator.

An account listed under *Admins* but not running as Administrator sees the page read-only. Anybody else is refused.

Every change is checked before it is saved (a value above what the instrument allows is refused and the reason
shown), written in one step, and recorded under *Changes* with who made it and when.

---

## 3. The admin page, section by section

### Limits (every account)

The ceilings for everybody: highest laser power (filter %), longest exposure, most accumulations, most points in a
study, longest request. Each is shown next to the instrument's own maximum (from the profile); you can only set it
equal or lower. A user's own caps can only be lower still.

**How the limit a user gets is worked out:** the lowest of the instrument's maximum, these limits, and the user's
own cap.

### Defaults (accounts without their own settings)

What applies to an account that has no row of its own under *Users*: whether it is allowed, which study kinds,
unsupervised runs, longest request and session. The safe default is **not allowed**: then only the accounts you add
can use the Raman.

### Users

One row per account that the policy lists or that has run a request. An account with **(defaults)** after its name
has no settings of its own: the Defaults apply to it.

Columns: Allowed, Kinds, Unsup. (unsupervised runs), Request / session h (longest request and longest session),
Power cap %, Contact, Last use, Requests. A green *admin: not limited by the policy* line means the account is an
admin.

- **Add an account:** type it as `DOMAIN\user` (exactly as Windows shows it, e.g. `WIN\jdoe`; `whoami` at the PC
  prints it), then *Add an account*.
- **Edit:** click *Edit* on a row. You can set:
  - **Allowed**: may this account run the Raman through ls6t at all.
  - **Study kinds**: tick what they may run (spectrum, calibration, map, series, ...). Start new users with
    *spectrum* and *calibration*.
  - **Unsupervised runs**: may a request run past the end of their session (with nobody at the instrument). Off by
    default: a request that would run past the session's end is refused.
  - **Longest request (h)** and **Longest session (h)**.
  - **Own caps**: lower limits for this account only (power, exposure, accumulations, points). Leave blank to use
    *Limits*.
  - **Contact email** and **Name**: for your records and billing.
  - Then *Save account*.
- **Remove its own settings:** the account goes back to the Defaults (it stays listed while it has usage).

### Admins (accounts with every tool, e.g. over SSH)

One account per line. Admins are not limited by the policy (they get the instrument's own limits and every kind).
Keep this list short: yourself and the people who maintain the instrument. *Save admins*.

### Session

The session running now, if any: whose, since and until when, whether a chat is paired, the request running, how
many requests, whether unsupervised runs are allowed.

**End this session** ends it at once: the user's chat must pair again with a new session. A measurement that is
already running is not stopped, whichever way the session ends (decided 2026-12-03); tick *Also stop the request
that is running* to stop it too. The end is recorded
in the usage log.

### Usage

Every request and session, per account: start, end, minutes, time spent acquiring, kinds, outcome. Filter by dates
and account, then *Show*. **Download CSV** gives the same rows for a spreadsheet or billing.

The raw files are in `C:\ProgramData\ls6t\usage\` (one `<account>.jsonl` per account).

### For users

What to tell users so they can connect: the PC's address, the port (8643), whether the panel runs, the
certificate's fingerprint (users can check it against the line in their session window), and the client's links:
the Claude desktop extension, the script for the other chat apps and the Python client (section 1b).

### Changes

The policy's history: every change, who made it and when.

---

## 4. Everyday tasks

| To... | Do this |
|---|---|
| Let a new person use the Raman | *Users* > type `DOMAIN\user` > *Add an account* > *Edit*: Allowed, kinds, longest request/session, caps > *Save account*. Send them [USER_GUIDE.md](USER_GUIDE.md). |
| Lower the laser power for one person | *Edit* their row > *Own cap: highest filter (laser power, %)* > *Save account*. |
| Stop someone using it | *Edit* their row > untick *Allowed* > *Save account*. It applies to their next call at once. |
| Free the instrument from a session left open | *Session* > *End this session*. |
| Get usage for billing | *Usage* > set the dates > *Show* > *Download CSV*. |
| Add another admin | *Admins* > add `DOMAIN\user` on its own line > *Save admins*. |

Policy changes apply immediately: nothing needs restarting.

---

## 5. When something goes wrong

| What you see | What it means / what to do |
|---|---|
| `ls6t admin`: "this PC has no facility folder yet" | Run `ls6t admin init` as Administrator (section 1). |
| `ls6t admin`: "ask the instrument's admin" | Your account is not an admin, or the console is not run as Administrator. |
| `admin init` copied nothing | Your own `C:\Users\<you>\ls6t` folder was missing or renamed: put it back and run `init` again. |
| `icacls`: "No mapping between account names and security IDs" | You used `%USERDOMAIN%` in PowerShell; use `${env:USERDOMAIN}\${env:USERNAME}`. |
| `icacls`: "The system cannot find the file specified" | The facility folder doesn't exist yet: run `ls6t admin init` first. |
| A user's session won't start: "port 8643 is in use by the ls6t network panel" | Close the network panel and remove its Startup shortcut (section 1, step 5). |
| A user's chat: "no ls6t session runs on this PC" | The network panel is running instead of a session: as above. |
| A user's chat: "cannot reach the Raman PC ... on campus or VPN?" | The firewall rule (section 1, step 4), or the user is off the campus network. |
| A user is refused "not allowed" or "kind ... is not allowed" | Check their row under *Users* (an account with **(defaults)** has no row of its own). |
| The installer warns it could not end a running bridge | LabSpec is closed or stuck in a question: close LabSpec's dialogs or reboot, then install again. |

Logs worth knowing: the policy history under *Changes*; usage in `C:\ProgramData\ls6t\usage\`; each request's
`runner.log` in the user's own `ls6t_runs` folder.
