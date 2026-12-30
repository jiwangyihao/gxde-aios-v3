// Pinned test Node, official apps/server build, disposable Host and two real relay clients.
import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { Console } from 'node:console';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';
import { contextHome } from './context-host.mjs';
import { remoteControl, remoteValue, verifyUnconfiguredRemote } from './remote-control.mjs';

const selectedName = 'GXDE Phone A', retainedName = 'GXDE Phone B';
const revoke = 'host.device.revoke';

async function until(read, ready, label, timeout = 10000) {
  const deadline = Date.now() + timeout;
  do {
    const value = await read();
    if (ready(value)) return value;
    await delay(50);
  } while (Date.now() < deadline);
  throw new Error('Timed out: ' + label);
}

async function generation({ serverUrl, login, previous, handoff }) {
  const { home } = await contextHome(previous ? 'reopen' : 'restartable');
  process.env.M9_TEST_HOME = home;
  process.env.XDG_STATE_HOME = join(home, 'state');
  await mkdir(process.env.XDG_STATE_HOME, { recursive: true });
  const { startHost } = await import('../scripts/start-host.mjs');
  const { ClientModeRuntime, ClientServerApi, IdentityStore, ServerCredentialStore, resolveConfig } = await import('ds-harness-remote');
  const overlay = join(home, 'web.patch.json');
  await writeFile(overlay, JSON.stringify([
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]));
  const { ctx, shutdown } = await startHost({ patchFiles: [overlay], args: ['--port', '0'] });
  const clients = [], links = [];
  let published = false;
  try {
    const origin = ctx.get('webApp').getAdvertisedUrl();
    const launchUrl = ctx.get('connection').authenticatedUrl(origin);
    const auth = await fetch(launchUrl, { redirect: 'manual' });
    const cookie = auth.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
    assert.ok(cookie);
    const status = async () => (await remoteControl(origin, cookie, 'status')).result?.value?.host;
    if (!previous) {
      await verifyUnconfiguredRemote(origin, cookie);
      await remoteValue(origin, cookie, 'settings.server.set', { serverUrl });
      await remoteValue(origin, cookie, 'host.account.login', login);
    }
    const host = await until(status, value => value?.online, 'authorized host');
    assert.equal(host.deviceRevocationAvailable, true);
    assert.equal(host.authorized, true);
    const connect = async runtime => {
      const link = await runtime.connect(host.deviceId, AbortSignal.timeout(10000));
      links.push(link.client);
      assert.ok(link.client.getStats().connected);
      return link.client;
    };
    async function client(deviceName) {
      const identities = new IdentityStore({ directory: join(home, deviceName), role: 'client' });
      const config = resolveConfig({ serverUrl, deviceName, forceRelay: true });
      const api = new ClientServerApi(serverUrl, new ServerCredentialStore(identities.directory), fetch, config.httpServerAllowlist);
      const runtime = new ClientModeRuntime(config, identities, api, ctx.get('typertGateway'), new Console(process.stderr));
      clients.push(runtime);
      await runtime.start();
      if (!previous) await runtime.authorizeClientWithAccount(login.email, login.password);
      const { deviceId, publicKey } = identities.current();
      return { runtime, deviceId, fingerprint: createHash('sha256').update(Buffer.from(publicKey, 'base64url')).digest('hex') };
    }
    const a = await client(selectedName), b = await client(retainedName);
    const identity = { host: host.deviceId, selected: a.deviceId, retained: b.deviceId };
    const payload = { deviceId: a.deviceId, fingerprint: a.fingerprint };
    const expectError = async (body, code) => {
      const { result } = await remoteControl(origin, cookie, revoke, body);
      assert.equal(result?.ok, false);
      assert.equal(result.error.details.remoteCode, code);
    };
    const survivor = await connect(b.runtime);
    if (!previous) {
      const removed = await connect(a.runtime);
      const both = await status();
      for (const peer of [a, b]) {
        const row = both.trustedDevices.find(device => device.deviceId === peer.deviceId);
        assert.equal(row.fingerprint, peer.fingerprint);
        assert.equal(row.online, true);
        assert.equal(row.mode, 'Relay');
      }
      assert.equal((await remoteControl(origin, undefined, revoke, payload)).status, 401);
      await assert.rejects(survivor.rpc(revoke, payload, AbortSignal.timeout(3000)), { code: 'METHOD_NOT_FOUND' });
      await expectError({ ...payload, extra: true }, 'INVALID_MESSAGE');
      await expectError({ deviceId: a.deviceId }, 'INVALID_MESSAGE');
      await expectError({ ...payload, fingerprint: b.fingerprint }, 'DEVICE_IDENTITY_CHANGED');
      assert.deepEqual((await status()).trustedDevices, both.trustedDevices);
      if (handoff) {
        await writeFile(handoff, JSON.stringify({ launchUrl, selectedName, selectedDeviceId: a.deviceId, retainedName }), { mode: 0o600, flag: 'wx' });
        published = true;
        process.send({ published: true });
        await until(status, value => !value.trustedDevices.some(row => row.deviceId === a.deviceId), 'owner UI revoke', 120000);
      } else {
        assert.deepEqual(await remoteValue(origin, cookie, revoke, payload), { deviceId: a.deviceId, revoked: true });
      }
      await until(() => removed.getStats(), stats => !stats.connected, 'selected client transport closed');
      await expectError(payload, 'DEVICE_NOT_FOUND');
    } else {
      assert.deepEqual(identity, previous);
      assert.deepEqual(host.trustedDevices.map(row => [row.deviceId, row.online]), [[b.deviceId, false]]);
    }
    await assert.rejects(connect(a.runtime), { code: 'DEVICE_REVOKED' });
    const after = await status();
    assert.ok(after.online && after.authorized && survivor.getStats().connected);
    assert.deepEqual(after.trustedDevices.map(row => [row.deviceId, row.fingerprint, row.online]), [[b.deviceId, b.fingerprint, true]]);
    assert.deepEqual(after.connectedClients.map(row => row.deviceId), [b.deviceId]);
    if (handoff && !previous) await delay(3000); // leave the live post-revoke UI visible for capture
    return identity;
  } finally {
    if (published) await rm(handoff, { force: true });
    await Promise.all(links.map(link => link.close()));
    for (const runtime of clients.reverse()) await runtime.close();
    await shutdown.shutdown(0);
  }
}

async function run(serverPath, handoff) {
  const { createRemoteServer } = await import(pathToFileURL(resolve(serverPath)));
  const root = await mkdtemp(join(tmpdir(), 'gxde-remote-revoke-'));
  const home = join(root, 'home');
  await mkdir(home, { mode: 0o700 });
  const reservation = createServer().listen(0, '127.0.0.1');
  await once(reservation, 'listening');
  const { port } = reservation.address();
  const serverUrl = `http://127.0.0.1:${port}`;
  const login = { email: randomUUID() + '@example.test', password: randomBytes(32).toString('base64url') };
  const server = createRemoteServer({ account: login.email, password: login.password, publicUrl: serverUrl,
    dataFile: join(root, 'server.json'), logLevel: 'error' });
  await new Promise(done => reservation.close(done));
  let published = false, child;
  const interrupt = () => child?.kill('SIGKILL');
  const launch = async previous => {
    child = fork(new URL(import.meta.url), [], { cwd: home, env: { PATH: process.env.PATH, HOME: home,
      DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'), LANG: 'C.UTF-8' },
      timeout: handoff && !previous ? 155000 : 35000, killSignal: 'SIGKILL', stdio: ['ignore', 'ignore', 'ignore', 'ipc'] });
    let result;
    child.on('message', message => {
      if (message.published) published = true;
      else result = message;
    });
    child.send({ serverUrl, login, previous, handoff });
    const [code] = await once(child, 'close');
    child = undefined;
    assert.ok(code === 0 && result?.identity, `Native generation failed: ${result?.error ?? 'no result'}`);
    return result.identity;
  };
  try {
    process.on('SIGINT', interrupt);
    process.on('SIGTERM', interrupt);
    server.server.listen(port, '127.0.0.1');
    await once(server.server, 'listening');
    await launch(await launch());
    console.log('GXDE_REMOTE_DEVICE_REVOKED owner=accepted unauthenticated=401 remotePeer=METHOD_NOT_FOUND stale=DEVICE_IDENTITY_CHANGED selected=disconnected reconnect=DEVICE_REVOKED restart=DEVICE_REVOKED retained=online');
  } finally {
    process.off('SIGINT', interrupt);
    process.off('SIGTERM', interrupt);
    if (published) await rm(handoff, { force: true });
    await server.close();
    await rm(root, { recursive: true, force: true });
  }
}

if (process.send) {
  const [options] = await once(process, 'message');
  try {
    process.send({ identity: await generation(options) });
  } catch (error) {
    // Never forward Host output, credentials, or native response bodies.
    const line = [...error.stack.matchAll(/remote-device-revocation\.mjs:(\d+)/g)].map(match => match[1]).join('/');
    const code = value => /^[A-Z_0-9]{1,60}$/.test(value) ? value : '-';
    process.send({ error: `${code(error.code)} at ${line} (${code(error.actual)} vs ${code(error.expected)})` });
    process.exitCode = 1;
  }
  process.disconnect();
} else {
  const [server, handoff] = process.argv.slice(2);
  await run(server, handoff && resolve(handoff));
}
