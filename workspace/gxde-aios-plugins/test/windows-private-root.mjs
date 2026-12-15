// Run with the official Windows Node: node.exe test/windows-private-root.mjs <owned-qa-parent>
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { existsSync, writeFileSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, readdir, realpath, rm, symlink, unlink } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { reserveRoot, samePath, sealWindowsRoot } from './managed-host-lifecycle.mjs';

assert.equal(process.platform, 'win32');
assert.ok(process.argv[2], 'Supply a private local QA parent');
const parent = resolve(process.argv[2]);
assert.ok(/^[A-Za-z]:\\/.test(parent) && samePath(await realpath(parent), parent));
const runtime = { root: dirname(process.execPath), node: process.execPath };
const fixture = await mkdtemp(join(parent, 'windows-private-root-'));
const refused = { code: 'private-windows-acl-failed' };
try {
  const root = join(fixture, "owner's [probe]"), runId = randomUUID();
  const marker = join(root, '.managed-host-lifecycle-owner.json');
  await reserveRoot(root, runtime, runId);
  assert.equal(JSON.parse(await readFile(marker, 'utf8')).runId, runId);
  const before = await readdir(root);
  await assert.rejects(reserveRoot(root, runtime, randomUUID()), { code: 'probe-root-must-not-exist' });
  assert.deepEqual(await readdir(root), before);
  await sealWindowsRoot(root, runtime.node, false);
  assert.equal(JSON.parse(await readFile(marker, 'utf8')).runId, runId);

  // A child inherits the right SID and FullControl but is not a protected, explicit grant.
  // A console reopen must refuse it, not silently replace its ACL.
  const inherited = join(root, 'inherited');
  await mkdir(inherited);
  await assert.rejects(sealWindowsRoot(inherited, runtime.node, false), refused);
  await assert.rejects(sealWindowsRoot(inherited, runtime.node, false), refused);

  const occupied = join(fixture, 'occupied');
  await mkdir(occupied);
  await assert.rejects(reserveRoot(occupied, runtime, randomUUID()), { code: 'probe-root-must-not-exist' });
  assert.deepEqual(await readdir(occupied), []);
  const contested = join(fixture, 'contested');
  const sentinel = join(contested, 'other-entry');
  await assert.rejects(reserveRoot(contested, runtime, randomUUID(), step => {
    if (step === 'seal-windows-acl') writeFileSync(sentinel, 'keep', { flag: 'wx' });
  }), refused);
  assert.equal(await readFile(sentinel, 'utf8'), 'keep');
  assert.equal(existsSync(join(contested, '.managed-host-lifecycle-owner.json')), false);

  const alias = join(fixture, 'junction');
  await symlink(occupied, alias, 'junction');
  try {
    await assert.rejects(reserveRoot(alias, runtime, randomUUID()), { code: 'probe-root-must-not-exist' });
    await assert.rejects(reserveRoot(join(alias, 'child'), runtime, randomUUID()), { code: 'canonical-probe-parent-required' });
    assert.deepEqual(await readdir(occupied), []);
  } finally {
    await unlink(alias);
  }
  console.log('Windows private root: sealed, reopened, refused inherited ACL, existing roots, concurrent entry and junctions');
} finally {
  await rm(fixture, { recursive: true, force: true });
}
