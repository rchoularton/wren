"""bin/create-wren.mjs end to end: upgrading, previewing and installing into existing folders.

Every run uses HOME inside tmp_path: setup seeds a memory folder under the home directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile

import pytest

from conftest import REPO_ROOT

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")

INSTALLER = REPO_ROOT / "bin" / "create-wren.mjs"


def env_for(tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return dict(os.environ, HOME=str(home))


def install(tmp_path, installer, target, *flags):
    # stdin is not a terminal under pytest, so the installer runs unattended.
    proc = subprocess.run(
        [NODE, str(installer), *flags, str(target)],
        capture_output=True, text=True, env=env_for(tmp_path), cwd=tmp_path,
    )
    return proc


def digests(root):
    out = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
    return out


@pytest.fixture
def project(tmp_path):
    target = tmp_path / "my project"
    proc = install(tmp_path, INSTALLER, target, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return target


def test_fresh_install_into_an_empty_folder_is_as_before(project):
    assert (project / ".git").is_dir()
    assert (project / ".gitignore").exists() and not (project / "gitignore").exists()
    assert (project / "research-config.yml").exists()
    assert (project / "CLAUDE.md").exists()
    assert not (project / "tests").exists()
    assert not list((project / "outputs" / "_logs").glob("wren-upgrade-*"))  # no record on a fresh install
    assert not list(project.rglob("*.new"))


def test_dry_run_changes_nothing_in_an_existing_project(project, tmp_path):
    (project / "README.md").write_text("my readme\n")
    shutil.rmtree(project / ".git")
    before = digests(project)
    proc = install(tmp_path, INSTALLER, project, "--dry-run")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Dry run: nothing was changed" in proc.stdout
    assert "kept" in proc.stdout and "README.md" in proc.stdout
    assert digests(project) == before
    assert not (project / ".git").exists()


def test_dry_run_does_not_create_a_missing_folder(tmp_path):
    target = tmp_path / "does not exist yet"
    proc = install(tmp_path, INSTALLER, target, "--dry-run")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not target.exists()


def test_unattended_upgrade_proceeds_and_keeps_edits(project, tmp_path):
    cfg = (project / "research-config.yml").read_text()
    (project / "README.md").write_text("my readme\n")
    (project / "CLAUDE.md").write_text("# mine\n")
    mcp = json.loads((project / ".mcp.json").read_text())
    mcp["mcpServers"]["mine"] = {"command": "x"}
    (project / ".mcp.json").write_text(json.dumps(mcp))
    (project / "papers" / "my-paper").mkdir()
    (project / "papers" / "my-paper" / "NOTES.md").write_text("notes\n")
    shutil.rmtree(project / "papers" / "example-paper")
    (project / "research_memory" / "MEMORY.md").write_text("MY FINDINGS\n")
    (project / "research_memory" / "semantic" / "gaps" / "GAPS.md").unlink()
    (project / "outputs" / "MANIFEST.md").write_text("MY MANIFEST\n")
    (project / "my_script.py").write_text("mine\n")
    before = set(digests(project))

    proc = install(tmp_path, INSTALLER, project, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "existing Wren project" in proc.stdout
    assert "first-run" not in proc.stdout.split("Copying Wren")[1]  # no questions asked

    assert (project / "research-config.yml").read_text() == cfg
    assert (project / "README.md").read_text() == "my readme\n"
    assert (project / "README.md.new").read_text() == (REPO_ROOT / "README.md").read_text()
    assert (project / "CLAUDE.md").read_text() == "# mine\n"
    assert (project / "CLAUDE.md.new").exists()
    assert "mine" in json.loads((project / ".mcp.json").read_text())["mcpServers"]
    assert not (project / "papers" / "example-paper").exists()
    assert (project / "papers" / "my-paper" / "NOTES.md").read_text() == "notes\n"
    assert (project / "research_memory" / "MEMORY.md").read_text() == "MY FINDINGS\n"
    assert (project / "research_memory" / "semantic" / "gaps" / "GAPS.md").exists()
    assert (project / "outputs" / "MANIFEST.md").read_text() == "MY MANIFEST\n"
    assert before <= set(digests(project)), "a file was deleted"

    records = list((project / "outputs" / "_logs").glob("wren-upgrade-*.md"))
    assert len(records) == 1
    text = records[0].read_text()
    assert "`README.md`" in text and "`CLAUDE.md`" in text and "`research_memory/semantic/gaps/GAPS.md`" in text
    assert "README.md" in proc.stdout and "still on your old content" in proc.stdout
    assert "outputs/_logs/wren-upgrade-" in proc.stdout


def test_rerunning_the_installer_on_an_upgraded_project_changes_nothing_more(project, tmp_path):
    proc = install(tmp_path, INSTALLER, project, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    first = {k: v for k, v in digests(project).items() if "wren-upgrade-" not in k}
    proc = install(tmp_path, INSTALLER, project, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    second = {k: v for k, v in digests(project).items() if "wren-upgrade-" not in k}
    assert first == second
    assert not list(project.rglob("*.new"))


def test_install_into_a_non_empty_folder_without_a_config_keeps_clashes(tmp_path):
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "README.md").write_text("my notes\n")
    (folder / "thesis.tex").write_text("x\n")
    proc = install(tmp_path, INSTALLER, folder, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (folder / "README.md").read_text() == "my notes\n"
    assert (folder / "README.md.new").exists()
    assert (folder / "thesis.tex").read_text() == "x\n"
    assert (folder / "research-config.yml").exists()  # first-run questions ran (with defaults)
    assert (folder / "papers" / "example-paper" / "STATUS.md").exists()
    assert list((folder / "outputs" / "_logs").glob("wren-upgrade-*.md"))


def _git(*args, **kw):
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, **kw)


def _has_tag(tag):
    return shutil.which("git") and _git("rev-parse", "-q", "--verify", f"refs/tags/{tag}").returncode == 0


@pytest.mark.skipif(not _has_tag("v0.9.0"), reason="git tag v0.9.0 not available")
def test_upgrade_of_a_project_scaffolded_by_v0_9_0(tmp_path):
    old_pkg = tmp_path / "old package"
    old_pkg.mkdir()
    archive = tmp_path / "v090.tar"
    subprocess.run(["git", "archive", "-o", str(archive), "v0.9.0"], cwd=REPO_ROOT, check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(old_pkg)
    proj = tmp_path / "old project"
    proc = install(tmp_path, old_pkg / "bin" / "create-wren.mjs", proj, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads((proj / "package.json").read_text())["version"] == "0.9.0"

    (proj / ".claude" / "settings.json").write_text("{}\n")         # edited Wren file
    (proj / "research_memory" / "MEMORY.md").write_text("MINE\n")  # starter with content
    old_readme = (proj / "README.md").read_text()                  # untouched Wren file
    old_claude_md = (proj / "CLAUDE.md").read_text()
    assert old_readme != (REPO_ROOT / "README.md").read_text()
    assert not (proj / ".claude" / "wren-state.json").exists()      # a project from before the state file
    before = set(digests(proj))

    proc = install(tmp_path, INSTALLER, proj, "--yes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (proj / "README.md").read_text() == (REPO_ROOT / "README.md").read_text()   # replaced
    assert not (proj / "README.md.new").exists()
    assert (proj / ".claude" / "settings.json").read_text() == "{}\n"                  # kept
    assert (proj / ".claude" / "settings.json.new").exists()
    assert "settings or hooks" in proc.stdout
    assert (proj / "research_memory" / "MEMORY.md").read_text() == "MINE\n"
    # Rendered file never edited: the baseline recognised it, so no .new.
    assert not (proj / "CLAUDE.md.new").exists()
    assert (proj / "CLAUDE.md").read_text() == old_claude_md or "0.9.0" not in old_claude_md
    assert "CLAUDE.md" in json.loads((proj / ".claude" / "wren-state.json").read_text())["rendered"]
    assert before <= set(digests(proj))

    verify = subprocess.run(
        [sys.executable, str(proj / "scripts" / "setup" / "verify_install.py")],
        capture_output=True, text=True, env=env_for(tmp_path), cwd=proj,
    )
    assert verify.returncode == 0, verify.stdout + verify.stderr
