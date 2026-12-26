#!/usr/bin/env python3
"""
publish_guard.py — fail if anything but the placeholder example paper sits in papers/.

Wren ships one blank placeholder, papers/example-paper, so a new project has a
paper to copy. A maintainer's real paper must never go into the public package.
`.npmignore` already keeps other paper folders out of the tarball; this check is
the loud half of the guard: it looks at the folder on disk and stops the release
if it holds anything that is not part of the placeholder.

Runs automatically before `npm publish` (the `prepublishOnly` script) and can be
run by hand with `npm run publish:guard`. It is for the Wren source checkout: in
your own research project, papers/ is meant to hold your papers, and you do not
publish that project to npm.

Exit 0 = only the placeholder is present. Exit 1 = something else is (listed).
"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# Every file allowed under papers/, relative to papers/. Nothing else may be there.
ALLOWED = {
    "README.md",
    "example-paper/METHODS_LOG.md",
    "example-paper/NOTES.md",
    "example-paper/PLAN.md",
    "example-paper/STATUS.md",
    "example-paper/config.json",
    "example-paper/drafts/.gitkeep",
    "example-paper/figures/.gitkeep",
    "example-paper/gold_standard/.gitkeep",
    "example-paper/outputs/.gitkeep",
    "example-paper/reviews/.gitkeep",
}
# OS clutter that .npmignore already keeps out of the tarball.
IGNORED_NAMES = {".DS_Store"}


def unexpected(papers: Path) -> list[str]:
    """Paths under papers/ (posix, relative to it) that are not the placeholder."""
    if not papers.is_dir():
        return []
    found = []
    for p in sorted(papers.rglob("*")):
        if p.is_dir() and not p.is_symlink():
            continue
        if p.name in IGNORED_NAMES:
            continue
        rel = p.relative_to(papers).as_posix()
        if rel not in ALLOWED:
            found.append(rel)
    return found


def main() -> None:
    extra = unexpected(PROJECT_ROOT / "papers")
    if extra:
        print("✗ publish_guard: papers/ holds more than the placeholder example paper:\n")
        shown = extra[:20]
        print("\n".join(f"  papers/{rel}" for rel in shown))
        if len(extra) > len(shown):
            print(f"  … and {len(extra) - len(shown)} more")
        print(
            f"\n{len(extra)} unexpected file(s). Move them out of this folder before "
            "publishing; only papers/README.md and the blank papers/example-paper may ship."
        )
        sys.exit(1)
    print("✓ publish_guard clean — papers/ holds only the placeholder example paper.")


if __name__ == "__main__":
    main()
