// Real DSH session, routing adapter, local classifier connection attempt and downstream HTTP receiver.
// No listener or model is started at the classifier origin. The downstream listener never generates tokens.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { once } from 'node:events';
import { readlink } from 'node:fs/promises';
import { createServer } from 'node:http';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const input = 'Describe the outline of a circle in one sentence.';
const model = 'gemma3-1b-gpu-custom', local = 'http://127.0.0.1:9379', path = '/v1beta/models/' + model + ':generateContent';
const router = 'gxde-gemma-router', native = 'f112-owned-receiver', fallback = 'receipt-only';
const hash = s => createHash('sha256').update(s).digest('hex');
let stage = 'isolation';
async function verify(mode) {
  assert.ok(['unconfigured', 'refused'].includes(mode));
  const ns = await readlink('/proc/self/ns/net');
  assert.ok(process.env.GXDE_F112_OUTER_NET && ns !== process.env.GXDE_F112_OUTER_NET);
  const root = await contextHome(), key = randomUUID(), ref = credentialRef('GXDE_F112_PRIVATE_RECEIVER');
  const trace = [], wire = [], registration = [], failures = [];
  const matches = request => String(request.origin) === local && request.path === path;
  const created = ({request}) => { if (matches(request)) trace.push('classifier:' + request.method); };
  const failed = ({request,error}) => { if (matches(request)) { failures.push(error.code); trace.push('classifier-error:' + error.code); } };
  const onCreate = channel('undici:request:create'), onError = channel('undici:request:error');
  onCreate.subscribe(created); onError.subscribe(failed);
  let host, observationError;
  const receiver = createServer((req, res) => { void (async () => {
    assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions');
    assert.ok(req.headers.authorization === 'Bearer ' + key && req.headers.cookie === undefined);
    const chunks = []; let bytes = 0;
    for await (const chunk of req) { bytes += chunk.length; assert.ok(bytes <= 512 * 1024); chunks.push(chunk); }
    const body = JSON.parse(Buffer.concat(chunks, bytes));
    const human = body.messages.filter(m => m.role === 'user').flatMap(m =>
      typeof m.content === 'string' ? [m.content] : m.content.filter(b => b.type === 'text').map(b => b.text));
    assert.ok(human.includes(input));
    wire.push({ model: body.model, inputSha256: hash(human.find(s => s === input)), stream: body.stream, status: 422 });
    trace.push('downstream:' + body.model);
    res.writeHead(422, { 'content-type': 'application/json' }).end(JSON.stringify({error:{message:'Receipt only; this endpoint has no inference backend.'}}));
  })().catch(error => { observationError = error; if (!res.headersSent) res.writeHead(400); res.end(); }); });
  try {
    receiver.listen(0, '127.0.0.1'); await once(receiver, 'listening');
    const origin = 'http://127.0.0.1:' + receiver.address().port;
    const config = { provider: native, fallbackModel: fallback, flashModel: 'flash-candidate', proModel: 'pro-candidate',
      ...(mode === 'refused' ? { classifierOrigin: local } : {}) };
    stage = 'boot';
    host = await startContextHost({ ...root, allowedOrigins: [local, origin], patches: [
      { id: 'agent-default-model', config: { provider: native, model: fallback } },
      { id: 'llm-pi-ai', config: { providers: { [native]: { api: 'openai-completions', baseURL: origin + '/v1', apiKeyEnv: ref,
        models: [{ id: fallback, input: ['text'], contextWindow: 65536, maxTokens: 256 }], retryPolicy: { mode: 'normal', maxRetries: 0 } } } } },
      { insert: [{ id: router, name: import.meta.resolve('gxde-plugin-account-cost/gemma-router'), config }] },
    ] });
    const {ctx, rpc} = host; await ctx.credentials.set(ref, key);
    const {workspace} = await rpc('workspace/create', {request:{path: root.workspace}});
    const {sessionId} = await rpc('session/create', {request:{workspaceId: workspace.workspaceId, agentPreset: 'standard'}});
    const requestId = randomUUID();
    stage = 'route-selection';
    const selected = { provider: router, model: 'auto' };
    assert.deepEqual((await rpc('session/selectModel', {request:{sessionId, ...selected}})).selected, selected);
    const off = ctx.on('llm/stream', (options, next) => {
      if (options.sessionId === sessionId) registration.push({provider: options.provider, model: options.model});
      return next();
    }, {prepend:true});
    let user, header, end, assistantProducedText;
    try {
      stage = 'prompt';
      const ack = await rpc('session/prompt', {request:{sessionId, requestId, mode:'queue', content:[{type:'text',text:input}]}});
      assert.equal(ack.accepted, true);
      assert.equal((await rpc('session/wait', {request:{sessionId,timeoutMs:6000}})).reason, 'idle');
      if (observationError) throw observationError;
      const page = await rpc('session/events', {request:{address:{kind:'session',sessionId},maxMessages:128}});
      assert.equal(page.hasMore,false); const events=page.records.filter(r=>r.type==='event').map(r=>r.event);
      user=events.find(e=>e.type==='user/message' && e.data.source?.rpcId===requestId);
      header=events.find(e=>e.type==='request/header'); end=events.find(e=>e.type==='turn/end');
      assistantProducedText=events.some(e=>e.type==='assistant/message' && e.data.message.content.some(b=>b.type==='text' && b.text));
      assert.ok(user && header && end && user.seq<end.seq && header.seq<end.seq);
      assert.deepEqual(user.data.content,[{type:'text',text:input}]);
    } finally { off(); }
    stage = 'receipts';
    assert.deepEqual(registration,[selected,{provider:native,model:fallback}]);
    assert.deepEqual(wire,[{model:fallback,inputSha256:hash(input),stream:true,status:422}]);
    assert.deepEqual(trace,mode==='refused'?['classifier:POST','classifier-error:ECONNREFUSED','downstream:'+fallback]:['downstream:'+fallback]);
    assert.deepEqual(failures,mode==='refused'?['ECONNREFUSED']:[]);
    assert.equal(header.data.header.config.provider,router); assert.equal(header.data.header.config.model,'auto');
    assert.equal(end.data.reason.kind,'error'); assert.equal(assistantProducedText,false); assert.equal(host.network.blocked,0);
    return {mode,input,inputSha256:hash(input),sessionId,requestId,isolatedNetwork:true,registeredCalls:registration,trace,wire,
      classifier:{model,originConfigured:mode==='refused',path,errors:failures,decisionReceived:false},
      journal:{userSeq:user.seq,headerSeq:header.seq,endSeq:end.seq,terminal:end.data.reason.kind,assistantProducedText},blockedOperations:host.network.blocked};
  } finally {
    onCreate.unsubscribe(created); onError.unsubscribe(failed);
    try { await host?.close(); } finally { if (receiver.listening) await new Promise(resolve=>{receiver.close(resolve);receiver.closeAllConnections();}); }
  }
}
try { console.log('GXDE_F112 ' + JSON.stringify(await verify(process.argv[2]))); }
catch (error) { const line=String(error?.stack).match(/gemma-fallback-host\.mjs:(\d+)/)?.[1];process.stderr.write('F112_FAILED '+[stage,line,error?.code].filter(Boolean).join('-').replace(/[^\w-]/g,'-')+'\n');process.exitCode=1; }
