"""reanalysis.py — a finished request's spectra analysed again with this version's code (`reanalyse`).

Nothing touches the instrument. The saved spectra (each study's spectra/p*.txt) are read again and analysed with the
analysis of this version, as the study ran (its kind, set-up, range, peaks). What ls6t has learned is not changed: the
analysis runs against a temporary copy of the instrument's folder (corrections, learned scatter, performance records),
thrown away afterwards. Each new result is written next to the original, in <study>/reanalysis/<version>_<time>/, and
the original result is left as it was.

The zero correction: by default the one the run used (checks.zero.correction_used), so that a change in the code is
what differs; "current" uses the correction stored now. Ages ("4.8 h old") and LabSpec-restart notes are as of now.
Supported kinds: spectrum, series, calibration (nothing is stored), map with ls6t's own points (not LabSpec's native
map). (Nicola, 2026-12-02: T9.51's cases were seen in recorded runs but never on demand: replaying them is the test.)
"""
from __future__ import annotations

import contextlib
import shutil
import tempfile
import time
from pathlib import Path

from . import __version__, config
from .io_util import read_json, write_json

SUPPORTED = ("spectrum", "series", "calibration", "map")
# what an acquisition left in each spectrum's record that the analysis reads back
POINT_KEYS = ("point", "offset", "stage", "file", "native", "t", "exposure_s", "accumulations", "optics_check",
              "t_start", "auto_exposure", "ics", "shutter_hold_after")
# derived from a correction by the analysis itself: dropped when the correction used is given again
DERIVED = ("expected_uncertainty_cm1", "expected_uncertainty_from", "expected_uncertainty_parts", "age_min", "age_h",
           "before_labspec_restart", "labspec_started", "focus_sensitive", "window_distance_nm", "key", "hole_um",
           "objective")


@contextlib.contextmanager
def _sandboxed_home():
    """config.home() (and the simulator's store) pointed at a temporary copy of the instrument's folder: reads see
    what is stored, writes (learned values, records) go to the copy and are dropped."""
    real_home = config.home()
    tmp = Path(tempfile.mkdtemp(prefix="ls6t_reanalysis_"))
    try:
        if real_home.exists():
            for f in real_home.iterdir():
                if f.is_file() and f.suffix in (".json", ".jsonl", ".csv"):
                    shutil.copy2(f, tmp / f.name)
        orig_home, orig_out = config.home, config.out_dir
        out_tmp = tmp / "out"
        out_tmp.mkdir()
        if config.mode() == "sim":                  # the simulator keeps its store under out_dir (sim_<name>)
            for f in config.out_dir().glob("sim_*.json"):
                shutil.copy2(f, out_tmp / f.name)
        config.home = lambda: tmp
        if config.mode() == "sim":
            config.out_dir = lambda: out_tmp
        try:
            yield tmp
        finally:
            config.home, config.out_dir = orig_home, orig_out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@contextlib.contextmanager
def _as_of_run(run_t: float | None, used: dict | None):
    """The correction's age and the LabSpec restart as they were when the request ran (T9.56, 3 Dec: counted to now,
    a re-analysis the next morning added 1.4 cm-1 of drift and turned a reliable run unreliable)."""
    from . import runner_core, xcal
    if not run_t:
        yield
        return
    o_min, o_h, o_ls = xcal.age_min, xcal.age_h, runner_core.labspec_started_time

    def _t(rec):
        try:
            return time.mktime(time.strptime(rec["time"], "%Y-%m-%dT%H:%M:%S"))
        except (KeyError, TypeError, ValueError):
            return None

    def age_min(rec):
        t = _t(rec)
        return None if t is None else (run_t - t) / 60.0

    def age_h(rec):
        t = _t(rec)
        return None if t is None else round((run_t - t) / 3600.0, 1)

    def ls_started():
        u = used or {}
        if u.get("before_labspec_restart") and u.get("labspec_started"):
            try:
                return u["labspec_started"], time.mktime(time.strptime(str(u["labspec_started"])[:19],
                                                                       "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                return u["labspec_started"], None
        return None, None                   # no restart between the correction and the run
    xcal.age_min, xcal.age_h, runner_core.labspec_started_time = age_min, age_h, ls_started
    try:
        yield
    finally:
        xcal.age_min, xcal.age_h, runner_core.labspec_started_time = o_min, o_h, o_ls


def _run_time(folder: Path, st: dict) -> float | None:
    rq = read_json(folder / "request.json", {}) or {}
    for v in (st.get("started"), rq.get("created")):
        try:
            if v:
                return float(v)
        except (TypeError, ValueError):
            continue
    return None


@contextlib.contextmanager
def _correction_as_used(used: dict | None, zero: dict | None = None):
    """xcal.get returns the correction the run used (its own fields, not the derived ones), with what the result
    keeps beside it (its reference line: T9.55, 2 Dec: KeyError 'reference' on every "as used" re-analysis)."""
    from . import xcal
    if not isinstance(used, dict) or used.get("a") is None:
        yield
        return
    corr = {k: v for k, v in used.items() if k not in DERIVED}
    corr.setdefault("reference", (zero or {}).get("reference") or "si")
    if not corr.get("zero_mode"):
        # results before 2026.12.03.3 did not keep it: the run's own result said whether it was missing (T9.56, 3 Dec:
        # "stored before 2026.11.25.13" on a correction from 2 Dec)
        corr["zero_mode"] = ("anchored" if ((corr.get("repeats") or {}).get("anchored_to_laser_line")) else "absolute")
    if not corr.get("lines"):
        # a result from before 2026.12.03.2 keeps no lines: the reference's own (the Raman peaks' move is measured
        # against where they would read)
        corr["lines"] = [{"reference_cm1": v} for v in xcal.REFERENCES.get(str(corr["reference"]).lower(), [])]
    orig = xcal.get

    def _get(*_a, **_k):
        return dict(corr)
    xcal.get = _get
    try:
        yield
    finally:
        xcal.get = orig


ISOLATED_TIMEOUT_S = 900.0


def reanalyse_isolated(folder: Path, study: str | None = None, correction: str = "as used",
                       tolerance_cm1: float | None = None, timeout_s: float = ISOLATED_TIMEOUT_S) -> dict:
    """reanalyse() in a process of its own (audit of 2026-12-03): it swaps module functions for the run's
    (the sandboxed home, the corrections as used, the age at the run) while it works, which must not be seen by the
    other threads of a long-lived server (the session's panel polls the folders every second; two re-analyses at
    once would undo each other's swaps). The child prints its result as one JSON line."""
    import json
    import os
    import subprocess
    import sys
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")             # a session runs under pythonw: the child needs a stdout
    args = json.dumps([str(folder), study, correction, tolerance_cm1])
    code = ("import json, sys; from labspec_translator import reanalysis as R; a = json.loads(sys.argv[1]); "
            "r = R.reanalyse(R.Path(a[0]), a[1], a[2], a[3]); "
            "sys.stdout.write('\\n@@LS6T@@' + json.dumps(r, default=str) + '\\n')")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([p_ for p_ in sys.path if p_] +
                                        ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}       # CREATE_NO_WINDOW
    try:
        p = subprocess.run([str(py), "-c", code, args], capture_output=True, text=True, timeout=timeout_s, env=env,
                           **kw)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"the re-analysis took more than {timeout_s / 60:.0f} min and was stopped"}
    except OSError as exc:
        return {"ok": False, "error": f"the re-analysis could not start ({exc})"}
    out = (p.stdout or "").rsplit("@@LS6T@@", 1)
    if len(out) == 2:
        try:
            return json.loads(out[1])
        except ValueError:
            pass
    tail = ((p.stderr or "").strip().splitlines() or ["no output"])[-1]
    return {"ok": False, "error": f"the re-analysis failed (exit code {p.returncode}): {tail[:500]}"}


def reanalyse(folder: Path, study: str | None = None, correction: str = "as used",
              tolerance_cm1: float | None = None) -> dict:
    from . import profile as P
    from . import runner
    from .analysis import _f
    if correction not in ("as used", "current"):
        return {"ok": False, "error": "correction: 'as used' (the run's own, the default) or 'current'"}
    st = read_json(folder / "state.json", {}) or {}
    if st.get("state") not in runner.FINAL:
        return {"ok": False, "error": f"the request is {st.get('state') or 'not finished'}: re-analyse it once it has "
                                      "ended"}
    studies = read_json(folder / "studies.json", {}) or {}
    names = [study] if study else list(studies)
    if study and study not in studies:
        return {"ok": False, "error": f"no study {study!r} in this request (it has: {', '.join(studies)})"}
    prof = P.load()
    if tolerance_cm1 is not None:
        # this re-analysis only: the stored profile is not changed (Nicola, 2026-12-03: case (b) at 0.5)
        try:
            tv_ = float(tolerance_cm1)
            if tv_ <= 0:
                raise ValueError
        except (TypeError, ValueError):
            return {"ok": False, "error": "tolerance_cm1: a positive number of cm-1"}
        import copy
        prof = copy.deepcopy(prof)
        orig_ = prof["checks"].get("si_tol_cm1")
        prof["checks"]["si_tol_cm1"] = tv_
        prof["checks"]["si_tol_from"] = f"this re-analysis's tolerance_cm1 (the profile's checks.si_tol_cm1 is {orig_:g})"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out: dict = {"ok": True, "request": str(folder), "version": __version__, "correction": correction,
                 "tolerance_cm1": float(prof["checks"]["si_tol_cm1"]),
                 "tolerance_from": prof["checks"].get("si_tol_from") or "profile checks.si_tol_cm1", "studies": {}}
    for name in names:
        res = read_json(folder / name / f"{name}.json", None)
        sdef = studies.get(name) or {}
        kind = (res or {}).get("kind") or sdef.get("kind", "spectrum")
        if not isinstance(res, dict):
            out["studies"][name] = {"skipped": "no result was written for it"}
            continue
        if kind not in SUPPORTED or (kind == "map" and (sdef.get("map") or {}).get("engine") == "native"):
            out["studies"][name] = {"skipped": f"kind {kind!r}{' (native map)' if kind == 'map' else ''}: not "
                                               f"re-analysed (supported: {', '.join(SUPPORTED)}, ls6t's own maps)"}
            continue
        per_point, missing = [], []
        for s in res.get("spectra") or []:
            rec = {k: s.get(k) for k in POINT_KEYS if s.get(k) is not None}
            if not rec.get("file") or not Path(rec["file"]).exists():
                missing.append(s.get("point"))
                continue
            per_point.append(rec)
        if not per_point:
            out["studies"][name] = {"skipped": "its spectra files are not there"}
            continue
        after = ((res.get("setup") or {}).get("after") or {})
        inst = res.get("instrument") or {}
        laser = _f(inst.get("laser_nm")) or _f(after.get("laser_nm"))
        grating = _f(inst.get("grating")) or _f(after.get("grating"))
        rng = res.get("range") or {}
        # a folder of its own, also for re-analyses in the same second (T9.56, 3 Dec: tolerance 3 overwrote 2)
        tag_ = f"{__version__}_{stamp}" + (f"_tol{float(prof['checks']['si_tol_cm1']):g}" if tolerance_cm1 is not None
                                           else "") + ("_current" if correction == "current" else "")
        sd = folder / name / "reanalysis" / tag_
        k_ = 2
        while sd.exists():
            sd = folder / name / "reanalysis" / f"{tag_}_{k_}"
            k_ += 1
        sd.mkdir(parents=True)
        warnings: list = []
        unreliable: list = []
        checks: dict = {}
        if (res.get("checks") or {}).get("grating_changed"):
            checks["grating_changed"] = True
        used = ((res.get("checks") or {}).get("zero") or {}).get("correction_used")
        run_t = _run_time(folder, st) if correction == "as used" else None
        notes = ["what ls6t has learned was not changed (the analysis ran against a temporary copy)",
                 (f"the correction's age and the LabSpec restart as at the run "
                  f"({time.strftime('%Y-%m-%d %H:%M', time.localtime(run_t))}); drift and creep rates as learned now"
                  if run_t else "ages and LabSpec-restart notes as of now (the correction stored now)")]
        if correction == "as used":
            notes.append("the zero correction the run used" if used else
                         "the run used no stored correction: none here either")
        else:
            notes.append("the zero correction stored now (it may differ from the run's)")
        if missing:
            notes.append(f"spectra files missing for points {missing[:10]}: not re-analysed")
        study_def = dict(sdef, kind=kind)
        try:
            zero_ = (res.get("checks") or {}).get("zero") or {}
            with _sandboxed_home(), (_correction_as_used(used, zero_) if correction == "as used"
                                     else contextlib.nullcontext()), _as_of_run(run_t, used):
                if correction == "as used" and not used:
                    from . import xcal
                    with _no_correction(xcal):
                        result = runner.analyse(name, study_def, per_point, prof, laser, rng, sd, warnings,
                                                unreliable, checks, grating=grating, request=str(folder),
                                                objective=after.get("objective"), hole=after.get("hole_um"))
                else:
                    result = runner.analyse(name, study_def, per_point, prof, laser, rng, sd, warnings, unreliable,
                                            checks, grating=grating, request=str(folder),
                                            objective=after.get("objective"), hole=after.get("hole_um"))
        except Exception as exc:  # noqa: BLE001 - said, the original untouched
            out["studies"][name] = {"ok": False, "error": f"the analysis failed: {type(exc).__name__}: {exc}"}
            continue
        result.update(reliable=bool(per_point) and not unreliable, unreliable_because=unreliable,
                      warnings=warnings, checks=checks, kind=kind, sample=res.get("sample"), setup=res.get("setup"),
                      instrument=inst, range=rng, points_measured=len(per_point),
                      reanalysis={"of": str(folder / name / f"{name}.json"), "version": __version__,
                                  "original_version": (res.get("execution") or {}).get("translator"),
                                  "correction": correction, "notes": notes, "time": stamp})
        write_json(sd / f"{name}.json", runner.clean(result) if hasattr(runner, "clean") else result)
        out["studies"][name] = {"result": str(sd / f"{name}.json"), "compare": _compare(res, result),
                                "notes": notes}
    return out


@contextlib.contextmanager
def _no_correction(xcal):
    orig = xcal.get
    xcal.get = lambda *a, **k: None
    try:
        yield
    finally:
        xcal.get = orig


def _summary_of(r: dict) -> dict:
    ck = r.get("checks") or {}
    pk = r.get("peaks_by_name") or {}
    ser = ((r.get("series") or {}).get("summary") or {})
    pos = {k: (ser.get(k) or {}).get("position_cm1", {}).get("mean") if ser.get(k) else (v or {}).get("position_cm1")
           for k, v in pk.items()}
    return {"reliable": r.get("reliable"), "unreliable_because": (r.get("unreliable_because") or [])[:3],
            "positions_cm1": {k: (round(v, 3) if isinstance(v, (int, float)) else v) for k, v in pos.items()},
            # the reasons too, so the comparison is read without fetching the result file (T9.55, 2 Dec)
            "laser_line_bad_fits": ck.get("laser_line_bad_fits") or {},
            "jumps": [j.get("point") for j in ((ck.get("laser_line") or {}).get("jumps") or [])],
            "plateaus": [{k_: p.get(k_) for k_ in ("points", "laser_line_cm1", "step_cm1", "raman_moved_cm1",
                                                   "applied", "residual_cm1", "not_applied_because", "landing",
                                                   "tolerance_cm1")
                          if p.get(k_) is not None}
                         for p in ((ck.get("zero_correction") or {}).get("plateaus") or [])],
            "laser_line_warnings": [w for w in (r.get("warnings") or []) if "laser line" in w or "laser-line" in w],
            "expected_uncertainty_cm1": (((ck.get("zero") or {}).get("correction_used") or {})
                                         .get("expected_uncertainty_cm1")),
            "tolerance_cm1": (ck.get("zero") or {}).get("tolerance_cm1"),
            "zero_uncertain": {str(x.get("point")): x.get("zero_uncertain") for x in (r.get("spectra") or [])
                               if x.get("zero_uncertain")}}


def _compare(old: dict, new: dict) -> dict:
    """The original's and the re-analysis's main outcomes side by side, and which differ."""
    a, b = _summary_of(old), _summary_of(new)
    return {"original": a, "now": b, "changed": [k for k in a if a.get(k) != b.get(k)]}
