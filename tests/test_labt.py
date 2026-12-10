"""ls6t on labt (lab_translator), the facility layer shared with phnt and dsxt (ADOPTING_LABT.md)."""
from __future__ import annotations

import copy
import importlib.util
import re

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _labt_script():
    spec = importlib.util.spec_from_file_location("labt_script", str(ROOT / "installer" / "labt.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_labt_is_pinned_and_carried_by_the_installer_and_ci():
    """Step 1: pyproject pins one labt version; installer/labt.py turns it into its tag; the Windows installer builds
    labt's wheel from that tag; CI installs it before ls6t; the setup check imports it; the status says its version."""
    import lab_translator
    from labspec_translator import api
    pin = re.search(r'"lab_translator==([0-9.]+)"', (ROOT / "pyproject.toml").read_text()).group(1)
    m = _labt_script()
    assert m.version() == pin and m.tag() == "{}.{:02d}.{:02d}.{}".format(*[int(x) for x in pin.split(".")])
    assert m.requirement().endswith("lab_translator@" + m.tag())
    assert lab_translator.__version__ == m.tag()                      # the development environment has the pin
    bi = (ROOT / "installer" / "build_installer.py").read_text()
    assert "def labt_wheel" in bi and '"--find-links", labt_wheel(None)' in bi
    assert "python installer/labt.py install" in (ROOT / ".github" / "workflows" / "installer.yml").read_text()
    assert '"lab_translator", "cryptography", "segno"' in (ROOT / "labspec_translator" / "winsetup.py").read_text()
    assert api.tool_status()["labt"] == lab_translator.__version__


# ---------------------------------------------------------------- step 2: the Instrument description

def _old_policy(prof):
    """A policy.json as ls6t's own facility module writes it (2026.12.09.2 and before): users, admins, limits."""
    from labspec_translator import facility as old
    pol = old.default_policy(prof)
    pol["admins"] = ["LAB\\boss"]
    pol["users"] = {"LAB\\jdoe": {"allowed": True, "kinds": ["spectrum", "map"], "unsupervised": False,
                                  "session_hours_max": 2, "limits": {"laser_power_pct_max": 1, "map_points_max": 400},
                                  "name": "J. Doe", "email": "jdoe@example.edu", "note": "x"}}
    pol["limits"]["acq_s_max"] = 60
    pol["defaults"]["limits"] = {"accumulations_max": 10}
    return pol


def test_the_instrument_describes_ls6ts_limits_kinds_and_files():
    from labspec_translator import format as F, profile as P
    from labspec_translator.labt_instrument import FAC, INSTRUMENT
    prof = copy.deepcopy(P.DEFAULT_PROFILE)
    mx = FAC.instrument_max(prof)
    lim = prof["limits"]
    assert mx == {"laser_power_pct_max": lim["max_filter_pct"], "acq_s_max": lim["max_exposure_s"],
                  "accumulations_max": lim["max_accumulations"], "map_points_max": lim["max_points"],
                  "request_hours_max": lim["max_minutes"] / 60}
    assert not FAC.check_policy(FAC.default_policy(prof), prof)
    assert INSTRUMENT.kinds == tuple(F.KINDS) and set(INSTRUMENT.default_kinds) <= set(F.KINDS)
    assert INSTRUMENT.port == 8643 and INSTRUMENT.prefix == "LS6T" and INSTRUMENT.tool == "ls6t"


def test_an_existing_policy_loads_and_gives_the_same_limits(tmp_path, monkeypatch):
    """Every policy.json ls6t's own facility module wrote stays valid; effective limits and the profile a user's
    request runs with are the same under labt."""
    import json
    from labspec_translator import facility as old, profile as P
    from labspec_translator.labt_instrument import FAC
    prof = copy.deepcopy(P.DEFAULT_PROFILE)
    prof["limits"].update(max_filter_pct=10.0, sensitive_max_filter_pct=10.0)
    pol = _old_policy(prof)
    f = tmp_path / "facility"
    f.mkdir()
    (f / "facility.json").write_text("{}")
    (f / "policy.json").write_text(json.dumps(pol))
    monkeypatch.setenv("LS6T_FACILITY", str(f))
    FAC.clear_cache()
    got, why = FAC.load_policy(prof)
    assert got is not None and why == [], why
    for user in ("LAB\\jdoe", "LAB\\other"):
        e_old, e_new = old.effective(pol, user, prof), FAC.effective(got, user, prof)
        assert e_new["limits"] == pytest.approx(e_old["limits"]), user
        assert e_new["allowed"] == e_old["allowed"] and list(e_new["kinds"]) == list(e_old["kinds"])
        p_old, p_new = old.apply_limits(prof, e_old["limits"]), FAC.apply_limits(prof, e_new["limits"])
        for k in ("max_filter_pct", "sensitive_max_filter_pct", "max_exposure_s", "max_accumulations", "max_points",
                  "max_minutes"):
            assert p_new["limits"][k] == pytest.approx(p_old["limits"][k]), (user, k)


def test_every_file_ls6t_writes_while_running_is_live(tmp_path, monkeypatch):
    """labt's permissions let users write only live\\: every file ls6t writes while the Raman runs must be live
    there; the profile, its proposal, the bridge scripts and the facility's own files never."""
    from labspec_translator.labt_instrument import FAC
    f = tmp_path / "facility"
    monkeypatch.setenv("LS6T_FACILITY", str(f))
    live = ["xcal.json", "xcal_pending.json", "laser_log.jsonl", "si_width.json", "spot.json", "move_times.json",
            "laser_selected.json", "last_grating_set.json", "labspec_session.json", "grating_windows.json",
            "performance.json", "video_scale.json", "video_brightness.json", "video_orientation.json",
            "objective_clearance.json", "autofocus_motion.json", "background_lines.json",
            "spectro_repeatability.json", "zero_drift_checks.json", "laser_check_ref.json", "shutter_verified.json",
            "shutter_found_closed.jsonl", "alignment_log.jsonl", "instrument_log.jsonl", "warmup_log.jsonl",
            "deploy_log.jsonl", "rejected_log.jsonl", "qc.json", "instrument.lock", "bridge", "panel", "configs",
            "testing", "shutter_verify", "discovery_latest.txt", "discovery_progress.txt", "sim_xcal.json"]
    never = ["profile.json", "profile.proposed.json", "vbs", "facility.json", "policy.json", "policy_log.jsonl",
             "usage", "tls", "live", "installed_version.txt"]
    assert [n for n in live if not FAC.is_live(n)] == []           # labt .20: also its own (the lock, panel)
    assert [n for n in never if FAC.is_live(n)] == []
    # an existing facility folder (ls6t's layout until now: everything in the root): `admin init` again moves them
    f.mkdir()
    (f / "facility.json").write_text("{}")
    for n in live + never:
        if "." in n:
            (f / n).write_text("{}")
        else:
            (f / n).mkdir()
    FAC.migrate_live()
    assert sorted(p.name for p in (f / "live").iterdir()) == sorted(live)
    assert all((f / n).exists() for n in never)


# ---------------------------------------------------------------- step 3: facility.py on labt

def test_on_a_facility_pc_what_changes_is_in_live_and_the_scripts_are_not(tmp_path, monkeypatch):
    """labt lets users write only live\\: the lock, the bridge folder and the learned data are there; the profile
    stays in the facility folder (a person's), and so do the LabSpec scripts (users must not change a script the
    next account's LabSpec runs); the bridge script knows it is the facility's."""
    from labspec_translator import api, config, facility as FA, profile as P, runner
    home = tmp_path / "home"
    monkeypatch.setenv("LS6T_HOME", str(home))
    monkeypatch.setenv("LS6T_MODE", "labspec")
    home.mkdir()
    P.save(P.load())
    (home / "xcal.json").write_text('{"learned": 1}')
    (home / "instrument.lock").write_text("{}")
    f = tmp_path / "facility"
    monkeypatch.setenv("LS6T_FACILITY", str(f))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    r = FA.init()
    assert r["ok"] and r["policy_made"], r
    assert config.home() == f / "live" and config.bridge_dir() == f / "live" / "bridge"
    assert config.profile_path() == f / "profile.json" and config.install_home() == f
    assert (f / "live" / "xcal.json").read_text() == '{"learned": 1}'           # learned data kept (labt .17)
    assert not (f / "live" / "instrument.lock").exists()                          # a single-mode lock never carried
    assert runner.lock_path() == f / "live" / "instrument.lock"
    out = api.install_bridge()
    assert (f / "vbs" / "ls6t_bridge.vbs").exists() and not (f / "live" / "vbs").exists(), out
    vbs = (f / "vbs" / "ls6t_bridge.vbs").read_text()
    assert "Const LS6T_FACILITY_INSTALLED = True" in vbs and str(f / "live" / "bridge") in vbs
    # admin init again (after an update): nothing changes, nothing is lost
    assert FA.init()["ok"] and (f / "live" / "xcal.json").read_text() == '{"learned": 1}'


def test_a_users_request_keeps_labts_policy(tmp_path, monkeypatch):
    """The request records labt's policy_for_request (from the full profile): the account's limits and kinds."""
    import json
    from labspec_translator import api, facility as FA, profile as P
    from helpers import SETUP
    home = tmp_path / "home"
    monkeypatch.setenv("LS6T_HOME", str(home))
    home.mkdir()
    P.save(P.load())
    monkeypatch.setenv("LS6T_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    assert FA.init()["ok"]
    pol, _ = FA.load_policy()
    pol["users"][FA.current_user()] = {"allowed": True, "kinds": ["spectrum"], "limits": {"acq_s_max": 5}}
    assert FA.save_policy(pol, "test")["ok"]
    monkeypatch.setenv("LS6T_ACCESS", "user")
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 10}}
    v = api.validate({"s": sp})["s"]
    assert not v["ok"] and "limits." not in " ".join(v["errors"]) and "LS6T_" not in " ".join(v["errors"])
    assert any("ask the instrument's admin" in e for e in v["errors"]), v["errors"]
    sp["acquire"]["exposure_s"] = 1
    r = api.start({"s": sp}, inline=True)
    assert r.get("request"), r
    req = json.loads((Path(r["request"]) / "request.json").read_text())
    assert req["access"] == "user" and req["policy"]["limits"]["acq_s_max"] == 5 and req["policy"]["kinds"] == ["spectrum"]
    api.cancel(r["request"])
    # wait for its end: its runner thread would otherwise write its usage line into the next test's facility folder
    assert api.status(r["request"], wait_s=60)["state"] in ("done", "cancelled")


def test_the_tests_never_see_this_computers_facility(monkeypatch):
    """Step 12, item 3: a developer's own %ProgramData%\\ls6t (or LS6T_ACCESS) never leaks into a test: no facility
    folder unless a test makes one, single mode, no forced access."""
    import os
    from labspec_translator import config
    assert os.environ.get("LS6T_FACILITY") == "" and "LS6T_ACCESS" not in os.environ
    assert config.facility_dir() is None and not config.facility_active()
    from labspec_translator import facility as FA
    assert FA.access()["mode"] == "single" and not FA.FAC.forced_user()
