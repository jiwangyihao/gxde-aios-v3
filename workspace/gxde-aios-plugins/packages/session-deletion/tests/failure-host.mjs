// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Real host and SQLite fault, kept alive for an abrupt process exit.
import assert from 'node:assert/strict';
import { access, readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fixture, snapshot } from './fixture.mjs';
const [root] = process.argv.slice(2);
try {
  const f = await fixture(root, { http: true, derived: true });
  const idle = await f.ctx.agents.create({ sessionId: 'recover-delete', meta: { cwd: root } });
  const keep = await f.ctx.agents.create({ sessionId: 'recover-keep', meta: { cwd: root } });
  idle.agent.session.append('model/selection', { provider: 'synthetic', model: 'private-delete' });
  keep.agent.session.append('model/selection', { provider: 'synthetic', model: 'private-keep' });
  const workspace = await f.ctx.workspaceRegistry.create(root, 'recovery profile');
  await workspace.attachSession(idle.agent.id);
  await workspace.attachSession(keep.agent.id);
  await f.ctx.sessionProjectionCache.write(idle.agent.session);
  await f.ctx.sessionProjectionCache.write(keep.agent.session);
  await idle.dispose();
  await f.ctx.sessionQuery.searchSessions({ query: 'private' });
  const beforeDeleted = await snapshot(f.ctx, 'recover-delete');
  const beforeKeep = await snapshot(f.ctx, 'recover-keep');
  const blocker = new DatabaseSync(join(root, 'search.sqlite'));
  assert.equal(blocker.prepare('PRAGMA application_id').get().application_id, 1146308689);
  assert.equal(blocker.prepare('PRAGMA user_version').get().user_version, 8);
  assert.equal(blocker.prepare('SELECT count(*) AS n FROM persisted_sessions WHERE id = ?').get('recover-delete').n, 1);
  // Hold the OS-backed SQLite writer lock without changing a row. Process death,
  // not a fixture teardown or rollback, will release this connection.
  blocker.exec('BEGIN IMMEDIATE');
  const response = await fetch(f.origin + '/dsh-go/v1/sessions/delete', {
    method: 'POST', headers: { cookie: f.cookie, 'content-type': 'application/json' },
    body: JSON.stringify({ sessionId: 'recover-delete' }),
  });
  const value = await response.json();
  const contentType = response.headers.get('content-type');
  assert.equal(response.status, 503);
  assert.equal(contentType, 'application/json; charset=utf-8');
  assert.equal(value.sessionId, 'recover-delete');
  assert.equal(value.status, 'unconfirmed');
  assert.equal(value.error.code, 'deletion-unconfirmed');
  assert.equal(Object.hasOwn(value, 'deleted'), false);
  await assert.rejects(access(beforeDeleted.stat.location.path), { code: 'ENOENT' });
  assert.equal(await f.ctx.sessionPersistence.stat('recover-delete'), undefined);
  assert.deepEqual(await snapshot(f.ctx, 'recover-keep'), beforeKeep);
  const key = createHash('sha256').update('recover-delete').digest('hex');
  const journalDirectory = join(root, 'sessions', '.session-deletions');
  const intentFilename = key + '.intent.json';
  const receiptFilename = key + '.receipt.json';
  const intentBytes = await readFile(join(journalDirectory, intentFilename), 'utf8');
  const intent = JSON.parse(intentBytes);
  assert.equal(intent.phase, 'committed');
  assert.ok(intent.owners.includes('sessionQuery'));
  await assert.rejects(access(join(journalDirectory, receiptFilename)), { code: 'ENOENT' });
  assert.equal(blocker.prepare('SELECT count(*) AS n FROM persisted_sessions WHERE id = ?').get('recover-delete').n, 1);
  // Exercise authority continuation directly, not a second native/HTTP submission.
  const continuation = await f.ctx.agentLoop.deleteSession('recover-delete');
  assert.equal(continuation.error.code, 'deletion-unconfirmed');
  assert.equal(Object.hasOwn(continuation, 'deleted'), false);
  assert.equal(await readFile(join(journalDirectory, intentFilename), 'utf8'), intentBytes);
  const capability = await fetch(f.origin + '/dsh-go/v1/sessions/deletion', { headers: { cookie: f.cookie } });
  assert.deepEqual(await capability.json(), { version: 1, supported: false });
  const oracle = { deletedId: 'recover-delete', unselectedId: 'recover-keep', unselected: beforeKeep,
    deletedHeader: beforeDeleted.stat.header, sourcePath: beforeDeleted.stat.location.path,
    journalDirectory, intentFilename, receiptFilename };
  await writeFile(join(root, 'recovery-oracle.json'), JSON.stringify(oracle));
  process.send({ state: 'unconfirmed', http: { status: response.status, contentType, value },
    irreversibleSourceUnlinkObserved: true, pendingIntent: intent, directAuthorityContinuation: continuation });
  // The original host, original unselected writer and the genuine lock fault
  // remain alive. The parent kills this process without any clean shutdown.
} catch (error) {
  process.send({ state: 'failed', error: String(error), stack: error.stack });
  process.exit(1);
}
