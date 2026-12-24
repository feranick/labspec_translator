# Installing labspec-translator (ls6t) on Windows 11

How to install ls6t on the instrument PC: the Windows 11 computer that runs HORIBA LabSpec 6, next to the
Claude desktop app. What ls6t is and how it is used: [README.md](README.md). The first measurements with the
instrument's maintainer: [TESTING.md](TESTING.md).

**Contents:** [The installer](#the-installer-recommended) · [1. Python and Git](#1-python-and-git) · [2. Folders](#2-choose-the-folders-and-keep-them-out-of-onedrive) · [3. The code](#3-get-the-code) · [4. The package](#4-a-virtual-environment-and-the-package) · [5. Check](#5-check-the-install-no-instrument-needed) · [6. LabSpec scripts](#6-install-the-labspec-scripts) · [7. Machine profile](#7-the-machine-profile) · [8. Claude app](#8-connect-the-claude-desktop-app) · [9. Check with the instrument](#9-check-with-the-instrument) · [Updating](#updating) · [Offline install](#offline-install) · [Troubleshooting](#troubleshooting-windows)

Everything is installed on the **instrument PC**: the Windows 11 computer that runs LabSpec 6. The Claude desktop app
runs there too. The steps below use **PowerShell** (Start, type *PowerShell*, open *Windows PowerShell* or
*Terminal*). Use your normal Windows account, the **same account that runs LabSpec**, so both programs can read and
write the bridge folder. Administrator rights are needed only for installing Python and Git, if they are missing.

## The installer (recommended)

`ls6t-setup-<version>.exe` installs ls6t **for every Windows account on the PC** (from 2026.12.03.10; the user-mode
brief, step 4): an administrator runs it once. It needs no network: it carries its own Python with every package.
Use it unless you develop ls6t itself. Each person then starts a *session* at the PC and pairs their own chat with it
([USER_GUIDE.md](USER_GUIDE.md)); the admin page says who may do what ([ADMIN_GUIDE.md](ADMIN_GUIDE.md)).

1. **Get it**: from the repository's *Releases* page (it is built for every version, see
   [Building the installer](#building-the-installer)), or build it yourself. Copy it to the instrument PC.
2. **Run it as an administrator** (Windows asks for an administrator's approval). Use the account that runs LabSpec
   and maintains the instrument: its own ls6t data (`%USERPROFILE%\ls6t`) are copied into the shared folder, and its
   LLM apps are connected. The setup ends ls6t's processes itself, every account's: a session is asked to end (as
   the admin page ends it, recorded in the usage log), a measurement in progress is stopped (as `ls6t cancel` does),
   then every process of the installation's Python. Nothing else is touched. A **per-user ls6t from an older version**
   (`%LOCALAPPDATA%\Programs\ls6t`) is removed first with its own uninstaller; its data are kept. When the setup
   connects the Claude app for the first time, quit Claude first (right-click its icon in the taskbar's notification
   area, *Quit*). LabSpec can stay open.
3. **Choose the components.** The installer is not code-signed, so Windows SmartScreen may say *"Windows protected
   your PC"*: *More info > Run anyway*.

   | Component | Default | What it does |
   |---|---|---|
   | ls6t | always | The commands, the session server, the MCP server, a private Python, the guides in `C:\Program Files\ls6t`; the facility folder `C:\ProgramData\ls6t` (`ls6t admin init`: the profile, learned data, the LabSpec scripts, the policy, the usage log) with its permissions |
   | Connect ls6t to the LLM apps found | the apps found are ticked | For **your** account: adds the `ls6t` MCP server to the Claude desktop app, Claude Code, the ChatGPT desktop app / Codex, Gemini CLI, Cursor, GitHub Copilot, Windsurf, LM Studio and LM Studio Bionic (see [step 8](#8-connect-an-llm-app); files backed up first). Users connect from their own computers instead |
   | Add ls6t to PATH | on | For every account (and SSH logins): `ls6t`, `ls6t-mcp`, `ls6t-typelib` in any new PowerShell window |
   | Start menu for every account | on | *ls6t session*, *ls6t panel*, *ls6t status panel*, *ls6t view* (the newest spectrum, live), *ls6t PowerShell*, *LabSpec scripts (ls6t)*, *ls6t guides*, *Prompts to try*; for Administrators only: *ls6t admin* (opens elevated), *Uninstall ls6t* |
   | Session on every account's desktop | on | *ls6t session* on the common desktop (Public Desktop): every account that logs on to the PC sees it; the uninstaller removes it |
   | Allow sessions through the Windows firewall | on | The inbound rule *ls6t session*: TCP 8643 on every network (domain, private and public), for this setup's Python only (`pythonw.exe`, `python.exe`); its earlier rules, such as Windows' block left by a Cancel, are deleted first |
   | Also the simulator | off | Also adds `ls6t-sim`, the same tools on the built-in simulator, to those apps |

   Then a page **Admins**: your account is one; add others (`DOMAIN\user`, `;`-separated) who should have every tool,
   for example over SSH from their own computers. Everyone else is a user, allowed what the admin page says. Admins
   already in the policy are kept.

   It checks that everything loads and precompiles the packages (a minute or two). Its last page offers to open the
   LabSpec scripts folder, this guide, and **prompts to try** ([PROMPTS.md](PROMPTS.md)).
4. **Then** start `ls6t_bridge.vbs` in LabSpec from `C:\ProgramData\ls6t\vbs` (every account uses the same one;
   step [6](#6-install-the-labspec-scripts), from *"In LabSpec 6"*). An update ends a running bridge cleanly first
   (`deploy_log.jsonl` records it): start it again. LabSpec need not be restarted for an update. When it starts, it
   reads the instrument's inventory and ls6t builds the machine profile from it by itself (cautious until reviewed:
   step [7](#7-the-machine-profile)). Open the admin page (*Start > ls6t > ls6t admin*) to allow accounts and set the
   limits: until then only the admins can use the Raman.

| Where | What | Who can write |
|---|---|---|
| `C:\Program Files\ls6t` | the program: `python\`, `bin\` (launchers), `docs\` (these guides, also as HTML), `examples\`, `install.log` | Administrators |
| `C:\ProgramData\ls6t` | the instrument's data, shared by every account: profile, bridge folder, LabSpec scripts (`vbs\`), learned corrections and references, the instrument lock, the session, the certificate (`panel\tls`) | every account (Users: modify) |
| `C:\ProgramData\ls6t\policy.json`, `policy_log.jsonl`, `facility.json` | the policy (written only by the admin page) | Administrators; users read |
| `C:\ProgramData\ls6t\libraries\` | offline ScienceScripts `.h5` Raman spectral libraries (`rruff_raman_library.h5`, `rod_raman_library.h5`, `openspecy_raman.h5`) | Administrators; users read (kept on upgrade and uninstall) |
| `C:\ProgramData\ls6t\usage\` | one `<account>.jsonl` per account | each account its own file; Administrators read all |
| `%USERPROFILE%\ls6t_runs` | each account's results | that account |

**Updating:** run the new setup over the old one, as an administrator. It ends a running session (recorded), stops a
measurement in progress (as `ls6t cancel` does: up to about 30 s), ends every ls6t process of the installation's
Python (any account's), replaces the program and rewrites the LabSpec scripts; the facility folder and the results
stay. Then start the new `ls6t_bridge.vbs` in LabSpec, and reopen the LLM apps so they start the new version.

**Uninstalling:** *Settings > Apps > Installed apps > labspec-translator (ls6t) > Uninstall*, or *Start > ls6t >
Uninstall ls6t* (Administrators). It removes the program, the Start menu, the firewall rule, the PATH entries and your
account's `ls6t` entries in the LLM apps; the facility folder (including `C:\ProgramData\ls6t\libraries`) and every
account's results stay.

### Installing offline Raman spectral libraries (optional)

Place ScienceScripts `.h5` Raman libraries (`rruff_raman_library.h5` / `rruff_library.h5`, `rod_raman_library.h5`,
`openspecy_raman.h5`) in:

- **`C:\ProgramData\ls6t\libraries`** (all users on this PC; Administrators write, every account reads). **Copy**
  `.h5` files into this folder rather than moving them from `Downloads` or `Desktop` — moving on NTFS preserves the
  original private permissions and causes `PermissionError` for other users. If a file was moved, reset its
  permissions as Administrator: `icacls "C:\ProgramData\ls6t\libraries\<file>.h5" /reset`.
- **`%USERPROFILE%\ls6t\libraries`** (personal libraries for your account only).
- Or set **`LS6T_LIBRARIES`** (`;`-separated `.h5` files or folders) to override the search paths.

Check installed libraries anytime with `ls6t libraries` (or ask the chat *"Which Raman spectral libraries are installed?"*).

**Silent install** (for IT): `ls6t-setup-<version>.exe /S` (from an elevated prompt) installs with the defaults (the
apps found are connected for that account); `/CLAUDE /CODEX /GEMINI /CURSOR /CLAUDECODE /COPILOT /WINDSURF /LMSTUDIO`
choose the apps instead, `/NOAPPS` none, `/SIM` adds the simulator entries, `/ADMINS=DOMAIN\a;DOMAIN\b` more admins;
`/D=C:\path\ls6t` (last on the line) changes the folder.

### Building the installer

`installer/build_installer.py` stages python.org's embeddable Python 3.14 for 64-bit Windows, installs the package
and its dependencies into it as Windows wheels, adds the launchers and the guides, and runs NSIS on
`installer/ls6t.nsi`. It runs on macOS, Windows or Linux, with network access:

```bash
brew install makensis                    # macOS  (Windows: winget install NSIS.NSIS;  Linux: apt install nsis)
python3 installer/build_installer.py     # -> dist/ls6t-setup-<version>.exe and its .sha256
```

`--no-nsis` stages the files only (`build/installer/stage`); `--python 3.14.11` chooses the embeddable Python (installers before 2026.12.09.1 had 3.12.10);
`--sign "signtool sign /a /fd sha256 {file}"` signs the result if you have a code-signing certificate.

On GitHub, `.github/workflows/installer.yml` does this for every version tag on a clean Windows machine. It also
installs the result silently (per machine) and checks the facility folder's permissions, the Start menu, the firewall
rule and the PATH; starts a session on the simulator, pairs the client with its line over HTTPS and runs one spectrum
through it (`tools/ci_session_check.py`); runs three benchmarks; installs again over running processes and a running
session (each ended, the session's end in the usage log); checks the permissions as a second, plain account; then
uninstalls it, and attaches the setup to the tag's release. *Actions > installer > Run workflow* builds one by hand.

## From source (developers)

The steps below install ls6t from its source code instead, in a virtual environment you manage yourself.

## 1. Python and Git

ls6t needs Python 3.14 or newer (the installer's) and Git.

With **winget** (built into Windows 11):

```powershell
winget install -e --id Python.Python.3.14
winget install -e --id Git.Git
```

Or install them from [python.org](https://www.python.org/downloads/windows/) and [git-scm.com](https://git-scm.com/download/win).
In the Python installer, tick **"Add python.exe to PATH"** and keep the **py launcher**.

Close and reopen PowerShell, then check:

```powershell
py -3.14 --version     # Python 3.14.x
git --version
```

If `py` is not found, the launcher was not installed: run the Python installer again ("Modify") and select it.

## 2. Choose the folders (and keep them out of OneDrive)

Windows 11 often syncs **Documents** and **Desktop** to OneDrive. The bridge exchanges many small files every second,
and a sync client renaming or locking them breaks the exchange. Keep everything in folders OneDrive does not sync:

| What | Default | Notes |
|---|---|---|
| The code | `C:\Users\<you>\Software\labspec_translator` | anywhere outside OneDrive; short paths are easiest |
| ls6t's home: profile, bridge folder, LabSpec scripts, discovery dumps | `C:\Users\<you>\ls6t` (`LS6T_HOME`) | your user folder itself is not synced by OneDrive |
| Results (one folder per request) | `C:\Users\<you>\ls6t_runs` (`LS6T_OUT`) | can grow large with maps |

To check what OneDrive syncs: OneDrive icon in the taskbar, Settings, *Sync and back up*, *Manage back up*.

## 3. Get the code

```powershell
mkdir $HOME\Software -Force
cd $HOME\Software
git clone https://github.com/feranick/labspec_translator.git
cd labspec_translator
```

(Without network access, copy the folder from another computer instead; see [Offline install](#offline-install).)

## 4. A virtual environment and the package

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python installer/labt.py install         # labt (the facility layer), the pinned version, from its tag on GitHub
pip install -e ".[mcp,render,test,windows]"
```

labt (`lab_translator`) is not on PyPI: `installer/labt.py install` reads the version `pyproject.toml` pins and installs
it from its tag on GitHub (`python installer/labt.py tag` prints the tag). Moving the pin: change it in `pyproject.toml`
and the `@<tag>` of the `labt-client` job in `.github/workflows/installer.yml` together (a test checks they match),
then run `installer/labt.py install` again.

- **`Activate.ps1` cannot be loaded because running scripts is disabled**: allow local scripts for your account once,
  then activate again:

  ```powershell
  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
  ```

  Or skip activation and call the programs by their full path, e.g. `.\.venv\Scripts\ls6t.exe status`.
- The extras: `mcp` (the server for the Claude app), `render` (PNG plots, matplotlib), `test` (pytest),
  `windows` (comtypes, for `ls6t-typelib`).
- `-e` (editable) means a `git pull` updates the installed code; reinstall only when dependencies change.

The install puts three programs in `.venv\Scripts`: `ls6t.exe` (the command line), `ls6t-mcp.exe` (the MCP
server) and `ls6t-typelib.exe` (lists every command of LabSpec's ActiveX, see step 6).

## 5. Check the install (no instrument needed)

```powershell
ls6t status            # versions, settings, "bridge": {"running": false} (normal for now)
ls6t bench             # the benchmarks on the built-in simulator: "failed": []
pytest -q              # optional: the test suite (about 30 s)
```

`ls6t bench` never touches the instrument. It runs on the simulator, which answers the same commands as LabSpec.

## 6. Install the LabSpec scripts

```powershell
ls6t bridge install
```

This writes three scripts, configured with this PC's folders, to `C:\Users\<you>\ls6t\vbs\`:

| Script | When |
|---|---|
| `ls6t_discover.vbs` | Once, and again after the hardware changes: lists the instrument for the profile. It does not use the laser and moves nothing. |
| `ls6t_bridge.vbs` | Whenever ls6t should drive the instrument. It runs until stopped. |
| `ls6t_script_motor.vbs` | Optional, only for the maintainer's test T1.4 (TESTING.md): a virtual script-controlled motor that drives nothing and logs how LabSpec calls it. Not needed for normal use. |

It also creates the bridge folder `C:\Users\<you>\ls6t\bridge\` (with `inbox` and `outbox`).

In **LabSpec 6**: *Processing > Scripts*. Add the discovery and bridge scripts (the manual's script manager allows adding, configuring and
starting scripts). Run the scripts again after every `ls6t bridge install`, for example after an update.

**Several Windows accounts on the instrument PC.** LabSpec's script list is the same for every account. Add the bridge from **your own** folder (`C:\Users\<you>\ls6t\vbs\ls6t_bridge.vbs`), not from the entry another account added. From 2026.11.23.9 the script uses the folders of the account that runs it whichever copy is started, and says so in LabSpec's status bar when that copy's version differs from your ls6t; `ls6t status` names another account's bridge when it is the one running.

**What does this LabSpec offer?** `ls6t-typelib` reads LabSpec's ActiveX type library (`NFActiveX.ocx`). It lists
every command and property of the installed version, and marks:

- `NEW`: commands not in the 2018 automation manual;
- commands whose names look useful (alignment, calibration, lamp, progress...).

It only reads the file: nothing starts or moves.

- `ls6t-typelib --format markdown --out labspec_commands.md` writes the list to a file.
- `--path` reads another file (a `.tlb`, or LabSpec's `.exe`).
- It also runs on its own: `python typelib.py`, and on any system: copy `NFActiveX.ocx` to a Mac or Linux PC and
  run `ls6t-typelib --path NFActiveX.ocx` there (it reads the file itself; no Windows needed).

## 7. The machine profile

The profile says what the instrument has: lasers, gratings, filters, objectives and stage axes. It also holds the
limits a person sets.

**Automatic at first.** Each time `ls6t_bridge.vbs` starts in LabSpec, it records the instrument's inventory
(motors and their positions, the detector; nothing moves, no laser) in `%USERPROFILE%\ls6t\discovery_latest.txt`.
While no person has reviewed a profile, ls6t builds `profile.json` from it automatically and keeps it in step with
later inventories. An automatic profile is enough to set up the instrument (laser line, grating, filter, objective,
cameras) and move the stage, but **the laser does not fire** with it: no studies that acquire, no `laser_on`, no
snapshots with the laser. Every laser is also capped at a 10 % filter and the laser shutter is not used.

`ls6t status` and `study_format` say when the profile is automatic. Once a person runs `ls6t profile import` or
`ls6t profile set`, the profile is theirs: it is never replaced again, and `ls6t status` reports any difference
with a newer inventory (a new objective, say). The laser fires once the profile is **reviewed** (steps below), with
every laser's `nm`, `max_filter_pct` and `power_mw` filled in. `ls6t status` shows `profile.reviewed`. Facts LabSpec reports that only restrict ls6t (the spectrometer's range per grating, SpMin / SpMax) reach a person's profile from the bridge's inventory at each start, reviewed or not (`facts_from_inventory` in `ls6t profile show`).

**Reviewing it** (TESTING.md T1.2), with the maintainer:

1. The instrument's list is already there: the bridge's inventory, `%USERPROFILE%\ls6t\discovery_latest.txt`,
   written each time `ls6t_bridge.vbs` starts. (`ls6t_discover.vbs` adds a few self-tests of the bridge's design;
   it is not needed for the profile. If LabSpec crashes during it, do not repeat it: see *Troubleshooting*.)
2. Make a proposal from it:

   ```powershell
   ls6t profile propose
   ```

   It writes `%USERPROFILE%\ls6t\profile.proposed.json` (keeping the current limits) and lists what was found and
   what to fill in. The profile in use does not change.
3. Edit the proposal: `notepad $HOME\ls6t\profile.proposed.json`. In particular:
   - `lasers.<nm>.max_filter_pct`: the highest filter transmission allowed per laser, and `power_mw`, the power at
     the sample at 100 % (measured with a power meter; recorded with results). Both are required.
   - `filters`: every label's transmission in %. Labels that could not be parsed are listed by the import.
   - `limits`: `max_xy_um`, how far a study may move from where the operator left the stage; `max_dz_um`, how far
     from the operator's focus; `max_exposure_s`, `max_accumulations`, `max_points`, `max_minutes`;
     `sensitive_max_filter_pct` for samples marked sensitive.
   - `stage.x_um` / `stage.y_um`: absolute stage limits `[min, max]`, if wanted.
   - `detector.max_temp_c`: warmer than this, results are unreliable (the CCD is not cooled down).
   - `motors.laser_shutter`: the laser shutter's motor name, needed only for video snapshots with the laser on.
     The import proposes one if it finds a shutter motor; confirm it with the maintainer on the spectrum (the beam
     is often not visible on the camera), in two steps (TESTING T1.2): LabSpec's real-time display on Si, then the
     status bar's Laser On / Off, the Si line must come and go; then, with the motor set and the bridge restarted,
     `ls6t instrument shutter-verify` on Si for each laser (ls6t refuses to use the shutter until it passes). If it fails, set
     `motors.laser_shutter` back to `null`: ls6t cannot block the laser there. Between the two, `ls6t instrument
     shutter-test` shows which move of the motor blocks the beam (profile `shutter.by`). (On the XploRA the second step failed
     on 2026-11-23: keep it null until the bridge's shutter fix.)
   - `video.laser_offset_um`: where the beam really is relative to LabSpec's laser position. It is measured with a
     snapshot with the laser on (TESTING T5b).
   - `alignment`: the alignment baselines and settings per laser are recorded later, with
     `ls6t alignment record` (see [README: Alignment and guided adjustments](README.md#alignment-and-guided-adjustments)).
     `min_ratio`, `max_fwhm_ratio` and `max_age_h` set when a check fails or is stale.
   - `guide`: `max_s` and `max_exposure_s` limit guided adjustments; `ui` is `dialog` (LabSpec's panel) or
     `statusbar`.

   Only a person edits this file. Studies cannot change it, and the MCP tools can only *propose* a profile
   (`instrument(action="discover")` writes `profile.proposed.json`).
4. Import it, which checks it and marks the profile reviewed: `ls6t profile import
   "$HOME\ls6t\profile.proposed.json"`. A laser with `nm`, `max_filter_pct` or `power_mw` blank is refused. Later
   changes: `ls6t profile set KEY VALUE`, or the same propose / edit / import.
   In Windows PowerShell a JSON value loses its inner double quotes (`'{"a": 1}'` arrives as `{a: 1}`):
   ls6t puts them back and says so (`repaired`), or write `\"` for each `"`, or save the value in a file and
   give `@file.json`.

   Without any profile (no inventory, no import), ls6t refuses studies on the instrument: its built-in defaults are
   a generic XploRA for the simulator (other laser lines, an x50, no caps), not this instrument.

## 8. Connect an LLM app

ls6t's MCP server works with every app that starts local (stdio) MCP servers. On Windows:

| `ls6t connect` name | App | Its MCP file |
|---|---|---|
| `claude` | Claude desktop app | `claude_desktop_config.json` in the folder the app reads: Microsoft Store builds (current) `%LOCALAPPDATA%\Claude-Data\claude_<id>\`; older Store builds `%LOCALAPPDATA%\Packages\Claude_<id>\LocalCache\Roaming\Claude\`; the installer from claude.ai `%APPDATA%\Claude\` |
| `codex` | ChatGPT desktop app, Codex CLI and Codex IDE extension: they share one file | `%USERPROFILE%\.codex\config.toml` (or `%CODEX_HOME%`) |
| `gemini` | Gemini CLI | `%USERPROFILE%\.gemini\settings.json` |
| `cursor` | Cursor (its agent and chat, in every project) | `%USERPROFILE%\.cursor\mcp.json` (global; a project's own `.cursor\mcp.json` can add servers) |
| `claudecode` (or `claude-code`) | Claude Code (terminal, IDE extensions), every project | `%USERPROFILE%\.claude.json` (or `%CLAUDE_CONFIG_DIR%\.claude.json`), `mcpServers` at the top (user scope) |
| `copilot` | GitHub Copilot's agent in VS Code and Visual Studio, and Copilot CLI | `%USERPROFILE%\.copilot\mcp-config.json` (or `%COPILOT_HOME%`) |
| `windsurf` | Windsurf (Cascade) | `%USERPROFILE%\.codeium\windsurf\mcp_config.json` (also `windsurf-next\` when that build is installed) |
| `lmstudio` (or `lm-studio`) | LM Studio, with models running on this PC | `%USERPROFILE%\.lmstudio\mcp.json` |
| `bionic` (or `lm-studio-bionic`) | LM Studio Bionic, LM Studio's agent app (its own list, not LM Studio's `mcp.json`) | `%USERPROFILE%\.lmstudio\apps\bionic\.internal\ng-mcp.json` |

The Gemini app and ChatGPT on the web take only remote servers (an internet address). ls6t does not put the
instrument on the internet, so they cannot use it; use Gemini CLI or the ChatGPT desktop app on the instrument PC.

```powershell
ls6t connect                 # which apps are here, and which already run ls6t
ls6t connect check           # start each app's ls6t entry as the app would: its tools, or why it fails
ls6t connect auto            # add "ls6t" to every app found (or name them: ls6t connect codex gemini)
ls6t connect auto --sim      # also "ls6t-sim": the same tools on the simulator, to practise
ls6t connect codex --remove  # take this install's entries out again
ls6t connect claude --test   # test mode: the instrument tests of TESTING.md from the chat (--no-test: off)
```

Each file is backed up first (`<file>.ls6t-backup-<date>`); other servers and settings in an existing ls6t entry are
kept. Every entry gets the same `LS6T_HOME` and `LS6T_OUT`, so all apps share one instrument lock, one bridge and
one profile: two apps cannot drive the instrument at the same time. The entry runs the Python that ran `ls6t connect`
(`python.exe -m labspec_translator.mcp_server`).

**Quit the Claude app before** `ls6t connect claude` (or the installer): it rewrites its configuration file when it
quits, which would undo the change (right-click its icon in the taskbar's notification area, *Quit*). The running
app's `--user-data-dir` says which folder it reads; `ls6t connect` finds it (and the Store builds' newer
`Claude-Data` folder). A Store build's older `Packages\Claude_<id>\LocalCache\Roaming\Claude` copy is written too,
unless the app has left its own `.user-data-left.<id>` marker there: only then are ls6t's entries taken out of it
(the Store build read that copy on 2026-11-20). Then start the app again; the
ls6t tools appear in a new chat or session (Claude: the tools / connectors menu). Notes per app:

- **ChatGPT desktop app / Codex**: tool calls may wait up to an hour for the operator's answer in LabSpec, so the entry
  sets `tool_timeout_sec = 3600` (and `startup_timeout_sec = 60`). A report from 2026 says local servers' tools may
  not reach ordinary chats in the Windows desktop app; Codex tasks do get them.
- **Gemini CLI**: the entry keeps `trust: false`, so Gemini CLI asks before each tool call; `timeout` is one hour.
- **Cursor**: the entry is `"type": "stdio"` with the same command and settings; Cursor's file has no timeout
  setting, and ls6t's long calls report progress while they wait for the operator. Cursor lists the server under
  its MCP settings; enable it there if it shows as off. Not yet tried on the instrument PC.
- **Claude Code**: user scope, so every project sees ls6t. ls6t edits `.claude.json` itself (backed up first) rather
  than through `claude mcp add --scope user`, which some versions wrote under one project. Claude Code rewrites
  this file while it runs: end its sessions first (the installer warns only when it finds one running). Its tool timeout is Claude Code's `MCP_TOOL_TIMEOUT` (one
  setting for every server); ls6t's long calls report progress meanwhile.
- **GitHub Copilot**: Copilot's own user file (`"type": "stdio"`, `"tools": ["*"]`), the one Microsoft recommends for
  new servers; the Copilot agent in VS Code and Visual Studio and Copilot CLI read it. A tool list you narrowed
  there is kept. VS Code's older profile `mcp.json` (the `servers` format) is not touched.
- **Windsurf**: open Cascade's MCP panel and refresh (or restart Windsurf) after connecting.
- **LM Studio**: the model runs on this PC, so no measurement data leaves it. Choose a model that supports tool
  use and a long context (ls6t's instructions and study format are long): small models refuse or confuse requests
  more often. ls6t's limits and confirmations hold whatever the model. Not yet tried on the instrument PC (none
  of the four above has been).
- **Small local models** (LM Studio, Bionic; a few billion parameters): they often cannot build the nested
  `studies` object. ls6t gives them flat tools, `measure_spectrum` and `calibrate_si` (scalar arguments with
  defaults; they wait for the result), and a smaller tool set without `instrument set`, `laser_on` or `snapshot`:
  `ls6t connect bionic --tools measure` (or `lmstudio`; `--tools full` puts everything back). Calls ls6t refused
  (invalid studies, wrong arguments) are listed by `ls6t jobs` (`rejected_calls`). With a laser that holds its
  shutter open (`lasers.<k>.hold_shutter`, the 637.75 nm laser here), each request waits about 40 s after opening
  it for the laser to settle (`hold_open_s`): a one-spectrum `measure_spectrum` then takes about 45 s plus the
  acquisition, and the operator's go-ahead in LabSpec comes before that.
- **LM Studio Bionic**: a separate app that keeps its own MCP list (Settings > MCP), so the LM Studio entry does not
  reach it (2026-11-24). Start Bionic once (it makes its folder), quit it, then connect (`ls6t connect bionic`, or
  the installer's *LM Studio Bionic* box); start it again and check that `ls6t` is switched on under Settings > MCP.
  If you added ls6t there by hand, `ls6t connect bionic` takes that entry over (its paths typed with doubled
  backslashes are made single). Bionic was found in `C:\Program Files\Bionic` on the instrument PC.
  The ls6t **skill** (how to turn a request into studies, with the instrument's defaults and recipes) is installed with
  it: `%USERPROFILE%\.lmstudio\skills\ls6t\SKILL.md`, the folder Bionic uses for skills added in Settings > Skills.
  Restart Bionic and check that `ls6t` is listed and switched on there; type `@` in the chat to call it explicitly.

**Apps that can also run commands on the PC.** The ChatGPT desktop app / Codex, Gemini CLI, Cursor, Claude Code,
GitHub Copilot's agent and Windsurf (and Claude with a terminal extension) can run shell commands. An LLM that cannot find what it wants in ls6t's tools may then try to
drive LabSpec directly, with scripts, its ActiveX control or the bridge's files. That bypasses the operator's
confirmations and ls6t's limits, and can freeze LabSpec: a modal dialog stops LabSpec's scripts, the bridge with
them. ls6t's instructions forbid it, but on the instrument PC also make the app ask before every command:

- Codex / ChatGPT desktop: in `%USERPROFILE%\.codex\config.toml`, `approval_policy = "on-request"` and
  `sandbox_mode = "read-only"` (or choose the read-only, ask-first mode in the app's settings);
- Gemini CLI: in `%USERPROFILE%\.gemini\settings.json`, `"tools": {"exclude": ["run_shell_command"]}` (no shell), or
  at least `"tools": {"confirmationRequired": ["run_shell_command"]}`; never start it with `--yolo`;
- Cursor: keep its agent asking before every terminal command and tool call (do not turn on auto-run);
- Claude Code: keep the default permission mode (it asks before each command); never start it with
  `--dangerously-skip-permissions`, and do not add `Bash` rules to its allow list on this PC;
- GitHub Copilot (VS Code / Visual Studio / CLI): keep terminal commands on manual approval (no auto-approve);
- Windsurf: keep Cascade's terminal commands on manual approval (no auto-execution);
- Claude desktop app: do not add terminal or computer-control extensions on the instrument PC, or approve each
  command.

Answer *No* to any command that touches LabSpec, `NFActiveX` or the `ls6t\bridge` folder. If the LLM says it cannot
do something with ls6t's tools, tell the ls6t maintainer: that is a missing tool, not a reason to go around it.

By hand (Claude, JSON; backslashes doubled). Prefer `ls6t connect`, which writes this PC's real paths: a
`<you>` left from the example below makes the app fail with `spawn ... ENOENT`, and `tools\ls6t_diagnose.ps1`
reports such placeholders and commands that do not exist.

```json
{
  "mcpServers": {
    "ls6t": {
      "command": "C:\\Users\\<you>\\Software\\labspec_translator\\.venv\\Scripts\\python.exe",
      "args": ["-m", "labspec_translator.mcp_server"],
      "env": {"LS6T_CONFIRM": "request"}
    }
  }
}
```

Gemini CLI takes the same `mcpServers` block in its `settings.json`. Codex (TOML):

```toml
[mcp_servers.ls6t]
command = 'C:\Users\<you>\Software\labspec_translator\.venv\Scripts\python.exe'
args = ["-m", "labspec_translator.mcp_server"]
startup_timeout_sec = 60
tool_timeout_sec = 3600

[mcp_servers.ls6t.env]
LS6T_CONFIRM = "request"
```

## 9. Check with the instrument

Start **`ls6t_bridge.vbs`** in LabSpec. A small window appears: *"ls6t (labspec-translator) is controlling the
instrument. Close this window to STOP"*. LabSpec's status bar shows *"ls6t bridge … running"*. Then:

```powershell
ls6t status                 # "bridge": {"running": true, "heartbeat": {"state": "idle", "age_s": < 2}}
ls6t instrument status      # laser, grating, filter, objective, stage X/Y/Z, detector temperature, as in LabSpec
```

The first measurements follow [TESTING.md](TESTING.md), with the instrument's maintainer.

## Updating

```powershell
cd $HOME\Software\labspec_translator
git pull
.\.venv\Scripts\Activate.ps1
python installer/labt.py install                 # when the pinned labt changed (pyproject.toml)
pip install -e ".[mcp,render,test,windows]"     # only needed when dependencies changed; harmless otherwise
ls6t bridge install                      # the scripts must match the package's bridge protocol
ls6t bench
```

Then end the bridge (`ls6t instrument end-bridge`), start the new `ls6t_bridge.vbs` in LabSpec, and restart
the Claude app. A bridge of another protocol version is refused with a message saying to reinstall it.

**Restart the MCP server too.** The app (Claude, LM Studio, LM Studio Bionic) starts `ls6t`'s MCP server as its
own process when it starts, and keeps it running: refreshing the tool list in the app asks that old process,
which still has the old tools (2026-11-25: after updating to .21, `calibrate_si` still showed only laser_nm,
grating and repeats, without `center_cm1`). Quit the app completely (on Windows also from the tray) and start it
again, or switch the ls6t server off and on in the app's MCP settings. A remote client that reaches ls6t through
`ls6t connect` needs the same: restart the program that runs the server. `instrument status` (or `ls6t --version`
from that client's session) shows the version it is talking to.

## Offline install

Instrument PCs are often kept off the network. On a connected Windows computer with the same Python version:

```powershell
git clone https://github.com/feranick/labspec_translator.git
cd labspec_translator
py -3.14 -m pip download -d wheels ".[mcp,render,test,windows]"
```

Copy the whole folder, `wheels` included, to the instrument PC. Then, in step 4, install with:

```powershell
pip install --no-index --find-links wheels -e ".[mcp,render,test,windows]"
```

(The Claude app itself needs network access to reach Claude.)

## Troubleshooting (Windows)

| Symptom | Cause and fix |
|---|---|
| `camera_on` answers but the live view stays on the other camera; `camera_off` never returns; the bridge stops when the video is started or stopped in LabSpec | Seen on 2026-11-20 with earlier versions. LabSpec switches cameras only when the video starts, a script must stop the video HORIBA's way (STOP, then wait on its status, then no video query until it starts again: ls6t does this from .27, on by default from .29), and LabSpec's video buttons end a running script. `camera_off` works. Switching cameras is off unless `video.switch_camera` is true (TESTING T3.14): then ls6t stops the video, selects the camera, waits, starts it and checks it. Otherwise, to change camera: `ls6t instrument end-bridge`, then in LabSpec stop the video, choose the camera, start the video, then start `ls6t_bridge.vbs`. |
| ls6t says the bridge is stuck inside LabSpec (busy in a command, no dialog) | Nothing in LabSpec frees it: not the ls6t window's Cancel (LabSpec froze after it on 2026-11-20). Wait a minute; then save what you can, close LabSpec (Task Manager if it does not respond), start it again, then `ls6t_bridge.vbs`. Tell the ls6t maintainer the command named. |
| LabSpec shows *About NFActiveX Control* during discovery, then crashes | Seen with 2026.11.20.21's discovery (its write probe of a scratch spectrum is the suspect; removed in .22). Why the About box opened is not known: ls6t never calls `AboutBox`. If it opens again on .22 or later, even without a crash, note what ran (`discovery_progress.txt`, `ls6t jobs`) and tell the ls6t maintainer. Do not repeat discovery on that account: the bridge's inventory (`discovery_latest.txt`) already gives the profile. From .22 each step is logged in `%USERPROFILE%\ls6t\discovery_progress.txt` (send it to the ls6t maintainer), and a step that stopped LabSpec is skipped by later runs (`discovery_skip.txt`; delete it to try again). |
| The LLM app does not show ls6t's tools | Copy `tools\ls6t_diagnose.ps1` to the PC and run `powershell -ExecutionPolicy Bypass -File .\ls6t_diagnose.ps1` as the user who runs the app. It changes nothing and writes `ls6t_diagnose.txt` on the Desktop: which configuration file Claude reads, whether the ls6t entry is there and valid, whether the server starts and answers, and Claude's MCP logs. With ls6t 2026.11.20.8 or later, `ls6t connect check` does the main checks too. If the report shows the Claude file Claude reads (`READS:`) without an `ls6t` entry: `tools\ls6t_fix_claude.ps1` (same way) waits for Claude to be closed and adds it there. |
| `ls6t : The term 'ls6t' is not recognized` | The venv is not active: `.\.venv\Scripts\Activate.ps1`, or use the full path `.\.venv\Scripts\ls6t.exe`. |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` (once). |
| `ls6t status` shows the bridge not running while it runs in LabSpec | The two use different folders: the script's `LS6T_BRIDGE_DIR` line must match `ls6t status` → `settings.LS6T_BRIDGE_DIR`. Run `ls6t bridge install` with the same settings the server uses, then restart the script. LabSpec running under another Windows account also causes it. |
| Errors about access to files in `ls6t\bridge` | Defender's *Controlled folder access* (ransomware protection) or another antivirus. Allow `python.exe` from the venv and LabSpec, or exclude `C:\Users\<you>\ls6t`. Scanning every small file also slows the bridge. |
| SmartScreen or Defender warns about `ls6t.exe` / `ls6t-mcp.exe` | These are pip's standard launchers for the Python package; allow them, or start the server as `python.exe -m labspec_translator.mcp_server` in the Claude config. |
| A request shows `interrupted` after the Claude app was closed | The request's runner is a separate process. Windows may end it with the app if the app does not allow processes to break away from its job. Keep the app open during long runs, or start long runs from PowerShell (`ls6t run studies.json`). Measured spectra stay in the request folder. |
| Long runs stop when the PC sleeps | Settings > System > Power: never sleep while plugged in, at least during measurements. |
| Paths longer than 260 characters | Unlikely with the default folders. If needed: enable *Win32 long paths* (Group Policy, or `LongPathsEnabled` in the registry). |
| Numbers with a comma as decimal separator in LabSpec | Handled: the bridge converts every number to '.' itself, whatever the Windows locale. |
| A folder name containing `"` | Not supported in the LabSpec scripts' folder constants: choose another folder. |

## The status window (`ls6t ui`)

`ls6t ui` opens a window with the Raman's state (the bridge, who holds the instrument, the set-up, the latest
spectrum) and, from 2026.12.03.17, the request's question with **No, do not run** / **Yes, go ahead** and **STOP**,
as the browser panel and the session window have. STOP acts at once (as `ls6t cancel`). While the window is open, a
request asks its go-ahead in LabSpec's non-blocking window (which then has No only), and the window's Yes or No
answers it; a question asked before the window was opened is answered in LabSpec's own dialog. Long values wrap in
their box. It needs tkinter. The installer's Python is python.org's embeddable build, and installers from 2026.12.01.3
add Tcl/Tk to it (2026.12.01.4 and later also check, while building, that the installed Python imports tkinter and opens a Tk window). `ls6t ui --check` runs the same check on the instrument PC. With an older install, or a build made with `--no-tkinter`, either update ls6t, or install Python 3.14
from python.org (tkinter included), `py -3.14 -m pip install labspec-translator`, and run `py -3.14 -m
labspec_translator.cli ui`. On Linux: `apt install python3-tk`.

## The browser panel (`ls6t panel --web`)

On the instrument PC: *Start > ls6t > ls6t browser panel* (or `ls6t panel --web`). A console window (minimized) keeps
a small server running on 127.0.0.1 only and opens the page in the browser; its address includes a random key, new
at each start. The page shows the instrument and the current request live, has STOP (as `ls6t cancel`), and shows the
operator's question when a request waits for one. The installer's unticked option *Start the browser panel when you
log in* (silent installs: `/WEBPANEL`) puts it in the Startup folder.

Answering the operator's questions from the panel is a person's choice: `ls6t profile set operator.panel_answers
true`. LabSpec then shows each question in a non-blocking window (closing it answers No) instead of its Yes/No
dialog, and the bridge takes the first answer: the panel's or LabSpec's. Install the new bridge (`ls6t bridge
install`, then start `ls6t_bridge.vbs` in LabSpec) for this.

From another computer (a Mac): install ls6t there too (`python3 -m pip install labspec-translator`, or the wheel), make
sure `ssh USER@PC ls6t --version` works (OpenSSH server on the PC, a key for the login, ls6t on the PC's PATH), then
`ls6t panel --web --ssh USER@PC`. The page is served on the Mac (127.0.0.1), fed by `ls6t panel-feed` on the PC over
that one SSH connection: nothing new listens on the PC. If the connection drops, the page says so and it reconnects
every few seconds.

## The browser panel on another computer, with a link from the chat (`ls6t panel --web --network`)

Without SSH or ls6t on the other computer: the PC serves the same page over HTTPS, and you open it with a one-time
link that Claude gives you. There is no login page.

1. **Start it on the PC**: *Start > ls6t > ls6t panel (network)* (or `ls6t panel --web --network`). It runs the local
   panel as before and, in the same console window, the panel for other computers on port 8643 (`--network-port N`
   for another; `--network-host NAME` for the name or IP in the links, by default the PC's LAN IP). The console prints
   the address and the certificate's SHA-256 fingerprint. The installer's unticked option *Start the browser panel,
   also for other computers, when you log in* (silent installs: `/NETPANEL`) puts it in the Startup folder; it
   includes the local panel, so the plain one is not started as well.
2. **Allow the port once** in the Windows firewall, in a console run as administrator (the panel prints this
   command when the rule is missing):

   ```
   netsh advfirewall firewall delete rule name=all dir=in program="C:\Program Files\ls6t\python\pythonw.exe" & netsh advfirewall firewall delete rule name=all dir=in program="C:\Program Files\ls6t\python\python.exe" & netsh advfirewall firewall delete rule name="ls6t session" & netsh advfirewall firewall add rule name="ls6t session" dir=in action=allow program="C:\Program Files\ls6t\python\pythonw.exe" protocol=TCP localport=8643 profile=any & netsh advfirewall firewall add rule name="ls6t session" dir=in action=allow program="C:\Program Files\ls6t\python\python.exe" protocol=TCP localport=8643 profile=any
   ```

   (the installer's own rule, which its *Allow sessions through the Windows firewall* section already adds; the panel
   prints the command for its own installation, or, for another port, a rule for that port alone)
3. **Ask Claude for panel access** ("open the ls6t panel on my Mac"). It calls `panel_access` and gives you a link
   `https://<PC>:8643/?code=XXXXXXXX` and the certificate's fingerprint. On the PC itself, `ls6t panel-code` prints
   the same. The link works once, within 5 minutes; after 5 wrong codes the code is void (ask again); a new code
   replaces the previous one. Claude never opens the link itself.
4. **Open the link on the Mac.** The browser keeps the panel open (a session cookie) until the panel restarts, or for
   12 hours; after that, ask for a new link. The code leaves the address bar at once.
5. **The first time**, the browser warns that the certificate is not trusted (ls6t made it itself). Look at the
   certificate (Safari: *Show Details > view the certificate*; Chrome: *Not secure > Certificate details*) and accept
   it only if its SHA-256 fingerprint is the one from the chat. Safari then remembers it for that address.

The certificate is a self-signed EC P-256 one for the PC's names (hostname, full name, LAN IPs), kept in
`%USERPROFILE%\ls6t\panel\tls`, valid 820 days; ls6t makes it again (a new fingerprint) when the PC's name or IP
changes or it nears its end. To use a certificate from IT instead, put its `cert.pem` and `key.pem` there; ls6t then
uses them as they are. (Not Let's Encrypt: it cannot prove the name of a lab PC without public DNS or an open port
80, and it renews every 90 days.)

What a request needs: an address naming this PC (its names or IPs: anything else gets 403, against DNS rebinding);
without the session cookie, `/` only says "Open the panel with the link from the chat" (401) and every other path is
401; STOP and answers also need the page's own header, so a form on another site cannot send them. Answering the
operator's question from there still needs `operator.panel_answers`. The installer's end-processes step ends this
panel with ls6t's other processes.

## The go-ahead from the chat (`operator.chat_answers`)

On by default, as on phnt, where it works well alongside the panel; a person turns it off with `ls6t profile set
operator.chat_answers false`. A request's questions (the first laser exposure, notices) are answerable in the chat: `study_status` shows `awaiting_confirmation` with the
question, its choices and a `question_id`; the LLM shows you the question word for word and passes on your own
answer with the tool `confirm`, never one of its own. LabSpec shows the question in a non-blocking window ("Answer in
the chat (Yes / No)"; closing it answers No: the Yes comes from the chat or the panel), and the panel answers too when `operator.panel_answers` is on: the
first answer counts. Install the new bridge (`ls6t bridge install`, then start `ls6t_bridge.vbs` in LabSpec) so it
records `answered_in: the chat`.

## A shared facility PC: user mode, step 1 (policy and admin page)

The how-to guides: [ADMIN_GUIDE.md](ADMIN_GUIDE.md) for the admin, [USER_GUIDE.md](USER_GUIDE.md) for users. This section is the reference.

The user-mode brief (1 Dec 2026) is built in five steps; this is step 1. Steps 2-5 (the session server and pairing,
the client for users' computers, the per-machine installer, the acceptance tests U0-U7) follow.

1. **Make the facility folder**, in a console run as Administrator: `ls6t admin init`. It makes
   `C:\ProgramData\ls6t` with `facility.json` and `policy.json` (nobody allowed yet, your account in `admins`), and
   copies your account's profile, learned corrections, references and logs there (nothing is overwritten). From then
   on every Windows account on the PC uses that folder for the profile, the instrument lock, the bridge folder and
   the learned data; requests and spectra stay in each account's own `ls6t_runs`. Reinstall the bridge
   (`ls6t bridge install`) so LabSpec's script points at the shared bridge folder.
2. **Set the policy**: `ls6t admin` (as Administrator) opens the admin page: the limits for every account (never
   above the profile's), the defaults, each account (allowed, study kinds, unsupervised, longest request and session,
   its own lower caps, a contact), the admins, and the usage (filter, CSV for billing). Every change is checked,
   written atomically and logged. From your own computer: `ls6t admin --ssh USER@PC`.
3. **What a user gets**: validation applies the account's effective limits (the lowest of the profile's, the
   policy's and its own: laser power is the highest filter), refuses kinds it may not run, requests longer than its
   longest request, and every request when the account is not allowed or the policy is missing or invalid. A request
   keeps the limits it was validated with while it runs. Users cannot change the profile. Each request adds a line to
   `usage\<account>.jsonl` (account, start, end, minutes, time spent acquiring, kinds, outcome).
4. **Who is admin**: accounts listed in the policy's `admins` (e.g. the SSH accounts of the people who run the PC),
   and any Administrator running elevated. Only an elevated Administrator writes the policy.

**Trying user mode with your own account.** An SSH login to the PC counts as elevated, so a session over SSH is
always admin. To try user mode from the Mac, add a second ls6t entry to the Claude app's config (e.g. `ls6t-user`, a
copy of the `ls6t` entry) whose remote command is `ls6t-mcp --access user` (or that sets `LS6T_ACCESS=user`): that
session is then a user whatever its rights, with the policy applied to it. It only lowers rights; it never raises
them.

Until the per-machine installer (step 4) sets the folder's permissions, other accounts cannot write the lock and the
learned data in `C:\ProgramData\ls6t`: try user mode with a second account only after step 4. The limits are
guardrails on what an LLM does through ls6t, not a security boundary: anyone with a Windows login can use LabSpec.

## A facility session: user mode (`ls6t session`, labt-client)

A person at the Raman starts a session for their Windows account; their chat then drives the Raman through it, with
the policy's limits, from their own computer, through **labt-client** (labt's facility client, shared with the SEM
and the microscope; ls6t's own client was removed in 2026.12.10.6). Users install it once per computer: the entry for
any instrument from labt's releases (<https://github.com/feranick/lab_translator/releases/latest>), or the Raman's own
entry from this project's releases (`labt-client-ls6t.mcpb`, `labt-client-ls6t-setup.exe`,
`install-labt-client-ls6t.sh`), built for each version tag by labt's reusable workflow (job `labt-client` of
`.github/workflows/installer.yml`) from `client_tools/ls6t.json`. How to install it, for every chat app:
<https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md>; USER_GUIDE.md, section 1, says which entry.
By hand: `python -m lab_translator.build_client --tool ls6t --tools client_tools/ls6t.json --title "Raman (HORIBA
XploRA Plus)" --out dist`. When a tool changes, make the list again: `python -m lab_translator.build_client tools
--instrument labspec_translator.labt_instrument:INSTRUMENT --out client_tools/ls6t.json` (a test says when).

**At the Raman PC**
1. Close the network panel if it runs (`ls6t panel --web --network`; a *network panel* shortcut in the Startup folder,
   `shell:startup`, starts it at login): the session serves the panel itself, on the same port (8643) and
   certificate. A session started while the panel runs is refused, naming the panel's process. The firewall rule for
   that port is needed once, as for the network panel.
2. *Start > ls6t > ls6t session* (or `ls6t session`; `ls6t session --no-window` in a console). It refuses, saying
   why, when the account is not allowed, the policy is missing, or someone else has the Raman (their session or
   their running request: who, and until when).
3. The window shows a line such as `brkrspc-rama.mit.edu:8643 K7QM-3XRA 3AF9-C046-B2BF-E618`: the PC's address, a
   one-time code (5 minutes, once; *New code* for another) and the first 16 digits of the certificate's SHA-256.
   Keep the window open (minimized is fine) while the session lasts. Leaving the Raman: lock the screen, do not log
   off (that ends the session and stops the measurements).

**On your computer**: labt-client (above). In the chat: *"Connect to the Raman: brkrspc-rama.mit.edu:8643 K7QM-3XRA
3AF9-C046-B2BF-E618"*. labt-client checks the PC's certificate against the digits before it sends the code; when
pairing fails, ask the chat to *check the connection to brkrspc-rama.mit.edu:8643* (no code used: it shows the PC's
fingerprint and that a wrong one is refused). "The session has probably ended … pair again": the PC no longer
answers (an ended session closes its port); start a new session and pair with its line. labt's user guide has the
rest (the restart after pairing, several instruments, every message). Ending the session does not stop a running
measurement (decided 2026-12-03).

**What the session allows**: the user-mode tools (study_format, validate_studies, run_studies, the flat measure,
calibrate and laser-check tools, study_status, confirm, cancel, jobs, instrument status, references,
spectral_libraries, match_spectrum, get_file and get_image of the account's own requests, panel_access); every call
with the account's limits. A new pairing (New
code, typed in another chat) replaces the previous chat. The session ends at *End session*, from the admin page, at
the account's longest session (a running request keeps it open until it ends, then 30 minutes to fetch results), or
when its process ends; a running request is never stopped by that. Without unsupervised runs, a request that would
run past the session's end is refused.
