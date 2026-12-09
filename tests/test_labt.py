"""ls6t on labt (lab_translator), the facility layer shared with phnt and dsxt (ADOPTING_LABT.md)."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _labt_script():
    spec = importlib.util.spec_from_file_location("labt_script", str(ROOT / "installer" / "labt.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_labt_is_pinned_and_carried_by_the_installer_and_ci():
    """Step 1: pyproject pins one labt version; installer/labt.py turns it into its tag; the Windows installer builds
    labt's wheel from that tag; CI installs it before ls6t; the setup check imports it; the status says its version."""
    import lab_translator
    from labspec_translator import api
    pin = re.search(r'"lab_translator==([0-9.]+)"', (ROOT / "pyproject.toml").read_text()).group(1)
    m = _labt_script()
    assert m.version() == pin and m.tag() == "{}.{:02d}.{:02d}.{}".format(*[int(x) for x in pin.split(".")])
    assert m.requirement().endswith("lab_translator@" + m.tag())
    assert lab_translator.__version__ == m.tag()                      # the development environment has the pin
    bi = (ROOT / "installer" / "build_installer.py").read_text()
    assert "def labt_wheel" in bi and '"--find-links", labt_wheel(None)' in bi
    assert "python installer/labt.py install" in (ROOT / ".github" / "workflows" / "installer.yml").read_text()
    assert '"lab_translator", "cryptography", "segno"' in (ROOT / "labspec_translator" / "winsetup.py").read_text()
    assert api.tool_status()["labt"] == lab_translator.__version__
