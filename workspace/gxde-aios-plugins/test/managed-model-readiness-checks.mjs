#!/usr/bin/env node
// <bundled-node> managed-model-readiness-checks.mjs <installed-host> <private-bounded-tmpfs>
// Linux only. Dedicated loopback metadata fixtures, never a completion endpoint or a logged credential.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { lstat, mkdir, mkdtemp, open, readFile, readlink, realpath, rm, stat, statfs, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces, tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { once } from 'node:events';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { assertBundledNode, inspectRuntime, privateEnvironment } from './managed-host-lifecycle.mjs';

const digest = value => createHash('sha256').update(value).digest('hex');
const driver = fileURLToPath(new URL('./managed-host-console.mjs', import.meta.url));
const results = [];
const runtime = await inspectRuntime(resolve(process.argv[2]));
await assertBundledNode(runtime);
assert.equal(process.platform, 'linux');
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
for (const [name, variable] of [['net', 'OUTER_NET'], ['pid', 'OUTER_PID']]) {
  assert.ok(process.env[variable] && await readlink('/proc/self/ns/' + name) !== process.env[variable]);
}
// Only this disposable, separately mounted, bounded tmpfs may be filled to produce a real write failure.
const smallVolume = await realpath(process.argv[3]);
const capacity = await statfs(smallVolume);
assert.equal(capacity.type, 0x01021994);
assert.ok(capacity.blocks * capacity.bsize > 0 && capacity.blocks * capacity.bsize <= 16 * 1024 * 1024);
assert.notEqual((await stat(smallVolume)).dev, (await stat(tmpdir())).dev);
const root = await mkdtemp(join(tmpdir(), 'discovery-'));
const image = await realpath(process.execPath);
const imageHash = createHash('sha256');
for await (const chunk of createReadStream(image)) imageHash.update(chunk);
const sha256 = imageHash.digest('hex');
const startTime = async pid => (await readFile('/proc/' + pid + '/stat', 'utf8')).split(') ').at(-1).split(' ')[19];

async function fillPrivateVolume(path) {
  const f = await open(path, 'wx', 0o600);
  const block = Buffer.alloc(4096);
  try {
    for (let i = 0; i <= capacity.blocks * capacity.bsize / block.length; i++) {
      try { await f.write(block); } catch (error) { if (error.code === 'ENOSPC') return; throw error; }
    }
    assert.fail('private tmpfs did not report ENOSPC');
  } finally { await f.close(); }
}

async function exercise(mode, expected) {
  const home = await mkdtemp(join(mode === 'full' ? smallVolume : root, 'case-'));
  const dataRoot = join(home, 'host'), boot = join(dataRoot, 'bootstrap.json'), filler = join(home, 'filler');
  const marker = randomUUID(), model = 'qa-' + randomUUID();
  const guarded = !mode.startsWith('shared-');
  let requestCount = 0, completionCount = 0, bytes = 0, authenticated = false;
  let child, closed, nonowner, nonownerExit, ready, stats, normal = false, extraOutput = false, collision = false, filling = false;
  let endpointFailure;
  const server = createServer((req, res) => { void (async () => {
    authenticated ||= Object.hasOwn(req.headers, 'authorization') || Object.hasOwn(req.headers, 'cookie');
    if (req.method !== 'GET' || req.url !== '/v1/models') { completionCount++; res.writeHead(405).end(); return; }
    requestCount++;
    const reply = (code, body) => res.writeHead(code, { 'content-type': 'application/json', 'x-qa-marker': marker }).end(body);
    if (mode === 'no-response') { req.socket.destroy(); return; }
    if (mode === 'truncated') {
      res.writeHead(200, { 'content-length': '1024' }); res.write('{');
      setTimeout(() => res.destroy(), 45); return;
    }
    if (mode === 'deadline') return;
    if (mode === 'denied') { reply(401, marker); return; }
    if (mode === 'invalid-json') { reply(200, marker); return; }
    if (mode === 'wrong-shape') { reply(200, JSON.stringify({ unsupported: marker })); return; }
    if (mode === 'empty') { reply(200, '{"data":[]}'); return; }
    if (mode === 'other-model') { reply(200, JSON.stringify({ data: [{ id: marker }] })); return; }
    if (mode === 'collision') { await writeFile(boot, marker, { flag: 'wx', mode: 0o600 }); collision = true; }
    if (mode === 'full') { await fillPrivateVolume(filler); filling = true; }
    reply(200, JSON.stringify({ data: [{ id: model }, { id: model }, { id: marker }] }));
  })().catch(() => { endpointFailure = true; res.destroy(); }); });
  server.on('connection', socket => { socket.on('data', chunk => { bytes += chunk.length; }); });
  try {
    server.listen({ host: '127.0.0.1', port: 0, exclusive: true }); await once(server, 'listening');
    const port = server.address().port;
    if (mode === 'refused-dial') await new Promise(resolve => server.close(resolve));
    if (mode === 'wrong-owner') {
      nonowner = spawn(image, ['-e', 'process.stdin.resume()'], { stdio: ['pipe','ignore','ignore'] });
      nonownerExit = once(nonowner, 'exit'); await once(nonowner, 'spawn');
    }
    const pid = nonowner?.pid ?? process.pid;
    const descriptor = Buffer.from(JSON.stringify({ version: 1, pid, creation: await startTime(pid), image, sha256, port, model }));
    const descFile = join(home, 'owner.json'), patch = join(home, 'model.patch.json');
    await writeFile(descFile, descriptor, { flag: 'wx', mode: 0o600 });
    const modelPatch = [{ id: 'llm-pi-ai', config: { providers: { 'qa-local-cpu': {
      api: 'openai-completions', baseURL: 'http://127.0.0.1:' + port + '/v1', models: [{ id: model, input:['text'], contextWindow: 8192, maxTokens: 128 }],
    } } } }];
    if (mode === 'no-discovery') modelPatch[0].disabled = true;
    if (mode !== 'shared-missing-overlay') await writeFile(patch,
      mode === 'shared-malformed-overlay' ? '[' : JSON.stringify(guarded ? modelPatch : []), { flag: 'wx', mode: 0o600 });
    if (mode === 'shared-collision' || mode === 'shared-locked') {
      await mkdir(dataRoot, { mode: 0o700 });
      await writeFile(join(dataRoot, '.gxde-owned-test-host.json'), JSON.stringify({ kind:'gxde-owned-test-host-v1' }), { flag:'wx', mode:0o600 });
      collision = mode === 'shared-collision';
      await writeFile(collision ? boot : join(dataRoot, '.console-owner.lock'), marker, { flag:'wx', mode:0o600 });
    }
    const args = [driver, runtime.root, dataRoot, '--patch', patch];
    if (guarded) args.push('--decoder-owner', descFile, digest(descriptor));
    const environment = privateEnvironment(home, runtime.node, true);
    if (mode === 'invalid-credential') {
      args.push('--discovery-auth');
      // Synthetic and deliberately unusable; native validation must reject it before constructing headers.
      environment.GXDE_QA_DISCOVERY_KEY = marker + '\u0100';
    }
    child = spawn(runtime.node, args, {
      cwd: home, env: environment, stdio: ['pipe','pipe','pipe'] });
    closed = once(child, 'close');
    let stderrBytes = 0; child.stderr.on('data', v => { stderrBytes += v.length; });
    const timeout = setTimeout(() => child.kill('SIGKILL'), 22000);
    try {
      for await (const line of createInterface({ input: child.stdout })) {
        // Never print the operator's success envelope, bootstrap file, paths, or arbitrary exceptions.
        assert.ok(!line.includes(marker) && !line.includes(model), 'metadata content escaped to console');
        const value = JSON.parse(line);
        if (typeof value.ready === 'boolean') {
          assert.equal(ready, undefined); ready = value;
          if (filling) { await rm(filler); filling = false; }
          if (ready.ready) {
            assert.equal((await lstat(boot)).isFile(), true); child.stdin.end('stop\n');
          } else {
            assert.ok(!line.includes(home) && !line.includes(runtime.root), 'failure leaked a private path');
            assert.ok(Object.keys(value).every(k => ['ready','error','phase','lastCompleted','discovery','ioCategory'].includes(k)));
          }
        } else if (value.decoderConnections) stats = value.decoderConnections;
        else if (value.stopped) normal = value.normalShutdown;
        else extraOutput = true;
      }
      const [rc, signal] = await closed;
      assert.equal(signal, null); assert.equal(rc, expected.good ? 0 : 1); assert.equal(stderrBytes, 0);
      assert.ok(!endpointFailure && !extraOutput && !authenticated); assert.equal(completionCount, 0);
      assert.equal(ready?.ready, !!expected.good); assert.equal(normal, !!expected.good);
      assert.equal(ready.phase, expected.good ? 'ready-publication' : expected.phase ?? 'model-discovery');
      assert.equal(ready.lastCompleted, expected.good ? 'bootstrap-close' : expected.lastCompleted ?? 'todo-service-lookup');
      assert.equal(ready.ioCategory, expected.io); assert.equal(ready.error, expected.good ? undefined : expected.code ?? 'operation-failed');
      if (!guarded) {
        assert.equal(ready.discovery, undefined); assert.equal(ready.decoderOwnershipChecked, undefined);
        assert.equal(stats, undefined); assert.equal(requestCount, 0);
        if (collision) assert.equal(await readFile(boot, 'utf8'), marker);
        else await assert.rejects(lstat(boot), { code:'ENOENT' });
        if (mode === 'shared-locked') assert.equal(await readFile(join(dataRoot, '.console-owner.lock'), 'utf8'), marker);
        results.push({ mode, ready:ready.ready, phase:ready.phase, lastCompleted:ready.lastCompleted,
          ioCategory:ready.ioCategory ?? null, metadataRequests:requestCount, chatRequests:completionCount, rc });
        return;
      }
      const d = ready.discovery;
      assert.deepEqual(Object.keys(d).sort(), ['admitted','completed','deadlineReached','expectedModelMatched','httpStatus','modelCount','reason','refused','requests','responses','sent','stage','transportErrors'].sort());
      assert.equal(d.stage, expected.stage); assert.equal(d.httpStatus, expected.http); assert.equal(d.modelCount, expected.count ?? null);
      assert.equal(d.expectedModelMatched, expected.matched ?? null); assert.equal(d.deadlineReached, mode === 'deadline');
      assert.equal(d.admitted, expected.admitted ?? 1); assert.equal(d.refused, expected.refused ?? 0);
      assert.equal(d.reason, expected.reason ?? null);
      assert.equal(d.requests, expected.requests ?? 1); assert.equal(d.sent, expected.sent ?? 1);
      assert.equal(d.responses, expected.http === null ? 0 : 1);
      if (expected.complete !== undefined) assert.equal(d.completed, expected.complete);
      if (expected.transportErrors !== undefined) assert.equal(d.transportErrors, expected.transportErrors);
      assert.equal(stats.chat.admitted, 0); assert.equal(stats.chat.refused, 0);
      assert.equal(stats.metadata.admitted, d.admitted); assert.equal(stats.metadata.refused, d.refused);
      if (d.refused) assert.equal(stats.metadata.lastRefusal, d.reason);
      assert.equal(requestCount, d.sent);
      if (!d.sent) assert.equal(bytes, 0);
      if (collision) assert.equal(await readFile(boot, 'utf8'), marker);
      else await assert.rejects(lstat(boot), { code: 'ENOENT' });
      results.push({ mode, ready: ready.ready, phase: ready.phase, lastCompleted: ready.lastCompleted, ...d,
        ioCategory: ready.ioCategory ?? null, metadataRequests:requestCount, chatRequests:completionCount, rc });
    } finally { clearTimeout(timeout); }
  } finally {
    if (child && child.exitCode === null && child.signalCode === null) { child.kill(); await closed; }
    if (nonowner && nonowner.exitCode === null && nonowner.signalCode === null) { nonowner.stdin.end(); await nonownerExit; }
    if (server.listening) { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
    await rm(home, { recursive: true, force: true });
  }
}
try {
  const matching = { stage:'model-matched', http:200, count:2, matched:true, complete:1 };
  const cases = [
    ['wrong-owner', { stage:'no-admission-observed', http:null, complete:0, admitted:0, refused:1, sent:0, reason:'decoder-peer-unproved' }],
    ['refused-dial', { stage:'no-admission-observed', http:null, complete:0, admitted:0, refused:1, sent:0, transportErrors:1, reason:'decoder-connect-failed' }],
    ['no-discovery', { stage:'no-admission-observed', http:null, complete:0, admitted:0, requests:0, sent:0, transportErrors:0, reason:'NO_DISCOVERY' }],
    ['invalid-credential', { stage:'no-admission-observed', http:null, complete:0, admitted:0, requests:0, sent:0, transportErrors:0, reason:'INVALID_CREDENTIAL' }],
    ['no-response', { stage:'no-http-response-observed', http:null, complete:0, reason:'DISCOVERY_FAILED' }],
    ['denied', { stage:'http-refused', http:401, reason:'DISCOVERY_FAILED' }],
    ['truncated', { stage:'http-body-unconfirmed', http:200, complete:0 }],
    ['invalid-json', { stage:'invalid-list-json', http:200, complete:1, reason:'DISCOVERY_FAILED' }],
    ['wrong-shape', { stage:'list-not-returned', http:200, complete:1, reason:'DISCOVERY_FAILED' }],
    ['empty', { stage:'model-not-advertised', http:200, count:0, matched:false, complete:1, code:'verified-model-not-advertised' }],
    ['other-model', { stage:'model-not-advertised', http:200, count:1, matched:false, complete:1, code:'verified-model-not-advertised' }],
    ['deadline', { stage:'no-http-response-observed', http:null, complete:0, reason:'ABORTED' }],
    ['collision', { ...matching, phase:'bootstrap-create', lastCompleted:'bootstrap-build', io:'already-exists' }],
    ['full', { ...matching, phase:'bootstrap-write', lastCompleted:'bootstrap-create', io:'storage-full' }],
    ['ok', { ...matching, good:true }],
    ['shared-missing-overlay', { phase:'overlay-path', lastCompleted:'root-path', io:'missing-path' }],
    ['shared-locked', { phase:'owner-lock', lastCompleted:'root-admission', io:'already-exists' }],
    ['shared-malformed-overlay', { phase:'host-start', lastCompleted:'host-entry-import' }],
    ['shared-collision', { phase:'bootstrap-create', lastCompleted:'bootstrap-build', io:'already-exists' }],
    ['shared-ok', { good:true }],
  ];
  for (let i = 0; i < cases.length; i += 2) {
    const pair = await Promise.allSettled(cases.slice(i,i+2).map(async ([name, expected]) => {
      try { await exercise(name,expected); } catch (cause) { throw new Error(name + ': ' + (cause.code ?? cause.name), {cause}); }
    }));
    for (const v of pair) if (v.status === 'rejected') throw v.reason;
  }
  console.log(JSON.stringify({ cases:results, nativeWindows:false, credentialsUsed:false, chatRequests:0 }));
} finally { await rm(root,{recursive:true,force:true}); }
