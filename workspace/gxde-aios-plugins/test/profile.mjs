// Real distribution host, private HOME, no model request or browser launch.
import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { contextHome } from './context-host.mjs';

const { home, workspace: directory } = await contextHome();
process.env.M9_TEST_HOME = home;
process.env.XDG_STATE_HOME = join(home, 'state');
await mkdir(process.env.XDG_STATE_HOME, { mode: 0o700 });
const overlay = join(home, 'test.patch.json');
await writeFile(overlay, JSON.stringify([
  { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
  { id: 'session-controller', config: { nativeOpen: false } },
]));
const { startHost } = await import('../scripts/start-host.mjs');
const { ctx, shutdown } = await startHost({ patchFiles: [overlay], args: ['--port', '0'] });
try {
  assert.equal(ctx.get('profileContext').startedBundles[0], '@deepseek-ai/dsh-base');
  const workspace = ctx.get('gxdeWorkspace'), portal = ctx.get('gxdePortal'), todo = ctx.get('gxdeTodo');
  const { ref } = await workspace.openDirectory(directory);
  assert.equal(portal.hostId, ref.hostId);
  assert.equal(todo.hostId, ref.hostId);
  const scope = { ...ref, sessionId: null };
  const task = await todo.addUser(scope, 'Check attachments');
  const staged = await portal.stage(scope, { kind: 'text', text: 'private draft' }, 0);
  assert.equal(todo.getUser(task).text, 'Check attachments');
  assert.equal(portal.snapshot(scope).items[0].id, staged.item.id);
  assert.equal(portal.snapshot(scope).items[0].text, 'private draft');
  for (const name of ['gxdeAccountCost', 'gxdeSearchPolicy', 'gxdeRemoteCompanion', 'gxdeDesktopControl']) {
    assert.equal(ctx.get(name), undefined, name + ' is not part of the official distribution');
  }
  assert.equal(ctx.get('browserUse'), undefined, 'Browser control is not implicitly enabled');
  const origin = ctx.get('webApp').getAdvertisedUrl();
  const caps = 'v=1&app=0.10.0&surfaces=panels,turn.note&locale=en-US';
  const contributions = new URL('/dsh-go/v1/contributions?' + caps, origin);
  assert.equal((await fetch(contributions)).status, 401);
  const login = await fetch(ctx.get('connection').authenticatedUrl(origin), { redirect: 'manual' });
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  assert.ok(cookie);
  const headers = { cookie };
  const response = await fetch(contributions, { headers });
  assert.equal(response.status, 200);
  const { plugins } = await response.json();
  const row = plugins.find(plugin => plugin.pkg === 'gxde-plugin-workspace');
  assert.equal(row?.state, 'ok');
  assert.equal(row.contributes.panels.find(panel => panel.id === 'group')?.ready, true);
  const panel = await fetch(new URL('/dsh-go/v1/views/gxde-plugin-workspace/group?' + caps, origin), { headers });
  assert.equal(panel.status, 200);
  const { view, data } = await panel.json();
  assert.deepEqual(view, { type: 'text', text: { $: 'data.label' } });
  assert.equal(data.label, 'No workspace selected');
  console.log('GXDE_PROFILE_VERIFIED');
} finally {
  await shutdown.shutdown(0);
}
