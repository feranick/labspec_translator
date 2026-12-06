"""reanalysis.py — a finished request's spectra analysed again with this version's code (`reanalyse`).

Nothing touches the instrument. The saved spectra (each study's spectra/p*.txt) are read again and analysed with the
analysis of this version, as the study ran (its kind, set-up, range, peaks). What ls6t has learned is not changed: the
analysis runs in-process inside a thread-safe AnalysisContext whose copy-on-write store overlay captures any writes
(learned scatter, performance records) and discards them afterwards, without mutating module globals or spawning a
child process. Each new result is written next to the original, in <study>/reanalysis/<version>_<time>/, and the
original result is left as it was.

The zero correction: by default the one the run used (checks.zero.correction_used), so that a change in the code is
what differs; "current" uses the correction stored now. Ages ("4.8 h old") and LabSpec-restart notes are as at the run
for "as used", or as of now for "current".
Supported kinds: spectrum, series, calibration (nothing is stored), map with ls6t's own points (not LabSpec's native
map). (Nicola, 2026-12-02: T9.51's cases were seen in recorded runs but never on demand: replaying them is the test.)
"""
from __future__ import annotations

import contextlib
import copy
import time
from pathlib import Path

from . import __version__, store
from .io_util import read_json, write_json

SUPPORTED = ("spectrum", "series", "calibration", "map")
# what an acquisition left in each spectrum's record that the analysis reads back
POINT_KEYS = ("point", "offset", "stage", "file", "native", "t", "exposure_s", "accumulations", "optics_check",
              "t_start", "auto_exposure", "ics", "shutter_hold_after")
# derived from a correction by the analysis itself: dropped when the correction used is given again
DERIVED = ("expected_uncertainty_cm1", "expected_uncertainty_from", "expected_uncertainty_parts", "age_min", "age_h",
           "before_labspec_restart", "labspec_started", "focus_sensitive", "window_distance_nm", "key", "hole_um",
           "objective")


def _run_time(folder: Path, st: dict) -> float | None:
    rq = read_json(folder / "request.json", {}) or {}
    for v in (st.get("started"), rq.get("created")):
        try:
            if v:
                return float(v)
        except (TypeError, ValueError):
            continue
    return None


def _prepare_used_correction(used: dict, zero: dict | None = None) -> dict:
    """Build the correction dict as the run used it (its own fields, not derived ones), with defaults for older
    results that omitted reference, zero_mode, or lines (T9.55/T9.56)."""
    from . import xcal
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
    return corr


def _labspec_started_as_of(used: dict | None) -> tuple[str | None, float | None]:
    u = used or {}
    if u.get("before_labspec_restart") and u.get("labspec_started"):
        try:
            return (
                u["labspec_started"],
                time.mktime(time.strptime(str(u["labspec_started"])[:19], "%Y-%m-%d %H:%M:%S")),
            )
        except ValueError:
            return u["labspec_started"], None
    return None, None


@contextlib.contextmanager
def _as_of_run(run_t: float | None, used: dict | None):
    """The correction's age and the LabSpec restart as they were when the request ran (T9.56, 3 Dec),
    scoped to the current thread/task via AnalysisContext (no module-global swaps)."""
    if not run_t:
        yield
        return
    cur = store.current_context()
    kw = (dict(store_overlay=cur.store_overlay, xcal_override_set=cur.xcal_override_set,
               xcal_override=cur.xcal_override) if cur is not None else {"store_overlay": None})
    with store.analysis_context(**kw, now_ts=run_t, labspec_started_set=True,
                                labspec_started=_labspec_started_as_of(used)):
        yield


def _reanalysis_context(correction: str, used: dict | None, zero: dict | None, run_t: float | None):
    """Per-thread / per-task AnalysisContext for one study re-analysis: in-memory copy-on-write store overlay plus
    optional correction, clock, and LabSpec-start overrides (no global monkey-patching)."""
    kw: dict = {"store_overlay": {}}
    if correction == "as used":
        if not used:
            kw["xcal_override_set"] = True
            kw["xcal_override"] = None
        elif isinstance(used, dict) and used.get("a") is not None:
            kw["xcal_override_set"] = True
            kw["xcal_override"] = _prepare_used_correction(used, zero)
    if run_t:
        kw["now_ts"] = run_t
        kw["labspec_started_set"] = True
        kw["labspec_started"] = _labspec_started_as_of(used)
    return store.analysis_context(**kw)


ISOLATED_TIMEOUT_S = 900.0


def reanalyse_isolated(folder: Path, study: str | None = None, correction: str = "as used",
                       tolerance_cm1: float | None = None, timeout_s: float = ISOLATED_TIMEOUT_S) -> dict:
    """Backward-compatible entry point: reanalyse() is now isolated in-process via thread-safe AnalysisContext
    (no module-global swaps, no child Python process)."""
    del timeout_s
    return reanalyse(folder, study, correction, tolerance_cm1)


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
        # a folder of its own, also for concurrent re-analyses in the same second (T9.56, 3 Dec: tolerance 3 overwrote 2)
        tag_ = f"{__version__}_{stamp}" + (f"_tol{float(prof['checks']['si_tol_cm1']):g}" if tolerance_cm1 is not None
                                           else "") + ("_current" if correction == "current" else "")
        base_re = folder / name / "reanalysis"
        base_re.mkdir(parents=True, exist_ok=True)
        k_ = 1
        while True:
            sd = base_re / (tag_ if k_ == 1 else f"{tag_}_{k_}")
            try:
                sd.mkdir()
                break
            except FileExistsError:
                k_ += 1
        warnings: list = []
        unreliable: list = []
        checks: dict = {}
        if (res.get("checks") or {}).get("grating_changed"):
            checks["grating_changed"] = True
        used = ((res.get("checks") or {}).get("zero") or {}).get("correction_used")
        run_t = _run_time(folder, st) if correction == "as used" else None
        notes = ["what ls6t has learned was not changed (the analysis ran in an isolated in-memory overlay)",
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
            with _reanalysis_context(correction, used, zero_, run_t):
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
