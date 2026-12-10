# labspec-translator (ls6t): planning and session context

A new chat starts with: "Read planning.md and start." Follow ~/Software/llm-translators/docs/create_new_translators.md
(the template), with ~/Software/build123d-translator as the model for a *local* translator (no SLURM, no router,
no llmt-runtime dependency).

## What this is

Raman studies (JSON) -> HORIBA LabSpec 6 on the instrument PC (Windows; first instrument: XploRA), with checked
results, a CLI (`ls6t`) and an MCP server (`ls6t-mcp`) that the Claude app runs locally on that PC, like b3dt.
LabSpec has no Python API: it runs VBScript (LabSpec 5/6 Automation manual, 2018, uploaded in the first chat). A
**bridge script runs inside LabSpec** so the operator sees every move and spectrum, confirms before the first
exposure, and can stop everything there.

## Architecture

```
Claude app -> ls6t-mcp (Python) -> request folder + detached runner (`ls6t run-request`)
                                     | files in LS6T_BRIDGE_DIR (inbox/*.cmd, outbox/*.res, heartbeat.txt, stop.flag)
                                     v
                     ls6t_bridge.vbs running in LabSpec 6 (fixed verbs only, never runs received code)
```

- `config.py` settings (LS6T_*); `profile.py` machine profile (discovery import; limits set by a person only);
  `format.py` study format + validation; `plan.py` study -> commands, nm <-> cm-1, estimate; `bridge.py` the file
  protocol; `runner.py` one request at a time (instrument lock), checks, results; `spectra.py` baseline, noise,
  spikes, fits, bands; `render.py` PNGs; `sim.py` simulated LabSpec + XploRA on the same protocol; `bench.py`
  known-answer benchmarks on the simulator; `api.py`, `cli.py`, `mcp_server.py`.
- `vbs/common.vbs` + `vbs/bridge_main.vbs` / `vbs/discover_main.vbs` / `vbs/script_motor_main.vbs`: `ls6t bridge
  install` composes `ls6t_bridge.vbs`, `ls6t_discover.vbs` and `ls6t_script_motor.vbs` with this machine's folders
  (ASCII, CRLF).
- Protocol 1: key=value lines, `%0A` line end, `%25` percent; commands UTF-16 (FSO Unicode mode); stop.flag names
  its seq; heartbeat age (file time) = bridge alive, except during modal confirm/resume.
- Safety: XY offsets from where the operator left the stage, Z from the operator's focus (never absolute);
  filter capped per laser / for sensitive samples / globally; max exposure, accumulations, points, minutes;
  operator confirm (LS6T_CONFIRM); popup close = halt; LabSpec cancel = operator stop; LabSpec script stop = quit.

## State log

The dated log of what was done, found at the instrument and decided: [planning_log.md](planning_log.md) (add new entries at its end).

## Deferred: core refactors (code audit, 2026-11-23)

Behaviour-preserving, but large diffs: to do after the grating / spectrometer-centre questions (TESTING T3.16) are
settled at the instrument, one at a time, each with the full tests and benchmarks before and after and a re-test of
the touched paths at the instrument.

1. **One instrument-setup path.** `api.set_instrument` (~180 lines) and `runner._setup` repeat label matching,
   already-set checks, the manual objective question / retract, illumination and locking; `runner` imports from `api`
   (objective_question, objective_retract...), a circular dependency. Extract a `setup.py` both call; `api` becomes a
   thin facade.
2. **Split `runner.py`** (~2,700 lines, 74 functions): request lifecycle and locking (run_request), study execution
   (run_study), the procedures (run_move, run_spot, run_calibration, run_filters, run_cutoff, run_background,
   run_guide, run_alignment, run_focus) and the analysis (analyse, parse_native_map, depth_result) into separate
   modules; factor the repeated bridge-call / result scaffolding.
3. **Declarative study format.** `format.validate_study` is one ~480-line function branching on ten kinds, and
   `study_format()` documents the same schema by hand: a per-kind schema / validator map that also generates the
   description, so the two cannot drift.
4. **MCP tools.** Fold `spot_status` and `alignment_status` into `references` (fewer tools, shorter prompt); changes
   what the LLM sees, so re-check the instructions and PROMPTS.md.
5. **Bridge and simulator.** Merge `WriteSpectrum` and `WriteData` in bridge_main.vbs; audit the 26 verbs the bridge
   and the simulator both implement (bring-up verbs such as run_vbs, calib_params, labels, notice) and drop the
   ones no longer needed; needs a re-test at the instrument.
6. Later, when bring-up is over: `testmode.py` from a compact checklist instead of reading TESTING.md;
   `vbs/script_motor_main.vbs` (T1.4) to tools/ once Q34/T1.4 are answered. `typelib.py` stays: it is the
   `ls6t-typelib` command the installer puts on the instrument PC.

## To do next

1. **At the instrument**: carry out TESTING.md (T0-T9, T5b-T5e) with the maintainer; record the answers to Q1-Q40 here and
   change the code where they differ from the assumptions (README "Assumptions about LabSpec").
2. Put the measured times in the profile's `timing` (T3, T7.2).
3. Later: trigger scripts during native maps (per-point actions: Send, PutDataInfo); script-controlled motors
   as map axes (temperature, polariser); Linkam temperature
   series (ManageTemperature has rates only: set points need RS232 through Send); a translators.json entry
   (llmt's bin/ scripts are bash: decide how a Windows install fits llm-translators).

## User mode (the brief of 2026-12-01)

Steps 1-4 done: policy and admin page (.12.02), sessions (.12.02), the client (.mcpb and ls6t-client.js, .12.03.6), the
per-machine installer (.12.03.10). Step 5: TESTING's U0-U7 at the Raman with a second account and a second computer.

## Next (agreed with Nicola, 2026-12-03)

The audit of 2026-12-03: every finding is done in .12.03.13 and .12.03.14 except the big-function split, planned below.
The 637.75 nm laser is multimode for now: steps 1 and 2 wait until it is stable in single mode.

1. **With the laser in single mode** (before the split: these tests run straight through `analysis.py`):
   - recalibrate first: LabSpec restarted twice on 3 Dec after the last calibration (2 Dec 22:35);
   - T9.58: the calibration series for the drift model (pairs at about 0, 0, 1, 3 and 16 h);
   - T9.61: the steady path (3 healthy checks over 10 min) and the calibration after it with no spectrometer move;
   - seed the counts baseline at 659.66 nm from a healthy check (`ls6t references baseline set 637.75 --from <time>`);
   - the drift pair's `noise_floor_from: "SE"` check (T9.59).
2. **The split** (behaviour-preserving; one module per release):
   - a baseline first: the full test suite, the benchmarks, and `reanalyse` of 15-20 representative recorded runs from the
     PC (calibrations, series, the hop and multimode cases, laser checks), their results kept;
   - `analysis.py` into laser health and drift pairs, calibration evaluation, and spectrum analysis; then `api.py`; then
     `studies.run_study` if still worth it; the old import names kept so nothing outside changes;
   - after each: the tests, the benchmarks, and the same re-analyses, compared field by field; tag only when identical.
   - Not in the middle of the T9.58 series.
3. **U0-U7** (TESTING "U."), whenever a second Windows account and a second computer are available: independent of the
   laser and of the split (they exercise sessions, the policy, the installer and the clients).

## Open questions (Nicola to decide)

- **Ending a session while its measurement runs**: decided 2026-12-03 (Nicola): the measurement is not stopped when
  a session ends (window, admin, time-out); the admin page keeps its "Also stop the request that is running" box.
  Background (2026-12-02): a held series went on with the shutter open and no remote chat could see or stop it
  (cancelled through the SSH connector); stopping it with the session was considered and not adopted.
- **A definite "session ended" for the client**: an ended session closes its port, so the client infers it from a
  timeout ("probably ended … pair again", about 10 s). A definite answer would need something still listening on the
  PC after the end (which would block the next session's port), or a record the client can check.

- **The zero's drift model** (2026-12-03): linear in age (sum |change| / sum hours, noise floor removed), capped at 2 cm-1. A wander would grow as sqrt(age); with a few T9.58 series (pairs at ~0, 1, 3, 16 h) compare the 1 h and 16 h nets (linear ~16 x, sqrt ~4 x) and the overnight pairs against the cap; switch only if the data says so.

## Open ideas

- Per-objective laser offsets (if T5b.4 shows they differ): video.laser_offset_um as {objective: [dx, dy]}.
- Use the measured offset to correct where maps and points land (today it only places the marker).
- Read AutoAlignment's state (Maintenance tab, status-bar indicator) with Windows UI automation, read-only, if
  T5c.1 shows it is exposed; ask HORIBA whether newer LabSpec automation offers AutoAlignment/AutoCalibration.
- Guided adjustments on other signals: the video spot's brightness or sharpness (focus without a Raman line).
- Adaptive maps: refine around boundaries found in a coarse map.

## Moving onto labt (ADOPTING_LABT.md v2026.12.09.2, labt 2026.12.09.17)

Step 0 (2026-12-09): the inventory. labt itself is never changed from here: what it lacks goes to labt's chat.

**Status (2026-12-10):** steps 0-12 done (step 12 in 2026.12.10.7; the procedure tests, the bench and the window
test on Nicola's Mac) (the inventory below is done: every call site moved; ls6t's own facility
modules, sessions.py, sessionui.py, netpanel.py, http_util.py, adminpanel.py and the old client, are gone). Step 12
(the per-limit test, isolation, a virtual display; the procedure tests and the bench skipped for 2026.12.10.3) and step
13 (TESTING.md U0-U11 and T9.74, T9.76, T9.77 at the Raman) remain. labt was changed from here once, at Nicola's
request (labt 2026.12.10.3, feedback item 9).

**Pin:** labt 2026.12.10.10 (its admin page's clean exit; section 11 parts 1-3 in ls6t 2026.12.10.8; step 10 on .10.4, white paper 2026.12.10.4; .10.3 item 9: a reused pid; item 8 in .24: the panel's body and reply; step 6 on .22; .21 added `panel_link` without a facility folder and `request_usage` with epoch
`created` and `kinds=`; .22 phnt's tool list and `MCPTools.list` with `inspect.cleandoc`).

**Calls into the facility layer from the rest of ls6t** (`grep facility.|sessions.|netpanel.|http_util|...`):

| Where | What | labt |
|---|---|---|
| api.py 84-107 (study_format status) | `facility.access`, `load_policy`, `effective`, `NOT_ADMIN` | `FAC.status()` / `FAC.*`, `ASK` |
| api.py 157-169 (holder, other account's lock) | `access`, `norm`, `current_user` | `FAC.access`, module `norm`, `current_user` |
| api.py 179-235 (validation) | `for_request`, `NOT_ADMIN` x4 in ls6t's own limit texts | `FAC.for_request`, `FAC.user_errors` (api.checked as dsxt) |
| api.py 318 (request record) | `current_user` | `current_user()` |
| api.py 687-695 (run within the session) | `facility.SESSION` | `sessions.active()`, `s.check_request`, `s.note_request` |
| api.py 771 (usage of a refused/ended request) | `record_usage` | `FAC.record_usage(FAC.request_usage(...))` |
| api.py 938-943 (jobs: this account's) | `access`, `norm`, `current_user` | the same names |
| api.py 2904 | `access` | `FAC.access` |
| runner_core.py 191-226 (the session's state in a run) | `facility.session()`, `norm`, `current_user`, `read_usage` | `sessions.Files(FAC).current()`, `FAC.read_usage` |
| runner_core.py 1044 (the run keeps its limits) | `apply_limits` | `FAC.apply_limits` |
| runner_core.py 1206 (usage at the end) | `record_usage` | `FAC.record_usage(FAC.request_usage(...))` |
| profile.py 480 (profile set refused to users) | `access` | `FAC.access` |
| winsetup.py 201-234 (installer's facility step) | `init`, `load_policy`, `current_user`, `norm`, `save_policy`, `apply_acls` | `FAC.*` |
| cli.py 428-459 | `netpanel.serve` (panel --web --network), `adminpanel` (admin, admin-feed), `FA.init` (admin init), `sessions.run_console` / `sessionui.main` (session), `netpanel.access` (panel-code), `client.main` (ls6t client) | steps 5-7, 10 |
| mcp_server.py 410 | `netpanel.access()` (panel_access) | `lab_translator.netpanel.access(FAC.live_dir(), code_file)` |
| webpanel.py | `http_util as HU` (Handler, key_of, local_host_ok, key_ok, LOCAL_HOSTS) | `lab_translator.web` |
| tests: test_cache_failures, test_io_and_profile_perf (`policy_log`), test_video_and_policy_perf (policy cache) | `FA.init`, `load_policy`, `save_policy`, `clear_policy_cache`, `policy_log`, `policy_path` | the facade / `FAC` |

**The session wrappers** (sessions.py `_t_*`, 17) against the MCP server's tools of the same name:

| Wrapper | Differs from the MCP tool | To do in step 4 |
|---|---|---|
| pair | labt adds it | none |
| study_format, validate_studies, references, confirm, jobs, reanalyse, get_file | docstrings only ("this account's"); jobs and requests are this account's already (api filters in user mode; each account's requests in its own LS6T_OUT) | none; check the docstrings read well for a user |
| run_studies, study_status | the wait capped at 40 s (TOOL_WAIT_S: labt-client gives up after 70 s), the MCP tool's at 50 s | cap at 40 s while `sessions.active()` |
| measure_spectrum, calibrate_si, laser_check | `wait_total_s=40` (the MCP tools wait ~90 s, with progress notices labt's /mcp cannot carry) | `wait_total_s=40` while `sessions.active()` |
| cancel | the same | none |
| instrument | `status` only in a session; the MCP tool has every action | refuse non-status actions to users in `api.instrument` (keyed on `FAC.access()["mode"]`), and in a session |
| get_image | `{"_image", "mime"}`; the MCP tool returns an `Image` | MCPTools passes the server's content through: return the image and a text line |
| panel_access | ls6t's netpanel.access() | labt's `netpanel.access` |
| (not served in a session) | snapshot, spot_status, alignment_status, get_inputs, run_benchmarks, hardware_test | stay out of USER_TOOLS |

USER_TOOLS = study_format, validate_studies, run_studies, measure_spectrum, calibrate_si, laser_check, study_status,
confirm, cancel, jobs, instrument, references, get_file, reanalyse, get_image, panel_access.

**Facility tests** (418 tests in all at the baseline, 2026.12.09.2, all passing):

| File | Goes (labt's machinery) | Stays, rewritten in step 12 (ls6t's use) |
|---|---|---|
| test_facility.py (16) | policy checks, effective limits, permissions plan, admin page over HTTP, admin feed, admin-only writes, usage CSV name | no facility = single mode, modes, user refusals, a user's run keeps its limits and is logged, LS6T_ACCESS lowers rights, the installer's facility step, one bridge folder for every account, reanalyse |
| test_session.py (26) | pairing, one session at a time, admin's end, longest session, the window's logic, console session, the clients (python, stdio, shipped tools, check, pins), refusals, malformed calls, codes | the account's own requests, runs within the session and outliving it, a user sees no other account's details |
| test_netpanel.py (10), test_http_util.py (3), test_client_install.py (6), test_mcpb.py (7) | all (labt runs them) | |
| test_webpanel.py (9) | | all, on `lab_translator.web` |
| test_cache_failures, test_io_and_profile_perf, test_video_and_policy_perf | the policy-cache parts | the rest |

**ls6t specifics found in the inventory** (beyond the white paper's section 5):

- ls6t writes its learned data in the facility folder's root while it runs (whoever measures): xcal.json,
  xcal_pending.json, laser_log.jsonl, si_width.json, spot.json, move_times.json, laser_selected.json,
  last_grating_set.json, labspec_session.json, grating_windows.json, performance.json, video_*.json,
  objective_clearance.json, autofocus_motion.json, background_lines.json, spectro_repeatability.json,
  zero_drift_checks.json, laser_check_ref.json, shutter_*.json(l), alignment_log.jsonl, instrument_log.jsonl,
  warmup_log.jsonl, deploy_log.jsonl, rejected_log.jsonl, qc.json, discovery files, testing\, panel\, the bridge
  folder and instrument.lock. labt's permissions let users write only `live\`: in facility mode these must live in
  `live\` (config.home() -> the facility folder's `live\` for what changes; the profile stays in the root), listed in
  `live_names` so `admin init` moves them on existing PCs. Sent to labt's chat: labt .17 copies an account's live files
  into `live\` at `admin init`, takes patterns (`live_names`, `live_exclude`, `Facility.is_live`) and moves by pattern.
- The session's tools must answer within `lab_translator.sessions.TOOL_WAIT_S` (40 s; labt-client gives up after 70 s).
- conftest.py already sets LS6T_FACILITY="" (no facility folder) for every test.
- Step 2 (2026.12.09.4): `labt_instrument.py` with the limits, kinds, live patterns, the lock holder, STOP, the bridge's
  reach, the lazy tools. In step 3 `config.home()` in facility mode must become `live\` (the profile stays in the root,
  `config.profile_path`), and the bridge folder `live\bridge`: the LabSpec scripts are written again then (step 9).
- Step 3 (2026.12.09.5): facility.py a facade on FAC; on a facility PC config.home() = live\, bridge live\bridge, the
  LabSpec scripts in the folder itself (install_home), the certificate in tls\. Not for the instrument PC until step 9.
  Still ls6t's own until their steps: sessions.py (4), sessionui.py (5), netpanel.py / http_util.py (6), adminpanel.py
  (7), the client (10); `facility.SESSION` and `facility.session()` serve sessions.py until step 4.
- Steps 4-5 (2026.12.09.6): `ls6t session` is labt's Session and window (`facility_session.py`: `_session`, `main`,
  `console`, and `Panel`, ls6t's rows Laser / Set-up / Bridge, the question with No / Yes when it was asked in an
  answer-file window, STOP, all from the operator panel's state). sessions.py and sessionui.py deleted. api.start:
  labt's `check_request` (no unsupervised runs: a request must end within the session), `req["session"]` = {id,
  started_at, user, pid}, `note_request`; `instrument` other than status refused for a user or in a session;
  mcp_server waits capped at TOOL_WAIT_S in a session; get_image the image plus a line of text; panel_access labt's
  `panel_link`. runner_core and the admin page read labt's `live\session.json` and write `session_end.json`.
  `labt_instrument._LazyTools.list()` gives the session's chat the waits as capped (40 s) and SESSION_NOTES ("in a
  facility session only action 'status'", "this account's requests only"): the old session's own descriptions said
  so. client_tools.json regenerated from it, and sent to labt's chat as client_tools/ls6t.json (feedback item 7).
  Installer fix: winsetup.facility_acls read the old step key 'rc' (labt's steps are {cmd, exit|error}): a KeyError on
  Windows, the setup step failed, the installer exited 2 (CI of .09.5). CI: the dummy session is labt's, its record
  `live\session.json`; the second account may write `live\` but not the folder's root nor the LabSpec scripts.
  For Nicola (paper 5.7): the bridge's own LabSpec cancel window stays beside labt's session window (the operator at
  LabSpec stops there); both STOP the same way (panel.act). Not for the instrument PC until step 9.
- Step 6 (2026.12.09.9, labt .22): the network on labt. webpanel.NetPanel is ls6t's browser panel for labt's
  server (a session's, or `ls6t panel --web --network`); web.json and the codes in live\\ (facility) or home\\panel;
  netpanel.py and http_util.py deleted, the local panel and the admin page on lab_translator.web. The answer names its
  question as `<request>#<seq>` until labt passes the body on (feedback item 8).

**Section 11 (labt's request machinery, optional):** parts 1-3 adopted in 2026.12.10.8 (the runner's start, the
setup's helpers, the instrument lock with ls6t's queue and its direct actions). Parts 4-5 not adopted, on purpose (labt agrees: white paper 11.2, 11.4, labt 2026.12.10.9):
- *The request folder* (`requests.RequestStore`): ls6t's folders already carry its own names that every tool, the
  panels, reanalysis, the bench and 166 procedure tests read (`<study>/<study>.json`, the `cancel` file, `runner.json`
  with the runner.log age); labt's would rename them (`result.json`, `cancel.json`) for no change a user sees. Worth
  doing only with a reason (a shared tool that reads any translator's requests).
- *The go-ahead* (`goahead`): ls6t's question is asked by the bridge inside LabSpec (its dialog, or the non-blocking
  window that reads the answer file with its seq), because the operator answers at LabSpec; the chat, the panels and
  the session window already answer the question that is still waiting (its seq: feedback item 8). labt's go-ahead
  is a question in the request folder that Python waits on: adopting it would move the question out of LabSpec.
  2026.12.09.10 (labt .24): labt passes the body on and returns the panel's reply; the seq is sent in its own key, and
  the session window's clicks carry the question it showed.
- Step 7 (2026.12.10.1): `ls6t admin` / `admin-feed` are labt's page and feed on FAC; adminpanel.py deleted. The For users
  section links labt-client (ls6t's own client until step 10 still pairs). ADMIN_GUIDE describes the old page's sections
  and names: rewritten with the docs in step 11.
- Step 8 (2026.12.10.2): lifecycle.py on labt's; the setup's python\\ls6t-exit ends every ls6t process started before it
  (the session first ends as at End session); a runner takes it as STOP; the stdio MCP server also ends with its parent.
- Step 10 (2026.12.10.5, labt .10.4): ls6t's release builds labt-client-ls6t (job labt-client, client_tools/ls6t.json);
  the old ls6t-client stays for this release (it pairs), removed in the next (planning_log 2026.12.10.5 lists the files).
  Removed in 2026.12.10.6; `ls6t client` says where labt-client is.
