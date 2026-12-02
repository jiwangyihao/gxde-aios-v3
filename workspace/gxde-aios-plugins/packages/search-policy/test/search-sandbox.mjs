// Only for isolated pinned-Node test processes. Production has no transport redirect or environment override.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { join, resolve, sep } from 'node:path';
import http from 'node:http';
import https from 'node:https';
import http2 from 'node:http2';
import net from 'node:net';
import tls from 'node:tls';
import dns from 'node:dns';
import dgram from 'node:dgram';
import childProcess from 'node:child_process';
import { syncBuiltinESMExports } from 'node:module';

export async function isolateSearchHome() {
  assert.equal(process.version, 'v24.12.0', 'Use test/isolated-node.ts and the pinned Node');
  process.umask(0o077);
  const home = process.cwd(), workspace = join(home, 'workspace');
  assert.equal(resolve(process.env.HOME), home);
  assert.equal(resolve(process.env.DSH_HOME), join(home, 'dsh'));
  assert.deepEqual(await readdir(home), [], 'The host requires a pre-cleared private HOME');
  for (const [name, directory] of Object.entries({ XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache',
    XDG_DATA_HOME: 'data', XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp' })) {
    process.env[name] = join(home, directory);
    await mkdir(process.env[name], { mode: 0o700 });
  }
  await mkdir(process.env.DSH_HOME, { mode: 0o700 });
  await mkdir(workspace, { mode: 0o700 });
  process.env.DSH_TELEMETRY_DISABLED = '1'; process.env.OTEL_SDK_DISABLED = 'true'; process.env.TZ = 'UTC';
  return { home, workspace };
}

export async function closeSearchServer(server) {
  if (!server.listening) return;
  const closed = once(server, 'close');
  server.close(); server.closeAllConnections();
  await closed;
}

/** mapURL must recognize a complete URL, returning a URL on the one owned receiver. Never resolve a provider hostname. */
export function installSearchFence(origin, resultOrigin, mapURL, onFailure) {
  const local = new URL(origin), trap = new URL(resultOrigin), restores = [];
  assert.equal(local.hostname, '127.0.0.1'); assert.equal(trap.hostname, '127.0.0.1'); assert.notEqual(local.port, trap.port);
  const transport = { fetchCalls: 0, socketConnections: 0, blockedCalls: 0, resultLinkAttempts: 0, subprocessAttempts: 0 };
  function replace(object, name, replacement) {
    const previous = object[name]; object[name] = replacement;
    restores.push(() => { object[name] = previous; });
  }
  const forbidden = (kind, destination) => {
    transport.blockedCalls++;
    if (String(destination).includes(resultOrigin) || Number(destination) === Number(trap.port)) transport.resultLinkAttempts++;
    if (kind === 'subprocess') transport.subprocessAttempts++;
    const error = new Error('Search host refused an unapproved ' + kind + ' attempt');
    onFailure(error); throw error;
  };
  const nativeFetch = globalThis.fetch;
  replace(globalThis, 'fetch', (input, init) => {
    transport.fetchCalls++;
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input?.url;
    const destination = mapURL(url);
    if (!destination || new URL(destination).origin !== origin) return forbidden('fetch', url);
    assert.equal(init?.method, 'POST'); assert.equal(init.redirect, 'error'); assert.equal(init.credentials, 'omit');
    assert.ok(init.signal instanceof AbortSignal);
    return nativeFetch(destination, init);
  });
  const nativeConnect = net.Socket.prototype.connect;
  replace(net.Socket.prototype, 'connect', function (...args) {
    const first = Array.isArray(args[0]) ? args[0][0] : args[0];
    const options = typeof first === 'object' && first !== null ? first : { port: first, host: args[1] };
    if (options.path || options.host !== '127.0.0.1' || Number(options.port) !== Number(local.port)) {
      return forbidden('socket', options.port ?? options.path ?? options.host);
    }
    transport.socketConnections++;
    return nativeConnect.apply(this, args);
  });
  // listen() may call lookup for the literal bind address; this does not resolve a remote name.
  for (const resolver of [dns, dns.promises]) {
    const original = resolver.lookup;
    replace(resolver, 'lookup', function (hostname, ...args) {
      if (hostname !== '127.0.0.1') return forbidden('DNS', hostname);
      return original.call(this, hostname, ...args);
    });
  }
  for (const [object, names, kind] of [
    [http, ['request', 'get'], 'HTTP client'], [https, ['request', 'get'], 'HTTPS client'],
    [tls, ['connect'], 'TLS'], [http2, ['connect'], 'HTTP/2'],
    [dns, ['resolve', 'resolve4', 'resolve6', 'reverse'], 'DNS'], [dns.promises, ['resolve', 'resolve4', 'resolve6', 'reverse'], 'DNS'],
    [dgram.Socket.prototype, ['send', 'connect'], 'UDP'], [childProcess, ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork'], 'subprocess'],
  ]) for (const name of names) replace(object, name, (...args) => forbidden(kind, args[0]));
  replace(globalThis, 'WebSocket', class { constructor(url) { forbidden('WebSocket', url); } });
  syncBuiltinESMExports();
  return { transport, restore() { for (const restore of restores.reverse()) restore(); syncBuiltinESMExports(); } };
}

/** Load the installed DSH only after the private environment and socket fence exist. No LLM, fetch, or browser. */
export async function bootSearchHost(home, workspace, privateRoute, { searchConfig } = {}) {
  const [{ loadLayeredEnv }, { runProfile, prepareProfile }, { WebRuntime, WebError }, { Session }, plugin, webTool] = await Promise.all([
    import('@deepseek-ai/dsh-app-boot'), import('@deepseek-ai/dsh/profile-boot'), import('@deepseek-ai/dsh-web'),
    import('@deepseek-ai/dsh-session'), import('gxde-plugin-search-policy'), import('@deepseek-ai/dsh-tool-web'),
  ]);
  const versions = {};
  for (const specifier of ['@deepseek-ai/dsh/profile-boot', '@deepseek-ai/dsh-web']) {
    versions[specifier] = JSON.parse(await readFile(new URL('../package.json', import.meta.resolve(specifier)), 'utf8')).version;
    assert.equal(versions[specifier], '0.2.2-rc.1');
  }
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis'];
  if (searchConfig !== undefined) {
    // Keep the native HMR service active even on CI hosts with no inotify slots left.
    process.env.CHOKIDAR_USEPOLLING = 'true';
    // Install into the user's editable profile layer. A --patch override would silently defeat Settings writes.
    const profile = prepareProfile('web');
    assert.ok(profile.patchPath.startsWith(join(home, 'dsh') + sep));
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches, { insert: [{ id: plugin.name,
      name: import.meta.resolve('gxde-plugin-search-policy'), config: searchConfig }] }]), { mode: 0o600 });
  }
  const overlay = join(home, 'search-host.patch.json');
  await writeFile(overlay, JSON.stringify([
    ...disabled.map(id => ({ id, disabled: true })),
    { id: 'web', config: { searchProvider: plugin.providerId } },
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: 'sandbox-policy', config: { mode: 'workspace-write', workspaceRoot: workspace } },
    { id: 'agent-default-model', config: privateRoute },
    { id: 'preset-standard', config: { id: 'standard', name: 'Search host without model turns', plugins: [
      { id: 'persona', name: '@deepseek-ai/dsh-persona', config: { prefix: 'Local search host fixture.', complete: true, includeRuntimeContext: false } },
    ] } },
  ]), { flag: 'wx', mode: 0o600 });
  const host = await runProfile({ profile: 'web', environment: loadLayeredEnv('gxde-search-host'), patchFiles: [overlay],
    args: ['--no-open', '--host', '127.0.0.1', '--port', '0'] });
  return { host, versions, plugin, webTool, WebRuntime, WebError, Session };
}
