# Upgrading a project

You already have a Wren project and a newer version has come out. One command brings the project up to date without losing your work:

```bash
npm create wren@latest my-research
```

Use the folder you already have. Wren sees `research-config.yml` in it, says it is upgrading, skips the setup questions, and shows you what it plans to do before it changes anything.

!!! warning "Versions before this one replaced files without asking"
    Until this upgrade path existed, running the command over an existing folder and answering yes to "merge into it?" replaced every file the package ships, with no warning and no backup. That included files that fill with your work, such as `research_memory/MEMORY.md` and `outputs/MANIFEST.md`. If you did that with an older release, check what you have. From this version on, none of those files is touched.

## What it does to each file

| Kind of file | What happens |
|---|---|
| Your papers (everything under `papers/`), your corpus memory (everything under `research_memory/` except its `README.md`), `outputs/MANIFEST.md`, `outputs/CANONICAL_PATHS.md`, `ROADMAP.md` | **Left alone.** Always. If one is missing, the memory and outputs starters are recreated blank. A deleted `papers/example-paper` is not brought back. |
| `research-config.yml`, `.env`, your reference library, anything Wren does not ship | **Not touched.** |
| A Wren file you have not changed (skills, rules, agents, hooks, scripts, docs, `.claude/settings.json`, `.gitignore`, `package.json`, the folder READMEs) | **Updated** to the new version. |
| A Wren file you have changed | **Kept as it is.** The new version is written beside it with `.new` added to the name, for example `.claude/settings.json.new`. |
| A file the new version adds | **Added.** |
| A file Wren used to ship and no longer does | **Left in place** and named in the summary. Nothing is ever deleted. |

Wren tells "you have not changed it" from "you changed it" by comparing the file with every version it has released. If the file matches any released version of that path, it is unchanged. Anything else is yours.

## The preview

Before it writes anything, the installer prints counts (updated, added, kept, left alone, no longer shipped) and lists every kept file and every file that is no longer shipped. Then it asks `Go ahead?` The default is yes. With `--yes`, or when there is no terminal (a script, CI), it does not ask and goes ahead.

To look without changing anything:

```bash
npm create wren@latest my-research --dry-run
```

This prints the same preview and stops. It creates no folder, no git repository and no file.

## `.new` files: what they are and how to merge them

A `.new` file is the new version of a file you had changed. Your file is untouched, so you decide what to take.

1. Compare the two, for example `diff .claude/settings.json .claude/settings.json.new`, or ask Claude Code to compare them and merge the parts you want.
2. Put what you want into your file.
3. Delete the `.new` file.

Until you merge, that file is still on its old content. Two cases matter most:

- **`.claude/settings.json`.** It registers the hooks. If you keep an old one, a hook added in the new version is not registered.
- **Anything under `.claude/hooks/`.** A kept old hook keeps the old behaviour.

The closing message names these when they are among your kept files.

## Rendered files: `CLAUDE.md`, `CLAUDE_REFERENCE.md`, `.mcp.json`

Setup builds these from your `research-config.yml` and keeps a fingerprint of each one it wrote, in `.claude/wren-state.json`. The same rule applies every time setup runs, in an upgrade or when you re-run `./setup.sh`:

- A file you have not edited is refreshed.
- A file you edited is kept, and the fresh version is written beside it as `CLAUDE.md.new`, with a line saying so.
- In `.mcp.json`, servers you added yourself, and any extra top-level keys, are carried into the regenerated file. If you changed a server that setup itself generates (for example `zotero`), the file is kept and the fresh version goes to `.mcp.json.new`.

A project made before this version has no fingerprints yet. The upgrade records them first: it renders your existing templates in memory and compares the result with the files on disk. A file that matches is recorded as unedited. One that does not match is treated as edited and kept.

Once you have merged a `.new` file by hand, delete it. Setup writes a new `.new` file on each run for as long as your file differs from the fresh render.

## The record

After an upgrade the installer writes a dated record to `outputs/_logs/wren-upgrade-<timestamp>.md`: the version before and after where known, the counts, and every updated, added, kept and no-longer-shipped path. The closing message says where it is.

## Installing into a folder that is not a Wren project

If the folder has files but no `research-config.yml`, the installer asks the usual first-run questions and applies the same rules: a file that clashes with a Wren file is kept, and the new version goes beside it as `.new`. It shows the same preview and asks first.

## What has not been tested

- The rules are tested with synthetic projects and with a project created by version 0.9.0 and upgraded. Other old versions were checked only for whether their files match the fingerprints.
- It has not been run on Windows.
- It has not been run on a project with thousands of files of your own.
