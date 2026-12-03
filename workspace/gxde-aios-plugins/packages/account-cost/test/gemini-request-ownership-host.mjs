// Only the Gemini peer is synthetic. Node loads the shipped plugins and DSH owns both sessions, image admission and read.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { lstat, mkdir, readFile, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { registerHooks } from 'node:module';
import { isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const evidence = process.argv[2]; assert.ok(evidence && isAbsolute(evidence));
const directory = await lstat(evidence);
assert.ok(directory.isDirectory() && !directory.isSymbolicLink() && directory.uid === process.getuid() && (directory.mode & 0o077) === 0);
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const secret = randomUUID(), files = {}, loaded = {};
async function save(name, bytes) {
  const data = Buffer.isBuffer(bytes) ? bytes : Buffer.from(JSON.stringify(bytes, null, 2) + '\n');
  assert.ok(!data.includes(secret), 'Credential in test artifact');
  await writeFile(join(evidence, name), data, { flag: 'wx', mode: 0o600 }); files[name] = sha(data);
}
// Observe bytes actually returned by Node's loader, not a later read of dist. The hook returns the original load result.
const accountEntry = import.meta.resolve('gxde-plugin-account-cost');
const watch = new Map(Object.entries({ account: accountEntry, endpoint: new URL('./native-catalog.js', accountEntry).href,
  providers: new URL('./providers.js', accountEntry).href,
  attachments: import.meta.resolve('gxde-plugin-portal/original-attachments'), dsh: import.meta.resolve('@deepseek-ai/dsh-llm-pi-ai'),
  googleApi: import.meta.resolve('@earendil-works/pi-ai/api/google-generative-ai'), googleSdk: import.meta.resolve('@google/genai'),
}).map(([name, url]) => [url, name]));
const hook = registerHooks({ load(url, context, next) {
  const result = next(url, context), name = watch.get(url);
  if (name && result.source != null) { const bytes = Buffer.from(result.source); loaded[name] = { path: fileURLToPath(url), bytes: bytes.length, sha256: sha(bytes) }; }
  return result;
} });
const [{ default: sharp }, { credentialRef }, { expandAssistantStream }, { contextHome, startContextHost }] = await Promise.all([
  import('sharp'), import('@deepseek-ai/dsh-credentials'), import('@deepseek-ai/dsh-llm'), import('../../../test/context-host.mjs'),
]);
const root = await contextHome(), statePath = join(root.home, 'gemini-accounts.json');
for (const key of ['GEMINI_API_KEY', 'GOOGLE_API_KEY', 'GOOGLE_APPLICATION_CREDENTIALS', 'GOOGLE_CLOUD_API_KEY']) assert.equal(process.env[key], undefined);
const provider = 'google', model = 'gemini-2.5-flash', ref = 'GXDE_F060_OWNED', accountId = 'f060-saved', hostId = 'f060-private';
const pixels = Buffer.from([13,43,67,255, 99,3,44,255, 17,151,73,255, 202,208,19,255, 9,96,128,255, 240,127,241,255]);
const width = 2, height = 3, png = await sharp(pixels, { raw: { width, height, channels: 4 } }).png().toBuffer();
const image = { width, height, mediaType: 'image/png', bytes: png.length, sha256: sha(png), pixelsSha256: sha(pixels) };
const requestIds = { picture: randomUUID(), other: randomUUID() };
const prompts = { picture: 'F060 palette: ' + requestIds.picture, other: 'F060 paper: ' + requestIds.other };
const args = { file_path: 'palette-' + randomUUID() + '.txt', offset: 2, limit: 1 }, line = 'private second line ' + randomUUID();
const hidden = ['first line ' + randomUUID(), 'last line ' + randomUUID()], note = [hidden[0], line, hidden[1], ''].join('\n');
const final = { promptTokenCount: 31, cachedContentTokenCount: 7, candidatesTokenCount: 9, thoughtsTokenCount: 4, totalTokenCount: 44 };
const progress = { ...final, candidatesTokenCount: 3, thoughtsTokenCount: 1, totalTokenCount: 35 };
const other = { promptTokenCount: 91, cachedContentTokenCount: 9, candidatesTokenCount: 5, thoughtsTokenCount: 2, totalTokenCount: 98 };
const reply = 'Finished reading the palette note.', otherReply = 'Independent session completed.';
const labels = ['image', 'different-path', 'tool-result'], gates = Object.fromEntries(labels.slice(0, 2).map(k => [k, { in: Promise.withResolvers(), out: Promise.withResolvers() }]));
const fault = Promise.withResolvers(); fault.promise.catch(() => {});
const wire = [], finished = [], basePath = '/tenant/paint/v1beta'; let toolOutput, phase = 'listen';
const text = blocks => blocks.filter(b => b.type === 'text').map(b => b.text).join('\n');
function only(rows) { assert.equal(rows.length, 1); return rows[0]; }
async function bounded(promise, marker) {
  let timer; try { return await Promise.race([promise, fault.promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Timed out at ' + marker)), 6500); })]); }
  finally { clearTimeout(timer); }
}
const server = createServer((req, res) => { void (async () => {
  const url = new URL(req.url, 'http://127.0.0.1'); assert.equal(req.method, 'POST');
  assert.equal(url.pathname, basePath + '/models/' + model + ':streamGenerateContent'); assert.deepEqual([...url.searchParams], [['alt', 'sse']]);
  assert.ok(req.headers['x-goog-api-key'] === secret && !req.headers.authorization && !req.headers.cookie, 'Private Gemini key mismatch');
  const buffers = []; let size = 0; for await (const part of req) { size += part.length; assert.ok(size <= 512 * 1024); buffers.push(part); }
  const raw = Buffer.concat(buffers, size), body = JSON.parse(raw);
  const parts = body.contents.flatMap((c, i) => c.parts.map((part, j) => ({ role: c.role, i, j, part })));
  const user = only(parts.filter(o => o.role === 'user' && Object.values(prompts).includes(o.part.text)));
  const pics = parts.filter(o => o.part.inlineData), calls = parts.filter(o => o.part.functionCall), results = parts.filter(o => o.part.functionResponse);
  assert.ok(!parts.some(o => o.part.fileData));
  const label = user.part.text === prompts.other ? 'different-path' : results.length ? 'tool-result' : 'image';
  assert.equal(label, labels[wire.length], 'Unexpected call, extra retry or cross-session history');
  if (label === 'different-path') { assert.deepEqual([pics.length, calls.length, results.length], [0, 0, 0]); }
  else {
    const pic = only(pics); assert.equal(pic.role, 'user'); assert.equal(pic.i, user.i); assert.ok(pic.j > user.j);
    assert.equal(pic.part.inlineData.mimeType, image.mediaType); assert.equal(pic.part.inlineData.data, png.toString('base64'));
    const decoded = await sharp(Buffer.from(pic.part.inlineData.data, 'base64'), { limitInputPixels: 6 }).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
    assert.deepEqual([decoded.info.width, decoded.info.height], [width, height]); assert.deepEqual(decoded.data, pixels);
    const declaration = only(body.tools.flatMap(t => t.functionDeclarations ?? []).filter(d => d.name === 'read'));
    assert.ok(declaration.parametersJsonSchema.properties.file_path);
    if (label === 'image') { assert.deepEqual([calls.length, results.length], [0, 0]); assert.ok(!raw.includes(line)); }
    else {
      const call = only(calls), result = only(results);
      assert.equal(call.role, 'model'); assert.equal(result.role, 'user'); assert.equal(result.i, call.i + 1);
      assert.equal(call.part.functionCall.name, 'read'); assert.deepEqual(call.part.functionCall.args, args);
      assert.equal(result.part.functionResponse.name, 'read'); toolOutput = result.part.functionResponse.response.output;
      assert.ok(typeof toolOutput === 'string' && toolOutput.includes(line) && hidden.every(s => !toolOutput.includes(s)));
    }
  }
  await save(label + '.request.json', raw);
  wire.push({ label, method: req.method, path: url.pathname, alt: url.searchParams.get('alt'), keyMatched: true, requestSha256: sha(raw) });
  if (gates[label]) { gates[label].in.resolve(); await bounded(gates[label].out.promise, label + ' release'); }
  const frame = v => 'data: ' + JSON.stringify({ responseId: 'owned-' + label, modelVersion: model, ...v }) + '\n\n';
  const candidate = (parts, stop) => ({ candidates: [{ index: 0, content: { role: 'model', parts }, ...(stop && { finishReason: 'STOP' }) }] });
  const frames = label === 'image' ? [
    { ...candidate([{ thought: true, text: 'Checking the palette.' }], false), usageMetadata: progress },
    { ...candidate([{ functionCall: { name: 'read', args } }], true), usageMetadata: final }, { usageMetadata: final },
  ] : label === 'different-path' ? [{ ...candidate([{ text: otherReply }], true), usageMetadata: other }]
    : [candidate([{ text: reply }], true)]; // No usage anywhere in this second, successful model call.
  const bytes = Buffer.from(frames.map(frame).join('')); await save(label + '.response.sse', bytes);
  finished.push(label); res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' }).end(bytes);
})().catch(error => { fault.reject(error); if (!res.headersSent) res.writeHead(400); res.end(); }); });
let host;
try {
  await save('palette.png', png); await writeFile(join(root.workspace, args.file_path), note, { mode: 0o600, flag: 'wx' });
  const secondWorkspace = join(root.home, 'other-workspace'); await mkdir(secondWorkspace, { mode: 0o700 });
  server.listen(0, '127.0.0.1'); await once(server, 'listening'); const origin = 'http://127.0.0.1:' + server.address().port;
  const baseUrl = origin + basePath, wrongUrl = origin + '/tenant/paper/v1beta'; phase = 'boot';
  host = await startContextHost({ ...root, allowedOrigins: [origin], patches: [
    { id: 'llm-pi-ai', config: { providers: { google: { baseURL: baseUrl, apiKeyEnv: ref, models: [{ id: model, maxTokens: 512 }], retryPolicy: { mode: 'normal', maxRetries: 0 } } } } },
    { id: 'agent-default-model', config: { provider, model } }, { id: 'attachment-local', name: '@deepseek-ai/dsh-attachment-local', disabled: true },
    { insert: [{ id: 'gxde-portal-original-attachments', name: import.meta.resolve('gxde-plugin-portal/original-attachments') },
      { id: 'gxde-plugin-account-cost', name: accountEntry, config: { statePath, hostId } }] },
  ] });
  const { ctx, rpc } = host, cost = ctx.gxdeAccountCost;
  await ctx.credentials.set(credentialRef(ref), secret);
  const account = cost.saveAccount({ id: accountId, name: 'Private Gemini account', providerId: provider, nativeProvider: provider,
    protocol: 'gemini', baseUrl: origin + '/tenant/paint', credentialRef: ref, billing: 'none', models: [{ id: model }] });
  const scopes = {}, cursors = {};
  for (const [id, path] of Object.entries({ picture: root.workspace, other: secondWorkspace })) {
    const { workspace: { workspaceId } } = await rpc('workspace/create', { request: { path } });
    const { sessionId } = await rpc('session/create', { request: { workspaceId, agentPreset: 'standard' } });
    const scope = scopes[id] = { hostId, workspaceId, sessionId }; cost.saveRoute(scope, accountId, model);
    assert.deepEqual((await cost.applyRoute(scope, 'low')).selected, { provider, model, reasoningEffort: 'low' });
    cursors[id] = (await rpc('session/state', { request: { sessionId } })).cursor;
  }
  assert.notEqual(scopes.picture.workspaceId, scopes.other.workspaceId); assert.notEqual(scopes.picture.sessionId, scopes.other.sessionId);
  async function prompt(id) {
    const content = [{ type: 'text', text: prompts[id] }]; if (id === 'picture') content.push({ type: 'image', mediaType: image.mediaType, data: png.toString('base64') });
    assert.ok((await rpc('session/prompt', { request: { sessionId: scopes[id].sessionId, requestId: requestIds[id], mode: 'queue', content } })).accepted);
  }
  async function settle(id) {
    const { sessionId } = scopes[id]; const idle = await bounded(rpc('session/wait', { request: { sessionId, timeoutMs: 6000 } }), id + ' idle');
    assert.equal(idle.reason, 'idle'); const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 96 } });
    assert.equal(page.hasMore, false); const events = page.records.filter(r => r.type === 'event' && r.event.seq > cursors[id]).map(r => r.event);
    const end = only(events.filter(e => e.type === 'turn/end')); assert.equal(end.data.reason.kind, 'completed');
    const user = only(events.filter(e => e.type === 'user/message' && e.data.source?.rpcId === requestIds[id])); assert.equal(text(user.data.content), prompts[id]);
    assert.ok(user.seq < end.seq && !events.some(e => e.type === 'assistant/attempt')); await save(id + '.events.json', events); return { events, user, end };
  }
  phase = 'matching-and-mismatched-dispatch'; await prompt('picture'); await bounded(gates.image.in.promise, 'first model request');
  cost.saveAccount({ ...account, baseUrl: wrongUrl }); await save('different-path.store.json', await readFile(statePath));
  await prompt('other'); await bounded(gates['different-path'].in.promise, 'other model request');
  cost.saveAccount({ ...account, baseUrl }); await save('restored.store.json', await readFile(statePath));
  gates['different-path'].out.resolve(); const negative = await settle('other');
  const denied = only(negative.events.filter(e => e.type === 'assistant/message')); assert.equal(text(denied.data.message.content), otherReply);
  assert.deepEqual(denied.data.usage, { inputTokens: 82, cacheReadTokens: 9, outputTokens: 7, totalTokens: 98 });
  assert.equal(denied.data.message.source.provider, provider); assert.equal(denied.data.message.source.model, model);
  assert.deepEqual(cost.listRequests(scopes.other), []); assert.deepEqual(cost.listRequests(scopes.picture), []);
  phase = 'image-tool-and-usage'; gates.image.out.resolve(); const positive = await settle('picture');
  assert.deepEqual(finished, ['different-path', 'image', 'tool-result']);
  const { events, user, end } = positive, of = type => events.filter(e => e.type === type);
  assert.deepEqual(user.data.content.map(c => c.type), ['text', 'image']); const refImage = user.data.content[1].attachment;
  assert.equal(refImage.attachmentId, 'sha256:' + image.sha256); assert.ok(png.equals((await ctx.attachments.readImage(refImage)).data));
  const assistants = of('assistant/message'); assert.equal(assistants.length, 2); const [first, second] = assistants;
  const call = only(of('tool/call')), result = only(of('tool/result')), toolBlock = only(first.data.message.content.filter(b => b.type === 'tool-call'));
  assert.equal(call.data.callId, toolBlock.id); assert.equal(call.data.name, 'read'); assert.deepEqual(JSON.parse(call.data.arguments), args);
  assert.equal(result.data.message.toolCallId, toolBlock.id); assert.equal(result.data.message.source.callId, toolBlock.id);
  assert.deepEqual(result.sourceEventSeqs, [call.seq]); assert.equal(result.data.message.isError ?? false, false);
  assert.equal(text(result.data.message.content), toolOutput); assert.equal(text(second.data.message.content), reply);
  assert.ok(user.seq < first.seq && first.seq < call.seq && call.seq < result.seq && result.seq < second.seq && second.seq < end.seq);
  assert.equal(first.data.turn, second.data.turn); assert.ok(first.data.step < second.data.step);
  assert.equal(await readFile(join(root.workspace, args.file_path), 'utf8'), note);
  const rows = cost.listRequests(scopes.picture); assert.equal(rows.length, 2);
  const known = { inputTokens: 24, outputTokens: 13, cacheReadTokens: 7, totalTokens: 44 }, requiredZero = { inputTokens: 0, outputTokens: 0, totalTokens: 0 };
  for (const [i, event] of assistants.entries()) {
    const row = rows[i], expected = i ? requiredZero : known;
    assert.equal(event.data.message.source.provider, provider); assert.equal(event.data.message.source.model, model); assert.deepEqual(event.data.usage, expected);
    const chunks = expandAssistantStream(event.data.stream).map(s => s.chunk);
    assert.equal(only(chunks.filter(c => c.type === 'finish')).reason.kind, i ? 'stop' : 'tool-calls');
    assert.deepEqual(only(chunks.filter(c => c.type === 'usage')).usage, expected);
    assert.equal(row.id, 'native:' + event.seq); assert.equal(row.accountId, accountId); assert.equal(row.model, model); assert.deepEqual(row.scope, scopes.picture);
    assert.equal(row.native.provider, provider); assert.equal(row.native.seq, event.seq); assert.equal(row.native.turn, event.data.turn); assert.equal(row.native.step, event.data.step);
    assert.equal(row.usageSource, 'native-normalized'); assert.deepEqual(row.usage, i ? {} : known); assert.equal(row.reported, null); assert.equal(row.estimate.amount, null);
  }
  assert.deepEqual(rows[1].native.unverifiedZeroDimensions, Object.keys(requiredZero));
  const summary = cost.summary(scopes.picture); assert.deepEqual(summary.tokens.totalTokens, { knownSubtotal: 44, knownRequests: 1, unknownRequests: 1 });
  assert.equal(summary.requests, 2); assert.equal(summary.unknownChargeRequests, 2); assert.deepEqual(summary.charged, {}); assert.deepEqual(cost.listRequests(scopes.other), []);
  const disk = await readFile(statePath); assert.deepEqual(JSON.parse(disk).requests, rows); await save('final.store.json', disk);
  assert.equal(host.network.blocked, 0); assert.deepEqual(Object.keys(loaded).sort(), [...watch.values()].sort());
  await save('loaded-modules.json', { node: process.version, execPath: process.execPath, modules: loaded });
  await save('observations.json', { provider, model, accountId, baseUrl, initialSavedBaseUrl: account.baseUrl, mismatchedSavedBaseUrl: wrongUrl, requestIds, scopes, image, wire, responseOrder: finished,
    mismatched: { receive: 'different-path', nativeSeq: denied.seq, nativeUsage: denied.data.usage, accountRows: 0 },
    tool: { name: 'read', callId: toolBlock.id, args, callSeq: call.seq, resultSeq: result.seq, resultSha256: sha(toolOutput) },
    matching: { userSeq: user.seq, finishSeq: end.seq, assistantSeqs: assistants.map(e => e.seq), rows, summary }, blockedOperations: host.network.blocked, files: { ...files } });
  console.log('GXDE_F060_VERIFIED ' + files['observations.json']);
} catch (error) { console.error('GXDE_F060_FAILED ' + phase, error); process.exitCode = 1; }
finally { for (const gate of Object.values(gates)) gate.out.resolve(); try { await host?.close(); } finally { hook.deregister(); if (server.listening) await new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }); } }
