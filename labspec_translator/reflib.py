"""reflib.py — offline Raman spectral-library search and matching on local ScienceScripts .h5 libraries.

Reads consolidated HDF5 libraries built by ScienceScripts (https://github.com/feranick/ScienceScripts):
  - RRUFF Raman (`build_rruff_library.py`: /spectra/<id> with x, y datasets and `peaks` attr/dataset)
  - Open Specy / ROD group libraries (`build_openspecy_library.py --only raman --type raw`,
    `build_rod_library.py`: /spectra/<id> with `peaks`, optional `intensities`, optional `x`, `y`)
  - Flat peaks-only libraries (`--flat`: `peaks_all`, `offsets`, optional `inten_all`, parallel metadata columns)

Strictly offline and read-only: never touches LabSpec, the bridge, the instrument lock, learned data, or the
network. Never imported at `ls6t`, `ls6t-mcp`, or `ls6t session` startup — loaded lazily on demand.

Matching combines two stages on Raman-preprocessed spectra (laser-line masking below 50 cm-1 by default,
cosmic-ray despiking via `spectra.spikes`, and iterative polynomial fluorescence baseline removal via
`spectra.baseline`):
  1. One-to-one closest-pair peak matching (recall and exclusive precision/F1 over observable reference bands).
  2. Full-curve Hit Quality Index (Pearson `hqi` + smoothed 1st-derivative `hqi_deriv` on a uniform Raman-shift grid)
     when libraries store `x`/`y` curves.

Scores measure similarity against the installed local libraries only — never a confirmed material identification.
"""
from __future__ import annotations

import math
import os
import re
import time
from pathlib import Path

import numpy as np

from . import config, plots, spectra

DEFAULT_RANGE_CM1 = (spectra.AUTO_FROM_CM1, 4000.0)
DEFAULT_TOLERANCE_CM1 = 8.0
DEFAULT_FLOOR_FRAC = 0.05
DEFAULT_MIN_PROMINENCE = 0.035
DEFAULT_MIN_SEP_CM1 = 5.0
DEFAULT_MAX_PEAKS = 40
DEFAULT_BASELINE_DEGREE = 3
HQI_EXHAUSTIVE_MAX = 1500      # libraries with <= this many curve entries get full HQI across every entry
HQI_SHORTLIST = 150            # larger libraries shortlist by peak score first, then compute HQI on top candidates
HQI_STEP_CM1 = 1.5
STICK_SIGMA_CM1 = 6.0          # synthetic Gaussian width (cm-1) for peaks-only (--flat) plot overlays
PLOT_OVERLAY_MAX = 3           # top matched references overlaid on match.html beside the measured spectrum
MAX_PLOT_POINTS = 2000
LASER_DIFF_TOL_NM = 15.0       # informational difference threshold (637.75 vs 638 and 785.04 vs 785 are the same)

_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}    # resolved path -> ((size, mtime_ns), loaded library dict)

_LASER_ATTR_KEYS = ("laser_nm", "laser_wavelength", "wavelength", "excitation_nm", "laser")
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")
_NM_TOKEN_RE = re.compile(r"(?:^|[_\-\s])(\d{3,4}(?:\.\d+)?)\s*nm(?:$|[_\-\s])", re.IGNORECASE)


def _h5py():
    try:
        import h5py
    except ImportError as ex:
        raise RuntimeError("h5py is required to read .h5 reference libraries (pip install h5py)") from ex
    return h5py


def _decode(val) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        try:
            return val.decode("utf-8").rstrip("\x00").strip()
        except UnicodeDecodeError:
            return val.decode("latin1").rstrip("\x00").strip()
    if isinstance(val, np.ndarray):
        if val.ndim == 0:
            return _decode(val.item())
        return _decode(val.tolist())
    if isinstance(val, (list, tuple)):
        return _decode(val[0]) if val else ""
    return str(val).rstrip("\x00").strip()


def _parse_laser_nm(val) -> float | None:
    """Parse a Raman excitation laser wavelength in nm (200..2000 nm) from a scalar or string."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, np.integer, np.floating)):
        f = float(val)
        return round(f, 2) if (math.isfinite(f) and 200.0 <= f <= 2000.0) else None
    s = _decode(val)
    if not s:
        return None
    m = _NUM_RE.search(s)
    if not m:
        return None
    try:
        f = float(m.group(1))
    except ValueError:
        return None
    return round(f, 2) if (math.isfinite(f) and 200.0 <= f <= 2000.0) else None


def _laser_from_group_name(gname: str) -> float | None:
    """Fallback excitation wavelength parser for standard RRUFF / Raman group names (e.g. ...__Raman__532__...)."""
    if not gname:
        return None
    parts = [p.strip() for p in re.split(r"__+", gname) if p.strip()]
    for i, tok in enumerate(parts):
        if tok.lower() == "raman" and i + 1 < len(parts):
            v = _parse_laser_nm(parts[i + 1])
            if v is not None:
                return v
    for tok in parts[1:]:
        if re.fullmatch(r"\d{3,4}(?:\.\d+)?(?:nm)?", tok, flags=re.IGNORECASE):
            v = _parse_laser_nm(tok)
            if v is not None and 220.0 <= v <= 1200.0:
                return v
    m = _NM_TOKEN_RE.search(gname)
    if m:
        v = _parse_laser_nm(m.group(1))
        if v is not None and 220.0 <= v <= 1200.0:
            return v
    return None


def _extract_laser_nm(attrs, gname: str = "") -> float | None:
    if attrs is not None:
        for k in _LASER_ATTR_KEYS:
            if k in attrs:
                v = _parse_laser_nm(attrs.get(k))
                if v is not None:
                    return v
        # Case-insensitive fallback on attribute names
        for k in attrs.keys():
            if str(k).lower() in _LASER_ATTR_KEYS:
                v = _parse_laser_nm(attrs.get(k))
                if v is not None:
                    return v
    return _laser_from_group_name(gname)


def _extract_orientation_processing(attrs, gname: str = "") -> tuple[str, str]:
    ori = _decode(attrs.get("orientation", "")) if attrs is not None else ""
    proc = _decode(attrs.get("processing", "")) if attrs is not None else ""
    if (not ori or not proc) and gname:
        tokens = [p.strip() for p in re.split(r"__+", gname) if p.strip()]
        for tok in tokens:
            low = tok.lower()
            if not ori and low in ("oriented", "unoriented", "depolarized"):
                ori = low
            elif not proc and ("raw" in low or "processed" in low) and "raman" in low:
                proc = "processed" if "processed" in low else "raw"
    return ori, proc


def _entry_readable(grp, names=("peaks",)) -> bool:
    for nm in names:
        if nm not in grp:
            continue
        try:
            _ = grp[nm][:1]
        except (OSError, ValueError, KeyError):
            return False
    return True


def _flat_is_flat(f) -> bool:
    if "peaks_all" in f and "offsets" in f:
        return True
    return _decode(f.attrs.get("schema", "")).lower() == "flat"


def _flat_string_col(f, name: str, count: int) -> list[str] | None:
    if name not in f:
        return None
    raw = f[name][:]
    out = [_decode(v) for v in raw]
    return out if len(out) == count else None


def _flat_laser_col(f, count: int) -> list[float | None] | None:
    for k in _LASER_ATTR_KEYS:
        if k in f:
            try:
                raw = f[k][:]
            except (OSError, ValueError, KeyError):
                continue
            if len(raw) == count:
                return [_parse_laser_nm(v) for v in raw]
    return None


def sniff_schema(path: Path) -> str | None:
    """Return 'flat' | 'rruff' | 'library' | None for an HDF5 file."""
    h5py = _h5py()
    try:
        with h5py.File(path, "r") as f:
            if _flat_is_flat(f):
                return "flat"
            if "spectra" not in f:
                return None
            fmt = _decode(f.attrs.get("Format", f.attrs.get("format", ""))).lower()
            if "rruff" in fmt:
                return "rruff"
            sp = f["spectra"]
            for nm in list(sp.keys())[:8]:
                g = sp[nm]
                if "peaks" in g:
                    return "library"
                if "peaks" in g.attrs and "x" in g:
                    return "rruff"
            return "library"
    except (OSError, ValueError, KeyError):
        return None


def discover_files(paths=None) -> list[Path]:
    """All existing .h5 / .hdf5 library files found in `paths` (default: config.library_paths()).

    When searching default paths (i.e. LS6T_LIBRARIES unset), duplicate lowercase filenames already found in an
    earlier folder are skipped so the shared all-users copy takes precedence over a personal duplicate.
    """
    using_defaults = paths is None and not os.environ.get("LS6T_LIBRARIES", "").strip()
    raw = list(paths) if paths is not None else config.library_paths()
    found: list[Path] = []
    seen: set[str] = set()
    seen_names: set[str] = set()
    for item in raw:
        p = Path(item).expanduser()
        cands: list[Path] = []
        try:
            if p.is_file() and p.suffix.lower() in (".h5", ".hdf5"):
                cands = [p]
            elif p.is_dir():
                cands = sorted(c for c in p.iterdir() if c.is_file() and c.suffix.lower() in (".h5", ".hdf5"))
        except OSError:
            continue
        for c in cands:
            try:
                key = str(c.resolve())
            except OSError:
                key = str(c)
            if key in seen:
                continue
            if using_defaults and c.name.lower() in seen_names:
                continue
            seen.add(key)
            seen_names.add(c.name.lower())
            found.append(c)
    return found


def load_library(path) -> dict:
    """Load one ScienceScripts .h5 library (flat, RRUFF, or group schema), cached by (path, size, mtime_ns)."""
    p = Path(path)
    st = p.stat()
    try:
        ckey = str(p.resolve())
    except OSError:
        ckey = str(p)
    stamp = (st.st_size, st.st_mtime_ns)
    hit = _CACHE.get(ckey)
    if hit is not None and hit[0] == stamp:
        return hit[1]

    h5py = _h5py()
    entries: list[dict] = []
    damaged = 0
    has_curves = False
    has_intensities = False

    with h5py.File(p, "r") as f:
        if _flat_is_flat(f):
            schema = "flat"
            file_source = _decode(f.attrs.get("source", f.attrs.get("Source", ""))) or "Library"
            technique = _decode(f.attrs.get("technique", ""))
            lic = _decode(f.attrs.get("license", ""))
            peaks_all = np.asarray(f["peaks_all"][:], dtype=float)
            inten_all = np.asarray(f["inten_all"][:], dtype=float) if "inten_all" in f else None
            offs = np.asarray(f["offsets"][:], dtype=np.int64)
            n = max(0, int(offs.size) - 1)
            groups = _flat_string_col(f, "group", n)
            names = _flat_string_col(f, "name", n)
            forms = _flat_string_col(f, "formula", n)
            ids = _flat_string_col(f, "id", n)
            urls = _flat_string_col(f, "url", n)
            lasers = _flat_laser_col(f, n)
            orientations = _flat_string_col(f, "orientation", n)
            processings = _flat_string_col(f, "processing", n)
            has_intensities = inten_all is not None and inten_all.size > 0
            for i in range(n):
                lo, hi = int(offs[i]), int(offs[i + 1])
                ident = (ids[i] if ids else str(i)) or str(i)
                gname = (groups[i] if groups else "") or ident
                pk = peaks_all[lo:hi]
                it = inten_all[lo:hi] if inten_all is not None else None
                if pk.size:
                    good = np.isfinite(pk)
                    if it is not None and it.size == pk.size:
                        good = good & np.isfinite(it)
                        it = it[good]
                    else:
                        it = None
                    pk = pk[good]
                else:
                    it = None
                las = (lasers[i] if lasers else None) or _laser_from_group_name(gname)
                entries.append({
                    "group": gname,
                    "name": (names[i] if names else "") or ident,
                    "id": ident,
                    "source": file_source,
                    "formula": forms[i] if forms else "",
                    "collection": "",
                    "url": urls[i] if urls else "",
                    "laser_nm": las,
                    "orientation": orientations[i] if orientations else "",
                    "processing": processings[i] if processings else "",
                    "peaks": pk,
                    "intensities": it,
                    "has_curve": False,
                    "lib_file": p.name,
                    "lib_path": str(p),
                })
        elif "spectra" in f:
            fmt = _decode(f.attrs.get("Format", f.attrs.get("format", "")))
            schema = "rruff" if "rruff" in fmt.lower() else "library"
            default_src = "RRUFF" if schema == "rruff" else "Library"
            raw_src = _decode(f.attrs.get("source", f.attrs.get("Source", "")))
            # RRUFF builders store the download URL under capital 'Source'; keep short source names only.
            file_source = (raw_src if raw_src and not raw_src.lower().startswith(("http://", "https://"))
                           else default_src)
            technique = _decode(f.attrs.get("technique", ""))
            if not technique and "raman" in f"{fmt} {p.name}".lower():
                technique = "raman"
            lic = _decode(f.attrs.get("license", ""))
            sp = f["spectra"]
            for gname in sp:
                try:
                    g = sp[gname]
                except (OSError, ValueError, KeyError):
                    damaged += 1
                    continue
                if not _entry_readable(g, ("peaks", "intensities")):
                    damaged += 1
                    continue
                a = g.attrs
                try:
                    if "peaks" in g:
                        pk = np.asarray(g["peaks"][:], dtype=float)
                    elif "peaks" in a:
                        pk = np.atleast_1d(np.asarray(a["peaks"], dtype=float))
                    else:
                        pk = np.empty(0, dtype=float)
                    if "intensities" in g:
                        it = np.asarray(g["intensities"][:], dtype=float)
                    elif "intensities" in a:
                        it = np.atleast_1d(np.asarray(a["intensities"], dtype=float))
                    else:
                        it = None
                except (OSError, ValueError, KeyError):
                    damaged += 1
                    continue
                if pk.size:
                    good = np.isfinite(pk)
                    if it is not None and it.size == pk.size:
                        good = good & np.isfinite(it)
                        it = it[good]
                    else:
                        it = None
                    pk = pk[good]
                else:
                    it = None
                if it is not None and it.size > 0:
                    has_intensities = True
                curve = "x" in g and "y" in g
                if curve:
                    has_curves = True
                source = _decode(a.get("source", "")) or file_source
                sid = (_decode(a.get("rruff_id", "")) or _decode(a.get("rod_id", ""))
                       or _decode(a.get("cod_id", "")) or _decode(a.get("spectrum_id", "")) or gname)
                las = _extract_laser_nm(a, gname)
                ori, proc = _extract_orientation_processing(a, gname)
                entries.append({
                    "group": gname,
                    "name": _decode(a.get("name", gname)) or gname,
                    "id": sid,
                    "source": source,
                    "formula": _decode(a.get("formula", "")),
                    "collection": _decode(a.get("collection", "")) or _decode(a.get("quality", "")),
                    "url": _decode(a.get("url", "")),
                    "laser_nm": las,
                    "orientation": ori,
                    "processing": proc,
                    "peaks": pk,
                    "intensities": it,
                    "has_curve": curve,
                    "lib_file": p.name,
                    "lib_path": str(p),
                })
        else:
            raise ValueError(f"{p.name} is not a ScienceScripts reference library (no /spectra group or flat index)")

    lib = {
        "file": p.name,
        "path": str(p),
        "schema": schema,
        "source": file_source,
        "technique": technique,
        "license": lic,
        "count": len(entries),
        "has_curves": has_curves,
        "has_intensities": has_intensities,
        "damaged": damaged,
        "entries": entries,
    }
    _CACHE[ckey] = (stamp, lib)
    return lib


def _library_matches_filter(lib_path: Path, lib: dict, wanted: list[str]) -> bool:
    hay = f"{lib_path.name} {lib_path.stem} {lib.get('source', '')} {lib.get('schema', '')}".lower()
    return any(w.strip().lower() in hay for w in wanted if str(w).strip())


def _is_windows() -> bool:
    return os.name == "nt"


def load_libraries(paths=None, names: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """Load discovered libraries, optionally filtered by `names` (filename, stem, or source substrings)."""
    files = discover_files(paths)
    libs: list[dict] = []
    errors: list[str] = []
    for p in files:
        try:
            lib = load_library(p)
        except PermissionError as ex:
            hint = (f" (copy the file into {p.parent} rather than moving it, or as Administrator run: "
                    f'icacls "{p}" /reset)') if _is_windows() else ""
            errors.append(f"{p.name}: permission denied{hint} ({ex})")
            continue
        except Exception as ex:  # noqa: BLE001 - one bad file must not hide good libraries
            errors.append(f"{p.name}: {ex}")
            continue
        if names and not _library_matches_filter(p, lib, names):
            continue
        libs.append(lib)
    return libs, errors


def _lib_summary(lib: dict) -> dict:
    out = {
        "file": lib["file"],
        "source": lib["source"],
        "count": lib["count"],
        "schema": lib["schema"],
        "has_curves": lib["has_curves"],
        "has_intensities": lib["has_intensities"],
    }
    if lib.get("technique"):
        out["technique"] = lib["technique"]
    if lib.get("license"):
        out["license"] = lib["license"]
    if lib.get("damaged"):
        out["damaged_skipped"] = lib["damaged"]
    return out


def list_libraries(paths=None) -> dict:
    """Summary of all discovered local .h5 reference libraries."""
    dirs = [str(p) for p in (paths if paths is not None else config.library_paths())]
    try:
        _h5py()
    except RuntimeError as ex:
        return {"ok": False, "library_dirs": dirs, "libraries": [], "errors": [str(ex)]}
    libs, errors = load_libraries(paths=paths)
    return {
        "ok": True,
        "library_dirs": dirs,
        "libraries": [_lib_summary(lib) for lib in libs],
        "total_spectra": sum(lib["count"] for lib in libs),
        **({"errors": errors} if errors else {}),
    }


def search_references(query: str, library: str | None = None, limit: int = 20, paths=None) -> dict:
    """Substring search across installed local .h5 libraries by name, ID, formula, collection, source, or laser_nm."""
    q = str(query or "").strip().lower()
    if not q:
        return list_libraries(paths=paths)
    limit = max(1, min(int(limit or 20), 100))
    names = [library] if library else None
    libs, errors = load_libraries(paths=paths, names=names)
    hits: list[dict] = []
    total_matches = 0
    for lib in libs:
        for e in lib["entries"]:
            las = e.get("laser_nm")
            las_txt = f"{las:g} {las:g}nm" if las is not None else ""
            hay = f"{e['name']} {e['id']} {e['formula']} {e['collection']} {e['source']} {las_txt}".lower()
            if q not in hay:
                continue
            total_matches += 1
            if len(hits) < limit:
                pk = e["peaks"]
                hits.append({
                    "name": e["name"],
                    "id": e["id"],
                    "source": e["source"],
                    "library": e["lib_file"],
                    **({"formula": e["formula"]} if e["formula"] else {}),
                    **({"collection": e["collection"]} if e["collection"] else {}),
                    **({"laser_nm": las} if las is not None else {}),
                    **({"orientation": e["orientation"]} if e.get("orientation") else {}),
                    **({"processing": e["processing"]} if e.get("processing") else {}),
                    **({"url": e["url"]} if e["url"] else {}),
                    "n_peaks": int(pk.size),
                    "peaks_cm1": [round(float(v), 1) for v in pk[:15]],
                })
    return {
        "ok": True,
        "query": query,
        "libraries_searched": [_lib_summary(lib) for lib in libs],
        "total_matches": total_matches,
        "matches": hits,
        **({"errors": errors} if errors else {}),
    }


# ------------------------------------------------------------------ Raman spectral helpers

def _sorted_finite(x, y) -> tuple[np.ndarray, np.ndarray]:
    xa = np.asarray(x, dtype=float).ravel()
    ya = np.asarray(y, dtype=float).ravel()
    n = min(xa.size, ya.size)
    xa, ya = xa[:n], ya[:n]
    good = np.isfinite(xa) & np.isfinite(ya)
    xa, ya = xa[good], ya[good]
    if xa.size > 1 and (xa[0] > xa[-1] or np.any(np.diff(xa) < 0)):
        order = np.argsort(xa, kind="stable")
        xa, ya = xa[order], ya[order]
    return xa, ya


def _boxcar(y: np.ndarray, width: int) -> np.ndarray:
    if width <= 1 or y.size < width:
        return y
    if width % 2 == 0:
        width += 1
    pad = width // 2
    yp = np.pad(y, pad, mode="edge")
    cs = np.concatenate(([0.0], np.cumsum(yp)))
    return (cs[width:] - cs[:-width]) / float(width)


def _normalize_range(range_cm1) -> tuple[float, float] | None:
    if range_cm1 is None:
        return None
    if not isinstance(range_cm1, (list, tuple)) or len(range_cm1) != 2:
        raise ValueError("range_cm1 must be [low_cm1, high_cm1]")
    a, b = float(range_cm1[0]), float(range_cm1[1])
    if not (math.isfinite(a) and math.isfinite(b)) or a == b:
        raise ValueError("range_cm1 must have two distinct finite numbers")
    return (min(a, b), max(a, b))


def _effective_window(xa: np.ndarray, range_cm1, mask_laser: bool) -> tuple[float, float]:
    """Effective active Raman-shift window [lo, hi] in cm-1.

    Explicit `range_cm1` is honored verbatim (never silently clipped at 50 cm-1 when lo < 50).
    When `range_cm1` is omitted, defaults to [50.0, 4000.0] (mask_laser=True) or full measured span (mask_laser=False),
    intersected with the measured spectrum's span.
    """
    explicit = _normalize_range(range_cm1)
    if explicit is not None:
        win = explicit
    elif mask_laser:
        win = DEFAULT_RANGE_CM1
    elif xa.size >= 2:
        win = (float(xa[0]), float(xa[-1]))
    else:
        win = DEFAULT_RANGE_CM1

    if xa.size >= 2:
        eff = (max(win[0], float(xa[0])), min(win[1], float(xa[-1])))
        if eff[0] < eff[1]:
            return eff
    return win


def _despike_spectrum(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, list[float]]:
    """Replace 1-2 pixel cosmic-ray spikes detected by `spectra.spikes` with local non-spike median."""
    if y.size < 7:
        return y.copy(), []
    y_work = y.astype(float, copy=True)
    sigma = spectra.noise_sigma(y_work)
    rng = float(np.max(y_work) - np.min(y_work)) if y_work.size else 0.0
    if rng <= 0.0:
        return y_work, []
    # Real LabSpec counts use spectra.spikes directly; small-scale (e.g. 0-1 normalized) or noiseless spectra are
    # scaled to counts-like amplitude so spectra.spikes's 5-count floor and narrow half-height check apply uniformly.
    if math.isfinite(sigma) and sigma > 0.0 and rng >= 100.0:
        idx = spectra.spikes(y_work, sigma=sigma)
    else:
        scale = 1000.0 / rng
        y_tmp = (y_work - float(np.min(y_work))) * scale
        s_tmp = spectra.noise_sigma(y_tmp)
        if not math.isfinite(s_tmp) or s_tmp <= 0.0:
            s_tmp = 1.0
        idx = spectra.spikes(y_tmp, sigma=max(s_tmp, 1.0))
    if not idx:
        return y_work, []
    spike_set = set(idx)
    n = y_work.size
    out = y_work.copy()
    for i in idx:
        lo, hi = max(0, i - 4), min(n, i + 5)
        nbrs = [y_work[j] for j in range(lo, hi) if j not in spike_set]
        if nbrs:
            out[i] = float(np.median(nbrs))
    return out, [round(float(x[i]), 1) for i in sorted(idx)]


def preprocess_raman(
    x,
    y,
    *,
    range_cm1=None,
    mask_laser: bool = True,
    despike: bool = True,
    baseline_correct: bool = True,
    baseline_degree: int = DEFAULT_BASELINE_DEGREE,
) -> dict:
    """Sort, window, despike, and baseline-correct a Raman spectrum for library matching."""
    deg = int(baseline_degree)
    if deg < 0 or deg > 8:
        raise ValueError("baseline_degree must be an integer between 0 and 8")
    xa, ya = _sorted_finite(x, y)
    eff_win = _effective_window(xa, range_cm1, mask_laser)
    if xa.size < 2:
        return {"x": xa, "y": ya, "eff_win": eff_win, "despiked_cm1": [], "noise_sigma": float("nan")}

    sel = (xa >= eff_win[0]) & (xa <= eff_win[1])
    if int(np.sum(sel)) < 2:
        xw, yw = xa.copy(), ya.copy()
    else:
        xw, yw = xa[sel], ya[sel]

    despiked_cm1: list[float] = []
    if despike and xw.size >= 7:
        yw, despiked_cm1 = _despike_spectrum(xw, yw)

    if baseline_correct and xw.size >= deg + 2:
        bl = spectra.baseline(xw, yw, degree=deg)
        yw = yw - bl

    # Noise estimate taking LabSpec DeNoise correlated noise into account (max of pixel and smooth scatter).
    # For strongly correlated noise (rho > 0.5), a 31-pt median slightly follows slow ripples (~20% low).
    s_px = spectra.noise_sigma(yw)
    s_sm, rho = spectra.noise_smooth(yw)
    if math.isfinite(s_sm) and rho is not None and rho > 0.5:
        s_sm = s_sm * 1.25
    finite_sigmas = [v for v in (s_px, s_sm) if math.isfinite(v) and v >= 0.0]
    sigma = max(finite_sigmas) if finite_sigmas else float("nan")
    return {"x": xw, "y": yw, "eff_win": eff_win, "despiked_cm1": despiked_cm1, "noise_sigma": sigma}


def detect_peaks(
    x,
    y,
    *,
    max_peaks: int = DEFAULT_MAX_PEAKS,
    min_prominence: float = DEFAULT_MIN_PROMINENCE,
    min_sep_cm1: float = DEFAULT_MIN_SEP_CM1,
    noise_sigma: float | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Prominence-based Raman peak detection gated against correlated noise (`max(noise_sigma, noise_smooth)`).

    Expects an active-windowed, sorted (and optionally despiked & baseline-corrected) Raman spectrum.
    Returns (positions_cm1, relative_heights, prominences), sorted ascending by Raman shift.
    """
    from scipy.signal import find_peaks as sp_find_peaks

    xa, ya = _sorted_finite(x, y)
    empty = np.empty(0, dtype=float)
    if xa.size < 5:
        return empty, empty, empty

    lo_y = float(np.percentile(ya, 5.0))
    hi_y = float(np.max(ya))
    rng = hi_y - lo_y
    if rng <= 0.0 or not math.isfinite(rng):
        return empty, empty, empty

    if noise_sigma is None or not math.isfinite(noise_sigma):
        s_px = spectra.noise_sigma(ya)
        s_sm, rho = spectra.noise_smooth(ya)
        if math.isfinite(s_sm) and rho is not None and rho > 0.5:
            s_sm = s_sm * 1.25
        finite_s = [v for v in (s_px, s_sm) if math.isfinite(v) and v >= 0.0]
        sigma = max(finite_s) if finite_s else 0.0
    else:
        sigma = max(0.0, float(noise_sigma))

    noise_norm = sigma / rng if rng > 0 else 0.0
    # Prominence is crest-to-trough, so 6.5 * sigma rejects +/-2.5-sigma correlated noise ripples while keeping SNR >= 6.5.
    eff_prom = max(float(min_prominence), 6.5 * noise_norm)

    # Very light smoothing only for oversampled axes (dx < 0.8 cm-1) so narrow 2-3 cm-1 Raman lines stay sharp.
    dx = float(np.median(np.diff(xa))) if xa.size > 1 else 1.0
    if 0.0 < dx < 0.8 and ya.size >= 5:
        ys = np.convolve(np.pad(ya, 1, mode="edge"), np.array([0.25, 0.5, 0.25]), mode="valid")
    else:
        ys = ya

    yn = (ys - lo_y) / rng
    idx, props = sp_find_peaks(yn, prominence=eff_prom)
    if idx.size == 0:
        return empty, empty, empty

    proms = np.asarray(props["prominences"], dtype=float)
    order = np.argsort(proms)[::-1]
    chosen: list[int] = []
    chosen_prom: list[float] = []
    sep = max(0.0, float(min_sep_cm1))
    for k in order:
        ci = int(idx[k])
        xv = float(xa[ci])
        if all(abs(xv - float(xa[c])) >= sep for c in chosen):
            chosen.append(ci)
            chosen_prom.append(float(proms[k]))
            if len(chosen) >= max_peaks:
                break

    if not chosen:
        return empty, empty, empty

    pos = np.asarray([xa[c] for c in chosen], dtype=float)
    hts = np.asarray([min(1.0, max(0.0, (ya[c] - lo_y) / rng)) for c in chosen], dtype=float)
    prs = np.asarray(chosen_prom, dtype=float)
    srt = np.argsort(pos)
    return pos[srt], hts[srt], prs[srt]


# ------------------------------------------------------------------ Stage 1: one-to-one peak matching

def match_peaks(
    ref_peaks,
    ref_intensities,
    exp_peaks,
    tolerance_cm1: float = DEFAULT_TOLERANCE_CM1,
    range_cm1: tuple[float, float] | None = None,
    floor_frac: float = DEFAULT_FLOOR_FRAC,
) -> dict:
    """One-to-one closest-pair peak match (recall + exclusive precision/F1 over observable reference bands)."""
    ref = np.asarray(ref_peaks if ref_peaks is not None else [], dtype=float).ravel()
    exp = np.asarray(exp_peaks if exp_peaks is not None else [], dtype=float).ravel()
    tol = max(0.0, float(tolerance_cm1))
    if exp.size == 0 or ref.size == 0:
        return {
            "peak_f1": 0.0, "recall": 0.0, "precision": 0.0,
            "matched": 0, "query_count": int(exp.size), "considered_ref": 0, "unexplained_ref": 0,
            "mean_delta_cm1": tol, "matched_pairs": [], "have_intensities": False,
        }

    inten = None
    if ref_intensities is not None:
        arr = np.asarray(ref_intensities, dtype=float).ravel()
        if arr.size == ref.size and arr.size > 0 and np.any(np.isfinite(arr)):
            inten = arr
    have_int = inten is not None
    floor = float(np.nanmax(inten)) * float(floor_frac) if have_int else -np.inf

    if range_cm1 is not None:
        obs_mask = (ref >= range_cm1[0]) & (ref <= range_cm1[1])
    else:
        obs_mask = np.ones(ref.size, dtype=bool)
    if have_int:
        obs_mask = obs_mask & np.isfinite(inten) & (inten >= floor)
    obs_idx = np.flatnonzero(obs_mask)

    pairs: list[tuple[float, int, int, bool]] = []
    obs_set = set(int(j) for j in obs_idx)
    for i in range(exp.size):
        diffs = np.abs(ref - exp[i])
        near = np.flatnonzero(diffs <= tol)
        for j in near:
            j_int = int(j)
            pairs.append((float(diffs[j_int]), i, j_int, j_int in obs_set))
    pairs.sort(key=lambda t: (0 if t[3] else 1, t[0]))

    used_e: set[int] = set()
    used_r: set[int] = set()
    matched_pairs: list[dict] = []
    obs_explained = 0
    delta_sum = 0.0
    for d, i, j, is_obs in pairs:
        if i in used_e or j in used_r:
            continue
        used_e.add(i)
        used_r.add(j)
        delta_sum += d
        if is_obs:
            obs_explained += 1
        matched_pairs.append({
            "measured_cm1": round(float(exp[i]), 1),
            "ref_cm1": round(float(ref[j]), 1),
            "delta_cm1": round(float(exp[i] - ref[j]), 1),
        })
    matched_pairs.sort(key=lambda p: p["measured_cm1"])

    matched = len(used_e)
    unmatched = int(exp.size) - matched
    mean_delta = (delta_sum + unmatched * tol) / float(exp.size)
    recall = matched / float(exp.size)
    considered = int(obs_idx.size)
    precision = (obs_explained / float(considered)) if considered > 0 else 0.0
    f1 = (2.0 * recall * precision / (recall + precision)) if (recall + precision) > 0 else 0.0
    return {
        "peak_f1": round(f1 * 100.0, 2),
        "recall": round(recall * 100.0, 2),
        "precision": round(precision * 100.0, 2),
        "matched": matched,
        "query_count": int(exp.size),
        "considered_ref": considered,
        "unexplained_ref": max(0, considered - obs_explained),
        "mean_delta_cm1": round(mean_delta, 2),
        "matched_pairs": matched_pairs,
        "have_intensities": have_int,
    }


# ------------------------------------------------------------------ Stage 2: full-curve HQI

def _pearson_pct(a: np.ndarray, b: np.ndarray) -> float:
    ac = a - float(np.mean(a))
    bc = b - float(np.mean(b))
    den = float(np.linalg.norm(ac) * np.linalg.norm(bc))
    if den <= 0.0 or not math.isfinite(den):
        return 0.0
    r = float(np.dot(ac, bc)) / den
    return round(max(0.0, min(1.0, r)) * 100.0, 2)


def hqi_scores(
    x_meas: np.ndarray,
    y_meas: np.ndarray,
    x_ref: np.ndarray,
    y_ref: np.ndarray,
    *,
    range_cm1: tuple[float, float] | None = None,
    baseline_correct: bool = True,
    baseline_degree: int = DEFAULT_BASELINE_DEGREE,
    step_cm1: float = HQI_STEP_CM1,
) -> tuple[float, float, list[float]] | None:
    """Full-curve Hit Quality Index: (pearson_hqi_pct, first_deriv_hqi_pct, [lo, hi]) over the overlap window."""
    xm, ym = _sorted_finite(x_meas, y_meas)
    xr, yr = _sorted_finite(x_ref, y_ref)
    if xm.size < 10 or xr.size < 10:
        return None

    lo = max(float(xm[0]), float(xr[0]))
    hi = min(float(xm[-1]), float(xr[-1]))
    if range_cm1 is not None:
        lo = max(lo, float(range_cm1[0]))
        hi = min(hi, float(range_cm1[1]))
    if hi - lo < 50.0:
        return None

    grid = np.arange(lo, hi + 0.5 * step_cm1, step_cm1, dtype=float)
    if grid.size < 20:
        return None

    gm = np.interp(grid, xm, ym)
    gr = np.interp(grid, xr, yr)

    # Remove broad fluorescence background from raw reference curves too when baseline correction is enabled.
    deg = int(baseline_degree)
    if baseline_correct and grid.size >= deg + 2:
        gr = gr - spectra.baseline(grid, gr, degree=deg, iterations=60, tol=1e-3)

    hqi = _pearson_pct(gm, gr)
    dm = np.gradient(_boxcar(gm, 5), step_cm1)
    dr = np.gradient(_boxcar(gr, 5), step_cm1)
    hqi_deriv = _pearson_pct(dm, dr)
    return hqi, hqi_deriv, [round(lo, 1), round(hi, 1)]


def read_curve(entry: dict) -> tuple[np.ndarray, np.ndarray] | None:
    """Lazily read (x, y) for one reference entry (sorted ascending in cm-1). Returns None if peaks-only."""
    if not entry.get("has_curve"):
        return None
    h5py = _h5py()
    try:
        with h5py.File(entry["lib_path"], "r") as f:
            g = f["spectra"][entry["group"]]
            x, y = _sorted_finite(g["x"][:], g["y"][:])
            if x.size < 2:
                return None
            return x, y
    except (OSError, ValueError, KeyError):
        return None


def _synthesize_stick_curve(
    peaks: np.ndarray,
    intensities: np.ndarray | None,
    lo: float,
    hi: float,
    sigma: float = STICK_SIGMA_CM1,
) -> tuple[np.ndarray, np.ndarray]:
    """Synthetic Gaussian profile from stored peak positions for overlaying peaks-only (--flat) libraries."""
    pk_all = np.asarray(peaks, dtype=float)
    sel = (pk_all >= lo) & (pk_all <= hi)
    pk = pk_all[sel]
    grid = np.linspace(lo, hi, 1200)
    if pk.size == 0:
        return grid, np.zeros_like(grid)
    if intensities is not None and len(intensities) == len(pk_all):
        it = np.asarray(intensities, dtype=float)[sel]
        mx = float(np.nanmax(it)) if it.size and np.any(np.isfinite(it)) else 1.0
        wts = np.where(np.isfinite(it), it / (mx or 1.0), 1.0)
    else:
        wts = np.ones(pk.size, dtype=float)
    y = np.zeros_like(grid)
    for c, w in zip(pk, wts):
        y += float(w) * np.exp(-0.5 * ((grid - float(c)) / sigma) ** 2)
    return grid, y


# ------------------------------------------------------------------ main matching entry point

def match_spectrum_arrays(
    x,
    y,
    *,
    name: str = "spectrum",
    laser_nm: float | None = None,
    libraries: list[str] | None = None,
    peaks: list[float] | None = None,
    range_cm1=None,
    tolerance_cm1: float = DEFAULT_TOLERANCE_CM1,
    exclusive: bool = True,
    baseline_correct: bool = True,
    baseline_degree: int = DEFAULT_BASELINE_DEGREE,
    despike: bool = True,
    mask_laser: bool = True,
    rank_by: str = "auto",
    top_n: int = 10,
    paths=None,
) -> tuple[dict, list[tuple[str, np.ndarray, np.ndarray, bool]], dict]:
    """Match a measured Raman spectrum against discovered local .h5 reference libraries.

    Returns (result_dict, overlay_curves, prep_dict) where overlay_curves is
    [(label, x_ref, y_ref, is_synthetic), ...] for match.html.
    """
    if rank_by not in ("auto", "hqi", "peak_f1", "recall"):
        raise ValueError("rank_by must be one of 'auto', 'hqi', 'peak_f1', 'recall'")
    tol = float(tolerance_cm1)
    if not math.isfinite(tol) or tol <= 0.0:
        raise ValueError("tolerance_cm1 must be a positive number")
    top_n = max(1, min(int(top_n or 10), 30))

    libs, lib_errors = load_libraries(paths=paths, names=libraries)
    if not libs:
        dirs = [str(p) for p in (paths if paths is not None else config.library_paths())]
        msg = (f"no matching .h5 reference libraries found in {', '.join(dirs)}"
               + (f" for filter {libraries!r}" if libraries else "")
               + ": place ScienceScripts .h5 Raman libraries (e.g. rruff_raman_library.h5, rod_raman_library.h5, "
                 "openspecy_raman.h5) there or set LS6T_LIBRARIES")
        if lib_errors:
            msg += f" (errors: {'; '.join(lib_errors)})"
        return {"ok": False, "errors": [msg], "library_dirs": dirs}, [], {}

    prep = preprocess_raman(
        x, y,
        range_cm1=range_cm1,
        mask_laser=mask_laser,
        despike=despike,
        baseline_correct=baseline_correct,
        baseline_degree=baseline_degree,
    )
    xw, yw, eff_win = prep["x"], prep["y"], prep["eff_win"]

    explicit_peaks = peaks is not None and len(peaks) > 0
    if explicit_peaks:
        q_peaks = np.sort(np.asarray([float(p) for p in peaks], dtype=float))
        if not np.all(np.isfinite(q_peaks)):
            raise ValueError("peaks must contain finite Raman shifts (cm-1)")
    else:
        q_peaks, _, _ = detect_peaks(xw, yw, noise_sigma=prep["noise_sigma"])

    all_entries = [e for lib in libs for e in lib["entries"]]
    curve_entries = sum(1 for e in all_entries if e["has_curve"])
    can_hqi = (not explicit_peaks) and xw.size >= 20 and curve_entries > 0
    exhaustive_hqi = can_hqi and curve_entries <= HQI_EXHAUSTIVE_MAX

    # Stage 1: peak matching across every entry in memory.
    stage1: list[tuple[dict, dict]] = []
    for e in all_entries:
        pm = match_peaks(e["peaks"], e["intensities"], q_peaks, tolerance_cm1=tol, range_cm1=eff_win)
        if pm["matched"] > 0 or (exhaustive_hqi and e["has_curve"]):
            stage1.append((e, pm))

    stage1.sort(key=lambda t: (
        -(t[1]["peak_f1"] if exclusive else t[1]["recall"]),
        -t[1]["recall"],
        t[1]["mean_delta_cm1"],
        t[0]["name"],
    ))

    # Stage 2: full-curve HQI, batched per HDF5 file.
    hqi_map: dict[int, tuple[float, float, list[float]]] = {}
    if can_hqi:
        targets = stage1 if exhaustive_hqi else stage1[:HQI_SHORTLIST]
        by_file: dict[str, list[tuple[int, dict]]] = {}
        for idx, (e, _) in enumerate(targets):
            if e["has_curve"]:
                by_file.setdefault(e["lib_path"], []).append((idx, e))
        h5py = _h5py()
        for lib_path, items in by_file.items():
            try:
                with h5py.File(lib_path, "r") as f:
                    sp = f["spectra"]
                    for idx, e in items:
                        try:
                            g = sp[e["group"]]
                            sc = hqi_scores(
                                xw, yw, g["x"][:], g["y"][:],
                                range_cm1=eff_win,
                                baseline_correct=baseline_correct,
                                baseline_degree=baseline_degree,
                            )
                            if sc is not None:
                                hqi_map[idx] = sc
                        except (OSError, ValueError, KeyError):
                            continue
            except OSError:
                continue

    all_have_hqi = bool(can_hqi and all(lib["has_curves"] for lib in libs))
    eff_rank = rank_by
    if eff_rank == "auto":
        if all_have_hqi and hqi_map:
            eff_rank = "hqi"
        else:
            eff_rank = "peak_f1" if exclusive else "recall"

    ranked: list[tuple[tuple, dict, dict, tuple[float, float, list[float]] | None]] = []
    for idx, (e, pm) in enumerate(stage1):
        hqi_t = hqi_map.get(idx)
        hqi_val = hqi_t[0] if hqi_t is not None else -1.0
        if pm["matched"] == 0 and hqi_val <= 0.0:
            continue
        if eff_rank == "hqi":
            key = (-hqi_val, -(hqi_t[1] if hqi_t else -1.0), -pm["peak_f1"], pm["mean_delta_cm1"], e["name"])
        elif eff_rank == "recall":
            key = (-pm["recall"], -hqi_val, pm["mean_delta_cm1"], e["name"])
        else:
            key = (-pm["peak_f1"], -pm["recall"], -hqi_val, pm["mean_delta_cm1"], e["name"])
        ranked.append((key, e, pm, hqi_t))

    ranked.sort(key=lambda t: t[0])

    meas_las = float(laser_nm) if laser_nm is not None and math.isfinite(float(laser_nm)) else None
    candidates: list[dict] = []
    overlays: list[tuple[str, np.ndarray, np.ndarray, bool]] = []
    any_laser_diff = False

    for _, e, pm, hqi_t in ranked[:top_n]:
        ref_las = e.get("laser_nm")
        las_diff = (meas_las is not None and ref_las is not None
                    and abs(float(ref_las) - meas_las) > LASER_DIFF_TOL_NM)
        if las_diff:
            any_laser_diff = True
        rec: dict = {
            "name": e["name"],
            "id": e["id"],
            "source": e["source"],
            "library": e["lib_file"],
            **({"formula": e["formula"]} if e["formula"] else {}),
            **({"collection": e["collection"]} if e["collection"] else {}),
            **({"laser_nm": ref_las} if ref_las is not None else {}),
            **({"laser_nm_differs": True,
                "laser_note": f"reference acquired at {ref_las:g} nm vs measured {meas_las:g} nm "
                              "(peak positions match in cm-1; relative intensities may differ)"}
               if las_diff else {}),
            **({"orientation": e["orientation"]} if e.get("orientation") else {}),
            **({"processing": e["processing"]} if e.get("processing") else {}),
            **({"url": e["url"]} if e["url"] else {}),
            "peak_f1": pm["peak_f1"],
            "recall": pm["recall"],
            "precision": pm["precision"],
            "matched_peaks": pm["matched"],
            "query_peaks": pm["query_count"],
            "unexplained_ref_peaks": pm["unexplained_ref"],
            "mean_delta_cm1": pm["mean_delta_cm1"],
            "matched_pairs": pm["matched_pairs"],
        }
        if hqi_t is not None:
            rec["hqi"] = hqi_t[0]
            rec["hqi_deriv"] = hqi_t[1]
            rec["overlap_cm1"] = hqi_t[2]
        candidates.append(rec)

        if len(overlays) < PLOT_OVERLAY_MAX and xw.size >= 2:
            label = f"{e['source']}: {e['name']}" + (f" ({e['id']})" if e["id"] else "")
            if ref_las is not None:
                label += f" [{ref_las:g} nm]"
            if hqi_t is not None:
                label += f" [HQI {hqi_t[0]:.0f}%]"
            else:
                label += f" [F1 {pm['peak_f1']:.0f}%]"
            curve = read_curve(e)
            if curve is not None:
                overlays.append((label, curve[0], curve[1], False))
            elif e["peaks"].size > 0:
                sx, sy = _synthesize_stick_curve(e["peaks"], e["intensities"], eff_win[0], eff_win[1])
                overlays.append((label + " (peaks)", sx, sy, True))

    params: dict = {
        "range_cm1": [round(eff_win[0], 1), round(eff_win[1], 1)],
        "mask_laser": bool(mask_laser and range_cm1 is None),
        "tolerance_cm1": tol,
        "exclusive": bool(exclusive),
        "baseline_correct": bool(baseline_correct),
        **({"baseline_degree": int(baseline_degree)} if baseline_correct else {}),
        "despike": bool(despike),
        **({"despiked_cm1": prep["despiked_cm1"]} if prep["despiked_cm1"] else {}),
        "rank_by": eff_rank,
        "peaks_source": "user" if explicit_peaks else "auto",
        **({"measured_laser_nm": round(meas_las, 2)} if meas_las is not None else {}),
        **({"excitation_note": "some top candidates were acquired with a different laser wavelength than the "
                               "measured spectrum; peak positions in cm-1 are excitation-independent, though "
                               "relative intensities may differ"} if any_laser_diff else {}),
    }

    result: dict = {
        "ok": True,
        "spectrum": name,
        "libraries_searched": [_lib_summary(lib) for lib in libs],
        "total_references_searched": len(all_entries),
        "candidates_scored": len(ranked),
        "parameters": params,
        "measured_peaks_cm1": [round(float(v), 1) for v in q_peaks],
        "candidates": candidates,
        **({"warnings": [f"library load skipped: {'; '.join(lib_errors)}"]} if lib_errors else {}),
    }
    return result, overlays, prep


# ------------------------------------------------------------------ interactive overlay plot page (match.html)

def _decimate_xy(x: np.ndarray, y: np.ndarray, max_points: int) -> tuple[list[float], list[float]]:
    """Peak-preserving min-max bucket decimation keeping x strictly ascending, capped at <= max_points."""
    n = x.size
    if n <= max_points or max_points < 4:
        return [round(float(v), 4) for v in x], [round(float(v), 5) for v in y]
    n_buckets = max(1, (max_points - 2) // 2)
    edges = np.linspace(1, n - 1, n_buckets + 1, dtype=int)
    keep = [0]
    for b in range(n_buckets):
        lo, hi = int(edges[b]), int(edges[b + 1])
        if hi <= lo:
            continue
        seg = y[lo:hi]
        i_min = lo + int(np.argmin(seg))
        i_max = lo + int(np.argmax(seg))
        if i_min == i_max:
            keep.append(i_min)
        elif i_min < i_max:
            keep.append(i_min)
            keep.append(i_max)
        else:
            keep.append(i_max)
            keep.append(i_min)
    keep.append(n - 1)
    # Remove any duplicate indices while preserving ascending order
    dedup = []
    last = -1
    for i in keep:
        if i != last:
            dedup.append(i)
            last = i
    return [round(float(x[i]), 4) for i in dedup], [round(float(y[i]), 5) for i in dedup]


def _normalize_for_plot(
    x: np.ndarray,
    y: np.ndarray,
    win: tuple[float, float],
    *,
    baseline_correct: bool,
    baseline_degree: int,
    already_preprocessed: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    xs, ys = _sorted_finite(x, y)
    m = (xs >= win[0]) & (xs <= win[1])
    if int(np.sum(m)) >= 2:
        xs, ys = xs[m], ys[m]
    if xs.size < 2:
        return xs, ys
    if baseline_correct and not already_preprocessed:
        deg = int(baseline_degree)
        if xs.size >= deg + 2:
            ys = ys - spectra.baseline(xs, ys, degree=deg, iterations=60, tol=1e-3)
    if baseline_correct:
        yc = np.clip(ys, 0.0, None)
        hi = float(np.max(yc))
        yn = yc / hi if hi > 0.0 else np.zeros_like(yc)
    else:
        lo, hi = float(np.min(ys)), float(np.max(ys))
        rng = hi - lo
        yn = (ys - lo) / rng if rng > 0.0 else np.zeros_like(ys)
    return xs, yn


def write_match_plot(
    out_path: Path,
    title: str,
    x_proc: np.ndarray,
    y_proc: np.ndarray,
    overlays: list[tuple[str, np.ndarray, np.ndarray, bool]],
    result: dict,
    extra_meta: dict | None = None,
    tool: str = "",
) -> Path:
    """Write an interactive multi-series plot page (`match.html`) strictly under `plots.MAX_PAGE_BYTES`."""
    from lab_translator import plotpage, store

    p = result["parameters"]
    win = (float(p["range_cm1"][0]), float(p["range_cm1"][1]))
    bl_on = bool(p.get("baseline_correct"))
    bl_deg = int(p.get("baseline_degree", DEFAULT_BASELINE_DEGREE))

    xm, ym = _normalize_for_plot(x_proc, y_proc, win, baseline_correct=bl_on, baseline_degree=bl_deg,
                                 already_preprocessed=True)
    norm_overlays: list[tuple[str, np.ndarray, np.ndarray]] = []
    for label, xr, yr, is_synth in overlays:
        xr_n, yr_n = _normalize_for_plot(xr, yr, win, baseline_correct=(bl_on and not is_synth),
                                         baseline_degree=bl_deg, already_preprocessed=is_synth)
        if xr_n.size >= 2:
            norm_overlays.append((label, xr_n, yr_n))

    libs_txt = ", ".join(f"{l['file']} ({l['count']})" for l in result["libraries_searched"])
    meta: dict = {
        "instrument": "HORIBA Raman",
        **(extra_meta or {}),
        "libraries": libs_txt,
        "range (cm-1)": f"{win[0]:g}-{win[1]:g}",
        "baseline_correct": (f"yes (degree {bl_deg})" if bl_on else "no"),
        "despike": "yes" if p.get("despike") else "no",
        "rank_by": p["rank_by"],
        "tolerance (cm-1)": p["tolerance_cm1"],
        "written": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    meta = {k: v for k, v in meta.items() if v is not None and v != ""}

    max_pts = MAX_PLOT_POINTS
    max_ov = len(norm_overlays)
    text = ""
    while True:
        xs_m, ys_m = _decimate_xy(xm, ym, max_pts)
        series = [{"name": title, "x": xs_m, "y": ys_m}]
        for label, xr_n, yr_n in norm_overlays[:max_ov]:
            xs_r, ys_r = _decimate_xy(xr_n, yr_n, max_pts)
            series.append({"name": label, "x": xs_r, "y": ys_r})
        text = plotpage.html_of(
            f"{title} — reference match",
            "normalized intensity",
            plots.X_LABEL,
            series,
            meta,
            y_label="Intensity",
            tool=tool,
        )
        if len(text.encode("utf-8")) <= plots.MAX_PAGE_BYTES:
            break
        if max_pts > 250:
            max_pts = max(250, max_pts * 2 // 3)
        elif max_ov > 1:
            max_ov -= 1
        else:
            break

    store.write_text(Path(out_path), text)
    return Path(out_path)


# ------------------------------------------------------------------ study & standalone file entry points

def _float_or_none(v) -> float | None:
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _load_study_spectrum(folder: Path, study: str, point: int | None = None) -> dict:
    """Read one spectrum (and its study metadata) from a finished request folder."""
    from .io_util import read_json

    sd = Path(folder) / study
    res_path = sd / f"{study}.json"
    if not sd.is_dir() or not res_path.is_file():
        avail = sorted(p.name for p in Path(folder).iterdir()
                       if p.is_dir() and (p / f"{p.name}.json").is_file())
        raise ValueError(f"study {study!r} not found in {Path(folder).name}"
                         + (f" (available: {', '.join(avail)})" if avail else ""))
    res = read_json(res_path)
    if not isinstance(res, dict):
        raise ValueError(f"{res_path.name} is not a valid study result")

    kind = str(res.get("kind") or "")
    setup = res.get("setup") or {}
    inst = res.get("instrument") or {}
    sample = (res.get("sample") or {}).get("name") or study
    laser_nm = _float_or_none(inst.get("laser_nm") or setup.get("laser_nm"))
    if laser_nm is None:
        studies_meta = read_json(Path(folder) / "studies.json", {}) or {}
        laser_nm = _float_or_none(((studies_meta.get(study) or {}).get("setup") or {}).get("laser_nm"))
    grating = inst.get("grating") or setup.get("grating")
    objective = inst.get("objective") or setup.get("objective")
    reliable = res.get("reliable")
    unreliable_because = list(res.get("unreliable_because") or [])

    npz = sd / f"{study}_map.npz"
    if (kind in ("map", "depth") or npz.exists()) and npz.exists():
        with np.load(npz) as d:
            spec = d["spectra"]
            total = int(spec.shape[0])
            if total <= 0:
                raise ValueError(f"study {study!r} map has no spectra")
            pt = 0 if point is None else int(point)
            if pt < 0 or pt >= total:
                raise ValueError(f"point {pt} is out of range for study {study!r} (0..{total - 1})")
            x = np.asarray(d["shift_cm1"], dtype=float)
            y = np.asarray(spec[pt], dtype=float)
            idx_arr = d["index_xyz"] if "index_xyz" in d.files else None
            xs, ys, zs = (list(d[k]) if k in d.files else [] for k in ("x_um", "y_um", "z_um"))
            pt_label = (plots._map_label(pt, idx_arr[pt], xs, ys, zs, kind)
                        if idx_arr is not None and pt < len(idx_arr) else f"point {pt}")
            src = str(npz)
    else:
        records = [r for r in (res.get("spectra") or []) if isinstance(r, dict) and r.get("file")]
        total = len(records)
        if total == 0:
            raise ValueError(f"study {study!r} (kind {kind or 'unknown'}) has no spectra to match")
        pt = 0 if point is None else int(point)
        if pt < 0 or pt >= total:
            raise ValueError(f"point {pt} is out of range for study {study!r} (0..{total - 1})")
        rec = records[pt]
        raw_p = Path(str(rec["file"]))
        shift_p = raw_p.with_suffix(".shift.txt")
        if not shift_p.exists() and (sd / "spectra" / shift_p.name).exists():
            shift_p = sd / "spectra" / shift_p.name
        if not raw_p.exists() and (sd / "spectra" / raw_p.name).exists():
            raw_p = sd / "spectra" / raw_p.name
        if shift_p.exists():
            sp = spectra.read(shift_p)
            x, y = sp["x"], sp["y"]
            src = str(shift_p)
        elif raw_p.exists():
            sp = spectra.read(raw_p)
            unit = sp["meta"].get("x_unit") or "nm"
            x, _ = spectra.to_shift(sp["x"], unit, laser_nm)
            y = sp["y"]
            src = str(raw_p)
        else:
            raise ValueError(f"spectrum file for study {study!r} point {pt} not found ({shift_p.name})")
        pt_label = plots._label(rec, kind)

    return {
        "x": x, "y": y, "kind": kind, "sample": sample,
        "point_index": pt, "total_points": total, "point_label": pt_label,
        "laser_nm": laser_nm, "grating": grating, "objective": objective,
        "reliable": reliable, "unreliable_because": unreliable_because,
        "source_file": src, "study_dir": sd,
    }


def match_study(
    folder: Path,
    study: str,
    *,
    point: int | None = None,
    libraries: list[str] | None = None,
    peaks: list[float] | None = None,
    range_cm1=None,
    tolerance_cm1: float = DEFAULT_TOLERANCE_CM1,
    exclusive: bool = True,
    baseline_correct: bool = True,
    baseline_degree: int = DEFAULT_BASELINE_DEGREE,
    despike: bool = True,
    mask_laser: bool = True,
    rank_by: str = "auto",
    top_n: int = 10,
    write_plot: bool = True,
    paths=None,
) -> dict:
    """Match a study's spectrum from a request folder against local .h5 libraries and optionally write match.html."""
    from . import __version__, profile as P

    loaded = _load_study_spectrum(Path(folder), study, point=point)
    title = f"{study}: {loaded['sample']}" + (f" — {loaded['point_label']}" if loaded["total_points"] > 1 else "")
    res, overlays, prep = match_spectrum_arrays(
        loaded["x"], loaded["y"],
        name=title,
        laser_nm=loaded["laser_nm"],
        libraries=libraries,
        peaks=peaks,
        range_cm1=range_cm1,
        tolerance_cm1=tolerance_cm1,
        exclusive=exclusive,
        baseline_correct=baseline_correct,
        baseline_degree=baseline_degree,
        despike=despike,
        mask_laser=mask_laser,
        rank_by=rank_by,
        top_n=top_n,
        paths=paths,
    )
    if not res.get("ok"):
        return res

    res["request"] = Path(folder).name
    res["study"] = study
    res["kind"] = loaded["kind"]
    res["point_index"] = loaded["point_index"]
    res["total_points"] = loaded["total_points"]
    res["point_label"] = loaded["point_label"]
    if loaded["laser_nm"] is not None:
        res["laser_nm"] = loaded["laser_nm"]
    if loaded["grating"] is not None:
        res["grating"] = loaded["grating"]
    if loaded["objective"] is not None:
        res["objective"] = loaded["objective"]

    if loaded["reliable"] is False:
        reasons = "; ".join(str(r) for r in loaded["unreliable_because"]) or "flagged unreliable"
        res["reliable"] = False
        res["unreliable_because"] = loaded["unreliable_because"]
        warns = list(res.get("warnings") or [])
        warns.insert(0, f"UNRELIABLE SPECTRUM: study '{study}' was flagged unreliable ({reasons}); "
                        "interpret library match scores with caution")
        res["warnings"] = warns

    if write_plot and overlays and prep.get("x") is not None and prep["x"].size >= 2:
        try:
            inst_name = str((P.load().get("system") or "HORIBA XploRA Plus"))
        except Exception:  # noqa: BLE001
            inst_name = "HORIBA XploRA Plus"
        plot_rel = f"{study}/match.html"
        plot_path = Path(folder) / plot_rel
        extra_meta = {
            "instrument": inst_name,
            "request": Path(folder).name,
            "study": study,
            "point": loaded["point_label"],
            "laser_nm": loaded["laser_nm"],
            "grating": loaded["grating"],
            "objective": loaded["objective"],
        }
        try:
            write_match_plot(
                plot_path, title, prep["x"], prep["y"], overlays, res,
                extra_meta=extra_meta, tool=f"ls6t {__version__}",
            )
            res["match_plot_file"] = plot_rel
        except (OSError, ValueError, TypeError) as ex:
            res["plot_error"] = f"the match plot page was not written: {ex}"

    return res


def match_file(
    path: Path | str,
    *,
    laser_nm: float | None = None,
    libraries: list[str] | None = None,
    peaks: list[float] | None = None,
    range_cm1=None,
    tolerance_cm1: float = DEFAULT_TOLERANCE_CM1,
    exclusive: bool = True,
    baseline_correct: bool = True,
    baseline_degree: int = DEFAULT_BASELINE_DEGREE,
    despike: bool = True,
    mask_laser: bool = True,
    rank_by: str = "auto",
    top_n: int = 10,
    plot_out: Path | str | None = None,
    paths=None,
) -> dict:
    """Match a standalone spectrum file (.shift.txt or wavelength .txt) against local .h5 libraries."""
    from . import __version__

    p = Path(path).expanduser()
    if not p.is_file():
        return {"ok": False, "errors": [f"file not found: {p}"]}
    sp = spectra.read(p)
    x, y, meta = sp["x"], sp["y"], sp["meta"]
    if x.size < 2:
        return {"ok": False, "errors": [f"{p.name}: no spectral data points found"]}

    las = _float_or_none(laser_nm)
    if las is None:
        las = _float_or_none(meta.get("laser_nm") or meta.get("acq.Laser"))

    unit = (meta.get("x_unit") or "").strip().lower()
    is_shift_file = p.name.lower().endswith(".shift.txt") or unit in ("1/cm", "cm-1", "cm^-1", "rel 1/cm", "raman shift")
    try:
        if not is_shift_file:
            if unit in ("nm", "ev"):
                x, _ = spectra.to_shift(x, unit, las)
            elif las is not None and not unit:
                # Explicit --laser-nm on a headerless wavelength file: convert nm -> Raman shift cm-1.
                x, _ = spectra.to_shift(x, "nm", las)
    except ValueError as exc:
        return {"ok": False, "errors": [str(exc)]}

    title = p.stem
    res, overlays, prep = match_spectrum_arrays(
        x, y,
        name=title,
        laser_nm=las,
        libraries=libraries,
        peaks=peaks,
        range_cm1=range_cm1,
        tolerance_cm1=tolerance_cm1,
        exclusive=exclusive,
        baseline_correct=baseline_correct,
        baseline_degree=baseline_degree,
        despike=despike,
        mask_laser=mask_laser,
        rank_by=rank_by,
        top_n=top_n,
        paths=paths,
    )
    if not res.get("ok"):
        return res
    res["file"] = str(p)
    if las is not None:
        res["laser_nm"] = las
    if plot_out is not None and overlays and prep.get("x") is not None and prep["x"].size >= 2:
        try:
            out_p = Path(plot_out).expanduser()
            write_match_plot(
                out_p, title, prep["x"], prep["y"], overlays, res,
                extra_meta={"file": p.name, "laser_nm": las},
                tool=f"ls6t {__version__}",
            )
            res["match_plot_file"] = str(out_p)
        except (OSError, ValueError, TypeError) as ex:
            res["plot_error"] = f"the match plot page was not written: {ex}"
    return res
