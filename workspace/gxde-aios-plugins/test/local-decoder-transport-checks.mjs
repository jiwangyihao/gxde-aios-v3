#!/usr/bin/env node
// Run with the installed Host's Node in a fresh Linux PID/network namespace. No credentials or model replies.
// The peer only counts bytes and closes; it never implements an HTTP or model service.
import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import { tmpdir, networkInterfaces } from 'node:os';
import { join, resolve } from 'node:path';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { assertBundledNode, inspectRuntime } from './managed-host-lifecycle.mjs';
import { installDecoderGuard } from './local-decoder-transport.mjs';
import { windowsReverseOwner } from './local-decoder-owner.mjs';

function counter() {
  const events = { accepted: 0, closed: 0, bytes: 0 };
  const server = createServer(socket => {
    events.accepted++;
    socket.on('data', chunk => { events.bytes += chunk.length; socket.end(); });
    socket.on('error', () => {});
    socket.on('close', () => { events.closed++; });
  });
  return { server, events };
}
async function listen(server, port) {
  server.listen({ host: '127.0.0.1', port, exclusive: true });
  await once(server, 'listening'); return server.address().port;
}
const close = server => new Promise((resolve, reject) => server.close(err => err ? reject(err) : resolve()));
function ownerTable(rows) {
  const table = Buffer.alloc(4 + 24 * rows.length); table.writeUInt32LE(rows.length);
  rows.forEach(([state, local, remote, pid, ip = 0x7f000001], i) => {
    const n = 4 + i * 24;
    table.writeUInt32LE(state, n); table.writeUInt32BE(ip, n + 4); table.writeUInt16BE(local, n + 8);
    table.writeUInt32BE(0x7f000001, n + 12); table.writeUInt16BE(remote, n + 16); table.writeUInt32LE(pid, n + 20);
  });
  return table;
}
async function main() {
  assert.equal(process.platform, 'linux');
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  assert.ok(process.env.OUTER_NET && process.env.OUTER_NET !== await realpathLink('/proc/self/ns/net'));
  const runtime = await inspectRuntime(resolve(process.argv[2])); await assertBundledNode(runtime);
  const dst = 54123, src = 38329, originalPid = 73, otherPid = 96;
  const reverse = [5, dst, src, originalPid], forward = [5, src, dst, otherPid];
  assert.equal(windowsReverseOwner(ownerTable([forward, reverse]), src, dst), originalPid);
  assert.equal(windowsReverseOwner(ownerTable([forward, [2, dst, 0, originalPid], [5, dst, src, originalPid, 0x7f000002]]), src, dst), null);
  assert.throws(() => windowsReverseOwner(ownerTable([reverse, [5, dst, src, otherPid]]), src, dst), /ambiguous/);
  assert.throws(() => windowsReverseOwner(ownerTable([reverse]).subarray(0, 14), src, dst), /invalid/);
  const root = await mkdtemp(join(tmpdir(), 'decoder-peer-'));
  const child = fork(fileURLToPath(import.meta.url), ['--count-only'], { stdio: ['ignore','ignore','ignore','ipc'], execArgv: [] });
  const exited = once(child, 'exit');
  const command = async message => { const pending = once(child, 'message'); child.send(message); return (await pending)[0]; };
  let guard, other;
  try {
    const { port } = (await once(child, 'message'))[0];
    const stat = await readFile('/proc/' + child.pid + '/stat', 'utf8');
    const creation = stat.slice(stat.lastIndexOf(') ') + 2).split(' ')[19];
    const hash = createHash('sha256'); for await (const bytes of createReadStream(process.execPath)) hash.update(bytes);
    const desc = { version: 1, pid: child.pid, creation, image: await realpath(process.execPath), sha256: hash.digest('hex'), port, model: 'owned-test' };
    const descFile = join(root, 'descriptor.json');
    const store = async obj => { const bytes = JSON.stringify(obj); await writeFile(descFile, bytes, { mode: 0o600 }); return createHash('sha256').update(bytes).digest('hex'); };
    for (const change of [{ creation: (BigInt(creation) + 1n).toString() }, { sha256: '0'.repeat(64) }]) {
      await assert.rejects(installDecoderGuard(runtime, descFile, await store({ ...desc, ...change })), /decoder-(creation|not-original-process|image-digest)-?mismatch|decoder-not-original-process/);
    }
    const descriptorDigest = await store(desc);
    await assert.rejects(installDecoderGuard(runtime, descFile, '0'.repeat(64)), /descriptor-digest/);
    guard = await installDecoderGuard(runtime, descFile, descriptorDigest);
    const origin = 'http://127.0.0.1:' + port;
    // No headers, credentials, question or fake completion. The peer closes after its first data.
    // Positive accounting is the server's real accepted bytes, not success of fetch (there is no HTTP reply).
    await assert.rejects(fetch(origin + '/v1/models', { signal: AbortSignal.timeout(4000) }));
    const first = await command('release-port');
    assert.ok(first.bytes > 0); assert.equal(first.accepted, 1); assert.equal(guard.stats.metadata.admitted, 1);
    other = counter(); await listen(other.server, port);
    for (const path of ['/v1/chat/completions', '/v1/models']) {
      const closed = once(other.server, 'connection').then(([s]) => once(s, 'close'));
      await assert.rejects(fetch(origin + path, { method: path.endsWith('models') ? 'GET' : 'POST', signal: AbortSignal.timeout(4000) }));
      await closed;
    }
    assert.equal(other.events.accepted, 2); assert.equal(other.events.bytes, 0);
    assert.equal(guard.stats.chat.admitted, 0); assert.equal(guard.stats.chat.refused, 1);
    assert.equal(guard.stats.metadata.refused, 1);
    assert.equal(guard.stats.chat.lastRefusal, 'decoder-peer-unproved');
    assert.equal(guard.stats.metadata.lastRefusal, 'decoder-peer-unproved');
    for (const target of [origin + '/unexpected', 'http://127.0.0.1:' + (port === 65535 ? port - 1 : port + 1) + '/v1/models']) {
      await assert.rejects(fetch(target, { signal: AbortSignal.timeout(4000) }));
    }
    assert.equal(guard.stats.routeRefused, 2); assert.equal(other.events.accepted, 2);
    await command('exit'); assert.deepEqual(await exited, [0, null]);
    const afterExit = once(other.server, 'connection').then(([s]) => once(s, 'close'));
    await assert.rejects(fetch(origin + '/v1/models', { signal: AbortSignal.timeout(4000) })); await afterExit;
    assert.equal(other.events.accepted, 3); assert.equal(other.events.bytes, 0);
    await close(other.server);
    await assert.rejects(fetch(origin + '/v1/models', { signal: AbortSignal.timeout(4000) }));
    assert.equal(guard.stats.metadata.admitted, 1);
    assert.equal(guard.stats.metadata.refused, 3);
    assert.equal(guard.stats.metadata.lastRefusal, 'decoder-connect-failed');
    console.log(JSON.stringify({ checks: 'same-socket', positiveReceivedBytes: first.bytes, wrongOwnerBytes: 0,
      rejectedAfterOwnerExit: true, priorAdmissionNotReused: true, closedPortRefused: true,
      win32TableCases: 4, nativeWindowsExecuted: false, stats: guard.stats }));
  } finally {
    await guard?.close(); if (other?.server.listening) await close(other.server);
    if (child.exitCode === null && child.signalCode === null) { child.kill(); await exited; }
    await rm(root, { recursive: true, force: true });
  }
}
async function realpathLink(path) { const { readlink } = await import('node:fs/promises'); return readlink(path); }
if (process.argv[2] === '--count-only' && process.send) {
  const { server, events } = counter(); const port = await listen(server, 0); process.send({ port });
  process.on('message', async op => {
    if (op === 'release-port') { await close(server); process.send(events); }
    else if (op === 'exit') { process.send({ stopped: true }, () => process.disconnect()); }
  });
} else await main();
