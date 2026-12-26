"""scripts/setup/build_release_fingerprints.py and the committed release_fingerprints.json."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys

import pytest

from conftest import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts" / "setup"))
import build_release_fingerprints as brf  # noqa: E402

JSON_PATH = REPO_ROOT / brf.OUT_REL


def test_committed_file_is_well_formed():
    data = json.loads(JSON_PATH.read_text())
    assert data["format"] == brf.FORMAT
    paths = data["paths"]
    assert list(paths) == sorted(paths)
    for digests in paths.values():
        assert digests == sorted(set(digests))
        assert all(len(d) == 64 for d in digests)
    # `gitignore` is installed as `.gitignore`, and the lookup uses the installed name.
    assert ".gitignore" in paths and "gitignore" not in paths


def test_render_is_deterministic():
    paths = {"b.md": ["2" * 64, "1" * 64], "a.md": ["3" * 64]}
    text = brf.render({k: sorted(v) for k, v in paths.items()})
    assert text == brf.render({k: sorted(v) for k, v in reversed(list(paths.items()))})
    assert text.index('"a.md"') < text.index('"b.md"')
    assert text.endswith("}\n")


def test_installed_name_maps_gitignore():
    assert brf.installed_name("gitignore") == ".gitignore"
    assert brf.installed_name("README.md") == "README.md"


@pytest.mark.skipif(shutil.which("npm") is None, reason="npm not on PATH")
def test_every_file_the_package_ships_is_in_the_fingerprint_file():
    """Fails when a file was added or changed without regenerating the list (see RELEASING.md).

    Looks only at the current tree, so it needs no git tags (CI checkouts can be shallow).
    """
    committed = json.loads(JSON_PATH.read_text())["paths"]
    missing = []
    for rel, digest in brf.current_tree_digests(REPO_ROOT).items():
        if digest not in committed.get(rel, []):
            missing.append(rel)
    assert not missing, (
        "not in scripts/setup/release_fingerprints.json (run "
        f"python3 scripts/setup/build_release_fingerprints.py): {missing}"
    )
