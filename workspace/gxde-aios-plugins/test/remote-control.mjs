import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { setTimeout } from 'node:timers/promises';

// Real native loopback protocol only. Never substitute a pairing or registry response.
export async function remoteControl(origin, cookie, method, payload = {}) {
  const rpcId = randomUUID();
  const response = await fetch(new URL('/ds-harness-remote/' + method, origin), {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...(cookie ? { cookie } : {}) },
    body: JSON.stringify({ type: 'client-request', rpcId, method, payload }),
  });
  if (response.status !== 200) return { status: response.status, allow: response.headers.get('allow') };
  const message = await response.json();
  assert.equal(message.type, 'server-response');
  assert.equal(message.rpcId, rpcId);
  return { status: response.status, result: message.result };
}

export async function remoteValue(origin, cookie, method, payload = {}) {
  const response = await remoteControl(origin, cookie, method, payload);
  assert.equal(response.status, 200, 'Native Remote control must be reachable');
  assert.equal(response.result?.ok, true, 'Native Remote control must report actual success: ' + method);
  return response.result.value;
}

export async function verifyUnconfiguredRemote(origin, cookie) {
  const deadline = Date.now() + 5000;
  let response;
  do {
    response = await remoteControl(origin, cookie, 'status');
    if (response.status === 200 && response.result?.ok && response.result.value.hostAuthorizationAvailable
      && typeof response.result.value.host?.deviceId === 'string') break;
    const resourceFallback = response.status === 405 && response.allow === 'GET, HEAD';
    assert.ok(response.status === 404 || response.status === 200 || resourceFallback,
      'Native control admission failed: HTTP ' + response.status);
    assert.equal(response.result?.value?.startupError, undefined, 'Native Remote startup failed');
    await setTimeout(25);
  } while (Date.now() < deadline);
  assert.equal(response.status, 200, 'Native Remote control did not become ready');
  assert.equal(response.result?.ok, true);
  const status = response.result.value;
  assert.equal(status.hostAuthorizationAvailable, true, 'The real native Host must be running');
  assert.equal(typeof status.host.deviceId, 'string', 'Native startup must create or reuse its real device identity');
  assert.equal(status.host.configured, false);
  assert.equal(status.host.online, false);
  assert.equal(status.host.authorized, false);
  assert.deepEqual(status.host.connectedClients, []);
  for (const method of ['status', 'settings.get', 'settings.appearance.set',
    'host.pairing.status', 'host.pairing.start', 'host.pairing.confirm', 'host.pairing.cancel']) {
    assert.equal((await remoteControl(origin, undefined, method)).status, 401, method + ' requires native authentication');
  }
  const wrongCookie = cookie.slice(0, cookie.indexOf('=') + 1) + randomUUID();
  assert.equal((await remoteControl(origin, wrongCookie, 'status')).status, 401);
  const settings = await remoteValue(origin, cookie, 'settings.get');
  assert.equal(settings.writable, true, 'The native settings editor must remain available');
  assert.equal(settings.startupError, undefined);
  assert.equal(settings.config.role, 'host');
  assert.equal(settings.config.serverUrl, undefined, 'A fresh install must not select a hosted Remote server');
  for (const name of ['terminal', 'remoteTools', 'hostControl', 'codex', 'cursor', 'acp']) {
    assert.equal(settings.config[name]?.enabled, false, name + ' requires explicit opt-in');
  }
  for (const action of ['status', 'start', 'confirm', 'cancel']) {
    const response = await remoteControl(origin, cookie, 'host.pairing.' + action);
    assert.equal(response.status, 200, 'Native pairing control must exist');
    assert.equal(response.result?.ok, false, 'Unconfigured pairing must not fabricate success');
    assert.equal(response.result.error.details.remoteCode, 'SERVER_NOT_CONFIGURED');
  }
  return settings;
}
