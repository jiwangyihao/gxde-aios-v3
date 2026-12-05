import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { lstat, mkdir, mkdtemp, readFile, realpath, rm, symlink, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { test } from 'node:test';
import { fileSha256 } from '../scripts/host-preparation.mjs';
import { copyInstalledDependencies, inspectInstalledInput } from '../scripts/installed-host-input.mjs';

// Receipt/graph fixtures only. No package manager, provider, Host, or Windows program is run.
const hash = value => createHash('sha256').update(value).digest('hex');
const executable = await realpath(process.execPath), executableHash = await fileSha256(executable);
async function put(path, text) { await mkdir(join(path, '..'), { recursive: true }); await writeFile(path, text); }
async function fixture(t) {
  const base = await realpath(await mkdtemp(join(tmpdir(), 'installed-input-')));
  t.after(() => rm(base, { recursive: true, force: true }));
  const candidateRoot = join(base, 'candidate'), installedSource = join(base, 'prior-source'), state = join(base, 'new-state');
  const priorState = join(base, 'prior-state'), output = join(base, 'new-output');
  const manifest = JSON.stringify({ name: 'host-input-fixture', packageManager: 'bun@1.3.14',
    dependencies: { node: process.versions.node, dep: '1.2.3', widget: 'workspace:*' } });
  const widget = { name: 'widget', version: '0.1.0', main: './dist/index.js' };
  const omitted = { name: 'omitted', version: '0.1.0' };
  for (const root of [candidateRoot, installedSource]) {
    await put(join(root, 'package.json'), manifest);
    await put(join(root, 'bun.lock'), 'unchanged production lock fixture');
    await put(join(root, 'bunfig.toml'), '[install]\nlinker="hoisted"\n');
    await put(join(root, 'packages/widget/package.json'), JSON.stringify(widget));
    await put(join(root, 'packages/widget/dist/index.js'), 'export const value = "approved workspace bytes";\n');
    await put(join(root, 'packages/omitted/package.json'), JSON.stringify(omitted));
  }
  const modules = join(installedSource, 'node_modules');
  await put(join(modules, 'node/package.json'), JSON.stringify({ name: 'node', version: process.versions.node }));
  await put(join(modules, 'dep/package.json'), JSON.stringify({ name: 'dep', version: '1.2.3', main: 'index.js' }));
  await put(join(modules, 'dep/index.js'), 'dependency bytes');
  await symlink(join(installedSource, 'packages/widget'), join(modules, 'widget'), 'junction');
  await symlink(join(installedSource, 'packages/omitted'), join(modules, 'omitted'), 'junction');
  await symlink(join(modules, 'dep'), join(modules, 'dep-alias'), 'junction');
  const receipt = { kind: 'gxde-native-windows-host-preparation', status: 'failed', ok: false,
    source: installedSource, output: join(base, 'prior-output'), platform: process.platform, arch: process.arch,
    nodeVersion: process.versions.node, nodeAbi: process.versions.modules, nodeExecutable: executable,
    nodeSha256: executableHash, bunExecutable: executable, bunSha256: executableHash, bunVersion: '1.3.14',
    manifestSha256: hash(manifest), lockSha256: hash('unchanged production lock fixture'),
    steps: [{ name: 'install', binary: executable, cwd: installedSource,
      args: ['install', '--production', '--frozen-lockfile', '--backend=copyfile'], spawned: true, exitObserved: true,
      exit: 0, signal: null, close: { code: 0, signal: null }, timedOut: false, aborted: false, termination: null }] };
  const receiptPath = join(priorState, 'result.json');
  const saveReceipt = async () => { const bytes = JSON.stringify(receipt); await put(receiptPath, bytes); return hash(bytes); };
  const receiptSha256 = await saveReceipt();
  const options = { candidateRoot, installedSource, receiptPath, receiptSha256, output, state };
  const workspaces = [{ path: 'packages/widget', manifest: widget, files: new Set(['dist']) },
    { path: 'packages/omitted', manifest: omitted, files: null }];
  return { base, options, receipt, saveReceipt, modules, workspaces };
}

test('validated installed inputs materialize independently without writing the prior source or receipt', async t => {
  const f = await fixture(t), beforeReceipt = await readFile(f.options.receiptPath);
  const input = await inspectInstalledInput(f.options), stage = join(f.base, 'stage');
  await mkdir(stage);
  await copyInstalledDependencies(input, stage, f.workspaces);
  assert.equal(existsSync(join(stage, 'node_modules/omitted')), false);
  for (const name of ['widget', 'dep-alias']) assert.equal((await lstat(join(stage, 'node_modules', name))).isSymbolicLink(), false);
  const cloned = join(stage, 'node_modules/dep/index.js');
  await writeFile(cloned, 'new payload-only modification');
  await writeFile(join(stage, 'node_modules/dep/new-file'), 'new payload-only entry');
  assert.equal(await readFile(join(f.modules, 'dep/index.js'), 'utf8'), 'dependency bytes');
  assert.equal(await readFile(join(f.modules, 'dep-alias/index.js'), 'utf8'), 'dependency bytes');
  assert.equal(existsSync(join(f.modules, 'dep/new-file')), false);
  assert.equal(await readFile(join(stage, 'node_modules/dep-alias/index.js'), 'utf8'), 'dependency bytes');
  assert.equal(await readFile(join(stage, 'node_modules/widget/dist/index.js'), 'utf8'), 'export const value = "approved workspace bytes";\n');
  assert.deepEqual(await readFile(f.options.receiptPath), beforeReceipt);
  assert.equal(existsSync(f.options.output), false);
  assert.equal(existsSync(f.options.state), false);
});

test('a supplied receipt digest cannot authorize different receipt bytes', async t => {
  const f = await fixture(t);
  await assert.rejects(inspectInstalledInput({ ...f.options, receiptSha256: '0'.repeat(64) }), /receipt identity mismatch/);
  assert.equal(existsSync(f.options.output), false);
});

test('failed, unobserved or non-frozen installs cannot be reused', async t => {
  for (const [label, change] of [
    ['nonzero', row => { row.exit = 1; row.close.code = 1; }],
    ['no actual exit', row => { row.exitObserved = false; }],
    ['deadline', row => { row.timedOut = true; }],
    ['signal', row => { row.signal = 'SIGTERM'; }],
    ['not frozen', row => { row.args = ['install', '--production', '--backend=copyfile']; }],
  ]) await t.test(label, async t => {
    const f = await fixture(t); change(f.receipt.steps[0]);
    const receiptSha256 = await f.saveReceipt();
    await assert.rejects(inspectInstalledInput({ ...f.options, receiptSha256 }), /successful frozen production install/);
    assert.equal(existsSync(f.options.output), false);
  });
});

test('wrong lock, tool version and overlapping outputs are refused without modifying source data', async t => {
  for (const label of ['lock', 'tool-version', 'output-in-source']) await t.test(label, async t => {
    const f = await fixture(t);
    let options = f.options;
    if (label === 'lock') await writeFile(join(f.options.installedSource, 'bun.lock'), 'different source lock');
    if (label === 'tool-version') { f.receipt.nodeVersion = '0.0.0'; options = { ...options, receiptSha256: await f.saveReceipt() }; }
    if (label === 'output-in-source') options = { ...options, output: join(f.options.installedSource, 'new-output') };
    await assert.rejects(inspectInstalledInput(options), /identity mismatch|toolchain|overlap/);
    assert.equal(existsSync(options.output), false);
  });
});

test('workspace runtime mismatches and escaping dependency links are rejected before publication', async t => {
  for (const label of ['runtime-bytes', 'external-link']) await t.test(label, async t => {
    const f = await fixture(t), stage = join(f.base, 'stage');
    const input = await inspectInstalledInput(f.options);
    await mkdir(stage);
    if (label === 'runtime-bytes') await writeFile(join(f.options.installedSource, 'packages/widget/dist/index.js'), 'modified workspace');
    else {
      const outside = join(f.base, 'outside');
      await mkdir(outside); await writeFile(join(outside, 'sentinel'), 'outside data');
      await symlink(outside, join(f.modules, 'escape'), 'junction');
    }
    await assert.rejects(copyInstalledDependencies(input, stage, f.workspaces), /runtime bytes differ|leaves its approved source/);
    assert.equal(existsSync(f.options.output), false);
    if (label === 'external-link') assert.equal(await readFile(join(f.base, 'outside/sentinel'), 'utf8'), 'outside data');
  });
});
