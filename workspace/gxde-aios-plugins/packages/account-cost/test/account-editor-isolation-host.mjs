// All changes use the installed trusted service in a disposable DSH host. There is no management RPC.
import assert from 'node:assert/strict';
import { randomUUID, createHash } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { lstat, readFile, writeFile } from 'node:fs/promises';
import { isAbsolute, join } from 'node:path';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const evidence = process.argv[2], model = 'f059-common-model', name = 'Same private account', hostId = 'f059-private-host';
assert.ok(evidence && isAbsolute(evidence));
const directory = await lstat(evidence);
assert.ok(directory.isDirectory() && !directory.isSymbolicLink() && directory.uid === process.getuid() && (directory.mode & 0o077) === 0);
const keys = { a: randomUUID(), old: randomUUID(), edited: randomUUID() };
const refs = { a: 'GXDE_F059_PRIVATE_A', old: 'GXDE_F059_PRIVATE_B_OLD', edited: 'GXDE_F059_PRIVATE_B_EDITED' };
const providers = { a: 'f059-owned-a', b: 'f059-owned-b' }, receipts = [], artifacts = {}, receivers = {};
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
async function save(file, value) {
  const bytes = Buffer.isBuffer(value) ? value : Buffer.from(JSON.stringify(value, null, 2) + '\n');
  for (const key of Object.values(keys)) assert.ok(!bytes.includes(key), 'Secret in private test output');
  await writeFile(join(evidence, file), bytes, { mode: 0o600, flag: 'wx' });
  artifacts[file] = digest(bytes);
}
const text = content => typeof content === 'string' ? content : content.filter(b => b.type === 'text').map(b => b.text).join('');
let phase = 'setup', receiverError;
async function receiver(id) {
  const server = createServer((req, res) => { (async () => {
    const row = { receiver: id, method: req.method, path: req.url, authorized: req.headers.authorization === 'Bearer ' + keys[id] };
    const num = receipts.push(row);
    assert.ok(row.authorized, 'Wrong account credential'); assert.equal(req.headers.cookie, undefined);
    assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions');
    const pieces = []; let size = 0;
    for await (const part of req) { size += part.length; assert.ok(size < 1024 * 1024); pieces.push(part); }
    const raw = Buffer.concat(pieces), body = JSON.parse(raw);
    assert.equal(body.model, model); assert.equal(body.stream, true);
    const markers = body.messages.filter(m => m.role === 'user').flatMap(m => [...text(m.content).matchAll(/GXDE-F059:([a-z-]+)\b/g)].map(match => match[1]));
    assert.ok(markers.length); row.label = markers.at(-1); row.model = body.model;
    row.request = 'wire-' + num + '.request.json'; row.response = 'wire-' + num + '.response.sse';
    await save(row.request, raw);
    const envelope = { id: 'f059-' + num, object: 'chat.completion.chunk', created: 1700000000, model };
    const event = value => 'data: ' + JSON.stringify({ ...envelope, ...value }) + '\n\n';
    const response = Buffer.from(event({ choices: [{ index: 0, delta: { role: 'assistant', content: 'Accepted by ' + id + ': ' + row.label }, finish_reason: null }] }) +
      event({ choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] }) + event({ choices: [], usage: { prompt_tokens: 6, completion_tokens: 3, total_tokens: 9 } }) + 'data: [DONE]\n\n');
    await save(row.response, response);
    res.writeHead(200, { 'content-type': 'text/event-stream' }); res.end(response);
  })().catch(error => { receiverError ??= error; if (!res.headersSent) res.writeHead(400); res.end(); }); });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  return { server, baseUrl: 'http://127.0.0.1:' + server.address().port + '/v1' };
}

// Clock control only: hold the return of one *real* successful local credential lookup, never replace its value.
function pauseResolvedCredential(service, target) {
  let proto = Object.getPrototypeOf(service);
  while (proto && !Object.hasOwn(proto, 'resolve')) proto = Object.getPrototypeOf(proto);
  assert.ok(proto);
  const original = Object.getOwnPropertyDescriptor(proto, 'resolve'); assert.equal(typeof original.value, 'function');
  const reached = Promise.withResolvers(), release = Promise.withResolvers(); let held = false;
  Object.defineProperty(proto, 'resolve', { ...original, value: async function(ref, ...args) {
    const record = await Reflect.apply(original.value, this, [ref, ...args]);
    if (!held && ref === target) { held = true; assert.ok(record && record.value === keys.old, 'Expected the real old credential'); reached.resolve(); await release.promise; }
    return record;
  } });
  return { reached: reached.promise, resume() { Object.defineProperty(proto, 'resolve', original); release.resolve(); } };
}

const root = await contextHome(), statePath = join(root.home, 'f059-accounts.json');
const scopes = {}, routes = {}, sessions = {}, refused = {}, stored = {};
let host;
try {
  for (const id of Object.keys(keys)) receivers[id] = await receiver(id);
  assert.equal(new Set(Object.values(receivers).map(r => r.baseUrl)).size, 3);
  host = await startContextHost({ ...root, allowedOrigins: Object.values(receivers).map(r => r.baseUrl), patches: [
    { id: 'agent-default-model', config: { provider: providers.a, model } },
    { insert: [{ id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'), config: { hostId, statePath, receiptProviders: Object.values(providers) } }] },
  ] });
  const { ctx, rpc } = host, cost = ctx.gxdeAccountCost;
  for (const id of Object.keys(keys)) await ctx.credentials.set(credentialRef(refs[id]), keys[id]);
  const config = (id, target) => ({ id, name, providerId: 'same-brand', nativeProvider: providers[id], protocol: 'openai', baseUrl: receivers[target].baseUrl,
    credentialRef: refs[target], billing: 'none', models: [{ id: model, name: 'Same model', contextWindowSize: 32768, maxTokens: 384, inputModalities: ['text'] }] });
  const b = cost.saveAccount(config('b', 'old')), a = cost.saveAccount(config('a', 'a'));
  assert.notEqual(a.credentialRef, b.credentialRef); assert.equal(a.name, b.name);
  const { workspace: { workspaceId } } = await rpc('workspace/create', { request: { path: root.workspace } });
  for (const id of ['a', 'b']) {
    const { sessionId } = await rpc('session/create', { request: { workspaceId, agentPreset: 'standard' } });
    const scope = scopes[id] = { hostId, workspaceId, sessionId };
    routes[id] = cost.saveRoute(scope, id, model); assert.deepEqual((await cost.applyRoute(scope)).selected, { provider: providers[id], model });
  }
  assert.notEqual(scopes.a.sessionId, scopes.b.sessionId);
  async function snapshot(stage, accounts) {
    const bytes = await readFile(statePath), data = JSON.parse(bytes), wantRoutes = accounts.some(item => item.id === 'b') ? [routes.a, routes.b] : [routes.a];
    assert.deepEqual(cost.listAccounts(), accounts); assert.deepEqual(data.accounts, accounts);
    assert.deepEqual(data.routes, wantRoutes); assert.deepEqual(cost.getRoute(scopes.a), routes.a);
    assert.deepEqual(cost.getRoute(scopes.b), wantRoutes.length === 2 ? routes.b : undefined);
    assert.equal((await lstat(statePath)).mode & 0o777, 0o600);
    const file = stage + '.store.json'; await save(file, bytes);
    stored[stage] = { file, order: data.accounts.map(item => item.id), routeAccounts: data.routes.map(r => r.accountId), sha256: digest(bytes) };
  }
  async function prompt(id, target, label) {
    const { sessionId } = scopes[id], requestId = randomUUID(), before = receipts.length;
    const { cursor } = await rpc('session/state', { request: { sessionId } });
    assert.ok((await rpc('session/prompt', { request: { sessionId, requestId, mode: 'queue', content: [{ type: 'text', text: 'GXDE-F059:' + label }] } })).accepted);
    assert.equal((await rpc('session/wait', { request: { sessionId, timeoutMs: 4500 } })).reason, 'idle');
    const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 64 } });
    assert.equal(page.hasMore, false);
    const events = page.records.filter(r => r.type === 'event' && r.event.seq > cursor).map(r => r.event);
    const user = events.find(e => e.type === 'user/message' && e.data.source?.rpcId === requestId);
    const completed = events.filter(e => e.type === 'assistant/message' || e.type === 'assistant/attempt');
    assert.equal(completed.length, 1); const [reply] = completed;
    const end = events.findLast(e => e.type === 'turn/end'); assert.ok(user && end && user.seq < reply.seq && reply.seq < end.seq);
    assert.equal(reply.type, 'assistant/message'); assert.equal(end.data.reason.kind, 'completed');
    assert.equal(reply.data.message.source.provider, providers[id]); assert.equal(reply.data.message.source.model, model);
    assert.equal(text(reply.data.message.content), 'Accepted by ' + target + ': ' + label);
    const row = cost.listRequests(scopes[id]).find(record => record.id === 'native:' + reply.seq);
    assert.ok(row && row.accountId === id && row.native.provider === providers[id]); assert.deepEqual(row.scope, scopes[id]);
    assert.equal(receipts.length, before + 1); assert.equal(receipts.at(-1).receiver, target); assert.equal(receipts.at(-1).label, label);
    sessions[label] = { sessionId, requestId, provider: providers[id], model, target, user: user.seq, reply: reply.seq, end: end.seq, record: row.id };
    await save(label + '.events.json', events);
  }
  const prepare = id => ctx.llm.prepareCall({ provider: providers[id], model });
  async function consume(call, label) {
    const chunks = [];
    for await (const chunk of call.stream({ ...call.config, messages: [{ role: 'user', content: [{ type: 'text', text: 'GXDE-F059:' + label }] }] })) chunks.push(chunk);
    const ends = chunks.filter(c => c.type === 'finish'); assert.equal(ends.length, 1); return ends[0].reason;
  }
  async function refusedCall(label, result, countBefore) {
    const finish = await result;
    assert.equal(finish.kind, 'error'); assert.equal(finish.failure.code, 'INVALID_PREPARED_CALL'); assert.equal(receipts.length, countBefore);
    refused[label] = { kind: finish.kind, code: finish.failure.code, receiptsBefore: countBefore, receiptsAfter: receipts.length };
  }
  phase = 'baseline'; await snapshot('baseline', [b, a]); await prompt('b', 'old', 'b-before');
  const keepA = await prepare('a'), staleEdit = await prepare('b'), resolving = await prepare('b');
  const beforeEdit = receipts.length, pause = pauseResolvedCredential(ctx.credentials, credentialRef(refs.old));
  let inFlight, edited, timer;
  try {
    phase = 'resolved-old-credential'; inFlight = consume(resolving, 'blocked-during');
    await Promise.race([pause.reached, inFlight.then(() => { throw new Error('Request finished before the credential barrier'); }),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Credential barrier timed out')), 3500); })]);
    phase = 'edit-b'; edited = cost.saveAccount(config('b', 'edited'));
  } finally { clearTimeout(timer); pause.resume(); }
  await refusedCall('afterCredential', inFlight, beforeEdit);
  await refusedCall('afterEdit', consume(staleEdit, 'blocked-edit'), beforeEdit);
  await snapshot('edited', [edited, a]);
  assert.equal((await consume(keepA, 'a-prepared')).kind, 'stop'); assert.equal(receipts.at(-1).receiver, 'a'); assert.equal(receipts.at(-1).label, 'a-prepared');
  phase = 'live-after-edit'; await prompt('a', 'a', 'a-after-edit'); await prompt('b', 'edited', 'b-after-edit');
  const staleDelete = await prepare('b'), beforeDelete = receipts.length;
  phase = 'delete-b'; cost.deleteAccount('b');
  await refusedCall('afterDelete', consume(staleDelete, 'blocked-delete'), beforeDelete);
  await assert.rejects(prepare('b'), error => error.code === 'INVALID_CONFIG');
  assert.equal(receipts.length, beforeDelete); await snapshot('deleted', [a]);
  await prompt('a', 'a', 'a-after-delete'); await snapshot('final', [a]);
  assert.deepEqual(cost.listRequests(scopes.b).map(row => row.id), [sessions['b-before'].record, sessions['b-after-edit'].record]);
  for (const id of Object.keys(keys)) assert.ok((await ctx.credentials.resolve(credentialRef(refs[id])))?.value === keys[id], 'Deleting metadata must not revoke credential material');
  if (receiverError) throw receiverError;
  assert.equal(host.network.blocked, 0);
  const payload = { hostId, scopes, routes, accounts: { a, b, edited }, endpoints: Object.fromEntries(Object.entries(receivers).map(([k, r]) => [k, r.baseUrl])),
    receipts, refused, stored, sessions, blocked: host.network.blocked, artifacts: { ...artifacts } };
  await save('account-editor.json', payload);
  console.log('GXDE_F059_EDITOR ' + digest(await readFile(join(evidence, 'account-editor.json'))));
} catch (error) { console.error('GXDE_F059_EDITOR_FAILED ' + phase, error); process.exitCode = 1; }
finally { try { await host?.close(); } finally { await Promise.all(Object.values(receivers).map(({ server }) => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }))); } }
