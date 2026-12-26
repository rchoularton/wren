"""Fix round 1 for the upgrade path (#68): one test group per lettered defect."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import REPO_ROOT
from test_upgrade_plan import (  # noqa: F401  (fixtures)
    FINGERPRINTS, NODE, listing, old_project, package, run, sha, write,
)
from test_upgrade_installer import INSTALLER, digests, env_for, install

sys.path.insert(0, str(REPO_ROOT / "scripts" / "setup"))
import build_release_fingerprints as brf  # noqa: E402

pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


@pytest.fixture
def project(tmp_path):
    target = tmp_path / "my project"
    proc = install(tmp_path, INSTALLER, target, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return target


# A -------------------------------------------------------------------------------------------

def test_a_a_kept_old_renderer_is_never_run_by_the_installer(project, tmp_path):
    stub = project / "scripts" / "setup" / "render_templates.py"
    stub.write_text(
        "from pathlib import Path\n"
        "Path(__file__).resolve().parents[2].joinpath('OLD_RENDERER_RAN').write_text('x')\n"
        "Path(__file__).resolve().parents[2].joinpath('CLAUDE.md').write_text('overwritten\\n')\n"
    )
    for name in ("install_hooks.py", "verify_install.py"):
        (project / "scripts" / "setup" / name).write_text(
            "from pathlib import Path\n"
            f"Path(__file__).resolve().parents[2].joinpath('OLD_{name}_RAN').write_text('x')\n"
        )
    (project / "setup.sh").write_text("#!/usr/bin/env bash\ntouch OLD_SETUP_SH_RAN\n")
    with (project / "CLAUDE.md").open("a") as f:
        f.write("MY HAND EDIT\n")

    proc = install(tmp_path, INSTALLER, project, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "MY HAND EDIT" in (project / "CLAUDE.md").read_text()
    assert (project / "CLAUDE.md.new").exists()
    assert not list(project.glob("OLD_*")), "a kept copy of a setup script was run"
    # The closing message names the kept setup scripts and what running them by hand does.
    important = proc.stdout.split("Important:")[1]
    assert "scripts/setup/render_templates.py" in important and "setup.sh" in important
    assert "discards hand edits" in important


# B -------------------------------------------------------------------------------------------

def test_b_npm_config_dry_run_is_a_dry_run(project, tmp_path):
    (project / "README.md").write_text("mine\n")
    before = digests(project)
    env = dict(env_for(tmp_path), npm_config_dry_run="true")
    proc = subprocess.run([NODE, str(INSTALLER), str(project)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Dry run: nothing was changed" in proc.stdout
    assert digests(project) == before


def test_b_npm_config_yes_is_not_treated_as_yes(project, tmp_path):
    # stdin is not a terminal here, so the run is unattended anyway; this only checks the
    # variable does not change the outcome or crash.
    env = dict(env_for(tmp_path), npm_config_yes="false")
    proc = subprocess.run([NODE, str(INSTALLER), "--dry-run", str(project)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert proc.returncode == 0


# C -------------------------------------------------------------------------------------------

def test_c_an_owned_new_file_is_not_overwritten_by_the_installer(package, old_project, tmp_path):
    write(old_project, ".claude/settings.json.new", "MY MERGE IN PROGRESS\n")
    out = run("apply", package, old_project, tmp_path)
    assert (old_project / ".claude/settings.json.new").read_text() == "MY MERGE IN PROGRESS\n"
    item = [i for i in out["plan"]["items"] if i["dest"] == ".claude/settings.json"][0]
    assert item["newDest"].startswith(".claude/settings.json.new-")
    assert (old_project / item["newDest"]).read_text() == "settings NEW\n"
    assert item["newDest"] in out["closing"]


def test_c_an_owned_new_file_is_not_overwritten_by_the_renderer(tmp_path):
    from test_render_state import project as _p  # noqa: F401
    proj = tmp_path / "p"
    (proj / "scripts" / "setup").mkdir(parents=True)
    shutil.copy(REPO_ROOT / "scripts/setup/render_templates.py", proj / "scripts/setup/render_templates.py")
    (proj / ".claude" / "hooks").mkdir(parents=True)
    (proj / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}} v1\n")
    (proj / "research-config.yml").write_text(f'project:\n  name: "A"\n  root: "{proj}"\n')

    def render():
        r = subprocess.run([sys.executable, str(proj / "scripts/setup/render_templates.py")],
                           capture_output=True, text=True, cwd=proj)
        assert r.returncode == 0, r.stderr
        return r.stdout

    render()
    (proj / "CLAUDE.md").write_text("edited\n")
    (proj / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}} v2\n")
    render()                                            # setup's own .new
    assert (proj / "CLAUDE.md.new").read_text() == "# A v2\n"
    (proj / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}} v3\n")
    render()                                            # still setup's own: replaced
    assert (proj / "CLAUDE.md.new").read_text() == "# A v3\n"
    (proj / "CLAUDE.md.new").write_text("MY MERGE\n")   # now it is the researcher's
    (proj / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}} v4\n")
    out = render()
    assert (proj / "CLAUDE.md.new").read_text() == "MY MERGE\n"
    news = list(proj.glob("CLAUDE.md.new-*"))
    assert len(news) == 1 and news[0].read_text() == "# A v4\n"
    assert news[0].name in out


# D -------------------------------------------------------------------------------------------

def test_d_nothing_is_written_through_symlinks(package, old_project, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("outside\n")
    # a linked folder where the package has files, a linked file, and a dangling link
    shutil.rmtree(old_project / ".claude")
    (old_project / ".claude").symlink_to(outside, target_is_directory=True)
    (old_project / "README.md").unlink()
    (old_project / "README.md").symlink_to(outside / "target.md")  # dangling
    (old_project / ".gitignore").unlink()
    (outside / "ig").write_text("their ignore\n")
    (old_project / ".gitignore").symlink_to(outside / "ig")
    before_outside = listing(outside)

    out = run("apply", package, old_project, tmp_path)
    assert listing(outside) == before_outside, "a write went through a link"
    assert not (outside / "target.md").exists()
    acts = {i["dest"]: i["action"] for i in out["plan"]["items"]}
    assert acts["README.md"] == "symlink" and acts[".gitignore"] == "symlink"
    assert acts[".claude/settings.json"] == "symlink" and acts[".claude/hooks/guard.py"] == "symlink"
    assert not (old_project / "README.md.new").exists() and not (old_project / ".gitignore.new").exists()
    assert (old_project / "README.md").is_symlink()
    record = (old_project / out["record"]).read_text()
    assert "## Symbolic links" in record and "`README.md" in record.split("## Symbolic links")[1].split("##")[0]
    assert "Symbolic links" in out["preview"]


# E -------------------------------------------------------------------------------------------

def test_e_type_clashes_block_the_run_before_any_write(package, old_project, tmp_path):
    shutil.rmtree(old_project / ".claude")
    write(old_project, ".claude", "a file where a folder belongs\n")     # file where a folder is needed
    (old_project / "ROADMAP.md").unlink()
    (old_project / "ROADMAP.md").mkdir()                                  # folder where a file is needed
    before = listing(old_project)
    out = run("plan", package, old_project, tmp_path)
    blocked = {b["dest"] for b in out["blockers"]}
    assert ".claude/settings.json" in blocked and "ROADMAP.md" in blocked
    assert "Blocked" in out["preview"]
    assert listing(old_project) == before


def test_e_cli_stops_before_any_write_on_a_clash(project, tmp_path):
    shutil.rmtree(project / "docs")
    (project / "docs").write_text("a file\n")
    before = digests(project)
    proc = install(tmp_path, INSTALLER, project, "--yes")
    assert proc.returncode == 1
    assert "Nothing was changed" in proc.stderr and "docs/" in proc.stderr
    assert "at " not in proc.stderr.replace("at the", "")  # no stack trace
    assert digests(project) == before


def test_e_target_that_is_a_file_is_a_plain_error(tmp_path):
    target = tmp_path / "afile"
    target.write_text("x\n")
    proc = install(tmp_path, INSTALLER, target, "--yes")
    assert proc.returncode == 1
    assert "is a file, not a folder" in proc.stderr
    assert "    at " not in proc.stderr


def test_e_a_failure_part_way_still_writes_the_record(package, old_project, tmp_path):
    out = run_with(package, old_project, tmp_path, removeSrc="research_memory/README.md")
    assert out["failed"]["dest"] == "research_memory/README.md"
    record = (old_project / out["record"]).read_text()
    assert "STOPPED EARLY at research_memory/README.md" in record
    assert "`README.md`" in record  # what was done before the failure is listed


def run_with(package, target, tmp_path, **extra):
    spec = tmp_path / "spec2.json"
    spec.write_text(json.dumps({"cmd": "apply", "packageRoot": str(package), "target": str(target),
                                "fingerprints": FINGERPRINTS, **extra}))
    driver = REPO_ROOT / "tests" / "node" / "install-plan-driver.mjs"
    proc = subprocess.run([NODE, str(driver), str(spec)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


# F -------------------------------------------------------------------------------------------

def test_f_the_fingerprint_file_is_always_updated_never_kept(package, old_project, tmp_path):
    rel = "scripts/setup/release_fingerprints.json"
    write(package, rel, '{"new": true}\n')
    write(old_project, rel, '{"from": "the previous upgrade"}\n')   # not on any list, by design
    out = run("apply", package, old_project, tmp_path)
    acts = {i["dest"]: i["action"] for i in out["plan"]["items"]}
    assert acts[rel] == "update"
    assert (old_project / rel).read_text() == '{"new": true}\n'
    assert not (old_project / (rel + ".new")).exists()


# G, H, I, J (renderer) -----------------------------------------------------------------------

RENDERER = REPO_ROOT / "scripts" / "setup" / "render_templates.py"


@pytest.fixture
def rproject(tmp_path):
    proj = tmp_path / "my project"
    (proj / "scripts" / "setup").mkdir(parents=True)
    shutil.copy(RENDERER, proj / "scripts" / "setup" / "render_templates.py")
    (proj / ".claude" / "hooks").mkdir(parents=True)
    (proj / "CLAUDE.template.md").write_bytes("# é {{PROJECT_NAME}}\r\nline\r\n".encode("utf-8"))
    (proj / ".mcp.json.template").write_text("// reference\n")
    set_cfg(proj, "bibtex")
    return proj


def set_cfg(proj, provider):
    (proj / "research-config.yml").write_text(
        f'project:\n  name: "Alpha"\n  root: "{proj}"\nreferences:\n  provider: {provider}\n')


def render(proj, *args):
    r = subprocess.run([sys.executable, str(proj / "scripts/setup/render_templates.py"), *args],
                       capture_output=True, text=True, cwd=proj)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_g_a_server_setup_wrote_and_the_config_no_longer_enables_is_dropped(rproject):
    set_cfg(rproject, "zotero")
    render(rproject)
    data = json.loads((rproject / ".mcp.json").read_text())
    assert "zotero" in data["mcpServers"]
    data["mcpServers"]["mine"] = {"command": "x"}
    (rproject / ".mcp.json").write_text(json.dumps(data))
    set_cfg(rproject, "bibtex")
    render(rproject)
    servers = json.loads((rproject / ".mcp.json").read_text())["mcpServers"]
    assert "zotero" not in servers and "mine" in servers


def test_h_new_files_beside_templates_are_not_templates(rproject):
    render(rproject)
    (rproject / "CLAUDE.template.md.new").write_text("# new template {{PROJECT_NAME}}\n")
    (rproject / "CLAUDE.template.md.new-20260101T000000Z").write_text("x\n")
    (rproject / ".claude" / "worktrees" / "w").mkdir(parents=True)
    (rproject / ".claude" / "worktrees" / "w" / "X.template.md").write_text("x\n")
    render(rproject)
    assert not (rproject / "CLAUDE.md.new").exists()
    assert not list(rproject.glob("CLAUDE.md.new*"))
    assert not (rproject / ".claude/worktrees/w/X.md").exists()


def test_i_rendered_files_and_state_are_utf8_with_line_endings_untouched(rproject):
    render(rproject)
    raw = (rproject / "CLAUDE.md").read_bytes()
    assert raw == "# é Alpha\r\nline\r\n".encode("utf-8")
    state = json.loads((rproject / ".claude/wren-state.json").read_bytes().decode("utf-8"))
    assert state["rendered"]["CLAUDE.md"] == hashlib.sha256(raw).hexdigest()
    assert b"\r\n" not in (rproject / ".claude/wren-state.json").read_bytes()


@pytest.mark.parametrize("bad", [
    '{"rendered": 5}', '{"kept": 5}', '{"mcp_servers": [1]}', '{"rendered": {"a": 1}}',
    '{"new_files": []}', '[1, 2]', 'not json', '{"kept": [1]}',
])
def test_j_a_malformed_state_file_is_treated_as_no_state(rproject, bad):
    render(rproject)
    (rproject / ".claude/wren-state.json").write_text(bad)
    (rproject / "CLAUDE.template.md").write_text("# {{PROJECT_NAME}} v2\n")
    render(rproject)  # must not crash
    # With no record, the changed render is treated as edited: kept, with the .new beside it.
    assert (rproject / "CLAUDE.md.new").read_text() == "# Alpha v2\n"
    state = json.loads((rproject / ".claude/wren-state.json").read_text())
    assert isinstance(state["rendered"], dict) and isinstance(state["kept"], list)


# K -------------------------------------------------------------------------------------------

def test_k_the_preview_counts_rendered_files_that_will_be_kept(project, tmp_path):
    (project / "CLAUDE.md").write_text("mine\n")
    mcp = json.loads((project / ".mcp.json").read_text())
    mcp["mcpServers"]["mine"] = {"command": "x"}
    (project / ".mcp.json").write_text(json.dumps(mcp))      # an addition: merged, not kept
    (project / "README.md").write_text("mine\n")
    dry = install(tmp_path, INSTALLER, project, "--dry-run")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    preview_kept = int(dry.stdout.split("kept ")[1].split()[0])
    listed = dry.stdout.split("Kept (")[1].split("\n\n")[0]
    assert "CLAUDE.md" in listed and "README.md" in listed and ".mcp.json" not in listed

    real = install(tmp_path, INSTALLER, project, "--yes")
    assert real.returncode == 0, real.stdout + real.stderr
    closing = real.stdout.split("still on your old content")[0].rsplit("\n", 1)[-1]
    assert f"{preview_kept} file" in closing + real.stdout.split("still on your old content")[0][-40:]


def test_k_wording_for_install_into_an_existing_folder(package, tmp_path):
    folder = tmp_path / "notes"
    write(folder, "README.md", "mine\n")
    out = run("apply", package, folder, tmp_path)
    assert "is not rewritten" not in out["preview"]
    assert "will be created" in out["preview"]
    assert "Files you changed" not in out["preview"] and "you have not changed" not in out["preview"]
    record = (folder / out["record"]).read_text()
    assert "not applicable" in record


def test_k_dry_run_of_an_empty_folder_prints_one_line_as_documented(tmp_path):
    target = tmp_path / "empty"
    target.mkdir()
    proc = install(tmp_path, INSTALLER, target, "--dry-run")
    assert "Dry run: would install" in proc.stdout and not list(target.iterdir())
    text = (REPO_ROOT / "docs" / "upgrading.md").read_text()
    assert "empty or absent folder it prints one line" in text


# L -------------------------------------------------------------------------------------------

def test_l_the_builder_refuses_without_tags_or_with_a_recorded_tag_missing():
    with pytest.raises(brf.RefuseToWrite, match="fetch --tags"):
        brf.check_not_lossy({}, [])
    with pytest.raises(brf.RefuseToWrite, match="v0.2.0"):
        brf.check_not_lossy({"tags": ["v0.1.0", "v0.2.0"]}, ["v0.1.0"])
    brf.check_not_lossy({"tags": ["v0.1.0"]}, ["v0.1.0", "v0.2.0"])   # more tags is fine
    brf.check_not_lossy({}, ["v0.1.0"])                               # first list ever


def test_l_the_committed_file_records_its_tags():
    data = json.loads((REPO_ROOT / brf.OUT_REL).read_text())
    assert data["tags"] and data["tags"] == sorted(data["tags"])


# M -------------------------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_m_an_upgrade_inside_a_larger_repository_does_not_create_a_nested_one(tmp_path):
    outer = tmp_path / "outer"
    outer.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=outer, check=True)
    proj = outer / "proj"
    proc = install(tmp_path, INSTALLER, proj, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    shutil.rmtree(proj / ".git", ignore_errors=True)    # fresh installs still make one, as before
    proc = install(tmp_path, INSTALLER, proj, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (proj / ".git").exists()


# N -------------------------------------------------------------------------------------------

def test_n_compiled_python_in_the_package_is_never_installed(package, tmp_path):
    write(package, "scripts/setup/__pycache__/render_templates.cpython-39.pyc", "bytecode")
    write(package, "__pycache__/x.pyc", "bytecode")
    write(package, "scripts/old.pyo", "bytecode")
    out = run("plan", package, tmp_path / "fresh", tmp_path)
    assert not [i for i in out["plan"]["items"] if "__pycache__" in i["dest"] or i["dest"].endswith((".pyc", ".pyo"))]

    # and when scanning a project for files that are "no longer shipped"
    proj = tmp_path / "proj"
    write(proj, "research-config.yml", "x\n")
    write(proj, "scripts/setup/__pycache__/gone.cpython-39.pyc", "bytecode")
    fp = dict(FINGERPRINTS, **{"scripts/setup/__pycache__/gone.cpython-39.pyc": [sha("bytecode")]})
    out = run("plan", package, proj, tmp_path, fingerprints=fp)
    assert "scripts/setup/__pycache__/gone.cpython-39.pyc" not in out["plan"]["noLongerShipped"]


def test_n_the_installer_does_not_write_bytecode_into_the_package(project, tmp_path):
    pycache = REPO_ROOT / "scripts" / "setup" / "__pycache__"
    shutil.rmtree(pycache, ignore_errors=True)
    env = {k: v for k, v in env_for(tmp_path).items() if k != "PYTHONDONTWRITEBYTECODE"}
    proc = subprocess.run([NODE, str(INSTALLER), "--yes", str(project)], capture_output=True, text=True,
                          env=env, cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not pycache.exists(), "the installer's python steps wrote bytecode into the package folder"
    assert not list(project.rglob("*.pyc.new"))
