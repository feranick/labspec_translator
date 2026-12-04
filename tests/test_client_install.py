"""The client installs itself into the other chat apps' settings (as phnt's, phnt 2026.12.03.16): `ls6t-client
install | uninstall | status` (mcpb/server/index.js, node on the source, with --home and --json), and the one-line
shell script against a file:// release."""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "mcpb" / "server" / "index.js"
SCRIPT = ROOT / "installer" / "install-ls6t-client.sh"

CODEX = """# my settings
model = "o3"

[mcp_servers.other]
command = "x"

[mcp_servers.ls6t-raman]
command = "old"

[mcp_servers.ls6t-raman.env]
A = "1"

[profiles.p]
k = 1
"""


def _run(home, *args, check_rc=None):
    p = subprocess.run([NODE, str(INDEX), *args, "--home", str(home), "--json"], capture_output=True, text=True,
                       timeout=60)
    out = json.loads(p.stdout)
    if check_rc is not None:
        assert p.returncode == check_rc, (p.returncode, p.stdout, p.stderr)
    return out, p.returncode


def _home(tmp_path):
    h = tmp_path / "home"
    (h / ".codex").mkdir(parents=True)
    (h / ".codex" / "config.toml").write_text(CODEX)
    (h / ".gemini").mkdir()
    (h / ".gemini" / "settings.json").write_text(json.dumps({"theme": "dark", "mcpServers": {"x": {"command": "y"}}}))
    b = h / ".lmstudio" / "apps" / "bionic" / ".internal"
    b.mkdir(parents=True)
    (b / "ng-mcp.json").write_text(json.dumps({"servers": [{"id": "u1", "name": "other", "enabled": True}]}))
    (h / ".claude.json").write_text(json.dumps({"numStartups": 3, "projects": {"/p": {}}, "mcpServers": {}}))
    (h / ".cursor").mkdir()
    return h


def _by_app(out):
    return {a["app"]: a for a in out["apps"]}


def test_install_uninstall_every_format(tmp_path):
    h = _home(tmp_path)
    out, _ = _run(h, "install", check_rc=0)
    r = _by_app(out)
    # every app found, Claude desktop left alone (it has the .mcpb)
    assert set(r) == {"codex", "gemini", "bionic", "lmstudio", "claude-code", "cursor"}, r
    prog = out["program"]
    script = h / ".ls6t-client" / "bin" / "ls6t-client.js"
    assert prog["copied"] and prog["args"] == [str(script)] and script.read_bytes() == INDEX.read_bytes()
    # Codex: our old table and its sub-table replaced, comments and the other tables kept
    t = (h / ".codex" / "config.toml").read_text()
    assert t.count("[mcp_servers.ls6t-raman]") == 1 and "[mcp_servers.ls6t-raman.env]" not in t
    assert "# my settings" in t and "[mcp_servers.other]" in t and "[profiles.p]" in t and 'command = "old"' not in t
    assert "tool_timeout_sec = 120" in t and json.dumps(str(script)) in t
    g = json.loads((h / ".gemini" / "settings.json").read_text())
    assert g["theme"] == "dark" and g["mcpServers"]["x"] == {"command": "y"}
    assert g["mcpServers"]["ls6t-raman"] == {"command": prog["command"], "args": prog["args"]}
    bi = json.loads((h / ".lmstudio" / "apps" / "bionic" / ".internal" / "ng-mcp.json").read_text())
    ours = [s for s in bi["servers"] if s["name"] == "ls6t-raman"][0]
    assert ours["enabled"] and ours["connection"] == {"type": "stdio", "command": prog["command"],
                                                      "args": prog["args"]} and len(ours["id"]) == 36
    cc = json.loads((h / ".claude.json").read_text())
    assert cc["numStartups"] == 3 and cc["projects"] == {"/p": {}}
    assert cc["mcpServers"]["ls6t-raman"] == {"type": "stdio", "command": prog["command"], "args": prog["args"],
                                             "env": {}}
    assert r["cursor"]["result"] == "added (a new file)" and r["lmstudio"]["result"] == "added (a new file)"
    # one backup, of the file as it was before the client first changed it
    assert (h / ".codex" / "config.toml.ls6t-backup").read_text() == CODEX
    # again: nothing changes (the Bionic id kept), no new backup
    before = {p: p.read_bytes() for p in h.rglob("*") if p.is_file()}
    out2, _ = _run(h, "install", check_rc=0)
    assert all(a["result"] == "already there" for a in out2["apps"]), out2
    assert {p: p.read_bytes() for p in h.rglob("*") if p.is_file()} == before
    st, _ = _run(h, "status", check_rc=0)
    s = _by_app(st)
    assert s["codex"]["entry"]["command"] == prog["command"] and s["claude"]["found"] is False
    assert all("missing" not in a for a in st["apps"])
    # uninstall: only ours, from every format; the original Codex text back
    out3, _ = _run(h, "uninstall", check_rc=0)
    assert all(a["result"] in ("removed",) for a in out3["apps"]), out3
    t = (h / ".codex" / "config.toml").read_text()
    assert "ls6t-raman" not in t and "[mcp_servers.other]" in t and "[profiles.p]" in t and "# my settings" in t
    assert "ls6t-raman" not in json.dumps(json.loads((h / ".claude.json").read_text()))
    assert [s["name"] for s in json.loads((h / ".lmstudio" / "apps" / "bionic" / ".internal" / "ng-mcp.json")
                                          .read_text())["servers"]] == ["other"]
    out4, _ = _run(h, "uninstall", check_rc=0)
    assert all(a["result"] == "nothing to remove" for a in out4["apps"]), out4
    # the backup was never overwritten
    assert (h / ".codex" / "config.toml.ls6t-backup").read_text() == CODEX
    # the program removed: status says so
    _run(h, "install", "--apps", "gemini", check_rc=0)
    (h / ".ls6t-client" / "bin" / "ls6t-client.js").unlink()
    st, _ = _run(h, "status")
    assert "MISSING" in _by_app(st)["gemini"]["missing"]


def test_a_file_that_does_not_parse_is_left_alone(tmp_path):
    h = _home(tmp_path)
    bad = '{\n  // a comment, VS Code style\n  "mcpServers": {}\n}\n'
    (h / ".cursor" / "mcp.json").write_text(bad)
    out, rc = _run(h, "install")
    r = _by_app(out)
    assert rc == 1 and r["cursor"]["result"] == "refused" and "not plain JSON" in r["cursor"]["why"]
    assert (h / ".cursor" / "mcp.json").read_text() == bad and not (h / ".cursor" / "mcp.json.ls6t-backup").exists()
    assert r["gemini"]["result"] == "added" and r["codex"]["result"] == "added"         # the others are done


def test_claude_desktop_only_when_asked_and_unknown_apps(tmp_path):
    h = _home(tmp_path)
    cd = {"darwin": h / "Library" / "Application Support" / "Claude", "win32": h / "AppData" / "Roaming" / "Claude"}\
        .get(sys.platform, h / ".config" / "Claude")
    cd.mkdir(parents=True)
    (cd / "Claude Extensions" / "local.mcpb.nicola-ferralis.ls6t-client").mkdir(parents=True)
    out, _ = _run(h, "install", check_rc=0)
    assert "claude" not in _by_app(out)
    out, _ = _run(h, "install", "--apps", "claude", check_rc=0)
    assert _by_app(out)["claude"]["result"].startswith("added") and "listed twice" in out["warning"]
    p = subprocess.run([NODE, str(INDEX), "install", "--apps", "codex,nope", "--home", str(h)], capture_output=True,
                       text=True, timeout=30)
    assert p.returncode == 2 and "unknown app nope" in p.stdout


def test_no_app_found_points_to_the_extension(tmp_path):
    out, _ = _run(tmp_path / "empty", "install", check_rc=0)
    assert out["apps"] == [] and "ls6t-client.mcpb" in out["note"]


def test_the_one_line_script_checks_the_download(tmp_path):
    """install-ls6t-client.sh against a file:// release: a stand-in executable (a shell script answering `install`)
    gzipped with its checksum installs and runs; a wrong checksum installs nothing."""
    if not shutil.which("sh") or not shutil.which("gunzip") or not shutil.which("curl"):
        pytest.skip("sh, gunzip or curl missing")
    rel = tmp_path / "release"
    rel.mkdir()
    fake = b"#!/bin/sh\necho \"fake ls6t-client $*\"\n"
    with gzip.open(rel / "ls6t-client-linux-x64.gz", "wb") as f:
        f.write(fake)
    (rel / "ls6t-client-linux-x64.sha256").write_text(f"{hashlib.sha256(fake).hexdigest()}  ls6t-client-linux-x64\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "uname").write_text('#!/bin/sh\ncase "$1" in -s) echo Linux;; -m) echo x86_64;; esac\n')
    (bin_ / "uname").chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ, HOME=str(home), LS6T_CLIENT_BASE=f"file://{rel}", PATH=f"{bin_}:{os.environ['PATH']}")
    p = subprocess.run(["sh", str(SCRIPT), "--apps", "codex"], capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "fake ls6t-client install --apps codex" in p.stdout
    inst = home / ".ls6t-client" / "bin" / "ls6t-client"
    assert inst.read_bytes() == fake and os.access(inst, os.X_OK)
    # a wrong checksum: refused, nothing replaced
    inst.unlink()
    (rel / "ls6t-client-linux-x64.sha256").write_text("0" * 64 + "  ls6t-client-linux-x64\n")
    p = subprocess.run(["sh", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 1 and "does not match" in p.stderr and not inst.exists()


def test_the_client_setup_and_ci_are_in_place():
    nsi = (ROOT / "installer" / "ls6t-client.nsi").read_text()
    assert "RequestExecutionLevel user" in nsi and '$LOCALAPPDATA\\Programs\\ls6t-client' in nsi
    assert "taskkill /F /IM ls6t-client.exe" in nsi and 'install --no-copy' in nsi and 'ls6t-client.exe" uninstall' in nsi
    src = INDEX.read_text()
    assert "require.main === module || isSea()" in src
    yml = (ROOT / ".github" / "workflows" / "installer.yml").read_text()
    for needle in ("build_client_exe.py --target linux-x64", "--target macos-arm64", "--target macos-x64",
                   "--target windows-x64", "install-ls6t-client.sh", "ls6t-client-setup.exe"):
        assert needle in yml, needle
