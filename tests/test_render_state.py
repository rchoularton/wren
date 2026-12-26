"""scripts/setup/render_templates.py: a rendered file you edited is kept, not overwritten."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("yaml")

from conftest import REPO_ROOT

RENDERER = REPO_ROOT / "scripts" / "setup" / "render_templates.py"

CONFIG = """\
project:
  name: "Alpha"
  root: "{root}"
references:
  provider: bibtex
"""


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "my project"
    (proj / "scripts" / "setup").mkdir(parents=True)
    shutil.copy(RENDERER, proj / "scripts" / "setup" / "render_templates.py")
    (proj / ".claude" / "hooks").mkdir(parents=True)
    (proj / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}}\nbody v1\n")
    (proj / ".mcp.json.template").write_text("// reference only\n")
    set_config(proj, "bibtex")
    return proj


def set_config(proj, provider):
    text = CONFIG.format(root=proj).replace("bibtex", provider)
    (proj / "research-config.yml").write_text(text)


def render(proj, *args):
    proc = subprocess.run(
        [sys.executable, str(proj / "scripts" / "setup" / "render_templates.py"), *args],
        capture_output=True, text=True, cwd=proj,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def state(proj):
    return json.loads((proj / ".claude" / "wren-state.json").read_text())


def mcp(proj):
    return json.loads((proj / ".mcp.json").read_text())


def listing(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_first_render_writes_files_and_records_digests(project):
    render(project)
    assert (project / "CLAUDE.md").read_text() == "# Alpha\nbody v1\n"
    assert set(state(project)["rendered"]) == {"CLAUDE.md", ".mcp.json"}
    assert not list(project.rglob("*.new"))


def test_unedited_file_is_refreshed_when_the_template_changes(project):
    render(project)
    (project / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}}\nbody v2\n")
    out = render(project)
    assert (project / "CLAUDE.md").read_text() == "# Alpha\nbody v2\n"
    assert not (project / "CLAUDE.md.new").exists()
    assert "kept" not in out


def test_hand_edited_file_is_kept_and_the_fresh_render_goes_beside_it(project):
    render(project)
    (project / "CLAUDE.md").write_text("# Alpha\nmy own line\n")
    (project / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}}\nbody v2\n")
    out = render(project)
    assert (project / "CLAUDE.md").read_text() == "# Alpha\nmy own line\n"
    assert (project / "CLAUDE.md.new").read_text() == "# Alpha\nbody v2\n"
    assert "CLAUDE.md differs from what setup last wrote" in out
    assert state(project)["kept"] == ["CLAUDE.md"]
    # A later run keeps it again; after the merge (file equals the render) it is current.
    render(project)
    assert (project / "CLAUDE.md").read_text() == "# Alpha\nmy own line\n"
    (project / "CLAUDE.md").write_text("# Alpha\nbody v2\n")
    render(project)
    assert state(project)["kept"] == []


def test_added_mcp_server_survives_a_rerender(project):
    render(project)
    data = mcp(project)
    data["mcpServers"]["mine"] = {"command": "my-server", "args": ["--x"]}
    data["note"] = "hand-added top-level key"
    (project / ".mcp.json").write_text(json.dumps(data))

    set_config(project, "zotero")  # the renderer now owns a zotero server
    out = render(project)
    merged = mcp(project)
    assert merged["mcpServers"]["mine"] == {"command": "my-server", "args": ["--x"]}
    assert "zotero" in merged["mcpServers"]
    assert merged["note"] == "hand-added top-level key"
    assert not (project / ".mcp.json.new").exists()
    assert "kept" not in out

    render(project)  # and again: still there
    assert "mine" in mcp(project)["mcpServers"]


def test_hand_changed_renderer_owned_server_is_kept_with_a_new_file(project):
    set_config(project, "zotero")
    render(project)
    data = mcp(project)
    data["mcpServers"]["zotero"]["command"] = "my-uvx"
    (project / ".mcp.json").write_text(json.dumps(data))
    out = render(project)
    assert mcp(project)["mcpServers"]["zotero"]["command"] == "my-uvx"
    assert json.loads((project / ".mcp.json.new").read_text())["mcpServers"]["zotero"]["command"] == "uvx"
    assert ".mcp.json" in out and "kept" in out
    assert ".mcp.json" in state(project)["kept"]


def test_a_config_change_alone_updates_a_renderer_owned_server(project):
    set_config(project, "zotero")
    render(project)
    (project / "research-config.yml").write_text(
        (project / "research-config.yml").read_text() + "  zotero:\n    user_id: \"42\"\n"
    )
    render(project)
    assert mcp(project)["mcpServers"]["zotero"]["env"]["ZOTERO_LIBRARY_ID"] == "42"
    assert not (project / ".mcp.json.new").exists()


def test_no_record_and_a_difference_is_treated_as_edited(project):
    (project / "CLAUDE.md").write_text("older content\n")
    render(project)
    assert (project / "CLAUDE.md").read_text() == "older content\n"
    assert (project / "CLAUDE.md.new").read_text() == "# Alpha\nbody v1\n"


def test_protected_paths_is_always_regenerated(project):
    render(project)
    target = project / ".claude" / "hooks" / "protected_paths.txt"
    target.write_text("hand edit\n")
    render(project)
    assert "hand edit" not in target.read_text()


def test_baseline_records_an_unedited_file_and_not_an_edited_one(project):
    # A project from before the state file: rendered files exist, no record.
    render(project)
    (project / ".claude" / "wren-state.json").unlink()
    (project / "CLAUDE_REFERENCE.template.md").write_text("ref {{PROJECT_NAME}}\n")
    (project / "CLAUDE_REFERENCE.md").write_text("ref Alpha\nEDITED\n")
    before = listing(project)

    render(project, "--baseline-only", "--root", str(project))

    after = listing(project)
    assert set(after) - set(before) == {".claude/wren-state.json"}   # writes nothing else
    assert {k: v for k, v in after.items() if k != ".claude/wren-state.json"} == before
    recorded = state(project)["rendered"]
    assert "CLAUDE.md" in recorded and ".mcp.json" in recorded
    assert "CLAUDE_REFERENCE.md" not in recorded

    # Then the normal run: unedited is refreshed, edited is kept.
    (project / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}}\nbody v2\n")
    render(project)
    assert (project / "CLAUDE.md").read_text() == "# Alpha\nbody v2\n"
    assert (project / "CLAUDE_REFERENCE.md").read_text() == "ref Alpha\nEDITED\n"
    assert (project / "CLAUDE_REFERENCE.md.new").read_text() == "ref Alpha\n"


def test_baseline_never_replaces_an_existing_record(project):
    render(project)
    s = state(project)
    s["rendered"]["CLAUDE.md"] = "0" * 64
    (project / ".claude" / "wren-state.json").write_text(json.dumps(s))
    render(project, "--baseline-only", "--root", str(project))
    assert state(project)["rendered"]["CLAUDE.md"] == "0" * 64
