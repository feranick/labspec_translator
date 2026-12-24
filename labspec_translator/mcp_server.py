"""mcp_server.py — MCP server: lets LLM-based tools run Raman measurements on a HORIBA instrument through LabSpec 6.

Tools (all JSON):
  study_format      the study format, the profile's choices and limits, the bridge's state. Read it first.
  validate_studies  static checks of {name: study} with time estimates (fix every error before running)
  run_studies       starts a request (one runner process; the instrument does one request at a time)
  measure_spectrum  one spectrum from flat arguments, waiting for it (small local models)
  calibrate_si      a Si calibration from flat arguments, waiting for it
LS6T_TOOLS=measure (ls6t connect APP --tools measure): only the measurement and read-only tools; instrument status.
  study_status      a request's results, or its progress while it runs
  cancel            stops a request (at once between spectra and during moves; an acquisition ends first)
  jobs              recent requests and which one holds the instrument
  instrument        the bridge and the instrument now (status), the discovery dump (discover), resume after a halt
  snapshot          a video frame now, with the laser position marked (optionally with the beam showing)
  alignment_status  per laser: the alignment baseline, the last check, its age
  spot_status       the beam's remembered offsets per objective and laser
  references        spectral corrections, white-light backgrounds, beam offsets, alignment state (read-only)
  spectral_libraries list or search local offline ScienceScripts .h5 Raman spectral libraries (read-only)
  match_spectrum    match a collected study's spectrum against local .h5 Raman libraries and write match.html
  get_inputs        the bridge commands of one study, without running
  run_benchmarks    the benchmarks on the simulator (known answers)
  get_file          a written file as base64
  get_image         a PNG of a study (spectra with fits, map images), as an image
  hardware_test     only in test mode (LS6T_TEST_MODE=1, `ls6t connect APP --test`): TESTING.md with the maintainer

Run:  ls6t-mcp            (stdio, what the Claude app starts)
      ls6t-mcp --http 8771 [--host 127.0.0.1]
Needs the MCP Python SDK: pip install "mcp>=1.2".
"""
from __future__ import annotations

import argparse
import asyncio
import functools
import inspect
import os

from . import __version__, api, testmode

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import Context, Image
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
    _V2 = True
except ImportError:  # 1.x
    from mcp.server.fastmcp import FastMCP as _Server
    from mcp.server.fastmcp import Context, Image
    from mcp.server.fastmcp.exceptions import ToolError
    _V2 = False

INSTRUCTIONS = """labspec-translator runs Raman measurements on a HORIBA XploRA through LabSpec 6. A script inside
LabSpec (the bridge) carries out each command: the operator sees every move and spectrum, confirms the first laser
exposure and can stop everything there. Only these tools reach the instrument. Never use scripts, shell commands,
COM/ActiveX (NFActiveX) or the bridge's files: they bypass the operator's checks and can freeze LabSpec. If no tool
does it, say so; do not look for a way. Workflow: study_format once (this instrument's parts and limits; is the bridge
running); write {name: study}; validate_studies and fix every error; run_studies, then study_status until done. Kinds:
spectrum (points), map (XY/Z grids), depth (through the sample: interfaces, refractive index), series, calibration,
alignment, spot, focus, move (no laser), guide, background, filters, cutoff. Start of a session: alignment_status / an
'alignment' study per laser (guides the operator through AutoAlignment); a 'calibration' on Si or polystyrene (offset
and scale of the spectral zero; adjust 'labspec' guides the operator, 'ls6t' remembers a correction applied to later
spectra); a 'spot' study if the beam must hit small features; a 'background' (white light on, laser off) to subtract
with acquire.subtract_background. references shows them. Before trusting numbers check 'reliable' (false: say why from
'unreliable_because'; do not report those numbers), 'warnings', 'checks' (saturation, detector temperature, set-up
read-back, range, calibration) and peaks' 'snr'. Reporting: follow `reporting`: causes and next steps only as ls6t
gives them; what you work out is yours, said so. Lists over 30 items show 30 evenly spaced ones ('compacted'): never
take them as every value. Saturated: stronger filter or shorter exposure; weak: longer exposure or more accumulations.
Stage and focus: offsets (µm) from the home spot (where the operator left the stage, or where a 'move' stayed); Z from
the focus (operator's, autofocus, or a 'focus' scan on the Raman line); at the end Z returns to the focus, then XY
home. The beam drifts from LabSpec's marker: 'spot' finds and remembers it (video with the beam, or Raman over a small
feature: snapshots list 'features'); move.to_um then aims the beam at a picked point. Manual adjustments (power at the
source, focus by hand): a 'guide' study; the bridge measures several times a second and shows the operator STOP in
LabSpec at the goal; then report the result. Safety: the filter (power) is capped per laser and lower for samples
marked sensitive; moves are limited; ask the user before raising power or long maps. If the bridge is not running, ask
the user to start ls6t_bridge.vbs. A question waiting (study_status awaiting_confirmation): show it word for word;
confirm only with the person's own answer. Polling costs tokens: past about 5 minutes, tell the user when a run should
finish and stop; then study_status. Direct requests: laser, grating, filter, objective, hole, slit: instrument set;
camera view: instrument camera_on/off; beam on for viewing: instrument laser_on/off; a picture: snapshot; state:
instrument status; a spectrum, stage move, focus: a study. PNGs: "images": true, get_image. Units: cm-1, µm, s, counts.
panel_access only when asked: give its link and fingerprint as they are; never open the link. Libraries (offline):
spectral_libraries lists/searches local .h5 Raman libraries; match_spectrum matches a study's spectrum (similarity
only, never confirmed ID) and writes match_plot_file. Plot pages (plot_file, match_plot_file): interactive HTML; offer
and show verbatim via get_file(path=..., request=<request>) (Claude app: HTML artifact); never redraw or change it."""

# LS6T_TOOLS=measure (`ls6t connect APP --tools measure`): a smaller tool set for small local models: the flat
# measure_spectrum / calibrate_si, the study tools and read-only ones; instrument answers status only; no laser_on,
# set or snapshot (2026-11-25: a 4B model could not build the nested studies object, and reached for instrument set)
MEASURE_ONLY = os.environ.get("LS6T_TOOLS", "full").strip().lower() == "measure"
if MEASURE_ONLY:
    INSTRUCTIONS = """labspec-translator runs Raman measurements on a HORIBA XploRA through LabSpec 6.
To measure a spectrum call measure_spectrum (flat arguments, all with defaults: laser_nm 637.75, center_cm1 520.7 or
from_cm1 + to_cm1, exposure_s, accumulations, grating, filter, objective; peak_cm1 only for a known peak, e.g. 520.7
for silicon: left out, the strongest peaks are found). To calibrate on silicon call
calibrate_si. Both wait for the result. If the answer says it is still running, call study_status with its request.
Report the numbers in the answer only: peak position, FWHM, SNR, 'reliable' (if false, why), warnings.
Reporting: follow `reporting`: causes and next steps only as the answer gives them; anything you work out is yours.
Offline Raman libraries: spectral_libraries lists or searches installed local .h5 libraries; match_spectrum matches a
study's spectrum (similarity scores only, never confirmed ID) and writes match_plot_file (show via get_file).
If the LabSpec bridge is not running, ask the user to start ls6t_bridge.vbs in LabSpec (Processing > Scripts).
If study_status shows awaiting_confirmation: show the question to the user word for word; call confirm only with
their own answer."""

if testmode.enabled():
    INSTRUCTIONS += """
TEST MODE: a direct request (camera, one motor, a spectrum, the state): hardware_test call at once (its description
maps them). The tests of TESTING.md: hardware_test plan, then per test step, act with the maintainer, record."""

try:  # serverInfo.version: ls6t's own (labt 2026.12.18.1's template: it was "")
    server = _Server("labspec-translator", instructions=INSTRUCTIONS, version=__version__)
except TypeError:  # SDK 1.x: FastMCP takes no version; its low-level server does (else it gives mcp's own)
    server = _Server("labspec-translator", instructions=INSTRUCTIONS)
    server._mcp_server.version = __version__

# the tools a facility user's session serves (labt's sessions.MCPTools; `pair` is labt's own): the study tools and the
# read-only ones; not snapshot, spot_status, alignment_status, get_inputs, run_benchmarks, hardware_test (ADOPTING_LABT
# step 4; ls6t's session wrappers served the same set)
USER_TOOLS = ("study_format", "validate_studies", "run_studies", "measure_spectrum", "calibrate_si", "laser_check",
              "study_status", "confirm", "cancel", "jobs", "instrument", "references", "spectral_libraries",
              "match_spectrum", "get_file", "reanalyse", "get_image", "panel_access")


def _errors_said(fn):
    """A tool's failure with its text (SDK 2.x otherwise answers 'Error executing tool X' only)."""
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def awrapper(*a, **k):
            try:
                return await fn(*a, **k)
            except ToolError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ToolError(f"{fn.__name__} failed: {type(exc).__name__}: {exc}"[:2000]) from exc
        return awrapper

    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"{fn.__name__} failed: {type(exc).__name__}: {exc}"[:2000]) from exc
    return wrapper


async def _keepalive(ctx, fn, *a, every_s: float = 5.0, msg=None):
    """Runs a blocking call in a thread and reports progress every few seconds meanwhile, so the app does not give
    up on a call that waits for LabSpec (2026-11-20: a 30.9 s set completed on the instrument, but the app had
    dropped it: 'No client-side handler found')."""
    task = asyncio.ensure_future(asyncio.to_thread(fn, *a))
    waited = 0.0
    while True:
        done, _ = await asyncio.wait({task}, timeout=every_s)
        if done:
            return task.result()
        waited += every_s
        try:
            m = None
            if msg is not None:
                try:
                    m = msg()
                except Exception:  # noqa: BLE001 - only the progress text
                    m = None
            await ctx.report_progress(waited, None, m or f"waiting for LabSpec ({waited:.0f} s)")
        except Exception:  # noqa: BLE001 - no progress token, an older client: the wait goes on
            pass


_tool = server.tool


def _tool_said(*a, **k):
    deco = _tool(*a, **k)
    return lambda fn: deco(_errors_said(fn))


server.tool = _tool_said


def _full_tool(*a, **k):
    """A tool of the full set only (hidden with LS6T_TOOLS=measure)."""
    if MEASURE_ONLY:
        return lambda fn: fn
    return server.tool(*a, **k)


def _flat_wait() -> dict:
    """The flat tools' wait: in a facility session at most sessions.TOOL_WAIT_S (then study_status)."""
    cap = _session_cap()
    return {"wait_total_s": cap} if cap is not None else {}


def _in_session() -> bool:
    """This process serves a facility session (labt's): its tools answer within sessions.TOOL_WAIT_S (40 s;
    labt-client gives up after 70 s, and progress notices do not reach the chat through /mcp)."""
    try:
        from lab_translator import sessions
        s = sessions.active()
        return s is not None and not s.ended
    except ImportError:
        return False


def _session_cap() -> float | None:
    if _in_session():
        from lab_translator.sessions import TOOL_WAIT_S
        return float(TOOL_WAIT_S)
    return None


def _wait(w) -> float:
    cap = _session_cap()
    try:
        w = float(w)
    except (TypeError, ValueError):
        w = 30.0
    return min(max(w, 0.0), cap if cap is not None else 50.0)


# tables the chat sees whole (labt 2026.12.12.6's keep): every row counts and their length does not grow with the
# points. Everything else over 30 items is cut, records too: a map's `spectra` are records with text (files), so
# labt's cut="series" would leave a 441-point map's spectra whole; per-point `warnings` can grow with a map as well.
WHOLE_IN_CHAT = ("peaks", "unreliable_because", "errors", "candidates")


def _compact(out):
    """An answer for the chat with every list over 30 items cut to 30 evenly spaced ones (labt's compact: the first
    and the last among them), said in 'compacted' {path: {shown, of}} and 'compacted_note' with where the full data is;
    WHOLE_IN_CHAT stays whole. A 21 x 21 map's answer listed 441 spectra (about 650 kB; 2026-12-12). The CLI
    (`ls6t status`) answers in full."""
    if not isinstance(out, dict):
        return out
    from lab_translator import compact
    new = compact.answer(out, keep=WHOLE_IN_CHAT)
    if "compacted" in new:
        req = out.get("request") or "<request>"
        new["compacted_note"] += (f" Each study's result in full: {req}/<study>/<study>.json on the instrument PC "
                                  "(get_file reads it); a map's data also in its files.map.")
    return new


@server.tool()
def study_format(kind: str = "") -> dict:
    """The study format (kinds, keys, units, conventions, an example), this instrument's choices and limits from its
    profile, and 'status' (versions, whether the LabSpec bridge is running, which request holds the instrument).
    Optional kind (e.g. 'spectrum' or 'spectrum,map') returns only those kinds and their keys."""
    return api.study_format(kind=kind or None)


@server.tool()
def validate_studies(studies: dict | str) -> dict:
    """Static checks of {name: study}: per study ok, errors (each says the fix), warnings, the time estimate
    (minutes, points, detector windows) and the acquisition range in nm. studies may also be its JSON text."""
    return api.validate(api.coerce_studies(studies, "validate_studies"))


@server.tool()
def run_studies(studies: dict | str, wait_s: float = 45, order: list[str] | None = None) -> dict:
    """Starts a request (validated first) and returns after at most wait_s (<= 50) s: {request, state, done,
    studies: {name: result}, pending, progress: {name: {stage, point, points, eta_min}}, next}. studies is an object
    {name: study} (its JSON text is accepted too). Studies run in the order of the keys; give `order` (every name
    once) when the order matters, since some apps sort an object's keys; the answer's 'studies' lists the order
    used."""
    return _compact(api.run(api.coerce_studies(studies, "run_studies"), _wait(wait_s), order=order))


@server.tool()
async def measure_spectrum(ctx: Context, laser_nm: float = 637.75, center_cm1: float | None = None,
                           from_cm1: float | None = None, to_cm1: float | None = None, exposure_s: float = 1.0,
                           accumulations: int = 2, grating: float = 1200, filter: str | None = None,
                           objective: str = "x100_VIS", peak_cm1: float | None = None,
                           sample: str = "sample", hole_um: float | None = None) -> dict:
    """Measures one Raman spectrum and waits for it (up to about 90 s), returning the result in a few numbers.
    All arguments are optional: laser_nm (638 is taken as 637.75, 785 as 785.04), center_cm1 (one detector window
    centred there) or from_cm1 + to_cm1 (a range), exposure_s, accumulations, grating, filter (never above 10%;
    default the laser's own, else 1%),
    objective, peak_cm1 (the peak to fit, e.g. 520.7 for silicon; left out: the strongest peaks are found), sample
    (its name), hole_um (the confocal hole; left out: 100 at x100, the same as calibrate_si: a calibration holds for
    its own hole). If the answer says it is still running, call study_status with its request."""
    return await _keepalive(ctx, functools.partial(api.measure_spectrum, laser_nm, center_cm1, from_cm1, to_cm1,
                                                   exposure_s, accumulations, grating, filter, objective, peak_cm1,
                                                   sample, hole_um=hole_um, **_flat_wait()), msg=api.flat_progress)


@server.tool()
async def laser_check(ctx: Context, laser_nm: float = 637.75, grating: float = 1200,
                      hole_um: float | None = None, center_cm1: float | None = None) -> dict:
    """A quick laser health check: one short silicon spectrum (the shutter held), compared with the last good state.
    Answers verdict healthy | mode_change | multimode | low_signal with the reasons and what to do next. Use it
    before calibrating, or when results look off. The sample must be the silicon wafer. hole_um: the confocal hole
    (left out: 100 at x100). It measures at the calibration's own window ('window' says which and why), so
    calibrate_si after it needs no spectrometer move; center_cm1 for another window. laser_health.drift_pairs: whether
    the laser is steady enough to start a pair of calibrations for the zero's drift and, if not, what it waits for
    (more healthy checks, until when)."""
    return await _keepalive(ctx, functools.partial(api.laser_check, laser_nm, grating, hole_um=hole_um,
                                                   center_cm1=center_cm1, **_flat_wait()),
                            msg=api.flat_progress)


@server.tool()
async def calibrate_si(ctx: Context, laser_nm: float = 637.75, grating: float = 1200, repeats: int = 5,
                       center_cm1: float | None = None, from_cm1: float | None = None,
                       to_cm1: float | None = None, hole_um: float | None = None,
                       refocus: bool = False) -> dict:
    """Calibrates the spectral zero on silicon (520.7 cm-1) for this laser and grating and waits for it (up to about
    90 s; then call study_status with its request): ls6t then corrects later spectra. All arguments optional
    (laser_nm 638 is taken as 637.75). To measure later at another window, give the same center_cm1 (or from_cm1 and
    to_cm1) here: the zero differs between windows. The correction holds for its objective and confocal hole only:
    hole_um (left out: 100 at x100); measure with the same hole (measure_spectrum uses the same default).
    refocus=True runs a Raman focus scan before the calibration repeats."""
    return await _keepalive(ctx, functools.partial(api.calibrate_si, laser_nm, grating, repeats,
                                                   center_cm1=center_cm1, from_cm1=from_cm1, to_cm1=to_cm1,
                                                   hole_um=hole_um, refocus=refocus, **_flat_wait()),
                            msg=api.flat_progress)


@server.tool()
def study_status(request: str, wait_s: float = 30) -> dict:
    """A request's results and the progress of its unfinished studies, after waiting up to wait_s (<= 50) s for it
    to finish."""
    return _compact(api.status(request, _wait(wait_s)))


@server.tool()
def cancel(request: str) -> dict:
    """Stops a request: no further spectrum, point or study starts, and a move or wait in progress stops. An
    acquisition LabSpec is in the middle of ends first (on this instrument LabSpec returns from it only when it is
    done): a STOP during the last one leaves complete results, and the result says so (stop_came_late). Partial
    results stay (marked unreliable, complete: false)."""
    return api.cancel(request)


@server.tool()
def jobs(limit: int = 20, active: bool = False) -> dict:
    """Recent requests with their state, and the request that holds the instrument now (if any)."""
    return api.jobs(limit, active)


@_full_tool()
async def instrument(ctx: Context, action: str = "status", camera: str | int | None = None,
                     setup: dict | None = None, seconds: float | None = None, um: float | None = None) -> dict:
    """status: the bridge's version and the instrument's state now (laser, grating, filter, objective, stage,
    detector temperature, live_video, the active camera, laser_open). set: change the set-up now without
    measuring, setup {laser_nm, grating, filter, objective, hole_um, slit_um, illumination} (any of them, named as
    people say them: objective "x100", filter "10%", illumination "bright" or "dark": set even when LabSpec already
    shows it, since LabSpec has shown bright field with the light in dark field; it is set again by itself after an
    objective change or a video restart); the filter stays within the caps; the objective turret is manual on
    this instrument: LabSpec asks the operator to change the lens by hand and confirm (LabSpec's objective is a
    record, not a reading: say so when it matters); a refused request changes nothing; each move waits for its motor;
    nothing fires the laser; returns what LabSpec read back. laser_on (seconds, up to the
    profile's limit; default 30): the laser shutter open so the beam shows on the camera, after the operator's Yes
    in LabSpec; the bridge closes it when the time is up, at laser_off, at a halt, or before any other command.
    laser_off. shutter_verify (Si under the objective, in focus): proves the laser shutter blocks the laser; with
    setup {laser_nm, filter...} that set-up is set first, so the laser verified is the one asked for. camera_on / camera_off (camera: a number, or a name in study_format's profile.cameras such as
    "top"; none: the active one): LabSpec's live view; for a picture use snapshot. Another camera than the
    active one is switched only where the profile allows it (a video restart, checked); otherwise, and whenever an
    answer refuses, it says what the operator does: relay it, do not retry. end_bridge: ends the bridge cleanly
    (before the operator uses LabSpec's video buttons, which end a running script); a person starts it again.
    video_scale (um = the stage move in µm; default 0.4 x the field's smaller side, ~23 µm with the x100, ~240
    with the x10; over half the field's width or height refused; a result whose pixel aspect or rotation disagrees
    with another objective on the same camera is stored but flagged in 'warnings'; no laser; a lit view with visible structure): measures the video's µm per pixel and axis
    directions for the objective and camera in use, used by every snapshot after. clearance: with the operator at
    the instrument, a flat sample under the objective in use: the operator focuses, then moves Z by hand to the
    closest safe gap; stored per objective, ls6t then never moves toward the sample past half of it (Z returns to
    the focus).
    discover: runs the discovery
    and proposes a machine profile (a person applies it). resume: asks the operator to lift a halt. last_error:
    LabSpec's last error. calibration: LabSpec's spectrometer calibration per grating (read only). autocal_info:
    LabSpec's AutoCalibration script(s) here and whether they can run unattended (nothing runs)."""
    return await _keepalive(ctx, api.instrument, action, camera, setup, seconds, um)


if MEASURE_ONLY:
    @server.tool(name="instrument")
    async def instrument_status(ctx: Context, action: str = "status") -> dict:
        """The instrument now (status), LabSpec's last error (last_error), ask the operator to lift a halt (resume),
        or close the laser shutter and release ls6t's hold (laser_off: it only closes, never fires). Nothing else
        here: spectra and calibrations are measure_spectrum and calibrate_si."""
        if action not in ("status", "last_error", "resume", "laser_off"):
            api.log_rejected("instrument", {"action": action}, "not in the measure-only tool set")
            return {"ok": False, "error": f"instrument {action!r} is not available here (measure-only tools): use "
                                          "measure_spectrum or calibrate_si to measure"}
        return await _keepalive(ctx, api.instrument, action, None, None, None, None)


@_full_tool()
def snapshot(with_laser: bool = False, extended: bool = False):
    """A video frame of the sample now, with the laser position marked (red cross), returned as an image plus its
    details (stage position, field of view, files). with_laser: true opens the laser shutter for about a second so
    the beam itself shows (only with the current filter within the profile's caps, after the operator's Yes in
    LabSpec). Use it to check where the beam is before a calibration or a measurement. extended: true takes
    LabSpec's extended video (a wider still image stitched over the area set in LabSpec; the stage moves; only when
    the profile allows it and the operator says Yes; no laser)."""
    import json
    r = api.snapshot(with_laser, extended)
    if not r.get("ok") or not r.get("path"):
        return r
    return [Image(path=r["path"]), json.dumps({k: v for k, v in r.items() if k != "what"}, default=str)]


@server.tool()
def references() -> dict:
    """What ls6t keeps between sessions: the spectral corrections per laser and grating (from 'calibration' with
    adjust 'ls6t'), the white-light backgrounds by name (for acquire.subtract_background), the beam offsets, the
    last alignment check per laser, and the LabSpec configurations a maintainer saved. Read-only."""
    return api.references()


@server.tool()
def spectral_libraries(query: str = "", library: str = "", limit: int = 20) -> dict:
    """List installed local ScienceScripts .h5 Raman spectral libraries (when query is empty), or search them by
    mineral/compound name, ID, formula, collection, source, or laser_nm. Read-only, offline."""
    return api.spectral_libraries(query=query or None, library=library or None, limit=limit)


@server.tool()
def match_spectrum(
    request: str,
    study: str,
    point: int | None = None,
    libraries: list[str] | None = None,
    peaks: list[float] | None = None,
    range_cm1: list[float] | None = None,
    tolerance_cm1: float = 8.0,
    exclusive: bool = True,
    baseline_correct: bool = True,
    baseline_degree: int = 3,
    despike: bool = True,
    mask_laser: bool = True,
    rank_by: str = "auto",
    top_n: int = 10,
    write_plot: bool = True,
) -> dict:
    """Match a collected study's Raman spectrum against installed local ScienceScripts .h5 libraries (peak F1 +
    full-curve HQI, with cosmic-ray despiking and fluorescence baseline removal) and write an interactive overlay
    match.html (`match_plot_file`, served by get_file). Optional `point` selects a point index in a multi-point
    spectrum, series, map, or depth study (default 0). Read-only, offline; scores measure similarity against
    installed libraries only, never a confirmed material identification."""
    return _compact(api.match_spectrum(
        request, study, point=point, libraries=libraries, peaks=peaks, range_cm1=range_cm1,
        tolerance_cm1=tolerance_cm1, exclusive=exclusive, baseline_correct=baseline_correct,
        baseline_degree=baseline_degree, despike=despike, mask_laser=mask_laser,
        rank_by=rank_by, top_n=min(max(int(top_n), 1), 30), write_plot=write_plot,
    ))


@_full_tool()
def spot_status() -> dict:
    """Where the beam is relative to LabSpec's laser marker, remembered per objective and laser: the offset (µm),
    how it was measured, its age and the drift since the first record. Read-only; a 'spot' study measures it."""
    return api.spot_status()


@_full_tool()
def alignment_status() -> dict:
    """Per laser: the fixed alignment settings and the baseline recorded after the last AutoAlignment, the last
    alignment check (time, passed, ratio to baseline) and its age. Read-only: baselines are recorded by the
    maintainer on the command line."""
    return api.alignment_status()


@_full_tool()
def get_inputs(study: dict, name: str = "study") -> dict:
    """The bridge commands one study would send (setup moves, the first points), its range in nm and its time
    estimate, without running anything."""
    return api.inputs(study, name)


if testmode.enabled():
    @server.tool()
    def hardware_test(action: str, step: str | None = None, verb: str | None = None, params: dict | None = None,
                      result: str | None = None, notes: str = "", values: dict | None = None,
                      answers: dict | None = None, who: str = "", timeout_s: float = 120) -> dict:
        """Direct control and the instrument tests of TESTING.md (test mode only). Direct requests, no lookup:
        camera live view: call camera {action: on|off}; laser, grating, filter, objective, hole, slit: call move
        {motor: "filter" (a role, or LabSpec's name), mode: "label"|"value", value: "1%"}; the stage: call move_xy
        {x_um, y_um} (absolute µm; status says where it is) or move {motor: "z", mode: "value", value}; one
        spectrum: call acquire {exposure_s, accumulations, from_nm, to_nm}; the state: call status; a picture:
        the snapshot tool. Use plan / step only to run the numbered tests. Actions:
        plan: every test with its last result and the next one to do. step (step="T3.4"): its instructions, pass
        criteria, the open questions it answers, and how its commands map to these tools. call (verb, params,
        step): one bridge command (ping, status, discover, move {motor, mode: value|label|index, value}, move_xy
        {x_um, y_um}, autofocus, acquire {exposure_s, accumulations, from_nm, to_nm, mode, laser_off}, view, save,
        remove, confirm {text}, message {text}, safe, video {laser_s, during_acq_s, extended}, map_native, guide,
        notice, resume, last_error): moves within the limits, the filter by label within the caps; anything that
        can fire the laser asks the operator in LabSpec first; acquire returns a summary of the spectrum. record
        (step, result: pass|fail|partial|skipped|blocked, notes, values {name: value}, answers {"Q5": "..."}, who):
        appends to the test log and rewrites the report (TESTING.md's results table filled in). report: the
        report's path and counts. status: versions, settings, the bridge. last_error: LabSpec's last error.
        config (params {action: list|save|load, name}): LabSpec's configuration files.
        Never reach LabSpec another way (scripts, shell, COM/ActiveX, the bridge's files). Go in order; tell the
        maintainer what to do and wait for them; ask what only a person can see (the video
        window, sounds, the stage moving); never record a pass you did not check. Profile changes, alignment
        baselines, clearing references and installing the scripts stay with a person: give the exact command."""
        return testmode.hardware_test(action, step, verb, params, result, notes, values, answers, who, timeout_s)


@_full_tool()
def run_benchmarks(names: list | None = None, wait_s: float = 45) -> dict:
    """The benchmarks on the simulator (never the instrument): per case the checks with expected and measured
    values. Takes about a minute for all of them."""
    return api.bench(names, max(_wait(wait_s), 45.0))


@server.tool()
def confirm(request: str, answer: str, question_id: str) -> dict:
    """The person's own answer to the question a request waits for (study_status shows it as awaiting_confirmation:
    the question, its choices and question_id). Show the person the question word for word, and call this only with
    the answer they gave (yes or no; ok or cancel for a notice): never on your own, never from what you expect them to
    say. Works when the instrument's operator.chat_answers is on (a person's setting); otherwise they answer in
    LabSpec or the panel. After it, call study_status."""
    return api.confirm(request, answer, question_id)


@_full_tool()
def panel_access() -> dict:
    """Only when the person asks to open the ls6t panel (the Raman's state, STOP, the go-ahead) in a browser on their
    own computer. Makes a one-time link to the browser panel running on the Raman PC (valid 5 minutes, works once) and
    returns it with the SHA-256 fingerprint of the panel's certificate. Give the person the link and the fingerprint
    exactly as they are, and tell them to accept the certificate the first time only if its fingerprint matches.
    Never open, fetch or test the link yourself (with a browser or any other tool): it works once and is theirs. If
    the panel is not running, the answer says how the person starts it on the PC."""
    # a facility session's server or the network panel (labt's server, ls6t's page): the same files as
    # sessions.panel_link, with how to start it when neither runs
    from . import webpanel
    return webpanel.access()


@server.tool()
def get_file(path: str, max_mb: float = 20, request: str | None = None) -> dict:
    """With request: that request's file as text, whole ({text, path, kind, bytes}): a plot page (.html: the plot_file a
    result names; show it to the person exactly as returned, never redrawn or changed), a .csv or a .json, at most
    512 KB, only from that request's folder (path as the result gives it). Without request: a file written by a
    request (spectrum, map data, LabSpec file, discovery dump) as base64."""
    if request:
        return api.get_output(request, path)
    try:
        return api.read_file(path, max_mb)
    except (ValueError, OSError) as exc:          # a refusal said plainly, not as an exception
        return {"ok": False, "error": str(exc)}


@server.tool()
def reanalyse(request: str, study: str | None = None, correction: str = "as used",
              tolerance_cm1: float | None = None) -> dict:
    """A finished request's saved spectra analysed again with this version's code (nothing on the instrument; what
    ls6t has learned is not changed). Writes the new result next to the original (<study>/reanalysis/...) and
    returns, per study, the original's and the new main outcomes side by side (reliable, positions, bad fits,
    jumps, plateaus, uncertainty) and which changed. correction: "as used" (the run's own zero correction, the
    default: only the code differs) or "current" (the one stored now). Kinds: spectrum, series, calibration (nothing
    stored), ls6t's own maps. tolerance_cm1: the zero tolerance for this re-analysis only (default the profile's
    checks.si_tol_cm1; the stored profile is not changed)."""
    return _compact(api.reanalyse(request, study, correction, tolerance_cm1))


@server.tool()
def get_image(path: str):
    """An image written by a study or a snapshot (results images.<name>.path, a snapshot's frame.marked.png or LabSpec's
    own snapshot files), as an image you can see and show; images over about 1 MB or in other formats come as a
    reduced copy (also saved next to it as <name>.view.png/.jpg)."""
    import json
    data, fmt, info = api.image_for_view(path)
    # the image and a line of text: a facility session passes the server's content through as it is (labt)
    return [Image(data=data, format=fmt), json.dumps({"path": str(path), **(info if isinstance(info, dict) else {})},
                                                     default=str)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--http", type=int, help="serve MCP over streamable HTTP on this port (default: stdio)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--access", choices=["user"], help="facility PC: run as a user whatever the account's rights "
                                                         "(LS6T_ACCESS=user; it only lowers rights)")
    a = ap.parse_args()
    if a.access:
        os.environ["LS6T_ACCESS"] = a.access
    from . import lifecycle
    lifecycle.watch_exit()                      # the setup's request to end (it may not see this process: over SSH)
    if a.http is None:
        lifecycle.watch_parents()               # stdio: end with the app or the SSH connection that started it
        server.run()
    elif _V2:
        server.run(transport="streamable-http", host=a.host, port=a.http)
    else:
        server.settings.host, server.settings.port = a.host, a.http
        server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
