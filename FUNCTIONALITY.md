# labspec-translator (ls6t): what it can do

This is the complete list of functions (the version: `ls6t --version`; changes: [CHANGELOG.md](CHANGELOG.md)). It covers:

- what a study can ask for;
- the tools an LLM sees;
- the commands a person runs;
- what the LabSpec bridge does;
- what ls6t checks and remembers.

How it all fits together: [README.md](README.md). Installation: [INSTALL.md](INSTALL.md). Prompts to try:
[PROMPTS.md](PROMPTS.md). Tests on the instrument:
[TESTING.md](TESTING.md).

Everything below runs on the built-in simulator and is covered by tests and benchmarks. Nothing has run on the
instrument yet: TESTING.md lists what remains to be confirmed there (Q1–Q43).

---

## 1. Measurements and procedures (study kinds)

A request is `{name: study}`; each study has a `kind`.

| Kind | What it does | Main keys | Laser |
|---|---|---|---|
| `spectrum` | One spectrum at the current spot, or one per entry of `points` (offsets in µm) | `setup`, `acquire`, `points`, `focus`, `process` | yes |
| `map` | A grid of spectra: XY maps, line scans, Z stacks, XYZ; on ls6t's point-by-point engine (snake order, checks and autofocus between points, a live map in LabSpec) or LabSpec's own engine (faster for large maps; SWIFT) | `map.x_um / y_um / z_um = [from, to, step]`, `engine`, `swift`, `live_band` (the band LabSpec's live map shows: a peak's name, a wavenumber or a range) | yes |
| `depth` | A depth profile at the current spot: Z steps into the sample; each peak and band against depth; interfaces; depth corrected for the refractive index; a live profile in LabSpec | `depth.from_um, to_um, step_um, refractive_index` | yes |
| `series` | Repeated spectra at one spot (time series); a live profile in LabSpec | `series.count, interval_s` | yes |
| `calibration` | The spectral zero: reference lines (Si, polystyrene, cyclohexane, naphthalene, diamond, or your own) against their true positions; offset, and scale with several lines; `adjust`: `labspec` (the operator corrects LabSpec's zero, ls6t checks again) or `ls6t` (a remembered correction applied to later spectra) | `calibration.reference, lines_cm1, tol_cm1, adjust` | yes |
| `alignment` | Is the system aligned for this laser? The Si reference at fixed settings against the baseline recorded after AutoAlignment; if it fails, the operator is guided through LabSpec's AutoAlignment and the check repeats; then the beam's offset is measured again | `setup.laser_nm`; `alignment.guided, focus_guide` | yes |
| `focus` | Focus by the Raman signal: Z steps around the focus, a Gaussian through the best; the focus found serves the rest of the request | `focus.scan.range_um, step_um, line_cm1, exposure_s` | yes |
| `spot` | Where the beam really is relative to LabSpec's marker, remembered per objective and laser: a video frame with the beam (shutter, or during an acquisition), or the Raman signal while scanning over a small feature | `spot.method, feature_um, range_um, step_um, line_cm1` | yes |
| `move` | The stage to an offset, or the beam onto a point picked in a snapshot (`to_um`); Z to an offset from the focus; a video snapshot; `stay` makes it the new home spot | `move.x_um, y_um / to_um, dz_um, stay, snapshot` | no |
| `guide` | A manual adjustment with live feedback: the operator turns something (power at the source, focus by hand) while the bridge measures several times a second; LabSpec shows the signal and **STOP** when the goal is met (`reach`, `drop`, or `maximize`: just past the best) | `guide.instruction, mode, target, line_cm1, exposure_s, max_s` | yes |
| `background` | A white-light background: white light on, laser off (shutter closed by the bridge, or blocked by the operator); stored by name | `background.name, laser_off`; `acquire` as for the spectra to correct | no (blocked) |
| `filters` | Each filter's real transmission: one line (Si) through every filter within the caps, strongest first, exposure scaled; flags filters off nominal (`performance.filters_tol`); proposes the profile change (a person applies it); remembered per laser | `filters.line_cm1, window_cm1, labels, exposure_s, max_exposure_s` (no `setup.filter`) | yes |
| `cutoff` | Where the edge filter lets light through: 10/50/90 % points (`usable_from_cm1`) from a spectrum across the laser line, with the white light (laser off) or the sample's background; remembered per laser and grating; later ranges below it are warned | `cutoff.from_cm1, to_cm1, light, laser_off, plateau_cm1` | white: no; laser: yes |

### Options any measuring study can use

| Key | What it does |
|---|---|
| `setup` | Laser, grating, filter (laser power), objective, confocal hole, slit; each move read back |
| `acquire` | Range in cm⁻¹ (extended range: LabSpec stitches windows) or one window (the spectrometer moved to its centre and read back; the first spectrum checked against the grating and centre asked); exposure (or auto-exposure to a target); accumulations; spike removal; dark correction; `subtract_background` (a stored white-light background) |
| `focus` | LabSpec autofocus (`laser`, `raman`, `video`) or ls6t's own: `scan` (the Raman line's signal) or `camera` (the top camera's sharpness under white light, no laser; refused on a featureless view), before the first point and every N points; `dz_um` (an offset from the focus) |
| `process` | Polynomial baseline; peak fits (pseudo-Voigt, Lorentz, Gauss) by name and position, or the N strongest peaks found; band integrals |
| `expect` | Expected values (any result path) with tolerances, checked after the run |
| `video` | Video frames before and/or after the measurement with the laser position marked; optionally with the beam showing |
| `images` | PNG plots: spectra with fits, map images per peak and band, depth profiles |
| `sample` | Name and notes (into the LabSpec file); `sensitive` lowers the power cap |
| `save_native` | LabSpec also saves its own `.l6s` files (default on) |

---

## 2. Tools an LLM sees (MCP server `ls6t-mcp`)

| Tool | What it does |
|---|---|
| `study_format` | The study format, this instrument's lasers, gratings, filters, objectives and limits, and the bridge's state. Read first |
| `validate_studies` | Static checks of a request with time estimates; every error says the fix |
| `run_studies` | Starts a request; returns results, or progress with an ETA, within 50 s (`studies` may also be its JSON text; a single unnamed study is accepted) |
| `measure_spectrum` | One spectrum from flat arguments (laser_nm snapped to the instrument's: 638 → 637.75; a centre or from/to; exposure, accumulations, grating, filter, objective, the peak to fit), waiting up to ~90 s (`LS6T_FLAT_WAIT_S`), then its request to poll with `study_status`; a short answer (for small local models). With the shutter held (the 637.75 nm laser), about 40 s more per request for the laser to settle after the shutter opens |
| `calibrate_si` | A Si calibration from flat arguments (laser, grating, repeats), waiting up to ~5 min |
| `laser_check` | A quick laser health check on Si (verdict healthy / mode_change / multimode / low_signal), at the calibration's own window when the laser line fits in it (else 260 cm-1; `window` says which and why), so `calibrate_si` after it needs no spectrometer move. `laser_health.drift_pairs`: steady enough to start a pair of calibrations for the zero's drift (by default 3 healthy checks at this window within 30 min, spanning 10 min, the laser line within the landing threshold; profile `checks.drift_pairs`), else what it waits for (`needs`, `ready_from`, `restarted_because`), and whether a calibration now pairs with the last one (`calibration_now_pairs_with_last`) |
| `study_status` | A request's results, or its progress |
| `cancel` | Stops a request: the acquisition or move in progress stops |
| `reanalyse` | A finished request's saved spectra analysed again with this version (nothing on the instrument, learned data unchanged); the new result next to the original, both outcomes side by side; correction "as used" (default) or "current" |
| `jobs` | Recent requests, and which one holds the instrument |
| `instrument` | `status` (bridge and instrument now, with LabSpec's last error and whether the live camera view is on), `laser_on` / `laser_off` (the laser shutter open for viewing, at most `limits.max_laser_on_s`, which limits only this, not measurements: each study's result gives its own `laser_on_s`, after the operator's Yes; closed by the bridge when the time is up, at a halt, or before any other command), `calibration` (LabSpec's spectrometer calibration per grating, read only), `autocal_info` / `autocal_run` (LabSpec's AutoCalibration script: can it run unattended; run it once after the operator's Yes), `shutter_test` (the laser shutter's moves against the real-time display, the operator answering), `set` (laser, grating, filter, objective, hole, slit, illumination (bright / dark field, set again after an objective change or a video restart) now, without measuring: filter within the caps, the objective after the operator's Yes, without LabSpec asking again, read-back), `camera_on` / `camera_off` (LabSpec's live view; `camera` by name from the profile's `video.cameras`, e.g. "top", or number), `video_scale` (the video's µm per pixel and axis directions for the current objective and camera, measured with two known stage moves; no laser; snapshots use it), `clearance` (with the operator: the objective's closest safe gap on a flat sample, moved to by hand; stored per objective, ls6t then never moves toward the sample past half of it), `discover` (proposes a machine profile), `resume` (after an operator halt), `last_error` |
| `snapshot` | A video frame now, returned as an image, the same way up and in the same colours as LabSpec's, in stage µm (the objective's field or its measured scale): the beam's position marked (labelled assumed until a `spot` study measured it), small features numbered (none on a black frame); `with_laser` shows the beam and measures its offset; `extended` takes LabSpec's extended video (a stitched still over the area set in LabSpec; the stage moves; only when the profile allows it, after the operator's Yes) |
| `references` | Spectral corrections, white-light backgrounds, beam offsets, alignment state and saved LabSpec configurations (read-only) |
| `hardware_test` | Only in test mode (`ls6t connect APP --test`): TESTING.md with the maintainer. `plan`, `step`, `call` (one bridge command, with guards and the operator's Yes for the laser), `record`, `report`, `status`, `last_error`, `config` |
| `spot_status` | The beam's remembered offsets, their age and drift (read-only) |
| `alignment_status` | Per laser: the alignment baseline, the last check and its age (read-only) |
| `get_inputs` | The bridge commands one study would send, its range and time estimate, without running |
| `run_benchmarks` | The benchmarks on the simulator |
| `get_file` | A file of a request (spectrum, map data, LabSpec file) as base64 |
| `get_image` | A PNG of a study, as an image |
| `confirm` | The person's own answer, given in the chat, to the question a request waits for: `study_status` shows it as `awaiting_confirmation` {question, choices, question_id}; the LLM shows the question word for word and calls `confirm(request, answer, question_id)` only with the person's answer, never on its own. `operator.chat_answers` is on by default (as on phnt; a person can turn it off); only the request holding the instrument, only the question still waiting; LabSpec's window and the panel still answer too, and the bridge records `answered_in: the chat` |
| `panel_access` | Only when the person asks to open the panel on their own computer: a one-time link (5 min, one use) to the network panel on the PC and the certificate's fingerprint, for the person; the LLM never opens it. If the panel is not running, how to start it |

The server answers the MCP handshake at once. Its instructions tell the LLM the workflow, what to check before
trusting numbers, the safety rules and the polling etiquette.

---

## 3. Commands for a person (`ls6t`, PowerShell)

| Command | What it does |
|---|---|
| `ls6t status [REQUEST] [--wait S]` | Versions, settings, the bridge and the profile; or a request's results |
| `ls6t format` | The study format |
| `ls6t validate FILE` | Static checks and estimates |
| `ls6t run FILE [--wait S]` | Start a request and wait |
| `ls6t inputs FILE NAME` | The commands of one study, without running |
| `ls6t cancel REQUEST` | Stop a request |
| `ls6t reanalyse REQUEST [--study NAME] [--correction "as used"\|current]` | The same as the tool `reanalyse` |
| `ls6t jobs [--limit N] [--active]` | Recent requests |
| `ls6t bench [NAMES]` | The benchmarks on the simulator |
| `ls6t instrument status / discover / resume / last-error` | The instrument now; the discovery; lift a halt; LabSpec's last error (`GetLastErrorInfo`) |
| `ls6t instrument set [--laser-nm --grating --filter --objective --hole --slit]` | Change the set-up now, without measuring |
| `ls6t instrument snapshot [--laser / --extended]` | A video frame with the beam marked; `--extended`: LabSpec's extended video |
| `ls6t instrument video-scale [--um <move µm>]` | Measure the video's µm per pixel and directions for the current objective (stage moves +X and +Y, 0.4 x the field's smaller side by default, then back; flags a result unlike the same camera's other objectives) |
| `ls6t instrument clearance` | With the operator: focus on a flat sample, then Z by hand to the closest safe gap; the objective's clearance stored and used as a limit toward the sample (Z back to the focus) |
| `ls6t instrument shutter-verify [--seconds S] [--repeats N] [--burst-seconds S2]` | The spectral proof that the laser shutter blocks the current laser (Si in focus: a reference, then the same with the shutter closed; several closed spectra judged on the worst: at most `shutter.max_leak_frac`, 0.5 %, of the open signal may pass; every attempt and the leaks are recorded; `--burst-seconds` tells a burst per acquisition from a steady leak). Only a pass lets ls6t use the shutter for that laser (laser_off 'shutter', laser_on, snapshots with the laser, spot 'shutter'), for `shutter.verify_max_days`. Maintainer only |
| `ls6t instrument shutter-test [--motor NAME]` | Which move of the laser shutter blocks the beam: by value 0 / 1, by label Off / On, and Off in LabSpec's automatic ShutterMode, each read back, with the operator saying whether the Si line is in LabSpec's real-time display (TESTING T1.2). Maintainer only |
| `ls6t instrument config list / save NAME / load NAME [--show]` | LabSpec's whole configuration as `LS6T_HOME\configs\NAME.ini` (`SaveConfig` / `LoadConfig`); loading asks the operator; `--show` opens LabSpec's dialog. Maintainer only |
| `ls6t bridge install [--dest DIR]` | Write the LabSpec scripts for this PC: the bridge, the discovery, and the optional script-motor logger |
| `ls6t bridge call VERB key=value ... [--laser]` | One bridge command, for the maintainer's tests |
| `ls6t profile qc [FOLDER]` | HORIBA's QC reports (cut-off, laser power, axial and spectral resolution) kept as references (the folder is found on any fixed drive; the answer says which); a laser's cut-off then warns ranges below it |
| `ls6t profile ics` | Where LabSpec has an ICS correction (grating@laser); ls6t turns ICS off elsewhere, so LabSpec's Error 2070 dialog does not stop acquisitions |
| `ls6t profile ini [FILE]` | What LabSpec's own configuration (`OLConfig.ini`) says: the instrument, cameras (names, numbers, models), objectives (NA, field of view), every motor and its positions. Profiles made from discovery take the camera names and objectives from it |
| `ls6t profile show / default / propose / import FILE / set KEY VALUE` | The machine profile: view, create, propose one from the bridge's inventory (`profile.proposed.json`), import the edited proposal (checked, marked reviewed), change one value. Until a person does, the profile is built automatically from the inventory the bridge records when it starts (lasers capped at 10 %, no laser shutter). On the instrument the laser fires only with a reviewed profile (every laser's nm, max_filter_pct and power_mw) |
| `ls6t alignment status` / `record REQUEST [--study] [--attempt]` | Alignment state; record a baseline after AutoAlignment (person only) |
| `ls6t spot status / forget [--objective --laser]` | The beam's offsets |
| `ls6t references show / clear correction [LASER@GRATING] / clear background NAME / clear spot` | Everything ls6t remembers between sessions |
| `ls6t connect check [APP]` | Start each app's ls6t entry as the app would (stdio handshake): its tools and start-up time, or the error |
| `ls6t connect [APP... --sim --remove]` | Which LLM apps are on the PC and which run ls6t; add or remove the MCP server in the Claude desktop app (`claude`), the ChatGPT desktop app / Codex (`codex`), Gemini CLI (`gemini`), Cursor (`cursor`), Claude Code (`claudecode`), GitHub Copilot (`copilot`), Windsurf (`windsurf`), LM Studio (`lmstudio`), LM Studio Bionic (`bionic`), or every app found (`auto`) |
| `ls6t test plan / step ID / record ID RESULT / report` | TESTING.md's tests: progress, one test, recording a result and answers, the filled-in results table (`LS6T_HOME\testing`) |
| `ls6t panel --web [--port N] [--no-browser]` | The operator panel in a web browser, on this PC: a small server (standard library) on 127.0.0.1 only, serving one page: the instrument's state live (polled about once a second), the current request (state, study, stage, point, elapsed), STOP (as `ls6t cancel`), and the operator's question when a request waits for one, with "No, do not run" and "Yes, go ahead" well apart (answerable there only with `operator.panel_answers`, a person's setting; LabSpec then shows the question in a non-blocking window, and closing it answers No). Every request must carry the random key in the address (new at each start) and a Host of localhost / 127.0.0.1; anything else gets 403. The console window keeps it running and prints the address |
| `ls6t panel --web --network [--network-port N] [--network-host NAME]` | The local panel as above, and the same page for other computers over HTTPS on all interfaces (port 8643): a self-signed EC P-256 certificate for the PC's names in `<home>/panel/tls` (or a person's own `cert.pem` + `key.pem` there). Opened there with a one-time link (`panel_access` / `ls6t panel-code`): a valid code sets a session cookie (Secure, HttpOnly, SameSite=Lax; 12 h or until restart) and redirects to `/`; a used, expired or wrong code waits 1 s and gets 403. Without a session everything is 401; POSTs need the header `X-Ls6t: 1`; the Host must name this PC. `<home>/panel/web.json` says it runs and where. The Windows firewall must allow the port once (the command is printed) |
| `ls6t session [--no-window] [--port N] [--network-host NAME]` | A facility session at the Raman (user-mode step 2), as the logged-in Windows user: refused when the account is not allowed, the policy is missing, or another account has the Raman (its session or request: who, until when). Serves on the network panel's port and certificate the panel and `/mcp` (MCP over Streamable HTTP, JSON responses; bearer token from `pair`). The window: the line to type in the chat (address, one-time code, certificate digits; Copy, New code, QR), the live panel with Yes/No and STOP, End session. Ends at End session, by the admin, at the longest session (held while the account's request runs, then 30 min), or when its process ends; usage lines per session |
| `ls6t client` (`python -m labspec_translator.client`, no packages); `ls6t-client.mcpb` / `ls6t-client.js` (Node, no packages; `mcpb/server/index.js`, built by `installer/build_mcpb.py`) | The session's client for a chat app (stdio MCP server; the same client in Python and in Node: the .mcpb is the one-click Claude desktop extension, the .js runs in ChatGPT / Codex, Gemini CLI and Bionic with `node`): `pair(address, code, fingerprint)` checks the certificate against the digits before sending the code, keeps the token, the certificate pin and the PC's tool list in `~/.ls6t-client`, then forwards the PC's tools (listed before pairing too: the last list seen, else `client_tools.json`; they answer "pair first"); `check_connection(address)` / `... client check ADDRESS`: the PC's fingerprint and a wrong one refused, no code, nothing sent; a 401 drops the token; refusals give the PC's reason (the network panel answering is named); an unreachable PC is one message |
| `ls6t-client install / uninstall / status [--apps LIST\|all] [--no-copy] [--json] [--home DIR]` (Node client, from 2026.12.03.16); `ls6t-client-setup.exe`, `install-ls6t-client.sh`, `ls6t-client-<computer>` | The client puts itself into the other chat apps (as phnt's): the `ls6t-raman` entry in ChatGPT / Codex (`~/.codex/config.toml`, edited as text: comments and other tables kept), Gemini CLI, LM Studio, LM Studio Bionic (`ng-mcp.json` servers list), Claude Code (`~/.claude.json`) and Cursor; the Claude desktop app only when asked (`--apps claude`: it has the extension, a warning when both). Only its own entry changes; one backup per file (`<file>.ls6t-backup`, never overwritten); writes atomic, mode kept; a file that is not plain JSON is refused and left as it is; `status` names apps whose entry points to a missing program. The program is copied first to `~/.ls6t-client/bin` (the executable, or `ls6t-client.js` with node's path; `--no-copy`: run from where it is). The executable is a Node single executable application (no Node.js needed; `installer/build_client_exe.py`, ad-hoc signed on macOS); the Windows setup (per user, `%LOCALAPPDATA%\Programs\ls6t-client`, no administrator) and the one-line script (SHA-256 checked) install it and run `install` |
| `ls6t admin init [--from DIR]` | Facility mode (user-mode brief, step 1), as Administrator: makes the facility folder (`%ProgramData%\ls6t`, or `LS6T_FACILITY`) with `facility.json` and a policy from the profile (nobody allowed yet; this account in `admins`), and copies this account's profile, learned corrections, references and logs there (nothing overwritten). From then on every account uses that folder for the profile, the instrument lock, the bridge folder and the learned data (`LS6T_HOME` is ignored); requests stay in each account's own folder |
| `ls6t-mcp --access user` (`LS6T_ACCESS=user`) | On a facility PC, this MCP server (or any ls6t process) is a user whatever its account and elevation: its policy applies; no policy, profile or admin-page writes. Only lowers rights (an SSH login is elevated, so this is how user mode is tried from another computer) |
| `ls6t admin [--port N] [--no-browser]` / `--ssh USER@PC` | The facility's admin page, on 127.0.0.1 (random key in the address, Host checked, POSTs need `X-Ls6t: 1`): Limits (the policy's next to the profile's), Defaults, Users (allowed, kinds, unsupervised, longest request and session, lower caps, contact; every account that ran a request is listed), Admins, Session, Usage (filter, CSV), For users (address, port, fingerprint), Changes. Writes need an elevated Administrator (`facility.save_policy`: validated, no limit above the profile's, atomic, logged in `policy_log.jsonl`); accounts in `admins` but not elevated read only; users are refused ("ask the instrument's admin"). `--ssh` serves it on the admin's computer fed by `ls6t admin-feed` on the PC |
| `ls6t panel-code` | A one-time link (8 characters, 5 min, one use, at most 5 wrong tries; only its SHA-256 stored in `<home>/panel/pairing.json`) to the network panel, with the certificate's SHA-256 fingerprint; the same as the MCP tool `panel_access` |
| `ls6t panel --web --ssh USER@PC [--remote-cmd CMD]` | The same page on another computer (a Mac), fed by `ls6t panel-feed` on the PC over one SSH connection (nothing new listens on the PC); reconnects every 5 s when the connection drops and says so on the page |
| `ls6t panel-feed [--interval S]` | What the SSH panel runs on the PC: one JSON line per second with what the page shows; STOP and answers as JSON lines on stdin, each answered by a reply line |
| `ls6t ui [--interval S] [--no-status]` | A window (tkinter) showing the Raman's state, with STOP and the operator's Yes / No (from 2026.12.03.17; while it is open, `<home>/panel/status_window.json` says so and a request asks in LabSpec's non-blocking window, answered there as in the session window; answers recorded as *the ls6t status window*; STOP at once, as `ls6t cancel`; long values wrap): the bridge (running, idle/busy/halted, its command, the heartbeat, the shutter held by ls6t, LabSpec's and the bridge's start, a possible restart), who holds the instrument (a request: its study, stage, point and estimate; or a direct action and its ls6t process), the set-up (laser, grating, filter, objective, hole, slit, stage X/Y/Z, absolute XY and the coordinate frame, detector temperature, laser shutter), the latest spectrum of the running or last request, and the last laser check and held-shutter closure. The set-up is read from the bridge (a quick `status`) only while nothing holds the instrument, or with its button. The installer adds it to the Start menu (*ls6t status panel*; not started at login) |
| `ls6t sim [--seconds S]` | Run the simulator by hand |
| `ls6t-typelib [--path F] [--format text/markdown/json] [--out F] [--list]` | (a separate program, any OS) Read LabSpec's ActiveX type library straight from the file and list every method and property of the installed version; `NEW` marks those not in the 2018 manual, and words of interest are flagged. Read-only: nothing starts or moves |
| `ls6t run-request FOLDER` | What the detached runner runs (internal) |
| `ls6t-setup-<version>.exe` | The Windows installer: per machine (an administrator; from 2026.12.03.10: `C:\Program Files\ls6t`, the facility folder `C:\ProgramData\ls6t` with its permissions, the admins, the firewall rule *ls6t session*, the Start menu for every account with *ls6t admin* for Administrators; a per-user install of an older version removed first), offline, with its own Python; the LabSpec scripts, PATH, Start menu and the installing account's LLM apps found (Claude, Claude Code, ChatGPT / Codex, Gemini CLI, Cursor, GitHub Copilot, Windsurf, LM Studio, LM Studio Bionic); its last page can open prompts to try ([PROMPTS.md](PROMPTS.md)); updates in place; uninstalls keeping the data (INSTALL.md) |

Only the command line can record alignment baselines, change the profile, or clear what is remembered. An LLM can
read them, not change them.

---

## 4. Inside LabSpec (the bridge, protocol 1)

`ls6t_bridge.vbs` runs in LabSpec 6. It carries out only these commands:

| Verb | What it does |
|---|---|
| `ping`, `status` | Version; laser, grating, filter, objective, hole, slit, stage X/Y/Z, detector temperature, exposure, shutter mode, LabSpec's last error |
| `move` | Any motor by value, position label or index, waiting for it with stop checks; read back |
| `move_xy` | The stage in X and Y together |
| `autofocus` | LabSpec's laser, Raman or video autofocus |
| `acquire` | A spectrum (range or one window; exposure or auto-exposure; spike removal; dark); written with LabSpec's acquisition info; optionally saved as `.l6s`; `laser_off` keeps the laser shutter closed (white-light backgrounds) |
| `view` | Live map or profile in LabSpec, growing as points are measured; saved at the end |
| `map_native` | A map on LabSpec's own engine: axes set with `SetMappingParams`, the interface's exposure and accumulations, the spectrometer centred, SWIFT on or off, the spectral image acquired, waited for (or cancelled), written out for ls6t in chunks (`GetValueSimplePart`, `mapping.export_chunk`) or whole, saved as `.l6s` and text |
| `video` | A video frame (cloned from the live video), written for ls6t and saved in LabSpec's image formats; with the laser shutter opened briefly, or half-way through a Raman acquisition, so the beam shows; or LabSpec's extended video (`Video(3)`, no laser) |
| `config` | Save or load LabSpec's configuration file (`SaveConfig` / `LoadConfig`) |
| `last_error` | LabSpec's last error (`GetLastErrorInfo`); also added to every error the bridge reports |
| `camera` | LabSpec's live camera view: `on`, `off`, `status` (optionally the camera's number) |
| `calib_params` | LabSpec's spectrometer calibration per grating, read with `OperVar` (`ACT_INSTRUMENT[AF/BF/Diode/Focal/Angle/Gamma/SpMin/SpMax][i]`) |
| `run_vbs` | One of LabSpec's own scripts (its AutoCalibration), run inside the bridge (ExecuteGlobal); only a .vbs in LabSpec's folder, only when the profile enables it |
| `laser` | `on` (seconds, the shutter motor) / `off`: the laser shutter open in manual mode for viewing; the bridge closes it itself (time up, halt, stop, any other command but quick reads) |
| `labels` | A motor's named positions and the current one (position names are matched to these: `x100` finds `x100_VIS`) |
| `guide` | The fast loop of a guided adjustment: short acquisitions, the line's signal, LabSpec's dialog (or the status bar), STOP |
| `confirm`, `notice` | Yes/No and OK/Cancel questions to the operator |
| `message` | Status-bar messages |
| `save`, `remove` | Save or free a LabSpec data object |
| `safe` | Stop motion and acquisition |
| `resume`, `quit` | Lift a halt (the operator agrees); end the bridge |
| `discover` | (and `ls6t_discover.vbs`) list the motors and positions, read the detector, test file access, the stop window, the stop button and the video; probe the methods outside the 2018 manual (`GetLastErrorInfo`, `GetValueEx`, `GetValueSimplePart` on a scratch spectrum, `GetConfigParam` and its parameters) |

**Reading data.** Arrays are read with `GetValue`, falling back to `GetValueEx` (in the manual, missing from the
installed build) and then `GetValueSimple`; each answer says which worked (`data_via`). A motor position's name past
index 9 is read with `GetValueEx("CurrentPositionName:<motor>")` when available.

**`ls6t_script_motor.vbs`** (optional, TESTING.md T1.4): a virtual script-controlled motor that drives nothing. It
logs every `GetMotorAction` call and answers with `SetMotorInfo`, so the maintainer can record how LabSpec talks to
such a motor before ls6t drives real hardware this way.

**Not used (on purpose):** `SetConfigParam` and `SetScriptPath` change LabSpec's script set-up, whose meaning is not
documented; `SetExtendedVideo` is not in the installed build (the extended video uses the area set in LabSpec).

**The operator stays in charge:**

- closing the bridge's window halts it;
- cancelling an acquisition in LabSpec counts as a stop;
- `instrument end_bridge` ends the bridge cleanly (LabSpec's video buttons end a running script abruptly: end the
  bridge first);
- the first laser exposure of a request needs a Yes.

---

## 5. What ls6t checks

**What makes a result unreliable:**

- saturation;
- a warm detector;
- a set-up move not reached;
- the spectral zero out of tolerance;
- an alignment check below its baseline;
- a stop before the end;
- a guided adjustment that did not reach its goal;
- a background that could not be applied.

**What it warns about:**

- weak or undetected peaks;
- spikes left with spike removal off;
- ranges not covered;
- a missing machine profile;
- stale alignment checks, spectral corrections or beam offsets;
- beam drift;
- a background taken with other settings, or with narrow lines in it;
- the Z direction not stated in the profile.

**Its own analysis.** ls6t computes these itself, from the exported spectra:

- Raman shift from the read-back laser line;
- the spectral correction, when one is remembered;
- background subtraction;
- iterative baseline;
- noise from second differences;
- peak fits with errors and R²;
- bands;
- maps, with summaries;
- depth profiles and interfaces;
- focus curves;
- spot scans;
- video features and the beam spot.

---

## 6. Safety

**Positions:**

- XY moves are offsets from the home spot (where the operator left the stage, or where a `move` chose to stay).
- Z is relative to the focus.
- Absolute stage limits are checked before every move.
- At the end of a normal request, Z returns to the focus first, then XY to home.

**Limits from the machine profile, set by a person:**

- moves (`max_xy_um`, `max_dz_um`);
- laser power: the filter is capped per laser, globally, and lower for sensitive samples;
- exposure, accumulations, points and time;
- the guided loop's time and exposure.

**One request at a time** holds the instrument.

**The bridge runs only the fixed commands above.** Values are checked on both sides, and no code travels.

**Laser shutter.** Opening it for snapshots, or closing it for backgrounds, needs a shutter motor named in the
profile. The shutter mode is restored on every path.

**Laser go-ahead.** Each request that fires the laser asks the operator in LabSpec first (`LS6T_CONFIRM`). On an
enclosure whose interlock turns the laser off with a door open, a person may waive it:
`ls6t profile set safety.interlocked_enclosure true` and `ls6t profile set safety.laser_go_ahead false` (both are
needed). `instrument shutter-verify` then runs without the question too. Every other question stays. LabSpec's
script interface has no interlock call; `motors.safety_shutter` (a "SafetyShutter" motor, if this instrument has
one) is read in `instrument status`. On the XploRA (TESTING T9.26, 30 Nov) no status field changes with the doors open or closed: ls6t cannot see the interlock and relies on the profile. A held shutter has been found closed both after a door test and with nobody at the instrument; it is opened again before the next spectrum (`shutter_hold.found_closed_and_reopened`) and each case is logged with its idle times (`shutter_found_closed.jsonl`).

---

## 7. What ls6t remembers between sessions

| What | Where | Written by | Used for |
|---|---|---|---|
| Machine profile: instrument, limits, timing, video and alignment settings | `LS6T_HOME\profile.json` | a person (`profile propose`, then `profile import`; `profile set`) | everything |
| Alignment baselines and settings per laser | in the profile | a person (`alignment record`) | `alignment` checks |
| Alignment checks | `alignment_log.jsonl` | every `alignment` study | readiness warnings, drift |
| Beam offsets per objective and laser | `spot.json` | `spot` studies, lit snapshots | the marker, `move.to_um` |
| Spectral corrections per laser, grating, objective and confocal hole (from .27.8) | `xcal.json` | `calibration` with `adjust: ls6t` | later spectra's Raman shift |
| Si width per laser, grating and objective | `si_width.json` | stored calibrations, healthy laser checks | the multimode tests at that objective |
| Set-up move durations per motor and direction (the last 5) | `move_times.json` | set-up moves (studies, `instrument set`) | time estimates |
| When ls6t last selected each laser | `laser_selected.json` | laser changes (requests, `instrument set`) | the settling wait (`lasers.<k>.change_settle_s`, 120 s default) before calibrations and laser checks |
| Laser shutter verifications per laser | `shutter_verified.json` | `instrument shutter-verify`, on a pass only | every use of the shutter (refused without a valid record) |
| White-light backgrounds | `backgrounds\` | `background` studies | `acquire.subtract_background` |
| LabSpec configurations | `configs\NAME.ini` | a person (`instrument config save`) | `instrument config load` |
| LabSpec's configuration before a request | `LS6T_OUT\run_...\labspec_before.ini` | requests, with `session.restore_config` | loaded back when the request ends normally |
| Every request: studies, spectra, results, images, LabSpec files | `LS6T_OUT\run_...` | every request | results, `get_file`, `get_image` |

---

## 8. Testing tools

- **Simulator** (`LS6T_MODE=sim`): a simulated LabSpec and XploRA behind the same protocol. It includes:
  - a silicon sample with a graphene flake and a dust particle;
  - a polymer film;
  - a white light;
  - beam offset, misalignment, defocus, spectral scale error, cosmic rays and saturation;
  - an operator who confirms, stops, aborts, runs AutoAlignment or corrects the zero.
- **Benchmarks** (`ls6t bench`, 14 cases with known answers):
  - `si_calibration`, `graphene_map`, `extended_range`, `saturation`, `series`;
  - `guided_focus`, `focus_scan`, `spot_raman`, `spot_video`;
  - `depth_profile`, `calibration_zero`, `white_light`, `native_map`, `operator_stop`.
- **Test suite** (`pytest`, 106 tests), which also checks the LabSpec scripts' structure.
- **Instrument tests** with the maintainer: [TESTING.md](TESTING.md).
