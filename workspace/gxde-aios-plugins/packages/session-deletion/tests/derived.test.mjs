// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Actual upstream storage/cache services, no doubles.
// Composition regression: OrderDeletionComposition.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm, symlink } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import { WorkspaceOrderConflictError } from '@deepseek-ai/dsh-workspace';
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

test('permanent deletion invalidates an in-flight move, preserves other members and makes purge retries write-free across cold reopen', { timeout: 10000 }, async t => {
  const root = await mkdtemp(join(qa, 'deletion-order-'));
  const alias = join(root, 'retained-cwd');
  const other = join(root, 'other');
  await mkdir(other);
  await symlink(root, alias, 'junction');
  let f = await fixture(root, { derived: true });
  t.after(() => f.close());
  const idle = await f.ctx.agents.create({ sessionId: 'erase', meta: { cwd: root } });
  const first = await f.ctx.agents.create({ sessionId: 'first', meta: { cwd: root } });
  const last = await f.ctx.agents.create({ sessionId: 'last', meta: { cwd: root } });
  const retained = await f.ctx.agents.create({ sessionId: 'retained', meta: { cwd: alias } });
  const workspace = await f.ctx.workspaceRegistry.create(root, 'deletion-order');
  for (const handle of [idle, first, last, retained]) await workspace.attachSession(handle.agent.session.header.id);
  await f.ctx.sessionPersistence.flush();
  const state = owner => ({ sessionIds: [...owner.sessionIds], orderRevision: owner.orderRevision, updatedAt: owner.updatedAt });
  const before = state(workspace);
  const writes = [];
  const watch = ctx => ctx.on('domain/changed', change => {
    if (change.domain === 'workspace') writes.push(change);
  }, { global: true });
  watch(f.ctx);

  // A different member's cwd can stop matching after attachment. A deletion
  // must not use the ordinary mutation path to prune that unrelated account.
  await rm(alias);
  await symlink(other, alias, 'junction');
  await f.ctx.workspaceRegistry.indexHeaders([retained.agent.session.header]);
  assert.deepEqual(state(workspace), before);
  const inFlightMove = Promise.withResolvers();
  const nativeForgetDeletedSession = workspace.forgetDeletedSession;
  workspace.forgetDeletedSession = function (sessionId) {
    const purge = nativeForgetDeletedSession.call(this, sessionId);
    // Enter the real move method while the delete is already queued but its
    // new revision is not published. Only a check in the write slot is safe.
    assert.equal(this.orderRevision, before.orderRevision);
    this.insertSessionBefore('first', 'last', before.orderRevision).then(inFlightMove.resolve, inFlightMove.reject);
    return purge;
  };
  try {
    await Promise.all([
      f.ctx.agentLoop.deleteSession('erase').then(receipt => {
        assert.deepEqual(receipt, { deleted: true, sessionId: 'erase' });
      }),
      assert.rejects(inFlightMove.promise, WorkspaceOrderConflictError),
    ]);
  } finally {
    workspace.forgetDeletedSession = nativeForgetDeletedSession;
  }
  const deleted = state(workspace);
  assert.deepEqual(deleted.sessionIds, ['retained', 'last', 'first']);
  assert.notEqual(deleted.orderRevision, before.orderRevision);
  assert.equal(writes.length, 1, 'only the owning membership row changes');
  assert.deepEqual(writes[0].value.sessionIds, deleted.sessionIds);
  assert.equal(writes[0].value.orderRevision, deleted.orderRevision);

  await f.ctx.workspaceRegistry.forgetDeletedSession('erase');
  assert.deepEqual(state(workspace), deleted);
  assert.equal(writes.length, 1, 'a purge retry must neither prune another member nor write');
  await rm(alias);
  await symlink(root, alias, 'junction');
  await f.ctx.workspaceRegistry.indexHeaders([retained.agent.session.header]);
  await workspace.insertSessionBefore('first', 'last', deleted.orderRevision);
  const later = state(workspace);
  assert.deepEqual(later.sessionIds, ['retained', 'first', 'last']);
  assert.notEqual(later.orderRevision, deleted.orderRevision);
  assert.equal(writes.length, 2);
  await f.ctx.workspaceRegistry.forgetDeletedSession('erase');
  assert.deepEqual(state(workspace), later, 'a delayed purge retry cannot overwrite later order');
  assert.equal(writes.length, 2);

  for (const handle of [first, last, retained]) await handle.dispose();
  await f.close();
  f = await fixture(root, { derived: true });
  const cold = f.ctx.workspaceRegistry.list().find(owner => owner.id === workspace.id);
  assert.ok(cold);
  assert.deepEqual(state(cold), later);
  assert.equal(await f.ctx.sessionPersistence.stat('erase'), undefined);
  writes.length = 0;
  watch(f.ctx);
  await assert.rejects(cold.insertSessionBefore('last', 'first', before.orderRevision), WorkspaceOrderConflictError);
  await f.ctx.workspaceRegistry.forgetDeletedSession('erase');
  assert.deepEqual(state(cold), later);
  assert.equal(writes.length, 0, 'stale moves and purge retries remain write-free after cold reopen');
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
