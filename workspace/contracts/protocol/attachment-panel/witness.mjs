import assert from 'node:assert/strict';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, readFile, readdir, readlink, realpath, symlink, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { prepareProfile } from '@deepseek-ai/dsh/profile-boot';
import { checkView } from '@dsh-go/plugin-kit/check';
import { startHost } from '/host/scripts/start-host.mjs';

const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const json = async path => JSON.parse(await readFile(path, 'utf8'));
const save = (path, value) => writeFile(path, JSON.stringify(value, null, 2) + '\n', { mode: 0o600 });
for (const ns of ['net', 'mnt', 'pid']) {
  const parent = process.env[`F122_PARENT_${ns.toUpperCase()}`];
  assert(parent && await readlink(`/proc/self/ns/${ns}`) !== parent, `private ${ns} namespace required`);
}
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
assert.match(await readFile('/proc/self/status', 'utf8'), /^CapEff:\s+0+$/m);
assert.equal(await realpath(process.execPath), '/host/node_modules/node/bin/node');
assert.equal(process.env.DSH_HOME, '/case/dsh');
assert.deepEqual(await readdir(process.env.DSH_HOME), []);

const inputs = await json('/app/vector/input.json');
const png = await readFile(join('/app/vector', inputs.image.file));
const note = await readFile(join('/app/vector', inputs.text.file), 'utf8');
assert.equal(png.length, inputs.image.bytes); assert.equal(hash(png), inputs.image.sha256);
assert.equal(Buffer.byteLength(note), inputs.text.bytes); assert.equal(hash(note), inputs.text.sha256);
const panelPackage = 'gxde-contract-attachment-panel';
const panelId = 'attachment';
const provider = 'contract-loopback', model = 'attachment-contract';
const key = randomBytes(32).toString('hex');
const marker = `guard ${randomUUID()}`;
const submittedNote = `Measure this image and note:\n<note>\n${note}</note>`;
const calls = [], views = [], receipt = { passed: false, node: process.version, calls, views };
let phase = 'inputs', host;
const loopback = createServer(async (req, res) => {
  // This receiver does not implement any GXDE protocol. It only serves the model
  // route and computes its answer from the content it actually received.
  try {
    assert.equal(req.socket.remoteAddress, '127.0.0.1');
    assert(req.method === 'POST' && req.url === '/v1/chat/completions');
    assert(req.headers.authorization === `Bearer ${key}`);
    const chunks = [];
    let bytes = 0;
    for await (const chunk of req) { bytes += chunk.length; assert(bytes <= 1024 * 1024); chunks.push(chunk); }
    const body = JSON.parse(Buffer.concat(chunks));
    assert.equal(body.model, model); assert.equal(body.stream, true);
    // The standard preset may inject context as additional user-role messages.
    const users = body.messages.filter(message => message.role === 'user').map(message =>
      typeof message.content === 'string' ? [{ type: 'text', text: message.content }] : message.content);
    const textOf = parts => parts.filter(part => part.type === 'text').map(part => part.text).join('');
    const submittedText = calls.length === 0 ? submittedNote : marker;
    const submitted = users.filter(parts => textOf(parts).includes(submittedText));
    assert.equal(submitted.length, 1);
    const text = textOf(submitted[0]);
    const images = users.flat().filter(part => part.type === 'image_url');
    let answer;
    if (calls.length === 0) {
      assert.equal(images.length, 1); assert(submitted[0].includes(images[0]));
      const encoded = images[0].image_url.url;
      assert(encoded.startsWith(`data:${inputs.image.mediaType};base64,`));
      const actual = Buffer.from(encoded.split(',')[1], 'base64');
      assert.deepEqual(actual, png);
      const separated = text.split('<note>\n')[1]?.split('</note>')[0];
      assert.equal(separated, note);
      const width = actual.readUInt32BE(16), height = actual.readUInt32BE(20), textBytes = Buffer.byteLength(separated);
      answer = `Image area: ${width * height}; note bytes: ${textBytes}.`;
      calls.push({ input: 'combined', image: hash(actual), text: hash(separated), output: answer });
    } else {
      assert.equal(calls.length, 1); assert.equal(images.length, 0);
      assert(!users.some(parts => textOf(parts).includes(note)));
      assert(!body.messages.some(message => message.role === 'assistant'));
      answer = 'Text-only submission received.';
      calls.push({ input: 'guard', image: null, text: hash(text), output: answer });
    }
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    for (const choice of [{ delta: { role: 'assistant', content: answer }, finish_reason: null }, { delta: {}, finish_reason: 'stop' }]) {
      res.write(`data: ${JSON.stringify({ id: `attachment-${calls.length}`, object: 'chat.completion.chunk', created: 1,
        model, choices: [{ index: 0, ...choice }] })}\n\n`);
    }
    res.end('data: [DONE]\n\n');
  } catch (error) {
    receipt.receiverFailure = error.message;
    res.destroy();
  }
});

try {
  const versions = {};
  for (const [pkg, version] of Object.entries({ '@deepseek-ai/dsh': '0.2.2-rc.1', 'dsh-go-bridge': '0.4.0', '@dsh-go/plugin-kit': '0.1.0' })) {
    const meta = await json(`/host/node_modules/${pkg}/package.json`);
    assert.equal(meta.name, pkg); assert.equal(meta.version, version);
    versions[pkg] = version;
  }
  receipt.host = { versions, manifest: hash(await readFile('/host/gxde-host-runtime.json')), entry: hash(await readFile('/host/scripts/start-host.mjs')) };
  receipt.vector = { image: inputs.image.sha256, text: inputs.text.sha256 };
  phase = 'native-boot';
  loopback.listen(0, '127.0.0.1'); await once(loopback, 'listening');
  process.env.F122_LOCAL_MODEL_KEY = key;
  const profile = prepareProfile('web');
  assert(profile.dir.startsWith(`${process.env.DSH_HOME}/`));
  const manifest = join(profile.dir, 'package.json'), profileConfig = await json(manifest);
  profileConfig.dependencies = { ...profileConfig.dependencies, [panelPackage]: 'file:/app/package' };
  profileConfig.dsh.profile.bundles.push(panelPackage);
  await mkdir(join(profile.dir, 'node_modules'), { recursive: true });
  await symlink('/app/package', join(profile.dir, 'node_modules', panelPackage));
  await save(manifest, profileConfig);
  const patch = '/case/vector.patch.json';
  await save(patch, [
    ...['session-title-llm', 'llm-deepseek', 'llm-deepseek-account',
      'desktop-product-telemetry', 'session-telemetry-otel', 'product-analytics'].map(id => ({ id, disabled: true })),
    { id: 'ds-harness-remote', config: { enabled: false } },
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: 'llm-pi-ai', config: { providers: { [provider]: { api: 'openai-completions', apiKeyEnv: 'F122_LOCAL_MODEL_KEY',
      baseURL: `http://127.0.0.1:${loopback.address().port}/v1`, models: [{ id: model, name: model, input: ['text', 'image'], contextWindow: 8192, maxTokens: 128 }],
      timeoutMs: 5000, retryPolicy: { mode: 'normal', maxRetries: 0 } } } } },
    { id: 'agent-default-model', config: { provider, model } },
  ]);
  host = await startHost({ patchFiles: [patch], args: ['--port', '0'] });
  const { ctx } = host;
  const launch = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  assert.equal(launch.hostname, '127.0.0.1');
  const login = await fetch(launch, { redirect: 'manual', signal: AbortSignal.timeout(5_000) });
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  assert([302, 303].includes(login.status) && cookie);
  await login.body?.cancel();
  function fetchHost(path, options) {
    return fetch(new URL(path, launch.origin), { redirect: 'manual', signal: AbortSignal.timeout(8_000), ...options });
  }
  async function rpc(method, request) {
    const rpcId = randomUUID();
    const response = await fetchHost(`/api/${method}`, { method: 'POST', headers: { cookie, 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args: { request } } }) });
    assert.equal(response.status, 200);
    const frame = await response.json();
    assert.equal(frame.type, 'server-response'); assert.equal(frame.rpcId, rpcId);
    return frame.result;
  }
  async function control(method, request) {
    const result = await rpc(method, request);
    assert.equal(result.ok, true, `${method}: ${result.error?.code}`);
    return result.value;
  }
  const caps = new URLSearchParams({ v: '1', app: '0.10.0', locale: 'en-US', surfaces: 'panels,session.tab', components: 'image,stack,text' });
  const catalog = await fetchHost(`/dsh-go/v1/contributions?${caps}`, { headers: { cookie } });
  assert.equal(catalog.status, 200);
  const registered = (await catalog.json()).plugins.find(entry => entry.pkg === panelPackage);
  assert(registered?.native && registered.state === 'ok');
  const declared = registered.contributes.panels.find(panel => panel.id === panelId);
  assert.equal(declared?.ready, true); assert.deepEqual(declared.placement, ['session.tab']);
  receipt.panel = { package: panelPackage, ...declared };

  async function view(label, scope, authorize = true) {
    const query = new URLSearchParams(caps);
    for (const [name, value] of Object.entries(scope)) query.set(name, value);
    const reply = await fetchHost(`/dsh-go/v1/views/${panelPackage}/${panelId}?${query}`, { headers: authorize ? { cookie } : {} });
    if (!authorize) {
      assert.equal(reply.status, 401); await reply.body?.cancel();
      views.push({ label, status: reply.status }); return;
    }
    assert.equal(reply.status, 200);
    const doc = await reply.json();
    assert.equal(doc.v, 1); assert.equal(doc.pkg, panelPackage); assert.equal(doc.id, panelId);
    const checked = checkView(doc.view, { budget: 'panel', data: doc.data });
    assert(checked.ok && !checked.fatal && !checked.placeholders, JSON.stringify(checked));
    assert.equal(doc.data, null);
    views.push({ label, status: reply.status, type: doc.view.type, ...(doc.view.type === 'text' && { text: doc.view.text }) });
    return doc.view;
  }
  async function events(sessionId) {
    const page = await control('session/events', { address: { kind: 'session', sessionId }, maxMessages: 80 });
    assert.equal(page.hasMore, false);
    return page.records.filter(row => row.type === 'event').map(row => row.event);
  }
  const chat = rows => rows.filter(row => row.type === 'assistant/message'
    || row.type === 'user/message' && row.data.source.kind === 'user');
  async function prompt(sessionId, requestId, content) {
    assert.equal((await control('session/prompt', { sessionId, requestId, content, mode: 'queue' })).accepted, true);
    assert.equal((await control('session/wait', { sessionId, timeoutMs: 6500 })).reason, 'idle');
  }

  phase = 'scope';
  const { workspace } = await control('workspace/create', { path: '/case/work' });
  async function session() {
    const { sessionId } = await control('session/create', { workspaceId: workspace.workspaceId, agentPreset: 'standard' });
    await control('session/selectModel', { sessionId, provider, model });
    return sessionId;
  }
  const target = await session(), guard = await session();
  assert.notEqual(target, guard);
  receipt.sessions = { target, guard };
  assert.equal((await view('before-submit', { sessionId: target })).text, 'No submitted image');
  assert.equal((await view('missing-session', { sessionId: randomUUID() })).text, 'Session unavailable');

  phase = 'invalid-image';
  const bad = await rpc('session/prompt', { sessionId: guard, requestId: randomUUID(), mode: 'queue', content: [
    { type: 'text', text: marker }, { type: 'image', name: inputs.image.file, mediaType: inputs.image.mediaType, data: png.subarray(0, 20).toString('base64') },
  ] });
  assert.equal(bad.ok, false); assert.equal(bad.error.code, 'session/attachment-invalid');
  assert.deepEqual(chat(await events(guard)), []); assert.deepEqual(calls, []);
  receipt.invalidImage = { code: bad.error.code };

  phase = 'submitted-vector';
  const requestId = randomUUID();
  await prompt(target, requestId, [{ type: 'text', text: submittedNote }, {
    type: 'image', name: inputs.image.file, mediaType: inputs.image.mediaType, data: png.toString('base64'),
  }]);
  const targetEvents = await events(target);
  const [user, answer] = chat(targetEvents);
  assert.equal(chat(targetEvents).length, 2);
  assert.equal(user.type, 'user/message'); assert.equal(user.data.source.kind, 'user');
  assert.equal(user.data.source.rpcId, requestId);
  const [writtenNote, writtenImage] = user.data.content;
  assert.deepEqual(writtenNote, { type: 'text', text: submittedNote });
  assert.equal(writtenImage.type, 'image');
  const attachment = writtenImage.attachment;
  assert.equal(attachment.attachmentId, `sha256:${inputs.image.sha256}`);
  for (const key of ['bytes', 'width', 'height', 'mediaType']) assert.equal(attachment[key], inputs.image[key]);
  assert.equal(answer.type, 'assistant/message');
  const expected = `Image area: ${inputs.image.width * inputs.image.height}; note bytes: ${inputs.text.bytes}.`;
  assert.deepEqual(answer.data.message.content, [{ type: 'text', text: expected }]);
  assert(targetEvents.some(row => row.type === 'turn/end' && row.data.turn === answer.data.turn && row.data.reason.kind === 'completed'));
  const panel = await view('target', { sessionId: target });
  assert.equal(panel.type, 'stack');
  const [image, input, output] = panel.children;
  assert.equal(image.type, 'image'); assert.equal(image.alt, inputs.image.file);
  assert.equal(image.src, `data:${inputs.image.mediaType};base64,${png.toString('base64')}`);
  assert.equal(input.type, 'text'); assert.equal(input.text, writtenNote.text);
  assert.equal(output.type, 'text'); assert.equal(output.text, answer.data.message.content[0].text);
  assert.deepEqual(await view('target-by-message', { sessionId: target, messageId: user.data.id }), panel);
  await view('anonymous-existing-image', { sessionId: target, messageId: user.data.id }, false);
  receipt.match = { requestId, user: user.data.id, answer: answer.data.message.id, attachment: attachment.attachmentId,
    userSeq: user.seq, answerSeq: answer.seq, output: output.text };

  phase = 'neighbor';
  await prompt(guard, randomUUID(), [{ type: 'text', text: marker }]);
  const guardChat = chat(await events(guard));
  assert.equal(guardChat.length, 2);
  assert.deepEqual(guardChat[0].data.content, [{ type: 'text', text: marker }]);
  assert.deepEqual(guardChat[1].data.message.content, [{ type: 'text', text: 'Text-only submission received.' }]);
  assert.equal((await view('guard', { sessionId: guard })).text, 'No submitted image');
  assert.equal((await view('guard-with-target-message', { sessionId: guard, messageId: user.data.id })).text, 'Image turn outside this scope');
  assert.deepEqual(chat(await events(target)), [user, answer]);
  assert.equal(calls.length, 2); assert.equal(receipt.receiverFailure, undefined);
  receipt.passed = true;
} finally {
  try {
    if (host) await host.shutdown.shutdown(0);
  } finally {
    await new Promise(resolve => { loopback.close(resolve); loopback.closeAllConnections(); });
    await save('/evidence/attachment-panel.json', { ...receipt, phase });
  }
}
