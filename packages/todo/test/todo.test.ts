import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import SessionStore, { SessionId } from '@deepseek-ai/dsh-session';
import SessionProjections from '@deepseek-ai/dsh-session-projection';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import Tools from '@deepseek-ai/dsh-tools';
import * as NativeTodo from '@deepseek-ai/dsh-tool-todo';
import { chmod, copyFile, mkdir, mkdtemp, readFile, readdir, rename, rm, stat, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, relative } from 'node:path';
import * as plugin from '../src/index.js';
import { TodoService } from '../src/index.js';
import type { AgentProjection, AgentScope, UserScope, UserTodoRef } from '../src/index.js';

// Synthetic public data in the exact See save() format, not an invented migration schema.
// Reference: gxde-ai-see/src/todo/todomodel.cpp:73-100,108-165, commit
// f7f8afdac9c086f98daea366fc52297bb48f63c9 (analysis/02-feature-matrix.md F050).
const legacyFixture = new URL('../fixtures/todo.json', import.meta.url);
const legacy = JSON.parse(await readFile(legacyFixture, 'utf8')) as {
  version: number;
  items: { id: string; text: string; done: boolean; createdAt: number }[];
};
// Native sources: @deepseek-ai/dsh-tool-todo@0.2.2-rc.1 lib/index.js (todos fold),
// @deepseek-ai/dsh-session-projection@0.2.2-rc.1 lib/types/index.d.ts (snapshot).
// DSH binding: dsh-go/runtime/bridge/dsh-go-bridge/cordis.patch.yml:165-170.
const projections = JSON.parse(await readFile(new URL('../fixtures/native-projections.json', import.meta.url), 'utf8')) as {
  initial: AgentProjection;
  replacement: AgentProjection;
  nextTurn: AgentProjection;
};

const userScope: UserScope = { hostId: 'host-a', workspaceId: 'workspace-a', sessionId: null };
const agentScope: AgentScope = { hostId: 'host-a', workspaceId: 'workspace-a', sessionId: 'session-a' };
let directory: string;
let services: TodoService[];
let contexts: Context[];

beforeEach(async () => {
  directory = await mkdtemp(join(tmpdir(), 'gxde-todo-'));
  services = [];
  contexts = [];
});

afterEach(async () => {
  for (const ctx of contexts.reverse()) await ctx.fiber.dispose();
  for (const service of services.reverse()) await service.close();
  await rm(directory, { recursive: true, force: true });
});

async function openStore(subdirectory = 'store'): Promise<TodoService> {
  const service = await TodoService.open({ dataDir: join(directory, subdirectory), nativeHostId: userScope.hostId });
  services.push(service);
  return service;
}

function context(): Context {
  const ctx = new Context();
  contexts.push(ctx);
  return ctx;
}

describe('GXDE user todos and native agent snapshots', () => {
  test('migrates actual todo.json read-only, preserving identities, ordering and completion across reopening', async () => {
    const source = join(directory, 'todo.json');
    await copyFile(legacyFixture, source);
    await chmod(source, 0o444);
    const before = await stat(source);
    const bytes = await readFile(source);
    const store = await openStore();
    const existing = await store.addUser(userScope, 'Keep this existing user todo');
    const otherScope = { ...userScope, workspaceId: 'unrelated-workspace' };
    await store.importLegacy(otherScope, source);
    const otherUser = store.listUsers(otherScope)[0]!;
    await store.updateUser(otherUser, { text: 'Keep this other workspace edit', done: true }, otherUser.revision);
    const others = store.listUsers(otherScope);
    const observed = await store.importAgentProjection(agentScope, projections.initial);
    const task = store.taskReference(observed, 0);
    const link = await store.link(existing, task);
    const migrated = await store.importLegacy(userScope, source);
    expect(migrated.imported.map((ref) => ref.id)).toEqual(legacy.items.map((item) => item.id));
    expect(store.listUsers(userScope).map((user) => user.id)).toEqual([...legacy.items.map((item) => item.id), existing.id]);
    expect(store.listUsers(userScope).slice(0, legacy.items.length).map(({ id, text, done, createdAt }) => ({ id, text, done, createdAt }))).toEqual(legacy.items);
    expect(store.getUser(existing)).toEqual(existing);
    expect(store.listUsers(otherScope)).toEqual(others);
    expect(store.getAgentSnapshot(agentScope)).toEqual(observed);
    expect(store.linksFor(existing)).toEqual([link]);
    // Two same-title user todos remain two distinct identities.
    const [first, removed] = store.listUsers(userScope);
    const updated = await store.updateUser(first!, { done: true, text: 'User-edited checklist' }, first!.revision);
    await store.removeUser(removed!, removed!.revision);
    const importedLink = await store.link(updated, task);
    const saved = await readFile(join(directory, 'store', 'state.json'));
    await store.close();
    const reopened = await openStore();
    const repeated = await reopened.importLegacy(userScope, source);
    expect(repeated.imported).toEqual([]);
    expect(repeated.skipped.map((ref) => ref.id)).toEqual(legacy.items.map((item) => item.id));
    expect(reopened.getUser(first!)).toEqual(updated);
    expect(reopened.getUser(removed!)).toBeUndefined();
    expect(reopened.getUser(existing)).toEqual(existing);
    expect(reopened.listUsers(otherScope)).toEqual(others);
    expect(reopened.getAgentSnapshot(agentScope)).toEqual(observed);
    expect(reopened.linksFor(existing)).toEqual([link]);
    expect(reopened.linksFor(updated)).toEqual([importedLink]);
    expect(await readFile(join(directory, 'store', 'state.json'))).toEqual(saved);
    expect(await readFile(source)).toEqual(bytes);
    const after = await stat(source);
    expect([after.ino, after.mtimeMs, after.size]).toEqual([before.ino, before.mtimeMs, before.size]);
  });

  test('rejects malformed and ambiguous migration atomically and never rewrites the source', async () => {
    const source = join(directory, 'todo.json');
    const store = await openStore();
    const existing = await store.addUser(userScope, 'Keep the current user state');
    const saved = await readFile(join(directory, 'store', 'state.json'));
    const invalidInputs = [
      '{"version":1,"items":',
      JSON.stringify({ ...legacy, items: [...legacy.items, { ...legacy.items[0], id: 'invalid-completion', done: 'yes' }] }),
      JSON.stringify({ ...legacy, items: [...legacy.items, { ...legacy.items[0], text: 'Conflicting duplicate identity' }] }),
      Buffer.concat([Buffer.from('{"version":1,"items":[{"id":"invalid-utf8","text":"'), Buffer.from([0xff]), Buffer.from('","done":false,"createdAt":1}]}')]),
    ];
    for (const invalid of invalidInputs) {
      await writeFile(source, invalid);
      await expect(store.importLegacy(userScope, source)).rejects.toThrow();
      expect(store.listUsers(userScope)).toEqual([existing]);
      expect(await readFile(join(directory, 'store', 'state.json'))).toEqual(saved);
      expect(await readFile(source)).toEqual(Buffer.from(invalid));
    }
    await expect(store.importLegacy(userScope, join(directory, 'missing.json'))).rejects.toThrow();
    await store.importLegacy(userScope, legacyFixture.pathname);
    expect(store.listUsers(userScope).map((user) => user.id)).toEqual([...legacy.items.map((item) => item.id), existing.id]);
  });

  test('rejects an exact existing user identity conflict without importing earlier valid items', async () => {
    const store = await openStore();
    const existing = await store.addUser(userScope, 'Never overwrite this user item');
    const source = join(directory, 'conflict.json');
    const bytes = JSON.stringify({ ...legacy, items: [...legacy.items, { id: existing.id, text: 'Conflicting legacy content', done: true, createdAt: existing.createdAt }] });
    await writeFile(source, bytes);
    const saved = await readFile(join(directory, 'store', 'state.json'));
    await expect(store.importLegacy(userScope, source)).rejects.toThrow('Legacy identity conflicts with an existing user todo');
    expect(store.listUsers(userScope)).toEqual([existing]);
    expect(await readFile(join(directory, 'store', 'state.json'))).toEqual(saved);
    expect(await readFile(source, 'utf8')).toBe(bytes);
    await store.importLegacy(userScope, legacyFixture.pathname);
    expect(store.listUsers(userScope).map((user) => user.id)).toEqual([...legacy.items.map((item) => item.id), existing.id]);
  });

  test('skips known identities from a changed new file without merging edits or resurrecting deletion', async () => {
    let store = await openStore();
    await store.importLegacy(userScope, legacyFixture.pathname);
    const [first, removed] = store.listUsers(userScope);
    const updated = await store.updateUser(first!, { text: 'Keep my newer user edit', done: true }, first!.revision);
    await store.removeUser(removed!, removed!.revision);
    const users = store.listUsers(userScope);
    const saved = await readFile(join(directory, 'store', 'state.json'));
    await store.close();
    store = await openStore();
    const source = join(directory, 'different-todo.json');
    const bytes = JSON.stringify({ ...legacy, items: legacy.items.map((item) => ({ ...item, text: `Different source: ${item.text}`, done: !item.done, createdAt: item.createdAt + 1 })) });
    await writeFile(source, bytes);
    const result = await store.importLegacy(userScope, source);
    expect(result.imported).toEqual([]);
    expect(result.skipped.map((ref) => ref.id)).toEqual(legacy.items.map((item) => item.id));
    expect(store.listUsers(userScope)).toEqual(users);
    expect(store.getUser(first!)).toEqual(updated);
    expect(store.getUser(removed!)).toBeUndefined();
    expect(await readFile(join(directory, 'store', 'state.json'))).toEqual(saved);
    expect(await readFile(source, 'utf8')).toBe(bytes);
  });

  test('accepts a relative local selection but rejects remote, device, directory and oversized inputs without writes', async () => {
    const source = join(directory, 'selected.json');
    await copyFile(legacyFixture, source);
    const store = await openStore();
    await store.importLegacy(userScope, relative(process.cwd(), source));
    const users = store.listUsers(userScope);
    const saved = await readFile(join(directory, 'store', 'state.json'));
    const oversized = join(directory, 'oversized.json');
    await writeFile(oversized, ' '.repeat(8 * 1024 * 1024) + JSON.stringify(legacy));
    for (const selected of [
      `/${source}`, `file://${source}`, 'https://example.invalid/todo.json', 'smb://server/share/todo.json',
      '\\\\server\\share\\todo.json', '\\\\.\\NUL', 'C:\\todo.json', '/dev/null', '/proc/self/fd/0', directory, oversized,
    ]) {
      await expect(store.importLegacy(userScope, selected)).rejects.toThrow();
      expect(store.listUsers(userScope)).toEqual(users);
      expect(await readFile(join(directory, 'store', 'state.json'))).toEqual(saved);
    }
  });

  test('isolates namespace, host, workspace and session identities rather than display text', async () => {
    const store = await openStore();
    const otherHost = { ...userScope, hostId: 'host-b' };
    const otherWorkspace = { ...userScope, workspaceId: 'workspace-b' };
    for (const scope of [userScope, otherHost, otherWorkspace]) await store.importLegacy(scope, legacyFixture.pathname);
    const user = store.listUsers(userScope)[0]!;
    const other = store.listUsers(otherHost)[0]!;
    expect(user.id).toBe(other.id);
    await store.updateUser(user, { done: true }, user.revision);
    expect(store.getUser(other)?.done).toBe(false);
    expect(store.listUsers(otherWorkspace)[0]?.done).toBe(false);
    for (const scope of [agentScope, { ...agentScope, hostId: 'host-b' }, { ...agentScope, workspaceId: 'workspace-b' }, { ...agentScope, sessionId: 'session-b' }]) {
      await store.importAgentProjection(scope, projections.initial);
    }
    const local = store.taskReference(store.getAgentSnapshot(agentScope)!, 0);
    expect(store.linksFor(user)).toEqual([]);
    await expect(store.link(other, local)).rejects.toThrow('host and workspace');
    await expect(store.link(store.listUsers(otherWorkspace)[0]!, local)).rejects.toThrow('host and workspace');
    await expect(store.updateUser(local as unknown as UserTodoRef, { done: true }, 1)).rejects.toThrow('user namespace');
    await store.removeAgentSession(agentScope);
    expect(store.getAgentSnapshot(agentScope)).toBeUndefined();
    expect(store.getAgentSnapshot({ ...agentScope, sessionId: 'session-b' })?.todos).toEqual(projections.initial.values.todos);
    expect(store.getAgentSnapshot({ ...agentScope, hostId: 'host-b' })?.todos).toEqual(projections.initial.values.todos);
    expect(store.getAgentSnapshot({ ...agentScope, workspaceId: 'workspace-b' })?.todos).toEqual(projections.initial.values.todos);
    expect(store.getUser(user)?.done).toBe(true);
  });

  test('links only explicit exact snapshots, persists them, and cleans both endpoints independently', async () => {
    let store = await openStore();
    const user = await store.addUser(userScope, legacy.items[0]!.text);
    const initial = await store.importAgentProjection(agentScope, projections.initial);
    const oldRef = store.taskReference(initial, 0);
    expect(store.linksFor(user)).toEqual([]);
    const linked = await store.link(user, oldRef);
    expect(await store.link(user, oldRef)).toEqual(linked);
    await store.close();
    store = await openStore();
    expect(store.linksFor(user)).toEqual([linked]);
    expect(store.getAgentSnapshot(agentScope)?.todos).toEqual(projections.initial.values.todos);
    const replacement = await store.importAgentProjection(agentScope, projections.replacement);
    expect(store.getUser(user)).toEqual(user);
    expect(store.linksFor(user)).toEqual([]);
    await expect(store.link(user, oldRef)).rejects.toThrow('stale');
    const newRef = store.taskReference(replacement, 1);
    const newLink = await store.link(user, newRef);
    expect(await store.unlink(user, newRef)).toBe(true);
    expect(await store.unlink(user, newRef)).toBe(false);
    await store.link(user, newRef);
    await store.importAgentProjection(agentScope, projections.nextTurn);
    expect(store.getAgentSnapshot(agentScope)?.todos).toBeNull();
    expect(store.linksFor(user)).toEqual([]);
    expect(store.getUser(user)?.done).toBe(false);
    const resumed = await store.importAgentProjection(agentScope, { ...projections.initial, asOfSeq: 10 });
    await store.link(user, store.taskReference(resumed, 0));
    await store.removeAgentSession(agentScope);
    expect(store.linksFor(user)).toEqual([]);
    expect(store.getUser(user)).toEqual(user);
    const surviving = await store.importAgentProjection(agentScope, { ...projections.initial, asOfSeq: 11 });
    const survivor = store.taskReference(surviving, 0);
    await store.link(user, survivor);
    await store.removeUser(user, user.revision);
    expect(store.linksFor(survivor)).toEqual([]);
    expect(store.getAgentSnapshot(agentScope)?.todos).toEqual(projections.initial.values.todos);
    expect(newLink.agent.asOfSeq).toBe(projections.replacement.asOfSeq);
  });

  test('never resurrects a removed snapshot reference when sequence and index are reused after reopening', async () => {
    let store = await openStore();
    const user = await store.addUser(userScope, 'Keep the explicit user link identity');
    const original = await store.importAgentProjection(agentScope, projections.initial);
    const savedRef = store.taskReference(original, 0);
    await store.link(user, savedRef);
    await store.removeAgentSession(agentScope);
    await store.close();
    store = await openStore();
    const replacement = { ...projections.replacement, asOfSeq: original.asOfSeq };
    const restored = await store.importAgentProjection(agentScope, replacement);
    const currentRef = store.taskReference(restored, 0);
    expect(currentRef.snapshotId).not.toBe(savedRef.snapshotId);
    await expect(store.link(user, savedRef)).rejects.toThrow('stale');
    const link = await store.link(user, currentRef);
    expect(store.linksFor(savedRef)).toEqual([]);
    expect(await store.unlink(user, savedRef)).toBe(false);
    expect(store.linksFor(currentRef)).toEqual([link]);
    await store.close();
    store = await openStore();
    expect(store.taskReference(store.getAgentSnapshot(agentScope)!, 0)).toEqual(currentRef);
    await expect(store.link(user, savedRef)).rejects.toThrow('stale');
    // Re-reading the identical live observation keeps its identity and existing links.
    const repeated = await store.importAgentProjection(agentScope, replacement);
    expect(repeated.snapshotId).toBe(currentRef.snapshotId);
    expect(store.linksFor(currentRef)).toEqual([link]);
    // Even unchanged task text at a new native watermark is a new snapshot.
    const next = await store.importAgentProjection(agentScope, { ...replacement, asOfSeq: replacement.asOfSeq + 1 });
    expect(next.snapshotId).not.toBe(currentRef.snapshotId);
    await expect(store.link(user, currentRef)).rejects.toThrow('stale');
    expect(store.linksFor(user)).toEqual([]);
    expect(store.getUser(user)).toEqual(user);
  });

  test('rejects selecting from an observed snapshot after a different task replaces its index', async () => {
    const store = await openStore();
    const user = await store.addUser(userScope, 'Link only the task that was displayed');
    const observed = await store.importAgentProjection(agentScope, projections.initial);
    const replacement = await store.importAgentProjection(agentScope, projections.replacement);
    expect(observed.todos![0]!.content).not.toBe(replacement.todos![0]!.content);
    // The UI retained snapshot A but has not yet created its task reference.
    expect(() => store.taskReference(observed, 0)).toThrow('stale');
    expect(store.linksFor(user)).toEqual([]);
    const selected = store.taskReference(replacement, 0);
    const link = await store.link(user, selected);
    expect(link.agent.snapshotId).toBe(replacement.snapshotId);
    expect(store.linksFor(user)).toEqual([link]);
    expect(store.getUser(user)).toEqual(user);
  });

  test('rejects stale/conflicting projections and keeps immutable, non-aliased snapshots', async () => {
    const store = await openStore();
    const mutable = structuredClone(projections.initial) as { asOfSeq: number; values: { todos: { content: string; status: 'pending' }[] } };
    const pending = store.importAgentProjection(agentScope, mutable);
    mutable.values.todos[0]!.content = 'Changed by caller after scheduling';
    const saved = await pending;
    if (!projections.initial.values.todos) throw new Error('Fixture must contain initial agent tasks');
    expect(saved.todos).toEqual(projections.initial.values.todos);
    expect(() => { (saved.todos![0] as { content: string }).content = 'Corruption'; }).toThrow();
    await expect(store.importAgentProjection(agentScope, { ...projections.replacement, asOfSeq: saved.asOfSeq })).rejects.toThrow('Conflicting');
    await expect(store.importAgentProjection(agentScope, { ...projections.initial, asOfSeq: 3 })).rejects.toThrow('Stale');
    await expect(store.importAgentProjection(agentScope, { asOfSeq: 5, values: {} })).rejects.toThrow('unavailable');
    await expect(store.importAgentProjection(agentScope, { asOfSeq: 5, values: { todos: [{ content: 'same', status: 'pending' }, { content: 'same', status: 'completed' }] } })).rejects.toThrow('unique');
    expect(store.getAgentSnapshot(agentScope)).toEqual(saved);
  });

  test('serializes local mutations, rejects stale user edits and drains before close', async () => {
    const store = await openStore();
    const user = await store.addUser(userScope, 'One independent user todo');
    const results = await Promise.allSettled([
      store.updateUser(user, { done: true }, user.revision),
      store.updateUser(user, { text: 'Stale client edit' }, user.revision),
    ]);
    expect(results.map((result) => result.status)).toEqual(['fulfilled', 'rejected']);
    expect(store.getUser(user)?.text).toBe(user.text);
    expect(store.getUser(user)?.done).toBe(true);
    const pending = Array.from({ length: 8 }, (_, index) => store.addUser(userScope, `Offline item ${index}`));
    const closing = store.close();
    const created = await Promise.all(pending);
    await closing;
    const reopened = await openStore();
    for (const entry of created) expect(reopened.getUser(entry)).toEqual(entry);
    expect(reopened.getUser(user)?.done).toBe(true);
    await expect(TodoService.open({ dataDir: join(directory, 'store', '.'), nativeHostId: 'host-a' })).rejects.toThrow('already open');
  });

  test('allows exactly one concurrent writer through canonical and symlinked data directories', async () => {
    const canonical = join(directory, 'store');
    const alias = join(directory, 'store-alias');
    await mkdir(canonical);
    await symlink(canonical, alias, 'dir');
    const attempts = await Promise.allSettled([canonical, alias].map((dataDir) => TodoService.open({ dataDir, nativeHostId: userScope.hostId })));
    let owner: TodoService | undefined;
    for (const attempt of attempts) {
      if (attempt.status === 'fulfilled') {
        services.push(attempt.value);
        owner = attempt.value;
      } else {
        expect(String(attempt.reason)).toContain('already open');
      }
    }
    expect(attempts.map((attempt) => attempt.status).sort()).toEqual(['fulfilled', 'rejected']);
    const created = await owner!.addUser(userScope, 'Persist only the owning service');
    const saved = await readFile(join(canonical, 'state.json'));
    await expect(TodoService.open({ dataDir: alias, nativeHostId: userScope.hostId })).rejects.toThrow('already open');
    expect(await readFile(join(canonical, 'state.json'))).toEqual(saved);
    await owner!.close();
    const reopened = await openStore();
    expect(reopened.getUser(created)).toEqual(created);
  });

  test('fails durable writes without changing memory and leaves no temporary files', async () => {
    const store = await openStore();
    const user = await store.addUser(userScope, 'Keep until committed');
    const file = join(directory, 'store', 'state.json');
    const backup = join(directory, 'saved.json');
    await rename(file, backup);
    await mkdir(file);
    await expect(store.updateUser(user, { done: true }, user.revision)).rejects.toThrow();
    expect(store.getUser(user)).toEqual(user);
    expect((await readdir(join(directory, 'store'))).filter((name) => name.startsWith('.state-'))).toEqual([]);
    await rm(file, { recursive: true });
    await rename(backup, file);
    const updated = await store.updateUser(user, { done: true }, user.revision);
    await store.close();
    const reopened = await openStore();
    expect(reopened.getUser(user)).toEqual(updated);
  });

  test('refuses corrupt durable data instead of silently resetting it', async () => {
    const path = join(directory, 'store');
    await mkdir(path);
    const corrupt = '{"version":1,"users":';
    await writeFile(join(path, 'state.json'), corrupt);
    await expect(TodoService.open({ dataDir: path, nativeHostId: 'host-a' })).rejects.toThrow();
    expect(await readFile(join(path, 'state.json'), 'utf8')).toBe(corrupt);
    await rename(join(path, 'state.json'), join(directory, 'corrupt.json'));
    const recovered = await openStore();
    const user = await recovered.addUser(userScope, 'Writer lock released after a load failure');
    await recovered.close();
    expect((await openStore()).getUser(user)).toEqual(user);
  });

  test('registers a real Cordis service and unregisters while draining accepted writes', async () => {
    const ctx = context();
    const fiber = await ctx.plugin(plugin, { dataDir: join(directory, 'store'), nativeHostId: 'host-a' });
    const service = ctx.get('gxdeTodo')!;
    const pending = service.addUser(userScope, 'Accepted before unload');
    await fiber.dispose();
    const user = await pending;
    expect(ctx.get('gxdeTodo')).toBeUndefined();
    expect(() => service.listUsers(userScope)).toThrow('closed');
    await expect(service.addUser(userScope, 'After unload')).rejects.toThrow('closed');
    const reopened = await openStore();
    expect(reopened.getUser(user)?.text).toBe('Accepted before unload');
  });

  test('reads the actual DSH todos projection without appending events or touching user todos', async () => {
    const ctx = context();
    await ctx.plugin(plugin, { dataDir: join(directory, 'store'), nativeHostId: 'host-a' });
    const service = ctx.get('gxdeTodo')!;
    await expect(service.syncAgentSession(agentScope)).rejects.toThrow('unavailable');
    await ctx.plugin(SessionStore);
    const projectionFiber = await ctx.plugin(SessionProjections);
    const sessions = ctx.get('sessions')!;
    const session = sessions.create(SessionId(agentScope.sessionId));
    await expect(service.syncAgentSession(agentScope)).rejects.toThrow('projection is unavailable');
    await ctx.plugin(SystemPrompt, {});
    await ctx.plugin(Tools);
    await ctx.plugin(NativeTodo, { allowParallelInProgress: true });
    const initial = await service.syncAgentSession(agentScope);
    expect(initial.todos).toBeNull();
    expect(initial.asOfSeq).toBe(-1);
    // Append the real native event to the real in-memory session; no model or fake service.
    session.append('todo/write', { todos: projections.initial.values.todos!.map((item) => ({ ...item })) });
    const user = await service.addUser(userScope, legacy.items[0]!.text);
    const before = session.seq;
    const observed = await service.syncAgentSession(agentScope);
    if (!projections.initial.values.todos) throw new Error('Fixture must contain initial agent tasks');
    expect(observed.todos).toEqual(projections.initial.values.todos);
    expect(session.seq).toBe(before);
    const ref = service.taskReference(observed, 0);
    const linked = await service.link(user, ref);
    const nativeBefore = ctx.get('sessionProjections')!.snapshot(session, ['todos']);
    for (let attempt = 0; attempt < 2; attempt++) {
      await service.importLegacy(userScope, legacyFixture.pathname);
      expect(session.seq).toBe(before);
      expect(ctx.get('sessionProjections')!.snapshot(session, ['todos'])).toEqual(nativeBefore);
      expect(service.getAgentSnapshot(agentScope)).toEqual(observed);
      expect(service.linksFor(user)).toEqual([linked]);
      expect(service.getUser(user)).toEqual(user);
    }
    session.append('todo/write', { todos: projections.replacement.values.todos!.map((item) => ({ ...item })) });
    expect(service.getAgentSnapshot(agentScope)).toEqual(observed);
    await service.syncAgentSession(agentScope);
    expect(service.getUser(user)).toEqual(user);
    expect(service.linksFor(user)).toEqual([]);
    session.append('turn/start', { turn: 1 });
    expect((await service.syncAgentSession(agentScope)).todos).toBeNull();
    await expect(service.syncAgentSession({ ...agentScope, hostId: 'remote-host' })).rejects.toThrow('host');
    await expect(service.syncAgentSession({ ...agentScope, sessionId: 'absent-session' })).rejects.toThrow('not found');
    await expect(service.syncAgentSession({ ...agentScope, workspaceId: 'wrong-workspace' })).rejects.toThrow('another workspace');
    sessions.create(SessionId('race-session'));
    const results = await Promise.allSettled([
      service.syncAgentSession({ ...agentScope, sessionId: 'race-session' }),
      service.syncAgentSession({ ...agentScope, sessionId: 'race-session', workspaceId: 'wrong-workspace' }),
    ]);
    expect(results.map((result) => result.status)).toEqual(['fulfilled', 'rejected']);
    await projectionFiber.dispose();
    await expect(service.syncAgentSession(agentScope)).rejects.toThrow('unavailable');
    expect(service.getUser(user)).toEqual(user);
  });

  test('no-config activation uses DSH_HOME and the shared local host identity', async () => {
    // A separate process keeps the environment override isolated from other package tests.
    const entry = new URL('../src/index.ts', import.meta.url).href;
    const script = `import { Context } from '@deepseek-ai/cordis';
      import * as plugin from ${JSON.stringify(entry)};
      const ctx = new Context();
      await ctx.plugin(plugin);
      const service = ctx.get('gxdeTodo');
      await service.addUser({hostId: service.hostId, workspaceId: null, sessionId: null}, 'Default local todo');
      await ctx.fiber.dispose();`;
    const child = Bun.spawn([process.execPath, '--eval', script], { env: { ...process.env, DSH_HOME: directory }, stdout: 'ignore', stderr: 'pipe' });
    const [exitCode, stderr] = await Promise.all([child.exited, new Response(child.stderr).text()]);
    if (exitCode !== 0) throw new Error(stderr);
    const hostId = (await readFile(join(directory, 'gxde', 'host-id'), 'utf8')).trim();
    const saved = JSON.parse(await readFile(join(directory, 'gxde', 'todo', 'state.json'), 'utf8'));
    expect(saved.users.map((user: { hostId: string; text: string }) => ({ hostId: user.hostId, text: user.text }))).toEqual([{ hostId, text: 'Default local todo' }]);
  });
});
