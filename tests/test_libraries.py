"""Home-made utilities replaced by libraries the installer bundles (2026.12.08.1): psutil for processes, uptime and
drives; tomlkit for Codex's config.toml."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from labspec_translator import clients as C
from labspec_translator.io_util import pid_alive


def test_pid_alive_with_psutil():
    assert pid_alive(os.getpid()) is True
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert pid_alive(p.pid) is False
    assert pid_alive(None) is None and pid_alive("x") is None and pid_alive(0) is None


def test_processes_and_claude_dirs():
    import psutil
    me = psutil.Process().name().lower()
    found = C._processes(me)
    assert found and all(n == me for n, _e, _c in found) and any("pytest" in " ".join(c) for _n, _e, c in found)
    # the Claude app's folders from its command lines (as on Windows)
    procs = [("claude.exe", r"C:\Program Files\WindowsApps\Claude\claude.exe",
              ["claude.exe", r"--user-data-dir=C:\Users\me\AppData\Roaming\Claude", "--type=renderer"]),
             ("claude.exe", "", ["claude.exe", "--user-data-dir", r"D:\Claude-Data"]),
             ("node.exe", r"C:\nodejs\node.exe", ["node", r"C:\npm\node_modules\@anthropic-ai\claude-code\cli.js"])]
    assert [str(d) for d in C._user_data_dirs(procs)] == [r"C:\Users\me\AppData\Roaming\Claude", r"D:\Claude-Data"]
    assert [C.is_claudecode_process(n, e, " ".join(c)) for n, e, c in procs] == [False, False, True]


def test_codex_toml_keeps_comments_and_refuses_what_it_does_not_edit():
    tl = C.tomllib
    py = r"C:\Program Files\ls6t\python\python.exe"
    text = "# mine\nmodel = 'o3'  # the model\n\n[mcp_servers.other]\ncommand = 'x'  # keep me\n\n[profiles.p]\nk = 1\n"
    new, note = C.toml_merge(text, "ls6t", py, {"LS6T_HOME": r"C:\ProgramData\ls6t"})
    assert note == "added 'ls6t'" and "# mine" in new and "# the model" in new and "# keep me" in new
    d = tl.loads(new)
    assert d["mcp_servers"]["ls6t"]["command"] == py and d["mcp_servers"]["ls6t"]["env"]["LS6T_HOME"].endswith("ls6t")
    assert "command = 'C:\\Program Files\\ls6t\\python\\python.exe'" in new       # literal: as typed
    assert d["profiles"]["p"]["k"] == 1 and d["mcp_servers"]["other"]["command"] == "x"
    # an empty file, then the last entry removed: no empty [mcp_servers] left
    only, _ = C.toml_merge("", "ls6t", py, {})
    gone, ok = C.toml_remove(only, "ls6t", py)
    assert ok and "mcp_servers" not in tl.loads(gone)
    for bad in ("mcp_servers = { ls6t = { command = 'x' } }\n", "mcp_servers.ls6t.command = 'x'\n",
                "[mcp_servers]\nls6t.command = 'x'\n", "[broken\n"):
        with pytest.raises(ValueError):
            C.toml_merge(bad, "ls6t", py, {})
