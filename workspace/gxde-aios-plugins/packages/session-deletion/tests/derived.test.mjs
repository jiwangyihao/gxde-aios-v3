// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Actual upstream storage/cache services, no doubles.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import { fixture, snapshot } from './fixture.mjs';
const qa = process.env.GXDE_DELETION_QA_ROOT;
if (!qa) throw new Error('GXDE_DELETION_QA_ROOT must name a new private QA directory.');
await mkdir(qa, { recursive: true });

test('success purges workspace, checkpoint and search owners; detach and cold reopen cannot resurrect', { timeout: 10000 }, async t => {
  const root = await mkdtemp(join(qa, 'derived-'));
  let f = await fixture(root, { http: true, derived: true });
  t.after(() => f.close());
  const idle = await f.ctx.agents.create({ sessionId: 'erase', meta: { cwd: root } });
  const keep = await f.ctx.agents.create({ sessionId: 'keep', meta: { cwd: root } });
  idle.agent.session.append('model/selection', { provider: 'synthetic', model: 'private-erase' });
  keep.agent.session.append('model/selection', { provider: 'synthetic', model: 'private-keep' });
  const workspace = await f.ctx.workspaceRegistry.create(root, 'synthetic');
  await workspace.attachSession('erase');
  await workspace.attachSession('keep');
  await f.ctx.workspaceRegistry.pinSession('erase');
  await f.ctx.sessionProjectionCache.write(idle.agent.session);
  await f.ctx.sessionProjectionCache.write(keep.agent.session);
  const eraseHeader = idle.agent.session.header;
  assert.ok(f.ctx.sessionProjectionCache.cachedSnapshot(eraseHeader));
  await f.ctx.sessionQuery.searchSessions({ query: 'private' });
  const beforeKeep = await snapshot(f.ctx, 'keep');
  const beforeCheckpoint = f.ctx.sessionProjectionCache.cachedSnapshot(keep.agent.session.header);
  const response = await fetch(f.origin + '/dsh-go/v1/sessions/delete', {
    method: 'POST', headers: { cookie: f.cookie, 'content-type': 'application/json' }, body: JSON.stringify({ sessionId: 'erase' }),
  });
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { deleted: true, sessionId: 'erase' });
  assert.deepEqual(workspace.sessionIds, ['keep']);
  assert.equal(f.ctx.workspaceRegistry.pinnedSessionIds.includes('erase'), false);
  assert.equal(await f.ctx.workspaceRegistry.sessionKnown('erase'), false);
  assert.equal(f.ctx.sessionProjectionCache.cachedSnapshot(eraseHeader), undefined);
  // A late observer still holding a pre-deletion Session cannot republish its checkpoint.
  await f.ctx.sessionProjectionCache.write(idle.agent.session);
  assert.equal(f.ctx.sessionProjectionCache.cachedSnapshot(eraseHeader), undefined);
  const db = new DatabaseSync(join(root, 'search.sqlite'), { readOnly: true });
  try {
    assert.equal(db.prepare('SELECT count(*) AS n FROM persisted_sessions WHERE id = ?').get('erase').n, 0);
    assert.equal(db.prepare('SELECT count(*) AS n FROM persisted_docs WHERE session_id = ?').get('erase').n, 0);
  } finally { db.close(); }
  assert.deepEqual(await snapshot(f.ctx, 'keep'), beforeKeep);
  assert.deepEqual(f.ctx.sessionProjectionCache.cachedSnapshot(keep.agent.session.header), beforeCheckpoint);
  await keep.dispose();
  await f.close();
  f = await fixture(root, { derived: true });
  assert.equal(await f.ctx.sessionPersistence.stat('erase'), undefined);
  assert.deepEqual(f.ctx.workspaceRegistry.list()[0].sessionIds, ['keep']);
  assert.equal(f.ctx.sessionProjectionCache.cachedSnapshot(eraseHeader), undefined);
  assert.deepEqual(await snapshot(f.ctx, 'keep'), beforeKeep);
});

test('a real pristine cache owner causes pre-mutation capability and operation refusal', { timeout: 10000 }, async t => {
  const pristine = process.env.GXDE_DELETION_PRISTINE_CACHE;
  if (!pristine) throw new Error('GXDE_DELETION_PRISTINE_CACHE must identify the verified pristine official 0.2.2-rc.1 module.');
  const { default: originalCache } = await import(pathToFileURL(pristine).href);
  const root = await mkdtemp(join(qa, 'fail-closed-'));
  const f = await fixture(root, { http: true, derived: true, projectionPlugin: originalCache });
  t.after(() => f.close());
  const idle = await f.ctx.agents.create({ sessionId: 'unpatched', meta: { cwd: root } });
  await f.ctx.sessionPersistence.flush();
  const before = await snapshot(f.ctx, 'unpatched');
  const cap = await fetch(f.origin + '/dsh-go/v1/sessions/deletion', { headers: { cookie: f.cookie } });
  assert.deepEqual(await cap.json(), { version: 1, supported: false });
  const receipt = await f.ctx.agentLoop.deleteSession('unpatched');
  assert.equal(receipt.error.code, 'unavailable');
  assert.equal(f.ctx.agents.get('unpatched'), idle.agent);
  assert.deepEqual(await snapshot(f.ctx, 'unpatched'), before);
  idle.agent.session.append('model/selection', { provider: 'synthetic', model: 'owner-continued' });
  await f.ctx.sessionPersistence.flush();
  assert.equal((await snapshot(f.ctx, 'unpatched')).events.at(-1).data.model, 'owner-continued');
});
