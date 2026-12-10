"""ADOPTING_LABT step 8 (2026.12.10.2): ls6t's processes end when the installer asks (labt's lifecycle: the setup writes
<this Python's folder>/ls6t-exit), and the MCP server over stdio ends with the process that started it. Here the exit
file is in a test folder (Lifecycle's prefix), never sys.prefix."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from lab_translator.lifecycle import Lifecycle

from helpers import SETUP, run_inline
from labspec_translator import config, lifecycle as LC
from labspec_translator import sim as S

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def life(tmp_path, monkeypatch):
    lf = Lifecycle("ls6t", prefix=tmp_path / "python")
    (tmp_path / "python").mkdir()
    monkeypatch.setattr(LC, "LIFE", lf)
    return lf


def test_the_exit_file_is_this_pythons_and_newer_than_the_process(life, tmp_path):
    assert LC.Lifecycle("ls6t").exit_file() == Path(sys.prefix) / "ls6t-exit"
    assert not LC.exit_requested()
    f = tmp_path / "req"
    f.mkdir()
    assert not LC.stop_for_update(f) and not (f / "cancel").exists()
    life.request_exit()
    assert LC.exit_requested() and not LC.exit_requested(since=time.time() + 10)   # a process started after it: no
    assert LC.stop_for_update(f)
    c = json.loads((f / "cancel").read_text())
    assert c["by"] == LC.BY and c["time"]
    (f / "cancel").write_text(json.dumps({"by": "the operator (STOP)", "time": 1}))
    assert LC.stop_for_update(f) and json.loads((f / "cancel").read_text())["by"] == "the operator (STOP)"  # kept


def test_a_running_request_stops_for_the_update_and_puts_the_raman_back(life):
    """The runner takes the installer's request as a STOP between commands: the request ends 'cancelled', saying it
    was the ls6t installer, after closing what it opened (as any STOP)."""
    S.ensure(config.active_bridge_dir())
    life.request_exit()
    st = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    r = run_inline({"s": st})
    assert r["state"] == "cancelled", r.get("state")
    folder = Path(r["request"])
    assert json.loads((folder / "cancel").read_text())["by"] == LC.BY
    state = json.loads((folder / "state.json").read_text())
    assert state.get("stopped_from") == LC.BY or LC.BY in json.dumps(state), state


def test_the_mcp_server_watches_for_the_installer_and_its_parent(monkeypatch):
    pytest.importorskip("mcp")
    from labspec_translator import mcp_server as M
    seen = []
    monkeypatch.setattr(LC, "watch_exit", lambda *a, **k: seen.append("exit"))
    monkeypatch.setattr(LC, "watch_parents", lambda *a, **k: seen.append("parents"))
    monkeypatch.setattr(M.server, "run", lambda *a, **k: seen.append("run"))
    monkeypatch.setattr(sys, "argv", ["ls6t-mcp"])
    M.main()
    assert seen == ["exit", "parents", "run"]                     # stdio: also the process that started it
    seen.clear()
    monkeypatch.setattr(sys, "argv", ["ls6t-mcp", "--http", "0"])
    M.main()
    assert seen[0] == "exit" and "parents" not in seen


def test_a_process_ends_by_itself_when_the_installer_asks(tmp_path):
    """A long-running ls6t process (here `ls6t panel-feed`, as over SSH) started before the request ends within a few
    seconds of it, saying why."""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT)] + [p for p in sys.path if p]))
    code = ("import sys\nfrom lab_translator.lifecycle import Lifecycle\nfrom labspec_translator import lifecycle, cli\n"
            "lifecycle.LIFE = Lifecycle('ls6t', prefix=sys.argv[1])\nsys.exit(cli.main(['panel-feed']))\n")
    (tmp_path / "py").mkdir()
    p = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "py")], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=str(ROOT))
    try:
        time.sleep(3)
        assert p.poll() is None, p.stderr.read()
        Lifecycle("ls6t", prefix=tmp_path / "py").request_exit()
        p.wait(15)
        assert p.returncode == 0 and "ls6t: ending, the setup is replacing ls6t's files" in p.stderr.read()
    finally:
        if p.poll() is None:
            p.kill()
