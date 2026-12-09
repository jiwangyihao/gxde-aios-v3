#!/usr/bin/env node
// Linux installation test. Run with the bundled Node and pass the installed Host directory.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, realpath, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { assertBundledNode, inspectRuntime, privateEnvironment } from './managed-host-lifecycle.mjs';

const route = '/api/gxde-portal/v1/staging';
const deadline = (promise, ms, label) => {
  let timer;
  const expired = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(label)), ms);
  });
  return Promise.race([promise, expired]).finally(() => clearTimeout(timer));
};

async function scenario(runtime, home, order) {
  const env = privateEnvironment(home, runtime.node);
  for (const key of ['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR']) {
    await mkdir(env[key], { mode: 0o700 });
  }
  const children = [];
  function start(args, options = {}) {
    const child = spawn(runtime.node, args, { env, cwd: home, stdio: ['pipe', 'pipe', 'ignore'], ...options });
    const exited = once(child, 'exit');
    const lines = createInterface({ input: child.stdout });
    children.push({ child, exited, lines });
    return { child, lines };
  }
  async function desktop() {
    const { child, lines } = start([join(runtime.root, 'scripts', 'start-portal.mjs')]);
    const reader = lines[Symbol.asyncIterator]();
    const receive = async () => {
      const { value, done } = await deadline(reader.next(), 15000, 'Portal response timed out');
      assert.equal(done, false, 'Portal closed before responding');
      return JSON.parse(value);
    };
    const ready = await receive();
    assert.equal(ready.ready, true);
    assert.equal(typeof ready.hostId, 'string');
    let id = 0;
    return { hostId: ready.hostId, release: () => child.stdin.end(), async request(body) {
      const message = body === undefined ? { id: ++id, method: 'GET' } : { id: ++id, method: 'POST', body };
      child.stdin.write(JSON.stringify(message) + '\n');
      const reply = await receive();
      assert.equal(reply.id, id);
      return reply;
    } };
  }
  async function fullHost() {
    const { child, lines } = start([runtime.entry, 'web', '--no-open', '--host', '127.0.0.1', '--port', '0'],
      { stdio: ['pipe', 'pipe', 'pipe'] });
    const errors = createInterface({ input: child.stderr });
    const url = await deadline(new Promise((resolve, reject) => {
      const observe = line => {
        const match = /^dsh web: (http:\/\/127\.0\.0\.1:\d+\/\?token=[A-Za-z0-9_-]+)$/.exec(line);
        if (match) resolve(new URL(match[1]));
      };
      lines.on('line', observe);
      errors.on('line', observe);
      child.once('exit', () => reject(new Error('Full Host closed before its loopback login')));
    }), 30000, 'Full Host did not publish a launch URL');
    const endpoint = new URL(route, url.origin);
    const get = (url, init = {}) => fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(8000), ...init });
    const unauthorized = await get(endpoint);
    await unauthorized.body?.cancel();
    assert.equal(unauthorized.status, 401);
    const login = await get(url);
    const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';', 1)[0];
    await login.body?.cancel();
    assert.ok([302, 303].includes(login.status) && cookie, 'Full Host did not issue an owner cookie');
    return { async request(body) {
      const response = await get(endpoint, { method: body === undefined ? 'GET' : 'POST',
        headers: { cookie, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      return { status: response.status, body: await response.json() };
    } };
  }
  let store;
  async function writerPid() {
    const file = await stat(join(store, 'writer.sqlite'), { bigint: true });
    const locks = (await readFile('/proc/locks', 'utf8')).trim().split('\n').map(line => line.split(/\s+/));
    const writers = new Set();
    // /proc/locks includes device and inode. A PID namespace limits visibility to this private run.
    const major = (file.dev >> 8n & 0xfffn) | (file.dev >> 32n & 0xfffff000n);
    const minor = (file.dev & 0xffn) | (file.dev >> 12n & 0xffffff00n);
    for (const row of locks) {
      if (row[2] !== 'ADVISORY' || row[3] !== 'WRITE') continue;
      const [a, b, inode] = row[5].split(':');
      if (BigInt('0x' + a) === major && BigInt('0x' + b) === minor && BigInt(inode) === file.ino) writers.add(Number(row[4]));
    }
    assert.equal(writers.size, 1, 'Expected one actual exclusive writer');
    return [...writers][0];
  }
  const snapshot = async client => {
    const result = await client.request();
    assert.equal(result.status, 200);
    assert.equal(result.body.ok, true);
    return result.body.snapshot;
  };
  try {
    let host, a, b;
    if (order === 'host-first') host = await fullHost();
    if (order === 'simultaneous') [host, a, b] = await Promise.all([fullHost(), desktop(), desktop()]);
    else [a, b] = await Promise.all([desktop(), desktop()]);
    const initial = await snapshot(host ?? a);
    assert.equal(initial.revision, 0);
    assert.deepEqual(initial.items, []);
    store = join(env.DSH_HOME, 'gxde', 'portal', 'hosts', createHash('sha256').update(initial.scope.hostId).digest('hex'));
    const writer = await writerPid();
    assert.equal(a.hostId, initial.scope.hostId);
    assert.equal(b.hostId, a.hostId);
    const stage = (client, text, revision) => client.request({ op: 'stage', expectedRevision: revision, items: [{ kind: 'text', text }] });
    const raced = await Promise.all([stage(a, 'first contender', 0), stage(b, 'second contender', 0)]);
    assert.deepEqual(raced.map(row => row.status).sort(), [200, 409]);
    const stored = await snapshot(a);
    assert.equal(stored.revision, 1);
    assert.equal(stored.items.length, 1);
    const id = stored.items[0].id;
    assert.deepEqual(raced.find(row => row.status === 200).body.itemIds, [id]);
    host ??= await fullHost();
    assert.deepEqual(await snapshot(host), stored);
    assert.equal(await writerPid(), writer, 'Opening another client replaced the owner');
    const pinned = await host.request({ op: 'update', itemId: id, patch: { pinned: true }, expectedRevision: 1 });
    assert.equal(pinned.status, 200);
    const observed = await snapshot(b);
    assert.equal(observed.revision, 2);
    assert.deepEqual(observed.items.map(row => [row.id, row.pinned]), [[id, true]]);
    a.release();
    assert.deepEqual(await snapshot(host), observed);
    assert.equal(await writerPid(), writer);
    if (order === 'portal-first') {
      // Kill only the bundled Node holding this newly created directory's lock and private DSH_HOME.
      assert.equal(await realpath(`/proc/${writer}/exe`), runtime.node);
      const environment = (await readFile(`/proc/${writer}/environ`, 'utf8')).split('\0');
      assert.ok(environment.includes('DSH_HOME=' + env.DSH_HOME));
      process.kill(writer, 'SIGKILL');
      const recovered = await desktop(); // An explicit reopen. No write is replayed.
      assert.deepEqual(await snapshot(recovered), observed);
      const stale = await stage(recovered, 'stale never saved', 1);
      assert.equal(stale.status, 409);
      const one = await stage(recovered, 'explicit retry', 2);
      assert.equal(one.status, 200);
      const last = await snapshot(recovered);
      assert.equal(last.revision, 3);
      assert.deepEqual(last.items.map(row => row.id), [one.body.itemIds[0], id]);
    }
    console.log(JSON.stringify({ order, writerPid: writer, hostId: a.hostId, itemId: id,
      raceStatuses: raced.map(row => row.status), finalRevision: order === 'portal-first' ? 3 : 2 }));
  } finally {
    await Promise.all(children.map(async ({ child, exited, lines }) => {
      if (child.exitCode === null && child.signalCode === null) {
        child.stdin.end();
        child.kill('SIGTERM');
        await Promise.race([exited, delay(6000, undefined, { ref: false })]);
        if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL');
      }
      await exited;
      lines.close();
    }));
  }
}

assert.equal(process.argv.length, 3, 'Pass the installed Host directory');
assert.equal(process.platform, 'linux');
const runtime = await inspectRuntime(process.argv[2]);
await assertBundledNode(runtime);
for (const order of ['portal-first', 'host-first', 'simultaneous']) {
  const home = await mkdtemp(join(tmpdir(), 'gxde-portal-install-'));
  try { await scenario(runtime, home, order); }
  finally { await rm(home, { recursive: true, force: true }); }
}
