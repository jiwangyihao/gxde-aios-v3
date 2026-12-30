// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Targeted tests, never the upstream whole suite.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, readdir, mkdir } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fork, execFileSync } from 'node:child_process';
import { once } from 'node:events';
import { LlmAdapter, createUserMessage } from '@deepseek-ai/dsh-llm';
import { SESSION_FORMAT_VERSION } from '@deepseek-ai/dsh-session';
import { fixture, snapshot } from './fixture.mjs';
const qa = process.env.GXDE_DELETION_QA_ROOT;
if (!qa) throw new Error('GXDE_DELETION_QA_ROOT must name a new private QA directory.');
await mkdir(qa, { recursive: true });
const header = (id, parentSession) => ({ version: SESSION_FORMAT_VERSION, id, createdAt: 100,
  isSeeded: false, delegationDepth: parentSession ? 1 : 0,
  ...(parentSession ? { parentSession, origin: 'subagent' } : {}) });
const note = (seq, text) => ({ seq, time: 100 + seq, type: 'qa/note', ignorable: true, data: { text } });
const input = text => createUserMessage({ content: [{ type: 'text', text }], source: { kind: 'user' } });
async function stored(ctx, id, parent) {
  const writer = await ctx.sessionPersistence.create(header(id, parent));
  await writer.append([note(0, id)]);
  return writer;
}
async function post(f, id, cookie = f.cookie) {
  const response = await fetch(f.origin + '/dsh-go/v1/sessions/delete', {
    method: 'POST', headers: { cookie, 'content-type': 'application/json' }, body: JSON.stringify({ sessionId: id }),
  });
  return { status: response.status, value: await response.json() };
}
class ControlledProvider extends LlmAdapter {
  entered = Promise.withResolvers();
  release = Promise.withResolvers();
  signals = [];
  async *stream(options) {
    this.signals.push(options.signal);
    this.entered.resolve();
    await this.release.promise;
    options.signal?.throwIfAborted();
    yield { type: 'block-start', index: 0, blockType: 'text' };
    yield { type: 'text-delta', index: 0, text: 'completed without interruption' };
    yield { type: 'block-end', index: 0, block: { type: 'text', text: 'completed without interruption' } };
    yield { type: 'finish', reason: { kind: 'stop' } };
  }
}

test('exact Qt wire deletes idle, refuses running, leaves unselected untouched, cold state agrees', { timeout: 12000 }, async t => {
  const root = await mkdtemp(join(qa, 'wire-'));
  let f = await fixture(root, { http: true });
  const provider = new ControlledProvider();
  t.after(async () => { provider.release.resolve(); await f.close(); });
  f.ctx.llm.registerAdapter(['synthetic'], provider);
  const idle = await f.ctx.agents.create({ sessionId: 'idle', seed: [note(0, 'idle-private')] });
  const untouched = await stored(f.ctx, 'unselected');
  await untouched.close();
  const active = await f.ctx.agents.create({ sessionId: 'active', agentOptions: { provider: 'synthetic', model: 'local' } });
  active.agent.followup(input('continue'));
  await Promise.race([provider.entered.promise, active.agent.whenIdle().then(async () => {
    await f.ctx.sessionPersistence.flush();
    throw new Error('Provider was not reached: ' + JSON.stringify(await snapshot(f.ctx, 'active')));
  })]);
  await f.ctx.sessionPersistence.flush();
  const beforeActive = await snapshot(f.ctx, 'active');
  const beforeUntouched = await snapshot(f.ctx, 'unselected');
  const cap = await fetch(f.origin + '/dsh-go/v1/sessions/deletion', { headers: { cookie: f.cookie } });
  assert.deepEqual(await cap.json(), { version: 1, supported: true });
  const unauthorized = await post(f, 'forbidden-probe', '');
  assert.equal(unauthorized.status, 401);
  const confirmations = ['idle', 'active'];
  const outcomes = await Promise.all(confirmations.map(id => post(f, id)));
  assert.deepEqual(outcomes[0], { status: 200, value: { deleted: true, sessionId: 'idle' } });
  assert.equal(outcomes[1].status, 409);
  assert.equal(outcomes[1].value.error.code, 'session-active');
  assert.equal(f.ctx.agents.get('active'), active.agent);
  assert.equal(active.agent.status, 'running');
  assert.ok(provider.signals.every(signal => !signal?.aborted));
  assert.deepEqual(await snapshot(f.ctx, 'active'), beforeActive);
  assert.deepEqual(await snapshot(f.ctx, 'unselected'), beforeUntouched);
  assert.equal(await f.ctx.sessionPersistence.stat('idle'), undefined);
  assert.equal(f.ctx.agents.get('idle'), undefined);
  assert.throws(() => idle.agent.followup(input('stale owner')));
  provider.release.resolve();
  await active.agent.whenIdle();
  assert.equal(active.agent.status, 'idle');
  await f.ctx.sessionPersistence.flush();
  const afterActive = await snapshot(f.ctx, 'active');
  assert.ok(afterActive.events.some(event => event.type === 'turn/end'));
  await active.dispose();
  await f.close();
  f = await fixture(root);
  assert.equal(await f.ctx.sessionPersistence.stat('idle'), undefined);
  assert.deepEqual(await snapshot(f.ctx, 'active'), afterActive);
  assert.deepEqual(await snapshot(f.ctx, 'unselected'), beforeUntouched);
  await f.close();
  const reopened = JSON.parse(execFileSync(process.execPath, [fileURLToPath(new URL('./cold-reader.mjs', import.meta.url)), root, 'idle', 'active', 'unselected'], { encoding: 'utf8', timeout: 5000 }));
  assert.equal(reopened.idle, undefined);
  assert.deepEqual(reopened.active, afterActive);
  assert.deepEqual(reopened.unselected, beforeUntouched);
});

test('foreign child writer refuses one parent deletion without touching either original owner', { timeout: 12000 }, async () => {
  const root = await mkdtemp(join(qa, 'relations-'));
  const f = await fixture(root, { http: true });
  const parent = await f.ctx.agents.create({ sessionId: 'parent', seed: [note(0, 'parent-private')] });
  const child = await stored(f.ctx, 'child', 'parent');
  await child.close();
  await f.ctx.sessionPersistence.flush();
  const remote = fork(fileURLToPath(new URL('./writer-child.mjs', import.meta.url)), [root, 'child'], {
    execPath: process.execPath, stdio: ['ignore', 'inherit', 'inherit', 'ipc'],
  });
  const ready = await once(remote, 'message');
  assert.equal(ready[0].state, 'owned');
  const beforeParent = await snapshot(f.ctx, 'parent');
  const beforeChild = await snapshot(f.ctx, 'child');
  const result = await post(f, 'parent');
  assert.equal(result.status, 409);
  assert.equal(result.value.error.code, 'session-related');
  assert.equal(f.ctx.agents.get('parent'), parent.agent);
  assert.deepEqual(await snapshot(f.ctx, 'parent'), beforeParent);
  assert.deepEqual(await snapshot(f.ctx, 'child'), beforeChild);
  parent.agent.session.append('model/selection', { provider: 'synthetic', model: 'still-owned' });
  await f.ctx.sessionPersistence.flush();
  remote.send('append');
  const advanced = await once(remote, 'message');
  assert.equal(advanced[0].state, 'appended');
  const afterParent = await snapshot(f.ctx, 'parent');
  const afterChild = await snapshot(f.ctx, 'child');
  assert.equal(afterParent.events.at(-1).type, 'model/selection');
  assert.equal(afterChild.events.at(-1).data.text, 'original foreign writer continues');
  remote.send('close');
  const exited = await once(remote, 'exit');
  assert.equal(exited[0], 0);
  await parent.dispose();
  await f.close();
  const cold = await fixture(root);
  assert.deepEqual(await snapshot(cold.ctx, 'parent'), afterParent);
  assert.deepEqual(await snapshot(cold.ctx, 'child'), afterChild);
  await cold.close();
  const reopened = JSON.parse(execFileSync(process.execPath, [fileURLToPath(new URL('./cold-reader.mjs', import.meta.url)), root, 'parent', 'child'], { encoding: 'utf8', timeout: 5000 }));
  assert.deepEqual(reopened.parent, afterParent);
  assert.deepEqual(reopened.child, afterChild);
});

test('cold writer-held refusal preserves revision; successful delete removes raw and compressed bytes', { timeout: 12000 }, async () => {
  for (const compression of ['none', 'zstd']) {
    const root = await mkdtemp(join(qa, 'cold-'));
    const f = await fixture(root, { compression });
    const original = await stored(f.ctx, 'owned');
    const before = await snapshot(f.ctx, 'owned');
    const refusal = await f.ctx.agentLoop.deleteSession('owned');
    assert.equal(refusal.error.code, 'writer-held');
    assert.deepEqual(await snapshot(f.ctx, 'owned'), before);
    await original.append([note(1, 'still usable')]);
    await original.close();
    const location = (await f.ctx.sessionPersistence.stat('owned')).location.path;
    const readHandle = await f.ctx.sessionPersistence.open('owned', 'read');
    assert.deepEqual(await f.ctx.agentLoop.deleteSession('owned'), { deleted: true, sessionId: 'owned' });
    await assert.rejects(readFile(location), { code: 'ENOENT' });
    assert.deepEqual(await readdir(dirname(location)), process.platform === 'win32' ? [] : ['session.lock']);
    await assert.rejects(readHandle.read());
    assert.deepEqual(await f.ctx.agentLoop.deleteSession('owned'), { deleted: true, sessionId: 'owned' });
    assert.equal((await f.ctx.agentLoop.deleteSession('never-existed')).error.code, 'not-found');
    await assert.rejects(f.ctx.sessionPersistence.create(header('owned')));
    await f.close();
    const cold = await fixture(root, { compression });
    assert.equal(await cold.ctx.sessionPersistence.stat('owned'), undefined);
    await cold.close();
  }
});

test('a newly created foreign child is visible before its first explicit append', { timeout: 10000 }, async t => {
  const root = await mkdtemp(join(qa, 'new-child-'));
  const f = await fixture(root);
  t.after(() => f.close());
  const parent = await f.ctx.agents.create({ sessionId: 'parent-new' });
  await f.ctx.sessionPersistence.flush();
  const child = fork(fileURLToPath(new URL('./writer-child.mjs', import.meta.url)), [root, 'child-new', 'parent-new'], {
    execPath: process.execPath, stdio: ['ignore', 'inherit', 'inherit', 'ipc'],
  });
  assert.equal((await once(child, 'message'))[0].state, 'owned');
  const before = await snapshot(f.ctx, 'parent-new');
  const childBefore = await snapshot(f.ctx, 'child-new');
  assert.deepEqual(childBefore.events, []);
  const refusal = await f.ctx.agentLoop.deleteSession('parent-new');
  assert.equal(refusal.error.code, 'session-related');
  assert.deepEqual(await snapshot(f.ctx, 'parent-new'), before);
  assert.deepEqual(await snapshot(f.ctx, 'child-new'), childBefore);
  parent.agent.session.append('model/selection', { provider: 'synthetic', model: 'continue' });
  await f.ctx.sessionPersistence.flush();
  child.send('append');
  assert.equal((await once(child, 'message'))[0].state, 'appended');
  child.send('close');
  assert.equal((await once(child, 'exit'))[0], 0);
});

test('an empty live root with queued persistence drains without a namespace deadlock', { timeout: 5000 }, async t => {
  const root = await mkdtemp(join(qa, 'drain-'));
  const f = await fixture(root);
  t.after(() => f.close());
  const idle = await f.ctx.agents.create({ sessionId: 'new-root' });
  idle.agent.session.append('model/selection', { provider: 'synthetic', model: 'queued' });
  // Start the original owner's drain concurrently; deletion must not await a
  // handle chain that is itself waiting behind the namespace operation.
  const flush = f.ctx.sessionPersistence.flush();
  assert.deepEqual(await f.ctx.agentLoop.deleteSession('new-root'), { deleted: true, sessionId: 'new-root' });
  await flush;
  assert.equal(await f.ctx.sessionPersistence.stat('new-root'), undefined);
});
