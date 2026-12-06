"""facility.py — ls6t on a shared facility PC: the policy, each account's effective limits, the usage log.

User-mode brief (Nicola, 2026-12-01), step 1. On a facility PC the instrument's own data live in one folder for every
Windows account (config.facility_dir(): %ProgramData%\\ls6t), made by `ls6t admin init`: the profile, the instrument
lock, the bridge folder, the learned corrections and references, and here:

    policy.json       written only by the admin page (Windows Administrators); every account reads it
    policy_log.jsonl  every change: who, when, what
    usage/<account>.jsonl  one line per request: account, start, end, kinds, outcome, acquisition time
    facility.json     made by `ls6t admin init`: the folder is a facility folder

Who is who: identity comes from Windows (DOMAIN\\user); ls6t keeps no logins. Without a facility folder ls6t runs as
before ("single"). With one, an account is "admin" when the policy lists it in `admins` (the SSH accounts of the
people who run the PC) or when the process runs elevated as an Administrator; every other account is "user": its
studies are validated against its effective limits (the lower of the policy's and its own), its kinds, and whether
it is allowed at all, and a missing or invalid policy refuses every request.

The limits are guardrails on what an LLM does through ls6t, not a security boundary against a person with a Windows
login (who can run LabSpec directly): the brief's decision 8.
"""
from __future__ import annotations

import copy
import csv
import getpass
import io
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from . import config
from .io_util import read_json, write_json

POLICY_VERSION = 1
# policy key -> (profile path, factor from the policy's unit to the profile's)
LIMITS = {"laser_power_pct_max": ("limits.max_filter_pct", 1.0),
          "acq_s_max": ("limits.max_exposure_s", 1.0),
          "accumulations_max": ("limits.max_accumulations", 1.0),
          "map_points_max": ("limits.max_points", 1.0),
          "request_hours_max": ("limits.max_minutes", 60.0)}
LIMIT_TEXT = {"laser_power_pct_max": "highest filter (laser power, %)", "acq_s_max": "longest exposure (s)",
              "accumulations_max": "most accumulations", "map_points_max": "most points in a study",
              "request_hours_max": "longest request (h)"}
USER_KEYS = {"allowed": bool, "kinds": list, "unsupervised": bool, "request_hours_max": (int, float),
             "session_hours_max": (int, float), "limits": dict, "email": str, "name": str, "note": str}
DEFAULTS = {"allowed": False, "kinds": ["spectrum", "calibration"], "unsupervised": False, "session_hours_max": 4.0}
NOT_ADMIN = "ask the instrument's admin"
SESSION = None          # the facility session this process serves (sessions.Session), if any


# ---------------------------------------------------------------- who

def current_user() -> str:
    """This process's Windows account, DOMAIN\\user (elsewhere: the login name)."""
    if os.name == "nt":
        u, d = os.environ.get("USERNAME"), os.environ.get("USERDOMAIN")
        if u:
            return f"{d}\\{u}" if d else u
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "unknown"


def norm(user: str) -> str:
    return str(user or "").strip().lower()


def forced_user() -> bool:
    """LS6T_ACCESS=user (or `ls6t-mcp --access user`): this process is a facility user whatever its account and
    elevation. It only lowers rights (Nicola, 2026-12-01: an SSH login is elevated, so user mode could not be tried
    from the Mac)."""
    return os.environ.get("LS6T_ACCESS", "").strip().lower() == "user"


def is_windows_admin() -> bool:
    """Whether this process may write the policy: Windows, elevated as an Administrator (IsUserAnAdmin; the policy's
    ACL lets only Administrators write it); elsewhere root, or the owner of the facility folder (a developer's).
    Never with LS6T_ACCESS=user."""
    if forced_user():
        return False
    if os.name == "nt":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            return False
    try:
        if os.geteuid() == 0:
            return True
        f = config.facility_dir()
        while f is not None and not f.exists() and f.parent != f:
            f = f.parent                    # not made yet: whoever owns where it will go
        return bool(f and f.exists() and f.stat().st_uid == os.geteuid())
    except (AttributeError, OSError):
        return False


_POLICY_CACHE: dict[str, tuple[tuple[int, int, int], dict]] = {}
_POLICY_LOCK = threading.Lock()


def clear_policy_cache() -> None:
    """Drop cached policy.json reads."""
    with _POLICY_LOCK:
        _POLICY_CACHE.clear()


def _read_policy_cached(p: Path) -> tuple[dict | None, str | None]:
    """Read and parse policy.json cached by (st_ino, st_mtime_ns, st_size); returns (dict_copy, error_or_None)."""
    key = str(p)
    try:
        st = p.stat()
    except OSError:
        with _POLICY_LOCK:
            _POLICY_CACHE.pop(key, None)
        return None, None
    sig = (st.st_ino, st.st_mtime_ns, st.st_size)
    with _POLICY_LOCK:
        hit = _POLICY_CACHE.get(key)
        if hit is not None and hit[0] == sig:
            return copy.deepcopy(hit[1]), None
    try:
        pol = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        with _POLICY_LOCK:
            _POLICY_CACHE.pop(key, None)
        return None, f"{type(exc).__name__}: {exc}"
    if isinstance(pol, dict):
        with _POLICY_LOCK:
            if len(_POLICY_CACHE) > 8:
                _POLICY_CACHE.clear()
            _POLICY_CACHE[key] = (sig, copy.deepcopy(pol))
    return pol, None


def policy_path() -> Path:
    return (config.facility_dir() or config.home()) / "policy.json"


def usage_dir() -> Path:
    return (config.facility_dir() or config.home()) / "usage"


def access(pol: dict | None = None) -> dict:
    """{"facility": bool, "mode": single | admin | user, "user": account, "why": ...}."""
    user = current_user()
    if not config.facility_active():
        return {"facility": False, "mode": "single", "user": user}
    if forced_user():
        return {"facility": True, "mode": "user", "user": user, "why": "LS6T_ACCESS=user (rights lowered on purpose)"}
    if pol is None:
        raw, _ = _read_policy_cached(policy_path())
        pol = raw if isinstance(raw, dict) else {}
    admins = {norm(a) for a in (pol.get("admins") or []) if isinstance(a, str)}
    if norm(user) in admins:
        return {"facility": True, "mode": "admin", "user": user, "why": "listed in the policy's admins"}
    if is_windows_admin():
        return {"facility": True, "mode": "admin", "user": user, "why": "an Administrator (elevated)"}
    return {"facility": True, "mode": "user", "user": user}


# ---------------------------------------------------------------- the policy

def instrument_max(prof: dict) -> dict:
    """The instrument's own maxima, in the policy's units: the profile's limits (a person reviewed them)."""
    lim = prof.get("limits") or {}
    out = {}
    for k, (path, f) in LIMITS.items():
        v = lim.get(path.split(".", 1)[1])
        if isinstance(v, (int, float)):
            out[k] = float(v) / f
    return out


def default_policy(prof: dict) -> dict:
    """A new policy: the instrument's limits as they are, nobody allowed yet, the creator as admin."""
    return {"version": POLICY_VERSION, "limits": {k: round(v, 3) for k, v in instrument_max(prof).items()},
            "defaults": dict(DEFAULTS), "users": {}, "admins": []}


def _kinds() -> tuple:
    from .format import KINDS
    return KINDS


def _check_limits(lim, where: str, mx: dict, errors: list) -> None:
    if not isinstance(lim, dict):
        errors.append(f"{where}: an object of limits")
        return
    for k, v in lim.items():
        if k not in LIMITS:
            errors.append(f"{where}.{k}: not a limit ({', '.join(LIMITS)})")
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            errors.append(f"{where}.{k}: a positive number")
        elif k in mx and v > mx[k] + 1e-9:
            errors.append(f"{where}.{k} = {v:g} is above the instrument's own maximum {mx[k]:g} "
                          f"(the profile's {LIMITS[k][0]})")


def _check_user(u, where: str, mx: dict, errors: list) -> None:
    if not isinstance(u, dict):
        errors.append(f"{where}: an object")
        return
    for k, v in u.items():
        t = USER_KEYS.get(k)
        if t is None:
            errors.append(f"{where}.{k}: not a setting ({', '.join(USER_KEYS)})")
        elif t is bool and not isinstance(v, bool) or t is not bool and (isinstance(v, bool) or not isinstance(v, t)):
            errors.append(f"{where}.{k}: {t.__name__ if isinstance(t, type) else 'a number'}")
        elif k == "kinds" and [x for x in v if x not in _kinds()]:
            errors.append(f"{where}.kinds: unknown {[x for x in v if x not in _kinds()]} (kinds: {', '.join(_kinds())})")
        elif k in ("request_hours_max", "session_hours_max") and v <= 0:
            errors.append(f"{where}.{k}: a positive number of hours")
        elif k == "request_hours_max" and "request_hours_max" in mx and v > mx["request_hours_max"] + 1e-9:
            errors.append(f"{where}.request_hours_max = {v:g} is above the instrument's own maximum "
                          f"{mx['request_hours_max']:g}")
        elif k == "limits":
            _check_limits(v, where + ".limits", mx, errors)
        elif k == "email" and v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            errors.append(f"{where}.email: an address")


def check_policy(pol, prof: dict) -> list:
    """Every problem of a policy (empty: valid)."""
    errors: list = []
    if not isinstance(pol, dict):
        return ["the policy is not a JSON object"]
    if pol.get("version") != POLICY_VERSION:
        errors.append(f"version: {POLICY_VERSION}")
    for k in pol:
        if k not in ("version", "limits", "defaults", "users", "admins", "updated", "updated_by"):
            errors.append(f"{k}: not a policy key (version, limits, defaults, users, admins)")
    mx = instrument_max(prof)
    _check_limits(pol.get("limits", {}), "limits", mx, errors)
    _check_user(pol.get("defaults", {}), "defaults", mx, errors)
    users = pol.get("users", {})
    if not isinstance(users, dict):
        errors.append("users: an object {account: settings}")
    else:
        for name, u in users.items():
            _check_user(u, f"users[{name!r}]", mx, errors)
    adm = pol.get("admins", [])
    if not isinstance(adm, list) or [a for a in adm if not isinstance(a, str) or not a.strip()]:
        errors.append("admins: a list of accounts (DOMAIN\\user)")
    return errors


def load_policy(prof: dict | None = None) -> tuple[dict | None, list]:
    """(policy, problems): (None, [why]) when it is missing or unreadable."""
    p = policy_path()
    pol, err = _read_policy_cached(p)
    if err is not None:
        return None, [f"the facility policy cannot be read ({err})"]
    if pol is None:
        return None, [f"no facility policy ({p}): the admin makes it with `ls6t admin`"]
    if prof is None:
        from . import profile as P
        prof = P.load()
    errs = check_policy(pol, prof)
    return (pol if not errs else None), errs


def _user_entry(pol: dict, user: str) -> dict:
    for k, v in (pol.get("users") or {}).items():
        if norm(k) == norm(user):
            return v if isinstance(v, dict) else {}
    return {}


def effective(pol: dict, user: str, prof: dict | None = None) -> dict:
    """An account's settings: the defaults overlaid by its own; each limit the lowest of the instrument's (profile),
    the policy's and its own."""
    if prof is None:
        from . import profile as P
        prof = P.load()
    u = _user_entry(pol, user)
    eff = dict(DEFAULTS)
    eff.update({k: v for k, v in (pol.get("defaults") or {}).items() if k != "limits"})
    eff.update({k: v for k, v in u.items() if k != "limits"})
    lim = dict(instrument_max(prof))
    for src in ((pol.get("defaults") or {}).get("limits") or {}, pol.get("limits") or {}, u.get("limits") or {}):
        for k, v in src.items():
            if k in LIMITS and isinstance(v, (int, float)):
                lim[k] = min(lim.get(k, float(v)), float(v))
    if isinstance(eff.get("request_hours_max"), (int, float)):
        lim["request_hours_max"] = min(lim.get("request_hours_max", 1e9), float(eff["request_hours_max"]))
    eff["request_hours_max"] = lim.get("request_hours_max")
    eff["limits"] = lim
    eff["user"] = user
    eff["listed"] = bool(u)
    return eff


def apply_limits(prof: dict, limits: dict) -> dict:
    """A copy of the profile with these (policy-unit) limits applied where lower; each laser's filter cap too."""
    p = copy.deepcopy(prof)
    lim = p.setdefault("limits", {})
    for k, v in (limits or {}).items():
        if k not in LIMITS or not isinstance(v, (int, float)):
            continue
        path, f = LIMITS[k]
        key = path.split(".", 1)[1]
        val = float(v) * f
        cur = lim.get(key)
        if isinstance(cur, (int, float)):
            val = min(float(cur), val)
        lim[key] = int(val) if key in ("max_accumulations", "max_points") else val
        if k == "laser_power_pct_max":
            lim["sensitive_max_filter_pct"] = min(float(lim.get("sensitive_max_filter_pct", val)), val)
            for las in (p.get("lasers") or {}).values():
                if isinstance(las, dict):
                    c = las.get("max_filter_pct")
                    las["max_filter_pct"] = min(float(c), val) if isinstance(c, (int, float)) else val
    return p


def for_request(studies: dict) -> dict:
    """What validation needs on a facility PC: {"mode", "user", "profile" (with the account's limits), "errors"
    (refusing every study), "study_errors" {name: [...]}, "effective"}. Single and admin: the profile as it is."""
    from . import profile as P
    prof = P.load()
    a = access()
    out = {"mode": a["mode"], "user": a["user"], "profile": prof, "errors": [], "study_errors": {}}
    if a["mode"] != "user":
        return out
    pol, probs = load_policy(prof)
    if pol is None:
        out["errors"] = [f"facility policy: {p}" for p in probs[:5]] + [f"no request can run until it is fixed: {NOT_ADMIN}"]
        return out
    eff = effective(pol, a["user"], prof)
    out["effective"] = eff
    if not eff.get("allowed"):
        out["errors"] = [f"facility policy: the account {a['user']} is not allowed to run the Raman through ls6t: "
                         f"{NOT_ADMIN}"]
        return out
    kinds = set(eff.get("kinds") or [])
    for name, st in (studies or {}).items():
        k = st.get("kind", "spectrum") if isinstance(st, dict) else None
        if k is not None and k not in kinds:
            out["study_errors"][name] = [f"facility policy: kind {k!r} is not allowed for {a['user']} (allowed: "
                                         f"{', '.join(sorted(kinds)) or 'none'}): {NOT_ADMIN}"]
    out["profile"] = apply_limits(prof, eff["limits"])
    return out


def save_policy(pol: dict, change: str, prof: dict | None = None) -> dict:
    """The admin page's only way to write the policy: an Administrator, a valid policy, an atomic write, a log line."""
    if forced_user() or not is_windows_admin():
        raise PermissionError(f"only a Windows Administrator (elevated) writes the facility policy: {NOT_ADMIN}")
    if prof is None:
        from . import profile as P
        prof = P.load()
    pol = dict(pol)
    pol["updated"], pol["updated_by"] = time.strftime("%Y-%m-%dT%H:%M:%S"), current_user()
    errs = check_policy(pol, prof)
    if errs:
        return {"ok": False, "errors": errs}
    write_json(policy_path(), pol)
    clear_policy_cache()
    try:
        with open(policy_path().with_name("policy_log.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": pol["updated"], "by": pol["updated_by"], "change": change}) + "\n")
    except OSError:
        pass
    # the atomic write made a new file, with the folder's permissions (every account may change files there): made
    # read-only for users again
    protect([policy_path(), policy_path().with_name("policy_log.jsonl")])
    return {"ok": True, "policy": pol}


# ---------------------------------------------------------------- the folder's permissions (step 4)

SID_ADMINS, SID_SYSTEM, SID_USERS, SID_CREATOR = "*S-1-5-32-544", "*S-1-5-18", "*S-1-5-32-545", "*S-1-3-0"
ADMIN_ONLY = ("policy.json", "policy_log.jsonl", "facility.json")      # users read, Administrators write


def acl_plan(root: Path) -> list:
    """The icacls commands for the facility folder (the brief's table; well-known SIDs, so any Windows language):
    the folder: Administrators and SYSTEM full, every account (Users) may change files (the instrument lock, the
    bridge folder, the learned corrections and references are written by whoever measures), nothing inherited from
    ProgramData; what is there already takes it (reset); usage\\: an account adds its own file and changes only that
    one (CREATOR OWNER), Administrators read all; policy.json, its log and facility.json: Users read only."""
    r, u = str(root), str(Path(root) / "usage")
    plan = [["icacls", r, "/inheritance:r", "/grant:r", f"{SID_ADMINS}:(OI)(CI)F", f"{SID_SYSTEM}:(OI)(CI)F",
             f"{SID_USERS}:(OI)(CI)M"],
            ["icacls", str(Path(root) / "*"), "/reset", "/T", "/C", "/Q"],
            ["icacls", u, "/inheritance:r", "/grant:r", f"{SID_ADMINS}:(OI)(CI)F", f"{SID_SYSTEM}:(OI)(CI)F",
             f"{SID_USERS}:(RD,WD,AD,X,RA,REA,RC)", f"{SID_CREATOR}:(OI)(IO)M"],
            ["icacls", str(Path(u) / "*"), "/reset", "/C", "/Q"]]
    plan += _protect_cmds([Path(root) / n for n in ADMIN_ONLY])
    return plan


def _protect_cmds(paths) -> list:
    return [["icacls", str(p), "/inheritance:r", "/grant:r", f"{SID_ADMINS}:F", f"{SID_SYSTEM}:F", f"{SID_USERS}:R"]
            for p in paths]


def _icacls(cmds: list, run=None) -> list:
    import subprocess
    run = run or (lambda c: subprocess.run(c, capture_output=True, text=True, timeout=120))
    out = []
    for c in cmds:
        wild = any(ch in c[1] for ch in "*?")
        if wild and not any(Path(c[1]).parent.glob(Path(c[1]).name)):
            continue                        # nothing there yet (icacls would fail on an empty folder)
        if wild or Path(c[1]).exists():
            try:
                p = run(c)
                out.append({"cmd": " ".join(c), "rc": p.returncode,
                            **({"said": (p.stdout or p.stderr or "").strip()[-300:]} if p.returncode else {})})
            except (OSError, ValueError) as exc:
                out.append({"cmd": " ".join(c), "rc": None, "said": str(exc)})
    return out


def protect(paths) -> list:
    """Users read only (Windows; elsewhere nothing): after the policy's atomic write."""
    if os.name != "nt":
        return []
    return _icacls(_protect_cmds([p for p in paths if Path(p).exists()]))


def apply_acls(root: Path | None = None, run=None) -> dict:
    """The installer's step (elevated): the facility folder's permissions. {ok, steps}."""
    root = Path(root or config.facility_dir())
    if os.name != "nt" and run is None:
        return {"ok": True, "steps": [], "note": "not Windows: nothing to set"}
    (root / "usage").mkdir(parents=True, exist_ok=True)
    steps = _icacls(acl_plan(root), run)
    bad = [s for s in steps if s["rc"] not in (0,)]
    return {"ok": not bad, "steps": steps, **({"failed": bad} if bad else {})}


def policy_log(n: int = 50) -> list:
    try:
        rows = policy_path().with_name("policy_log.jsonl").read_text(encoding="utf-8").splitlines()[-n:]
    except OSError:
        return []
    out = []
    for r in reversed(rows):
        try:
            out.append(json.loads(r))
        except ValueError:
            pass
    return out


# ---------------------------------------------------------------- usage

def _safe(user: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(user or "unknown")).strip("_") or "unknown"


def record_usage(row: dict) -> None:
    """One request's line in usage/<account>.jsonl (facility mode only; a failure never stops a request)."""
    if not config.facility_active():
        return
    try:
        usage_dir().mkdir(parents=True, exist_ok=True)
        with open(usage_dir() / f"{_safe(row.get('user'))}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
    except OSError:
        pass


def read_usage(since: str | None = None, until: str | None = None, user: str | None = None) -> list:
    """Every usage line (newest first), filtered by date (YYYY-MM-DD, inclusive) and account."""
    rows = []
    d = usage_dir()
    if not d.exists():
        return rows
    for f in sorted(d.glob("*.jsonl")):
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            day = str(r.get("start") or "")[:10]
            if since and day < since or until and day > until:
                continue
            if user and norm(r.get("user")) != norm(user):
                continue
            rows.append(r)
    rows.sort(key=lambda r: str(r.get("start") or ""), reverse=True)
    return rows


CSV_COLUMNS = ["type", "user", "request", "start", "end", "minutes", "acquisition_s", "kinds", "studies", "outcome"]


def usage_csv(rows: list) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for r in rows:
        w.writerow([";".join(r.get(c) or []) if c == "kinds" else (r.get("type") or "request") if c == "type"
                    else r.get(c, "") for c in CSV_COLUMNS])
    return buf.getvalue()


def known_users(pol: dict | None) -> list:
    """Every account the policy lists or that ran a request here, with its last use."""
    seen: dict = {}
    for k in ((pol or {}).get("users") or {}):
        seen.setdefault(norm(k), {"user": k, "last_use": None, "requests": 0})
    for r in read_usage():
        if r.get("type") == "session":
            continue
        e = seen.setdefault(norm(r.get("user")), {"user": r.get("user"), "last_use": None, "requests": 0})
        e["requests"] += 1
        if not e["last_use"] or str(r.get("start")) > str(e["last_use"]):
            e["last_use"] = r.get("start")
    return sorted(seen.values(), key=lambda e: norm(e["user"]))


def session() -> dict | None:
    """The current session (step 2 of the brief writes session.json); None when there is none."""
    return read_json((config.facility_dir() or config.home()) / "session.json")


# ---------------------------------------------------------------- making the folder

# not copied from an account's folder into a new facility folder: the bridge's live files, locks, scratch
_SKIP = {"bridge", "instrument.lock", "panel", "facility.json", "policy.json", "usage"}


def init(copy_from: Path | None = None) -> dict:
    """`ls6t admin init`: makes the facility folder (facility.json, a policy from the profile) and copies this
    account's instrument data into it (the profile, learned corrections and references, logs; nothing overwritten).
    An Administrator only. The folder's permissions are the installer's (step 4 of the brief)."""
    f = config.facility_dir()
    if f is None:
        return {"ok": False, "error": "no facility folder on this system: set LS6T_FACILITY"}
    if forced_user() or not is_windows_admin():
        return {"ok": False, "error": f"`ls6t admin init` needs a Windows Administrator (an elevated console): "
                                      f"{NOT_ADMIN}"}
    src = Path(copy_from) if copy_from else config._path("LS6T_HOME", Path.home() / "ls6t")
    f.mkdir(parents=True, exist_ok=True)
    copied, kept = [], []
    if src.exists() and src.resolve() != f.resolve():
        for item in sorted(src.iterdir()):
            if item.name in _SKIP or item.name.endswith((".tmp", ".lock")):
                continue
            dst = f / item.name
            if dst.exists():
                kept.append(item.name)
                continue
            try:
                (shutil.copytree if item.is_dir() else shutil.copy2)(item, dst)
                copied.append(item.name)
            except OSError as exc:
                kept.append(f"{item.name} (not copied: {exc})")
    made = not (f / "facility.json").exists()
    if made:
        write_json(f / "facility.json", {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": current_user(),
                                          "copied_from": str(src), "version": POLICY_VERSION})
    if made:
        protect([f / "facility.json"])          # users read it (the installer sets it again with the folder)
    from . import profile as P
    pol_made = False
    if not policy_path().exists():
        pol = default_policy(P.load())
        pol["admins"] = [current_user()]
        r = save_policy(pol, "made by ls6t admin init")
        if not r.get("ok"):
            return {"ok": False, "error": "the first policy is not valid", "errors": r.get("errors")}
        pol_made = True
    return {"ok": True, "facility": str(f), "made": made, "policy_made": pol_made, "copied": copied,
            "already_there": kept,
            "next": ("open `ls6t admin` (as Administrator) to allow accounts and set the limits; until the installer "
                     "sets this folder's permissions (step 4), other accounts cannot write the lock and the learned "
                     "data here")}
