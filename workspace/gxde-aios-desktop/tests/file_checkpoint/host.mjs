// Installed DSH owns the checks and writes. Only Qt may invoke the visible restore action.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { writeFileSync, writeSync } from 'node:fs';
import { lstat, mkdir, readFile, readlink, writeFile } from 'node:fs/promises';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { promisify } from 'node:util';
import { installedRuntime, requireInstalledHost } from '../scripts/runtime-manifest.mjs';
import { contextHome, startContextHost } from './context-host.mjs';
import { openFileTurns } from './file-tool-turns.mjs';

const cold = process.argv[2] === 'cold';
const out = '/mnt/run', file = 'note.txt', witness = join(out, 'independent-receipt.json');
const titles = ['F145 工作区 A', 'F145 工作区 B'];
const before = ['A: 初稿\r\n尾行', 'B: original\n'], after = ['A: edited\n', 'B: 已修改\r\n'];
const newer = 'B: 新版本\r\n';
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const send = value => writeSync(Number(process.env.F145_PIPE), JSON.stringify(value) + '\n');
const options = {
  patches: [{ id: 'workspace-changes', disabled: false },
    { insert: [{ id: 'dsh-go-bridge', name: import.meta.resolve('dsh-go-bridge') }] }],
  allowChild(operation, program, args) {
    return operation === 'spawn' && program === '/usr/bin/git' || operation === 'spawnSync'
      && ['systemd-run', 'systemctl'].includes(program) && args[0] === '--user';
  },
};

async function fingerprint(path) {
  const info = await lstat(path, { bigint: true });
  assert.ok(info.isFile() && info.nlink === 1n);
  return { sha256: digest(await readFile(path)), bytes: Number(info.size), dev: String(info.dev),
    ino: String(info.ino), mtimeNs: String(info.mtimeNs), ctimeNs: String(info.ctimeNs) };
}

function observe(server, refs, wire) {
  function request(req, res) {
    const url = new URL(req.url, 'http://localhost');
    if (req.method === 'GET' && url.pathname === '/dsh-go/v1/views/gxde-plugin-workspace/file-checkpoint') {
      const session = url.searchParams.get('sessionId');
      res.once('finish', () => wire.views.push({ session, status: res.statusCode }));
    }
    if (req.method !== 'POST' || url.pathname !== '/dsh-go/v1/invoke') return;
    // Observe chunks as the actual request handler reads them, without starting the stream.
    const emit = req.emit, chunks = [];
    req.emit = function (event, ...args) {
      if (event === 'data') chunks.push(args[0]);
      if (event === 'end') {
        req.emit = emit;
        const body = JSON.parse(Buffer.concat(chunks));
        if (body.pkg === 'gxde-plugin-workspace' && body.id === 'file-checkpoint') {
          const index = refs.findIndex(ref => ref.sessionId === body.scope?.sessionId);
          assert.ok(index >= 0 && body.userGesture && body.action === 'restore-file');
          assert.deepEqual(body.value, { seq: refs[index].checkpoint, index: 0 });
          const entry = { session: refs[index].sessionId, index, status: null };
          wire.actions.push(entry);
          res.once('finish', () => { entry.status = res.statusCode; });
        }
      }
      return emit.call(this, event, ...args);
    };
  }
  server.prependListener('request', request);
  return () => server.off('request', request);
}

async function seed(host, dirs) {
  const { workspace } = await host.rpc('workspace/create', { request: { path: dirs[1] } });
  const ids = [host.workspaceId, workspace.workspaceId], refs = [];
  assert.notEqual(ids[0], ids[1]);
  for (const [index, workspaceId] of ids.entries()) {
    const { sessionId } = await host.rpc('session/create', { request: { workspaceId, agentPreset: 'standard' } });
    await host.rpc('session/rename', { request: { sessionId, title: titles[index] } });
    const permissions = await host.rpc('session/projections', { request: { sessionId } });
    assert.equal(permissions.values.permissions.currentValue, 'workspace-write');
    const read = await host.turn({ id: sessionId }, 'observe own note', 'read', { file_path: file });
    assert.equal(read.execution.isError, false);
    const off = host.ctx.on('fs/observed', (target, observation, actor) => {
      if (index === 0 && actor?.agent?.id === sessionId && actor.name === 'write'
          && observation.kind === 'present' && host.ctx.fs.processPath(target) === join(dirs[0], file)) {
        writeFileSync(witness, JSON.stringify({ sessionId, callId: actor.callId }), { flag: 'wx', mode: 0o600 });
      }
    });
    const write = await host.turn({ id: sessionId }, 'change own note', 'write',
      { file_path: file, content: after[index] }).finally(off);
    assert.equal(write.execution.isError, false);
    if (!index) assert.deepEqual(JSON.parse(await readFile(witness)), { sessionId, callId: write.call.data.callId });
    const checkpoint = host.ctx.workspaceChanges.fileCheckpoint(sessionId);
    assert.deepEqual(host.ctx.workspaceChanges.summary(sessionId, checkpoint).files.map(f => f.path), [file]);
    refs.push({ workspaceId, sessionId, checkpoint });
  }
  return refs;
}

async function history(host, refs, dirs) {
  return Promise.all(refs.map(async ({ workspaceId, sessionId }, i) => {
    const registered = host.ctx.workspaceRegistry.get(workspaceId);
    assert.equal(registered.path, dirs[i]);
    assert.deepEqual(registered.sessionIds, [sessionId]);
    const page = await host.rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 128 } });
    assert.ok(!page.hasMore);
    const events = page.records.filter(row => row.type === 'event').map(row => row.event);
    assert.deepEqual(events.filter(e => e.type === 'tool/call').map(e => e.data.name), ['read', 'write']);
    return digest(JSON.stringify(events, (_, value) => value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b))) : value));
  }));
}

assert.ok(['hot', 'cold'].includes(process.argv[2]) && process.cwd() === join(out, 'profile'));
assert.equal(process.getuid(), 1000);
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
for (const ns of ['net', 'mnt', 'pid']) assert.notEqual(await readlink('/proc/self/ns/' + ns), process.env['OUTER_' + ns]);
const runtime = installedRuntime();
assert.equal(runtime.root, '/mnt/host');
requireInstalledHost(runtime);
const root = await contextHome(cold ? 'reopen' : 'restartable');
const dirs = [root.workspace, join(root.home, 'second')];
const files = dirs.map(dir => join(dir, file));
const snapshot = () => Promise.all([...files, witness].map(fingerprint));
const saved = join(root.home, 'checkpoint-state.json');
if (!cold) {
  await mkdir(dirs[1], { mode: 0o700 });
  for (const [i, cwd] of dirs.entries()) {
    await promisify(execFile)('/usr/bin/git', ['init', '-q'], { cwd, timeout: 3000 });
    await writeFile(files[i], before[i], { mode: 0o600, flag: 'wx' });
  }
}
const host = cold ? await startContextHost({ ...root, ...options,
  patches: [{ id: 'llm-pi-ai', disabled: true }, ...options.patches] }) : await openFileTurns(root, options);
try {
  const prior = cold ? JSON.parse(await readFile(saved)) : null;
  const refs = cold ? prior.refs : await seed(host, dirs);
  const originalHistory = await history(host, refs, dirs);
  let expected = await snapshot();
  if (cold) {
    assert.deepEqual(expected, prior.files);
    assert.deepEqual(originalHistory, prior.history);
    assert.equal(host.ctx.gxdeWorkspace.hostId, prior.hostId);
  } else {
    assert.deepEqual(expected.slice(0, 2).map(row => row.sha256), after.map(digest));
  }
  const wire = { views: [], actions: [] };
  const stop = observe(host.ctx.get('webServer').server, refs, wire);
  const session = refs.map(r => r.sessionId);
  const labels = before.map((text, i) => ['文件 ' + JSON.stringify(file), '当前内容 ' + JSON.stringify(after[i]),
    '恢复为 ' + JSON.stringify(text)]);
  send({ launchUrl: host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl()), session, titles, labels });
  let done = false;
  for await (const stage of createInterface({ input: process.stdin, terminal: false })) {
    if (stage === 'wire') { send(wire); continue; }
    if (stage === 'edit') {
      assert.ok(!cold && !wire.actions.length);
      assert.equal(wire.views.at(-1).session, session[1]);
      assert.deepEqual(await snapshot(), expected);
      await writeFile(files[1], newer);
      const changed = await fingerprint(files[1]);
      assert.equal(changed.bytes, expected[1].bytes);
      assert.notEqual(changed.sha256, expected[1].sha256);
      expected[1] = changed;
    }
    const current = await snapshot();
    if (stage === 'restored') {
      assert.ok(!cold && expected[0].sha256 === digest(after[0]));
      assert.equal(current[0].sha256, digest(before[0]));
      expected[0] = current[0];
    }
    assert.deepEqual(current, expected);
    const actions = cold || stage === 'edit' ? [] : stage === 'stale' ? [1] : [1, 0];
    assert.deepEqual(wire.actions.map(row => row.index), actions);
    assert.ok(wire.actions.every(row => row.status === 200));
    const histories = await history(host, refs, dirs);
    assert.deepEqual(histories, originalHistory);
    send({ stage, files: current, history: histories, ...wire });
    if (stage === 'complete') { done = true; break; }
  }
  stop();
  assert.ok(done && host.network.blocked === 0);
  if (!cold) {
    for (const ref of refs) await host.ctx.sessions.flush(host.ctx.sessions.get(ref.sessionId));
    await writeFile(saved, JSON.stringify({ refs, files: expected, history: originalHistory, hostId: host.ctx.gxdeWorkspace.hostId }));
  }
} finally {
  await host.close();
}
