// Isolated Node subprocess: select the platform branch and inject only owned-directory I/O faults.
// File writes, flushes, closes, atomic replacements and reopening use the real filesystem.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs/promises';
import { syncBuiltinESMExports } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { TodoService } from '../dist/index.js';
import { TodoStorageFailure } from '../dist/storage.js';

const root = process.cwd();
assert.equal(resolve(process.env.HOME), root);
assert.deepEqual(await fs.readdir(root), []);
const platform = Object.getOwnPropertyDescriptor(process, 'platform');
assert.ok(platform && platform.configurable && typeof platform.value === 'string');
const nativePlatform = platform.value;
const originalOpen = fs.open, originalRename = fs.rename;
const services = new Set();
let directory, selectedPlatform, fault = null, trace = [];
const failure = (code, syscall) => Object.assign(new Error('Synthetic filesystem contract failure'), { code, syscall });
const selectPlatform = value => {
  selectedPlatform = value;
  Object.defineProperty(process, 'platform', { ...platform, value });
};
fs.open = async (path, flags, ...args) => {
  const selected = typeof path === 'string' && dirname(path) === directory && flags === 'wx';
  const directoryHandle = path === directory && flags === 'r';
  if (directoryHandle) {
    trace.push('directory-open');
    // A write on the selected Windows branch must not reach the unsupported directory operation.
    if (selectedPlatform === 'win32') throw failure('EPERM', 'open');
    if (fault === 'directory-open') throw failure('EIO', 'open');
  }
  const handle = await originalOpen(path, flags, ...args);
  if (selected) {
    trace.push('file-open');
    const writeFile = handle.writeFile.bind(handle), sync = handle.sync.bind(handle), close = handle.close.bind(handle);
    handle.writeFile = async (...values) => { trace.push('file-write'); return writeFile(...values); };
    handle.sync = async () => {
      trace.push('file-sync');
      if (fault === 'file-sync') throw failure('EPERM', 'fsync');
      return sync();
    };
    handle.close = async () => { trace.push('file-close'); return close(); };
  } else if (directoryHandle) {
    const sync = handle.sync.bind(handle), close = handle.close.bind(handle);
    handle.sync = async () => { trace.push('directory-sync'); return sync(); };
    handle.close = async () => { trace.push('directory-close'); return close(); };
  }
  return handle;
};
fs.rename = async (from, to) => {
  if (typeof from === 'string' && dirname(from) === directory && to === join(directory, 'state.json')) trace.push('state-rename');
  return originalRename(from, to);
};
syncBuiltinESMExports();

async function openCase(label, branch) {
  selectPlatform(branch);
  directory = join(root, label);
  fault = null; trace = [];
  const hostId = 'durability-' + randomUUID();
  const service = await TodoService.open({ dataDir: directory, nativeHostId: hostId });
  services.add(service);
  return { service, hostId, dataDir: directory, file: join(directory, 'state.json') };
}
async function close(service) { await service.close(); services.delete(service); }
async function reopen(row) {
  const service = await TodoService.open({ dataDir: row.dataDir, nativeHostId: row.hostId });
  services.add(service);
  return service;
}
function fileFlushBeforeRename() {
  const synced = trace.indexOf('file-sync'), closed = trace.indexOf('file-close'), renamed = trace.indexOf('state-rename');
  assert.ok(synced >= 0 && closed > synced && renamed > closed, 'The writable file must flush and close before replacement');
}
const report = { nativePlatform, platformSelectionControlled: true, originalWindowsJobReplayed: false };
try {
  {
    const row = await openCase('windows-first-add', 'win32'), text = randomUUID();
    const first = await row.service.addUser(row.service.owner, text);
    assert.equal(typeof first.id, 'string'); assert.notEqual(first.id, '');
    assert.equal(first.text, text); assert.equal(first.revision, 1); assert.equal(first.done, false);
    fileFlushBeforeRename();
    assert.equal(trace.some(step => step.startsWith('directory-')), false);
    assert.deepEqual(JSON.parse(await fs.readFile(row.file, 'utf8')).users, [first]);
    const before = await row.service.readUsers();
    await close(row.service);
    const cold = await reopen(row);
    assert.deepEqual(await cold.readUsers(), before);
    await close(cold);
    report.windowsFirstAdd = { returned: true, revision: 1, done: false, fileFlushedBeforeRename: true,
      directoryFlushAttempted: false, authoritativeFileMatches: true, reopenedSameRecord: true };
  }
  {
    const row = await openCase('windows-file-flush-failure', 'win32');
    const first = await row.service.addUser(row.service.owner, randomUUID());
    const before = await fs.readFile(row.file), snapshot = await row.service.readUsers();
    trace = []; fault = 'file-sync';
    await assert.rejects(row.service.updateUser(first, { done: true }, first.revision), error =>
      error instanceof TodoStorageFailure && error.cause?.code === 'EPERM' && error.cause?.syscall === 'fsync');
    assert.ok(trace.includes('file-sync') && trace.includes('file-close'));
    assert.equal(trace.includes('state-rename'), false);
    assert.deepEqual(await fs.readFile(row.file), before);
    assert.deepEqual(await row.service.readUsers(), snapshot);
    assert.equal((await fs.readdir(row.dataDir)).some(name => name.startsWith('.state-')), false);
    fault = null;
    const completed = await row.service.updateUser(first, { done: true }, first.revision);
    await close(row.service);
    const cold = await reopen(row);
    assert.deepEqual(cold.getUser(completed), completed);
    await close(cold);
    report.fileFlushFailure = { rejected: true, causeCode: 'EPERM', replacementNotReached: true,
      oldFileAndMemoryUnchanged: true, temporaryRemoved: true, laterExplicitMutationAllowed: true };
  }
  {
    const row = await openCase('windows-replacement-failure', 'win32');
    const first = await row.service.addUser(row.service.owner, randomUUID());
    const before = await fs.readFile(row.file), snapshot = await row.service.readUsers();
    const backup = join(root, 'replacement-original.json');
    await originalRename(row.file, backup);
    await fs.mkdir(row.file);
    trace = [];
    try {
      await assert.rejects(row.service.updateUser(first, { done: true }, first.revision), error =>
        error instanceof TodoStorageFailure && typeof error.cause?.code === 'string');
      fileFlushBeforeRename();
      assert.deepEqual(await row.service.readUsers(), snapshot);
      assert.deepEqual(await fs.readFile(backup), before);
      assert.equal((await fs.readdir(row.dataDir)).some(name => name.startsWith('.state-')), false);
    } finally {
      await fs.rm(row.file, { recursive: true });
      await originalRename(backup, row.file);
    }
    assert.deepEqual(await fs.readFile(row.file), before);
    await close(row.service);
    const cold = await reopen(row);
    assert.deepEqual(await cold.readUsers(), snapshot);
    await close(cold);
    report.replacementFailure = { rejected: true, oldFileAndMemoryUnchanged: true, temporaryRemoved: true, reopenedOriginalRecord: true };
  }
  {
    const row = await openCase('nonwindows-post-replacement-failure', 'linux'), text = randomUUID();
    fault = 'directory-open';
    await assert.rejects(row.service.addUser(row.service.owner, text), error =>
      error instanceof TodoStorageFailure && error.cause?.code === 'EIO' && error.cause?.syscall === 'open');
    fileFlushBeforeRename();
    assert.ok(trace.indexOf('directory-open') > trace.indexOf('state-rename'));
    const published = await fs.readFile(row.file), state = JSON.parse(published.toString('utf8'));
    assert.equal(state.users.length, 1);
    assert.equal(state.users[0].text, text); assert.equal(state.users[0].revision, 1); assert.equal(state.users[0].done, false);
    await assert.rejects(async () => row.service.readUsers(), TodoStorageFailure);
    await assert.rejects(row.service.addUser(row.service.owner, randomUUID()), TodoStorageFailure);
    assert.deepEqual(await fs.readFile(row.file), published, 'A poisoned service must not repeat or append writes');
    await close(row.service);
    fault = null;
    const cold = await reopen(row);
    assert.deepEqual((await cold.readUsers()).items, state.users);
    await close(cold);
    report.postReplacementFailure = { rejected: true, causeCode: 'EIO', firstRecordPresentInFinalFile: true,
      noSuccessReceipt: true, liveReadAndWriteBlocked: true, noSecondRecord: true, reopenUsesAuthoritativeFile: true };
  }
  if (nativePlatform !== 'win32') {
    const row = await openCase('native-nonwindows-success', nativePlatform);
    const first = await row.service.addUser(row.service.owner, randomUUID());
    fileFlushBeforeRename();
    assert.ok(trace.indexOf('directory-open') > trace.indexOf('state-rename'));
    assert.ok(trace.indexOf('directory-sync') > trace.indexOf('directory-open'));
    assert.ok(trace.indexOf('directory-close') > trace.indexOf('directory-sync'));
    const before = await row.service.readUsers();
    await close(row.service);
    const cold = await reopen(row);
    assert.deepEqual(await cold.readUsers(), before);
    assert.equal(cold.getUser(first)?.id, first.id);
    await close(cold);
    report.nativeNonWindows = { executed: true, directoryFlushRetained: true, reopenedSameRecord: true };
  } else report.nativeNonWindows = { executed: false, reason: 'not-a-native-nonwindows-process' };
  console.log('GXDE_TODO_DURABILITY ' + JSON.stringify(report));
} finally {
  fs.open = originalOpen; fs.rename = originalRename;
  syncBuiltinESMExports();
  Object.defineProperty(process, 'platform', platform);
  for (const service of services) await service.close();
}
