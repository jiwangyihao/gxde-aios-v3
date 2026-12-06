import { acquireWriterLock } from '@gxde-aios/plugin-kit/writer-lock';
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, open, readFile, realpath, rename, rm } from 'node:fs/promises';
import { join } from 'node:path';
import type { AgentProjection, AgentScope, AgentSnapshot, AgentTaskRef, AgentTodo, TodoLink, UserScope, UserTodo, UserTodoRef } from './types.js';

export interface State {
  readonly version: 1;
  readonly users: readonly UserTodo[];
  readonly agents: readonly AgentSnapshot[];
  readonly links: readonly TodoLink[];
  readonly imports: readonly UserTodoRef[];
  /** Stable initial token, including scopes that have never contained a row. */
  readonly orderRevisionSeed: string;
  readonly orderRevisions: Readonly<Record<string, string>>;
}

export function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new TypeError('Expected an object');
  return value as Record<string, unknown>;
}

export function identifier(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) throw new TypeError('Expected a non-empty identity');
  return value;
}

export function integer(value: unknown, minimum = 0): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < minimum) throw new TypeError('Invalid integer');
  return value;
}

export function text(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) throw new TypeError('Todo text must not be empty');
  return value.trim();
}

export function boolean(value: unknown): boolean {
  if (typeof value !== 'boolean') throw new TypeError('Expected a boolean');
  return value;
}

export function userScope(value: unknown): UserScope {
  const input = record(value);
  if (input.sessionId !== null) throw new TypeError('User todos must have sessionId: null');
  return Object.freeze({ hostId: identifier(input.hostId), workspaceId: input.workspaceId === null ? null : identifier(input.workspaceId), sessionId: null });
}

export function agentScope(value: unknown): AgentScope {
  const input = record(value);
  return Object.freeze({ hostId: identifier(input.hostId), workspaceId: identifier(input.workspaceId), sessionId: identifier(input.sessionId) });
}

export function userRef(value: unknown): UserTodoRef {
  const input = record(value);
  if (input.namespace !== 'user') throw new TypeError('Expected the user namespace');
  return Object.freeze({ ...userScope(input), namespace: 'user', id: identifier(input.id) });
}

export function agentRef(value: unknown): AgentTaskRef {
  const input = record(value);
  if (input.namespace !== 'agent') throw new TypeError('Expected the agent namespace');
  return Object.freeze({ ...agentScope(input), namespace: 'agent', snapshotId: identifier(input.snapshotId), asOfSeq: integer(input.asOfSeq), index: integer(input.index) });
}

export function scopeKey(scope: UserScope | AgentScope): string {
  return JSON.stringify([scope.hostId, scope.workspaceId, scope.sessionId]);
}

export function userKey(ref: UserTodoRef): string {
  return JSON.stringify([ref.hostId, ref.workspaceId, ref.sessionId, ref.id]);
}

export function agentKey(ref: AgentTaskRef): string {
  return JSON.stringify([ref.hostId, ref.workspaceId, ref.sessionId, ref.snapshotId, ref.asOfSeq, ref.index]);
}

function array(value: unknown): unknown[] {
  if (!Array.isArray(value)) throw new TypeError('Expected an array');
  return value;
}

export function projection(value: unknown): AgentProjection & { values: { todos: readonly AgentTodo[] | null } } {
  const input = record(value);
  const asOfSeq = integer(input.asOfSeq, -1);
  const values = record(input.values);
  if (values.todos === undefined) throw new Error('Native todos projection is unavailable');
  if (values.todos === null) return Object.freeze({ asOfSeq, values: Object.freeze({ todos: null }) });
  if (asOfSeq < 0) throw new TypeError('A populated projection requires a session event');
  const seen = new Set<string>();
  const todos = array(values.todos).map((value): AgentTodo => {
    const item = record(value);
    if (Object.keys(item).length !== 2 || !('content' in item) || !('status' in item)) throw new TypeError('Invalid native todo fields');
    const content = text(item.content);
    if (content !== item.content || seen.has(content)) throw new TypeError('Native todo content must be canonical and unique');
    seen.add(content);
    const status = item.status;
    if (status !== 'pending' && status !== 'in_progress' && status !== 'completed') throw new TypeError('Invalid native todo status');
    return Object.freeze({ content, status });
  });
  return Object.freeze({ asOfSeq, values: Object.freeze({ todos: Object.freeze(todos) }) });
}

export function snapshot(scope: AgentScope, value: AgentProjection): Omit<AgentSnapshot, 'snapshotId'> {
  const parsed = projection(value);
  return Object.freeze({ ...scope, namespace: 'agent', asOfSeq: parsed.asOfSeq, todos: parsed.values.todos });
}

export function findTask(state: State, ref: AgentTaskRef): AgentTodo | undefined {
  const entry = state.agents.find((entry) => scopeKey(entry) === scopeKey(ref));
  return entry?.snapshotId === ref.snapshotId && entry.asOfSeq === ref.asOfSeq ? entry.todos?.[ref.index] : undefined;
}

function unique<T>(entries: readonly T[], key: (entry: T) => string): void {
  const keys = new Set<string>();
  for (const entry of entries) {
    const id = key(entry);
    if (keys.has(id)) throw new Error('Duplicate identity in todo storage');
    keys.add(id);
  }
}

function legacyOrderSeed(users: readonly UserTodo[]): string {
  // Read-only legacy opens derive a stable token from persisted ordered identities.
  return createHash('sha256').update(JSON.stringify(users.map(userKey))).digest('hex');
}

function loadState(value: unknown): State {
  const input = record(value);
  if (input.version !== 1) throw new Error('Unsupported todo storage version');
  const users = array(input.users).map((value): UserTodo => {
    const item = record(value);
    return Object.freeze({ ...userRef(item), text: text(item.text), done: boolean(item.done), createdAt: integer(item.createdAt), updatedAt: integer(item.updatedAt), revision: integer(item.revision, 1) });
  });
  const agents = array(input.agents).map((value): AgentSnapshot => {
    const item = record(value);
    if (item.namespace !== 'agent') throw new TypeError('Invalid stored agent namespace');
    return Object.freeze({ ...snapshot(agentScope(item), { asOfSeq: integer(item.asOfSeq, -1), values: { todos: item.todos as readonly AgentTodo[] | null } }), snapshotId: identifier(item.snapshotId) });
  });
  const links = array(input.links).map((value): TodoLink => {
    const item = record(value);
    return Object.freeze({ user: userRef(item.user), agent: agentRef(item.agent) });
  });
  const imports = array(input.imports).map(userRef);
  unique(users, userKey);
  unique(agents, scopeKey);
  unique(imports, userKey);
  unique(links, (link) => JSON.stringify([userKey(link.user), agentKey(link.agent)]));
  const legacy = input.orderRevisionSeed === undefined;
  if (legacy && input.orderRevisions !== undefined) throw new TypeError('Incomplete todo order metadata');
  const orderRevisionSeed = legacy ? legacyOrderSeed(users) : identifier(input.orderRevisionSeed);
  const orderRevisions = legacy ? {} : Object.fromEntries(Object.entries(record(input.orderRevisions)).map(([key, value]) => [key, identifier(value)]));
  const state: State = { version: 1, users, agents, links, imports, orderRevisionSeed, orderRevisions };
  for (const link of links) {
    assertLinkScope(link);
    if (!users.some((user) => userKey(user) === userKey(link.user)) || !findTask(state, link.agent)) throw new Error('Dangling todo link in storage');
  }
  return state;
}

export function assertLinkScope(link: TodoLink): void {
  if (link.user.hostId !== link.agent.hostId || (link.user.workspaceId !== null && link.user.workspaceId !== link.agent.workspaceId)) {
    throw new Error('A todo link must stay within its explicit host and workspace');
  }
}

export function isMissing(error: unknown): boolean {
  return typeof error === 'object' && error !== null && 'code' in error && error.code === 'ENOENT';
}

export class TodoStorageFailure extends Error {}

export class TodoStorage {
  private tail: Promise<void> = Promise.resolve();
  private closing = false;
  private failed = false;
  private closeResult: Promise<void> | undefined;
  private constructor(readonly directory: string, public state: State, private readonly releaseLock: () => void) {}

  static async open(directory: string): Promise<TodoStorage> {
    await mkdir(directory, { recursive: true, mode: 0o700 });
    const canonical = await realpath(directory);
    const releaseLock = acquireWriterLock(join(canonical, 'writer.sqlite'), () => new Error('Todo dataDir is already open in another service or process'));
    try {
      let state: State;
      try {
        state = loadState(JSON.parse(await readFile(join(canonical, 'state.json'), 'utf8')));
      } catch (error) {
        if (!isMissing(error)) throw error;
        state = { version: 1, users: [], agents: [], links: [], imports: [], orderRevisionSeed: legacyOrderSeed([]), orderRevisions: {} };
      }
      return new TodoStorage(canonical, state, releaseLock);
    } catch (error) {
      releaseLock();
      throw error;
    }
  }

  assertOpen(): void {
    if (this.closing) throw new TodoStorageFailure('Todo service is closed');
    if (this.failed) throw new TodoStorageFailure('Todo storage requires reopening after a durability failure');
  }

  transact<T>(change: (state: State) => { state: State; value: T }): Promise<T> {
    this.assertOpen();
    const result = this.tail.then(async () => {
      if (this.failed) throw new TodoStorageFailure('Todo storage requires reopening after a durability failure');
      const next = change(this.state);
      if (next.state !== this.state) {
        try { await this.persist(next.state); }
        catch (cause) { throw new TodoStorageFailure('Todo storage write failed', { cause }); }
      }
      return next.value;
    });
    this.tail = result.then(() => undefined, () => undefined);
    return result;
  }

  private async persist(state: State): Promise<void> {
    const temporary = join(this.directory, `.state-${randomUUID()}.tmp`);
    let replaced = false;
    try {
      const file = await open(temporary, 'wx', 0o600);
      try {
        await file.writeFile(JSON.stringify(state) + '\n', 'utf8');
        await file.sync();
      } finally {
        await file.close();
      }
      await rename(temporary, join(this.directory, 'state.json'));
      replaced = true;
      this.state = state;
      // Windows cannot FlushFileBuffers on a read-only directory handle.
      // The writable file is still synced and closed before the atomic rename above.
      if (process.platform !== 'win32') {
        const directory = await open(this.directory, 'r');
        try {
          await directory.sync();
        } finally {
          await directory.close();
        }
      }
    } catch (error) {
      // A failed directory fsync has an uncertain durability outcome. Never continue
      // accepting mutations on an in-memory state that might not survive a restart.
      if (replaced) this.failed = true;
      throw error;
    } finally {
      if (!replaced) await rm(temporary, { force: true });
    }
  }

  close(): Promise<void> {
    if (!this.closeResult) {
      this.closing = true;
      this.closeResult = this.tail.finally(this.releaseLock);
    }
    return this.closeResult;
  }
}
