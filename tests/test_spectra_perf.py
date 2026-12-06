"""Tests for Priority 2 optimizations: vectorized spectrum I/O, analytic Jacobians, baseline, median filters, and render reuse."""
from __future__ import annotations

import numpy as np
import pytest

from labspec_translator import render, spectra


def test_spectra_read_fast_path_and_fallbacks(tmp_path):
    # 1. Clean 2-column file (fast path) with headers and decimal commas
    f1 = tmp_path / "clean.txt"
    f1.write_text("# x_unit=1/cm\n# laser_nm=532\n\n500,5\t10,25\n501,5\t20,50\n502,5\t30,75\n", encoding="utf-8")
    sp1 = spectra.read(f1)
    assert sp1["meta"] == {"x_unit": "1/cm", "laser_nm": "532"}
    assert np.allclose(sp1["x"], [500.5, 501.5, 502.5])
    assert np.allclose(sp1["y"], [10.25, 20.50, 30.75])

    # 2. Interspersed comment + malformed line + extra column (fallback path)
    f2 = tmp_path / "messy.txt"
    f2.write_text("# a=1\n100\t200\t999\nbad line\n# b=2\n101\t202\n", encoding="utf-8")
    sp2 = spectra.read(f2)
    assert sp2["meta"] == {"a": "1", "b": "2"}
    assert np.allclose(sp2["x"], [100.0, 101.0])
    assert np.allclose(sp2["y"], [200.0, 202.0])

    # 3. Empty / header-only file
    f3 = tmp_path / "empty.txt"
    f3.write_text("# only=header\n", encoding="utf-8")
    sp3 = spectra.read(f3)
    assert sp3["meta"] == {"only": "header"}
    assert sp3["x"].size == 0 and sp3["y"].size == 0


def test_spectra_write_read_roundtrip(tmp_path):
    x = np.linspace(100.0, 1800.0, 500)
    y = 250.0 + 1000.0 * np.exp(-0.5 * ((x - 520.7) / 3.0) ** 2)
    p = tmp_path / "roundtrip.shift.txt"
    spectra.write(p, x, y, {"x_unit": "1/cm", "laser_nm": 532})
    got = spectra.read(p)
    assert got["meta"] == {"x_unit": "1/cm", "laser_nm": "532"}
    assert np.allclose(got["x"], x, atol=1e-5)
    assert np.allclose(got["y"], y, atol=1e-3)


@pytest.mark.parametrize("shape,params", [
    ("gauss", (1200.0, 520.7, 5.2, 15.0, -0.3)),
    ("lorentz", (950.0, 520.7, 4.1, -8.0, 0.25)),
    ("pseudo_voigt", (1500.0, 520.7, 6.0, 0.42, 12.0, -0.15)),
])
def test_profile_jac_matches_finite_differences(shape, params):
    x = np.linspace(500.0, 540.0, 81)
    f = spectra.profile_fn(shape)
    jac = spectra.profile_jac(shape)
    J_ana = jac(x, *params)
    assert J_ana.shape == (x.size, len(params))
    J_num = np.empty_like(J_ana)
    eps = 1e-6
    for j in range(len(params)):
        dp = max(abs(params[j]) * eps, eps)
        p_hi = list(params)
        p_lo = list(params)
        p_hi[j] += dp
        p_lo[j] -= dp
        J_num[:, j] = (f(x, *p_hi) - f(x, *p_lo)) / (2.0 * dp)
    np.testing.assert_allclose(J_ana, J_num, rtol=1e-6, atol=1e-6)


@pytest.mark.parametrize("shape", ["gauss", "lorentz", "pseudo_voigt"])
def test_fit_peak_recovers_all_shapes_with_analytic_jac(shape):
    x = np.linspace(480.0, 560.0, 401)
    rng = np.random.default_rng(7)
    f = spectra.profile_fn(shape)
    if shape == "pseudo_voigt":
        y = f(x, 2000.0, 520.7, 5.5, 0.65, 20.0, -0.1)
    else:
        y = f(x, 2000.0, 520.7, 5.5, 20.0, -0.1)
    y = y + rng.normal(0.0, 5.0, x.size)
    res = spectra.fit_peak(x, y, 520.0, 40.0, shape=shape, name="Si")
    assert res["ok"], res
    assert res["position_cm1"] == pytest.approx(520.7, abs=0.05)
    assert res["fwhm_cm1"] == pytest.approx(5.5, rel=0.05)
    assert res["height"] == pytest.approx(2000.0, rel=0.05)


def test_baseline_einsum_matches_reference_polyfit():
    x = np.linspace(100.0, 1500.0, 700)
    bg = 300.0 + 0.4 * (x - 100.0) - 1.5e-4 * (x - 100.0) ** 2
    peak = 2000.0 * np.exp(-0.5 * ((x - 520.7) / 4.0) ** 2)
    y = bg + peak
    bl = spectra.baseline(x, y, degree=3)
    # Exact equivalence with reference iterative polyfit on scaled [-1, 1] axis
    u = (2.0 * x - (x.max() + x.min())) / (x.max() - x.min())
    work = y.copy()
    ref = np.zeros_like(y)
    for _ in range(100):
        c = np.polynomial.polynomial.polyfit(u, work, 3)
        ref = np.polynomial.polynomial.polyval(u, c)
        new = np.minimum(work, ref)
        if np.linalg.norm(new - work) <= 1e-4 * max(np.linalg.norm(work), 1e-12):
            break
        work = new
    np.testing.assert_allclose(bl, ref, rtol=1e-11, atol=1e-9)
    # Pure polynomial background (no peak) is recovered to machine precision
    np.testing.assert_allclose(spectra.baseline(x, bg, degree=3), bg, rtol=1e-11, atol=1e-9)


def test_spectrum_png_reuses_precomputed_curves(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    x = np.linspace(400.0, 650.0, 200)
    y = 100.0 + 500.0 * np.exp(-0.5 * ((x - 520.7) / 4.0) ** 2)
    bl = np.full_like(x, 100.0)
    fake_file = str(tmp_path / "p00000.txt")

    def _boom(*_a, **_kw):
        raise AssertionError("should not re-read or recompute baseline when curves are precomputed")

    monkeypatch.setattr(spectra, "read", _boom)
    monkeypatch.setattr(spectra, "baseline", _boom)
    out = render.spectrum_png(
        tmp_path / "spec.png",
        [fake_file],
        {"baseline": {"degree": 3}},
        532.0,
        "test",
        peaks=[{"ok": True, "name": "Si", "position_cm1": 520.7}],
        curves={fake_file: (x, y, bl)},
    )
    assert (tmp_path / "spec.png").exists() and out["path"].endswith("spec.png")
