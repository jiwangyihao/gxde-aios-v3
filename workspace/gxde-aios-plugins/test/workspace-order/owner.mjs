import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdir, mkdtemp, readFile, rename, rm, symlink, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { test } from 'node:test';
import { Context } from '@deepseek-ai/cordis';
import Storage from '@deepseek-ai/dsh-storage';
import * as StorageJson from '@deepseek-ai/dsh-storage-json';
import * as StorageDomain from '@deepseek-ai/dsh-storage-domain';
import * as SessionPersistenceJsonl from '@deepseek-ai/dsh-session-persistence-jsonl';
import { SESSION_FORMAT_VERSION, SessionId } from '@deepseek-ai/dsh-session';
import WorkspaceRegistry, {
  WorkspaceId, WorkspaceMoveInvalidError, WorkspaceOrderConflictError,
  workspaceDomainSpec, workspaceRecord,
} from '@deepseek-ai/dsh-workspace';
import { remoteErrorOf } from '@deepseek-ai/dsh-typert-protocol';
import { TYPERT } from '@deepseek-ai/dsh-api-workspace-controller/typert';
import { TYPERT_REMOTE } from '@deepseek-ai/dsh-api-workspace-controller/remote';

// Exercise the shipped implementations, not a substitute queue, registry, or store.
const controllerEntry = import.meta.resolve('@deepseek-ai/dsh-api-workspace-controller');
const { WorkspaceCommands } = await import(new URL('types/commands.js', controllerEntry));
const { WorkspaceFeed, workspaceView } = await import(new URL('types/feed.js', controllerEntry));
const { ClientWorkspaceModel } = await import(new URL('types/client/model.js', controllerEntry));

async function openNative(root, startRegistry = true) {
  const ctx = new Context();
  const writes = [];
  let registryFiber;
  let closed = false;
  ctx.on('domain/changed', change => {
    if (change.domain === 'workspace' && change.table === 'workspaces') {
      writes.push(structuredClone(change));
    }
  }, { global: true });
  const host = {
    ctx, writes, root,
    get registry() { return ctx.workspaceRegistry; },
    async mount() {
      registryFiber = ctx.plugin(WorkspaceRegistry);
      await registryFiber;
      return ctx.workspaceRegistry;
    },
    async close() {
      if (closed) return;
      closed = true;
      // The workspace owns its domain. Drain it before disposing its providers.
      if (registryFiber) await registryFiber.dispose();
      await ctx.fiber.dispose();
    },
  };
  try {
    await ctx.plugin(Storage);
    await ctx.plugin(StorageJson, { root: join(root, 'domains') });
    await ctx.plugin(StorageDomain, { backend: 'json' });
    await ctx.plugin(SessionPersistenceJsonl, { root: join(root, 'sessions'), compression: 'none' });
    if (startRegistry) await host.mount();
    return host;
  } catch (error) {
    await host.close();
    throw error;
  }
}

async function durableSession(host, cwd, createdAt = 1000) {
  const header = {
    id: SessionId(randomUUID()), version: SESSION_FORMAT_VERSION, createdAt,
    isSeeded: false, delegationDepth: 0, cwd,
  };
  const handle = await host.ctx.sessionPersistence.create(header);
  try { await handle.flush(); } finally { await handle.close(); }
  return { id: header.id, path: host.ctx.sessionPersistence.locate(header).path };
}

async function fixture(t) {
  const root = await mkdtemp(join(process.cwd(), 'order-owner-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  await mkdir(join(root, 'first'));
  await mkdir(join(root, 'other'));
  const host = await openNative(root);
  t.after(() => host.close());
  const workspace = await host.registry.create(join(root, 'first'));
  assert.equal(typeof workspace.orderRevision, 'string');
  assert.ok(workspace.orderRevision.length > 0);
  assert.deepEqual(workspace.sessionIds, []);
  const other = await host.registry.create(join(root, 'other'));
  const sessions = [];
  for (let index = 0; index < 3; index++) {
    const session = await durableSession(host, workspace.path, 1000 + index);
    sessions.push(session);
    await workspace.attachSession(session.id);
  }
  return { root, host, workspace, other, sessions };
}

function state(workspace) {
  return { ids: [...workspace.sessionIds], revision: workspace.orderRevision };
}

await test('creation, attach/detach, no-op and unrelated changes have exact revision semantics', async t => {
  const { host, workspace, other } = await fixture(t);
  assert.equal(typeof workspace.orderRevision, 'string');
  assert.ok(workspace.orderRevision.length > 0);
  assert.notEqual(workspace.orderRevision, other.orderRevision);
  const initial = state(workspace);
  const [first, second, last] = initial.ids;
  const count = host.writes.length;
  await workspace.attachSession(first);
  await workspace.detachSession(SessionId('unaccounted'));
  await workspace.insertSessionBefore(first, first, initial.revision);
  await workspace.insertSessionBefore(first, second, initial.revision);
  await workspace.insertSessionBefore(last, undefined, initial.revision);
  await workspace.setTitle(workspace.title);
  assert.deepEqual(state(workspace), initial);
  assert.equal(host.writes.length, count, 'no-op must not write or emit an upsert');

  await workspace.setTitle('Renamed without changing membership');
  await host.registry.pinSession(first);
  await host.registry.unpinSession(first);
  await host.registry.archiveSession(last);
  await host.registry.unarchiveSession(last);
  await host.registry.insertBefore(other.id, workspace.id);
  assert.deepEqual(state(workspace), initial, 'title, pins, archive and workspace order are not session order');

  const failures = host.writes.length;
  await assert.rejects(workspace.insertSessionBefore(SessionId('unknown'), first, initial.revision), WorkspaceMoveInvalidError);
  await assert.rejects(workspace.insertSessionBefore(first, SessionId('unknown'), initial.revision), WorkspaceMoveInvalidError);
  await assert.rejects(workspace.attachSession(SessionId('unknown')));
  for (const expectation of [undefined, null, '', 0, {}, other.orderRevision]) {
    await assert.rejects(workspace.insertSessionBefore(first, second, expectation), WorkspaceOrderConflictError);
  }
  assert.equal(host.writes.length, failures);
  assert.deepEqual(state(workspace), initial);

  const added = await durableSession(host, workspace.path, 2000);
  await workspace.attachSession(added.id);
  assert.deepEqual(workspace.sessionIds, [added.id, ...initial.ids]);
  const attachedRevision = workspace.orderRevision;
  assert.notEqual(attachedRevision, initial.revision);
  await workspace.detachSession(added.id);
  assert.deepEqual(workspace.sessionIds, initial.ids);
  assert.notEqual(workspace.orderRevision, initial.revision, 'membership ABA must not revive the old token');
  assert.notEqual(workspace.orderRevision, attachedRevision);
  const unaffected = state(workspace);
  const otherRevision = other.orderRevision;
  const otherSession = await durableSession(host, other.path, 3000);
  await other.attachSession(otherSession.id);
  assert.notEqual(other.orderRevision, otherRevision);
  assert.deepEqual(state(workspace), unaffected);
});

await test('header refresh overlapping a no-op or rename cannot remove unchanged membership', async t => {
  const { host, workspace } = await fixture(t);
  const headers = (await host.ctx.sessionPersistence.list()).map(snapshot => snapshot.header);
  const member = headers[0].id;
  assert.ok(workspace.sessionIds.includes(member));
  const original = state(workspace);
  const before = host.writes.length;
  // This is the actual registry refresh used by a cache-miss attach. Starting
  // it first enters real asynchronous realpath/stat before the domain callback
  // runs; no filesystem method, index, queue, or writer is replaced.
  await Promise.all([
    host.registry.indexHeaders(headers),
    workspace.insertSessionBefore(member, member, original.revision),
  ]);
  assert.deepEqual(state(workspace), original);
  assert.equal(host.writes.length, before, 'a no-op must not prune a member whose path is being resolved');
  await Promise.all([
    host.registry.indexHeaders(headers),
    workspace.setTitle('Renamed during unchanged header refresh'),
  ]);
  assert.equal(workspace.title, 'Renamed during unchanged header refresh');
  assert.deepEqual(state(workspace), original);
  assert.equal(host.writes.length, before + 1);
  assert.deepEqual(host.writes.at(-1).value.sessionIds, original.ids);
  assert.equal(host.writes.at(-1).value.orderRevision, original.revision);
});

await test('older cache-miss attach scans cannot overwrite a newer scan or validated attachment', async t => {
  const { root, host, workspace, other } = await fixture(t);
  const alias = join(root, 'session-alias');
  await symlink(workspace.path, alias, 'junction');
  const session = await durableSession(host, alias, 4000);
  await workspace.attachSession(session.id);
  const header = (await host.ctx.sessionPersistence.list()).find(snapshot => snapshot.header.id === session.id).header;
  const registry = host.registry;
  const targetWrites = () => host.writes.reduce((count, change) => count + Number(change.key === workspace.id), 0);
  let clock = 4001;
  async function delayedCacheMissAttach() {
    const trigger = await durableSession(host, other.path, clock++);
    const entered = Promise.withResolvers();
    const release = Promise.withResolvers();
    const nativeIndexHeader = registry.indexHeader;
    let delayed = false;
    // A local scheduling barrier, not a replacement result: the formal attach
    // still runs the original filesystem resolver, indexes and domain writer.
    registry.indexHeader = async function (value, scan) {
      if (value.id === session.id && !delayed) {
        delayed = true;
        entered.resolve();
        await release.promise;
      }
      return nativeIndexHeader.call(this, value, scan);
    };
    const pending = other.attachSession(trigger.id);
    await Promise.race([entered.promise, pending.then(() => {
      throw new Error('cache-miss attach did not reindex the existing session');
    })]);
    return async () => {
      release.resolve();
      try { await pending; } finally { registry.indexHeader = nativeIndexHeader; }
    };
  }
  async function pointAlias(path) {
    await rm(alias);
    await symlink(path, alias, 'junction');
  }

  const original = state(workspace);
  const before = targetWrites();
  const finishOlder = await delayedCacheMissAttach();
  try {
    await pointAlias(other.path);
    await registry.indexHeaders([header]);
    await pointAlias(workspace.path);
  } finally { await finishOlder(); }
  // The newer scan saw the alias belong elsewhere. An older batch must not
  // replace that observation just because it reaches this record later.
  await workspace.insertSessionBefore(original.ids[1], original.ids[1], original.revision);
  assert.deepEqual(workspace.sessionIds, original.ids.filter(id => id !== session.id));
  assert.notEqual(workspace.orderRevision, original.revision);
  assert.equal(targetWrites(), before + 1);

  const finishBeforeAttach = await delayedCacheMissAttach();
  let attached;
  try {
    await workspace.attachSession(session.id);
    attached = state(workspace);
    await pointAlias(other.path);
  } finally {
    await finishBeforeAttach();
    await pointAlias(workspace.path);
  }
  // A validated attach is newer authority than the still-pending cache scan.
  const afterAttach = targetWrites();
  await workspace.insertSessionBefore(session.id, session.id, attached.revision);
  assert.deepEqual(state(workspace), attached);
  assert.equal(targetWrites(), afterAttach);
});

await test('superseded scans still admit durable headers before the newer scan publishes', async t => {
  const { host, workspace, other } = await fixture(t);
  const registry = host.registry;
  async function supersededLookup(id, first, second, observeBeforeSecondPublishes) {
    const entered = [Promise.withResolvers(), Promise.withResolvers()];
    const release = [Promise.withResolvers(), Promise.withResolvers()];
    const nativeIndexHeader = registry.indexHeader;
    let arrivals = 0;
    registry.indexHeader = async function (header, scan) {
      if (header.id === id && arrivals < 2) {
        const slot = arrivals++;
        entered[slot].resolve();
        await release[slot].promise;
      }
      return nativeIndexHeader.call(this, header, scan);
    };
    const pending = [];
    let newer;
    try {
      const older = first();
      pending.push(older);
      await Promise.race([entered[0].promise, older.then(() => {
        throw new Error('older lookup did not reach the uncached durable header');
      })]);
      newer = second();
      pending.push(newer);
      await Promise.race([entered[1].promise, newer.then(() => {
        throw new Error('newer lookup did not supersede the pending header scan');
      })]);
      release[0].resolve();
      await older;
      observeBeforeSecondPublishes();
    } finally {
      for (const gate of release) gate.resolve();
      await Promise.allSettled(pending);
      registry.indexHeader = nativeIndexHeader;
    }
    await newer;
  }

  const member = await durableSession(host, workspace.path, 5000);
  const original = state(workspace);
  await supersededLookup(member.id,
    () => workspace.attachSession(member.id),
    async () => {
      // Created only after the older listing completes: the second formal
      // attachment necessarily misses the cache and starts a newer full scan.
      const trigger = await durableSession(host, other.path, 5001);
      await other.attachSession(trigger.id);
    },
    () => {
      assert.deepEqual(workspace.sessionIds, [member.id, ...original.ids]);
      assert.notEqual(workspace.orderRevision, original.revision);
    });

  const pinnable = await durableSession(host, workspace.path, 5002);
  const beforePin = state(workspace);
  await supersededLookup(pinnable.id,
    () => registry.pinSession(pinnable.id),
    async () => {
      const trigger = await durableSession(host, other.path, 5003);
      await other.attachSession(trigger.id);
    },
    () => {
      assert.ok(registry.pinnedSessionIds.includes(pinnable.id));
      assert.deepEqual(state(workspace), beforePin);
    });
});




await test('same-revision queued commands have one winner; stale, no-op replay and order ABA never write', async t => {
  const { host, workspace, other } = await fixture(t);
  const commands = new WorkspaceCommands(host.ctx);
  const original = state(workspace);
  const [first, second, third] = original.ids;
  const otherBefore = state(other);
  const request = { workspaceId: workspace.id, sessionId: second, beforeSessionId: first, expectedOrderRevision: original.revision };
  const competing = { ...request, sessionId: third };
  const before = host.writes.length;
  const [winner, loser] = await Promise.allSettled([
    commands.insertSessionBefore(request), commands.insertSessionBefore(competing),
  ]);
  assert.equal(winner.status, 'fulfilled');
  assert.equal(loser.status, 'rejected');
  assert.deepEqual(workspace.sessionIds, [second, first, third]);
  assert.equal(host.writes.length, before + 1);
  assert.deepEqual(winner.value.workspace, workspaceView(workspace));
  const conflict = remoteErrorOf(loser.reason);
  assert.equal(conflict?.code, 'workspace/order-conflict');
  assert.deepEqual(conflict.details, { ...competing, actualOrderRevision: workspace.orderRevision });
  assert.notEqual(workspace.orderRevision, original.revision);
  assert.deepEqual(state(other), otherBefore);

  // A stale request which is now a positional no-op still conflicts.
  await assert.rejects(commands.insertSessionBefore(request), error => remoteErrorOf(error)?.code === 'workspace/order-conflict');
  assert.equal(host.writes.length, before + 1);
  await commands.insertSessionBefore({
    workspaceId: workspace.id, sessionId: first, beforeSessionId: second,
    expectedOrderRevision: workspace.orderRevision,
  });
  assert.deepEqual(workspace.sessionIds, original.ids);
  assert.notEqual(workspace.orderRevision, original.revision);
  const restored = state(workspace);
  const restoredWrites = host.writes.length;
  await assert.rejects(commands.insertSessionBefore({ ...request, sessionId: first, beforeSessionId: second }),
    error => remoteErrorOf(error)?.code === 'workspace/order-conflict');
  assert.deepEqual(state(workspace), restored);
  assert.equal(host.writes.length, restoredWrites);
});

await test('real filesystem write failure neither advances revision nor publishes a speculative order', async t => {
  const { root, host, workspace } = await fixture(t);
  const original = state(workspace);
  const before = host.writes.length;
  const directory = join(root, 'domains');
  const saved = join(root, 'saved-domains');
  await rename(directory, saved);
  try {
    await writeFile(directory, 'not a directory', { flag: 'wx' });
    await assert.rejects(workspace.insertSessionBefore(original.ids[1], original.ids[0], original.revision),
      error => error.code === 'ENOTDIR');
  } finally {
    await rm(directory, { force: true });
    await rename(saved, directory);
  }
  assert.deepEqual(state(workspace), original);
  assert.equal(host.writes.length, before);
  await workspace.insertSessionBefore(original.ids[1], original.ids[0], original.revision);
  assert.deepEqual(workspace.sessionIds, [original.ids[1], original.ids[0], original.ids[2]]);
  assert.notEqual(workspace.orderRevision, original.revision);
});

await test('legacy records migrate once before publication; formal and durable reads retain the token on restart', async t => {
  const root = await mkdtemp(join(process.cwd(), 'order-migration-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const directory = join(root, 'workspace');
  await mkdir(directory);
  let host = await openNative(root, false);
  t.after(() => host.close());
  const session = await durableSession(host, directory);
  const id = WorkspaceId(randomUUID());
  const legacy = workspaceRecord.parse({
    path: directory, title: 'Legacy', sessionIds: [session.id, SessionId('missing-header')],
    createdAt: '2026-01-01T00:00:00.000Z', updatedAt: '2026-01-01T00:00:00.000Z',
  });
  const seed = await host.ctx.storageDomain.open(workspaceDomainSpec);
  await seed.table('workspaces').put(id, legacy);
  await seed.global.set({ initialized: true, workspaceIds: [id], archivedSessionIds: [], pinnedSessionIds: [] });
  await seed.close();
  const beforeMigration = host.writes.length;
  await host.mount();
  const workspace = host.registry.get(id);
  assert.deepEqual(workspace.sessionIds, [session.id]);
  assert.equal(typeof workspace.orderRevision, 'string');
  assert.ok(workspace.orderRevision.length > 0);
  assert.equal(host.writes.length, beforeMigration + 1);
  const snapshot = workspaceView(workspace);
  const bytes = await readFile(join(root, 'domains', 'workspace.json'));
  const readsBegin = host.writes.length;
  const feed = new WorkspaceFeed(host.ctx);
  for (let index = 0; index < 3; index++) {
    assert.deepEqual(workspaceView(host.registry.get(id)), snapshot);
    assert.deepEqual(host.registry.list().map(workspaceView), [snapshot]);
    assert.deepEqual(feed.baseline().items, [snapshot]);
  }
  assert.equal(host.writes.length, readsBegin);
  assert.deepEqual(await readFile(join(root, 'domains', 'workspace.json')), bytes);
  await host.close();
  host = await openNative(root);
  assert.deepEqual(workspaceView(host.registry.get(id)), snapshot);
  assert.equal(host.writes.length, 0, 'already migrated startup must not rewrite the row');
  assert.deepEqual(await readFile(join(root, 'domains', 'workspace.json')), bytes);
});

await test('restart membership pruning is durable and restored session files cannot revive an old revision', async t => {
  const { root, host, workspace, sessions } = await fixture(t);
  const before = state(workspace);
  const id = workspace.id;
  const absent = sessions[1];
  const hidden = absent.path + '.held';
  await host.close();
  await rename(absent.path, hidden);
  let reopened;
  try {
    reopened = await openNative(root);
    const changed = reopened.registry.get(id);
    assert.deepEqual(changed.sessionIds, before.ids.filter(value => value !== absent.id));
    assert.notEqual(changed.orderRevision, before.revision);
    assert.equal(reopened.writes.length, 1);
    await reopened.close();
  } finally {
    if (reopened) await reopened.close();
    await rename(hidden, absent.path);
  }
  reopened = await openNative(root);
  t.after(() => reopened.close());
  const current = reopened.registry.get(id);
  assert.deepEqual(current.sessionIds, before.ids.filter(value => value !== absent.id));
  assert.equal(reopened.writes.length, 0);
  await assert.rejects(current.insertSessionBefore(current.sessionIds[0], undefined, before.revision), WorkspaceOrderConflictError);
  await current.attachSession(absent.id);
  assert.notEqual(current.orderRevision, before.revision);
  assert.ok(current.sessionIds.includes(absent.id));
});

await test('initial and incremental feeds and both generated wire codecs preserve real revisioned values', async t => {
  const { root, host, workspace } = await fixture(t);
  const feed = new WorkspaceFeed(host.ctx);
  const stop = new AbortController();
  const follower = feed.follow(stop.signal)[Symbol.asyncIterator]();
  t.after(async () => { stop.abort(); await follower.return(); });
  const baseline = (await follower.next()).value;
  assert.equal(baseline.type, 'baseline');
  assert.deepEqual(baseline.value.items.find(value => value.workspaceId === workspace.id), workspaceView(workspace));
  const initialRevision = workspace.orderRevision;
  const [first, second] = workspace.sessionIds;
  const commands = new WorkspaceCommands(host.ctx);
  const request = { workspaceId: workspace.id, sessionId: second, beforeSessionId: first, expectedOrderRevision: initialRevision };
  const receipt = await commands.insertSessionBefore(request);
  const upsert = (await follower.next()).value;
  assert.equal(upsert.type, 'upsert');
  assert.deepEqual(upsert.workspace, receipt.workspace);
  assert.equal(upsert.workspace.orderRevision, workspace.orderRevision);
  assert.notEqual(upsert.workspace.orderRevision, initialRevision);
  const createdPath = join(root, 'created-through-command');
  await mkdir(createdPath);
  const created = await commands.create({ path: createdPath });
  const createdFrame = (await follower.next()).value;
  assert.equal(created.created, true);
  assert.equal(createdFrame.type, 'upsert');
  assert.deepEqual(createdFrame.workspace, created.workspace);
  assert.deepEqual(created.workspace.sessionIds, []);
  assert.equal(typeof created.workspace.orderRevision, 'string');
  assert.ok(created.workspace.orderRevision.length > 0);

  const hostMethod = method => TYPERT.invocations.find(value => value.namespace + '/' + value.method === method);
  for (const method of [hostMethod, name => TYPERT_REMOTE.methods[name]]) {
    const move = method('workspace/insertSessionBefore');
    for (const strict of [false, true]) {
      const input = move.input({ strict }).create();
      assert.deepEqual(input.parse({ request }), { request });
      for (const invalid of [undefined, null, '', 42, []]) {
        assert.equal(input.safeParse({ request: { ...request, expectedOrderRevision: invalid } }).success, false);
      }
    }
    assert.deepEqual(move.result.create().parse(receipt), receipt);
    for (const frame of [baseline, upsert, { type: 'replace', value: feed.baseline() }]) {
      assert.deepEqual(method('workspace/follow').result.create().parse(frame), frame);
    }
    assert.deepEqual(method('workspace/create').result.create().parse(created), created);
    assert.deepEqual(method('workspace/rename').result.create().parse(receipt), receipt);
    assert.deepEqual(method('workspace/initializeDefault').result.create().parse(receipt), receipt);
  }
});

await test('the official JS client forwards the captured revision and never retries or refreshes a stale write', async t => {
  const { host, workspace } = await fixture(t);
  const commands = new WorkspaceCommands(host.ctx);
  let calls = 0;
  const model = new ClientWorkspaceModel({
    async insertSessionBefore(request) {
      calls++;
      try { return { ok: true, value: await commands.insertSessionBefore(request) }; }
      catch (error) { const failure = remoteErrorOf(error); if (!failure) throw error; return { ok: false, error: failure }; }
    },
  });
  model.replaceBaseline(new WorkspaceFeed(host.ctx).baseline());
  const captured = workspace.orderRevision;
  const [first, second, third] = workspace.sessionIds;
  await workspace.insertSessionBefore(second, first, captured);
  model.upsertView(workspaceView(workspace));
  const before = state(workspace);
  const writes = host.writes.length;
  const rejected = await model.insertSessionBefore(workspace.id, third, first, captured);
  assert.equal(rejected.ok, false);
  assert.equal(rejected.error.code, 'workspace/order-conflict');
  assert.equal(rejected.error.details.expectedOrderRevision, captured);
  assert.equal(calls, 1);
  assert.equal(host.writes.length, writes);
  assert.deepEqual(state(workspace), before);
  const accepted = await model.insertSessionBefore(workspace.id, third, first, before.revision);
  assert.equal(accepted.ok, true);
  assert.equal(calls, 2);
  assert.equal(model.getSnapshot().items.find(value => value.workspaceId === workspace.id).orderRevision, workspace.orderRevision);
  assert.deepEqual(workspace.sessionIds, [second, third, first]);
});
