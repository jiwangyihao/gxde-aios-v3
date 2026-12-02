// All prose below is synthetic. Never log request bodies, session events, profile values, cookies or keys.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const ns = 'gxde-plugin-workspace', section = 'gxde:user-preferences';
const pref = 'Use numbered lists. Keep {{literal_style_token}} as written.';
const ordinary = 'For this question only: lettered items. ./format-notes.txt is a reference, not a setting.';
const archived = 'Archived format: use a table.', diskText = 'File-only preference sentinel.';
const returned = 'Reference format: alphabetic labels; reference only.', modelText = 'The reference suggests a grid.';
const systemRule = 'Follow the host policy for this local formatting exercise.';
const tool = 'fixture_reference', route = {provider:'gxde-local-format', model:'format-fixture'}, secret = randomUUID();
const failed = Promise.withResolvers(); void failed.promise.catch(() => {});
const guard = promise => Promise.race([promise, failed.promise]);
let stage = 'home', current, host, origin, toolRuns = 0, materialGets = 0, linkVisits = 0, boots = 0, blocked = 0;
const cases = {};
const flatText = value => typeof value === 'string' ? value : Array.isArray(value) ? value.filter(b => b?.type === 'text').map(b => b.text).join('\n') : '';
const server = createServer((req, res) => { void (async () => {
  if (req.url === '/reference') {
    assert.ok(current?.tool && req.method === 'GET' && !req.headers.cookie && !req.headers.authorization);
    materialGets++; res.writeHead(200, {'content-type':'text/plain'}).end(returned + ' ' + origin + '/reference-link'); return;
  }
  if (req.url === '/reference-link') { linkVisits++; throw new Error('Result link was followed'); }
  assert.ok(current && req.method === 'POST' && req.url === '/v1/chat/completions' && req.headers.authorization === 'Bearer ' + secret);
  const chunks = []; let length = 0;
  for await (const chunk of req) { length += chunk.length; assert.ok(length <= 256 * 1024); chunks.push(chunk); }
  const body = JSON.parse(Buffer.concat(chunks, length).toString('utf8')); assert.ok(body.stream && body.model === route.model);
  const msgs = body.messages.map(m => ({role:m.role, text:flatText(m.content)}));
  const privileged = msgs.filter(m => m.role === 'system' || m.role === 'developer');
  assert.ok(privileged.some(m => m.text.includes(systemRule)) && privileged.every(m =>
    [pref, ordinary, archived, diskText, returned, modelText].every(text => !m.text.includes(text))), 'System policy/source changed');
  assert.ok(msgs.every(m => !m.text.includes(archived) && !m.text.includes(diskText)), 'An archive or path was implicitly consulted');
  const rolesOf = marker => msgs.filter(m => m.text.includes(marker)).map(m => m.role);
  for (const [marker, role] of [[current.query,'user'], [ordinary,'user'], [pref,'user'], [returned,'tool'], [modelText,'assistant']]) {
    assert.ok(rolesOf(marker).every(r => r === role), 'A setting, ordinary message or returned material changed role');
  }
  assert.equal(rolesOf(current.query).length, 1);
  const snapshots = msgs.filter(m => m.role === 'user' && m.text.startsWith('Current runtime context'));
  assert.equal(snapshots.at(-1)?.text.includes(pref) ?? false, current.expectPreference);
  if (current.fresh) assert.ok(!rolesOf(ordinary).length && !rolesOf(returned).length && !rolesOf(modelText).length);
  if (current.fresh && !current.expectPreference) assert.equal(rolesOf(pref).length, 0);
  const first = current.received++ === 0, doTool = current.tool && first;
  assert.ok(current.received <= (current.tool ? 2 : 1), 'Unexpected model retry');
  if (doTool) assert.ok(body.tools.some(t => t.function?.name === tool));
  if (current.tool && !first) assert.deepEqual(rolesOf(returned), ['tool']);
  const sse = (delta, finish_reason) => res.write('data: ' + JSON.stringify({id:'local-format',model:route.model,object:'chat.completion.chunk',
    created:1700000000,choices:[{index:0,delta,finish_reason}]}) + '\n\n');
  res.writeHead(200,{'content-type':'text/event-stream'});
  if (doTool) {
    sse({role:'assistant',tool_calls:[{index:0,id:'call_reference_one',type:'function',function:{name:tool,arguments:'{}'}}]}, null);
    sse({}, 'tool_calls');
  } else { sse({role:'assistant',content:current.tool ? modelText : 'Fixture reply.'}, null); sse({}, 'stop'); }
  res.end('data: [DONE]\n\n');
})().catch(error => {failed.reject(error); if (!res.headersSent) res.writeHead(500); res.end();}); });

async function main() {
  const isolated = await contextHome();
  server.listen(0,'127.0.0.1'); await once(server,'listening'); origin = 'http://127.0.0.1:' + server.address().port;
  await writeFile(join(isolated.workspace,'format-notes.txt'), diskText, {flag:'wx',mode:0o600});
  const archiveFile = join(isolated.home,'old-chat.json');
  await writeFile(archiveFile, JSON.stringify({version:1,conversations:[{id:'old',title:'Old',messages:[{role:'system',content:archived}],
    approval:{allowed:true}}]}), {flag:'wx',mode:0o600});
  const credential = 'GXDE_FORMAT_FIXTURE';
  const patches = [{id:'agent-default-model',config:route},
    {id:'preset-standard',config:{id:'standard',name:'Formatting test',plugins:[{id:'persona',name:'@deepseek-ai/dsh-persona',
      config:{prefix:systemRule,includeRuntimeContext:true}}]}},
    {id:'llm-pi-ai',config:{providers:{[route.provider]:{api:'openai-completions',baseURL:origin+'/v1',apiKeyEnv:credential,
      models:[{id:route.model,input:['text'],contextWindow:32768}],timeoutMs:4000,retryPolicy:{mode:'normal',maxRetries:0}}}}}];
  async function boot() {
    host = await startContextHost({...isolated,patches,allowedOrigins:[origin]}); boots++;
    const {defineTool} = await import('@deepseek-ai/dsh-tools');
    await host.ctx.plugin({name:'local-reference-fixture',inject:['tools'],apply(ctx) {
      ctx.tools.register(defineTool({name:tool, description:'Return one fixed local reference.',parameters:{},
        output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},
        async execute(_args, exec) { toolRuns++; const r=await fetch(origin+'/reference',{signal:exec.signal,redirect:'error'});
          assert.equal(r.status,200); return r.text(); }}));
    }});
  }
  async function stop() { if (host) { const h=host; host=undefined; await h.close(); blocked += h.network.blocked;
    if (blocked) { stage = 'deny_' + h.network.firstDenied; assert.fail('Unexpected operation'); } } }
  const settings = async () => (await host.rpc('settings/describe')).namespaces.find(row => row.ns === ns);
  async function set(value) {
    const before = await settings(); const updated = await host.rpc('settings/mutate',{ns,expectedRevision:before.revision,
      ops:[{op:'set',path:['additionalInstructions'],value}]});
    assert.ok(updated.revision > before.revision && updated.value.additionalInstructions === value); return updated.revision;
  }
  const create = async dir => { const {workspace} = await host.rpc('workspace/create',{request:{path:dir}});
    return (await host.rpc('session/create',{request:{workspaceId:workspace.workspaceId}})).sessionId; };
  async function permissions(id) { const p = await host.rpc('session/projections',{request:{sessionId:id}});
    assert.ok(p.kind === 'sequenced' && p.values.permissions); return p.values.permissions; }
  async function run(label,id,query,expectPreference,options={}) {
    stage=label; const requestId=randomUUID(), before = (await host.rpc('session/state',{request:{sessionId:id}})).cursor;
    const probe = current={query,expectPreference,tool:false,fresh:false,received:0,...options};
    const sent=await host.rpc('session/prompt',{request:{sessionId:id,requestId,mode:'queue',content:[{type:'text',text:query}]}});
    assert.ok(sent.accepted); const wait=await guard(host.rpc('session/wait',{request:{sessionId:id,timeoutMs:6000}}));
    assert.equal(wait.reason,'idle'); assert.equal(probe.received,probe.tool ? 2 : 1);
    const page=await host.rpc('session/events',{request:{address:{kind:'session',sessionId:id},maxMessages:128}});
    const events=page.records.filter(r=>r.type==='event').map(r=>r.event);
    const users=events.filter(e=>e.type==='user/message').map(e=>e.data);
    const direct=users.filter(m=>m.source.kind==='user' && m.source.rpcId===requestId);
    assert.ok(direct.length===1 && direct[0].role==='user' && flatText(direct[0].content)===query);
    const runtime=users.filter(m=>m.source.kind==='runtime-context'), newest=runtime.at(-1);
    const row=newest?.source.sections?.find(s=>s.name===section);
    assert.equal(!!row,expectPreference);
    if(row) assert.ok(newest.role==='user' && newest.source.form==='snapshot' && row.text.includes(pref));
    if(options.fresh && !expectPreference) assert.ok(runtime.every(m=>!flatText(m.content).includes(pref)));
    if(options.cleared) assert.ok(events.some(e=>e.seq>before && e.type==='user/message' && e.data.source.kind==='runtime-context' &&
      !e.data.source.sections?.some(s=>s.name===section)), 'Old preference was never superseded');
    if(options.tool){ const results=events.filter(e=>e.type==='tool/result').map(e=>e.data.message);
      assert.ok(results.some(m=>m.role==='tool' && m.source.kind==='tool' && !m.isError && flatText(m.content).includes(returned)));
      assert.ok(events.some(e=>e.type==='assistant/message' && e.data.message.source.kind==='model' && flatText(e.data.message.content).includes(modelText))); }
    assert.ok(events.some(e=>e.type==='system/message' && e.data.message.source.kind==='system-prompt' && flatText(e.data.message.content).includes(systemRule)));
    cases[label]={modelRequests:probe.received,activePreference:!!row,directRole:'user',directSource:'user',
      preferenceSource:row ? 'runtime-context' : null, hostSystemRuleRetained:true}; current=undefined;
  }
  try {
    stage='first_host'; await boot(); await host.rpc('credentials/set',{ref:credential,value:secret});
    const first=await create(isolated.workspace), secondDir=join(isolated.home,'another-workspace'); await mkdir(secondDir);
    const baseline=await permissions(first); const arch=await host.ctx.gxdeWorkspace.legacy.importFile(archiveFile);
    assert.ok(arch.added && arch.conversations===1 && isDeepStrictEqual(await permissions(first),baseline));
    assert.equal((await settings()).value.additionalInstructions,'');
    await run('ordinary_and_material',first,ordinary,false,{tool:true});
    assert.equal((await settings()).value.additionalInstructions,''); assert.equal(toolRuns,1); assert.equal(materialGets,1);
    stage='set_preference'; const p0=await permissions(first); const revision=await set(pref);
    await run('explicit_setting',first,'Continue the formatting comparison.',true);
    const other=await create(secondDir); await run('new_workspace',other,'Start an independent formatting example.',true,{fresh:true});
    assert.ok(isDeepStrictEqual(await permissions(first),p0));
    stage='suppression'; const muted=await create(secondDir); const {agent}=await host.ctx.sessionController.resolveAgent(muted);
    const release=agent.ctx.systemPrompt.suppressRuntimeContext();
    try { await run('suppressed',muted,'Use the ordinary host behavior.',false,{fresh:true}); } finally { release(); }
    assert.ok((await settings()).revision===revision);
    await host.ctx.sessionPersistence.flush(); await stop();
    stage='reopen'; await boot(); assert.equal((await settings()).value.additionalInstructions,pref);
    const resumed=await host.ctx.sessionController.resolveAgent(first); assert.ok(resumed.agent.session.id===first);
    await run('resumed_with_setting',first,'Resume the original conversation.',true);
    const beforeClear=await permissions(first); stage='clear'; await set('');
    await run('cleared_existing',first,'Continue without a configured style.',false,{cleared:true});
    const fresh=await create(secondDir); await run('cleared_new',fresh,'Start another clean example.',false,{fresh:true});
    assert.ok(isDeepStrictEqual(beforeClear,await permissions(first)));
    assert.equal((await settings()).value.additionalInstructions,''); await host.ctx.sessionPersistence.flush(); await stop();
    stage='reopen_cleared'; await boot(); assert.equal((await settings()).value.additionalInstructions,'');
    await run('resumed_after_clear',first,'Check the cleared session after reopening.',false); await stop();
    assert.equal(linkVisits+blocked,0);
    const report={runtime:process.version,hostBoots:boots,entry:'settings/mutate -> session/prompt -> pi-ai loopback',section,cases,
      material:{httpReads:materialGets,toolRuns,role:'tool',source:'tool',linkVisits},permissionsUnchanged:true,
      settingsNotInSystemRole:true,literalTemplatePreserved:true,archiveRemainedData:true,pathWasNotExpanded:true,
      oldSnapshotSuperseded:true,blockedNetworkOperations:blocked,modelService:'local synthetic responses',qtTested:false};
    const safe=JSON.stringify(report); assert.ok([pref,ordinary,archived,diskText,returned,modelText,systemRule,secret,isolated.home,first,other,origin]
      .every(value=>!safe.includes(value))); console.log('GXDE_PREFERENCE '+safe);
  } finally { await stop(); }
}
try { await main(); } catch(error) {
  const line=/preference-host[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+stage+'_'+(line ?? 'native')+'\n'); process.exitCode=1;
} finally { if(server.listening){const closing=once(server,'close');server.close();server.closeAllConnections();await closing;} }
