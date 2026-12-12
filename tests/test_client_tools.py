"""ls6t's own labt-client (ADOPTING_LABT step 10, labt .26 and later): its tool list, client_tools/ls6t.json, is what
a session lists (ls6t's wrapper: the waits as a session caps them, the notes for a facility user), so a chat sees
before pairing what it gets after. The release builds labt-client-ls6t from it (.github/workflows/installer.yml,
job labt-client: labt's reusable workflow)."""
from pathlib import Path

import pytest

pytest.importorskip("mcp")                    # the session's tools are the MCP server's
from lab_translator import build_client       # noqa: E402

from labspec_translator.labt_instrument import INSTRUMENT     # noqa: E402

LIST = Path(__file__).resolve().parents[1] / "client_tools" / "ls6t.json"
TITLE = "Raman (HORIBA XploRA Plus)"


def test_the_clients_tool_list_is_up_to_date():
    assert not build_client.stale_tools(LIST, INSTRUMENT), (
        "client_tools/ls6t.json differs from the session's tools: python -m lab_translator.build_client tools "
        "--instrument labspec_translator.labt_instrument:INSTRUMENT --out client_tools/ls6t.json")


def test_no_tool_takes_a_name_labt_client_keeps():
    names = {t["name"] for t in build_client.read_tools(LIST)}
    assert not names & {"pair", "check_connection", "instrument_tools", "call"}, names


def test_the_client_builds_from_it(tmp_path):
    assert INSTRUMENT.repo == "https://github.com/feranick/labspec_translator"
    made = {p.name for p in build_client.build(tmp_path, "ls6t", LIST, TITLE, ["raman", "spectroscopy", "horiba"],
                                               INSTRUMENT.repo)}
    assert made == {"labt-client-ls6t.js", "labt-client-ls6t.mcpb", "install-labt-client-ls6t.sh"}


def test_the_release_workflow_builds_it_with_the_pinned_labt():
    """The labt-client job uses labt's reusable workflow at client-v1 (labt 2026.12.12.4), which builds the labt
    pyproject.toml pins through labt_install: moving the pin is pyproject.toml alone."""
    import re
    root = Path(__file__).resolve().parents[1]
    assert re.search(r'"lab_translator==([0-9.]+)"', (root / "pyproject.toml").read_text())
    wf = (root / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8")
    assert "uses: feranick/lab_translator/.github/workflows/client.yml@client-v1" in wf
    assert "client.yml@20" not in wf
    assert "labt_install: python installer/labt.py install" in wf
    assert "tool: ls6t" in wf and TITLE in wf
    # the Windows setup from labt's template (build_client init; labt's workflow takes it by its name)
    assert build_client.template_number(root / "installer" / "ls6t-client.nsi") > 0
