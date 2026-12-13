// Server-only acceptance. The installed DSH loop owns file mutations and the panel
// owns restore. Only the two planned file-tool requests per workspace are synthetic.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { writeFileSync } from 'node:fs';
import { lstat, mkdir, readFile, readlink, writeFile } from 'node:fs/promises';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { checkView } from '@dsh-go/plugin-kit/check';
import { installedRuntime, requireInstalledHost } from '../../../scripts/runtime-manifest.mjs';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';
import { openFileTurns } from '../../../test/file-tool-turns.mjs';

const phase = process.argv[2], cold = phase === 'cold';
const output = '/mnt/run', file = 'note.txt', witness = join(output, 'independent-receipt.json');
const pkg = 'gxde-plugin-workspace', id = 'file-checkpoint', invokePath = '/dsh-go/v1/invoke';
const caps = 'v=1&app=0.10.0&locale=zh-CN&surfaces=panels,session.tab&components=text,stack,actions';
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const options = {
  patches: [{ id: 'workspace-changes', disabled: false },
    { insert: [{ id: 'dsh-go-bridge', name: import.meta.resolve('dsh-go-bridge') }] }],
  allowChild(operation, program, args) {
    return operation === 'spawn' && program === '/usr/bin/git' || operation === 'spawnSync'
      && ['systemd-run', 'systemctl'].includes(program) && args[0] === '--user';
  },
};
let stage = 'isolation';
const report = { phase, pid: process.pid, invocations: [], received: [], views: [], streams: 0, tools: 0 };

async function fingerprint(path) {
  const info = await lstat(path, { bigint: true });
  assert.ok(info.isFile() && info.nlink === 1n);
  return { sha256: digest(await readFile(path)), bytes: Number(info.size), dev: String(info.dev),
    ino: String(info.ino), mtimeNs: String(info.mtimeNs), ctimeNs: String(info.ctimeNs) };
}

async function panel(host) {
  const { ctx } = host;
  const origin = new URL(ctx.webApp.getAdvertisedUrl());
  assert.equal(origin.hostname, '127.0.0.1');
  const login = await fetch(ctx.connection.authenticatedUrl(origin.href), { redirect: 'manual' });
  const cookie = login.headers.getSetCookie().find(line => line.startsWith('dsh-auth-'))?.split(';')[0];
  await login.body?.cancel();
  assert.ok([302, 303].includes(login.status) && cookie);
  const requests = channel('http.server.request.start');
  const observe = ({ request, response }) => {
    if (request.socket.localPort !== Number(origin.port) || request.url !== invokePath) return;
    const row = { method: request.method, path: request.url };
    report.received.push(row);
    response.once('finish', () => { row.status = response.statusCode; });
  };
  requests.subscribe(observe);
  return {
    dispose() { requests.unsubscribe(observe); },
    async view(sessionId) {
      const url = new URL('/dsh-go/v1/views/' + pkg + '/' + id + '?' + caps, origin);
      url.searchParams.set('sessionId', sessionId);
      const response = await fetch(url, { headers: { cookie }, redirect: 'error' });
      assert.equal(response.status, 200);
      const doc = await response.json();
      const checked = checkView(doc.view, { budget: 'panel', data: doc.data });
      assert.ok(checked.ok && !checked.fatal && !checked.placeholders);
      assert.equal(doc.view.type, 'stack');
      const labels = doc.view.children.filter(row => row.type === 'text').map(row => row.text);
      const actions = doc.view.children.filter(row => row.type === 'actions').flatMap(row => row.items.map(x => x.action));
      assert.ok(labels.some(s => s.includes('工作区外的效果和会话历史会保留')));
      report.views.push({ sessionId, status: response.status, labels, actions });
      return { labels, actions };
    },
    async restore(sessionId, action) {
      const body = { v: 1, pkg, id, surface: 'panel', scope: { sessionId }, action: action.id, value: action.args };
      const response = await fetch(new URL(invokePath, origin), { method: 'POST', redirect: 'error',
        headers: { cookie, 'content-type': 'application/json' }, body: JSON.stringify(body) });
      assert.equal(response.status, 200);
      const reply = await response.json();
      assert.deepEqual(reply.issues, []);
      const toasts = reply.effects.filter(x => x.type === 'toast').map(x => x.text);
      report.invocations.push({ body, status: response.status, toasts, effects: reply.effects.map(x => x.type) });
      assert.equal(toasts.length, 1);
      return toasts[0];
    },
  };
}

async function history(host, ref, directory) {
  const { workspaceId, sessionId } = ref;
  const registered = host.ctx.workspaceRegistry.get(workspaceId);
  assert.equal(registered.path, directory);
  assert.deepEqual(registered.sessionIds, [sessionId]);
  const page = await host.rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 128 } });
  assert.equal(page.hasMore, false);
  const events = page.records.filter(r => r.type === 'event').map(r => r.event);
  const rows = type => events.filter(e => e.type === type);
  const calls = rows('tool/call'), results = rows('tool/result');
  assert.deepEqual(calls.map(e => e.data.name), ['read', 'write']);
  assert.equal(results.length, 2);
  for (const [i, call] of calls.entries()) {
    assert.equal(JSON.parse(call.data.arguments).file_path, file);
    assert.equal(results[i].data.message.toolCallId, call.data.callId);
    assert.deepEqual(results[i].sourceEventSeqs, [call.seq]);
  }
  const checkpoint = rows('workspace/changes').at(-1);
  assert.ok(checkpoint && checkpoint.seq > results[1].seq);
  // Runtime context is also stored as user/message, but is not a submitted RPC.
  const sources = rows('user/message').map(event => event.data.source);
  return { workspaceId, sessionId, checkpoint: checkpoint.seq, calls: calls.map((e, i) => ({
    id: e.data.callId, name: e.data.name, seq: e.seq, result: results[i].seq,
  })), prompts: sources.filter(source => source.kind === 'user').map(source => source.rpcId),
    contextMessages: sources.filter(source => source.kind === 'runtime-context').length };
}

async function run() {
  assert.ok(['hot', 'cold'].includes(phase) && process.argv.length === 3);
  assert.equal(process.cwd(), join(output, 'profile'));
  assert.equal(process.getuid(), 1000);
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  for (const name of ['net', 'pid', 'mnt']) {
    const current = await readlink('/proc/self/ns/' + name);
    assert.ok(process.env['OUTER_' + name] && current !== process.env['OUTER_' + name]);
    assert.equal(current, await readlink('/proc/1/ns/' + name));
  }
  const status = await readFile('/proc/self/status', 'utf8');
  assert.match(status, /^NoNewPrivs:\s+1$/m);
  for (const field of ['CapEff', 'CapPrm', 'CapBnd']) assert.match(status, new RegExp('^' + field + ':\\s+0+$', 'm'));
  const runtime = installedRuntime();
  assert.equal(runtime.root, '/mnt/host');
  requireInstalledHost(runtime);
  report.node = process.version;
  report.dsh = runtime.manifest.versions['@deepseek-ai/dsh'];
  const root = await contextHome(cold ? 'reopen' : 'restartable');
  const dirs = [root.workspace, join(root.home, 'second')];
  const before = ['A: 初稿\r\n尾行', 'B: original\n'], after = ['A: edited\n', 'B: 已修改\r\n'];
  const files = dirs.map(dir => join(dir, file));
  const snapshot = async () => Promise.all([...files, witness].map(fingerprint));
  const hot = cold ? JSON.parse(await readFile(join(output, 'hot.json'), 'utf8')) : null;
  stage = 'private-fixtures';
  if (cold) {
    assert.equal(hot.status, 'PASS');
    assert.notEqual(hot.pid, process.pid);
    assert.deepEqual(await snapshot(), hot.after);
  } else {
    await mkdir(dirs[1], { mode: 0o700 });
    for (const [i, cwd] of dirs.entries()) {
      await promisify(execFile)('/usr/bin/git', ['init', '-q'], { cwd, timeout: 3000 });
      await writeFile(files[i], before[i], { mode: 0o600, flag: 'wx' });
    }
  }
  stage = 'installed-host';
  const host = cold ? await startContextHost({ ...root, ...options,
    patches: [{ id: 'llm-pi-ai', disabled: true }, ...options.patches] }) : await openFileTurns(root, options);
  const { ctx } = host;
  const offStream = ctx.on('llm/stream', (_request, next) => { report.streams++; return next(); }, { prepend: true });
  const offTool = ctx.on('tools/result', () => { report.tools++; });
  let ui;
  try {
    stage = 'owner-panel';
    ui = await panel(host);
    report.hostId = ctx.gxdeWorkspace.hostId;
    if (!cold) {
      stage = 'workspaces';
      const { workspace } = await host.rpc('workspace/create', { request: { path: dirs[1] } });
      const ids = [host.workspaceId, workspace.workspaceId];
      assert.notEqual(ids[0], ids[1]);
      report.refs = [];
      for (const [i, workspaceId] of ids.entries()) {
        stage = 'write-' + i;
        const { sessionId } = await host.rpc('session/create', { request: { workspaceId, agentPreset: 'standard' } });
        assert.equal(ctx.sessions.get(sessionId).header.cwd, dirs[i]);
        const permission = (await host.rpc('session/projections', { request: { sessionId } })).values.permissions.currentValue;
        assert.equal(permission, 'workspace-write');
        const read = await host.turn({ id: sessionId }, 'observe own note', 'read', { file_path: file });
        assert.equal(read.execution.isError, false);
        // A local observer outside both workspaces records the actual first write, not a restore outcome.
        const off = ctx.on('fs/observed', (target, observation, actor) => {
          if (i === 0 && actor?.agent?.id === sessionId && actor.name === 'write'
              && observation.kind === 'present' && ctx.fs.processPath(target) === files[0]) {
            writeFileSync(witness, JSON.stringify({ sessionId, callId: actor.callId }), { flag: 'wx', mode: 0o600 });
          }
        });
        const write = await host.turn({ id: sessionId }, 'change own note', 'write',
          { file_path: file, content: after[i] }).finally(off);
        assert.equal(write.execution.isError, false);
        assert.equal(await readFile(files[i], 'utf8'), after[i]);
        if (!i) assert.deepEqual(JSON.parse(await readFile(witness, 'utf8')), { sessionId, callId: write.call.data.callId });
        report.refs.push({ workspaceId, sessionId, permission, requests: [read.requestId, write.requestId] });
      }
    } else {
      assert.equal(report.hostId, hot.hostId);
      report.refs = hot.refs;
    }
    const [a, b] = report.refs;
    assert.notEqual(a.sessionId, b.sessionId);
    stage = 'history';
    report.history = [];
    for (const [i, ref] of report.refs.entries()) {
      const entry = await history(host, ref, dirs[i]);
      assert.deepEqual(entry.prompts, ref.requests);
      report.history.push(entry);
    }
    report.before = await snapshot();
    const streams = report.streams, tools = report.tools;
    if (cold) {
      stage = 'cold-receipt';
      assert.deepEqual(report.history, hot.history);
      assert.deepEqual(report.before, hot.after);
      for (const ref of report.refs) {
        const current = await ui.view(ref.sessionId);
        assert.deepEqual(current.actions, []);
        assert.ok(current.labels.some(s => s.includes('没有可用的本机文件检查点')));
      }
      // A recorder is process-local. An old action is not a new authorization.
      stage = 'expired-action';
      const refusal = await ui.restore(a.sessionId, hot.action);
      assert.match(refusal, /无法恢复|保留较新的内容/);
      assert.equal(streams, 0);
      assert.equal(tools, 0);
    } else {
      stage = 'two-previews';
      const previews = [];
      for (const [i, ref] of report.refs.entries()) {
        const view = await ui.view(ref.sessionId);
        const seq = report.history[i].checkpoint;
        assert.deepEqual(ctx.workspaceChanges.summary(ref.sessionId, seq).files.map(x => x.path), [file]);
        for (const [label, value] of [['文件', file], ['当前内容', after[i]], ['恢复为', before[i]]]) {
          assert.ok(view.labels.includes(label + ' ' + JSON.stringify(value)));
        }
        assert.deepEqual(view.actions, [{ id: 'restore-file', args: { seq, index: 0 } }]);
        previews.push(view);
      }
      stage = 'restore-A';
      report.action = previews[0].actions[0];
      assert.equal(await ui.restore(a.sessionId, report.action), '已恢复所选文件的内容。');
      const refreshed = await ui.view(a.sessionId);
      assert.deepEqual(refreshed.actions, []);
      assert.ok(refreshed.labels.includes('已恢复文件 ' + JSON.stringify(file)));
      assert.deepEqual(await ui.view(b.sessionId), previews[1]);
    }
    stage = 'postconditions';
    report.after = await snapshot();
    assert.deepEqual(report.after.slice(1), report.before.slice(1));
    if (cold) assert.deepEqual(report.after, hot.after);
    else assert.notEqual(report.before[0].sha256, report.after[0].sha256);
    assert.deepEqual(report.after.map(x => x.sha256).slice(0, 2), [digest(before[0]), digest(after[1])]);
    assert.deepEqual(report.received, [{ method: 'POST', path: invokePath, status: 200 }]);
    for (const [i, ref] of report.refs.entries()) {
      assert.deepEqual(await history(host, ref, dirs[i]), report.history[i]);
      if (!cold) await ctx.sessions.flush(ctx.sessions.get(ref.sessionId));
    }
    assert.equal(report.streams, streams);
    assert.equal(report.tools, tools);
    assert.equal(host.network.blocked, 0);
  } finally {
    ui?.dispose();
    await offStream();
    await offTool();
    await host.close();
    report.closed = true;
    report.blocked = host.network.blocked;
  }
}

try {
  await run();
  assert.equal(report.blocked, 0);
  report.status = 'PASS';
} catch (error) {
  report.status = 'FAIL';
  report.failure = { stage, code: error.code ?? error.name,
    frame: error.stack?.split('\n').find(line => line.includes('file-checkpoint-scope.mjs:'))?.trim() };
  process.exitCode = 1;
}
await writeFile(join(output, phase + '.json'), JSON.stringify(report, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
