"""Tests for offline local Raman spectral libraries and matching (labspec_translator.reflib)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")

from helpers import ROOT, SETUP, run_inline  # noqa: E402
from labspec_translator import api, cli, config, plots, spectra  # noqa: E402
from labspec_translator import reflib as RL  # noqa: E402


# --------------------------------------------------------------------------------------------- synthetic spectra & .h5

def _raman_curve(x: np.ndarray, bands: list[tuple[float, float, float]]) -> np.ndarray:
    """Sum of Gaussian Raman bands: [(center_cm1, height, fwhm_cm1), ...]."""
    y = np.zeros_like(x, dtype=float)
    for c, h, w in bands:
        sigma = w / 2.35482
        y += h * np.exp(-0.5 * ((x - c) / sigma) ** 2)
    return y


QUARTZ_BANDS = [(128.0, 0.25, 10.0), (206.0, 0.35, 16.0), (464.0, 1.0, 12.0), (696.0, 0.12, 14.0), (1161.0, 0.15, 14.0)]
CALCITE_BANDS = [(155.0, 0.20, 12.0), (281.0, 0.40, 12.0), (712.0, 0.18, 12.0), (1086.0, 1.0, 10.0)]
ANATASE_BANDS = [(144.0, 1.0, 10.0), (399.0, 0.35, 14.0), (516.0, 0.30, 14.0), (639.0, 0.45, 16.0)]
SI_BANDS = [(520.7, 1.0, 6.0), (960.0, 0.10, 45.0)]
PS_BANDS = [(621.0, 0.25, 10.0), (1001.4, 1.0, 9.0), (1031.8, 0.35, 10.0), (1602.3, 0.45, 12.0), (3054.3, 0.65, 18.0)]


def _make_rruff_h5(path: Path, *, extra_damaged: bool = False) -> Path:
    """RRUFF schema: /spectra/<group> with x, y datasets and `peaks` attr + wavelength metadata."""
    x = np.linspace(80.0, 3200.0, 1561)
    with h5py.File(path, "w") as f:
        f.attrs["Format"] = "rruff-raman-library"
        # Real build_rruff_library.py writes the download URL under capital 'Source': reflib must still report 'RRUFF'
        f.attrs["Source"] = "https://rruff.info/zipped_data_files/raman/"
        f.attrs["technique"] = "raman"
        f.attrs["license"] = "RRUFF"
        sp = f.create_group("spectra")

        g1 = sp.create_group("Quartz__R040031__Raman__532__0__unoriented__Raman_Data_Processed__10001")
        g1.create_dataset("x", data=x)
        g1.create_dataset("y", data=_raman_curve(x, QUARTZ_BANDS) * 1000.0)
        g1.attrs["name"] = "Quartz"
        g1.attrs["rruff_id"] = "R040031"
        g1.attrs["formula"] = "SiO2"
        g1.attrs["quality"] = "excellent"
        g1.attrs["peaks"] = np.array([b[0] for b in QUARTZ_BANDS])
        g1.attrs["intensities"] = np.array([b[1] for b in QUARTZ_BANDS])
        # No wavelength attr here on purpose: must be parsed from RRUFF group name (532) + orientation/processing!

        g2 = sp.create_group("Calcite_R040070")
        g2.create_dataset("x", data=x)
        g2.create_dataset("y", data=_raman_curve(x, CALCITE_BANDS) * 1000.0)
        g2.attrs["name"] = "Calcite"
        g2.attrs["rruff_id"] = "R040070"
        g2.attrs["formula"] = "CaCO3"
        g2.attrs["wavelength"] = "785 nm"
        g2.attrs["orientation"] = "unoriented"
        g2.attrs["peaks"] = np.array([b[0] for b in CALCITE_BANDS])
        g2.attrs["intensities"] = np.array([b[1] for b in CALCITE_BANDS])

        g3 = sp.create_group("Anatase_R060277")
        g3.create_dataset("x", data=x)
        g3.create_dataset("y", data=_raman_curve(x, ANATASE_BANDS) * 1000.0)
        g3.attrs["name"] = "Anatase"
        g3.attrs["rruff_id"] = "R060277"
        g3.attrs["formula"] = "TiO2"
        g3.attrs["laser_nm"] = 532.0
        g3.attrs["peaks"] = np.array([b[0] for b in ANATASE_BANDS])
        g3.attrs["intensities"] = np.array([b[1] for b in ANATASE_BANDS])

        if extra_damaged:
            gd = sp.create_group("Broken_Entry")
            gd.attrs["name"] = "Broken"
            # Non-numeric string dataset under peaks triggers ValueError when read as float -> skipped cleanly
            gd.create_dataset("peaks", data=np.array([b"not_a_number"]))
    return path


def _make_group_library_h5(path: Path) -> Path:
    """Group `library` schema (Open Specy / ROD group mode): /spectra/<id> with peaks + intensities + x/y."""
    x = np.linspace(100.0, 3200.0, 1551)
    with h5py.File(path, "w") as f:
        f.attrs["source"] = "OpenSpecy"
        f.attrs["technique"] = "raman"
        f.attrs["license"] = "CC-BY-4.0"
        sp = f.create_group("spectra")

        g1 = sp.create_group("os_ps_01")
        g1.create_dataset("x", data=x)
        # Add realistic broad sloped fluorescence background in raw Open Specy spectrum to verify baseline removal
        u_ref = (x - 1600.0) / 1600.0
        fluor = 0.6 + 0.35 * u_ref - 0.25 * u_ref ** 2 + 0.1 * u_ref ** 3
        g1.create_dataset("y", data=_raman_curve(x, PS_BANDS) + fluor)
        g1.create_dataset("peaks", data=np.array([b[0] for b in PS_BANDS]))
        g1.create_dataset("intensities", data=np.array([b[1] for b in PS_BANDS]))
        g1.attrs["name"] = "Polystyrene"
        g1.attrs["spectrum_id"] = "OS-PS-01"
        g1.attrs["collection"] = "polymers"
        g1.attrs["excitation_nm"] = 785

        g2 = sp.create_group("os_si_01")
        g2.create_dataset("x", data=x)
        g2.create_dataset("y", data=_raman_curve(x, SI_BANDS))
        g2.create_dataset("peaks", data=np.array([b[0] for b in SI_BANDS]))
        g2.create_dataset("intensities", data=np.array([b[1] for b in SI_BANDS]))
        g2.attrs["name"] = "Silicon"
        g2.attrs["spectrum_id"] = "OS-SI-01"
        g2.attrs["formula"] = "Si"
        g2.attrs["collection"] = "semiconductors"
        g2.attrs["laser_wavelength"] = 638
    return path


def _make_flat_h5(path: Path) -> Path:
    """Flat peaks-only schema (`--flat`, e.g. build_rod_library.py --flat)."""
    p_all = np.array([128.0, 206.0, 464.0, 696.0, 1161.0,
                      155.0, 281.0, 712.0, 1086.0,
                      520.7, 960.0], dtype=float)
    i_all = np.array([0.25, 0.35, 1.0, 0.12, 0.15,
                      0.20, 0.40, 0.18, 1.0,
                      1.0, 0.10], dtype=float)
    offs = np.array([0, 5, 9, 11], dtype=np.int64)
    dt = h5py.string_dtype(encoding="utf-8")
    with h5py.File(path, "w") as f:
        f.attrs["schema"] = "flat"
        f.attrs["source"] = "ROD"
        f.attrs["technique"] = "raman"
        f.create_dataset("peaks_all", data=p_all)
        f.create_dataset("inten_all", data=i_all)
        f.create_dataset("offsets", data=offs)
        f.create_dataset("group", data=np.array(["rod_1", "rod_2", "rod_3"], dtype=object), dtype=dt)
        f.create_dataset("name", data=np.array(["Quartz", "Calcite", "Silicon"], dtype=object), dtype=dt)
        f.create_dataset("formula", data=np.array(["SiO2", "CaCO3", "Si"], dtype=object), dtype=dt)
        f.create_dataset("id", data=np.array(["ROD0001", "ROD0002", "ROD0003"], dtype=object), dtype=dt)
        f.create_dataset("url", data=np.array(["https://solsa.crystallography.net/rod/1", "", ""], dtype=object), dtype=dt)
        f.create_dataset("wavelength", data=np.array([532.0, 785.0, 638.0], dtype=float))
    return path


def _write_fake_spectrum_study(out_dir: Path, req_name: str, study: str, x: np.ndarray, y: np.ndarray, *,
                               laser_nm: float = 532.0, reliable: bool = True,
                               unreliable_because: list[str] | None = None, user: str = "DOMAIN\\alice") -> Path:
    folder = out_dir / req_name
    sd = folder / study
    sp_dir = sd / "spectra"
    sp_dir.mkdir(parents=True)
    raw = sp_dir / "p00000.txt"
    shift = sp_dir / "p00000.shift.txt"
    spectra.write(shift, x, y, meta={"x_unit": "1/cm", "laser_nm": str(laser_nm)})
    raw.write_text("# placeholder raw\n", encoding="utf-8")
    (folder / "request.json").write_text(json.dumps({"user": user, "studies": [study]}), encoding="utf-8")
    (folder / "studies.json").write_text(json.dumps({study: {"kind": "spectrum", "setup": {"laser_nm": laser_nm}}}),
                                         encoding="utf-8")
    res = {
        "ok": True,
        "kind": "spectrum",
        "sample": {"name": "unknown_mineral"},
        "setup": {"laser_nm": laser_nm, "grating": 1200, "objective": "x100_VIS"},
        "instrument": {"laser_nm": laser_nm, "grating": 1200, "objective": "x100_VIS"},
        "reliable": reliable,
        "unreliable_because": list(unreliable_because or []),
        "spectra": [{"point": 0, "file": str(raw)}],
    }
    (sd / f"{study}.json").write_text(json.dumps(res), encoding="utf-8")
    return folder


def _write_fake_map_study(out_dir: Path, req_name: str, study: str, x: np.ndarray, spectra_2d: np.ndarray, *,
                          laser_nm: float = 532.0, user: str = "DOMAIN\\alice") -> Path:
    folder = out_dir / req_name
    sd = folder / study
    sd.mkdir(parents=True)
    n = spectra_2d.shape[0]
    idx = np.array([[i, 0, 0] for i in range(n)], dtype=int)
    np.savez(sd / f"{study}_map.npz", shift_cm1=x, spectra=spectra_2d, index_xyz=idx,
             x_um=np.arange(n, dtype=float) * 2.0, y_um=np.array([0.0]), z_um=np.array([0.0]))
    (folder / "request.json").write_text(json.dumps({"user": user, "studies": [study]}), encoding="utf-8")
    (folder / "studies.json").write_text(json.dumps({study: {"kind": "map", "setup": {"laser_nm": laser_nm}}}),
                                         encoding="utf-8")
    res = {
        "ok": True,
        "kind": "map",
        "sample": {"name": "two_phase_map"},
        "setup": {"laser_nm": laser_nm, "grating": 1200, "objective": "x100_VIS"},
        "instrument": {"laser_nm": laser_nm, "grating": 1200, "objective": "x100_VIS"},
        "reliable": True,
        "unreliable_because": [],
    }
    (sd / f"{study}.json").write_text(json.dumps(res), encoding="utf-8")
    return folder


# --------------------------------------------------------------------------------------------- schemas, cache, resilience

def test_three_schemas_metadata_and_search(tmp_path, monkeypatch):
    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    _make_rruff_h5(lib_dir / "rruff_raman_library.h5", extra_damaged=True)
    _make_group_library_h5(lib_dir / "openspecy_raman.h5")
    _make_flat_h5(lib_dir / "rod_raman_library.h5")
    monkeypatch.setenv("LS6T_LIBRARIES", str(lib_dir))

    assert RL.sniff_schema(lib_dir / "rruff_raman_library.h5") == "rruff"
    assert RL.sniff_schema(lib_dir / "openspecy_raman.h5") == "library"
    assert RL.sniff_schema(lib_dir / "rod_raman_library.h5") == "flat"

    listed = api.spectral_libraries()
    assert listed["ok"] and listed["total_spectra"] == 8
    by_file = {item["file"]: item for item in listed["libraries"]}
    assert by_file["rruff_raman_library.h5"]["schema"] == "rruff"
    assert by_file["rruff_raman_library.h5"]["has_curves"] is True
    assert by_file["rruff_raman_library.h5"]["damaged_skipped"] == 1
    assert by_file["openspecy_raman.h5"]["schema"] == "library"
    assert by_file["openspecy_raman.h5"]["has_curves"] is True
    assert by_file["rod_raman_library.h5"]["schema"] == "flat"
    assert by_file["rod_raman_library.h5"]["has_curves"] is False

    # RRUFF group-name laser fallback (532) + orientation/processing
    q_hits = api.spectral_libraries(query="quartz", library="rruff")
    assert q_hits["ok"] and q_hits["total_matches"] == 1
    m0 = q_hits["matches"][0]
    assert m0["name"] == "Quartz" and m0["id"] == "R040031" and m0["laser_nm"] == 532.0
    assert m0["orientation"] == "unoriented" and m0["processing"] == "processed"

    # Search by laser wavelength and formula
    las_hits = api.spectral_libraries(query="785")
    names_785 = {(m["name"], m["library"]) for m in las_hits["matches"]}
    assert ("Calcite", "rruff_raman_library.h5") in names_785
    assert ("Polystyrene", "openspecy_raman.h5") in names_785
    assert ("Calcite", "rod_raman_library.h5") in names_785

    tio2 = api.spectral_libraries(query="TiO2")
    assert len(tio2["matches"]) == 1 and tio2["matches"][0]["name"] == "Anatase"


def test_cache_hit_invalidation_and_corrupt_file_resilience(tmp_path, monkeypatch):
    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    good = _make_flat_h5(lib_dir / "rod_raman_library.h5")
    bad = lib_dir / "corrupt.h5"
    bad.write_bytes(b"not an hdf5 file at all")
    monkeypatch.setenv("LS6T_LIBRARIES", str(lib_dir))

    lib1 = RL.load_library(good)
    lib2 = RL.load_library(good)
    assert lib1 is lib2  # exact cached object

    # Rewrite with different size/mtime -> cache invalidates automatically
    time.sleep(0.02)
    _make_rruff_h5(good)
    os.utime(good, (time.time() + 5, time.time() + 5))
    lib3 = RL.load_library(good)
    assert lib3 is not lib1 and lib3["schema"] == "rruff"

    # Corrupt file is reported in errors without hiding the good library
    listed = RL.list_libraries()
    assert listed["ok"] and len(listed["libraries"]) == 1
    assert listed["libraries"][0]["file"] == "rod_raman_library.h5"
    assert any("corrupt.h5" in e for e in listed["errors"])


# --------------------------------------------------------------------------------------------- config paths & dedup

def test_config_library_paths_single_facility_override_and_dedup(tmp_path, monkeypatch):
    from labspec_translator.labt_instrument import FAC, LIVE_NAMES

    # `libraries` stays at the facility root (never live\)
    assert "libraries" not in LIVE_NAMES
    assert FAC.is_live("libraries") is False

    fac = tmp_path / "ProgramData_ls6t"
    home = tmp_path / "user_home"
    monkeypatch.delenv("LS6T_LIBRARIES", raising=False)
    monkeypatch.setenv("LS6T_HOME", str(home))
    monkeypatch.setenv("LS6T_FACILITY", str(fac))

    # Single mode (no facility.json yet): shared dir still precedes account_home/libraries
    assert not config.facility_active()
    assert config.shared_library_dir() == fac / "libraries"
    assert config.library_paths() == [fac / "libraries", home / "libraries"]

    # Facility mode (facility.json present): home() is fac/live, but library_paths() NEVER uses live/libraries!
    fac.mkdir(parents=True)
    (fac / "facility.json").write_text('{"tool": "ls6t"}', encoding="utf-8")
    assert config.facility_active()
    assert config.home() == fac / "live"
    assert config.library_paths() == [fac / "libraries", home / "libraries"]
    assert all("live" not in p.parts for p in config.library_paths())
    assert "LS6T_LIBRARIES" in config.settings()

    # Duplicate filename deduplication: shared folder takes precedence over account_home/libraries
    (fac / "libraries").mkdir(parents=True)
    (home / "libraries").mkdir(parents=True)
    _make_rruff_h5(fac / "libraries" / "rruff_raman_library.h5")
    _make_flat_h5(home / "libraries" / "rruff_raman_library.h5")
    _make_group_library_h5(home / "libraries" / "openspecy_raman.h5")

    found = RL.discover_files()
    assert [p.parent for p in found] == [fac / "libraries", home / "libraries"]
    assert [p.name for p in found] == ["rruff_raman_library.h5", "openspecy_raman.h5"]
    libs, _ = RL.load_libraries()
    assert libs[0]["schema"] == "rruff"  # shared copy won

    # LS6T_LIBRARIES override
    custom = tmp_path / "custom.h5"
    _make_flat_h5(custom)
    monkeypatch.setenv("LS6T_LIBRARIES", f"{custom}{os.pathsep}{home / 'libraries'}")
    assert config.library_paths() == [custom, home / "libraries"]


# --------------------------------------------------------------------------------------------- Raman preprocessing

def test_raman_preprocessing_fluorescence_despike_and_laser_mask(tmp_path, monkeypatch):
    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    _make_rruff_h5(lib_dir / "rruff_raman_library.h5")
    monkeypatch.setenv("LS6T_LIBRARIES", str(lib_dir))

    x = np.linspace(-20.0, 2000.0, 1011)
    quartz = _raman_curve(x, QUARTZ_BANDS) * 1000.0

    # 1. Strong broad fluorescence baseline: baseline_correct=True dramatically improves HQI
    u = (x - 1000.0) / 1000.0
    fluor = 4000.0 + 2200.0 * u - 1400.0 * u ** 2 + 500.0 * u ** 3
    res_bl, _, _ = RL.match_spectrum_arrays(x, quartz + fluor, laser_nm=532.0, baseline_correct=True, despike=False)
    res_nobl, _, _ = RL.match_spectrum_arrays(x, quartz + fluor, laser_nm=532.0, baseline_correct=False, despike=False)
    assert res_bl["ok"] and res_bl["candidates"][0]["name"] == "Quartz"
    hqi_bl = res_bl["candidates"][0]["hqi"]
    q_nobl = next((c["hqi"] for c in res_nobl["candidates"] if c["name"] == "Quartz"), 0.0)
    assert hqi_bl > 95.0 and hqi_bl > q_nobl + 50.0

    # Steep Gaussian fluorescence hump: degree-3 still gets high hqi_deriv, and baseline_degree=5 recovers >95% HQI
    hump = 4000.0 + 3500.0 * np.exp(-0.5 * ((x - 1100.0) / 550.0) ** 2)
    res_d3, _, _ = RL.match_spectrum_arrays(x, quartz + hump, laser_nm=532.0, baseline_degree=3, despike=False)
    res_d5, _, _ = RL.match_spectrum_arrays(x, quartz + hump, laser_nm=532.0, baseline_degree=5, despike=False)
    assert res_d3["candidates"][0]["name"] == "Quartz" and res_d3["candidates"][0]["hqi_deriv"] > 95.0
    assert res_d5["candidates"][0]["name"] == "Quartz" and res_d5["candidates"][0]["hqi"] > 95.0

    # 2. Cosmic-ray spike: despike=True strips a huge 1-pixel spike so Quartz still scores >95% HQI
    y_spiked = quartz.copy() + 100.0
    spike_idx = int(np.argmin(np.abs(x - 850.0)))
    y_spiked[spike_idx] += 50000.0
    res_ds, _, _ = RL.match_spectrum_arrays(x, y_spiked, laser_nm=532.0, despike=True)
    res_nods, _, _ = RL.match_spectrum_arrays(x, y_spiked, laser_nm=532.0, despike=False)
    assert res_ds["ok"] and res_ds["candidates"][0]["name"] == "Quartz"
    assert res_ds["candidates"][0]["hqi"] > 95.0
    assert any(abs(p - 850.0) < 3.0 for p in res_ds["parameters"].get("despiked_cm1", []))
    q_nods = next((c["hqi"] for c in res_nods["candidates"] if c["name"] == "Quartz"), 0.0)
    assert res_ds["candidates"][0]["hqi"] > q_nods + 40.0

    # 3. Rayleigh laser line near 0 cm-1: masked by default (range starts >= 50), overridable via range_cm1
    rayleigh = 20000.0 * np.exp(-0.5 * ((x - 0.0) / 8.0) ** 2)
    y_ray = quartz + rayleigh
    res_masked, _, _ = RL.match_spectrum_arrays(x, y_ray, laser_nm=532.0, mask_laser=True)
    assert res_masked["ok"] and res_masked["parameters"]["range_cm1"][0] >= 50.0
    assert res_masked["candidates"][0]["name"] == "Quartz"
    assert all(p >= 50.0 for p in res_masked["measured_peaks_cm1"])

    # Explicit range_cm1=[0, 1500] must NOT be silently clipped above 0
    res_explicit, _, _ = RL.match_spectrum_arrays(x, y_ray, laser_nm=532.0, range_cm1=[0.0, 1500.0], mask_laser=True)
    assert res_explicit["parameters"]["range_cm1"][0] == pytest.approx(0.0, abs=0.2)

    # 4. Excitation wavelength difference noted without dropping candidate (Calcite is 785 nm in lib, measured 532 nm)
    calcite = _raman_curve(x, CALCITE_BANDS) * 1000.0
    res_cal, _, _ = RL.match_spectrum_arrays(x, calcite, laser_nm=532.0)
    top = res_cal["candidates"][0]
    assert top["name"] == "Calcite" and top["laser_nm"] == 785.0 and top["laser_nm_differs"] is True
    assert "785" in top["laser_note"] and "532" in top["laser_note"]
    assert "excitation_note" in res_cal["parameters"]


def test_correlated_noise_does_not_flood_peaks():
    """LabSpec DeNoise-like correlated noise (high noise_smooth vs low noise_sigma) must not create false peaks."""
    rng = np.random.default_rng(42)
    x = np.linspace(100.0, 2000.0, 1200)
    raw_noise = rng.normal(0.0, 6.0, size=x.size)
    # 9-point moving average creates correlated ripples (low pixel-to-pixel d2, larger smooth scatter)
    corr_noise = np.convolve(raw_noise, np.ones(9) / 9.0, mode="same")
    signal = _raman_curve(x, [(520.7, 30.0, 8.0)]) + corr_noise
    pks, _, _ = RL.detect_peaks(x, signal)
    assert any(abs(p - 520.7) < 5.0 for p in pks)
    assert len(pks) <= 3  # correlated ripples are gated out


# --------------------------------------------------------------------------------------------- end-to-end study, map, facility, CLI

def test_api_match_spectrum_study_map_unreliable_and_facility(tmp_path, monkeypatch):
    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    _make_rruff_h5(lib_dir / "rruff_raman_library.h5")
    _make_group_library_h5(lib_dir / "openspecy_raman.h5")
    monkeypatch.setenv("LS6T_LIBRARIES", str(lib_dir))

    x = np.linspace(80.0, 3200.0, 1561)
    y_ps = _raman_curve(x, PS_BANDS) * 1500.0 + 300.0
    out_dir = config.out_dir()

    # 1. Spectrum study (.shift.txt)
    req = _write_fake_spectrum_study(out_dir, "run_spec_1", "ps_scan", x, y_ps, laser_nm=785.0)
    r = api.match_spectrum(req.name, "ps_scan")
    assert r["ok"] and r["candidates"][0]["name"] == "Polystyrene"
    assert r["candidates"][0]["hqi"] > 90.0
    assert r["point_index"] == 0 and r["total_points"] == 1
    assert r["laser_nm"] == 785.0 and r["grating"] == 1200
    assert "never a confirmed material identification" in r["reporting"]
    assert r["match_plot_file"] == "ps_scan/match.html"
    plot_path = req / r["match_plot_file"]
    assert plot_path.is_file() and plot_path.stat().st_size < plots.MAX_PAGE_BYTES

    # Retrievable via get_output (get_file with request) and ascending Raman-shift x-axis
    got = api.get_output(req.name, r["match_plot_file"])
    assert got["ok"] and "Raman shift (cm-1)" in got["text"]
    m_x = re.search(r'"x":\s*\[([0-9eE.+,\-\s]+)\]', got["text"])
    assert m_x is not None
    xs_plot = [float(v) for v in m_x.group(1).split(",")[:10]]
    assert xs_plot == sorted(xs_plot) and xs_plot[0] < xs_plot[-1]

    # 2. Map study (_map.npz with point=k)
    y_q = _raman_curve(x, QUARTZ_BANDS) * 1200.0
    y_c = _raman_curve(x, CALCITE_BANDS) * 1200.0
    req_map = _write_fake_map_study(out_dir, "run_map_1", "grain_map", x, np.vstack([y_q, y_c]), laser_nm=532.0)
    r0 = api.match_spectrum(req_map.name, "grain_map", point=0)
    r1 = api.match_spectrum(req_map.name, "grain_map", point=1)
    assert r0["ok"] and r0["candidates"][0]["name"] == "Quartz" and r0["point_index"] == 0 and r0["total_points"] == 2
    assert r1["ok"] and r1["candidates"][0]["name"] == "Calcite" and r1["point_index"] == 1
    r_oob = api.match_spectrum(req_map.name, "grain_map", point=5)
    assert not r_oob["ok"] and "out of range" in r_oob["errors"][0]

    # 3. Unreliable study still matches, with prominent warning quoting unreliable_because
    req_unrel = _write_fake_spectrum_study(
        out_dir, "run_unrel_1", "sat_scan", x, y_q, laser_nm=532.0,
        reliable=False, unreliable_because=["saturated (12 pixels >= 98% full scale)"],
    )
    ru = api.match_spectrum(req_unrel.name, "sat_scan")
    assert ru["ok"] and ru["reliable"] is False and ru["candidates"][0]["name"] == "Quartz"
    assert any("saturated" in w and "UNRELIABLE" in w for w in ru.get("warnings", []))

    # 4. Flat peaks-only library generates synthetic Gaussian overlay & ranks by peak_f1 in auto mode
    flat_dir = tmp_path / "flat_only"
    flat_dir.mkdir()
    _make_flat_h5(flat_dir / "rod_raman_library.h5")
    monkeypatch.setenv("LS6T_LIBRARIES", str(flat_dir))
    rf = api.match_spectrum(req_map.name, "grain_map", point=0)
    assert rf["ok"] and rf["parameters"]["rank_by"] == "peak_f1"
    assert rf["candidates"][0]["name"] == "Quartz" and "hqi" not in rf["candidates"][0]
    assert (req_map / rf["match_plot_file"]).is_file()

    # Explicit peaks bypasses HQI
    rp = api.match_spectrum(req_map.name, "grain_map", point=0, peaks=[155.0, 281.0, 712.0, 1086.0])
    assert rp["ok"] and rp["parameters"]["peaks_source"] == "user"
    assert rp["candidates"][0]["name"] == "Calcite"

    # 5. Facility-mode cross-user refusal
    fac = tmp_path / "fac"
    fac.mkdir()
    (fac / "facility.json").write_text('{"tool": "ls6t"}', encoding="utf-8")
    monkeypatch.setenv("LS6T_FACILITY", str(fac))
    from labspec_translator import facility as FA
    monkeypatch.setattr(FA, "current_user", lambda: "DOMAIN\\bob")
    r_denied = api.match_spectrum(req.name, "ps_scan")
    assert not r_denied["ok"] and "another account" in r_denied["errors"][0]


def test_cli_libraries_and_match_study_and_file(tmp_path, monkeypatch, capsys):
    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    _make_rruff_h5(lib_dir / "rruff_raman_library.h5")
    monkeypatch.setenv("LS6T_LIBRARIES", str(lib_dir))

    rc = cli.main(["libraries"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] and out["total_spectra"] == 3

    rc = cli.main(["libraries", "anatase", "--library", "rruff", "--limit", "5"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["total_matches"] == 1 and out["matches"][0]["name"] == "Anatase"

    # Match study via CLI
    x = np.linspace(80.0, 2000.0, 961)
    y_an = _raman_curve(x, ANATASE_BANDS) * 1000.0
    req = _write_fake_spectrum_study(config.out_dir(), "run_cli_1", "tio2", x, y_an, laser_nm=532.0)
    rc = cli.main(["match", req.name, "tio2", "--tolerance", "6", "--rank-by", "hqi", "--top", "3"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] and out["candidates"][0]["name"] == "Anatase"

    # Match standalone .shift.txt file with --plot-out
    shift_file = tmp_path / "sample.shift.txt"
    spectra.write(shift_file, x, _raman_curve(x, QUARTZ_BANDS) * 500.0, meta={"x_unit": "1/cm"})
    plot_out = tmp_path / "standalone_match.html"
    rc = cli.main(["match", "--file", str(shift_file), "--plot-out", str(plot_out)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] and out["candidates"][0]["name"] == "Quartz"
    assert plot_out.is_file() and plot_out.stat().st_size < plots.MAX_PAGE_BYTES

    # Match standalone wavelength .txt file converted with --laser-nm
    laser_nm = 532.0
    x_nm = 1e7 / (1e7 / laser_nm - x)
    nm_file = tmp_path / "sample_nm.txt"
    spectra.write(nm_file, x_nm, _raman_curve(x, CALCITE_BANDS) * 500.0, meta={"x_unit": "nm"})
    rc = cli.main(["match", "--file", str(nm_file), "--laser-nm", "532", "--no-plot"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] and out["candidates"][0]["name"] == "Calcite"
    assert "match_plot_file" not in out


def test_mcp_tools_full_measure_and_session(monkeypatch):
    pytest.importorskip("mcp")
    import importlib
    from labspec_translator import labt_instrument, mcp_server

    assert "spectral_libraries" in mcp_server.USER_TOOLS
    assert "match_spectrum" in mcp_server.USER_TOOLS
    assert "match_spectrum" in labt_instrument.SESSION_NOTES
    assert "spectral_libraries" in mcp_server.INSTRUCTIONS and "match_spectrum" in mcp_server.INSTRUCTIONS
    assert len(mcp_server.INSTRUCTIONS.splitlines()) <= 32  # leaves 2 lines for TEST MODE (<= 34 total)

    monkeypatch.setenv("LS6T_TOOLS", "measure")
    m = importlib.reload(mcp_server)
    try:
        assert hasattr(m, "spectral_libraries") and hasattr(m, "match_spectrum")
        assert "spectral_libraries" in m.INSTRUCTIONS and "match_spectrum" in m.INSTRUCTIONS
    finally:
        monkeypatch.delenv("LS6T_TOOLS", raising=False)
        importlib.reload(mcp_server)


def test_lazy_import_guard():
    """Importing mcp_server, cli, or api must never import h5py or labspec_translator.reflib at startup."""
    root = str(ROOT)
    py_path = os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH")) if p)
    code = (
        "import sys; "
        "import labspec_translator.cli; "
        "import labspec_translator.api; "
        "import labspec_translator.mcp_server; "
        "assert 'h5py' not in sys.modules, 'h5py imported at startup'; "
        "assert 'labspec_translator.reflib' not in sys.modules, 'reflib imported at startup'; "
        "print('LAZY-OK')"
    )
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, timeout=30,
        env={**os.environ, "PYTHONPATH": py_path}, cwd=root,
    )
    assert r.returncode == 0 and "LAZY-OK" in r.stdout, r.stderr or r.stdout


def test_simulator_end_to_end_match_and_mcp_get_file(tmp_path, monkeypatch):
    """Real simulator spectrum study -> mcp_server.match_spectrum -> match.html -> mcp_server.get_file."""
    pytest.importorskip("mcp")
    from labspec_translator import mcp_server

    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    _make_group_library_h5(lib_dir / "openspecy_raman.h5")
    monkeypatch.setenv("LS6T_LIBRARIES", str(lib_dir))

    st = run_inline({"si_run": {
        "kind": "spectrum",
        "sample": {"name": "Si wafer"},
        "setup": SETUP,
        "acquire": {"range_cm1": [200, 1200], "exposure_s": 0.2, "accumulations": 1},
    }})
    assert st["done"] and st["studies"]["si_run"]["ok"]

    res = mcp_server.match_spectrum(st["request"], "si_run")
    assert res["ok"] and res["candidates"][0]["name"] == "Silicon"
    assert res["match_plot_file"] == "si_run/match.html"
    got = mcp_server.get_file(path=res["match_plot_file"], request=st["request"])
    assert got["ok"] and "Raman shift (cm-1)" in got["text"] and "Silicon" in got["text"]


def test_windows_permission_error_hint(tmp_path, monkeypatch):
    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    f = _make_flat_h5(lib_dir / "locked.h5")
    monkeypatch.setenv("LS6T_LIBRARIES", str(lib_dir))
    monkeypatch.setattr(RL, "_is_windows", lambda: True)
    monkeypatch.setattr(RL, "load_library", lambda p: (_ for _ in ()).throw(PermissionError("access denied")))
    libs, errs = RL.load_libraries()
    assert libs == [] and len(errs) == 1
    assert "copy the file into" in errs[0] and "icacls" in errs[0] and str(f) in errs[0]

