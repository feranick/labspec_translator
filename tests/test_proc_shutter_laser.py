"""Procedure tests: shutter verification/hold, laser mode hops, line width, settling, warmup, and gratings."""
from helpers import *  # noqa: F401,F403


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

def test_shutter_gate_finds_the_record_by_the_profile_laser(tmp_path):
    """2026-11-26 (T9.20): shutter 'hold' refused for a study asking 638, the verification recorded for 637.75."""
    from labspec_translator import shutter as SH
    _profile_with_shutter(tmp_path)
    prof = P.load()
    nm = [float(v["nm"]) for v in prof["lasers"].values()][0]
    assert SH.gate(prof, nm) is None
    assert SH.gate(prof, nm + 0.3) is None, SH.gate(prof, nm + 0.3)     # 638 asked, 637.75 verified (as people say it)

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
