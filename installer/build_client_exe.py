"""Builds the ls6t client as one executable, no Node.js needed (as phnt's client, phnt 2026.12.03.16): Node's single
executable application (SEA) made from the same `mcpb/server/index.js` the Claude desktop extension runs.

    python installer/build_client_exe.py --target linux-x64|macos-arm64|macos-x64|windows-x64 [--node PATH]
                                          [--out DIR] [--setup MAKENSIS]

1. `build_mcpb.build()` writes dist/ls6t-client.js (this version and the tool list filled in): the SEA's main script,
   one CommonJS file with Node's built-in modules only.
2. sea-config.json -> `node --experimental-sea-config` makes the blob. Without the code cache the blob does not
   depend on the CPU: the Intel Mac build is made on an Apple Silicon runner, the blob by the runner's node, the
   binary the official node of the same version for x64 (`--node` that one; the versions must match).
3. A copy of the node binary gets the blob with postject (macOS: the signature removed before, an ad-hoc one made
   after: an unsigned arm64 binary does not run).
4. ls6t-client-<target>[.exe] with its .sha256, and on macOS and Linux a .gz (gzip -9) for the one-line installer.
   With --setup (makensis) on windows-x64: also ls6t-client-setup.exe (installer/ls6t-client.nsi).

Sizes: node itself plus about 30 kB (about 117 MB on Linux); gzipped about 43 MB; the Windows setup about 29 MB.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import build_mcpb as B  # noqa: E402

TARGETS = ("linux-x64", "macos-arm64", "macos-x64", "windows-x64")
FUSE = "NODE_SEA_FUSE_fce680ab2cc467b6e072b8b5df1996b2"
POSTJECT = "postject@1.0.0-alpha.6"


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def build(target: str, out_dir: Path, node: str | None = None, setup: str | None = None) -> dict:
    if target not in TARGETS:
        raise SystemExit(f"--target: one of {', '.join(TARGETS)}")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    B.build(out_dir)                                   # ls6t-client.js and .mcpb, this version
    work = out_dir / f"sea-{target}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    shutil.copy(out_dir / B.SCRIPT, work / "ls6t-client.js")
    (work / "sea-config.json").write_text(json.dumps({
        "main": "ls6t-client.js", "output": "sea-prep.blob", "disableExperimentalSEAWarning": True,
        "useSnapshot": False, "useCodeCache": False}), encoding="utf-8")
    run([shutil.which("node") or "node", "--experimental-sea-config", "sea-config.json"], cwd=work)
    src = Path(node or shutil.which("node") or "node")
    exe = out_dir / (f"ls6t-client-{target}" + (".exe" if target.startswith("windows") else ""))
    shutil.copy(src, exe)
    os.chmod(exe, 0o755)
    mac = target.startswith("macos")
    if mac:
        run(["codesign", "--remove-signature", exe])
    cmd = ["npx", "--yes", POSTJECT, exe, "NODE_SEA_BLOB", work / "sea-prep.blob", "--sentinel-fuse", FUSE]
    if mac:
        cmd += ["--macho-segment-name", "NODE_SEA"]
    if os.name == "nt":
        cmd[0] = "npx.cmd"
    run(cmd)
    if mac:
        run(["codesign", "--sign", "-", exe])
    out = {"exe": str(exe), "sha256": sha256(exe), "bytes": exe.stat().st_size}
    (exe.parent / (exe.name + ".sha256")).write_text(f"{out['sha256']}  {exe.name}\n", encoding="ascii")
    if not target.startswith("windows"):
        gz = exe.with_name(exe.name + ".gz")
        with open(exe, "rb") as fi, gzip.open(gz, "wb", compresslevel=9) as fo:
            shutil.copyfileobj(fi, fo)
        out["gz"] = str(gz)
    if setup and target.startswith("windows"):
        setup_exe = out_dir / "ls6t-client-setup.exe"
        run([setup, f"-DVERSION={B.ls6t_version()}", f"-DEXE={exe}", f"-DOUTFILE={setup_exe}",
             str(ROOT / "installer" / "ls6t-client.nsi")])
        out["setup"] = str(setup_exe)
    shutil.rmtree(work, ignore_errors=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", required=True, choices=TARGETS)
    ap.add_argument("--node", help="the node binary to embed (default: this one; the macOS x64 build: the official "
                                   "x64 node of the same version)")
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--setup", help="makensis: also the Windows setup (windows-x64 only)")
    a = ap.parse_args(argv)
    print(json.dumps(build(a.target, Path(a.out), a.node, a.setup), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
