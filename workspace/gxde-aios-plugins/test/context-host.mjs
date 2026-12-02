// Shared only by the disposable context/compaction host tests. Never point this at an existing profile.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdir, readFile, readdir, stat, writeFile } from 'node:fs/promises';
import { join, resolve, sep } from 'node:path';
import net from 'node:net';
import dns from 'node:dns';
import dgram from 'node:dgram';
import childProcess from 'node:child_process';
import { syncBuiltinESMExports } from 'node:module';

let ownedHome;
export async function contextHome(mode = 'new') {
  assert.equal(process.version, 'v24.12.0', 'Use the pinned testNode launcher');
  const home = process.cwd();
  assert.ok(resolve(process.env.HOME) === home && resolve(process.env.DSH_HOME) === join(home, 'dsh') &&
    resolve(process.env.DSH_AGENTS_HOME) === join(home, 'agents'), 'An isolated environment is required');
  assert.ok(['new', 'restartable', 'reopen'].includes(mode));
  if (mode !== 'reopen') assert.deepEqual(await readdir(home), [], 'Expected an empty private HOME');
  if (mode !== 'new') {
    // Attest a previously empty test-owned directory, not session identity or lineage.
    const root = await stat(home, {bigint:true});
    if (process.platform !== 'win32') assert.ok(root.uid === BigInt(process.getuid()) && (root.mode & 0o077n) === 0n);
    const ownerFile = join(home, '.context-host-owner'), owner = 'context-host-v1:' + root.dev + ':' + root.ino;
    if (mode === 'reopen') assert.ok(await readFile(ownerFile, 'utf8') === owner, 'Refusing an unrecognized private profile');
    else await writeFile(ownerFile, owner, {flag:'wx', mode:0o600});
  }
  process.umask(0o077);
  for (const [key, name] of Object.entries({ XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data',
    XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp' })) {
    process.env[key] = join(home, name);
    if (mode !== 'reopen') await mkdir(process.env[key], {mode: 0o700});
  }
  process.env.CHOKIDAR_USEPOLLING = 'true'; process.env.DSH_TELEMETRY_DISABLED = '1'; process.env.OTEL_SDK_DISABLED = 'true';
  const workspace = join(home, 'workspace');
  if (mode !== 'reopen') await Promise.all([process.env.DSH_HOME, process.env.DSH_AGENTS_HOME, workspace].map(p => mkdir(p, {mode: 0o700})));
  ownedHome = home; return {home, workspace};
}

function networkBoundary(initial, allowChild) {
  const allowed = new Set(), restorers = [], network = {blocked: 0};
  const add = value => {
    const url = new URL(value);
    assert.ok(url.protocol === 'http:' && url.hostname === '127.0.0.1' && Number(url.port) > 0 && !url.username && !url.password,
      'Fixtures require explicit private loopback listeners');
    allowed.add(url.origin);
  };
  initial.forEach(add);
  function replace(obj, key, fn) {
    const original = obj[key]; restorers.push(() => { obj[key] = original; }); obj[key] = fn(original);
  }
  function deny(kind) {
    const error = new Error('Context fixture denied a non-fixture operation'); network.blocked++;
    const owner = /\/node_modules\/@deepseek-ai\/(dsh-[a-z0-9-]+)\/lib\/[^:\n]+:(\d+):\d+/.exec(error.stack ?? '');
    network.firstDenied ??= kind + (owner ? '_' + owner[1] + '_' + owner[2] : '');
    throw error;
  }
  replace(globalThis, 'fetch', original => function(input, init) {
    const url = new URL(input instanceof Request ? input.url : input);
    if (!allowed.has(url.origin) || url.username || url.password) return deny('fetch');
    return original(input, init);
  });
  replace(net.Socket.prototype, 'connect', original => function(...args) {
    const option = Array.isArray(args[0]) ? args[0][0] : args[0];
    const {host, port, path} = typeof option === 'object' && option !== null ? option : {host: args[1], port: option};
    if (path || host !== '127.0.0.1' || !allowed.has('http://127.0.0.1:' + port)) return deny('socket');
    return original.apply(this, args);
  });
  for (const resolver of [dns, dns.promises]) {
    replace(resolver, 'lookup', original => function(host, ...args) {
      if (host !== '127.0.0.1') return deny('dns'); return original.call(this, host, ...args);
    });
    for (const key of Object.keys(resolver).filter(key => key.startsWith('resolve') || key === 'reverse')) replace(resolver, key, () => () => deny('dns'));
  }
  for (const key of ['connect', 'send']) replace(dgram.Socket.prototype, key, () => () => deny('udp'));
  for (const key of ['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) replace(childProcess, key, original => function(...args) {
    if (allowChild?.(key, ...args) !== true) return deny(key);
    return Reflect.apply(original, this, args);
  });
  syncBuiltinESMExports();
  return {add, network, restore() { for (const undo of restorers.reverse()) undo(); syncBuiltinESMExports(); }};
}

export async function startContextHost({home, workspace, patches = [], workspaceConfig = {}, allowedOrigins = [], allowChild}) {
  assert.ok(ownedHome && home === ownedHome && workspace === join(home, 'workspace'), 'Use contextHome before booting a disposable host');
  const fence = networkBoundary(allowedOrigins, allowChild); let host;
  const close = async () => { try { await host?.shutdown.shutdown(0); } finally { fence.restore(); } };
  try {
    const [{loadLayeredEnv}, {prepareProfile, runProfile}] = await Promise.all([
      import('@deepseek-ai/dsh-app-boot'), import('@deepseek-ai/dsh/profile-boot')]);
    const profile = prepareProfile('web');
    assert.ok(profile.patchPath.startsWith(join(home, 'dsh') + sep));
    const id = 'gxde-plugin-workspace';
    if (!profile.patches.some(row => row.insert?.some(entry => entry.id === id))) {
      // This same canonical entry name must round-trip through the native writable Settings editor.
      await writeFile(profile.patchPath, JSON.stringify([...profile.patches,
        {insert: [{id, name: import.meta.resolve(id), config: workspaceConfig}]}]), {mode: 0o600});
    }
    const disabled = ['session-title-llm','llm-deepseek','llm-deepseek-account','web-search-deepseek','web-deepseek-api',
      'web-fetch-http','session-telemetry-otel','desktop-product-telemetry','product-analytics',
      'workspace-changes','tool-working-directory','directory-picker','open-in-app','ui-sidebar-browser','preset-minimal','preset-ptc','preset-cordis'];
    const overlay = join(home, 'test-' + randomUUID() + '.patch.json');
    await writeFile(overlay, JSON.stringify([...disabled.map(id => ({id, disabled: true})),
      {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
      {id: 'session-controller', config: {nativeOpen: false}}, ...patches]), {flag: 'wx', mode: 0o600});
    host = await runProfile({profile:'web', environment:loadLayeredEnv('gxde-context-test'), patchFiles:[overlay],
      args:['--no-open','--host','127.0.0.1','--port','0']});
    const {ctx} = host;
    assert.ok(ctx.gxdeWorkspace && ctx.settings.writable, 'Expected the installed workspace plugin and writable native profile');
    const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl())); fence.add(url);
    const login = await fetch(url, {redirect:'manual', signal:AbortSignal.timeout(5000)});
    const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
    assert.ok([302,303].includes(login.status) && cookie, 'Native loopback login did not establish a cookie');
    await login.body?.cancel();
    async function rpcFrame(method, args = {}) {
      assert.match(method, /^[a-zA-Z][a-zA-Z0-9-]*\/[a-zA-Z][a-zA-Z0-9-]*$/);
      const rpcId = randomUUID();
      const res = await fetch(new URL('/api/' + method, url.origin), {method:'POST', redirect:'error', signal:AbortSignal.timeout(8000),
        headers:{cookie, 'content-type':'application/json'}, body:JSON.stringify({type:'client-request', method, rpcId, payload:{args}})});
      assert.equal(res.status, 200); const frame = await res.json();
      assert.ok(frame.type === 'server-response' && frame.rpcId === rpcId, 'Native control response not correlated');
      return frame;
    }
    async function rpc(method, args = {}) {
      const frame = await rpcFrame(method, args);
      if (!frame.result.ok) throw Object.assign(new Error('Native controller refused ' + method), {code:frame.result.error?.code});
      return frame.result.value;
    }
    return {ctx, rpc, rpcFrame, shutdown:host.shutdown, close, network:fence.network};
  } catch (error) { await close(); throw error; }
}
