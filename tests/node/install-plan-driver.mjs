// Test driver for bin/install-plan.mjs. Reads one JSON spec from argv[2]:
//   { cmd: 'plan' | 'apply', packageRoot, target, fingerprints }
// and prints the resulting plan (and the record path, for 'apply') as JSON.
import { readFileSync } from 'node:fs';
import {
  detectMode, buildPlan, applyPlan, writeRecord, counts, previewText, closingNotes,
} from '../../bin/install-plan.mjs';

const spec = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const mode = detectMode(spec.target);
const plan = buildPlan({
  packageRoot: spec.packageRoot, target: spec.target, mode, fingerprints: spec.fingerprints || {},
});
const out = { mode, plan, counts: counts(plan), preview: previewText(plan), closing: closingNotes(plan) };
if (spec.cmd === 'apply') {
  applyPlan({ packageRoot: spec.packageRoot, target: spec.target, plan });
  if (mode !== 'fresh') {
    out.record = writeRecord({
      target: spec.target, plan, oldVersion: '0.1.0', newVersion: '0.2.0',
    });
  }
}
console.log(JSON.stringify(out));
