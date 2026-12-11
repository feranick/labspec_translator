"""Procedure tests: runner locks, heartbeats, LabSpec restarts, status_ui, flat tools, readbacks, and setup."""
from helpers import *  # noqa: F401,F403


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
    held = hold_lock(live)                         # it holds the instrument (labt's lock)
    S.ensure(config.active_bridge_dir())
    o = api.instrument("laser_off")
    assert o.get("cancelled_request") == str(live) and (live / "cancel").exists()
    held.release()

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
    # (labt's lock, 2026.12.10.8: a real holder of the operating-system lock in another process)
    lp = R.lock_path()
    with lock_held_elsewhere("action:shutter_verify", action="shutter_verify") as other:
        r = api.set_instrument({"hole_um": 300})
        assert not r["ok"] and "busy with shutter_verify" in r["error"], r
        rec = json.loads(lp.read_text())
        assert rec["pid"] == other.pid and R.lock_alive(dict(rec, request=None))
    # its process gone, its record left behind: no holder, whatever the record's pid says
    lp.write_text(json.dumps(dict(rec, pid=_os.getpid())))
    assert not R.lock_alive(dict(rec, request=None)) and R.current_lock() is None
    assert api.set_instrument({"hole_um": 300})["ok"]
    assert not lp.exists()                      # released after the action
    # nested direct actions in one process (instrument -> set_instrument) do not refuse themselves
    assert api.instrument("set", setup={"hole_um": 100})["ok"]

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
    with lock_held_elsewhere("action:shutter_verify", action="shutter_verify"):
        c2 = U.collect(read_status=True, last_status={"laser_nm": 532})
    assert c2["holder"]["action"] == "shutter_verify" and "not read while" in c2["status_from"], c2["status_from"]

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
