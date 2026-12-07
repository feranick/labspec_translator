# ls6t: from one user to admin + user mode. What was built, how, and what we learned

For the developer of **phnt** (phenom-translator, the Thermo Phenom XL SEM), to build the same user mode the same
way. It describes what **ls6t** (labspec-translator, the HORIBA XploRA Raman) has now, as of 2026.12.07.1, after
the user-mode brief of 2026-12-01 (*ls6t user mode for a shared facility: design and implementation brief*, which
follows phnt's own *Phase 2c: user mode for the facility* in phnt's `planning.md`).

Both projects share the same decisions, so users and admins see the same thing on both instruments. This document
adds what the brief does not say: the actual design, the file and function names, the formats, the order the pieces
were built in, and every problem the field tests found and how each was fixed. Names are ls6t's; the mapping to
phnt is in [section 17](#17-mapping-to-phnt).

---

## Contents

1. [Where it started and where it is now](#1-where-it-started-and-where-it-is-now)
2. [The order it was built in, release by release](#2-the-order-it-was-built-in-release-by-release)
3. [Who is who: the three modes](#3-who-is-who-the-three-modes)
4. [The facility folder](#4-the-facility-folder)
5. [The policy](#5-the-policy)
6. [Validation with the policy, and the refusals](#6-validation-with-the-policy-and-the-refusals)
7. [Each account sees only its own](#7-each-account-sees-only-its-own)
8. [The usage log](#8-the-usage-log)
9. [The admin page](#9-the-admin-page)
10. [Prerequisites: the browser panel, the network panel, the go-ahead from the chat](#10-prerequisites-the-browser-panel-the-network-panel-the-go-ahead-from-the-chat)
11. [The session server](#11-the-session-server)
12. [The session window](#12-the-session-window)
13. [The client on the user's computer](#13-the-client-on-the-users-computer)
14. [The per-machine installer](#14-the-per-machine-installer)
15. [Documents and tests](#15-documents-and-tests)
16. [What the field tests found, and the fixes](#16-what-the-field-tests-found-and-the-fixes)
17. [Mapping to phnt](#17-mapping-to-phnt)
18. [A checklist for phnt](#18-a-checklist-for-phnt)
19. [Still open in ls6t](#19-still-open-in-ls6t)

---

## 1. Where it started and where it is now

**Before (2026-11-30):** ls6t served one person. It was installed **per user** (`%LOCALAPPDATA%\Programs\ls6t`, no
administrator rights). That user's data lived in `%USERPROFILE%\ls6t`: the machine profile, the bridge folder, the
learned corrections, the logs and the LabSpec scripts. Results went to `%USERPROFILE%\ls6t_runs`. The Claude app reached
ls6t's MCP server in two ways: on the PC itself (stdio), or from the admin's Mac over SSH (`ssh -T user@pc
<python> -m labspec_translator.mcp_server`). Every tool was available, and the only limits were the machine profile's.

**Now (2026-12-03, 2026.12.03.12):**

```
 User's computer (Mac or Windows)                       Raman PC (Windows, LabSpec 6)
 ┌────────────────────────────────────┐                 ┌───────────────────────────────────────────────────────────┐
 │ Claude desktop app                 │                 │ C:\Program Files\ls6t   (Administrators write)             │
 │  └ ls6t client (stdio MCP server)  │  HTTPS :8643    │   embedded Python, ls6t, launchers on every PATH           │
 │     .mcpb extension (Node), or     │ ──────────────► │ ls6t session  (the logged-in account's own process)        │
 │     ls6t-client.js (other apps),   │  /mcp, Bearer   │   /mcp: MCP over Streamable HTTP (JSON), user-mode tools    │
 │     or the Python client           │  token; cert    │   panel pages; session window (line, QR, panel, STOP)      │
 │  ~/.ls6t-client: token, pins       │  pinned         │ C:\ProgramData\ls6t     (the facility folder, shared)      │
 └────────────────────────────────────┘                 │   profile, bridge folder, learned data, instrument lock,   │
            ▲  the person types the line from the        │   session.json, panel\tls, policy.json (users read),      │
            └─ session window into the chat              │   usage\<account>.jsonl (each its own)                    │
                                                         │ %USERPROFILE%\ls6t_runs (each account's own results)     │
 Admin's computer                                        │ ls6t admin (elevated): the only writer of the policy     │
   ssh -T admin@pc ls6t-mcp            (every tool)      │ ls6t-mcp over SSH: admins (and --access user to try)    │
   ssh -T admin@pc ls6t-mcp --access user (as a user)    └───────────────────────────────────────────────────────────┘
   ls6t admin --ssh admin@pc  (the admin page, fed over SSH)
```

- **Admins** use ls6t as before: on the PC, or over SSH from their own computer, with every tool.
- **Users** have their own Windows account. Each one starts a **session** at the PC, types the line the session
  window shows into the chat on their own computer, and drives the Raman from there. They can only run what the
  admin's **policy** allows them, and only their own requests and files are reachable.
- **A measurement is never stopped by the session ending.** This was decided on 2026-12-03, after two days of
  thinking about it; see [section 11.9](#119-ending).

The limits are guardrails on what an LLM does through ls6t. They are not a security boundary: anyone with a Windows
login can run LabSpec directly (the brief's decision 8). Every refusal says so in the same words: *"ask the
instrument's admin"*.

---

## 2. The order it was built in, release by release

Each step was tested on the simulator, then at the instrument (TESTING rows T9.45 onward), before the next one.

| Release | What came |
|---|---|
| 2026.12.01.7 | **Browser panel** on the PC (`ls6t panel --web`, 127.0.0.1) and over SSH (`--ssh`, `ls6t panel-feed`). Prerequisite for the session window's panel. |
| 2026.12.01.8 | **Network panel** (`ls6t panel --web --network`): HTTPS on port 8643, a self-signed certificate, one-time links from the chat (`panel_access`). The session server reuses its server, port, certificate and code rules. |
| 2026.12.01.9 | **Step 1: the facility folder, the policy, the admin page**, and the **go-ahead from the chat** (`confirm` tool). |
| 2026.12.01.10 | **Step 2: the session server** (`ls6t session`, `/mcp`, pairing, tokens), the session window, and **the Python client** (`client.py`, the reference for step 3). `LS6T_ACCESS=user`. |
| 2026.12.01.11–12 | The flat tools return as soon as a question waits; a bridge frozen in a question no longer counts as alive. |
| 2026.12.02.1 | Client: `check_connection` (a check without a code), the PC's tools listed from the start, refusals that say why. |
| 2026.12.02.2 | Field fixes from the first session tests (T9.45, T9.46): exclusive port, the client's 10 s connect, the "session has probably ended" message, facility status wording, refusals in the policy's words. |
| 2026.12.02.3–11 | Measurement fixes found during the session tests. User-mode items in them: `if_allowed` for an account not allowed, `laser_on_s`, who stopped a run (`stopped_from`), STOP at once in the session window, `session_ended_during_run`, the session window's layout, and `reanalyse`. |
| 2026.12.03.6 | **Step 3: the client without Python**: the Claude desktop extension `ls6t-client.mcpb` (Node), and the same file as `ls6t-client.js` for ChatGPT / Codex, Gemini CLI and LM Studio Bionic. CI builds both and attaches them to the release. |
| 2026.12.03.9 | Policy re-protected after each save; the ACL plan and `winsetup --machine` (Python half of step 4). |
| 2026.12.03.10–12 | **Step 4: the per-machine installer**, with its CI test (install, session, pair, a spectrum, update over a running session, a second account, uninstall). .11 and .12 only fixed the CI test. |
| 2026.12.03.13 | **An external audit's fixes**: one bridge folder for every account on a facility PC; `reanalyse` in a child process; `session_end.json`; `/mcp` params checked; negative Content-Length refused; the CSV file name sanitized; the pairing pause outside the lock; client parity (bad address, pins by host:port, safe writes); the SSH panel's stderr drained. |
| 2026.12.03.14 | **The audit's follow-up**: `http_util.py`, one base for the three web servers (headers with CSP, a bounded JSON body reader, the local checks); the status loads the profile once; narrower catches. |
| 2026.12.03.15 | The extension starts under Claude desktop's own Node (`startedAsProgram`: `argv[1]` resolved against `__filename`), found on phnt's. |
| 2026.12.03.16 | **The client installer** (phnt's design, section 13.4): `ls6t-client install/uninstall/status`, one executable per computer, `ls6t-client-setup.exe` and the one-line `install-ls6t-client.sh`. |
| 2026.12.03.17 | `ls6t ui` gets phnt's buttons (No / Yes far apart, STOP; while it is open a request asks in LabSpec's non-blocking window so they answer it) and wraps long values; a stopped bridge's old LabSpec start no longer counts as a restart (and an earlier start never does). For phnt: its window already has the buttons; the lesson is the second one, if phnt keeps anything from a heartbeat that stopped. |
| 2026.12.05.1-.7 | An efficiency audit (caches keyed by file signature, fewer heartbeat reads, faster spectrum I/O and fits, `reanalyse` in-process with a `contextvars` context) and its review: a failed read must never be cached (it served an empty store until the file changed), a shortcut must be judged on the data it covers (the video shift's overlap), and an isolation that only catches one write path needs a before/after file test. |
| 2026.12.05.8 | After phnt's .05.17 found the same failed-read mistake in its profile and policy caches: ls6t's profile and policy caches were right (the profile now retries a held file); the one affected was LabSpec's ICS folder listing (`glob` swallows a PermissionError, and the empty answer meant ICS off everywhere). |
| 2026.12.07.1 | From the 7 Dec tests: a disabled STOP greyed (a disabled tk button keeps its colour), a stopped bridge's start marked, video_scale stopping on a light change between frames. |

Step 5, the U0–U7 acceptance tests with a second account and a second computer, is still to come.

**At the instrument so far** (TESTING rows T9.45–T9.65, 1–3 Dec 2026), on the facility PC with the admin's own account:

- **T9.63, the per-machine install over the old per-user one:**
  - the per-user install was removed and its data kept;
  - the facility folder was already there and its policy kept;
  - both admins were listed;
  - every `icacls` step returned 0, and `policy.json` reads `BUILTIN\Users:(R)`;
  - the Start menu was right, with *ls6t admin* asking only a Yes/No consent;
  - the Claude, Codex, Claude Code, LM Studio and Bionic entries were re-pointed;
  - a Si spectrum from the Mac over SSH with `ls6t-mcp` as the remote command worked, with no OpenSSH restart needed.
- **T9.64:**
  - the bridge reports "the facility folder (every account)";
  - `reanalyse` worked in its child process, over SSH and through a session (in-process from 2026.12.05.4: T9.68);
  - the session window's *End session* recorded "ended at the Raman";
  - the admin page's *End this session* recorded "ended by the admin WIN\ferralis", and no `session_end.json` was left;
  - while the window showed its "session ended" message the server still answered, so the client got a definite 401 with that reason rather than the "probably ended" guess. That is worth keeping: answer with the reason for a few seconds before closing the port.
- **T9.65:** the browser panel and the admin page work under the new Content-Security-Policy, with no console errors; the usage CSV downloads; a session answers through the shared base.

---

## 3. Who is who: the three modes

`facility.access()` returns `{"facility": bool, "mode": "single" | "admin" | "user", "user": "DOMAIN\\user", "why"}`.

| Mode | When | What it means |
|---|---|---|
| `single` | No facility folder (no `facility.json`): a developer's or a lab's own PC | Everything as before step 1. No policy, no sessions. |
| `admin` | Facility folder, and the account is in the policy's `admins`, **or** the process runs elevated as an Administrator | Every tool, the instrument's own limits (the profile's), every study kind, unsupervised runs, 12 h sessions. |
| `user` | Facility folder, any other account, **or** `LS6T_ACCESS=user` | The user-mode toolset in a session; the policy's limits and kinds; only its own requests and files. |

- **Identity comes from Windows**: `current_user()` is `%USERDOMAIN%\%USERNAME%` (elsewhere the login name). ls6t
  keeps no logins. Names are compared with `norm()`: stripped and lower-cased.
- **Elevation**: `is_windows_admin()` is `IsUserAnAdmin()` on Windows. Elsewhere it is root, or the owner of the
  facility folder (so tests and a developer's Mac work). It is never true with `LS6T_ACCESS=user`.
- **An SSH login on Windows is elevated.** Found in the field: the admin's SSH session was always `admin`, so user
  mode could not be tried from the Mac. Fix: **`LS6T_ACCESS=user`**, also `ls6t-mcp --access user`, makes that
  process a user whatever its account and elevation. It only lowers rights (any other value changes nothing), so
  the admin can keep a second chat entry (`ls6t-user`) to see exactly what a user sees.
- A user's process cannot write the policy, cannot run `admin init`, cannot save the profile, and cannot open the
  admin page.

`study_format`'s `status.facility` tells the LLM who it is talking for:

- For a user: mode, account, `allowed`, `kinds`, `limits` (effective), `unsupervised`.
- For an account that is **not allowed** (T9.49): `kinds: []`, and `limits` as a sentence saying the account may
  not run the instrument now. What would apply once allowed is under `if_allowed`. Before this, an unallowed
  account's status showed the defaults' kinds and the 10 % cap, which read as if it could run spectra at 10 %.
- With no row of its own: a note that the policy's defaults apply.
- For an admin: a note that the instrument's own limits and every kind apply.

---

## 4. The facility folder

`config.facility_dir()` is `LS6T_FACILITY`, else `%ProgramData%\ls6t` on Windows (`None` elsewhere unless set; an
empty `LS6T_FACILITY` turns it off). `config.facility_active()` checks that `facility.json` exists in it.

**When it is active, `config.home()` is the facility folder for every account.** `LS6T_HOME`, `LS6T_BRIDGE_DIR` and
`LS6T_PROFILE` are all ignored, so every account works on one instrument state. Ignoring only `LS6T_HOME` was not
enough (fixed in 2026.12.03.13): an LLM app's entry, or an older per-user one, that set `LS6T_BRIDGE_DIR` would point
that account's ls6t at another bridge folder. `ls6t status` lists such variables under `ignored_on_this_facility_pc`.

| Shared (facility folder) | Per account |
|---|---|
| machine profile, bridge folder (`bridge\inbox`, `outbox`, heartbeat, stop flag), LabSpec scripts (`vbs\`), instrument lock, learned corrections and references (xcal, si_width, spectro_repeatability, ...), logs (laser_log, deploy_log, instrument_log), `session.json`, `panel\tls` (the certificate), `panel\pairing.json`, `policy.json`, `policy_log.jsonl`, `facility.json`, `usage\` | requests and results: `config.out_dir()` = `%USERPROFILE%\ls6t_runs` (`LS6T_OUT`) |

**`ls6t admin init`** (`facility.init()`):

- **Who:** an elevated Administrator only.
- **The folder:** makes the facility folder and writes `facility.json`
  `{created, by, copied_from, version}`.
- **The data:** copies the running account's `~/ls6t` into it. Existing files are never overwritten, and the
  bridge's live files and locks are skipped:
  `_SKIP = {"bridge", "instrument.lock", "panel", "facility.json", "policy.json", "usage"}`, plus `*.tmp`,
  `*.lock`.
- **The first policy:** made from the profile with nobody allowed and the creator in `admins`.
- **Result:** `{ok, facility, made, policy_made, copied, already_there, next}`.

The per-machine installer runs `init` itself (section 14). Before it existed, admins ran `init` by hand and then
granted the folder with `icacls`.

**Anything that runs inside the instrument's own software must also use the facility folder for every account.**
ls6t's LabSpec script used to switch to the starting account's own `%USERPROFILE%\ls6t` when that folder existed (a
fix from single-user days, when two accounts each had their own install). On a facility PC this would have made a
second account with an old folder run a bridge that ls6t never sees. The script now carries
`LS6T_FACILITY_INSTALLED`, and also checks for `facility.json` at run time. For phnt the question is where PyPhenom's
side keeps its files.

**The instrument lock records its account** (`lock["user"]`), so another account's request is named by its account,
and a session cannot start while another account's request holds the instrument.

---

## 5. The policy

`C:\ProgramData\ls6t\policy.json`. It is written only by the admin page and the installer, both through
`facility.save_policy`.

```json
{
  "version": 1,
  "limits": {"laser_power_pct_max": 10, "acq_s_max": 120, "accumulations_max": 20,
             "map_points_max": 10000, "request_hours_max": 12},
  "defaults": {"allowed": false, "kinds": ["spectrum", "calibration"], "unsupervised": false,
               "session_hours_max": 4},
  "users": {
    "WIN\\jdoe": {"allowed": true, "kinds": ["spectrum", "calibration", "series"], "unsupervised": false,
                  "request_hours_max": 2, "session_hours_max": 4, "limits": {"laser_power_pct_max": 5},
                  "email": "jdoe@example.edu", "name": "J. Doe", "note": "group X"}
  },
  "admins": ["WIN\\ferralis", "WIN\\jalavall"],
  "updated": "2026-12-03T14:21:31", "updated_by": "WIN\\ferralis"
}
```

**Limits and the profile.** Each policy limit maps onto a profile limit:

| Policy key | Profile key | Factor |
|---|---|---|
| `laser_power_pct_max` | `limits.max_filter_pct` | 1 |
| `acq_s_max` | `limits.max_exposure_s` | 1 |
| `accumulations_max` | `limits.max_accumulations` | 1 |
| `map_points_max` | `limits.max_points` | 1 |
| `request_hours_max` | `limits.max_minutes` | 60 |

- `instrument_max(prof)` gives the profile's limits in the policy's units: the instrument's own maxima, which a
  person reviewed. **No policy limit may exceed them.**
- `default_policy(prof)` writes the instrument's maxima as the limits, `DEFAULTS` as the defaults, no users and no
  admins. `init` then adds its creator as an admin.
- **User keys** (`USER_KEYS`): `allowed` (bool), `kinds` (list of study kinds), `unsupervised` (bool),
  `request_hours_max`, `session_hours_max` (positive numbers), `limits` (an object of limits), `email`, `name`,
  `note`.
- **Defaults** (`DEFAULTS`): `allowed` false, `kinds` spectrum and calibration, `unsupervised` false,
  `session_hours_max` 4. The safe default is *not allowed*: only accounts the admin adds can run.

**`check_policy(pol, prof)`** returns every problem, and an empty list means the policy is valid. It checks:

- the version;
- unknown keys at any level;
- types;
- unknown study kinds;
- positive numbers;
- each limit at or below the instrument's maximum;
- emails;
- `admins` as a list of non-empty strings.

`load_policy()` returns `(policy, [])`, or `(None, [why])` when the policy is missing, unreadable or invalid.
**A missing or invalid policy refuses everything** for users: every request and every session.

**`effective(pol, user, prof)`**, an account's effective settings:

- The defaults, overlaid by the account's own row. Rows match by `norm(account)`.
- Each limit is **the lowest** of the instrument's maximum, the defaults' limits, the policy's limits and the
  account's own.
- `request_hours_max` also takes the account's own value.
- The result adds `user` and `listed` (whether the account has a row of its own).

**`apply_limits(prof, limits)`** returns a copy of the profile with those limits applied where lower. The power cap
also lowers `sensitive_max_filter_pct` and each laser's own `max_filter_pct`. Validation then runs against this
profile, so every existing check (filter caps, exposure, points, request minutes) enforces the policy without new
code.

**`save_policy(pol, change)`**:

1. Only an elevated Administrator, never with `LS6T_ACCESS=user`; otherwise `PermissionError`.
2. Sets `updated` and `updated_by`.
3. Validates; an invalid policy is not written.
4. Writes atomically (a temporary file, then a replace).
5. Appends `{time, by, change}` to `policy_log.jsonl`.
6. **Re-protects** both files: Windows: Users read, Administrators and SYSTEM full.

The atomic write creates a new file, which inherits the folder's permissions (users may change files there), so
without the last step every save made the policy writable by users (2026.12.03.9).

**A running request keeps the limits it was validated with.** `api.start` writes
`request.json["policy"] = {limits, kinds, unsupervised, request_hours_max}`, and the runner uses those. A lowered
limit applies from the next request.

---

## 6. Validation with the policy, and the refusals

`facility.for_request(studies)` returns what validation needs: `{mode, user, profile (with the account's limits
applied), errors (refuse every study), study_errors {name: [...]}, effective}`. Single and admin modes get the
profile unchanged.

A user's request is refused when:

- the policy is missing or invalid: "facility policy: ...", then "no request can run until it is fixed: ask the
  instrument's admin";
- the account is not allowed: "facility policy: the account WIN\x is not allowed to run the Raman through ls6t: ask
  the instrument's admin";
- a study's kind is not in the account's kinds: "facility policy: kind 'map' is not allowed for WIN\x (allowed:
  calibration, spectrum): ask the instrument's admin";
- a limit is exceeded: the existing checks, run against the profile with the limits applied;
- the request is longer than the account's longest request;
- in a session without unsupervised runs, the request's estimate runs past the session's end. `api.start` refuses:
  "the request takes about N min and the session ends in M min (HH:MM); WIN\x is not allowed unsupervised runs:
  shorten it, or ask the instrument's admin".

**Wording found in the field (T9.45)**: the first version repeated the same limit two or three times, and named
profile keys (`limits.max_filter_pct = 5%`, `lasers.637.75.max_filter_pct = 5%`, "ceiling of 6 min
(limits.max_minutes or LS6T_MAX_MINUTES)"). A user cannot change any of those, so the advice pointed at the wrong
source. `api._user_errors(errors, user, over_request)` now rewrites a user's errors **in the policy's words**:

- the power cap once: "the facility's power cap for WIN\x (5%): choose a stronger attenuation, or ask the
  instrument's admin";
- the request time once, as the account's longest request;
- no profile keys, no environment variables.

Every refused call is logged with its account (`rejected_log.jsonl`), so `jobs` shows a user their own refusals
only.

---

## 7. Each account sees only its own

In user mode:

- **Requests** are in the account's own `ls6t_runs`. `jobs` lists the account's own requests and its own refused
  calls. Another account's running request is named by its account, never by its folder: `"instrument_busy":
  "another account's request (WIN\\other)"`.
- **`study_status`, `cancel`, `confirm`** take only the account's own requests. `confirm` also takes only the request
  that holds the instrument and only the question it is waiting on.
- **`get_file`** cannot reach the shared folder or other accounts' folders: "not readable: <path> is outside your
  own runs (<folder>); a facility user reads only files of their own requests" (no raw ValueError).
- **`instrument`** is status only in a session. `set`, `laser_on`, `shutter_verify` and the other direct actions are
  not in the user toolset.
- **Not in the user toolset**: `snapshot`, `hardware_test`, `run_benchmarks`, `get_inputs`, profile changes,
  discovery.
- **One session at a time** for the whole PC, and no session while another account's request holds the instrument.

---

## 8. The usage log

`C:\ProgramData\ls6t\usage\<account>.jsonl`, one JSON line per event. `_safe(account)` makes the file name:
characters other than `[A-Za-z0-9._-]` become `_`. `facility.record_usage(row)` writes only in facility mode, and a
failure never stops a request.

**Request lines** are written by the runner at the request's end, in `runner_core.run_request`:

```json
{"type": "request", "user": "WIN\\jdoe", "access": "user", "request": "run_20261203_144225_2dbaa0",
 "folder": "C:\\Users\\jdoe\\ls6t_runs\\run_20261203_144225_2dbaa0", "start": "2026-12-03T14:42:25",
 "end": "2026-12-03T14:43:23", "minutes": 0.97, "acquisition_s": 2.0, "kinds": ["spectrum"], "studies": 1,
 "outcome": "done"}
```

- `acquisition_s` is exposure × accumulations, summed. For native maps it is the mapping call itself.
- A runner that died without writing its line gets one from `study_status` when it finds the request interrupted.

**Session lines** are written when a session ends:

```json
{"type": "session", "user": "WIN\\jdoe", "start": "...", "end": "...", "minutes": 42.5, "requests": 3,
 "outcome": "ended at the Raman"}
```

`outcome` is one of:

- "ended at the Raman";
- "ended by the admin WIN\\ferralis";
- "the longest session for this account ended";
- "ended without closing (a log-off, or its process was ended)": written by whoever next finds a stale
  `session.json`;
- "ended by the admin (the ls6t installer, for an update)".

`read_usage(since, until, user)` returns the lines newest first, filtered. `usage_csv(rows)` writes these columns:
`type, user, request, start, end, minutes, acquisition_s, kinds, studies, outcome`.

The brief asks for laser-on time per session in the CSV (U6). Each study's result has `laser_on_s` (since
2026.12.02.5), but the usage line does not carry it yet.

---

## 9. The admin page

`adminpanel.py`, standard library only (`http.server`).

**On the PC**: `ls6t admin`, in a console run as Administrator. Start menu *ls6t admin*, which runs
`powershell Start-Process ... -Verb RunAs` for an elevated console.

- It serves one page on **127.0.0.1** with a random key in the address, opened in the browser.
- **The Host** must be 127.0.0.1 or localhost, against DNS rebinding.
- **POSTs** need the header `X-Ls6t: 1` and a same-address `Origin`, so that a form on another site cannot post.

**From the admin's computer**: `ls6t admin --ssh admin@pc` serves the page locally on that computer. It is fed by
`ls6t admin-feed` on the PC over one SSH connection: JSON lines out, changes in on stdin. Nothing new listens on the
PC. An SSH login counts as Administrator (it is elevated).

**Who:**

- An elevated Administrator can change everything.
- An account listed in `admins` but not elevated sees the page read-only.
- Everybody else is refused with "ask the instrument's admin".
- With no facility folder, the page says to run `ls6t admin init`.

**Sections:**

| Section | Shows | Changes |
|---|---|---|
| Limits | the policy's limits, each next to the instrument's own maximum (the profile's) | each limit, never above the maximum |
| Defaults | for accounts without a row of their own | allowed, kinds, unsupervised, longest request and session |
| Users | every account the policy lists or that ran a request; "(defaults)" after one without a row; columns Allowed, Kinds, Unsup., Request/session h, Power cap %, Contact, Last use, Requests; admins marked "admin: not limited by the policy" | add an account (`DOMAIN\user`), edit (allowed, kinds, unsupervised, longest request and session, own caps, email, name), remove its own settings |
| Admins | one account per line | the list |
| Session | the session now: whose, since, until, whether a chat is paired, the request running, how many requests, unsupervised | **End this session**, with a box "Also stop the request that is running" |
| Usage | the usage lines | filter by dates and account; **Download CSV** |
| For users | this PC's address and names, the port, whether the panel runs, the certificate's fingerprint, and the client's links (Claude extension, the script for other apps, the Python client) | — |
| Changes | `policy_log.jsonl`: who changed what, when | — |

- **Ending a session from the page**: it writes `session_end.json` `{by, time, stop_request, pid}`, a file of its
  own that only the session reads and removes. The session sees it within a second or two, revokes its token and
  writes its usage line. The page logs the end in `policy_log.jsonl`. Until 2026.12.03.13 the request went into
  `session.json` as `end_requested`, but the session rewrites that file every 10 s, so a request written between the
  session's read and its write was lost. **Never let two processes read-modify-write one file.**
- Every change is validated, written atomically and logged. A refused change shows its reason.
- Policy changes apply at once, with no restart: each call reads the policy.

---

## 10. Prerequisites: the browser panel, the network panel, the go-ahead from the chat

These came before the session server and are reused by it.

### 10.1 The browser panel (2026.12.01.7)

`ls6t panel --web` serves one page on 127.0.0.1. It polls about once a second and shows:

- the instrument;
- the bridge;
- warnings;
- the request (state, study, stage, point, elapsed / estimate).

It has **STOP** (as `ls6t cancel`), and the operator's question with "No, do not run" and "Yes, go ahead". The page
is served by a `LocalSource` object with `get()` and `act({"op": "stop" | "answer", ...})`. The session window
embeds the same source.

### 10.2 The network panel (2026.12.01.8): the HTTPS server the session reuses

`netpanel.py`, `NetPanelServer` (a `ThreadingHTTPServer` with TLS):

- **Port** 8643 (`DEFAULT_PORT`), on all interfaces, HTTP/1.1 keep-alive, the TLS handshake in each connection's
  thread.
- **Exclusive bind** on Windows (2026.12.02.2). Windows' `SO_REUSEADDR` had let a session listen next to a network
  panel started at login, and the panel took the session's pairing calls. A server now refuses to start when the
  port is taken and names who holds it: `port_in_use()` reads the panel's `web.json` pid, giving "in use by the ls6t
  network panel (pid ...): close it first", or "in use by another program".
- **The certificate**, in `<home>/panel/tls`:
  - a person's own `cert.pem` + `key.pem` there (from IT) are used as they are;
  - otherwise a self-signed EC P-256 certificate (`ls6t-cert.pem`, `ls6t-key.pem`) for the PC's names (hostname,
    FQDN, LAN IPs; serverAuth), valid 820 days (Apple's limit is 825), made with `cryptography`;
  - it is made again when a name is missing or it expires within 30 days;
  - **its SHA-256 fingerprint** is what the client pins.
  - Not Let's Encrypt: it cannot prove a lab PC's name without public DNS or port 80, and it renews every 90 days.
- **One-time codes**:
  - 8 characters from `ABCDEFGHJKMNPQRSTUVWXYZ23456789` (no I, L, O, 0, 1);
  - valid 5 minutes, one use, void after 5 wrong tries;
  - a new code replaces the previous one;
  - only the SHA-256 is kept (`panel/pairing.json`, under a lock file, shared by the MCP server and the panel
    process);
  - a wrong code waits 0.5–1 s before answering, **outside any lock** (until 2026.12.03.13 the session slept while
    holding its lock, so every token check stalled behind a mistyped code).
- **The panel's own login**: `GET /?code=` sets a cookie (`Secure, HttpOnly, SameSite=Lax`; Strict was dropped on
  the redirect from a link opened in the chat app; `Path=/`; 12 h) and redirects 303 to `/`, so the code leaves the
  address bar. Without the cookie, `/` says "Open the panel with the link from the chat" (401), and so does every
  other path.
- **The Host** must be one of the PC's names or IPs, otherwise 403 (DNS rebinding).
- **POSTs** need `X-Ls6t: 1` and a same-address Origin.
- **`panel_access` tool**: only when the person asks. It returns `{link, url, link_valid_s, fingerprint, note}`, and
  its description and the server instructions tell the LLM to give the link and fingerprint as they are and never
  open the link.
- **The panel alone on the port answers `/mcp`** with JSON-RPC error -32001 "no ls6t session runs on this PC: its
  network panel answered. Start 'ls6t session' at the Raman (close the network panel first: they share the port)".
  This exists because the client's first pairings got "unexpected answer (HTTP 401)" from a forgotten panel.
- **Windows firewall**: the port must be allowed once by an administrator. The per-machine installer adds the rule
  (section 14).

### 10.3 The go-ahead from the chat (2026.12.01.9)

A user is at their own computer, so the go-ahead before the first exposure must be answerable from the chat.

- **The setting**: `operator.chat_answers` in the profile, on by default as on phnt. With it, the runner asks the
  operator's questions remotely: LabSpec shows a non-blocking window, and `waiting.json` names where the question
  can be answered.
- **What the LLM sees**: `study_status` returns `awaiting_confirmation {question, choices, question_id (the bridge
  command's seq), waiting_s, also_answerable_in}`, and a `next` that tells it to show the question word for word and
  call `confirm` only with the person's own answer.
- **The tool**: `confirm(request, answer, question_id)`, in both toolsets. It takes only the request holding the
  instrument, only the question it waits on, and only one of its choices.
- **The record**: the bridge (and the simulator) records where the answer came from. The result has
  `checks.go_ahead {answer, answered_in ("the chat" | "the ls6t session window" | "LabSpec (No, or the window
  closed)"), waited_s}`.
- **LabSpec's question window has a No button only** (found in T9.53: "the chat or LabSpec" read as if LabSpec could
  say Yes). Its text: "Answer Yes or No in <where>. Here: No (or closing this window) answers No."
- **The flat tools** (`measure_spectrum`, `calibrate_si`, `laser_check`) **return as soon as a question waits**,
  with the question in their answer (2026.12.01.11). Before, they waited their full 90 s, and the small model saw
  only "waiting in LabSpec".
- **A cancel while the question waits** is "cancelled while the go-ahead was waiting (the chat (cancel)): nothing
  was exposed". Before 2026.12.02.9 it read "the operator declined in LabSpec".

---

## 11. The session server

`sessions.py`, class `Session`. `ls6t session` opens the window (`sessionui.py`, tkinter); `ls6t session
--no-window` runs it in a console.

### 11.1 Constants

| Name | Value | Meaning |
|---|---|---|
| `DEFAULT_SESSION_H` | 4.0 | longest session for a user (the policy's `session_hours_max` overrides) |
| `ADMIN_SESSION_H` | 12.0 | at least this for an admin |
| `GRACE_S` | 30 min | after the account's running request ends, time to fetch the results before a session past its longest time ends |
| `CODE_TTL_S` | 300 | a code's life |
| `MAX_WRONG` | 5 | wrong tries per code |
| `TOOL_WAIT_S` | 40 | every tool answers within this (MCP clients give up after about 60 s); then `study_status` |
| `PROTOCOLS` | 2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05 | MCP protocol versions accepted (else 2025-06-18) |

### 11.2 Starting: the refusals

`Session.__init__` raises `Refused` with a sentence when:

- there is no facility folder: "an admin makes it with `ls6t admin init`";
- the policy is missing or invalid: its problems, then "ask the instrument's admin";
- the account is a user and not allowed;
- **another session runs**: "WIN\other has the Raman (a session since HH:MM, until HH:MM; contact ...): ask them, or
  the admin". This comes from `current()`, which reads `session.json` and clears a stale one (its pid gone) with a
  usage line;
- **another account's request holds the instrument** (`other_holder()`, from the lock's `user`): "WIN\other's
  request is running on the Raman (since HH:MM): wait for it to end, or ask them or the admin";
- the port is taken (section 10.2).

Then it sets:

- the longest session: the policy's, or the default (admins at least 12 h);
- `unsupervised`: always for admins, else the policy's;
- the contact (`email`) and the display name (`name`);
- the first code.

It starts the `NetPanelServer` with `mcp=self`, so `/mcp` comes to this object, sets `FA.SESSION = self`, and writes
`session.json`.

`<facility>/session.json`: `{user, display, mode, pid, host, started, started_at, expires, expires_at, until, paired,
paired_at, request, requests, unsupervised, contact, port, line_host, fingerprint, version, ended}`, rewritten every
10 s. Others read it to know who has the Raman: the next session, the admin page, the runner (section 11.10) and the
installer.

### 11.3 The line

`Session.line()` is what the person types in the chat:

```
brkrspc-raman.mit.edu:8643 K7QM-3XRA 9591-194B-40A5-66F9
```

- **The address**: `line_host()` gives the PC's full name when it has a domain, else its LAN IP (`--network-host`
  overrides); `:port` is added unless 443.
- **The code**, shown as two groups of four.
- **The first 16 hex digits** of the certificate's SHA-256, in groups of four.

Dashes and case do not matter when the code is typed back. The window shows it with Copy and as a QR code (`segno`).
The typed line is the main way: a photo of the QR attached to the chat goes to the model to read by eye, not to
the client.

### 11.4 Pairing and the token

`Session.pair(code)`:

- **The code**: normalized to upper-case alphanumerics. A used, expired, over-tried or wrong code each gets its own
  sentence:
  - "this code was used already: press New code ...";
  - "the code has expired (5 minutes) ...";
  - "too many wrong codes ...";
  - "wrong code (N tries left for it) ...".
- **A valid code** marks it used and makes a token, `secrets.token_urlsafe(32)`. **Only its SHA-256 is kept.** A new
  pairing replaces the previous token, so only one chat is paired at a time; the old chat gets 401.
- **It returns** `{ok, token, user, mode, next: "call study_format ..."}`.
- **Every check** is `token_ok()`: `hmac.compare_digest` of the SHA-256, false once the session has ended.

### 11.5 `/mcp`: MCP over Streamable HTTP, JSON responses

`Session.handle_mcp(headers, raw)`, called by `NetPanelServer` for `POST /mcp`. Hand-written; it does not depend on
the MCP SDK's server, and was checked against the SDK 2.3 client.

**HTTP rules:**

| Rule | Answer |
|---|---|
| `GET /mcp` | 405 |
| Content-Type not `application/json` | 415 |
| an `Origin` other than `https://<Host>` | 403 |
| a Host that is not the PC's | 403 (the server's check) |
| not one JSON-RPC 2.0 object | 400 |
| `params` or `arguments` that are not objects | 200 with JSON-RPC -32602. Check `params` with `isinstance(..., dict)` and treat only `None` as `{}`: with `params or {}`, an empty list `[]` passes as `{}`. Before 2026.12.03.13 a non-object dropped the connection, and `/mcp` is reachable before any token |
| a negative `Content-Length` | 400 (all three HTTP servers): `rfile.read(-1)` would read until the connection closes |
| a notification (no `id`) | 202, empty |
| a Bearer token that is not valid | **401**, `WWW-Authenticate: Bearer`, error -32001 "this session token is not valid any more (<why>): pair again with a new line from the session window" |

**Methods:**

- `initialize`: `serverInfo {name "ls6t-session", title "ls6t: XploRA Raman", version}`, `capabilities.tools`
  (listChanged false), the session instructions, and an `Mcp-Session-Id` header.
- `ping`.
- `tools/list`: every session tool, generated from the `_t_*` functions' signatures and docstrings
  (`tool_list()`).
- `tools/call`:
  - **without a token, only `pair` and `study_format` answer** (`OPEN`); the others return `isError` with
    "pair first: start 'ls6t session' on the Raman PC (Start > ls6t > ls6t session) and give me the line it shows
    (address, code, fingerprint)";
  - unknown arguments are refused by name;
  - an exception comes back as `isError` text, never as a stack trace;
  - images come back as MCP image content.

**The session toolset** (`_t_*` in `sessions.py`, thin wrappers on `api` with `wait_total_s=40`): pair, study_format,
validate_studies, run_studies, measure_spectrum, calibrate_si, laser_check, study_status, confirm, cancel, jobs,
instrument (status only), references, get_file, reanalyse, get_image, panel_access.

**The instructions** (the session's own, shorter than the admin server's) say:

- pairing: only the person's own line, never guess, reuse or invent a code;
- the workflow;
- refusals naming the policy mean "tell the person to ask the admin";
- the go-ahead: word for word, the person's own answer only;
- `reliable`, `warnings` and `checks` come before numbers;
- only this account's requests are reachable;
- `panel_access` only when asked, and never open the link;
- polling costs tokens.

**Keep the client's shipped tool list equal to `tool_list()`**: the client lists the PC's tools before pairing
(section 13). A test enforces this.

### 11.6 The account's requests in a session

Requests run as before: a request folder in the account's `ls6t_runs`, and a detached runner process. Because the
session process is the logged-in user's, the runner is too.

**Without unsupervised runs, a request must end within the session** (`api.start`): its estimate is checked against
`Session.expires`.

### 11.7 Life: `tick()` every second

1. **The admin's end**: `session_end.json` ends the session ("ended by the admin <by>") when its `pid` is this
   session's or absent. One left for another session is ignored, and a new session clears it at start. With
   `stop_request`, it also cancels the account's running request. The older `end_requested` in `session.json` is
   still read.
2. **A running request holds the session open.** While the account's request runs (`own_running()`, from the
   lock), the longest session does not end it. When the request ends, a grace period of 30 minutes starts, to fetch
   the results. After that, past the longest time, the session ends: "the longest session for this account ended".
3. Otherwise it rewrites `session.json` every 10 s.

### 11.8 Who stopped a run (2026.12.02.9)

STOP can come from the session window, the ls6t panel, LabSpec, `cancel` in the chat, a console, or the admin page.
The cancel file now carries `{time, by}`:

- the request's state has `stopped_from` and `stop {from, asked_at, acted_at, acted_after_s}`;
- the study's result has `stop` too;
- `study_status` shows them at the request level;
- `shutter_hold.released_by` says, in words, what closed the shutter: "ls6t, at the end of the study"; "the bridge,
  at the end of the spectra (...)"; "the bridge, at the stop (STOP in the ls6t session window)".

### 11.9 Ending

The session ends in any of these ways:

- *End session* in the window (closing the window asks first);
- the admin page;
- the longest session (section 11.7);
- `--no-window` ending (Ctrl-C, or the console's stdin closing);
- the process ending (a log-off). The next reader of the stale `session.json` writes the usage line.

At the end, `Session.end(reason, stop_request=False)`:

- revokes the token and the code;
- writes the usage line;
- removes `session.json`, if it is its own.

**Decided 2026-12-03 (Nicola): ending a session does not stop its measurement.** The admin page's *End this session*
keeps its "Also stop the request that is running" box. Background: during the session window tests (2026-12-02), a
held series kept running with the shutter open after its session was ended, and no remote chat could see or stop it
any more (it was cancelled through the admin's SSH connector). Stopping the request with the session was proposed
(without unsupervised runs: always; with them: ask), and not adopted. phnt should decide the same question
knowingly. If it keeps the same rule, the user guide must say plainly that a running measurement continues, and how
to reach it later: start a new session, pair, then `jobs` / `study_status`.

**A request that outlived its session says so** (2026.12.02.9):

- the runner records the session it started in (`_session_now()`);
- at its end, if that session is gone, the request's state and each study's result get `session_ended_during_run`
  {how, when, note "the session this request started in ended at HH:MM (how); this request ran on to its end"}.
  Before this, nothing in a result showed it (T9.53).

### 11.10 Also on the PC

**Installing over a running session** (the per-machine installer, section 14) asks the session to end the way the
admin page does, then ends the processes. The usage log gets "ended by the admin (the ls6t installer, for an update)".

---

## 12. The session window

`sessionui.py`, tkinter, with pythonw (no console). Top to bottom:

1. **Header**: "Raman session for <name>", then "Since HH:MM · until HH:MM" (or "your running request ends, plus
   30 min"), then "· unsupervised runs allowed" or "· your requests must end within the session".
2. **"Type this line in the chat (Claude)"**:
   - the line, read-only, in a large monospaced font;
   - **Copy**, **New code**, and "code valid m:ss" (or "code expired or used: press New code for another chat");
   - the QR code;
   - "Paired with a chat at HH:MM" or "No chat paired yet";
   - a grey hint with the client's download link (Claude desktop: `ls6t-client.mcpb`; ChatGPT, Gemini, Bionic:
     `ls6t-client.js`; the user guide).
3. **"The Raman now"**:
   - the instrument: laser, shutter (or "held open by run_..."), grating, filter, objective;
   - the request: id, state, study, stage, point, ETA;
   - **the question**, when one waits, with **Yes and No side by side on the left**, Yes first. In the first layout
     the Yes button sat at the right edge and was not seen (T9.54).
   - **When LabSpec was not just read** (during a measurement the bridge is busy), it shows the running request's
     set-up, marked "(as the running request set it)", never an older reading.
4. **STOP**, large and red, which **acts at once**. In the first version a "Stop the request?" dialog delayed two
   STOPs by 15–25 s during the 40 s settling wait (T9.53). Now it works like LabSpec's own stop.
5. A message line ("STOP sent ...", "answered yes"), **cleared after 15 s**. A stale "STOP sent" line was seen at
   the next request.
6. **End session**, and the closing question: "End this session? The chat loses access at once. A request that is
   running keeps running; its results stay in your folder."
7. A line in orange: "Leaving the Raman: lock the screen (Windows + L), do not log off or switch user: that ends this
   session and your measurements ...".
8. The version.

`refresh()` runs about once a second: `tick()`, the code's countdown, and the panel state from the shared
`LocalSource`.

---

## 13. The client on the user's computer

### 13.1 What it does

It is a stdio MCP server to the chat app on one side, and an HTTPS client to `https://<pc>:<port>/mcp` on the other.
The brief says "the bridge"; ls6t calls it **the ls6t client** because ls6t already has a VBS bridge to LabSpec.

There are three forms, with the same behaviour and **the same data folder `~/.ls6t-client`** (`LS6T_CLIENT_DIR`;
mode 0700, files 0600):

| Form | For | Source |
|---|---|---|
| `ls6t-client.mcpb` | the Claude desktop app: one-click install, no Python or Node needed (Claude Desktop ships Node) | `mcpb/server/index.js` + manifest, built by `installer/build_mcpb.py` |
| `ls6t-client.js` | ChatGPT desktop / Codex, Gemini CLI, LM Studio Bionic: **`.mcpb` is Claude Desktop's format only**, so these apps run the same file with `node` | the same `index.js`, with the version and the tool list built in |
| `python -m labspec_translator.client` | computers without Node, and the reference implementation | `labspec_translator/client.py`, standard library only, Python 3.8+ |

**Behaviour:**

- **Local tools**:
  - `pair(address, code, fingerprint)`;
  - `check_connection(address)`, added in T9.46: with no code and nothing sent, it reads the PC's fingerprint for
    the person to compare with the window, and shows that a wrong fingerprint is refused. Before it existed, testing
    the refusal meant editing the line by hand, which nobody could do from the guide;
  - `node ls6t-client.js check ADDRESS` and `python -m labspec_translator.client check ADDRESS` do the same from a
    terminal.
- **Pairing**:
  1. TLS-connect, with `rejectUnauthorized: false` or `CERT_NONE`: the certificate is self-signed, and **the
     fingerprint is the check**.
  2. Compute the certificate's SHA-256.
  3. **Compare it with the line's 16 digits before anything is sent.** A mismatch gives "the certificate of <address>
     does not match the fingerprint digits ...: the code was NOT sent. Check the address and the line in the session
     window".
  4. Only then send `tools/call pair {code}`.
  5. On success, keep `{address, token, user}` in `session.json` and **pin** the full SHA-256 for that address in
     `pins.json`.
  6. Send `notifications/tools/list_changed`.
  - In Node, the TLS socket is made first (`tls.connect`), checked on `secureConnect`, and only then handed to
    `http.request({createConnection: () => sock})`, so no byte of the request leaves before the check.
- **Later calls**:
  - the pinned fingerprint must match, otherwise "the certificate of <address> changed since this computer last
    paired with it: refused. If the PC's certificate was renewed, pair again ...";
  - every call carries `Authorization: Bearer <token>`;
  - **a 401 drops the token**, and the message says why (the PC's own reason).
- **The PC's tools are listed even before pairing.** In T9.46 the Claude app did not refresh the tool list on
  `list_changed`: after pairing only `pair` showed until the app restarted. So the client lists, unpaired:
  - the tools it last saw (`~/.ls6t-client/tools.json`, saved after each `tools/list`);
  - **merged with the list shipped with the client** (`client_tools.json`, built into the `.js` and `.mcpb`), so a
    new PC tool appears even when an older cache exists (T9.55: `reanalyse` was missing).
  - Unpaired, they answer "pair first: start 'ls6t session' at the Raman PC and give me the line it shows".
- **Timeouts**: 10 s to connect (`CONNECT_S`), 70 s per call (`TIMEOUT_S`; the PC's tools answer within 40 s).
- **Pins are keyed by `host:port`**, lower case, whatever scheme or path was typed (2026.12.03.13; before, `https://pc:8643/`
  and `pc:8643` were two pins).
- **A bad address** (a port that is not a number) gets "<address>: not an address; give the first part of the line,
  e.g. raman-pc.mit.edu:8643" in both clients.
- **The Python client answers each request in a thread**, so its state and file writes are under a lock, and each
  write uses a temporary file of its own (pid and thread).
- **Messages** (never a stack trace):
  - **unreachable while unpaired**: "cannot reach the Raman PC at <address>: on campus or VPN? Is 'ls6t session'
    running there? (<error>)";
  - **paired, and the PC is silent**: "the Raman PC at <address> does not answer: **the session has probably ended**
    (at the Raman, or from the admin page): pair again with the line from a new session. If no session was ended: on
    campus or VPN? (...)". The token is kept, because a network blip must not unpair the chat. An ended session
    closes its port and the firewall stays silent, so the client cannot tell an ended session from a network
    problem except by this wording; see [section 19](#19-still-open-in-ls6t);
  - **the name does not resolve** (`ENOTFOUND` / `EAI_AGAIN` in Node, `socket.gaierror` in Python): "cannot find the
    Raman PC's name (<address>): this computer is not on the campus network or VPN, or its DNS fails; the session may
    still be running". Before this (T9.53), a DNS failure led with "the session has probably ended";
  - **the PC's network panel answered instead of a session**: "<address> answered, but no ls6t session runs there
    (its network panel answered): start 'ls6t session' at the Raman (close the network panel first: they share the
    port)";
  - **any other refusal**: "<address> refused (HTTP <status>): <the PC's reason>". This replaced "unexpected answer
    (HTTP 401)", which told the person nothing.
- **`initialize`**: serverInfo `{name "ls6t-client", title "ls6t: XploRA Raman", version}`, `capabilities.tools.listChanged
  true`, and its own short instructions: pair with the person's line exactly; `check_connection` when pairing fails;
  tools are listed before pairing; then `study_format`; the go-ahead rule.
- **The chat app loads the client when it starts**: after updating the client, quit the app completely and reopen
  it (T9.54: the DNS fix "did not work" until the app restarted). The guides say so.

### 13.2 The `.mcpb` and the `.js` (2026.12.03.6)

- **The Node server** is `mcpb/server/index.js`: CommonJS, **no packages** (`tls`, `http`, `crypto`, `fs`,
  `readline` only). The brief suggested `@modelcontextprotocol/sdk`, but the SDK's HTTP client transport uses
  `fetch`, which offers no simple way to pin a certificate before sending, and packages would mean bundling
  `node_modules`. The hand-written JSON-RPC is about 400 lines and mirrors `client.py` function for function.
- **The build**, `installer/build_mcpb.py`:
  - writes `dist/ls6t-client.js`: `index.js` with `'__LS6T_VERSION__'` replaced by the version and
    `/*__LS6T_TOOLS__*/null` by the shipped tool list. One file that runs anywhere Node runs. In the source tree,
    `index.js` reads both from the Python package instead, for the tests;
  - writes `dist/ls6t-client.mcpb`: a zip of `manifest.json`, `server/index.js` (the same built file) and
    `icon.png`.
- **The manifest** (MCPB `manifest_version` "0.3"):
  - `name` "ls6t-client", `display_name` "ls6t: XploRA Raman";
  - `server` `{type node, entry_point server/index.js, mcp_config {command node, args ["${__dirname}/server/index.js"],
    env {}}}`;
  - **no `user_config`**: the file holds nothing specific, and the same file serves every PC and every user;
  - `tools` (the local two plus the shipped list), `tools_generated: true`;
  - `compatibility {platforms [darwin, win32, linux], runtimes {node ">=16.0.0"}}`;
  - author, repository, homepage, documentation, support, license, keywords.
- **The version must be semver**: YYYY.MM.DD.N becomes `YYYY.(MM*100+DD).N`, for example 2026.12.03.6 →
  2026.1203.6, which still sorts in order.
- **CI**: a `client` job on Ubuntu runs the client tests against the simulator's session server, builds both files,
  and attaches them to the tag's release. Fixed links always give the latest:
  `https://github.com/<owner>/<repo>/releases/latest/download/ls6t-client.mcpb` (and `.js`). The admin page, the
  session window and the user guide show them.
- **Tests** (`tests/test_mcpb.py`, run with `node` against a real session over HTTPS):
  - tools before pairing, and "pair first";
  - a wrong fingerprint: refused, "NOT sent", and the code still unused;
  - pairing and `list_changed`;
  - forwarding;
  - the token and the pin stored with 0700/0600;
  - a restart keeps the token;
  - a changed pin is refused and the token kept;
  - a 401 after another pairing drops the token;
  - an ended session gives "pair again";
  - unreachable, DNS and silent-PC messages;
  - `check ADDRESS`;
  - the built `.mcpb`'s manifest, the version mapping, and **the standalone `.js` copied alone into an empty folder
    still runs and lists the shipped tools**.

### 13.3 The user guide's entries (USER_GUIDE.md, section 1)

- **Claude desktop**: open `ls6t-client.mcpb`, then *Install*. The extension asks for nothing.
- **ChatGPT / Codex** (`~/.codex/config.toml`):

  ```toml
  [mcp_servers.ls6t-raman]
  command = "/opt/homebrew/bin/node"
  args = ["/Users/you/Software/ls6t-client.js"]
  tool_timeout_sec = 120
  ```

- **Gemini CLI** (`~/.gemini/settings.json`, in `"mcpServers"`): `{"command": node path, "args": [path to
  ls6t-client.js]}`.
- **LM Studio Bionic**: a `"servers"` entry in `~/.lmstudio/apps/bionic/.internal/ng-mcp.json` with a new UUID `id`,
  `"name"`, `"enabled": true`, and `"connection": {"type": "stdio", "command": ..., "args": [...]}`. Quit Bionic
  before editing. This is not LM Studio's own `mcp.json`.
- **Use full paths** for node and the script: apps started from the Dock or the Start menu may not have the shell's
  PATH.
- **Without Node**: the Python client, from the repository's zip
  (`https://github.com/<owner>/<repo>/archive/refs/heads/main.zip`). It unzips to `<repo>-main`. **`PYTHONPATH` is
  that `-main` folder**, which tripped people. The command is `python3 -m labspec_translator.client`.
- **The user never edits code or a line by hand.** Nicola rejected "ask someone to give you the code" and any step
  that needs a manual edit: everything comes from the release links.

### 13.4 The client installer (2026.12.03.16, from phnt's own spec)

ls6t took this from phnt (phnt 2026.12.03.16, its CLIENT_INSTALLER_FOR_LS6T.md), with the names changed: the same
design, app table, formats, executable build, installers, CI and tests. In ls6t:
`ls6t-client install / uninstall / status` in `mcpb/server/index.js`; `installer/build_client_exe.py`;
`installer/ls6t-client.nsi` (`ls6t-client-setup.exe`); `installer/install-ls6t-client.sh`; the `client`,
`client-macos` and `windows` jobs of `installer.yml`; `tests/test_client_install.py`. One change to phnt's user guide
(Nicola, 3 Dec): where it says to keep the executable alone "somewhere permanent", ls6t's USER_GUIDE 1c names the
place, the one the installers use (Windows `%LOCALAPPDATA%\Programs\ls6t-client\ls6t-client.exe`, Mac / Linux
`~/.ls6t-client/bin/ls6t-client`), so a later installer run replaces it in place and `status` finds it. phnt's guide
could say the same with its own names.

---

## 14. The per-machine installer

### 14.1 Before and after

| | Before (per user) | After (2026.12.03.10, per machine) |
|---|---|---|
| Rights | none | an administrator (`RequestExecutionLevel admin`) |
| Program | `%LOCALAPPDATA%\Programs\ls6t` | `C:\Program Files\ls6t` (`$PROGRAMFILES64`) |
| Registry | HKCU | HKLM (uninstall entry, `Software\ls6t`); `SetRegView 64` |
| Start menu | the installing user's | every account's (`SetShellVarContext all`) |
| Data | `%USERPROFILE%\ls6t` | `C:\ProgramData\ls6t` (the facility folder), set up by the installer |
| PATH | the user's | the machine's (every account, and SSH logins) |
| Firewall | printed, not added | rule *ls6t session*, TCP 8643, domain + private; removed by the uninstaller |
| LLM apps | the installing user's | still the installing account's (an admin's); users connect from their own computers |
| Login options | "start the (network) panel at login" | removed: a session and the network panel share port 8643 |
| SSH entries | `C:/Users/<you>/AppData/Local/Programs/ls6t/python/python.exe -m labspec_translator.mcp_server` | **`ls6t-mcp`** (on the PATH); `ls6t-mcp --access user` |

### 14.2 What the NSIS script does (`installer/ls6t.nsi`)

- **`.onInit`**:
  - 64-bit Windows only;
  - `SetShellVarContext all` and `SetRegView 64`;
  - `/ADMINS=DOMAIN\a;DOMAIN\b` read from the command line;
  - the LLM apps are detected **with `SetShellVarContext current`**, then switched back to `all`: with `all`,
    `$APPDATA` and `$LOCALAPPDATA` point at ProgramData, and the installing account's apps would not be found.
- **Pages**: welcome, components, **Admins** (an nsDialogs page), directory, install, finish.
  - The Admins page has a text box: "Your account (<USERDOMAIN>\<USERNAME>) is an admin. Add other accounts that
    should have every tool, for example over SSH ... separated by ';'".
  - Read the account with `ReadEnvStr` at run time. **`$%USERNAME%` is the build machine's environment at compile
    time**: a bug caught before release.
- **Core section**:
  1. **`RemovePerUser`**: reads `HKCU Software\ls6t InstallDir`. When it is set and differs from `$INSTDIR`, it ends
     that install's processes, runs its own uninstaller in place (`"$R5\uninstall.exe" /S _?=$R5`), deletes what is
     left, its HKCU keys and its per-user Start menu and Startup shortcuts (`SetShellVarContext current` around that
     part). The old uninstaller removes its LLM app entries and its PATH entry; the new install adds them back with
     the new Python. Its data (`%USERPROFILE%\ls6t`, results) are kept, and the facility step copies them.
  2. **End ls6t's processes** (`ls6t-end.ps1`, section 14.4).
  3. **Wait until the program files are unlocked**: Retry / Cancel; `/S` cancels.
  4. Replace the program files, write the uninstaller, the HKLM keys and the uninstall entry.
- **Components**:
  - the LLM apps (the installing account's, ticked when found);
  - *Add ls6t to PATH* (machine);
  - **Start menu for every account**;
  - **Allow sessions through the Windows firewall**;
  - the simulator entries.
- **Start menu** (every account):
  - *ls6t session* (pythonw `-m labspec_translator.cli session`);
  - *ls6t panel* (`ls6t panel --web`);
  - *ls6t status panel*;
  - *ls6t PowerShell*;
  - *LabSpec scripts (ls6t)* (`C:\ProgramData\ls6t\vbs`);
  - guides, *Prompts to try*;
  - **Administrators only**:
    - *ls6t admin*: `powershell -WindowStyle Hidden -Command "Start-Process -FilePath '<inst>\bin\ls6t.cmd'
      -ArgumentList 'admin' -Verb RunAs"`;
    - *Uninstall*.

    A shortcut is hidden from the others by its permissions: `icacls "<lnk>" /inheritance:r /grant:r
    *S-1-5-32-544:F *S-1-5-18:F`. Elevation is a Yes/No consent for an administrator, not a password, and on a
    PC where UAC is set to *Never notify* there is no prompt at all. The page checks its own rights either way.
- **Firewall**: `netsh advfirewall firewall delete rule name="ls6t session"`, then `add rule ... dir=in
  action=allow protocol=TCP localport=8643 profile=domain,private`. Removed by the uninstaller.
- **Setup step**: `python -m labspec_translator.winsetup install --compile [--claude ...] [--path] --machine --admins
  "<list>"`. Exit 0 is done, 1 failed (abort), 2 warnings (a message box, then go on).
- **Uninstall** (`un.onInit`: `SetShellVarContext all`, `SetRegView 64`):
  1. end the processes;
  2. `winsetup uninstall --machine`: the machine and user PATH entries, the installing account's app entries;
  3. remove the firewall rule, the Start menu, the program files and the HKLM keys.

  **The facility folder and every account's results are kept.**

### 14.3 What `winsetup --machine` does (`labspec_translator/winsetup.py`)

The order matters:

1. check that every package imports;
2. precompile;
3. **`facility_setup(admins)`**: `FA.init()` (the folder, `facility.json`, the installing account's data copied in,
   a first policy if none), then the admins merged in: the installing account plus `--admins`, compared with
   `norm()`, the existing ones kept, saved with `save_policy` and a log line naming who was added;
4. end a running bridge cleanly;
5. write the LabSpec scripts **into the facility folder** (`config.home()` is the facility folder by then);
6. the machine PATH (`HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment`, then a broadcast of
   `WM_SETTINGCHANGE`);
7. connect the installing account's LLM apps;
8. **`facility_acls()`**: the permissions, last, so that every file made above takes them.

**The permissions** (`facility.acl_plan(root)`, applied by `apply_acls`) use well-known SIDs, so they work on any
Windows language:

```
icacls <root> /inheritance:r /grant:r *S-1-5-32-544:(OI)(CI)F *S-1-5-18:(OI)(CI)F *S-1-5-32-545:(OI)(CI)M
icacls <root>\* /reset /T /C /Q
icacls <root>\usage /inheritance:r /grant:r *S-1-5-32-544:(OI)(CI)F *S-1-5-18:(OI)(CI)F
       *S-1-5-32-545:(RD,WD,AD,X,RA,REA,RC) *S-1-3-0:(OI)(IO)M
icacls <root>\usage\* /reset /C /Q
icacls <root>\policy.json      /inheritance:r /grant:r *S-1-5-32-544:F *S-1-5-18:F *S-1-5-32-545:R
icacls <root>\policy_log.jsonl (the same)
icacls <root>\facility.json    (the same)
```

| SID | Who | What it gets |
|---|---|---|
| S-1-5-32-544 | Administrators | full control everywhere |
| S-1-5-18 | SYSTEM | full control everywhere |
| S-1-5-32-545 | Users | **modify** on the folder: every account writes the lock, the bridge folder, the learned data, session.json, the certificate; **read only** on the policy files; on `usage\` they may list, add a file and traverse, this folder only |
| S-1-3-0 | CREATOR OWNER | modify on the files it creates in `usage\`: each account changes only its own file; Administrators read all |

- **Order**: the root first, then its reset (children inherit), then `usage` and the policy files, which the reset
  would otherwise undo.
- **Why it holds**: Modify does not include "delete child" on the folder, so a user cannot delete and recreate
  `policy.json` or the `usage` folder.
- **Python's `open(path, "a")` asks for write access** (GENERIC_WRITE), not append-only. That is why usage files are
  CREATOR OWNER *modify* rather than the brief's "append only". True append-only would need opening with
  `FILE_APPEND_DATA` alone through ctypes.
- **An `icacls` with a wildcard on an empty folder fails** ("the system cannot find the file"): `_icacls` skips
  wildcard targets with nothing to match. The first CI run warned about this.
- **Every command and its exit code go to `install.log`** ("permissions: icacls ... -> 0"). A failure is a warning
  (exit 2).

### 14.4 Ending ls6t before files are replaced (`installer/ls6t-end.ps1`)

It is shipped inside the installer and run from `$PLUGINSDIR`, so it works when updating from a version without it.
It runs elevated, so it reaches every account's processes.

0. **A facility session** (`<FacilityDir>\session.json`, its pid alive) is asked to end the way the admin page does:
   `session_end.json` `{by "(the ls6t installer, for an update)", time, stop_request false, pid}`, plus
   `end_requested` in `session.json` for a session of an older version. The script waits up to 15 s for the file to
   go, so the session records its own end (U7).
   - Write the JSON as **UTF-8 without a BOM**: `[IO.File]::WriteAllText($tmp, $json, (New-Object
     System.Text.UTF8Encoding $false))`. Windows PowerShell's `-Encoding UTF8` writes a BOM, which Python's
     `json.loads` refuses.
1. **A running request** gets a `cancel` file, as `ls6t cancel` does. Requests are found from the facility lock
   (any account's request), the account's own lock, runner processes' command lines, and unfinished recent requests.
   The script waits up to 30 s for each to end; a runner is never killed before it was asked to stop.
2. **Every process of this installation's Python** (by full executable path, any account's) is ended: MCP servers,
   panels, the session, leftovers. Nothing else is touched.

### 14.5 CI (`.github/workflows/installer.yml`, Windows runner, elevated)

1. **Build**: build NSIS and the installer.
2. **Install silently**: `/S /CLAUDE ... /ADMINS=$env:USERDOMAIN\ls6tsecondadmin`.
3. **Check the install**:
   - the HKLM entry;
   - the all-users Start menu, and *ls6t admin*'s permissions **without** `BUILTIN\Users`;
   - `facility.json`, both admins in the policy;
   - `policy.json` `BUILTIN\Users:(R)`, the root `BUILTIN\Users:(OI)(CI)(M)`, `usage` with `CREATOR OWNER`;
   - the LabSpec scripts in the facility folder;
   - the firewall rule;
   - the machine PATH.
4. **`tools/ci_session_check.py`**, with the installed Python on the simulator: a session on 8643, then the client
   (`client.Client`) pairs over HTTPS; a wrong fingerprint is refused first. It runs one `measure_spectrum` through
   the session, answers the go-ahead with `confirm`, waits for the result, ends the session, and checks the
   session's line in the usage log. If the runner's own name does not resolve, it pairs through 127.0.0.1.
5. **The benchmarks**, the app entries, `ls6t connect check`.
6. **Install again over running processes**: a dummy server, a dummy runner with a request, the network panel, and
   **a running session** (`Session(8644)` ticking). Check that all were ended, the request is `cancelled`, and **the
   usage log has the session's end by the installer**.
7. **A second account** (`continue-on-error`): it creates a local user, runs Python as that user
   (`Start-Process -Credential`) and checks that it:
   - cannot write or delete `policy.json`;
   - can write instrument data;
   - can add its own usage file;
   - cannot read another account's usage file;
   - is in mode `user`.
8. **Uninstall**: in place (`/S _?=<dir>`), then print every check (program files, Start menu, HKLM, firewall, app
   entries, machine PATH, facility folder kept) and fail naming the ones that failed.

**CI pitfalls hit on the way:**

- **The NSIS uninstaller copies itself to TEMP and its first process returns at once**, so `Start-Process -Wait`
  does not wait. Run it in place with `_?=<dir>`, or poll.
- **GitHub ends a pwsh step with `exit $LASTEXITCODE`.** A last native command that "fails" on purpose, such as
  `netsh ... show rule` once the rule is gone, fails the step. End with `exit 0`.
- **Commit the installer script and its CI test together.** A tag made while the script was half changed went out
  with the old CI test, and that tag has no installer (.03.9).

---

## 15. Documents and tests

**Documents**:

- **ADMIN_GUIDE.md**:
  - the set-up: the installer, the bridge, the admin page, no network panel at login, checks;
  - the chat apps on the PC and over SSH (`ls6t-mcp`; Codex TOML and Bionic equivalents; the `--access user` entry
    to see what a user sees);
  - what to give users;
  - the admin page section by section;
  - everyday tasks;
  - troubleshooting.
- **USER_GUIDE.md**:
  - the client in three forms with each app's entry;
  - starting a session at the PC (log in, LabSpec and the bridge, focus, *Start > ls6t > ls6t session*, keep the
    window, lock the screen, don't log off);
  - pairing ("Connect to the Raman: <line>");
  - asking in plain words, and the go-ahead;
  - reading results ("reliable");
  - stopping and ending, including that a running measurement continues;
  - troubleshooting, a table keyed by each message the chat can show.
- INSTALL.md (the installer, where things are and who can write them), FUNCTIONALITY.md, README.md.

**Automated tests**, all on the simulator:

- `tests/test_facility.py`: policy checks, effective limits, refusals, usage and CSV, the admin page over HTTP and
  its admin-only writes, the SSH feed, the ACL plan, the installer's facility step.
- `tests/test_session.py`, over real HTTPS:
  - pairing: valid, reused, expired, 5 tries;
  - 401 without a token or with a stale one;
  - other accounts' requests out of reach;
  - one session at a time;
  - the admin's end;
  - the longest session held by a running request;
  - a request past the session's end refused without unsupervised runs;
  - a running request outliving the session, and saying so;
  - the Python client, also over stdio;
  - the shipped tool list equal to the session's;
  - `check_connection`, refusal wording, the silent-PC and DNS messages;
  - a port in use.
- `tests/test_mcpb.py`: the Node client (section 13.2).
- `tests/test_netpanel.py`, `tests/test_webpanel.py`, `tests/test_confirm.py`, `tests/test_install.py` (static checks
  of the NSIS script, the end script and the CI test).

**At the instrument** (TESTING.md):

- T9.45–T9.63: user mode from the Mac (`--access user`), the session and pairing, the client's failures, STOP and
  stop sources, the panel during a held series, the session window, the per-machine install. Each row is "steps |
  expected".
- U0–U7: the acceptance tests with a second account and computer.

---

## 16. What the field tests found, and the fixes

In the order found. The ones marked ★ should be built into phnt from the start.

1. ★ **An SSH login on Windows is elevated, so it is always admin.** User mode could not be tried from the Mac. →
   `LS6T_ACCESS=user` / `--access user`, which only lowers rights.
2. ★ **Refusals named profile keys and repeated themselves** ("limits.max_filter_pct = 5%" and "lasers.637.75...",
   "ceiling of 6 min (limits.max_minutes or LS6T_MAX_MINUTES)"). → One error per limit, in the policy's words, ending
   "ask the instrument's admin".
3. **An account not allowed saw the defaults' kinds and caps in its status** and read them as usable. → `kinds: []`,
   `limits` as a sentence, and `if_allowed`.
4. ★ **A network panel started at login held port 8643, and a session listened next to it** (Windows
   `SO_REUSEADDR`). The panel took the pairing calls, and the client said "unexpected answer (HTTP 401)" three times.
   → Exclusive bind; refuse at once and name who holds the port; the panel alone answers `/mcp` with "no ls6t session
   runs on this PC"; the client turns that into a sentence; the per-machine installer drops "network panel at
   login".
5. ★ **The person could not test a wrong fingerprint without editing a line by hand.** → `check_connection` (no code,
   nothing sent), and the user never has to edit anything.
6. ★ **After pairing, only `pair` showed until the Claude app restarted**: the app ignored `tools/list_changed`. →
   List the PC's tools before pairing (cached, merged with the list shipped in the client); unpaired, they answer
   "pair first".
7. ★ **An ended session gave "on campus or VPN?" after a full 70 s timeout.** → 10 s to connect, and when paired, "the
   session has probably ended ... pair again", keeping the token.
8. ★ **A DNS failure (Errno 8) also said "the session has probably ended"**. → A DNS message of its own.
9. ★ **The client update "did not work"**: the app had the old client in memory. → The guides say: quit the chat app
   completely and reopen it after updating the client.
10. ★ **STOP in the session window acted 15–25 s late**, behind a "Stop the request?" dialog, during the settling
    wait. → STOP acts at once. The bridge also had to stop *inside* the 40 s settling wait (the wait was one bridge
    command), which needed a bridge change: `cut_short` "stopped after 5.4 of 40 s".
11. **A STOP from the window looked the same as `cancel` in the chat.** → The cancel file carries `{time, by}`;
    `stopped_from`, `stop {from, asked_at, acted_at, acted_after_s}`, and `released_by` in words.
12. **The panel showed stale or no instrument state during a measurement** (the bridge is busy). → Show the running
    request's set-up, marked as such; "held open by run_..." for the shutter.
13. **The Yes button at the right edge of the window was not seen.** → Yes and No side by side on the left.
14. **A "STOP sent" line stayed into the next request.** → Messages clear after 15 s.
15. ★ **Ending the session left a held series running with the shutter open**, and no remote chat could see or stop
    it. → Decided to keep the measurement running (section 11.9); a result now says when its session ended during
    the run (`session_ended_during_run`). phnt: decide this up front.
16. ★ **The go-ahead from the chat**: the flat tools waited 90 s and showed only "waiting in LabSpec". → They return
    at once with the question; `checks.go_ahead.answered_in`; LabSpec's dialog becomes No-only and says where to
    answer Yes.
17. **A cancel during the go-ahead was recorded as "the operator declined in LabSpec".** → "cancelled while the
    go-ahead was waiting (...): nothing was exposed".
18. **`get_file` outside the account's folders raised a raw ValueError.** → A sentence.
19. **The per-machine install**:
    - `$%USERNAME%` is compile-time in NSIS;
    - app detection needs `SetShellVarContext current`;
    - a PowerShell-written JSON BOM breaks Python's JSON;
    - an empty-folder wildcard makes icacls fail;
    - the uninstaller self-copy defeats `-Wait`;
    - the pwsh step's exit code is the last native command's;
    - commit the installer and its CI test together.
20. ★ **Code that swaps module functions while it works** (ls6t's `reanalyse`, which points the folders and the
    calibration lookups at a sandbox) **must not run inside a long-lived threaded server** such as the session process,
    whose panel polls the folders every second. → `reanalyse` ran in a child process (2026.12.03.13); from
    2026.12.05.4 it runs in-process with its overrides in a `contextvars` context (`store.AnalysisContext`: the
    correction, the clock, the LabSpec start, and an in-memory overlay that takes `store.write()`), which a thread of
    its own does not share. Two rules come with it: every learned-data write must go through the one store function
    (a direct file write would escape the overlay), and a test compares every file before and after a re-analysis
    (2026.12.05.7). The same holds for any phnt tool that re-processes saved data.
21. ★ **Inside the instrument's own software, use the facility folder for every account.** A per-account folder
    switch left from single-user days would make a second account's bridge invisible (section 4).
22. ★ **Never let two processes read-modify-write one file**: the admin's end request moved to `session_end.json`
    (section 9).
23. ★ **The three HTTP servers had drifted**: a negative Content-Length was read without limit in all three; the
    admin page put the CSV dates in a header unchecked (CR/LF); the local panel lacked the custom header, the body
    type check and the CSP; two of them truncated an over-long body, leaving the rest to be read as the next request.
    → Fixed in 2026.12.03.13, then one shared base, `http_util.py` (2026.12.03.14): the response headers, a bounded
    JSON body reader (400 / 413, connection closed), and the local checks (Host, key, `X-Ls6t`, Origin). phnt should
    start with one such base for all its servers.
24. **"ls6t admin did not ask for a password"**: for an administrator, elevation is a Yes/No consent (none at all
    with UAC at *Never notify*). Expected; the guide says so.
25. ★ **Claude desktop runs an extension in its own Node (Electron's UtilityProcess)**, where `require.main` is Claude's
    wrapper: a `require.main === module` guard alone never starts the server (it loads and never answers, "Unable to
    connect to extension"). Also start when `process.argv[1]` names the file. Found on phnt's extension and fixed in
    ls6t's in 2026.12.03.15. Its stderr goes to the Claude app's main log (`~/Library/Logs/Claude/main.log`, as
    `[UtilityProcess stderr]`), not to the extension's own log. A test runs the file through a wrapper that requires it
    with `argv[1]` set, as Claude does.
26. **Field habit**: users run several chat apps. `.mcpb` is Claude Desktop only, so ship the same client as one
    script for the others, and keep the Python client for computers without Node.

---

## 17. Mapping to phnt

| ls6t | phnt (to choose; suggestions) |
|---|---|
| `labspec_translator` | `phenom_translator` |
| LabSpec + the VBS bridge (file protocol) | PyPhenom on the instrument PC |
| `config.facility_dir()` `%ProgramData%\ls6t` | `%ProgramData%\phnt` (`PHNT_FACILITY`) |
| `LS6T_ACCESS=user` / `ls6t-mcp --access user` | `PHNT_ACCESS=user` / `phnt-mcp --access user` |
| policy limits: `laser_power_pct_max`, `acq_s_max`, `accumulations_max`, `map_points_max`, `request_hours_max` | phnt's own, mapped onto its profile's limits the same way: e.g. `kv_max`, `spot_max`, `frames_max`, `eds_live_s_max`, `montage_tiles_max`, `request_hours_max`; and the study kinds (image, navcam, move, focus, montage, series, calibration, particles, eds_point, eds_grid, surveys) |
| `laser_on_s` (per study) | the beam-on time per study, for the usage CSV (U6) |
| session port 8643, rule *ls6t session* | a port of phnt's own (the brief's example: 8773), rule *phnt session*, so both instruments can be on one network without confusion |
| `ls6t-client.mcpb` / `.js`, display name *ls6t: XploRA Raman* | `phnt-client.mcpb` / `.js`, *phnt: Phenom SEM*: different names, so a user with both can tell them apart (the brief) |
| `~/.ls6t-client` | `~/.phnt-client`: separate; a shared client for both is possible later, but separate keeps each project independent |
| the go-ahead before the laser fires (`confirm`) | phnt already has the chat confirm and the panel. Keep `answered_in`, the No-only native dialog, and the flat tools returning on a waiting question. Surveys: one Yes for the whole survey, as now |
| the LabSpec scripts in the facility folder | not needed (PyPhenom); the instrument's own data (profile, calibrations, holder maps, references) go to the facility folder |

---

## 18. A checklist for phnt

In the order ls6t found works. Each step is tested on the simulator before the next.

**Step 0, prerequisites** (phnt may have them already): the browser panel with STOP and the operator's question; the
go-ahead from the chat (`confirm`, `awaiting_confirmation`, `answered_in`); the network panel's HTTPS server with a
self-signed certificate, one-time codes, Host and Origin checks, **an exclusive bind**, and `/mcp` answered by the
panel alone with "no session runs".

**Step 1, policy and admin page**:

- [ ] `facility_dir()` and `facility_active()`; `home()` and every folder override (bridge, profile) are the facility
      folder's when active, including inside the instrument's own software; results stay per account.
- [ ] `admin init` (elevated only; copies the account's data, nothing overwritten; the first policy with nobody
      allowed and the creator as admin).
- [ ] `policy.json` schema and `check_policy` (no limit above the profile's).
- [ ] `effective()` (the lowest of all); `apply_limits()` onto a copy of the profile; validation against it.
- [ ] Refusals in the policy's words, one per limit, "ask the instrument's admin".
- [ ] `access()` with the three modes; `PHNT_ACCESS=user`.
- [ ] `status.facility` (and `if_allowed` for an account not allowed).
- [ ] The request keeps the limits it was validated with.
- [ ] Usage lines per account (`type` request/session) and the CSV; beam-on time in them.
- [ ] Instrument lock with its account; `jobs`, `study_status`, `get_file`, `cancel`, `confirm` limited to the account.
- [ ] The admin page: local (127.0.0.1, key, Host, `X-Phnt`, Origin), `--ssh` feed, elevated writes only, listed
      admins read-only, the sections of section 9, ending a session with `session_end.json` (a file of its own).
- [ ] `save_policy`: atomic, logged, **re-protected** after each write.

**Step 2, the session server**:

- [ ] `Session`: the refusals, `session.json` (and clearing a stale one with a usage line), one session at a time,
      no session while another account's request runs.
- [ ] The line (address, code, 16 fingerprint digits), New code, QR.
- [ ] `pair` → token (only its hash kept; a new pairing replaces it); `/mcp` (POST JSON, 405, 415, 403 Origin/Host,
      202 notifications, 401 with WWW-Authenticate); `OPEN` = pair + study_format; "pair first".
- [ ] The user toolset (no direct actions, no profile writes), each tool within 40 s.
- [ ] `tick()`: `session_end.json`, the longest session held by a running request plus 30 min of grace.
- [ ] No unsupervised runs: a request past the session's end is refused at start.
- [ ] **Decide what ending a session does to a running measurement**; record `session_ended_during_run` in results
      either way.
- [ ] STOP from the window at once; who stopped it recorded (`stopped_from`, `stop`).
- [ ] The session window (section 12).

**Step 3, the client**:

- [ ] The Python client first, as the reference.
- [ ] Then Node without packages: pin before send, the token and pins in `~/.phnt-client` (0700/0600), a 401 drops
      the token.
- [ ] `check_connection`; tools listed before pairing (cache merged with the shipped list; a test keeps it equal to
      the session's).
- [ ] 10 s connect; the ended-session, DNS, unreachable and panel-answered messages.
- [ ] `.mcpb` (manifest 0.3, no user_config, semver version) and the standalone `.js` for other apps; CI attaches
      both; release links on the admin page and the session window.
- [ ] Node tests against the simulator's session.

**Step 4, the per-machine installer**:

- [ ] Program Files, HKLM, `SetShellVarContext all` (`current` while detecting apps), the Admins page (`ReadEnvStr`).
- [ ] Remove an older per-user install first, data kept.
- [ ] The facility folder and its ACLs (well-known SIDs, the order of section 14.3, empty wildcards skipped), the
      admins merged.
- [ ] Machine PATH; SSH entries become `phnt-mcp`.
- [ ] Start menu for everyone; admin page and Uninstall for Administrators only (shortcut ACLs; the admin page via
      `-Verb RunAs`).
- [ ] The firewall rule (removed by the uninstaller); no "panel at login".
- [ ] The end step: the session asked to end (JSON without BOM), requests cancelled (the facility lock), every
      account's processes of this install ended.
- [ ] CI: install, permissions, a session paired with the client and one acquisition through it, an update over a
      running session, a second account, an in-place uninstall, `exit 0`.

**Step 5, at the instrument**: U0–U7, with a second Windows account and a second computer.

---

## 19. Still open in ls6t

- **Usage CSV laser-on time** (U6): `laser_on_s` is in each result, not yet in the usage line.
- **The big-function split** (the audit's last item; `analysis.py`, `api.py`), after the U tests.
- **A definite "session ended" for the client**: an ended session closes its port, so the client infers it from a
  timeout. T9.64 showed the better way by accident: while the window showed its "session ended" message the server
  still answered, and the client got a 401 with the reason. Keeping the port open for a short while after the end,
  answering every call with that reason, would make it definite; a next session started meanwhile would have to take
  over the port. phnt can design this in from the start.
- **The second-account CI step** runs with `continue-on-error`: check its output after each release.
- **Append-only usage files** (the brief) would need opening with `FILE_APPEND_DATA` only; ls6t uses CREATOR OWNER
  modify instead.
- **The client in ChatGPT / Codex, Gemini CLI and Bionic** has not been tried at the instrument yet (the Python
  client has, in the Claude app on the Mac; the `.mcpb` passed its CI tests but not yet a real pairing).
- **U0–U7** at the Raman.

Source: the labspec-translator repository at 2026.12.07.1: `labspec_translator/facility.py`, `http_util.py`, `sessions.py`,
`sessionui.py`, `adminpanel.py`, `netpanel.py`, `client.py`, `winsetup.py`, `api.py`, `runner_core.py`;
`mcpb/server/index.js`; `installer/ls6t.nsi`, `ls6t-end.ps1`, `build_mcpb.py`; `tools/ci_session_check.py`;
`.github/workflows/installer.yml`; `tests/`; CHANGELOG.md 2026.12.01.7–2026.12.07.1; planning_log.md; TESTING.md
T9.45–T9.63 and U0–U7; ADMIN_GUIDE.md; USER_GUIDE.md.
