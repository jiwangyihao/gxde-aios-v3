import type { Context } from '@deepseek-ai/cordis';
import { dshHomePath } from '@deepseek-ai/dsh-home-paths';
import { resolveHostId } from '@gxde-aios/plugin-kit/host';
import { localInputPath, readSelectedIndex } from '@gxde-aios/plugin-kit/local-input';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { agentKey, agentRef, agentScope, assertLinkScope, boolean, findTask, identifier, integer, record, scopeKey, snapshot, text, TodoStorage, userKey, userRef, userScope } from './storage.js';
import { userTodoRoute } from './route.js';
import { addUser, changeUsers, membershipChanged, moveUser, parseUserRequest, removeUser, requireUser, sameOwner, TodoError, updateUser, userPatch, userSnapshot } from './user-state.js';
import { mountTodoPanel } from './panel.js';
import type { AgentProjection, AgentScope, AgentSnapshot, AgentTaskRef, Config, ImportResult, TodoLink, UserScope, UserTodo, UserTodoOwner, UserTodoPatch, UserTodoRef, UserTodoResponse, UserTodoSnapshot } from './types.js';

export type * from './types.js';
export const name = 'gxde-plugin-todo';

// Read-only structural slices of @deepseek-ai/dsh-session and
// @deepseek-ai/dsh-session-projection@0.2.2-rc.1, lib/types/index.d.ts.
// No second tool, session log, transport, or invented host method is installed.
interface NativeSession { readonly id: string }
interface NativeSessions { get(id: string): NativeSession | undefined }
interface NativeProjections { snapshot(session: NativeSession, keys: readonly ['todos']): AgentProjection }

/** Local durable user todos plus an explicitly refreshed, read-only native agent mirror. */
export class TodoService {
  readonly owner: UserTodoOwner;

  private constructor(private readonly store: TodoStorage, readonly hostId: string, private readonly ctx: Context | undefined) {
    this.owner = Object.freeze({ namespace: 'user', hostId, workspaceId: null, sessionId: null });
  }

  static async open(config: Config = {}, ctx?: Context): Promise<TodoService> {
    const dataDir = config.dataDir === undefined ? dshHomePath('gxde', 'todo') : resolve(identifier(config.dataDir));
    const hostId = resolveHostId(config.nativeHostId);
    return new TodoService(await TodoStorage.open(dataDir), hostId, ctx);
  }

  listUsers(scope: UserScope): readonly UserTodo[] {
    this.store.assertOpen();
    const key = scopeKey(userScope(scope));
    return Object.freeze(this.store.state.users.filter((user) => scopeKey(user) === key));
  }

  getUser(ref: UserTodoRef): UserTodo | undefined {
    this.store.assertOpen();
    const key = userKey(userRef(ref));
    return this.store.state.users.find((user) => userKey(user) === key);
  }

  /** Trusted local scope access; the transport always selects this service's canonical owner. */
  snapshotUsers(scope: UserScope = this.owner): UserTodoSnapshot {
    this.store.assertOpen();
    return userSnapshot(this.store.state, userScope(scope));
  }

  /** Public reads wait for queued durability work without changing the stored state. */
  readUsers(): Promise<UserTodoSnapshot> {
    return this.store.transact((state) => ({ state, value: userSnapshot(state, this.owner) }));
  }

  /** Validate before queuing; the claimed owner never selects a storage scope. */
  mutateUsers(input: unknown): Promise<UserTodoResponse> {
    const { owner, mutation } = parseUserRequest(input);
    return this.store.transact<UserTodoResponse>((state) => {
      try {
        if (!sameOwner(owner, this.owner)) throw new TodoError('todo/wrong-owner');
        const next = changeUsers(state, this.owner, mutation);
        return { state: next, value: { ok: true, snapshot: userSnapshot(next, this.owner) } };
      } catch (error) {
        if (!(error instanceof TodoError)) throw error;
        return { state, value: { ok: false, code: error.code, snapshot: userSnapshot(state, this.owner) } };
      }
    });
  }

  async addUser(scope: UserScope, content: string): Promise<UserTodo> {
    const identity = userScope(scope);
    const value = text(content);
    return this.store.transact((state) => addUser(state, identity, value));
  }

  async updateUser(ref: UserTodoRef, changes: UserTodoPatch, expectedRevision: number): Promise<UserTodo> {
    const identity = userRef(ref);
    const revision = integer(expectedRevision, 1);
    const patch = userPatch(changes);
    return this.store.transact((state) => updateUser(state, identity, patch, revision));
  }

  async removeUser(ref: UserTodoRef, expectedRevision: number): Promise<void> {
    const identity = userRef(ref);
    const revision = integer(expectedRevision, 1);
    return this.store.transact((state) => removeUser(state, identity, revision));
  }

  async moveUser(ref: UserTodoRef, beforeId: string | null, expectedOrderRevision: string): Promise<void> {
    const identity = userRef(ref);
    const before = beforeId === null ? null : identifier(beforeId);
    const revision = identifier(expectedOrderRevision);
    return this.store.transact((state) => moveUser(state, identity, before, revision));
  }

  /**
   * Read only the actual See version-1 envelope. Source: gxde-ai-see
   * src/todo/todomodel.cpp:73-100,108-165. Nothing ever writes to todo.json.
   * Imported identities are remembered after deletion to make migration repeatable
   * without overwriting edits, completion, or deliberate user deletion.
   * A skipped identity does not imply equal source contents: no incoming fields
   * are merged, including when another file reuses an already-imported identity.
   */
  async importLegacy(scope: UserScope, sourcePath: string): Promise<ImportResult> {
    const identity = userScope(scope);
    this.store.assertOpen();
    const source = localInputPath(sourcePath);
    const bytes = await readSelectedIndex(source, 8 * 1024 * 1024);
    const input = record(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)));
    if (input.version !== 1 || !Array.isArray(input.items)) throw new TypeError('Expected See todo.json version 1 with items');
    const seen = new Set<string>();
    const users = input.items.map((value): UserTodo => {
      const item = record(value);
      const id = identifier(item.id);
      if (seen.has(id)) throw new TypeError('Duplicate legacy todo identity');
      seen.add(id);
      const createdAt = integer(item.createdAt);
      return Object.freeze({ ...identity, namespace: 'user', id, text: text(item.text), done: boolean(item.done), createdAt, updatedAt: createdAt, revision: 1 });
    });
    return this.store.transact((state) => {
      const known = new Set(state.imports.map(userKey));
      const existing = new Set(state.users.map(userKey));
      const imported: UserTodo[] = [];
      const skipped: UserTodoRef[] = [];
      for (const user of users) {
        const key = userKey(user);
        if (known.has(key)) skipped.push(userRef(user));
        else {
          if (existing.has(key)) throw new Error('Legacy identity conflicts with an existing user todo');
          imported.push(user);
        }
      }
      const refs = imported.map(userRef);
      return {
        state: imported.length ? { ...membershipChanged(state, identity, [...imported, ...state.users]), imports: [...state.imports, ...refs] } : state,
        value: Object.freeze({ imported: Object.freeze(refs), skipped: Object.freeze(skipped) }),
      };
    });
  }

  getAgentSnapshot(scope: AgentScope): AgentSnapshot | undefined {
    this.store.assertOpen();
    const key = scopeKey(agentScope(scope));
    return this.store.state.agents.find((entry) => scopeKey(entry) === key);
  }

  /**
   * Explicitly cache an existing native todos projection; never execute todo_write.
   * Source: @deepseek-ai/dsh-tool-todo@0.2.2-rc.1 lib/index.js registers
   * todos from todo/write and clears it on turn/start. It has no stable item IDs.
   * A new observation invalidates old links, even if the text happens to match.
   */
  async importAgentProjection(scope: AgentScope, projection: AgentProjection): Promise<AgentSnapshot> {
    return this.saveAgentSnapshot(snapshot(agentScope(scope), projection));
  }

  private saveAgentSnapshot(entry: Omit<AgentSnapshot, 'snapshotId'>, native = false): Promise<AgentSnapshot> {
    const key = scopeKey(entry);
    return this.store.transact((state) => {
      if (native && state.agents.some((item) => item.hostId === entry.hostId && item.sessionId === entry.sessionId && item.workspaceId !== entry.workspaceId)) {
        throw new Error('Native session is already associated with another workspace');
      }
      const previous = state.agents.find((item) => scopeKey(item) === key);
      if (previous && previous.asOfSeq > entry.asOfSeq) throw new Error('Stale agent projection');
      if (previous && previous.asOfSeq === entry.asOfSeq) {
        if (JSON.stringify(previous.todos) !== JSON.stringify(entry.todos)) throw new Error('Conflicting agent projection at the same sequence');
        return { state, value: previous };
      }
      const saved = Object.freeze({ ...entry, snapshotId: randomUUID() });
      return {
        state: { ...state, agents: [...state.agents.filter((item) => scopeKey(item) !== key), saved], links: state.links.filter((link) => scopeKey(link.agent) !== key) },
        value: saved,
      };
    });
  }

  /**
   * Optional explicit refresh using the canonical DSH services. The caller supplies
   * workspace identity: DSH Session.id is authoritative, not its cwd/display title.
   * No subscription, polling, native writes, or remote synchronization is implied.
   */
  async syncAgentSession(scope: AgentScope): Promise<AgentSnapshot> {
    const identity = agentScope(scope);
    this.store.assertOpen();
    if (identity.hostId !== this.hostId) throw new Error('Native DSH host does not match this identity');
    const sessions = this.ctx?.get('sessions') as NativeSessions | undefined;
    const projections = this.ctx?.get('sessionProjections') as NativeProjections | undefined;
    if (!sessions || !projections) throw new Error('Native DSH session services are unavailable');
    const session = sessions.get(identity.sessionId);
    if (!session || session.id !== identity.sessionId) throw new Error('Native DSH session not found');
    return this.saveAgentSnapshot(snapshot(identity, projections.snapshot(session, ['todos'])), true);
  }

  /** Select only from the snapshot the caller observed; never substitute current tasks. */
  taskReference(observed: AgentSnapshot, index: number): AgentTaskRef {
    this.store.assertOpen();
    const ref = agentRef({ ...observed, index });
    if (!findTask(this.store.state, ref)) throw new Error('Agent task reference is absent or stale');
    return ref;
  }

  async link(user: UserTodoRef, agent: AgentTaskRef): Promise<TodoLink> {
    const value = Object.freeze({ user: userRef(user), agent: agentRef(agent) });
    assertLinkScope(value);
    return this.store.transact((state) => {
      requireUser(state, value.user);
      if (!findTask(state, value.agent)) throw new Error('Agent task reference is absent or stale');
      const previous = state.links.find((link) => userKey(link.user) === userKey(value.user) && agentKey(link.agent) === agentKey(value.agent));
      return previous ? { state, value: previous } : { state: { ...state, links: [...state.links, value] }, value };
    });
  }

  linksFor(ref: UserTodoRef | AgentTaskRef): readonly TodoLink[] {
    this.store.assertOpen();
    if (ref.namespace === 'user') {
      const key = userKey(userRef(ref));
      return Object.freeze(this.store.state.links.filter((link) => userKey(link.user) === key));
    }
    const key = agentKey(agentRef(ref));
    return Object.freeze(this.store.state.links.filter((link) => agentKey(link.agent) === key));
  }

  async unlink(user: UserTodoRef, agent: AgentTaskRef): Promise<boolean> {
    const u = userKey(userRef(user));
    const a = agentKey(agentRef(agent));
    return this.store.transact((state) => {
      const links = state.links.filter((link) => userKey(link.user) !== u || agentKey(link.agent) !== a);
      return { state: links.length === state.links.length ? state : { ...state, links }, value: links.length !== state.links.length };
    });
  }

  /** Explicit local cache cleanup, not native session deletion. User todos survive. */
  async removeAgentSession(scope: AgentScope): Promise<boolean> {
    const key = scopeKey(agentScope(scope));
    return this.store.transact((state) => {
      const agents = state.agents.filter((entry) => scopeKey(entry) !== key);
      return { state: agents.length === state.agents.length ? state : { ...state, agents, links: state.links.filter((link) => scopeKey(link.agent) !== key) }, value: agents.length !== state.agents.length };
    });
  }

  close(): Promise<void> { return this.store.close(); }
}

declare module '@deepseek-ai/cordis' {
  interface Context { gxdeTodo: TodoService }
}

export async function apply(ctx: Context, config: Config = {}): Promise<void> {
  const service = await TodoService.open(config, ctx);
  try {
    ctx.effect(() => () => service.close(), 'gxde-todo: drain local storage');
    // Cordis 4.1.0 requires provide before set; provide owns automatic unregistration.
    ctx.provide('gxdeTodo', service);
    // Native exact routes admit only owner Peers after carrier authentication.
    // Optional injection preserves standalone/local-only activation.
    ctx.inject(['connection'], (scope) => {
      scope.effect(() => scope.connection.fetch.register(userTodoRoute(service)), 'gxde-todo: owner users route');
    });
    mountTodoPanel(ctx, service);
  } catch (error) {
    await service.close();
    throw error;
  }
}
