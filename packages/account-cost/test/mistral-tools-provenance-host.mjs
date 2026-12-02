// F064 extension: real Mistral-labelled native route, read-only tool turn, and in-flight price provenance.
// No old P1 window/output-cap/static-rate suite is invoked. Only the owned HTTP boundary is synthetic.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {setImmediate as yieldToIO} from 'node:timers/promises';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {expandAssistantStream} from '@deepseek-ai/dsh-llm';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const provider = 'mistral', model = 'mistral-large-latest', accountId = 'f064-owned-mistral';
const ref = 'GXDE_F064_EXTENSION', secret = 'synthetic-f064-' + randomUUID();
const requestId = randomUUID(), callId = 'f64' + randomUUID().replaceAll('-', '').slice(0, 6);
const marker = 'F064 owned tool turn ' + requestId, filename = 'mistral-来源-' + randomUUID() + '.txt';
const visible = 'Owned requested second line ' + randomUUID(), hidden = ['Owned first line ' + randomUUID(), 'Owned last line ' + randomUUID()];
const toolInput = {file_path: filename, offset: 2, limit: 1};
const fragments = ['{"file_path":"', filename + '","offset":2,', '"limit":1}'];
const reply = 'Owned Mistral tool result received ' + requestId;
const directoryPrice = 'Synthetic directory quotation: USD 700 per million input; not an invoice or charge.';
const localTariff = {currency: 'EUR', source: 'Explicit owned operator override; synthetic EUR per million, not a supplier bill',
  input: 4.5, output: 13, cachedRead: 0.5, cachedWrite: 2};
const wireUsage = [
  {prompt_tokens: 45, completion_tokens: 9, total_tokens: 54, prompt_tokens_details: {cached_tokens: 5, cache_write_tokens: 2}, cost: 0.03125, currency: 'USD'},
  {prompt_tokens: 33, completion_tokens: 7, total_tokens: 40, prompt_tokens_details: {cached_tokens: 3, cache_write_tokens: 1}, cost: 0.0625, currency: 'USD'},
];
const prefixSeen = Promise.withResolvers(), resumeSourceEdit = Promise.withResolvers();
const receipts = [], deltas = [], finishes = [], executions = [], reads = [], outcomes = [];
const out = process.argv[2] ? resolve(process.argv[2]) : undefined, require = createRequire(import.meta.url);
const text = value => typeof value === 'string' ? value : (value ?? []).filter(p => p.type === 'text').map(p => p.text).join('');
const hash = value => createHash('sha256').update(value).digest('hex');
let host, scope, phase = 'home', receiverError, postCount = 0, observations;
async function output(name, value) {
  if (out) await writeFile(join(out, name), JSON.stringify(value, null, 2) + '\n', {mode: 0o600});
}
async function bounded(promise) {
  const timeout = Promise.withResolvers();
  const timer = setTimeout(() => timeout.reject(new Error('Owned stream gate timed out')), 7000);
  try {return await Promise.race([promise, timeout.promise]);} finally {clearTimeout(timer);}
}
const sse = (step, delta, finish_reason, usage) => 'data: ' + JSON.stringify({id: requestId + '-' + step,
  object: 'chat.completion.chunk', created: 1700000000, model, choices: [{index: 0, delta, finish_reason}],
  ...(usage ? {usage} : {})}) + '\n\n';
const server = createServer((req, res) => {void (async () => {
  const receipt = {id: receipts.length, method: req.method, path: req.url, accountId,
    credentialMatched: req.headers.authorization === 'Bearer ' + secret, cookieAbsent: req.headers.cookie === undefined};
  receipts.push(receipt); assert.ok(receipt.credentialMatched); assert.ok(receipt.cookieAbsent);
  if (req.method === 'GET') {
    assert.equal(req.url, '/v1/models');
    receipt.directoryPriceDescription = directoryPrice; receipt.directoryQuotedCurrency = 'USD'; receipt.status = 200;
    res.writeHead(200, {'content-type': 'application/json'}).end(JSON.stringify({data: [{id: model, display_name: 'Owned Mistral sample',
      price_description: directoryPrice, pricing: {currency: 'USD', input: 700, output: 1900}}]}));
    return;
  }
  assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions'); assert.ok(scope);
  const parts = []; let size = 0;
  for await (const part of req) {size += part.length; assert.ok(size <= 512 * 1024); parts.push(part);}
  const body = JSON.parse(Buffer.concat(parts, size));
  assert.equal(body.model, model); assert.equal(body.stream, true);
  assert.ok(body.messages.some(m => m.role === 'user' && text(m.content) === marker));
  assert.ok(body.tools.some(t => t.type === 'function' && t.function?.name === 'read' && t.function.parameters?.properties?.file_path));
  const step = ++postCount; assert.ok(step <= 2);
  Object.assign(receipt, {requestId, sessionId: scope.sessionId, step, model: body.model, stream: body.stream,
    markerMatched: true, readToolAdvertised: true, responseUsageClaim: wireUsage[step - 1], status: 200});
  res.writeHead(200, {'content-type': 'text/event-stream'});
  if (step === 1) {
    assert.ok(body.messages.every(m => m.role !== 'tool' && !text(m.content).includes(visible)));
    res.write(sse(step, {role: 'assistant', tool_calls: [{index: 0, id: callId, type: 'function', function: {name: 'read', arguments: fragments[0]}}]}, null));
    await bounded(resumeSourceEdit.promise);
    for (const fragment of fragments.slice(1)) {
      const bytes = Buffer.from(sse(step, {tool_calls: [{index: 0, function: {arguments: fragment}}]}, null));
      const split = bytes.indexOf(Buffer.from('来'));
      if (split >= 0) {res.write(bytes.subarray(0, split + 1)); await yieldToIO(); res.write(bytes.subarray(split + 1)); receipt.utf8SplitAcrossWrites = true;}
      else res.write(bytes);
    }
    receipt.argumentFragments = fragments.length;
    res.end(sse(step, {}, 'tool_calls', wireUsage[0]) + 'data: [DONE]\n\n');
  } else {
    const calls = body.messages.flatMap(m => m.role === 'assistant' ? m.tool_calls ?? [] : []);
    const results = body.messages.filter(m => m.role === 'tool');
    assert.equal(calls.length, 1); assert.equal(results.length, 1);
    assert.equal(calls[0].id, callId); assert.equal(calls[0].function.name, 'read');
    assert.deepEqual(JSON.parse(calls[0].function.arguments), toolInput);
    assert.equal(results[0].tool_call_id, callId);
    assert.ok(text(results[0].content).includes('2: ' + visible));
    assert.ok(hidden.every(line => !text(results[0].content).includes(line)));
    receipt.toolCallId = callId; receipt.toolResultMatched = true; receipt.unrequestedLinesAbsent = true;
    res.end(sse(step, {role: 'assistant', content: reply}, null) + sse(step, {}, 'stop', wireUsage[1]) + 'data: [DONE]\n\n');
  }
})().catch(error => {receiverError ??= error; if (!res.headersSent) res.writeHead(400); res.end();});});

async function main() {
  const root = await contextHome(); assert.equal(process.env.M9_TEST_HOME, root.home);
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY']) assert.equal(process.env[key], undefined);
  await mkdir(process.env.XDG_STATE_HOME, {mode: 0o700});
  if (out) await mkdir(out, {recursive: true, mode: 0o700});
  await writeFile(join(root.workspace, filename), [hidden[0], visible, hidden[1]].join('\n'), {flag: 'wx', mode: 0o600});
  server.listen(0, '127.0.0.1'); await once(server, 'listening'); const origin = 'http://127.0.0.1:' + server.address().port;
  const statePath = join(root.home, 'f064-accounts.json'); const off = [];
  try {
    phase = 'boot';
    host = await startContextHost({...root, allowedOrigins: [origin], patches: [
      {id: 'agent-default-model', config: {provider, model}},
      {id: 'llm-pi-ai', config: {providers: {[provider]: {api: 'openai-completions', baseURL: origin + '/v1', apiKeyEnv: ref,
        retryPolicy: {mode: 'normal', maxRetries: 0}, timeoutMs: 12000,
        models: [{id: model, input: ['text'], contextWindow: 262144, maxTokens: 512, reasoningEfforts: false}],
        compat: {supportsStore: false, supportsDeveloperRole: false, supportsReasoningEffort: false, supportsStrictMode: false,
          supportsUsageInStreaming: true, supportsFinishReason: true, maxTokensField: 'max_tokens'}}}}},
      {insert: [{id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'), config: {hostId: 'owned-f064-extension', statePath}}]},
    ]});
    const {ctx, rpc} = host, cost = ctx.gxdeAccountCost;
    await ctx.credentials.set(credentialRef(ref), secret);
    cost.saveAccount({id: accountId, name: 'Owned Mistral tool turn', providerId: 'mistral', nativeProvider: provider,
      protocol: 'openai', baseUrl: origin + '/v1', credentialRef: ref, billing: 'auto', models: []});
    phase = 'directory'; const discovered = await cost.refreshModels(accountId);
    assert.equal(discovered.models[0].priceDescription, directoryPrice); assert.equal(discovered.models[0].pricing, undefined);
    const {workspace: {workspaceId}} = await rpc('workspace/create', {request: {path: root.workspace}});
    const {sessionId} = await rpc('session/create', {request: {workspaceId, agentPreset: 'standard'}});
    scope = {hostId: cost.hostId, workspaceId, sessionId}; cost.saveRoute(scope, accountId, model);
    assert.deepEqual((await cost.applyRoute(scope)).selected, {provider, model});
    const belongs = actor => actor?.agent?.id === sessionId && actor.callId === callId && actor.name === 'read';
    off.push(ctx.on('agent/assistant-stream', ({agent, frame}) => {
      if (agent.id !== sessionId || frame.type !== 'chunk') return;
      if (frame.chunk.type === 'tool-call-delta' && frame.chunk.argumentsDelta) {
        deltas.push(frame.chunk.argumentsDelta); if (deltas.join('') === fragments[0]) prefixSeen.resolve();
      }
      if (frame.chunk.type === 'finish') finishes.push(frame.chunk.reason.kind);
    }), ctx.on('tools/execute', (execution, next) => {
      if (belongs(execution)) executions.push({callId: execution.callId, arguments: execution.arguments, afterToolFinish: finishes.includes('tool-calls')});
      return next();
    }), ctx.on('fs/observed', (target, observation, actor) => {
      if (belongs(actor)) reads.push({path: target.displayPath, kind: observation.kind});
    }), ctx.on('tools/result', (execution, result) => {if (belongs(execution)) outcomes.push(result);}));
    const {cursor} = await rpc('session/state', {request: {sessionId}});
    phase = 'stream-prefix';
    assert.ok((await rpc('session/prompt', {request: {sessionId, requestId, mode: 'queue', content: [{type: 'text', text: marker}]}})).accepted);
    await bounded(prefixSeen.promise); if (receiverError) throw receiverError;
    assert.deepEqual(deltas, [fragments[0]]); assert.equal(postCount, 1);
    assert.equal(executions.length, 0); assert.equal(reads.length, 0); assert.equal(cost.listRequests(scope).length, 0);
    phase = 'explicit-operator-source-edit';
    const capturedBeforeEdit = cost.listAccounts().find(a => a.id === accountId); assert.equal(capturedBeforeEdit.models[0].pricing, undefined);
    const changed = cost.saveAccount({...capturedBeforeEdit, models: capturedBeforeEdit.models.map(m => ({...m, pricing: localTariff}))});
    assert.deepEqual(changed.models[0].pricing, localTariff);
    const sourceEdit = {afterNativeArgumentFragments: deltas.length, providerPostsStarted: postCount,
      toolExecutionsBeforeEdit: executions.length, settlementsBeforeEdit: cost.listRequests(scope).length,
      entry: 'AccountCost.saveAccount (explicit trusted operator action)', oldPricing: null, newPricing: localTariff};
    resumeSourceEdit.resolve();
    phase = 'tool-completion';
    assert.equal((await rpc('session/wait', {request: {sessionId, timeoutMs: 7000}})).reason, 'idle');
    if (receiverError) throw receiverError;
    const page = await rpc('session/events', {request: {address: {kind: 'session', sessionId}, maxMessages: 128}}); assert.equal(page.hasMore, false);
    const events = page.records.filter(r => r.type === 'event' && r.event.seq > cursor).map(r => r.event);
    const user = events.find(e => e.type === 'user/message' && e.data.source?.rpcId === requestId);
    const assistants = events.filter(e => e.type === 'assistant/message'), calls = events.filter(e => e.type === 'tool/call'), results = events.filter(e => e.type === 'tool/result');
    const end = events.findLast(e => e.type === 'turn/end');
    observations = {postCount, terminal: end?.data.reason.kind, terminalCode: end?.data.reason.error?.code,
      assistants: assistants.length, toolCalls: calls.length, toolResults: results.length, executions: executions.length};
    assert.equal(end?.data.reason.kind, 'completed'); assert.equal(postCount, 2);
    assert.equal(assistants.length, 2); assert.equal(calls.length, 1); assert.equal(results.length, 1);
    assert.equal(events.filter(e => e.type === 'assistant/attempt').length, 0);
    assert.ok([user, assistants[0], calls[0], results[0], assistants[1], end].every((event, i, rows) => event && (i === 0 || rows[i - 1].seq < event.seq)));
    assert.deepEqual(deltas, fragments); assert.deepEqual(finishes, ['tool-calls', 'stop']);
    const durable = expandAssistantStream(assistants[0].data.stream).map(entry => entry.chunk);
    assert.deepEqual(durable.filter(c => c.type === 'tool-call-delta' && c.argumentsDelta).map(c => c.argumentsDelta), fragments);
    assert.equal(calls[0].data.name, 'read'); assert.equal(calls[0].data.callId, callId); assert.deepEqual(JSON.parse(calls[0].data.arguments), toolInput);
    assert.deepEqual(results[0].sourceEventSeqs, [calls[0].seq]); assert.equal(results[0].data.message.toolCallId, callId);
    assert.equal(executions.length, 1); assert.deepEqual(executions[0].arguments, toolInput); assert.equal(executions[0].afterToolFinish, true);
    assert.equal(reads.length, 1); assert.equal(reads[0].kind, 'present'); assert.equal(resolve(root.workspace, reads[0].path), join(root.workspace, filename));
    assert.equal(outcomes.length, 1); assert.equal(outcomes[0].isError, false); assert.deepEqual(outcomes[0].value.lines, [{number: 2, text: visible}]);
    assert.deepEqual(results[0].data.message.content, outcomes[0].content); assert.equal(text(assistants[1].data.message.content), reply);
    for (const a of assistants) {assert.equal(a.data.message.source.provider, provider); assert.equal(a.data.message.source.model, model);}
    phase = 'price-provenance'; const records = cost.listRequests(scope), summary = cost.summary(scope);
    observations = {...observations, records, summary};
    assert.equal(records.length, 2);
    for (const [i, record] of records.entries()) {
      assert.equal(record.id, 'native:' + assistants[i].seq); assert.equal(record.accountId, accountId); assert.equal(record.model, model);
      assert.equal(record.native.provider, provider); assert.equal(record.partial, false); assert.equal(record.reported, null);
      assert.equal(record.usageSource, 'native-normalized');
    }
    assert.equal(records[0].estimate.status, 'unpriced'); assert.equal(records[0].estimate.catalogUnavailable, 'non-catalog-endpoint');
    assert.equal(records[0].estimate.amount, null); assert.equal(records[0].estimate.currency, null);
    assert.equal(records[1].estimate.status, 'priced'); assert.equal(records[1].estimate.source, localTariff.source);
    assert.equal(records[1].estimate.currency, 'EUR'); assert.ok(records[1].estimate.amount > 0); assert.equal(records[1].estimate.catalog, undefined);
    assert.deepEqual(summary.reported, {}); assert.equal(summary.unknownReportedRequests, 2); assert.equal(summary.unknownChargeRequests, 1);
    assert.equal(summary.charged.EUR.reportedRequests, 0); assert.equal(summary.charged.EUR.estimatedRequests, 1);
    const beforeBilling = receipts.length, billing = await cost.readBilling(accountId);
    assert.equal(billing.status, 'unsupported'); assert.equal(billing.reason, 'unsupported-source'); assert.equal(receipts.length, beforeBilling);
    assert.equal(host.network.blocked, 0); assert.ok(!(await readFile(statePath, 'utf8')).includes(secret));
    const sample = await readFile(join(root.workspace, filename), 'utf8');
    assert.equal(sample, [hidden[0], visible, hidden[1]].join('\n'));
    const toolReceipt = {syntheticSample: {filename, contents: sample, sha256: hash(sample)},
      nativeCall: {seq: calls[0].seq, callId: calls[0].data.callId, name: calls[0].data.name, arguments: calls[0].data.arguments},
      execution: {callId: executions[0].callId, arguments: executions[0].arguments, afterToolFinish: executions[0].afterToolFinish},
      executorResult: {isError: outcomes[0].isError, path: outcomes[0].value.path, lines: outcomes[0].value.lines, content: outcomes[0].content},
      nativeResult: {seq: results[0].seq, sourceEventSeqs: results[0].sourceEventSeqs, role: results[0].data.message.role,
        toolCallId: results[0].data.message.toolCallId, content: results[0].data.message.content},
      secondProviderReceiptId: receipts.find(r => r.step === 2).id,
      finalAssistant: {seq: assistants[1].seq, source: assistants[1].data.message.source, content: assistants[1].data.message.content}};
    const encodedToolReceipt = JSON.stringify(toolReceipt);
    assert.ok(!encodedToolReceipt.includes(secret)); assert.ok(!/Bearer\s|"(?:authorization|cookie|rawBody)"\s*:/.test(encodedToolReceipt));
    await output('tool-receipts.json', toolReceipt);
    const productFiles = {};
    for (const path of ['src/index.ts', 'src/catalog.ts', 'src/providers.ts', 'src/accounting.ts', 'src/native-catalog.ts', 'src/mistral-tariff.ts', 'dist/index.js', 'dist/catalog.js', 'dist/accounting.js'])
      productFiles[path] = hash(await readFile(new URL('../' + path, import.meta.url)));
    const proof = {feature: 'F064', scope: 'New read-only Mistral-compatible tool turn and in-flight source capture; not the earlier P1 window/output/static-rate cases',
      product: {plugin: require('../package.json').version, dsh: require('@deepseek-ai/dsh/package.json').version,
        piAi: JSON.parse(await readFile(new URL('../package.json', import.meta.resolve('@earendil-works/pi-ai')), 'utf8')).version, node: process.version, productFiles},
      accountId, provider, model, sessionId, requestId, receipts, sourceEdit, toolReceiptFile: 'tool-receipts.json',
      tool: {callId, directoryRequests: receipts.filter(r => r.method === 'GET').length, modelRequests: postCount,
        argumentFragments: deltas.length, durableFragmentsMatched: true, utf8SplitAcrossWrites: receipts.find(r => r.step === 1).utf8SplitAcrossWrites === true,
        executions: executions.length, observedReads: reads.length, returnedLineNumbers: outcomes[0].value.lines.map(line => line.number),
        requestedLineMatched: true, unrequestedLinesAbsent: true, nativeToolResultMatched: true, secondRequestResultMatched: true,
        eventSeqs: {user: user.seq, assistants: assistants.map(e => e.seq), call: calls[0].seq, result: results[0].seq, end: end.seq}, terminal: end.data.reason.kind},
      price: {directory: {description: directoryPrice, nativeTariffAdoptedFromDirectory: false},
        responseClaims: wireUsage.map((u, i) => ({step: i + 1, amount: u.cost, currency: u.currency, source: 'synthetic owned provider response, not a bill'})),
        records, summary, actualBilling: {status: billing.status, reason: billing.reason, networkRequests: receipts.length - beforeBilling, verified: false}},
      isolation: {hostStarts: 1, ownedReceivers: 1, blockedOperations: host.network.blocked, hostDesktopConnected: false},
      limits: ['Only the configured native Mistral-compatible route and synthetic provider input were exercised; no commercial endpoint or entitlement.',
        'Directory descriptions and response monetary extensions are source claims, not a supplier invoice or money paid.',
        'The later EUR amount is a local estimate after an explicit operator edit, not native provider-reported cost.',
        'No official-origin positive-price lookup, live commercial tariff, old P1 window/output-cap rerun, Qt UI or actual billing verification.']};
    const encoded = JSON.stringify(proof); assert.ok(!encoded.includes(secret)); assert.ok(!/Bearer\s|"(?:authorization|cookie|rawBody)"\s*:/.test(encoded));
    await output('proof.json', proof); return proof;
  } finally {
    resumeSourceEdit.resolve(); for (const dispose of off) dispose();
    try {await host?.close();} finally {
      if (server.listening) {const closed = Promise.withResolvers(); server.close(closed.resolve); server.closeAllConnections(); await closed.promise;}
      await output('receipts.json', {receipts, fixtureError: receiverError ? {code: receiverError.code ?? 'receiver-error'} : null});
    }
  }
}
try {console.log('GXDE_F064_TOOLS_PRICE ' + JSON.stringify(await main()));}
catch (error) {
  const line = /mistral-tools-provenance-host\.mjs:(\d+)/.exec(String(error.stack))?.[1];
  await output('failure.json', {phase, code: error.code ?? 'host-error', line, observations});
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED ' + phase + '\n'); process.exitCode = 1;
}
