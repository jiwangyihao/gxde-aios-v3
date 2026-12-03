import { randomUUID } from 'node:crypto';
import { boolean, identifier, integer, record, scopeKey, text, userKey } from './storage.js';
import type { State } from './storage.js';
import type { TodoErrorCode, UserScope, UserTodo, UserTodoMutation, UserTodoOwner, UserTodoPatch, UserTodoRef, UserTodoSnapshot } from './types.js';

const messages: Record<TodoErrorCode, string> = {
  'todo/stale-row': 'User todo revision conflict',
  'todo/stale-order': 'User todo order revision conflict',
  'todo/not-found': 'User todo not found',
  'todo/wrong-owner': 'User todo owner does not match this host owner',
};

export class TodoError extends Error {
  constructor(readonly code: TodoErrorCode) {
    super(messages[code]);
    this.name = 'TodoError';
  }
}

type Change<T> = { state: State; value: T };

export function orderRevision(state: State, scope: UserScope): string {
  const key = scopeKey(scope);
  return state.orderRevisions[key] ?? `${state.orderRevisionSeed}:${key}`;
}

export function userSnapshot(state: State, scope: UserScope): UserTodoSnapshot {
  const key = scopeKey(scope);
  return Object.freeze({
    owner: Object.freeze({ namespace: 'user' as const, hostId: scope.hostId, workspaceId: scope.workspaceId, sessionId: null }),
    orderRevision: orderRevision(state, scope),
    items: Object.freeze(state.users.filter((user) => scopeKey(user) === key)),
  });
}

export function requireUser(state: State, ref: UserTodoRef, revision?: number): UserTodo {
  const key = userKey(ref);
  const user = state.users.find((user) => userKey(user) === key);
  if (!user) throw new TodoError('todo/not-found');
  if (revision !== undefined && user.revision !== revision) throw new TodoError('todo/stale-row');
  return user;
}

export function membershipChanged(state: State, scope: UserScope, users: readonly UserTodo[]): State {
  return { ...state, users, orderRevisions: { ...state.orderRevisions, [scopeKey(scope)]: randomUUID() } };
}

export function addUser(state: State, scope: UserScope, content: string): Change<UserTodo> {
  const now = Date.now();
  const user: UserTodo = Object.freeze({ ...scope, namespace: 'user', id: randomUUID(), text: content, done: false, createdAt: now, updatedAt: now, revision: 1 });
  return { state: membershipChanged(state, scope, [user, ...state.users]), value: user };
}

export function updateUser(state: State, ref: UserTodoRef, patch: UserTodoPatch, revision: number): Change<UserTodo> {
  // CAS precedes the no-op check, including a stale request for the current done value.
  const previous = requireUser(state, ref, revision);
  if ((patch.text === undefined || previous.text === patch.text) && (patch.done === undefined || previous.done === patch.done)) return { state, value: previous };
  const user = Object.freeze({ ...previous, text: patch.text ?? previous.text, done: patch.done ?? previous.done, revision: integer(previous.revision + 1, 1), updatedAt: Date.now() });
  return { state: { ...state, users: state.users.map((entry) => entry === previous ? user : entry) }, value: user };
}

function withoutUsers(state: State, scope: UserScope, removed: ReadonlySet<string>): State {
  return { ...membershipChanged(state, scope, state.users.filter(row => !removed.has(userKey(row)))),
    links: state.links.filter(link => !removed.has(userKey(link.user))) };
}

export function removeUser(state: State, ref: UserTodoRef, revision: number): Change<void> {
  requireUser(state, ref, revision);
  return { state: withoutUsers(state, ref, new Set([userKey(ref)])), value: undefined };
}

export function moveUser(state: State, ref: UserTodoRef, beforeId: string | null, expectedOrderRevision: string): Change<void> {
  // CAS precedes even a same-position move; captured stale gestures are never replayed.
  if (orderRevision(state, ref) !== expectedOrderRevision) throw new TodoError('todo/stale-order');
  const key = scopeKey(ref);
  const rows = state.users.filter((row) => scopeKey(row) === key);
  const from = rows.findIndex((row) => row.id === ref.id);
  const before = beforeId === null ? rows.length : rows.findIndex((row) => row.id === beforeId);
  if (from < 0 || before < 0) throw new TodoError('todo/not-found');
  if (from === before || from + 1 === before) return { state, value: undefined };
  const [row] = rows.splice(from, 1);
  rows.splice(before > from ? before - 1 : before, 0, row!);
  let index = 0;
  // Keep other scopes in their existing slots and keep every row object untouched.
  const users = state.users.map((entry) => scopeKey(entry) === key ? rows[index++]! : entry);
  return { state: membershipChanged(state, ref, users), value: undefined };
}

function fields(input: Record<string, unknown>, allowed: readonly string[]): void {
  if (Object.keys(input).some((key) => !allowed.includes(key))) throw new TypeError('Invalid user todo fields');
}

export function userPatch(value: unknown, required = false): UserTodoPatch {
  const patch = record(value);
  fields(patch, ['text', 'done']);
  // Keep the trusted local API's empty-patch no-op; the wire requires an explicit change.
  if (required && (Object.keys(patch).length === 0 || Object.values(patch).some((entry) => entry === undefined))) throw new TypeError('Expected a non-empty user todo update');
  return Object.freeze({
    ...(patch.text === undefined ? {} : { text: text(patch.text) }),
    ...(patch.done === undefined ? {} : { done: boolean(patch.done) }),
  });
}

interface OwnerClaim {
  readonly namespace: string;
  readonly hostId: string;
  readonly workspaceId: string | null;
  readonly sessionId: string | null;
}

export function sameOwner(claim: OwnerClaim, owner: UserTodoOwner): boolean {
  return claim.namespace === owner.namespace && claim.hostId === owner.hostId && claim.workspaceId === owner.workspaceId && claim.sessionId === owner.sessionId;
}

export function parseUserRequest(value: unknown): { owner: OwnerClaim; mutation: UserTodoMutation } {
  const input = record(value);
  const claimed = record(input.owner);
  fields(claimed, ['namespace', 'hostId', 'workspaceId', 'sessionId']);
  const owner = Object.freeze({
    namespace: identifier(claimed.namespace),
    hostId: identifier(claimed.hostId),
    workspaceId: claimed.workspaceId === null ? null : identifier(claimed.workspaceId),
    sessionId: claimed.sessionId === null ? null : identifier(claimed.sessionId),
  });
  let mutation: UserTodoMutation;
  switch (input.op) {
    case 'add':
      fields(input, ['op', 'owner', 'text']);
      mutation = { op: 'add', text: text(input.text) };
      break;
    case 'update':
      fields(input, ['op', 'owner', 'id', 'expectedRevision', 'patch']);
      mutation = { op: 'update', id: identifier(input.id), expectedRevision: integer(input.expectedRevision, 1), patch: userPatch(input.patch, true) };
      break;
    case 'remove':
      fields(input, ['op', 'owner', 'id', 'expectedRevision']);
      mutation = { op: 'remove', id: identifier(input.id), expectedRevision: integer(input.expectedRevision, 1) };
      break;
    case 'clearCompleted': {
      fields(input, ['op', 'owner', 'rows']);
      if (!Array.isArray(input.rows) || !input.rows.length) throw new TypeError('Expected completed row revisions');
      const seen = new Set<string>();
      const rows = input.rows.map(entry => {
        const row = record(entry);
        fields(row, ['id', 'expectedRevision']);
        const id = identifier(row.id);
        if (seen.has(id)) throw new TypeError('Duplicate completed row');
        seen.add(id);
        return { id, expectedRevision: integer(row.expectedRevision, 1) };
      });
      mutation = { op: 'clearCompleted', rows };
      break;
    }
    case 'move':
      fields(input, ['op', 'owner', 'id', 'beforeId', 'expectedOrderRevision']);
      mutation = { op: 'move', id: identifier(input.id), beforeId: input.beforeId === null ? null : identifier(input.beforeId), expectedOrderRevision: identifier(input.expectedOrderRevision) };
      break;
    default:
      throw new TypeError('Invalid user todo operation');
  }
  return { owner, mutation };
}

export function changeUsers(state: State, owner: UserTodoOwner, mutation: UserTodoMutation): State {
  switch (mutation.op) {
    case 'add': return addUser(state, owner, mutation.text).state;
    case 'update': return updateUser(state, { ...owner, id: mutation.id }, mutation.patch, mutation.expectedRevision).state;
    case 'remove': return removeUser(state, { ...owner, id: mutation.id }, mutation.expectedRevision).state;
    case 'clearCompleted': {
      const revisions = new Map(mutation.rows.map(row => [row.id, row.expectedRevision]));
      const removed = new Set<string>();
      const scope = scopeKey(owner);
      for (const row of state.users) {
        const revision = revisions.get(row.id);
        if (revision === undefined || scopeKey(row) !== scope) continue;
        if (row.revision !== revision || !row.done) throw new TodoError('todo/stale-row');
        removed.add(userKey(row));
      }
      if (removed.size !== revisions.size) throw new TodoError('todo/not-found');
      return withoutUsers(state, owner, removed);
    }
    case 'move': return moveUser(state, { ...owner, id: mutation.id }, mutation.beforeId, mutation.expectedOrderRevision).state;
  }
}
