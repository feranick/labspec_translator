"""labt 2026.12.17.5's plot pages and view window in ls6t: a page per study with spectra (plot_file), served whole by
get_file(request=...), kept under what a chat is given; `ls6t view`'s data from files only."""
from helpers import SETUP, api, config, json, np, pytest, run_inline, spectra, Path
from lab_translator import plotpage, viewer

from labspec_translator import plots


def _three_points():
    return run_inline({"s": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": SETUP,
                             "acquire": {"center_cm1": 520.7, "exposure_s": 0.2, "accumulations": 1},
                             "points": [{"x_um": 0, "y_um": 0}, {"x_um": 5, "y_um": 0}, {"x_um": 10, "y_um": 0}]}})


def test_a_spectrum_result_names_its_plot_page():
    st = _three_points()
    r = st["studies"]["s"]
    assert r["plot_file"] == "s/plot.html", r.get("warnings")
    page = Path(st["request"]) / r["plot_file"]
    assert plotpage.problems(page) == []
    data = plotpage.data_of(page.read_text(encoding="utf-8"))
    assert [s["name"] for s in data["series"]] == ["point 0", "point 1 (x 5 um)", "point 2 (x 10 um)"]
    assert data["x_label"] == "Raman shift (cm-1)" and data["meta"]["spectra"] == "all 3"
    # the data whole: the analysed spectrum's every value, as its .shift.txt holds it
    sp = spectra.read(Path(r["spectra"][1]["file"]).with_suffix(".shift.txt"))
    assert data["series"][1]["x"] == [float(v) for v in sp["x"]] and data["series"][1]["y"] == [float(v) for v in sp["y"]]
    assert "plot" not in r                                               # the data in the page, not in the result


def test_get_file_gives_the_page_whole_and_only_from_its_request():
    pytest.importorskip("mcp")
    from labspec_translator import mcp_server as M
    st = _three_points()
    req, pf = Path(st["request"]), st["studies"]["s"]["plot_file"]
    g = M.get_file(path=pf, request=req.name)
    assert g["ok"] and g["kind"] == "html" and g["path"] == pf and g["text"] == (req / pf).read_text(encoding="utf-8")
    assert not M.get_file(path="../studies.json", request=req.name)["ok"]          # outside the study's request
    assert not M.get_file(path=st["studies"]["s"]["spectra"][0]["file"], request=req.name)["ok"]  # .txt: not given
    assert not api.get_output("run_nope", pf)["ok"]
    assert M.get_file(path=st["studies"]["s"]["spectra"][0]["file"])["base64"]  # without request: as before


def test_another_accounts_request_is_refused_in_a_facility(monkeypatch):
    st = _three_points()
    req = Path(st["request"])
    rq = json.loads((req / "request.json").read_text(encoding="utf-8"))
    rq["user"] = "LAB\\other"
    (req / "request.json").write_text(json.dumps(rq), encoding="utf-8")
    monkeypatch.setattr(config, "facility_active", lambda: True)
    r = api.get_output(req.name, st["studies"]["s"]["plot_file"])
    assert not r["ok"] and "another account's" in r["errors"][0]


def test_a_big_map_page_stays_under_what_a_chat_is_given(tmp_path):
    """60 spectra of 1500 points would be over 512 KB: the page shows fewer, evenly spaced, and says so."""
    f = tmp_path / "run_x"
    (f / "m").mkdir(parents=True)
    x = np.linspace(100, 3000, 1500)
    spec = np.random.default_rng(1).normal(1000, 30, (60, 1500))
    idx = np.array([[i % 10, i // 10, 0] for i in range(60)])
    np.savez_compressed(f / "m" / "m_map.npz", shift_cm1=x, spectra=spec, index_xyz=idx,
                        x_um=np.arange(10.0), y_um=np.arange(6.0), z_um=np.array([0.0]))
    pf = plots.write_page(f, "m", {"kind": "map", "sample": {"name": "flake"}, "reliable": True})
    page = f / pf
    assert page.stat().st_size <= plots.MAX_PAGE_BYTES and plotpage.problems(page) == []
    data = plotpage.data_of(page.read_text(encoding="utf-8"))
    n = len(data["series"])
    assert 1 <= n <= plots.MAX_SERIES and data["meta"]["spectra"].startswith(f"{n} of 60, evenly spaced")
    assert data["series"][0]["name"] == "point 0 (x 0, y 0 um)" and data["series"][-1]["name"].startswith("point 59 ")


def test_a_plot_fault_never_fails_the_measurement(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no disk")
    monkeypatch.setattr(plots, "write_page", boom)
    st = _three_points()
    r = st["studies"]["s"]
    assert st["state"] == "done" and r["reliable"] and "plot_file" not in r
    assert any("the plot page was not written: RuntimeError: no disk" in w for w in r["warnings"])


def test_the_view_window_reads_files_only(monkeypatch):
    assert viewer.problems(plots.collect()) == [] and plots.collect()["series"] == []     # no request yet
    st = _three_points()
    from labspec_translator import bridge

    def no(*a, **k):
        raise AssertionError("the view window must not reach the bridge or the instrument")
    monkeypatch.setattr(bridge, "Bridge", no)
    monkeypatch.setattr(api, "instrument", no)
    c = plots.collect()
    assert viewer.problems(c) == [], c
    assert c["series"] and len(c["series"][0]["x"]) == len(c["series"][0]["y"]) > 100
    assert c["title"].startswith(Path(st["request"]).name) and c["live"] is False
    assert c["x_label"] == "Raman shift (cm-1)" and Path(c["file"]).exists()


def test_the_view_window_knows_ls6t_s_version():
    """labt 2026.12.17.7: the window compares the versions it loaded with those installed (its footer turns red, and
    the next `ls6t view` replaces a window of another installation). ls6t's is found from plots.collect's package."""
    from labspec_translator import __version__
    r = viewer.versions_running("ls6t", plots.collect)
    assert r["ls6t"] == __version__ and viewer.versions_installed("ls6t", plots.collect) == r
    assert viewer.stale_note(r, r) == ""
    assert "close and reopen" in viewer.stale_note(r, dict(r, ls6t="2099.1.1.1"))
