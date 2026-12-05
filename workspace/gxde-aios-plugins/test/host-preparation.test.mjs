import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileSha256, openPreparationAttempt, runPreparationStep } from '../scripts/host-preparation.mjs';

const hash = bytes => createHash('sha256').update(bytes).digest('hex');
async function fixture(t) {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'host-preparation-')));
  t.after(() => rm(root, { recursive: true, force: true }));
  const source = join(root, 'new-source'), oldSource = join(root, 'old-source'), oldState = join(root, 'old-state');
  for (const path of [source, oldSource, oldState, join(oldState, 'bun-cache'), join(oldState, 'npm-cache'), join(oldSource, 'node_modules')]) await mkdir(path, { recursive: true });
  const manifest = '{"name":"receipt-fixture"}\n', lock = 'receipt fixture: unchanged frozen lock\n';
  for (const path of [source, oldSource]) {
    await writeFile(join(path, 'package.json'), manifest);
    await writeFile(join(path, 'bun.lock'), lock);
  }
  await writeFile(join(oldSource, 'node_modules', 'partial'), 'Prior partial installation: must not be used.');
  await writeFile(join(oldState, 'install.log'), 'Preserved original failure bytes.\n');
  // Receipt identity fixture only; process.execPath supplies real isolated child processes below.
  const node = await realpath(process.execPath);
  const binding = { platform: process.platform, arch: process.arch, nodeVersion: process.versions.node,
    nodeAbi: process.versions.modules, nodeExecutable: node, bunVersion: '1.3.14', bunExecutable: node,
    source, output: join(root, 'new-output'), manifestSha256: hash(manifest), lockSha256: hash(lock) };
  const prior = { ...binding, kind: 'gxde-native-windows-host-preparation', ok: false, source: oldSource,
    output: join(root, 'old-output'), steps: [{ name: 'install', binary: node, exit: null, signal: null }] };
  const previousPath = join(oldState, 'result.json');
  const previousBytes = JSON.stringify(prior, null, 2) + '\n';
  await writeFile(previousPath, previousBytes);
  return { root, source, oldSource, oldState, binding, prior, previousPath, previousBytes };
}
const env = () => ({ ...(process.env.SystemRoot ? { SystemRoot: process.env.SystemRoot } : {}) });

 test('explicit matching cache reuse keeps prior logs and rejects the prior partial installation', async t => {
  const f = await fixture(t), state = join(f.root, 'new-state');
  const attempt = await openPreparationAttempt(state, f.binding, f.oldState);
  assert.deepEqual(attempt.caches, { 'bun-cache': join(f.oldState, 'bun-cache'), 'npm-cache': join(f.oldState, 'npm-cache') });
  assert.equal(attempt.receipt.previous.sha256, hash(f.previousBytes));
  assert.equal(attempt.receipt.previous.sourceInstallationReused, false);
  assert.equal(attempt.receipt.previous.outputReused, false);
  assert.equal(existsSync(join(f.source, 'node_modules')), false);
  assert.equal(await readFile(f.previousPath, 'utf8'), f.previousBytes);
  assert.equal(await readFile(join(f.oldState, 'install.log'), 'utf8'), 'Preserved original failure bytes.\n');
  assert.equal(await readFile(join(f.oldSource, 'node_modules', 'partial'), 'utf8'), 'Prior partial installation: must not be used.');
});

test('cache reuse rejects mismatching manifest, lock and tool identities without creating new state', async t => {
  for (const field of ['platform', 'arch', 'nodeVersion', 'nodeAbi', 'bunVersion', 'manifestSha256', 'lockSha256', 'nodeExecutable', 'bunExecutable']) {
    await t.test(field, async t => {
      const f = await fixture(t), state = join(f.root, 'refused-state');
      const changed = { ...f.binding, [field]: 'different-identity' };
      if (field.endsWith('Executable')) { changed[field] = join(f.root, 'different-tool'); await writeFile(changed[field], 'Not the selected executable.'); }
      await assert.rejects(openPreparationAttempt(state, changed, f.oldState), /identity mismatch|executable changed/);
      assert.equal(existsSync(state), false);
      assert.equal(await readFile(f.previousPath, 'utf8'), f.previousBytes);
    });
  }
});

test('receipt tool digests and prior source bytes cannot change during cache reuse', async t => {
  for (const field of ['nodeSha256', 'bunSha256']) await t.test(field, async t => {
    const f = await fixture(t), state = join(f.root, 'refused-state');
    await writeFile(f.previousPath, JSON.stringify({ ...f.prior, [field]: 'original-tool-digest' }));
    await assert.rejects(openPreparationAttempt(state, { ...f.binding, [field]: 'different-tool-digest' }, f.oldState), /tool bytes changed/);
    assert.equal(existsSync(state), false);
  });
  const f = await fixture(t), state = join(f.root, 'changed-source-state');
  await writeFile(join(f.oldSource, 'bun.lock'), 'changed since the original receipt');
  await assert.rejects(openPreparationAttempt(state, f.binding, f.oldState), /Previous source identity changed/);
  assert.equal(existsSync(state), false);
});

test('existing state, node_modules and output are never accepted for continuation', async t => {
  for (const target of ['state', 'node_modules', 'output']) await t.test(target, async t => {
    const f = await fixture(t), state = join(f.root, 'new-state');
    const path = target === 'state' ? state : target === 'output' ? f.binding.output : join(f.source, 'node_modules');
    await mkdir(path);
    await writeFile(join(path, 'keep'), 'Do not replace');
    await assert.rejects(openPreparationAttempt(state, f.binding, f.oldState), /requires an absent path/);
    assert.equal(await readFile(join(path, 'keep'), 'utf8'), 'Do not replace');
  });
});

test('completed or still-running receipts do not authorize reuse', async t => {
  for (const change of [{ ok: true }, { status: 'running' }, { kind: 'unrelated-program' }]) await t.test(JSON.stringify(change), async t => {
    const f = await fixture(t);
    await writeFile(f.previousPath, JSON.stringify({ ...f.prior, ...change }));
    await assert.rejects(openPreparationAttempt(join(f.root, 'new-state'), f.binding, f.oldState), /failed preparation receipt/);
  });
});

test('normal child exit preserves separate raw stdout and stderr', async t => {
  const f = await fixture(t), attempt = await openPreparationAttempt(join(f.root, 'state'), f.binding);
  const row = await runPreparationStep(attempt, 'normal', process.execPath,
    ['-e', 'process.stdout.write("native stdout\\n"); process.stderr.write("native stderr\\n")'],
    { cwd: f.source, env: env(), timeoutMs: 2000 });
  assert.equal(row.exit, 0);
  assert.equal(row.signal, null);
  assert.equal(row.spawnError, null);
  assert.equal(row.timedOut, false);
  assert.equal(row.termination, null);
  assert.equal(await readFile(row.stdout, 'utf8'), 'native stdout\n');
  assert.equal(await readFile(row.stderr, 'utf8'), 'native stderr\n');
});

test('a child-owned nonzero exit is not reported as parent timeout', async t => {
  const f = await fixture(t), attempt = await openPreparationAttempt(join(f.root, 'state'), f.binding);
  await assert.rejects(runPreparationStep(attempt, 'nonzero', process.execPath,
    ['-e', 'process.stdout.write("before failure\\n"); process.stderr.write("child diagnostic\\n"); process.exitCode=23'],
    { cwd: f.source, env: env(), timeoutMs: 2000 }), { code: 'STEP_FAILED' });
  const row = attempt.receipt.steps[0], saved = JSON.parse(await readFile(attempt.path, 'utf8')).steps[0];
  assert.equal(row.exit, 23);
  assert.equal(row.signal, null);
  assert.equal(row.timedOut, false);
  assert.equal(row.termination, null);
  assert.equal(saved.exit, 23);
  assert.equal(await readFile(row.stdout, 'utf8'), 'before failure\n');
  assert.equal(await readFile(row.stderr, 'utf8'), 'child diagnostic\n');
});

test('owner deadline is separate from the observed process exit and retains partial logs', async t => {
  const f = await fixture(t), attempt = await openPreparationAttempt(join(f.root, 'state'), f.binding);
  await assert.rejects(runPreparationStep(attempt, 'deadline', process.execPath,
    ['-e', 'process.stdout.write("still running\\n"); setInterval(()=>{},10000)'],
    { cwd: f.source, env: env(), timeoutMs: 400 }), { code: 'STEP_TIMEOUT' });
  const row = attempt.receipt.steps[0];
  assert.equal(row.timedOut, true);
  assert.equal(row.aborted, false);
  assert.equal(row.spawnError, null);
  assert.equal(row.termination.reason, 'deadline');
  assert.equal(row.termination.targetPid, row.pid);
  if (process.platform !== 'win32') { assert.equal(row.exit, null); assert.equal(row.signal, 'SIGTERM'); }
  assert.equal(await readFile(row.stdout, 'utf8'), 'still running\n');
});

test('explicit owner cancellation is not a deadline or fabricated exit code', async t => {
  const f = await fixture(t), attempt = await openPreparationAttempt(join(f.root, 'state'), f.binding);
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 300);
  try {
    await assert.rejects(runPreparationStep(attempt, 'cancelled', process.execPath,
      ['-e', 'setInterval(()=>{},10000)'], { cwd: f.source, env: env(), timeoutMs: 3000, signal: controller.signal }), { code: 'STEP_CANCELLED' });
  } finally { clearTimeout(timer); }
  const row = attempt.receipt.steps[0];
  assert.equal(row.aborted, true);
  assert.equal(row.timedOut, false);
  assert.equal(row.termination.reason, 'owner-cancel');
});

test('spawn failure retains the OS error independently of timeout and child exit', async t => {
  const f = await fixture(t), attempt = await openPreparationAttempt(join(f.root, 'state'), f.binding);
  await assert.rejects(runPreparationStep(attempt, 'missing', join(f.root, 'missing-executable'), [],
    { cwd: f.source, env: env(), timeoutMs: 2000 }), { code: 'ENOENT' });
  const row = attempt.receipt.steps[0];
  assert.equal(row.pid, null);
  assert.equal(row.spawnError.code, 'ENOENT');
  assert.equal(row.timedOut, false);
  assert.equal(row.termination, null);
  assert.equal(await readFile(row.stdout, 'utf8'), '');
  assert.equal(await readFile(row.stderr, 'utf8'), '');
});

test('approved tool bytes are checked before cache reuse', async t => {
  const f = await fixture(t), tool = join(f.root, 'tool identity fixture');
  const bytes = 'This fixture tests identity, not executable behavior.';
  await writeFile(tool, bytes);
  assert.equal(await fileSha256(tool, hash(bytes)), hash(bytes));
  await writeFile(tool, 'different bytes at the same path');
  await assert.rejects(fileSha256(tool, hash(bytes)), /tool SHA-256 mismatch/);
  await assert.rejects(fileSha256(tool, 'not-a-sha256'), /approved lowercase SHA-256/);
});
