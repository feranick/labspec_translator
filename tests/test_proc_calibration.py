"""Procedure tests: calibration, spectral zero, drift, landing, corrections, laser_check, and reanalysis."""
from helpers import *  # noqa: F401,F403


def test_spot_by_raman_on_a_feature_and_drift():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    snap = api.snapshot()
    dust = [f for f in snap["features"] if f["dark"]]
    assert dust and dust[0]["x_um"] == pytest.approx(1219.5, abs=1.0)
    run_inline({"v": {"kind": "spot", "sample": {"name": "Si"}, "setup": SETUP, "spot": {"method": "acquisition"}}})
    (bdir / "sim_spot_offset").write_text("1.1,0.6")          # the beam drifted
    st = run_inline({"r": {"kind": "spot", "sample": {"name": "Si"}, "setup": SETUP,
                           "spot": {"method": "raman", "feature_um": [dust[0]["x_um"], dust[0]["y_um"]]}}})
    r = st["studies"]["r"]
    assert r["reliable"] and r["spot"]["method"] == "raman"
    assert r["spot"]["offset_um"] == [pytest.approx(1.1, abs=0.15), pytest.approx(0.6, abs=0.15)]
    assert r["spot"]["drift_um"] == pytest.approx(1.47, abs=0.2)
    assert any("the beam moved" in w for w in r["warnings"])
    assert Path(r["images"]["spot_scan"]["path"]).exists()

def test_calibration_offset_and_ls6t_correction():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_xshift").write_text("1.5,1.0")         # the scale reads 1.5 cm-1 high
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": SETUP,
                           "calibration": {"adjust": "ls6t"}},
                     "s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
                           "acquire": {"center_cm1": 520},
                           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}})
    cal = st["studies"]["c"]["calibration"]
    assert cal["offset_cm1"] == pytest.approx(1.5, abs=0.25) and cal["stored_correction"]
    assert cal["corrected"] and cal["outcome"].startswith("out of tolerance before correction (+1.5")
    assert st["studies"]["s"]["peaks_by_name"]["Si"]["position_cm1"] == pytest.approx(520.7, abs=0.25)
    assert any("spectral correction applied" in w for w in st["studies"]["s"]["warnings"])

def test_calibration_guided_labspec_adjustment():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_xshift").write_text("2.0,1.0")
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": SETUP,
                           "calibration": {"adjust": "labspec"}}})
    cal = st["studies"]["c"]["calibration"]
    assert [a["pass"] for a in cal["attempts"]] == [False, True] and cal["pass"]
    assert st["studies"]["c"]["reliable"]
    assert list(cal["labspec_parameters"]["changed"]) == ["BF"]          # which parameter the operator changed
    r = api.instrument("calibration")
    assert r["ok"] and r["grating_in_use"] == "1800" and r["gratings"]["600"]["Focal"] == 198.8

def test_calibration_polystyrene_offset_and_scale():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_xshift").write_text("2.0,1.002")
    (bdir / "sim_film").write_text("50,1.59")
    st = run_inline({"p": {"kind": "calibration", "sample": {"name": "PS"}, "setup": dict(SETUP, grating=600),
                           "calibration": {"reference": "polystyrene"},
                           "acquire": {"exposure_s": 2, "accumulations": 2}}})
    cal = st["studies"]["p"]["calibration"]
    assert cal["lines_used"] >= 3 and "scale" in cal["fit"]
    assert cal["correction"]["b"] == pytest.approx(1 / 1.002, abs=0.0015)
    assert not cal["pass"]

def test_correction_kept_per_window_centre():
    """2026-11-24: two Si calibrations a minute apart in two windows gave -0.72 and -2.40 cm-1 and each overwrote the
    other. Corrections are kept per window centre; a study gets the one for its centre, interpolated between two,
    or the nearest with a warning."""
    from labspec_translator import xcal
    xcal.clear()
    xcal.store(637.75, 1200, 0.72, 1.0, "si", [], centre_nm=661.0)
    xcal.store(637.75, 1200, 2.40, 1.0, "si", [], centre_nm=652.0)
    assert xcal.get(637.75, 1200, 661.3)["a"] == 0.72 and xcal.get(637.75, 1200, 652.0)["a"] == 2.40
    mid = xcal.get(637.75, 1200, 656.5)
    assert mid["a"] == pytest.approx(1.56, abs=0.01) and mid["interpolated_between_nm"] == [652.0, 661.0]
    far = xcal.get(637.75, 1200, 670.0)
    assert far["centre_far"] and far["a"] == 0.72
    assert xcal.get(637.75, 1200)["a"] == 2.40            # no centre: the last measured
    xcal.clear()
    S.ensure(config.active_bridge_dir())
    (config.active_bridge_dir() / "sim_xshift").write_text("1.5,1.0")
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": SETUP,
                           "calibration": {"adjust": "ls6t"}},
                     "s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
                           "acquire": {"center_cm1": 900}}})
    assert any("window centred at" in w and "zero differs between windows" in w for w in st["studies"]["s"]["warnings"])
    assert list(xcal.load().values())[0]["by_centre"]

def test_correlated_noise_auto_peaks_stitch_seams_range_corrections_and_headers(tmp_path):
    """2026-11-24 evening: LabSpec's DeNoise (Lite) correlates neighbouring points (lag-1 r ~0.87), and the
    point-to-point noise read ~8 x low, inflating every SNR; auto 'peaks' one point wide or poorly fitted were
    accepted; an extended range got one window's correction; the header's ICS and DeNoise were not reported; a
    bogus spectrometer read-back (-2027 nm) after a grating change; the points engine's estimate was ~2 x high."""
    from scipy.ndimage import gaussian_filter1d
    from labspec_translator import xcal
    rng_ = np.random.default_rng(3)
    n = gaussian_filter1d(rng_.normal(0, 4, 3000), 1.2)
    sm, rho = spectra.noise_smooth(300 + n)
    assert spectra.noise_sigma(300 + n) < 0.5 * np.std(n) and sm > 0.75 * np.std(n) and rho > 0.5
    x = np.linspace(100, 3200, 2000)
    y = 300 + gaussian_filter1d(rng_.normal(0, 4, x.size), 1.2)
    y[800] += 60                                                   # one point: not a Raman line
    a = spectra.analyze(x, y, {}, 10.0, 5.0)
    assert not any(pk.get("ok") and pk["fwhm_cm1"] < 2.5 * (x[1] - x[0]) for pk in a["peaks"]), a["peaks"]
    assert a["noise_sigma"] > 2 * a["noise_sigma_pixel"]
    # seams where the point spacing jumps
    xs = np.concatenate([np.arange(100, 1945, 1.56), np.arange(1945, 3200, 1.12)])
    assert runner.stitch_seams(xs) and abs(runner.stitch_seams(xs)[0] - 1945) < 5
    # an extended range keeps its own correction
    xcal.clear()
    xcal.store(637.75, 1200, 0.02, 1.0, "si", [], centre_nm=659.66, placement="centred")
    xcal.store(637.75, 1200, 1.5, 1.0, "si", [], placement="labspec", range_cm1=[100, 3200])
    assert xcal.get(637.75, 1200, None, "labspec", range_cm1=[100, 3200])["range_match"]
    assert xcal.get(637.75, 1200, 659.66, "centred")["a"] == 0.02
    xcal.clear()
    # LabSpec's header
    f = tmp_path / "s.txt"
    f.write_text("# acq.ICS correction=Off\n# acq.DeNoise=Lite\n500\t1\n")
    ics, dn = runner.header_ics_denoise(f)
    assert ics.startswith("off") and dn == "Lite"
    oc = runner.optics_record({"spectro_before_acq": "-2027.24", "spectro_after_data": "659.66"})
    assert oc["spectro_reading_invalid"] == ["spectro_before_acq"] and "spectro_moved_nm" not in oc
    # the estimate: one spectrometer move, not one per point
    st = {"kind": "map", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1200),
          "acquire": {"center_cm1": 520, "exposure_s": 1, "accumulations": 2, "shutter": "hold"},
          "map": {"x_um": [-4, 4, 2], "y_um": [-4, 4, 2]}}
    e = plan.estimate(st, P.load())["seconds"]
    assert e["total"] - e["setup"] < 25 * 4.5, e

def test_seam_dip_repeat_drift_calibration_open_wait_and_estimate_breakdown():
    """.18 on the instrument: the seam of a 2-window range (1.56 -> 1.12 -> 1.60 cm-1, one step) was missed; the
    637.75 laser was still settling during repeats (11.31, 10.00, 9.99, 9.58, 9.60) and their SEM called a 0.75 cm-1
    difference real; the points estimate's breakdown was inconsistent (5.3 s x 25 > the total)."""
    from labspec_translator import xcal
    x = np.concatenate([np.arange(100, 1945, 1.56), [1945 + 1.12], 1945 + 1.12 + np.arange(1, 800) * 1.60])
    assert runner.stitch_seams(x) and abs(runner.stitch_seams(x)[0] - 1945) < 5
    # .20: robust repeats: an outlier first spectrum after a grating change, and a step (the spectrometer landing
    # elsewhere), not a slope
    r1 = runner.repeat_stats([11.09, 8.96, 9.17, 8.94, 9.51])
    assert r1["outliers"] == [0] and r1["settled"] and abs(r1["centre"] - 9.07) < 0.1
    r2 = runner.repeat_stats([8.93, 9.32, 10.01, 12.33, 11.71])
    assert r2["step"] and not r2["settled"] and r2["step"]["after_repeat"] == 3
    assert runner.repeat_stats([9.5, 9.7, 9.4, 9.6, 9.55])["settled"]
    # a drifting, never-settled set of repeats is no standard error for the window comparison
    assert xcal._se({"repeats": {"n": 5, "sd_cm1": 0.6, "drifting": True, "settled": False}}) is None
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk].update(mode_hops=True)
    assert plan.hold_open_s(prof, 532, "calibration") == plan.CAL_OPEN_DEFAULT_S
    assert plan.hold_open_s(prof, 532, "spectrum") == plan.OPEN_SETTLE_DEFAULT_S
    assert not runner.repeat_stats([12.0, 11.6, 11.2, 10.8, 10.4, 10.0])["settled"]
    st = {"kind": "map", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1200),
          "acquire": {"center_cm1": 520, "exposure_s": 1, "accumulations": 2, "shutter": "hold"},
          "map": {"x_um": [-4, 4, 2], "y_um": [-4, 4, 2]}}
    e = plan.estimate(st, P.load())["seconds"]
    assert e["acquisitions"] <= e["total"] and e["first_acquisition"] >= e["per_acquisition"]
    # an extended-range calibration is kept for its range, and says so
    xcal.clear()
    r = xcal.store(637.75, 1200, 1.5, 1.0, "si", [], placement="labspec", range_cm1=[100, 3200])
    assert "kept for the range 100-3200" in r["pool"]["why"]
    xcal.clear()

def test_expected_uncertainty_warned_above_the_tolerance():
    """2026-11-25 (Nicola): the spectrometer's repositioning spread is reported on corrected spectra and warned when
    it exceeds the Si tolerance; the calibration's own pass tolerance is not widened."""
    from labspec_translator import xcal, store
    xcal.clear()
    xcal.store(532, 1800, 0.1, 1.0, "si", [], centre_nm=547.16, placement="centred",
               setup=xcal.setup_of("x100", 300))                    # the simulator's objective and hole
    store.write("spectro_repeatability.json", {"532@1800": {"moved_sd_cm1": 1.1, "approach_nm": -2.0}})
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520.7, "exposure_s": 1}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert s["checks"]["zero"]["correction_used"]["expected_uncertainty_cm1"] == 1.1
    # over the tolerance whatever the cause: not reliable, the reason giving the value and the tolerance's source
    # (it was a warning until 2026.12.03.2)
    assert not s["reliable"] and any("good to about +-1.10" in u and "profile checks.si_tol_cm1" in u
                                     for u in s["unreliable_because"]), s["unreliable_because"]
    # measured with another approach than the profile's now: not used; the profile's own value wins
    store.write("spectro_repeatability.json", {"532@1800": {"moved_sd_cm1": 1.1, "approach_nm": 0.0}})
    assert "moved_sd_cm1" not in runner.spectro_repeatability(P.load(), 532, 1800)
    prof = P.load()
    P.save(dict(prof, spectrometer=dict(prof.get("spectrometer") or {}, repeatability={"532@1800": {"moved_sd_cm1": 0.3}})))
    sr_ = runner.spectro_repeatability(P.load(), 532, 1800)       # a person's values over the measured (.25.15)
    assert sr_["moved_sd_cm1"] == 0.3 and sr_["source"] == "profile"
    # windows LabSpec places itself have their own entry, never the approach-based one
    store.write("spectro_repeatability.json", {"532@1800": {"moved_sd_cm1": 0.3, "approach_nm": -2.0}})
    assert runner.spectro_repeatability(P.load(), 532, 1800, "labspec") == {}
    store.write("spectro_repeatability.json", {"532@1800@labspec": {"moved_sd_cm1": 0.5}})
    assert runner.spectro_repeatability(P.load(), 532, 1800, "labspec")["moved_sd_cm1"] == 0.5
    P.save(prof)
    store.write("spectro_repeatability.json", {})
    xcal.clear()

def test_native_map_spectrometer_read_back_picks_the_repeatability_entry():
    """2026-11-25 (Nicola): ls6t pre-positions the spectrometer for LabSpec's map with its approach, then reads it
    when the map has started and after it: unmoved, the approach-based repeatability applies; moved by LabSpec,
    the '@labspec' entry does."""
    from labspec_translator import xcal, store
    xcal.clear()
    xcal.store(532, 1800, 0.1, 1.0, "si", [], centre_nm=547.16, placement="centred",
               setup=xcal.setup_of("x100", 300))
    store.write("spectro_repeatability.json", {"532@1800": {"moved_sd_cm1": 0.3, "approach_nm": -2.0},
                                               "532@1800@labspec": {"moved_sd_cm1": 0.6}})
    nat = {"kind": "map", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
           "map": {"x_um": [0, 2, 1], "y_um": [0, 0, 1], "engine": "native"}}
    m = run_inline({"m": nat})["studies"]["m"]
    assert m["native_map"]["spectrometer"]["moved_by_labspec"] is False
    cu = m["checks"]["zero"]["correction_used"]
    assert cu["expected_uncertainty_cm1"] == 0.3 and "centred" in cu["expected_uncertainty_from"], cu
    bdir = config.active_bridge_dir()
    (bdir / "sim_native_moves_spectro").write_text("1")
    m = run_inline({"m": nat})["studies"]["m"]
    (bdir / "sim_native_moves_spectro").unlink()
    cu = m["checks"]["zero"]["correction_used"]
    assert m["native_map"]["spectrometer"]["moved_by_labspec"] and cu["expected_uncertainty_cm1"] == 0.6
    store.write("spectro_repeatability.json", {})
    xcal.clear()

def test_outlier_after_a_jump_forced_first_move_and_no_drift_against_old_entries():
    """2026-11-25 (.25.5): 9.597 among 8.90s was not flagged (the jump inflated the noise estimate); the first move
    after a grating change had no approach (the discarded first spectrum made it); drift_at_centre compared with a
    pre-2026.11.25.1 entry."""
    from labspec_translator import xcal
    r = runner.repeat_stats([8.913, 8.904, 8.903, 9.597, 8.758])
    assert r["outliers"] == [3] and abs(r["centre"] - 8.904) < 0.01
    assert runner.repeat_stats([11.09, 8.96, 9.17, 8.94, 9.51])["outliers"] == [0]
    xcal.clear()
    xcal.store(637.75, 600, -11.35, 1.0, "si", [], centre_nm=681.19, request="night",
               repeats={"n": 5, "sd_cm1": 0.2, "settled": True})
    d = xcal.load()
    for v in list(d["637.75@600"]["by_centre"].values()) + [d["637.75@600"]]:
        v["time"] = "2026-11-24T23:38:43"
    xcal._save(d)
    r2 = xcal.store(637.75, 600, -9.96, 1.0, "si", [], centre_nm=681.19, request="day",
                    repeats={"n": 5, "sd_cm1": 0.2, "median_cm1": 9.96, "settled": True})
    assert "drift_at_centre" not in r2
    xcal.clear()
    text = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    assert 'GetP(cmd, "spectro_force", "0") <> "1"' in text
    nm = text.split("Sub VMapNative")[1].split("End Sub")[0]
    assert nm.index('WaitMotor "Spectro", gNoId, 120, res') < nm.index('res("spectro_before_map")')

def test_unreliable_calibration_stores_nothing_and_fixed_profile_problems_clear(monkeypatch, tmp_path):
    """2026-11-25: two unreliable calibrations (multimode points, laser-line jumps) still stored their corrections;
    and profile_problems still named spectrometer.repeatability after `profile set` had fixed it."""
    import json as _j
    from labspec_translator import xcal
    import labspec_translator.runner as R
    xcal.clear()
    real = R.analyse

    def unreliable_analyse(*a, **k):
        out = real(*a, **k)
        a[8].append("the laser line jumped -1.9 cm-1 (test)")            # unreliable, as on the instrument
        return out
    monkeypatch.setattr(R, "analyse", unreliable_analyse)
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t"}}
    c = run_inline({"c": cal})["studies"]["c"]
    assert "calibration" in c, {k: c.get(k) for k in ("why", "unreliable_because", "ok")}
    assert not c["reliable"] and c["calibration"]["stored_as"].startswith("nothing stored"), c["calibration"]
    assert c["calibration"]["zero_mode"] is None and c["calibration"]["zero_mode_if_stored"] == "absolute"
    assert "NOT stored" in c["calibration"]["outcome"] and xcal.load() == {}
    monkeypatch.setattr(R, "analyse", real)
    c = run_inline({"c": cal})["studies"]["c"]
    assert c["reliable"] and "per window centre" in c["calibration"]["stored_as"] and xcal.load()
    # a problem found at load, fixed by profile set: gone at the next load (it was saved into the file)
    _profile_with_shutter(tmp_path)
    pf = config.profile_path()
    d = _j.loads(pf.read_text(encoding="utf-8"))
    d["spectrometer"]["repeatability"] = "{637.75@600: {...}}"
    pf.write_text(_j.dumps(d), encoding="utf-8")
    assert P.load().get("problems")
    vf = tmp_path / "rep.json"
    vf.write_text(_j.dumps({"637.75@600": {"moved_sd_cm1": 0.25, "still_sd_cm1": 0.26}}))
    assert api.profile_set("spectrometer.repeatability", "@" + str(vf))["ok"]
    assert "problems" not in _j.loads(pf.read_text(encoding="utf-8")) and not P.load().get("problems")

def test_calibration_in_correct_mode_stores_the_zero_as_measured_and_creep_is_not_scatter(monkeypatch):
    """Nicola, 2026-11-25: a correction stored from a calibration run with laser_reference correct/correct_each was
    relative to that study's laser-line shifts, so a 'report' spectrum got the wrong zero; and ext600's repeats
    9.26, 8.75, 7.85, 7.51, 8.17 (a creep) gave SD 0.70 as the repositioning spread."""
    from labspec_translator import xcal
    import labspec_translator.runner as R
    xcal.clear()
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_landing").write_text("2.0")              # every spectrum lands 2 cm-1 high
    sim._landing_n = 0
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 1, "laser_reference": "correct_each"},
           "calibration": {"adjust": "ls6t"}, "video": {"before": False}}
    c = run_inline({"c": cal})["studies"]["c"]["calibration"]
    st = c["stored_correction"]
    assert st["zero_mode"] == "absolute" or st["zero_mode"] == "anchored"
    # report spectrum, same landing: the stored zero brings Si to 520.7 whatever the calibration study's mode
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 250, "exposure_s": 1, "laser_reference": "report"},
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert abs(s["peaks_by_name"]["Si"]["position_cm1"] - 520.7) < 0.3, s["peaks_by_name"]["Si"]
    (bdir / "sim_landing").unlink()
    (bdir / "sim_laser_line").unlink()
    # a creep: the successive-difference spread, not the SD, goes to the repeatability store
    xcal.clear()
    monkeypatch.setattr(R, "_repeat_offsets", lambda reps, lines: [9.26, 8.75, 7.85, 7.51, 8.17][:len(reps)])
    monkeypatch.setattr(R, "_anchor_repeats", lambda *a, **k: None)
    cal5 = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
            "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "calibration": {"adjust": "ls6t", "repeats": 5}}
    c = run_inline({"c": cal5})["studies"]["c"]["calibration"]
    rp = c["repeats"]
    assert rp["sd_successive_cm1"] < rp["sd_cm1"]
    if rp["settled"]:
        assert c["repeatability"]["moved_sd_cm1"] == pytest.approx(rp["sd_successive_cm1"], abs=0.002)

def test_series_zero_creep_reported_learned_and_widens_the_expected_uncertainty(monkeypatch):
    """Nicola, 2026-11-25 (637.75 @ 1200): after a calibration Si 520.91, then a series 521.07 ... 521.48 with the
    laser line steady (-4.06 ... -3.92): a slow zero creep (~0.1 cm-1/min), not a landing."""
    import labspec_translator.runner as R
    from labspec_translator import store, xcal
    store.write("spectro_repeatability.json", {})
    pts = [{"point": i, "t": 60.0 * i, "peaks": [{"name": "Si", "ok": True, "position_cm1": 521.0 + 0.1 * i}],
            "laser_line": {"ok": True, "position_cm1": -4.0 + 0.005 * (i % 2)}} for i in range(6)]
    z = R.zero_creep(pts, {}, 637.75, 1200, "centred")
    assert z["significant"] and z["laser_line_steady"] and z["cm1_per_min"] == pytest.approx(0.1, abs=0.01)
    # one series is not enough (.25.18: a rate must recur in 2 of the last 3 series)
    assert R.spectro_repeatability(P.load(), 637.75, 1200).get("zero_creep_cm1_per_min") is None
    R.zero_creep(pts, {}, 637.75, 1200, "centred")
    assert R.spectro_repeatability(P.load(), 637.75, 1200)["zero_creep_cm1_per_min"] == pytest.approx(0.1, abs=0.01)
    flat = [dict(p, peaks=[{"name": "Si", "ok": True, "position_cm1": 521.0 + (0.02 if p["point"] % 2 else 0)}])
            for p in pts]
    assert not R.zero_creep(flat, {}, 637.75, 1200, "centred")["significant"]
    R.zero_creep(flat, {}, 637.75, 1200, "centred")          # two quiet series after it: no longer applied
    assert R.spectro_repeatability(P.load(), 637.75, 1200).get("zero_creep_cm1_per_min") is None
    # the line narrowing as it moves (Nicola, 2026-11-27, 532 at x100: Si +0.48 in 4.8 min, 7.96 -> 6.57 cm-1 wide,
    # the laser line steady): the sample (heating, focus), never learned as the spectrometer's creep
    store.write("spectro_repeatability.json", {})
    hot = [dict(p, peaks=[{"name": "Si", "ok": True, "position_cm1": 521.0 + 0.1 * p["point"],
                           "fwhm_cm1": 7.96 - 0.28 * p["point"]}]) for p in pts]
    for _ in range(2):
        z = R.zero_creep(hot, {}, 637.75, 1200, "centred")
    assert z["significant"] and z["width_changed"] and "not the spectrometer" in z["not_the_spectrometer"], z
    assert R.spectro_repeatability(P.load(), 637.75, 1200).get("zero_creep_cm1_per_min") is None
    # the expected uncertainty grows with the correction's age in minutes (532 @ 1800 in the simulator)
    xcal.clear()
    store.write("spectro_repeatability.json", {"532@1800": {"moved_sd_cm1": 0.2, "zero_creep_cm1_per_min": 0.1,
                                                            "zero_creep_v": R.CREEP_VERSION}})
    S.ensure(config.active_bridge_dir())
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    run_inline({"c": cal})
    d = xcal.load()
    for k_, v_ in d.items():                      # the correction 30 min old
        for e_ in (v_.get("by_centre") or {}).values():
            e_["time"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 1800))
        if v_.get("time"):
            v_["time"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 1800))
    xcal._save(d)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1}}
    s = run_inline({"s": sp})["studies"]["s"]
    cu = s["checks"]["zero"]["correction_used"]
    assert cu["age_min"] == pytest.approx(30, abs=2) and cu["expected_uncertainty_cm1"] >= 1.99, cu
    assert "creep" in cu["expected_uncertainty_from"]
    store.write("spectro_repeatability.json", {})

def test_window_distance_widens_the_uncertainty_and_a_big_jump_waits_for_confirmation():
    """Nicola, 2026-11-25: Si +0.66 off at a window ~0.9 nm from the 1200 calibration's, against +-0.25 expected;
    and at 2400 the zero moved -2.53 -> +6.30 cm-1 and was stored with a warning only."""
    from labspec_translator import xcal, store
    import labspec_translator.runner as R
    xcal.clear()
    store.write("xcal_pending.json", {})
    store.write("spectro_repeatability.json", {})
    S.ensure(config.active_bridge_dir())
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    c = run_inline({"c": cal})["studies"]["c"]
    assert c["reliable"] and c["calibration"].get("stored_correction")
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 500.0, "exposure_s": 1}}
    # no rate known (none learned, none in the profile): the distance is reported, no term (.21's 0.75 was a guess)
    s = run_inline({"s": sp})["studies"]["s"]
    cu = s["checks"]["zero"]["correction_used"]
    assert cu.get("window_distance_nm", 0) > 0.3 and "another window" not in str(cu.get("expected_uncertainty_from"))
    # learned from two calibrations at centres >= 1 nm apart within 2 h
    cal2 = dict(cal, acquire=dict(cal["acquire"], center_cm1=900.0))
    c2 = run_inline({"c": cal2})["studies"]["c"]
    wr = c2["calibration"].get("window_rate")
    assert wr and wr["learned_cm1_per_nm"] >= 0, c2["calibration"].get("stored_as")
    rec_ = store.read("spectro_repeatability.json")
    rec_["532@1800"]["window_zero_cm1_per_nm"] = 0.5                    # as if learned: 0.5 cm-1 per nm
    store.write("spectro_repeatability.json", rec_)
    s = run_inline({"s": sp})["studies"]["s"]
    cu = s["checks"]["zero"]["correction_used"]
    assert "another window centre" in cu["expected_uncertainty_from"], cu
    assert any("calibrate_si with center_cm1=" in w for w in s["warnings"])
    xcal.clear()
    store.write("spectro_repeatability.json", {})
    run_inline({"c": cal})
    # the zero jumps by 5 cm-1: not stored until a second calibration agrees
    (config.active_bridge_dir() / "sim_xshift").write_text("5.0,1.0")
    c = run_inline({"c": cal})["studies"]["c"]
    assert not c["reliable"] and c["calibration"].get("needs_confirmation"), c["calibration"].get("stored_as")
    assert c["calibration"]["stored_as"].startswith("nothing stored yet")
    c = run_inline({"c": cal})["studies"]["c"]
    (config.active_bridge_dir() / "sim_xshift").unlink()
    assert c["reliable"] and c["calibration"].get("jump_confirmed"), c["calibration"].get("stored_as")
    assert R.JUMP_CONFIRM_MIN_CM1 == 2.0
    # the same jump after a day: ordinary drift (2 + 24 h / 6 = 6 cm-1 allowed), stored at once
    xcal.clear()
    store.write("xcal_pending.json", {})
    run_inline({"c": cal})
    d = xcal.load()
    for v_ in d.values():
        for e_ in (v_.get("by_centre") or {}).values():
            e_["time"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 24 * 3600))
    xcal._save(d)
    (config.active_bridge_dir() / "sim_xshift").write_text("5.0,1.0")
    c = run_inline({"c": cal})["studies"]["c"]
    (config.active_bridge_dir() / "sim_xshift").unlink()
    assert c["reliable"] and not c["calibration"].get("needs_confirmation"), c["calibration"].get("stored_as")
    # the flat tools: one accumulation gets the spike removal's extra one; the calibration's window
    out = api.calibrate_si(laser_nm=532, grating=1800, repeats=2, objective="x100", center_cm1=500, inline=True,
                           wait_total_s=60)
    assert out["study"]["acquire"]["center_cm1"] == 500.0
    m = api.measure_spectrum(laser_nm=532, grating=1800, accumulations=1, objective="x100", inline=True,
                             wait_total_s=60)
    assert m["study"]["acquire"]["spike"] == "double_auto"
    xcal.clear()
    store.write("xcal_pending.json", {})

def test_zero_drift_between_calibrations_is_learned_and_counted(tmp_path):
    """Nicola, 2026-11-25 (T9.14): 1.9 h after the calibration Si read +0.93 / +0.45 off with +-0.25 reported; a
    series right after calibrating does not see an hours-scale drift: successive calibrations at one window do.
    2026-11-26 (T9.20 3b): learned only from good pairs (>= 3 repeats each, the shutter held, the laser line steady),
    time-weighted, and applied once 2 pairs exist; one sign (+ = reads higher); a learned value can be cleared."""
    from labspec_translator import xcal, store
    import labspec_translator.runner as R
    _profile_with_shutter(tmp_path)
    xcal.clear()
    store.write("xcal_pending.json", {})
    store.write("spectro_repeatability.json", {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 0.5, "shutter": "hold"},
           "calibration": {"adjust": "ls6t", "repeats": 3}, "video": {"before": False}}

    def age_all(hours):
        d = xcal.load()
        for v_ in d.values():
            for e_ in (v_.get("by_centre") or {}).values():
                e_["time"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - hours * 3600))
        xcal._save(d)
    run_inline({"c": cal})
    # a single-fit calibration without the hold: reported, not learned
    age_all(2.0)
    single = dict(cal, acquire=dict(cal["acquire"], shutter="auto"), calibration={"adjust": "ls6t"})
    c = run_inline({"c": single})["studies"]["c"]
    zd = c["calibration"]["zero_drift_since_last"]
    assert zd["not_learned_because"] and "learned_zero_drift_cm1_per_h" not in zd and zd["learned"] is False, zd
    run_inline({"c": cal})
    for k_, shift_ in enumerate(("1.0,1.0", "2.0,1.0")):            # the zero moving 1 cm-1 every 2 h
        age_all(2.0)
        (bdir / "sim_xshift").write_text(shift_)
        c = run_inline({"c": cal})["studies"]["c"]
        zd = c["calibration"]["zero_drift_since_last"]
        assert "not_learned_because" not in zd, zd
        assert zd["cm1"] == pytest.approx(1.0, abs=0.25), zd                     # + = reads higher
        dac = (c["calibration"].get("stored_correction") or {}).get("drift_at_centre")
        assert dac and dac["cm1"] == pytest.approx(zd["cm1"], abs=0.05), dac     # the same sign and size
        assert zd["pair_cm1_per_h"] == pytest.approx(zd["cm1"] / zd["hours"], abs=0.01)   # signed, this pair
        if k_ == 0:
            assert zd.get("learned_zero_drift_cm1_per_h") is None and zd["applied"] is False   # one pair
    (bdir / "sim_xshift").unlink()
    assert zd["learned_zero_drift_cm1_per_h"] == pytest.approx(0.5, abs=0.15), zd
    assert R.spectro_repeatability(P.load(), 532, 1800)["zero_drift_cm1_per_h"] == pytest.approx(0.5, abs=0.15)
    age_all(2.0)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1}}
    cu = run_inline({"s": sp})["studies"]["s"]["checks"]["zero"]["correction_used"]
    assert cu["expected_uncertainty_cm1"] >= 0.8 and "between calibrations" in cu["expected_uncertainty_from"], cu
    # a person clears it
    r = api.references_clear("learned", "532@1800", "zero_drift")
    assert "zero_drift_cm1_per_h" in r["cleared"]
    assert R.spectro_repeatability(P.load(), 532, 1800).get("zero_drift_cm1_per_h") is None
    # a value learned before .26.6 (no version) is not used
    store.write("spectro_repeatability.json", {"532@1800": {"zero_drift_cm1_per_h": 1.06}})
    assert R.spectro_repeatability(P.load(), 532, 1800).get("zero_drift_cm1_per_h") is None
    xcal.clear()
    store.write("spectro_repeatability.json", {})

def test_calibration_repeats_land_like_spectra(monkeypatch):
    """Nicola, 2026-11-25 22:18: since .18 the 1200 repeats jogged by the approach itself (-2) and skipped the
    approach move; spectra land via the approach: fresh spectra read +0.45 to +0.93 high. The repeats now jog to
    the other side (|approach| + 1), then approach, then the centre."""
    import labspec_translator.runner as R
    sent = []
    real = R.Ctx.call

    def spy(self, verb, timeout_s=60.0, **params):
        if verb == "acquire":
            sent.append(dict(params))
        return real(self, verb, timeout_s=timeout_s, **params)
    monkeypatch.setattr(R.Ctx, "call", spy)
    S.ensure(config.active_bridge_dir())
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "calibration": {"adjust": "ls6t", "repeats": 3},
           "video": {"before": False}}
    run_inline({"c": cal})
    reps = [p for p in sent if p.get("spectro_jog_nm") is not None]
    assert reps and all(p["spectro_jog_nm"] == 3.0 and p["spectro_approach_nm"] == -2.0 for p in reps), reps[:2]
    # estimate accounts for calibration repeat spectrometer moves; bridge skips redundant jog when already far from f
    est = plan.estimate(cal, P.load())["seconds"]
    assert est.get("calibration_moves", 0) > 0, est
    vbs = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    assert 'res("spectro_jog_skipped") = 1' in vbs
    assert vbs.index("cur = MotorValue(spm)") < vbs.index('GetP(cmd, "spectro_jog_nm", "0")')

def test_summary_carries_the_expected_uncertainty():
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    store.write("spectro_repeatability.json", {"532@1800": {"moved_sd_cm1": 0.3, "approach_nm": -2.0}})
    S.ensure(config.active_bridge_dir())
    # at hole 100: the simple tools' default at x100 (a correction holds for its own hole, .27.8)
    run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, hole_um=100),
                      "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
                      "video": {"before": False}}})
    m = api.measure_spectrum(laser_nm=532, grating=1800, objective="x100", filter="10%", peak_cm1=520.7,
                             inline=True, wait_total_s=60)
    st = m["studies"]["spectrum"]
    assert st.get("expected_uncertainty_cm1") is not None and "position_cm1" in st["peaks"]["peak"], st
    xcal.clear()
    store.write("spectro_repeatability.json", {})

def test_multimode_detected_from_the_reference_line_width_and_uncertainty_parts_named():
    """T9.22 C (2026-11-26, 600, shutter held, nothing moved): Si 7.56 -> 11.39 cm-1 wide and Gaussian, 2.5 high, not
    flagged; the unfollowed move had been filed as first_landing; the first landing kept after a followed step."""
    from labspec_translator import xcal, store
    import labspec_translator.runner as R
    xcal.clear()
    store.write("xcal_pending.json", {})
    store.write("spectro_repeatability.json", {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    run_inline({"c": cal})
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1},
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7}]}}
    s0 = run_inline({"s": sp})["studies"]["s"]
    assert s0["checks"]["linewidth"]["vs_calibration"] == pytest.approx(1.0, abs=0.15)
    (bdir / "sim_multimode").write_text("1")
    s1 = run_inline({"s": sp})["studies"]["s"]
    (bdir / "sim_multimode").unlink()
    assert not s1["reliable"] and any("multimode" in u for u in s1["unreliable_because"]), s1["unreliable_because"]
    # the parts: an unfollowed move is its own part, the landing counted once
    parts = {"repositioning": 0.3, "first_landing": 1.95, "unfollowed_move": 2.56}
    assert R._u_total(parts) == pytest.approx((0.3 ** 2 + 2.56 ** 2) ** 0.5, abs=0.002)
    cu = {"expected_uncertainty_parts": {"repositioning": 0.3}, "expected_uncertainty_from": "measured"}
    R._unfollowed_term(cu, 3.59, 2.56)
    assert cu["expected_uncertainty_parts"]["unfollowed_move"] == 2.56 and "not followed" in cu["expected_uncertainty_from"]
    # consistent minimum move floor (UNFOLLOWED_MIN_CM1 = 0.3): both +0.53/+0.46 and +0.45/+0.39 count; noise does not
    for dr_, dpk_, want_ in ((0.53, 0.46, 0.46), (0.45, 0.39, 0.39), (0.20, 0.15, None)):
        cu_ = {"expected_uncertainty_parts": {"repositioning": 0.33}, "expected_uncertainty_from": "measured"}
        R._unfollowed_term(cu_, dr_, dpk_)
        assert cu_["expected_uncertainty_parts"].get("unfollowed_move") == want_
    xcal.clear()

def test_laser_check_and_calibration_precheck():
    """Nicola, 2026-11-27: a quick laser health check (verdict healthy / mode_change / multimode / low_signal, logged),
    and calibrate_si refusing to measure its repeats when the laser is not healthy."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    log_ = config.home() / "laser_log.jsonl"
    log_.unlink(missing_ok=True)
    c = api.calibrate_si(laser_nm=532, grating=1200, repeats=3, objective="x100", filter="10%", inline=True,
                         wait_total_s=90)
    assert c["studies"]["calibration"]["reliable"], c["studies"]["calibration"]
    h = api.laser_check(laser_nm=532, grating=1200, objective="x100", filter="10%", inline=True, wait_total_s=90)
    assert h["verdict"] == "healthy", h.get("laser_health")
    assert log_.exists() and "healthy" in log_.read_text()
    lh = h["laser_health"]
    st_ = h["studies"]["check"]
    # one SNR, raw positions (no correction), the verdict and the study agree, the baseline for later counts
    assert lh["si_snr"] == pytest.approx(st_["peaks"]["Si"]["snr"], rel=0.01), (lh, st_["peaks"])
    assert st_["reliable"], st_
    full = runner.read_json(Path(h["request"]) / "check" / "check.json", {})
    assert "correction_used" not in (full["checks"].get("zero") or {})
    assert "steady_for_drift_pairs" in lh and lh["steady_for_drift_pairs_why"]
    # 2026.12.03.7: the check measures at the calibration's window, where no healthy check had set a counts baseline
    # yet (the calibration's own precheck had none to compare with): seeded as with no_baseline
    if lh.get("no_baseline") or not lh["compared_with"]["last_healthy"]:
        assert lh["counts_baseline"] is False
        seeded = api.references_baseline_set(532, lh["time"])
        assert seeded["ok"] and seeded["counts_baseline_set"], seeded
    else:
        assert lh["counts_baseline"] is True
    (config.home() / "last_grating_set.json").unlink(missing_ok=True)
    (bdir / "sim_multimode").write_text("1")
    h = api.laser_check(laser_nm=532, grating=1200, objective="x100", filter="10%", inline=True, wait_total_s=90)
    assert h["verdict"] == "multimode" and ("do not calibrate" in h["next"] or "before calibrating" in h["next"]), h.get("laser_health")
    c = api.calibrate_si(laser_nm=532, grating=1200, repeats=3, objective="x100", filter="10%", inline=True,
                         wait_total_s=90)
    st = c["studies"]["calibration"]
    (bdir / "sim_multimode").unlink()
    (bdir / "sim_laser_line").unlink()
    assert st["reliable"] is False and any("calibration not run" in u for u in st["unreliable_because"]), st
    xcal.clear()

def test_calibration_in_multimode_says_laser_not_alignment():
    """01:01 (.27.2): a calibration with Si 1.7-1.95 x wide said "alignment, focus or slit?" and "use a stronger
    filter"; no checks.linewidth in calibrations."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    run_inline({"c": cal})
    (bdir / "sim_multimode").write_text("1")
    c = run_inline({"c": cal})["studies"]["c"]
    (bdir / "sim_multimode").unlink()
    assert (c["checks"].get("linewidth") or {}).get("multimode"), c["checks"].get("linewidth")
    assert any("multimode" in u and "power-cycle" in u for u in c["unreliable_because"]), c["unreliable_because"]
    assert not any("alignment, focus or slit" in w for w in c["warnings"])
    assert c["calibration"]["stored_as"].startswith("nothing stored")
    xcal.clear()

def test_spectrum_with_another_hole_than_its_calibration_is_warned():
    from labspec_translator import xcal
    xcal.clear()
    S.ensure(config.active_bridge_dir())
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    c = run_inline({"c": cal})["studies"]["c"]
    assert c["calibration"]["stored_correction"].get("hole_um") is not None, c["calibration"]["stored_correction"]
    d = xcal.load()
    for v_ in d.values():
        for e_ in (v_.get("by_centre") or {}).values():
            e_["hole_um"] = 12345.0
        if "hole_um" in v_:
            v_["hole_um"] = 12345.0
    xcal._save(d)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert s["checks"]["zero"].get("setup_differs"), s["checks"]["zero"]
    assert any("differs from its calibration" in w for w in s["warnings"])
    xcal.clear()

def test_corrections_per_objective_and_hole_and_the_simple_tools_hole():
    """Nicola, 2026-11-27: Si 0.53 cm-1 apart between holes 100 and 300 at 532 (1.15 at 638): a correction holds for
    its laser, grating, objective and hole only; calibrate_si and measure_spectrum use the same hole (100 at x100)."""
    from labspec_translator import xcal
    xcal.clear()
    S.ensure(config.active_bridge_dir())
    c = api.calibrate_si(laser_nm=532, grating=1800, repeats=1, filter="10%", objective="x100", inline=True,
                         wait_total_s=60)
    assert c["study"]["setup"]["hole_um"] == 100
    ks = list(xcal.load())
    assert ks == ["532@1800@x100@h100"], ks
    m = api.measure_spectrum(laser_nm=532, grating=1800, objective="x100", filter="10%", peak_cm1=520.7,
                             inline=True, wait_total_s=60)
    assert m["study"]["setup"]["hole_um"] == 100
    full = runner.read_json(Path(m["request"]) / "spectrum" / "spectrum.json", {})
    assert full["checks"]["zero"].get("correction_used"), full["checks"]["zero"]
    assert full["checks"]["zero"]["key"] == full["checks"]["zero"]["correction_used"]["key"] == "532@1800@x100@h100"
    # another hole: no correction applied, said
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, hole_um=300),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert not (s["checks"].get("zero") or {}).get("correction_used"), s["checks"].get("zero")
    assert s["checks"]["zero_setup"]["corrections_for"] == ["x100, hole 100 um"]
    assert any("not corrected" in w for w in s["warnings"])
    assert not any("carry it" in w for w in s["warnings"]), s["warnings"]    # never another set-up's offset
    # asked otherwise: that hole
    assert api.default_hole(P.load(), "x100_VIS", 500) == 500 and api.default_hole(P.load(), "x10", None) is None
    # a legacy correction (no set-up recorded) is not applied to a known set-up
    xcal.clear()
    xcal.store(532, 1800, 0.1, 1.0, "si", [], centre_nm=547.16, placement="centred")
    assert xcal.get(532, 1800, 547.16, "centred", setup=xcal.setup_of("x100", 300)) is None
    assert xcal.get(532, 1800, 547.16, "centred") is not None             # a person's view: the latest of any
    assert "legacy, not applied" in xcal.describe("532@1800")
    assert api.references_clear("correction", "legacy")["cleared"] == 1 and xcal.load() == {}
    # stored with its set-up under laser@grating (.27.7): moved under its full key
    xcal.clear()
    xcal._save({"532@1800": {"a": 0.1, "b": 1.0, "time": "2026-11-27T15:00:00", "objective": "x100", "hole_um": 300.0}})
    assert "532@1800@x100@h300" in xcal.load()
    fmt = api.study_format()
    pr = fmt.get("profile") or {}
    assert "safety" in pr and "laser_go_ahead" in pr and "motors" in pr and pr["default_hole_um"]["x100"] == 100, \
        list(pr)
    xcal.clear()
    api.bridge_call("move", {"motor": "Hole", "mode": "value", "value": 300})

def test_axial_profile_shape_and_calibration_zero_uncertain_from_si():
    """Nicola, 2026-11-27 (hole 100): the focus profile 951 -> 338 between +1.0 and +1.5 um, then 334 at +2.5; the
    calibration refused for 'zero uncertain' (the laser line 1.3 x the narrowest) with Si agreeing to SD 0.11."""
    import labspec_translator.runner as R
    zs = [-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    v = [200, 380, 600, 820, 951, 930, 800, 338, 220, 334, 250]
    sh = R.axial_shape(zs, v, 0.1)
    assert sh["second_maximum"]["z_um"] == pytest.approx(2.4, abs=0.01), sh
    lop = R.axial_shape([-2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2, 2.5], [50, 100, 300, 1000, 950, 900, 800, 650, 450, 300],
                        -0.4)
    assert lop["lopsided"], lop
    assert R.axial_shape([-2, -1, 0, 1, 2], [100, 500, 1000, 500, 100], 0.0) is None or \
        not R.axial_shape([-2, -1, 0, 1, 2], [100, 500, 1000, 500, 100], 0.0).get("second_maximum")

def test_laser_check_compares_with_its_own_window():
    """Nicola, 2026-11-27: a check at 260 cm-1 compared its laser line with a calibration at 520.7 (-2.51 against a
    0.835 threshold): the reference is the first healthy check at its own window, per objective and hole."""
    import labspec_translator.runner as R
    R.store.write(R.CHECK_REF, {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    a = api.laser_check(laser_nm=532, grating=1800, filter="10%", objective="x100", inline=True, wait_total_s=60)
    h1 = a["laser_health"]
    if h1.get("no_baseline"):
        # 2026.11.28.15: a no_baseline check must not auto-seed; seed explicitly from the verified check
        assert h1["window_reference_set"] is False and h1["counts_baseline"] is False, json.dumps(h1)
        seeded = api.references_baseline_set(532, h1["time"])
        assert seeded["ok"] and seeded["window_reference_set"], seeded
    else:
        assert h1["window_reference_set"] is True and h1["si_width_reference_set"] in (True, False), json.dumps(h1)
    b = api.laser_check(laser_nm=532, grating=1800, filter="10%", objective="x100", inline=True, wait_total_s=60)
    h2 = b["laser_health"]
    assert "first healthy check at this window" in h2["laser_line_reference_from"], h2
    assert abs(h2["laser_line_move_cm1"]) < 0.5 and "si_move_cm1" in h2 and h2["window_reference_set"] is False
    assert h2["si_width_reference_set"] is False
    R.store.write(R.CHECK_REF, {})
    (bdir / "sim_laser_line").unlink()

def test_calibration_refused_in_another_laser_mode_than_its_window_reference():
    """Nicola, 2026-11-27: 638 at -13.9, -8.6 from its healthy check at the same window: a correction stored then
    holds in that mode only. Refused unless calibration.accept_mode_change."""
    import labspec_translator.runner as R
    from labspec_translator import xcal
    xcal.clear()
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    R.store.write(R.CHECK_REF, {R._check_ref_key(532, 1800, "x100", 100, 250):
                                {"laser_line_cm1": 8.6, "si_cm1": 520.7, "time": "2026-11-27T01:38:00"}})
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, hole_um=100),
           "acquire": {"center_cm1": 250, "exposure_s": 0.5}, "calibration": {"adjust": "ls6t", "repeats": 3},
           "video": {"before": False}}
    try:
        c = run_inline({"c": cal})["studies"]["c"]
        assert any("another mode" in u for u in c["unreliable_because"]) and xcal.load() == {}, c["unreliable_because"]
        cal["calibration"]["accept_mode_change"] = True
        c2 = run_inline({"c": cal})["studies"]["c"]
        assert any("accept_mode_change" in w for w in c2["warnings"]), c2["warnings"]
    finally:
        (bdir / "sim_laser_line").unlink(missing_ok=True)
        R.store.write(R.CHECK_REF, {})
        xcal.clear()

def test_extended_range_excluding_zero_uses_stored_correction_silently():
    """Smoke test 2026.11.28.8 (s9): an extended range (100-3200 cm-1) excluding ~0 cm-1 must not be marked
    unreliable for missing laser line when acquire.laser_reference is unset; expected_uncertainty_from must not start
    with 'None'; and the stitched-range warning must cite the applied correction key, not 2026-11-24 / 637.75."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("spectro_repeatability.json", {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    setup = dict(SETUP, grating=1200, hole_um=100)
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup,
           "acquire": {"center_cm1": 250, "exposure_s": 0.5},
           "calibration": {"adjust": "ls6t", "repeats": 3}}
    try:
        c = run_inline({"c": cal})["studies"]["c"]
        assert c["reliable"] and c["calibration"].get("stored_correction", {}).get("laser_line_cm1") is not None
        ext = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup,
               "acquire": {"range_cm1": [100, 3200], "exposure_s": 0.5}}
        s = run_inline({"s": ext})["studies"]["s"]
        assert not s["reliable"]
        assert any("stitched by LabSpec" in u for u in s.get("unreliable_because", [])), s.get("unreliable_because")
        assert not any("no laser line found" in u for u in s.get("unreliable_because", [])), s.get("unreliable_because")
        assert s["checks"]["zero_correction"]["laser_reference"] == "report"
        cu = s["checks"]["zero"]["correction_used"]
        assert "before_labspec_restart" in cu and cu["before_labspec_restart"] in (False, None), cu
        assert cu.get("focus_sensitive") is True, cu
        assert "positions depend on focus" in str(cu.get("expected_uncertainty_from")), cu
        assert "single-window correction" in str(cu.get("expected_uncertainty_from")), cu
        assert not str(cu["expected_uncertainty_from"]).startswith("None"), cu
        stitched = [w for w in s["warnings"] if "stitched by LabSpec" in w]
        assert stitched and "532@1200@x100@h100" in stitched[0] and "measured in one window" in stitched[0], stitched
        assert not any("2026-11-24" in w or "637.75" in w for w in s["warnings"]), s["warnings"]
    finally:
        (bdir / "sim_laser_line").unlink(missing_ok=True)
        store.write("spectro_repeatability.json", {})
        xcal.clear()

def test_correction_before_labspec_restart_is_flagged():
    """Smoke test 2026.11.28.8: a spectral correction measured before LabSpec restarted is flagged in
    checks.zero.correction_used.before_labspec_restart and warned."""
    import labspec_translator.runner as R
    from labspec_translator import xcal
    xcal.clear()
    S.ensure(config.active_bridge_dir())
    setup = dict(SETUP, grating=1200, hole_um=100)
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup,
           "acquire": {"center_cm1": 520.7, "exposure_s": 0.5},
           "calibration": {"adjust": "ls6t"}}
    try:
        run_inline({"c": cal})
        R.store.write(R.LABSPEC_SESSION, {"started": "2099-01-01 00:00:00"})
        s = run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup,
                              "acquire": {"center_cm1": 520.7, "exposure_s": 0.5}}})["studies"]["s"]
        cu = s["checks"]["zero"]["correction_used"]
        assert cu.get("before_labspec_restart") is True, cu
        assert cu.get("labspec_started") == "2099-01-01 00:00:00", cu
        assert any("before LabSpec restarted" in w for w in s["warnings"]), s["warnings"]
        R.store.write(R.LABSPEC_SESSION, {"started": "2000-01-01 00:00:00"})
        s2 = run_inline({"s2": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup,
                                "acquire": {"center_cm1": 520.7, "exposure_s": 0.5}}})["studies"]["s2"]
        cu2 = s2["checks"]["zero"]["correction_used"]
        assert cu2.get("before_labspec_restart") is False, cu2
        assert "labspec_started" not in cu2, cu2
        R.store.write(R.LABSPEC_SESSION, {})
        s3 = run_inline({"s3": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup,
                                "acquire": {"center_cm1": 520.7, "exposure_s": 0.5}}})["studies"]["s3"]
        cu3 = s3["checks"]["zero"]["correction_used"]
        assert "before_labspec_restart" in cu3 and cu3["before_labspec_restart"] is None, cu3
    finally:
        R.store.write(R.LABSPEC_SESSION, {})
        xcal.clear()

def test_readback_got_resolution_key_and_calibration_zero_key():
    """Smoke test 2026.11.28.12: value-mode moves return numeric readbacks (100, 1200, 785.04), resolution keys tag
    slit as @s<slit>, and calibration studies populate checks.zero.key."""
    import labspec_translator.runner_core as RC
    from labspec_translator import xcal
    assert RC._readback_got({"mode": "value"}, {"value": "100", "label": "100 µm"}) == 100
    assert RC._readback_got({"mode": "value"}, {"value": "1200", "label": "1200 (750nm)"}) == 1200
    assert RC._readback_got({"mode": "value"}, {"value": "785.04", "label": "785.04"}) == 785.04
    assert RC._readback_got({"mode": "label"}, {"value": "1", "label": "x100_VIS"}) == "x100_VIS"
    xcal.clear()
    S.ensure(config.active_bridge_dir())
    setup = dict(SETUP, grating=1200, hole_um=100)
    c = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup,
                          "acquire": {"center_cm1": 520.7, "exposure_s": 0.5},
                          "calibration": {"adjust": "ls6t"}}})["studies"]["c"]
    assert c["checks"]["zero"]["key"] == "532@1200@x100@h100", c["checks"].get("zero")
    rk = (c["calibration"].get("resolution") or {}).get("key", "")
    assert rk.startswith("532@1200") and "@h100" in rk and "@100@" not in rk, rk
    xcal.clear()

def test_focus_drift_suspect_and_calibration_refocus():
    """2026.11.28.12: laser_health flags focus_drift_suspect when counts drop and width grows together, and
    calibration.refocus runs a focus scan before the calibration repeats."""
    from labspec_translator import format as F, analysis as A, profile as P, xcal, store
    prof = P.load()
    cal_study = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1200, hole_um=100),
                 "acquire": {"center_cm1": 520.7, "exposure_s": 0.5},
                 "calibration": {"adjust": "ls6t", "repeats": 3, "refocus": True}}
    v = F.validate({"c": cal_study})
    assert v["c"]["ok"], v
    bad = dict(cal_study, calibration={"adjust": "ls6t", "refocus": "yes"})
    assert not F.validate({"c": bad})["c"]["ok"]
    S.ensure(config.active_bridge_dir())
    xcal.clear()
    try:
        c = run_inline({"c": cal_study})["studies"]["c"]
        assert c.get("focus_scans") and len(c["focus_scans"]) == 1, c
        assert c["calibration"]["repeats"]["n_total"] == 3
        rf = c["calibration"].get("refocus_result")
        assert rf and rf["range_um"] == 6.0 and rf["half_range_um"] == 3.0 and rf["step_um"] == 1.0, rf
        assert "z_best_um" in rf and "counts_before" in rf and "counts_after" in rf, rf
    finally:
        xcal.clear()
    # focus_drift_suspect when counts_ratio < 0.7 and width_ratio > 1.2; mode_change (>3 cm-1) ranks above focus drift
    import numpy as np
    tmp = config.home() / "tmp_focus_drift.txt"
    x = np.linspace(-30, 600, 1200)
    y = 100.0 + 300.0 * np.exp(-0.5 * ((x - 520.7) / 4.5) ** 2) + 5000.0 * np.exp(-0.5 * ((x - 0.5) / 1.0) ** 2)
    tmp.write_text("# x_unit=1/cm\n" + "\n".join(f"{xi:.4f}\t{yi:.4f}" for xi, yi in zip(x, y)))
    tmp_mc = config.home() / "tmp_mode_change.txt"
    y_mc = 100.0 + 300.0 * np.exp(-0.5 * ((x - 512.7) / 4.5) ** 2) + 5000.0 * np.exp(-0.5 * ((x - (-8.0)) / 1.0) ** 2)
    tmp_mc.write_text("# x_unit=1/cm\n" + "\n".join(f"{xi:.4f}\t{yi:.4f}" for xi, yi in zip(x, y_mc)))
    old_sw = store.read(A.SI_WIDTH)
    old_cref = store.read(A.CHECK_REF)
    old_log_p = config.home() / A.LASER_LOG
    old_log_txt = old_log_p.read_text(encoding="utf-8") if old_log_p.exists() else None
    try:
        store.write(A.SI_WIDTH, {A._sw_key(532.0, 1200.0, "x100", 100): {
            "fwhm_cm1": 4.0, "time": "2026-11-28T00:00:00", "from": "healthy check"}})
        store.write(A.CHECK_REF, {A._check_ref_key(532.0, 1200.0, "x100", 100, 260.0): {
            "laser_line_cm1": 0.0, "time": "2026-11-28T00:00:00"}})
        import json as _j
        old_log_p.write_text(_j.dumps({"verdict": "healthy", "laser_nm": 532.0, "grating": 1200.0,
                                       "si_counts_per_s": 1000.0, "si_fwhm_cm1": 4.0, "hole_um": 100.0,
                                       "objective": "x100", "filter": None,
                                       "laser_line_cm1": 0.0, "centre_nm": round(P.shift_to_nm(260.0, 532.0), 2),
                                       "time": "2026-11-28T00:00:00"}) + "\n", encoding="utf-8")
        hc = A.laser_health(prof, 532.0, 1200.0, tmp, 1.0, "centred", "x100", None, 100, 260.0)
        assert hc.get("focus_drift_suspect") is True, hc
        assert hc["reasons"] and "focus may have drifted" in hc["reasons"][0], hc["reasons"]
        hc_mc = A.laser_health(prof, 532.0, 1200.0, tmp_mc, 1.0, "centred", "x100", None, 100, 260.0)
        assert hc_mc["verdict"] == "mode_change", hc_mc
        assert not hc_mc.get("focus_drift_suspect"), hc_mc
        assert hc_mc["reasons"] and hc_mc["reasons"][0].startswith("the laser line sits "), hc_mc["reasons"]
    finally:
        tmp.unlink(missing_ok=True)
        tmp_mc.unlink(missing_ok=True)
        if old_sw is not None:
            store.write(A.SI_WIDTH, old_sw)
        else:
            store.write(A.SI_WIDTH, {})
        if old_cref is not None:
            store.write(A.CHECK_REF, old_cref)
        else:
            store.write(A.CHECK_REF, {})
        if old_log_txt is not None:
            old_log_p.write_text(old_log_txt, encoding="utf-8")
        else:
            old_log_p.unlink(missing_ok=True)

def test_calibration_precheck_refocus_retry_and_order(monkeypatch):
    """2026.11.28.12: calibration.refocus runs settle -> refocus -> precheck -> repeats, and a precheck failing with
    focus_drift_suspect refocuses once and re-checks before stopping."""
    import labspec_translator.runner_core as RC
    import labspec_translator.studies as ST
    from labspec_translator import xcal
    stages = []
    orig_progress = RC._progress
    def _spy(sd, **kw):
        if "stage" in kw:
            stages.append(kw["stage"])
        return orig_progress(sd, **kw)
    monkeypatch.setattr(RC, "_progress", _spy)
    monkeypatch.setattr(ST, "_progress", _spy)
    monkeypatch.setattr(ST, "warmup_s", lambda *a, **kw: 0.1)
    S.ensure(config.active_bridge_dir())
    xcal.clear()
    try:
        # 1) Explicit calibration.refocus: settle -> focusing -> measuring
        cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1200, hole_um=100),
               "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
               "calibration": {"adjust": "ls6t", "repeats": 2, "refocus": True}}
        run_inline({"c": cal})
        assert "settling" in stages and "focusing" in stages and "measuring" in stages, stages
        assert stages.index("settling") < stages.index("focusing") < stages.index("measuring"), stages

        # 2) Precheck fails once with focus_drift_suspect -> refocuses once and re-checks -> succeeds
        calls = {"n": 0}
        def _fake_health(*a, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"verdict": "low_signal", "focus_drift_suspect": True,
                        "reasons": ["focus may have drifted"]}
            return {"verdict": "healthy", "reasons": []}
        monkeypatch.setattr(ST, "laser_health", _fake_health)
        cal2 = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1200, hole_um=100),
                "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
                "calibration": {"adjust": "ls6t", "repeats": 2}}
        c2 = run_inline({"c2": cal2})["studies"]["c2"]
        assert calls["n"] == 2
        assert c2["reliable"], c2.get("unreliable_because")
        rf = c2["calibration"].get("refocus_result")
        assert rf and rf["trigger"] == "precheck_focus_drift" and rf["precheck_after_refocus"] == "healthy", rf
    finally:
        xcal.clear()

def test_afternoon_30_nov_fallback_restart_term_slow_move_and_labspec_recalibration(monkeypatch):
    """Nicola, 2026-11-30 afternoon: (1) the landing threshold fell back to still_sd_cm1 0.45 (1.35 cm-1): the default
    0.2 now, capped; (3) a correction from before a LabSpec restart gets its own uncertainty term; (8) a set-up move
    over 2x its median is warned; (9) LabSpec's own calibration is kept with each correction and a later change flags
    it stale; LabSpec's AutoCalibration status is readable."""
    import labspec_translator.runner as R
    from labspec_translator import store, xcal
    store.write("spectro_repeatability.json", {"785@1200": {"still_sd_cm1": 0.45}})
    t_ = R.landing_threshold(P.load(), 785, 1200)
    assert t_["laser_line_sd_used_cm1"] == 0.2 and t_["from"] == "default", t_
    t2 = R.landing_threshold(P.load(), 785, 1200, fallback_sd=0.45)
    assert t2["laser_line_sd_used_cm1"] == 0.2 and t2["capped_from_cm1"] == 0.45, t2
    store.write("spectro_repeatability.json", {})
    # (8)
    store.write(plan.MOVE_TIMES, {"hole_um:300->100": [1.4, 1.5, 1.3]})
    assert plan.slow_move("hole_um", 300, 100, 4.0) and plan.slow_move("hole_um", 300, 100, 1.6) is None
    store.write(plan.MOVE_TIMES, {})
    # (9) + (3)
    xcal.clear()
    S.ensure(config.active_bridge_dir())
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 0.5}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    run_inline({"c": cal})
    d = xcal.load()
    rec_ = next(iter(d.values()))
    assert rec_.get("labspec_params"), rec_
    for v_ in d.values():                      # as if LabSpec's calibration had been different then
        v_["labspec_params"] = dict(v_["labspec_params"], **{k_: float(x_) + 1.0 for k_, x_ in v_["labspec_params"].items()
                                                              if isinstance(x_, (int, float)) and k_ not in ("SpMin", "SpMax")})
        for e_ in (v_.get("by_centre") or {}).values():
            e_["labspec_params"] = v_["labspec_params"]
            e_["time"] = "2026-11-30T09:00:00"
        v_["time"] = "2026-11-30T09:00:00"
    xcal._save(d)
    monkeypatch.setattr(R, "labspec_started_time", lambda: ("2026-11-30 13:38:00", time.mktime(time.strptime(
        "2026-11-30T13:38:00", "%Y-%m-%dT%H:%M:%S"))), raising=False)
    import labspec_translator.runner_core as RC
    monkeypatch.setattr(RC, "labspec_started_time", lambda: ("2026-11-30 13:38:00", time.mktime(time.strptime(
        "2026-11-30T13:38:00", "%Y-%m-%dT%H:%M:%S"))))
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP), "acquire": {"center_cm1": 520.7,
                                                                                         "exposure_s": 0.5}}
    s = run_inline({"s": sp})["studies"]["s"]
    cu = s["checks"]["zero"]["correction_used"]
    assert cu.get("labspec_recalibrated_since"), cu
    assert any("LabSpec was recalibrated" in w for w in s["warnings"])
    assert (cu.get("expected_uncertainty_parts") or {}).get("labspec_restart") == 1.0, cu
    xcal.clear()
    st_ = api.instrument("autocal_status")
    assert st_["ok"] and "EXPIRED" in st_["status"] and st_["labspec_calibration_unchanged"] is True, st_
    # the status read takes nothing from the command: mode 1 only (GET_AUTOCALIB_STATUS), never 0 or 2 (a run)
    vbs = (Path(R.__file__).parent / "vbs" / "bridge_main.vbs").read_text(encoding="utf-8")
    body = vbs.split("Sub VAutoCalStatus(cmd, res)")[1].split("End Sub")[0]
    assert "LabSpec.AutoCalibration(1, st)" in body and "GetP(" not in body and body.count("AutoCalibration(") == 1

def test_newer_correction_at_another_window_is_said():
    """Nicola, 2026-12-01: a spectrum used the 28 Nov correction while the 30 Nov calibration had stored one: the
    newer one was at another window (the nearest window's correction is applied). Now said, with both centres."""
    from labspec_translator import xcal
    xcal.clear()
    S.ensure(config.active_bridge_dir())
    st = api.instrument("status")["status"]
    su = xcal.setup_of(st.get("objective"), st.get("hole_um"))
    xcal.store(532, 1800, -1.335, 1.0, "si", [], centre_nm=547.16, placement="centred", setup=su)
    d = xcal.load()
    for v_ in d.values():
        for e_ in (v_.get("by_centre") or {}).values():
            e_["time"] = "2026-11-28T10:00:00"
        v_["time"] = "2026-11-28T10:00:00"
    xcal._save(d)
    xcal.store(532, 1800, 1.828, 1.0, "si", [], centre_nm=560.0, placement="centred", setup=su)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP), "acquire": {"center_cm1": 520.7,
                                                                                         "exposure_s": 0.2}}
    s = run_inline({"s": sp})["studies"]["s"]
    cu = s["checks"]["zero"]["correction_used"]
    assert cu["time"].startswith("2026-11-28") and cu.get("newer_correction_at_another_window"), cu
    assert any("newer correction of this set-up" in w for w in s["warnings"]), s["warnings"]
    xcal.clear()

def test_a_followed_steps_residual_widens_the_expected_uncertainty():
    """T9.52, 2 Dec: a landing of +1.18 cm-1 followed with Si at +0.90 left -0.28 in the result while it claimed
    +-0.25 (two runs 3 min apart differed by 0.36). The largest residual of a followed step is its own part of the
    expected uncertainty, in quadrature with the rest; a residual under 0.1 or a step not followed adds nothing."""
    from labspec_translator.calibration_learn import _followed_residual_term
    cu = {"expected_uncertainty_parts": {"repositioning": 0.25, "correction_sem": 0.03},
          "expected_uncertainty_cm1": 0.252, "expected_uncertainty_from": "profile"}
    _followed_residual_term(cu, [{"points": [0, 1, 2, 3, 4], "applied": True, "step_cm1": 1.18,
                                  "raman_moved_cm1": 0.90, "residual_cm1": -0.28, "landing": True}])
    assert cu["expected_uncertainty_parts"]["followed_residual"] == 0.28
    assert cu["expected_uncertainty_cm1"] == pytest.approx((0.25 ** 2 + 0.03 ** 2 + 0.28 ** 2) ** 0.5, abs=0.002)
    assert "a followed step's residual (0.28" in cu["expected_uncertainty_from"]
    for rep in ([{"points": [0], "applied": True, "step_cm1": 0.8, "residual_cm1": 0.05}],
                [{"points": [0], "applied": False, "step_cm1": 0.8, "residual_cm1": 0.6}]):
        cu2 = {"expected_uncertainty_parts": {"repositioning": 0.25}, "expected_uncertainty_cm1": 0.25}
        _followed_residual_term(cu2, rep)
        assert "followed_residual" not in cu2["expected_uncertainty_parts"] and cu2["expected_uncertainty_cm1"] == 0.25

def test_reanalyse_a_finished_request():
    """`reanalyse` (Nicola, 2026-12-02: T9.51's cases existed in recorded runs, replayed by hand): a finished
    request's spectra analysed again with this version; the new result next to the original, the original untouched,
    nothing learned changed; both outcomes side by side."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    ser = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
           "acquire": {"center_cm1": 250, "exposure_s": 0.2, "laser_reference": "correct", "shutter": "auto"},
           "series": {"count": 4, "interval_s": 0},
           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    try:
        st = run_inline({"s": ser})
    finally:
        (bdir / "sim_laser_line").unlink()
    req = Path(st["request"])
    orig = (req / "s" / "s.json").read_text()
    store_before = {f.name: f.read_text() for f in config.out_dir().glob("sim_*.json")}
    r = api.reanalyse(str(req))
    assert r["ok"], r
    s = r["studies"]["s"]
    new = json.loads(Path(s["result"]).read_text())
    assert Path(s["result"]).parent.parent.name == "reanalysis" and new["reanalysis"]["version"]
    assert (req / "s" / "s.json").read_text() == orig                        # the original untouched
    assert {f.name: f.read_text() for f in config.out_dir().glob("sim_*.json")} == store_before   # nothing learned
    c = s["compare"]
    assert c["original"]["positions_cm1"]["Si"] == pytest.approx(c["now"]["positions_cm1"]["Si"], abs=0.05), c
    assert "reliable" in c["original"] and isinstance(c["changed"], list)
    assert not api.reanalyse(str(req), study="nope")["ok"]
    assert "correction" in api.reanalyse(str(req), correction="x")["error"]

def test_reanalyse_with_the_correction_the_run_used():
    """T9.55, 2 Dec: every "as used" re-analysis failed (KeyError 'reference': the correction a result keeps has no
    reference line). The comparison carries the reasons (bad fits, plateaus' why, laser-line warnings)."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    setup = dict(SETUP, grating=600)
    acq = {"center_cm1": 250, "exposure_s": 1}
    try:
        run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup, "acquire": acq,
                          "calibration": {"adjust": "ls6t", "store": "per_centre"}}})
        st = run_inline({"s": {"kind": "series", "sample": {"name": "Si"}, "setup": setup,
                               "acquire": dict(acq, laser_reference="anchor"), "series": {"count": 3, "interval_s": 0},
                               "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}})
    finally:
        (bdir / "sim_laser_line").unlink()
    r = api.reanalyse(st["request"])
    s = r["studies"]["s"]
    assert "error" not in s, s
    new = json.loads(Path(s["result"]).read_text())
    assert new["checks"]["zero"]["correction_used"]["a"] is not None
    c = s["compare"]
    assert isinstance(c["now"]["laser_line_bad_fits"], dict) and "laser_line_warnings" in c["now"]
    assert all("points" in p_ for p_ in c["now"]["plateaus"])

def _zero_case(knobs: dict, profile_edit=None):
    """A calibration, then a 3-spectrum anchored series with these simulator knobs (the laser's hop or landing and
    the line alone off); the series' request and result."""
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    setup = dict(SETUP, grating=600)
    acq = {"center_cm1": 250, "exposure_s": 1}
    try:
        run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup, "acquire": acq,
                          "calibration": {"adjust": "ls6t", "store": "per_centre"}}})
        if profile_edit:
            prof = P.load()
            profile_edit(prof)
            P.save(prof)
        for k_, v_ in knobs.items():
            (bdir / k_).write_text(v_)
        sim._shift_armed = False
        sim._ll_drift_n_fixed = "sim_laser_line_drift" in knobs
        st = run_inline({"s": {"kind": "series", "sample": {"name": "Si"}, "setup": setup,
                               "acquire": dict(acq, laser_reference="anchor"), "series": {"count": 3, "interval_s": 0},
                               "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}})
    finally:
        for f_ in ["sim_laser_line"] + list(knobs):
            (bdir / f_).unlink(missing_ok=True)
        sim._ll_drift_n_fixed = False
    return st["request"], st["studies"]["s"]

def _followed(s):
    return [p_ for p_ in s["checks"]["zero_correction"]["plateaus"] if p_.get("applied")
            and abs(p_.get("step_cm1") or 0) > 1e-9]

def test_one_tolerance_for_a_points_zero_and_the_result():
    """Nicola, 2026-12-03: one number decides, the profile's checks.si_tol_cm1, which the result states: a point is
    zero_uncertain for a followed step's leftover exactly when its own expected uncertainty exceeds it, and the
    result is not reliable when its expected uncertainty does, whatever the cause. A hop leaving 0.7: reliable at
    1, not at 0.5 (re-analysed with tolerance_cm1, the stored profile unchanged), zero_uncertain matching."""
    req, s = _zero_case({"sim_shift_after_first": "1", "sim_laser_line_drift": "0.7"})
    f = _followed(s)
    assert f and abs(abs(f[0]["residual_cm1"]) - 0.7) < 0.2, s["checks"]["zero_correction"]["plateaus"]
    assert s["reliable"], s["unreliable_because"]
    assert not any(x.get("zero_uncertain") for x in s["spectra"])
    assert s["checks"]["zero"]["tolerance_cm1"] == 1.0 and "si_tol_cm1" in s["checks"]["zero"]["tolerance_from"]
    r = api.reanalyse(req, tolerance_cm1=0.5)
    now = r["studies"]["s"]["compare"]["now"]
    assert r["tolerance_cm1"] == 0.5 and "this re-analysis" in r["tolerance_from"] and P.load()["checks"]["si_tol_cm1"] == 1.0
    assert now["reliable"] is False and now["tolerance_cm1"] == 0.5, now
    assert any("more than the tolerance (0.5 cm-1, this re-analysis" in u for u in now["unreliable_because"]), now
    assert set(now["zero_uncertain"]) == set(str(q) for q in f[0]["points"]), now["zero_uncertain"]

def test_a_followed_hop_with_much_left_is_not_reliable():
    """T9.55, 2 Dec: case (b), a hop followed with ~1.8-2.2 cm-1 left, came out reliable. Over the tolerance: not
    reliable, the points flagged, the reason giving the value, its parts and the tolerance's source."""
    req, s = _zero_case({"sim_shift_after_first": "1", "sim_laser_line_drift": "1.8"})
    f = _followed(s)
    assert f and abs(f[0]["residual_cm1"]) > 1.5, s["checks"]["zero_correction"]["plateaus"]
    assert not s["reliable"] and any("followed residual" in u and "tolerance (1 cm-1, profile checks.si_tol_cm1)" in u
                                     for u in s["unreliable_because"]), s["unreliable_because"]
    assert all(s["spectra"][q].get("zero_uncertain") for q in f[0]["points"])

def test_a_followed_landing_with_a_small_leftover_is_reliable():
    """A landing (the whole axis +1.5) followed with the line alone 0.38 high: the leftover is in the uncertainty,
    under the tolerance: reliable, nothing flagged."""
    # (the whole axis +1.5 moves Si by about 1.32 at 600 gr/mm: the line alone +0.18 leaves about 0.38)
    req, s = _zero_case({"sim_xshift": "1.5,1.0", "sim_laser_line_drift": "0.18"})
    f = _followed(s)
    assert f and f[0].get("landing") and abs(abs(f[0]["residual_cm1"]) - 0.38) < 0.2, \
        s["checks"]["zero_correction"]["plateaus"]
    # the tolerance it was judged by, on a followed landing too (T9.56, 3 Dec: only refusals said it)
    assert f[0]["tolerance_cm1"] >= abs(f[0]["residual_cm1"]), f[0]
    assert s["reliable"], s["unreliable_because"]
    assert not any(x.get("zero_uncertain") for x in s["spectra"])

def test_an_old_or_wide_zero_over_the_tolerance_is_not_reliable():
    """No step at all, but the zero itself good only to about +-1.1 (the spectrometer's repositioning, set by a
    person): over the tolerance, whatever the cause: not reliable (it was a warning)."""
    def wide(prof):
        prof.setdefault("spectrometer", {}).setdefault("repeatability", {})[f"{532:g}@600"] = {"moved_sd_cm1": 1.1}
    req, s = _zero_case({}, profile_edit=wide)
    eu = s["checks"]["zero"]["correction_used"]["expected_uncertainty_cm1"]
    assert eu > 1.0, s["checks"]["zero"]["correction_used"]
    assert not s["reliable"] and any("more than the tolerance (1 cm-1" in u for u in s["unreliable_because"])

def test_a_zero_over_the_tolerance_for_other_reasons_is_said_once():
    """T9.56, 3 Dec: with the zero over the tolerance from age and a LabSpec restart, a 0.4 leftover was named for the
    whole +-1.81 at points 1-4, and 'zero uncertain at 5 of 5' repeated the tolerance's reason. A point is flagged only
    when its own leftover takes it over; the result's one reason names the parts, largest first."""
    def wide(prof):
        prof.setdefault("spectrometer", {}).setdefault("repeatability", {})[f"{532:g}@600"] = {"moved_sd_cm1": 1.1}
    req, s = _zero_case({"sim_xshift": "1.5,1.0", "sim_laser_line_drift": "0.18"}, profile_edit=wide)
    assert not any(x.get("zero_uncertain") for x in s["spectra"]), [x.get("zero_uncertain") for x in s["spectra"]]
    tol_r = [u for u in s["unreliable_because"] if "more than the tolerance" in u]
    assert len(tol_r) == 1 and "(repositioning 1.10" in tol_r[0], s["unreliable_because"]
    assert not any(u.startswith("zero uncertain at") for u in s["unreliable_because"]), s["unreliable_because"]

def test_the_drift_reason_says_when_the_tolerance_was_crossed():
    """Nicola, 2026-12-03: an untouched zero passes the tolerance after some hours: the reason gives its age, the
    learned drift and when it crossed, and that calibrating again resets it."""
    from labspec_translator import analysis as A
    cu = {"age_min": 23.4 * 60, "time": "2026-12-02T10:07:00"}
    t = A._drift_crossing(cu, {"repositioning": 0.25, "correction_sem": 0.02, "drift": 1.43}, 1.0)
    assert "23.4 h old" in t and "0.061 cm-1/h" in t and "passed the tolerance about 15.8 h" in t, t
    assert "new calibration resets it" in t
    assert A._drift_crossing(cu, {"labspec_restart": 1.0, "repositioning": 0.25, "drift": 0.3}, 1.0) == ""
    assert A._drift_crossing({"age_min": 60}, {"repositioning": 0.25}, 1.0) == ""

def test_reanalyse_counts_age_and_restart_as_at_the_run_and_keeps_every_result():
    """T9.56, 3 Dec: re-analysed the next morning, the correction's age (and with it the drift term) was counted to
    now; two re-analyses in the same second shared a folder; an "as used" correction from 2 Dec was called "stored
    before 2026.11.25.13"."""
    import time as _t
    from labspec_translator import reanalysis as R, runner_core as RC, xcal
    run_t = _t.time() - 10 * 3600
    rec = {"time": _t.strftime("%Y-%m-%dT%H:%M:%S", _t.localtime(run_t - 3600))}
    with R._as_of_run(run_t, {"before_labspec_restart": False}):
        assert abs(xcal.age_min(rec) - 60) < 1 and RC.labspec_started_time() == (None, None)
    assert xcal.age_min(rec) > 10 * 60                                   # restored afterwards
    req, s = _zero_case({})
    r2 = api.reanalyse(req, tolerance_cm1=2)
    r3 = api.reanalyse(req, tolerance_cm1=3)
    p2, p3 = r2["studies"]["s"]["result"], r3["studies"]["s"]["result"]
    assert p2 != p3 and Path(p2).exists() and Path(p3).exists() and "_tol2" in p2 and "_tol3" in p3
    new = json.loads(Path(p2).read_text())
    assert not any("2026.11.25.13" in w for w in new["warnings"]), new["warnings"]
    assert any("as at the run" in n for n in new["reanalysis"]["notes"])

def test_a_calibration_pair_is_logged_as_a_drift_comparison():
    """Nicola, 2026-12-03: each calibration pair at one window is a data point, not a pass/fail: |change|, the two
    calibrations' own scatter (0.8 x sqrt(SD1^2 + SD2^2)) taken off, the learned rate's prediction and the ratio; a
    back-to-back pair measures the noise floor itself (not learned as drift)."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 250, "exposure_s": 1},
           "calibration": {"adjust": "ls6t", "store": "per_centre", "repeats": 3}}
    try:
        run_inline({"c": cal})
        c2 = run_inline({"c": cal})["studies"]["c"]
    finally:
        (bdir / "sim_laser_line").unlink()
    zd = (c2.get("calibration") or {}).get("zero_drift_since_last") or {}
    assert zd, c2.get("calibration", {}).keys()
    assert zd["check"].startswith("back to back") and "abs_cm1" in zd and zd["model"] == "linear in age", zd
    assert zd["learned"] is False and any("0.5 to 24 h" in w for w in zd["not_learned_because"])
    if zd.get("noise_floor_cm1") is not None:
        assert zd["net_cm1"] == max(0.0, round(zd["abs_cm1"] - zd["noise_floor_cm1"], 3)) or \
            abs(zd["net_cm1"] - max(0.0, zd["abs_cm1"] - zd["noise_floor_cm1"])) < 0.002
        # the medians' standard errors (1.25 x SD / sqrt(n)), not the SDs (Nicola, 2026-12-03); which floor, said
        assert zd["noise_floor_from"] == "SE" and zd["back_to_back"] is True
        se1, se2 = zd["se_this_cm1"], zd["se_previous_cm1"]
        assert abs(se1 - 1.25 * zd["sd_this_cm1"] / 3 ** 0.5) < 0.002
        assert abs(zd["se_floor_cm1"] - 0.8 * (se1 ** 2 + se2 ** 2) ** 0.5) < 0.002
    from labspec_translator import store
    log_ = store.read("zero_drift_checks.json")
    assert any(e.get("check", "").startswith("back to back") for v in log_.values() for e in v), log_

def test_the_drift_part_says_its_model():
    """Nicola, 2026-12-03: the drift part names the learned rate and that it is linear in age, and over about 12 h
    that it may overstate."""
    from labspec_translator import xcal
    def drift(prof):
        prof.setdefault("spectrometer", {}).setdefault("repeatability", {})[f"{532:g}@600"] = {
            "moved_sd_cm1": 0.25, "zero_drift_cm1_per_h": 0.061}
    orig = xcal.age_min
    try:
        xcal.age_min = lambda rec: 13 * 60.0
        req, s = _zero_case({}, profile_edit=drift)
    finally:
        xcal.age_min = orig
    cu = s["checks"]["zero"]["correction_used"]
    assert cu["expected_uncertainty_parts"]["drift"] > 0.7, cu
    t = cu["expected_uncertainty_from"]
    assert "the learned rate 0.061 cm-1/h" in t and "linear in age" in t and "may overstate" in t, t

def test_a_move_not_followed_is_its_part_of_the_uncertainty_only():
    """T9.57, 3 Dec: case (a) at +-0.785, under the tolerance, stayed unreliable through "more than twice the
    expected uncertainty without that move". The move not followed is its part (unfollowed_move); the tolerance
    decides."""
    req, s = _zero_case({"sim_xshift": "0.7,1.0", "sim_laser_line_drift": "0.6"})
    pl = s["checks"]["zero_correction"]["plateaus"]
    assert pl and not pl[0]["applied"], pl
    cu = s["checks"]["zero"]["correction_used"]
    assert cu["expected_uncertainty_parts"].get("unfollowed_move"), cu
    assert not any("more than twice" in u for u in s["unreliable_because"]), s["unreliable_because"]
    assert s["reliable"] == (cu["expected_uncertainty_cm1"] <= 1.0), (cu["expected_uncertainty_cm1"],
                                                                      s["unreliable_because"])

def test_the_worst_point_keeps_its_flag_when_the_rest_is_already_over():
    """T9.57, 3 Dec: point 0 at +-2.10, mostly its own leftover, lost its flag because the restart had already put the
    zero over the tolerance. Its leftover is its largest part: it stays flagged, with its own figure in the warning."""
    def wide(prof):
        prof.setdefault("spectrometer", {}).setdefault("repeatability", {})[f"{532:g}@600"] = {"moved_sd_cm1": 1.1}
    req, s = _zero_case({"sim_shift_after_first": "1", "sim_laser_line_drift": "1.8"}, profile_edit=wide)
    f = _followed(s)
    flagged = {x["point"]: x["zero_uncertain"] for x in s["spectra"] if x.get("zero_uncertain")}
    assert f and set(flagged) == set(f[0]["points"]), (flagged, s["checks"]["zero_correction"]["plateaus"])
    assert all("largest part" in v for v in flagged.values()), flagged
    w = next(w for w in s["warnings"] if w.startswith("zero uncertain at"))
    assert "+-" in w and "about a cm-1" not in w, w

def test_the_measured_floor_takes_over_from_three_back_to_back_pairs():
    """Nicola, 2026-12-03: the standard-error floor is a lower bound; once 3 or more back-to-back pairs exist at a
    laser and grating, their mean |change| is the floor when larger, and each entry says which floor was used."""
    from labspec_translator import analysis as A, store
    assert A._median_se({"sd_cm1": 0.037, "n": 5}) == pytest.approx(0.0207, abs=0.0005)
    k = "532@600"
    store.write("zero_drift_checks.json", {k: [{"back_to_back": True, "abs_cm1": 0.2}] * 2})
    assert A._measured_floor(532, 600, "centred") is None                   # 2 pairs: not yet
    store.write("zero_drift_checks.json", {k: [{"back_to_back": True, "abs_cm1": v} for v in (0.2, 0.3, 0.1)]
                                           + [{"abs_cm1": 2.0}]})
    m = A._measured_floor(532, 600, "centred")
    assert m == (pytest.approx(0.2), 3), m

def test_laser_check_measures_at_the_calibrations_window():
    """Nicola, 2026-12-03: the check ran at 648.5 nm (260 cm-1) and the calibration after it at 659.66 (Si-centred): a
    spectrometer move between them. The check now measures at the calibration's own window when the laser line fits
    in it, and says which and why; the 260 cm-1 window only when it does not."""
    from labspec_translator import xcal, store, plan as PL
    xcal.clear()
    store.write("xcal_pending.json", {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    try:
        c = api.calibrate_si(laser_nm=532, grating=1200, repeats=3, objective="x100", filter="10%", inline=True,
                             wait_total_s=90)
        assert c["studies"]["calibration"]["reliable"], c["studies"]["calibration"]
        h = api.laser_check(laser_nm=532, grating=1200, objective="x100", filter="10%", inline=True, wait_total_s=90)
        w = h["window"]
        assert w["center_cm1"] == 520.7 and "the window of the calibration in use" in w["why"], w
        assert h["study"]["acquire"]["center_cm1"] == 520.7
        # the same window: no "stored for X nm, not applied at X' nm" that differs only by rounding
        ws_ = h["studies"]["check"]["warnings"]
        assert not any("not applied at" in w_ for w_ in ws_), ws_
        assert any(w_.startswith("the correction stored at this window") and "measures raw positions" in w_
                   for w_ in ws_), ws_
        lh = h["laser_health"]
        assert lh.get("laser_line_cm1") is not None and lh["centre_nm"] == round(P.shift_to_nm(520.7, 532.0), 2), lh
        # its laser line is compared with the calibration itself (the same window), not with an old 260 cm-1 check
        assert lh["compared_with"]["laser_line_reference"]["same_window"] is True, lh["compared_with"]
        # asked for another window: as asked
        assert api.check_window(P.load(), 532.0, 1200.0, "x100", 100, 1500.0)["why"] == "as asked (center_cm1)"
    finally:
        (bdir / "sim_laser_line").unlink()
        xcal.clear()
    # a narrow window (the laser line outside a Si-centred one): 260 cm-1, and why
    prof = P.load()
    prof["gratings"]["1800"] = {"window_nm": 8.0}
    old = PL.window_store()
    PL.window_store({k: v for k, v in old.items() if not k.startswith("1800@")})
    try:
        w = api.check_window(prof, 637.75, 1800.0, "x100", 100)
        assert w["center_cm1"] == api.CHECK_WIDE_CM1 and "without the laser line" in w["why"], w
        assert "gratings.1800.window_nm" in w["why"]
    finally:
        PL.window_store(old)

def test_steady_for_drift_pairs_says_what_it_waits_for():
    """Nicola, 2026-12-03: a healthy check said steady_for_drift_pairs false with no reason. Steady now means N healthy
    checks at this window over at least M minutes with the laser line within the landing threshold; otherwise it says
    how many more checks and from when, and what restarted the count. And whether a calibration now would pair with
    the last one (its age, the laser line since)."""
    from labspec_translator import analysis as A
    log_ = config.home() / A.LASER_LOG
    log_.unlink(missing_ok=True)
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    kw = dict(laser_nm=532, grating=1200, objective="x100", filter="10%", inline=True, wait_total_s=90)
    try:
        h = api.laser_check(**kw)["laser_health"]
        assert h["verdict"] == "healthy", h
        dp = h["drift_pairs"]
        assert h["steady_for_drift_pairs"] is False and h["steady_for_drift_pairs_why"] == "healthy, but " + dp["needs"]
        assert dp["checks_counted"] == 1 and dp["needs"].startswith("needs 3 healthy checks at this window over at "
                                                                    "least 10 min"), dp
        assert "(1 so far since" in dp["needs"] and ": 2 more, the last at " in dp["needs"], dp
        assert dp["ready_from"] and dp["more_checks"] == 2 and "3 healthy checks" in dp["rule"], dp
        top = api.laser_check(**kw)
        assert top["steady_for_drift_pairs"] is False and top["steady_for_drift_pairs_why"].startswith("healthy, but")
        log_.write_text("\n".join(log_.read_text().splitlines()[:1]) + "\n")
        # two earlier healthy checks, 12 and 6 minutes ago, with the laser line where it is now: steady
        rows = [json.loads(l_) for l_ in log_.read_text().splitlines()]
        last = rows[-1]

        def ago(m, **kv):
            e = dict(last, time=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - m * 60)), **kv)
            e.pop("drift_pairs", None)
            return json.dumps(e)
        log_.write_text("\n".join([ago(12), ago(6)]) + "\n")
        h = api.laser_check(**kw)["laser_health"]
        dp = h["drift_pairs"]
        assert h["steady_for_drift_pairs"] is True and dp["checks_counted"] == 3 and dp["span_min"] >= 10, dp
        assert dp["said"].startswith("steady: 3 healthy checks over 12 min"), dp
        # a mode change 6 minutes ago restarts the count, and says so
        log_.write_text("\n".join([ago(12), ago(6, verdict="mode_change")]) + "\n")
        dp = api.laser_check(**kw)["laser_health"]["drift_pairs"]
        assert dp["steady"] is False and "was mode_change: counting starts after it" in dp["restarted_because"], dp
        assert "1 so far" in dp["needs"]
        # the laser line 1 cm-1 away 6 minutes ago: more than the landing threshold
        log_.write_text("\n".join([ago(12), ago(6, laser_line_cm1=float(last["laser_line_cm1"]) + 1.0)]) + "\n")
        dp = api.laser_check(**kw)["laser_health"]["drift_pairs"]
        assert dp["steady"] is False and "the laser line moved" in dp["restarted_because"], dp
        # older than 30 minutes: not counted
        log_.write_text("\n".join([ago(45), ago(40)]) + "\n")
        dp = api.laser_check(**kw)["laser_health"]["drift_pairs"]
        assert dp["checks_counted"] == 1, dp
        # the profile sets the rule
        prof = P.load()
        prof.setdefault("checks", {})["drift_pairs"] = {"checks": 2, "minutes": 5}
        P.save(prof)
        log_.write_text(ago(6) + "\n")
        dp = api.laser_check(**kw)["laser_health"]["drift_pairs"]
        assert dp["steady"] is True and dp["rule"].startswith("2 healthy checks"), dp
        prof["checks"].pop("drift_pairs")
        P.save(prof)
        # a calibration now and the last one: too young to pair
        c = api.calibrate_si(laser_nm=532, grating=1200, repeats=3, objective="x100", filter="10%", inline=True,
                             wait_total_s=90)
        assert c["studies"]["calibration"]["reliable"]
        dp = api.laser_check(**kw)["laser_health"]["drift_pairs"]
        pw = dp["calibration_now_pairs_with_last"]
        assert pw["learned"] is False and any("a pair needs 0.5 to 24 h" in w_ for w_ in pw["why_not"]), pw
        assert "shutter held" in pw["also"]
    finally:
        (bdir / "sim_laser_line").unlink()
        from labspec_translator import xcal
        xcal.clear()
