// F123: stock DSH web, an owned no-tools provider, and passive native-wire evidence.
// This helper never calls prompt/fork/delete, edits journals, or writes desktop receipts.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {appendFileSync} from 'node:fs';
import {mkdir, readFile, readlink, stat, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';

const env = process.env, root = resolve(env.F123_STATE), evidence = resolve(env.F123_RUN);
const generation = Number(process.argv[2]);
const installed = createRequire(join(env.M9_LANE, 'deps', 'package.json'));
const load = name => import(pathToFileURL(installed.resolve(name)).href);
const hash = value => createHash('sha256').update(value).digest('hex');
const text = parts => typeof parts === 'string' ? parts : (parts ?? []).filter(p => p.type === 'text').map(p => p.text).join('');
const record = (kind, fields = {}) => appendFileSync(join(evidence, 'native.jsonl'),
  JSON.stringify({kind, generation, pid:process.pid, ...fields}) + '\n', {mode:0o600});
const send = value => process.stdout.write('F123 ' + JSON.stringify(value) + '\n');
const wire = [], events = [], prepared = [], received = [];
const destructive = method => /(?:delete|remove|truncate|rewrite|mutate|editMessage)/i.test(method);
let host, receiver, fixture, cookie, origin, providerFailure = null, observerFailure = null, setup = true;
let phase = 'preconditions';
const pending = new Set();

// Same bounded tee convention as the existing native fork observer: observe the
// bridge's reads, not a competing data listener; preserve bytes and backpressure.
class Frame {
  chunks = []; size = 0;
  add(chunk, encoding) {
    if (chunk == null) return;
    assert.ok(typeof chunk === 'string' || chunk instanceof Uint8Array);
    const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8')
      : Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
    this.size += bytes.length;
    assert.ok(this.size <= 1024 * 1024, 'Unexpectedly large observed native frame');
    this.chunks.push(bytes);
  }
  json() { return JSON.parse(Buffer.concat(this.chunks, this.size).toString('utf8')); }
}

function observeNative(ctx) {
  ctx.on('connection/request', async (req, res, next) => {
    const path = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
    if (!path.startsWith('/api/')) return next();
    const method = path.slice(5), reader = req.headers['x-f123-observer'] === 'fixture' ? 'fixture' : 'desktop';
    const row = {index:wire.length, method, httpMethod:req.method, reader, phase, complete:false,
      destructive:destructive(method)};
    wire.push(row); record('rpc-enter', row);
    const capture = req.method === 'POST' && ['session/fork','session/prompt','session/events'].includes(method);
    if (!capture) {
      res.once('finish', () => { Object.assign(row, {complete:true,status:res.statusCode}); record('rpc-exit', row); });
      return next();
    }
    const input = new Frame(), output = new Frame();
    const read = req.read, write = res.write, end = res.end;
    let ended = false;
    // Observer failures invalidate the proof, but must never change host behavior.
    const captureBytes = (frame, args) => { try { frame.add(...args); } catch (e) { observerFailure ??= e.message; } };
    req.read = new Proxy(read, {apply(fn,self,args) { const chunk = Reflect.apply(fn,self,args); captureBytes(input,[chunk]); return chunk; }});
    res.write = new Proxy(write, {apply(fn,self,args) { captureBytes(output,args); return Reflect.apply(fn,self,args); }});
    res.end = new Proxy(end, {apply(fn,self,args) {
      captureBytes(output,args); const value = Reflect.apply(fn,self,args); ended = true; return value;
    }});
    try { return await next(); }
    finally {
      req.read = read; res.write = write; res.end = end;
      try {
        assert.ok(req.complete && ended && res.statusCode === 200, 'Incomplete native business response');
        const request = input.json(), response = output.json();
        assert.equal(request.type, 'client-request'); assert.equal(request.method, method);
        assert.equal(response.type, 'server-response'); assert.equal(response.rpcId, request.rpcId);
        const native = request.payload.args.request;
        Object.assign(row, {complete:true,status:res.statusCode,rpcId:request.rpcId,request:native,
          ok:response.result.ok, value:method === 'session/events' ? undefined : response.result.value,
          errorCode:response.result.error?.code});
        // Passive read evidence identifies the committed event actually returned,
        // not merely the requested sequence or an accepted prompt.
        if (method === 'session/events' && response.result.ok) {
          row.returnedUsers = response.result.value.records.filter(r => r.type === 'event' && r.event.type === 'user/message')
            .map(r => ({seq:r.event.seq, messageId:r.event.data.id, source:r.event.data.source,
              text:text(r.event.data.content)}));
          row.cursor = response.result.value.cursor;
        }
        record('rpc-exit', row);
      } catch (error) { observerFailure ??= error.message; record('observer-failure', {method,reason:error.message}); }
    }
  });
  ctx.on('session/event', (session,event) => {
    const row = {sessionId:session.id, type:event.type, seq:event.seq};
    if (event.type === 'user/message') Object.assign(row, {messageId:event.data.id,
      source:event.data.source, text:text(event.data.content)});
    if (event.type === 'turn/end') row.reason = event.data.reason;
    events.push(row); record('committed-event', row);
  }, {global:true});
  ctx.on('llm/stream', (request,next) => {
    const row = {sessionId:request.sessionId, provider:request.provider, model:request.model};
    prepared.push(row); record('model-prepared', row); return next();
  }, {global:true});
}

async function receive(req,res) {
  assert.equal(req.socket.remoteAddress, '127.0.0.1');
  assert.equal(req.headers.authorization, 'Bearer ' + fixture.secret);
  assert.equal(req.headers.cookie, undefined, 'Host authority leaked to model provider');
  if (req.method === 'GET' && req.url === '/v1/models') {
    record('model-collection');
    res.writeHead(200, {'content-type':'application/json'}).end(JSON.stringify({data:[{id:fixture.model}]})); return;
  }
  assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions');
  let size = 0; const chunks = [];
  for await (const chunk of req) { size += chunk.length; assert.ok(size <= 1024 * 1024); chunks.push(chunk); }
  const raw = Buffer.concat(chunks, size), body = JSON.parse(raw);
  assert.ok(!raw.includes(fixture.secret));
  const index = received.length + 1;
  await writeFile(join(evidence, `provider-${generation}-${index}.json`), raw, {flag:'wx',mode:0o600});
  assert.equal(body.model, fixture.model); assert.equal(body.stream, true);
  assert.ok(!body.tools?.length && !body.functions?.length, 'The fixture is strictly no-tools');
  assert.equal(generation, 1, 'Cold restoration must never contact the model');
  const route = prepared[index - 1];
  assert.ok(route && prepared.length === index && route.model === body.model, 'Unattributed model request');
  const native = events.filter(e => e.sessionId === route.sessionId && e.type === 'user/message' && e.source?.kind === 'user');
  assert.equal(native.length, 1, 'Expected one committed user submission on this exact branch');
  const [message] = native;
  const prompt = message.text;
  assert.equal(prompt, [fixture.original,fixture.edited][index - 1], 'Duplicate, stale or reordered native submission');
  const other = prompt === fixture.original ? fixture.edited : fixture.original;
  const positions = [];
  for (const [i,row] of body.messages.entries()) {
    if (row.role !== 'user') continue;
    const parts = typeof row.content === 'string' ? [row.content] : row.content.filter(p => p.type === 'text').map(p => p.text);
    for (const [j,part] of parts.entries()) {
      assert.ok(!part.includes(other), 'Provider received text from the wrong version');
      if (part === prompt) positions.push([i,j]);
    }
  }
  assert.equal(positions.length, 1, 'Exact submitted text must occur once in the actual model request');
  const reply = 'F123 acknowledged: ' + prompt.split('\n').at(-1);
  const id = 'f123-' + randomUUID(), created = Math.floor(Date.now() / 1000);
  const chunk = (delta,finish_reason,usage) => 'data: ' + JSON.stringify({id,created,object:'chat.completion.chunk',
    model:fixture.model,choices:[{index:0,delta,finish_reason}],...(usage ? {usage} : {})}) + '\n\n';
  const output = chunk({role:'assistant',content:reply},null) + chunk({},'stop',
    {prompt_tokens:12,completion_tokens:9,total_tokens:21}) + 'data: [DONE]\n\n';
  const row = {index,sessionId:route.sessionId,messageId:message.messageId,seq:message.seq,requestId:message.source.rpcId,
    prompt,wirePosition:positions[0],reply,model:body.model,tools:0,inputSha256:hash(raw),outputSha256:hash(output),sent:false};
  received.push(row);
  await writeFile(join(evidence, `provider-${generation}-${index}.sse`), output, {mode:0o600});
  res.writeHead(200, {'content-type':'text/event-stream'});
  const finished = once(res,'finish'); res.end(output); await finished;
  row.sent = true; record('model-received', row);
}

async function rpc(method, args) {
  const allowed = setup ? ['workspace/create','session/create','session/rename','session/selectModel','session/events'] : ['session/events'];
  assert.ok(allowed.includes(method), 'Observer attempted a non-authorized mutation');
  const rpcId = randomUUID();
  const response = await fetch(new URL('/api/' + method, origin), {method:'POST', redirect:'error',
    signal:AbortSignal.timeout(8000), headers:{cookie,'content-type':'application/json','x-f123-observer':'fixture'},
    body:JSON.stringify({type:'client-request',method,rpcId,payload:{args}})});
  assert.equal(response.status,200); const frame = await response.json();
  assert.equal(frame.type,'server-response'); assert.equal(frame.rpcId,rpcId);
  assert.equal(frame.result.ok,true, 'Native fixture read/setup failed'); return frame.result.value;
}

async function history(sessionId) {
  const page = await rpc('session/events', {request:{address:{kind:'session',sessionId},maxMessages:64}});
  assert.equal(page.hasMore,false, 'Fixture history must fit one bounded page');
  const rows = page.records.filter(r => r.type === 'event').map(r => r.event);
  const users = rows.filter(e => e.type === 'user/message' && e.data.source?.kind === 'user')
    .map(e => ({sessionId,seq:e.seq,messageId:e.data.id,requestId:e.data.source.rpcId,text:text(e.data.content)}));
  const answers = rows.filter(e => e.type === 'assistant/message')
    .map(e => ({seq:e.seq,text:text(e.data.message.content),source:e.data.message.source}));
  return {sessionId,cursor:page.cursor,users,answers,ends:rows.filter(e => e.type === 'turn/end')
    .map(e => ({seq:e.seq,reason:e.data.reason})),eventsSha256:hash(JSON.stringify(rows)),eventCount:rows.length};
}

async function main() {
  assert.ok([1,2].includes(generation));
  assert.equal(process.cwd(), resolve(env.F123_SOURCE_ROOT,'gxde-aios-desktop/tests/message_versions'));
  assert.equal(resolve(env.HOME), resolve(env.M9_TEST_HOME));
  assert.equal(resolve(env.DSH_HOME), resolve(env.M9_LANE,'profile/dsh'));
  for (const [kind,key] of [['net','F123_OUTER_NET'],['mnt','F123_OUTER_MNT'],['pid','F123_OUTER_PID']])
    assert.notEqual(await readlink('/proc/self/ns/' + kind),env[key]);
  for (const directory of [root,evidence,env.HOME,env.DSH_HOME]) assert.equal((await stat(directory)).mode & 0o077,0);
  const dsh = JSON.parse(await readFile(installed.resolve('@deepseek-ai/dsh/package.json'),'utf8'));
  assert.equal(dsh.version,'0.2.2-rc.1');
  if (generation === 1) {
    const nonce = randomUUID();
    const versionText = label => [
      `F123 ${label} ${nonce}`,
      ...Array.from({length: 48}, (_, i) => `${String(i + 1).padStart(2, '0')} · ${label} · 星河 🚀 · e\u0301 · <原文> & %1`),
      `${label} 末尾 Ω`,
    ].join('\n');
    fixture = {original:versionText('原版'),edited:versionText('编辑版'),
      title:'F123 physical edit ' + nonce,model:'f123-owned-no-tools',provider:'f123-loopback',secret:randomUUID(),port:0,providerPort:0};
    await mkdir(join(root,'workspace'), {mode:0o700});
  } else fixture = JSON.parse(await readFile(join(root,'fixture.json'),'utf8'));
  receiver = createServer((req,res) => {
    const operation = receive(req,res).catch(error => {
      providerFailure ??= error.message; record('provider-failure',{reason:error.message});
      if (!res.headersSent) res.writeHead(500); res.end();
    }).finally(() => pending.delete(operation));
    pending.add(operation);
  });
  receiver.requestTimeout = 5000; receiver.headersTimeout = 5000;
  receiver.listen(fixture.providerPort,'127.0.0.1'); await once(receiver,'listening');
  fixture.providerPort = receiver.address().port;
  env.F123_MODEL_KEY = fixture.secret;
  const [{loadLayeredEnv},{prepareProfile,runProfile}] = await Promise.all([
    load('@deepseek-ai/dsh-app-boot'),load('@deepseek-ai/dsh/profile-boot')]);
  const profile = prepareProfile('web');
  assert.ok(resolve(profile.patchPath).startsWith(resolve(env.DSH_HOME) + '/'));
  if (generation === 1) {
    const disabled = ['session-title-llm','llm-deepseek','llm-deepseek-account','web-search-deepseek','web-deepseek-api',
      'web-fetch-http','session-telemetry-otel','desktop-product-telemetry','product-analytics','workspace-changes',
      'tool-working-directory','directory-picker','open-in-app','ui-sidebar-browser','preset-minimal','preset-ptc','preset-cordis'];
    await writeFile(profile.patchPath,JSON.stringify([...profile.patches,...disabled.map(id => ({id,disabled:true})),
      {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
      {id:'session-controller',config:{nativeOpen:false}},
      {id:'llm-pi-ai',config:{providers:{[fixture.provider]:{displayName:'F123 owned loopback',api:'openai-completions',
        baseURL:`http://127.0.0.1:${fixture.providerPort}/v1`,apiKeyEnv:'F123_MODEL_KEY',timeoutMs:5000,
        retryPolicy:{mode:'normal',maxRetries:0},models:[{id:fixture.model,name:fixture.model,input:['text'],contextWindow:48000,maxTokens:256}]}}}},
      {id:'agent-default-model',config:{provider:fixture.provider,model:fixture.model}},
      {id:'preset-standard',config:{id:'standard',name:'F123 no-tools',plugins:[
        {id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Reply briefly.',complete:true,includeRuntimeContext:false}}]}}
    ]),{mode:0o600});
  }
  phase = generation === 1 ? 'boot' : 'cold-boot';
  host = await runProfile({profile:'web',patchFiles:[],environment:loadLayeredEnv('f123-message-versions',root),
    args:['--no-open','--host','127.0.0.1','--port',String(fixture.port)]});
  observeNative(host.ctx);
  const launchUrl = host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl());
  const url = new URL(launchUrl);
  assert.equal(url.protocol,'http:'); assert.equal(url.hostname,'127.0.0.1'); assert.ok(url.port);
  origin = url.origin;
  if (generation === 2) assert.equal(Number(url.port),fixture.port,'Cold host changed authenticated origin');
  fixture.port = Number(url.port);
  const login = await fetch(url,{redirect:'manual',signal:AbortSignal.timeout(5000)});
  cookie = login.headers.getSetCookie().map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
  assert.ok([302,303].includes(login.status) && cookie); await login.body?.cancel();
  if (generation === 1) {
    phase = 'public-api-seed';
    const {workspace:{workspaceId}} = await rpc('workspace/create',{request:{path:join(root,'workspace')}});
    const {sessionId} = await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
    fixture.sessionId = sessionId;
    await rpc('session/selectModel',{request:{sessionId,provider:fixture.provider,model:fixture.model}});
    await rpc('session/rename',{request:{sessionId,title:fixture.title}});
    await writeFile(join(root,'fixture.json'),JSON.stringify(fixture),{flag:'wx',mode:0o600});
  }
  setup = false; phase = 'ready';
  const {secret,...publicFixture} = fixture;
  record('host-ready',{origin,mount:url.pathname,node:process.version,dsh:dsh.version,port:fixture.port,initialPortWasDynamic:generation === 1});
  send({kind:'ready',...publicFixture,launchUrl,generation,pid:process.pid});
  for await (const line of createInterface({input:process.stdin})) {
    const command = JSON.parse(line);
    if (command.op === 'quit') break;
    assert.equal(command.op,'observe'); phase = command.phase;
    const ids = [...new Set([fixture.sessionId,...(command.sessionIds ?? []),...wire.filter(r => r.method === 'session/fork' && r.ok).map(r => r.value.sessionId)])];
    assert.ok(ids.length <= 2 && ids.every(id => typeof id === 'string' && id));
    const histories = {};
    for (const id of ids) histories[id] = await history(id);
    await Promise.all(pending);
    const snapshot = {kind:'snapshot',phase,generation,histories,wire,events,prepared,received,
      destructiveCalls:wire.filter(r => r.destructive),providerFailure,observerFailure};
    record('checkpoint',snapshot); send(snapshot);
  }
  await Promise.all(pending);
  const count = method => wire.filter(row => row.reader === 'desktop' && row.method === method).length;
  assert.equal(wire.filter(row => row.destructive).length,0, 'Destructive call during desktop shutdown');
  assert.equal(count('session/prompt'),generation === 1 ? 2 : 0, 'Extra prompt during shutdown');
  assert.equal(count('session/fork'),generation === 1 ? 1 : 0, 'Extra fork during shutdown');
  assert.equal(received.length,generation === 1 ? 2 : 0);
  assert.equal(prepared.length,generation === 1 ? 2 : 0);
  assert.equal(providerFailure,null); assert.equal(observerFailure,null);
  record('final-audit',{promptCalls:count('session/prompt'),forkCalls:count('session/fork'),
    destructiveCalls:0,providerReplies:received.length,observerFailure,providerFailure});
}

process.once('exit', code => record('process-exit',{code}));
try { await main(); }
catch (error) {
  process.exitCode = 1;
  record('host-failure',{phase,type:error.name,reason:error.message});
  send({kind:'failure',phase,type:error.name});
} finally {
  try {
    if (host) {
      const code = process.exitCode ?? 0;
      await host.shutdown.shutdown(code);
      record('host-shutdown',{code,normal:code === 0});
    }
  } catch (error) { process.exitCode = 1; record('host-shutdown',{normal:false,type:error.name}); }
  finally {
    if (receiver?.listening) await new Promise(done => {receiver.close(done); receiver.closeAllConnections();});
    record('fixture-released',{remainingResources:process.getActiveResourcesInfo()});
  }
}
