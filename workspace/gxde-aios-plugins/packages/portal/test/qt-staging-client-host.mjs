// Real Cordis/DSH components used by the native Qt consumer regression tests.
// Only the test process receives the launch capability, over its private pipe.
import assert from 'node:assert/strict';
import { AsyncLocalStorage } from 'node:async_hooks';
import { appendFileSync } from 'node:fs';
import { mkdir, lstat, realpath } from 'node:fs/promises';
import { join } from 'node:path';
import { Context } from '@deepseek-ai/cordis';
import * as connection from '@deepseek-ai/dsh-client-connection';
import LocalCredentials from '@deepseek-ai/dsh-credentials-local';
import WebServer from '@deepseek-ai/dsh-host-webserver';
import * as portal from 'gxde-plugin-portal';

process.umask(0o077);
const root = process.cwd();
assert.equal(process.version, 'v24.12.0');
assert.equal(await realpath(root), root);
assert.equal(process.env.HOME, root);
assert.equal(process.env.DSH_HOME, join(root, 'dsh'));
assert.equal((await lstat(root)).mode & 0o077, 0);
await mkdir(process.env.DSH_HOME, { recursive: true, mode: 0o700 });
const config = { dataDir: join(root, 'store'), hostId: 'qt-portal-regression' };
if (process.argv[2] === '--expect-busy') {
  assert.throws(() => new portal.PortalService(config), err => err instanceof portal.PortalError && err.code === 'busy');
  console.log('PORTAL_TEST_WRITER_BUSY');
} else await serve();

// Opt-in, fixture-only observation. Delegate the original authenticated route and
// service exactly once, returning their actual objects without substituting a reply.
// Never retain headers, cookies, URLs, arbitrary fields, file bytes or local paths.
function observeSpeech(ctx) {
  const active = new AsyncLocalStorage();
  const fields = (value, keys) => Object.fromEntries(keys.filter(key => Object.hasOwn(value, key))
    .map(key => [key, value[key]]));
  const requestKeys = ['op', 'action', 'itemId', 'expectedRevision'];
  const responseKeys = ['ok', 'action', 'requiresUserConfirmation', 'itemId', 'revision', 'source', 'text', 'sha256', 'code'];
  const serviceKeys = ['kind', 'action', 'requiresUserConfirmation', 'source', 'revision', 'text', 'sha256'];
  let sequence = 0;
  // Connection.fetch is a fresh, owner-bound facade on every access. Observe its single
  // backing registrar in this disposable host, preserving the original owner and receiver.
  const dispatcher = connection.HostConnectionService.prototype;
  const register = dispatcher.registerFetchRoute;
  assert.equal(typeof register, 'function', 'Expected the pinned Connection Fetch registrar');
  dispatcher.registerFetchRoute = function(owner, route) {
    if (route.path !== '/api/gxde-portal/v1/staging') return Reflect.apply(register, this, [owner, route]);
    return Reflect.apply(register, this, [owner, { ...route, async fetch(request, ...rest) {
      if (request.method !== 'POST') return Reflect.apply(route.fetch, this, [request, ...rest]);
      const input = await request.clone().json();
      if (input.op !== 'prepareAction' || input.action !== 'speak')
        return Reflect.apply(route.fetch, this, [request, ...rest]);
      const observation = { sequence: ++sequence, receivedNs: String(process.hrtime.bigint()),
        method: request.method, path: route.path, request: fields(input, requestKeys),
        requestFieldCount: Object.keys(input).length, serviceCalls: [] };
      return active.run(observation, async () => {
        const response = await Reflect.apply(route.fetch, this, [request, ...rest]);
        const body = await response.clone().json();
        Object.assign(observation, { completedNs: String(process.hrtime.bigint()), status: response.status,
          cacheControl: response.headers.get('cache-control'), contentType: response.headers.get('content-type'),
          response: fields(body, responseKeys), responseFieldCount: Object.keys(body).length });
        appendFileSync(join(root, 'speech-observations.jsonl'), JSON.stringify(observation) + '\n', { mode: 0o600 });
        return response;
      });
    } }]);
  };
  const service = portal.PortalService.prototype;
  const prepare = service.prepareAction;
  service.prepareAction = async function(scope, itemId, action, expectedRevision, ...rest) {
    const observation = active.getStore();
    const result = await Reflect.apply(prepare, this, [scope, itemId, action, expectedRevision, ...rest]);
    if (observation) observation.serviceCalls.push({ itemId, action, expectedRevision,
      result: { ...fields(result, serviceKeys), itemId: result.item?.id },
      completedNs: String(process.hrtime.bigint()) });
    return result;
  };
  ctx.effect(() => () => {
    dispatcher.registerFetchRoute = register;
    service.prepareAction = prepare;
  });
}

async function serve() {
  const ctx = new Context();
  try {
    await ctx.plugin(LocalCredentials, { path: join(root, 'credentials.yaml'), dshHome: process.env.DSH_HOME, watch: false });
    await ctx.plugin(connection);
    if (process.argv.includes('--observe-speech')) observeSpeech(ctx);
    await ctx.plugin(portal, config);
    await ctx.plugin(WebServer, { host: '127.0.0.1', port: 0 });
    // The minimal host has no web UI. Use the same native root-token exchange as the full web profile.
    ctx.webServer.register({ kind: 'exact', path: '/', handler(req, res) {
      if (ctx.connection.authorizeIndex(req, res)) res.writeHead(204).end();
    } });
    const origin = new URL(ctx.webServer.getOrigin());
    assert.equal(origin.hostname, '127.0.0.1');
    const url = ctx.connection.authenticatedUrl(origin.href);
    process.stdout.write('PORTAL_TEST_READY ' + JSON.stringify({ url }) + '\n');
    for await (const _ of process.stdin) break;
  } finally { await ctx.fiber.dispose(); }
}
