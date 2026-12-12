// Observe a real installed DSH web profile. Only Qt writes the search credentials.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {writeSync} from 'node:fs';
import {mkdir, writeFile, readFile} from 'node:fs/promises';
import {createInterface} from 'node:readline';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {randomBytes} from 'node:crypto';

const entry = '/mnt/runtime/scripts/start-host.mjs';
const require = createRequire(entry);
const load = name => import(pathToFileURL(require.resolve('@deepseek-ai/dsh' + name)));
const {prepareProfile} = await load('/profile-boot');
const {LocalCredentialProvider} = await load('-credentials-local');
const {startHost} = await import(entry);
const replies = Number(process.env.F089_PIPE_FD);
const respond = data => writeSync(replies, JSON.stringify(data) + '\n');
const input = createInterface({input:process.stdin, terminal:false});
const commands = input[Symbol.asyncIterator]();
const {phase, key, service} = JSON.parse((await commands.next()).value);
const api = service === 'deepseek-search-api';
const ns = api ? 'web-deepseek-api' : 'web-search-deepseek';
const modelRef = 'DEEPSEEK_API_KEY';
const modelKey = randomBytes(32).toString('hex');
const provider = 'search-witness-model';
const model = 'local-model';
const home = '/tmp/search-test/' + phase;
assert.ok(['source', 'destination'].includes(phase) && process.cwd() === home);
assert.ok((api || service === 'deepseek-official') && key !== modelKey);
assert.equal(process.env.DSH_HOME, home + '/dsh');
const counters = {model:0, search:0, rejected:0, set:0, unset:0, update:0};
const url = 'https://example.invalid/source';
async function receiver(kind) {
  const server = createServer(async (req, res) => {
    try {
      ++counters[kind];
      const secret = kind === 'model' ? modelKey : key;
      assert.ok(req.socket.remoteAddress === '127.0.0.1' && !req.headers.cookie);
      assert.ok(req.headers.authorization === 'Bearer ' + secret);
      assert.ok(req.headers['x-api-key'] === (kind === 'search' && !api ? secret : undefined));
      assert.ok(!JSON.stringify(req.headers).includes(kind === 'model' ? key : modelKey));
      const chunks = [];
      for await (const data of req) chunks.push(data);
      const body = Buffer.concat(chunks).toString();
      assert.ok(!body.includes(modelKey) && !body.includes(key));
      let reply;
      if (kind === 'model') {
        assert.ok(req.method === 'GET' && req.url === '/v1/models');
        reply = {data:[{id:model}]};
      } else {
        assert.ok(req.method === 'POST' && req.url === (api ? '/v1/tools/search' : '/anthropic/v1/messages'));
        const request = JSON.parse(body);
        assert.ok(api ? request.query === 'public sample' : request.tools[0].name === 'web_search' &&
          request.messages[0].content[0].text.endsWith('public sample'));
        reply = api ? {results:[{url, title:'Search', snippet:'Result', date:null}]} :
          {content:[{type:'web_search_tool_result', content:[{type:'web_search_result',url,title:'Search'}]}]};
      }
      res.writeHead(200, {'Content-Type':'application/json'}); res.end(JSON.stringify(reply));
    } catch {
      ++counters.rejected; res.writeHead(400); res.end();
    }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  return server;
}
const modelSink = await receiver('model'), searchSink = await receiver('search');
const origin = s => 'http://127.0.0.1:' + s.address().port;
const profile = prepareProfile('web');
await mkdir('project', {mode:0o700});
const exportPath = '/tmp/search-test/selection.json';
await writeFile(profile.patchPath, JSON.stringify([...profile.patches,
  ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm', 'llm-deepseek-account'].map(id=>({id,disabled:true})),
  {id:'web-runtime',config:{printUrl:false,openBrowser:false,surfaceContext:false}},
  {id:'session-controller',config:{nativeOpen:false}},
  {id:'llm-pi-ai',config:{providers:{[provider]:{api:'openai-completions',baseURL:origin(modelSink)+'/v1',apiKeyEnv:modelRef,
      models:[{id:model,input:['text'],contextWindow:8192,maxTokens:128}]}}}},
  {id:'agent-default-model',config:{provider,model}},
  {id:'web',config:{searchProvider:service}},
  {id:'web-search-deepseek',disabled:false,config:{baseURL:origin(searchSink)+'/anthropic/v1',apiKeyEnv:modelRef}},
  {id:'web-deepseek-api',disabled:false,config:{baseURL:origin(searchSink)+'/v1/tools',apiKeyEnv:modelRef}},
]), {mode:0o600});
const host = await startHost({args:['--port','0']});
try {
  const ctx = host.ctx;
  assert.ok(ctx.credentials instanceof LocalCredentialProvider && ctx.settings.writable);
  assert.equal(ctx.web.config.searchProvider.get(), service);
  await ctx.credentials.set(modelRef, modelKey);
  ctx.webServer.server.prependListener('request', req => {
    const op = {'/api/credentials/set':'set','/api/credentials/unset':'unset','/api/settings/update':'update'}[req.url.split('?',1)[0]];
    if (op && req.method === 'POST') ++counters[op];
  });
  const config = () => ctx.settings.describe({redactSecrets:true}).find(s => s.ns===ns).value;
  const ref = () => config().apiKeyEnv;
  const channel = ctx.webApp.getAdvertisedUrl();
  respond({link:ctx.connection.authenticatedUrl(channel), shared:ref()===modelRef});
  for await (const command of commands) {
    if (command === 'quit') break;
    // Stop before any request if a migration replaced the destination origin.
    assert.equal(config().baseURL, origin(searchSink) + (api ? '/v1/tools' : '/anthropic/v1'));
    assert.ok(['allowed','denied','exported'].includes(command));
    const allowed = command !== 'denied';
    const current = ref();
    assert.ok(/^GXDE_SEARCH_[A-F0-9]{32}$/.test(current) && current !== modelRef);
    assert.equal((await ctx.credentials.describe(current)).configured, allowed);
    assert.equal(await ctx.web.searchReady(provider), allowed);
    const before = {...counters};
    let received = false;
    try {
      const result = await ctx.web.search({query:'public sample',maxResults:1}, AbortSignal.timeout(5000));
      received = result.sources.length === 1 && result.sources[0].url === url;
    } catch (error) {
      assert.ok(!allowed && error.code === 'WEB_PROVIDER_CREDENTIAL_MISSING');
    }
    assert.ok(received === allowed && counters.search === before.search + Number(allowed));
    const models = await ctx.llm.discoverModels('llm-pi-ai', {provider}, AbortSignal.timeout(5000));
    assert.ok(models.some(m => m.id === model) && counters.model === before.model + 1 && !counters.rejected);
    if (command === 'exported' || phase === 'destination') {
      const data = await readFile(exportPath,'utf8');
      assert.ok(![modelKey,key,origin(modelSink),origin(searchSink)].some(s => data.includes(s)));
      assert.deepEqual(JSON.parse(data), [{id:'web',config:{searchProvider:service}}, {id:ns,config:{apiKeyEnv:current}}]);
    }
    const settings = await readFile(profile.patchPath,'utf8');
    assert.ok(!settings.includes(key) && !settings.includes(modelKey));
    respond({received,modelIsolated:true,nonSecretSettings:true,...counters});
  }
} finally {
  input.close(); process.stdin.destroy(); await host.shutdown.shutdown(0);
  modelSink.close(); searchSink.close();
}
