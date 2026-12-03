// Two real DSH sessions use AccountCost's explicitly owned OpenAI Chat Completions routes.
// The receiver records wire bodies only; it never imports a receipt or mutates an accounting ledger.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { lstat, readFile, stat, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { isAbsolute, join } from 'node:path';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { expandAssistantStream } from '@deepseek-ai/dsh-llm';
import { chargeFor } from 'gxde-plugin-account-cost';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const [mode, evidence] = process.argv.slice(2);
assert.ok(mode === 'live' || mode === 'cold');
assert.ok(evidence && isAbsolute(evidence));
const hostId = 'owned-f082-reported-host', model = 'same-model-id', display = 'Same model and account display';
const providers = { a: 'owned-f082-receipt-a', b: 'owned-f082-receipt-b' };
const accountIds = { a: 'f082-account-a', b: 'f082-account-b' };
const repeatedResponseId = 'f082-deliberately-repeated-provider-response-id';
const tariffs = {
  a: { currency: 'USD', source: 'Independent local A tariff', input: 2, output: 6, cachedRead: 1, cachedWrite: 3 },
  b: { currency: 'GBP', source: 'Independent local B tariff', input: 7, output: 11, cachedRead: 2, cachedWrite: 4 },
};
const cases = [
  { label: 'zero', account: 'a', input: 1000, output: 100, wireMoney: { cost: 0, currency: 'USD' }, reported: { amount: 0, currency: 'USD' } },
  { label: 'positive', account: 'b', input: 2000, output: 200, wireMoney: { cost: 0.125, currency: 'EUR' }, reported: { amount: 0.125, currency: 'EUR' } },
  { label: 'missing-cost', account: 'b', input: 3000, output: 300, wireMoney: {}, reported: null },
  { label: 'invalid-currency', account: 'a', input: 4000, output: 400, wireMoney: { cost: 0.5, currency: 'ZZZ' }, reported: { amount: 0.5, currency: null } },
  { label: 'missing-currency', account: 'a', input: 5000, output: 500, wireMoney: { cost: 0.25 }, reported: { amount: 0.25, currency: null } },
];
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const flat = content => typeof content === 'string' ? content : content.filter(b => b.type === 'text').map(b => b.text).join('');
const closeNumber = (actual, expected) => assert.ok(typeof actual === 'number' && Math.abs(actual - expected) < 1e-12, 'Incorrect monetary total');
const estimateFor = plan => plan.input * tariffs[plan.account].input / 1_000_000 + plan.output * tariffs[plan.account].output / 1_000_000;
const expectedCharge = plan => plan.reported?.currency
  ? { source: 'reported', ...plan.reported }
  : { source: 'estimated', amount: estimateFor(plan), currency: tariffs[plan.account].currency };
let phase = 'isolation';
const keys = mode === 'live' ? { a: randomUUID(), b: randomUUID() } : {};
const artifacts = {};
async function artifact(name, bytes) {
  const body = Buffer.isBuffer(bytes) ? bytes : Buffer.from(bytes);
  for (const secret of Object.values(keys)) assert.ok(!body.includes(secret), 'Credential leaked into evidence');
  await writeFile(join(evidence, name), body, { mode: 0o600, flag: 'wx' });
  return artifacts[name] = { sha256: digest(body), bytes: body.length };
}
const jsonArtifact = (name, value) => artifact(name, JSON.stringify(value, null, 2) + '\n');
async function stored(path) {
  const [bytes, info] = await Promise.all([readFile(path), stat(path, { bigint: true })]);
  assert.equal(Number(info.mode & 0o777n), 0o600);
  return { bytes, data: JSON.parse(bytes), sha256: digest(bytes), identity: [info.dev, info.ino, info.size, info.mtimeNs, info.ctimeNs].map(String) };
}
const diskIdentity = ({ sha256, identity }) => ({ sha256, identity });
const failure = Promise.withResolvers();
failure.promise.catch(() => {});
function bounded(promise, label) {
  let timer;
  return Promise.race([promise, failure.promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error('Bound exceeded: ' + label)), 4500);
  })]).finally(() => clearTimeout(timer));
}

async function receiver(account, plans, requests) {
  const server = createServer((req, res) => { void (async () => {
    assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions');
    assert.ok(req.headers.authorization === 'Bearer ' + keys[account], 'Wrong owned account credential');
    assert.equal(req.headers.cookie, undefined);
    const buffers = []; let size = 0;
    for await (const bytes of req) { size += bytes.length; assert.ok(size <= 256 * 1024); buffers.push(bytes); }
    const raw = Buffer.concat(buffers, size), body = JSON.parse(raw);
    assert.equal(body.model, model); assert.equal(body.stream, true);
    assert.equal(body.stream_options?.include_usage, true);
    const userText = body.messages.filter(message => message.role === 'user').map(message => flat(message.content));
    const matches = plans.filter(item => userText.some(value => value.includes(item.marker)));
    assert.ok(matches.every(item => item.account === account), 'Foreign account marker in request history');
    const fresh = matches.filter(item => item.cursor !== undefined && !item.request);
    assert.equal(fresh.length, 1, 'Missing, ambiguous or repeated inference request');
    const [plan] = fresh, marker = plan.marker;
    assert.equal(userText.reduce((count, value) => count + value.split(marker).length - 1, 0), 1, 'Ambiguous current input');
    assert.ok(!raw.includes('gxdeChargeTicket'), 'Accounting ticket was sent upstream');
    const request = plan.request = { label: plan.label, accountId: accountIds[account], provider: providers[account],
      scope: plan.scope, promptRequestId: plan.promptRequestId, marker, method: req.method, path: req.url,
      baseUrl: plan.baseUrl, authenticated: true, model: body.model, responseId: repeatedResponseId,
      requestArtifact: plan.label + '.request.json', responseArtifact: plan.label + '.response.sse' };
    requests.push(request);
    request.requestBody = await artifact(request.requestArtifact, raw);
    const envelope = { id: repeatedResponseId, object: 'chat.completion.chunk', created: 1700000000, model };
    const data = value => Buffer.from('data: ' + JSON.stringify({ ...envelope, ...value }) + '\n\n');
    const sent = [];
    const send = bytes => { res.write(bytes); sent.push(bytes); };
    res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
    send(data({ choices: [{ index: 0, delta: { role: 'assistant', content: plan.responseText }, finish_reason: null }] }));
    plan.received.resolve();
    await bounded(plan.release.promise, plan.label + ' release');
    send(data({ choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] }));
    // The charge is top-level structured usage AFTER the stop choice, never assistant text.
    request.usage = { prompt_tokens: plan.input, completion_tokens: plan.output, total_tokens: plan.input + plan.output,
      prompt_tokens_details: { cached_tokens: 0 }, ...plan.wireMoney };
    send(data({ choices: [], usage: request.usage }));
    const finished = once(res, 'finish'), done = Buffer.from('data: [DONE]\n\n');
    sent.push(done); res.end(done); await bounded(finished, plan.label + ' response finish');
    request.responseBody = await artifact(request.responseArtifact, Buffer.concat(sent));
    plan.sent.resolve();
  })().catch(error => { failure.reject(error); if (!res.headersSent) res.writeHead(400); res.end(); }); });
  server.requestTimeout = 6000; server.headersTimeout = 6000;
  server.listen(0, '127.0.0.1'); await bounded(once(server, 'listening'), 'receiver listen');
  return { server, origin: 'http://127.0.0.1:' + server.address().port };
}

async function events(rpc, sessionId) {
  const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 128 } });
  assert.equal(page.hasMore, false);
  return page.records.filter(record => record.type === 'event').map(record => record.event);
}
function assertRecord(plan, record, completion) {
  assert.ok(record, 'Real native completion did not settle');
  assert.deepEqual(record.scope, plan.scope); assert.equal(record.accountId, accountIds[plan.account]);
  assert.equal(record.model, model); assert.equal(record.usageSource, 'native-normalized'); assert.equal(record.partial, false);
  assert.equal(record.id, 'native:' + completion.seq);
  assert.ok(Number.isSafeInteger(record.requestedAt) && record.requestedAt > 0);
  assert.deepEqual(record.reported, plan.reported);
  assert.equal(record.native.provider, providers[plan.account]); assert.equal(record.native.seq, completion.seq);
  assert.equal(record.native.turn, completion.data.turn); assert.equal(record.native.step, completion.data.step);
  assert.equal(record.native.eventType, 'assistant/message');
  if (plan.reported !== null) assert.deepEqual(record.native.reportedSource, { field: 'usage.cost', baseUrl: plan.baseUrl });
  else assert.equal(record.native.reportedSource, undefined);
  for (const [key, value] of Object.entries({ inputTokens: plan.input, outputTokens: plan.output,
    cacheReadTokens: 0, cacheWriteTokens: 0, totalTokens: plan.input + plan.output })) assert.equal(record.usage[key], value);
  assert.equal(record.estimate.status, 'priced'); assert.equal(record.estimate.currency, tariffs[plan.account].currency);
  assert.equal(record.estimate.source, tariffs[plan.account].source);
  closeNumber(record.estimate.amount, estimateFor(plan)); assert.ok(record.estimate.amount > 0);
  const charged = chargeFor(record), expected = expectedCharge(plan);
  assert.equal(charged?.source, expected.source); assert.equal(charged?.currency, expected.currency); closeNumber(charged?.amount, expected.amount);
  const source = completion.data.message.source;
  assert.equal(source.provider, providers[plan.account]); assert.equal(source.model, model);
  assert.equal(flat(completion.data.message.content), plan.responseText);
  const finish = expandAssistantStream(completion.data.stream).filter(frame => frame.chunk.type === 'finish');
  assert.equal(finish.length, 1); assert.equal(finish[0].chunk.reason.kind, 'stop');
  const ticket = source.replayState?.response?.gxdeChargeTicket;
  assert.equal(finish[0].chunk.replayState?.response?.gxdeChargeTicket, ticket);
  if (plan.reported === null) assert.equal(ticket, undefined, 'Missing money reused another attempt ticket');
  else { assert.ok(typeof ticket === 'string' && ticket.length > 0); assert.notEqual(ticket, repeatedResponseId); }
  return { ticket, charged, finish: finish[0].chunk, source };
}
function assertSummary(cost, scope, plans) {
  const summary = cost.summary(scope), reported = {}, estimated = {}, charged = {};
  for (const plan of plans) {
    if (plan.reported?.currency) {
      const subtotal = reported[plan.reported.currency] ??= { amount: 0, requests: 0 };
      subtotal.amount += plan.reported.amount; subtotal.requests++;
    }
    const quote = estimated[tariffs[plan.account].currency] ??= { amount: 0, requests: 0 };
    quote.amount += estimateFor(plan); quote.requests++;
    const selected = expectedCharge(plan), subtotal = charged[selected.currency] ??= { amount: 0, reportedRequests: 0, estimatedRequests: 0 };
    subtotal.amount += selected.amount; subtotal[selected.source === 'reported' ? 'reportedRequests' : 'estimatedRequests']++;
  }
  assert.equal(summary.requests, plans.length); assert.equal(summary.partialRequests, 0);
  assert.equal(summary.unknownReportedRequests, plans.filter(plan => !plan.reported?.currency).length);
  assert.equal(summary.unknownChargeRequests, 0); assert.equal(summary.unpricedRequests, 0);
  for (const [key, expected] of Object.entries({ reported, estimated, charged })) {
    assert.deepEqual(Object.keys(summary[key]).sort(), Object.keys(expected).sort());
    for (const [unit, values] of Object.entries(expected)) {
      closeNumber(summary[key][unit].amount, values.amount);
      for (const field of Object.keys(values).filter(field => field !== 'amount')) assert.equal(summary[key][unit][field], values[field]);
    }
  }
  for (const [dimension, field] of [['inputTokens', 'input'], ['outputTokens', 'output']]) {
    assert.deepEqual(summary.tokens[dimension], { knownSubtotal: plans.reduce((sum, plan) => sum + plan[field], 0), knownRequests: plans.length, unknownRequests: 0 });
  }
  assert.deepEqual(cost.summaryForSession(scope.sessionId), summary);
  assert.equal(cost.summary({ ...scope, workspaceId: 'f082-unrelated-workspace' }).requests, 0);
  return summary;
}

async function run() {
  const evidenceInfo = await lstat(evidence);
  assert.ok(evidenceInfo.isDirectory() && !evidenceInfo.isSymbolicLink() && (evidenceInfo.mode & 0o077) === 0);
  assert.equal(evidenceInfo.uid, process.getuid());
  const root = await contextHome(mode === 'live' ? 'restartable' : 'reopen');
  const statePath = join(root.home, 'reported-provider-store.json');
  const requests = [], plans = [], receivers = {}, results = {}, completionOrder = [];
  let host;
  try {
    let live, before;
    if (mode === 'live') {
      assert.notEqual(keys.a, keys.b);
      for (const account of ['a', 'b']) receivers[account] = await receiver(account, plans, requests);
      assert.notEqual(receivers.a.origin, receivers.b.origin);
    } else {
      live = JSON.parse(await readFile(join(evidence, 'reported-provider-live.json'), 'utf8'));
      before = await stored(statePath);
      assert.equal(before.sha256, live.store.sha256);
      assert.deepEqual(before.data.requests, live.storedRequests);
    }
    phase = 'boot-' + mode;
    host = await startContextHost({ ...root, allowedOrigins: Object.values(receivers).map(item => item.origin), patches: [
      { id: 'agent-default-model', config: { provider: providers.a, model } },
      { insert: [{ id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'),
        config: { hostId, statePath, receiptProviders: Object.values(providers) } }] },
    ] });
    const { ctx, rpc } = host, cost = ctx.gxdeAccountCost;
    assert.ok(cost); assert.equal(cost.hostId, hostId);
    if (mode === 'cold') {
      phase = 'cold-readback';
      const readback = {};
      assert.deepEqual(cost.listAccounts(), live.accounts);
      for (const account of ['a', 'b']) {
        const scope = live.scopes[account], rows = cost.listRequests(scope);
        assert.deepEqual(rows, live.readback[account].rows);
        // These native APIs load the saved sessions in a fresh real host; no event or receipt is injected.
        const first = await events(rpc, scope.sessionId);
        const state = await rpc('session/state', { request: { sessionId: scope.sessionId } });
        assert.equal(state.running, false);
        const second = await events(rpc, scope.sessionId);
        assert.deepEqual(second, first);
        const completions = first.filter(event => event.type === 'assistant/message');
        const expected = cases.filter(plan => plan.account === account).map(plan => ({ ...plan, ...live.cases[plan.label].identity }));
        assert.equal(completions.length, expected.length);
        for (const plan of expected) {
          const completion = completions.find(event => event.seq === live.cases[plan.label].completionSeq);
          assert.ok(completion); assertRecord(plan, rows.find(row => row.id === 'native:' + completion.seq), completion);
        }
        const summary = assertSummary(cost, scope, expected);
        assert.deepEqual(summary, live.readback[account].summary); assert.deepEqual(cost.listRequests(scope), rows);
        readback[account] = { rows, summary, completionSeqs: completions.map(event => event.seq) };
        await jsonArtifact('reported-provider-cold-' + account + '.events.json', first);
      }
      const after = await stored(statePath);
      assert.deepEqual(diskIdentity(after), diskIdentity(before), 'Cold native reads rewrote or double-billed the Store');
      assert.deepEqual(after.data.requests, live.storedRequests);
      await artifact('reported-provider-store-cold.json', after.bytes);
      assert.equal(host.network.blocked, 0);
      await host.close(); host = undefined;
      const afterClose = await stored(statePath); assert.deepEqual(diskIdentity(afterClose), diskIdentity(before));
      const result = { schema: 1, pid: process.pid, node: process.version, mode, scopes: live.scopes, readback,
        receiversStarted: 0, blockedOperations: 0, before: diskIdentity(before), after: diskIdentity(afterClose), artifacts };
      await jsonArtifact('reported-provider-cold.json', result);
      return;
    }
    phase = 'configure-owned-accounts';
    for (const account of ['a', 'b']) {
      const ref = 'GXDE_F082_OWNED_' + account.toUpperCase();
      await ctx.credentials.set(credentialRef(ref), keys[account]);
      cost.saveAccount({ id: accountIds[account], name: display, providerId: 'same-provider-brand', protocol: 'openai',
        nativeProvider: providers[account], baseUrl: receivers[account].origin + '/v1', credentialRef: ref, billing: 'none',
        models: [{ id: model, name: display, contextWindowSize: 32768, maxTokens: 1024, inputModalities: ['text'], pricing: tariffs[account] }] });
    }
    const { workspace: { workspaceId } } = await rpc('workspace/create', { request: { path: root.workspace } });
    const scopes = {};
    for (const account of ['a', 'b']) {
      const { sessionId } = await rpc('session/create', { request: { workspaceId, agentPreset: 'standard' } });
      const scope = scopes[account] = { hostId, workspaceId, sessionId }, route = { provider: providers[account], model };
      if (account === 'a') { cost.saveRoute(scope, accountIds[account], model); assert.deepEqual((await cost.applyRoute(scope)).selected, route); }
      else { assert.equal(cost.getRoute(scope), undefined); assert.deepEqual((await rpc('session/selectModel', { request: { sessionId, ...route } })).selected, route); }
    }
    for (const definition of cases) {
      const scope = scopes[definition.account], promptRequestId = randomUUID();
      plans.push({ ...definition, scope, promptRequestId, baseUrl: receivers[definition.account].origin + '/v1',
        marker: 'GXDE_F082:' + definition.label + ':' + scope.sessionId + ':' + promptRequestId,
        responseText: definition.label === 'missing-cost' ? 'Quoted USD 900.50 is ordinary content, not a usage.cost receipt.' : 'Owned receipt response: ' + definition.label,
        received: Promise.withResolvers(), release: Promise.withResolvers(), sent: Promise.withResolvers() });
    }
    async function prompt(plan) {
      plan.cursor = (await rpc('session/state', { request: { sessionId: plan.scope.sessionId } })).cursor;
      assert.ok((await rpc('session/prompt', { request: { sessionId: plan.scope.sessionId, requestId: plan.promptRequestId,
        mode: 'queue', content: [{ type: 'text', text: plan.marker }] } })).accepted);
    }
    async function settle(plan) {
      plan.release.resolve();
      const idle = await bounded(rpc('session/wait', { request: { sessionId: plan.scope.sessionId, timeoutMs: 4000 } }), plan.label + ' idle');
      assert.equal(idle.reason, 'idle'); await bounded(plan.sent.promise, plan.label + ' wire capture');
      const log = (await events(rpc, plan.scope.sessionId)).filter(event => event.seq > plan.cursor);
      const user = log.find(event => event.type === 'user/message' && event.data.source?.rpcId === plan.promptRequestId);
      const completions = log.filter(event => event.type === 'assistant/message' || event.type === 'assistant/attempt');
      const end = log.findLast(event => event.type === 'turn/end');
      assert.ok(user && end); assert.equal(end.data.reason.kind, 'completed'); assert.equal(completions.length, 1);
      const [completion] = completions; assert.equal(completion.type, 'assistant/message');
      assert.ok(user.seq < completion.seq && completion.seq < end.seq);
      const record = cost.listRequests(plan.scope).find(row => row.id === 'native:' + completion.seq);
      const provenance = assertRecord(plan, record, completion);
      completionOrder.push(plan.label);
      results[plan.label] = { identity: { scope: plan.scope, baseUrl: plan.baseUrl, marker: plan.marker, promptRequestId: plan.promptRequestId,
        responseText: plan.responseText }, userSeq: user.seq, completionSeq: completion.seq, endSeq: end.seq,
        record, ...provenance, request: plan.request };
    }
    phase = 'overlapping-reversed-finishes';
    const [zero, positive] = plans;
    await prompt(zero); await prompt(positive);
    await bounded(Promise.all([zero.received.promise, positive.received.promise]), 'overlapping requests');
    for (const scope of Object.values(scopes)) {
      assert.equal((await rpc('session/state', { request: { sessionId: scope.sessionId } })).running, true);
      assert.deepEqual(cost.listRequests(scope), []);
    }
    await settle(positive);
    assert.deepEqual(cost.listRequests(scopes.a), []);
    assert.equal((await rpc('session/state', { request: { sessionId: scopes.a.sessionId } })).running, true);
    await settle(zero);
    assert.deepEqual(chargeFor(results.zero.record), { source: 'reported', amount: 0, currency: 'USD' });
    for (const plan of plans.slice(2)) { phase = plan.label; await prompt(plan); await bounded(plan.received.promise, plan.label + ' received'); await settle(plan); }
    phase = 'durable-readback';
    assert.equal(requests.length, cases.length);
    assert.deepEqual(completionOrder, ['positive', 'zero', 'missing-cost', 'invalid-currency', 'missing-currency']);
    const tickets = Object.values(results).map(result => result.ticket).filter(ticket => ticket !== undefined);
    assert.equal(tickets.length, 4); assert.equal(new Set(tickets).size, 4, 'Repeated upstream ids reused an attempt ticket');
    const readback = {};
    for (const account of ['a', 'b']) {
      const rows = cost.listRequests(scopes[account]), expected = plans.filter(plan => plan.account === account);
      assert.equal(rows.length, expected.length);
      const summary = assertSummary(cost, scopes[account], expected);
      readback[account] = { rows, summary };
      await jsonArtifact('reported-provider-live-' + account + '.events.json', await events(rpc, scopes[account].sessionId));
    }
    const accounts = cost.listAccounts(), disk = await stored(statePath);
    assert.deepEqual(disk.data.accounts, accounts); assert.equal(disk.data.requests.length, cases.length);
    for (const account of ['a', 'b']) assert.deepEqual(disk.data.requests.filter(row => row.scope.sessionId === scopes[account].sessionId), readback[account].rows);
    assert.equal(host.network.blocked, 0);
    await host.close(); host = undefined;
    const closed = await stored(statePath); assert.deepEqual(diskIdentity(closed), diskIdentity(disk));
    await artifact('reported-provider-store-live.json', closed.bytes);
    await jsonArtifact('reported-provider-live.json', { schema: 1, proof: 'owned-openai-chat-completions-native-request-charge',
      pid: process.pid, node: process.version, mode, hostId, workspaceId, model, display, receiptProviders: Object.values(providers),
      accounts, scopes, completionOrder, repeatedResponseId, overlappingRequests: ['zero', 'positive'], cases: results, readback,
      storedRequests: closed.data.requests, store: diskIdentity(closed), blockedOperations: 0, artifacts });
  } finally {
    for (const plan of plans) plan.release.resolve();
    try { await host?.close(); }
    finally { for (const { server } of Object.values(receivers)) if (server.listening) await new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }); }
  }
}
try { await run(); console.log('GXDE_F082_REPORTED_PROVIDER_' + mode.toUpperCase() + '_VERIFIED'); }
catch (error) {
  const line = String(error?.stack).match(/reported-provider-host\.mjs:(\d+)/)?.[1] ?? 'host';
  process.stderr.write('GXDE_F082_REPORTED_PROVIDER_FAILED ' + phase + ':' + line + ':' + String(error?.code ?? 'error').replace(/[^\w-]/g, '') + '\n');
  process.exitCode = 1;
}
