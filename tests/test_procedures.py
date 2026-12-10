"""Tests: guide and alignment, stage and focus, the laser spot, depth profiles, spectral zero, white-light background, native maps."""
from helpers import *  # noqa: F401,F403


# --------------------------------------------------------------------------------------------- guide and alignment

def test_guide_reach_and_maximize(tmp_path):
    st = run_inline({"g": {"kind": "guide", "sample": {"name": "Si"}, "setup": SETUP,
                           "guide": {"instruction": "Raise the laser power at the source slowly", "mode": "reach",
                                     "target": 30000}}})
    g = st["studies"]["g"]["guide"]
    assert st["studies"]["g"]["reliable"] and g["reason"] == "target" and g["value"] >= 30000
    assert g["message"].startswith("STOP") and Path(g["history"]).exists()
    st = run_inline({"f": {"kind": "guide", "sample": {"name": "Si"}, "setup": SETUP,
                           "guide": {"instruction": "Focus slowly", "mode": "maximize"}}})
    g = st["studies"]["f"]["guide"]
    assert g["reason"] == "past_max" and g["value"] < g["max_value"] and "go back" in g["message"]


def test_guide_saturation_and_abort():
    st = run_inline({"s": {"kind": "guide", "sample": {"name": "Si"}, "setup": SETUP,
                           "guide": {"instruction": "Raise power", "mode": "reach", "target": 10000000,
                                     "exposure_s": 1}}})
    r = st["studies"]["s"]
    assert r["guide"]["reason"] == "saturation" and not r["reliable"]
    (config.active_bridge_dir() / "sim_guide_abort").write_text("1")
    st = run_inline({"a": {"kind": "guide", "sample": {"name": "Si"}, "setup": SETUP,
                           "guide": {"instruction": "Focus slowly", "mode": "maximize"}}})
    assert st["studies"]["a"]["guide"]["reason"] == "operator_abort" and not st["studies"]["a"]["reliable"]


def test_guide_validation():
    bad = F.validate({"g": {"kind": "guide", "setup": SETUP, "guide": {"instruction": "x", "mode": "reach"}}})["g"]
    assert not bad["ok"] and any("guide.target" in e for e in bad["errors"])
    bad = F.validate({"g": {"kind": "guide", "setup": SETUP, "guide": {"instruction": "x", "mode": "maximize",
                                                                        "max_s": 10000}}})["g"]
    assert any("guide.max_s" in e for e in bad["errors"])
    bad = F.validate({"g": {"kind": "guide", "setup": dict(SETUP, filter="100%"), "sample": {"sensitive": True},
                            "guide": {"instruction": "x", "mode": "maximize"}}})["g"]
    assert any("sensitive_max_filter_pct" in e for e in bad["errors"])


def test_alignment_baseline_then_guided_autoalignment(tmp_path):
    _profile_with_shutter(tmp_path)
    st = run_inline({"a": {"kind": "alignment", "sample": {"name": "Si ref"}, "setup": SETUP}})
    r = st["studies"]["a"]
    assert r["alignment"]["passed"] is None and "record" in r["alignment"]["recommendation"]
    rec = api.alignment_record(st["request"])
    assert rec["ok"] and rec["baseline"]["counts_per_s"] > 0 and rec["settings"]["filter"] == "10%"
    # now misaligned: the check fails, the operator runs AutoAlignment (OK), the check passes
    (config.active_bridge_dir() / "sim_misaligned").write_text("0.4")
    st = run_inline({"b": {"kind": "alignment", "sample": {"name": "Si ref"}, "setup": {"laser_nm": 532}}})
    r = st["studies"]["b"]
    att = r["alignment"]["attempts"]
    assert [m["passed"] for m in att] == [False, True] and att[0]["ratio"] < 0.7 and r["reliable"]
    assert r["video"]["after"]["measured_offset_um"] == [pytest.approx(0.4, abs=0.1), pytest.approx(0.3, abs=0.1)]
    status = api.alignment_status()["lasers"]["532"]
    assert status["last_check"]["passed"] is True and status["checks_on_record"] >= 3


def test_alignment_fails_when_autoalignment_does_not_help(tmp_path):
    _profile_with_shutter(tmp_path)
    st = run_inline({"a": {"kind": "alignment", "sample": {"name": "Si ref"}, "setup": SETUP}})
    api.alignment_record(st["request"])
    for f in ("sim_misaligned", "sim_autoalign_fails"):
        (config.active_bridge_dir() / f).write_text("0.4" if f == "sim_misaligned" else "1")
    st = run_inline({"b": {"kind": "alignment", "sample": {"name": "Si ref"}, "setup": {"laser_nm": 532}}})
    r = st["studies"]["b"]
    assert r["alignment"]["passed"] is False and not r["reliable"] and "HORIBA" in r["alignment"]["recommendation"]
    # a later spectrum on that laser warns
    st = run_inline({"s": {"kind": "spectrum", "sample": {"name": "x"}, "setup": SETUP,
                           "acquire": {"center_cm1": 520}}})
    assert any("alignment check" in w and "failed" in w for w in st["studies"]["s"]["warnings"])


def test_alignment_validation():
    r = F.validate({"a": {"kind": "alignment", "setup": {"laser_nm": 532}}})["a"]
    assert not r["ok"] and any("alignment.settings" in e for e in r["errors"])
    r = F.validate({"a": {"kind": "alignment", "setup": SETUP, "map": {"x_um": [0, 1, 1]}}})["a"]
    assert not r["ok"]


def test_profile_set(tmp_path):
    r = api.profile_set("video.laser_offset_um", "[1.4, -0.6]")
    assert r["ok"] and P.load()["video"]["laser_offset_um"] == [1.4, -0.6]
    with pytest.raises(KeyError):
        api.profile_set("video.nonsense", "1")
    # a laser named with a decimal point (2026-11-23: lasers.637.75.power_mw failed)
    prof = P.load()
    k = next(k for k in prof["lasers"] if "." in k) if any("." in k for k in prof["lasers"]) else None
    if k is None:
        prof["lasers"]["637.75"] = {"nm": 637.75, "power_mw": 35, "max_filter_pct": 100}
        P.save(prof)
        k = "637.75"
    assert api.profile_set(f"lasers.{k}.power_mw", "40")["ok"] and P.load()["lasers"][k]["power_mw"] == 40
    assert api.profile_set(f'lasers["{k}"].power_mw', "41")["ok"] and P.load()["lasers"][k]["power_mw"] == 41
    # by wavelength, the laser stored under another key (the XploRA: '638' with nm 637.75), and quoted
    prof = P.load()
    prof["lasers"]["638"] = dict(prof["lasers"].get("638", {}), nm=637.75, power_mw=35, max_filter_pct=100)
    prof["lasers"].pop("637.75", None)
    P.save(prof)
    assert api.profile_set("lasers.637.75.unstable_multi", "true")["ok"] and P.load()["lasers"]["638"]["unstable_multi"]
    assert api.profile_set('lasers."638".mode_hops', "true")["ok"] and P.load()["lasers"]["638"]["mode_hops"]
    with pytest.raises(KeyError, match="here: "):
        api.profile_set("lasers.640.power_mw", "1")


# --------------------------------------------------------------------------------------------- stage and focus

def test_focus_scan_finds_the_focus():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_defocus").write_text("2.3")
    st = run_inline({"f": {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP}})
    r = st["studies"]["f"]
    start_z = float(json.loads((Path(st["request"]) / "start.json").read_text())["status"]["z_um"])
    assert r["reliable"] and r["focus"]["found"]
    assert r["focus"]["z_um"] - start_z == pytest.approx(2.3, abs=0.15)
    assert Path(r["images"]["focus_scan"]["path"]).exists()
    # the depth resolution: the simulator's axial response at x100 has a FWHM of 2 x 3 x sqrt(ln 2) = 5.0 µm
    assert r["focus"]["axial_fwhm_um"] == pytest.approx(5.0, abs=0.8)
    assert r["focus"]["axial_resolution"]["key"].startswith("x100@532")
    # the request ends at the focus found
    assert st["state"] == "done"
    assert float(api.instrument("status")["status"]["z_um"]) == pytest.approx(r["focus"]["z_um"], abs=0.01)


def test_focus_scan_without_a_clear_best_goes_back():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_defocus").write_text("30")            # far outside the scan: the signal hardly changes
    st = run_inline({"f": {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP,
                           "focus": {"scan": {"range_um": 6, "step_um": 1}}}})
    r = st["studies"]["f"]
    start_z = float(json.loads((Path(st["request"]) / "start.json").read_text())["status"]["z_um"])
    assert not r["focus"]["found"] and not r["reliable"]
    assert float(api.instrument("status")["status"]["z_um"]) == pytest.approx(start_z, abs=0.01)


def test_move_stays_and_later_offsets_follow():
    st = run_inline({"m": {"kind": "move", "move": {"x_um": -20, "y_um": 5}},
                     "s": {"kind": "spectrum", "sample": {"name": "x"}, "setup": SETUP,
                           "acquire": {"center_cm1": 520, "exposure_s": 0.5}, "points": [{"x_um": 3}]}})
    start = json.loads((Path(st["request"]) / "start.json").read_text())["status"]
    x0, y0 = float(start["x_um"]), float(start["y_um"])
    m = st["studies"]["m"]
    assert m["move"]["stage_um"] == [pytest.approx(x0 - 20), pytest.approx(y0 + 5)]
    assert Path(m["images"]["video_here"]["path"]).exists()
    assert st["studies"]["s"]["spectra"][0]["stage"]["x_um"] == pytest.approx(x0 - 17)
    now = api.instrument("status")["status"]
    assert float(now["x_um"]) == pytest.approx(x0 - 20) and float(now["y_um"]) == pytest.approx(y0 + 5)


def test_request_returns_home_after_a_map():
    st = run_inline({"mp": {"kind": "map", "sample": {"name": "x"}, "setup": SETUP,
                            "acquire": {"center_cm1": 520, "exposure_s": 0.5},
                            "map": {"x_um": [0, 4, 2], "z_um": [-2, 2, 2]}}})
    start = json.loads((Path(st["request"]) / "start.json").read_text())["status"]
    now = api.instrument("status")["status"]
    for k in ("x_um", "y_um", "z_um"):
        assert float(now[k]) == pytest.approx(float(start[k]), abs=0.01), k
    assert "returned" in json.loads((Path(st["request"]) / "state.json").read_text())


def test_move_and_focus_validation():
    r = F.validate({"m": {"kind": "move", "move": {"x_um": 9000}}})["m"]
    assert not r["ok"] and any("max_xy_um" in e for e in r["errors"])
    r = F.validate({"m": {"kind": "move", "move": {"x_um": 1}, "setup": {"laser_nm": 532}}})["m"]
    assert not r["ok"] and any("only the objective" in e for e in r["errors"])
    r = F.validate({"f": {"kind": "focus", "setup": SETUP, "focus": {"scan": {"range_um": 500}}}})["f"]
    assert not r["ok"] and any("range_um" in e for e in r["errors"])
    r = F.validate({"f": {"kind": "focus", "setup": SETUP, "focus": {"scan": {"range_um": 2, "step_um": 1}}}})["f"]
    assert not r["ok"] and any("at least 5" in e for e in r["errors"])
    r = F.validate({"m": {"kind": "map", "setup": SETUP, "map": {"x_um": [0, 2, 1]},
                          "focus": {"autofocus": "scan", "every": 2}}})["m"]
    assert r["ok"], r["errors"]


def test_absolute_z_limit(tmp_path):
    prof = P.load()
    prof["stage"]["z_um"] = [0, 251]                  # the simulator's focus is at 250
    P.save(prof)
    st = run_inline({"p": {"kind": "spectrum", "sample": {"name": "x"}, "setup": SETUP,
                           "acquire": {"center_cm1": 520}, "points": [{"dz_um": 5}]}})
    r = st["studies"]["p"]
    assert not r["ok"] and "stage limits" in r["why"]


# --------------------------------------------------------------------------------------------- the laser spot

def test_spot_by_video_during_acquisition_is_remembered():
    st = run_inline({"v": {"kind": "spot", "sample": {"name": "Si"}, "setup": SETUP,
                           "spot": {"method": "acquisition"}}})
    sp = st["studies"]["v"]["spot"]
    assert sp["found"] and sp["remembered"]
    assert sp["offset_um"] == [pytest.approx(1.5, abs=0.1), pytest.approx(-0.8, abs=0.1)]
    rec = api.spot_status()["records"]["x100@532"]
    assert rec["method"] == "acquisition"
    # a later snapshot marks the beam with it
    snap = api.snapshot()
    assert snap["marker_um"][0] - snap["stage"]["x_um"] == pytest.approx(1.5, abs=0.1)
    assert snap["offset_source"].startswith("measured")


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


def test_move_to_puts_the_beam_on_the_point():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_spot_offset").write_text("1.1,0.6")
    run_inline({"v": {"kind": "spot", "sample": {"name": "Si"}, "setup": SETUP, "spot": {"method": "acquisition"}}})
    st = run_inline({"m": {"kind": "move", "move": {"to_um": [1219.5, -557.8], "stay": False}}})
    m = st["studies"]["m"]["move"]
    assert m["stage_um"] == [pytest.approx(1219.5 - 1.1, abs=0.15), pytest.approx(-557.8 - 0.6, abs=0.15)]


def test_spot_validation():
    r = F.validate({"s": {"kind": "spot", "setup": {"laser_nm": 532}}})["s"]
    assert not r["ok"] and any("objective" in e for e in r["errors"])
    r = F.validate({"s": {"kind": "spot", "setup": SETUP, "spot": {"method": "shutter"}}})["s"]
    assert not r["ok"] and any("laser shutter" in e for e in r["errors"])
    r = F.validate({"s": {"kind": "spot", "setup": SETUP, "spot": {"method": "raman", "feature_um": [0, 0],
                                                                   "step_um": 0.05}}})["s"]
    assert not r["ok"] and any("at most 441" in e for e in r["errors"])
    r = F.validate({"m": {"kind": "move", "move": {"to_um": [1, 2], "x_um": 3}}})["m"]
    assert not r["ok"]


# --------------------------------------------------------------------------------------------- depth profiles

def test_depth_profile_finds_the_film_interfaces():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_film").write_text("12,1.59")
    st = run_inline({"d": {"kind": "depth", "sample": {"name": "PS film on Si"}, "setup": dict(SETUP, grating=600),
                           "acquire": {"range_cm1": [400, 1700], "exposure_s": 0.5},
                           "depth": {"from_um": -4, "to_um": 16, "step_um": 1, "refractive_index": 1.59},
                           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30},
                                                 {"name": "PS", "near_cm1": 1001.4, "window_cm1": 20}]},
                           "images": True}})
    r = st["studies"]["d"]
    assert r["kind"] == "depth" and r["reliable"]
    by = r["depth"]["interfaces_by"]
    assert by["Si"]["height"]["rise"] == pytest.approx(12.0, abs=0.8)
    assert by["PS"]["height"]["fall"] == pytest.approx(12.0, abs=0.8)
    assert by["PS"]["height"]["rise"] == pytest.approx(0.0, abs=0.8)
    assert r["depth"]["depth_um"][0] == pytest.approx(-4 * 1.59)
    assert Path(r["images"]["depth"]["path"]).exists()
    # Z is back at the focus at the end
    start = json.loads((Path(st["request"]) / "start.json").read_text())["status"]
    assert float(api.instrument("status")["status"]["z_um"]) == pytest.approx(float(start["z_um"]), abs=0.01)


def test_depth_direction_and_validation():
    prof = P.load()
    prof["stage"]["z_into_sample"] = "-"
    P.save(prof)
    m = plan.depth_as_map({"kind": "depth", "depth": {"from_um": -2, "to_um": 6, "step_um": 2}}, P.load())
    assert m["map"]["z_um"] == [2.0, -6.0, 2.0]
    assert plan.axis_values(m["map"]["z_um"]) == [2.0, 0.0, -2.0, -4.0, -6.0]
    r = F.validate({"d": {"kind": "depth", "setup": SETUP, "depth": {"from_um": 0, "to_um": 500, "step_um": 1}}})["d"]
    assert not r["ok"] and any("max_dz_um" in e for e in r["errors"])
    r = F.validate({"d": {"kind": "depth", "setup": SETUP, "depth": {"refractive_index": 9}}})["d"]
    assert not r["ok"] and any("refractive_index" in e for e in r["errors"])


# --------------------------------------------------------------------------------------------- spectral zero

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


# --------------------------------------------------------------------------------------------- white-light background

def test_white_light_background_is_subtracted(tmp_path):
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    (bdir / "sim_lamp").write_text("on")
    acq = {"range_cm1": [200, 1800], "exposure_s": 1, "accumulations": 2}
    setup = dict(SETUP, grating=600)
    st = run_inline({"bg": {"kind": "background", "sample": {"name": "lamp"}, "setup": setup, "acquire": acq,
                            "background": {"name": "lamp_x100"}}})
    r = st["studies"]["bg"]
    assert r["reliable"] and r["background"]["max_cps"] > 500 and not r["warnings"]
    st = run_inline({"raw": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup, "acquire": acq},
                     "sub": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup,
                             "acquire": dict(acq, subtract_background="lamp_x100")}})
    levels = {}
    for k in ("raw", "sub"):
        d = spectra.read(st["studies"][k]["spectra"][0]["file"].replace(".txt", ".shift.txt"))
        sel = (d["x"] > 1100) & (d["x"] < 1400)
        levels[k] = float(d["y"][sel].mean())
    assert levels["raw"] > 1000 and levels["sub"] < 0.2 * levels["raw"]
    assert st["studies"]["sub"]["spectra"][0]["peaks"]


def test_background_validation():
    r = F.validate({"x": {"kind": "spectrum", "setup": SETUP, "acquire": {"subtract_background": "nope"}}})["x"]
    assert not r["ok"] and any("no such background" in e for e in r["errors"])
    r = F.validate({"b": {"kind": "background", "setup": SETUP, "background": {"name": "a b"}}})["b"]
    assert not r["ok"] and any("background.name" in e for e in r["errors"])


# --------------------------------------------------------------------------------------------- native maps



def test_native_map_matches_points():
    res = {}
    for eng in ("points", "native"):
        st = run_inline(_flake_map(eng))
        res[eng] = st["studies"]["m"]
        assert res[eng]["reliable"] and res[eng]["points_measured"] == 15
    g = {e: json.loads(Path(r["map"]["files"]["json"]).read_text())["grids"]["G.position_cm1"][0]
         for e, r in res.items()}
    found = {e: [[v is not None for v in row] for row in g[e]] for e in g}
    assert found["points"] == found["native"]                  # the same points see graphene
    assert res["native"]["map"]["summary"]["G"]["position_cm1"]["mean"] == pytest.approx(1585, abs=1)


def test_native_map_operator_stop():
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_operator_stop_after").write_text("0")
    st = run_inline(_flake_map("native"))
    assert st["stopped_by"] == "operator" and not st["studies"]["m"]["ok"]


def test_native_map_validation_and_auto():
    r = F.validate({"m": {"kind": "map", "setup": SETUP, "acquire": {"range_cm1": [100, 3000]},
                          "map": {"x_um": [0, 1, 1], "engine": "native"}}})["m"]
    assert not r["ok"] and any("one detector window" in e for e in r["errors"])
    r = F.validate({"m": {"kind": "map", "setup": SETUP, "acquire": {"center_cm1": 520},
                          "map": {"x_um": [0, 1, 1], "swift": True}}})["m"]
    assert not r["ok"] and any("swift" in e for e in r["errors"])
    big = {"kind": "map", "acquire": {"center_cm1": 520}, "map": {"x_um": [0, 19, 1], "y_um": [0, 19, 1]}}
    assert plan.map_engine(big, P.load()) == "native"
    assert plan.map_engine(dict(big, focus={"autofocus": "laser", "every": 10}), P.load()) == "points"


def test_calibration_belongs_to_one_laser_and_grating():
    """2026-11-23, 637.75 nm: after AutoCalibration Si was +0.3 cm-1 off with the 1200 grating and +3.1 with the
    2400. A calibration check is kept per laser and grating; spectra say what the last check of their pair found;
    the result and LabSpec's prompts name the pair. And each study says where its time went."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_xshift").write_text("3.0,1.0")
    si = {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": SETUP},
                     "s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
                           "acquire": {"center_cm1": 520}, "process": si},
                     "o": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": {**SETUP, "grating": 1200},
                           "acquire": {"center_cm1": 520}, "process": si}})
    c = st["studies"]["c"]
    assert c["calibration"]["applies_to"]["key"].startswith("532@1800@") and "1800 gr/mm grating with 532 nm" in \
        c["calibration"]["applies_to"]["what"]
    assert any("for the 1800 gr/mm grating with 532 nm" in u for u in c["unreliable_because"])
    assert c["calibration"]["outcome"].startswith("out of tolerance (+3.0") and not c["calibration"].get("corrected")
    s, o = st["studies"]["s"], st["studies"]["o"]
    assert s["checks"]["zero"]["offset_cm1"] == pytest.approx(3.0, abs=0.3)
    assert any("last calibration check for the 1800 gr/mm grating with 532 nm" in w for w in s["warnings"])
    assert o["checks"]["zero"]["offset_cm1"] is None and \
        any(k_.startswith("532@1800@") for k_ in o["checks"]["zero"]["other_set_ups"])
    assert s["checks"]["zero"]["key"].startswith("532@1800@x100")      # the full key (Nicola, 2026-11-27)
    assert any("no calibration check yet for the 1200 gr/mm grating" in w for w in o["warnings"])
    t = s["timing"]
    assert t["bridge_commands"]["acquire"]["n"] == 1 and "t_until_data_s" in t["acquire_phases_s"]
    assert "t_settle_s" in t["acquire_phases_s"] and t["shutter"] == "auto"
    assert t["overhead_s"] == pytest.approx(t["total_s"] - t["exposure_s"], abs=0.02)
    assert t["operator_s"] == 0 and "operator" in s["seconds"]          # the simulator answers at once
    from labspec_translator import runner
    tm = runner.timing([{"verb": "confirm", "s": 6.0},
                        {"verb": "acquire", "s": 49.7, "t_acq_call_s": 49.5, "t_acquire_total_s": 49.7,
                         "shutter": "auto", "settle_acq": True},
                        {"verb": "acquire", "s": 23.0, "t_settle_s": 4.0,
                         "t_acq_call_s": 0.1, "shutter": "auto",
                         "t_motors_after_s": 18.0, "t_acquire_total_s": 22.5}],
                       [{"exposure_s": 1, "accumulations": 1}], 80.0)
    assert tm["operator_s"] == 6.0 and tm["overhead_s"] == 73.0 and tm["acquire_handoff_s"] == 0.5
    assert tm["acquire_phases_s"]["t_settle_s"] == 53.7 and tm["acquire_phases_s"]["t_acq_call_s"] == 0.1
    assert tm["shutter"] == "auto"


def test_laser_off_shutter_is_read_back_and_checked(tmp_path):
    """2026-11-23 (safety): a laser_off 'shutter' background kept 86 % of the Si signal. The bridge now moves the
    shutter by its label (Off), reads it back before and during the acquisition, cancels if LabSpec opens it, and a
    background with Raman lines while the shutter was trusted is not stored."""
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    setup = dict(SETUP, grating=1800)
    bg = {"kind": "background", "sample": {"name": "Si"}, "setup": setup,
          "acquire": {"center_cm1": 520, "exposure_s": 1}, "background": {"name": "shut", "laser_off": "shutter"}}
    st = run_inline({"b": bg})
    r = st["studies"]["b"]
    assert r["reliable"] and r["laser_shutter"]["shutter_closed_label"] == "Off" and r["background"].get("stored", True)
    assert r["laser_shutter"]["during_checked"] is True and r["laser_shutter"]["reads"] > 1
    # LabSpec's Acq holds the bridge until the spectrum is taken: no read during it, and the result says so
    (bdir / "sim_acq_holds").write_text("1")
    st = run_inline({"b": dict(bg, background={"name": "shut1", "laser_off": "shutter"})})
    r = st["studies"]["b"]
    assert r["laser_shutter"]["during_checked"] is False and "verification on Si" in r["laser_shutter"]["during_note"]
    assert not any("could not read the laser shutter" in w for w in r["warnings"])     # verified: a note, no warning
    warns: list = []
    rep = runner.shutter_report({"t_acq_call_s": 17.46, "t_until_data_s": 0.05, "shutter_reads": 1}, warns)
    assert rep["during_checked"] is False and any("could not read the laser shutter" in w for w in warns)
    (bdir / "sim_acq_holds").unlink()
    # lines that survive spike removal with a verified shutter: said (lamp, room light?), not taken for the laser
    # (2026-11-23: noise 'lines' of a few counts at nine different places in three backgrounds) only lines above
    # checks.background_line_min_counts that recur in another background are warned about
    (bdir / "sim_shutter_ignored").write_text("1")            # reads Off, beam still passes: the Si line is there
    st = run_inline({"b": dict(bg, background={"name": "shut2", "laser_off": "shutter"})})
    r = st["studies"]["b"]
    nl = r["narrow_lines"]
    assert nl["above_min"] and not nl["recurring"] and not any("recur" in w for w in r["warnings"])
    st = run_inline({"b": dict(bg, background={"name": "shut2b", "laser_off": "shutter"})})
    r = st["studies"]["b"]
    assert r["narrow_lines"]["recurring"] and any("recur in earlier backgrounds" in w and "shutter-verify again" in w
                                                  for w in r["warnings"])
    (bdir / "sim_shutter_ignored").unlink()
    (bdir / "sim_shutter_reopens").write_text("1")            # LabSpec opens it during the acquisition
    st = run_inline({"b": dict(bg, background={"name": "shut3", "laser_off": "shutter"})})
    assert "LabSpec opened it" in st["studies"]["b"]["why"]
    (bdir / "sim_shutter_reopens").unlink()
    # the diagnostic: five moves, each read back and asked; LabSpec's mode and the shutter put back
    t = api.shutter_test()
    assert t["ok"] and len(t["steps"]) == 5 and t["steps"][2]["read_label"] == "Off" and "verdict" in t
    text = api.compose_vbs(bdir, config.home())["ls6t_bridge.vbs"]
    assert "LabSpec.MoveMotor shutter, 0, lab, LS_MOTOR_STRING" in text and "ShutterOpened()" in text
    assert 'LabSpec.MoveMotor shutter, 0, "", LS_MOTOR_VALUE' not in text.split("Function ShutterTo")[0]


def test_labspec_auto_exposure_does_not_replace_the_exposure_asked():
    """2026-11-23: with LabSpec's AutoExposure on, 2 s asked ran 15 s while ls6t reported 2 s. The bridge switches it
    off for a fixed exposure; the exposure reported is LabSpec's own; if LabSpec still used another, the study stops."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_autoexposure").write_text("1")
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 2}}
    # with switch_off false the bridge only reads AE: LabSpec's AE wins, ls6t stops
    P.save(dict(P.load(), autoexposure={"switch_off": False}))
    st = run_inline({"s": sp})
    assert not st["studies"]["s"]["ok"] and "instead of the 2 s asked" in st["studies"]["s"]["why"]
    P.save(dict(P.load(), autoexposure={"switch_off": True}))      # the default since T3.19 passed
    st = run_inline({"s": sp})
    s = st["studies"]["s"]
    assert s["reliable"] and s["spectra"][0]["exposure_s"] == 2
    ae = s["auto_exposure"]                                          # the pass, visible in the result
    assert ae["on_before"] and ae["switched_off"] and ae["off_during"] and ae["restored"] and ae["all_restored"]
    assert s["spectra"][0]["auto_exposure"]["after"] == 1
    (bdir / "sim_ae_sticky").write_text("1")
    st = run_inline({"s": sp})
    s = st["studies"]["s"]
    assert not s["ok"] and "instead of the 2 s asked" in s["why"] and "AutoExposure" in s["why"]
    # the bridge reaches it through LabSpec's Template (6.8.1 help: SET_VALUE 3, GET_VALUE 4, "AutoExposure")
    text = api.compose_vbs(bdir, config.home())["ls6t_bridge.vbs"]
    assert 'LabSpec.Template(LS_TEMPLATE_GET_VALUE, name, v)' in text and "Const LS_TEMPLATE_SET_VALUE = 3" in text
    assert 'TplSet("AutoExposure", aeOff, res, "ae_set")' in text and "PutValue 0, aeN" not in text
    assert "gTplTest = TplTest()" in text and "Const LS_TEMPLATE_TEST = 8" in text      # the plugin, at start
    assert "autoexposure=1" in api.instrument("status")["ping"]["template_test"]


def test_shutter_used_only_once_shown_to_block_on_si(tmp_path):
    """Nicola's suggestion (2026-11-23): the narrow-line check cannot protect samples without sharp lines, so
    laser_off 'shutter' (and laser_on, snapshots with the laser) needs a passed spectral test on Si: a record per
    laser, refused when missing, too old, for another motor or way of moving it, or another shutter revision."""
    import time as _t
    from labspec_translator import shutter as SH
    sim = S.ensure(config.active_bridge_dir())
    b = bridge.Bridge()
    b.call("discover", timeout_s=10, out=str(tmp_path / "dump.txt"))
    prof, _ = P.import_discovery(P.read_text(tmp_path / "dump.txt"))
    prof["motors"]["laser_shutter"] = prof["laser_shutter_candidate"]
    prof["shutter"]["max_leak_frac"] = 0.05        # the simulator's Si line is too weak to see a 0.1 % leak
    P.save(prof)
    # the rule, with the XploRA's numbers (2026-11-23): 0.04 % left, seen (SNR 14.8) but under the 0.1 % limit
    v = api.leak_verdict({"si_signal_cps": 1185.4}, {"si_signal_cps": 0.494, "noise_cps": 0.033, "snr": 14.8}, 5.0, 0.001)
    assert v["status"] == "blocked" and v["leak_measurable"] and v["leak_frac"] == pytest.approx(0.000417, abs=1e-5)
    assert api._pct(v["leak_frac"]) == "0.042 %"
    assert api.leak_verdict({"si_signal_cps": 100}, {"si_signal_cps": 86, "noise_cps": 1, "snr": 86}, 5, 0.001)[
        "status"] == "leak"
    assert api.leak_verdict({"si_signal_cps": 50}, {"si_signal_cps": 0.1, "noise_cps": 1, "snr": 0.1}, 5, 0.001)[
        "status"] == "not_conclusive"
    bg = {"kind": "background", "sample": {"name": "lamp"}, "setup": SETUP,
          "acquire": {"center_cm1": 520, "exposure_s": 1}, "background": {"name": "g", "laser_off": "shutter"}}
    v = api.validate({"b": bg})["b"]
    assert not v["ok"] and any("has not been shown to block the 532 nm laser" in e and "shutter-verify" in e
                               for e in v["errors"])
    assert "has not been shown" in api.laser(True, 5)["error"]
    # unverified: a background without laser_off defaults to the operator blocking it by hand
    assert plan.cutoff_params({"kind": "cutoff", "setup": SETUP}, P.load())["laser_off"] == "operator"
    # at 1 % and 1 s the simulated line is too weak to tell a 5 % leak: not conclusive
    r = api.shutter_verify(1.0)
    assert not r["ok"] and "not conclusive" in r["error"] and not SH.records()
    api.bridge_call("move", {"motor": "Filter", "mode": "label", "value": "10%"})
    # the beam passes although the shutter reads Off: the verification fails and writes nothing
    (config.active_bridge_dir() / "sim_shutter_ignored").write_text("1")
    r = api.shutter_verify()
    assert not r["ok"] and r["blocked"] is False and "NOT BLOCKED" in r["error"] and not SH.records()
    (config.active_bridge_dir() / "sim_shutter_ignored").unlink()
    r = api.shutter_verify()
    assert r["ok"] and r["sensitivity"] <= 0.05 and r["record"]["laser_nm"] == 532, r.get("error")
    assert r["record"]["leak_frac"] <= 0.05 and "reference_cps" in r["record"]
    # judged on the worst of several closed spectra; the failures before this pass are in the record (2026-11-23)
    assert len(r["closed"]) == 3 and r["worst_leak_frac"] == max(r["leak_fracs"])
    assert r["record"]["failed_attempts_before"] == 2 and "earlier attempt" in r["note"]
    assert [a["status"] for a in r["record"]["attempts"]][-3:] == ["not_conclusive", "leak", "blocked"]
    # the burst check: one more closed spectrum of another exposure, counts per acquisition compared
    # the set-up asked for is set first (Nicola, 2026-11-27: asked for 532, it verified the selected 637.75)
    api.set_instrument({"laser_nm": 637.75, "filter": "10%"})
    r3 = api.shutter_verify(setup={"laser_nm": 532, "filter": "10%"})
    assert r3["ok"] and r3["laser_nm"] == 532 and r3.get("set_first"), r3.get("error")
    # a leak in the 30 days before a pass: a shorter approval (637.75: 0.38 % on 11-23, passed on 11-27)
    assert r3["record"]["recent_leaks"] and SH.max_days(P.load(), r3["record"]) == SH.MAX_DAYS_AFTER_LEAK
    assert api.instrument("shutter-verify", setup={"laser_nm": 532, "filter": "10%"})["ok"]     # the hyphen too
    r2 = api.shutter_verify(2.0, 2, 8.0)
    assert r2["ok"] and len(r2["closed"]) == 3 and r2["burst_check"]["exposure_ratio"] == pytest.approx(4)
    assert r2["record"]["failed_attempts_before"] == 0
    assert r["closed"][0]["laser_shutter"]["during_checked"] is True
    assert api.validate({"b": bg})["b"]["ok"]
    assert SH.gate(P.load(), 637.75) and "637.75 nm" in SH.gate(P.load(), 637.75)     # per laser
    # another way of moving it, or too old: verify again
    prof = P.load()
    prof["shutter"]["by"] = "value"
    assert "moved by label" in SH.gate(prof, 532)
    rec = SH.records()["532"]
    SH.record(dict(rec, time=_t.time() - 40 * 86400))
    assert "days ago" in SH.gate(P.load(), 532)
    SH.record(dict(rec, rev=SH.REV - 1))
    assert "shutter handling has changed" in SH.gate(P.load(), 532)
    r = api.start({"b": bg}, inline=True)
    assert not r["ok"] and "shutter handling has changed" in r["errors"]["b"][0]
    # and at run time, should validation be bypassed
    with pytest.raises(runner.Stop):
        runner._shutter_gate(P.load(), 532)
    del sim


def test_spectra_at_the_same_spot_must_agree():
    """2026-11-23 (serious): in a request only the first spectrum was right; points 1-4 at the same spot had Si 8 cm-1
    low and 2.5 x broader, and nothing in LabSpec's records showed it. ls6t now compares repeated spectra at the same
    spot with the first (unreliable when they disagree), records what the bridge read around each Acq
    (optics_check) and can pause after each spectrum (timing.acquire_settle_s)."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    st0 = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 1},
           "points": [{}, {}, {}], "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    st = run_inline({"s": st0})
    s = st["studies"]["s"]
    assert s["reliable"] and not s["checks"]["same_spot"]["disagree"]
    (bdir / "sim_shift_after_first").write_text("1")
    st = run_inline({"s": st0})
    s = st["studies"]["s"]
    ss = s["checks"]["same_spot"]
    assert [b["point"] for b in ss["disagree"]] == [1, 2] and ss["disagree"][0]["shift_cm1"] == pytest.approx(-8.7, abs=0.5)
    assert not s["reliable"] and any("disagree with point 0" in u for u in s["unreliable_because"])
    text = api.compose_vbs(bdir, config.home())["ls6t_bridge.vbs"]
    assert 'res("spectro_after_acq_call") = MotorValue(mspec)' in text and 'GetP(cmd, "settle_s", "0")' in text


def test_laser_mode_hop_is_seen_and_corrected_with_the_laser_line():
    """2026-11-23: the 637.75 nm laser hopped after the first spectrum of a request (laser line -4.6 -> -12 cm-1, Si
    520.2 -> 512.4, their difference constant). With the laser line in the window ls6t fits it in every spectrum,
    flags a jump, and with laser_reference 'correct' shifts each spectrum back; warmup_s puts a discarded
    acquisition first."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    st0 = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 250, "exposure_s": 1}, "points": [{}, {}, {}],
           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    (bdir / "sim_shift_after_first").write_text("1")
    st = run_inline({"s": st0})
    s = st["studies"]["s"]
    ll = s["checks"]["laser_line"]
    assert [j["point"] for j in ll["jumps"]] == [1] and ll["jumps"][0]["moved_cm1"] == pytest.approx(-8.7, abs=0.6)
    assert not ll["jumps"][0]["after_spectrometer_move"] and "did not move" in ll["jumps"][0]["what"]
    assert ll["points_after_a_jump"] == [1, 2] and ll["jumps"][0]["confirmed_by_peaks"] == pytest.approx(-8.7, abs=0.6)
    assert not s["reliable"] and any("the laser line jumped" in u and "it sat at" in u
                                     for u in s["unreliable_because"]), s["unreliable_because"]
    sim = S.ensure(bdir)
    sim._shift_armed = False                                    # a new 'first spectrum'
    st = run_inline({"s": dict(st0, acquire=dict(st0["acquire"], laser_reference="correct"))})
    s = st["studies"]["s"]
    pos = [p["peaks"][0]["position_cm1"] for p in s["spectra"]]
    assert max(pos) - min(pos) < 1.0, pos                       # corrected: Si where point 0 had it
    assert any("the laser line jumped" in w and "followed (acquire.laser_reference 'correct') at point(s) 1-2" in w
               for w in s["warnings"]), s["warnings"]
    assert not s["checks"]["same_spot"]["disagree"]
    # a warm-up acquisition first: the hop happens there, the measured spectra agree
    sim._shift_armed = False
    st = run_inline({"s": dict(st0, acquire=dict(st0["acquire"], warmup_s=1))})
    s = st["studies"]["s"]
    assert s["warmup"]["ok"] and not s["checks"]["laser_line"]["jumps"] and not s["checks"]["same_spot"]["disagree"]
    assert not F.validate({"x": dict(st0, acquire=dict(st0["acquire"], laser_reference="maybe"))})["x"]["ok"]
    # each peak also from the spectrum's own laser line
    assert s["spectra"][0]["peaks"][0]["from_laser_line_cm1"] == pytest.approx(520.7, abs=1.0)
    # a laser known to change between acquisitions: multi-spectrum studies refused unless corrected (2026-11-23)
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk]["unstable_multi"] = True
    P.save(prof)
    v = F.validate({"x": st0})["x"]
    assert not v["ok"] and any("unstable_multi" in e for e in v["errors"])
    assert F.validate({"x": dict(st0, acquire=dict(st0["acquire"], laser_reference="correct"))})["x"]["ok"]
    assert F.validate({"x": dict(st0, points=[{}])})["x"]["ok"]                 # one spectrum: fine
    # a pause between spectra for that laser fixes it (2026-11-23: 5 s held the 637.75 nm laser), and is counted
    t0 = plan.estimate(st0, prof)["seconds"]["total"]
    prof["lasers"][lk]["settle_s"] = 5
    P.save(prof)
    assert F.validate({"x": st0})["x"]["ok"]
    assert plan.estimate(st0, P.load())["seconds"]["total"] == pytest.approx(t0 + 2 * 5, abs=0.5)
    assert plan.settle_s(P.load(), 532) == 5 and plan.settle_s(P.load(), 785) == 0     # that laser only
    nat = {"kind": "map", "sample": {"name": "x"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 1},
           "map": {"x_um": [0, 2, 1], "y_um": [0, 0, 1], "engine": "native"}}
    v = F.validate({"m": nat})["m"]
    assert not v["ok"] and any("map engine cannot pause" in e for e in v["errors"])
    prof["lasers"][lk]["settle_s"] = 0
    prof["lasers"][lk]["unstable_multi"] = "warn"
    P.save(prof)
    v = F.validate({"x": st0})["x"]
    assert v["ok"] and any("unstable_multi" in w for w in v["warnings"])
    prof["lasers"][lk]["unstable_multi"] = False
    P.save(prof)
    # 'correct' without the laser line in the window: said
    st = run_inline({"s": dict(st0, acquire={"center_cm1": 520, "exposure_s": 1, "laser_reference": "correct"},
                               setup=SETUP)})
    assert any("no laser line was found" in u for u in st["studies"]["s"]["unreliable_because"])
    # the diagnostic: the start-of-request status read before every spectrum
    n0 = s["timing"]["bridge_commands"]["status"]["n"]
    P.save(dict(P.load(), timing=dict(P.load()["timing"], status_before_each=True)))
    st = run_inline({"s": st0})
    assert st["studies"]["s"]["timing"]["bridge_commands"]["status"]["n"] == n0 + 2


def test_shutter_held_open_across_spectra(tmp_path):
    """HORIBA's mapping scripts (StandardMapping / SWIFTMapping XploRA.vbs) set ShutterMode manual and open the laser
    shutter for the whole map. acquire.shutter 'hold' does the same for a study's spectra: the 637.75 nm laser
    changed mode when LabSpec closed and opened the shutter around each spectrum (2026-11-23). Needs the verified
    shutter; released after the spectra (and by the bridge at a halt, another command, or max_s)."""
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    st0 = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 1},
           "points": [{}, {}, {}], "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    (bdir / "sim_shift_after_first").write_text("1")
    sim._shift_armed = False
    st = run_inline({"s": dict(st0, acquire=dict(st0["acquire"], shutter="auto"))})
    assert st["studies"]["s"]["checks"]["same_spot"]["disagree"]            # LabSpec's shutter per spectrum: hop
    assert st["studies"]["s"]["timing"]["shutter"] == "auto"
    # verified laser defaults to holding the shutter open when hold_shutter is unset
    sim._shift_armed = False
    st_def = run_inline({"s": st0})
    s_def = st_def["studies"]["s"]
    assert s_def["reliable"] and not s_def["checks"]["same_spot"]["disagree"], s_def["unreliable_because"]
    assert s_def["shutter_hold"]["held"] and s_def["timing"]["shutter"] == "held"
    prof = P.load()
    lk0 = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk0]["hold_shutter"] = False
    P.save(prof)
    assert not plan.hold_shutter(st0, P.load(), 532)
    prof["lasers"][lk0]["hold_shutter"] = None
    P.save(prof)
    sim._shift_armed = False
    st = run_inline({"s": dict(st0, acquire=dict(st0["acquire"], shutter="hold"))})
    s = st["studies"]["s"]
    assert s["reliable"] and not s["checks"]["same_spot"]["disagree"], s["unreliable_because"]
    assert s["shutter_hold"]["held"] and s["shutter_hold"]["released"] and not sim.held
    assert s["shutter_hold"]["times_held"] == 1 and s["timing"]["shutter"] == "held"
    # every kind that acquires: a filters study holds too (2026-11-23: it was not held and read 0.54 x low)
    st = run_inline({"f": {"kind": "filters", "sample": {"name": "Si"}, "setup": {"laser_nm": 532, "grating": 1800,
                                                                                 "objective": "x100"},
                           "acquire": {"shutter": "hold"}, "filters": {"exposure_s": 0.2, "max_exposure_s": 5}}})
    f = st["studies"]["f"]
    assert f["shutter_hold"]["held"] and f["shutter_hold"]["released"] and f["shutter_hold"]["times_held"] == 1
    assert not sim.held
    # the laser's own setting, and refused without a verified shutter
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk]["hold_shutter"] = True
    prof["lasers"][lk]["unstable_multi"] = True
    P.save(prof)
    assert plan.hold_shutter(st0, P.load(), 532) and F.validate({"s": st0})["s"]["ok"]
    nat = {"kind": "map", "sample": {"name": "x"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 1},
           "map": {"x_um": [0, 2, 1], "y_um": [0, 0, 1], "engine": "native"}}
    assert F.validate({"m": nat})["m"]["ok"]                   # LabSpec's own map, held as HORIBA's scripts do
    from labspec_translator import shutter as SH
    store_file = SH.store.path(SH.FILE)
    store_file.unlink()
    v = F.validate({"s": st0})["s"]
    assert not v["ok"] and any("acquire.shutter 'hold'" in e for e in v["errors"])
    text = api.compose_vbs(bdir, config.home())["ls6t_bridge.vbs"]
    assert "Sub VShutterHold(cmd, res)" in text and 'HoldRelease "bridge stopped"' in text


def test_expired_shutter_approval_warns_on_hold_fallback(tmp_path):
    """When hold_shutter is left at its None default and a laser's shutter approval expires (e.g. 7 days after a
    recent leak), hold falls back to 'auto' with an explicit warning in validation and in the study result; a
    never-verified laser or an explicit shutter 'auto' / hold_shutter False does not emit that warning."""
    import time as _t
    from labspec_translator import shutter as SH
    _profile_with_shutter(tmp_path)
    S.ensure(config.active_bridge_dir())
    st0 = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
           "acquire": {"center_cm1": 520, "exposure_s": 0.2}}
    rec = SH.records()["532"]
    # 8 days old with a recent leak -> exceeds 7-day post-leak limit
    SH.record(dict(rec, time=_t.time() - 8 * 86400, recent_leaks=[{"date": "2026-11-23"}]))
    assert not plan.hold_shutter(st0, P.load(), 532)
    v = F.validate({"s": st0})["s"]
    assert v["ok"] and any("shutter will not be held (auto)" in w and "expired" in w for w in v["warnings"]), v["warnings"]
    # explicit 'auto' or hold_shutter=False: no fallback warning
    v_auto = F.validate({"s": dict(st0, acquire=dict(st0["acquire"], shutter="auto"))})["s"]
    assert v_auto["ok"] and not any("shutter will not be held (auto)" in w for w in v_auto["warnings"])
    prof = P.load()
    lk = next(k for k, v_ in prof["lasers"].items() if abs(v_["nm"] - 532) < 1)
    prof["lasers"][lk]["hold_shutter"] = False
    P.save(prof)
    assert not any("shutter will not be held (auto)" in w for w in F.validate({"s": st0})["s"]["warnings"])
    prof["lasers"][lk]["hold_shutter"] = None
    P.save(prof)
    # runtime result carries the warning and timing.shutter == 'auto'
    s = run_inline({"s": st0})["studies"]["s"]
    assert s["timing"]["shutter"] == "auto"
    assert any("shutter will not be held (auto)" in w and "expired" in w for w in s["warnings"]), s["warnings"]
    # study without setup.laser_nm (uses currently selected laser): no warning at validation, warned at run time
    st_nolaser = dict(st0, setup={k: v_ for k, v_ in SETUP.items() if k != "laser_nm"})
    v_nl = F.validate({"s": st_nolaser})["s"]
    assert v_nl["ok"] and not any("shutter will not be held (auto)" in w for w in v_nl["warnings"])
    s_nl = run_inline({"s": st_nolaser})["studies"]["s"]
    assert s_nl["timing"]["shutter"] == "auto"
    assert any("shutter will not be held (auto)" in w and "expired" in w for w in s_nl["warnings"]), s_nl["warnings"]
    # never-verified laser: no expired-fallback warning
    SH.store.path(SH.FILE).unlink()
    v_never = F.validate({"s": st0})["s"]
    assert v_never["ok"] and not any("shutter will not be held (auto)" in w for w in v_never["warnings"])


def test_series_hold_native_and_estimate():
    """2026-11-23 on the first series with 637.75 nm: spectra 5 s apart need no held shutter (the laser recovers in
    its settle_s), the estimate shows the waits, and series spectra are saved as .l6s too."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk].update(hold_shutter=True, settle_s=5)
    P.save(prof)
    ser = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
           "acquire": {"center_cm1": 520, "exposure_s": 1}, "series": {"count": 3, "interval_s": 12}}
    busy = plan.acquire_seconds(ser, P.load(), plan.acq_range(ser, P.load(), 532))
    assert not plan.hold_shutter(ser, P.load(), 532)            # 12 s apart: the gap >= 5 s: LabSpec's own shutter
    # 6 s apart with 1 s exposures leaves less than 5 s once LabSpec's overheads count (2026-11-24): held
    assert plan.hold_shutter(dict(ser, series={"count": 3, "interval_s": busy + 4}), P.load(), 532)
    fast = dict(ser, series={"count": 3, "interval_s": 2})
    assert plan.hold_shutter(fast, P.load(), 532)               # 1 s apart: held
    assert plan.hold_shutter(dict(ser, acquire=dict(ser["acquire"], shutter="hold")), P.load(), 532)
    e = plan.estimate(ser, P.load())["seconds"]
    assert e["series_waits"] > 0
    # a laser that drifts after its shutter opens (mode_hops): held even with the gap, one wait at the start; a
    # sample marked sensitive keeps the beam off, with a warning (T9.46, 2 Dec: laser line broad at 9 of 20)
    prof["lasers"][lk].update(mode_hops=True)
    P.save(prof)
    assert plan.hold_shutter(ser, P.load(), 532) and plan.series_beam_off_warning(ser, P.load(), 532) is None
    sens = dict(ser, sample={"name": "cells", "sensitive": True})
    assert not plan.hold_shutter(sens, P.load(), 532)
    v = api.validate({"s": sens})["s"]
    assert any("the beam is off between the series' spectra (the sample is marked sensitive)" in w
               for w in v["warnings"]), v["warnings"]
    auto = dict(ser, acquire=dict(ser["acquire"], shutter="auto"))
    assert "acquire.shutter 'auto'" in plan.series_beam_off_warning(auto, P.load(), 532)
    prof["lasers"][lk].update(mode_hops=False)
    prof["lasers"][lk].update(hold_shutter=False, settle_s=0)
    P.save(prof)
    st = run_inline({"s": dict(ser, series={"count": 2, "interval_s": 1})})
    s = st["studies"]["s"]
    assert all(p_.get("native", "").endswith(".l6s") and Path(p_["native"]).exists() for p_ in s["spectra"])


def test_grating_move_must_arrive():
    """2026-11-23: a move 1200 -> 2400 read 1800 for 1.5 s, was taken as settled, and the study ran on the 1800. The
    grating is now read until it is the one asked, moved once more if not, and the study stops if it still is not."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=2400),
          "acquire": {"center_cm1": 520, "exposure_s": 1}}
    (bdir / "sim_grating_stuck_once").write_text("2400:1800")
    st = run_inline({"s": sp})
    s = st["studies"]["s"]
    moves = [m for m in s["setup"]["moves"] if m["motor"] == "Grating"]
    assert s["reliable"] and moves[-1].get("retry") and moves[-1]["ok"] and s["instrument"]["grating"] == 2400
    assert s["checks"]["setup"]["pass"]           # the retry arrived (2026-11-24: pass false although it did)
    (bdir / "sim_grating_stuck").write_text("2400:1800")
    api.instrument("set", setup={"grating": 1200})
    st = run_inline({"s": sp})
    assert not st["studies"]["s"]["ok"] and "did not reach 2400" in st["studies"]["s"]["why"]
    assert runner.move_extra(P.load(), "Grating").get("until_target") == 1


def test_grating_refused_after_785_is_retried_after_reselecting_the_laser():
    """2026-11-23: after a scripted visit to 785 nm, LabSpec took 1800 for every move to 2400, also once back on
    637.75 nm. ls6t selects the laser once more and moves the grating again (in set and in a study's set-up)."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_locks_grating").write_text("1")
    for setup in ({"grating": 2400}, {"laser_nm": 785}, {"grating": 1200}, {"laser_nm": 532}):
        api.instrument("set", setup=setup)
    r = api.instrument("set", setup={"grating": 2400})
    g = [d for d in r["moves"] if d["set"] == "grating"][0]
    tried = g["retried_after_laser_reselect"]
    assert g["ok"] and tried[0]["reselect"]["laser_nm"] == 532 and tried[0]["ok"] and len(tried) == 1
    api.instrument("set", setup={"laser_nm": 785})
    api.instrument("set", setup={"grating": 1200, "laser_nm": 532})
    st = run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=2400),
                           "acquire": {"center_cm1": 520, "exposure_s": 1}}})
    assert st["studies"]["s"]["instrument"]["grating"] == 2400

    # LabSpec keeps refusing (only a bridge restart helps): the laser again, then through another laser and back,
    # then the study stops with what to do
    (bdir / "sim_laser_locks_grating").write_text("never")
    api.instrument("set", setup={"laser_nm": 785})
    api.instrument("set", setup={"grating": 1200, "laser_nm": 532})
    r = api.instrument("set", setup={"grating": 2400})
    g = [d for d in r["moves"] if d["set"] == "grating"][0]
    tried = g["retried_after_laser_reselect"]
    assert not g["ok"] and len(tried) == 2 and tried[1]["reselect"]["via"] and "restart" in g["error"]
    st = run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=2400),
                           "acquire": {"center_cm1": 520, "exposure_s": 1}}})
    assert not st["studies"]["s"]["ok"] and "end-bridge" in st["studies"]["s"]["why"]


def test_calibration_window_scales_with_the_grating_and_frame_is_optional():
    """2026-11-23: with the 600 gr/mm the Si line (FWHM 13) sat at the edge of the 30 cm-1 window and the calibration
    was not trusted; and each calibration of a batch took a video frame first (17-20 s)."""
    assert runner.calibration_window({}, 1800, 1) == 30 and runner.calibration_window({}, 600, 1) == 60
    assert runner.calibration_window({}, 300, 1) == 90
    assert runner.calibration_window({"calibration": {"window_cm1": 45}}, 600, 1) == 45
    assert not F.validate({"c": {"kind": "calibration", "setup": SETUP, "calibration": {"window_cm1": 1}}})["c"]["ok"]
    S.ensure(config.active_bridge_dir())
    P.save(dict(P.load(), calibration=dict(P.load()["calibration"], video_before=False)))
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
                           "acquire": {"exposure_s": 1}}})
    c = st["studies"]["c"]
    assert "video" not in c or not c.get("video")
    assert c["calibration"]["trusted"] and c["calibration"]["lines"][0]["measured_cm1"] is not None


def test_live_map_view_uses_mapex_like_horiba():
    """2026-11-23: LabSpec's Map() returned E_FAIL for the live view (its From / To were 0 - 0). A map of known size
    now goes through MapEx, as HORIBA's map macro does (index = iy * SizeX + ix)."""
    sim = S.ensure(config.active_bridge_dir())
    mp = {"m": {"kind": "map", "sample": {"name": "Si"}, "setup": SETUP,
                "acquire": {"center_cm1": 520, "exposure_s": 0.2},
                "map": {"x_um": [0, 4, 2], "y_um": [0, 2, 2], "engine": "points"}}}
    # off when the profile says so (it was off by default after the 2026-11-24 crash; on again from .24.8)
    P.save(dict(P.load(), display={"live_view": False}))
    sim.views.clear()
    run_inline(mp)
    assert "m" not in sim.views
    P.save(dict(P.load(), display={"live_view": True}))
    st = run_inline(mp)
    m = st["studies"]["m"]
    assert not any("live view" in w for w in m["warnings"]), m["warnings"]
    v = sim.views["m"]
    assert v["kind"] == "mapex" and v["axis_x"] == "0,2,4" and v["axis_y"] == "0,2"
    assert sorted(int(i) for i in v["index"]) == list(range(6))
    text = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    assert "LabSpec.MapEx(LS_CREATE_MAP, 0, id" in text and "LabSpec.MapEx(LS_ADD_TO_MAP, arr(2), id" in text
    # the axes as declared arrays (a Variant holding an array crashed LabSpec in MapEx, 2026-11-24), units "um"
    assert text.count("axA, ayA, labels, units") == 1 and text.count("axA, ayA, _") == 1
    assert 'units(0) = "um"' in text and '"mkm"' not in text.split("Sub VView")[1].split("End Sub")[0]


def test_laser_may_be_on_when_the_bridge_stops_during_a_hold(tmp_path):
    """2026-11-24: LabSpec froze and crashed with the shutter held; ls6t must say the laser may still reach the
    sample. The heartbeat carries shutter_held; diagnose and a request's stop say it first; a display call is never
    made with the shutter held (the bridge lets it go first)."""
    from labspec_translator import bridge as BR
    msg = BR.diagnose({"state": "busy", "verb": "view", "age_s": 300, "shutter_held": "1"}, tmp_path)
    assert msg.startswith("THE LASER MAY STILL REACH THE SAMPLE")
    assert not BR.diagnose({"state": "busy", "verb": "view", "age_s": 300, "shutter_held": "0"}, tmp_path).startswith("THE LASER")
    # the live view keeps the hold (its crash was MapEx's axes, 2026-11-24); a snapshot (video) still releases it
    assert "view" in runner.HOLD_VERBS and "video" not in runner.HOLD_VERBS
    text = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    hv = [l for l in text.splitlines() if l.startswith("Const HOLD_VERBS")][0]
    assert ",view," in hv and ",video," not in hv and 'ts.WriteLine "shutter_held=" & Bit(gHoldOn)' in text
    assert set(runner.HOLD_VERBS) == set(hv.split('"')[1].strip(",").split(","))
    ctx = runner.Ctx(tmp_path, BR.Bridge(config.active_bridge_dir()), P.load())
    ctx.holding = True
    assert ctx._held_warning("no answer").startswith("THE LASER MAY STILL REACH THE SAMPLE")


def test_series_spacing_runner_log_and_laser_defaults():
    """2026-11-24: series spacing reported start to start; every bridge call written to runner.log at once (an empty
    log after a LabSpec crash); the 637.75 nm laser's wavelength drifts, so it can default to laser_reference
    'correct' and give its calibrations a shorter life."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    st = run_inline({"s": {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
                           "acquire": {"center_cm1": 520, "exposure_s": 1}, "series": {"count": 3, "interval_s": 1.5}}})
    s = st["studies"]["s"]
    sp = s["series"]["spacing"]
    assert sp["asked_s"] == 1.5 and sp["mean_s"] == pytest.approx(1.5, abs=0.2) and len(sp["start_to_start_s"]) == 2
    log = (Path(st["request"]) / "runner.log").read_text()
    assert "-> acquire" in log and "<- acquire ok=1" in log
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk].update(laser_reference="correct", calibration_max_age_h=2)
    P.save(prof)
    (bdir / "sim_laser_line").write_text("1")
    st = run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
                           "acquire": {"center_cm1": 250, "exposure_s": 1}}})
    assert st["studies"]["s"]["checks"]["laser_line"]["mode"] == "correct"
    prof["lasers"][lk].update(laser_reference="report", calibration_max_age_h=None)
    P.save(prof)


def test_live_view_never_cycles_the_held_shutter(tmp_path):
    """2026-11-24 on .24.3: with the live view on, every view call released the shutter hold and the next point held
    it again, so the 637.75 nm laser hopped at every point. With the hold, the views are now made after the last
    spectrum (the hold released first); a live map acquires without AUTO_SHOW so the map stays in front."""
    _profile_with_shutter(tmp_path)
    P.save(dict(P.load(), display={"live_view": True}))
    sim = S.ensure(config.active_bridge_dir())
    sim.views.clear()
    mp = {"m": {"kind": "map", "sample": {"name": "Si"}, "setup": SETUP,
                "acquire": {"center_cm1": 520, "exposure_s": 0.2, "shutter": "hold"},
                "map": {"x_um": [0, 4, 2], "y_um": [0, 4, 2], "engine": "points"}}}
    st = run_inline(mp)
    m = st["studies"]["m"]
    assert m["shutter_hold"]["times_held"] == 1 and m["shutter_hold"]["released"], m["shutter_hold"]
    assert sim.views["m"]["n"] == 9 and not any("held" in w for w in m["warnings"])
    log = (Path(st["request"]) / "runner.log").read_text().splitlines()
    views = [l for l in log if "-> view action=create" in l or "-> view action=add" in l]
    assert len(views) == 9 and all("[shutter held]" in l for l in views)      # the map grows while held
    # display.live_view_while_held false: the views after the last spectrum, the hold released first
    P.save(dict(P.load(), display={"live_view": True, "live_view_while_held": False}))
    sim.views.clear()
    st = run_inline(mp)
    log = (Path(st["request"]) / "runner.log").read_text().splitlines()
    views = [l for l in log if "-> view action=create" in l or "-> view action=add" in l]
    assert sim.views["m"]["n"] == 9 and all("[shutter held]" not in l for l in views)
    assert st["studies"]["m"]["shutter_hold"]["times_held"] == 1
    P.save(dict(P.load(), display={"live_view": True}))
    # without the hold the map grows as measured
    sim.views.clear()
    mp["m"]["acquire"]["shutter"] = "auto"
    st = run_inline(mp)
    assert sim.views["m"]["n"] == 9 and "shutter_hold" not in st["studies"]["m"]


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


def test_laser_line_and_stored_correction_do_not_count_the_zero_twice():
    """2026-11-24 (review): with laser_reference 'correct' and a stored correction, each spectrum is brought back to
    the laser line of the correction's calibration, then the correction applies (the stored offset relative to the
    laser line); the result says which was done (checks.zero_correction)."""
    from labspec_translator import xcal
    xcal.clear()
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_xshift").write_text("1.5,1.0")               # the scale reads 1.5 cm-1 high, laser line included
    setup = dict(SETUP, grating=600)
    acq = {"center_cm1": 250, "exposure_s": 1}
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup, "acquire": acq,
                           "calibration": {"adjust": "ls6t", "store": "per_centre"}}})
    stored = st["studies"]["c"]["calibration"]["stored_correction"]
    assert stored["laser_line_cm1"] == pytest.approx(1.5, abs=0.3) and stored["centre_nm"]
    # then the laser moves by 8.7 cm-1 (sim_shift_after_first replaces the scale's error for later spectra)
    (bdir / "sim_xshift").unlink()
    (bdir / "sim_shift_after_first").write_text("1")
    sim._shift_armed = True
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup,
          "acquire": dict(acq, laser_reference="correct"),
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    st = run_inline({"s": sp})
    s = st["studies"]["s"]
    zc = s["checks"]["zero_correction"]
    assert "relative to the laser line" in zc["method"] and zc["stored"]["laser_line_cm1"] == stored["laser_line_cm1"]
    assert s["peaks_by_name"]["Si"]["position_cm1"] == pytest.approx(520.7, abs=0.6)
    # a hop over 3 cm-1 was followed, but the zero there is flagged uncertain (2026-11-24: about 1 cm-1 left)
    # the hop was followed and Si measured what is left (about nothing): its leftover is in the expected uncertainty
    # and the tolerance decides, no blanket "a hop" flag (Nicola, 2026-12-03: one rule)
    pl_ = [p_ for p_ in zc["plateaus"] if p_.get("applied")]
    assert pl_ and pl_[0]["residual_cm1"] is not None and abs(pl_[0]["residual_cm1"]) < 0.5, zc["plateaus"]
    assert not zc.get("uncertain_points") and not s["spectra"][0].get("zero_uncertain")
    assert any("another mode" in w and "expected uncertainty" in w for w in s["warnings"]), s["warnings"]
    assert s["reliable"] == ((s["checks"]["zero"]["correction_used"].get("expected_uncertainty_cm1") or 0) <= 1.0), \
        s["unreliable_because"]
    # report mode (asked: with a laser line in the correction the default is 'anchor', 2026.11.25.13): the stored
    # correction only
    st = run_inline({"s": dict(sp, acquire=dict(acq, laser_reference="report"))})
    assert st["studies"]["s"]["checks"]["zero_correction"]["method"].startswith("the stored correction only")
    (bdir / "sim_shift_after_first").unlink()
    xcal.clear()


def test_shutter_hold_kept_between_studies_with_the_same_laser(tmp_path):
    """2026-11-24: each study took and released its own hold, and the 637.75 nm laser hopped when the shutter closed
    for 5-12 s between studies. The hold is kept into the next study when it holds too, with the same laser; released
    at the end, at a laser change, or at a stop."""
    _profile_with_shutter(tmp_path)
    sim = S.ensure(config.active_bridge_dir())
    sim.hold_count = 0
    one = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
           "acquire": {"center_cm1": 520, "exposure_s": 0.2, "shutter": "hold"}, "points": [{}, {}]}
    other = dict(one, setup=dict(SETUP, laser_nm=785))
    st = run_inline({"a": one, "b": one, "c": other})
    a, b, c = (st["studies"][k]["shutter_hold"] for k in "abc")
    assert a["kept_for_next_study"] and a["released"] == "kept for the next study (same laser)"
    assert b["continued_from_previous_study"] and not b["kept_for_next_study"] and b["released"] is True
    assert c["times_held"] == 1 and not c["continued_from_previous_study"]
    assert sim.hold_count == 2 and not sim.held                 # one hold for a + b, one for c; none left


def test_safety_commands_stay_queued_and_native_map_announces_blocking(tmp_path):
    """2026-11-24: during a native map LabSpec held the bridge; ls6t called it gone after 20 s and its shutter
    release was withdrawn, so the shutter stayed open. A safety command (shutter_hold off, laser off, safe) now stays
    queued for the bridge; the native map announces how long it may block; the bridge releases a hold by itself when
    no command came for idle_s."""
    from labspec_translator.bridge import Bridge, BridgeTimeout
    d = tmp_path / "bridge"
    (d / "inbox").mkdir(parents=True)
    (d / "outbox").mkdir()
    (d / "heartbeat.txt").write_text("state=busy\nverb=map_native\nblocking=map_native\nblocking_allowance_s=600\n")
    b = Bridge(d)
    with pytest.raises(BridgeTimeout, match="left queued"):
        b.call("shutter_hold", timeout_s=0.3, state="off")
    assert len(list((d / "inbox").glob("*.cmd"))) == 1
    with pytest.raises(BridgeTimeout):
        b.call("status", timeout_s=0.3)
    assert len(list((d / "inbox").glob("*.cmd"))) == 1            # an ordinary command is withdrawn
    text = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    nm = text.split("Sub VMapNative")[1].split("End Sub")[0]
    assert 'gBlocking = "map_native"' in nm and "gBlockingS = tmo" in nm
    assert 'HoldRelease "no command for " & gHoldIdleS & " s"' in text and "gLastCmdEnd = Timer" in text


def test_focus_scan_judges_noise_and_says_where_z_was_left():
    """2026-11-24: about 25 counts per step (20 % noise) and a focus was still chosen. Each step now gives its counts
    and SNR, a change with Z under 4 x one step's noise is no focus (Z back to the start), few counts are warned with
    the exposure to use, and the result says where Z was left."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_defocus").write_text("2.3")
    st = run_inline({"f": {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP}})
    f = st["studies"]["f"]["focus"]
    assert f["found"] and f["counts"] and f["snr"][0] and "focus found" in f["z_left_at"]
    weak = {"kind": "focus", "sample": {"name": "Si"}, "setup": dict(SETUP, filter="0.1%"),
            "focus": {"scan": {"exposure_s": 0.02}}}
    st = run_inline({"f": weak})
    r = st["studies"]["f"]
    assert not r["focus"]["found"] and "starting Z" in r["focus"]["z_left_at"]
    assert any("counts per step" in w for w in r["warnings"])
    text = api.compose_vbs(bdir, config.home())["ls6t_bridge.vbs"]
    nm = text.split("Sub VMapNative")[1].split("End Sub")[0]
    assert "LabSpec.Acq mode, tval, 0, 0, 0" in nm and "LabSpec.GetMappingParams mname" in nm


def test_correct_follows_the_laser_lines_steps_not_its_slow_drift():
    """2026-11-24: 'correct' followed every spectrum's laser line, and a slow creep of the line (more than the Raman
    lines moved) dragged Si from 520.52 to 520.00 in a series. 'correct' now follows plateaus (a hop starts a new
    one); 'correct_each' keeps following every spectrum."""
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_laser_line_drift").write_text("0.25")
    st0 = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 250, "exposure_s": 1, "laser_reference": "correct"}, "points": [{}] * 6,
           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    sim._ll_drift_n = -1
    s = run_inline({"s": st0})["studies"]["s"]
    pos = [p["peaks"][0]["position_cm1"] for p in s["spectra"]]
    zc = s["checks"]["zero_correction"]
    assert len(zc["plateaus"]) == 1 and zc["plateaus"][0]["drift_cm1"] == pytest.approx(1.25, abs=0.4), zc
    assert max(pos) - min(pos) < 0.5, pos                              # not dragged by the creep
    sim._ll_drift_n = -1
    s = run_inline({"s": dict(st0, acquire=dict(st0["acquire"], laser_reference="correct_each"))})["studies"]["s"]
    pos_e = [p["peaks"][0]["position_cm1"] for p in s["spectra"]]
    assert pos_e[0] - pos_e[-1] == pytest.approx(1.25, abs=0.4), pos_e     # the old way follows it
    assert "every spectrum" in s["checks"]["zero_correction"]["follows"]
    (bdir / "sim_laser_line_drift").unlink()
    # a hop still starts a new plateau and is corrected
    (bdir / "sim_shift_after_first").write_text("1")
    sim._shift_armed = False
    s = run_inline({"s": dict(st0, points=[{}] * 3)})["studies"]["s"]
    zc = s["checks"]["zero_correction"]
    assert [pl["points"] for pl in zc["plateaus"]] == [[0], [1, 2]], zc
    pos = [p["peaks"][0]["position_cm1"] for p in s["spectra"]]
    assert max(pos) - min(pos) < 1.0, pos
    (bdir / "sim_shift_after_first").unlink()


def test_hold_open_wait_native_map_hold_read_back_and_reopened_hold(tmp_path):
    """2026-11-24: the 637.75 nm laser's first held spectrum had a laser line 9.9 cm-1 wide: the hold waits after
    opening the shutter (lasers.<k>.hold_open_s; by default settle_s, or 5 s for a laser marked mode_hops). HORIBA's
    mapping engine may set the shutter mode itself: the native map's result says whether the hold was still in place,
    as LabSpec read it. A hold the bridge let go between studies is reported as opened again."""
    _profile_with_shutter(tmp_path)
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    assert plan.hold_open_s(prof, 532) == 0.0
    prof["lasers"][lk].update(mode_hops=True)
    P.save(prof)
    assert plan.hold_open_s(P.load(), 532) == plan.OPEN_SETTLE_DEFAULT_S           # any study, a fresh opening
    prof["lasers"][lk].update(settle_s=3.5)
    P.save(prof)
    assert plan.hold_open_s(P.load(), 532) == plan.OPEN_SETTLE_DEFAULT_S           # settle_s does not shorten it
    prof["lasers"][lk].update(hold_open_s=3.5)
    P.save(prof)
    assert plan.hold_open_s(P.load(), 532) == 3.5
    assert plan.hold_open_s(P.load(), 532, "calibration") == plan.OPEN_SETTLE_DEFAULT_S   # never less before one
    sim = S.ensure(config.active_bridge_dir())
    sim.hold_open_waits = 0
    one = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
           "acquire": {"center_cm1": 520, "exposure_s": 0.2, "shutter": "hold"}, "points": [{}, {}]}
    e0 = plan.estimate(dict(one, acquire=dict(one["acquire"], shutter="auto")), P.load())["seconds"]["total"]
    e1 = plan.estimate(one, P.load())["seconds"]["total"]
    assert e1 == pytest.approx(e0 - 3.5 + 3.5, abs=0.5)          # one settle_s less between spectra, one wait more
    st = run_inline({"a": one, "b": one})
    a, b = st["studies"]["a"]["shutter_hold"], st["studies"]["b"]["shutter_hold"]
    assert a["open_wait_s"] == 3.5 and b["continued_from_previous_study"] and sim.hold_open_waits == 1
    # a normal end says so in words (T9.54, 2 Dec: "the bridge, at 'calib_params' ...")
    rb_ = st["studies"]["b"]["shutter_hold"]["released_by"] or ""
    assert "after the stop" not in rb_ and ("end of the spectra" in rb_ or "end of the study" in rb_), rb_
    # the laser-on time in each study's result (T9.49, 2 Dec: a held series kept the beam on 165 s, nothing said)
    for n_ in ("a", "b"):
        r_ = st["studies"][n_]
        assert r_["laser_on_s"] > 0 and "max_laser_on_s" in r_["laser_on_note"], r_.get("laser_on_s")
    st_auto = run_inline({"u": dict(one, acquire=dict(one["acquire"], shutter="auto", accumulations=2))})
    assert st_auto["studies"]["u"]["laser_on_s"] == pytest.approx(2 * 2 * 0.2, abs=0.05)   # 2 points x 2 x 0.2 s
    # the reason is the wait that ran (T9.45, 2 Dec: "none for a spectrum" next to a 40 s wait)
    why = st["studies"]["a"]["settle"]["why"]
    assert why.startswith("the shutter opened afresh") and f"lasers.{lk}.hold_open_s" in why, why
    assert "after selection" in why
    # native map: the hold read back from LabSpec after the map
    nat = {"kind": "map", "sample": {"name": "x"}, "setup": SETUP,
           "acquire": {"center_cm1": 520, "exposure_s": 0.2, "shutter": "hold"},
           "map": {"x_um": [0, 2, 1], "y_um": [0, 0, 1], "engine": "native"}}
    st = run_inline({"m": nat})
    m = st["studies"]["m"]
    assert m["shutter_hold"]["after_native_map"]["held"] is True, m.get("shutter_hold")
    bdir = config.active_bridge_dir()
    (bdir / "sim_native_map_drops_hold").write_text("1")
    st = run_inline({"m": nat, "s": one})
    m = st["studies"]["m"]
    assert m["shutter_hold"]["after_native_map"]["held"] is False
    assert any("not in place at the end of LabSpec's map" in w for w in m["warnings"])
    assert not m["shutter_hold"]["kept_for_next_study"]           # released, held again by the next study
    (bdir / "sim_native_map_drops_hold").unlink()
    # the bridge let the hold go between studies (no command for idle_s): the next study says it was opened again
    orig = sim.v_shutter_hold

    def drop_then_hold(p):
        if p.get("state") != "off" and getattr(sim, "held", False) and getattr(sim, "_drop_once", False):
            sim._drop_once = False
            sim.held = False
            sim.hold_last_why = "no command for 60 s"
        return orig(p)
    sim.v_shutter_hold = drop_then_hold
    sim._drop_once = False
    try:
        import labspec_translator.runner as R
        real_run_kind = R._run_kind

        def arm_after_a(name, study, ctx):
            out = real_run_kind(name, study, ctx)
            if name == "a":
                sim._drop_once = True
            return out
        R._run_kind = arm_after_a
        try:
            st = run_inline({"a": one, "b": one})
        finally:
            R._run_kind = real_run_kind
    finally:
        sim.v_shutter_hold = orig
    b = st["studies"]["b"]
    assert b["shutter_hold"].get("reopened_after_bridge_release"), b["shutter_hold"]
    assert any("released by the bridge (no command for 60 s)" in w for w in b["warnings"])
    prof = P.load()
    prof["lasers"][lk].update(mode_hops=False, settle_s=0)
    P.save(prof)


def test_range_uses_the_spectrometers_real_centre():
    """2026-11-24: for a range (-100..700 cm-1) LabSpec's Acq placed the window itself (676.75 nm read after it), while
    ls6t keyed the per-window correction by the range's centre (650.63). The spectrometer's reading after the data is
    the centre used to store and look up corrections."""
    from labspec_translator import xcal
    xcal.clear()
    setup = dict(SETUP, grating=1200)
    acq = {"range_cm1": [300, 700], "exposure_s": 1, "range_placement": "labspec"}
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup, "acquire": acq,
                           "calibration": {"adjust": "ls6t"}}})
    cal = st["studies"]["c"]["calibration"]
    rng = plan.acq_range({"kind": "calibration", "setup": setup, "acquire": acq}, P.load(), 532)
    win = 46800.0 / 1200
    assert cal["applies_to"]["window_centre_nm"] == pytest.approx(rng["from_nm"] + win / 2, abs=0.01), cal["applies_to"]
    assert "reading" in cal["applies_to"]["window_centre_from"]
    assert cal["stored_correction"]["centre_nm"] == pytest.approx(rng["from_nm"] + win / 2, abs=0.01)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup, "acquire": acq,
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    s = run_inline({"s": sp})["studies"]["s"]
    wc = s["checks"]["window_centre"]
    assert wc["nm"] == pytest.approx(rng["from_nm"] + win / 2, abs=0.01) and wc["range_centre_nm"] != wc["nm"]
    assert not any("window centred at" in w and "away" in w for w in s["warnings"])     # the same window: no far
    # by default a range within one window is acquired centred on it and cut to the range (2026-11-24: the 2 cm-1
    # was only in LabSpec-placed ranges)
    acq_c = {"range_cm1": [300, 700], "exposure_s": 1}
    rc = plan.acq_range({"kind": "spectrum", "setup": setup, "acquire": acq_c}, P.load(), 532)
    assert rc["single"] and rc["from_nm"] == rc["to_nm"] == rc["center_nm"] and rc["crop_cm1"] == [300.0, 700.0]
    s = run_inline({"s": dict(sp, acquire=acq_c)})["studies"]["s"]
    assert "window_centre" not in s["checks"] and s["checks"]["range"]["pass"]
    assert s["spectra"][0]["from_cm1"] >= 299 and s["spectra"][0]["to_cm1"] <= 701
    assert plan.acq_range({"kind": "spectrum", "setup": setup, "acquire": {"range_cm1": [300, 3000]}},
                          P.load(), 532)["single"] is False                                   # wider: LabSpec stitches
    xcal.clear()


def test_weak_points_kept_out_bad_laser_line_fits_and_native_readbacks():
    """2026-11-24, native map: point 0 was taken before the beam was on (6 counts against 150, laser line at +1.5,
    Si 538.8) and entered the summary; the laser line 1.6 cm-1 from its calibration position was called a hop at
    every later point; the axis readbacks were missing. At 600 gr/mm the laser line's fit jumped +3.6 / +5.9 while Si
    stayed: a hop is now confirmed by the Raman peaks, and a laser-line step they do not follow is a bad fit."""
    x = np.linspace(-200, 800, 800)
    nm = 1e7 / (1e7 / 532.0 - x)

    def rec(k, scale):
        y = 300 + scale * (100 * np.exp(-0.5 * (x / 3) ** 2) + 50 * np.exp(-0.5 * ((x - 520.7) / 3) ** 2))
        return {"point": k, "_sp": {"x": nm, "y": y, "meta": {"x_unit": "nm"}}}
    pts = [rec(0, 0.04)] + [rec(k, 1.0) for k in range(1, 5)]
    ex = runner.screen_points(pts, 532.0, "map")
    assert list(ex) == [0] and "laser line" in ex[0]           # the leak through the edge filter: the beam was off
    x = np.linspace(200, 800, 600)                               # no laser line in the window
    nm = 1e7 / (1e7 / 532.0 - x)
    no_ll = [rec(0, 0.04)] + [rec(k, 1.0) for k in range(1, 5)]
    w_: list = []
    assert runner.screen_points(no_ll, 532.0, "map", w_) == {} and "off the sample" in w_[0]   # a map: only said
    assert list(runner.screen_points(no_ll, 532.0, "series")) == [0]                          # one place: out
    pts[0]["excluded"] = ex[0]
    pts[0]["peaks"] = [{"name": "Si", "ok": True, "position_cm1": 538.8}]
    for r in pts[1:]:
        r["peaks"] = [{"name": "Si", "ok": True, "position_cm1": 521.4}]
    q = runner._quantities(pts, {})
    assert q["Si"]["position_cm1"][0] is None and q["Si"]["position_cm1"][1] == 521.4
    # the laser line alone stepping (a bad fit): no hop, the series stays reliable
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_laser_line_drift").write_text("2.5")
    sim._ll_drift_n = -1
    st0 = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 250, "exposure_s": 1, "laser_reference": "correct"}, "points": [{}] * 3,
           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    s = run_inline({"s": st0})["studies"]["s"]
    assert not s["checks"]["laser_line"]["jumps"] and set(s["checks"]["laser_line_bad_fits"]) == {"1", "2"}, \
        s["checks"]["laser_line"]
    pos = [p["peaks"][0]["position_cm1"] for p in s["spectra"]]
    assert max(pos) - min(pos) < 0.5 and not any("mode hop" in u for u in s["unreliable_because"])
    # (2026-11-24: "no laser line was found in spectra :" with an empty list when the later fits were bad)
    assert not any("no laser line was found" in u for u in s["unreliable_because"])
    (bdir / "sim_laser_line_drift").unlink()
    # a native map gives LabSpec's axis readbacks
    nat = {"kind": "map", "sample": {"name": "x"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 0.2},
           "map": {"x_um": [0, 2, 1], "y_um": [0, 0, 1], "engine": "native"}}
    m = run_inline({"m": nat})["studies"]["m"]
    assert "x_readback" in m["native_map"] and "y_readback" in m["native_map"] and m["native_map"]["seconds_map"]


def test_correct_applies_only_real_hops_and_rejects_a_broad_calibration_line():
    """2026-11-24: three cases where following a small laser-line offset made Si worse (1200 interpolation +0.73,
    a 1200 series, 600 gr/mm -1.28 -> Si 519.18 instead of 520.46). 'correct' now applies a plateau's step only over
    3 cm-1 and only when the Raman peaks moved with it; each plateau says what was not applied. A calibration whose
    laser line is over twice as wide as its reference line keeps no laser line."""
    from labspec_translator import xcal
    assert runner.laser_line_too_broad(19.4, [{"fwhm_cm1": 6.5, "measured_cm1": 532.4}])
    assert runner.laser_line_too_broad(8.1, [{"fwhm_cm1": 6.0, "measured_cm1": 520.7}]) is None
    xcal.clear()
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_xshift").write_text("1.5,1.0")
    setup = dict(SETUP, grating=600)
    acq = {"center_cm1": 250, "exposure_s": 1}
    st = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"}, "setup": setup, "acquire": acq,
                           "calibration": {"adjust": "ls6t"}}})
    assert st["studies"]["c"]["calibration"]["stored_correction"]["laser_line_cm1"] == pytest.approx(1.5, abs=0.3)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": setup, "points": [{}] * 2,
          "acquire": dict(acq, laser_reference="correct"),
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    for step in (2.0, 5.0):                       # the laser line alone moves: under 3, then not followed by Si
        (bdir / "sim_laser_line_drift").write_text(str(step))
        sim._ll_drift_n_fixed = True              # every spectrum here: the line `step` from the calibration's
        s = run_inline({"s": sp})["studies"]["s"]
        pl = s["checks"]["zero_correction"]["plateaus"]
        assert pl and not any(p["applied"] for p in pl), pl
        assert "not_applied_because" in pl[0]
        assert s["peaks_by_name"]["Si"]["position_cm1"] == pytest.approx(520.7, abs=0.6), step
    sim._ll_drift_n_fixed = False
    (bdir / "sim_laser_line_drift").unlink()
    (bdir / "sim_xshift").unlink()
    xcal.clear()


def _set_z_direction(sign="+"):
    prof = P.load()
    P.save(dict(prof, stage=dict(prof["stage"], z_into_sample=sign)))


def test_objective_clearance_measured_by_hand_limits_moves_toward_the_sample():
    """Nicola, 2026-11-24: a manual calibration of each objective's closest safe distance to a flat sample, against a
    crash (especially the x100). The operator focuses, moves Z by hand toward the sample to the closest safe gap;
    ls6t stores focus -> closest per objective and never goes past half of it (nor past its working-distance
    limit); Z goes back to the focus."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    plan.clearance_store({})
    r = api.instrument("clearance")
    assert not r["ok"] and "z_into_sample" in r["error"]
    _set_z_direction("+")
    obj = api.instrument("status")["status"]["objective"]
    z0 = float(api.instrument("status")["status"]["z_um"])
    wd_lim = plan.z_limits(P.load(), obj)["toward_um"]
    (bdir / "sim_operator_dz").write_text("-5")              # moved away: refused, nothing stored
    r = api.instrument("clearance")
    assert not r["ok"] and "did not move toward" in r["error"] and plan.clearance_um(obj) is None
    (bdir / "sim_operator_dz").write_text(str(wd_lim))        # half of it is tighter than the WD limit
    r = api.instrument("clearance")
    assert r["ok"] and r["clearance_um"] == pytest.approx(wd_lim, abs=0.01), r
    assert r["z_back_um"] == pytest.approx(z0, abs=0.01)
    zl = plan.z_limits(P.load(), obj)
    assert zl["toward_um"] == pytest.approx(wd_lim / 2, abs=0.1) and zl["toward_from"] == "measured clearance"
    v = F.validate({"m": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, objective=obj),
                          "acquire": {"center_cm1": 520, "exposure_s": 1}, "points": [{"dz_um": wd_lim * 0.75}]}})["m"]
    assert not v["ok"]                                        # 3/4 of the old limit is now past the clearance
    (bdir / "sim_operator_dz").unlink()
    plan.clearance_store({})


def test_camera_autofocus_on_features_and_refused_on_a_featureless_view():
    """Nicola, 2026-11-24: autofocus with the live camera on a feature; rejected when there are no discernible
    features. ls6t's focus.autofocus 'camera': top camera, white light, no laser; coarse then fine steps on the
    frame's sharpness, within the objective's limits."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    _set_z_direction("+")
    (bdir / "sim_defocus").write_text("3.0")
    z0 = float(api.instrument("status")["status"]["z_um"])
    st = {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP, "focus": {"autofocus": "camera"}}
    assert F.validate({"f": st})["f"]["ok"]
    r = run_inline({"f": st})["studies"]["f"]
    f = r["focus"]
    assert f["method"] == "camera" and f["found"], f.get("why")
    assert f["z_um"] == pytest.approx(z0 + 3.0, abs=0.6) and "focus found" in f["z_left_at"]
    assert f["texture_at_best"] >= runner.CAM_MIN_TEXTURE and r["reliable"]
    # a featureless view: refused, Z back where it started
    (bdir / "sim_featureless").write_text("1")
    r = run_inline({"f": st})["studies"]["f"]
    f = r["focus"]
    assert not f["found"] and "no discernible features" in f["why"] and "starting Z" in f["z_left_at"]
    assert not r["reliable"]
    (bdir / "sim_featureless").unlink()
    # in a map, before the first point and every N points
    mp = {"kind": "map", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 0.2},
          "map": {"x_um": [0, 2, 2]}, "focus": {"autofocus": "camera", "every": 1}}
    assert F.validate({"m": mp})["m"]["ok"]
    m = run_inline({"m": mp})["studies"]["m"]
    assert m["complete"] and m.get("focus_scans") and all(fs["method"] == "camera" for fs in m["focus_scans"]), \
        list(m)
    (bdir / "sim_defocus").unlink()
    assert not F.validate({"f": dict(st, focus={"autofocus": "camera", "camera": {"step_um": 0}})})["f"]["ok"]



def test_hold_opens_before_point_zero_reads_back_and_beam_went_off_wording(tmp_path):
    """2026-11-24 evening (.13): a held 30-point series had its first gap 8.3 s: the 5 s open wait ran inside point
    0's call, before LabSpec's Acq but after point 0's clock started. The hold (and its wait) now opens first. After
    every held spectrum the bridge reads ShutterMode and the shutter back (spectra[].shutter_hold_after); spectra that
    lose the light after earlier ones had it are kept out with "the beam went off"."""
    _profile_with_shutter(tmp_path)
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk].update(hold_open_s=5)
    P.save(prof)
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_time_scale").write_text("0.2")              # the open wait: 1 s real
    try:
        ser = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
               "acquire": {"center_cm1": 520, "exposure_s": 0.2, "shutter": "hold"},
               "series": {"count": 3, "interval_s": 0.6}}
        s = run_inline({"s": ser})["studies"]["s"]
    finally:
        (bdir / "sim_time_scale").unlink()
    ts = [p["t_start"] for p in s["spectra"]]
    assert ts[1] - ts[0] < 0.85, ts                          # not the open wait + the first spectrum
    assert s["spectra"][0]["shutter_hold_after"]["held"] == "yes" and s["shutter_hold"]["open_wait_s"] == 5
    prof["lasers"][lk].update(hold_open_s=None)
    P.save(prof)
    # the beam lost after earlier spectra had it
    x = np.linspace(-200, 800, 800)
    nm = 1e7 / (1e7 / 532.0 - x)

    def rec(k, scale):
        y = 300 + scale * (100 * np.exp(-0.5 * (x / 3) ** 2) + 50 * np.exp(-0.5 * ((x - 520.7) / 3) ** 2))
        return {"point": k, "_sp": {"x": nm, "y": y, "meta": {"x_unit": "nm"}}}
    ex = runner.screen_points([rec(0, 1.0), rec(1, 1.0), rec(2, 0.03), rec(3, 0.03), rec(4, 0.03)], 532.0, "series")
    assert sorted(ex) == [2, 3, 4] and all("went off" in w for w in ex.values()), ex
    ex = runner.screen_points([rec(0, 0.03), rec(1, 1.0), rec(2, 1.0)], 532.0, "series")
    assert list(ex) == [0] and "not on yet" in ex[0]


def test_corrections_by_placement_one_centre_cleared_and_unconfirmed_hops():
    """2026-11-24: +2.09 stored for 676.75 nm was measured with LabSpec placing a range's window (data on the CCD
    edge): such a correction now serves only studies acquired the same way (range_placement 'labspec'), and one
    window's correction can be cleared (references clear correction 637.75@1200@676.75). A laser-line step with no
    Raman peak to confirm it is applied only over 5 cm-1, flagged unconfirmed."""
    from labspec_translator import xcal
    xcal.clear()
    xcal.store(637.75, 1200, -0.01, 1.0, "si", [], centre_nm=650.19, placement="centred")
    xcal.store(637.75, 1200, 2.09, 1.0, "si", [], centre_nm=676.75, placement="labspec")
    assert xcal.get(637.75, 1200, 676.0, "centred")["a"] == -0.01           # the centred one, far
    assert xcal.get(637.75, 1200, 676.0, "labspec")["a"] == 2.09
    assert xcal.get(637.75, 1200, None, "centred")["a"] == -0.01
    assert api.references_clear("correction", "637.75@1200@676.75")["cleared"] == 1
    assert list(xcal.load()["637.75@1200"]["by_centre"]) == ["650.19"]
    xcal.clear()
    # a hop without process.peaks: the automatically found Si confirms it (.26.2; before, applied and flagged
    # unconfirmed)
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_shift_after_first").write_text("1")
    sim._shift_armed = False
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600), "points": [{}] * 3,
          "acquire": {"center_cm1": 250, "exposure_s": 1, "laser_reference": "correct"}}
    s = run_inline({"s": st})["studies"]["s"]
    pl = s["checks"]["zero_correction"]["plateaus"]
    assert pl[1]["applied"] and pl[1].get("raman_moved_cm1") is not None and not pl[1].get("unconfirmed"), pl
    (bdir / "sim_shift_after_first").unlink()



def test_spectra_after_a_hop_that_are_not_single_mode_are_kept_out():
    """2026-11-24: after real hops (-7.8, -9.4 cm-1, confirmed by Si) the 637.75 nm laser was multimode: Si 6.1 ->
    13-26 cm-1 wide, counts 171 -> 51-63, corrected Si 521.4-525.0. Such spectra are kept out of the summaries and
    the study is unreliable, rather than 'corrected'."""
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_shift_after_first").write_text("1")
    (bdir / "sim_multimode_after_hop").write_text("1")
    sim._shift_armed = False
    st = {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
          "acquire": {"center_cm1": 250, "exposure_s": 1, "laser_reference": "correct"},
          "series": {"count": 3, "interval_s": 0}, "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 40}]}}
    s = run_inline({"s": st})["studies"]["s"]
    assert not s["reliable"] and any("not single-mode" in u for u in s["unreliable_because"]), s["unreliable_because"]
    assert set(s["checks"]["excluded_points"]) == {"1", "2"}
    for f in ("sim_shift_after_first", "sim_multimode_after_hop"):
        (bdir / f).unlink()


def test_first_exposure_unprotected_warned_and_spectrum_clock_from_acq():
    """2026-11-24 (.15): with the shutter cycled by LabSpec and settle_s 0, point 0 of the 637.75 nm laser was broad
    (Si 8.2 against 6.1 cm-1): warned at validation. Each spectrum's t_start is LabSpec's Acq, after the bridge's
    spectrometer move (a 26 s move counted as point 0's in the first gap)."""
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk].update(mode_hops=True)
    P.save(prof)
    st = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
          "acquire": {"center_cm1": 520, "exposure_s": 1}, "series": {"count": 2, "interval_s": 0}}
    v = F.validate({"s": st})["s"]
    assert any("settles after its shutter opens" in w for w in v["warnings"]), v["warnings"]
    assert not any("settles after its shutter opens" in w for w in
                   F.validate({"s": dict(st, acquire=dict(st["acquire"], warmup_s=2))})["s"]["warnings"])
    prof["lasers"][lk].update(mode_hops=False)
    P.save(prof)
    text = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    acq = text.split('res("t_to_acq_s") = Secs(Elapsed(tAll))')
    assert len(acq) == 2 and acq[1].lstrip().startswith("LabSpec.Acq mode")


def test_calibration_repeats_pooled_at_coarse_gratings_and_run_order():
    """2026-11-24, 637.75 @ 600 gr/mm: seven calibrations in three windows within 3 min scattered as much within a
    window (+9.22 / +9.47 / +9.86) as between windows, Si spanning ~2 pixels at ~4.5 cm-1 per pixel. calibration.repeats
    N re-places the spectrometer before each spectrum and reports mean, SD and SEM; at a coarse grating (>= 2 cm-1 per
    pixel) one pooled correction is stored for every window. Studies run in the order given (order, when an app sorts
    the keys)."""
    from labspec_translator import xcal
    xcal.clear()
    st = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "calibration": {"adjust": "ls6t", "repeats": 3}}
    assert F.validate({"c": st})["c"]["ok"]
    c = run_inline({"c": st})["studies"]["c"]["calibration"]
    assert c["repeats"]["n"] == 3 and c["repeats"]["sd_cm1"] >= 0 and c["cm1_per_pixel"] >= 2.0, c.get("repeats")
    assert "one window measured in this session" in c["stored_as"]
    xcal.clear()
    # pooled only when the centres differ by less than the repeats' scatter (Nicola, 2026-11-24)
    rep = lambda sd: {"n": 5, "sd_cm1": sd, "median_cm1": 0.0, "settled": True}
    for cen, a_ in ((659.66, -9.52), (650.19, -9.88), (681.0, -9.64)):          # 637.75 @ 600: noise
        r = xcal.store(637.75, 600, a_, 1.0, "si", [], centre_nm=cen, placement="centred", pool="auto",
                       repeats=rep(0.5), cm1_per_px=4.5)
    assert r["pooled"] and r["a"] == pytest.approx(-9.68, abs=0.01) and "within" in r["pool"]["why"]
    g = xcal.get(637.75, 600, 700.0, "centred")
    assert g["pooled"] and not g.get("centre_far") and "by_centre" in xcal.load()["637.75@600"]
    for cen, a_ in ((540.63, -4.05), (547.16, -2.18), (555.65, -1.80)):           # 532 @ 1200: real
        r = xcal.store(532, 1200, a_, 1.0, "si", [], centre_nm=cen, placement="centred", pool="auto",
                       repeats=rep(0.3), cm1_per_px=2.6)
    assert not r.get("pooled") and "real window dependence" in r["pool"]["why"]
    assert xcal.get(532, 1200, 540.63, "centred")["a"] == -4.05
    xcal.clear()
    # the means' standard errors, not the SD: a real 0.8 cm-1 difference (repeats 5, SD 0.5) is not pooled
    nr = {"n": 5, "sd_cm1": 0.5, "median_cm1": 0.0, "settled": True}
    xcal.store(637.75, 1200, -0.4, 1.0, "si", [], centre_nm=650.19, pool="auto", repeats=nr)
    r = xcal.store(637.75, 1200, 0.4, 1.0, "si", [], centre_nm=659.66, pool="auto", repeats=nr)
    assert not r.get("pooled") and "standard errors (0.63)" in r["pool"]["why"], r["pool"]
    xcal.clear()
    # only some centres with repeats: the SE test is not defined for the others, so the no-repeat default decides
    # (Nicola, .18): a single-shot centre 0.6 cm-1 away is not pooled on the repeated centre's SE alone at 1200
    xcal.store(637.75, 1200, -0.3, 1.0, "si", [], centre_nm=650.19, pool="auto",
               repeats={"n": 5, "sd_cm1": 0.1, "median_cm1": 0.3, "settled": True}, cm1_per_px=2.01)
    r = xcal.store(637.75, 1200, 0.3, 1.0, "si", [], centre_nm=659.66, pool="auto", cm1_per_px=2.01)
    assert r["pooled"] and "no repeat data for every centre" in r["pool"]["why"]     # the default: <= 1 cm-1, 2 px
    xcal.clear()
    xcal.store(637.75, 1800, -0.3, 1.0, "si", [], centre_nm=650.19, pool="auto",
               repeats={"n": 5, "sd_cm1": 0.1, "median_cm1": 0.3, "settled": True}, cm1_per_px=1.4)
    r = xcal.store(637.75, 1800, 0.3, 1.0, "si", [], centre_nm=659.66, pool="auto", cm1_per_px=1.4)
    assert not r.get("pooled") and "no repeat data for every centre" in r["pool"]["why"]
    xcal.clear()
    # repeats judged before 2026.11.25.1 (no median) or not settled are never compared (2026-11-25: every 600
    # calibration found a 'real window dependence' against such an entry)
    xcal.store(637.75, 600, -11.35, 1.0, "si", [], centre_nm=681.19, pool="auto", repeats={"n": 5, "sd_cm1": 0.2,
                                                                                            "settled": True})
    r = xcal.store(637.75, 600, -9.48, 1.0, "si", [], centre_nm=659.66, pool="auto",
                   repeats={"n": 10, "sd_cm1": 0.3, "median_cm1": 9.48, "settled": True})
    assert "real window dependence" not in r["pool"]["why"] and "before 2026.11.25.1" in r["pool"]["why"], r["pool"]
    xcal.clear()
    # entries hours apart are not compared; the drift at a window measured again is reported
    xcal.store(637.75, 600, -12.11, 1.0, "si", [], centre_nm=659.66, request="morning", pool="auto", repeats=nr)
    xcal.store(637.75, 600, -12.0, 1.0, "si", [], centre_nm=650.19, request="morning", pool="auto", repeats=nr)
    d = xcal.load()
    for v in list(d["637.75@600"]["by_centre"].values()) + [d["637.75@600"]]:
        v["time"] = "2026-11-24T09:12:00"
    xcal._save(d)
    r = xcal.store(637.75, 600, -9.6, 1.0, "si", [], centre_nm=659.66, request="evening", pool="auto", repeats=nr)
    assert not r.get("pooled") and "older centre" in r["pool"]["why"]
    assert r["drift_at_centre"]["cm1"] == pytest.approx(-2.51, abs=0.01) and r["older_centres"][0]["centre_nm"] == 650.19
    xcal.clear()
    for cen, a_ in ((540.63, -4.05), (547.16, -2.18)):                            # no repeats, coarse, real
        r = xcal.store(532, 1200, a_, 1.0, "si", [], centre_nm=cen, pool="auto", cm1_per_px=2.6)
    assert not r.get("pooled")
    xcal.clear()
    for cen, a_ in ((659.66, -9.5), (650.19, -9.8)):                              # no repeats, coarse, close
        r = xcal.store(637.75, 600, a_, 1.0, "si", [], centre_nm=cen, pool="auto", cm1_per_px=4.5)
    assert r["pooled"] and "no repeat data" in r["pool"]["why"]
    xcal.clear()
    assert not F.validate({"c": dict(st, calibration={"repeats": 0})})["c"]["ok"]
    # run order
    one = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 0.2}}
    s = api.start({"a": one, "b": one}, inline=True, order=["b", "a"])
    assert s["ok"] and s["studies"] == ["b", "a"]
    api.status(s["request"], 30)
    assert not api.start({"a": one, "b": one}, order=["b"])["ok"]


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


def test_flat_tools_for_small_models_string_studies_rejected_log_and_measure_only_set(tmp_path):
    """2026-11-25: a 4B local model never got a run_studies call through (it cannot build the nested object), and
    nothing showed the attempts. Flat measure_spectrum / calibrate_si (scalar arguments, laser snapped to the
    profile's), studies accepted as JSON text, refused calls in jobs, and a measure-only tool set."""
    import json as _j
    import sys as _s
    from labspec_translator import clients as C
    S.ensure(config.active_bridge_dir())
    prof = P.load()
    assert api.snap_laser(prof, 533) == 532.0
    with pytest.raises(ValueError):
        api.snap_laser(prof, 600)
    assert api.snap_objective(prof, "x100_VIS") in [str(o) for o in prof["objectives"]]
    r = api.measure_spectrum(laser_nm=533, center_cm1=520.7, exposure_s=0.2, accumulations=1, grating=1800,
                             filter="10%", objective="x100", peak_cm1=520.7, inline=True, wait_total_s=60)
    assert r["done"] and r["study"]["setup"]["laser_nm"] == 532.0 and r["study"]["acquire"]["spike"] == "double_auto"
    pk = r["studies"]["spectrum"]["peaks"]["peak"]
    assert abs(pk["position_cm1"] - 520.7) < 1.0 and r["studies"]["spectrum"]["reliable"] is not None
    # peak_cm1 left out: no peak fitted by default, the strongest ones are found (2026-11-25: the default was 520.7,
    # so a small model fitted Si on any sample)
    r2 = api.measure_spectrum(laser_nm=532, exposure_s=0.2, accumulations=2, grating=1800, filter="10%",
                              objective="x100", inline=True, wait_total_s=60)
    assert "process" not in r2["study"] and r2["done"], r2.get("study")
    c = api.calibrate_si(laser_nm=532, grating=1800, repeats=3, filter="10%", objective="x100", inline=True,
                         wait_total_s=60)
    assert c["done"] and "offset_cm1" in c["studies"]["calibration"]["calibration"]
    # studies as JSON text; a single unnamed study; garbage refused clearly and logged
    one = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP, "acquire": {"center_cm1": 520, "exposure_s": 1}}
    assert list(api.coerce_studies(_j.dumps({"a": one}))) == ["a"]
    assert list(api.coerce_studies(one)) == ["study"]
    with pytest.raises(ValueError):
        api.coerce_studies("run a spectrum please")
    bad = api.start({"x": dict(one, setup=dict(SETUP, laser_nm=999))})
    assert not bad["ok"]
    j = api.jobs(5)
    assert any(x["tool"] == "run_studies" for x in j["rejected_calls"]) and \
        any("not JSON" in str(x["errors"]) for x in j["rejected_calls"])
    # the measure-only set: no laser_on / set / snapshot; instrument status only
    env = {"LS6T_TOOLS": "measure", "LS6T_MODE": "sim", "LS6T_HOME": str(config.home()), "PYTHONPATH": os.pathsep.join(_s.path)}
    hs = C.handshake(_s.executable, ["-m", "labspec_translator.mcp_server"], env, timeout_s=90)
    assert hs.get("ok"), hs
    assert {"measure_spectrum", "calibrate_si", "study_status", "instrument"} <= set(hs["tools"])
    # the arguments the server publishes (not only the CLI's): calibrate_si takes the window (2026.11.25.21)
    assert {"center_cm1", "from_cm1", "to_cm1"} <= set(hs["tool_args"]["calibrate_si"]), hs["tool_args"]
    assert "snapshot" not in hs["tools"] and "run_benchmarks" not in hs["tools"]
    full = C.handshake(_s.executable, ["-m", "labspec_translator.mcp_server"], dict(env, LS6T_TOOLS="full"), timeout_s=90)
    assert "snapshot" in full["tools"] and "measure_spectrum" in full["tools"]


def test_held_up_bridge_releases_the_hold_and_says_closed_or_leaves_safe_queued(tmp_path, monkeypatch):
    """2026-11-25: the first acquisition after a grating change held the bridge (an unannounced spectrometer move);
    ls6t said 'bridge stuck', the runner stopped and the shutter stayed held. Now: wait for the bridge, release the
    hold and say the shutter is closed; only when it never answers, keep the laser warning and queue 'safe'."""
    import json as _j
    import labspec_translator.runner as R
    monkeypatch.setenv("LS6T_HEARTBEAT_S", "2")
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1800),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "shutter": "hold"}}
    # held up for 6 s: recovered, released, no laser warning
    (bdir / "sim_hb_pause").write_text("6")
    r = run_inline({"s": st})
    s = _j.load(open(r["request"] + "/state.json"))
    assert s["state"] in ("failed", "cancelled") and s["stopped_by"] == "bridge", s
    assert "released the shutter hold: the laser shutter is closed" in s["why"], s["why"]
    assert R.LASER_MAY_BE_ON not in s["why"] and s.get("shutter_hold_released") is True
    assert sim.held is False
    summ = api._summary(api.status(r["request"], 0))
    assert summ.get("shutter_hold_released") is True and "laser_off" not in str(summ.get("next"))
    # never answers within the wait: the warning stays, 'safe' is left queued for the bridge
    monkeypatch.setattr(R, "RELEASE_WAIT_S", 1.0)
    sim = S.ensure(bdir)
    (bdir / "sim_hb_pause").write_text("12")
    r = run_inline({"s": st})
    s = _j.load(open(r["request"] + "/state.json"))
    assert R.LASER_MAY_BE_ON in s["why"] and "left a 'safe' command" in s["why"], s["why"]
    assert str(s.get("shutter_hold_released", "")).startswith("queued"), s
    summ = api._summary(api.status(r["request"], 0))
    assert "laser_off" in summ["next"]


def test_measure_only_instrument_keeps_laser_off():
    src = (Path(api.__file__).parent / "mcp_server.py").read_text(encoding="utf-8")
    assert '("status", "last_error", "resume", "laser_off")' in src


def test_profile_set_never_stores_json_as_text_and_load_survives_a_bad_group(tmp_path, monkeypatch):
    """2026-11-25: spectrometer.repeatability set from PowerShell lost its quotes, was stored as a string, and every
    request failed on its first acquisition ('str' object has no attribute 'get')."""
    import json as _j
    _profile_with_shutter(tmp_path)
    good = _j.dumps({"637.75@600": {"moved_sd_cm1": 1.0, "still_sd_cm1": 0.12}})
    r = api.profile_set("spectrometer.repeatability", good)
    assert r["ok"] and r["new"]["637.75@600"]["moved_sd_cm1"] == 1.0
    # what PowerShell 5.1 passes: the quotes gone -> put back, stored as an object
    r = api.profile_set("spectrometer.repeatability", "{637.75@600: {moved_sd_cm1: 0.9, still_sd_cm1: 0.1}}")
    assert r["ok"] and r.get("repaired") and r["new"] == {"637.75@600": {"moved_sd_cm1": 0.9, "still_sd_cm1": 0.1}}
    # not JSON even so: refused, nothing stored
    r = api.profile_set("spectrometer.repeatability", "{637.75@600: {...}")
    assert not r["ok"] and "PowerShell" in r["error"]
    r = api.profile_set("spectrometer.repeatability", "0.5")
    assert not r["ok"]
    assert P.load()["spectrometer"]["repeatability"]["637.75@600"]["moved_sd_cm1"] == 0.9
    # a profile file already holding the text: load keeps the default and lists the problem; requests run
    pf = config.profile_path()
    d = _j.loads(pf.read_text(encoding="utf-8"))
    d["spectrometer"]["repeatability"] = "{637.75@600: {...}}"
    pf.write_text(_j.dumps(d), encoding="utf-8")
    prof = P.load()
    assert prof["spectrometer"]["repeatability"] == {} and "spectrometer.repeatability" in prof["problems"][0]
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    s = api.start({"s": st}, inline=True)
    assert s["ok"] and s.get("profile_problems")
    res = api.status(s["request"], 60)
    assert res["state"] == "done", res.get("why")


def test_runner_fault_releases_the_hold_and_does_not_blame_the_bridge(tmp_path, monkeypatch):
    import json as _j
    import labspec_translator.runner as R
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)

    def boom(*a, **k):
        raise AttributeError("'str' object has no attribute 'get'")
    monkeypatch.setattr(R, "screen_points", boom)
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "shutter": "hold"}}
    r = run_inline({"s": st})
    s = _j.load(open(r["request"] + "/state.json"))
    assert s["state"] == "failed" and s["stopped_by"] == "ls6t" and s.get("trace"), s
    assert "not the bridge" in s["why"] and R.LASER_MAY_BE_ON not in s["why"] and "stuck" not in s["why"]
    assert sim.held is False


def _fake_request(name, state, beat_age_s, created_age_s=600):
    f = config.out_dir() / name
    (f / "s").mkdir(parents=True, exist_ok=True)
    now = time.time()
    runner.write_json(f / "request.json", {"created": now - created_age_s, "studies": ["s"]})
    runner.write_json(f / "studies.json", {"s": {}})
    runner.write_json(f / "state.json", {"state": state, "time": now})
    runner.write_json(f / "runner.json", {"pid": 999999, "time": now - beat_age_s})
    return f


def test_dead_runner_lock_is_freed_and_cancel_clears_it(tmp_path):
    """2026-11-25: a flat-tool request was ended with its client (interrupted at '-> confirm'); every request after
    it queued forever 'busy with' it: the queued request's own beat kept the dead runner's lock fresh."""
    _profile_with_shutter(tmp_path)
    S.ensure(config.active_bridge_dir())
    dead = _fake_request("run_20261125_150356_dead01", "running", beat_age_s=400)
    lp = runner.lock_path()
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(json.dumps({"request": str(dead), "pid": 1, "time": time.time()}))
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    s = api.start({"s": st}, inline=True)
    r = api.status(s["request"], 90)
    assert r["state"] == "done", r.get("why") or r.get("state")
    # an interrupted request still named in the lock: status / cancel free it
    gone = _fake_request("run_20261125_150356_dead02", "running", beat_age_s=400)
    lp.write_text(json.dumps({"request": str(gone), "pid": 1, "time": time.time()}))
    c = api.cancel(str(gone))
    assert c["state"] == "interrupted" and not lp.exists()
    assert "instrument is free again" in api.status(str(gone))["why"]
    # a live holder keeps it
    live = _fake_request("run_20261125_150356_live01", "running", beat_age_s=1)
    assert runner.holder_alive(str(live)) and not runner.holder_alive(str(gone))


def test_waiting_for_the_operator_is_said_and_flat_tools_answer_within_90_s(monkeypatch, tmp_path):
    _profile_with_shutter(tmp_path)
    f = _fake_request("run_20261125_151000_wait01", "running", beat_age_s=1)
    runner.write_json(f / "waiting.json", {"for": "operator", "verb": "confirm", "text": "ls6t: go ahead?",
                                           "since": time.time() - 12})
    r = api.status(str(f))
    assert "go-ahead in LabSpec" in r["waiting_for"] and "operator" in r["next"]
    s = api._summary(r)
    assert s["waiting_for"] and "operator" in s["next"]
    api.CURRENT_FLAT["request"] = str(f)
    assert "go-ahead" in api.flat_progress()
    monkeypatch.delenv("LS6T_FLAT_WAIT_S", raising=False)
    assert api.flat_wait_s() == 90.0
    monkeypatch.setenv("LS6T_FLAT_WAIT_S", "30")
    assert api.flat_wait_s() == 30.0


def test_unsettled_repeats_store_nothing_and_laser_off_cancels_the_running_request(monkeypatch, tmp_path):
    """2026-11-25, 637.75 @ 600: repeats 7.78, 7.13, -0.95, -0.51, -0.00 (a hop after a laser_off); the median
    (-0.004) was stored as the correction. Now nothing is stored and the calibration is unreliable."""
    from labspec_translator import xcal
    import labspec_translator.runner as R
    xcal.clear()
    seq = [7.78, 7.13, -0.95, -0.51, -0.00]
    monkeypatch.setattr(R, "_repeat_offsets", lambda reps, lines: list(seq[:len(reps)]))
    st = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "calibration": {"adjust": "ls6t", "repeats": 5}}
    r = run_inline({"c": st})["studies"]["c"]
    c = r["calibration"]
    assert c["repeats"]["settled"] is False and "nothing stored" in c["stored_as"], c
    # nothing stored: no zero mode in use, the one it would have had said (.27.7)
    assert c["zero_mode"] is None and c["zero_mode_if_stored"] == "absolute", c
    assert not r["reliable"] and any("no correction is stored" in u for u in r["unreliable_because"])
    assert xcal.get(637.75, 600, 660.0, "centred") is None
    monkeypatch.undo()
    # laser_off while a request holds the instrument: it is cancelled so it does not re-hold
    live = _fake_request("run_20261125_152000_live02", "running", beat_age_s=1)
    lp = runner.lock_path()
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(json.dumps({"request": str(live), "pid": os.getpid(), "time": time.time()}))
    S.ensure(config.active_bridge_dir())
    o = api.instrument("laser_off")
    assert o.get("cancelled_request") == str(live) and (live / "cancel").exists()
    lp.unlink()


def test_live_runner_is_not_called_interrupted():
    f = _fake_request("run_20261125_151800_busy01", "running", beat_age_s=400)
    (f / "runner.log").write_text("still measuring\n")            # its log is fresh
    assert api.status(str(f))["state"] == "running"
    runner.write_json(f / "runner.json", {"pid": os.getpid(), "time": time.time() - 400})
    old = time.time() - 400
    os.utime(f / "runner.log", (old, old))
    assert runner.pid_alive(os.getpid()) is True and api.status(str(f))["state"] == "running"   # its process runs
    runner.write_json(f / "runner.json", {"pid": 999999, "time": time.time() - 400})
    assert api.status(str(f))["state"] == "interrupted"


def test_laser_line_far_from_the_calibrations_makes_the_result_unreliable():
    """2026-11-25: a native map in the hopped state (line -8.5 cm-1 from the calibration, Si 512.69) said
    reliable: true."""
    from labspec_translator import xcal
    xcal.clear()
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 250, "exposure_s": 1}, "calibration": {"adjust": "ls6t"}}
    c = run_inline({"c": cal})["studies"]["c"]
    assert c["calibration"].get("stored_correction", {}).get("laser_line_cm1") is not None, c["calibration"]
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
          "acquire": {"center_cm1": 250, "exposure_s": 1},
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert s["reliable"], s.get("unreliable_because")
    (bdir / "sim_xshift").write_text("-8.5,1.0")          # the laser hopped: line and Raman lines 8.5 cm-1 lower
    # not followed (as the 2026-11-25 native map): another mode, not reliable
    s = run_inline({"s": dict(sp, acquire=dict(sp["acquire"], laser_reference="report"))})["studies"]["s"]
    # (2026-12-03: the move is its part of the uncertainty, unfollowed_move; over the tolerance: not reliable)
    assert not s["reliable"] and any("more than the tolerance" in u and "unfollowed move" in u
                                     for u in s["unreliable_because"]), s["unreliable_because"]
    assert any("another mode" in w for w in s["warnings"]), s["warnings"]
    # followed, and Si measured what is left: a note, and the tolerance decides (2026.12.03.2: one rule)
    s = run_inline({"s": sp})["studies"]["s"]
    (bdir / "sim_xshift").unlink()
    (bdir / "sim_laser_line").unlink()
    assert any("another mode" in w and "expected uncertainty" in w for w in s["warnings"]), s["warnings"]
    eu = s["checks"]["zero"]["correction_used"].get("expected_uncertainty_cm1") or 0
    assert s["reliable"] == (eu <= 1.0 and not any("LabSpec was recalibrated" in u for u in s["unreliable_because"])), \
        (eu, s["unreliable_because"])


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


def test_calibration_anchored_to_the_laser_line_removes_landing_scatter():
    """Nicola, 2026-11-25 (637.75 @ 1200): Si 521.41, 520.10, 519.62, 519.82, 519.58 (SD 0.76), Si - laser line
    524.43 ... 524.42 (SD 0.06): the spectrometer's landing moves both lines. .25.14 anchored every repeat, which
    added the laser line's ~0.2 fit noise when nothing jumped; now only landing STEPS are followed: the laser line
    beyond LANDING_K x its own scatter (learned per laser@grating) with the Raman lines moving alike."""
    from labspec_translator import xcal
    import labspec_translator.runner as R
    xcal.clear()
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_landing").write_text("1.6,0.05,-0.05,0.1,0.0,0.05,-0.05")
    sim._landing_n = 0
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 1},
           "calibration": {"adjust": "ls6t", "repeats": 5}, "video": {"before": False}}
    c = run_inline({"c": cal})["studies"]["c"]
    assert c["reliable"], c["unreliable_because"]
    rp = c["calibration"]["repeats"]
    ls = rp["landing_steps"]
    assert [s_["repeat"] for s_ in ls["steps"] if s_["followed"]] == [1], ls
    assert rp["offsets_cm1"][0] > 1.0 and abs(rp["offsets_corrected_cm1"][0]) < 0.3, rp
    assert rp["median_cm1"] == pytest.approx(0.0, abs=0.2) and not rp.get("anchored_to_laser_line")
    st = c["calibration"]["stored_correction"]
    assert st.get("laser_line_cm1") is not None and st["zero_mode"] == "absolute"
    assert c["calibration"]["zero_mode"] == "absolute"
    # a threshold from the calibration's own repeats: warned, and nothing learned from them (.25.18)
    assert any("own repeats" in w for w in c["warnings"])
    # learned from Si - laser line (the landing common to both removed, a followed step too), not from the laser line
    # alone (Nicola, 2026-11-30: that held unfollowed landing jitter, 0.17 -> 0.43)
    rp_ = R.spectro_repeatability(P.load(), 532, 1800)
    assert rp_.get("laser_line_sd_cm1") is not None and rp_["laser_line_sd_cm1"] < 0.1, rp_
    assert "Si - laser line" in rp_.get("laser_line_sd_from", ""), rp_
    # a series (the spectrometer still) learns the laser line's jitter
    (bdir / "sim_landing").write_text("0")
    ser = {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 0.2}, "series": {"count": 6, "interval_s": 0},
           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    s0 = run_inline({"s": ser})["studies"]["s"]
    assert s0["checks"]["laser_line_jitter"]["spectra"] == 6
    learned = R.spectro_repeatability(P.load(), 532, 1800).get("laser_line_sd_cm1")
    assert learned is not None and learned < 0.5
    thr = R.landing_threshold(P.load(), 532, 1800)["threshold_cm1"]
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 250, "exposure_s": 1},
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    # a later spectrum landing beyond the threshold: brought back to the calibration's laser line
    (bdir / "sim_landing").write_text(str(thr + 0.6))
    sim._landing_n = 0
    s = run_inline({"s": sp})["studies"]["s"]
    zc = s["checks"]["zero_correction"]
    assert zc["laser_reference"] == "anchor" and any(p.get("landing") for p in zc.get("plateaus") or []), zc
    assert abs(s["peaks_by_name"]["Si"]["position_cm1"] - 520.7) < 0.3, s["peaks_by_name"]["Si"]
    assert not any("calibrate again" in w and "followed" in w for w in s["warnings"]), s["warnings"]
    # no process.peaks: the automatically found Si confirms the step too (T9.18)
    sim._landing_n = 0
    s_auto = run_inline({"s": {k_: v_ for k_, v_ in sp.items() if k_ != "process"}})["studies"]["s"]
    pl_a = s_auto["checks"]["zero_correction"].get("plateaus") or []
    assert pl_a and pl_a[0]["applied"] and pl_a[0].get("landing"), pl_a
        # within the laser line's own scatter: not followed (no fit noise added)
    (bdir / "sim_landing").write_text(str(thr / 2))
    sim._landing_n = 0
    s = run_inline({"s": sp})["studies"]["s"]
    pl = s["checks"]["zero_correction"]["plateaus"]
    assert pl and not pl[0]["applied"] and "own scatter" in pl[0]["not_applied_because"], pl
    # report: the landing stays in the result
    (bdir / "sim_landing").write_text(str(thr + 0.6))
    sim._landing_n = 0
    s = run_inline({"s": dict(sp, acquire=dict(sp["acquire"], laser_reference="report"))})["studies"]["s"]
    assert abs(s["peaks_by_name"]["Si"]["position_cm1"] - 520.7) > 0.8
    # the reference reported is the correction's laser line (the repeats' median), not the first repeat's
    assert s["checks"]["laser_line"]["reference_cm1"] == pytest.approx(st["laser_line_cm1"], abs=0.001)
    (bdir / "sim_landing").unlink()
    (bdir / "sim_laser_line").unlink()
    # calibration.anchor: auto | always | off
    for v in ("off", "always"):
        assert F.validate({"c": dict(cal, calibration=dict(cal["calibration"], anchor=v))})["c"]["ok"]
    assert not F.validate({"c": dict(cal, calibration=dict(cal["calibration"], anchor="x"))})["c"]["ok"]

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


def test_laser_default_filter_for_flat_tools_and_settle_after_a_laser_change():
    """Nicola, 2026-11-25: at 1 % the 785 nm Si line was not detected (the flat tools' default); 532 @ 1200 crept
    +0.17 cm-1 per repeat right after 637.75 -> 532 (no wait after a laser change)."""
    prof = P.load()
    lk = P.laser_key(prof, 638)
    assert api.laser_filter(prof, 638) == "1%" and api.laser_filter(prof, 638, "5%") == "5%"
    prof["lasers"][lk]["default_filter"] = "10%"
    prof["lasers"][lk]["change_settle_s"] = 1.5
    P.save(prof)
    prof = P.load()
    assert api.laser_filter(prof, 638) == "10%"
    assert plan.change_settle_s(prof, 638, "calibration") == 1.5
    assert plan.change_settle_s(P.load(), 532, "calibration") == plan.CHANGE_SETTLE_DEFAULT_S
    assert plan.change_settle_s(P.load(), 532, "spectrum") == 0.0
    S.ensure(config.active_bridge_dir())
    run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
                      "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}})          # on 532 first
    out = api.calibrate_si(laser_nm=638, grating=1800, repeats=2, objective="x100", inline=True, wait_total_s=90)
    assert out["study"]["setup"]["filter"] == "10%"
    st = api.status(out["request"], 0)["studies"]["calibration"]
    assert "change of laser" in (st.get("warmup") or {}).get("why", ""), st.get("warmup")
    assert st["warmup"]["seconds"] == 1.5


def test_anchored_calibration_still_unreliable_after_a_multimode_hop_and_says_why_not_anchored(monkeypatch):
    """Nicola, 2026-11-25 (.25.13 checks): a hop moves Si and the laser line together, so the anchored difference
    hides it: the multimode checks (broadened lines after a hop) must still make the calibration unreliable. And the
    result says whether the repeats were anchored, or why not."""
    from labspec_translator import xcal
    import labspec_translator.runner as R
    xcal.clear()
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_shift_after_first").write_text("1")
    (bdir / "sim_multimode_after_hop").write_text("1")
    sim._shift_armed = False
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 1},
           "calibration": {"adjust": "ls6t", "repeats": 4}, "video": {"before": False}}
    c = run_inline({"c": cal})["studies"]["c"]
    for f in ("sim_shift_after_first", "sim_multimode_after_hop"):
        (bdir / f).unlink()
    assert not c["reliable"], c["calibration"].get("repeats")
    assert any("zero uncertain" in u or "kept out" in u for u in c["unreliable_because"]), c["unreliable_because"]
    assert c["calibration"]["stored_as"].startswith("nothing stored")
    # not anchored: why, in the result
    monkeypatch.setattr(R, "_repeat_offsets", lambda reps, lines: [0.1, 0.5, -0.3, 0.2][:len(reps)])
    sim._landing_n = 0
    c = run_inline({"c": dict(cal, calibration=dict(cal["calibration"], anchor="off"))})["studies"]["c"]
    assert c["calibration"]["repeats"]["not_anchored_because"] == "calibration.anchor is off"
    (bdir / "sim_laser_line").unlink()
    c = run_inline({"c": cal})["studies"]["c"]
    assert "laser line was not fitted" in c["calibration"]["repeats"]["landing_steps"]["why_not"]
    # a laser line that adds its own scatter is not used
    r = R._anchor_repeats([{"laser_line": {"ok": True, "position_cm1": v, "fwhm_cm1": 5.0}} for v in
                           (0.0, 0.6, -0.5, 0.4, -0.3)], [0.10, 0.12, 0.08, 0.11, 0.09],
                          [{"fwhm_cm1": 5.0, "measured_cm1": 520.7}], {}, 1.0)
    assert "not less than on their own" in r["why_not"]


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


def test_map_live_band_sets_labspecs_cursors_on_the_live_and_native_maps():
    """Nicola, 2026-11-25: "during mapping show me the map with the silicon peak": LabSpec's live map shows the
    band between its red cursors (PutValue PointerLimits / ActiveCursors, as HORIBA's Axial Resolution.vbs does)."""
    st = {"kind": "map", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
          "map": {"x_um": [0, 2, 1], "y_um": [0, 1, 1], "live_band": "Si"},
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 20}]}}
    assert F.validate({"m": st})["m"]["ok"]
    assert plan.live_band(st) == {"from_cm1": 510.7, "to_cm1": 530.7, "baseline": False, "name": "Si"}
    assert plan.live_band(dict(st, map=dict(st["map"], live_band=1332)))["from_cm1"] == 1317.0
    assert plan.live_band(dict(st, map=dict(st["map"], live_band={"from_cm1": 900, "to_cm1": 1000,
                                                                  "baseline": True})))["baseline"] is True
    bad = F.validate({"m": dict(st, map=dict(st["map"], live_band="D band"))})["m"]
    assert not bad["ok"] and any("live_band" in e for e in bad["errors"])
    S.ensure(config.active_bridge_dir())
    m = run_inline({"m": st})["studies"]["m"]
    assert m["live_band"]["set"] == 1 and m["live_band"]["sent"] == "510.7;530.7", m.get("live_band")
    assert m["live_band"]["picture"].endswith("live_band.wmf") and Path(m["live_band"]["picture"]).exists()
    assert Path(m["live_band"]["picture_ls6t"]).exists()          # ls6t's own picture (Paint keeps its stored view)
    xf, xt, yf, yt = (float(v) for v in m["live_band"]["picture_scale"].split(";"))
    assert (xf, xt) == (310.7, 730.7) and yt > yf                       # the band +-200 cm-1, y from the spectra
    assert m["live_band"]["red"] == {"cursor": True, "baseline": False}
    nat = dict(st, map=dict(st["map"], engine="native", live_band={"near_cm1": 520.7, "window_cm1": 30,
                                                                    "baseline": True}))
    m = run_inline({"m": nat})["studies"]["m"]
    assert m["live_band"]["red_on_the_map"] == {"cursor": True, "baseline": True}, m["live_band"]
    assert m["live_band"].get("picture_scale"), m["live_band"]          # a native map's points are in memory
    # a maintainer repairs one index of LabSpec's default cursors (.16-.18 wrote 535.7 into index 2)
    c = api.bridge_call("cursors", {"id": 0, "set": "2:0"})
    assert c["limits_after"].split(";")[2] == "0", c
    assert m["live_band"]["set"] == 1 and m["live_band"]["on"] == 0, m.get("live_band")
    assert Path(m["live_band"]["picture"]).exists()


def test_landing_threshold_reads_the_profile_and_one_step_cannot_hide_itself():
    """Nicola, 2026-11-25 (.25.15 at 1200): the threshold came from "this calibration's repeats" though the profile
    held still/moved values; and the laser line's SD (0.35) from 5 repeats with the step in them hid the step
    (repeat 2: laser line -0.59, Si -0.80, not followed). Now: laser_line_sd_cm1 (profile or learned), else the
    profile's still_sd_cm1 standing in (until .30.6), else the repeats' MAD."""
    import labspec_translator.runner as R
    from labspec_translator import store
    store.write("spectro_repeatability.json", {})
    prof = P.load()
    prof["spectrometer"]["repeatability"] = {"637.75@1200": {"still_sd_cm1": 0.15, "moved_sd_cm1": 0.25}}
    th = R.landing_threshold(prof, 637.75, 1200)
    # still_sd_cm1 no longer stands in (Nicola, 2026-11-30: an inflated 0.45 gave 1.35 cm-1): the default 0.2
    assert th["from"] == "default" and th["threshold_cm1"] == 0.6, th
    # a value learned before .25.18 (all repeats, steps included: 0.353) is not used
    store.write("spectro_repeatability.json", {"637.75@1200": {"laser_line_sd_cm1": 0.353}})
    assert R.landing_threshold(prof, 637.75, 1200)["from"] == "default"
    R.learn_laser_line_sd(637.75, 1200, "centred", 0.12, "a series (the spectrometer still)")
    th = R.landing_threshold(prof, 637.75, 1200)
    assert th["laser_line_sd_used_cm1"] == 0.12 and "measured" in th["from"]
    store.write("spectro_repeatability.json", {})
    prof["spectrometer"]["repeatability"]["637.75@1200"]["laser_line_sd_cm1"] = 0.3
    th = R.landing_threshold(prof, 637.75, 1200)
    assert "laser_line_sd_cm1" in th["from"] and th["threshold_cm1"] == pytest.approx(0.9)
    # Nicola's repeats: the first moved the laser line alone (+0.74), the second both (-0.59 / -0.80)
    prof["spectrometer"]["repeatability"] = {}
    reps = [{"laser_line": {"ok": True, "position_cm1": -4.0 + d}} for d in (0.74, -0.59, 0.0, 0.05, -0.05)]
    offs = [0.0, -0.80, 0.0, 0.05, -0.02]
    ls = R._landing_steps(reps, offs, prof, 637.75, 1200, "centred")
    assert "tightest" in ls["threshold"]["from"] and ls["threshold"]["threshold_cm1"] == 0.5
    fol = {s_["repeat"]: s_["followed"] for s_ in ls["steps"]}
    assert fol == {1: False, 2: True}, ls["steps"]
    assert ls["n_quiet"] == 3                    # the unfollowed jump is not learned as scatter (.25.19)
    assert "visible" in R.objective_laser_note("x100_VIS", 785.04) and not R.objective_laser_note("x100_VIS", 637.75)
    assert ls["offs_eff"][1] == pytest.approx(-0.21, abs=0.01)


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


def test_unfollowed_laser_line_drift_widens_the_expected_uncertainty():
    """Nicola, 2026-11-25 21:26: the laser line +1.7 from the calibration's, correctly not followed (Si moved +0.66,
    not alike), but the expected uncertainty stayed 0.25: half the unfollowed drift is now counted."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    run_inline({"c": cal})
    (bdir / "sim_laser_line_drift").write_text("1.7")
    sim._ll_drift_n_fixed = True
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 250, "exposure_s": 1},
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    s = run_inline({"s": sp})["studies"]["s"]
    (bdir / "sim_laser_line_drift").unlink()
    (bdir / "sim_laser_line").unlink()
    sim._ll_drift_n_fixed = False
    cu = s["checks"]["zero"]["correction_used"]
    assert cu["expected_uncertainty_cm1"] >= 0.8 and "not followed" in cu["expected_uncertainty_from"], cu
    assert cu["expected_uncertainty_parts"]["unfollowed_move"] >= 0.8        # its own part (.26.7), counted once
    tol_ = float(P.load()["checks"]["si_tol_cm1"])
    if cu["expected_uncertainty_cm1"] > tol_:
        quoted = [w for w in s["warnings"] if "good to about" in w]
        assert len(quoted) == 1 and f"+-{cu['expected_uncertainty_cm1']:.2f}" in quoted[0], quoted
    xcal.clear()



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


def test_first_landing_after_a_grating_change_learned_and_counted_where_nothing_can_be_followed():
    """Nicola, 2026-11-25 (T9.17): at 600, right after a grating change, Si read 522.19 / 522.12 with +-0.33: no
    laser line to follow there. The calibration's warm-up spectrum (the first landing after the change) against the
    repeats' median is learned, and counted after a grating change where nothing can be followed."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    store.write("spectro_repeatability.json", {})
    S.ensure(config.active_bridge_dir())
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "calibration": {"adjust": "ls6t", "repeats": 3},
           "video": {"before": False}}
    c = run_inline({"c": cal})["studies"]["c"]
    fl = c["calibration"].get("first_landing")
    assert fl is not None and "learned_cm1" in fl, c.get("warmup")
    rec_ = store.read("spectro_repeatability.json")
    rec_["532@600"].update(first_landing_cm1=1.2, first_landing_history=[1.2])       # one: not applied yet
    store.write("spectro_repeatability.json", rec_)
    sp0 = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    run_inline({"s": dict(sp0, setup=dict(SETUP))})
    s0 = run_inline({"s": sp0})["studies"]["s"]
    assert "first landing" not in str(s0["checks"]["zero"]["correction_used"].get("expected_uncertainty_from"))
    rec_ = store.read("spectro_repeatability.json")
    rec_["532@600"].update(first_landing_cm1=1.2, first_landing_history=[1.1, 1.2, 1.3])   # three: applied
    store.write("spectro_repeatability.json", rec_)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    run_inline({"s": dict(sp, setup=dict(SETUP))})                     # to 1800 first
    s = run_inline({"s": sp})["studies"]["s"]                          # then back to 600: a grating change
    cu = s["checks"]["zero"]["correction_used"]
    assert cu["expected_uncertainty_cm1"] >= 1.2 and "first landing" in cu["expected_uncertainty_from"], cu
    s = run_inline({"s": sp})["studies"]["s"]                          # no change: not counted
    assert "first landing" not in str(s["checks"]["zero"]["correction_used"].get("expected_uncertainty_from"))
    xcal.clear()
    store.write("spectro_repeatability.json", {})


def test_broad_laser_line_followed_only_where_the_raman_peaks_moved_alike():
    """600 gr/mm (Nicola, 2026-11-26): at 11:44 the broad laser line read +3.48 then +1.92 with no move while Si
    stayed: following it made Si worse; at 12:50 the laser hopped (line -5.1, Si -6.4) and not following left Si
    -5 cm-1 off, reliable. A broad line is followed only where a well fitted Raman peak moved alike (within max(1,
    25 %)); alone, it flags the move (uncertainty, recalibrate), and a move over 2 x the expected uncertainty with
    nothing followed is unreliable."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    store.write("spectro_repeatability.json", {})
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
           "acquire": {"center_cm1": 250, "exposure_s": 1}, "calibration": {"adjust": "ls6t"},
           "video": {"before": False}}
    run_inline({"c": cal})
    d = xcal.load()
    for v_ in d.values():                              # as if the line were 22.6 cm-1 wide (the XploRA at 600)
        for e_ in (v_.get("by_centre") or {}).values():
            e_["laser_line_fwhm_cm1"] = 60.0
    xcal._save(d)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=600),
          "acquire": {"center_cm1": 250, "exposure_s": 1},
          "process": {"peaks": [{"name": "Si", "near_cm1": 520.7}]}}
    # a real move of both (a hop or a landing): followed
    (bdir / "sim_landing").write_text("5.0")
    sim._landing_n = 0
    s = run_inline({"s": sp})["studies"]["s"]
    pl = s["checks"]["zero_correction"]["plateaus"]
    assert pl and pl[0]["applied"] and pl[0]["confirmed_by"] == ["Si"], pl
    assert abs(s["peaks_by_name"]["Si"]["position_cm1"] - 520.7) < 0.5
    assert s["peaks"][0]["window_cm1"] == 80.0                     # the requested peak's window scaled at 600
    (bdir / "sim_landing").unlink()
    # the line moving alone: not followed, flagged
    (bdir / "sim_laser_line_drift").write_text("3.0")
    sim._ll_drift_n_fixed = True
    s = run_inline({"s": sp})["studies"]["s"]
    pl = s["checks"]["zero_correction"]["plateaus"]
    assert pl and not pl[0]["applied"] and "moved alone" in pl[0]["not_applied_because"], pl
    assert abs(s["peaks_by_name"]["Si"]["position_cm1"] - 520.7) < 0.5
    assert any("calibrate again at this centre" in w for w in s["warnings"]), s["warnings"]
    cu = s["checks"]["zero"]["correction_used"]
    assert cu["expected_uncertainty_cm1"] >= 1.4, cu
    # a large move alone, over 2 x the expected uncertainty, nothing followed: unreliable
    (bdir / "sim_laser_line_drift").write_text("9.0")
    s = run_inline({"s": sp})["studies"]["s"]
    # (2026-12-03: one rule: the move not followed is its part of the uncertainty, over the tolerance)
    assert not s["reliable"] and any("unfollowed move" in u and "more than the tolerance" in u
                                     for u in s["unreliable_because"]), s["unreliable_because"]
    (bdir / "sim_laser_line_drift").unlink()
    sim._ll_drift_n_fixed = False
    (bdir / "sim_laser_line").unlink()
    xcal.clear()

def test_auto_peaks_skip_the_laser_line_drop_failed_fits_and_find_a_broad_band():
    """Nicola, 2026-11-26 (T9.18): without peak_cm1 the laser line at -3.35 (SNR 162) came first and Si second;
    failed fits were listed with no position; the ~950 second-order band was not found."""
    from labspec_translator import spectra as SP
    x = np.linspace(-100, 1200, 2600)
    rng_ = np.random.default_rng(3)
    y = (5000 * np.exp(-0.5 * (x / 3.0) ** 2) + 1000 * np.exp(-0.5 * ((x - 520.7) / 2.5) ** 2)
         + 60 * np.exp(-0.5 * ((x - 960) / 25.0) ** 2) + 100 + rng_.normal(0, 3, x.size))
    a = SP.analyze(x, y, {"baseline": {"degree": 1}})
    pos = [p["position_cm1"] for p in a["peaks"]]
    assert all(abs(p_) > 50 for p_ in pos) and any(abs(p_ - 520.7) < 1 for p_ in pos), pos
    assert any(abs(p_ - 960) < 10 for p_ in pos), pos
    assert all(p["ok"] for p in a["peaks"])
    # a not-detected peak has the same fields, null
    nd = SP.analyze(x, y, {"peaks": [{"name": "none", "near_cm1": 300.0}]})["peaks"][0]
    assert nd["ok"] is False and "position_cm1" in nd and nd["position_cm1"] is None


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


def test_t919_fixes_window_requested_peak_failure_confirmation_and_reporting():
    """Nicola, 2026-11-26 T9.19: the peak window at 600; reliable true with the requested peak failed; spikes
    flagged inside the requested peak's window; confirmed_by; auto_peaks_rejected always present; the pooled
    correction's window distance; a pooled correction hiding the per-centre ones from the drift check."""
    from labspec_translator import spectra as SP, xcal
    # the fit window widened to 9 points at a coarse sampling
    x = np.arange(400.0, 640.0, 4.5)
    y = 100 + 900 * np.exp(-0.5 * ((x - 520.7) / 2.0) ** 2)
    f = SP.fit_peak(x, y, 520.7, 30.0)
    assert f.get("window_widened") and f["ok"], f
    # a requested peak that fails makes the result unreliable
    S.ensure(config.active_bridge_dir())
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
          "process": {"peaks": [{"name": "ghost", "near_cm1": 700.0, "window_cm1": 20}]}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert not s["reliable"] and any("requested peak ghost" in u for u in s["unreliable_because"]), s
    # auto peaks: the rejected list is always there
    s = run_inline({"s": {k_: v_ for k_, v_ in sp.items() if k_ != "process"}})["studies"]["s"]
    assert "auto_peaks_rejected" in s and "auto_peaks_rejected" in s["spectra"][0]
    # measure_spectrum at 600: a 60 cm-1 window
    m = api.measure_spectrum(laser_nm=532, grating=600, objective="x100", filter="10%", peak_cm1=520.7,
                             inline=True, wait_total_s=60)
    assert m["study"]["process"]["peaks"][0]["window_cm1"] == 60
    # at_centre: the per-centre correction even when the stored one is pooled
    xcal.clear()
    xcal.store(637.75, 1200, -0.5, 1.0, "si", [], centre_nm=659.66, placement="centred", pool="pooled")
    xcal.store(637.75, 1200, -0.7, 1.0, "si", [], centre_nm=660.76, placement="centred", pool="pooled")
    assert xcal.get(637.75, 1200, 659.66, "centred").get("pooled")
    assert xcal.at_centre(637.75, 1200, 659.66, "centred")["a"] == -0.5
    xcal.clear()


def test_shutter_gate_finds_the_record_by_the_profile_laser(tmp_path):
    """2026-11-26 (T9.20): shutter 'hold' refused for a study asking 638, the verification recorded for 637.75."""
    from labspec_translator import shutter as SH
    _profile_with_shutter(tmp_path)
    prof = P.load()
    nm = [float(v["nm"]) for v in prof["lasers"].values()][0]
    assert SH.gate(prof, nm) is None
    assert SH.gate(prof, nm + 0.3) is None, SH.gate(prof, nm + 0.3)     # 638 asked, 637.75 verified (as people say it)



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



def test_calibration_after_the_laser_line_moved_is_stored_with_median_statistics():
    """2026-11-26 15:43 (.26.6): a good calibration was refused, "the laser line moved -1.2 cm-1 since the calibration,
    more than twice the expected uncertainty (+-0.00)": a calibration exists to replace a moved zero. And its block
    mixed the mean (offset_cm1) with the median (the correction) and showed repeat 0 only in lines."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    store.write("spectro_repeatability.json", {"532@1800": {"zero_drift_cm1_per_h": 1.061,
                                                            "zero_drift_history": [0.04, 2.08]}})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 0.5}, "calibration": {"adjust": "ls6t", "repeats": 3},
           "video": {"before": False}}
    run_inline({"c": cal})
    (bdir / "sim_xshift").write_text("1.2,1.0")          # the whole axis, laser line too, 1.2 cm-1 higher
    c = run_inline({"c": cal})["studies"]["c"]
    (bdir / "sim_xshift").unlink()
    (bdir / "sim_laser_line").unlink()
    assert c["reliable"], c["unreliable_because"]
    cc = c["calibration"]
    assert cc["stored_as"].startswith("per window centre"), cc["stored_as"]
    med = cc["repeats"]["median_cm1"]
    assert cc["offset_cm1"] == pytest.approx(med, abs=1e-3) and cc["lines"][0]["error_cm1"] == pytest.approx(med, abs=1e-3)
    assert cc["correction"]["a"] == pytest.approx(-med, abs=0.01)
    # the reported line is the repeats' median too (T9.23: snr and the top-level peak came from repeat 0)
    snrs = sorted(r_["peaks"][0]["snr"] for r_ in c["spectra"] if r_["peaks"][0].get("ok"))
    assert cc["snr"] == pytest.approx(float(np.median(snrs)), abs=0.01)
    assert c["peaks_by_name"]["Si"]["position_cm1"] == pytest.approx(cc["measured_cm1"], abs=0.05)
    # the old drift rate is gone from the store itself
    e = store.read("spectro_repeatability.json").get("532@1800") or {}
    assert "zero_drift_cm1_per_h" not in e and "zero_drift_history" not in e, e
    xcal.clear()
    store.write("spectro_repeatability.json", {})


def test_calibration_searches_the_reference_line_after_a_laser_mode_change():
    """T9.23 run 2 (2026-11-27 00:10, hold on): the laser line -14.0 against -4.6 and Si at ~510, outside its fit
    window: "the fit sits at the edge". The reference line is now searched where the laser line's move puts it, and
    the mode change is named; whatever the outcome, stored_as says what happened."""
    from labspec_translator import xcal, store
    xcal.clear()
    store.write("xcal_pending.json", {})
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 1}, "calibration": {"adjust": "ls6t", "repeats": 3},
           "video": {"before": False}}
    run_inline({"c": cal})
    (bdir / "sim_xshift").write_text("-9.5,1.0")          # under the half window (01:01): searched there all the same
    c9 = run_inline({"c": cal})["studies"]["c"]
    assert c9["checks"].get("laser_mode_change_cm1") == pytest.approx(-9.5, abs=0.5), c9["checks"]
    assert c9["peaks_by_name"]["Si"]["position_cm1"] == pytest.approx(511.2, abs=0.5)
    store.write("xcal_pending.json", {})
    (bdir / "sim_xshift").write_text("-20.0,1.0")         # the whole axis 20 cm-1 low: Si at ~500.7
    c = run_inline({"c": cal})["studies"]["c"]
    (bdir / "sim_xshift").unlink()
    (bdir / "sim_laser_line").unlink()
    assert c["checks"].get("laser_mode_change_cm1") == pytest.approx(-20.0, abs=0.5), c["checks"].get("laser_mode_change_cm1")
    assert any("laser mode change" in w for w in c["warnings"])
    assert c["peaks_by_name"]["Si"]["position_cm1"] == pytest.approx(500.7, abs=0.5)
    assert c["calibration"]["stored_as"].startswith("nothing stored"), c["calibration"]["stored_as"]   # a jump waits
    xcal.clear()
    store.write("xcal_pending.json", {})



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



def test_objective_plausibility_camera_roi_and_laser_log_by_objective():
    """2026-11-27: x10 was in place while LabSpec said x100 for part of the tests. A flat Raman focus scan at 'x100',
    and counts far from the last healthy check with the same objective and filter, flag it; the camera autofocus
    takes a region; the laser log is matched and cleared by objective."""
    import labspec_translator.runner as R
    # the camera region
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    _set_z_direction("+")
    (bdir / "sim_defocus").write_text("3.0")
    z0 = float(api.instrument("status")["status"]["z_um"])
    for roi in ([0.25, 0.5, 0.5, 0.75], "auto"):            # a structured part of the simulator's frame
        st = {"kind": "focus", "sample": {"name": "Si"}, "setup": dict(SETUP),
              "focus": {"autofocus": "camera", "camera": {"roi": roi}}}
        assert F.validate({"f": st})["f"]["ok"], F.validate({"f": st})["f"]["errors"]
        f = run_inline({"f": st})["studies"]["f"]["focus"]
        assert f["found"] and f["roi"] and f["z_um"] == pytest.approx(z0 + 3.0, abs=0.8), f
        run_inline({"m": {"kind": "move", "sample": {"name": "Si"}, "move": {"dz_um": z0 - f["z_um"], "stay": True}}})
    (bdir / "sim_defocus").unlink()
    bad = dict(st, focus={"autofocus": "camera", "camera": {"roi": [0.5, 0.2, 0.1, 1]}})
    assert any("focus.camera.roi" in e for e in F.validate({"f": bad})["f"]["errors"])
    # the laser log: by objective and filter, cleared by objective
    log_ = config.home() / R.LASER_LOG
    log_.parent.mkdir(parents=True, exist_ok=True)
    log_.write_text(json.dumps({"verdict": "healthy", "laser_nm": 532, "grating": 1200, "objective": "x10",
                                "filter": "10%", "si_counts_per_s": 50.0, "time": "t"}) + "\n")
    r = api.references_clear("laser_log", "x10")
    assert r["cleared"] == 1 and log_.read_text().strip() == ""


def test_laser_go_ahead_optional_with_an_interlocked_enclosure():
    """Nicola, 2026-11-27: the XploRA is fully enclosed and interlocked (the laser off with a door open): the
    per-request go-ahead before the laser fires is optional; set by a person in the profile."""
    S.ensure(config.active_bridge_dir())
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert s["checks"]["go_ahead"]["answer"] == "yes" and s["checks"]["go_ahead"]["answered_in"]   # asked (default)
    assert api.profile_set("safety.interlocked_enclosure", "true")["ok"]
    assert api.profile_set("safety.laser_go_ahead", "false")["ok"]
    r = run_inline({"s": sp})
    s = r["studies"]["s"]
    assert "not asked" in s["checks"]["go_ahead"], s["checks"].get("go_ahead")
    log_ = (Path(r["request"]) / "runner.log").read_text()
    assert "-> confirm" not in log_
    api.profile_set("safety.laser_go_ahead", "true")
    api.profile_set("safety.interlocked_enclosure", "false")


def test_laser_creep_with_the_raman_lines_is_not_settled():
    """Nicola, 2026-11-27, 532 just selected (after 785): the laser line -7.78, -7.87, -7.34, -6.94, -6.84 over five
    repeats and Si +0.83 with it; every step under the 0.572 threshold, so nothing was flagged and +2.69 was stored. A
    common creep over the threshold is the laser not settled: nothing stored."""
    import labspec_translator.runner as R
    lls = [-7.78, -7.87, -7.34, -6.94, -6.84]
    offs = [-2.70, -2.78, -2.40, -2.05, -1.95]
    cr = R._common_creep(lls, offs, 0.572)
    assert cr and cr["laser_line_cm1"] > 0.9 and cr["raman_cm1"] > 0.7, cr
    assert R._common_creep(lls, [-2.7, -2.6, -2.8, -2.65, -2.7], 0.572) is None       # Si stayed: not the laser
    assert R._common_creep([-7.3, -7.5, -7.2, -7.45, -7.3], offs, 0.572) is None       # the laser line steady
    assert R._common_creep(lls, offs, 1.5) is None                                     # under the threshold
    from labspec_translator import xcal
    xcal.clear()
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_landing").write_text("-0.44,-0.53,0.0,0.4,0.5,0.5,0.5")
    sim._landing_n = 0
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 1},
           "calibration": {"adjust": "ls6t", "repeats": 5}, "video": {"before": False}}
    try:
        c = run_inline({"c": cal})["studies"]["c"]
    finally:
        (bdir / "sim_landing").unlink(missing_ok=True)
        (bdir / "sim_laser_line").unlink(missing_ok=True)
    rp = c["calibration"]["repeats"]
    assert rp.get("laser_creep"), rp
    assert not c["reliable"] and any("not settled" in u for u in c["unreliable_because"]), c["unreliable_because"]
    assert c["calibration"]["stored_as"].startswith("nothing stored") and xcal.load() == {}
    assert c["calibration"]["zero_mode"] is None and c["calibration"]["zero_mode_if_stored"] == "absolute"


def test_si_width_reference_per_objective():
    """Nicola, 2026-11-27: 785 Si 5.44 cm-1 at x100 against 8.55 at x10 (the 300 um hole): the width reference is
    kept per objective; none yet at an objective: the width test is skipped, not compared with another lens."""
    import labspec_translator.runner as R
    R.store.write(R.SI_WIDTH, {})
    R.note_si_width(785, 1200, "x10", 8.55, 0.7, "a stored calibration")
    w, why, _ = R.si_width_reference(785, 1200, "centred", "x100")
    assert w is None and "x100" in why
    R.note_si_width(785, 1200, "x100", 5.44, 0.7, "a stored calibration")
    assert R.si_width_reference(785, 1200, "centred", "x100")[0] == pytest.approx(5.44)
    assert R.si_width_reference(785, 1200, "centred", "x10")[0] == pytest.approx(8.55)
    R.store.write(R.SI_WIDTH, {})


def test_settle_after_selecting_a_laser_counts_across_requests():
    """Nicola, 2026-11-27: 532 crept just after it was selected; 40 s was not enough. The settling after a selection
    (lasers.<k>.change_settle_s, default 120 s for calibrations and laser checks) is counted from the selection, also
    by a later request."""
    import labspec_translator.runner as R
    prof = P.load()
    assert plan.change_settle_s(prof, 532, "laser_check") == plan.CHANGE_SETTLE_DEFAULT_S == 120.0
    R.store.write(R.LASER_SELECTED, {})
    assert R.select_wait_s(prof, 532, "calibration", False) == 0.0        # never selected by ls6t: nothing known
    R.note_laser_selected(532)
    assert 110 < R.select_wait_s(prof, 532, "calibration", False) <= 120
    assert R.select_wait_s(prof, 532, "spectrum", False) == 0.0
    assert R.select_wait_s(prof, 532, "calibration", True) == 120.0
    R.store.write(R.LASER_SELECTED, {"532": 0})
    assert R.select_wait_s(prof, 532, "calibration", False) == 0.0


def test_hole_and_objective_keep_their_own_width_and_labspec_restart_is_said(monkeypatch):
    """Nicola, 2026-11-27 (532 x100): Si 7.13 cm-1 at hole 100, 10.59 at 300, 10.81 at 500, and 0.5-0.7 cm-1 apart;
    the hole read back as '300' and as '500 µm'; Z read 0 after a LabSpec restart with the stage at the focus."""
    import labspec_translator.runner as R
    from labspec_translator import bridge as B
    assert B.num_um("500 µm") == 500 and B.num_um("300") == 300 and B.num_um("12.5um") == 12.5
    R.store.write(R.SI_WIDTH, {})
    R.note_si_width(532, 1200, "x100", 7.13, 0.25, "a stored calibration", 100)
    assert R.si_width_reference(532, 1200, "centred", "x100", 300)[0] is None
    assert R.si_width_reference(532, 1200, "centred", "x100", 100)[0] == pytest.approx(7.13)
    assert "hole 100" in R.hole_fill_note(300) and R.hole_fill_note(100) == ""
    R.store.write(R.SI_WIDTH, {})
    monkeypatch.setenv("LS6T_CONFIRM", "off")
    assert config.confirm_policy() == "never"
    monkeypatch.delenv("LS6T_CONFIRM")
    R.store.write(R.LABSPEC_SESSION, {})
    # first seen by this version: the earlier start from the bridge starts' log (16:34 after 15:18 went unsaid)
    config.home().mkdir(parents=True, exist_ok=True)
    (config.home() / "warmup_log.jsonl").write_text(json.dumps({"labspec_started": "2026-11-27 09:00:00"}) + "\n")
    monkeypatch.setattr(B, "session_context", lambda: {"labspec_started": "2026-11-27 10:00:00"})
    assert "09:00:00" in (R.labspec_restart_note() or "")
    assert "labspec_restarted" in api.tool_status()
    R._focus_found_this_session()
    assert R.labspec_restart_note() is None
    monkeypatch.setattr(B, "session_context", lambda: {"labspec_started": "2026-11-27 16:00:00"})
    n = R.labspec_restart_note()
    assert n and "new zero" in n and R.labspec_restart_note() == n      # said until a focus is found
    R._focus_found_this_session()
    assert R.labspec_restart_note() is None
    R.store.write(R.LABSPEC_SESSION, {})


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


def test_dry_run_shows_the_shutter_hold_and_a_shutter_approval_can_be_withdrawn(tmp_path):
    """Nicola, 2026-11-27: get_inputs showed a plain acquire only; a verification on the wrong laser approved 637.75."""
    _profile_with_shutter(tmp_path)
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1, "shutter": "hold"}}
    inp = api.inputs(st)
    steps = inp.get("steps") or []
    hs = [s_ for s_ in steps if s_.get("verb") == "shutter_hold"]
    assert [h["state"] for h in hs] == ["on", "off"], inp
    from labspec_translator import shutter as SH, store
    store.write(SH.FILE, {"lasers": {"637.75": {"laser_nm": 637.75, "time": 0}}})
    assert api.references_clear("shutter", "637.75")["cleared"] == 1 and "637.75" not in SH.records()
    store.write(SH.FILE, {})


def test_settle_after_a_laser_change_with_the_hold(tmp_path):
    """Nicola, 2026-11-27 (.27.7, 16:44): 785 -> 532, the calibration's hold waited 0.0 s."""
    _profile_with_shutter(tmp_path)
    prof = P.load()
    for k_, v_ in prof["lasers"].items():
        v_["change_settle_s"] = 2.0
    P.save(prof)
    a = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, laser_nm=785.04, filter="10%"),
         "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "shutter": "hold"}}
    c = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1200),
         "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "shutter": "hold"},
         "calibration": {"adjust": "ls6t", "repeats": 3}, "video": {"before": False}}
    r = run_inline({"a": a, "c": c})
    s = r["studies"]["c"]
    hl = json.dumps({k: s.get(k) for k in ("laser_shutter", "shutter_hold", "checks")})
    assert '"open_wait_s": 2' in hl, hl[:3000]
    assert s["settle"]["settle_waited_s"] == 2.0 and "changed" in s["settle"]["why"], s["settle"]
    # no laser change: 0 with its reason
    r2 = run_inline({"c": c})["studies"]["c"]
    assert "settle_waited_s" in r2["settle"] and r2["settle"]["why"], r2["settle"]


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


def test_native_map_lists_spectra_and_phase_timing():
    """Smoke test 2026.11.28.8: native maps list parsed spectra in result['spectra'] and populate timing.acquire_phases_s."""
    S.ensure(config.active_bridge_dir())
    nat = {"kind": "map", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
           "map": {"x_um": [0, 2, 1], "y_um": [0, 2, 1], "engine": "native"}}
    m = run_inline({"m": nat})["studies"]["m"]
    assert m["points_measured"] == 9 and len(m["spectra"]) == 9
    ph = m["timing"]["acquire_phases_s"]
    assert ph and "t_acq_call_s" in ph and "t_write_s" in ph, m["timing"]
    assert m["timing"]["acquire_s"] > 0
    vbs = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    nm = vbs.split("Sub VMapNative")[1].split("End Sub")[0]
    assert 'res("t_acq_call_s")' in nm and 'res("t_write_s")' in nm and 'res("t_acquire_total_s")' in nm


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


def test_settling_progress_stage(monkeypatch):
    """2026.11.28.12: progress.json reports stage='settling' during shutter-hold settle waits."""
    import labspec_translator.runner_core as RC
    stages = []
    orig_progress = RC._progress
    def _spy(sd, **kw):
        if "stage" in kw:
            stages.append(kw["stage"])
        return orig_progress(sd, **kw)
    monkeypatch.setattr(RC, "_progress", _spy)
    import labspec_translator.studies as ST
    monkeypatch.setattr(ST, "_progress", _spy)
    S.ensure(config.active_bridge_dir())
    # force a tiny warmup_s so settling runs before measuring without needing a shutter motor
    monkeypatch.setattr(ST, "warmup_s", lambda *a, **kw: 0.1)
    run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
                      "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}})
    assert "settling" in stages and "measuring" in stages, stages
    assert stages.index("settling") < stages.index("measuring"), stages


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


def test_numeric_readbacks_all_paths():
    """2026.11.28.15: grating, laser_nm, and hole_um are numeric (int/float, not str) across bridge status,
    _readback_got(), setup.before/after, and api.set_instrument()."""
    import labspec_translator.runner_core as RC
    from labspec_translator.bridge import Bridge
    S.ensure(config.active_bridge_dir())
    # 1) _readback_got
    assert type(RC._readback_got({"mode": "value"}, {"value": "1200", "label": "1200 (750nm)"})) is int
    assert type(RC._readback_got({"mode": "value"}, {"value": "637.75", "label": "637.75"})) is float
    assert type(RC._readback_got({"mode": "value"}, {"value": "100", "label": "100 µm"})) is int
    # 2) bridge status
    b = Bridge(config.active_bridge_dir())
    st = b.call("status", timeout_s=15, **RC.motor_args(P.load()))
    assert isinstance(st["grating"], (int, float)) and not isinstance(st["grating"], bool), st
    assert isinstance(st["laser_nm"], (int, float)) and not isinstance(st["laser_nm"], bool), st
    assert isinstance(st["hole_um"], (int, float)) and not isinstance(st["hole_um"], bool), st
    # 3) setup.before & setup.after in a run_inline study
    s = run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"},
                          "setup": dict(SETUP, grating=1200, hole_um=100),
                          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}})["studies"]["s"]
    for side in ("before", "after"):
        d = s["setup"][side]
        for k in ("grating", "laser_nm", "hole_um"):
            assert isinstance(d[k], (int, float)) and not isinstance(d[k], bool), (side, k, type(d[k]), d[k])
    # 4) api.set_instrument
    res = api.set_instrument({"grating": 1200, "laser_nm": 532, "hole_um": 100})
    assert res["ok"], res
    for side in ("before", "after"):
        for k in ("grating", "laser_nm", "hole_um"):
            assert isinstance(res[side][k], (int, float)), (side, k, res[side][k])
    for mv in res["moves"]:
        if mv["set"] in ("grating", "laser", "hole"):
            assert isinstance(mv["got"], (int, float)), mv


def test_part1_28_15_fixes(monkeypatch):
    """2026.11.28.15: calibration correction_used + before_labspec_restart, refocus counts_after_measured &
    profile_suspect, reference_defocused_suspect vs objective_suspect, centre_far unreliable, laser_health
    centre matching + no_baseline, and progress.json stages_seen."""
    import json as _j
    import numpy as np
    from labspec_translator import analysis as A, runner as R, studies as ST, xcal, store
    prof = P.load()
    S.ensure(config.active_bridge_dir())
    xcal.clear()
    try:
        # 1) calibrate_si includes checks.zero.correction_used with before_labspec_restart
        cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP, grating=1200, hole_um=100),
               "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
               "calibration": {"adjust": "ls6t", "repeats": 2, "refocus": True}}
        out1 = run_inline({"c": cal})
        c1 = out1["studies"]["c"]
        cu1 = c1["checks"]["zero"]["correction_used"]
        assert "before_labspec_restart" in cu1 and cu1["before_labspec_restart"] is None, cu1
        # refocus_result measures counts_after after move and reports absolute Z
        rf = c1["calibration"]["refocus_result"]
        assert rf["counts_after_measured"] is True and rf["z_before_abs_um"] is not None, rf
        assert isinstance(rf["z_asked_um"], list) and isinstance(rf["z_readback_um"], list), rf
        # progress.json recorded stages_seen including focusing
        prog = R.read_json(Path(out1["request"]) / "c" / "progress.json", {})
        seen = [e["stage"] for e in prog.get("stages_seen") or []]
        assert "focusing" in seen and "measuring" in seen and seen.index("focusing") < seen.index("measuring"), seen

        # 2) Second calibration sees prior correction with before_labspec_restart=True when restarted later
        R.store.write(R.LABSPEC_SESSION, {"started": "2099-01-01 00:00:00"})
        c2 = run_inline({"c2": cal})["studies"]["c2"]
        cu2 = c2["checks"]["zero"]["correction_used"]
        assert cu2["before_labspec_restart"] is True and cu2["labspec_started"] == "2099-01-01 00:00:00", cu2
        R.store.write(R.LABSPEC_SESSION, {})

        # 3) centre_far adds window-centre mismatch to unreliable_because
        s_far = run_inline({"sf": {"kind": "spectrum", "sample": {"name": "Si"},
                                   "setup": dict(SETUP, grating=1200, hole_um=100),
                                   "acquire": {"center_cm1": 2500.0, "exposure_s": 0.2}}})["studies"]["sf"]
        assert any("correction from another window centre" in u for u in s_far.get("unreliable_because", [])), s_far

        # 4) laser_health: >2.5x counts with same objective -> reference_defocused_suspect (NOT objective_suspect);
        #    different window centre ignored -> no_baseline
        tmp = config.home() / "tmp_high_counts.txt"
        x = np.linspace(-30, 600, 1200)
        y = 100.0 + 3000.0 * np.exp(-0.5 * ((x - 520.7) / 1.8) ** 2) + 5000.0 * np.exp(-0.5 * ((x - 0.0) / 1.0) ** 2)
        tmp.write_text("# x_unit=1/cm\n" + "\n".join(f"{xi:.4f}\t{yi:.4f}" for xi, yi in zip(x, y)))
        old_sw = store.read(A.SI_WIDTH)
        old_log_p = config.home() / A.LASER_LOG
        old_log_txt = old_log_p.read_text(encoding="utf-8") if old_log_p.exists() else None
        try:
            store.write(A.SI_WIDTH, {A._sw_key(532.0, 1200.0, "x100", 100): {
                "fwhm_cm1": 4.0, "time": "2026-11-28T00:00:00", "from": "healthy check"}})
            old_log_p.write_text(_j.dumps({"verdict": "healthy", "laser_nm": 532.0, "grating": 1200.0,
                                           "si_counts_per_s": 1000.0, "si_fwhm_cm1": 4.0, "hole_um": 100.0,
                                           "objective": "x100", "filter": None,
                                           "centre_nm": round(P.shift_to_nm(260.0, 532.0), 2),
                                           "time": "2026-11-28T00:00:00"}) + "\n", encoding="utf-8")
            hc_hi = A.laser_health(prof, 532.0, 1200.0, tmp, 1.0, "centred", "x100", None, 100, 260.0, refocused=True)
            assert not hc_hi.get("objective_suspect"), hc_hi
            assert hc_hi.get("reference_defocused_suspect") is True, hc_hi
            assert any("reference may have been defocused" in r for r in hc_hi["reasons"]), hc_hi["reasons"]
            # Different window centre + no width baseline -> no_baseline (and must NOT auto-seed baselines)
            store.write(A.SI_WIDTH, {})
            hc_nb = A.laser_health(prof, 532.0, 1200.0, tmp, 1.0, "centred", "x100", None, 100, 900.0)
            assert hc_nb.get("no_baseline") is True and hc_nb.get("health_counts_ratio") is None, hc_nb
            assert hc_nb.get("counts_baseline") is False and hc_nb.get("si_width_reference_set") is False, hc_nb
            assert "no healthy baseline" in str(hc_nb.get("baseline_note")), hc_nb
            # Seed baseline explicitly from the known-good 260 cm-1 entry
            seeded = api.references_baseline_set(532, "2026-11-28T00:00:00")
            assert seeded["ok"] and seeded["si_width_set"] and seeded["counts_baseline_set"], seeded
        finally:
            tmp.unlink(missing_ok=True)
            store.write(A.SI_WIDTH, old_sw if old_sw is not None else {})
            if old_log_txt is not None:
                old_log_p.write_text(old_log_txt, encoding="utf-8")
            else:
                old_log_p.unlink(missing_ok=True)
    finally:
        R.store.write(R.LABSPEC_SESSION, {})
        xcal.clear()


def test_grating_settle_and_spectro_approach_breakdown():
    """2026.11.28.17: move_extra passes post_settle_s from timing.grating_settle_s (default 3 s since .30.6) for grating moves,
    and bridge_main.vbs + PHASES break down t_spectro_approach_s into readback, call, and wait."""
    import labspec_translator.runner_core as RC
    prof = P.load()
    assert prof["timing"]["grating_settle_s"] == 3.0
    ex = RC.move_extra(prof, prof["motors"]["grating"])
    assert ex.get("post_settle_s") == 3.0, ex
    # plan.setup_parts / plan.estimate includes grating_settle_s when grating changes, 0 when already set
    st_g = {"kind": "spectrum", "setup": {"laser_nm": 532, "grating": 1200}, "acquire": {"center_cm1": 520.7}}
    assert plan.setup_parts(st_g, prof)["grating"] == pytest.approx(prof["timing"]["grating_s"] + 3.0)
    assert plan.setup_parts(st_g, prof)["spectrometer_after_grating"] == 53.0     # LabSpec's first move after it
    assert plan.setup_parts(st_g, prof, {"grating": 1200})["grating"] == 0.0
    ex_other = RC.move_extra(prof, prof["motors"]["filter"])
    assert "post_settle_s" not in ex_other, ex_other
    phase_keys = {k for k, _ in RC.PHASES}
    for k in ("t_spectro_readback_s", "t_spectro_jog_call_s", "t_spectro_jog_wait_s",
              "t_spectro_approach_call_s", "t_spectro_approach_wait_s"):
        assert k in phase_keys, k
    vbs = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
    vm = vbs.split("Sub VMove")[1].split("End Sub")[0]
    assert 'postSettle = ParseNum(GetP(cmd, "post_settle_s", "0"))' in vm
    assert 'res("post_settle_s")' in vm
    va = vbs.split("Sub VAcquireInner")[1].split("End Sub")[0]
    for tok in ('res("spectro_before_nm")', 'res("t_spectro_readback_s")',
                'res("t_spectro_jog_call_s")', 'res("t_spectro_jog_wait_s")',
                'res("t_spectro_approach_call_s")', 'res("t_spectro_approach_wait_s")'):
        assert tok in va, tok


def test_warmup_recomputed_and_532_clipped_soft_broadening(monkeypatch):
    """2026.11.28.19: log_warmup recomputes live session_context and last_grating_set on every call; 532 laser line
    is marked clipped=True and Si broadening uses softened wording."""
    import numpy as np
    from labspec_translator import analysis as A, bridge as B, store
    # 1) log_warmup recomputes session_context and last_grating_set on repeat calls
    n = {"c": 0}
    def _fake_ctx():
        n["c"] += 1
        return {"labspec_running_min": float(n["c"] * 10)}
    monkeypatch.setattr(B, "session_context", _fake_ctx)
    ping = {"warmup": "started=2026-11-28T11:00:00;grating_at=1200;Grating=0.3", "version": "1"}
    w1 = api.log_warmup(ping)
    w2 = api.log_warmup(ping)
    assert w1["labspec_running_min"] == 10.0 and w2["labspec_running_min"] == 20.0, (w1, w2)

    # 2) 532 nm laser line marked clipped=True and softened broadening message
    prof = P.load()
    tmp = config.home() / "tmp_532_broad.txt"
    x = np.linspace(-30, 600, 1200)
    y = 100.0 + 900.0 * np.exp(-0.5 * ((x - 520.7) / 3.0) ** 2) + 5000.0 * np.exp(-0.5 * ((x - 0.0) / 2.8) ** 2)
    tmp.write_text("# x_unit=1/cm\n" + "\n".join(f"{xi:.4f}\t{yi:.4f}" for xi, yi in zip(x, y)))
    old_sw = store.read(A.SI_WIDTH)
    try:
        store.write(A.SI_WIDTH, {A._sw_key(532.0, 1200.0, "x100", 100): {
            "fwhm_cm1": 4.0, "time": "2026-11-28T00:00:00", "from": "healthy check"}})
        hc = A.laser_health(prof, 532.0, 1200.0, tmp, 1.0, "centred", "x100", None, 100, 260.0)
        assert "clipped" in hc and hc["clipped"] in (True, False, None), hc
        assert any("Si broadened: laser, alignment or confocal hole; check before trusting" in r for r in hc["reasons"]), hc["reasons"]
        # Dynamic clipping detection:
        # (a) no measured cutoff -> None
        c_none, _ = A._laser_line_clipped(x, y, {"ok": True, "position_cm1": 0.0, "fwhm_cm1": 6.5}, cut=None)
        assert c_none is None
        # (b) broad FWHM >= 5 AND near cutoff -> True; broad FWHM far from cutoff (real multimode) -> False
        c_near_broad, _ = A._laser_line_clipped(x, y, {"ok": True, "position_cm1": 0.0, "fwhm_cm1": 6.5}, cut=5.0)
        assert c_near_broad is True
        c_far_broad, _ = A._laser_line_clipped(x, y, {"ok": True, "position_cm1": 0.0, "fwhm_cm1": 6.5}, cut=80.0)
        assert c_far_broad is False
        # (c) directional asymmetry: short wing on filter side -> True; long wing on filter side (side mode) -> False
        y_asym = np.where(x >= 0.0, 100.0 + 5000.0 * np.exp(-0.5 * (x / 0.6) ** 2),
                          100.0 + 5000.0 * np.exp(-0.5 * (x / 2.2) ** 2))
        c_short_filt, _ = A._laser_line_clipped(x, y_asym, {"ok": True, "position_cm1": 0.0, "fwhm_cm1": 3.0}, cut=50.0)
        assert c_short_filt is True
        c_long_filt, _ = A._laser_line_clipped(x, y_asym, {"ok": True, "position_cm1": 0.0, "fwhm_cm1": 3.0}, cut=-50.0)
        assert c_long_filt is False
    finally:
        tmp.unlink(missing_ok=True)
        store.write(A.SI_WIDTH, old_sw if old_sw is not None else {})


def test_28_22_fixes(monkeypatch):
    """2026.11.28.22: stages_seen in final result, refocus_counts_ratio vs health_counts_ratio, restart-aware
    last_grating_set, optics_check.spectro_before_nm, legacy correction note in calibrate_si, and refused
    calibration not recording perf zero."""
    from labspec_translator import bridge as B, runner_core as RC, xcal
    # 1) optics_record includes spectro_before_nm
    oc = RC.optics_record({"spectro_before_nm": "818.5", "spectro_before_acq": "539.46"})
    assert oc["spectro_before_nm"] == 818.5 and oc["spectro_before_acq"] == 539.46, oc
    # 2) log_warmup marks last_grating_set unknown since LabSpec restart and records grating_at_startup
    monkeypatch.setattr(B, "session_context", lambda: {"labspec_started": "2099-01-01 12:00:00", "labspec_running_min": 5.0})
    RC.note_grating_set(1800, 1800, "test")
    w = api.log_warmup({"warmup": "started=2099-01-01T12:00:01;grating_at=1200;Grating=0.2", "version": "1"})
    assert w["last_grating_set"] == "unknown since LabSpec restart", w
    assert w["grating_at_startup"] == 1200, w
    # 3) stages_seen in final result + refocus_counts_ratio + legacy correction note in calibrate_si
    S.ensure(config.active_bridge_dir())
    xcal.clear()
    try:
        xcal._save({"532@1200": {"a": 1.11, "b": 1.0, "time": "2026-11-27T10:00:00", "reference": "si"}})
        c = run_inline({"c": {"kind": "calibration", "sample": {"name": "Si"},
                              "setup": dict(SETUP, grating=1200, hole_um=100),
                              "acquire": {"center_cm1": 520.7, "exposure_s": 0.2},
                              "calibration": {"adjust": "ls6t", "repeats": 2, "refocus": True}}})["studies"]["c"]
        assert c.get("stages_seen") and any(e["stage"] == "done" for e in c["stages_seen"]), c.get("stages_seen")
        rf = c["calibration"]["refocus_result"]
        assert "refocus_counts_ratio" in rf and "counts_ratio" not in rf, rf
        cu = c["checks"]["zero"]["correction_used"]
        assert "legacy 532@1200" in cu.get("note", "") and "not applied" in cu.get("note", ""), cu
        # 4) acquire.spectro_reland validates and bridge_main.vbs supports spectro_double_land
        from labspec_translator import format as F
        ok_rl = F.validate({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
                                  "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "spectro_reland": True}}})
        assert ok_rl["s"]["ok"], ok_rl
        bad_rl = F.validate({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
                                   "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "spectro_reland": "yes"}}})
        assert not bad_rl["s"]["ok"]
        vbs = api.compose_vbs(config.active_bridge_dir(), config.home())["ls6t_bridge.vbs"]
        assert 'GetP(cmd, "spectro_double_land", "0") = "1"' in vbs and 'res("t_spectro_reland_s")' in vbs
    finally:
        xcal.clear()


def test_focus_scan_dark_says_no_light_and_centres_on_the_current_z():
    """Nicola, 2026-11-30: a fine scan read <= 4 counts at every step (the held shutter had closed): 'no light', not
    'no peak'; and after a +4 um move the next scan was still centred on the old focus."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_no_light").write_text("1")
    try:
        r = run_inline({"f": {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP}})["studies"]["f"]
    finally:
        (bdir / "sim_no_light").unlink()
    assert r["focus"].get("no_light") and r["unreliable_because"][0].startswith("no light"), r["unreliable_because"]
    assert "shutter closed or laser off" in r["focus"]["why"]           # said after the one 4x exposure retry
    st = run_inline({"m": {"kind": "move", "sample": {"name": "Si"}, "move": {"dz_um": 4.0, "snapshot": False}},
                     "f": {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP}})
    f_ = st["studies"]["f"]["focus"]
    z_after_move = st["studies"]["m"]["move"]["z_um"]
    assert f_["scan_centre_um"] == pytest.approx(z_after_move, abs=0.05) and "current" in f_["scan_centre_from"], f_
    assert f_.get("request_focus_before_um") is not None
    assert F.validate({"f": {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP,
                             "focus": {"scan": {"centre": "focus"}}}})["f"]["ok"]


def test_a_held_shutter_found_closed_is_opened_again(tmp_path):
    """Nicola, 2026-11-30: a hold carried into the next study read the shutter 'Off' (shutter_held 1): the bridge
    now opens it again, at the hold's renewal and before every held acquisition, and the result says so."""
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    a = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
         "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "shutter": "hold"}}
    (bdir / "sim_hold_found_closed").write_text("renew")
    st = run_inline({"a": a, "b": dict(a)})
    b = st["studies"]["b"]
    assert b["shutter_hold"]["found_closed_and_reopened"] == 1, b["shutter_hold"]
    # each one logged with how long the hold had been in place and how long nothing had come (Nicola, 2026-11-30)
    lines_ = (config.home() / "shutter_found_closed.jsonl").read_text().splitlines()
    assert lines_ and json.loads(lines_[-1])["since_last_cmd_s"] == 3.5 and json.loads(lines_[-1])["hold_age_s"] == 12.0
    assert any("after the previous command" in w for w in b["warnings"]), b["warnings"]
    assert any("opened it again" in w for w in b["warnings"]), b["warnings"]
    (bdir / "sim_hold_found_closed").write_text("acq")
    st = run_inline({"a": a})
    a_ = st["studies"]["a"]
    assert a_["shutter_hold"]["found_closed_and_reopened"] == 1 and any("before an acquisition" in w
                                                                        for w in a_["warnings"]), a_["warnings"]


def test_double_landing_after_a_grating_return_by_default():
    """Nicola, 2026-11-30: after returns from 600 and 1800 the spectrum landed +1.08 / +0.92 cm-1 off with the
    read-back on target; landed again -0.08 / -0.35. The double landing is on by default, also after a grating set by
    an earlier request or `instrument set`, and the grating's post-move settle is reported."""
    import labspec_translator.runner as R
    assert P.load()["spectrometer"]["double_landing_after_grating"] is True
    S.ensure(config.active_bridge_dir())
    assert api.set_instrument({"grating": 1200})["ok"]
    assert api.set_instrument({"grating": 1800})["ok"]
    assert R.grating_landing_pending()
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    s_ = run_inline({"s": sp})["studies"]["s"]   # the grating is already 1800 here: set by the earlier call
    assert not R.grating_landing_pending()
    ph_ = s_["timing"]["acquire_phases_s"]       # the second landing's jog timed on its own (Nicola, 2026-11-30)
    assert "t_spectro_reland_s" in ph_ and "t_reland_jog_call_s" in ph_ and "t_reland_jog_s" in ph_, ph_
    assert api._move_timing({"seconds": 15.4, "post_settle_s": "15.0"})["post_settle_s"] == 15.0
    # the bridge never skips a double landing when the read-back is already on target
    vbs = (Path(R.__file__).parent / "vbs" / "bridge_main.vbs").read_text(encoding="utf-8")
    assert 'GetP(cmd, "spectro_double_land", "0") <> "1" Then' in vbs


def test_landing_threshold_capped_and_calibration_relative_to_the_laser_line():
    """Nicola, 2026-11-30 (532): Si and the laser line moved together, SD 0.294; Si - laser line 523.96, 524.00,
    524.05, 523.76, 524.15 (SD 0.15); the learned laser-line scatter had grown 0.17 -> 0.43 with unfollowed landing
    jitter, so a 0.72 step against 0.738 was not followed. The learned value is capped (0.2) and the repeats are judged
    relative to the laser line when that is clearly tighter."""
    import labspec_translator.runner as R
    from labspec_translator import store, xcal
    store.write("spectro_repeatability.json", {"532@1800": {"laser_line_sd_cm1": 0.43, "laser_line_sd_v": R.LL_SD_VERSION}})
    t_ = R.landing_threshold(P.load(), 532, 1800)
    assert t_["laser_line_sd_used_cm1"] == 0.2 and t_["capped_from_cm1"] == 0.43 and t_["threshold_cm1"] == 0.6, t_
    store.write("spectro_repeatability.json", {"532@1800": {"laser_line_sd_cm1": 0.4, "laser_line_sd_v": 2}})
    assert R.spectro_repeatability(P.load(), 532, 1800).get("laser_line_sd_cm1") is None     # an old version: dropped
    store.write("spectro_repeatability.json", {})
    xcal.clear()
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_landing").write_text("0.0,0.45,-0.35,0.3,-0.4,0.2,-0.2")
    sim._landing_n = 0
    cal = {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
           "acquire": {"center_cm1": 250, "exposure_s": 1},
           "calibration": {"adjust": "ls6t", "repeats": 5}, "video": {"before": False}}
    try:
        c = run_inline({"c": cal})["studies"]["c"]
    finally:
        (bdir / "sim_landing").unlink(missing_ok=True)
        (bdir / "sim_laser_line").unlink(missing_ok=True)
    rp = c["calibration"]["repeats"]
    rel = rp.get("relative_to_laser_line")
    assert rel and rel["sd_relative_cm1"] < 0.7 * rel["sd_absolute_cm1"], rp
    assert rp["sd_cm1"] < 0.2 and c["calibration"].get("zero_mode") in ("absolute", None), rp
    assert abs(rp["median_cm1"]) < 0.3, rp
    assert "relative_not_used_because" not in rp
    # no landing scatter: relative is not tighter, and the result says why (with both SDs)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_landing").write_text("0")
    sim._landing_n = 0
    try:
        c2 = run_inline({"c": cal})["studies"]["c"]
    finally:
        (bdir / "sim_landing").unlink(missing_ok=True)
        (bdir / "sim_laser_line").unlink(missing_ok=True)
    why = c2["calibration"]["repeats"].get("relative_not_used_because") or ""
    assert "not tight enough" in why and "ratio" in why or "not less than on their own" in why, why
    # no laser line in the window: said too
    c3 = run_inline({"c": dict(cal, acquire={"center_cm1": 520.7, "exposure_s": 1})})["studies"]["c"]
    assert "laser line" in (c3["calibration"]["repeats"].get("relative_not_used_because") or ""), \
        c3["calibration"]["repeats"]
    xcal.clear()


def test_restart_note_ignores_a_stopped_bridge_and_an_earlier_start(monkeypatch):
    """Nicola, 4 Dec (ls6t ui at 01:13): "LabSpec was restarted (16:46:16; before: 23:24:15)": the bridge had been
    silent for 8 h, its last heartbeat gave LabSpec's start of the afternoon, and that was taken as a restart back
    from the evening's start, and stored over it. A stopped bridge's values do not count; an earlier start is an old
    reading, never a restart, and never replaces the stored one."""
    import labspec_translator.runner as R
    from labspec_translator import bridge as B
    rec = {"started": "2026-12-03 23:24:15", "previous": "2026-12-03 16:46:16", "focus_found": True}
    R.store.write(R.LABSPEC_SESSION, dict(rec))
    stale = {"labspec_started": "2026-12-03 16:46:16", "bridge_started": "2026-12-03 16:46:35", "bridge_live": False,
             "labspec_started_stale": True}
    monkeypatch.setattr(B, "session_context", lambda: dict(stale))
    assert R.labspec_restart_note() is None and R.store.read(R.LABSPEC_SESSION) == rec
    # a live reading of an earlier start (a clock or a source that lags): not a restart, nothing stored
    monkeypatch.setattr(B, "session_context", lambda: {"labspec_started": "2026-12-03 16:46:16", "bridge_live": True})
    assert R.labspec_restart_note() is None and R.store.read(R.LABSPEC_SESSION) == rec
    # a restart still pending (no focus yet): an earlier reading keeps the stored note, unchanged
    R.store.write(R.LABSPEC_SESSION, dict(rec, focus_found=False))
    n = R.labspec_restart_note()
    assert n and "23:24:15" in n and "16:46:16" in n and R.store.read(R.LABSPEC_SESSION)["started"] == rec["started"]
    # a later start, from LabSpec's windows while the bridge is stopped: a real restart
    R.store.write(R.LABSPEC_SESSION, dict(rec))
    monkeypatch.setattr(B, "session_context", lambda: {"labspec_started": "2026-12-04 08:00:00", "bridge_live": False,
                                                       "bridge_started": "2026-12-03 16:46:35"})
    n = R.labspec_restart_note()
    assert n and "2026-12-04 08:00:00" in n and "before: 2026-12-03 23:24:15" in n
    R.store.write(R.LABSPEC_SESSION, {})
    # session_context marks a stopped bridge's LabSpec start
    monkeypatch.undo()
    monkeypatch.setattr(B, "labspec_windows", lambda: None)
    hb = {"state": "idle", "age_s": 30157.7, "labspec_started": "2026-12-03 16:46:16",
          "bridge_started": "2026-12-03 16:46:35"}
    monkeypatch.setattr(B.Bridge, "heartbeat", lambda self: dict(hb))
    sc = B.session_context()
    assert sc["bridge_live"] is False and sc["labspec_started_stale"] and "last heartbeat" in sc["labspec_started_from"]
    hb["age_s"] = 1.0
    sc = B.session_context()
    assert sc["bridge_live"] is True and "labspec_started_stale" not in sc
    assert B.hb_alive({"state": "busy", "blocking": 1, "blocking_s": 100, "age_s": 60})
    assert not B.hb_alive({"state": "stopped", "age_s": 0}) and not B.hb_alive(None)


def test_z_offsets_refused_after_a_labspec_restart_until_a_focus(monkeypatch):
    """Nicola, 2026-11-30: after a LabSpec restart Z reads from a new zero. Z offsets wait for a focus found in the new
    session; a focus study (or autofocus) clears it."""
    import labspec_translator.runner as R
    from labspec_translator import bridge as B
    R.store.write(R.LABSPEC_SESSION, {"started": "2026-11-30 09:00:00", "previous": None, "focus_found": True})
    monkeypatch.setattr(B, "session_context", lambda: {"labspec_started": "2026-11-30 13:38:00"})
    S.ensure(config.active_bridge_dir())
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "points": [{"dz_um": 2.0}]}
    s = run_inline({"s": sp})["studies"]["s"]
    txt = json.dumps({k: s.get(k) for k in ("why", "unreliable_because", "warnings")})
    assert "Z offsets" in txt and "refused" in txt, txt[:1500]
    st = run_inline({"f": {"kind": "focus", "sample": {"name": "Si"}, "setup": SETUP}, "s": sp})
    assert st["studies"]["f"]["focus"]["found"]
    s2 = st["studies"]["s"]
    assert "refused" not in json.dumps(s2.get("unreliable_because")), s2.get("unreliable_because")
    assert R.labspec_restart_note() is None
    R.store.write(R.LABSPEC_SESSION, {})


def test_set_up_move_times_learned_per_direction():
    """Nicola, 2026-11-30: the hole back to 100 took 3.7-4.1 s, to 300 1.2-1.6 s, against a fixed 2 s in estimates."""
    from labspec_translator import store
    store.write(plan.MOVE_TIMES, {})
    S.ensure(config.active_bridge_dir())
    assert api.set_instrument({"hole_um": 100})["ok"]
    assert api.set_instrument({"hole_um": 300})["ok"]
    assert api.set_instrument({"hole_um": 100})["ok"]
    d = store.read(plan.MOVE_TIMES)
    assert "hole_um:300->100" in d and "hole_um:100->300" in d, d
    plan.note_move_time("hole_um", 300, 100, 4.0)
    parts = plan.setup_parts({"kind": "spectrum", "setup": dict(SETUP, hole_um=100)}, P.load(), {"hole_um": 300})
    assert parts["hole"] == plan.learned_move_s("hole_um", 300, 100), parts
    store.write(plan.MOVE_TIMES, {})


def test_stage_frame_relative_or_absolute_with_every_result():
    """Nicola, 2026-11-30: LabSpec's "XY coordinates: Relative" showed -16.8, 5.5 in the afternoon for a spot at
    -809.4, 84.0 in the morning. Every result says in which coordinates its XY are, with the absolute position
    (Xabs / Yabs) per spectrum; Z's zero resets on a restart, said too."""
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    s = run_inline({"s": sp})["studies"]["s"]
    assert s["stage_frame"]["xy_coordinates"] == "absolute", s["stage_frame"]
    (bdir / "sim_xy_relative").write_text("-792.6,78.5")
    try:
        st = run_inline({"s": sp})
    finally:
        (bdir / "sim_xy_relative").unlink()
    s = st["studies"]["s"]
    fr = s["stage_frame"]
    assert fr["xy_coordinates"] == "relative" and fr["xy_origin_offset_um"] == [-792.6, 78.5], fr
    assert "resets on a LabSpec restart" in fr["z_coordinates"]
    pt = s["spectra"][0]["stage"]
    assert pt["x_abs_um"] == pytest.approx(pt["x_um"] - 792.6, abs=1e-3), pt
    start = json.loads((Path(st["request"]) / "start.json").read_text())
    assert start["stage_frame"]["xy_coordinates"] == "relative"


def test_z_travel_cap_per_objective_and_profile_clearance():
    """Nicola, 2026-11-30: x100_VIS at focus on the Si wafer, the gap a bit under 1 mm by eye: Z travel +-100 um
    around the focus for x100 whatever limits.max_dz_um says (a person raises the cap to override), and the clearance
    kept in the profile."""
    prof = P.load()
    prof["limits"]["max_dz_um"] = 500.0
    zl = plan.z_limits(prof, "x100_VIS")
    assert zl["travel_cap_um"] == 100.0 and zl["away_um"] == 100.0 and zl["toward_um"] <= 100.0, zl
    assert "z_travel_um_by_objective" in (plan.z_check(dict(zl, toward_sign=1), -150.0) or "")
    assert plan.z_limits(prof, "x50")["away_um"] == 500.0
    prof["limits"]["z_travel_um_by_objective"]["100"] = 300.0           # a person overrides
    assert plan.z_limits(prof, "x100_VIS")["away_um"] == 300.0
    prof["objectives_clearance_um"] = {"x100_VIS": 900.0}
    assert plan.clearance_um("x100_VIS", prof) == 900.0 and plan.clearance_um("x100", prof) == 900.0
    assert plan.z_limits(prof, "x100_VIS")["clearance_um"] == 900.0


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


def test_xy_mode_unknown_raw_and_the_instrument_lock_shared_with_direct_actions(tmp_path):
    """Nicola, 2026-12-01: LabSpec's Relative/Absolute setting read empty ('unknown' now, the mode derived from X / Y
    against Xabs / Yabs); two ls6t processes (the desktop app's MCP server and one over SSH) share one instrument lock,
    direct actions included."""
    import os as _os
    import labspec_translator.runner_core as R
    S.ensure(config.active_bridge_dir())
    st = api.instrument("status")["status"]
    assert st["xy_coordinates_raw"] == "unknown" and st["xy_coordinates"].startswith("absolute"), st
    # another live process's direct action holds the lock: this one's direct actions and requests are refused / wait
    lp = R.lock_path()
    lp.parent.mkdir(parents=True, exist_ok=True)
    other = {"request": None, "action": "shutter_verify", "pid": _os.getppid(), "host": R._host(), "time": time.time()}
    lp.write_text(json.dumps(other))
    r = api.set_instrument({"hole_um": 300})
    assert not r["ok"] and "busy with shutter_verify" in r["error"], r
    assert R.lock_alive(json.loads(lp.read_text()))
    # a dead process's lock is free
    lp.write_text(json.dumps(dict(other, pid=999999)))
    assert not R.lock_alive(json.loads(lp.read_text()))
    assert api.set_instrument({"hole_um": 300})["ok"]
    assert not lp.exists()                      # released after the action
    # nested direct actions in one process (instrument -> set_instrument) do not refuse themselves
    assert api.instrument("set", setup={"hole_um": 100})["ok"]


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


def test_labspec_start_from_the_bridge_and_an_unknown_start_counts_as_a_possible_restart(monkeypatch):
    """Nicola, 2026-12-01: over SSH (another Windows session) LabSpec's windows are not visible: no labspec_started, no
    restart warning, and the Z guard did not apply. The bridge reports LabSpec's start (read inside LabSpec); when
    nothing can tell, a bridge restart counts as a possible LabSpec restart."""
    import labspec_translator.runner_core as RC
    from labspec_translator import bridge as B
    monkeypatch.setattr(B, "labspec_windows", lambda: None)            # as over SSH
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    RC.store.write(RC.LABSPEC_SESSION, {})
    (bdir / "sim_labspec_started").write_text("2026-12-01 09:00:00")
    (bdir / "sim_bridge_started").write_text("2026-12-01 09:01:00")
    time.sleep(0.5)
    sc = B.session_context()
    assert sc["labspec_started"] == "2026-12-01 09:00:00" and "bridge" in sc["labspec_started_from"], sc
    assert RC.labspec_restart_note() is None                        # first seen
    # an old bridge (no LabSpec start) restarted at 12:54: a possible restart, said, and the Z guard applies
    (bdir / "sim_labspec_started").unlink()
    (bdir / "sim_bridge_started").write_text("2026-12-01 12:54:00")
    time.sleep(0.5)
    n = RC.labspec_restart_note()
    assert n and "may have been restarted" in n, n
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "points": [{"dz_um": 2.0}]}
    s = run_inline({"s": sp})["studies"]["s"]
    assert "refused" in json.dumps(s.get("unreliable_because")) + str(s.get("why")), s.get("unreliable_because")
    RC._focus_found_this_session()
    assert RC.labspec_restart_note() is None
    (bdir / "sim_bridge_started").unlink()
    RC.store.write(RC.LABSPEC_SESSION, {})


def test_status_ui_collect_and_window_without_a_display():
    """`ls6t ui` (Nicola, 2026-12-01): a read-only window over collect(); the set-up is read from the bridge only while
    nothing holds the instrument; the latest spectrum of the request is drawn."""
    import types
    from labspec_translator import status_ui as U
    import labspec_translator.runner_core as RC
    S.ensure(config.active_bridge_dir())
    run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
                      "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}})
    c = U.collect(read_status=True)
    assert c["bridge"]["running"] and c["status"]["laser_nm"] and c["holder"] is None, c
    assert c["request"]["state"] == "done" and c["spectrum"] and len(c["spectrum"]["x"]) > 10
    # while something holds the instrument: no bridge read, the last status shown again
    lp = RC.lock_path()
    lp.write_text(json.dumps({"request": None, "action": "shutter_verify", "pid": os.getppid(), "host": RC._host(),
                              "time": time.time()}))
    c2 = U.collect(read_status=True, last_status={"laser_nm": 532})
    assert c2["holder"]["action"] == "shutter_verify" and "not read while" in c2["status_from"], c2["status_from"]
    lp.unlink()

    # the window's code on a stand-in tkinter (no display here)
    class Var:
        def __init__(self, value=None):
            self.v = value
        def set(self, v):
            self.v = v
        def get(self):
            return self.v

    class W:
        def __init__(self, *a, **k):
            pass
        def __getattr__(self, name):
            return lambda *a, **k: None
        def winfo_width(self):
            return 800
        def winfo_height(self):
            return 300

    tk = types.SimpleNamespace(Tk=W, StringVar=Var, BooleanVar=Var, Canvas=W, Button=W)
    ttk = types.SimpleNamespace(Frame=W, LabelFrame=W, Label=W, Button=W, Checkbutton=W)
    win = U.StatusWindow(tk, ttk, interval=2)
    win._show(c)
    assert win.v_setup["laser"].get().startswith("532") and "free" in win.v_holder["who"].get()
    win._show(c2)
    assert "shutter_verify" in win.v_holder["who"].get()


def test_status_names_the_answering_process_and_the_installer_adds_tkinter(tmp_path):
    """Nicola, 2026-12-01: a running MCP server keeps its version until restarted: `instrument status` says which
    version answers; the installer's embeddable Python has no tkinter: Tcl/Tk is added from python.org's tcltk.msi."""
    import importlib.util
    S.ensure(config.active_bridge_dir())
    st = api.instrument("status")
    assert st["translator"] == st["process"]["translator"] and st["process"]["pid"] and "stale_process" not in st
    assert api.tool_status()["process"]["installed_version"] == st["translator"]
    spec = importlib.util.spec_from_file_location("bi", str(Path(api.__file__).parents[1] / "installer" /
                                                           "build_installer.py"))
    bi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bi)
    ex = tmp_path / "ex"
    (ex / "DLLs").mkdir(parents=True)
    for n in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "zlib1.dll"):
        (ex / "DLLs" / n).write_text("x")
    (ex / "Lib" / "tkinter" / "test").mkdir(parents=True)
    (ex / "Lib" / "tkinter" / "__init__.py").write_text("# tk")
    (ex / "tcl" / "tcl8.6").mkdir(parents=True)
    (ex / "tcl" / "tcl8.6" / "init.tcl").write_text("#")
    (ex / "tcl" / "tk8.6").mkdir(parents=True)
    py = tmp_path / "python"
    py.mkdir()
    got = bi.place_tkinter(ex, py)
    assert (py / "_tkinter.pyd").exists() and (py / "tkinter" / "__init__.py").exists()
    assert (py / "tcl" / "tcl8.6" / "init.tcl").exists() and (py / "tcl" / "tk8.6").is_dir()
    assert not (py / "tkinter" / "test").exists() and "tcl/" in got and "zlib1.dll" in got
    # Tcl/Tk 9 (2026.12.09.1, the move to Python 3.14): other DLL and folder names, found the same way
    ex9 = tmp_path / "ex9"
    (ex9 / "DLLs").mkdir(parents=True)
    for n in ("_tkinter.pyd", "tcl90.dll", "tcl9tk90.dll", "libtommath.dll", "zlib1.dll"):
        (ex9 / "DLLs" / n).write_text("x")
    (ex9 / "Lib" / "tkinter").mkdir(parents=True)
    (ex9 / "Lib" / "tkinter" / "__init__.py").write_text("# tk")
    for d, f in (("tcl9.0", "init.tcl"), ("tk9.0", "tk.tcl")):
        (ex9 / "tcl" / d).mkdir(parents=True)
        (ex9 / "tcl" / d / f).write_text("#")
    py9 = tmp_path / "python9"
    py9.mkdir()
    got9 = bi.place_tkinter(ex9, py9)
    assert {"tcl90.dll", "tcl9tk90.dll", "libtommath.dll"} <= set(got9)
    assert bi.tcl_dirs(py9 / "tcl") == (py9 / "tcl" / "tcl9.0", py9 / "tcl" / "tk9.0")
    # Tcl/Tk 9 with its library inside the DLLs (zipfs: 3.14.11's tcltk.msi, CI 9 Dec): no folder, not an error
    import shutil
    shutil.rmtree(ex9 / "tcl")
    py9z = tmp_path / "python9z"
    py9z.mkdir()
    got9z = bi.place_tkinter(ex9, py9z)
    assert not (py9z / "tcl").exists() and any("inside its DLLs" in g for g in got9z)
    assert bi.tcl_dirs(py9z / "tcl") == (None, None) and "tcl90.dll" in bi.tree_listing(ex9)
    # no Tk DLL beside _tkinter.pyd: refused
    (ex9 / "DLLs" / "tcl9tk90.dll").unlink()
    with pytest.raises(RuntimeError):
        bi.place_tkinter(ex9, tmp_path / "python9b")


def test_embeddable_pth_lists_its_folder_and_ui_check_without_tkinter(tmp_path, capsys):
    """Nicola, 2026-12-01: the embeddable Python's ._pth fixes sys.path: the folder holding _tkinter.pyd and tkinter
    must be listed ('.'). The build checks tkinter by running the staged python.exe (on a Windows build host);
    `ls6t ui --check` does the same on the instrument PC."""
    import importlib.util
    import zipfile as _zf
    spec = importlib.util.spec_from_file_location("bi", str(Path(api.__file__).parents[1] / "installer" /
                                                           "build_installer.py"))
    bi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bi)
    z = tmp_path / "py.zip"
    with _zf.ZipFile(z, "w") as zf:
        zf.writestr("python312._pth", "python312.zip\n\n# Uncomment to run site.main() automatically\n#import site\n")
    py = tmp_path / "python"
    assert bi.stage_python(z, py) == "312"
    lines = [ln.strip() for ln in (py / "python312._pth").read_text().splitlines()]
    assert "." in lines and "import site" in lines and lines.index(".") < lines.index("import site"), lines
    if os.name != "nt":
        assert bi.check_tkinter(py).startswith("not run")
    from labspec_translator import status_ui as U
    try:
        import tkinter  # noqa: F401
        has_tk = True
    except ImportError:
        has_tk = False
    if not has_tk:
        assert U.check() == 1 and "embeddable" in capsys.readouterr().out


def test_the_hop_message_says_where_the_line_sat_and_what_was_followed():
    """T9.49, 2 Dec: the first spectrum after a fresh shutter opening hopped (line -9.5, Si -7.3 from the reference);
    points 1-4 sat +0.53 from the calibration's line and were not followed. The warning said "at point 1 ... 4 spectra
    on ... corrected (acquire.laser_reference 'correct')"; it now says where the line sat, that point 0 is the odd
    one, the mode asked, what was followed and what may remain."""
    from labspec_translator import analysis as A
    assert A._pts([0]) == "0" and A._pts([1, 2, 3, 4]) == "1-4" and A._pts([1, 3, 4]) == "1, 3-4"
    plateaus = [[(0, -9.45)], [(1, -3.40), (2, -3.42), (3, -3.43), (4, -3.41)]]
    report = [{"points": [0], "laser_line_cm1": -9.45, "step_cm1": -5.5, "raman_moved_cm1": -7.3, "applied": True,
               "residual_cm1": -1.8},
              {"points": [1, 2, 3, 4], "laser_line_cm1": -3.41, "step_cm1": 0.53, "raman_moved_cm1": 1.0,
               "applied": False, "not_applied_because": "the Raman peaks moved +1.00 cm-1, not +0.53"}]
    m = A._hop_message(plateaus, report, False, "correct", "anchor", False)
    assert "it sat at -9.4 cm-1 at point(s) 0; -3.4 cm-1 at point(s) 1-4" in m or \
        "it sat at -9.5 cm-1 at point(s) 0; -3.4 cm-1 at point(s) 1-4" in m, m
    assert "the first spectrum, right after the shutter opened, is the odd one" in m
    assert "followed (acquire.laser_reference 'anchor') at point(s) 0" in m and "not followed at point(s) 1-4" in m
    assert "about 1.8 cm-1 may remain there" in m and "'correct'" not in m, m
    assert "followed" not in A._hop_message(plateaus, report, False, "report", "report", False)


def test_one_odd_laser_line_does_not_overrule_the_others():
    """T9.50, 2 Dec: a sensitive series' first spectrum (right after the shutter opened) had its laser line 3 cm-1
    low while Si sat with the other four. Judged one by one from point 0, points 1-4 were each called a bad fit and
    point 0 became the reference. Against the majority, point 0 is the bad fit, named as the first spectrum, and its
    fitted position is still reported."""
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_laser_line_first").write_text("-3.0")
    sim._ll_first_n = 0
    ser = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
           "acquire": {"center_cm1": 250, "exposure_s": 0.2, "laser_reference": "correct", "shutter": "auto"},
           "series": {"count": 5, "interval_s": 0},
           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    try:
        s = run_inline({"s": ser})["studies"]["s"]
    finally:
        (bdir / "sim_laser_line_first").unlink()
        (bdir / "sim_laser_line").unlink()
    bad = s["checks"].get("laser_line_bad_fits") or {}
    assert list(bad) == ["0"] and "the first spectrum, right after the shutter opened" in bad["0"], bad
    ll = s["checks"]["laser_line"]
    assert sorted(ll["positions_cm1"]) == ["1", "2", "3", "4"] and not ll["jumps"], ll
    assert float(s["checks"]["laser_line_bad_fit_positions_cm1"]["0"]) < min(ll["positions_cm1"].values()) - 2.0


def test_a_broader_laser_line_with_si_agreeing_keeps_a_series_reliable():
    """T9.51, 2 Dec: in a series (one spot) the laser line was 1.3-1.7 x as wide at 2-3 of 5 spectra while Si agreed
    (residual < 0.1): the series was marked not reliable. As in a calibration, a broader line where the Raman line
    agrees with the others is not counted. laser_line_bad_fits is there even when empty."""
    bdir = config.active_bridge_dir()
    sim = S.ensure(bdir)
    (bdir / "sim_laser_line").write_text("1")
    (bdir / "sim_laser_line_width").write_text("2,2,3.4,3.4,2")
    sim._ll_width_n = 0
    ser = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
           "acquire": {"center_cm1": 250, "exposure_s": 0.2, "laser_reference": "correct", "shutter": "auto"},
           "series": {"count": 5, "interval_s": 0},
           "process": {"peaks": [{"name": "Si", "near_cm1": 520.7, "window_cm1": 30}]}}
    try:
        s = run_inline({"s": ser})["studies"]["s"]
    finally:
        (bdir / "sim_laser_line_width").unlink()
        (bdir / "sim_laser_line").unlink()
    broad = [r_ for r_ in s["spectra"] if r_.get("laser_line_broad")]
    assert broad and all("agrees with the others" in r_["laser_line_broad"] for r_ in broad), \
        [r_.get("laser_line_broad") or r_.get("zero_uncertain") for r_ in s["spectra"]]
    assert not any(r_.get("zero_uncertain") for r_ in s["spectra"]) and s["reliable"], s["unreliable_because"]
    assert s["checks"]["laser_line_bad_fits"] == {}


def test_a_return_home_says_where_the_stage_was_and_why():
    """T9.51, 2 Dec: a series that moves nothing ended with returned.xy_um [0.1, 0.1] and no word of how far the stage
    had gone. The record now has where it read, the home spot and why (no study moves it: by hand, LabSpec, drift)."""
    from types import SimpleNamespace
    from labspec_translator import runner_core as RC
    calls = []

    def call(verb, timeout_s=0, **p):
        calls.append(verb)
        return {"ok": True, "x_um": "0.7", "y_um": "0.1", "z_um": "5"} if verb == "status" else \
            {"ok": True, "x_um": "0.1", "y_um": "0.1"}
    ctx = SimpleNamespace(call=call, prof=P.load(), z_focus=None, home_xy=(0.0, 0.0), xy_movers=[])
    r = RC._return_home(ctx)
    assert calls == ["status", "move_xy"] and r["xy_before_um"] == [0.7, 0.1] and r["xy_home_um"] == [0.0, 0.0]
    assert "0.71 µm from the home spot" in r["xy_why"] and "no study in this request moves it" in r["xy_why"], r
    ctx.xy_movers = [{"study": "m", "kind": "map"}]
    assert "studies that move it: m (map)" in RC._return_home(ctx)["xy_why"]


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


def test_a_stop_during_the_settling_wait_is_recorded(tmp_path):
    """Session window STOP, 2 Dec: stopped 6.5 s into a 40 s settling wait, the result said settle_waited_s 40 and had
    no shutter_hold record, so nothing showed the shutter had closed. The wait as it ran, cut short, the laser-on
    time, and the bridge's release at the stop are now in the result."""
    import threading
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    prof = P.load()
    lk = next(k for k, v in prof["lasers"].items() if abs(v["nm"] - 532) < 1)
    prof["lasers"][lk].update(hold_shutter=True, hold_open_s=200.0)       # 2 s in the sim's time (x 0.01)
    P.save(prof)
    sp = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
          "acquire": {"center_cm1": 520, "exposure_s": 0.2, "shutter": "hold"}, "series": {"count": 3, "interval_s": 0}}
    stop_ = {"done": False}

    def press_stop():
        t0 = time.time()
        while time.time() - t0 < 60:
            for f_ in config.out_dir().glob("run_*/runner.log"):
                if "-> shutter_hold" in f_.read_text(errors="ignore"):
                    time.sleep(0.5)
                    (bdir / "sim_operator_stop").write_text("1")
                    stop_["done"] = True
                    return
            time.sleep(0.05)
    th = threading.Thread(target=press_stop, daemon=True)
    th.start()
    st = run_inline({"s": sp})
    th.join(5)
    s = st["studies"]["s"]
    assert stop_["done"] and not s.get("spectra"), s.get("unreliable_because")
    se = s["settle"]
    assert 0.2 < se["settle_waited_s"] < 2.0 and "stopped after" in se["cut_short"], se
    sh = s["shutter_hold"]
    assert sh["released"] is True and "the shutter closed during the settling wait" in sh["released_by"], sh
    assert "stopped after" in se["cut_short"]
    assert 0.2 < s["laser_on_s"] < 2.0, s.get("laser_on_s")



def test_a_cancel_mid_series_says_where_it_came_from_and_who_closed_the_shutter(tmp_path):
    """T9.53, 2 Dec: a cancelled held series said released_by "calib_params" and stopped_by "cancel" whatever sent the
    stop. The release now says it came after the stop and which one; the request's state names where it came from."""
    import threading
    _profile_with_shutter(tmp_path)
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    sp = {"kind": "series", "sample": {"name": "Si"}, "setup": SETUP,
          "acquire": {"center_cm1": 520, "exposure_s": 0.2, "shutter": "hold"}, "series": {"count": 30, "interval_s": 1}}

    def cancel_after_two():
        t0 = time.time()
        while time.time() - t0 < 60:
            for f_ in config.out_dir().glob("run_*/runner.log"):
                if f_.read_text(errors="ignore").count("-> acquire") >= 2:
                    api.cancel(str(f_.parent), by="the chat (cancel)")
                    return
            time.sleep(0.05)
    th = threading.Thread(target=cancel_after_two, daemon=True)
    th.start()
    st = run_inline({"s": sp})
    th.join(5)
    s = st["studies"]["s"]
    assert 2 <= len(s["spectra"]) < 30, len(s["spectra"])
    sh = s["shutter_hold"]
    assert sh["released"] is True and "after the stop (the chat (cancel))" in (sh["released_by"] or ""), sh
    assert s["laser_on_s"] > 0
    state = json.loads((Path(st["request"]) / "state.json").read_text())
    assert state["stopped_from"] == "the chat (cancel)" and "cancelled (the chat (cancel))" in state["why"], state
    top = api.status(st["request"], wait_s=0)                    # the request level of study_status (T9.54)
    assert top["stopped_from"] == "the chat (cancel)" and top["stop"]["from"] == "the chat (cancel)", top.keys()
    # when the stop was asked for and when ls6t acted on it, so a late STOP shows (T9.53, 2 Dec)
    so = s["stop"]
    assert so["from"] == "the chat (cancel)" and so["asked_at"] and so["acted_at"] and 0 <= so["acted_after_s"] < 5, so


def test_a_stop_during_an_acquisition_labspec_holds_is_said_in_the_result(tmp_path):
    """T9.73, 10 Dec: STOP in the session window during a 15 x 2 s acquisition; LabSpec's Acq held the bridge for 33.5 s,
    the spectrum was complete, and the result said 'done' without a word about the STOP. It still ends 'done' (nothing
    ran after the stop; the data are complete), and the request and its study say when the stop came, where from, and
    why it could not act."""
    import threading
    bdir = config.active_bridge_dir()
    S.ensure(bdir)
    (bdir / "sim_acq_blocks").write_text("1")
    (bdir / "sim_time_scale").write_text("1")          # real time: the acquisition lasts about 4 s
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
          "acquire": {"center_cm1": 520.7, "exposure_s": 1.5, "accumulations": 2}}

    def stop_during_the_acquisition():
        t0 = time.time()
        while time.time() - t0 < 60:
            for f_ in config.out_dir().glob("run_*/runner.log"):
                if "-> acquire" in f_.read_text(errors="ignore"):
                    time.sleep(0.3)
                    api.cancel(str(f_.parent), by="STOP in the ls6t session window")
                    return
            time.sleep(0.05)
    th = threading.Thread(target=stop_during_the_acquisition, daemon=True)
    th.start()
    try:
        st = run_inline({"s": sp})
    finally:
        (bdir / "sim_acq_blocks").unlink()
        (bdir / "sim_time_scale").unlink()
    th.join(5)
    assert (Path(st["request"]) / "cancel").exists()               # the STOP came during the acquisition
    assert st["state"] == "done" and st["studies"]["s"]["complete"], st.get("state")
    late = st.get("stop_came_late") or json.loads((Path(st["request"]) / "state.json").read_text())["stop_came_late"]
    assert late["from"] == "STOP in the ls6t session window" and late["asked_at"], late
    assert "cannot stop it midway" in late["note"] and "the results are complete" in late["note"]
    s = st["studies"]["s"]
    assert s["stop_came_late"]["from"] == "STOP in the ls6t session window"
    assert any("cannot stop it midway" in w for w in s["warnings"]), s["warnings"]


def test_the_landing_tolerance_grows_with_the_laser_lines_scatter():
    """T9.51, 2 Dec: with the laser line jittering 0.4-0.6 cm-1, a landing of +1.35 with Si at +0.97 (0.38 apart) was
    refused at the 0.3 floor. The tolerance is now also twice the line's scatter over the plateau's spectra / sqrt(n),
    with the larger of the learned (or profile) scatter and the plateau's own; the floor and a quarter of the step
    stay."""
    from labspec_translator import analysis as A
    assert A._landing_tolerance(1.35, [-2.6] * 5, 0.15) == pytest.approx(0.3375)        # a quarter of the step
    assert A._landing_tolerance(0.6, [-2.6], 0.15) == pytest.approx(0.3)                 # the floor
    t = A._landing_tolerance(1.35, [-2.6, -3.4, -2.5, -3.5, -2.9], 0.15)                 # its own scatter ~0.45
    assert t > 0.38, t                                                                   # followed now
    assert A._landing_tolerance(1.26, [-2.68, -3.16, -2.62, -3.28], 0.15) < 0.52         # case (a): still refused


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


def test_eta_counts_the_spectra_not_the_setup():
    """Nicola, 2026-12-03: at point 2 of 10 a series said 20.7 min left (about 4 was right), then 13.3, 6.7: the time
    since the study began (set-up, go-ahead, settling) was spread over the first spectra. The pace now runs from the
    first spectrum's start; before it, the plan's acquisitions only."""
    from labspec_translator import runner_core as RC
    prof = P.load()
    study = {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP),
             "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "series": {"count": 10, "interval_s": 15}}
    now = time.time()
    # 5 min of set-up and the operator, then 2 spectra 15 s apart (point 2 starts now)
    eta = RC._eta(now - 300, 2, 10, study, prof, first_start=now - 30)
    assert eta == pytest.approx(30 / 2 * 8 / 60, abs=0.02), eta          # 2 min, not 20
    # without the first spectrum's start: the planned pace (the interval), never the time since the study began
    assert RC._eta(now - 300, 2, 10, study, prof) == pytest.approx(15 * 8 / 60, abs=0.02)
    est = plan.estimate(study, prof)
    first = RC._eta(now, 0, 10, study, prof)
    s_ = est["seconds"]
    assert first == pytest.approx((s_["acquisitions"] + s_["series_waits"]) / 60, abs=0.02), (first, s_)
    assert first < est["minutes"] and RC._eta(now, 10, 10, study, prof) == 0.0
    # one spectrum done (its start only 3 s ago): not less than the interval per spectrum left
    one = RC._eta(now - 300, 1, 10, study, prof, first_start=now - 3)
    assert one == pytest.approx(15 * 9 / 60, abs=0.02), one
    # before the first spectrum: the set-up stage holds the set-up, the settle and the spectra; the go-ahead the
    # settle and the spectra; the settle what is left of it and the spectra
    p_ = RC.eta_parts(study, prof)
    assert p_["per_spectrum_s"] == 15 and p_["spectra_s"] > 0
    su, ga = RC.eta_stage("setup", study, prof), RC.eta_stage("go-ahead", study, prof)
    assert su == pytest.approx((p_["setup_s"] + p_["settle_s"] + p_["spectra_s"]) / 60, abs=0.02)
    assert ga == pytest.approx((p_["settle_s"] + p_["spectra_s"]) / 60, abs=0.02) and su >= ga >= first
    assert RC.eta_stage("settling", study, prof, 40.0) == pytest.approx((40 + p_["spectra_s"]) / 60, abs=0.02)


def test_eta_through_a_series_run():
    """The ETA a running series writes at each stage, read from its progress file: at the set-up the whole plan, at
    the settle the settle and the spectra, then the spectra's own pace (simulator, a 4-spectrum series)."""
    from labspec_translator import runner_core as RC
    seen = []
    orig = RC._progress

    def spy(sd, **kw):
        orig(sd, **kw)
        if kw.get("eta_min") is not None:
            seen.append((kw.get("stage"), kw.get("point"), kw["eta_min"]))
    import labspec_translator.studies as ST
    old_rc, old_st = RC._progress, ST._progress
    RC._progress = ST._progress = spy
    try:
        st = {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP),
              "acquire": {"center_cm1": 520.7, "exposure_s": 1},
              "series": {"count": 4, "interval_s": 2}}
        run_inline({"s": st})
    finally:
        RC._progress, ST._progress = old_rc, old_st
    stages = [s for s, _, _ in seen]
    assert stages[0] == "setup" and "measuring" in stages, seen
    meas = [(pt, e) for s, pt, e in seen if s == "measuring"]
    # never more than the spectra left at the interval, plus a little
    for pt, e in meas:
        assert e <= (4 - pt) * 2 / 60 + 0.2, (pt, e, seen)
    assert seen[0][2] >= max(e for _, e in meas), seen
