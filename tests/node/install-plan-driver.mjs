// Test driver for bin/install-plan.mjs. Reads one JSON spec from argv[2]:
//   { cmd: 'plan' | 'apply', packageRoot, target, fingerprints }
// and prints the resulting plan (and the record path, for 'apply') as JSON.
import { readFileSync, unlinkSync } from 'node:fs';
import { join } from 'node:path';
import {
  detectMode, buildPlan, applyPlan, writeRecord, counts, previewText, closingNotes, blockers,
} from '../../bin/install-plan.mjs';

const spec = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const mode = detectMode(spec.target);
const plan = buildPlan({
  packageRoot: spec.packageRoot, target: spec.target, mode, fingerprints: spec.fingerprints || {},
});
const out = {
  mode, plan, counts: counts(plan), preview: previewText(plan), closing: closingNotes(plan),
  blockers: blockers(plan),
};
if (spec.cmd === 'apply') {
  // `removeSrc` deletes a package file after planning, to make the copy fail part-way.
  if (spec.removeSrc) unlinkSync(join(spec.packageRoot, spec.removeSrc));
  const { failed } = applyPlan({ packageRoot: spec.packageRoot, target: spec.target, plan });
  out.failed = failed;
  if (mode !== 'fresh') {
    out.record = writeRecord({
      target: spec.target, plan, oldVersion: '0.1.0', newVersion: '0.2.0', failed,
    });
  }
}
console.log(JSON.stringify(out));
