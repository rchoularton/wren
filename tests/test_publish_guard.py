"""scripts/setup/publish_guard.py and .npmignore: only the placeholder paper may ship."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from conftest import REPO_ROOT

GUARD = REPO_ROOT / "scripts" / "setup" / "publish_guard.py"


def _project(tmp_path):
    project = tmp_path / "my project"
    (project / "scripts" / "setup").mkdir(parents=True)
    shutil.copy(GUARD, project / "scripts" / "setup" / "publish_guard.py")
    shutil.copytree(REPO_ROOT / "papers", project / "papers")
    return project


def _run(project):
    return subprocess.run(
        [sys.executable, str(project / "scripts" / "setup" / "publish_guard.py")],
        capture_output=True, text=True,
    )


def test_repo_papers_folder_is_only_the_placeholder():
    done = subprocess.run([sys.executable, str(GUARD)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_placeholder_passes_and_os_clutter_is_ignored(tmp_path):
    project = _project(tmp_path)
    (project / "papers" / ".DS_Store").write_text("x")
    done = _run(project)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize(
    "rel",
    [
        "my-real-paper/NOTES.md",
        "example-paper/drafts/draft_v1.docx",
        "example-paper/extra.md",
        "stray.txt",
    ],
)
def test_anything_else_fails_and_is_named(tmp_path, rel):
    project = _project(tmp_path)
    target = project / "papers" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("real work\n")
    done = _run(project)
    assert done.returncode == 1
    assert f"papers/{rel}" in done.stdout


def test_no_papers_folder_passes(tmp_path):
    project = _project(tmp_path)
    shutil.rmtree(project / "papers")
    assert _run(project).returncode == 0


def test_publish_runs_the_guard():
    scripts = json.loads((REPO_ROOT / "package.json").read_text())["scripts"]
    assert "publish_guard.py" in scripts["prepublishOnly"]


@pytest.mark.skipif(shutil.which("npm") is None, reason="npm not on PATH")
def test_tarball_leaves_out_a_real_paper(tmp_path):
    """A real paper on disk stays out of the tarball even before the guard runs."""
    pkg = tmp_path / "pkg"
    shutil.copytree(
        REPO_ROOT, pkg,
        ignore=shutil.ignore_patterns(".git", "node_modules", "tests", ".pytest_cache", "worktrees", "__pycache__"),
    )
    (pkg / "papers" / "my-real-paper").mkdir()
    (pkg / "papers" / "my-real-paper" / "NOTES.md").write_text("real work\n")
    (pkg / "papers" / "example-paper" / "drafts" / "draft_v1.docx").write_text("real work\n")
    out = subprocess.run(
        ["npm", "pack", "--dry-run", "--json"], cwd=pkg, capture_output=True, text=True, check=True,
    ).stdout
    papers = sorted(f["path"] for f in json.loads(out)[0]["files"] if f["path"].startswith("papers/"))
    assert papers == sorted(
        "papers/" + rel for rel in (
            "README.md",
            "example-paper/METHODS_LOG.md", "example-paper/NOTES.md", "example-paper/PLAN.md",
            "example-paper/STATUS.md", "example-paper/config.json",
            "example-paper/drafts/.gitkeep", "example-paper/figures/.gitkeep",
            "example-paper/gold_standard/.gitkeep", "example-paper/outputs/.gitkeep",
            "example-paper/reviews/.gitkeep",
        )
    )
