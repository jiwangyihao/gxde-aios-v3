// Same installed DSH profile for both Qt launches. Never log host diagnostics or payloads.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {writeSync} from 'node:fs';
import {glob, mkdir, readFile, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {zstdDecompressSync} from 'node:zlib';

const entry = '/mnt/runtime/scripts/start-host.mjs';
const require = createRequire(entry);
const load = name => import(pathToFileURL(require.resolve('@deepseek-ai/' + name)));
const {prepareProfile} = await load('dsh/profile-boot');
const {sessionFormatCatalog} = await load('dsh-session-format-catalog');
const {startHost} = await import(entry);
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const reply = data => writeSync(Number(process.env.REPLY_FD), JSON.stringify(data) + '\n');
const input = createInterface({input:process.stdin, terminal:false});
const commands = input[Symbol.asyncIterator]();
const {warm, messages, api} = JSON.parse((await commands.next()).value);
assert.equal(process.cwd(), '/tmp/crossover/host');
assert.equal(process.env.DSH_HOME, '/tmp/crossover/host/dsh');
for (const endpoint of [messages, api]) assert.match(endpoint, /^http:\/\/127\.0\.0\.1:\d+$/);
if (warm) {
  const p = prepareProfile('web');
  await mkdir('project', {mode:0o700});
  await writeFile(p.patchPath, JSON.stringify([...p.patches,
    ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm', 'session-title-first-prompt-llm',
      'session-title-all-prompts', 'llm-deepseek-account', 'web-fetch-http'].map(id => ({id, disabled:true})),
    {id:'web-runtime', config:{printUrl:false, openBrowser:false, surfaceContext:false}},
    {id:'session-controller', config:{nativeOpen:false}},
    {id:'web', config:{searchProvider:'deepseek-official'}},
    {id:'web-search-deepseek', disabled:false, config:{baseURL:messages+'/anthropic/v1', apiKeyEnv:'DEEPSEEK_API_KEY',
      model:'local-search', apiVersion:'2023-06-01', maxUses:1, maxTokens:64}},
    {id:'web-deepseek-api', disabled:false, config:{baseURL:api+'/v1/tools', apiKeyEnv:'DEEPSEEK_API_KEY',
      count:2, sendOriginalQuestion:false}},
  ]), {mode:0o600});
}
const host = await startHost({args:['--port','0']});
const {ctx} = host;
const writes = {'settings/update':0, 'settings/mutate':0, 'credentials/set':0, 'credentials/unset':0,
  'catalogMetadata/save':0, 'catalogMetadata/discover':0, 'session/create':0, 'session/prompt':0,
  'session/selectModel':0, 'gxde/accounts':0};
// Never touch request bodies. The independent reader cannot prompt for the desktop.
ctx.webServer.server.prependListener('request', req => {
  const method = req.url.split('?',1)[0].slice('/api/'.length);
  if (req.method === 'POST' && req.url.startsWith('/api/') && Object.hasOwn(writes, method)) ++writes[method];
});

async function history(sessionId) {
  assert.match(sessionId, /^session-[\da-f-]{36}$/);
  const live = ctx.sessions.get(sessionId);
  if (live) await ctx.sessions.flush(live);
  const log = await ctx.sessionPersistence.open(sessionId, 'read');
  let events;
  try { events = (await log.read()).events; } finally { await log.close(); }
  const root = join(process.env.DSH_HOME, 'sessions');
  const files = await Array.fromAsync(glob(`*/${sessionId}/session.v${sessionFormatCatalog.currentVersion}.jsonl.zstd`, {cwd:root}));
  assert.equal(files.length, 1);
  const data = await readFile(join(root, files[0]));
  // Each appended batch is a separate zstd frame. Hash the original rows including LF.
  const frames = [];
  for (let i = 0; i < data.length;) {
    const {buffer, engine} = zstdDecompressSync(data.subarray(i), {info:true});
    assert.ok(engine.bytesWritten > 0 && engine.bytesWritten <= data.length - i);
    i += engine.bytesWritten;
    frames.push(buffer);
  }
  const bytes = Buffer.concat(frames), rows = [];
  for (let i = 0; i < bytes.length;) {
    const end = bytes.indexOf(10, i);
    assert.ok(end > i);
    const line = bytes.subarray(i, end+1), row = JSON.parse(line);
    if (!i) assert.equal(row.id, sessionId);
    if (row.type === 'assistant/message') rows.push({seq:row.seq, sha256:sha(line)});
    i = end+1;
  }
  const assistants = events.filter(e => e.type === 'assistant/message');
  assert.deepEqual(rows.map(r => r.seq), assistants.map(e => e.seq));
  return {rows, assistants};
}

try {
  assert.ok(ctx.settings.writable && ctx.profileContext.name === 'web');
  reply({link:ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()), pid:process.pid,
    manifest:sha(await readFile('/mnt/runtime/gxde-host-runtime.json')), entry:sha(await readFile(entry))});
  for await (const line of commands) {
    const {op, sessionId, provider, model} = JSON.parse(line);
    if (op === 'quit') { reply(writes); break; }
    if (op === 'history') { reply(await history(sessionId)); continue; }
    if (op === 'model') {
      const info = await ctx.llm.resolveModelInfo(provider, model);
      reply({provider:info.provider, id:info.id, contextWindow:info.context?.contextWindow, maxTokens:info.defaultMaxTokens,
        priceDescription:info.priceDescription, input:info.inputModalities, pricing:info.pricing});
      continue;
    }
    assert.ok(op === 'status' || op === 'denied');
    const selected = ctx.web.config.searchProvider.get();
    const ready = await ctx.web.searchReady(provider);
    const services = {};
    for (const id of ['deepseek-official','deepseek-search-api']) {
      const service = ctx.web.searchProviders.get(id);
      assert.ok(service.available());
      services[id] = await service.ready(provider);
    }
    if (op === 'denied') {
      assert.equal(ready, false);
      await assert.rejects(ctx.web.search({query:'revoked'}, AbortSignal.timeout(3000)),
        {code:'WEB_PROVIDER_CREDENTIAL_MISSING'});
    }
    reply({selected, ready, services, writes});
  }
} finally {
  input.close(); process.stdin.destroy(); await host.shutdown.shutdown(0);
}
