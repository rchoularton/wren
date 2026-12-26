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
  copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';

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
        if (top === 'node_modules' || top === '.git' || rel === '.claude/worktrees') continue;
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
  if (!existsSync(target) || readdirSync(target).length === 0) return 'fresh';
  return existsSync(join(target, 'research-config.yml')) ? 'upgrade' : 'existing';
}

export function loadFingerprints(packageRoot) {
  const path = join(packageRoot, FINGERPRINTS_REL);
  if (!existsSync(path)) return {};
  const data = JSON.parse(readFileSync(path, 'utf8'));
  return data.paths || {};
}

/**
 * Build the plan. `fingerprints` is { destPath: [sha256, ...] }.
 * Actions: add, update, keep, same, leave.
 */
export function buildPlan({ packageRoot, target, mode, fingerprints }) {
  const files = listPackageFiles(packageRoot, target);
  const items = [];
  const shipped = new Set();
  for (const { src, dest } of files) {
    shipped.add(dest);
    const destAbs = join(target, dest);
    const exists = mode !== 'fresh' && existsSync(destAbs);
    let action;
    if (!exists) {
      if (mode === 'upgrade' && dest.startsWith('papers/')) continue; // a deleted example paper stays deleted
      action = 'add';
    } else if (isStarter(dest)) {
      action = 'leave';
    } else if (sha256File(destAbs) === sha256File(join(packageRoot, src))) {
      action = 'same';
    } else if ((fingerprints[dest] || []).includes(sha256File(destAbs))) {
      action = 'update';
    } else {
      action = 'keep';
    }
    items.push({ src, dest, action });
  }

  const noLongerShipped = [];
  if (mode !== 'fresh') {
    for (const dest of Object.keys(fingerprints).sort()) {
      if (shipped.has(dest) || !shouldShip(dest)) continue;
      const abs = join(target, dest);
      if (existsSync(abs) && statSync(abs).isFile()) noLongerShipped.push(dest);
    }
  }
  return { mode, items, noLongerShipped };
}

const byAction = (plan, action) => plan.items.filter((i) => i.action === action).map((i) => i.dest);

export function counts(plan) {
  return {
    updated: byAction(plan, 'update').length,
    added: byAction(plan, 'add').length,
    kept: byAction(plan, 'keep').length,
    leftAlone: byAction(plan, 'leave').length,
    unchanged: byAction(plan, 'same').length,
    noLongerShipped: plan.noLongerShipped.length,
  };
}

export function previewText(plan, label = 'this folder') {
  const c = counts(plan);
  const kept = byAction(plan, 'keep');
  const lines = [];
  lines.push(`  What will happen in ${label}:`);
  lines.push(`    updated            ${c.updated}   (Wren files you have not changed: replaced with the new version)`);
  lines.push(`    added              ${c.added}   (files that are not there yet)`);
  lines.push(`    kept               ${c.kept}   (files you changed: kept; the new version is written beside them as <name>.new)`);
  lines.push(`    left alone         ${c.leftAlone}   (your papers, corpus memory, outputs manifest and roadmap)`);
  lines.push(`    no longer shipped  ${c.noLongerShipped}   (in your project, not in this version: left in place)`);
  lines.push(`    already current    ${c.unchanged}`);
  if (kept.length) {
    lines.push('', '  Kept (still on your content; the new version goes in <name>.new):');
    for (const k of kept) lines.push(`    ${k}`);
  }
  if (plan.noLongerShipped.length) {
    lines.push('', '  No longer shipped (left in place, nothing deleted):');
    for (const k of plan.noLongerShipped) lines.push(`    ${k}`);
  }
  lines.push('', '  Nothing is deleted. research-config.yml is not rewritten.');
  return lines.join('\n');
}

/** Write what the plan says. Never deletes. */
export function applyPlan({ packageRoot, target, plan }) {
  mkdirSync(target, { recursive: true });
  for (const { src, dest, action } of plan.items) {
    if (action !== 'add' && action !== 'update' && action !== 'keep') continue;
    const destAbs = join(target, action === 'keep' ? `${dest}.new` : dest);
    mkdirSync(dirname(destAbs), { recursive: true });
    copyFileSync(join(packageRoot, src), destAbs);
  }
}

/** Kept files that need a plain warning, in the order the closing message names them. */
export function criticalKept(keptPaths) {
  return keptPaths.filter((p) => p === '.claude/settings.json' || p.startsWith('.claude/hooks/'));
}

export function closingNotes(plan, renderedKept = []) {
  const kept = [...byAction(plan, 'keep'), ...renderedKept];
  if (!kept.length) return '';
  const lines = [
    '',
    `  ${kept.length} file${kept.length === 1 ? ' is' : 's are'} still on your old content until you merge the .new version:`,
  ];
  for (const k of kept) lines.push(`    ${k}   (new version: ${k}.new)`);
  const crit = criticalKept(kept);
  if (crit.length) {
    lines.push('');
    lines.push('  Important: these are settings or hooks. An old settings file can leave a new hook');
    lines.push('  unregistered, and an old hook keeps the old behaviour:');
    for (const k of crit) lines.push(`    ${k}`);
  }
  return lines.join('\n');
}

export function timestampForFile(now = new Date()) {
  return now.toISOString().replace(/\.\d+Z$/, 'Z').replace(/[-:]/g, '');
}

/** Write the dated record of what was done. Returns its path relative to the target. */
export function writeRecord({ target, plan, oldVersion, newVersion, renderedKept = [], now = new Date() }) {
  const rel = `outputs/_logs/wren-upgrade-${timestampForFile(now)}.md`;
  const c = counts(plan);
  const list = (title, paths) => (paths.length
    ? [`## ${title}`, '', ...paths.map((p) => `- \`${p}\``), '']
    : [`## ${title}`, '', '_none_', '']);
  const lines = [
    '# Wren upgrade record',
    '',
    `- Date: ${now.toISOString()}`,
    `- Mode: ${plan.mode === 'upgrade' ? 'upgrade of an existing Wren project' : 'install into an existing folder'}`,
    `- Wren version before: ${oldVersion || 'unknown'}`,
    `- Wren version after: ${newVersion || 'unknown'}`,
    '',
    '## Counts',
    '',
    `- updated: ${c.updated}`,
    `- added: ${c.added}`,
    `- kept (new version written as .new): ${c.kept + renderedKept.length}`,
    `- left alone: ${c.leftAlone}`,
    `- no longer shipped: ${c.noLongerShipped}`,
    `- already current: ${c.unchanged}`,
    '',
    ...list('Updated', byAction(plan, 'update')),
    ...list('Added', byAction(plan, 'add')),
    ...list('Kept (merge the .new file by hand)', [...byAction(plan, 'keep'), ...renderedKept]),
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
