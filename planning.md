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
