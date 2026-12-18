// Verify all 6 N05 declarative UI slots against real production plugins over dsh-go-bridge.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { checkView } from '@dsh-go/plugin-kit/check';
import { contextHome } from './context-host.mjs';

const { home, workspace: directory } = await contextHome('restartable');
const overlay = join(home, 'slots-test.patch.json');
const disabled = [
  'ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm',
  'session-title-first-prompt-llm', 'session-title-all-prompts',
  'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
  'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
  'directory-picker', 'open-in-app',
];
await writeFile(overlay, JSON.stringify([
  ...disabled.map(id => ({ id, disabled: true })),
  { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
  { id: 'session-controller', config: { nativeOpen: false } },
]), { mode: 0o600, flag: 'wx' });

const { startHost } = await import('../scripts/start-host.mjs');
const { ctx, shutdown } = await startHost({ patchFiles: [overlay], args: ['--port', '0'] });
const origin = new URL(ctx.get('webApp').getAdvertisedUrl());
const login = await fetch(ctx.get('connection').authenticatedUrl(origin.href), { redirect: 'manual' });
const cookie = login.headers.getSetCookie().find(v => v.startsWith('dsh-auth-'))?.split(';', 1)[0];
assert.ok(cookie);
await login.body?.cancel();

const rpc = async (method, args = {}) => {
  const rpcId = randomUUID();
  const res = await fetch(new URL('/api/' + method, origin), {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
    headers: { cookie, 'content-type': 'application/json' },
    body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } }),
  });
  const frame = await res.json();
  assert.equal(res.status, 200);
  assert.equal(frame.result.ok, true);
  return frame.result.value;
};

const caps = 'v=1&app=0.10.0&locale=zh-CN&surfaces=composer.actions,message.actions,composer.strip,panels,composer.tools,session.actions,plugin,turn.note&components=stack,row,text,metric,chart,compare,steps,callout,options,confirm,list,keyValue,progress,table,actions,image';
const getJson = async (path) => {
  const res = await fetch(new URL(path, origin), { headers: { cookie }, signal: AbortSignal.timeout(8000) });
  assert.equal(res.status, 200, `${path} -> ${res.status}`);
  return res.json();
};
const invoke = async (body) => {
  const res = await fetch(new URL('/dsh-go/v1/invoke', origin), {
    method: 'POST', headers: { cookie, 'content-type': 'application/json' },
    body: JSON.stringify({ v: 1, locale: 'zh-CN', userGesture: true, ...body }),
    signal: AbortSignal.timeout(8000),
  });
  return { status: res.status, body: await res.json() };
};

try {
  // 1. Seed real workspace + two sessions + real todo + real portal staged item
  await mkdir(directory, { recursive: true, mode: 0o700 });
  const { workspace } = await rpc('workspace/create', { request: { path: directory } });
  await rpc('workspace/rename', { request: { workspaceId: workspace.workspaceId, title: 'N05 Lab' } });
  const { sessionId: sessionA } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
  const { sessionId: sessionB } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });

  const todoService = ctx.get('gxdeTodo');
  const addedTodo = await todoService.addUser(todoService.owner, '完成六槽实机核验');
  assert.equal(addedTodo.done, false);

  const portalService = ctx.get('gxdePortal');
  const portalScope = { hostId: portalService.hostId, workspaceId: null, sessionId: null };
  const stagedResult = await portalService.stage(portalScope, { kind: 'text', name: 'N05 摘要', text: 'Floating panel real item' }, 0);
  const staged = stagedResult.snapshot;
  assert.equal(staged.items.length, 1);
  const stagedItem = stagedResult.item;

  // 2. Verify /dsh-go/v1/contributions advertises all 6 slots with ready: true
  const catalog = await getJson('/dsh-go/v1/contributions?' + caps);
  const wsPlugin = catalog.plugins.find(p => p.pkg === 'gxde-plugin-workspace');
  const todoPlugin = catalog.plugins.find(p => p.pkg === 'gxde-plugin-todo');
  const portalPlugin = catalog.plugins.find(p => p.pkg === 'gxde-plugin-portal');
  assert.ok(wsPlugin?.native && wsPlugin.state === 'ok');
  assert.ok(todoPlugin?.native && todoPlugin.state === 'ok');
  assert.ok(portalPlugin?.native && portalPlugin.state === 'ok');

  assert.equal(wsPlugin.contributes['session.actions'].find(x => x.id === 'toggle-pin')?.ready, true);
  assert.equal(wsPlugin.contributes['composer.actions'].find(x => x.id === 'workspace-path')?.ready, true);
  const strip = wsPlugin.contributes['composer.strip'].find(x => x.id === 'workspace-status');
  assert.equal(strip?.ready, true);
  assert.equal(strip?.tappable, true);
  assert.equal(strip?.live, true);
  assert.equal(wsPlugin.contributes.panels.find(x => x.id === 'session-pin')?.ready, true);
  assert.equal(wsPlugin.contributes['turn.note'].find(x => x.id === 'workspace-turn')?.ready, true);
  const todoPanel = todoPlugin.contributes.panels.find(x => x.id === 'todo-overview');
  assert.equal(todoPanel?.ready, true);
  assert.deepEqual(todoPanel.placement, ['features', 'plugin']);
  const portalPanel = portalPlugin.contributes.panels.find(x => x.id === 'portal-staging');
  assert.equal(portalPanel?.ready, true);
  assert.deepEqual(portalPanel.placement, ['chat.panel']);

  // 3. Topbar (session.actions): toggle-pin pins A, refuses missing session, unpins A
  const registry = ctx.get('workspaceRegistry');
  assert.equal(registry.pinnedSessionIds.includes(sessionA), false);
  const badTopbar = await invoke({ pkg: 'gxde-plugin-workspace', surface: 'session.actions', id: 'toggle-pin', scope: {} });
  assert.equal(badTopbar.status, 200);
  assert.equal(registry.pinnedSessionIds.length, 0);
  const pinRes = await invoke({ pkg: 'gxde-plugin-workspace', surface: 'session.actions', id: 'toggle-pin', scope: { sessionId: sessionA } });
  assert.equal(pinRes.status, 200);
  assert.equal(pinRes.body.effects[0]?.type, 'toast');
  assert.equal(registry.pinnedSessionIds.includes(sessionA), true);
  assert.equal(registry.pinnedSessionIds.includes(sessionB), false);
  const unpinRes = await invoke({ pkg: 'gxde-plugin-workspace', surface: 'session.actions', id: 'toggle-pin', scope: { sessionId: sessionA } });
  assert.equal(unpinRes.status, 200);
  assert.equal(registry.pinnedSessionIds.includes(sessionA), false);

  // 4. Composer (composer.actions + live composer.strip)
  const badComposer = await invoke({ pkg: 'gxde-plugin-workspace', surface: 'composer.actions', id: 'workspace-path', scope: { sessionId: 'nonexistent-session' } });
  assert.equal(badComposer.status, 200);
  assert.ok(!badComposer.body.effects.some(e => e.type === 'insert'));
  const insRes = await invoke({ pkg: 'gxde-plugin-workspace', surface: 'composer.actions', id: 'workspace-path', scope: { sessionId: sessionA } });
  assert.equal(insRes.status, 200);
  const insertEffect = insRes.body.effects.find(e => e.type === 'insert');
  assert.ok(insertEffect?.text.includes('N05 Lab') && insertEffect.text.includes(directory));

  // Live composer.strip WebSocket subscription updates when session pin toggles
  const wsUrl = new URL('/dsh-go/v1/stream', origin);
  wsUrl.protocol = 'ws:';
  const ws = new WebSocket(wsUrl, { headers: { cookie } });
  const received = [];
  ws.addEventListener('message', ev => received.push(JSON.parse(ev.data)));
  const waitFor = (pred, label = '') => new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error('WS timeout ' + label + ': ' + JSON.stringify(received))), 5000);
    const check = () => {
      const found = received.find(pred);
      if (found) { clearTimeout(t); resolve(found); }
      else setTimeout(check, 25);
    };
    check();
  });
  await once(ws, 'open', { signal: AbortSignal.timeout(5000) });
  ws.send(JSON.stringify({ t: 'hello', v: [1], locale: 'zh-CN' }));
  await waitFor(f => f.t === 'welcome', 'welcome');
  ws.send(JSON.stringify({ t: 'sub', sub: 's1', pkg: 'gxde-plugin-workspace', id: 'workspace-status', scope: { sessionId: sessionA } }));
  const firstStrip = await waitFor(f => f.t === 'data' && f.sub === 's1', 'firstStrip');
  assert.equal(firstStrip.data?.text, '工作区 · 未置顶');
  const pin2 = await invoke({ pkg: 'gxde-plugin-workspace', surface: 'session.actions', id: 'toggle-pin', scope: { sessionId: sessionA } });
  assert.equal(pin2.status, 200, JSON.stringify(pin2));
  assert.equal(registry.pinnedSessionIds.includes(sessionA), true, JSON.stringify(pin2));
  const cat2 = await getJson('/dsh-go/v1/contributions?' + caps);
  const issues2 = cat2.plugins.find(p => p.pkg === 'gxde-plugin-workspace')?.issues;
  const nextStrip = await waitFor(f => (f.t === 'data' || f.t === 'patch') && f.sub === 's1' && (f.data?.text === '工作区 · 已置顶' || f.merge?.text === '工作区 · 已置顶'), 'nextStrip pin2=' + JSON.stringify(pin2) + ' issues=' + JSON.stringify(issues2));
  assert.ok(nextStrip);
  ws.close();

  // 5. Settings (panels features+plugin -> gxde-plugin-todo/todo-overview)
  const todoView = await getJson('/dsh-go/v1/views/gxde-plugin-todo/todo-overview?' + caps);
  const todoCheck = checkView(todoView.view, { budget: 'panel', data: todoView.data });
  assert.equal(todoCheck.ok, true, JSON.stringify(todoCheck));
  const toggleTodoRes = await invoke({
    pkg: 'gxde-plugin-todo', surface: 'panel', id: 'todo-overview', action: 'toggle-todo',
    value: { id: addedTodo.id, expectedRevision: addedTodo.revision, done: true }, scope: {},
  });
  assert.equal(toggleTodoRes.status, 200);
  assert.equal((await todoService.readUsers()).items[0].done, true);
  // Stale revision must be refused without flipping back
  const staleTodoRes = await invoke({
    pkg: 'gxde-plugin-todo', surface: 'panel', id: 'todo-overview', action: 'toggle-todo',
    value: { id: addedTodo.id, expectedRevision: addedTodo.revision, done: false }, scope: {},
  });
  assert.equal(staleTodoRes.status, 200);
  assert.equal((await todoService.readUsers()).items[0].done, true);
  const copyTodo = await invoke({ pkg: 'gxde-plugin-todo', surface: 'panel', id: 'todo-overview', action: 'copy-summary', value: {}, scope: {} });
  assert.ok(copyTodo.body.effects.some(e => e.type === 'copy' && e.text.includes('完成六槽实机核验')));

  // 6. Floating panel (panels chat.panel -> gxde-plugin-portal/portal-staging)
  const portalView = await getJson('/dsh-go/v1/views/gxde-plugin-portal/portal-staging?' + caps);
  const portalCheck = checkView(portalView.view, { budget: 'panel', data: portalView.data });
  assert.equal(portalCheck.ok, true, JSON.stringify(portalCheck));
  const pinPortalRes = await invoke({
    pkg: 'gxde-plugin-portal', surface: 'panel', id: 'portal-staging', action: 'toggle-pin-item',
    value: { id: stagedItem.id, expectedRevision: staged.revision, pinned: true }, scope: {},
  });
  assert.equal(pinPortalRes.status, 200);
  assert.equal((await portalService.readSnapshot(portalScope)).items[0].pinned, true);
  // Stale revision must be refused without unpinning
  const stalePortalRes = await invoke({
    pkg: 'gxde-plugin-portal', surface: 'panel', id: 'portal-staging', action: 'toggle-pin-item',
    value: { id: stagedItem.id, expectedRevision: staged.revision, pinned: false }, scope: {},
  });
  assert.equal(stalePortalRes.status, 200);
  assert.equal((await portalService.readSnapshot(portalScope)).items[0].pinned, true);
  const copyPortal = await invoke({ pkg: 'gxde-plugin-portal', surface: 'panel', id: 'portal-staging', action: 'copy-staging-summary', value: {}, scope: {} });
  assert.ok(copyPortal.body.effects.some(e => e.type === 'copy' && e.text.includes('N05 摘要')));

  process.stdout.write('GXDE_ALL_SIX_UI_SLOTS_VERIFIED\n');
} finally {
  await shutdown.shutdown(0);
}
