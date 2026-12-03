// Regression for the installed bridge's post-admission dispatch, not a nonowner HTTP login.
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import { mountWorkspacePanel } from '../dist/panel.js';

const pkg = 'gxde-plugin-workspace', id = 'session-pin';
const denied = '仅主机所有者可查看或修改会话置顶。';
const text = { type: 'text', text: denied }, toast = { type: 'toast', text: denied };
const bridge = import.meta.resolve('dsh-go-bridge');
const [{ NativeCore }, { createNativeRoutes }, { LIMITS }] = await Promise.all(
  ['core', 'routes', 'limits'].map(mod => import(new URL('./native/' + mod + '.js', bridge))));

export async function checkPinAuthority(ctx, sessionId) {
  const peer = ctx.get('connection').createPeer({ principal: { kind: 'share-viewer', shareId: 'pin-test',
    actor: { providerId: 'private', tenantId: 'test', subjectId: 'reader' } }, interactions: 'none' });
  const cleanups = [], results = [];
  let admission, businessAccesses = 0;
  const core = new NativeCore({ get: name => name === 'connection' ? admission : ctx.get(name) }, LIMITS, '0.4.0');
  const routes = createNativeRoutes(core);
  try {
    const entry = [...ctx.get('loader').entries()].find(e => !e.disabled && e.fiber && core.locate(e)?.pkg === pkg);
    assert.ok(entry, 'The shipping Workspace bundle must be active');
    const caller = { fiber: entry.fiber, effect: fn => { const stop = fn(); cleanups.push(stop); return stop; } };
    // Use a separate registration table and the actual plugin. Business services must be untouched on denial.
    const child = { dshGo: Object.create(core.service, { ctx: { value: caller } }) };
    for (const name of ['workspaceRegistry', 'workspaceController', 'sessionController']) {
      Object.defineProperty(child, name, { get() { businessAccesses++; throw Error('Restricted business read/write'); } });
    }
    mountWorkspacePanel({ inject(_services, register) { register(child); } });
    const def = core.registration(pkg, 'panels', id).def;
    const scope = { sessionId };
    assert.deepEqual(await def.view(scope, {}), text);
    for (const action of ['pin-session', 'unpin-session']) assert.deepEqual(await def.actions[action](scope, {}), { toast: denied });
    results.push({ admission: 'callback-without-authority', view: text, action: toast });
    for (const mode of ['restricted-peer', 'rejected-admission', 'missing-admission']) {
      const record = { admission: mode };
      for (const action of [null, 'pin-session', 'unpin-session']) {
        const path = action ? '/dsh-go/v1/invoke' : '/dsh-go/v1/views/' + pkg + '/' + id;
        const url = new URL(path, 'http://fixture.invalid');
        url.searchParams.set('sessionId', sessionId);
        const body = { v: 1, pkg, id, surface: 'panel', action, scope };
        const req = Readable.from(action ? [Buffer.from(JSON.stringify(body))] : []);
        req.method = action ? 'POST' : 'GET'; req.headers = { 'content-type': 'application/json' };
        admission = mode === 'missing-admission' ? undefined : { admit(current) {
          assert.equal(current, req);
          return mode === 'restricted-peer' ? { peer } : { rejection: 403 };
        } };
        let status, reply;
        const res = { writeHead(code) { status = code; }, end(data) { reply = JSON.parse(data); } };
        assert.equal(await routes.handle(req, res, path, url), true);
        assert.equal(status, 200, JSON.stringify(reply));
        if (!action) {
          assert.deepEqual(reply.view, text); assert.equal(reply.data, null); record.view = reply.view;
        } else {
          assert.deepEqual(reply, { v: 1, effects: [toast], issues: [] }); record[action] = reply.effects;
        }
      }
      results.push(record);
    }
    assert.equal(businessAccesses, 0);
    return { boundary: 'isolated post-admission dispatch; no nonowner HTTP credential', principal: peer.principal.kind,
      businessAccesses, cases: results };
  } finally { routes.dispose(); for (const stop of cleanups.reverse()) stop(); core.dispose(); await peer.dispose(); }
}
