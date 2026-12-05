// <bundled-node> native-service-diagnostics.mjs <installed-runtime>
// Real isolated Portal/Todo API errors plus readback and private IPC projection checks; no Host boot.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { assertBundledNode, checkServiceReadback, generationFailure, inspectRuntime,
  nativeServiceDiagnostic, safeFailure } from './managed-host-lifecycle.mjs';

assert.ok(process.argv[2], 'Supply an existing installed runtime');
const runtime = await inspectRuntime(resolve(process.argv[2]));
await assertBundledNode(runtime);
const require = createRequire(join(runtime.root, 'package.json'));
const { PortalService } = await import(pathToFileURL(require.resolve('gxde-plugin-portal')).href);
const { TodoService } = await import(pathToFileURL(require.resolve('gxde-plugin-todo')).href);
const parent = await mkdtemp(join(tmpdir(), 'native-service-diagnostics-'));
const phase = 'native-service-writes', secret = randomUUID();
const results = [];
let portal, todo;
function project(operation, error) {
  const failure = generationFailure({ phase, code: safeFailure(error),
    ...nativeServiceDiagnostic(phase, operation, error),
    message: secret, stack: secret, parameters: [secret], body: secret, account: secret, connection: secret, path: secret });
  assert.deepEqual(Object.keys(failure).sort(), ['code', 'errorCategory', 'operation', 'phase']);
  assert.equal(JSON.stringify(failure).includes(secret), false);
  return failure;
}
try {
  portal = new PortalService({ dataDir: join(parent, 'portal'), hostId: 'diagnostic-' + randomUUID() });
  todo = await TodoService.open({ dataDir: join(parent, 'todo'), nativeHostId: portal.hostId });
  const scope = { hostId: portal.hostId, workspaceId: null, sessionId: null };
  const snapshot = await portal.readSnapshot(scope);
  await assert.rejects(portal.stage(scope, { kind: 'text', name: 'diagnostic text', text: secret }, snapshot.revision + 1), error => {
    assert.equal(error.code, 'revision');
    const failure = project('portal-stage', error);
    assert.deepEqual(failure, { phase, code: 'operation-failed', operation: 'portal-stage', errorCategory: 'portal-revision' });
    results.push({ case: 'real Portal service exception', failure });
    return true;
  });
  const first = await todo.addUser(todo.owner, secret);
  await assert.rejects(todo.updateUser(first, { done: true }, first.revision + 1), error => {
    assert.equal(error.code, 'todo/stale-row');
    const failure = project('todo-complete-first', error);
    assert.deepEqual(failure, { phase, code: 'operation-failed', operation: 'todo-complete-first', errorCategory: 'todo-stale-row' });
    results.push({ case: 'real Todo service exception', failure });
    return true;
  });

  const portalSnapshot = await portal.readSnapshot(scope), todoSnapshot = await todo.readUsers();
  const wrongPortal = { ...portalSnapshot, revision: portalSnapshot.revision + 1 };
  const wrongTodo = { ...todoSnapshot, items: todoSnapshot.items.map(item => ({ ...item, done: !item.done })) };
  for (const [kind, actual, expected] of [['portal', wrongPortal, portalSnapshot], ['todo', wrongTodo, todoSnapshot]]) {
    assert.throws(() => checkServiceReadback(actual, expected, kind + '-http-service-mismatch'), error => {
      const failure = project('check-' + kind + '-http-readback', error);
      assert.deepEqual(failure, { phase, code: kind + '-http-service-mismatch',
        operation: 'check-' + kind + '-http-readback', errorCategory: 'probe-failure' });
      results.push({ case: kind + ' readback assertion differs from a service exception', failure });
      return true;
    });
  }
  assert.deepEqual(await todo.readUsers(), todoSnapshot, 'The failed write and readback checks must not change the real Todo');
  assert.deepEqual(await portal.readSnapshot(scope), portalSnapshot, 'The failed write and readback checks must not change the real Portal');

  await assert.rejects(readFile(join(parent, secret)), error => {
    assert.equal(error.code, 'ENOENT');
    const failure = project('todo-read-inserted', error);
    assert.equal(failure.errorCategory, 'missing-path');
    results.push({ case: 'real filesystem error without its path', failure });
    return true;
  });
  assert.throws(() => JSON.parse(secret), error => {
    const failure = project('portal-http-read', error);
    assert.equal(failure.errorCategory, 'syntax-error');
    results.push({ case: 'JSON parsing failure without its input', failure });
    return true;
  });
  const unknown = Object.assign(new Error(secret), { name: 'PortalError', code: 'revision-' + secret, path: secret });
  assert.deepEqual(project('portal-stage', unknown), { phase, code: 'operation-failed', operation: 'portal-stage', errorCategory: 'unknown' });
  const untrusted = generationFailure({ phase, code: 'operation-failed', operation: secret, errorCategory: secret, message: secret, body: secret });
  assert.deepEqual(untrusted, { phase, code: 'operation-failed', operation: 'unknown', errorCategory: 'unknown' });
  results.push({ case: 'unknown error codes and IPC detail values are not copied', failure: untrusted });
  for (const absent of [undefined, null]) {
    assert.deepEqual(project(absent, new TypeError(secret)),
      { phase, code: 'operation-failed', operation: 'unknown', errorCategory: 'type-error' });
  }
  results.push({ case: 'asynchronous or result-handoff errors do not invent a service operation', operation: 'unknown' });
  assert.equal(nativeServiceDiagnostic('shutdown', 'portal-stage', unknown), undefined);
  assert.deepEqual(generationFailure({ phase: 'shutdown', code: 'operation-failed', operation: 'portal-stage', errorCategory: 'portal-revision' }),
    { phase: 'shutdown', code: 'operation-failed' });
  assert.deepEqual(generationFailure({ phase: null, code: { private: secret }, operation: secret, errorCategory: secret }),
    { phase: 'child', code: 'child-failed' });
  results.push({ case: 'non-service failures cannot retain stale service diagnostics', staleDetailsOmitted: true });
  console.log('GXDE_NATIVE_SERVICE_DIAGNOSTICS ' + JSON.stringify({ scope: 'Standalone real Portal/Todo APIs and readback/IPC projection fixtures on Linux; no Host or native Windows execution', results }));
} finally {
  try { await todo?.close(); }
  finally {
    try { await portal?.close(); }
    finally { await rm(parent, { recursive: true, force: true }); }
  }
}
