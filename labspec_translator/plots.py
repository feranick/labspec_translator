"""plots.py: ls6t's spectra as labt's interactive plot page (one per study) and in labt's view window (labt 2026.12.17.5).

The plot page (lab_translator.plotpage): <request>/<study>/plot.html, written by the runner when a study has spectra,
and named in its result as plot_file (relative to the request's folder; get_file(request=..., path=plot_file) gives it
to the chat, which shows it as it is). One self-contained HTML file: the spectra whole (every point and digit of the
files they come from), a readout, zoom, marks with their differences, peaks above a threshold, the CSV, and a checksum
of its data. The spectra are on the axis ls6t analysed (the Raman shift its peaks are on: <spectrum>.shift.txt, or a
map's <study>_map.npz). At most MAX_SERIES spectra per page (evenly spaced, the first and the last among them), and
fewer when the page would pass what a chat is given (labt's read_output: 512 KB); the page's meta says how many of
how many it shows and where the rest are.

The view window (lab_translator.viewer, `ls6t view`): collect() gives the newest spectrum of the running (or last)
request, from its files only: never the bridge, LabSpec or the instrument. `ls6t ui` stays as it is.
"""
from __future__ import annotations

import time
from pathlib import Path

PAGE_NAME = "plot.html"
MAX_SERIES = 12                       # spectra on one page: a few thousand points each would not fit more
MAX_PAGE_BYTES = 480 * 1024           # under labt's read_output limit (512 KB), with room for the page itself
X_LABEL = "Raman shift (cm-1)"
UNIT = "counts"


def _evenly(n: int, k: int) -> list[int]:
    from lab_translator.compact import evenly
    return evenly(n, k)


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _label(rec: dict, kind: str) -> str:
    p = rec.get("point")
    if kind == "series" and rec.get("t") is not None:
        return f"t {float(rec['t']):g} s (point {p})"
    off = rec.get("offset") or {}
    xy = [(k[:-3], off.get(k)) for k in ("x_um", "y_um", "dz_um") if off.get(k)]
    return f"point {p}" + (" (" + ", ".join(f"{a} {float(v):g}" for a, v in xy) + " um)" if xy else "")


def _from_shift_files(res: dict, kind: str) -> list[dict]:
    """The spectra of a kind that writes <spectrum>.shift.txt (everything but a map): [{name, x, y}]."""
    from . import spectra
    out = []
    for rec in res.get("spectra") or []:
        f = rec.get("file")
        if not f:
            continue
        p = Path(str(f)).with_suffix(".shift.txt")
        if not p.exists():
            continue
        sp = spectra.read(p)
        out.append({"name": _label(rec, kind), "x": [float(v) for v in sp["x"]], "y": [float(v) for v in sp["y"]],
                    "_file": p})
    return out


def _from_map(sd: Path, name: str, kind: str) -> list[dict]:
    """A map's or depth profile's spectra, from <study>_map.npz (one shared Raman-shift axis)."""
    import numpy as np
    npz = sd / f"{name}_map.npz"
    if not npz.exists():
        return []
    with np.load(npz) as d:
        x = [float(v) for v in d["shift_cm1"]]
        spec, idx = d["spectra"], d["index_xyz"]
        xs, ys, zs = (list(d[k]) if k in d.files else [] for k in ("x_um", "y_um", "z_um"))
        out = []
        for i in range(spec.shape[0]):
            ix, iy, iz = (int(v) for v in idx[i])
            if kind == "depth" or (len(xs) <= 1 and len(ys) <= 1):
                where = f"z {float(zs[iz]):g} um" if iz < len(zs) else f"point {i}"
            else:
                where = f"x {float(xs[ix]):g}, y {float(ys[iy]):g} um" + (
                    f", z {float(zs[iz]):g}" if len(zs) > 1 and iz < len(zs) else "")
            out.append({"name": f"point {i} ({where})", "x": x, "y": [_num(v) for v in spec[i]], "_file": npz})
    return out


def study_series(folder: Path, name: str, res: dict) -> list[dict]:
    """Every spectrum of a finished study, as the page's series (with '_file': where each comes from)."""
    kind = str(res.get("kind") or "")
    sd = Path(folder) / name
    if kind in ("map", "depth") or (sd / f"{name}_map.npz").exists():
        got = _from_map(sd, name, kind)
        if got:
            return got
    return _from_shift_files(res, kind)


def _meta(folder: Path, name: str, res: dict, shown: int, total: int, where: str) -> dict:
    setup = res.get("setup") or {}
    inst = res.get("instrument") or {}
    sample = (res.get("sample") or {}).get("name")
    m = {"request": Path(folder).name, "study": name, "kind": res.get("kind"), "sample": sample,
         "laser_nm": setup.get("laser_nm") or inst.get("laser_nm"), "grating": setup.get("grating") or inst.get("grating"),
         "objective": setup.get("objective") or inst.get("objective"), "filter": setup.get("filter") or inst.get("filter"),
         "reliable": res.get("reliable"),
         "spectra": (f"all {total}" if shown == total else
                     f"{shown} of {total}, evenly spaced, the first and the last among them; every one in {where}"),
         "x axis": "the Raman shift ls6t analysed (its peaks in the result are on it)",
         "written": time.strftime("%Y-%m-%d %H:%M:%S")}
    if res.get("reliable") is False and res.get("unreliable_because"):
        m["unreliable_because"] = "; ".join(str(x) for x in res["unreliable_because"])
    return {k: v for k, v in m.items() if v is not None and v != ""}


def write_page(folder, name: str, res: dict | None = None) -> str | None:
    """<request>/<name>/plot.html of a finished study's spectra; returns plot_file (relative to the request's folder)
    or None (no spectra). Never raises for want of spectra; a fault in writing is the caller's to report."""
    from lab_translator import plotpage
    from . import __version__
    from .io_util import read_json
    folder = Path(folder)
    sd = folder / name
    if res is None:
        res = read_json(sd / f"{name}.json") if (sd / f"{name}.json").exists() else None
    if not isinstance(res, dict):
        return None
    allser = study_series(folder, name, res)
    if not allser:
        return None
    total = len(allser)
    where = (f"{name}/{name}_map.npz" if any(str(s["_file"]).endswith(".npz") for s in allser)
             else f"{name}/spectra (the .shift.txt files)")
    title = f"{name}: {(res.get('sample') or {}).get('name') or res.get('kind') or 'spectra'}"
    k = min(MAX_SERIES, total)
    while True:
        pick = [allser[i] for i in _evenly(total, k)]
        ser = [{"name": s["name"], "x": s["x"], "y": s["y"]} for s in pick]
        text = plotpage.html_of(title, UNIT, X_LABEL, ser, _meta(folder, name, res, len(ser), total, where),
                                y_label="Intensity", tool=f"ls6t {__version__}")
        if len(text.encode("utf-8")) <= MAX_PAGE_BYTES or k == 1:
            break
        k = max(1, k * 2 // 3)
    from lab_translator import store
    store.write_text(sd / PAGE_NAME, text)
    return f"{name}/{PAGE_NAME}"


def add_to_result(folder, name: str) -> str | None:
    """The page for a finished study, and plot_file in its result (the runner, after each study). A fault is said in
    the result's warnings, never raised: a missing plot must not fail a measurement."""
    from .io_util import read_json, write_json
    f = Path(folder) / name / f"{name}.json"
    if not f.exists():
        return None
    res = read_json(f)
    if not isinstance(res, dict):
        return None
    try:
        pf = write_page(folder, name, res)
    except Exception as exc:  # noqa: BLE001
        res.setdefault("warnings", []).append(f"the plot page was not written: {type(exc).__name__}: {exc}")
        write_json(f, res)
        return None
    if pf:
        res["plot_file"] = pf
        write_json(f, res)
    return pf


# ============================================================================== the view window (`ls6t view`)
def _laser_of(folder: Path, study: str | None) -> float | None:
    from .io_util import read_json
    studies = read_json(folder / "studies.json", {}) or {}
    for n in ([study] if study else []) + list(studies):
        las = ((studies.get(n) or {}).get("setup") or {}).get("laser_nm")
        if las:
            try:
                return float(las)
            except (TypeError, ValueError):
                return None
    return None


def collect() -> dict:
    """labt's view window's data: the newest spectrum of the running request (else the newest request), from the
    files it wrote. Files only: never the bridge, LabSpec or the instrument."""
    from . import config, runner
    from .status_ui import FINAL, _request_view, _spectrum_xy
    base = config.out_dir()
    runs = sorted(base.glob("run_*"), reverse=True) if base.exists() else []
    folder = None
    for f in runs[:20]:
        if (runner.read_json(f / "state.json", {}) or {}).get("state") not in FINAL:
            folder = f
            break
    if folder is None and runs:
        folder = runs[0]
    if folder is None:
        return {"title": "ls6t: no request yet", "unit": UNIT, "x_label": X_LABEL, "series": [], "points": 0,
                "live": False, "time": time.strftime("%H:%M:%S"), "note": f"no request in {base}"}
    v = _request_view(folder)
    live = v.get("state") not in FINAL and v.get("state") is not None
    study = v.get("study") or (v.get("studies") or [None])[-1]
    out = {"title": f"{folder.name}" + (f" / {study}" if study else ""), "unit": UNIT, "x_label": X_LABEL,
           "series": [], "points": int(v.get("point") or (v.get("points") if not live else 0) or 0), "live": bool(live),
           "time": time.strftime("%H:%M:%S")}
    if v.get("points"):
        out["expected"] = int(v["points"])
    laser = _laser_of(folder, study)
    sp = _spectrum_xy(v["latest_spectrum"], laser) if v.get("latest_spectrum") else None
    if sp:
        out["series"] = [{"name": sp["file"], "x": sp["x"], "y": sp["y"]}]
        out["file"] = v["latest_spectrum"]
        if not laser and sp.get("unit") != "1/cm":        # (to_shift names the unit it converted from)
            out["x_label"] = "wavelength (nm)"
            out["note"] = "the study's laser is not known here: the wavelength as the bridge wrote it"
        out["note"] = (out.get("note", "") + ("; " if out.get("note") else "") +
                       f"the newest spectrum ({sp['time']}), as LabSpec wrote it: before ls6t's analysis").strip("; ")
    else:
        out["note"] = f"{v.get('state') or 'no state'}: no spectrum yet"
    return out
