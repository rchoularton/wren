"""bin/install-plan.mjs: what the installer does to each file of a project it upgrades.

Uses a small synthetic package and a synthetic list of "released" digests, so the rules
are tested on their own. tests/test_upgrade_installer.py runs the real installer.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess

import pytest

from conftest import REPO_ROOT

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")

DRIVER = REPO_ROOT / "tests" / "node" / "install-plan-driver.mjs"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def listing(root):
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
        for p in sorted(root.rglob("*"))
    }


@pytest.fixture
def package(tmp_path):
    pkg = tmp_path / "pkg"
    files = {
        "README.md": "readme NEW\n",
        ".claude/settings.json": "settings NEW\n",
        ".claude/hooks/guard.py": "hook NEW\n",
        ".claude/hooks/same.py": "unchanged\n",
        "gitignore": "ignore NEW\n",
        "papers/README.md": "papers readme NEW\n",
        "papers/example-paper/STATUS.md": "example NEW\n",
        "research_memory/README.md": "memory readme NEW\n",
        "research_memory/MEMORY.md": "blank starter\n",
        "research_memory/open_questions.md": "blank starter\n",
        "outputs/MANIFEST.md": "blank manifest\n",
        "outputs/CANONICAL_PATHS.md": "blank paths\n",
        "ROADMAP.md": "blank roadmap\n",
        "tests/test_x.py": "never installed\n",
        "outputs/_logs/old.log": "never installed\n",
        "outputs/_logs/.gitkeep": "",
    }
    for rel, text in files.items():
        write(pkg, rel, text)
    return pkg


@pytest.fixture
def old_project(tmp_path):
    """A project from an earlier release, with some files the researcher changed."""
    proj = tmp_path / "my project"
    write(proj, "research-config.yml", "project:\n  name: mine\n")
    write(proj, "README.md", "readme OLD\n")                       # released content
    write(proj, ".claude/settings.json", "settings EDITED\n")      # not a released content
    write(proj, ".claude/hooks/guard.py", "hook OLD\n")            # released content
    write(proj, ".claude/hooks/same.py", "unchanged\n")            # identical to the new one
    write(proj, ".gitignore", "ignore OLD\n")                      # released, installed name
    write(proj, "papers/my-paper/NOTES.md", "my notes\n")          # example-paper deleted
    write(proj, "research_memory/README.md", "memory readme OLD\n")
    write(proj, "research_memory/MEMORY.md", "MY FINDINGS\n")
    # research_memory/open_questions.md deleted: should come back blank
    write(proj, "outputs/MANIFEST.md", "MY MANIFEST\n")
    write(proj, "outputs/CANONICAL_PATHS.md", "MY PATHS\n")
    write(proj, "ROADMAP.md", "MY ROADMAP\n")
    write(proj, "legacy.md", "a file an old release shipped\n")  # no longer shipped
    write(proj, "my_analysis.py", "mine\n")                        # researcher's own
    write(proj, ".claude/settings.json.new", "settings OLD\n")   # an older Wren version: safe to replace
    return proj


FINGERPRINTS = {
    "README.md": [sha("readme OLD\n"), sha("readme NEW\n")],
    ".claude/settings.json": [sha("settings OLD\n")],
    ".claude/hooks/guard.py": [sha("hook OLD\n")],
    ".gitignore": [sha("ignore OLD\n")],
    "research_memory/README.md": [sha("memory readme OLD\n")],
    "research_memory/MEMORY.md": [sha("blank starter\n")],
    "legacy.md": [sha("a file an old release shipped\n")],
}


def run(cmd, package, target, tmp_path, fingerprints=FINGERPRINTS):
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({
        "cmd": cmd, "packageRoot": str(package), "target": str(target), "fingerprints": fingerprints,
    }))
    proc = subprocess.run([NODE, str(DRIVER), str(spec)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def actions(out):
    return {i["dest"]: i["action"] for i in out["plan"]["items"]}


def test_upgrade_plan_follows_the_per_file_rules(package, old_project, tmp_path):
    out = run("plan", package, old_project, tmp_path)
    acts = actions(out)
    assert out["mode"] == "upgrade"
    assert acts["README.md"] == "update"
    assert acts[".claude/hooks/guard.py"] == "update"
    assert acts[".gitignore"] == "update"            # repo name `gitignore`, installed name `.gitignore`
    assert acts["research_memory/README.md"] == "update"
    assert acts[".claude/settings.json"] == "keep"   # edited
    assert acts[".claude/hooks/same.py"] == "same"
    assert acts["research_memory/MEMORY.md"] == "leave"   # starter with content
    assert acts["outputs/MANIFEST.md"] == "leave"
    assert acts["outputs/CANONICAL_PATHS.md"] == "leave"
    assert acts["ROADMAP.md"] == "leave"
    assert acts["research_memory/open_questions.md"] == "add"  # missing starter is recreated
    assert not any(d.startswith("papers/") for d in acts)      # deleted example paper stays deleted
    assert not any(d.startswith("tests/") or "_logs/old.log" in d for d in acts)
    assert out["plan"]["noLongerShipped"] == ["legacy.md"]
    c = out["counts"]
    assert (c["updated"], c["added"], c["kept"], c["noLongerShipped"]) == (4, 2, 1, 1)
    assert "settings.json" in out["closing"] and "settings or hooks" in out["closing"]


def test_starter_file_is_left_alone_even_if_it_matches_a_released_blank(package, old_project, tmp_path):
    # MEMORY.md equal to a released blank is still a starter: never touched.
    write(old_project, "research_memory/MEMORY.md", "blank starter\n")
    write(package, "research_memory/MEMORY.md", "a newer blank starter\n")
    assert actions(run("plan", package, old_project, tmp_path))["research_memory/MEMORY.md"] == "leave"


def test_apply_changes_what_the_plan_says_and_deletes_nothing(package, old_project, tmp_path):
    before = listing(old_project)
    out = run("apply", package, old_project, tmp_path)

    after = listing(old_project)
    assert set(before) <= set(after), "a file was deleted"

    assert (old_project / "README.md").read_text() == "readme NEW\n"
    assert (old_project / ".gitignore").read_text() == "ignore NEW\n"
    assert not (old_project / "gitignore").exists()
    # Edited Wren file kept; new version beside it; an older .new is replaced.
    assert (old_project / ".claude/settings.json").read_text() == "settings EDITED\n"
    assert (old_project / ".claude/settings.json.new").read_text() == "settings NEW\n"
    # Starters with content untouched.
    assert (old_project / "research_memory/MEMORY.md").read_text() == "MY FINDINGS\n"
    assert (old_project / "outputs/MANIFEST.md").read_text() == "MY MANIFEST\n"
    assert (old_project / "outputs/CANONICAL_PATHS.md").read_text() == "MY PATHS\n"
    assert (old_project / "ROADMAP.md").read_text() == "MY ROADMAP\n"
    assert (old_project / "papers/my-paper/NOTES.md").read_text() == "my notes\n"
    # Deleted example paper not recreated; missing memory starter recreated blank.
    assert not (old_project / "papers/example-paper").exists()
    assert (old_project / "research_memory/open_questions.md").read_text() == "blank starter\n"
    # Researcher's own and no-longer-shipped files stay.
    assert (old_project / "my_analysis.py").read_text() == "mine\n"
    assert (old_project / "legacy.md").exists()
    # Config not rewritten.
    assert (old_project / "research-config.yml").read_text() == "project:\n  name: mine\n"

    record = (old_project / out["record"]).read_text()
    assert out["record"].startswith("outputs/_logs/wren-upgrade-") and out["record"].endswith(".md")
    for path in ("README.md", ".claude/settings.json", "legacy.md", "research_memory/open_questions.md"):
        assert f"`{path}" in record
    assert "0.1.0" in record and "0.2.0" in record


def test_install_into_an_existing_folder_keeps_clashes_and_adds_papers(package, tmp_path):
    folder = tmp_path / "notes"
    write(folder, "README.md", "my own readme\n")
    write(folder, "thesis.tex", "x\n")
    out = run("apply", package, folder, tmp_path)
    assert out["mode"] == "existing"
    assert (folder / "README.md").read_text() == "my own readme\n"
    assert (folder / "README.md.new").read_text() == "readme NEW\n"
    assert (folder / "papers/example-paper/STATUS.md").exists()   # only upgrade skips papers/
    assert (folder / "thesis.tex").read_text() == "x\n"
    assert out["record"]


def test_fresh_install_adds_everything_and_writes_no_record(package, tmp_path):
    folder = tmp_path / "new"
    out = run("apply", package, folder, tmp_path)
    assert out["mode"] == "fresh"
    assert "record" not in out
    assert (folder / ".gitignore").read_text() == "ignore NEW\n"
    assert (folder / "papers/example-paper/STATUS.md").exists()
    assert not (folder / "tests").exists()
    assert not (folder / "outputs/_logs/old.log").exists()
    assert (folder / "outputs/_logs/.gitkeep").exists()
    assert not list(folder.rglob("*.new"))


def test_plan_alone_writes_nothing(package, old_project, tmp_path):
    before = listing(old_project)
    run("plan", package, old_project, tmp_path)
    assert listing(old_project) == before
