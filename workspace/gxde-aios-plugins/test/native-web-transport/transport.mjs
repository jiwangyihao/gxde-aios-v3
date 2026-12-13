// Installed stock Web, real kernel link changes. Only the model response and the
// explicitly selected custom WebSocket factory belong to this test.
import assert from 'node:assert/strict';
import { randomUUID, randomBytes, createHash } from 'node:crypto';
import { mkdir, readFile, readlink, readdir, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { once } from 'node:events';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';

const mode = process.argv[2];
const direct = mode === 'loopback';
const address = mode === 'remote' ? '192.0.2.10' : '127.0.0.1';
const report = {mode, address, pid: process.pid, status: 'FAIL', snapshots: [], wire: [],
  prompts: 0, otherOrigins: 0, factoryCalls: 0, actions: [], sockets: 0, ready: [], opened: [], cancelled: []};
const installed = createRequire('/host/package.json');
const sha = s => createHash('sha256').update(s).digest('hex');
const prompt = 'Return a local network receipt ' + randomUUID();
const answer = 'Transport receipt ' + randomUUID();
const secret = randomBytes(24).toString('hex');
const route = {provider: 'deepseek', model: 'deepseek-flash'};
const clock = () => Math.round(performance.now());
let stage = 'boundary', host, context, page, input;
const added = [], live = new Set();
const peer = createServer(async (req, res) => {
  const row = {at: clock(), stage};
  report.wire.push(row);
  try {
    assert.equal(req.socket.remoteAddress, '127.0.0.1');
    assert.equal(req.method, 'POST');
    assert.equal(req.url, '/v1/chat/completions');
    assert.ok(req.headers.authorization === 'Bearer ' + secret);
    const parts = [];
    for await (const part of req) parts.push(part);
    const body = JSON.parse(Buffer.concat(parts));
    assert.equal(body.model, route.model);
    assert.equal(body.stream, true);
    const tasks = body.messages.filter(m => m.role === 'user').flatMap(m => typeof m.content === 'string'
      ? [m.content] : m.content.map(x => x.text));
    assert.equal(tasks.filter(t => t === prompt).length, 1);
    row.promptSha256 = sha(prompt);
    assert.equal(report.wire.length, 1);
    res.writeHead(200, {'content-type': 'text/event-stream'});
    const id = randomUUID();
    for (const [delta, finish_reason] of [[{role:'assistant', content:answer}, null], [{}, 'stop']]) {
      const frame = {id, model:route.model, object:'chat.completion.chunk', created:1, choices:[{index:0, delta, finish_reason}]};
      res.write('data: ' + JSON.stringify(frame) + '\n\n');
    }
    res.end('data: [DONE]\n\n');
    row.status = 200;
  } catch {
    row.status = 400;
    res.writeHead(400).end();
  }
});

function observe(socket) {
  if (new URL(socket.url()).pathname !== '/api/remote.mux') return;
  report.sockets++;
  const streams = new Set();
  socket.on('framesent', ({payload}) => {
    if (typeof payload !== 'string' || !payload.startsWith('{')) return;
    const frame = JSON.parse(payload);
    if (frame.type === 'open' && frame.endpoint === '$events') {
      streams.add(frame.streamId);
      report.opened.push({stage, at:clock(), streamId:frame.streamId});
    } else if (frame.type === 'cancel' && streams.has(frame.streamId)) {
      live.delete(frame.streamId);
      report.cancelled.push({stage, at:clock(), streamId:frame.streamId});
    }
  });
  socket.on('framereceived', ({payload}) => {
    if (typeof payload !== 'string' || !payload.startsWith('{')) return;
    const frame = JSON.parse(payload);
    if (!streams.has(frame.streamId) || frame.type !== 'item') return;
    const event = frame.value;
    if (event.type === 'ready') {
      live.add(frame.streamId);
      report.ready.push({stage, at:clock(), streamId:frame.streamId, generation:sha(event.clientId)});
    }
    if (event.type === 'emit' && event.event === 'api-session/added') {
      added.push({id:event.args[0].sessionId, streamId:frame.streamId});
    }
  });
  socket.on('close', () => { for (const id of streams) live.delete(id); });
}

async function until(predicate) {
  const end = performance.now() + 9000;
  while (!predicate()) {
    assert.ok(performance.now() < end, 'Web observation expired');
    await delay(25);
  }
}

async function snapshot(name) {
  const row = {name, at:clock(), online:await page.evaluate(() => navigator.onLine),
    owner:host.ctx.typertGateway.hasLiveClient(), live:live.size, opened:report.opened.length,
    ready:report.ready.length, sockets:report.sockets, prompts:report.prompts, model:report.wire.length};
  report.snapshots.push(row);
  return row;
}

async function transition(up) {
  const command = up ? 'F095:up' : 'F095:down';
  const ack = once(input, 'line', {signal:AbortSignal.timeout(5000)});
  process.stdout.write(command + '\n');
  assert.equal((await ack)[0], command);
  report.actions.push({command, at:clock()});
  await page.waitForFunction(expected => navigator.onLine === expected, up, {timeout:9000});
}

async function history(id) {
  const {sessions, sessionPersistence} = host.ctx;
  const attached = sessions.get(id);
  if (attached) await sessions.flush(attached);
  const file = await sessionPersistence.open(id, 'read');
  try {
    const {events} = await file.read();
    const users = events.filter(e => e.type === 'user/message' && e.data.source.kind === 'user');
    assert.equal(users.length, 1);
    assert.equal(users[0].data.source.rpcId, report.requestId);
    assert.equal(users[0].data.content[0].text, prompt);
    const replies = events.filter(e => e.type === 'assistant/message');
    assert.equal(replies.length, 1);
    assert.equal(replies[0].data.message.content[0].text, answer);
    assert.deepEqual(events.filter(e => e.type === 'turn/end').map(e => e.data.reason.kind), ['completed']);
    return {events:events.length, sha256:sha(JSON.stringify(events)), userSeq:users[0].seq, replySeq:replies[0].seq};
  } finally { await file.close(); }
}

async function run() {
  assert.ok(['loopback','remote','custom'].includes(mode));
  assert.equal(process.getuid(), 1000);
  const status = await readFile('/proc/self/status', 'utf8');
  assert.match(status, /^NoNewPrivs:\s+1$/m);
  assert.match(status, /^CapEff:\s+0+$/m);
  const proof = JSON.parse(await readFile('/out/boundary.json'));
  assert.equal(proof.mode, mode);
  const net = await readlink('/proc/self/ns/net');
  assert.notEqual(net, proof.outerNet);
  assert.equal(net, process.env.EXPECTED_NET);
  assert.equal(process.cwd(), '/private');
  assert.deepEqual(await readdir('/private'), []);
  for (const dir of ['dsh','agents','workspace','config_home','state_home','cache_home','data_home','runtime_dir']) {
    await mkdir('/private/' + dir, {mode:0o700});
  }
  input = createInterface({input:process.stdin});
  peer.listen(0, '127.0.0.1');
  await once(peer, 'listening');
  stage = 'browser';
  context = await installed('playwright').chromium.launchPersistentContext('/private/browser', {
    executablePath:'/browser/chrome', headless:true, locale:'en-US', serviceWorkers:'block', acceptDownloads:false,
    viewport:{width:1600,height:1100}, args:['--no-proxy-server','--disable-background-networking',
      '--disable-component-update','--disable-sync','--no-first-run'],
  });
  context.setDefaultTimeout(10000);
  report.browser = context.browser().version();
  assert.equal((await context.cookies()).length, 0);
  stage = 'host';
  const disabled = ['session-title-llm','llm-deepseek','llm-deepseek-account','web-fetch-http','web-search-deepseek',
    'web-deepseek-api','session-telemetry-otel','workspace-changes','directory-picker','open-in-app',
    'desktop-product-telemetry','product-analytics','ds-harness-remote','gxde-plugin-remote-companion','dsh-go-bridge'];
  process.env.F095_LOCAL_MODEL = secret;
  const overlay = '/private/model.json';
  await writeFile(overlay, JSON.stringify([...disabled.map(id=>({id,disabled:true})),
    {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
    {id:'session-controller',config:{nativeOpen:false}}, {id:'agent-default-model',config:route},
    {id:'llm-pi-ai',config:{providers:{[route.provider]:{baseURL:'http://127.0.0.1:' + peer.address().port + '/v1',
      apiKeyEnv:'F095_LOCAL_MODEL',retryPolicy:{mode:'normal',maxRetries:0},
      models:[{id:route.model,input:['text'],contextWindow:262144,maxTokens:256}]}}}},
  ]), {mode:0o600,flag:'wx'});
  const {startHost} = await import('/host/scripts/start-host.mjs');
  host = await startHost({args:['--port','0','--host',address], patchFiles:[overlay]});
  const {ctx} = host;
  assert.equal(ctx.profileContext.name, 'web');
  const login = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  assert.equal(login.hostname,address);
  assert.equal(login.protocol,'http:');
  // The supported transport hook is configured before boot, never by replacing
  // browser state or dispatching online/offline events. The carrier is a real socket.
  if (mode === 'custom') ctx.on('webserver/index-inject', table => {
    table.push({kind:'script',placement:'head',text:
      'globalThis.__DSH_TRANSPORT__ = {streamBaseUrl: location.origin, createWebSocket(url) {' +
      'if(new URL(url).host !== location.host) throw Error("foreign socket");' +
      'console.debug("F095-local-factory"); return new WebSocket(url); }};'});
  }, {global:true});
  stage = 'login';
  const auth = await context.request.get(login.href,{maxRedirects:0});
  assert.ok([302,303].includes(auth.status()));
  await auth.dispose();
  async function rpc(method, request) {
    const rpcId = randomUUID();
    const response = await context.request.post(login.origin + '/api/' + method, {maxRedirects:0,
      data:{type:'client-request', method, rpcId, payload:{args:{request}}}});
    assert.equal(response.status(),200);
    const frame = await response.json();
    await response.dispose();
    assert.equal(frame.rpcId,rpcId);
    assert.ok(frame.result.ok);
    return frame.result.value;
  }
  const {workspace} = await rpc('workspace/create',{path:'/private/workspace'});
  await context.route('**/*', route => {
    if (new URL(route.request().url()).origin === login.origin) return route.continue();
    report.otherOrigins++;
    return route.abort();
  });
  page = context.pages()[0] ?? await context.newPage();
  page.on('websocket', observe);
  page.on('console', msg => { if (msg.text() === 'F095-local-factory') report.factoryCalls++; });
  page.on('request', req => {
    if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/session/prompt') report.prompts++;
  });
  for (const [name,button] of [['Preview Notice','Continue'],['Add an API key to get started','Configure later']]) {
    const dialog = page.getByRole('dialog',{name,exact:true});
    await page.addLocatorHandler(dialog,()=>dialog.getByRole('button',{name:button,exact:true}).click(),{times:1});
  }
  stage = 'open';
  await page.goto(login.origin + '/', {waitUntil:'domcontentloaded'});
  await page.getByRole('button',{name:'Choose workspace',exact:true}).click();
  await page.getByRole('menu').getByText('workspace',{exact:true}).click();
  const selected = page.locator('[role="treeitem"][data-row-key^="session:"][aria-selected="true"]');
  await selected.waitFor();
  const sid = report.sessionId = (await selected.getAttribute('data-row-key')).slice('session:'.length);
  assert.ok(ctx.workspaceRegistry.get(workspace.workspaceId).sessionIds.includes(sid));
  await until(() => live.size === 1 && ctx.typertGateway.hasLiveClient());
  stage = 'single-prompt';
  const composer = page.locator('[data-composer-input][contenteditable="true"]');
  await composer.click();
  await composer.pressSequentially(prompt);
  assert.equal(await composer.textContent(), prompt);
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/session/prompt' && r.request().method() === 'POST'),
    page.getByRole('button',{name:'Send message',exact:true}).click(),
  ]);
  const frame = response.request().postDataJSON(), ack = await response.json();
  assert.equal(response.status(), 200);
  assert.equal(frame.rpcId, ack.rpcId);
  assert.ok(ack.result.ok && ack.result.value.accepted);
  assert.equal(frame.payload.args.request.sessionId,sid);
  report.requestId = frame.payload.args.request.requestId;
  assert.ok(report.requestId);
  await page.getByText(answer,{exact:true}).last().waitFor();
  assert.equal((await rpc('session/wait',{sessionId:sid, timeoutMs:8000})).reason,'idle');
  report.before = await history(sid);
  const online = await snapshot('before');
  assert.ok(online.online && online.owner && online.ready === 1 && online.opened === 1);
  assert.equal(report.factoryCalls > 0,mode === 'custom');
  stage = 'disconnect';
  await transition(false);
  if (!direct) await until(() => live.size === 0);
  const offline = await snapshot('offline');
  assert.equal(offline.online, false);
  assert.equal(offline.live, Number(direct));
  // Outlast two full initial backoff windows (500 ms and 1000 ms).
  await delay(1650);
  const paused = await snapshot('offline-held');
  assert.equal(paused.online,false);
  assert.equal(paused.ready,1);
  assert.equal(paused.opened,1);
  assert.equal(paused.sockets,online.sockets);
  assert.equal(paused.live,Number(direct));
  assert.deepEqual(report.cancelled.map(c => c.streamId), direct ? [] : [report.ready[0].streamId]);
  // When the non-loopback address disappears the cancel frame need not reach
  // the Host. Check final server-side release independently after browser exit.
  if (mode !== 'remote') assert.equal(paused.owner,direct);
  stage = 'restore';
  await transition(true);
  const expected = direct ? 1 : 2;
  await until(() => live.size === 1 && report.ready.length >= expected && ctx.typertGateway.hasLiveClient());
  const restored = await snapshot('restored');
  assert.equal(restored.ready,expected);
  assert.equal(restored.opened,expected);
  stage = 'notification';
  const blank = await rpc('session/create',{workspaceId:workspace.workspaceId, agentPreset:'standard'});
  assert.notEqual(blank.sessionId,sid);
  await until(() => added.some(a => a.id === blank.sessionId));
  await delay(1100);
  report.deliveryStreams = [...new Set(added.filter(a => a.id === blank.sessionId).map(a=>a.streamId))];
  assert.deepEqual(report.deliveryStreams,[report.ready.at(-1).streamId]);
  const end = await snapshot('settled');
  assert.ok(end.online && end.owner && end.live === 1 && end.ready === expected && end.opened === expected);
  assert.equal(end.sockets,expected);
  assert.deepEqual(report.ready.map(r => r.stage), direct ? ['open'] : ['open','restore']);
  if (!direct) report.recoveryMs = report.ready[1].at - report.actions[1].at;
  assert.equal(new Set(report.ready.map(r=>r.generation)).size,expected);
  assert.equal(report.factoryCalls,mode === 'custom' ? report.sockets : 0);
  assert.equal(report.prompts,1);
  assert.deepEqual(report.wire.map(r=>r.status),[200]);
  assert.equal(report.otherOrigins,0);
  report.after = await history(sid);
  assert.deepEqual(report.after, report.before);
  await page.getByText(answer,{exact:true}).last().waitFor();
  stage = 'release';
  await context.close();
  report.browserClosed = true;
  await until(() => !ctx.typertGateway.hasLiveClient());
  report.ownerAfterClose = ctx.typertGateway.hasLiveClient();
  assert.equal(report.ownerAfterClose,false);
  assert.equal(report.prompts,1);
  assert.equal(report.wire.length,1);
  report.status = 'PASS';
}

try { await run(); }
catch (e) {
  report.failure = {stage, name:e.name, code:e.code, line:/case\.mjs:(\d+)/.exec(e.stack ?? '')?.[1]};
  if (page && !page.isClosed()) await snapshot('failed').catch(()=>{});
  process.exitCode = 1;
} finally {
  input?.close();
  process.stdin.pause();
  if (context && !report.browserClosed) { await context.close(); report.browserClosed = true; }
  if (host) { await host.shutdown.shutdown(process.exitCode ?? 0); report.disposed = true; }
  peer.closeAllConnections();
  peer.close();
  const json = JSON.stringify(report,null,2);
  assert.ok(!json.includes(secret));
  await writeFile('/out/transport.json',json+'\n',{flag:'wx',mode:0o600});
}
