// Private acceptance host: stock DSH boot, real Portal, observation only by default.
// Opt-in receipt scenes withhold only the armed native response, never the service operation.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile, readlink, realpath, stat, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const mode = process.argv[2];
const removeAckScene = ['remove-ack-normal', 'remove-ack-lost'].includes(process.env.W7_PORTAL_SCENE)
  ? process.env.W7_PORTAL_SCENE : process.env.W7_PORTAL_SCENE === 'copy-feedback-reconcile' ? 'remove-ack-lost' : null;
const saveAckScene = /^save-ack-(text|result)-(normal|local|refused|lost)$/.test(process.env.W7_PORTAL_SCENE ?? '')
  ? process.env.W7_PORTAL_SCENE : null;
const copyResetScene = process.env.W7_PORTAL_SCENE === 'copy-feedback-reset';
const enableVoice = process.env.W7_PORTAL_SCENE === 'voice-bundle-enable';
const voiceScene = enableVoice || process.env.W7_PORTAL_SCENE === 'voice-bundle';
const voiceBundle = '@deepseek-ai/dsh-experimental-voice-input-bundle';
const state = '/mnt/profile/host';
const route = '/api/gxde-portal/v1/staging';
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const stdout = process.stdout.write.bind(process.stdout);
const emit = value => stdout(JSON.stringify(value) + '\n');
const diagnostics = { chunks: 0, bytes: 0 };
// Native boot diagnostics can contain a launch capability. Never persist them.
const suppress = (chunk, encoding, callback) => {
  diagnostics.chunks++;
  diagnostics.bytes += Buffer.byteLength(chunk, typeof encoding === 'string' ? encoding : undefined);
  if (typeof encoding === 'function') encoding();
  else if (typeof callback === 'function') callback();
  return true;
};
process.stdout.write = suppress;
process.stderr.write = suppress;
let host, input, readerCookie, origin, removeAck, saveAck, pinReset;
const requests = [];
let modelRequests = 0;
let promptRequests = 0;
const disposers = [];
let closed = false;

async function attest() {
  assert.ok(mode === 'present' || mode === 'absent', 'unsupported private host mode');
  if (removeAckScene) assert.equal(mode, 'present', 'remove acknowledgment requires the real Portal');
  if (copyResetScene) assert.equal(mode, 'present', 'pin reset requires the real Portal');
  assert.equal(process.env.HOME, '/mnt/profile/home');
  assert.equal(process.env.DSH_HOME, '/mnt/profile/dsh');
  assert.equal(process.env.DSH_AGENTS_HOME, '/mnt/profile/agents');
  assert.equal(process.env.GXDE_DSH_NODE, '/mnt/runtime/node_modules/node/bin/node');
  assert.equal(process.env.GXDE_DSH_CLI, '/mnt/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js');
  assert.equal(process.version, 'v24.12.0', 'use the pinned installed DSH Node');
  for (const kind of ['net', 'mnt', 'pid']) {
    assert.ok(process.env[`W3_OUTER_${kind.toUpperCase()}`]);
    assert.notEqual(await readlink(`/proc/self/ns/${kind}`), process.env[`W3_OUTER_${kind.toUpperCase()}`]);
  }
  for (const path of [state, process.env.DSH_HOME, process.env.HOME]) {
    assert.equal(await realpath(path), path);
    const info = await stat(path);
    assert.ok(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077));
  }
}

function snapshot() {
  const portal = host.ctx.get('gxdePortal');
  assert.equal(Boolean(portal), mode === 'present', 'actual Cordis provision differs from requested mode');
  if (!portal) return { snapshot: null, originals: [] };
  const scope = { hostId: portal.hostId, workspaceId: null, sessionId: null };
  const view = portal.snapshot(scope);
  const originals = view.items.filter(item => item.blob).map(item => {
    const bytes = portal.readBytes(scope, item.id);
    const observed = { itemId: item.id, sha256: sha256(bytes), byteLength: bytes.byteLength };
    assert.equal(observed.sha256, item.blob.sha256, 'service original hash differs');
    assert.equal(observed.byteLength, item.blob.byteLength, 'service original length differs');
    return observed;
  });
  return { snapshot: view, originals };
}

async function routeSnapshot() {
  const response = await fetch(origin + route, {
    headers: { Cookie: readerCookie, 'x-gxde-w3-observer': 'read-only' },
    redirect: 'manual', signal: AbortSignal.timeout(5000),
  });
  const raw = new Uint8Array(await response.arrayBuffer());
  assert.ok(raw.byteLength <= 1024 * 1024, 'unbounded private snapshot response');
  let body = null;
  try { body = JSON.parse(new TextDecoder().decode(raw)); } catch { /* Native absent-route HTML is not a snapshot. */ }
  return { status: response.status, body, byteLength: raw.byteLength, sha256: sha256(raw) };
}

async function observe(phase) {
  assert.match(phase, /^[a-z0-9-]{1,80}$/);
  assert.equal(modelRequests, 0, 'Portal-only journey prepared a model request');
  assert.ok(!requests.some(row => row.path === '/api/session/prompt'), 'Portal-only journey submitted a prompt');
  assert.equal(promptRequests, 0, 'Portal-only journey submitted a prompt');
  const service = snapshot();
  const carrier = await routeSnapshot();
  if (mode === 'present') {
    assert.equal(carrier.status, 200, 'real Portal carrier was not available');
    assert.equal(carrier.body?.ok, true, 'real Portal carrier refused a snapshot');
    assert.deepEqual(carrier.body.snapshot, service.snapshot, 'carrier differs from the actual Cordis service');
  } else {
    assert.notEqual(carrier.body?.ok, true, 'missing Portal service reported success');
  }
  return { ok: true, phase, mode, pid: process.pid, ...service, carrier,
    ...(voiceScene && !enableVoice && { voice: await voiceState() }),
    modelRequests, requests: requests.map(row => ({ ...row })), diagnostics: { ...diagnostics },
    ...(removeAck && { removeAck: removeAck.evidence() }), ...(saveAck && { saveAck: saveAck.evidence() }),
    ...(pinReset && { pinReset: pinReset.evidence() }) };
}

// Inspect only the installed registry. Never prepare a model or submit audio.
async function voiceState() {
  const { ctx } = host;
  const bundle = (await ctx.get('pluginManager').listBundles()).find(row => row.name === voiceBundle);
  assert.ok(bundle?.enabled && bundle.official && bundle.availability === 'installation' && !bundle.error);
  assert.ok(ctx.get('profileContext').startedBundles.includes(voiceBundle));
  const speech = ctx.get('speechController');
  for await (const state of speech.follow(AbortSignal.timeout(5000))) {
    const selected = state.selection.providerId;
    assert.equal(selected, 'sensevoice-local');
    const provider = state.providers.find(p => p.id === selected);
    assert.equal(provider.location, 'host-local');
    if (provider.preparation.phase === 'checking') continue;
    assert.equal(provider.preparation.phase, 'unprepared');
    return { bundle: bundle.name, version: bundle.version, enabled: bundle.enabled,
      selected, location: provider.location, phase: provider.preparation.phase };
  }
  assert.fail('Speech readiness observation ended without a snapshot');
}

async function boot() {
  await attest();
  const packages = createRequire(pathToFileURL(process.env.GXDE_DSH_CLI));
  const load = id => import(pathToFileURL(packages.resolve(id)).href);
  const [{ runProfile }, { loadLayeredEnv, loadOverlayPatches }] = await Promise.all([
    load('@deepseek-ai/dsh/profile-boot'), load('@deepseek-ai/dsh-app-boot'),
  ]);
  // Reuse the workspace package's stock local layer, not a replacement host.
  const workspace = voiceScene ? [] : loadOverlayPatches('dsh', packages.resolve('gxde-plugin-workspace/cordis.patch.yml'));
  for (const patch of workspace) for (const row of patch.insert ?? []) row.name = packages.resolve(row.name);
  const portalEntry = packages.resolve('gxde-plugin-portal');
  const bridgeEntry = packages.resolve('dsh-go-bridge');
  const disabled = ['hmr', 'session-title-llm', 'llm-pi-ai', 'llm-deepseek', 'llm-deepseek-account',
    'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
    'desktop-product-telemetry', 'product-analytics', 'tool-working-directory', 'directory-picker',
    'open-in-app', 'ui-sidebar-browser'];
  const patches = [...workspace, ...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: 'sandbox-policy', config: { mode: 'read-only', workspaceRoot: state } },
    ...(voiceScene ? [{ id: 'gxde-modelscope', disabled: true }, { id: 'ds-harness-remote', disabled: true }]
      : [{ insert: [{ id: 'dsh-go-bridge', name: bridgeEntry },
        ...(mode === 'present' ? [{ id: 'gxde-plugin-portal', name: portalEntry }] : [])] }]),
  ];
  const overlay = join(state, 'private.patch.json');
  await writeFile(overlay, JSON.stringify(patches), { mode: 0o600 });
  process.chdir(state);
  if (voiceScene) {
    assert.equal(mode, 'present');
    const { startHost } = await import('file:///mnt/runtime/scripts/start-host.mjs');
    host = await startHost({ patchFiles: [overlay], args: ['--port', '0'] });
  } else {
    host = await runProfile({ profile: 'web', environment: loadLayeredEnv('w3-portal-window-single-writer'),
      patchFiles: [overlay], args: ['--no-open', '--host', '127.0.0.1', '--port', '0'] });
  }
  const { ctx } = host;
  let activation;
  if (enableVoice) {
    const change = await ctx.get('pluginManager').setBundleEnabled(voiceBundle, true);
    assert.ok(change.changed && !change.error && ['applied', 'restart-required'].includes(change.application));
    activation = { bundle: voiceBundle, changed: change.changed, application: change.application };
  }
  if (removeAckScene) {
    const { RemoveAckWitness } = await import('./portal-remove-ack-witness.mjs');
    removeAck = new RemoveAckWitness({ scene: removeAckScene,
      portal: ctx.get('gxdePortal'), requests, onFailure: () => { process.exitCode = 1; } });
  }
  if (saveAckScene) {
    const { SaveAckWitness } = await import('./portal-save-ack-witness.mjs');
    saveAck = new SaveAckWitness({ scene: saveAckScene,
      portal: ctx.get('gxdePortal'), requests, onFailure: () => { process.exitCode = 1; } });
  }
  if (copyResetScene) {
    const { PinResetWitness } = await import('./portal-copy-feedback-witness.mjs');
    pinReset = new PinResetWitness({ portal: ctx.get('gxdePortal'), requests,
      onFailure: () => { process.exitCode = 1; } });
  }
  disposers.push(ctx.on('llm-pi-ai/request-headers', (_request, _headers, next) => {
    modelRequests++;
    return next();
  }));
  // The default observer remains passive. The opt-in witness tees only staging
  // metadata and gates the one armed response, never replacing a stock handler.
  disposers.push(ctx.on('connection/request', (req, res, next) => {
    const pathname = new URL(req.url, 'http://127.0.0.1').pathname;
    if (!pathname.startsWith('/api/')) return next();
    if (pathname === '/api/session/prompt') promptRequests++;
    if (removeAck) return removeAck.request(req, res, next);
    if (saveAck) return saveAck.request(req, res, next);
    if (pinReset) return pinReset.request(req, res, next);
    assert.ok(requests.length < 2000, 'unexpectedly many private API requests');
    const row = { order: requests.length + 1, at: Date.now(), method: req.method, path: pathname,
      source: req.headers['x-gxde-w3-observer'] === 'read-only' ? 'observer' : 'qt' };
    requests.push(row);
    res.once('finish', () => { row.status = res.statusCode; row.finishedAt = Date.now(); });
    res.once('close', () => { if (!res.writableFinished) row.aborted = true; });
    return next();
  }));
  const advertised = new URL(ctx.get('webApp').getAdvertisedUrl());
  assert.equal(advertised.protocol, 'http:');
  assert.equal(advertised.hostname, '127.0.0.1');
  assert.ok(advertised.port);
  origin = advertised.origin;
  const response = await fetch(ctx.get('connection').authenticatedUrl(origin + '/'), {
    redirect: 'manual', signal: AbortSignal.timeout(5000),
  });
  assert.ok([302, 303].includes(response.status), 'native launch exchange failed');
  readerCookie = response.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  await response.arrayBuffer();
  assert.ok(readerCookie, 'native signed authentication cookie missing');
  const initial = await observe('host-ready');
  const dshPackage = JSON.parse(await readFile(join(dirname(dirname(process.env.GXDE_DSH_CLI)), 'package.json'), 'utf8'));
  // The capability travels only in this private pipe; the driver strips it before recording.
  return { ...initial, ready: true, launchUrl: ctx.get('connection').authenticatedUrl(origin + '/'), origin,
    ...(activation && { activation }),
    runtime: { node: process.version, dsh: dshPackage.version,
      ...(voiceScene && { hostEntrySha256: sha256(await readFile('/mnt/runtime/scripts/start-host.mjs')) }),
      portalEntry, portalEntrySha256: sha256(await readFile(portalEntry)),
      bridgeEntry, bridgeEntrySha256: sha256(await readFile(bridgeEntry)) } };
}

async function close() {
  if (closed) return;
  closed = true;
  for (const dispose of disposers.splice(0)) dispose();
  removeAck?.dispose();
  saveAck?.dispose();
  pinReset?.dispose();
  if (host) await host.shutdown.shutdown(Number(process.exitCode ?? 0));
}

try {
  emit(await boot());
  input = createInterface({ input: process.stdin, crlfDelay: Infinity });
  let quit = false;
  for await (const line of input) {
    let command;
    try {
      assert.ok(line.length <= 1024, 'bounded private controller input required');
      command = JSON.parse(line);
      if (command.op === 'observe') emit(await observe(command.phase));
      else if (removeAck && command.op === 'arm-remove') emit(removeAck.arm(command));
      else if (removeAck && command.op === 'held-remove') emit(await removeAck.held());
      else if (removeAck && command.op === 'drop-remove') emit(await removeAck.drop());
      else if (saveAck && command.op === 'arm-save') emit(saveAck.arm(command));
      else if (saveAck && command.op === 'held-save') emit(await saveAck.held());
      else if (saveAck && command.op === 'drop-save') emit(await saveAck.drop());
      else if (pinReset && command.op === 'arm-pin') emit(pinReset.arm(command));
      else if (pinReset && command.op === 'held-pin') emit(await pinReset.held());
      else if (pinReset && command.op === 'expect-pin-reset') emit(await pinReset.expectReset());
      else if (pinReset && command.op === 'pin-reset') emit(await pinReset.reset());
      else if (command.op === 'quit') {
        const final = await observe('host-stop');
        await close();
        emit({ ...final, bye: true });
        quit = true;
        break;
      } else assert.fail('unsupported read-only controller operation');
    } catch (error) {
      if ((!removeAck && !saveAck && !pinReset) || command?.op === 'quit') throw error;
      // Failed or timed-out gates must still permit observation and orderly quit.
      // Never echo input, native errors, capabilities, or filesystem paths.
      process.exitCode = 1;
      emit({ ok: false, error: pinReset ? 'PRIVATE_PIN_CONTROL_FAILURE'
        : saveAck ? 'PRIVATE_SAVE_CONTROL_FAILURE' : 'PRIVATE_REMOVE_CONTROL_FAILURE',
        ...(removeAck && { removeAck: removeAck.evidence() }), ...(saveAck && { saveAck: saveAck.evidence() }),
        ...(pinReset && { pinReset: pinReset.evidence() }),
        requests: requests.map(row => ({ ...row })) });
    }
  }
  assert.ok(quit, 'controller input ended without orderly shutdown');
} catch (error) {
  // Error messages/stacks from native code can contain bearer links. Fixed tags only.
  emit({ ok: false, error: 'PRIVATE_HOST_FAILURE', name: error?.name === 'AssertionError' ? 'AssertionError' : 'Error' });
  process.exitCode = 1;
} finally {
  input?.close();
  process.stdin.pause();
  try { await close(); }
  catch { emit({ ok: false, error: 'PRIVATE_HOST_SHUTDOWN_FAILURE' }); process.exitCode = 1; }
}
