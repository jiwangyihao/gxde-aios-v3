// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. New process, automatic official-owner recovery only.
import assert from 'node:assert/strict';
import { watch } from 'node:fs';
import { access, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fixture, snapshot } from './fixture.mjs';
const [root] = process.argv.slice(2);
const oracle = JSON.parse(await readFile(join(root, 'recovery-oracle.json'), 'utf8'));
const recovered = Promise.withResolvers();
const watcher = watch(oracle.journalDirectory, (_event, filename) => {
  if (filename?.toString() !== oracle.intentFilename) return;
  access(join(oracle.journalDirectory, oracle.intentFilename)).catch(error => {
    if (error.code === 'ENOENT') recovered.resolve();
    else recovered.reject(error);
  });
});
watcher.on('error', recovered.reject);
const timer = setTimeout(() => recovered.reject(new Error('Automatic cold recovery did not finish.')), 5000);
let f;
try {
  f = await fixture(root, { http: true, derived: true });
  // Observe completion caused by service activation, before even the capability GET.
  await recovered.promise;
  const capabilityResponse = await fetch(f.origin + '/dsh-go/v1/sessions/deletion', { headers: { cookie: f.cookie } });
  const capability = await capabilityResponse.json();
  assert.deepEqual(capability, { version: 1, supported: true });
  assert.equal(await snapshot(f.ctx, oracle.deletedId), undefined);
  const unselected = await snapshot(f.ctx, oracle.unselectedId);
  assert.deepEqual(unselected, oracle.unselected);
  assert.equal(f.ctx.sessionProjectionCache.cachedSnapshot(oracle.deletedHeader), undefined);
  assert.ok(f.ctx.workspaceRegistry.list().every(workspace => !workspace.sessionIds.includes(oracle.deletedId)));
  const db = new DatabaseSync(join(root, 'search.sqlite'), { readOnly: true });
  let indexed;
  try {
    indexed = db.prepare('SELECT count(*) AS n FROM persisted_sessions WHERE id = ?').get(oracle.deletedId).n;
    assert.equal(indexed, 0);
    assert.equal(db.prepare('SELECT count(*) AS n FROM persisted_docs WHERE session_id = ?').get(oracle.deletedId).n, 0);
  } finally { db.close(); }
  const receipt = JSON.parse(await readFile(join(oracle.journalDirectory, oracle.receiptFilename), 'utf8'));
  assert.deepEqual(receipt, { version: 1, phase: 'complete', sessionId: oracle.deletedId });
  await assert.rejects(access(oracle.sourcePath), { code: 'ENOENT' });
  await assert.rejects(access(join(oracle.journalDirectory, oracle.intentFilename)), { code: 'ENOENT' });
  process.stdout.write(JSON.stringify({ startupRecoveryCompletedBeforeProbe: true,
    capability, indexed, receipt, unselected, sourceAbsent: true, pendingIntentAbsent: true }));
} finally {
  clearTimeout(timer);
  watcher.close();
  await f?.close();
}
