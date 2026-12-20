"""Procedure tests: native maps, series, white-light backgrounds, extended ranges, ETA, and mid-run STOP."""
from helpers import *  # noqa: F401,F403


def test_request_returns_home_after_a_map():
    st = run_inline({"mp": {"kind": "map", "sample": {"name": "x"}, "setup": SETUP,
                            "acquire": {"center_cm1": 520, "exposure_s": 0.5},
                            "map": {"x_um": [0, 4, 2], "z_um": [-2, 2, 2]}}})
    start = json.loads((Path(st["request"]) / "start.json").read_text())["status"]
    now = api.instrument("status")["status"]
    for k in ("x_um", "y_um", "z_um"):
        assert float(now[k]) == pytest.approx(float(start[k]), abs=0.01), k
    assert "returned" in json.loads((Path(st["request"]) / "state.json").read_text())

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

def test_eta_counts_the_spectra_not_the_setup():
    """Nicola, 2026-12-03: at point 2 of 10 a series said 20.7 min left (about 4 was right), then 13.3, 6.7: the time
    since the study began (set-up, go-ahead, settling) was spread over the first spectra. The pace now runs from the
    first spectrum's start; before it, the plan's acquisitions only."""
    from labspec_translator import runner_core as RC
    prof = P.load()
    study = {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP),
             "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "series": {"count": 10, "interval_s": 15}}
    now = time.monotonic()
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
