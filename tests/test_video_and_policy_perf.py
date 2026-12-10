"""Tests for Priority 4: video.py performance (cropped refine_feature, image_shift fast-accept, snapshot lum reuse)
and facility.py stat-keyed policy.json caching."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from scipy.ndimage import median_filter

from labspec_translator import facility as FA, profile as P, video as V


def _synthetic_dec(h: int = 240, w: int = 320, cx: float = 12.0, cy: float = -8.0, dark: bool = True):
    xs = np.linspace(0.0, 32.0, w)
    ys = np.linspace(4.0, -20.0, h)
    X, Y = np.meshgrid(xs, ys)
    rng = np.random.default_rng(7)
    base = 120.0 + 0.3 * X - 0.2 * Y + rng.normal(0.0, 1.5, size=(h, w))
    blob = 60.0 * np.exp(-0.5 * (((X - cx) / 0.8) ** 2 + ((Y - cy) / 0.8) ** 2))
    img = np.clip(base - blob if dark else base + blob, 0, 255)
    rgb = np.stack([img, img, img], axis=-1).astype(np.uint8)
    return {"img": rgb, "xs": xs, "ys": ys, "um": True, "width": w, "height": h}


def test_refine_feature_cropped_matches_full_frame_reference():
    """Cropped median_filter in refine_feature gives the same centroid as full-frame median_filter."""
    for dark in (True, False):
        dec = _synthetic_dec(cx=14.35, cy=-9.25, dark=dark)
        got = V.refine_feature(dec, 14.0, -9.0, r_um=3.0)
        assert got is not None and got["dark"] is dark
        assert abs(got["x_um"] - 14.35) < 0.15 and abs(got["y_um"] - (-9.25)) < 0.15

        # Compare against full-frame median_filter reference
        lum = V._lum(dec["img"])
        xs, ys = dec["xs"], dec["ys"]
        um_px = abs(xs[-1] - xs[0]) / max(dec["width"] - 1, 1)
        X, Y = np.meshgrid(xs, ys)
        near = np.hypot(X - 14.0, Y - (-9.0)) <= 3.0
        bg = median_filter(lum, size=max(5, int(3 * 3.0 / um_px) | 1))
        d = lum - bg
        c = np.clip(-d if dark else d, 0, None) * near
        c = np.clip(c - 0.3 * c.max(), 0, None)
        ref_x = round(float((c * X).sum() / c.sum()), 3)
        ref_y = round(float((c * Y).sum() / c.sum()), 3)
        assert got["x_um"] == pytest.approx(ref_x, abs=0.002)
        assert got["y_um"] == pytest.approx(ref_y, abs=0.002)

    # Featureless frame returns None
    flat = _synthetic_dec()
    flat["img"] = np.full_like(flat["img"], 120)
    assert V.refine_feature(flat, 12.0, -8.0, r_um=3.0) is None


def test_image_shift_fast_accepts_clean_phase_match_and_falls_back_when_needed(monkeypatch):
    """Clean translations hit the fast-accept path without invoking scipy.ndimage.zoom."""
    rng = np.random.default_rng(11)
    from scipy.ndimage import gaussian_filter
    big = gaussian_filter(rng.normal(0.0, 1.0, size=(220, 260)), 3.0)
    a = big[20:180, 20:220]
    # Shift content by (+12 rows, -18 cols): B[r+12, c-18] = A[r, c] => B starts at big[20-12:..., 20+18:...]
    b = big[8:168, 38:238]

    import scipy.ndimage as ndi
    called = {"zoom": 0}
    real_zoom = ndi.zoom

    def spy_zoom(*args, **kwargs):
        called["zoom"] += 1
        return real_zoom(*args, **kwargs)

    monkeypatch.setattr(ndi, "zoom", spy_zoom)
    dr, dc = V.image_shift(a, b)
    assert abs(dr - 12.0) < 0.25 and abs(dc - (-18.0)) < 0.25
    assert called["zoom"] == 0

    # Noisy / unrelated frames still fall back safely and return finite or NaN floats without crashing
    n1 = rng.normal(size=(60, 80))
    n2 = rng.normal(size=(60, 80))
    r, c = V.image_shift(n1, n2, axis="y")
    assert isinstance(r, float) and isinstance(c, float)


def test_policy_cache_hits_isolates_copies_and_invalidates_on_change(tmp_path, monkeypatch):
    """facility.load_policy() and access() cache policy.json by stat signature and invalidate on update."""
    home = Path(os.environ["LS6T_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    P.save(P.load())
    monkeypatch.setenv("LS6T_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    assert FA.init()["ok"]
    FA.clear_policy_cache()

    reads = {"n": 0}
    orig_read_text = Path.read_text
    pp = FA.policy_path()

    def spy_read_text(self, *args, **kwargs):
        if self == pp:
            reads["n"] += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)
    prof = P.load()
    pol1, errs1 = FA.load_policy(prof)
    assert pol1 is not None and not errs1 and reads["n"] == 1
    pol1["admins"].append("MUTATED")

    # Second load and access() hit the cache (no extra disk read) and see unmutated copy
    pol2, errs2 = FA.load_policy(prof)
    assert pol2 is not None and not errs2 and "MUTATED" not in pol2["admins"]
    assert reads["n"] == 1
    assert FA.access()["mode"] == "admin" and reads["n"] == 1

    # Saving invalidates the cache immediately
    pol2["limits"]["acq_s_max"] = 45
    assert FA.save_policy(pol2, "cache test", prof)["ok"]
    pol3, errs3 = FA.load_policy(prof)
    assert pol3["limits"]["acq_s_max"] == 45 and not errs3 and reads["n"] == 2

    # External corruption is detected immediately because stat signature changes
    pp.write_text("{broken json", encoding="utf-8")
    pol4, errs4 = FA.load_policy(prof)
    assert pol4 is None and errs4 and "cannot be read" in errs4[0]


def test_fast_accept_judges_against_the_overlap_not_the_whole_frame():
    """Review of 2026.12.05.5 (5 Dec): the shortcut compared phase correlation's mismatch with the whole frame's
    variance. A wrong shift whose overlap falls on a featureless part has a tiny mismatch (noise only) yet passed;
    against the overlap's own variance it does not, and the search runs."""
    rng = np.random.default_rng(3)
    h, w = 200, 200
    A = rng.normal(100.0, 1.0, (h, w))                 # flat (camera noise) ...
    A[:, 80:120] += rng.normal(0.0, 40.0, (h, 40))     # ... except a textured band in the middle
    B = A + rng.normal(0.0, 1.0, (h, w))
    dc = -130                                          # a wrong shift: both overlapping parts are featureless
    m = V._mismatch(A, B, 0, dc)
    assert np.isfinite(m) and m <= 0.02 * float(np.var(A))          # the old test would have taken it
    assert not V._clean_match(A, 0, dc, m)
    assert V._clean_match(A, 0, 0, V._mismatch(A, A + rng.normal(0.0, 0.5, (h, w)), 0, 0))
