#!/usr/bin/env node
/**
 * create-wren
 *
 * Scaffolder and upgrader for Wren. Run as an npm initializer:
 *
 *     npm create wren@latest my-research
 *     npm create wren@latest my-research -- --dry-run   # preview only, changes nothing
 *     npm create wren@latest my-research -- --yes       # no questions, no confirmation
 *
 * Put the flags after `--`: otherwise npm takes them itself and they never reach this
 * program. (npm does set npm_config_dry_run=true for --dry-run, which is treated as a dry run
 * here as a safety net; --yes has no such fallback, so an unattended run needs `-- --yes`.
 * Run directly as `node bin/create-wren.mjs --yes <folder>` no `--` is needed.)
 *
 * Three cases, decided by what is in the target folder:
 *   - empty or absent:   new project. Copies the kit, asks a handful of questions,
 *                        writes research-config.yml, then renders templates and installs
 *                        hooks through the shared Python renderer (the one `./setup.sh` uses).
 *   - has research-config.yml:  upgrade. Skips the questions and never rewrites the config.
 *   - anything else:     install into an existing folder. Asks the questions.
 * In the last two cases the installer builds a plan first, shows counts and the files it will
 * keep, asks to confirm, then applies it (bin/install-plan.mjs). A Wren file you changed is
 * kept and the new version is written beside it as <name>.new. Your papers, corpus memory,
 * outputs manifest and roadmap are never touched. Nothing is ever deleted. A dated record
 * of what was done goes to outputs/_logs/.
 *
 * Zero runtime dependencies — Node built-ins only.
 */
import { createInterface } from 'node:readline/promises';
import { stdin, stdout } from 'node:process';
import { execFileSync } from 'node:child_process';
import { writeFileSync, existsSync, readFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve, relative, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { wrenAnsi, wrenPlain } from './wren-art.mjs';
import {
  detectMode, buildPlan, applyPlan, loadFingerprints, previewText, counts, writeRecord,
  closingNotes, readVersion, blockers,
} from './install-plan.mjs';

const rl = createInterface({ input: stdin, output: stdout });

// Fall back to defaults when there's no interactive terminal (CI, piped input,
// `--yes`). Keeps scripted scaffolding deterministic instead of hanging on EOF.
const NONINTERACTIVE = !stdin.isTTY || process.argv.includes('--yes') || process.argv.includes('-y');
// `npm create wren@latest x --dry-run` never reaches this program: npm consumes the flag and
// sets npm_config_dry_run in the environment instead. `-- --dry-run` passes it through.
const DRY_RUN = process.argv.includes('--dry-run') || process.env.npm_config_dry_run === 'true';

async function ask(question, fallback) {
  const suffix = fallback ? ` [${fallback}]` : '';
  if (NONINTERACTIVE) {
    console.log(`${question}${suffix}: ${fallback || ''}`);
    return fallback || '';
  }
  const answer = (await rl.question(`${question}${suffix}: `)).trim();
  return answer || fallback || '';
}

async function askChoice(question, choices, fallback) {
  const list = choices.join(' / ');
  let answer = await ask(`${question} (${list})`, fallback);
  answer = answer.toLowerCase();
  while (!choices.includes(answer)) {
    answer = (await ask(`  Please choose one of: ${list}`, fallback)).toLowerCase();
  }
  return answer;
}

async function askYesNo(question, fallback = false) {
  const def = fallback ? 'y' : 'n';
  const answer = (await ask(`${question} (y/n)`, def)).toLowerCase();
  return answer.startsWith('y');
}

// The installed package root is one level above this bin/ file.
const PACKAGE_ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));

function preflight() {
  // The renderer is Python; fail fast with a clear message if it's absent.
  try {
    execFileSync('python3', ['--version'], { stdio: 'ignore' });
  } catch {
    console.error('\n  This scaffolder needs Python 3.9+ on your PATH (the template renderer is Python).');
    console.error('  Install python3, then re-run.\n');
    process.exit(1);
  }
}

function yamlList(items) {
  if (!items.length) return '[]';
  return '\n' + items.map((i) => `    - ${yamlDq(i)}`).join('\n');
}

// Encode an arbitrary string as a double-quoted YAML scalar: collapse newlines
// to spaces, escape backslash and double-quote. Keeps user answers (name,
// project, journal, path with spaces, etc.) from producing invalid YAML.
function yamlDq(value) {
  const s = String(value ?? '')
    .replace(/[\r\n\t]+/g, ' ')
    .replace(/\\/g, '\\\\')
    .replace(/"/g, '\\"');
  return `"${s}"`;
}

async function resolveTargetDir() {
  // First non-flag positional is the target dir (so `--yes my-research` works).
  let arg = process.argv.slice(2).find((a) => !a.startsWith('-'));
  if (!arg) {
    arg = await ask('\n  New project directory', 'my-research');
  }
  const target = resolve(process.cwd(), arg);
  return target;
}

// First-run questions, then research-config.yml. Only for new projects and installs into an
// existing folder; an upgrade never asks and never rewrites the config.
async function writeFirstRunConfig(root) {
  const authorName = await ask('  Your name', 'Jane Researcher');
  const orcid = await ask('  ORCID (optional)', '');
  const email = await ask('  Email (optional, for digest drafts)', '');
  const projectName = await ask('  Project name', 'My Research Assistant');
  const namespace = (await ask('  Short namespace (lowercase, no spaces)', 'myresearch'))
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '');
  const discipline = await ask('  One-line description of your field', 'my research field');
  const journal = await ask('  Default target journal (optional)', 'Target Journal');

  const dbBackend = await askChoice(
    '  Research database backend',
    ['files', 'sqlite', 'duckdb', 'directus-local', 'managed'],
    'files'
  );

  const refProvider = await askChoice(
    '  Reference manager',
    ['bibtex', 'zotero', 'mendeley'],
    'bibtex'
  );
  let zoteroUserId = '';
  if (refProvider === 'zotero') {
    zoteroUserId = await ask('    Zotero user id (key goes in .env)', '');
  }
  if (refProvider === 'mendeley') {
    console.log('    Note: no turnkey Mendeley MCP exists yet. Export a .bib');
    console.log('    from Mendeley and the bibtex adapter will read it.');
  }

  const enableCorpus = await askYesNo('  Enable the corpus-memory add-on?', true);

  const config = `# Generated by create-wren. Edit freely; re-run ./setup.sh to apply.
identity:
  author_name: ${yamlDq(authorName)}
  orcid: ${yamlDq(orcid)}
  email: ${yamlDq(email)}
  coauthors: []

project:
  name: ${yamlDq(projectName)}
  namespace: ${yamlDq(namespace)}
  discipline: ${yamlDq(discipline)}
  root: ${yamlDq(root)}

domain:
  key_terms: []

consistency:
  canonical_sources: []

journals:
  default: ${yamlDq(journal)}
  targets: []

paths:
  protected_write_paths: []

database:
  backend: ${dbBackend}
  url: ""

references:
  provider: ${refProvider}
  bibtex_path: "references/library.bib"
  zotero:
    user_id: ${yamlDq(zoteroUserId)}
    api_key_env: "ZOTERO_API_KEY"

integrations:
  gmail:
    enabled: false

scheduler:
  platform: none
  jobs:
    nightly_memory:
      enabled: false
      at: "02:30"
    weekly_digest:
      enabled: false
      day: "Mon"
      at: "08:47"

notifications:
  enabled: true

tiers:
  research_memory: ${enableCorpus}
`;

  writeFileSync(resolve(root, 'research-config.yml'), config);
}

// PyYAML is the one dependency of the renderer. setup.sh installs it when it is missing; the
// installer runs the package's scripts directly in an upgrade, so it does the same here.
// Best-effort across a few strategies; returns whether `import yaml` works afterwards.
function ensurePyYaml() {
  const works = () => {
    try {
      execFileSync('python3', ['-c', 'import yaml'], { stdio: 'ignore' });
      return true;
    } catch {
      return false;
    }
  };
  if (works()) return true;
  console.log('  Installing PyYAML (required by the renderer)…');
  for (const extra of [[], ['--user'], ['--break-system-packages']]) {
    try {
      execFileSync('python3', ['-m', 'pip', 'install', '--quiet', ...extra, 'pyyaml'], { stdio: 'ignore' });
    } catch { /* try the next strategy */ }
    if (works()) return true;
  }
  return false;
}

// Which rendered files (CLAUDE.md, .mcp.json, ...) setup would keep, for the preview.
// Runs the package's renderer in a mode that writes nothing. Returns [] if it cannot run.
function previewRenderedKept(root, plan) {
  try {
    execFileSync('python3', ['-c', 'import yaml'], { stdio: 'ignore' });
  } catch {
    console.log('  (PyYAML is not installed yet, so the preview cannot say whether CLAUDE.md, CLAUDE_REFERENCE.md');
    console.log('   or .mcp.json will be kept. Setup installs it and keeps any of them you edited.)\n');
    return [];
  }
  const map = {};
  for (const it of plan.items) {
    if ((it.action === 'add' || it.action === 'update') && (it.dest.includes('.template.') || it.dest === '.mcp.json.template')) {
      map[it.dest] = resolve(PACKAGE_ROOT, it.src);
    }
  }
  const dir = mkdtempSync(join(tmpdir(), 'wren-preview-'));
  try {
    const mapPath = join(dir, 'templates.json');
    writeFileSync(mapPath, JSON.stringify(map));
    const out = execFileSync('python3', [
      '-B', resolve(PACKAGE_ROOT, 'scripts/setup/render_templates.py'), '--check-only', '--root', root, '--template-map', mapPath,
    ], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
    return JSON.parse(out).kept || [];
  } catch {
    return [];
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

// Run one of the package's setup scripts on the project (never the project's own copy, which
// may be an old version the researcher kept).
function runPackageScript(name, root, extra = []) {
  // -B: do not write __pycache__ into the package folder (it may be a shared npm cache copy).
  execFileSync('python3', ['-B', resolve(PACKAGE_ROOT, 'scripts/setup', name), '--root', root, ...extra], {
    stdio: 'inherit', cwd: root, env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
  });
}

function insideGitWorkTree(root) {
  try {
    return execFileSync('git', ['rev-parse', '--is-inside-work-tree'], { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim() === 'true';
  } catch {
    return false;
  }
}

async function main() {
  // The wren, at the one startup moment. Colored on a real terminal, plain
  // blocks under NO_COLOR, nothing when piped/CI (keeps scripted output clean).
  if (stdout.isTTY) {
    console.log('\n' + (process.env.NO_COLOR ? wrenPlain : wrenAnsi));
  }
  console.log('\n  Wren — setup\n  ' + '─'.repeat(40) + '\n');
  console.log('  Scaffolds a new project folder, or upgrades an existing Wren project in place.');
  console.log('  A new project asks a few questions; everything is editable later in');
  console.log('  research-config.yml — re-run ./setup.sh any time.\n');

  if (!DRY_RUN) preflight();

  const root = await resolveTargetDir();
  const label = relative(process.cwd(), root) || '.';
  const mode = detectMode(root);
  const oldVersion = mode === 'upgrade' ? readVersion(root) : '';
  const newVersion = readVersion(PACKAGE_ROOT);

  const plan = buildPlan({
    packageRoot: PACKAGE_ROOT,
    target: root,
    mode,
    fingerprints: loadFingerprints(PACKAGE_ROOT),
  });

  if (mode === 'upgrade') {
    console.log(`\n  ${label} is an existing Wren project${oldVersion ? ` (version ${oldVersion})` : ''}.`);
    console.log(`  Upgrading to ${newVersion || 'this version'}. No first-run questions; research-config.yml is not touched.\n`);
  } else if (mode === 'existing') {
    console.log(`\n  ${label} already has files in it but no research-config.yml.`);
    console.log('  Installing Wren into it. Files that clash with Wren files are kept; the new version goes beside them as <name>.new.\n');
  }

  if (mode === 'fresh') {
    if (DRY_RUN) {
      console.log(`\n  Dry run: would install ${counts(plan).added} files into ${label} and ask the first-run questions. Nothing was changed.\n`);
      rl.close();
      return;
    }
  } else {
    plan.renderedKept = previewRenderedKept(root, plan);
    console.log(previewText(plan, label));
    const blocked = blockers(plan);
    if (DRY_RUN) {
      console.log('\n  Dry run: nothing was changed.\n');
      rl.close();
      return;
    }
    if (blocked.length) {
      console.error('\n  Nothing was changed. Fix these, then run the command again:');
      for (const b of blocked) console.error(`    ${b.dest}: ${b.reason}`);
      console.error('');
      rl.close();
      process.exit(1);
    }
    if (!(await askYesNo('\n  Go ahead?', true))) {
      console.log('  Aborted. Nothing was changed.\n');
      rl.close();
      process.exit(1);
    }
  }

  // The renderer needs PyYAML. Setup would install it later; the steps below need it now.
  if (mode !== 'fresh' && !ensurePyYaml()) {
    console.error('\n  PyYAML is required and could not be installed automatically. Install it, then re-run:');
    console.error('    python3 -m pip install pyyaml\n');
    rl.close();
    process.exit(1);
  }

  // Before the new templates replace the old ones, record which rendered files
  // (CLAUDE.md, .mcp.json, ...) the researcher has not edited. Needs the new renderer
  // run against the project as it is now; it writes only the state file.
  if (mode === 'upgrade') {
    try {
      runPackageScript('render_templates.py', root, ['--baseline-only']);
    } catch {
      console.log('  Could not record which rendered files are unedited (see above). Any rendered file that');
      console.log('  differs from a fresh render will be kept, with the new version beside it as <name>.new.');
    }
  }

  // Copy the kit into the target before prompting, so setup.sh + the renderer
  // are present to run.
  console.log(`\n  Copying Wren into ${label} …`);
  const { failed } = applyPlan({ packageRoot: PACKAGE_ROOT, target: root, plan });
  if (failed) {
    console.error(`\n  Stopped: could not write ${failed.dest}\n    ${failed.error}`);
    if (mode !== 'fresh') {
      const rec = writeRecord({ target: root, plan, oldVersion, newVersion, failed });
      console.error(`  What was done before the failure is in ${rec}. Setup was not run.\n`);
    }
    rl.close();
    process.exit(1);
  }

  // Initialise a git repo so the project is version-controlled from the start,
  // and so any tool that consults `.gitignore` (e.g. the scrub check) behaves
  // correctly. Skip when the folder already is one, or sits inside one (an upgrade
  // must not create a nested repository). Tolerate git being absent — it must never block setup.
  if (!existsSync(resolve(root, '.git')) && !(mode !== 'fresh' && insideGitWorkTree(root))) {
    try {
      execFileSync('git', ['init', '--quiet'], { cwd: root, stdio: 'ignore' });
    } catch {
      /* git not installed — fine, the project just isn't a repo yet */
    }
  }

  if (mode !== 'upgrade') await writeFirstRunConfig(root);
  rl.close();

  console.log(mode === 'upgrade'
    ? '\n  Running setup (render + hooks + verify)…\n'
    : '\n  Wrote research-config.yml. Running setup (render + hooks + verify)…\n');
  let setupFailed = false;
  try {
    if (mode === 'fresh') {
      // setup.sh ensures PyYAML, renders templates, installs hooks, and verifies.
      execFileSync('bash', [resolve(root, 'setup.sh')], { stdio: 'inherit', cwd: root });
    } else {
      // The project's own setup.sh and scripts/setup/ may be old copies the researcher kept,
      // and an old renderer would overwrite hand edits. Run this package's code on the project.
      console.log('→ Rendering templates…');
      runPackageScript('render_templates.py', root);
      console.log('→ Installing hooks…');
      runPackageScript('install_hooks.py', root);
      console.log('→ Verifying…');
      runPackageScript('verify_install.py', root);
    }
  } catch (e) {
    setupFailed = true;
  }

  // Rendered files the renderer kept because they were edited leave a <name>.new beside them.
  let renderedKept = [];
  try {
    const state = JSON.parse(readFileSync(resolve(root, '.claude/wren-state.json'), 'utf8'));
    renderedKept = (state.kept || [])
      .map((p) => ({ path: p, newPath: (state.new_files || {})[p] || `${p}.new` }))
      .filter((k) => existsSync(resolve(root, k.newPath)));
  } catch {
    /* no state file (setup failed early): nothing to report */
  }

  if (mode !== 'fresh') {
    const rec = writeRecord({ target: root, plan, oldVersion, newVersion, renderedKept });
    console.log(closingNotes(plan, renderedKept));
    console.log(`\n  A record of what was done is in ${rec}.`);
  }
  if (setupFailed) {
    console.error('\n  Setup step failed. See the message above; fix and re-run ./setup.sh.');
    process.exit(1);
  }

  const cdHint = relative(process.cwd(), root) || '.';
  console.log(
    mode === 'upgrade'
      ? `\n  Upgrade done. Open the project in Claude Code:\n    cd ${cdHint}\n`
      : `\n  Done. Open the project in Claude Code:\n    cd ${cdHint}\n` +
        `  then run:  /setup wren   (a guided tour + your first paper)\n` +
        `  or:        /paper         (jump straight in)\n`
  );
}

main().catch((e) => {
  console.error(e && e.code === undefined && e.message ? `\n  ${e.message}\n` : e);
  rl.close();
  process.exit(1);
});
