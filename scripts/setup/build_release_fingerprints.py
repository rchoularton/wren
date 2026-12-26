#!/usr/bin/env python3
"""
build_release_fingerprints.py — maintainer script: record what every release shipped.

Writes scripts/setup/release_fingerprints.json. For every path the package ships it
lists the SHA-256 digest of that path's content in every git tag `v*` and in the
current working tree. The installer (`npm create wren@latest <folder>`) uses the list
to tell a Wren file the researcher never touched (its digest is on the list, so it is
safe to replace) from one they edited (not on the list, so it is kept).

What "ships":
  - current tree: the files `npm pack --dry-run` would include (needs npm on PATH);
  - each tag: every tracked file that the present `.npmignore` does not exclude. This
    can include a file an old release did not actually ship; that only makes the list
    larger, never wrong.

The repo file `gitignore` is installed as `.gitignore`, so it is keyed `.gitignore`.
The JSON file lists itself nowhere (it cannot contain its own digest).

Run before the version-bump commit (see RELEASING.md), commit the result:

    python3 scripts/setup/build_release_fingerprints.py

`--check` rebuilds in memory and exits 1 if the committed file would change.

Two refusals protect the list from a shallow or partial clone:
  - no `v*` tags at all: the list would cover only the current tree;
  - a tag the committed file recorded is missing now: a list built without it would
    forget every digest that only that release had. (Digests of unreleased working trees,
    which earlier runs also recorded, are not tags and may be replaced.)
Fix either with `git fetch --tags`.
Output is deterministic: sorted keys, sorted digests, fixed formatting.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
OUT_REL = "scripts/setup/release_fingerprints.json"
FORMAT = 1

# npm never packs these, wherever they sit.
ALWAYS_SKIPPED_NAMES = {".gitignore", ".npmignore", ".DS_Store"}


def installed_name(rel: str) -> str:
    """The repo file `gitignore` is installed into a project as `.gitignore`."""
    return ".gitignore" if rel == "gitignore" else rel


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(root: Path, *args: str, env=None, text=True) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, check=True, env=env, text=text
    ).stdout


def current_tree_paths(root: Path) -> list:
    """Paths `npm pack` would include for the working tree."""
    out = subprocess.run(
        ["npm", "pack", "--dry-run", "--json"],
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout
    return sorted(f["path"] for f in json.loads(out)[0]["files"])


def current_tree_digests(root: Path) -> dict:
    """{installed path: digest} for the working tree."""
    result = {}
    for rel in current_tree_paths(root):
        if rel == OUT_REL:
            continue
        result[installed_name(rel)] = sha256((root / rel).read_bytes())
    return result


def list_tags(root: Path) -> list:
    out = _git(root, "tag", "--list", "v*")
    return sorted(t for t in out.split("\n") if t)


def tag_entries(root: Path, tag: str) -> dict:
    """{installed path: git blob id} for the files `tag` would ship under today's .npmignore."""
    raw = _git(root, "ls-tree", "-r", "-z", tag)
    entries = {}
    for rec in raw.split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, kind, blob = meta.split()
        if kind != "blob" or mode not in ("100644", "100755"):
            continue
        entries[path] = blob

    # Ask git which of those paths .npmignore excludes, using a throwaway index so the
    # real one is untouched.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        _git(root, "read-tree", tag, env=env)
        excluded = set(
            p for p in _git(
                root, "ls-files", "-z", "-c", "-i",
                f"--exclude-from={root / '.npmignore'}", env=env,
            ).split("\0") if p
        )

    shipped = {}
    for path, blob in entries.items():
        if path in excluded or path == OUT_REL:
            continue
        if path.rsplit("/", 1)[-1] in ALWAYS_SKIPPED_NAMES:
            continue
        shipped[installed_name(path)] = blob
    return shipped


def blob_digests(root: Path, blobs: set) -> dict:
    """{blob id: sha256 of its content}, read in one `git cat-file --batch` pass."""
    proc = subprocess.Popen(
        ["git", "cat-file", "--batch"], cwd=root,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    out = {}
    try:
        for blob in sorted(blobs):
            proc.stdin.write(blob.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) != 3:
                raise RuntimeError(f"git cat-file could not read {blob}")
            size = int(header[2])
            data = proc.stdout.read(size)
            proc.stdout.read(1)  # trailing newline
            out[blob] = sha256(data)
    finally:
        proc.stdin.close()
        proc.wait()
    return out


def build(root: Path) -> tuple:
    """Returns ({path: [digests]}, [tags used])."""
    digests = {}  # path -> set of digests

    for path, digest in current_tree_digests(root).items():
        digests.setdefault(path, set()).add(digest)

    tags = list_tags(root)
    old_path = root / OUT_REL
    old = json.loads(old_path.read_bytes().decode("utf-8")) if old_path.exists() else {}
    check_not_lossy(old, tags)
    per_tag = {tag: tag_entries(root, tag) for tag in tags}
    all_blobs = {b for entries in per_tag.values() for b in entries.values()}
    by_blob = blob_digests(root, all_blobs)
    for entries in per_tag.values():
        for path, blob in entries.items():
            digests.setdefault(path, set()).add(by_blob[blob])

    return {path: sorted(d) for path, d in sorted(digests.items())}, tags


class RefuseToWrite(Exception):
    """The new list would be worse than the committed one."""


def check_not_lossy(old: dict, tags: list) -> None:
    """Raise if `tags` (the tags found now) lacks a tag the committed file recorded, or is empty."""
    if not tags:
        raise RefuseToWrite(
            "No git tags matching v* were found, so the list would cover only the current tree "
            "and every earlier release would be forgotten. Run `git fetch --tags` and try again."
        )
    missing = sorted(set(old.get("tags", [])) - set(tags))
    if missing:
        raise RefuseToWrite(
            "The committed list was built with tags that are missing here: "
            + ", ".join(missing)
            + ". Writing now would drop the digests that only those releases have. "
            "Run `git fetch --tags` and try again."
        )


def render(paths: dict, tags: list = ()) -> str:
    lines = ["{", f'  "format": {FORMAT},', f'  "tags": {json.dumps(sorted(tags))},', '  "paths": {']
    items = sorted(paths.items())
    for i, (path, ds) in enumerate(items):
        comma = "," if i < len(items) - 1 else ""
        lines.append(f"    {json.dumps(path)}: {json.dumps(ds)}{comma}")
    lines += ["  }", "}", ""]
    return "\n".join(lines)


def main(argv: list) -> int:
    check = "--check" in argv
    try:
        paths, tags = build(PROJECT_ROOT)
    except RefuseToWrite as e:
        print(f"Refusing to write {OUT_REL}: {e}", file=sys.stderr)
        return 1
    text = render(paths, tags)
    out = PROJECT_ROOT / OUT_REL
    if check:
        if out.exists() and out.read_bytes().decode("utf-8") == text:
            print(f"{OUT_REL} is up to date.")
            return 0
        print(f"{OUT_REL} is out of date. Run: python3 scripts/setup/build_release_fingerprints.py")
        return 1
    out.write_bytes(text.encode("utf-8"))
    pairs = sum(len(v) for v in paths.values())
    print(f"Wrote {OUT_REL}: {len(paths)} paths, {pairs} path+content pairs, {len(tags)} tags.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
