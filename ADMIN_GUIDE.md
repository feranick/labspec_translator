# ls6t on a shared Raman: the admin's guide

This guide is for the person who runs the Raman PC (the XploRA with LabSpec 6) and lets other people use it through
ls6t from their own chat. It covers the one-time set-up, the admin page, and what to do when something goes wrong.
Users have their own guide: [USER_GUIDE.md](USER_GUIDE.md).

**In short:** ls6t keeps one shared folder on the PC (`C:\ProgramData\ls6t`) with the instrument's profile, the
learned calibrations and a **policy**. The policy says who may use the Raman through ls6t, which kinds of
measurement, how much laser power and how long. You edit it on the **admin page**. A user starts a **session** at
the PC and pairs their chat with it; everything they run is checked against their policy and logged.

The facility part (the folder, the policy, the session and its window, the admin page, the users' client) is **labt**
(lab_translator), shared with the SEM (phnt) and the digital microscope (dsxt); ls6t pins one labt version and the
installer carries it. `ls6t status` shows both versions.

The limits are guardrails on what a chat can do through ls6t. They are not a security boundary: anyone with a
Windows login on the PC can still use LabSpec directly.

---

## 1. One-time set-up (on the Raman PC)

You need: the installer from <https://github.com/feranick/labspec_translator/releases> (2026.12.03.10 or later: per
machine), LabSpec working, and a Windows account that is an Administrator (the one that runs LabSpec and maintains
the instrument).

1. **Run the installer** (Windows asks for an administrator's approval). It does, for every account on the PC:
   - the program in `C:\Program Files\ls6t`, on every account's PATH;
   - the **facility folder** `C:\ProgramData\ls6t` (as `ls6t admin init`: your profile, learned corrections,
     references and logs are copied there, nothing overwritten; a policy where nobody but the admins is allowed yet;
     the session's certificate in `tls\`; the shared offline library folder `libraries\`) and its **permissions**:
     users read the folder (the profile, the LabSpec scripts in `vbs\`, the spectral libraries in `libraries\`, the
     policy) and change only `live\` (what changes while the Raman runs: the lock, the bridge folder, the learned data)
     and their own usage file, which only Administrators read in full;
   - the **Start menu** for every account (*ls6t session*, *ls6t panel*, ...), with *ls6t admin* and *Uninstall* for
     Administrators only;
   - the **firewall rule** *ls6t session* (TCP 8643, every network: domain, private and public; for the setup's own Python, its earlier rules deleted first), for users' chats. The admin page's *For users* says when something still stops them (the PC on a network the rule does not cover, a block rule) and gives the commands.

   On its **Admins** page, add the accounts (besides yours) that should have every tool, e.g. over SSH from their own
   computers. A per-user ls6t from an older version is removed first (its data are kept and copied in).
2. **Start the bridge in LabSpec:** *Processing > Scripts*, `ls6t_bridge.vbs` from `C:\ProgramData\ls6t\vbs` (every
   account uses this one).
3. **Open the admin page** (*Start > ls6t > ls6t admin*) and allow the accounts that will use the Raman (section 3).
4. **Don't run the network panel at login.** A session serves the panel itself on port 8643, so the two can't run
   together; the per-machine installer no longer offers it at login. (ls6t refuses to start a session while the panel
   holds the port and names its process.)
5. **Check it.** `ls6t status` shows the facility folder in use and labt's version; `icacls
   C:\ProgramData\ls6t\policy.json` shows `BUILTIN\Users:(R)`, `icacls C:\ProgramData\ls6t\live`
   `BUILTIN\Users:(OI)(CI)(M)`.

**After updating ls6t** (and once after the move onto labt, from 2026.12.09.x or earlier): in PowerShell **as
Administrator**, run `ls6t admin init` again. It is safe to repeat: nothing is overwritten, what changes while the Raman
runs moves into `live\`, and the permissions are set again (the installer does this too). Then start a session and check
that the **fingerprint** in its window is the one users' chats know (the third part of the line): the certificate is
kept, so it should not change. If it did, tell users before they pair (their client refuses a changed certificate).

A PC set up by hand before 2026.12.03.10 (`ls6t admin init`, `icacls ... /grant`, `netsh ... "ls6t panel
(network)"`): the installer sets the permissions afresh and adds its own firewall rule; the old rule can go:
`netsh advfirewall firewall delete rule name="ls6t panel (network)"`.

---

## 1b. Chat apps: on the PC, from your own computer, and for users

ls6t works with the Claude desktop app, the ChatGPT desktop app (and Codex CLI / IDE, which share its settings),
Gemini CLI, LM Studio and LM Studio Bionic. Each app runs ls6t as an MCP server under the name you give it.

**On the Raman PC.** The installer's *Connect ls6t to the LLM apps found* option adds `ls6t` to each app it finds.
For an app installed later, in PowerShell: `ls6t connect` (which apps are there and which run ls6t),
`ls6t connect auto` (add it to all of them), `ls6t connect check` (start each entry as the app would). Restart the app
afterwards. These run with your account's rights (an admin's).

**From your own computer, over SSH** (an admin's rights; SSH logs in with a key, no password prompt): the entry runs
ls6t on the PC through `ssh`. The installer puts `ls6t-mcp` on every account's PATH, so the remote command is just
`ls6t-mcp` (if an SSH login does not find it, restart the PC's *OpenSSH SSH Server* service once, so it reads the new
PATH; or give the full path, quoted: `"C:\Program Files\ls6t\bin\ls6t-mcp.cmd"`).

- Claude desktop app (`claude_desktop_config.json`, in `"mcpServers"`) and Gemini CLI (`~/.gemini/settings.json`,
  in `"mcpServers"`):

  ```json
  "ls6t": {
    "command": "ssh",
    "args": ["-T", "you@raman-pc.example.edu", "ls6t-mcp"]
  }
  ```

- ChatGPT desktop app / Codex (`~/.codex/config.toml`):

  ```toml
  [mcp_servers.ls6t]
  command = "ssh"
  args = ["-T", "you@raman-pc.example.edu", "ls6t-mcp"]
  tool_timeout_sec = 3600
  ```

- LM Studio Bionic (`~/.lmstudio/apps/bionic/.internal/ng-mcp.json`, quit Bionic first): a `"servers"` entry with
  `"connection": {"type": "stdio", "command": "ssh", "args": [...the same...]}`, a unique `"id"` (a new UUID),
  `"name": "ls6t"`, `"enabled": true`.

An entry from before the per-machine installer runs `C:/Users/<you>/AppData/Local/Programs/ls6t/python/python.exe`,
which the installer removed: change it to `ls6t-mcp`.

To try what a user sees, add a second entry (e.g. `ls6t-user`) whose remote command is `ls6t-mcp --access user`: it
runs with the policy applied, whatever your rights.

**For users.** They connect to a **session** they start at the PC, not over SSH, with **labt-client** on their own
computer (labt's facility client, shared with the SEM and the microscope). Send them [USER_GUIDE.md](USER_GUIDE.md)
(section 1), which points to labt's own user guide (<https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md>).
Two entries:

- **For any instrument**, from labt's releases (<https://github.com/feranick/lab_translator/releases/latest>):
  `labt-client.mcpb`, `labt-client-setup.exe`, `install-labt-client.sh`. Most users want this one.
- **The Raman's own**, from this project's releases (<https://github.com/feranick/labspec_translator/releases/latest>):
  `labt-client-ls6t.mcpb`, `labt-client-ls6t-setup.exe`, `install-labt-client-ls6t.sh`, built for each version tag by
  labt's reusable workflow from `client_tools/ls6t.json` (the session's own tool list; a test keeps them equal).

The old ls6t client (`ls6t-client.*`, the entry `ls6t-raman`) was removed in 2026.12.10.6; labt-client keeps the
fingerprints it saved. The session window names the releases too.

---

## 2. Opening the admin page

Only an admin can change the policy. Two ways to open the page:

- **At the PC:** *Start > ls6t > ls6t admin* (it asks for an administrator's approval), or PowerShell **as
  Administrator**, then `ls6t admin`. The page, *ls6t admin: the Raman*, opens in the browser on the PC itself
  (nothing is reachable from the network; its address carries a key of its own).
- **From your own computer, over SSH:** `ls6t admin --ssh you@raman-pc.example.edu`. The page opens on your computer,
  fed by the PC over the SSH connection; nothing new listens on the PC. An SSH login counts as Administrator.

An account listed under *Admins* but not running as Administrator sees the page read-only. Anybody else is refused
("ask the instrument's admin"; `ls6t admin` then exits with code 2). The page is labt's, the same on every instrument
that uses labt; its limits and study kinds are the Raman's.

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

One row per account that the policy lists, that started a session (allowed or refused) or that ran a request. Every
account is recorded the moment its session starts, before any request: who logs on to the PC is decided by its
Windows log-on, and this list shows you each account as soon as it appears, so you can override it. An account with
**(defaults)** after its name has no settings of its own: the Defaults apply to it.

Columns: Allowed, Kinds, Unsup. (unsupervised runs), Request / session h (longest request and longest session),
Own caps, Contact, First seen, Last seen, Sessions, Requests, Last use. *admin: every tool, the instrument's own
limits* under a name means the account is an admin.

- **New** marks an account first seen since you last pressed **Mark all reviewed** (admins never are). Press it once
  you have looked at the new ones.
- A **refused** account shows why its last session was refused (not allowed, the policy, another account's request).
- An account's own row overrides the Defaults either way: a tighter cap, more kinds, unsupervised runs, or
  *Allowed* off to stop one person. **Own row** starts that row as a copy of the Defaults.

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
  - Then *Save* (the button names the account).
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

The raw files are in `C:\ProgramData\ls6t\usage\` (one `<account>.jsonl` per account). Dates in the filters are
YYYY-MM-DD; the CSV is named after them (`ls6t_usage_<since>_<until>.csv`).

### For users

What to tell users so they can connect: the session's address (this PC and port 8643), the certificate's
fingerprint (users can check it against the line in their session window), whether the firewall rule *ls6t session*
is there (and the command that adds it), and where users get labt-client (section 1b).

The address users' computers reach this PC at is set here too (a host name or an IP, no `https://`, port or path).
Left empty, labt picks the PC's own name (shown as a hint). Set it when that name does not route from users'
computers (e.g. only the IP does). Saving it remakes the session's certificate so it lists the address: the
fingerprint shown changes once, and users already paired must accept the new one. Every session window's line, and
the links of `ls6t panel --web --network`, then use it.

*For users* also shows the certificate's end date. When it should be renewed (within 30 days of its end, or after
the PC's name or IP changed), it says so: **Save** renews it, and every user then pairs again (a new fingerprint).
Until you do, sessions go on serving the current certificate, so users keep their pairing: a user's session cannot
replace it (the facility folder's `tls\` is read-only for users) and no longer fails to start because of that
(labt 2026.12.19.5).

### Changes

The policy's history: every change, who made it and when.

---

## 4. Everyday tasks

| To... | Do this |
|---|---|
| Let a new person use the Raman | *Users* > type `DOMAIN\user` > *Add an account*: Allowed, kinds, longest request/session, caps > *Save*. Send them [USER_GUIDE.md](USER_GUIDE.md). |
| Lower the laser power for one person | *Edit* their row > their own cap for the laser power (%) > *Save*. |
| Stop someone using it | *Edit* their row > untick *Allowed* > *Save*. It applies to their next call at once. |
| Free the instrument from a session left open | *Session* > *End this session*. |
| Get usage for billing | *Usage* > set the dates > *Show* > *Download CSV*. |
| Add another admin | *Admins* > add `DOMAIN\user` on its own line > *Save admins*. |
| Install offline Raman spectral libraries for all users | **Copy** (do not move) ScienceScripts `.h5` files (e.g. `rruff_raman_library.h5`, `rod_raman_library.h5`, `openspecy_raman.h5`) into `C:\ProgramData\ls6t\libraries` as Administrator. Check with `ls6t libraries`. |

**Note on Windows permissions for `C:\ProgramData\ls6t\libraries`:** moving a `.h5` file from a private folder
(`Downloads`, `Desktop`) on the same drive preserves its original NTFS permissions so other users cannot read it.
Always **copy** files into `C:\ProgramData\ls6t\libraries`, or run `icacls "C:\ProgramData\ls6t\libraries\<file>.h5" /reset`
(or `ls6t admin init`) as Administrator to restore inherited read access (`BUILTIN\Users:(I)(RX)`). Users can also
keep personal libraries in `%USERPROFILE%\ls6t\libraries` (or point `LS6T_LIBRARIES` at custom paths).

Policy changes apply immediately: nothing needs restarting.

---

## 5. When something goes wrong

| What you see | What it means / what to do |
|---|---|
| `ls6t admin`: "this PC has no facility folder yet" | Run `ls6t admin init` as Administrator (section 1). |
| `ls6t admin`: "ask the instrument's admin" | Your account is not an admin, or the console is not run as Administrator. |
| `admin init` copied nothing | Your own `C:\Users\<you>\ls6t` folder was missing or renamed: put it back and run `init` again. |
| A user's request fails writing the lock or learned data ("Access is denied") | The facility folder's permissions: run `ls6t admin init` again as Administrator (or the installer), or see `install.log`'s *permissions* lines. |
| A session won't start: "your own session on the Raman is still open" | Your session is open in another window: use it, or *End session* there (or on the admin page). |
| A user changed the policy | They cannot through ls6t; check `icacls C:\ProgramData\ls6t\policy.json` (`BUILTIN\Users:(R)`): run the installer again to set it. |
| An SSH entry: "'ls6t-mcp' is not recognized" | Restart the PC's *OpenSSH SSH Server* service once (it reads the new PATH), or use the full path (section 1b). |
| A user's session won't start: "port 8643 is in use by the ls6t network panel" | Close the network panel and remove its Startup shortcut (section 1, step 5). |
| A user's chat: "no ls6t session runs on this PC" | The network panel is running instead of a session: as above. |
| The session window's fingerprint changed after an update | It should not (section 1, *After updating*): tell users before they pair; their client refuses the new certificate until they accept it. |
| *For users* says the certificate should be renewed | It ends within 30 days, or the PC's name or IP changed. Sessions keep serving it meanwhile. Pick a time, press **Save** under *For users*, and tell users to pair again (a new fingerprint). |
| A user's chat: "cannot reach the Raman PC ... on campus or VPN?" | The firewall rule (section 1, step 4), or the user is off the campus network. |
| A user is refused "not allowed" or "kind ... is not allowed" | Check their row under *Users* (an account with **(defaults)** has no row of its own). |
| The installer warns it could not end a running bridge | LabSpec is closed or stuck in a question: close LabSpec's dialogs or reboot, then install again. |

Logs worth knowing: the policy history under *Changes*; usage in `C:\ProgramData\ls6t\usage\`; each request's
`runner.log` in the user's own `ls6t_runs` folder.
