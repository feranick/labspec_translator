"""User mode, step 1 (the brief of 2026-12-01): the facility folder, the policy and each account's effective limits,
the refusals, the usage log and its CSV, the admin page (admin-only writes, the HTTP checks, the SSH feed)."""
import csv
import http.client
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from helpers import SETUP, run_inline
from labspec_translator import adminpanel as AP, api, config, facility as FA, profile as P
from labspec_translator import sim as S

ROOT = Path(__file__).resolve().parents[1]
ME = FA.current_user()


@pytest.fixture
def fac(tmp_path, monkeypatch):
    """A facility folder made by `ls6t admin init` (as an Administrator), with a profile and a learned file copied
    from this account's LS6T_HOME."""
    home = Path(os.environ["LS6T_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    P.save(P.load())
    (home / "xcal.json").write_text("{}")
    monkeypatch.setenv("LS6T_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    r = FA.init()
    assert r["ok"] and r["made"] and r["policy_made"], r
    # labt (2026.12.09.5): the profile into the folder, the learned data into live\ (users write only there)
    f = tmp_path / "facility"
    assert (f / "profile.json").exists() and (f / "live" / "xcal.json").exists() and not (f / "xcal.json").exists()
    assert config.home() == f / "live" and config.profile_path() == f / "profile.json" and config.facility_active()
    return tmp_path / "facility"


def _as_user(monkeypatch, **mine):
    """This account as a facility user (not elevated, not in admins), with these settings of its own."""
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    pol = json.loads(FA.policy_path().read_text())
    pol["admins"] = []
    pol["users"] = {ME.upper(): mine} if mine else {}           # accounts match whatever their case
    assert FA.save_policy(pol, "test")["ok"]
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: False)
    assert FA.access()["mode"] == "user"


def _spectrum(filter_="10%", kind="spectrum", **acq):
    sp = {"kind": kind, "sample": {"name": "Si"}, "setup": dict(SETUP, filter=filter_),
          "acquire": dict({"center_cm1": 520.7, "exposure_s": 0.2}, **acq)}
    return sp


def test_no_facility_means_single_mode():
    assert not config.facility_active() and FA.access()["mode"] == "single"
    assert "facility" not in api.tool_status()
    assert api.validate({"s": _spectrum()})["s"]["ok"]


def test_init_and_modes(fac, monkeypatch):
    pol = json.loads(FA.policy_path().read_text())
    assert pol["admins"] == [ME] and pol["defaults"]["allowed"] is False
    assert pol["limits"]["acq_s_max"] == P.load()["limits"]["max_exposure_s"]          # from the profile
    assert FA.access()["mode"] == "admin" and FA.access()["why"].startswith("listed")
    assert FA.init()["made"] is False                                                   # again: nothing replaced
    _as_user(monkeypatch)
    st = api.tool_status()["facility"]
    assert st["mode"] == "user" and st["allowed"] is False
    # no entry for the account: said (T9.45, 2 Dec)
    assert "no entry for" in st["policy_entry"] and "not allowed" in st["policy_entry"], st
    # not allowed: no kinds or limits that read as usable; what would apply is under if_allowed (T9.49, 2 Dec)
    assert st["kinds"] == [] and st["limits"].startswith("none") and "laser_power_pct_max" in \
        st["if_allowed"]["limits"], st
    _as_user(monkeypatch, allowed=True, kinds=["spectrum"])
    assert "policy_entry" not in api.tool_status()["facility"]
    # an admin's status says the instrument's own limits and all kinds apply (T9.46)
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    st = api.tool_status()["facility"]
    assert st["mode"] == "admin" and st["kinds"] == "all" and "instrument's own" in st["limits"], st


def test_effective_limits_are_the_lowest(fac):
    prof = P.load()
    mx = FA.instrument_max(prof)
    pol = {"version": 1, "limits": {"laser_power_pct_max": 50, "acq_s_max": 120}, "users": {
        "LAB\\Jdoe": {"allowed": True, "kinds": ["spectrum", "map"], "request_hours_max": 2,
                      "limits": {"laser_power_pct_max": 25, "acq_s_max": 300}}},
        "defaults": {"allowed": False, "kinds": ["spectrum"]}, "admins": []}
    assert FA.check_policy(pol, prof) == []
    e = FA.effective(pol, "lab\\JDOE", prof)                 # the account's case does not matter
    assert e["allowed"] and e["kinds"] == ["spectrum", "map"] and e["listed"]
    assert e["limits"]["laser_power_pct_max"] == 25           # the user's own, lower
    assert e["limits"]["acq_s_max"] == 120                    # the policy's, lower than the user's 300
    assert e["limits"]["map_points_max"] == mx["map_points_max"]   # the instrument's, nothing lower
    assert e["request_hours_max"] == 2
    other = FA.effective(pol, "LAB\\someone", prof)
    assert not other["allowed"] and other["kinds"] == ["spectrum"] and other["session_hours_max"] == 4
    p2 = FA.apply_limits(prof, e["limits"])
    assert p2["limits"]["max_filter_pct"] == 25 and p2["limits"]["max_exposure_s"] == 120
    # each laser's usable cap is the lowest of its own and the global one (labt lowers the global; 2026.12.09.5)
    assert all(min(las["max_filter_pct"], p2["limits"]["max_filter_pct"]) <= 25 for las in p2["lasers"].values())
    assert p2["limits"]["max_minutes"] == min(prof["limits"]["max_minutes"], 2 * 60)    # its longest request
    assert prof["limits"]["max_filter_pct"] != 25                          # the profile itself is untouched


def test_policy_checks(fac):
    prof = P.load()
    mx = FA.instrument_max(prof)
    bad = {"version": 1, "limits": {"acq_s_max": mx["acq_s_max"] + 1, "watts": 3}, "defaults": {"kinds": ["x-ray"]},
           "users": {"a": {"allowed": "yes", "email": "nope"}}, "admins": "me"}
    errs = " | ".join(FA.check_policy(bad, prof))
    for frag in ("above the instrument's own", "limits.watts", "x-ray not a kind", "allowed: true or false",
                 "email: not an address", "admins: a list"):
        assert frag in errs, (frag, errs)


def test_user_refusals(fac, monkeypatch):
    _as_user(monkeypatch)                                                    # not allowed (the defaults)
    v = api.validate({"s": _spectrum()})
    assert not v["s"]["ok"] and "not allowed to run the Raman" in v["s"]["errors"][0]
    r = api.start({"s": _spectrum()})
    assert not r["ok"] and "not allowed" in r["errors"]["s"][0]
    _as_user(monkeypatch, allowed=True, kinds=["spectrum"], limits={"laser_power_pct_max": 5},
             request_hours_max=0.01)
    v = api.validate({"s": _spectrum("10%")})["s"]
    caps = [e for e in v["errors"] if "setup.filter" in e]
    # one error, the facility's cap, no profile keys (T9.45, 2 Dec: two errors naming limits./lasers. keys)
    assert len(caps) == 1 and "the facility's power cap for" in caps[0] and "(5%)" in caps[0], v["errors"]
    assert not any("max_filter_pct" in e for e in v["errors"]) and "ask the instrument's admin" in caps[0]
    v = api.validate({"s": _spectrum("1%", exposure_s=5000)})["s"]
    assert any("the longest exposure allowed for" in e for e in v["errors"]), v["errors"]
    assert not any("limits.max_exposure_s" in e for e in v["errors"])
    v = api.validate({"s": _spectrum("1%"), "m": _spectrum("1%", kind="map")})
    assert not v["m"]["ok"] and "kind 'map' is not allowed" in v["m"]["errors"][0]
    _as_user(monkeypatch, allowed=True, kinds=["spectrum"], limits={"laser_power_pct_max": 5},
             request_hours_max=0.001)
    v = api.validate({"s": _spectrum("1%", accumulations=20, exposure_s=5)})["s"]
    assert not v["ok"] and any("longest request" in e for e in v["errors"]), v["errors"]
    # said once, as the policy's: not again as a "ceiling ... LS6T_MAX_MINUTES" (T9.45, 2 Dec)
    assert sum("longest request" in e for e in v["errors"]) == 1 and \
        not any("LS6T_MAX_MINUTES" in e or "ceiling" in e for e in v["errors"]), v["errors"]
    # a file outside the account's runs: refused in words, the folder once (T9.45, 2 Dec)
    with pytest.raises(ValueError) as ei:
        api.read_file(str(FA.policy_path()))
    m = str(ei.value)
    assert "outside your own runs" in m and m.count(str(config.out_dir().resolve())) == 1, m
    # the profile cannot be changed by a user (only its admin)
    r = api.profile_set("limits.max_points", "5")
    assert not r["ok"] and "admin" in r["error"]
    # a missing or broken policy refuses everything
    FA.policy_path().write_text("{not json")
    v = api.validate({"s": _spectrum("1%")})["s"]
    assert not v["ok"] and v["errors"][0].startswith("facility policy:")
    FA.policy_path().unlink()
    assert not api.validate({"s": _spectrum("1%")})["s"]["ok"]


def test_a_users_run_keeps_its_limits_and_is_logged(fac, monkeypatch):
    _as_user(monkeypatch, allowed=True, kinds=["spectrum"], limits={"laser_power_pct_max": 10})
    S.ensure(config.active_bridge_dir())
    res = run_inline({"s": _spectrum("10%")})
    assert res["state"] == "done" and res["studies"]["s"]["reliable"], res.get("studies")
    req = json.loads((Path(res["request"]) / "request.json").read_text())
    assert req["user"] == ME and req["access"] == "user" and req["policy"]["limits"]["laser_power_pct_max"] == 10
    rows = FA.read_usage(user=ME.lower())
    assert len(rows) == 1 and rows[0]["outcome"] == "done" and rows[0]["kinds"] == ["spectrum"]
    assert rows[0]["acquisition_s"] > 0 and rows[0]["request"] == Path(res["request"]).name
    assert (fac / "usage").is_dir() and len(list((fac / "usage").glob("*.jsonl"))) == 1
    text = FA.usage_csv(rows)
    got = list(csv.DictReader(io.StringIO(text)))
    assert list(got[0]) == FA.CSV_COLUMNS and got[0]["user"] == ME and got[0]["outcome"] == "done"
    assert FA.read_usage(since="2999-01-01") == [] and FA.read_usage(user="nobody") == []


def test_admin_only_writes(fac, monkeypatch):
    r = AP.act({"op": "set_limits", "limits": {"laser_power_pct_max": 40, "acq_s_max": 60}})
    assert r["ok"], r
    assert json.loads(FA.policy_path().read_text())["limits"] == {"laser_power_pct_max": 40, "acq_s_max": 60}
    r = AP.act({"op": "set_limits", "limits": {"acq_s_max": 1e9}})
    assert not r["ok"] and "above the instrument's own" in r["errors"][0]
    r = AP.act({"op": "set_user", "user": "LAB\\jdoe", "settings": {"allowed": True, "kinds": ["spectrum"],
                                                                     "limits": {"laser_power_pct_max": "", "acq_s_max": "30"},
                                                                     "email": "jdoe@lab.example", "request_hours_max": ""}})
    assert r["ok"], r
    u = json.loads(FA.policy_path().read_text())["users"]["LAB\\jdoe"]
    assert u == {"allowed": True, "kinds": ["spectrum"], "limits": {"acq_s_max": 30.0}, "email": "jdoe@lab.example"}
    assert AP.act({"op": "remove_user", "user": "lab\\JDOE"})["ok"]
    assert json.loads(FA.policy_path().read_text())["users"] == {}
    assert [x["change"][:6] for x in FA.policy_log()][:3] == ["user l", "user L", "limits"]
    # listed as admin but not elevated: reads, cannot write
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: False)
    d = AP.data()
    assert d["ok"] and d["writable"] is False
    r = AP.act({"op": "set_limits", "limits": {"acq_s_max": 10}})
    assert not r["ok"] and "Administrator" in r["error"]
    # a user: refused altogether
    pol = json.loads(FA.policy_path().read_text())
    pol["admins"] = []
    FA.policy_path().write_text(json.dumps(pol))
    assert not AP.data()["ok"] and "ask the instrument's admin" in AP.data()["error"]
    assert not AP.act({"op": "set_admins", "admins": ME})["ok"]


def _http(srv, method, path, body=None, host=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    h = {"Host": host or f"127.0.0.1:{srv.port}"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r, raw


def test_admin_page_over_http(fac):
    srv = AP.AdminServer(AP.LocalAdmin(), 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        k = srv.key
        r, page = _http(srv, "GET", f"/{k}/")
        assert r.status == 200 and b"facility admin" in page and b'"X-Ls6t":"1"' in page
        r, raw = _http(srv, "GET", f"/{k}/data")
        d = json.loads(raw)
        assert d["ok"] and d["writable"] and set(d["limit_text"]) == set(FA.LIMITS) and "for_users" in d
        # refused: another key, another Host, a POST without the header or from another origin
        assert _http(srv, "GET", f"/{k[:-1]}{'A' if k[-1] != 'A' else 'B'}/data")[0].status == 403
        assert _http(srv, "GET", f"/{k}/data", host=f"evil.example:{srv.port}")[0].status == 403
        body = {"op": "set_limits", "limits": {"acq_s_max": 90}}
        assert _http(srv, "POST", f"/{k}/act", body)[0].status == 403
        assert _http(srv, "POST", f"/{k}/act", body, headers={"X-Ls6t": "1",
                                                              "Origin": "http://evil.example"})[0].status == 403
        assert "acq_s_max\": 90" not in FA.policy_path().read_text()
        r, raw = _http(srv, "POST", f"/{k}/act", body, headers={"X-Ls6t": "1"})
        assert r.status == 200 and json.loads(raw)["ok"]
        assert json.loads(FA.policy_path().read_text())["limits"] == {"acq_s_max": 90}
        FA.record_usage({"user": "LAB\\a", "request": "run_x", "start": "2026-12-01T10:00:00",
                         "end": "2026-12-01T10:05:00", "minutes": 5, "acquisition_s": 12.5, "kinds": ["spectrum"],
                         "studies": 1, "outcome": "done"})
        r, raw = _http(srv, "GET", f"/{k}/usage.csv?since=2026-12-01&until=2026-12-01")
        assert r.status == 200 and "attachment" in r.getheader("Content-Disposition")
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        assert rows and rows[0]["user"] == "LAB\\a" and rows[0]["acquisition_s"] == "12.5"
        assert json.loads(_http(srv, "GET", f"/{k}/data?user=nobody")[1])["usage"] == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_admin_feed_over_a_local_process(fac):
    """`ls6t admin --ssh` uses `ls6t admin-feed` on the PC: here as a local process (as over ssh)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT)] + [p for p in sys.path if p])
    argv = [sys.executable, "-m", "labspec_translator.cli", "admin-feed"]
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, cwd=str(ROOT))
    hello = json.loads(p.stdout.readline())
    assert "admin_feed" in hello["state"]
    p.stdin.write(json.dumps({"op": "data", "id": "a1"}) + "\n")
    p.stdin.flush()
    while True:
        msg = json.loads(p.stdout.readline())
        if "reply" in msg:
            break
    assert msg["id"] == "a1" and msg["reply"]["ok"] and msg["reply"]["access"]["mode"] == "admin", msg
    p.stdin.close()
    p.wait(10)
    ra = AP.RemoteAdmin("test-pc", argv=argv)
    try:
        r = ra.act({"op": "set_limits", "limits": {"accumulations_max": 7}})
        assert r["ok"], r
        assert json.loads(FA.policy_path().read_text())["limits"] == {"accumulations_max": 7}
        assert ra.act({"op": "data"})["policy"]["limits"]["accumulations_max"] == 7
    finally:
        ra.close()


def test_cli_admin_refuses_users(fac, monkeypatch, capsys):
    from labspec_translator import cli
    _as_user(monkeypatch)
    assert cli.main(["admin", "--no-browser"]) == 1
    assert "ask the instrument's admin" in capsys.readouterr().out
    monkeypatch.setenv("LS6T_FACILITY", "")
    assert cli.main(["admin", "--no-browser"]) == 1
    assert "admin init" in capsys.readouterr().out


def test_ls6t_access_user_only_lowers_rights(fac, monkeypatch):
    """LS6T_ACCESS=user (`ls6t-mcp --access user`): an elevated admin, listed in admins, is a user for that process:
    its policy applies, the policy and the profile cannot be written, the admin page refuses (Nicola, 2026-12-01:
    an SSH login is elevated, so user mode could not be tried from the Mac otherwise)."""
    assert FA.access()["mode"] == "admin"
    d = AP.data()
    me = [u for u in d["users"] if FA.norm(u["user"]) == FA.norm(ME)]
    assert not me or me[0]["admin"]                       # listed admins are marked on the page
    monkeypatch.setenv("LS6T_ACCESS", "user")
    a = FA.access()
    assert a["mode"] == "user" and "LS6T_ACCESS" in a["why"] and FA.forced_user()
    v = api.validate({"s": _spectrum()})["s"]
    assert not v["ok"] and "not allowed" in v["errors"][0]
    assert not api.profile_set("limits.max_points", "5")["ok"]
    assert not AP.data()["ok"]
    with pytest.raises(PermissionError):
        FA.save_policy(json.loads(FA.policy_path().read_text()), "test")
    assert not FA.init()["ok"]
    assert api.tool_status()["facility"]["mode"] == "user"
    monkeypatch.setenv("LS6T_ACCESS", "admin")            # anything else changes nothing (it never raises rights)
    assert FA.access()["mode"] == "admin"


def test_the_facility_folders_permissions_plan(tmp_path):
    """labt's plan (2026.12.09.5; its own tests check every command): users read the folder (the profile, the bridge
    scripts), write only live\\ (the lock, the bridge folder, the learned data) and their own usage file; the policy,
    its log and facility.json: users read only."""
    root = tmp_path / "ls6t"
    cmds = [" ".join(c) for c in FA.acl_plan(root)]
    assert cmds[0].startswith(f"icacls {root} /inheritance:r") and cmds[0].endswith("*S-1-5-32-545:(OI)(CI)RX")
    live = next(c for c in cmds if c.startswith(f"icacls {root / 'live'} "))
    assert live.endswith("*S-1-5-32-545:(OI)(CI)M")
    usage = next(c for c in cmds if c.startswith(f"icacls {root / 'usage'} "))
    assert "*S-1-3-0:(OI)(IO)M" in usage
    for n in ("policy.json", "policy_log.jsonl", "facility.json"):
        c = next(c for c in cmds if c.startswith(f"icacls {root / n} "))
        assert c.endswith("*S-1-5-32-545:R")
    # run through a stand-in: every command reported, a failure named
    (root / "policy.json").parent.mkdir(parents=True)
    (root / "policy.json").write_text("{}")
    r = FA.apply_acls(root, run=lambda c: 5 if c[1].endswith("policy.json") else 0)
    assert not r["ok"] and r["failed"][0]["cmd"].startswith(f"icacls {root / 'policy.json'}")


def test_the_installers_permission_step_reads_labts_steps(tmp_path, monkeypatch, capsys):
    """CI, 9 Dec (.09.5): the installer's permission step read ls6t's old step key ('rc'): on Windows a KeyError, the
    setup step failed and the installer exited 2. Here with labt's steps ({cmd, exit} and {cmd, error})."""
    from labspec_translator import winsetup as W
    monkeypatch.setattr(config, "facility_active", lambda: True)
    monkeypatch.setattr(config, "facility_dir", lambda: tmp_path)
    monkeypatch.setattr(FA, "apply_acls", lambda root: {"ok": False, "steps": [
        {"cmd": "icacls a /grant x", "exit": 0}, {"cmd": "icacls b /grant y", "error": "OSError: no"}],
        "failed": [{"cmd": "icacls b /grant y", "error": "OSError: no"}]})
    log = W.Log(None)
    W.facility_acls(log)
    out = capsys.readouterr().out
    assert "permissions: icacls a /grant x -> 0" in out and "icacls b /grant y -> not run (OSError: no)" in out
    assert log.warnings and "were not set" in log.warnings[0]


def test_the_per_machine_installers_facility_step(tmp_path, monkeypatch):
    """Step 4: `winsetup install --machine --admins ...` (elevated) makes the facility folder from this account's data
    (as `ls6t admin init`) and adds the admins: this account and the ones named, once; admins already there kept."""
    from labspec_translator import winsetup as W
    home = Path(os.environ["LS6T_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    P.save(P.load())
    monkeypatch.setenv("LS6T_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    log = W.Log(None)
    assert W.facility_setup(["LAB\\second", " "], log) and not log.warnings, log.warnings
    pol, _ = FA.load_policy()
    assert pol["admins"] == [ME, "LAB\\second"], pol["admins"]
    pol["admins"].append("LAB\\kept")
    assert FA.save_policy(pol, "test")["ok"]
    log = W.Log(None)
    assert W.facility_setup(["lab\\SECOND"], log) and not log.warnings
    assert FA.load_policy()[0]["admins"] == [ME, "LAB\\second", "LAB\\kept"]
    # no Administrator: refused, said, nothing made
    monkeypatch.setenv("LS6T_FACILITY", str(tmp_path / "other"))
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: False)
    log = W.Log(None)
    assert not W.facility_setup([], log) and "needs an Administrator" in log.warnings[0]


def test_one_bridge_folder_for_every_account(fac, monkeypatch, tmp_path):
    """Audit, 3 Dec: on a facility PC an LLM app's entry (or an older per-user one) setting LS6T_BRIDGE_DIR or
    LS6T_PROFILE pointed that ls6t at another folder than the bridge's; and the bridge script, started by another
    account with an old %USERPROFILE%\\ls6t, watched that account's folder. Both now use the facility folder."""
    monkeypatch.setenv("LS6T_BRIDGE_DIR", str(tmp_path / "elsewhere" / "bridge"))
    monkeypatch.setenv("LS6T_PROFILE", str(tmp_path / "elsewhere" / "profile.json"))
    assert config.bridge_dir() == fac / "live" / "bridge" and config.profile_path() == fac / "profile.json"
    s = config.settings()
    assert set(s["ignored_on_this_facility_pc"]) >= {"LS6T_BRIDGE_DIR", "LS6T_PROFILE", "LS6T_HOME"}, s
    vbs = api.compose_vbs(config.bridge_dir(), config.home())["ls6t_bridge.vbs"]
    assert "Const LS6T_FACILITY_INSTALLED = True" in vbs
    head = vbs[:vbs.index("On Error GoTo 0")]
    # the facility test comes first; the per-account folder only in the ElseIf branch
    assert head.index("If LS6T_FACILITY_INSTALLED Or") < head.index("ElseIf LCase(LS6T_ACCOUNT)")
    assert '"\\facility.json"' in head and all(ord(ch) < 128 for ch in vbs)
    # without a facility folder: as before
    monkeypatch.setenv("LS6T_FACILITY", "")
    assert config.bridge_dir() == tmp_path / "elsewhere" / "bridge" and "ignored_on_this_facility_pc" not in \
        config.settings()
    assert "Const LS6T_FACILITY_INSTALLED = False" in api.compose_vbs(tmp_path / "b", tmp_path / "h")["ls6t_bridge.vbs"]


def test_the_usage_csv_name_has_only_dates(fac, monkeypatch):
    """Audit, 3 Dec: the dates from the address went into Content-Disposition as given (a CR/LF could add headers)."""
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    srv = AP.AdminServer(AP.LocalAdmin(), 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r, _ = _http(srv, "GET", f"/{srv.key}/usage.csv?since=2026-12-01%0d%0aX-Evil:%201&until=2026-12-02")
        cd = r.getheader("Content-Disposition")
        assert r.status == 200 and cd == 'attachment; filename="ls6t_usage_2026-12-01_to_2026-12-02.csv"', cd
        assert r.getheader("X-Evil") is None
    finally:
        srv.shutdown()
        srv.server_close()


def test_reanalyse_runs_in_a_process_of_its_own():
    """reanalyse runs in-process inside a thread-safe AnalysisContext without mutating module globals (config.home,
    config.out_dir, xcal.get, xcal.age_min, xcal.age_h, runner_core.labspec_started_time) or spawning a child."""
    from labspec_translator import reanalysis as R, runner_core as RC, xcal
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 1}, "process": {"peaks": [{"name": "Si", "near_cm1": 520.7}]}}
    folder = run_inline({"s": st})["request"]

    before = (config.home, config.out_dir, xcal.get, xcal.age_min, xcal.age_h, RC.labspec_started_time)
    r = api.reanalyse(str(folder))
    assert r.get("ok"), r
    assert (config.home, config.out_dir, xcal.get, xcal.age_min, xcal.age_h, RC.labspec_started_time) == before
    bad = R.reanalyse_isolated(Path(folder), correction="nope")
    assert not bad["ok"] and "correction" in bad["error"]
