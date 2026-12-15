// Only the installed --chat sends prompts. DSH's real observer dispatcher owns settlement.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { writeSync } from 'node:fs';
import { readlink } from 'node:fs/promises';
import { createInterface } from 'node:readline';
import { contextHome, startContextHost } from './context-host.mjs';
import { KNOWN, LocalAdapter, localReceiver, MODEL } from './context-loopback.mjs';
import { installedRuntime, requireInstalledHost } from '../scripts/runtime-manifest.mjs';

const send = value => writeSync(Number(process.env.OBSERVER_PIPE), JSON.stringify(value) + '\n');
const title = '本机回合观察';
const prompts = ['First card', 'Second card', 'Third card', 'Fourth card'];
const failures = [new Error('owned-sync-observer'), new Error('owned-async-observer')];
const gate = Promise.withResolvers();
const callbacks = [], warnings = [], requests = [];
let pending = false;

for (const ns of ['net', 'pid', 'mnt']) {
  assert.notEqual(await readlink('/proc/self/ns/' + ns), process.env['OUTER_' + ns.toUpperCase()]);
}
assert.equal(process.cwd(), '/mnt/run/profile');
const runtime = installedRuntime();
assert.equal(runtime.root, '/mnt/host');
requireInstalledHost(runtime);
const root = await contextHome();
const receiver = await localReceiver();
let host, offLog;
try {
  host = await startContextHost({ ...root, allowedOrigins: [receiver.origin], patches: [
    { id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider: KNOWN, model: MODEL } },
  ] });
  const { ctx, rpc } = host;
  ctx.llm.registerAdapter([KNOWN], new LocalAdapter(receiver.origin));
  const { workspace } = await rpc('workspace/create', { request: { path: root.workspace } });
  const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
  await rpc('session/selectModel', { request: { sessionId, provider: KNOWN, model: MODEL } });
  await rpc('session/rename', { request: { sessionId, title } });
  const prefix = `session "${sessionId}": session/event listener `;
  const diagnostics = [`threw: ${failures[0]}`, `rejected: ${failures[1]}`];
  offLog = ctx.logger.exporter({ colors: false, export(record) {
    if (record.type === 'warn' && String(record.args[0]).startsWith(prefix)) {
      warnings.push(diagnostics.indexOf(record.args[0].slice(prefix.length)));
    }
  } });
  ctx.get('webServer').server.prependListener('request', (request, response) => {
    if (request.method !== 'POST' || request.url.split('?')[0] !== '/api/session/prompt') return;
    const row = { status: null };
    requests.push(row);
    response.once('finish', () => { row.status = response.statusCode; });
  });
  function observe(who, session, event) {
    callbacks.push({ who, turn: event.data.turn, seq: event.seq, length: session.seq, reason: event.data.reason.kind });
  }
  ctx.on('session/event', (session, event) => {
    if (session.id !== sessionId || event.type !== 'turn/end') return;
    observe('probe', session, event);
    switch (event.data.turn) {
      case 1: throw failures[0];
      case 2: return Promise.reject(failures[1]);
      case 3:
        pending = true;
        return gate.promise.then(() => { pending = false; });
    }
  }, { global: true });
  ctx.on('session/event', (session, event) => {
    if (session.id === sessionId && event.type === 'turn/end') observe('healthy', session, event);
  }, { global: true });

  let previous = [];
  async function snapshot(count) {
    const wait = await rpc('session/wait', { request: { sessionId, timeoutMs: 4000 } });
    assert.equal(wait.reason, 'idle');
    const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 128 } });
    assert.equal(page.hasMore, false);
    const events = page.records.filter(row => row.type === 'event').map(row => row.event);
    assert.deepEqual(events.slice(0, previous.length), previous, 'Already committed history was changed');
    previous = events;
    const rows = type => events.filter(event => event.type === type);
    const users = rows('user/message').filter(e => e.data.source.kind === 'user');
    const starts = rows('turn/start'), ends = rows('turn/end'), replies = rows('assistant/message');
    assert.deepEqual(users.map(e => e.data.content), prompts.slice(0, count).map(text => [{ type: 'text', text }]));
    assert.equal(new Set(users.map(e => e.data.source.rpcId)).size, count);
    assert.equal(new Set(replies.map(e => e.data.message.id)).size, count);
    assert.equal(starts.length, count);
    assert.equal(ends.length, count);
    assert.equal(replies.length, count);
    assert.deepEqual(requests.map(r => r.status), Array(count).fill(200));
    assert.deepEqual(receiver.calls.map(r => [r.provider, r.outcome]), Array(count).fill([KNOWN, 'success']));
    assert.ok(!receiver.failure && !host.network.blocked);
    for (const [i, end] of ends.entries()) {
      assert.equal(starts[i].data.turn, i + 1);
      assert.equal(end.data.turn, i + 1);
      assert.equal(end.data.reason.kind, 'completed');
      assert.ok(starts[i].seq < users[i].seq && users[i].seq < replies[i].seq && replies[i].seq < end.seq);
      assert.deepEqual(replies[i].data.message.content, [{ type: 'text', text: 'ok' }]);
    }
    assert.deepEqual(callbacks, ends.flatMap(e => ['probe', 'healthy'].map(who => ({
      who, turn: e.data.turn, seq: e.seq, length: e.seq + 1, reason: 'completed',
    }))));
    assert.deepEqual(warnings, [0, 1].slice(0, count));
    return { prompts: requests.length, models: receiver.calls.length, pending, callbacks,
      warnings: warnings.map(index => diagnostics[index].split(':')[0]), ends: ends.map(e => e.seq),
      history: createHash('sha256').update(JSON.stringify(events)).digest('hex') };
  }

  send({ title, prompts, launchUrl: ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()) });
  let count = 0;
  for await (const command of createInterface({ input: process.stdin, terminal: false })) {
    if (command === 'release') {
      assert.equal(count, prompts.length);
      assert.ok(pending);
      gate.resolve();
      await gate.promise;
      const final = await snapshot(count);
      assert.ok(!final.pending);
      send(final);
      // Keep the connection alive through the client's normal menu exit.
      continue;
    }
    assert.equal(command, 'observe');
    const result = await snapshot(++count);
    assert.equal(result.pending, count >= 3);
    send(result);
  }
} finally {
  gate.resolve();
  offLog?.();
  try { await host?.close(); } finally { await receiver.close(); }
}
