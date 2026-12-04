import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import * as Connection from '@deepseek-ai/dsh-client-connection';
import LocalCredentials from '@deepseek-ai/dsh-credentials-local';
import WebServer from '@deepseek-ai/dsh-host-webserver';
// Native non-owner principal typing only; no LiveShare or Relay is started.
import type {} from '@deepseek-ai/dsh-experimental-liveshare';
import { mkdir, mkdtemp, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import * as plugin from '../src/index.js';
import type { TodoService, UserScope, UserTodo, UserTodoMutation, UserTodoResponse, UserTodoSnapshot } from '../src/index.js';

const hostId = 'order-host';
const otherScope: UserScope = { hostId, workspaceId: 'other-workspace', sessionId: null };
const endpoint = '/api/gxde-todo/v1/users';
let directory: string;
let services: TodoService[];
let contexts: Context[];

beforeEach(async () => {
  directory = await mkdtemp(join(tmpdir(), 'gxde-todo-owner-order-'));
  services = [];
  contexts = [];
});

afterEach(async () => {
  for (const ctx of contexts.reverse()) await ctx.fiber.dispose();
  for (const service of services.reverse()) await service.close();
  await rm(directory, { recursive: true, force: true });
});

async function openStore(subdirectory = 'store'): Promise<TodoService> {
  const service = await plugin.TodoService.open({ dataDir: join(directory, subdirectory), nativeHostId: hostId });
  services.push(service);
  return service;
}

function command(service: TodoService, mutation: UserTodoMutation): Promise<UserTodoResponse> {
  return service.mutateUsers({ owner: service.owner, ...mutation });
}

function saved(): Promise<Buffer> {
  return readFile(join(directory, 'store', 'state.json'));
}

async function disk() {
  const [bytes, info] = await Promise.all([saved(), stat(join(directory, 'store', 'state.json'))]);
  return { bytes, ino: info.ino, mtimeMs: info.mtimeMs };
}

async function importFile(): Promise<string> {
  const path = join(directory, 'f125-import.json');
  await writeFile(path, JSON.stringify({ version: 1, items: [{ id: 'f125-imported', text: 'Imported order row', done: true, createdAt: 3 }] }));
  return path;
}

type Client = { request(method?: string, body?: unknown): Promise<Response> };

async function nativeHost() {
  const ctx = new Context();
  contexts.push(ctx);
  await ctx.plugin(plugin, { dataDir: join(directory, 'store'), nativeHostId: hostId });
  const service = ctx.get('gxdeTodo')!;
  await ctx.plugin(LocalCredentials, { path: join(directory, 'credentials.yaml'), dshHome: directory, watch: false });
  await ctx.plugin(Connection);
  await ctx.plugin(WebServer, { host: '127.0.0.1', port: 0 });
  return { ctx, service, origin: ctx.webServer.getOrigin() };
}

async function client(ctx: Context, origin: string): Promise<Client> {
  const login = await fetch(ctx.connection.authenticatedUrl(`${origin}/connect`), { redirect: 'manual', headers: { Origin: origin } });
  expect(login.status).toBe(302);
  const cookie = login.headers.get('set-cookie')?.split(';', 1)[0];
  if (!cookie) throw new Error('Native connection did not issue its API cookie');
  return {
    request(method = 'GET', body?: unknown) {
      return fetch(`${origin}${endpoint}`, {
        method,
        headers: { Cookie: cookie, Origin: origin, 'Content-Type': 'application/json' },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
    },
  };
}

async function wireSnapshot(owner: Client): Promise<UserTodoSnapshot> {
  const response = await owner.request();
  expect(response.status).toBe(200);
  expect(response.headers.get('cache-control')).toBe('no-store');
  const result = await response.json() as UserTodoResponse;
  expect(result.ok).toBe(true);
  return result.snapshot;
}

async function wireCommand(owner: Client, service: TodoService, mutation: UserTodoMutation): Promise<UserTodoResponse> {
  const response = await owner.request('POST', { owner: service.owner, ...mutation });
  expect(response.status).toBe(200);
  return response.json() as Promise<UserTodoResponse>;
}

describe('owner todo order transactions', () => {
  test('keeps empty scoped snapshots stable across polling and read-only reopen without creating state.json', async () => {
    let store = await openStore();
    const initial = store.snapshotUsers();
    const foreign = store.snapshotUsers(otherScope);
    expect(initial.owner).toEqual({ namespace: 'user', hostId, workspaceId: null, sessionId: null });
    expect(initial.items).toEqual([]);
    expect(typeof initial.orderRevision).toBe('string');
    expect(initial.orderRevision.trim()).not.toBe('');
    expect(foreign.orderRevision).not.toBe(initial.orderRevision);
    expect(await store.readUsers()).toEqual(initial);
    expect(await store.readUsers()).toEqual(initial);
    await expect(saved()).rejects.toMatchObject({ code: 'ENOENT' });
    await store.close();
    store = await openStore();
    expect(await store.readUsers()).toEqual(initial);
    expect(store.snapshotUsers(otherScope)).toEqual(foreign);
    await expect(saved()).rejects.toMatchObject({ code: 'ENOENT' });

    await store.addUser(otherScope, 'Only the other scope changes');
    expect(store.snapshotUsers()).toEqual(initial);
    const persisted = await disk();
    await store.close();
    store = await openStore();
    expect(await store.readUsers()).toEqual(initial);
    expect(await disk()).toEqual(persisted);
  });

  test('serializes local and shared moves, preserves row data and foreign slots, and restores the exact durable snapshot', async () => {
    const store = await openStore();
    const a = await store.addUser(store.owner, 'A');
    const foreign = await store.addUser(otherScope, 'Foreign');
    const b = await store.addUser(store.owner, 'B');
    const c = await store.addUser(store.owner, 'C');
    const agentScope = { hostId, workspaceId: 'workspace', sessionId: 'session' };
    const agent = await store.importAgentProjection(agentScope, { asOfSeq: 1, values: { todos: [{ content: 'Read-only cached task', status: 'pending' }] } });
    const link = await store.link(a, store.taskReference(agent, 0));
    const others = store.snapshotUsers(otherScope);
    const observed = store.snapshotUsers();
    const before = JSON.parse((await saved()).toString()) as { users: UserTodo[] };
    const foreignIndex = before.users.findIndex((row) => row.id === foreign.id);
    const [completed, moved] = await Promise.all([
      store.updateUser(b, { done: true }, b.revision),
      command(store, { op: 'move', id: a.id, beforeId: c.id, expectedOrderRevision: observed.orderRevision }),
    ]);
    expect(moved.ok).toBe(true);
    expect(moved.snapshot.items).toEqual([a, c, completed]);
    expect(moved.snapshot.orderRevision).not.toBe(observed.orderRevision);
    expect(store.getUser(a)).toBe(a);
    expect(store.getUser(b)).toBe(completed);
    expect(store.getUser(c)).toBe(c);
    expect(store.snapshotUsers(otherScope)).toEqual(others);
    expect((JSON.parse((await saved()).toString()) as { users: UserTodo[] }).users[foreignIndex]).toEqual(foreign);
    expect(store.getAgentSnapshot(agentScope)).toBe(agent);
    expect(store.linksFor(a)).toEqual([link]);

    const [, published, refused] = await Promise.all([
      store.moveUser(a, b.id, moved.snapshot.orderRevision),
      store.readUsers(),
      command(store, { op: 'move', id: c.id, beforeId: null, expectedOrderRevision: moved.snapshot.orderRevision }),
    ]);
    expect(published.items).toEqual([c, a, completed]);
    expect(published.orderRevision).not.toBe(moved.snapshot.orderRevision);
    expect(refused).toEqual({ ok: false, code: 'todo/stale-order', snapshot: published });
    expect(store.snapshotUsers()).toEqual(published);
    const persisted = await disk();
    await store.close();
    const reopened = await openStore();
    expect(await reopened.readUsers()).toEqual(published);
    expect(reopened.snapshotUsers(otherScope)).toEqual(others);
    expect(reopened.getAgentSnapshot(agentScope)).toEqual(agent);
    expect(reopened.linksFor(a)).toEqual([link]);
    expect(await disk()).toEqual(persisted);
  });

  test('checks captured order before same-position no-ops, supports append, and rejects ABA and cross-scope IDs', async () => {
    const store = await openStore();
    const a = await store.addUser(store.owner, 'A');
    const foreign = await store.addUser(otherScope, 'Foreign');
    const b = await store.addUser(store.owner, 'B');
    const c = await store.addUser(store.owner, 'C');
    const original = store.snapshotUsers();
    const others = store.snapshotUsers(otherScope);
    await store.moveUser(a, c.id, original.orderRevision);
    const changed = store.snapshotUsers();
    expect(changed.items).toEqual([a, c, b]);
    const appended = await command(store, { op: 'move', id: a.id, beforeId: null, expectedOrderRevision: changed.orderRevision });
    expect(appended.ok).toBe(true);
    const restored = appended.snapshot;
    expect(restored.items).toEqual(original.items);
    expect(restored.orderRevision).not.toBe(original.orderRevision);
    expect(restored.orderRevision).not.toBe(changed.orderRevision);
    const persisted = await disk();
    expect(await command(store, { op: 'move', id: a.id, beforeId: null, expectedOrderRevision: original.orderRevision }))
      .toEqual({ ok: false, code: 'todo/stale-order', snapshot: restored });
    await store.moveUser(c, c.id, restored.orderRevision);
    await store.moveUser(c, b.id, restored.orderRevision);
    expect(await command(store, { op: 'move', id: a.id, beforeId: null, expectedOrderRevision: restored.orderRevision }))
      .toEqual({ ok: true, snapshot: restored });
    for (const [id, beforeId] of [['missing', c.id], [a.id, 'missing'], [a.id, foreign.id], [foreign.id, null]] as const) {
      expect(await command(store, { op: 'move', id, beforeId, expectedOrderRevision: restored.orderRevision }))
        .toEqual({ ok: false, code: 'todo/not-found', snapshot: restored });
    }
    expect(await command(store, { op: 'move', id: c.id, beforeId: b.id, expectedOrderRevision: others.orderRevision }))
      .toEqual({ ok: false, code: 'todo/stale-order', snapshot: restored });
    expect(store.snapshotUsers()).toEqual(restored);
    expect(store.snapshotUsers(otherScope)).toEqual(others);
    expect(await disk()).toEqual(persisted);
  });

  test('invalidates captured order on every membership writer but not row edits, repeat imports, links or other scopes', async () => {
    const store = await openStore();
    const initial = store.snapshotUsers();
    const anchor = await store.addUser(store.owner, 'Anchor');
    let revision = store.snapshotUsers().orderRevision;
    expect(revision).not.toBe(initial.orderRevision);
    const staleAfter = async <T>(write: Promise<T>): Promise<T> => {
      const result = await write;
      const snapshot = store.snapshotUsers();
      expect(snapshot.orderRevision).not.toBe(revision);
      expect(await command(store, { op: 'move', id: anchor.id, beforeId: null, expectedOrderRevision: revision }))
        .toEqual({ ok: false, code: 'todo/stale-order', snapshot });
      revision = snapshot.orderRevision;
      return result;
    };
    const added = await staleAfter(store.addUser(store.owner, 'Added locally'));
    await staleAfter(store.removeUser(added, added.revision));
    expect((await staleAfter(command(store, { op: 'add', text: 'Added through shared mutation' }))).ok).toBe(true);
    const source = await importFile();
    await staleAfter(store.importLegacy(store.owner, source));
    const imported = store.snapshotUsers().items.find((row) => row.id === 'f125-imported')!;
    await store.updateUser(imported, { text: 'Edited without reordering', done: false }, imported.revision);
    expect(store.snapshotUsers().orderRevision).toBe(revision);
    const beforeRepeat = await disk();
    await store.importLegacy(store.owner, source);
    expect(await disk()).toEqual(beforeRepeat);

    const foreign = await store.addUser(otherScope, 'Other scope');
    await store.importLegacy(otherScope, source);
    await store.moveUser(foreign, 'f125-imported', store.snapshotUsers(otherScope).orderRevision);
    await store.removeUser(foreign, foreign.revision);
    const agent = await store.importAgentProjection({ hostId, workspaceId: 'workspace', sessionId: 'session' }, { asOfSeq: 1, values: { todos: [{ content: 'Cached task', status: 'pending' }] } });
    await store.link(anchor, store.taskReference(agent, 0));
    expect(store.snapshotUsers().orderRevision).toBe(revision);
    const moved = await command(store, { op: 'move', id: anchor.id, beforeId: imported.id, expectedOrderRevision: revision });
    expect(moved.ok).toBe(true);
    expect(moved.snapshot.items[0]).toEqual(anchor);
  });

  test('serializes concurrent authorized imports and preserves owner receipts across reimport and cold activation', async () => {
    const source = join(directory, 'selected-todo.json');
    const sourceBytes = await readFile(new URL('../fixtures/todo.json', import.meta.url));
    const legacy = JSON.parse(sourceBytes.toString('utf8')) as {
      items: Pick<UserTodo, 'id' | 'text' | 'done' | 'createdAt'>[];
    };
    await writeFile(source, sourceBytes);
    const sourceBefore = await stat(source);
    const { ctx, service, origin } = await nativeHost();
    const first = await client(ctx, origin);
    const second = await client(ctx, origin);
    const added = await wireCommand(first, service, { op: 'add', text: 'Already confirmed by the owner' });
    expect(added.ok).toBe(true);
    const control = added.snapshot.items[0]!;
    const refs = legacy.items.map(({ id }) => ({ ...service.owner, id }));
    const importedRows = legacy.items.map(item => ({ ...service.owner, ...item, updatedAt: item.createdAt, revision: 1 }));

    // Both selections may finish reading before either durable transaction completes.
    // The import ledger must be checked inside the writer queue, not before it.
    const imports = await Promise.all([
      service.importLegacy(service.owner, source),
      service.importLegacy(service.owner, source),
    ]);
    expect(imports.flatMap(result => result.imported)).toEqual(refs);
    expect(imports.flatMap(result => result.skipped)).toEqual(refs);
    const imported = await wireSnapshot(first);
    expect(imported.items).toEqual([...importedRows, control]);
    expect(await wireSnapshot(second)).toEqual(imported);
    const [target, removed, sameTitle] = importedRows;

    const edited = await wireCommand(first, service, {
      op: 'update', id: target!.id, expectedRevision: target!.revision,
      patch: { text: 'Keep the owner-confirmed edit', done: true },
    });
    expect(edited.ok).toBe(true);
    const current = edited.snapshot.items.find(row => row.id === target!.id)!;
    expect(current).toEqual({ ...target!, text: 'Keep the owner-confirmed edit', done: true, revision: 2, updatedAt: current.updatedAt });
    const moved = await wireCommand(second, service, {
      op: 'move', id: current.id, beforeId: null, expectedOrderRevision: edited.snapshot.orderRevision,
    });
    expect(moved.ok).toBe(true);
    expect(moved.snapshot.items).toEqual([removed!, sameTitle!, control, current]);
    const deleted = await wireCommand(second, service, {
      op: 'remove', id: removed!.id, expectedRevision: removed!.revision,
    });
    expect(deleted.ok).toBe(true);
    expect(deleted.snapshot.items).toEqual([sameTitle!, control, current]);
    const durable = await disk();

    const repeats = await Promise.all([
      service.importLegacy(service.owner, source),
      service.importLegacy(service.owner, source),
      wireSnapshot(first),
    ]);
    expect(repeats).toEqual([
      { imported: [], skipped: refs }, { imported: [], skipped: refs }, deleted.snapshot,
    ]);
    // Content equality alone misses a redundant persistence/replay of identical rows.
    expect(await disk()).toEqual(durable);
    await ctx.fiber.dispose();

    const cold = await nativeHost();
    const reconnected = await client(cold.ctx, cold.origin);
    expect(await wireSnapshot(reconnected)).toEqual(deleted.snapshot);
    expect(await disk()).toEqual(durable);
    expect(await cold.service.importLegacy(cold.service.owner, source)).toEqual({ imported: [], skipped: refs });
    expect(await wireSnapshot(reconnected)).toEqual(deleted.snapshot);
    expect(await disk()).toEqual(durable);
    const sourceAfter = await stat(source);
    expect(await readFile(source)).toEqual(sourceBytes);
    expect([sourceAfter.ino, sourceAfter.mtimeMs, sourceAfter.size])
      .toEqual([sourceBefore.ino, sourceBefore.mtimeMs, sourceBefore.size]);
  });

  test('accepts legacy state without rewriting it and keeps captured scoped tokens valid through reopen and row-only persistence', async () => {
    const a: UserTodo = { namespace: 'user', hostId, workspaceId: null, sessionId: null, id: 'f125-a', text: 'Legacy A', done: false, createdAt: 10, updatedAt: 11, revision: 2 };
    const b: UserTodo = { ...a, id: 'f125-b', text: 'Legacy B', done: true, createdAt: 20, updatedAt: 21, revision: 3 };
    const foreign: UserTodo = { ...a, ...otherScope, text: 'Foreign A with the same ID' };
    await mkdir(join(directory, 'store'));
    await writeFile(join(directory, 'store', 'state.json'), JSON.stringify({ version: 1, users: [a, foreign, b], agents: [], links: [], imports: [] }) + '\n');
    const legacyDisk = await disk();
    let store = await openStore();
    const initial = store.snapshotUsers();
    const others = store.snapshotUsers(otherScope);
    expect(initial.items).toEqual([a, b]);
    expect(initial.orderRevision.trim()).not.toBe('');
    expect(others.orderRevision).not.toBe(initial.orderRevision);
    expect(await store.readUsers()).toEqual(initial);
    await store.moveUser(a, b.id, initial.orderRevision);
    expect(await disk()).toEqual(legacyDisk);
    await store.close();
    store = await openStore();
    expect(await store.readUsers()).toEqual(initial);
    expect(store.snapshotUsers(otherScope)).toEqual(others);
    expect(await disk()).toEqual(legacyDisk);

    const edited = await store.updateUser(a, { text: 'Edited legacy A' }, a.revision);
    expect(store.snapshotUsers().orderRevision).toBe(initial.orderRevision);
    expect(store.snapshotUsers(otherScope)).toEqual(others);
    const rowOnlyDisk = await disk();
    await store.close();
    store = await openStore();
    expect(store.snapshotUsers().orderRevision).toBe(initial.orderRevision);
    expect(await disk()).toEqual(rowOnlyDisk);
    await store.moveUser(b, a.id, initial.orderRevision);
    const moved = store.snapshotUsers();
    expect(moved.items).toEqual([b, edited]);
    expect(moved.orderRevision).not.toBe(initial.orderRevision);
    expect(store.snapshotUsers(otherScope)).toEqual(others);
    expect((JSON.parse((await saved()).toString()) as { users: UserTodo[] }).users).toEqual([b, foreign, edited]);
    const movedDisk = await disk();
    await store.close();
    store = await openStore();
    expect(await store.readUsers()).toEqual(moved);
    expect(store.snapshotUsers(otherScope)).toEqual(others);
    expect(await disk()).toEqual(movedDisk);
  });

  test('rejects partial or malformed persisted order metadata rather than silently resetting a captured token', async () => {
    const key = JSON.stringify([hostId, null, null]);
    const invalid = [
      { orderRevisionSeed: 'seed' },
      { orderRevisions: {} },
      { orderRevisionSeed: '', orderRevisions: {} },
      { orderRevisionSeed: null, orderRevisions: {} },
      { orderRevisionSeed: 'seed', orderRevisions: null },
      { orderRevisionSeed: 'seed', orderRevisions: [] },
      { orderRevisionSeed: 'seed', orderRevisions: { [key]: 1 } },
      { orderRevisionSeed: 'seed', orderRevisions: { [key]: ' ' } },
    ];
    for (const [index, metadata] of invalid.entries()) {
      const name = `invalid-${index}`;
      const path = join(directory, name, 'state.json');
      await mkdir(join(directory, name));
      const bytes = JSON.stringify({ version: 1, users: [], agents: [], links: [], imports: [], ...metadata });
      await writeFile(path, bytes);
      await expect(openStore(name)).rejects.toBeInstanceOf(TypeError);
      expect(await readFile(path, 'utf8')).toBe(bytes);
    }
  });

  test('uses the authenticated exact native route for moves, HTTP-200 order conflicts, and owner and shape guards', async () => {
    const { ctx, service, origin } = await nativeHost();
    const first = await client(ctx, origin);
    const second = await client(ctx, origin);
    const a = await service.addUser(service.owner, 'A');
    const b = await service.addUser(service.owner, 'B');
    const c = await service.addUser(service.owner, 'C');
    const hidden = await service.addUser(otherScope, 'Outside the shared owner');
    const observed = await wireSnapshot(first);
    expect(await wireSnapshot(second)).toEqual(observed);
    const results = await Promise.all([
      wireCommand(first, service, { op: 'move', id: a.id, beforeId: c.id, expectedOrderRevision: observed.orderRevision }),
      wireCommand(second, service, { op: 'move', id: c.id, beforeId: null, expectedOrderRevision: observed.orderRevision }),
    ]);
    expect(results.map((result) => result.ok).sort()).toEqual([false, true]);
    const accepted = results.find((result) => result.ok)!;
    const refused = results.find((result) => !result.ok)!;
    expect(accepted.snapshot.items).toEqual(results[0]!.ok ? [a, c, b] : [b, a, c]);
    expect(accepted.snapshot.orderRevision).not.toBe(observed.orderRevision);
    expect(refused).toEqual({ ok: false, code: 'todo/stale-order', snapshot: accepted.snapshot });
    expect(await wireSnapshot(first)).toEqual(accepted.snapshot);
    expect(await wireSnapshot(second)).toEqual(accepted.snapshot);
    const persisted = await disk();
    expect(await wireCommand(second, service, { op: 'move', id: accepted.snapshot.items[0]!.id, beforeId: accepted.snapshot.items[1]!.id, expectedOrderRevision: observed.orderRevision }))
      .toEqual({ ok: false, code: 'todo/stale-order', snapshot: accepted.snapshot });

    const valid = { owner: service.owner, op: 'move', id: accepted.snapshot.items[2]!.id, beforeId: accepted.snapshot.items[0]!.id, expectedOrderRevision: accepted.snapshot.orderRevision };
    for (const owner of [
      { ...service.owner, hostId: 'other-host' },
      { ...service.owner, workspaceId: otherScope.workspaceId },
      { ...service.owner, sessionId: 'other-session' },
      { ...service.owner, namespace: 'agent' },
    ]) {
      const response = await first.request('POST', { ...valid, owner });
      expect(response.status).toBe(200);
      expect(await response.json()).toEqual({ ok: false, code: 'todo/wrong-owner', snapshot: accepted.snapshot });
    }
    for (const body of [
      { owner: service.owner, op: 'move', id: a.id, expectedOrderRevision: valid.expectedOrderRevision },
      { ...valid, id: '' },
      { ...valid, beforeId: '' },
      { ...valid, beforeId: 1 },
      { ...valid, expectedOrderRevision: undefined },
      { ...valid, expectedOrderRevision: 1 },
      { ...valid, expectedOrderRevision: ' ' },
      { ...valid, expectedRevision: a.revision },
      { ...valid, scope: otherScope },
      { ...valid, owner: { ...service.owner, extra: true } },
    ]) {
      const response = await first.request('POST', body);
      expect(response.status).toBe(400);
      expect(await response.json()).toEqual({ ok: false, code: 'todo/invalid-request' });
    }
    expect(await wireCommand(first, service, { op: 'move', id: hidden.id, beforeId: null, expectedOrderRevision: valid.expectedOrderRevision }))
      .toEqual({ ok: false, code: 'todo/not-found', snapshot: accepted.snapshot });
    const anonymous = await fetch(`${origin}${endpoint}`, { method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json' }, body: JSON.stringify(valid) });
    expect(anonymous.status).toBe(401);
    await anonymous.text();
    const viewer = ctx.connection.createPeer({
      principal: { kind: 'share-viewer', shareId: 'order-test-share', actor: { providerId: 'order-test-provider', tenantId: 'order-test-tenant', subjectId: 'order-test-reader' } },
      interactions: 'none',
    });
    try {
      const handler = ctx.connection.createSharedFetchHandler('/api');
      const response = await handler.fetch(new Request(`${origin}${endpoint}`, { method: 'POST', body: JSON.stringify(valid) }), viewer);
      expect(response.status).toBe(403);
      await response.text();
    } finally {
      await viewer.dispose();
    }
    expect(await wireSnapshot(first)).toEqual(accepted.snapshot);
    expect(service.getUser(hidden)).toEqual(hidden);
    expect(await disk()).toEqual(persisted);
  });
});


test('clear completed is atomic, owner-scoped, and never includes an unseen completion', async () => {
  const service = await openStore();
  const scope = service.owner;
  const a = await service.addUser(scope, 'First'), b = await service.addUser(scope, 'Second');
  const doneA = await service.updateUser(a, { done: true }, a.revision);
  const doneB = await service.updateUser(b, { done: true }, b.revision);
  const unknown = await service.addUser(scope, 'Not in the observed set');
  await service.updateUser(unknown, { done: true }, unknown.revision);
  const rows = [doneA, doneB].map(row => ({ id: row.id, expectedRevision: row.revision }));
  const changed = await service.updateUser(b, { text: 'Edited on another seat' }, doneB.revision);
  const before = await service.readUsers();
  expect(await command(service, { op: 'clearCompleted', rows })).toEqual({ ok: false, code: 'todo/stale-row', snapshot: before });
  const result = await command(service, { op: 'clearCompleted', rows: [rows[0]!, { id: b.id, expectedRevision: changed.revision }] });
  expect(result.ok).toBe(true);
  expect(result.snapshot.items.map(item => item.id)).toEqual([unknown.id]);
  expect(result.snapshot.orderRevision).not.toBe(before.orderRevision);
  expect(await command(service, { op: 'remove', id: unknown.id, expectedRevision: unknown.revision })).toEqual({
    ok: false, code: 'todo/stale-row', snapshot: result.snapshot,
  });
});
