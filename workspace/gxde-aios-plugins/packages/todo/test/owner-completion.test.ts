import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import * as Connection from '@deepseek-ai/dsh-client-connection';
import LocalCredentials from '@deepseek-ai/dsh-credentials-local';
import WebServer from '@deepseek-ai/dsh-host-webserver';
// Native non-owner principal typing only; no LiveShare or Relay is started.
import type {} from '@deepseek-ai/dsh-experimental-liveshare';
import { mkdir, mkdtemp, readFile, rename, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import * as plugin from '../src/index.js';
import type { TodoService, UserTodoMutation, UserTodoResponse, UserTodoSnapshot } from '../src/index.js';

const path = '/api/gxde-todo/v1/users';
let directory: string;
let ctx: Context;
let service: TodoService;
let origin: string;
let unload: () => Promise<void>;
type Client = { request(method?: string, body?: unknown, suffix?: string): Promise<Response> };

beforeEach(async () => {
  directory = await mkdtemp(join(tmpdir(), 'gxde-todo-completion-'));
  ctx = new Context();
  // Loading Todo first also exercises optional native connection activation.
  const todo = await ctx.plugin(plugin, { dataDir: join(directory, 'store'), nativeHostId: 'completion-host' });
  unload = () => todo.dispose();
  service = ctx.get('gxdeTodo')!;
  await ctx.plugin(LocalCredentials, { path: join(directory, 'credentials.yaml'), dshHome: directory, watch: false });
  await ctx.plugin(Connection);
  await ctx.plugin(WebServer, { host: '127.0.0.1', port: 0 });
  origin = ctx.webServer.getOrigin();
});

afterEach(async () => {
  await ctx?.fiber.dispose();
  await rm(directory, { recursive: true, force: true });
});

async function client(): Promise<Client> {
  const login = await fetch(ctx.connection.authenticatedUrl(`${origin}/connect`), { redirect: 'manual', headers: { Origin: origin } });
  expect(login.status).toBe(302);
  const cookie = login.headers.get('set-cookie')?.split(';', 1)[0];
  if (!cookie) throw new Error('Native connection did not issue its API cookie');
  return {
    request(method = 'GET', body?: unknown, suffix = '') {
      return fetch(`${origin}${path}${suffix}`, {
        method,
        headers: { Cookie: cookie, Origin: origin, 'Content-Type': 'application/json' },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
    },
  };
}

async function snapshot(owner: Client, suffix = ''): Promise<UserTodoSnapshot> {
  const response = await owner.request('GET', undefined, suffix);
  expect(response.status).toBe(200);
  expect(response.headers.get('cache-control')).toBe('no-store');
  const result = await response.json() as UserTodoResponse;
  expect(result.ok).toBe(true);
  return result.snapshot;
}

async function mutate(owner: Client, mutation: UserTodoMutation): Promise<UserTodoResponse> {
  const response = await owner.request('POST', { owner: service.owner, ...mutation });
  expect(response.status).toBe(200);
  return response.json() as Promise<UserTodoResponse>;
}

function saved(): Promise<Buffer> {
  return readFile(join(directory, 'store', 'state.json'));
}

describe('native owner todo item completion', () => {
  test('shares completion, refuses captured stale completion and undo, and restores unchanged control state cold', async () => {
    const first = await client();
    const second = await client();
    expect(await snapshot(first)).toEqual({
      owner: { namespace: 'user', hostId: 'completion-host', workspaceId: null, sessionId: null }, items: [],
      orderRevision: expect.stringMatching(/.+/),
    });
    await expect(saved()).rejects.toMatchObject({ code: 'ENOENT' });
    const added = await mutate(first, { op: 'add', text: 'Target' });
    expect(added.ok).toBe(true);
    const target = added.snapshot.items[0]!;
    const withControl = await mutate(second, { op: 'add', text: 'Untouched control' });
    expect(withControl.ok).toBe(true);
    const control = withControl.snapshot.items.find((row) => row.id !== target.id)!;
    expect(await snapshot(first)).toEqual(withControl.snapshot);
    expect(await snapshot(second)).toEqual(withControl.snapshot);

    const completed = await mutate(first, { op: 'update', id: target.id, expectedRevision: target.revision, patch: { done: true } });
    expect(completed.ok).toBe(true);
    const current = completed.snapshot.items.find((row) => row.id === target.id)!;
    expect(current).toEqual({ ...target, done: true, revision: target.revision + 1, updatedAt: current.updatedAt });
    expect(completed.snapshot.items.find((row) => row.id === control.id)).toEqual(control);
    expect(await snapshot(second)).toEqual(completed.snapshot);
    const bytes = await saved();
    for (const patch of [{ done: true }, { text: 'Stale editor draft', done: false }]) {
      expect(await mutate(second, { op: 'update', id: target.id, expectedRevision: target.revision, patch })).toEqual({
        ok: false, code: 'todo/stale-row', snapshot: completed.snapshot,
      });
      expect(await saved()).toEqual(bytes);
    }
    expect(await snapshot(first)).toEqual(completed.snapshot);
    await unload();
    const removedRoute = await first.request();
    expect(removedRoute.status).toBe(404);
    await removedRoute.text();
    const reopened = await plugin.TodoService.open({ dataDir: join(directory, 'store'), nativeHostId: service.hostId });
    try {
      expect(reopened.snapshotUsers()).toEqual(completed.snapshot);
      expect(reopened.listUsers(reopened.owner)).toEqual(completed.snapshot.items);
      expect(await saved()).toEqual(bytes);
    } finally {
      await reopened.close();
    }
  });

  test('captures receipts inside the serialized local/shared transaction, including same-state CAS', async () => {
    const target = await service.addUser(service.owner, 'Target');
    const control = await service.addUser(service.owner, 'Control');
    const [completed, published, refused, later] = await Promise.all([
      service.mutateUsers({ owner: service.owner, op: 'update', id: target.id, expectedRevision: target.revision, patch: { done: true } }),
      service.readUsers(),
      service.mutateUsers({ owner: service.owner, op: 'update', id: target.id, expectedRevision: target.revision, patch: { done: true } }),
      service.updateUser(control, { text: 'Later control edit' }, control.revision),
    ]);
    expect(completed.ok).toBe(true);
    expect(published).toEqual(completed.snapshot);
    expect(refused).toEqual({ ok: false, code: 'todo/stale-row', snapshot: completed.snapshot });
    expect(completed.snapshot.items.find((row) => row.id === control.id)).toEqual(control);
    expect(service.getUser(control)).toEqual(later);
    const current = service.snapshotUsers();
    const row = current.items.find((entry) => entry.id === target.id)!;
    const bytes = await saved();
    expect(await service.mutateUsers({ owner: service.owner, op: 'update', id: row.id, expectedRevision: row.revision, patch: { done: true } })).toEqual({ ok: true, snapshot: current });
    expect(await saved()).toEqual(bytes);
    // Existing trusted local empty-patch behavior remains a no-op.
    expect(await service.updateUser(row, {}, row.revision)).toEqual(row);
    expect(await saved()).toEqual(bytes);
    const owner = await client();
    const undone = await mutate(owner, { op: 'update', id: row.id, expectedRevision: row.revision, patch: { text: row.text, done: false } });
    expect(undone.ok).toBe(true);
    expect(undone.snapshot.items.find((entry) => entry.id === row.id)).toMatchObject({ id: row.id, text: row.text, done: false, revision: row.revision + 1, createdAt: row.createdAt });
    expect(undone.snapshot.items.find((entry) => entry.id === control.id)).toEqual(later);
  });

  test('distinguishes malformed input, wrong owner and missing rows without selecting claimed scopes or writing', async () => {
    const owner = await client();
    const row = await service.addUser(service.owner, 'Canonical owner');
    const hidden = await service.addUser({ hostId: service.hostId, workspaceId: 'private-workspace', sessionId: null }, 'Private workspace');
    await service.addUser({ hostId: 'other-host', workspaceId: null, sessionId: null }, 'Other host');
    const expected = await snapshot(owner);
    expect(expected.items).toEqual([row]);
    expect(await snapshot(owner, '?hostId=other-host&workspaceId=private-workspace&sessionId=other')).toEqual(expected);
    const bytes = await saved();
    const update = { owner: service.owner, op: 'update', id: row.id, expectedRevision: row.revision, patch: { done: true } };
    for (const claim of [
      { ...service.owner, hostId: 'other-host' },
      { ...service.owner, workspaceId: 'private-workspace' },
      { ...service.owner, sessionId: 'other-session' },
      { ...service.owner, namespace: 'agent' },
    ]) {
      const response = await owner.request('POST', { ...update, owner: claim });
      expect(response.status).toBe(200);
      expect(await response.json()).toEqual({ ok: false, code: 'todo/wrong-owner', snapshot: expected });
    }
    expect(await mutate(owner, { op: 'update', id: hidden.id, expectedRevision: hidden.revision, patch: { done: true } })).toEqual({ ok: false, code: 'todo/not-found', snapshot: expected });
    for (const body of [
      null, [], { op: 'add', text: 'Missing owner' },
      { ...update, owner: { ...service.owner, hostId: 1 } },
      { ...update, owner: { ...service.owner, scope: 'other' } },
      { ...update, owner: { namespace: 'user', hostId: service.hostId } },
      { ...update, expectedRevision: 0 }, { ...update, expectedRevision: 1.5 },
      { ...update, patch: {} }, { ...update, patch: null }, { ...update, patch: [] },
      { ...update, patch: { done: 'true' } }, { ...update, patch: { text: ' ' } },
      { ...update, patch: { revision: 999 } }, { ...update, patch: undefined },
      { owner: service.owner, op: 'add', text: ' ' },
      { ...update, op: 'remove' }, { ...update, op: 'move' }, { ...update, op: 'clearDone' },
      { ...update, scope: { workspaceId: 'private-workspace' } },
    ]) {
      const response = await owner.request('POST', body);
      expect(response.status).toBe(400);
      expect(await response.json()).toEqual({ ok: false, code: 'todo/invalid-request' });
    }
    const handler = ctx.connection.createSharedFetchHandler('/api');
    const malformed = await handler.fetch(new Request(`${origin}${path}`, { method: 'POST', body: '{' }), ctx.connection.browserPeer);
    expect(malformed.status).toBe(400);
    expect(await malformed.json()).toEqual({ ok: false, code: 'todo/invalid-request' });
    expect(await snapshot(owner)).toEqual(expected);
    expect(await saved()).toEqual(bytes);
    expect(service.getUser(hidden)).toEqual(hidden);
  });

  test('requires native carrier authentication and owner admission, not an owner claim', async () => {
    for (const method of ['GET', 'POST']) {
      const response = await fetch(`${origin}${path}?hostId=${service.hostId}`, {
        method, headers: { Origin: origin, 'Content-Type': 'application/json' },
        ...(method === 'POST' ? { body: JSON.stringify({ owner: service.owner, op: 'add', text: 'Unauthenticated' }) } : {}),
      });
      expect(response.status).toBe(401);
      await response.text();
    }
    const crossOrigin = await fetch(`${origin}${path}`, { headers: { Origin: 'https://other.invalid' } });
    expect(crossOrigin.status).toBe(403);
    await crossOrigin.text();
    const viewer = ctx.connection.createPeer({
      principal: { kind: 'share-viewer', shareId: 'test-share', actor: { providerId: 'test-provider', tenantId: 'test-tenant', subjectId: 'test-reader' } },
      interactions: 'none',
    });
    try {
      const handler = ctx.connection.createSharedFetchHandler('/api');
      for (const method of ['GET', 'POST']) {
        const response = await handler.fetch(new Request(`${origin}${path}`, {
          method, ...(method === 'POST' ? { body: JSON.stringify({ owner: service.owner, op: 'add', text: 'Not an owner' }) } : {}),
        }), viewer);
        expect(response.status).toBe(403);
        await response.text();
      }
    } finally {
      await viewer.dispose();
    }
    expect(service.snapshotUsers().items).toEqual([]);
    await expect(saved()).rejects.toMatchObject({ code: 'ENOENT' });
  });

  test('reports a real storage failure separately from malformed input and domain refusal', async () => {
    const owner = await client();
    const added = await mutate(owner, { op: 'add', text: 'Durable before failure' });
    const row = added.snapshot.items[0]!;
    const bytes = await saved();
    const file = join(directory, 'store', 'state.json');
    const backup = join(directory, 'saved.json');
    await rename(file, backup);
    await mkdir(file);
    try {
      const response = await owner.request('POST', { owner: service.owner, op: 'update', id: row.id, expectedRevision: row.revision, patch: { done: true } });
      expect(response.status).toBe(500);
      expect(await response.json()).toEqual({ ok: false, code: 'todo/storage-failure' });
      expect(await snapshot(owner)).toEqual(added.snapshot);
      expect(await readFile(backup)).toEqual(bytes);
    } finally {
      await rm(file, { recursive: true });
      await rename(backup, file);
    }
    expect(await saved()).toEqual(bytes);
  });
});
