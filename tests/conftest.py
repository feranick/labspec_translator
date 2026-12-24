"""Every test runs on the simulator in its own folders (LS6T_HOME, LS6T_OUT under tmp_path)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from labspec_translator import sim as S  # noqa: E402


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LS6T_MODE", "sim")
    monkeypatch.setenv("LS6T_OUT", str(tmp_path / "runs"))
    monkeypatch.setenv("LS6T_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("LS6T_PROFILE", raising=False)
    monkeypatch.delenv("LS6T_MAX_MINUTES", raising=False)
    monkeypatch.setenv("LS6T_FACILITY", "")            # no facility folder unless a test makes one
    # never this computer's own %ProgramData%\ls6t, its rights or its labt-client (ADOPTING_LABT step 12, item 3)
    monkeypatch.delenv("LS6T_ACCESS", raising=False)
    monkeypatch.setenv("LABT_CLIENT_DIR", str(tmp_path / "labt-client"))
    monkeypatch.setenv("LS6T_LIBRARIES", str(tmp_path / "empty_libraries"))  # never leak PC's installed .h5 files
    monkeypatch.setenv("LS6T_CONFIRM", "request")
    yield
    S.stop_all()
    _release_held_locks()


def _release_held_locks():
    """An instrument lock a test left held by this process (labt's lock, 2026.12.10.8: held until released, so a
    test that took one for a fake request and did not release it must not keep it into the next test)."""
    try:
        from lab_translator import lock as L
    except ImportError:
        return
    with L._GUARD:
        held = list(L._HELD.values())
        L._HELD.clear()
    for fl, _request in held:
        if fl is not None:
            try:
                fl.release()
            except OSError:
                pass
