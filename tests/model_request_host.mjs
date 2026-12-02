// F140: native writable DSH settings and installed W3 policy; HTTP is only the owned model receiver.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {appendFile, readFile, readlink, stat, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {contextHome, startContextHost} from '../../gxde-aios-plugins/test/context-host.mjs';

const installed = createRequire(new URL('../../gxde-aios-plugins/test/context-host.mjs', import.meta.url));
const target = 'request-settings-target', peer = 'request-settings-peer';
const model = 'paper-sampler', otherModel = 'other-row', ns = 'llm-pi-ai';
const marker = 'request-ui-' + randomUUID(), reply = 'Ack ' + marker;
const fields = ['maxTokens', 'temperature', 'topP', 'top_p'];
const routes = {
  [target]: {accountId:'request-account-a', ref:'GXDE_REQUEST_SETTINGS_A', title:'Request settings target',
    models:[{id:otherModel, maxTokens:29}, {id:model, maxTokens:41}]},
  [peer]: {accountId:'request-account-b', ref:'GXDE_REQUEST_SETTINGS_B', title:'Request settings peer',
    models:[{id:model, maxTokens:41}, {id:otherModel, maxTokens:29}]},
};
for (const route of Object.values(routes)) Object.assign(route, {secret:randomUUID(), collections:0, requests:0});
const receipts = [], inflight = new Set(), privateValues = Object.values(routes).map(r => r.secret);
let host, receiver, artifacts, phase = 'isolation', unknownRequests = 0, receiverFailure, observationIndex = 0;
const hash = value => createHash('sha256').update(value).digest('hex');
const pick = (value, keys) => Object.fromEntries(keys.filter(k => Object.hasOwn(value, k)).map(k => [k, value[k]]));
const text = content => typeof content === 'string' ? content : (content ?? []).filter(p => p.type === 'text').map(p => p.text).join('');
const diagnostic = error => ({phase, code:String(error.code ?? error.name).replace(/[^\w-]/g, '').slice(0,60),
  line:String(error.stack).match(/model_request_host\.mjs:(\d+)/)?.[1] ?? null});
const save = (name, data) => writeFile(join(artifacts, name), typeof data === 'string' ? data : JSON.stringify(data, null, 2) + '\n', {mode:0o600});
const receiverState = () => ({routes:Object.fromEntries(Object.entries(routes).map(([id,r]) => [id,
  {accountId:r.accountId, modelRequests:r.requests, collectionRequests:r.collections}])),
  unknownRequests, failure:receiverFailure ?? null, receipts});

async function receive(req, res) {
  const route = Object.entries(routes).find(([id]) => req.url?.startsWith('/' + id + '/v1/'));
  if (!route) { unknownRequests++; throw new Error('Unexpected receiver route'); }
  const [provider, owner] = route, path = req.url.slice(('/' + provider + '/v1/').length);
  const collection = req.method === 'GET' && path === 'models';
  const completion = req.method === 'POST' && path === 'chat/completions';
  if (collection) owner.collections++;
  else if (completion) owner.requests++;
  else unknownRequests++;
  assert.ok(collection || completion, 'Unexpected receiver operation');
  assert.equal(req.socket.remoteAddress, '127.0.0.1');
  const authenticated = req.headers.authorization === 'Bearer ' + owner.secret;
  assert.ok(authenticated && req.headers.cookie === undefined, 'Account credential mismatch or leaked Host cookie');
  if (collection) {
    res.writeHead(200, {'content-type':'application/json'}).end(JSON.stringify({data:owner.models.map(row =>
      ({id:row.id, max_output_tokens:row.maxTokens, context_window:48000}))}));
    return;
  }
  let size = 0; const chunks = [];
  for await (const chunk of req) { size += chunk.length; assert.ok(size <= 1024 * 1024); chunks.push(chunk); }
  const raw = Buffer.concat(chunks, size), body = JSON.parse(raw);
  // Retain real request bytes, never headers, login URLs, credentials, or a whole profile.
  assert.ok(privateValues.every(secret => !raw.includes(secret)), 'Refusing to retain private data');
  const index = receipts.length + 1, input = `receiver-${index}-input.json`, output = `receiver-${index}-output.sse`;
  const users = body.messages.filter(message => message.role === 'user').map(message => text(message.content));
  const receipt = {index, provider, accountId:owner.accountId, method:req.method, path:'/' + provider + '/v1/chat/completions',
    authenticated, cookieAbsent:true, model:body.model, stream:body.stream,
    wireParams:pick(body, ['max_completion_tokens','max_tokens','temperature','top_p','topP']),
    bodyKeys:Object.keys(body).sort(), markerMatches:users.filter(value => value === marker).length,
    marker:users.includes(marker) ? marker : null, input, inputSha256:hash(raw), inputBytes:size, output, sent:false};
  receipts.push(receipt);
  await save(input, raw.toString('utf8'));
  assert.equal(provider, target, 'The peer account received a model request');
  assert.equal(owner.requests, 1, 'Unexpected duplicate model request');
  assert.equal(body.model, model); assert.equal(body.stream, true); assert.equal(receipt.markerMatches, 1);
  assert.deepEqual(receipt.wireParams, {max_completion_tokens:73});
  const event = (delta, finish_reason, usage) => 'data: ' + JSON.stringify({id:'request-settings-receipt',
    object:'chat.completion.chunk', model, created:1700000000, choices:[{index:0,delta,finish_reason}],
    ...(usage ? {usage} : {})}) + '\n\n';
  const response = event({role:'assistant',content:reply}, null) + event({}, 'stop',
    {prompt_tokens:11,completion_tokens:5,total_tokens:16}) + 'data: [DONE]\n\n';
  res.writeHead(200, {'content-type':'text/event-stream'});
  const finished = once(res, 'finish'); res.end(response); await finished;
  await save(output, response);
  Object.assign(receipt, {sent:true, outputSha256:hash(response), reply});
}

async function main() {
  assert.equal(process.argv[2], process.cwd());
  assert.notEqual(await readlink('/proc/self/ns/net'), process.env.GXDE_REQUEST_OUTER_NET);
  assert.notEqual(await readlink('/proc/self/ns/pid'), process.env.GXDE_REQUEST_OUTER_PID);
  artifacts = resolve(process.argv[3]);
  assert.equal((await stat(artifacts)).mode & 0o077, 0, 'Evidence directory must be private');
  const isolation = await contextHome();
  const dsh = JSON.parse(await readFile(installed.resolve('@deepseek-ai/dsh/package.json'), 'utf8'));
  assert.equal(dsh.version, '0.2.2-rc.1');
  const {prepareProfile} = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh/profile-boot')));
  const {credentialRef} = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh-credentials')));
  const accountEntry = pathToFileURL(installed.resolve('gxde-plugin-account-cost'));
  const runtime = {node:process.version, dsh:dsh.version, w3EntrySha256:hash(await readFile(accountEntry)),
    samplingGuardSha256:hash(await readFile(new URL('./sampling-policy.js', accountEntry)))};
  receiver = createServer((req,res) => {
    const operation = receive(req,res).catch(error => {
      receiverFailure ??= diagnostic(error);
      if (!res.headersSent) res.writeHead(400, {'content-type':'application/json'});
      res.end();
    }).finally(() => inflight.delete(operation));
    inflight.add(operation);
  });
  receiver.requestTimeout = 5000; receiver.headersTimeout = 5000;
  receiver.listen(0, '127.0.0.1'); await once(receiver, 'listening');
  const origin = 'http://127.0.0.1:' + receiver.address().port;
  const providers = Object.fromEntries(Object.entries(routes).map(([provider,r]) => [provider,
    {displayName:'Owned ' + r.accountId, api:'openai-completions', baseURL:`${origin}/${provider}/v1`, apiKeyEnv:r.ref,
      timeoutMs:5000, retryPolicy:{mode:'normal',maxRetries:0},
      models:r.models.map(row => ({...row, name:row.id, input:['text'], contextWindow:48000}))}]));
  const profile = prepareProfile('web');
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, {id:ns,config:{providers}},
    {insert:[{id:'gxde-plugin-account-cost',name:accountEntry.href,
      config:{hostId:'owned-request-settings-host',statePath:join(isolation.home,'owned-accounts.json')}}]}]), {mode:0o600});
  phase = 'boot';
  host = await startContextHost({...isolation, allowedOrigins:[origin], patches:[
    {id:'agent-default-model',config:{provider:target,model}},
    {id:'preset-standard',config:{id:'standard',name:'Private request settings proof',plugins:[
      {id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Reply briefly.',complete:true,includeRuntimeContext:false}}]}},
  ]});
  const {ctx,rpc,rpcFrame} = host, accounts = ctx.gxdeAccountCost;
  assert.ok(accounts && ctx.settings.writable);
  assert.equal(ctx.settings.documentPath, profile.patchPath);
  const owners = await rpc('llm/listConfigurableProviders');
  for (const provider of Object.keys(routes)) {
    const owner = owners.find(row => row.provider === provider);
    assert.ok(owner?.declared); assert.equal(owner.settingsNs, ns);
    assert.deepEqual(owner.settingsPath, ['providers',provider]);
  }
  const descriptor = async () => (await rpc('settings/describe')).namespaces.find(row => row.ns === ns);
  async function snapshot() {
    const section = await descriptor();
    const [bytes, info] = await Promise.all([readFile(profile.patchPath), stat(profile.patchPath, {bigint:true})]);
    const protectedValue = structuredClone(section.value);
    delete protectedValue.providers[target].models.find(row => row.id === model).maxTokens;
    return {namespace:ns, revision:section.revision, writable:ctx.settings.writable,
      outsideTargetCapSha256:hash(JSON.stringify(protectedValue)),
      providers:Object.fromEntries(Object.keys(routes).map(provider => {
        const value = section.value.providers[provider];
        return [provider, {sha256:hash(JSON.stringify(value)), routeFields:pick(value, fields),
          rows:value.models.map(row => pick(row, ['id',...fields]))}];
      })),
      file:{sha256:hash(bytes), identity:[info.dev,info.ino,info.size,info.mtimeNs,info.ctimeNs].map(String)}};
  }
  // One activation proof, not a replay of W3's host-side refusal matrix. UI attempts below are independent.
  phase = 'installed-sampling-guard';
  const before = await snapshot(), guard = await rpcFrame('settings/mutate', {ns, expectedRevision:before.revision,
    ops:[{op:'set',path:['providers',target,'models','1','temperature'],value:0.31}]});
  assert.equal(guard.result.ok, false); assert.equal(guard.result.error.code, 'settings/rejected');
  assert.ok(guard.result.error.message.includes('temperature') && guard.result.error.message.includes('saved sampling setting'));
  const after = await snapshot(); assert.deepEqual(after, before);
  await save('installed-guard.json', {runtime, rpcId:guard.rpcId, code:guard.result.error.code,
    samplingPolicyReason:true, field:'temperature', before, after, receiver:receiverState()});

  phase = 'sessions';
  const {ref:{workspaceId}} = await ctx.gxdeWorkspace.openDirectory(isolation.workspace);
  const sessions = {};
  for (const [provider,r] of Object.entries(routes)) {
    await ctx.credentials.set(credentialRef(r.ref), r.secret);
    accounts.saveAccount({id:r.accountId, name:'Owned request account', providerId:'owned-shared-brand',
      nativeProvider:provider, protocol:'openai', baseUrl:providers[provider].baseURL, credentialRef:r.ref,
      billing:'none', models:r.models.map(row => ({id:row.id}))});
    const {sessionId} = await rpc('session/create', {request:{workspaceId,agentPreset:'standard'}});
    await rpc('session/selectModel', {request:{sessionId,provider,model}});
    await rpc('session/rename', {request:{sessionId,title:r.title}});
    const scope = {hostId:accounts.hostId,workspaceId,sessionId};
    accounts.saveRoute(scope, r.accountId, model);
    sessions[provider] = {sessionId,scope,title:r.title};
  }
  async function sessionSnapshot(provider) {
    const {sessionId,scope} = sessions[provider];
    const {records,hasMore} = await rpc('session/events', {request:{address:{kind:'session',sessionId},maxMessages:64}});
    assert.equal(hasMore, false);
    const events = records.filter(row => row.type === 'event').map(row => row.event);
    const users = events.filter(event => event.type === 'user/message' && event.data.source?.kind === 'user');
    const last = type => events.findLast(event => event.type === type);
    const header = last('request/header'), answer = last('assistant/message'), end = last('turn/end');
    const userRows = users.map(event => ({seq:event.seq,requestId:event.data.source.rpcId,
      marker:text(event.data.content) === marker ? marker : null, textSha256:hash(text(event.data.content))}));
    return {sessionId, eventCount:events.length, eventsSha256:hash(JSON.stringify(events)), users:userRows,
      header:header ? {seq:header.seq,config:pick(header.data.header.config,['provider','model',...fields]),
        configKeys:Object.keys(header.data.header.config).sort()} : null,
      answer:answer ? {seq:answer.seq,provider:answer.data.message.source.provider,model:answer.data.message.source.model,
        text:text(answer.data.message.content) === reply ? reply : null, textSha256:hash(text(answer.data.message.content))} : null,
      end:end ? {seq:end.seq,kind:end.data.reason.kind,code:end.data.reason.error?.code ?? null} : null,
      ledger:accounts.listRequests(scope).map(row => ({id:row.id,accountId:row.accountId,model:row.model,
        sessionId:row.scope.sessionId,usageSource:row.usageSource,native:row.native}))};
  }
  async function observe() {
    await Promise.all(inflight);
    return {index:++observationIndex, settings:await snapshot(),
      sessions:{[target]:await sessionSnapshot(target),[peer]:await sessionSnapshot(peer)},
      receiver:receiverState(), blockedNetworkOperations:host.network.blocked};
  }
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  for (const value of new URL(launchUrl).searchParams.values()) if (value.length > 7) privateValues.push(value);
  const fixture = {runtime, target, peer, model, otherModel, marker, reply,
    sessions:Object.fromEntries(Object.entries(sessions).map(([provider,s]) => [provider,{sessionId:s.sessionId,title:s.title}])),
    initialCaps:Object.fromEntries(Object.entries(routes).map(([provider,r]) => [provider,r.models])),
    accounts:Object.fromEntries(Object.entries(routes).map(([provider,r]) => [provider,r.accountId])),
    scope:'Real native DSH and installed W3; two account-specific credentials; owned loopback model receiver'};
  await save('host-input.json', fixture);
  await writeFile(join(isolation.home,'ready.json'), JSON.stringify({...fixture,launchUrl}), {flag:'wx',mode:0o600});
  phase = 'ready'; process.stdout.write('READY\n');
  for await (const command of createInterface({input:process.stdin})) {
    if (command === 'quit') break;
    assert.equal(command, 'observe');
    const observation = await observe();
    await appendFile(join(artifacts,'native-observations.jsonl'), JSON.stringify(observation) + '\n', {mode:0o600});
    process.stdout.write(JSON.stringify(observation) + '\n');
  }
}

try { await main(); }
catch (error) {
  const failure = diagnostic(error);
  if (artifacts) await save('host-failure.json', {...failure,receiver:receiverState()});
  console.error('MODEL_REQUEST_FIXTURE_FAILED', failure.phase, failure.code, failure.line ?? 'startup');
  process.exitCode = 1;
} finally {
  try {
    if (artifacts) await save('receiver-summary.json', receiverState());
    await host?.close();
  } finally {
    if (receiver?.listening) await new Promise(done => { receiver.close(done); receiver.closeAllConnections(); });
  }
}
