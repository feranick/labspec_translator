"""Tests for Priority 3: thread-safe in-process AnalysisContext isolation in reanalysis.py / store.py."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from helpers import SETUP, run_inline
from labspec_translator import api, config, reanalysis as R, runner_core as RC, store, xcal


def test_store_overlay_isolates_writes_and_preserves_intra_context_reads():
    """Writes inside analysis_context stay in memory, never touch disk, and remain visible to reads in the same context."""
    store.write("ctx_test.json", {"disk": 1})
    assert store.read("ctx_test.json") == {"disk": 1}

    with store.analysis_context(store_overlay={}):
        assert store.read("ctx_test.json") == {"disk": 1}
        store.write("ctx_test.json", {"disk": 1, "overlay": 2})
        assert store.read("ctx_test.json") == {"disk": 1, "overlay": 2}
        # Mutating the returned dict does not corrupt the overlay
        got = store.read("ctx_test.json")
        got["overlay"] = 999
        assert store.read("ctx_test.json")["overlay"] == 2

    # Outside the context, disk is untouched
    assert store.read("ctx_test.json") == {"disk": 1}
    assert store.current_context() is None


def test_xcal_and_runner_core_honor_context_overrides_without_mutating_globals():
    """xcal.get, xcal.age_min, xcal.age_h, and runner_core.labspec_started_time honor AnalysisContext per thread."""
    t_corr = "2026-12-01T10:00:00"
    t_run = time.mktime(time.strptime("2026-12-01T12:30:00", "%Y-%m-%dT%H:%M:%S"))
    t_ls = time.mktime(time.strptime("2026-12-01 11:00:00", "%Y-%m-%d %H:%M:%S"))
    fake_corr = {"a": 1.25, "b": 1.0, "time": t_corr, "reference": "si"}

    funcs_before = (xcal.get, xcal.age_min, xcal.age_h, RC.labspec_started_time)

    with store.analysis_context(
        store_overlay={},
        xcal_override_set=True,
        xcal_override=fake_corr,
        now_ts=t_run,
        labspec_started_set=True,
        labspec_started=("2026-12-01 11:00:00", t_ls),
    ):
        assert (xcal.get, xcal.age_min, xcal.age_h, RC.labspec_started_time) == funcs_before
        got = xcal.get(532, 1200)
        assert got == fake_corr
        got["a"] = -999.0
        assert xcal.get(532, 1200)["a"] == 1.25
        assert abs(xcal.age_min({"time": t_corr}) - 150.0) < 1e-6
        assert xcal.age_h({"time": t_corr}) == 2.5
        assert RC.labspec_started_time() == ("2026-12-01 11:00:00", t_ls)

    # None override returns None even when a real correction is stored on disk
    xcal.store(532, 1200, 0.5, 1.0, "si", [{"reference_cm1": 520.7}], centre_nm=547.0)
    assert xcal.get(532, 1200, 547.0) is not None
    with store.analysis_context(store_overlay={}, xcal_override_set=True, xcal_override=None):
        assert xcal.get(532, 1200, 547.0) is None
    assert xcal.get(532, 1200, 547.0) is not None


def test_concurrent_reanalyse_threads_are_isolated_and_leave_disk_untouched():
    """Concurrent reanalyse() calls ('as used' vs 'current') and a background reader thread never interfere."""
    st = {
        "kind": "spectrum",
        "sample": {"name": "Si"},
        "setup": dict(SETUP),
        "acquire": {"center_cm1": 520.7, "exposure_s": 1},
        "process": {"peaks": [{"name": "Si", "near_cm1": 520.7}]},
    }
    folder = Path(run_inline({"s": st})["request"])
    # Store a distinct "current" correction on disk after the run
    xcal.store(SETUP["laser_nm"], SETUP["grating"], 4.0, 1.0, "si", [{"reference_cm1": 520.7}],
               setup=xcal.setup_of(SETUP.get("objective"), SETUP.get("hole_um")))
    xcal_before = store.read("xcal.json")
    rep_before = store.read("spectro_repeatability.json")

    globals_before = (config.home, config.out_dir, xcal.get, xcal.age_min, xcal.age_h, RC.labspec_started_time)
    stop_reader = threading.Event()
    reader_errors: list[str] = []

    def reader():
        while not stop_reader.is_set():
            if (config.home, config.out_dir, xcal.get, xcal.age_min, xcal.age_h, RC.labspec_started_time) != globals_before:
                reader_errors.append("module global mutated")
                break
            if store.current_context() is not None:
                reader_errors.append("context leaked across threads")
                break
            time.sleep(0.005)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(api.reanalyse, str(folder), None, "as used", 0.5),
                pool.submit(api.reanalyse, str(folder), None, "current", 1.5),
                pool.submit(R.reanalyse, folder, None, "as used", 2.0),
                pool.submit(R.reanalyse_isolated, folder, None, "current", 1.0),
            ]
            results = [f.result() for f in futs]
    finally:
        stop_reader.set()
        t.join(timeout=5)

    assert not reader_errors, reader_errors
    assert all(r.get("ok") for r in results), results
    assert [r["tolerance_cm1"] for r in results] == [0.5, 1.5, 2.0, 1.0]
    assert [r["correction"] for r in results] == ["as used", "current", "as used", "current"]
    # Disk stores are untouched
    assert store.read("xcal.json") == xcal_before
    assert store.read("spectro_repeatability.json") == rep_before


def test_reanalyse_changes_nothing_outside_its_own_folder():
    """Review of 2026.12.05.4 (5 Dec): the in-memory overlay catches what goes through store.write(); the old sandbox
    caught every file. Every file of the home and output folders (learned data, logs, the request) is the same after
    re-analyses of a calibration, a spectrum and a series, with both corrections: only <study>/reanalysis/ is new."""
    import hashlib
    from labspec_translator import sim as S

    def snap():
        out = {}
        for base in (config.home(), config.out_dir()):
            if base.exists():
                for p in base.rglob("*"):
                    if p.is_file() and "reanalysis" not in p.parts:
                        out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    S.ensure(config.active_bridge_dir())
    st = run_inline({
        "1_cal": {"kind": "calibration", "sample": {"name": "Si"}, "setup": dict(SETUP),
                  "acquire": {"exposure_s": 0.5}, "calibration": {"reference": "si", "adjust": "ls6t"}},
        "2_sp": {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
                 "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "points": [{"x_um": 0}, {"x_um": 5}]},
        "3_ser": {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP),
                  "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}, "series": {"count": 3, "interval_s": 0}}})
    assert st["state"] == "done", st
    time.sleep(1.1)                                   # a write now would change mtimes and contents
    before = snap()
    for corr in ("as used", "current"):
        r = api.reanalyse(st["request"], correction=corr)
        assert r["ok"] and all("result" in v for v in r["studies"].values()), r
    after = snap()
    assert [k for k in after if before.get(k) != after[k]] == []
    assert sorted(set(before) - set(after)) == []
