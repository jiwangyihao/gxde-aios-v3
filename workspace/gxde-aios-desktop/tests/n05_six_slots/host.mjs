// Drive the installed Host with private, synthetic records. No inference endpoint
// or injected contributions: the desktop discovers the three shipped packages.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdir, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const output = process.stdout.write.bind(process.stdout);
const diagnostic = process.stderr.write.bind(process.stderr);
const quiet = (_chunk, encoding, done) => { (typeof encoding === 'function' ? encoding : done)?.(); return true; };
process.stdout.write = process.stderr.write = quiet;
const reply = value => new Promise((resolve, reject) => output(JSON.stringify(value) + '\n', error => error ? reject(error) : resolve()));
const invokes = { topbar: 0, composer: 0, sidebar: 0, settings: 0, floating: 0, note: 0, other: 0 };
const ids = {}, sockets = new Set(), calls = [];
let host, input, rpc, workspaceEntryId, modelRequests = 0, connections = 0, stage = 'init';

function observeHttp(req) {
  if (req.method !== 'POST' || req.url.split('?')[0] !== '/dsh-go/v1/invoke') return;
  // Observe bytes consumed by the bridge without starting another body reader.
  const chunks = [], emit = req.emit;
  req.emit = function(event, ...args) {
    if (event === 'data') chunks.push(args[0]);
    if (event === 'end') {
      req.emit = emit;
      const { pkg, surface, id, scope, action, value } = JSON.parse(Buffer.concat(chunks));
      const session = Object.keys(ids).find(key => ids[key] === scope?.sessionId) ?? null;
      const key = `${pkg}/${surface}/${id}`;
      const slot = ({
        'gxde-plugin-workspace/session.actions/toggle-pin': 'topbar',
        'gxde-plugin-workspace/composer.actions/workspace-path': 'composer',
        'gxde-plugin-workspace/panel/session-pin': 'sidebar',
        'gxde-plugin-todo/panel/todo-overview': 'settings',
        'gxde-plugin-portal/panel/portal-staging': 'floating',
      })[key] ?? (surface === 'turn.note' || id === 'workspace-turn' ? 'note' : 'other');
      invokes[slot]++;
      calls.push({ slot, key, session, action, expectedRevision: value?.expectedRevision });
    }
    return emit.call(this, event, ...args);
  };
}

async function snapshot() {
  const { ctx } = host;
  const entry = ctx.get('loader').resolve(workspaceEntryId);
  const pinned = ctx.get('workspaceRegistry').pinnedSessionIds;
  const todos = await ctx.get('gxdeTodo').readUsers();
  const portal = ctx.get('gxdePortal');
  const staged = await portal.readSnapshot({ hostId: portal.hostId, workspaceId: null, sessionId: null });
  const turns = {};
  for (const [key, sessionId] of Object.entries(ids)) {
    const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 128 } });
    const events = page.records.filter(r => r.type === 'event').map(r => r.event);
    turns[key] = events.filter(e => e.type === 'turn/end').map(e => e.data.turn);
    assert.deepEqual(events.filter(e => e.type === 'turn/start').map(e => e.data.turn), turns[key]);
  }
  return {
    workspaceActive: !entry.disabled && entry.fiber !== undefined,
    pins: { A: pinned.includes(ids.A), B: pinned.includes(ids.B) }, turns,
    todoDone: todos.items[0].done, todoRevision: todos.items[0].revision,
    portalPinned: staged.items.find(i => i.name === 'N05 暂存条目').pinned, portalRevision: staged.revision,
    invokes, connections, modelRequests,
  };
}

async function main() {
  const runtimeDir = process.env.GXDE_RUNTIME_DIR;
  const home = process.env.HOME;
  const overlay = home + '/n05.patch.json';
  await writeFile(overlay, JSON.stringify([
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm', 'session-title-first-prompt-llm', 'session-title-all-prompts',
      'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http',
      'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics'].map(id => ({ id, disabled: true })),
  ]), { flag: 'wx', mode: 0o600 });

  stage = 'start-host';
  const load = createRequire(runtimeDir + '/package.json').resolve;
  const entryPath = await realpath(load('gxde-plugin-workspace'));
  const { startHost } = await import(runtimeDir + '/scripts/start-host.mjs');
  host = await startHost({ args: ['--host', '127.0.0.1', '--port', '0'], patchFiles: [overlay] });
  const { ctx } = host;
  const loader = ctx.get('loader');
  const entry = [...loader.entries()].find(c => {
    const name = c.options?.name;
    return !c.disabled && c.fiber && (name === entryPath || (typeof name === 'string' && name.startsWith('file:') && fileURLToPath(name) === entryPath));
  });
  assert.ok(entry, 'workspace entry missing');
  workspaceEntryId = entry.id;
  const address = new URL(ctx.get('webApp').getAdvertisedUrl());
  const launchUrl = ctx.get('connection').authenticatedUrl(address.href);
  const login = await fetch(launchUrl, { redirect: 'manual' });
  const cookie = login.headers.getSetCookie().find(v => v.startsWith('dsh-auth-'))?.split(';', 1)[0];
  assert.ok(cookie);
  await login.body?.cancel();
  rpc = async (method, args) => {
    const res = await fetch(new URL('/api/' + method, address), {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: { cookie, 'content-type': 'application/json' },
      body: JSON.stringify({ type: 'client-request', method, rpcId: randomUUID(), payload: { args } }),
    });
    const frame = await res.json();
    assert.equal(res.status, 200);
    assert.equal(frame.result.ok, true, method);
    return frame.result.value;
  };

  stage = 'seed';
  ctx.on('llm/stream', (_request, next) => { modelRequests++; return next(); }, { global: true });
  const projectDir = home + '/project';
  await mkdir(projectDir, { mode: 0o700 });
  const { workspace } = await rpc('workspace/create', { request: { path: projectDir } });
  await rpc('workspace/rename', { request: { workspaceId: workspace.workspaceId, title: 'N05 Workspace' } });
  for (const key of ['A', 'B']) {
    const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
    ids[key] = sessionId;
    await rpc('session/rename', { request: { sessionId, title: `Slot ${key}` } });
  }
  const { AssistantStreamAccumulator, createUserMessage, createAssistantMessage } = await import(load('@deepseek-ai/dsh-llm'));
  const session = ctx.get('sessions').get(ids.A);
  const text = '发布清单已归入工作区。';
  const stream = new AssistantStreamAccumulator();
  stream.push({ time: Date.now(), chunk: { type: 'text-delta', index: 0, text } });
  const message = createAssistantMessage({ content: [{ type: 'text', text }], source: { provider: 'synthetic-history', model: 'stored-record' } });
  session.append('turn/start', { turn: 1 });
  session.append('step/start', { turn: 1, step: 1 });
  session.append('user/message', createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: '整理发布清单' }] }), { surfaceOp: 'append' });
  session.append('assistant/message', { turn: 1, step: 1, message, stream: stream.snapshot() }, { surfaceOp: 'append' });
  session.append('step/end', { turn: 1, step: 1 });
  session.append('turn/end', { turn: 1, reason: { kind: 'completed' } });
  await ctx.get('sessions').flush(session);
  const todo = ctx.get('gxdeTodo');
  const item = await todo.addUser(todo.owner, '完成六位置声明式扩展验收');
  const portal = ctx.get('gxdePortal');
  const scope = { hostId: portal.hostId, workspaceId: null, sessionId: null };
  await portal.stage(scope, { kind: 'text', name: 'N05 暂存条目', text: '发布清单：整理项目资料' }, 0);

  const server = ctx.get('webServer').server;
  server.prependListener('request', observeHttp);
  server.prependListener('upgrade', (req, socket) => {
    if (req.url.split('?')[0] !== '/dsh-go/v1/stream') return;
    connections++;
    sockets.add(socket);
    socket.once('close', () => sockets.delete(socket));
  });
  stage = 'ready';
  await reply({ ready: true, launchUrl, projectDir });
  input = createInterface({ input: process.stdin, crlfDelay: Infinity, terminal: false });
  for await (const cmd of input) {
    stage = cmd;
    if (cmd === 'quit') { await reply({ stopping: true }); break; }
    if (cmd === 'disable-workspace' || cmd === 'enable-workspace') {
      await loader.update(workspaceEntryId, { disabled: cmd === 'disable-workspace' });
      await loader.await();
    } else if (cmd === 'disconnect') {
      assert.equal(sockets.size, 1);
      for (const socket of sockets) socket.destroy();
    } else if (cmd === 'revise-todo') {
      const current = (await todo.readUsers()).items[0];
      await todo.updateUser({ ...todo.owner, id: item.id }, { text: '复核扩展验收结果' }, current.revision);
    } else if (cmd === 'revise-portal') {
      await portal.stage(scope, { kind: 'text', name: '复核条目', text: '检查发布清单' }, (await portal.readSnapshot(scope)).revision);
    } else if (cmd === 'calls') { await reply(calls); continue; }
    else assert.equal(cmd, 'observe');
    await reply(await snapshot());
  }
}

try { await main(); }
catch (error) {
  process.exitCode = 1;
  diagnostic(`N05_HOST_FAILED(${stage}): ${error.name} ${error.code ?? ''}\n${error.stack?.split('\n').filter(line => line.startsWith('    at ')).slice(0, 4).join('\n')}\n`);
} finally {
  input?.close();
  if (host) await host.shutdown.shutdown(process.exitCode || 0);
}
