// Observe the installed plugin on the stock distribution, never call its panel/action handlers directly.
import assert from 'node:assert/strict';
import { channel } from 'node:diagnostics_channel';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { checkView } from '@dsh-go/plugin-kit/check';
import { contextHome } from '../../../test/context-host.mjs';
import { writeCapture } from './capture.mjs';
import { checkPinAuthority } from './session-pin-authority.mjs';

const mode = process.argv[2];
assert.ok(mode === 'fresh' || mode === 'cold');
const { home, workspace: directory } = await contextHome(mode === 'fresh' ? 'restartable' : 'reopen');
const pkg = 'gxde-plugin-workspace', id = 'session-pin';
const viewPath = '/dsh-go/v1/views/' + pkg + '/' + id, invokePath = '/dsh-go/v1/invoke';
const caps = 'v=1&app=0.10.0&locale=zh-CN&surfaces=panels,session.tab&components=text,stack,actions';
const overlay = join(home, 'pin-test.patch.json'), identities = join(home, 'pin-sessions.json');
if (mode === 'fresh') {
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'directory-picker', 'open-in-app'];
  await writeFile(overlay, JSON.stringify([...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } }]), { mode: 0o600, flag: 'wx' });
}
const { startHost } = await import('../../../scripts/start-host.mjs');
const { ctx, shutdown } = await startHost({ patchFiles: [overlay], args: ['--port', '0'] });
const server = ctx.get('webServer'), origin = new URL(ctx.get('webApp').getAdvertisedUrl());
const received = [], changes = [], cases = [];
const requests = channel('http.server.request.start');
const observe = ({ request: req, response: res }) => {
  if (req.socket.localPort !== server.port || req.url !== invokePath || req.method !== 'POST') return;
  // Do not read/alter the body, authentication headers or response stream.
  const row = { ordinal: received.length + 1, method: req.method, path: req.url, status: null };
  received.push(row); res.once('finish', () => { row.status = res.statusCode; });
};
requests.subscribe(observe);
const disposeChanges = ctx.on('domain/changed', delta => {
  if (delta.domain === 'workspace' && delta.table === '' && delta.operation === 'put') {
    changes.push([...delta.value.pinnedSessionIds]);
  }
}, { global: true });
let prompts = 0, modelCalls = 0;
const offSession = ctx.on('session/event', (_session, event) => { if (event.type === 'user/message') prompts++; }, { global: true });
const offModel = ctx.on('llm/stream', () => { modelCalls++; throw new Error('No model request belongs to a pin action'); }, { global: true, prepend: true });
try {
  assert.equal(ctx.get('profileContext').name, 'web');
  assert.ok(ctx.get('profileContext').startedBundles.includes('@deepseek-ai/dsh-base'));
  assert.equal(origin.hostname, '127.0.0.1'); assert.equal(origin.protocol, 'http:');
  assert.equal(Number(origin.port), server.port);
  const login = await fetch(ctx.get('connection').authenticatedUrl(origin.href), { redirect: 'manual' });
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  assert.ok([302, 303].includes(login.status) && cookie, 'Official login did not establish a cookie');
  await login.body?.cancel();
  const registry = ctx.get('workspaceRegistry'), service = ctx.get('gxdeWorkspace');
  let target, guard, archived;
  if (mode === 'fresh') {
    const { ref } = await service.openDirectory(directory);
    ({ sessionId: target } = await service.createSession(ref));
    ({ sessionId: guard } = await service.createSession(ref));
    ({ sessionId: archived } = await service.createSession(ref));
    await ctx.get('workspaceController').archiveSession({ sessionId: archived });
    await ctx.get('workspaceController').pinSession({ sessionId: guard });
    // Test control identities only; all subsequent pin reads come from DSH.
    await writeFile(identities, JSON.stringify({ target, guard, archived }), { flag: 'wx', mode: 0o600 });
  } else ({ target, guard, archived } = JSON.parse(await readFile(identities, 'utf8')));
  assert.equal(new Set([target, guard, archived]).size, 3);
  const readPins = () => [...registry.pinnedSessionIds];
  const initial = readPins();
  assert.deepEqual(initial, mode === 'fresh' ? [guard] : [target, guard]);
  const get = async path => {
    const response = await fetch(new URL(path, origin), { headers: { cookie }, redirect: 'error' });
    assert.equal(response.status, 200); return response.json();
  };
  const list = await get('/dsh-go/v1/contributions?' + caps);
  const plugin = list.plugins.find(x => x.pkg === pkg);
  assert.ok(plugin?.native && plugin.state === 'ok');
  const declaration = plugin.contributes.panels.find(x => x.id === id);
  assert.equal(declaration?.ready, true); assert.equal(declaration.title, '会话置顶');
  assert.deepEqual(declaration.placement, ['session.tab']);
  assert.ok(plugin.contributes.panels.some(x => x.id === 'group' && x.ready));
  const view = async sid => {
    const doc = await get(viewPath + '?' + caps + (sid === undefined ? '' : '&sessionId=' + encodeURIComponent(sid)));
    assert.equal(doc.v, 1); assert.equal(doc.pkg, pkg); assert.equal(doc.id, id);
    const validation = checkView(doc.view, { budget: 'panel', data: doc.data });
    assert.ok(validation.ok && !validation.fatal && !validation.placeholders); return doc;
  };
  function control(doc, pinned) {
    assert.equal(doc.view.type, 'stack');
    const [label, buttons] = doc.view.children;
    assert.equal(label.text, pinned ? '当前会话已置顶' : '当前会话未置顶');
    assert.equal(buttons.type, 'actions'); assert.equal(buttons.items.length, 1);
    const item = buttons.items[0];
    assert.equal(item.label, pinned ? '取消置顶' : '置顶此会话');
    assert.equal(item.action.id, pinned ? 'unpin-session' : 'pin-session');
    assert.deepEqual(item.action.args ?? {}, {});
    return item.action;
  }
  async function invoke(tag, action, sid, options = {}) {
    const before = readPins(), first = received.length, cursor = changes.length;
    const body = { v: 1, pkg, id, surface: 'panel', action, scope: sid ? { sessionId: sid } : {},
      ...(options.value === undefined ? {} : { value: options.value }) };
    const response = await fetch(new URL(invokePath, origin), { method: 'POST', redirect: 'error',
      headers: { 'content-type': 'application/json', ...(options.anonymous ? {} : { cookie }) }, body: JSON.stringify(body) });
    const reply = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null;
    if (reply === null) await response.body?.cancel();
    const requests = received.slice(first);
    assert.equal(requests.length, 1, 'Exactly one POST must reach the actual listener');
    assert.equal(requests[0].status, response.status);
    const receipt = { tag, request: body, received: requests[0], status: response.status, reply, before, after: readPins(), writes: changes.slice(cursor) };
    cases.push(receipt); return receipt;
  }
  const noWrite = r => { assert.deepEqual(r.after, r.before); assert.deepEqual(r.writes, []); };
  const before = await view(target), button = control(before, mode === 'cold');
  const guardBefore = await view(guard); control(guardBefore, true);
  if (mode === 'fresh') {
    const unauth = await invoke('anonymous', button.id, target, { anonymous: true });
    assert.equal(unauth.status, 401); noWrite(unauth);
    const unknown = await invoke('unknown-action', 'not-a-declared-action', target);
    assert.equal(unknown.status, 409); assert.equal(unknown.reply.error.code, 'no-handler'); noWrite(unknown);
    const wrong = await invoke('payload-cannot-retarget', button.id, target, { value: { sessionId: guard } });
    assert.equal(wrong.status, 200); assert.ok(wrong.reply.effects.some(x => x.type === 'toast')); noWrite(wrong);
    for (const [tag, sid] of [['missing-scope', undefined], ['archived-scope', archived]]) {
      const inactive = await view(sid); assert.equal(inactive.view.type, 'text');
      const stale = await invoke(tag, button.id, sid);
      assert.equal(stale.status, 200); assert.ok(stale.reply.effects.some(x => x.type === 'toast')); noWrite(stale);
    }
  }
  const changed = await invoke(mode === 'fresh' ? 'pin-once' : 'unpin-once', button.id, target, { value: button.args ?? {} });
  assert.equal(changed.status, 200);
  assert.deepEqual(changed.reply, { v: 1, effects: [{ type: 'refresh', id }], issues: [] });
  assert.deepEqual(changed.after, mode === 'fresh' ? [target, guard] : [guard]);
  assert.deepEqual(changed.writes, [changed.after], 'The host must commit exactly one durable Workspace change');
  const after = await view(target); control(after, mode === 'fresh');
  control(await view(guard), true);
  // A repeated desired-state command is not a toggle or a second durable write.
  const replay = await invoke('repeated-desired-state', button.id, target);
  assert.deepEqual(replay.reply, changed.reply); noWrite(replay);
  assert.equal(prompts, 0); assert.equal(modelCalls, 0);
  const authority = mode === 'fresh' ? await checkPinAuthority(ctx, target) : undefined;
  const report = { mode, consumer: 'authenticated HTTP client (not a Qt click)', pid: process.pid,
    officialProfile: ctx.get('profileContext').name, bundles: ctx.get('profileContext').startedBundles,
    target, guard, archived, initial, declaration, before, after, cases, final: readPins(), prompts, modelCalls, authority };
  // Never export launch URLs, headers, credentials, workspace directories, session logs or titles.
  const encoded = JSON.stringify(report);
  assert.ok(!encoded.includes(cookie) && !encoded.includes(home) && !/[?&]token=/.test(encoded));
  await writeCapture('workspace-session-pin-' + mode + '.json', report);
  console.log('WORKSPACE_SESSION_PIN ' + JSON.stringify({ mode, pid: process.pid, target, final: report.final, transition: changed.writes.length }));
} finally {
  requests.unsubscribe(observe); offSession(); offModel(); disposeChanges(); await shutdown.shutdown(0);
}
