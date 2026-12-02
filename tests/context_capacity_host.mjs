// F024: stock DSH projections and events, two real pi-ai routes, no external services.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readlink, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {contextHome, startContextHost} from '../../gxde-aios-plugins/test/context-host.mjs';

assert.equal(process.argv[2], process.cwd());
assert.notEqual(await readlink('/proc/self/ns/net'), process.env.GXDE_CAPACITY_OUTER_NET);
assert.notEqual(await readlink('/proc/self/ns/pid'), process.env.GXDE_CAPACITY_OUTER_PID);
const isolation = await contextHome();
const known = 'capacity-known', unknown = 'capacity-unknown', model = 'shared-text';
const budget = 1_000_000;
const routes = {
  [known]: {key: 'known', display: 'Known route', input: 12500, cacheRead: 2500, listed: budget},
  [unknown]: {key: 'unknown', display: 'Unknown route', input: 83, cacheRead: 11},
};
for (const r of Object.values(routes)) Object.assign(r, {secret: randomUUID(), requests: 0, lists: 0});
let receiverFailure, phase = 'startup', host;
const receiver = createServer((req, res) => { void (async () => {
  const [, provider, version, ...suffix] = req.url.split('/');
  const route = routes[provider];
  assert.ok(route && version === 'v1' && req.socket.remoteAddress === '127.0.0.1');
  assert.equal(req.headers.authorization, 'Bearer ' + route.secret);
  assert.equal(req.headers.cookie, undefined);
  if (req.method === 'GET' && suffix.join('/') === 'models') {
    route.lists++;
    res.writeHead(200, {'content-type':'application/json'}).end(JSON.stringify({data:[{
      id:model, max_output_tokens:64, ...(route.listed === undefined ? {} : {context_window:route.listed}),
    }]}));
    return;
  }
  assert.equal(req.method, 'POST'); assert.equal(suffix.join('/'), 'chat/completions');
  const chunks = [];
  for await (const part of req) chunks.push(part);
  const body = JSON.parse(Buffer.concat(chunks));
  assert.equal(body.model, model); assert.equal(body.stream, true);
  route.requests++;
  res.writeHead(200, {'content-type':'text/event-stream'});
  const send = (delta, finish_reason, usage) => res.write('data: ' + JSON.stringify({id:'capacity-test',
    object:'chat.completion.chunk', model, created:1700000000, choices:[{index:0, delta, finish_reason}], usage}) + '\n\n');
  send({role:'assistant', content:'Local capacity receipt.'}, null);
  send({}, 'stop', {prompt_tokens:route.input, completion_tokens:4, total_tokens:route.input+4,
    prompt_tokens_details:{cached_tokens:route.cacheRead}});
  res.end('data: [DONE]\n\n');
})().catch(e => {receiverFailure = e; if (!res.headersSent) res.writeHead(400); res.end();}); });
receiver.listen(0, '127.0.0.1'); await once(receiver, 'listening');
try {
  const origin = 'http://127.0.0.1:' + receiver.address().port;
  const providers = Object.fromEntries(Object.entries(routes).map(([provider,r]) => [provider,{
    displayName:r.display, api:'openai-completions', baseURL:`${origin}/${provider}/v1`, apiKeyEnv:'CAPACITY_' + r.key.toUpperCase(),
    timeoutMs:4000, retryPolicy:{mode:'normal',maxRetries:0}, models:[{id:model, name:model, input:['text'], maxTokens:64,
      ...(r.listed === undefined ? {} : {contextWindow:r.listed})}],
  }]));
  // The declared and undeclared routes deliberately have the SAME resolved runtime budget.
  // An exact-target headroom policy makes *switching* to the second route fail before dispatch.
  // A fresh session can still make its first call on that route and report nonzero usage.
  const compact = {id:'compaction',name:'cordis:group',group:true,isolate:{compaction:true,toolResultPruner:true},config:[
    {id:'compaction-basic',name:'@deepseek-ai/dsh-compaction-basic',config:{auto:true, headroomTokens:64, maxTokens:64,
      retainTokens:0, compactionRetries:0, modelPolicies:[{provider:unknown,model,headroomTokens:budget}]}},
  ]};
  host = await startContextHost({...isolation, allowedOrigins:[origin], patches:[
    {id:'agent-default-model',config:{provider:known,model}},
    {id:'preset-standard',config:{id:'standard',name:'Private capacity proof',plugins:[
      {id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Reply briefly.',complete:true,includeRuntimeContext:false}}, compact]}},
    {id:'llm-pi-ai',config:{providers}},
  ]});
  const {ctx,rpc} = host, owners = await rpc('llm/listConfigurableProviders');
  const settings = await rpc('settings/describe');
  const opened = await ctx.gxdeWorkspace.openDirectory(isolation.workspace);
  const ids = {}, declarations = {};
  for (const [provider,r] of Object.entries(routes)) {
    phase = 'declare-' + r.key;
    await rpc('credentials/set',{ref:providers[provider].apiKeyEnv, value:r.secret});
    const owner = owners.find(o=>o.provider === provider); assert.ok(owner?.declared);
    const section = settings.namespaces.find(n=>n.ns === owner.settingsNs);
    const configured = owner.settingsPath.reduce((value,key)=>value?.[key], section?.value);
    const configuredWindow = configured?.models?.find(m=>m.id === model)?.contextWindow ?? null;
    const listing = await rpc('llm/discoverModels',{settingsNs:owner.settingsNs,request:{provider,api:'openai-completions',baseURL:providers[provider].baseURL}});
    assert.equal(listing.length,1); assert.equal(listing[0].id,model);
    const declaredWindow = listing[0].contextWindow ?? null;
    assert.equal(configuredWindow, r.listed ?? null); assert.equal(declaredWindow, configuredWindow);
    const resolved = await ctx.llm.resolveModelInfo(provider,model); assert.equal(resolved.context?.contextWindow,budget);
    declarations[provider] = {declaredWindow,configuredWindow,adapterWindow:resolved.context.contextWindow};
    phase = 'request-' + r.key;
    const {sessionId} = await rpc('session/create',{request:{workspaceId:opened.ref.workspaceId,agentPreset:'standard'}});
    ids[r.key] = sessionId;
    await rpc('session/selectModel',{request:{sessionId,provider,model}});
    await rpc('session/rename',{request:{sessionId,title:'Capacity ' + r.key}});
    const prompt = await rpc('session/prompt',{request:{sessionId,requestId:randomUUID(),mode:'queue',content:[{type:'text',text:'Private capacity sample.'}]}});
    assert.ok(prompt.accepted);
    const {agent} = await ctx.sessionController.resolveAgent(sessionId); await agent.whenIdle();
    if (receiverFailure) throw receiverFailure;
    assert.equal(r.requests,1,'Initial route did not receive exactly one model request');
  }
  async function observe(sessionId) {
    const {values,asOfSeq} = await rpc('session/projections',{request:{sessionId}});
    const {records,hasMore} = await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:100}});
    assert.equal(hasMore,false); const events = records.map(r=>r.event);
    const last = type=>events.findLast(e=>e.type===type);
    const header=last('request/header'), context=last('request/context'), assistant=last('assistant/message'), end=last('turn/end');
    const {provider,model:actual} = header.data.header.config, receiverRoute=routes[provider];
    assert.ok(receiverRoute); assert.equal(actual,model); assert.equal(values.modelSelection.lastUsed.provider,provider);
    assert.equal(context.data.provider,provider); assert.equal(context.data.model,model);
    assert.equal(assistant.data.message.source.provider,provider); assert.equal(assistant.data.message.source.model,model);
    const usage=assistant.data.usage, pressure=values.contextPressure;
    assert.equal(pressure.pressureTokens,usage.inputTokens+(usage.cacheReadTokens??0)+(usage.cacheWriteTokens??0));
    assert.equal(pressure.pressureTokens,receiverRoute.input); assert.equal(pressure.contextWindow,budget);
    assert.ok(Number.isSafeInteger(pressure.projectedTokens));
    return {sessionId, provider,model:actual,nextProvider:values.modelSelection.next.provider,reportedTokens:pressure.pressureTokens,
      projectedTokens:pressure.projectedTokens,requestWindow:context.data.contextWindow,...declarations[provider],
      uncachedInput:usage.inputTokens,cacheRead:usage.cacheReadTokens??0,output:usage.outputTokens,
      headerSeq:header.seq,contextSeq:context.seq,usageSeq:assistant.seq,asOfSeq,endKind:end.data.reason.kind,
      endCode:end.data.reason.error?.code??null, summaries:events.filter(e=>e.type==='compaction/summary').length};
  }
  const observation = async()=>({known:await observe(ids.known),unknown:await observe(ids.unknown),
    receiver:Object.fromEntries(Object.entries(routes).map(([id,r])=>[id,{modelRequests:r.requests,listingRequests:r.lists}])),
    blockedNetworkOperations:host.network.blocked});
  phase='ready'; const before = await observation();
  assert.notEqual(ids.known,ids.unknown); assert.equal(before.known.summaries+before.unknown.summaries,0);
  const launchUrl=ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  await writeFile(join(isolation.home,'ready.json'), JSON.stringify({...ids,launchUrl,model,knownProvider:known,unknownProvider:unknown,
    unknownOption:routes[unknown].display + ' / ' + model}), {flag:'wx',mode:0o600});
  process.stdout.write('READY\n');
  for await (const cmd of createInterface({input:process.stdin})) {
    if (cmd==='quit') break;
    assert.equal(cmd,'observe'); if (receiverFailure) throw receiverFailure;
    process.stdout.write(JSON.stringify(await observation())+'\n');
  }
} catch (error) {
  // Only sanitized fixture diagnostics; no request text, settings or login data.
  console.error('Capacity fixture phase:', phase, 'code:', error.code??error.name);
  console.error(String(error.message).replace(/https?:\/\/\S+/g,'<url>').replace(/[a-f0-9]{8}-[a-f0-9-]{27,}/gi,'<id>').slice(0,400));
  process.exitCode=1;
} finally {
  try { await host?.close(); } finally { const closed=once(receiver,'close'); receiver.close(); receiver.closeAllConnections(); await closed; }
}
