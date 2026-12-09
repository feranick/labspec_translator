"""labt.py: the lab_translator (labt) version dsxt pins, fetched from its tag on GitHub.

labt is not on PyPI: dsxt's pyproject.toml pins one version (`lab_translator==Y.M.D.N`) and this script gets it
from that tag of github.com/feranick/lab_translator (pure Python: one wheel for every system).

  python installer/labt.py tag                 the tag of the pinned version (2026.12.09.10)
  python installer/labt.py install             pip install it into this Python (CI, a developer's checkout)
  python installer/labt.py wheel DIR           its wheel into DIR (the Windows installer's build)
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/feranick/lab_translator"


def version() -> str:
    m = re.search(r'"lab_translator==([0-9.]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    if not m:
        raise SystemExit("pyproject.toml pins no lab_translator==VERSION")
    return m.group(1)


def tag(v: str | None = None) -> str:
    """2026.12.9.10 (the version as pip writes it) -> 2026.12.09.10 (the tag)."""
    y, mo, d, n = (v or version()).split(".")
    return f"{y}.{int(mo):02d}.{int(d):02d}.{n}"


def requirement() -> str:
    return f"lab_translator @ git+{REPO}@{tag()}"


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    what = a[0] if a else "tag"
    if what == "tag":
        print(tag())
        return 0
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check"]
    if what == "install":
        return subprocess.call(pip + ["install", requirement()])
    if what == "wheel" and len(a) == 2:
        return subprocess.call(pip + ["wheel", "--no-deps", "-w", a[1], requirement()])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
