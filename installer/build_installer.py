"""build_installer.py — builds the Windows installer of labspec-translator: dist/ls6t-setup-<version>.exe.

  python installer/build_installer.py                 # everything (needs network and NSIS)
  python installer/build_installer.py --no-nsis       # stage the files only (build/installer/stage)

Runs on Windows, macOS or Linux with Python 3.14+ and pip. It:
  1. takes python.org's embeddable Python for 64-bit Windows (downloaded once to build/installer/cache, or
     --python-zip FILE) and turns on its site-packages ('import site' in its ._pth file);
  2. builds the labspec-translator wheel and installs it, with its extras mcp, render and windows and every
     dependency, as Windows wheels into that Python's Lib/site-packages (pip --platform win_amd64: no
     compiler, nothing runs at install time);
  3. adds Tcl/Tk and tkinter from python.org's tcltk.msi of the same version (for `ls6t ui`; --no-tkinter leaves it
     out), the launchers (installer/bin), the guides (Markdown and HTML) and the examples;
  4. runs makensis (NSIS 3) on installer/ls6t.nsi.

NSIS: Windows `winget install NSIS.NSIS`; macOS `brew install makensis`; Debian/Ubuntu `apt install nsis`.
The installer is not code-signed: Windows SmartScreen shows "Windows protected your PC" until it is (More info >
Run anyway). --sign "CMD {file}" runs a signing command on the result (e.g. signtool on Windows).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "installer"
BUILD = ROOT / "build" / "installer"
DEFAULT_PYTHON = "3.14.11"       # 2026.12.09.1 (until then 3.12.10, the last 3.12 with Windows binaries): every
#                                 dependency has cp314 win_amd64 wheels; python.org still ships the embeddable zip
#                                 and the full installer's tcltk.msi for 3.14
EXTRAS = "mcp,render,windows"
# dependencies that are Windows-only by their markers: pip evaluates markers for the computer it runs on, so a build
# on macOS or Linux would leave them out
WINDOWS_ONLY = ["comtypes>=1.2", "pywin32>=306", "colorama"]
# TESTING.md too: test mode (`ls6t test`, the hardware_test tool) reads it as its plan from <install>\docs on the PC
DOCS = ["README.md", "INSTALL.md", "ADMIN_GUIDE.md", "USER_GUIDE.md", "FUNCTIONALITY.md", "PROMPTS.md", "TESTING.md"]

CSS = """body{font-family:Segoe UI,system-ui,sans-serif;max-width:1000px;margin:2em auto;padding:0 1em;line-height:1.5;
color:#1d1d1f}code,pre{font-family:Consolas,monospace;background:#f3f3f3}pre{padding:.8em;overflow-x:auto}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.3em .6em;vertical-align:top}h1,h2{border-bottom:1px
solid #ddd}"""


def log(msg: str):
    print(f"[build] {msg}", flush=True)


def version() -> str:
    text = (ROOT / "labspec_translator" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def run(cmd: list, **kw):
    log(" ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def get_python_zip(ver: str, given: str | None) -> Path:
    if given:
        return Path(given).resolve()
    cache = BUILD / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    z = cache / f"python-{ver}-embed-amd64.zip"
    if not z.exists():
        url = f"https://www.python.org/ftp/python/{ver}/python-{ver}-embed-amd64.zip"
        log(f"downloading {url}")
        tmp = z.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as fh:
            shutil.copyfileobj(r, fh)
        tmp.replace(z)
    return z


def stage_python(zip_path: Path, pydir: Path) -> str:
    """Unpacks the embeddable Python and enables site-packages. Returns its tag, e.g. '312'."""
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(pydir)
    pth = sorted(pydir.glob("python3*._pth"))
    if not pth:
        raise SystemExit(f"{zip_path}: no python3XX._pth: not python.org's embeddable Python")
    tag = re.match(r"python(3\d+)\._pth", pth[0].name).group(1)
    lines = pth[0].read_text(encoding="utf-8").splitlines()
    lines = ["import site" if ln.strip() in ("#import site", "# import site") else ln for ln in lines]
    if "import site" not in [ln.strip() for ln in lines]:
        lines.append("import site")
    # the folder itself on sys.path (python.org's ._pth lists '.'; made sure): _tkinter.pyd and the tkinter package
    # are placed there (Nicola, 2026-12-01: the ._pth fixes sys.path, a folder not in it is not searched)
    if "." not in [ln.strip() for ln in lines]:
        lines.insert(1, ".")
    pth[0].write_text("\n".join(lines) + "\n", encoding="utf-8")
    (pydir / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
    return tag


def get_tcltk_msi(ver: str) -> Path:
    """python.org's Tcl/Tk component of the full Windows installer (tcltk.msi: _tkinter, Tcl/Tk DLLs, tkinter, the
    Tcl library), downloaded once: the embeddable Python has none of it, and `ls6t ui` needs it."""
    cache = BUILD / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    m = cache / f"tcltk-{ver}-amd64.msi"
    if not m.exists():
        url = f"https://www.python.org/ftp/python/{ver}/amd64/tcltk.msi"
        log(f"downloading {url}")
        tmp = m.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as fh:
            shutil.copyfileobj(r, fh)
        tmp.replace(m)
    return m


def extract_msi(msi: Path, dest: Path) -> None:
    """An MSI's files: msiexec's administrative install on Windows, msiextract (msitools) or 7z elsewhere."""
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        run(["msiexec", "/a", str(msi), "/qn", f"TARGETDIR={dest.resolve()}"])
    elif shutil.which("msiextract"):
        run(["msiextract", "-C", dest, msi])
    elif shutil.which("7z"):
        run(["7z", "x", f"-o{dest}", msi])
    else:
        raise RuntimeError("no MSI extractor (Windows: msiexec; elsewhere: msitools' msiextract or 7z)")


def place_tkinter(extracted: Path, pydir: Path) -> list:
    """Copies Tcl/Tk from an extracted tcltk.msi next to the embeddable Python: _tkinter.pyd and the Tcl/Tk DLLs into
    its folder (beside python.exe, where the other .pyd are), the tkinter package into it (on sys.path through the
    ._pth's '.'), the Tcl library as python\\tcl (status_ui sets TCL_LIBRARY / TK_LIBRARY to it). Returns what was
    copied; raises when a part is missing."""
    got = []
    pyd = next(iter(sorted(extracted.rglob("_tkinter.pyd"))), None)
    if pyd is None:
        raise RuntimeError("_tkinter.pyd not in the Tcl/Tk package")
    # every DLL beside it: Tcl and Tk whatever their version (Tcl/Tk 8.6: tcl86t.dll, tk86t.dll; Tcl/Tk 9:
    # tcl90.dll, tcl9tk90.dll) and what they need (zlib1.dll, libtommath.dll) (2026.12.09.1, the move to 3.14)
    dlls = sorted(pyd.parent.glob("*.dll"))
    if not any(d.name.lower().startswith("tcl") and "tk" not in d.name.lower() for d in dlls) or \
            not any("tk" in d.name.lower() for d in dlls):
        raise RuntimeError(f"the Tcl and Tk DLLs are not beside _tkinter.pyd ({', '.join(d.name for d in dlls)})")
    shutil.copy2(pyd, pydir / pyd.name)
    got.append(pyd.name)
    for d in dlls:
        if not (pydir / d.name).exists():
            shutil.copy2(d, pydir / d.name)
            got.append(d.name)
    pkg = next((d for d in sorted(extracted.rglob("tkinter")) if d.is_dir() and (d / "__init__.py").exists()), None)
    if pkg is None:
        raise RuntimeError("the tkinter package is not in the Tcl/Tk package")
    shutil.copytree(pkg, pydir / "tkinter", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("test", "tests", "__pycache__"))
    got.append("tkinter/")
    # the Tcl library: a folder tcl\tcl8.6 + tk8.6 (Tcl/Tk 8.6), or none at all: Tcl/Tk 9 carries its script library
    # inside its DLLs (zipfs) (2026.12.09.2: Python 3.14.11's tcltk.msi has no tclX.Y\init.tcl). Copied when there;
    # either way the staged Python's own check (check_tkinter) decides on a Windows build host.
    tcl = next((d.parent for d in sorted(extracted.rglob("tcl[89].*")) if d.is_dir() and (d / "init.tcl").exists()), None)
    if tcl is None:
        tcl = next((d for d in sorted(extracted.rglob("*")) if d.is_dir() and d.name.lower() == "tcl"
                    and any(d.iterdir())), None)
    if tcl is not None:
        shutil.copytree(tcl, pydir / "tcl", dirs_exist_ok=True)
        got.append("tcl/")
    else:
        got.append("no Tcl library folder (Tcl/Tk 9 keeps it inside its DLLs)")
    return got


def tree_listing(root: Path, limit: int = 60) -> str:
    """The extracted package's files, for a build log that has to say what was there."""
    files = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
    return "; ".join(files[:limit]) + (f"; ... ({len(files)} files)" if len(files) > limit else "")


def tcl_dirs(base: Path) -> tuple:
    """(the Tcl library folder, the Tk one) under base: tcl8.6 / tk8.6, or tcl9.0 / tk9.0; None when missing."""
    def find(prefix, marker):
        found = [d for d in sorted(base.glob(prefix + "[89].*")) if d.is_dir() and (d / marker).exists()]
        return found[-1] if found else None
    return find("tcl", "init.tcl"), find("tk", "tk.tcl")


TK_CHECK = ("import tkinter; print('tkinter', tkinter.__file__); t = tkinter.Tcl(); "
            "print('tcl', t.eval('info patchlevel'), t.eval('info library')); "
            "r = tkinter.Tk(); r.withdraw(); print('tk', r.eval('info patchlevel')); r.destroy(); print('TK-OK')")


def _run_check(pydir: Path, with_env: bool) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("TCL_LIBRARY", "TK_LIBRARY", "PYTHONPATH", "PYTHONHOME")}
    if with_env:
        tcl, tk = tcl_dirs(pydir / "tcl")
        env.update({k: str(v) for k, v in (("TCL_LIBRARY", tcl), ("TK_LIBRARY", tk)) if v})
    r = subprocess.run([str(pydir / "python.exe"), "-c", TK_CHECK], capture_output=True, text=True, timeout=120,
                       cwd=str(BUILD), env=env)
    return r.returncode, (r.stdout + r.stderr).strip()


def check_tkinter(pydir: Path) -> str:
    """Runs the staged python.exe (Nicola, 2026-12-01: copied files are not proof): tkinter imports through its
    ._pth, Tcl finds its library, Tk() makes and destroys a window. First with TCL_LIBRARY / TK_LIBRARY cleared
    (_tkinter looks in sys.prefix\\tcl by itself on Windows), then, if Tcl cannot start, with them set as `ls6t ui`
    sets them. Returns 'ok', 'ok with TCL_LIBRARY ...', or 'tcl-only ...' (no window: a build host without a
    desktop); raises when tkinter or Tcl cannot work. Only on a Windows build host."""
    if os.name != "nt":
        return "not run (the build host is not Windows: run `ls6t ui --check` on the instrument PC)"
    for with_env in (False, True):
        code, out = _run_check(pydir, with_env)
        log(f"tkinter check ({'TCL_LIBRARY set' if with_env else 'no TCL_LIBRARY'}): " + out.replace("\n", " | "))
        if code == 0 and "TK-OK" in out:
            return "ok" if not with_env else "ok with TCL_LIBRARY / TK_LIBRARY (as `ls6t ui` sets them)"
        if "\ntcl " in "\n" + out and "TclError" in out:
            return "tcl-only (Tk could not make a window here): " + out.splitlines()[-1]
        if "ModuleNotFoundError" in out or "ImportError" in out:
            break                               # not a library path matter
    raise RuntimeError(f"the staged Python cannot use tkinter: {out.splitlines()[-1] if out else code}")


def add_tkinter(pydir: Path, ver: str, msi: str | None = None) -> bool:
    """Tcl/Tk for `ls6t ui` (Nicola, 2026-12-01: the embeddable Python has no tkinter), then checked by running the
    staged Python. Copying or the check failing stops the build: --no-tkinter builds without it."""
    m = Path(msi).resolve() if msi else get_tcltk_msi(ver)
    ex = BUILD / "tcltk"
    extract_msi(m, ex)
    log("Tcl/Tk package: " + tree_listing(ex))
    log("tkinter added: " + ", ".join(place_tkinter(ex, pydir)))
    res = check_tkinter(pydir)
    if res != "ok":
        log(f"WARNING: tkinter check: {res}")
    return True


def build_wheel() -> Path:
    out = BUILD / "wheel"
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(ROOT / "build" / "lib", ignore_errors=True)    # setuptools' copy of an earlier build: a module
                                                                 # removed since would ride along
    run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", out, ROOT])
    whl = sorted(out.glob("labspec_translator-*.whl"))
    if not whl:
        raise SystemExit("the wheel was not built")
    return whl[-1]


def labt_wheel(wheels: str | None) -> Path:
    """labt (not on PyPI): the pinned version's wheel, from a --wheels folder or built from its tag on GitHub
    (installer/labt.py; 2026.12.09.3, the move onto labt, as dsxt)."""
    sys.path.insert(0, str(HERE))
    import labt
    if wheels:
        return Path(wheels)
    out = BUILD / "labt"
    shutil.rmtree(out, ignore_errors=True)
    run([sys.executable, HERE / "labt.py", "wheel", out])
    if not list(out.glob(f"lab_translator-{labt.version()}-*.whl")):
        raise SystemExit(f"labt {labt.version()} was not built from {labt.requirement()}")
    return out


def install_packages(whl: Path, site: Path, tag: str, wheels: str | None):
    pyver = f"{tag[0]}.{tag[1:]}"
    cmd = [sys.executable, "-m", "pip", "install", "--target", site, "--platform", "win_amd64",
           "--python-version", pyver, "--implementation", "cp", "--abi", f"cp{tag}", "--only-binary=:all:",
           "--upgrade", "--no-warn-script-location", "--disable-pip-version-check"]
    if wheels:
        cmd += ["--no-index", "--find-links", wheels]          # labt's wheel must be in that folder too
    else:
        cmd += ["--find-links", labt_wheel(None)]
    run(cmd + [f"{whl}[{EXTRAS}]"] + WINDOWS_ONLY)
    shutil.rmtree(site / "bin", ignore_errors=True)            # scripts made for the build computer
    for pkg in ("numpy", "scipy", "matplotlib"):                # their test suites: about 30 MB, never imported
        for t in sorted((site / pkg).rglob("tests"), key=lambda p: -len(p.parts)):
            if t.is_dir():
                shutil.rmtree(t, ignore_errors=True)
    for junk in site.rglob("__pycache__"):
        shutil.rmtree(junk, ignore_errors=True)


REPO = "https://github.com/feranick/labspec_translator"


def doc_links_to_repo(body: str, ver: str | None = None) -> str:
    """A link to a repository file the installer does not ship (e.g. CHANGELOG.md) goes to that file at this
    version's tag on GitHub, not to a file missing from the install."""
    ver = ver or version()
    return re.sub(r'href="([A-Za-z0-9_./-]+\.md)(#[^"]*)?"',
                  lambda m: m.group(0) if "://" in m.group(1) or m.group(1).startswith("/") else
                  f'href="{REPO}/blob/{ver}/{m.group(1)}{m.group(2) or ""}"', body)


def render_docs(dest: Path):
    """The guides as Markdown and HTML (the HTML opens with a double click on any Windows PC)."""
    tools = BUILD / "tools"
    try:
        sys.path.insert(0, str(tools))
        import markdown  # noqa: F401
    except ImportError:
        run([sys.executable, "-m", "pip", "install", "--target", tools, "--disable-pip-version-check", "-q",
             "markdown>=3.4"])
        import importlib
        importlib.invalidate_caches()
    import markdown
    dest.mkdir(parents=True, exist_ok=True)
    for name in DOCS:
        src = ROOT / name
        shutil.copy2(src, dest / name)
        body = markdown.markdown(src.read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "toc"])
        body = re.sub(r'href="(' + "|".join(re.escape(d[:-3]) for d in DOCS) + r')\.md(#[^"]*)?"',
                      lambda m: f'href="{m.group(1)}.html{m.group(2) or ""}"', body)
        body = doc_links_to_repo(body)
        title = name[:-3]
        (dest / f"{title}.html").write_text(
            f"<!doctype html><html><head><meta charset='utf-8'><title>ls6t {title}</title><style>{CSS}</style>"
            f"</head><body>{body}</body></html>\n", encoding="utf-8")


def find_makensis(given: str | None) -> str | None:
    if given:
        return given
    found = shutil.which("makensis")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base and (Path(base) / "NSIS" / "makensis.exe").exists():
            return str(Path(base) / "NSIS" / "makensis.exe")
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", default=DEFAULT_PYTHON, help=f"embeddable Python version (default {DEFAULT_PYTHON})")
    ap.add_argument("--python-zip", help="a python-X.Y.Z-embed-amd64.zip already downloaded")
    ap.add_argument("--wheels", help="a folder of Windows wheels to install from (offline build; labt's wheel too: installer/labt.py wheel DIR)")
    ap.add_argument("--tcltk-msi", help="python.org's tcltk.msi for the same Python version, already downloaded")
    ap.add_argument("--no-tkinter", action="store_true", help="leave Tcl/Tk out (no `ls6t ui`)")
    ap.add_argument("--makensis", help="the makensis program (default: found on PATH or in Program Files)")
    ap.add_argument("--no-nsis", action="store_true", help="stage the files only")
    ap.add_argument("--out", default=str(ROOT / "dist"), help="where the setup goes (default dist/)")
    ap.add_argument("--sign", help='a command to sign the result, with {file} for its path')
    a = ap.parse_args(argv)
    ver = version()
    stage = BUILD / "stage"
    log(f"labspec-translator {ver}: staging in {stage}")
    shutil.rmtree(stage, ignore_errors=True)
    tag = stage_python(get_python_zip(a.python, a.python_zip), stage / "python")
    log(f"embeddable Python 3.{tag[1:]}")
    if not a.no_tkinter:
        try:
            add_tkinter(stage / "python", a.python, a.tcltk_msi)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"tkinter for `ls6t ui`: {exc} (--no-tkinter builds without it)")
    install_packages(build_wheel(), stage / "python" / "Lib" / "site-packages", tag, a.wheels)
    shutil.copytree(HERE / "bin", stage / "bin")
    render_docs(stage / "docs")
    shutil.copytree(ROOT / "examples", stage / "examples")
    (stage / "VERSION.txt").write_text(f"labspec-translator {ver}\n", encoding="utf-8")
    size = sum(f.stat().st_size for f in stage.rglob("*") if f.is_file())
    log(f"staged {size / 1e6:.0f} MB")
    if a.no_nsis:
        return 0
    mk = find_makensis(a.makensis)
    if not mk:
        raise SystemExit("makensis not found: install NSIS 3 (Windows: winget install NSIS.NSIS; macOS: brew install "
                         "makensis; Linux: apt install nsis), or give --makensis, or use --no-nsis")
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    exe = out / f"ls6t-setup-{ver}.exe"
    run([mk, "-V2", f"-DVERSION={ver}", f"-DSTAGE={stage}", f"-DOUTFILE={exe}", HERE / "ls6t.nsi"])
    if a.sign:
        run(shlex.split(a.sign.replace("{file}", str(exe)), posix=os.name != "nt"))
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    (exe.with_suffix(".exe.sha256")).write_text(f"{digest}  {exe.name}\n", encoding="utf-8")
    log(f"{exe} ({exe.stat().st_size / 1e6:.1f} MB), sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
