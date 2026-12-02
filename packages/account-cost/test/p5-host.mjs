// Shared real Host for P5. Only owned HTTP catalog/model responses are fixtures.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';
import * as catalogs from './p5-catalogs.mjs';
import * as minimax from './p5-minimax.mjs';
import * as qwencloud from './p5-qwencloud.mjs';

const modules = [catalogs, minimax, qwencloud], declarations = modules.flatMap(m => m.accounts);
const keys = new Set(declarations.map(a => a.key));
assert.equal(keys.size, declarations.length);
const require = createRequire(import.meta.url), out = process.argv[2] ? resolve(process.argv[2]) : undefined;
const fixtures = new Map(), receipts = [], receiverErrors = [], servers = [];
let host, phase = 'home';
const hash = value => createHash('sha256').update(value).digest('hex');
async function output(name, value) {
  if (out) await writeFile(join(out, name), JSON.stringify(value, null, 2) + '\n', {mode: 0o600});
}

async function receiver(declaration) {
  const f = {declaration, key: declaration.key, path: declaration.path ?? '/v1', secret: 'synthetic-p5-' + randomUUID(),
    ref: 'GXDE_P5_' + declaration.key.replaceAll('-', '_').toUpperCase(), directory: {body: {data: declaration.directory}, status: 200}};
  const server = createServer((req, res) => {void (async () => {
    const receipt = {id: receipts.length, accountId: f.key, method: req.method, path: req.url,
      credentialMatched: req.headers.authorization === 'Bearer ' + f.secret, cookieAbsent: req.headers.cookie === undefined};
    receipts.push(receipt);
    assert.ok(receipt.credentialMatched, 'Receiver credential mismatch'); assert.ok(receipt.cookieAbsent, 'Unexpected Host cookie');
    if (req.method === 'GET') {
      assert.equal(req.url, f.path + '/models'); receipt.status = f.directory.status;
      const rows = f.directory.body?.data;
      receipt.catalogIds = Array.isArray(rows) ? rows.map(m => m.id).filter(id => typeof id === 'string') : undefined;
      res.writeHead(f.directory.status, {'content-type': 'application/json'}).end(JSON.stringify(f.directory.body));
      return;
    }
    assert.equal(req.method, 'POST'); assert.equal(req.url, f.path + '/chat/completions');
    let size = 0; const parts = [];
    for await (const part of req) {size += part.length; assert.ok(size < 512 * 1024); parts.push(part);}
    const body = JSON.parse(Buffer.concat(parts, size));
    receipt.model = body.model; receipt.stream = body.stream;
    assert.equal(body.stream, true); assert.ok(f.handler, 'Unplanned provider request');
    await f.handler({body, res, receipt});
  })().catch(error => {receiverErrors.push(error); if (!res.headersSent) res.writeHead(400); res.end();});});
  servers.push(server); server.listen(0, '127.0.0.1'); await once(server, 'listening');
  f.origin = 'http://127.0.0.1:' + server.address().port; f.baseUrl = f.origin + f.path;
  fixtures.set(f.key, f);
}

async function main() {
  const root = await contextHome();
  assert.equal(process.env.M9_TEST_HOME, root.home);
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY']) assert.equal(process.env[key], undefined);
  await mkdir(process.env.XDG_STATE_HOME, {mode: 0o700});
  if (out) await mkdir(out, {recursive: true, mode: 0o700});
  for (const declaration of declarations) await receiver(declaration);
  const profile = prepareProfile('web'), statePath = join(root.home, 'p5-accounts.json');
  const providers = Object.fromEntries(declarations.map(a => {
    const f = fixtures.get(a.key);
    return [a.key, {api: 'openai-completions', timeoutMs: 6000, ...a.config, baseURL: f.baseUrl, apiKeyEnv: f.ref,
      models: a.models, retryPolicy: {mode: 'normal', maxRetries: 0}}];
  }));
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches,
    {id: 'llm-pi-ai', config: {providers}},
    {insert: [{id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'), config: {hostId: 'owned-p5', statePath}}]},
  ]), {mode: 0o600});
  try {
    phase = 'boot';
    host = await startContextHost({...root, allowedOrigins: [...fixtures.values()].map(f => f.origin), patches: [
      {id: 'agent-default-model', config: {provider: declarations[0].key, model: declarations[0].models[0].id}},
    ]});
    const {ctx, rpc, rpcFrame} = host, cost = ctx.gxdeAccountCost;
    assert.ok(cost && ctx.settings.writable);
    for (const a of declarations) {
      phase = 'seed-' + a.key; const f = fixtures.get(a.key);
      await ctx.credentials.set(credentialRef(f.ref), f.secret);
      cost.saveAccount({id: a.key, name: a.name ?? a.key, providerId: a.brand ?? 'P5', protocol: 'openai',
        nativeProvider: a.key, baseUrl: f.baseUrl, credentialRef: f.ref, billing: 'none', models: a.localModels ?? []});
      await cost.refreshModels(a.key);
    }
    const initialAccounts = cost.listAccounts();
    const {workspace: {workspaceId}} = await rpc('workspace/create', {request: {path: root.workspace}});
    const e = {
      ctx, cost, rpc, rpcFrame, root, statePath, workspaceId, hostId: cost.hostId, receipts,
      saved(key) {return cost.listAccounts().find(a => a.id === key);},
      async catalog(key) {return (await rpc('session/modelCatalog')).groups.find(g => g.id === key)?.models ?? [];},
      async session() {
        const {sessionId} = await rpc('session/create', {request: {workspaceId, agentPreset: 'standard'}});
        return {hostId: cost.hostId, workspaceId, sessionId};
      },
      async select(scope, key, model, effort) {cost.saveRoute(scope, key, model); return (await cost.applyRoute(scope, effort)).selected;},
      async events(scope) {
        const page = await rpc('session/events', {request: {address: {kind: 'session', sessionId: scope.sessionId}, maxMessages: 256}});
        assert.equal(page.hasMore, false);
        return page.records.filter(r => r.type === 'event').map(r => r.event);
      },
      handle(key, handler) {fixtures.get(key).handler = handler;},
      directory(key, body, status = 200) {fixtures.get(key).directory = {body, status};},
      assertReceivers() {if (receiverErrors.length) throw receiverErrors[0];},
      async disable(key) {
        const descriptor = (await rpc('settings/describe')).namespaces.find(n => n.ns === 'llm-pi-ai');
        assert.ok(descriptor.value.providers[key]);
        const frame = await rpcFrame('settings/mutate', {ns: descriptor.ns, expectedRevision: descriptor.revision,
          ops: [{op: 'unset', path: ['providers', key]}]});
        assert.equal(frame.result.ok, true);
        return {method: 'settings/mutate', rpcId: frame.rpcId, accepted: true, catalog: await e.catalog(key)};
      },
    };
    const rows = {};
    for (const module of modules) {
      phase = module.accounts.map(a => a.feature).join('-');
      const completed = await module.run(e);
      e.assertReceivers(); Object.assign(rows, completed);
      for (const [id, row] of Object.entries(completed)) await output(id + '.json', row);
    }
    assert.deepEqual(Object.keys(rows).sort(), ['F069', 'F070', 'F071', 'F073', 'F074']);
    assert.equal(host.network.blocked, 0);
    const productFiles = {};
    for (const path of ['src/index.ts', 'src/providers.ts', 'src/store.ts', 'src/accounting.ts', 'dist/index.js', 'dist/providers.js', 'dist/accounting.js'])
      productFiles[path] = hash(await readFile(new URL('../' + path, import.meta.url)));
    const proof = {rows, runtime: {plugin: require('../package.json').version, dsh: require('@deepseek-ai/dsh/package.json').version,
      node: process.version, cordis: require('@deepseek-ai/cordis/package.json').version, hostStarts: 1,
      accounts: declarations.length, directoryGets: receipts.filter(r => r.method === 'GET').length,
      modelPosts: receipts.filter(r => r.method === 'POST').length, blockedOperations: host.network.blocked},
      productFiles, initialAccounts, receipts,
      limits: ['Only configured native Host routes, synthetic provider data and owned loopbacks.',
        'No commercial availability, entitlement, payment, Qt/browser provider editor or vendor preset claim.']};
    const encoded = JSON.stringify(proof);
    for (const f of fixtures.values()) assert.ok(!encoded.includes(f.secret), 'Credential escaped evidence');
    assert.ok(!/Bearer\s|"(?:authorization|cookie|rawBody)"\s*:/.test(encoded), 'Raw transport data escaped evidence');
    await output('proof.json', proof); return proof;
  } finally {
    try {await host?.close();}
    finally {
      for (const server of servers) if (server.listening) {
        const closed = Promise.withResolvers(); server.close(closed.resolve); server.closeAllConnections(); await closed.promise;
      }
      await output('receipts.json', {receipts, fixtureErrorCount: receiverErrors.length});
    }
  }
}
try {console.log('GXDE_P5_BATCH ' + JSON.stringify(await main()));}
catch (error) {
  const at = /p5-([\w-]+)\.mjs:(\d+)/.exec(String(error.stack));
  await output('failure.json', {phase, code: error.code ?? 'host-error', module: at?.[1], line: at?.[2]});
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED ' + phase + '\n'); process.exitCode = 1;
}
