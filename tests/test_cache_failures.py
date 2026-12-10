"""A failed read is never cached (Nicola, 5 Dec: phnt's check after ls6t's store bug found the same mistake in its
profile and policy caches). In ls6t: the store (2026.12.05.7), the profile, the facility policy, and LabSpec's ICS
response folder: each read that fails this once must not stand in for the file until it changes."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from labspec_translator import facility as FA, labspec_ini, plan, profile as P


def test_a_profile_that_cannot_be_read_this_once_is_not_replaced_by_the_defaults(monkeypatch):
    prof = P.load()
    prof["limits"]["max_points"] = 123
    P.save(prof)
    P._LOAD_CACHE.clear()
    assert P.load()["limits"]["max_points"] == 123
    P._LOAD_CACHE.clear()
    pp = Path(P.load()["path"])
    orig = Path.read_text
    calls = {"n": 0}

    def flaky(self, *a, **k):
        if self == pp:
            calls["n"] += 1
            if calls["n"] <= 2:                   # Windows holds the file for a moment: tried again
                raise PermissionError(13, "in use", str(self))
        return orig(self, *a, **k)

    P._LOAD_CACHE.clear()
    monkeypatch.setattr(Path, "read_text", flaky)
    assert P.load()["limits"]["max_points"] == 123 and calls["n"] == 3
    # held longer: the load fails (said by the caller), and nothing is cached
    P._LOAD_CACHE.clear()
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError(13, "in use"))
                        if self == pp else orig(self, *a, **k))
    with pytest.raises(PermissionError):
        P.load()
    monkeypatch.setattr(Path, "read_text", orig)
    got = P.load()
    assert got["measured"] and got["limits"]["max_points"] == 123


def test_a_policy_read_error_refuses_only_while_it_lasts(tmp_path, monkeypatch):
    home = Path(os.environ["LS6T_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    P.save(P.load())
    monkeypatch.setenv("LS6T_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    assert FA.init()["ok"]
    pol, errs = FA.load_policy()
    pol["admins"] = ["LAB\\boss"]
    assert FA.save_policy(pol, "test", P.load())["ok"]
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: False)
    import lab_translator.facility as LF
    monkeypatch.setattr(LF, "current_user", lambda: "LAB\\boss")
    FA.clear_policy_cache()
    assert FA.access()["mode"] == "admin" and FA.load_policy()[0] is not None
    pp = FA.policy_path()
    orig = Path.read_text
    FA.clear_policy_cache()                 # (a good copy already cached is served while the file is unchanged)
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError(13, "in use"))
                        if self == pp else orig(self, *a, **k))
    pol_, errs_ = FA.load_policy()
    assert pol_ is None and "cannot be read" in errs_[0]
    assert FA.access()["mode"] == "user"                      # this call only
    monkeypatch.setattr(Path, "read_text", orig)
    assert FA.load_policy()[0] is not None and FA.access()["mode"] == "admin"


def test_an_ics_folder_that_cannot_be_listed_is_unknown_not_empty(tmp_path, monkeypatch):
    ini = tmp_path / "ACQUISITION" / "OLConfig.ini"
    (ini.parent / "Responses").mkdir(parents=True)
    ini.write_text("[x]\n")
    (ini.parent / "Responses" / "Response_CCD_532nm_1800.l6s").write_text("x")
    monkeypatch.setattr(labspec_ini, "find", lambda *a, **k: ini)
    plan._ICS_CACHE.clear()
    orig = os.scandir

    def denied(path, *a, **k):
        if str(path) == str(ini.parent / "Responses"):
            raise PermissionError(13, "denied", str(path))
        return orig(path, *a, **k)

    monkeypatch.setattr(os, "scandir", denied)
    assert plan.ics_files({}) is None                         # unknown: ICS left as LabSpec has it
    monkeypatch.setattr(os, "scandir", orig)
    assert plan.ics_files({}) == {"response_ccd_532nm_1800.l6s"}
