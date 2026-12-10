"""winsetup.py — what the Windows installer does beyond copying files (installer/ls6t.nsi calls it).

The installer puts a private Python (python.org's embeddable build, with every dependency already in its
Lib/site-packages) in <install>/python and the launchers in <install>/bin. Then it runs, with that Python:

  python -m labspec_translator.winsetup detect
  python -m labspec_translator.winsetup install [--claude] [--codex] [--gemini] [--cursor] [--claudecode] [--copilot]
          [--windsurf] [--lmstudio] [--bionic] [--sim] [--path] [--compile]
  python -m labspec_translator.winsetup uninstall
  python -m labspec_translator.winsetup check

detect:    which LLM apps are here (Claude desktop app; ChatGPT desktop app / Codex; Gemini CLI; Cursor;
           Claude Code; GitHub Copilot; Windsurf; LM Studio; LM Studio Bionic): clients.detect.
install:   checks that every package imports; precompiles the packages (a faster first start); writes the LabSpec
           scripts (`ls6t bridge install`); adds <install>/bin to the user's PATH (--path); adds the MCP server "ls6t"
           to each chosen app's configuration (--claude, --codex, --gemini, --cursor, --claudecode, --copilot, --windsurf, --lmstudio, --bionic) and the simulator "ls6t-sim" (--sim):
           clients.connect (backed up first; settings already in an existing entry are kept).
uninstall: removes the PATH entry and, in every app, the entries that run this Python. The profile, the bridge
           folder and the results (LS6T_HOME, LS6T_OUT) are kept.
Exit codes: 0 done, 1 failed, 2 done with warnings (the installer then asks to read its details).
--machine (the per-machine installer, elevated; user-mode brief step 4): also the facility folder in ProgramData
(`ls6t admin init`), the admins (this account and --admins), its permissions (facility.apply_acls) and the PATH for
every account. Without it nothing needs administrator rights. `ls6t connect` does the app part for one app later.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import clients as C


def _norm(p) -> str:
    return os.path.normcase(os.path.normpath(str(p))).rstrip("\\/")


def path_add(current: str, d: str) -> tuple[str, bool]:
    """The PATH string with d appended (once). Returns (new, changed)."""
    parts = [p for p in (current or "").split(";") if p]
    if any(_norm(os.path.expandvars(p)) == _norm(d) for p in parts):
        return current or "", False
    return ";".join(parts + [str(d)]), True


def path_remove(current: str, d: str) -> tuple[str, bool]:
    parts = [p for p in (current or "").split(";") if p]
    keep = [p for p in parts if _norm(os.path.expandvars(p)) != _norm(d)]
    return ";".join(keep), len(keep) != len(parts)


# --------------------------------------------------------------------------------------------- the machine

MACHINE_ENV = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"


def _env_key(machine: bool):
    import winreg
    return (winreg.HKEY_LOCAL_MACHINE, MACHINE_ENV) if machine else (winreg.HKEY_CURRENT_USER, "Environment")


def _user_path(machine: bool = False) -> tuple[str, int]:
    import winreg
    with winreg.OpenKey(*_env_key(machine)) as k:
        try:
            v, t = winreg.QueryValueEx(k, "Path")
            return v, t
        except FileNotFoundError:
            return "", winreg.REG_EXPAND_SZ


def _set_user_path(value: str, kind: int, machine: bool = False):
    import ctypes
    import winreg
    with winreg.OpenKey(*_env_key(machine), 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "Path", 0, kind or winreg.REG_EXPAND_SZ, value)
    # tell open programs (Explorer: new terminals) that the environment changed
    res = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(res))


class Log:
    def __init__(self, logfile: Path | None):
        self.file = logfile
        self.warnings: list[str] = []

    def __call__(self, msg: str):
        print(msg, flush=True)
        if self.file:
            try:
                with open(self.file, "a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
            except OSError:
                pass

    def warn(self, msg: str):
        self.warnings.append(msg)
        self("WARNING: " + msg)


def check(log: Log) -> bool:
    ok = True
    for mod in ("numpy", "scipy", "matplotlib", "mcp", "labspec_translator", "lab_translator", "cryptography", "segno"):
        try:
            m = __import__(mod)
            log(f"{mod} {getattr(m, '__version__', '')}".rstrip())
        except Exception as exc:  # noqa: BLE001
            log(f"FAILED: {mod}: {type(exc).__name__}: {exc}")
            ok = False
    if ok:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot  # noqa: F401
            from labspec_translator import mcp_server  # noqa: F401
            log("the MCP server and the plots load")
        except Exception as exc:  # noqa: BLE001
            log(f"FAILED: {type(exc).__name__}: {exc}")
            ok = False
    return ok


def report(reps: list, log: Log):
    for r in reps:
        if r.get("ok"):
            what = ", ".join(r.get("notes") or []) or (("removed " + ", ".join(r["removed"])) if r.get("removed") else "")
            if what:
                log(f"{r['app']}: {r['file']}: {what}" + (f" (backup: {Path(r['backup']).name})" if r.get("backup") else ""))
            if r.get("warning"):
                log.warn(f"{r['app']}: {r['warning']}")
        else:
            log.warn(f"{r['app']}: {r['file']}: {r.get('error')}")


def end_running_bridge(log: Log) -> dict:
    """Before the LabSpec scripts are replaced: a bridge still running in LabSpec is ended cleanly (its 'quit'
    command, as `ls6t instrument end-bridge`), unless a request holds the instrument. Every slow first grating status
    seen (36-51 s) came right after a deploy, when the old bridge had been left running or ended abruptly
    (2026-11-21). Recorded in LS6T_HOME/deploy_log.jsonl with what was found."""
    import json
    import time
    from . import __version__, config, runner
    from .bridge import Bridge, BridgeError
    rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "version": __version__}
    try:
        b = Bridge(config.active_bridge_dir())
        hb = b.heartbeat() or {}
        rec["bridge_was"] = hb.get("state") or "none"
        if hb:
            rec.update(heartbeat_age_s=hb.get("age_s"), verb=hb.get("verb") or None, bridge_version=hb.get("version"))
        if not b.alive():
            rec["ended"] = "not running"
            # said either way (2026-11-22: installs without the 'ended' line could not be told from a missed bridge)
            if not hb:
                log(f"no running bridge found (no heartbeat in {b.dir})")
            elif hb.get("state") == "stopped":
                log(f"no running bridge found (the last one stopped {hb.get('age_s', 0):.0f} s ago)")
            else:
                note = b.stuck_note()
                log(f"no running bridge found: its last heartbeat ({hb.get('state')}"
                    + (f", {hb['verb']}" if hb.get("verb") else "") + f") is {hb.get('age_s', 0):.0f} s old, so it "
                    "takes no commands" + (f" ({note})" if note else "") + ". If an ls6t bridge window is still open "
                    "in LabSpec, end it there (Halt, then End bridge) before starting the new ls6t_bridge.vbs")
        elif runner.read_json(runner.lock_path(), None):
            rec["ended"] = "no: a request holds the instrument"
            log.warn("a request holds the instrument: the running bridge was left as it is; end it "
                     "(ls6t instrument end-bridge) once the request is done, then start the new ls6t_bridge.vbs")
        else:
            r = b.call("quit", timeout_s=30)
            for _ in range(50):
                if (b.heartbeat() or {}).get("state") == "stopped":
                    break
                time.sleep(0.2)
            rec["ended"] = "cleanly" if (b.heartbeat() or {}).get("state") == "stopped" else f"asked: {r.get('ok')}"
            log(f"the running ls6t bridge was ended ({rec['ended']}): start the new ls6t_bridge.vbs in LabSpec")
    except BridgeError as exc:
        rec["ended"] = f"failed: {exc}"[:200]
        log.warn(f"the running bridge could not be ended ({exc}): end it in LabSpec (its window: Halt, then End "
                 "bridge), then start the new ls6t_bridge.vbs")
    except Exception as exc:  # noqa: BLE001 - the installation goes on, but says so (it was silent before)
        rec["ended"] = f"failed: {type(exc).__name__}: {exc}"[:200]
        log.warn(f"the check for a running bridge failed ({type(exc).__name__}: {exc}): if an ls6t bridge runs in "
                 "LabSpec, end it there (Halt, then End bridge), then start the new ls6t_bridge.vbs")
    try:
        from . import config as _c
        p = _c.home() / "deploy_log.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError:
        pass
    return rec


def facility_setup(admins: list, log: Log) -> bool:
    """The per-machine install (user-mode brief, step 4), elevated: the facility folder (`ls6t admin init`: this
    account's profile, learned data and logs copied in, nothing overwritten; a policy where nobody is allowed yet),
    and the admins: this account and the ones named (/ADMINS: their SSH logins get every tool)."""
    from . import config, facility as FA
    if config.facility_dir() is None:
        log.warn("no facility folder on this system (LS6T_FACILITY is empty): user mode not set up")
        return False
    r = FA.init()
    if not r.get("ok"):
        log.warn(f"the facility folder was not set up: {r.get('error')} {r.get('errors') or ''}".rstrip())
        return False
    log(f"facility folder: {r['facility']} ({'made' if r['made'] else 'already there'}; policy "
        f"{'made: nobody is allowed yet' if r['policy_made'] else 'kept'})"
        + (f"; copied from your ls6t folder: {r['copied']} file(s)" if r.get("copied") else "")
        + (f", {r['copied_to_live']} into live\\" if r.get("copied_to_live") else "")
        + (f"; moved into live\\: {', '.join(r['moved_to_live'])}" if r.get("moved_to_live") else ""))
    pol, errs = FA.load_policy()
    want = [FA.current_user()] + [a.strip() for a in admins if a and a.strip()]
    if pol is not None:
        have = list(pol.get("admins") or [])
        new = [a for a in want if FA.norm(a) not in {FA.norm(h) for h in have}]
        if new:
            s = FA.save_policy(dict(pol, admins=have + new), f"the installer added the admins {', '.join(new)}")
            if s.get("ok"):
                log(f"admins (every tool, e.g. over SSH): {', '.join(have + new)}")
            else:
                log.warn(f"the admins were not added: {s.get('errors')}")
        else:
            log(f"admins: {', '.join(have)}")
    else:
        log.warn(f"the policy is not valid ({'; '.join(errs)}): fix it on the admin page (ls6t admin)")
    return True


def facility_acls(log: Log) -> None:
    from . import config, facility as FA
    if not config.facility_active():
        return
    r = FA.apply_acls(config.facility_dir())
    for s in r.get("steps", []):
        # labt's steps: {cmd, exit} or {cmd, error} (2026.12.09.6: the installer read ls6t's old 'rc' and stopped)
        log(f"permissions: {s.get('cmd')} -> " + (f"{s['exit']}" if "exit" in s else f"not run ({s.get('error')})"))
    if not r["ok"]:
        log.warn("some permissions of the facility folder were not set (above): other accounts may not be able to "
                 "use ls6t, or may change the policy")
    else:
        log(f"permissions set: {config.facility_dir()} (every account changes the instrument's data; the policy "
            "read-only for users; usage: each account its own file)")


def install(python: Path, bindir: Path, apps: list, sim: bool, add_path: bool, compile_: bool, log: Log,
            machine: bool = False, admins: list | None = None) -> int:
    from . import __version__
    log(f"ls6t {__version__}: Python {sys.version.split()[0]} at {python}")
    if not check(log):
        log("the installed packages do not load: the installation is incomplete")
        return 1
    if compile_:
        import compileall
        import re
        site = Path(python).parent / "Lib" / "site-packages"
        log(f"precompiling {site} (a minute or two)")
        compileall.compile_dir(str(site), quiet=1, rx=re.compile(r"[\\/](tests?|testing)[\\/]"), workers=1)
    if machine:
        # before the LabSpec scripts: they go to the facility folder, where every account's LabSpec finds them
        facility_setup(admins or [], log)
    # the LabSpec scripts, with the folders an existing server entry uses (all apps and the scripts must agree)
    env = C.existing_env()
    from . import config as _cfg
    for k in ("LS6T_HOME", "LS6T_BRIDGE_DIR"):
        if env.get(k):
            if machine or _cfg.facility_active():
                # one folder for every account: an older per-user entry's folders are not used (audit, 3 Dec)
                log(f"not using {k}={env[k]} from an existing ls6t entry: the facility folder serves every account")
                continue
            os.environ[k] = env[k]
            log(f"using {k}={env[k]} from an existing ls6t entry")
    end_running_bridge(log)
    try:
        from . import api
        r = api.install_bridge()
        for name, f in r["files"].items():
            log(f"LabSpec script: {f}")
        log(f"bridge folder: {r['bridge_dir']}")
        old_vbs = Path.home() / "ls6t" / "vbs"
        if (machine or _cfg.facility_active()) and old_vbs.is_dir() and \
                old_vbs.resolve() != (_cfg.home() / "vbs").resolve():
            # LabSpec's script list may still name this account's old per-user copy: rewritten to the facility's
            # folders, so starting it works the same (audit, 3 Dec)
            api.install_bridge(old_vbs)
            log(f"LabSpec scripts also rewritten in {old_vbs} (they now use the facility folder; prefer "
                f"{_cfg.install_home() / 'vbs'} in LabSpec's script list)")
        from . import profile as P
        prof = P.load()               # makes the profile from the bridge's last inventory, if there is one
        if prof.get("auto"):
            log(f"machine profile: made automatically from {prof['auto']['from']} (lasers capped at "
                f"{prof['auto']['max_filter_pct']} % until a person reviews it)")
        elif prof.get("measured"):
            log(f"machine profile: {prof.get('path')} ({prof.get('source')})")
        else:
            log("machine profile: none yet; the bridge takes the instrument's inventory when it first starts in "
                "LabSpec, and ls6t builds the profile from it")
    except Exception as exc:  # noqa: BLE001
        log.warn(f"the LabSpec scripts were not written ({exc}): run `ls6t bridge install` later")
    if add_path:
        try:
            cur, kind = _user_path(machine)
            new, changed = path_add(cur, str(bindir))
            if changed:
                _set_user_path(new, kind, machine)
                log(f"PATH: added {bindir} ({'every account; ' if machine else ''}new terminals see it)")
            else:
                log(f"PATH: {bindir} already there")
        except Exception as exc:  # noqa: BLE001
            log.warn(f"PATH not changed ({exc}): use the Start menu's 'ls6t PowerShell'")
    found = C.detect()
    for c in C.CLIENTS:
        log(f"{C.LABELS[c]}: " + (", ".join(found[c]) if found[c] else "not found"))
    if apps or sim:
        report(C.connect(apps or [c for c in C.CLIENTS if found[c]], str(python), sim=sim, main=bool(apps)), log)
        log("restart the apps you connected (quit them completely, then start them) to load the ls6t tools")
    else:
        log("no LLM app connected: run `ls6t connect` once one is installed")
    if machine:
        facility_acls(log)
    return 2 if log.warnings else 0


def uninstall(python: Path, bindir: Path, log: Log, machine: bool = False) -> int:
    for m_ in ([True, False] if machine else [False]):
        try:
            cur, kind = _user_path(m_)
            new, changed = path_remove(cur, str(bindir))
            if changed:
                _set_user_path(new, kind, m_)
                log(f"PATH: removed {bindir}" + (" (every account)" if m_ else ""))
        except Exception as exc:  # noqa: BLE001
            log.warn(f"PATH not changed ({exc})")
    report(C.disconnect(list(C.CLIENTS), str(python)), log)
    log("kept: the profile, the bridge folder, the LabSpec scripts and the results (LS6T_HOME, LS6T_OUT)"
        + ("; the facility folder (policy, usage) in ProgramData" if machine else ""))
    return 2 if log.warnings else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="winsetup", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("action", choices=["install", "uninstall", "check", "detect"])
    for c in C.CLIENTS:
        ap.add_argument(f"--{c}", action="store_true", help=f"add the 'ls6t' server to the {C.LABELS[c]}")
    ap.add_argument("--sim", action="store_true", help="also add 'ls6t-sim' (the simulator) to those apps")
    ap.add_argument("--path", action="store_true", help="add the launchers' folder to the user's PATH")
    ap.add_argument("--compile", action="store_true", help="precompile the packages")
    ap.add_argument("--machine", action="store_true",
                    help="the per-machine install (elevated): the facility folder, its permissions, the admins, the "
                         "PATH for every account")
    ap.add_argument("--admins", default="", help="more admins for the policy, ';'-separated (DOMAIN\\user)")
    ap.add_argument("--python", help="the Python the entries run (default: this one)")
    ap.add_argument("--bin", help="the launchers' folder (default: <python>/../bin)")
    a = ap.parse_args(argv)
    python = Path(a.python or sys.executable).resolve()
    bindir = Path(a.bin).resolve() if a.bin else python.parent.parent / "bin"
    log = Log(python.parent.parent / "install.log" if a.action in ("install", "uninstall") else None)
    if a.action == "check":
        return 0 if check(log) else 1
    if a.action == "detect":
        for c, where in C.detect().items():
            log(f"{c}={'1' if where else '0'}  {C.LABELS[c]}: {', '.join(where) or 'not found'}")
        return 0
    if os.name != "nt":
        log("winsetup install/uninstall are for Windows (elsewhere: ls6t connect)")
        return 1
    if a.action == "install":
        return install(python, bindir, [c for c in C.CLIENTS if getattr(a, c)], a.sim, a.path, a.compile, log,
                       machine=a.machine, admins=[x for x in a.admins.replace(",", ";").split(";") if x.strip()])
    return uninstall(python, bindir, log, machine=a.machine)


if __name__ == "__main__":
    sys.exit(main())
