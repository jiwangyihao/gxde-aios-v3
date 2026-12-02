// F024 boundary: endpoint-disclosed capacity is not the same observation as a pi-ai execution budget.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const isolation = await contextHome();
const model = 'same-window-model', window = 1_000_000, maxTokens = 64;
const cases = ['disclosed', 'undisclosed'];
const paths = new Map(cases.map(c => ['/' + c + '/v1/models', c]));
const receipts = { disclosed: 0, undisclosed: 0, unexpected: 0 };
const server = createServer((req, res) => {
  const c = paths.get(req.url);
  if (req.method !== 'GET' || !c || req.headers.authorization || req.headers.cookie) {
    receipts.unexpected++; res.writeHead(403).end(); return;
  }
  receipts[c]++;
  res.writeHead(200, {'content-type':'application/json'}).end(JSON.stringify({data:[{
    id:model, max_output_tokens:maxTokens, ...(c === 'disclosed' ? {context_window:window} : {}),
  }]}));
});
server.listen(0, '127.0.0.1'); await once(server, 'listening');
let host;
try {
  const origin = 'http://127.0.0.1:' + server.address().port, route = c => 'gxde-context-' + c;
  const profile = c => ({ api:'openai-completions', baseURL:origin + '/' + c + '/v1', models:[{
    id:model, maxTokens, ...(c === 'disclosed' ? {contextWindow:window} : {}),
  }] });
  host = await startContextHost({...isolation, allowedOrigins:[origin], patches:[
    {id:'llm-pi-ai', config:{providers:Object.fromEntries(cases.map(c => [route(c), profile(c)]))}},
  ]});
  const directory = await host.rpc('llm/listConfigurableProviders');
  const observations = {};
  for (const c of cases) {
    const provider = route(c), owner = directory.find(d => d.provider === provider);
    assert.ok(owner && owner.declared === true); // Custom loopback route: never consult an installed vendor catalog.
    const listing = await host.rpc('llm/discoverModels', {settingsNs:owner.settingsNs, request:{
      provider, baseURL:profile(c).baseURL, api:'openai-completions',
    }});
    assert.equal(listing.length, 1); assert.equal(listing[0].id, model); assert.equal(listing[0].maxTokens, maxTokens);
    assert.equal(Object.hasOwn(listing[0], 'contextWindow'), c === 'disclosed');
    if (c === 'disclosed') assert.equal(listing[0].contextWindow, window);
    const runtime = await host.ctx.llm.resolveModelInfo(provider, model);
    assert.ok(runtime.provider === provider && runtime.id === model); assert.equal(runtime.context?.contextWindow, window);
    observations[c] = {listedWindow: listing[0].contextWindow ?? null, listedOutputLimit: listing[0].maxTokens,
      adapterWindow: runtime.context.contextWindow, provenance: c === 'disclosed' ? 'endpoint-and-config' : 'adapter-default-only'};
  }
  assert.deepEqual(receipts, {disclosed:1, undisclosed:1, unexpected:0}); assert.equal(host.network.blocked, 0);
  console.log('GXDE_CAPACITY_SOURCE ' + JSON.stringify({runtime:process.version, entry:'llm/discoverModels',
    adapter:'llm-pi-ai', sameModelId:true, observations, modelListRequests:receipts.disclosed + receipts.undisclosed,
    inferenceRequests:0, blockedNetworkOperations:host.network.blocked}));
} finally {
  try { await host?.close(); } finally { const closing = once(server, 'close'); server.close(); server.closeAllConnections(); await closing; }
}
