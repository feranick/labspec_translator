"""Builds the users' client (user-mode brief, step 3): dist/ls6t-client.mcpb, the Claude Desktop extension, and
dist/ls6t-client.js, the same client as one Node script for the other chat apps (ChatGPT / Codex, Gemini CLI,
LM Studio Bionic: `node ls6t-client.js`; .mcpb is Claude Desktop's format).

Both are mcpb/server/index.js (Node, no packages: Claude Desktop runs it with its own Node) with this version and the
PC's tool list shipped with the Python client (labspec_translator/client_tools.json) put in; the .mcpb adds a
manifest made here. Neither holds anything specific to a PC or a user: the address, the code and the certificate
check all come through the chat at pairing.

    python installer/build_mcpb.py [--out DIR]

The CI workflow attaches both to each release; .../releases/latest/download/ls6t-client.mcpb (and .js) always give
the latest.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "ls6t-client.mcpb"
SCRIPT = "ls6t-client.js"
REPO = "https://github.com/feranick/labspec_translator"
LINK = f"{REPO}/releases/latest/download/{NAME}"
SCRIPT_LINK = f"{REPO}/releases/latest/download/{SCRIPT}"


def ls6t_version() -> str:
    t = (ROOT / "labspec_translator" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r"__version__\s*=\s*[\"']([^\"']+)", t).group(1)


def semver(v: str) -> str:
    """YYYY.MM.DD.N -> YYYY.MMDD.N (semver, as the manifest needs; still in order)."""
    p = [int(x) for x in v.split(".")]
    if len(p) == 4:
        return f"{p[0]}.{p[1] * 100 + p[2]}.{p[3]}"
    return ".".join(str(x) for x in (p + [0, 0, 0])[:3])


def manifest(version: str, tools: list) -> dict:
    return {
        "manifest_version": "0.3",
        "name": "ls6t-client",
        "display_name": "ls6t: XploRA Raman",
        "version": semver(version),
        "description": "Use the shared Raman microscope (HORIBA XploRA, ls6t) from Claude: pair with a session "
                       "started at the Raman PC, then ask for measurements.",
        "long_description": (
            "The ls6t client for a shared HORIBA XploRA Raman running labspec-translator (ls6t) " + version + ".\n\n"
            "Start `ls6t session` at the Raman PC and type the line its window shows in the chat (\"Connect to the "
            "Raman: <address> <code> <fingerprint>\"). The PC's certificate is checked against the fingerprint "
            "before the code is sent. Nothing is asked at install: the same extension serves every PC and every "
            "user. It keeps the session's token and each PC's certificate fingerprint in ~/.ls6t-client."),
        "author": {"name": "Nicola Ferralis", "url": REPO},
        "repository": {"type": "git", "url": REPO + ".git"},
        "homepage": REPO,
        "documentation": f"{REPO}/blob/main/USER_GUIDE.md",
        "support": f"{REPO}/issues",
        "server": {
            "type": "node",
            "entry_point": "server/index.js",
            "mcp_config": {"command": "node", "args": ["${__dirname}/server/index.js"], "env": {}},
        },
        "tools": [{"name": t["name"], "description": t.get("description", "")} for t in tools],
        "tools_generated": True,
        "keywords": ["raman", "horiba", "xplora", "labspec", "microscopy", "ls6t"],
        "license": "MIT",
        "compatibility": {"platforms": ["darwin", "win32", "linux"], "runtimes": {"node": ">=16.0.0"}},
    }


def script(version: str, shipped: list) -> str:
    """index.js with this version and the shipped tool list in it: one file that runs anywhere Node runs."""
    src = (ROOT / "mcpb" / "server" / "index.js").read_text(encoding="utf-8")
    for old, new in (("'__LS6T_VERSION__'", json.dumps(version)), ("/*__LS6T_TOOLS__*/null", json.dumps(shipped))):
        assert src.count(old) == 1, old
        src = src.replace(old, new)
    return src


def build(out_dir: Path | None = None) -> Path:
    """dist/ls6t-client.mcpb (Claude desktop) and dist/ls6t-client.js (the same client for the other chat apps)."""
    sys.path.insert(0, str(ROOT))
    from labspec_translator import client as CL           # the same two local tools as the Python client
    version = ls6t_version()
    shipped = json.loads((ROOT / "labspec_translator" / "client_tools.json").read_text(encoding="utf-8"))
    src = script(version, shipped)
    out_dir = Path(out_dir or ROOT / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / SCRIPT).write_text(src, encoding="utf-8", newline="\n")
    out = out_dir / NAME
    m = manifest(version, list(CL.LOCAL_TOOLS) + shipped)
    icon = ROOT / "mcpb" / "icon.png"
    if icon.exists():
        m["icon"] = "icon.png"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(m, indent=2))
        z.writestr("server/index.js", src)
        if icon.exists():
            z.write(icon, "icon.png")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", help="folder for the .mcpb (default: dist/)")
    a = ap.parse_args(argv)
    p = build(Path(a.out) if a.out else None)
    print(f"{p}  ({p.stat().st_size} bytes, ls6t {ls6t_version()})")
    print(p.with_name(SCRIPT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
