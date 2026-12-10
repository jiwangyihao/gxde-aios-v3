// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Real post-unlink SQLite failure followed by SIGKILL and cold recovery.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fork, spawnSync } from 'node:child_process';
import { once } from 'node:events';
const qa = process.env.GXDE_DELETION_QA_ROOT;
if (!qa) throw new Error('GXDE_DELETION_QA_ROOT must name a new private QA directory.');
await mkdir(qa, { recursive: true });

test('post-unlink SQLite failure is unconfirmed; SIGKILL then cold recovery needs no deletion POST', { timeout: 15000 }, async t => {
  const root = await mkdtemp(join(qa, 'recover-crash-'));
  const host = fork(fileURLToPath(new URL('./failure-host.mjs', import.meta.url)), [root], {
    execPath: process.execPath, stdio: ['ignore', 'inherit', 'inherit', 'ipc'],
  });
  const exited = once(host, 'exit');
  t.after(async () => {
    if (host.exitCode === null && host.signalCode === null) host.kill('SIGKILL');
    await exited;
  });
  const [failure] = await Promise.race([once(host, 'message'), exited.then(result => {
    throw new Error('Fault host exited before its real failure receipt: ' + JSON.stringify(result));
  })]);
  assert.equal(failure.state, 'unconfirmed', failure.stack ?? failure.error);
  assert.equal(failure.http.status, 503);
  assert.equal(failure.http.contentType, 'application/json; charset=utf-8');
  assert.equal(failure.http.value.error.code, 'deletion-unconfirmed');
  assert.equal(Object.hasOwn(failure.http.value, 'deleted'), false);
  assert.equal(failure.irreversibleSourceUnlinkObserved, true);
  assert.equal(failure.pendingIntent.phase, 'committed');
  const failurePath = join(root, 'post-unlink-failure.json');
  await writeFile(failurePath, JSON.stringify(failure, null, 2) + '\n');
  host.kill('SIGKILL');
  const [exitCode, signal] = await exited;
  assert.equal(signal, 'SIGKILL');
  const child = spawnSync(process.execPath, [fileURLToPath(new URL('./recovery-reader.mjs', import.meta.url)), root],
    { encoding: 'utf8', timeout: 10000 });
  assert.equal(child.status, 0, child.stderr);
  const cold = JSON.parse(child.stdout);
  const oracle = JSON.parse(await readFile(join(root, 'recovery-oracle.json'), 'utf8'));
  assert.equal(cold.startupRecoveryCompletedBeforeProbe, true);
  assert.equal(cold.sourceAbsent, true);
  assert.equal(cold.pendingIntentAbsent, true);
  assert.deepEqual(cold.unselected, oracle.unselected);
  const record = { fault: 'Independent SQLite BEGIN IMMEDIATE held without data writes',
    ...failure, crash: { exitCode, signal }, cold, childStderr: child.stderr,
    boundary: 'One explicit source-side HTTP deletion; native Qt zero-replay evidence remains independent.' };
  const evidence = join(root, 'failure-and-recovery.json');
  await writeFile(evidence, JSON.stringify(record, null, 2) + '\n');
  t.diagnostic('failure/recovery evidence: ' + evidence);
});
