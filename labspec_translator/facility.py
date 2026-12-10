"""facility.py — ls6t on a shared facility PC, through labt (lab_translator), the facility layer shared with phnt and
dsxt (ADOPTING_LABT.md step 3, 2026.12.09.5).

ls6t describes itself once (labt_instrument.INSTRUMENT) and labt's `Facility` (FAC) does the work: who is asking
(single, admin, user), the admin's policy and each account's limits, the usage log, `admin init`, the folder's
permissions. This module keeps the names the rest of ls6t (and the session, admin page and panel code that moves
onto labt in the next steps) has always called, each a thin call into FAC.

The facility folder (config.facility_dir(): %ProgramData%\\ls6t), made by `ls6t admin init`:

    facility.json, policy.json, policy_log.jsonl   labt's; users read them, Administrators write the policy
    profile.json                                    the instrument's profile (a person reviewed it); users read it
    usage\\<account>.jsonl                           one line per request and per session
    tls\\                                            the session's certificate (made by `admin init`)
    vbs\\                                            the LabSpec scripts (`ls6t bridge install`, the installer)
    live\\                                           what changes while the Raman runs, whoever measures: the lock,
                                                    the bridge folder, the learned corrections and logs, the panels'
                                                    files (config.home() in facility mode); the one folder users write

The limits are guardrails on what an LLM does through ls6t, not a security boundary against a person with a Windows
login (who can run LabSpec directly): the brief's decision 8.
"""
from __future__ import annotations

from pathlib import Path

from lab_translator import tls as _tls
from lab_translator.facility import ASK, VERSION, current_user, norm, safe_name  # noqa: F401  (re-exported)

from . import config
from .labt_instrument import FAC, INSTRUMENT, with_instructions  # noqa: F401  (re-exported)

NOT_ADMIN = ASK                     # "ask the instrument's admin"
POLICY_VERSION = VERSION

# ls6t's names for the policy's limits and settings (the admin page until step 7 uses them); the Limit list is the source
LIMITS = {x.key: (f"limits.{x.profile_key}", x.factor) for x in INSTRUMENT.limits}
LIMIT_TEXT = {x.key: f"{x.label} ({x.unit})" if x.unit else x.label for x in INSTRUMENT.limits}
USER_KEYS = {"allowed": bool, "kinds": list, "unsupervised": bool, "request_hours_max": (int, float),
             "session_hours_max": (int, float), "limits": dict, "email": str, "name": str, "note": str}
DEFAULTS = {"allowed": False, "kinds": list(INSTRUMENT.default_kinds), "unsupervised": False, "session_hours_max": 4.0}
CSV_COLUMNS = ["type", "user", "request", "start", "end", "minutes", "acquisition_s", "kinds", "studies", "outcome"]

_safe = safe_name


def _prof(prof):
    if prof is None:
        from . import profile as P
        return P.load()
    return prof


# ---------------------------------------------------------------- who
def access(pol: dict | None = None) -> dict:
    return FAC.access(pol)


def is_user() -> bool:
    return FAC.is_user()


def forced_user() -> bool:
    return FAC.forced_user()


def is_windows_admin() -> bool:
    return FAC.is_windows_admin()


# ---------------------------------------------------------------- the policy
def policy_path() -> Path:
    return FAC.policy_path()


def usage_dir() -> Path:
    return FAC.usage_dir()


def clear_policy_cache() -> None:
    FAC.clear_cache()


def instrument_max(prof: dict) -> dict:
    return FAC.instrument_max(prof)


def default_policy(prof: dict) -> dict:
    return FAC.default_policy(prof)


def check_policy(pol, prof: dict) -> list:
    return FAC.check_policy(pol, prof)


def load_policy(prof: dict | None = None) -> tuple:
    """(policy, []) or (None, [why])."""
    return FAC.load_policy(prof)


def save_policy(pol: dict, change: str, prof: dict | None = None) -> dict:
    """The policy written (an elevated Administrator only: PermissionError otherwise); {ok, policy} or {ok: False,
    errors} for a policy that is not valid (labt raises ValueError for it)."""
    try:
        FAC.save_policy(pol, change, prof)
    except ValueError as exc:
        return {"ok": False, "errors": [str(exc)]}
    got, _ = FAC.load_policy()
    return {"ok": True, "policy": got}


def _user_entry(pol: dict, user: str) -> dict:
    for k, v in ((pol or {}).get("users") or {}).items():
        if norm(k) == norm(user):
            return v if isinstance(v, dict) else {}
    return {}


def effective(pol: dict, user: str, prof: dict | None = None) -> dict:
    return FAC.effective(pol, user, _prof(prof))


def apply_limits(prof: dict, limits: dict) -> dict:
    return FAC.apply_limits(prof, limits)


def for_request(studies: dict, prof: dict | None = None) -> dict:
    return FAC.for_request(studies, prof)


def user_errors(errors: list, user: str, prof: dict) -> list:
    return FAC.user_errors(errors, user, prof)


def status() -> dict:
    return FAC.status()


def policy_for_request(prof: dict | None = None):
    return FAC.policy_for_request(prof)


def policy_log(n: int = 50) -> list:
    return FAC.policy_log(n)


# ---------------------------------------------------------------- usage
def record_usage(row: dict) -> None:
    """One line in usage\\<account>.jsonl (facility mode only; a failure never stops a request)."""
    if not config.facility_active():
        return
    try:
        FAC.record_usage(row)
    except Exception:  # noqa: BLE001
        pass


def request_usage(folder, req: dict, state: str, acquisition_s=None, **extra) -> dict:
    return FAC.request_usage(folder, req, state, acquisition_s=acquisition_s, **extra)


def read_usage(since: str | None = None, until: str | None = None, user: str | None = None) -> list:
    return FAC.read_usage(since, until, user)


def usage_csv(rows: list) -> str:
    return FAC.usage_csv(rows)


def known_users(pol: dict | None) -> list:
    return FAC.known_users(pol)


# ---------------------------------------------------------------- the folder
def acl_plan(root: Path) -> list:
    return FAC.acl_plan(root)


def apply_acls(root: Path | None = None, run=None) -> dict:
    """The facility folder's permissions (labt's plan: users read everywhere, write only live\\ and their own usage
    file). {ok, steps}."""
    steps = FAC.apply_acls(root, run)
    bad = [s for s in steps if s.get("exit") not in (0, None) or s.get("error")]
    return {"ok": not bad, "steps": steps, **({"failed": bad} if bad else {}),
            **({} if steps else {"note": "not Windows: nothing to set"})}


def init(copy_from: Path | None = None) -> dict:
    """`ls6t admin init` (an elevated Administrator): labt's init with the session's certificate. Idempotent: run
    again after an update, it moves what changes while the Raman runs into live\\ and sets the permissions again."""
    try:
        return FAC.init(copy_from, make_cert=lambda d: _tls.ensure_cert(d, INSTRUMENT.tool))
    except (PermissionError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc)}


def session() -> dict | None:
    """The session running on this PC (labt's live\\session.json, its process alive), or None; one left by a log-off
    is cleared, with its usage line."""
    if not config.facility_active():
        return None
    from lab_translator.sessions import Files
    return Files(FAC).current()


def session_ended(started_at=None, sid: str | None = None) -> dict | None:
    """How a session ended ({how, ended_at}); None while it runs; {} when no longer recorded."""
    from lab_translator.sessions import Files
    return Files(FAC).ended_info(started_at, sid)


def active_session():
    """labt's Session this process serves (`ls6t session`), or None."""
    from lab_translator import sessions
    return sessions.active()
