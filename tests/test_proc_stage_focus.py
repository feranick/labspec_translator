"""Procedure tests: stage moves, Z limits/clearance, focus scans, camera AF, spot, depth, guide, and alignment."""
from helpers import *  # noqa: F401,F403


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
