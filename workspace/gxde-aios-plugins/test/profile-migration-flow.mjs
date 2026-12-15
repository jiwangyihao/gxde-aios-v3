// testNode supplies a private HOME, DSH_HOME and cwd. No live host, session or model is required.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { composeEntries, initProfile, loadProfileDirectory, PROFILE_PATCH_FILENAME, resolveProfileDir } from '@deepseek-ai/dsh-app-boot';

assert.equal(process.env.DSH_HOME, join(process.cwd(), 'dsh'));
const source = join(process.cwd(), 'profiles.json');
const existing = resolveProfileDir('existing');
initProfile(existing, []);
const saved = join(existing, PROFILE_PATCH_FILENAME);
writeFileSync(saved, '# user setting\n[]\n');
const profiles = [
  { name:'reader', sandbox:'read-only' },
  { name:'container', sandbox:'docker' },
  { name:'ordinary' },
  { name:'writer', sandbox:'workspace-write' },
  { name:'existing', sandbox:false },
];
writeFileSync(source, JSON.stringify({ profiles }));
const cli = fileURLToPath(new URL('../scripts/legacy-migrate.mjs', import.meta.url));
const run = spawnSync(process.execPath, [cli, 'profile', 'import', source], {encoding:'utf8', timeout:14000});
assert.equal(run.status, 3, run.stderr);
const report = JSON.parse(run.stdout);
assert.equal(existsSync(resolveProfileDir('container')), false);
assert.equal(readFileSync(saved, 'utf8'), '# user setting\n[]\n');
const anchor = fileURLToPath(import.meta.resolve('@deepseek-ai/dsh/package.json'));
for (const {name, sandbox} of [profiles[0], profiles[2], profiles[3]]) {
  const dir = resolveProfileDir(name);
  if (report.skipped.some(row => row.name === name && row.reason === 'equivalent-sandbox-unavailable')) {
    assert.ok(sandbox);
    assert.equal(existsSync(dir), false);
    continue;
  }
  const loaded = loadProfileDirectory('dsh', dir, anchor);
  assert.deepEqual(loaded.skippedBundles, []);
  if (!sandbox) { assert.deepEqual(loaded.patches, []); continue; }
  const rows = composeEntries([...loaded.layers.map(layer => layer.patches), loaded.patches]);
  const row = id => rows.find(entry => entry.id === id);
  assert.equal(row('sandbox').name, '@deepseek-ai/dsh-sandbox-local');
  assert.equal(row('sandbox-policy').config.mode, sandbox);
  assert.equal(row('permission').config.defaultPreset, sandbox);
  assert.equal(row('approval').config.policy, 'ask');
  assert.deepEqual(row('permission').config.presets, { [sandbox]:{ sandbox, approval:'ask' } });
}
console.log(JSON.stringify(report));
