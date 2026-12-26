#!/usr/bin/env python3
"""
render_templates.py — turn *.template.* files into concrete, user-specific files.

Reads research-config.yml, derives tokens (including the Claude Code per-project
memory slug), walks the tree for `*.template.*` files, substitutes {{TOKENS}},
and writes the rendered file with the `.template` segment removed. Also renders
.mcp.json from .mcp.json.template with conditional connector blocks.

Safe to re-run after editing research-config.yml. A rendered file you edited by hand is
not overwritten: the fresh render is written beside it as `<name>.new` and a line says so.
`.claude/wren-state.json` records the SHA-256 of each rendered file as last written, which
is how "you edited it" is told from "you did not". Servers you add to `.mcp.json` are carried
into the regenerated file. `.claude/hooks/protected_paths.txt` comes only from the config
and is always regenerated.

    render_templates.py                          render the project this script sits in
    render_templates.py --root DIR --baseline-only
        for a project with no record yet: render its existing templates in memory, compare
        with the files on disk, record a digest for each file that matches (not edited),
        and write nothing but the state file.

Requires PyYAML (see requirements.txt). Falls back to a clear message if absent.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = PROJECT_ROOT / "research-config.yml"
STATE_REL = ".claude/wren-state.json"
STATE_FORMAT = 1


def set_root(root: Path) -> None:
    """Point the renderer at another project (used by the installer's baseline step)."""
    global PROJECT_ROOT, CONFIG_PATH
    PROJECT_ROOT = Path(root).resolve()
    CONFIG_PATH = PROJECT_ROOT / "research-config.yml"


def load_config() -> dict:
    try:
        import yaml  # type: ignore
    except ImportError:
        sys.exit(
            "PyYAML is required. Install it with:\n"
            "  python3 -m pip install pyyaml\n"
            "then re-run ./setup.sh"
        )
    if not CONFIG_PATH.exists():
        sys.exit(
            f"No {CONFIG_PATH.name} found. Copy research-config.example.yml to "
            "research-config.yml (or run the scaffolder) first."
        )
    with CONFIG_PATH.open() as f:
        return yaml.safe_load(f) or {}


def derive_memory_slug(root: str) -> str:
    """Claude Code stores per-project memory under ~/.claude/projects/<slug>/.

    The slug is the absolute project path with every non-alphanumeric character
    (path separators, dots, spaces, underscores, …) replaced by a hyphen, so a
    leading separator becomes a leading hyphen. This mirrors Claude Code's own
    cwd→slug encoding: anything short of it (e.g. leaving spaces intact) yields a
    slug Claude Code never looks under, so cross-session memory silently fails.
    """
    p = str(Path(root).resolve())
    return re.sub(r"[^A-Za-z0-9]", "-", p)


def dig(cfg: dict, *keys, default=""):
    cur = cfg
    for k in keys:
        if not isinstance(cur, dict) or k not in cur or cur[k] is None:
            return default
        cur = cur[k]
    return cur


def homebrew_node_path() -> str:
    """Return the keg-only node bin dir if present (macOS), else empty."""
    import glob
    for pattern in ("/opt/homebrew/opt/node@*/bin", "/usr/local/opt/node@*/bin"):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    return ""


def build_tokens(cfg: dict) -> dict:
    root = dig(cfg, "project", "root") or str(PROJECT_ROOT)
    protected = dig(cfg, "paths", "protected_write_paths", default=[]) or []
    tokens = {
        "PROJECT_NAME": dig(cfg, "project", "name", default="My Research Assistant"),
        "PROJECT_NAMESPACE": dig(cfg, "project", "namespace", default="myresearch"),
        "PROJECT_DISCIPLINE": dig(cfg, "project", "discipline", default="my research field"),
        "PROJECT_ROOT": str(Path(root).resolve()),
        "AUTHOR_NAME": dig(cfg, "identity", "author_name", default="Researcher"),
        "AUTHOR_ORCID": dig(cfg, "identity", "orcid", default=""),
        "AUTHOR_EMAIL": dig(cfg, "identity", "email", default=""),
        "MEMORY_SLUG": derive_memory_slug(root),
        "JOURNAL_DEFAULT": dig(cfg, "journals", "default", default="Target Journal"),
        "DATABASE_BACKEND": dig(cfg, "database", "backend", default="files"),
        "REFERENCE_PROVIDER": dig(cfg, "references", "provider", default="bibtex"),
        "BIBTEX_PATH": dig(cfg, "references", "bibtex_path", default="references/library.bib"),
        "HOMEBREW_NODE_PATH": homebrew_node_path(),
        "TODAY": date.today().isoformat(),
        # A newline-joined bash array literal for the safety guard
        "PROTECTED_PATHS": " ".join(f'"{p}"' for p in protected),
    }
    return tokens


def substitute(text: str, tokens: dict) -> str:
    def repl(m):
        key = m.group(1)
        return str(tokens.get(key, m.group(0)))
    return re.sub(r"\{\{([A-Z_]+)\}\}", repl, text)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_state() -> dict:
    path = PROJECT_ROOT / STATE_REL
    state = {"format": STATE_FORMAT, "rendered": {}, "mcp_servers": {}, "kept": []}
    if path.exists():
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                state["rendered"] = dict(data.get("rendered") or {})
                state["mcp_servers"] = dict(data.get("mcp_servers") or {})
                state["kept"] = list(data.get("kept") or [])
        except (ValueError, OSError):
            pass  # unreadable state = no record; every differing file is then treated as edited
    return state


def save_state(state: dict) -> None:
    path = PROJECT_ROOT / STATE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {
        "format": STATE_FORMAT,
        "rendered": dict(sorted(state["rendered"].items())),
        "mcp_servers": dict(sorted(state["mcp_servers"].items())),
        # rendered files the last run kept because they were edited (a <name>.new sits beside each)
        "kept": sorted(state["kept"]),
    }
    path.write_text(json.dumps(out, indent=2) + "\n")


def template_outputs(tokens: dict) -> list:
    """[(relative output path, fresh text)] for every *.template.* file in the project."""
    outputs = []
    for tmpl in sorted(PROJECT_ROOT.rglob("*.template.*")):
        if "node_modules" in tmpl.parts or ".git" in tmpl.parts:
            continue
        # foo.template.md -> foo.md ; .mcp.json.template is handled by mcp_servers()
        target = tmpl.with_name(tmpl.name.replace(".template", ""))
        outputs.append((str(target.relative_to(PROJECT_ROOT)), substitute(tmpl.read_text(), tokens)))
    return outputs


def write_rendered(rel: str, fresh: str, state: dict, messages: list) -> None:
    """Apply the keep-what-you-edited rule to one rendered file."""
    target = PROJECT_ROOT / rel
    fresh_digest = sha256_text(fresh)
    if not target.exists():
        target.write_text(fresh)
        state["rendered"][rel] = fresh_digest
        return
    disk_digest = sha256_file(target)
    if disk_digest == fresh_digest:
        state["rendered"][rel] = fresh_digest  # already current; remember it
        return
    if state["rendered"].get(rel) == disk_digest:
        target.write_text(fresh)  # not edited since it was last written
        state["rendered"][rel] = fresh_digest
        return
    # Edited by hand (a record exists and differs), or no record to say otherwise.
    target.with_name(target.name + ".new").write_text(fresh)
    state["kept"].append(rel)
    messages.append(
        f"  ! {rel} differs from what setup last wrote, so it was kept. "
        f"The fresh render is in {rel}.new — merge what you want, then delete the .new file."
    )


def mcp_servers(cfg: dict) -> dict:
    """The servers the renderer generates from the config."""
    servers = {}
    ref_provider = dig(cfg, "references", "provider")
    db_backend = dig(cfg, "database", "backend")

    if ref_provider == "zotero":
        servers["zotero"] = {
            "command": "uvx",
            "args": ["--from", "zotero-mcp", "zotero-mcp"],
            "env": {
                "ZOTERO_LOCAL": "false",
                "ZOTERO_API_KEY": "${ZOTERO_API_KEY}",
                "ZOTERO_LIBRARY_ID": dig(cfg, "references", "zotero", "user_id") or "${ZOTERO_LIBRARY_ID}",
            },
        }
    if db_backend in ("directus-local", "managed"):
        servers["directus"] = {
            "type": "http",
            "url": "${DIRECTUS_URL}",
            "headers": {"Authorization": "Bearer ${DIRECTUS_TOKEN}"},
        }
    return servers


def server_digest(entry) -> str:
    return sha256_text(json.dumps(entry, sort_keys=True))


def mcp_fresh_text(servers: dict) -> str:
    return json.dumps({"mcpServers": servers}, indent=2) + "\n"


def merge_mcp(disk_text: str, fresh_servers: dict, recorded: dict):
    """Carry the researcher's additions into the fresh render.

    Returns the merged text, or None when it cannot be done without losing a hand edit
    (unreadable file, or a server the renderer owns was itself changed by hand).
    """
    try:
        disk = json.loads(disk_text)
    except ValueError:
        return None
    if not isinstance(disk, dict):
        return None
    disk_servers = disk.get("mcpServers", {})
    if not isinstance(disk_servers, dict):
        return None
    for name, entry in disk_servers.items():
        if name in fresh_servers and entry != fresh_servers[name]:
            # Differs from the fresh render: a config change, or a hand edit. It is a
            # config change only if it is still exactly what was last written.
            if recorded.get(name) != server_digest(entry):
                return None
    merged_servers = dict(fresh_servers)
    for name, entry in disk_servers.items():
        if name not in fresh_servers:
            merged_servers[name] = entry
    merged = {"mcpServers": merged_servers}
    for key, value in disk.items():
        if key != "mcpServers":
            merged[key] = value
    return json.dumps(merged, indent=2) + "\n"


def write_mcp(cfg: dict, state: dict, messages: list):
    """Render .mcp.json, carrying over servers and top-level keys the researcher added."""
    if not (PROJECT_ROOT / ".mcp.json.template").exists():
        return None
    fresh_servers = mcp_servers(cfg)
    rel = ".mcp.json"
    target = PROJECT_ROOT / rel
    fresh = mcp_fresh_text(fresh_servers)
    recorded = state["mcp_servers"]
    result = fresh
    if target.exists():
        disk_text = target.read_text()
        merged = merge_mcp(disk_text, fresh_servers, recorded)
        if merged is None:
            target.with_name(".mcp.json.new").write_text(fresh)
            state["kept"].append(rel)
            messages.append(
                "  ! .mcp.json has a server this renderer generates that was changed by hand, "
                "or cannot be read as JSON, so it was kept. The fresh render is in "
                ".mcp.json.new — merge what you want, then delete the .new file."
            )
            return rel
        result = merged
    target.write_text(result)
    state["rendered"][rel] = sha256_text(result)
    state["mcp_servers"] = {n: server_digest(e) for n, e in fresh_servers.items()}
    return rel


def render_mcp(cfg: dict, tokens: dict):
    """Fresh .mcp.json text for a config (kept for callers that only want the render)."""
    if not (PROJECT_ROOT / ".mcp.json.template").exists():
        return None
    return mcp_fresh_text(mcp_servers(cfg))


def baseline(cfg: dict, tokens: dict) -> list:
    """Record a digest for each rendered file on disk that matches a fresh render of the
    project's existing templates. Writes nothing but the state file. Files that already
    have a record are left as recorded."""
    state = load_state()
    recorded = []
    for rel, fresh in template_outputs(tokens):
        target = PROJECT_ROOT / rel
        if rel in state["rendered"] or not target.exists():
            continue
        if sha256_file(target) == sha256_text(fresh):
            state["rendered"][rel] = sha256_text(fresh)
            recorded.append(rel)
    mcp_rel = ".mcp.json"
    target = PROJECT_ROOT / mcp_rel
    if (PROJECT_ROOT / ".mcp.json.template").exists() and target.exists():
        servers = mcp_servers(cfg)
        if mcp_rel not in state["rendered"] and sha256_file(target) == sha256_text(mcp_fresh_text(servers)):
            state["rendered"][mcp_rel] = sha256_text(mcp_fresh_text(servers))
            recorded.append(mcp_rel)
        try:
            disk_servers = json.loads(target.read_text()).get("mcpServers", {})
        except (ValueError, AttributeError):
            disk_servers = {}
        if isinstance(disk_servers, dict):
            for name, entry in servers.items():
                if name not in state["mcp_servers"] and disk_servers.get(name) == entry:
                    state["mcp_servers"][name] = server_digest(entry)
    save_state(state)
    return recorded


def render_protected_paths(cfg: dict) -> str | None:
    """Write the pre-write safety guard's protected-prefix list from config."""
    protected = dig(cfg, "paths", "protected_write_paths", default=[]) or []
    out = PROJECT_ROOT / ".claude" / "hooks" / "protected_paths.txt"
    header = "# Auto-generated from research-config.yml (paths.protected_write_paths).\n"
    header += "# One path prefix per line. Writes starting with any line are blocked.\n"
    out.write_text(header + "\n".join(protected) + ("\n" if protected else ""))
    return str(out.relative_to(PROJECT_ROOT))


def main(argv: list) -> None:
    root = None
    if "--root" in argv:
        root = argv[argv.index("--root") + 1]
        set_root(Path(root))
    cfg = load_config()
    tokens = build_tokens(cfg)

    if "--baseline-only" in argv:
        recorded = baseline(cfg, tokens)
        print(f"Recorded {len(recorded)} rendered file(s) as unedited:")
        for r in recorded:
            print(f"  ✓ {r}")
        return

    state = load_state()
    state["kept"] = []
    messages: list = []
    rendered = []
    for rel, fresh in template_outputs(tokens):
        write_rendered(rel, fresh, state, messages)
        rendered.append(rel)
    mcp = write_mcp(cfg, state, messages)
    if mcp:
        rendered.append(mcp)
    save_state(state)
    rendered.append(render_protected_paths(cfg))

    print("Rendered:")
    for r in sorted(rendered):
        print(f"  ✓ {r}")
    for m in messages:
        print(m)
    print(f"\nMemory slug: {tokens['MEMORY_SLUG']}")
    print("Config applied. Edit research-config.yml and re-run ./setup.sh to change.")


if __name__ == "__main__":
    main(sys.argv[1:])
