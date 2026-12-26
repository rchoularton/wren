/**
 * install-plan — decide, preview and apply what `npm create wren` does to a folder.
 *
 * The scaffolder used to copy the whole package over the target, replacing every
 * file. This module builds a plan first (one entry per file the package ships),
 * lets the caller show it, then applies it. Nothing here deletes anything.
 *
 * Per-file rules when the target file already exists:
 *   - starter files (papers/, research_memory/ except its README, outputs/MANIFEST.md,
 *     outputs/CANONICAL_PATHS.md, ROADMAP.md): left alone, always.
 *   - any other (a "Wren file"): identical -> nothing to do; digest is on the
 *     release-fingerprint list for that path -> replaced; otherwise it is the
 *     researcher's, so it is kept and the new content is written beside it as
 *     `<name>.new`.
 * When the target file is missing it is added (except under papers/ in upgrade mode).
 *
 * Zero dependencies: Node built-ins only.
 */
import { createHash } from 'node:crypto';
import {
  accessSync, constants as fsConstants, copyFileSync, existsSync, lstatSync, mkdirSync, readdirSync,
  readFileSync, realpathSync, statSync, writeFileSync,
} from 'node:fs';
import { dirname, join, resolve, sep } from 'node:path';

export const FINGERPRINTS_REL = 'scripts/setup/release_fingerprints.json';

// Paths never copied into a project: the *rendered* outputs (their .template /
// .example sources are copied instead), per-project state, and maintainer-only files.
// `.gitignore` ships as the non-dot `gitignore` (npm strips real dotfiles from
// tarballs) and is installed under the dot name.
const RENDERED = new Set([
  'research-config.yml', 'CLAUDE.md', 'CLAUDE_REFERENCE.md', '.mcp.json', '.env',
  '.gitignore', '.npmignore', '.claude/wren-state.json',
]);

/** Should this package-relative POSIX path be installed? (file paths only) */
export function shouldShip(rel) {
  const parts = rel.split('/');
  const top = parts[0];
  const base = parts[parts.length - 1];
  if (top === 'node_modules' || top === '.git') return false;
  if (rel.startsWith('.claude/worktrees/')) return false;
  if (base === '.DS_Store' || base.endsWith('.tgz')) return false;
  // Compiled Python is a by-product of running the scripts, never part of the kit.
  if (parts.includes('__pycache__') || base.endsWith('.pyc') || base.endsWith('.pyo')) return false;
  if (RENDERED.has(rel)) return false;
  // Contributor-only test harness — never ships into a scaffolded project.
  if (top === 'tests' || rel === 'requirements-dev.txt') return false;
  // Drop generated audit/run logs but keep the .gitkeep that holds the dir.
  if (parts.slice(0, -1).includes('_logs') && base !== '.gitkeep') return false;
  return true;
}

/** Name a package file is installed under. */
export function installedName(rel) {
  return rel === 'gitignore' ? '.gitignore' : rel;
}

export function isStarter(rel) {
  if (rel.startsWith('papers/')) return true;
  if (rel.startsWith('research_memory/')) return rel !== 'research_memory/README.md';
  return rel === 'outputs/MANIFEST.md' || rel === 'outputs/CANONICAL_PATHS.md' || rel === 'ROADMAP.md';
}

export function sha256File(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

/** Every file the package would install: [{ src, dest }] (POSIX relative paths), sorted. */
export function listPackageFiles(packageRoot, targetAbs = null) {
  const out = [];
  const walk = (relDir) => {
    const abs = relDir ? join(packageRoot, relDir) : packageRoot;
    if (targetAbs && resolve(abs) === resolve(targetAbs)) return; // never recurse into the target
    for (const ent of readdirSync(abs, { withFileTypes: true })) {
      const rel = relDir ? `${relDir}/${ent.name}` : ent.name;
      if (ent.isDirectory()) {
        const top = rel.split('/')[0];
        if (top === 'node_modules' || top === '.git' || rel === '.claude/worktrees' || ent.name === '__pycache__') continue;
        walk(rel);
      } else if (ent.isFile() && shouldShip(rel)) {
        out.push({ src: rel, dest: installedName(rel) });
      }
    }
  };
  walk('');
  return out.sort((a, b) => (a.dest < b.dest ? -1 : a.dest > b.dest ? 1 : 0));
}

/** 'fresh' (absent or empty), 'upgrade' (has research-config.yml), or 'existing'. */
export function detectMode(target) {
  if (existsSync(target) && !statSync(target).isDirectory()) {
    throw new Error(`${target} is a file, not a folder. Choose a folder name, or remove the file.`);
  }
  if (!existsSync(target) || readdirSync(target).length === 0) return 'fresh';
  return existsSync(join(target, 'research-config.yml')) ? 'upgrade' : 'existing';
}

export function loadFingerprints(packageRoot) {
  const path = join(packageRoot, FINGERPRINTS_REL);
  if (!existsSync(path)) return {};
  const data = JSON.parse(readFileSync(path, 'utf8'));
  return data.paths || {};
}

/** lstat that returns null for "does not exist". */
function lstatOrNull(path) {
  try {
    return lstatSync(path);
  } catch {
    return null;
  }
}

function within(parent, child) {
  return child === parent || child.startsWith(parent.endsWith(sep) ? parent : parent + sep);
}

/**
 * Look at one destination before writing it. Returns { kind, reason, exists }:
 *   kind 'symlink': the file, or a folder above it inside the target, is a symbolic link, or
 *                   the real path leaves the target. Nothing is written there.
 *   kind 'blocked': a type clash (a file where a folder is needed, or the reverse) or
 *                   something that cannot be written. Nothing is written at all.
 *   kind null:      fine. `exists` says whether a regular file is already there.
 */
export function inspectDest(target, dest, { forWrite = true } = {}) {
  const parts = dest.split('/');
  let cur = target;
  for (let i = 0; i < parts.length - 1; i++) {
    cur = join(cur, parts[i]);
    const st = lstatOrNull(cur);
    if (!st) return checkWritableAncestor(target, dirname(cur), dest, forWrite, false);
    if (st.isSymbolicLink()) return { kind: 'symlink', reason: `${parts.slice(0, i + 1).join('/')} is a symbolic link` };
    if (!st.isDirectory()) {
      return { kind: 'blocked', reason: `${parts.slice(0, i + 1).join('/')} is a file, but Wren needs a folder there` };
    }
  }
  const full = join(target, dest);
  const st = lstatOrNull(full);
  if (!st) return checkWritableAncestor(target, dirname(full), dest, forWrite, false);
  if (st.isSymbolicLink()) return { kind: 'symlink', reason: `${dest} is a symbolic link` };
  if (st.isDirectory()) return { kind: 'blocked', reason: `${dest} is a folder, but Wren needs a file there` };
  if (!st.isFile()) return { kind: 'blocked', reason: `${dest} is not a regular file` };
  try {
    const real = realpathSync(dirname(full));
    if (!within(realpathSync(target), real)) return { kind: 'symlink', reason: `${dest} resolves outside the project` };
  } catch { /* fall through */ }
  if (forWrite) {
    try {
      accessSync(full, fsConstants.W_OK);
    } catch {
      return { kind: 'blocked', reason: `${dest} cannot be written (permissions)` };
    }
  }
  return { kind: null, exists: true };
}

function checkWritableAncestor(target, dir, dest, forWrite, exists) {
  try {
    const real = realpathSync(dir);
    if (!within(realpathSync(target), real)) return { kind: 'symlink', reason: `${dest} would be written outside the project` };
    if (forWrite) accessSync(dir, fsConstants.W_OK);
  } catch (e) {
    if (e && e.code === 'ENOENT') {
      // a dangling parent: walk up to the nearest folder that exists
      const parent = dirname(dir);
      if (parent === dir) return { kind: null, exists };
      return checkWritableAncestor(target, parent, dest, forWrite, exists);
    }
    return { kind: 'blocked', reason: `${dest} cannot be written (permissions)` };
  }
  return { kind: null, exists };
}

/** Name for the file that holds the new version of a kept file. */
function chooseNewName({ packageRoot, src, target, dest, fingerprints, stamp }) {
  const base = `${dest}.new`;
  const abs = join(target, base);
  const st = lstatOrNull(abs);
  if (!st || !st.isFile()) return base;
  const existing = sha256File(abs);
  if (existing === sha256File(join(packageRoot, src))) return base;
  if ((fingerprints[dest] || []).includes(existing)) return base; // an older Wren version: safe to replace
  // Someone's own file: leave it alone and write beside it.
  for (let n = 1; ; n++) {
    const name = n === 1 ? `${dest}.new-${stamp}` : `${dest}.new-${stamp}-${n}`;
    const p = lstatOrNull(join(target, name));
    if (!p || (p.isFile() && sha256File(join(target, name)) === sha256File(join(packageRoot, src)))) return name;
  }
}

/**
 * Build the plan. `fingerprints` is { destPath: [sha256, ...] }.
 * Actions: add, update, keep, same, leave, symlink, blocked.
 */
export function buildPlan({ packageRoot, target, mode, fingerprints, now = new Date() }) {
  const files = listPackageFiles(packageRoot, target);
  const stamp = timestampForFile(now);
  const items = [];
  const shipped = new Set();
  for (const { src, dest } of files) {
    shipped.add(dest);
    const destAbs = join(target, dest);
    const srcAbs = join(packageRoot, src);
    if (mode === 'fresh') {
      items.push({ src, dest, action: 'add' });
      continue;
    }
    const info = inspectDest(target, dest);
    if (info.kind === 'symlink') {
      items.push({ src, dest, action: 'symlink', reason: info.reason });
      continue;
    }
    if (info.kind === 'blocked') {
      items.push({ src, dest, action: 'blocked', reason: info.reason });
      continue;
    }
    let action;
    if (!info.exists) {
      if (mode === 'upgrade' && dest.startsWith('papers/')) continue; // a deleted example paper stays deleted
      action = 'add';
    } else if (isStarter(dest)) {
      action = 'leave';
    } else if (sha256File(destAbs) === sha256File(srcAbs)) {
      action = 'same';
    } else if (dest === FINGERPRINTS_REL || (fingerprints[dest] || []).includes(sha256File(destAbs))) {
      action = 'update'; // the fingerprint list cannot list itself, so it is always replaced
    } else {
      action = 'keep';
    }
    const item = { src, dest, action };
    if (action === 'keep') {
      item.newDest = chooseNewName({ packageRoot, src, target, dest, fingerprints, stamp });
      const ni = inspectDest(target, item.newDest);
      if (ni.kind === 'symlink') {
        item.action = 'symlink';
        item.reason = ni.reason;
      } else if (ni.kind === 'blocked') {
        item.action = 'blocked';
        item.reason = ni.reason;
      }
    }
    items.push(item);
  }

  const noLongerShipped = [];
  if (mode !== 'fresh') {
    for (const dest of Object.keys(fingerprints).sort()) {
      if (shipped.has(dest) || !shouldShip(dest)) continue;
      const st = lstatOrNull(join(target, dest));
      if (st && st.isFile()) noLongerShipped.push(dest);
    }
  }
  return { mode, items, noLongerShipped, renderedKept: [] };
}

const byAction = (plan, action) => plan.items.filter((i) => i.action === action).map((i) => i.dest);

export function counts(plan) {
  return {
    updated: byAction(plan, 'update').length,
    added: byAction(plan, 'add').length,
    kept: byAction(plan, 'keep').length + (plan.renderedKept || []).length,
    leftAlone: byAction(plan, 'leave').length,
    symlinked: byAction(plan, 'symlink').length,
    blocked: byAction(plan, 'blocked').length,
    unchanged: byAction(plan, 'same').length,
    noLongerShipped: plan.noLongerShipped.length,
  };
}

/** Plan problems that stop the run before anything is written: [{ dest, reason }]. */
export function blockers(plan) {
  return plan.items.filter((i) => i.action === 'blocked').map((i) => ({ dest: i.dest, reason: i.reason }));
}

export function previewText(plan, label = 'this folder') {
  const c = counts(plan);
  const existing = plan.mode === 'existing';
  const keptItems = plan.items.filter((i) => i.action === 'keep');
  const lines = [];
  lines.push(`  What will happen in ${label}:`);
  if (existing) {
    lines.push(`    added              ${c.added}   (Wren files that are not in the folder yet)`);
    lines.push(`    kept               ${c.kept}   (your files that have the same name as a Wren file: kept; the Wren version is written beside them as <name>.new)`);
    lines.push(`    left alone         ${c.leftAlone}   (starter files already in the folder)`);
    lines.push(`    already current    ${c.unchanged}`);
  } else {
    lines.push(`    updated            ${c.updated}   (Wren files you have not changed: replaced with the new version)`);
    lines.push(`    added              ${c.added}   (files that are not there yet)`);
    lines.push(`    kept               ${c.kept}   (files you changed: kept; the new version is written beside them as <name>.new)`);
    lines.push(`    left alone         ${c.leftAlone}   (your papers, corpus memory, outputs manifest and roadmap)`);
    lines.push(`    no longer shipped  ${c.noLongerShipped}   (in your project, not in this version: left in place)`);
    lines.push(`    already current    ${c.unchanged}`);
  }
  if (c.symlinked) lines.push(`    symbolic links     ${c.symlinked}   (left alone: nothing is written through a link)`);
  if (c.blocked) lines.push(`    blocked            ${c.blocked}   (stops the run; see below)`);
  if (keptItems.length || (plan.renderedKept || []).length) {
    lines.push('', existing
      ? '  Kept (your file stays; the Wren version goes in <name>.new):'
      : '  Kept (still on your content; the new version goes in <name>.new):');
    for (const k of keptItems) {
      lines.push(k.newDest === `${k.dest}.new` ? `    ${k.dest}` : `    ${k.dest}   (a .new you own is already there, so the new version goes in ${k.newDest})`);
    }
    for (const k of plan.renderedKept || []) lines.push(`    ${k}   (made by setup from your settings; it differs from what setup wrote)`);
  }
  const links = plan.items.filter((i) => i.action === 'symlink');
  if (links.length) {
    lines.push('', '  Symbolic links (left alone, nothing written there, no .new):');
    for (const l of links) lines.push(`    ${l.dest}   (${l.reason})`);
  }
  if (plan.noLongerShipped.length) {
    lines.push('', '  No longer shipped (left in place, nothing deleted):');
    for (const k of plan.noLongerShipped) lines.push(`    ${k}`);
  }
  const blocked = blockers(plan);
  if (blocked.length) {
    lines.push('', '  Blocked (nothing will be written until these are fixed):');
    for (const b of blocked) lines.push(`    ${b.dest}: ${b.reason}`);
  }
  lines.push('', existing
    ? '  Nothing is deleted. research-config.yml will be created after a few questions.'
    : '  Nothing is deleted. research-config.yml is not rewritten.');
  lines.push('  Setup also rewrites .claude/hooks/protected_paths.txt from your config, and writes .claude/wren-state.json.');
  return lines.join('\n');
}

/**
 * Write what the plan says. Never deletes. Marks each item `applied` as it goes and returns
 * { failed: null | { dest, error } }: an unexpected failure stops the loop but not the caller.
 */
export function applyPlan({ packageRoot, target, plan }) {
  mkdirSync(target, { recursive: true });
  for (const item of plan.items) {
    const { src, dest, action } = item;
    if (action !== 'add' && action !== 'update' && action !== 'keep') continue;
    const name = action === 'keep' ? item.newDest : dest;
    try {
      const destAbs = join(target, name);
      mkdirSync(dirname(destAbs), { recursive: true });
      copyFileSync(join(packageRoot, src), destAbs);
      item.applied = true;
    } catch (error) {
      return { failed: { dest: name, error: String(error && error.message ? error.message : error) } };
    }
  }
  return { failed: null };
}

/** Kept files that need a plain warning in the closing message. */
export function criticalKept(keptPaths) {
  return keptPaths.filter((p) => p === '.claude/settings.json' || p.startsWith('.claude/hooks/'));
}

export function setupScriptsKept(keptPaths) {
  return keptPaths.filter((p) => p === 'setup.sh' || p.startsWith('scripts/setup/'));
}

/** `renderedKept` is [{ path, newPath }] for rendered files setup kept. */
export function closingNotes(plan, renderedKept = []) {
  const kept = [
    ...plan.items.filter((i) => i.action === 'keep' && i.applied !== false).map((i) => ({ path: i.dest, newPath: i.newDest })),
    ...renderedKept,
  ];
  const links = plan.items.filter((i) => i.action === 'symlink');
  const lines = [];
  if (kept.length) {
    lines.push('', `  ${kept.length} file${kept.length === 1 ? ' is' : 's are'} still on your old content until you merge the .new version:`);
    for (const k of kept) lines.push(`    ${k.path}   (new version: ${k.newPath})`);
    if (kept.some((k) => /\.new-/.test(k.newPath))) {
      lines.push('', '  A name ending in .new-<timestamp> means a .new file of yours was already there and was left alone.');
    }
    const paths = kept.map((k) => k.path);
    const crit = criticalKept(paths);
    const scripts = setupScriptsKept(paths);
    if (crit.length || scripts.length) {
      lines.push('', '  Important:');
      if (crit.length) {
        lines.push('  These are settings or hooks. An old settings file can leave a new hook unregistered,');
        lines.push('  and an old hook keeps the old behaviour:');
        for (const k of crit) lines.push(`    ${k}`);
      }
      if (scripts.length) {
        lines.push('  These are setup scripts. If you run a kept copy by hand (./setup.sh or anything in');
        lines.push('  scripts/setup/), it regenerates CLAUDE.md, CLAUDE_REFERENCE.md and .mcp.json the old way and');
        lines.push('  discards hand edits. This installer did not run them; it ran the new ones:');
        for (const k of scripts) lines.push(`    ${k}`);
      }
    }
  }
  if (links.length) {
    lines.push('', `  ${links.length} path${links.length === 1 ? ' was' : 's were'} a symbolic link and was left alone:`);
    for (const l of links) lines.push(`    ${l.dest}`);
  }
  return lines.join('\n');
}

export function timestampForFile(now = new Date()) {
  return now.toISOString().replace(/\.\d+Z$/, 'Z').replace(/[-:]/g, '');
}

/**
 * Write the dated record of what was done (only what was actually applied). Returns its
 * path relative to the target. `renderedKept` is [{ path, newPath }]; `failed` is
 * { dest, error } when the copy stopped early.
 */
export function writeRecord({
  target, plan, oldVersion, newVersion, renderedKept = [], failed = null, now = new Date(),
}) {
  const rel = `outputs/_logs/wren-upgrade-${timestampForFile(now)}.md`;
  const done = (action) => plan.items.filter((i) => i.action === action && i.applied).map((i) => i.dest);
  const keptDone = plan.items.filter((i) => i.action === 'keep' && i.applied)
    .map((i) => `${i.dest} (new version: ${i.newDest})`);
  const keptAll = [...keptDone, ...renderedKept.map((k) => `${k.path} (new version: ${k.newPath})`)];
  const links = plan.items.filter((i) => i.action === 'symlink').map((i) => `${i.dest} (${i.reason})`);
  const list = (title, paths) => (paths.length
    ? [`## ${title}`, '', ...paths.map((p) => `- \`${p}\``), '']
    : [`## ${title}`, '', '_none_', '']);
  const existing = plan.mode === 'existing';
  const lines = [
    '# Wren upgrade record',
    '',
    `- Date: ${now.toISOString()}`,
    `- Mode: ${existing ? 'install into an existing folder' : 'upgrade of an existing Wren project'}`,
    `- Wren version before: ${existing ? 'not applicable (the folder was not a Wren project)' : (oldVersion || 'unknown')}`,
    `- Wren version after: ${newVersion || 'unknown'}`,
    `- Result: ${failed ? `STOPPED EARLY at ${failed.dest}: ${failed.error}` : 'complete'}`,
    '',
    '## Counts',
    '',
    `- updated: ${done('update').length}`,
    `- added: ${done('add').length}`,
    `- kept (new version written beside it): ${keptAll.length}`,
    `- left alone: ${byAction(plan, 'leave').length}`,
    `- symbolic links left alone: ${links.length}`,
    `- no longer shipped: ${plan.noLongerShipped.length}`,
    `- already current: ${byAction(plan, 'same').length}`,
    '',
    ...list('Updated', done('update')),
    ...list('Added', done('add')),
    ...list('Kept (merge the new version by hand)', keptAll),
    ...list('Symbolic links (left alone, nothing written there)', links),
    ...list('No longer shipped (left in place)', plan.noLongerShipped),
    ...list('Left alone', byAction(plan, 'leave')),
  ];
  const abs = join(target, rel);
  mkdirSync(dirname(abs), { recursive: true });
  writeFileSync(abs, lines.join('\n'));
  return rel;
}

export function readVersion(root) {
  try {
    return JSON.parse(readFileSync(join(root, 'package.json'), 'utf8')).version || '';
  } catch {
    return '';
  }
}
