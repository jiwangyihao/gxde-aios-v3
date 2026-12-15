// Account catalogs exercise the installed native adapter against owned loopbacks only.
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const isolation = await contextHome();
const freshKey = () => randomBytes(24).toString('hex');
const keys = {cn: freshKey(), sg: freshKey()};
const listings = {
  cn: [{id: 'cn-fast', name: 'CN Fast', context_window: 8192, max_output_tokens: 128}, {id: 'cn-plus'}],
  sg: [{id: 'sg-fast'}, {id: 'sg-plus'}],
};
let mode = 'normal', release;
const receipts = {cn: 0, sg: 0, rejected: 0};
const server = createServer((req, res) => {
  const region = /^\/(cn|sg)\/v1\/models$/.exec(req.url ?? '')?.[1];
  if (req.method !== 'GET' || !region || req.headers.authorization !== 'Bearer ' + keys[region] || req.headers.cookie) {
    receipts.rejected++; res.writeHead(403).end(); return;
  }
  receipts[region]++;
  if (mode === 'refused') { res.writeHead(403).end(); return; }
  const data = mode === 'empty' ? [] : mode === 'oversize'
    ? Array.from({length: 65}, (_, i) => ({id: 'too-many-' + i})) : listings[region];
  const respond = () => res.writeHead(200, {'content-type': 'application/json'}).end(JSON.stringify({data}));
  if (mode === 'hold') { release = respond; server.emit('catalog-held'); }
  else respond();
});
server.listen(0, '127.0.0.1'); await once(server, 'listening');
let host;
let phase = 'startup';
try {
  const origin = 'http://127.0.0.1:' + server.address().port;
  host = await startContextHost({...isolation, allowedOrigins: [origin]});
  const {ctx} = host;
  const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  const login = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  assert.ok(cookie); await login.body?.cancel();
  let credentialEvents = 0;
  ctx.on('credentials/reference-updated', () => { credentialEvents++; }, {global: true});
  const path = '/api/gxde/accounts';
  async function request(body, {legacy = false, authenticated = true, peerCookie = cookie} = {}) {
    const response = await fetch(new URL(path + (legacy ? '' : '?catalog=1'), url.origin), {
      method: body ? 'POST' : 'GET', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: {...(authenticated ? {cookie: peerCookie} : {}), ...(body ? {'content-type': 'application/json'} : {})},
      ...(body ? {body: JSON.stringify(body)} : {}),
    });
    const value = response.headers.get('content-type')?.startsWith('application/json') ? await response.json() : null;
    if (value === null) await response.body?.cancel();
    return {status: response.status, value};
  }
  async function snapshot() {
    const result = await request(); assert.equal(result.status, 200); return result.value;
  }
  const revisions = value => ({revision: value.revision, defaultRevision: value.defaultRevision});
  const row = (value, id) => value.accounts.find(account => account.id === id);
  const digest = async () => createHash('sha256').update(await readFile(ctx.get('profileContext').patchPath)).digest('hex');
  async function readonly(operation) {
    const before = await snapshot(), disk = await digest(), events = credentialEvents;
    const result = await operation(before);
    assert.deepEqual(await snapshot(), before);
    assert.equal(await digest(), disk);
    assert.equal(credentialEvents, events);
    return result;
  }
  async function create(region) {
    phase = 'create-' + region;
    const before = await snapshot();
    const result = await request({op: 'create', ...revisions(before), name: 'Same account name',
      baseURL: origin + '/' + region + '/v1', model: 'bootstrap-' + region, secret: keys[region]});
    assert.equal(result.status, 200);
    const added = result.value.accounts.find(account => !row(before, account.id));
    assert.ok(added); return added.id;
  }
  const cn = await create('cn'), sg = await create('sg');
  assert.notEqual(cn, sg);
  const nativeEntry = () => ctx.configEditor.entries().find(entry => entry.options.name === '@deepseek-ai/dsh-llm-pi-ai');
  const nativeAccount = id => nativeEntry().options.config.providers[id];
  const ref = nativeAccount(cn).apiKeyEnv;
  assert.notEqual(ref, nativeAccount(sg).apiKeyEnv);
  phase = 'legacy-read';
  const legacy = await request(undefined, {legacy: true});
  assert.equal(legacy.status, 200);
  assert.deepEqual(Object.keys(legacy.value).sort(), ['accounts', 'activeId', 'defaultRevision', 'revision']);
  for (const account of legacy.value.accounts)
    assert.deepEqual(Object.keys(account).sort(), ['baseURL', 'configured', 'id', 'model', 'name']);
  const discover = (before, id = cn, baseURL = row(before, id).baseURL) => request({op: 'discover', id, baseURL, ...revisions(before)});
  const edit = (before, id, fields = {}) => {
    const account = row(before, id);
    return {op: 'edit', id, ...revisions(before), name: account.name, baseURL: account.baseURL, model: account.model, ...fields};
  };
  const responses = {};
  phase = 'authorization';
  const noAdmission = receipts.cn + receipts.sg;
  responses.unauthorized = (await request(undefined, {authenticated: false})).status;
  assert.ok([401, 403].includes(responses.unauthorized));
  phase = 'endpoint-guard';
  responses.wrongEndpoint = (await readonly(before => discover(before, cn, origin + '/sg/v1'))).status;
  assert.equal(responses.wrongEndpoint, 400);
  assert.equal(receipts.cn + receipts.sg, noAdmission);
  phase = 'first-preview';
  let first = await readonly(before => discover(before));
  assert.equal(first.status, 200); assert.deepEqual(first.value.models, ['cn-fast', 'cn-plus']);
  assert.equal(nativeAccount(cn).apiKeyEnv, ref);
  const current = await snapshot();
  phase = 'replacement-key-refusal';
  const replacement = await readonly(before => request(edit(before, cn, {
    model: 'cn-plus', secret: freshKey(), catalog: {proof: first.value.proof, models: ['cn-plus', 'cn-fast']},
  })));
  responses.replacementKey = replacement.status;
  assert.equal(replacement.status, 400); assert.equal(replacement.value.error.code, 'catalog-credential-change');
  responses.revokedReplacement = (await readonly(before => request(edit(before, cn, {
    model: 'cn-plus', catalog: {proof: first.value.proof, models: ['cn-plus', 'cn-fast']},
  })))).status;
  assert.equal(responses.revokedReplacement, 409);
  first = await readonly(before => discover(before));
  assert.equal(first.status, 200);
  phase = 'account-proof-refusal';
  responses.wrongAccount = (await readonly(before => request(edit(before, sg, {
    model: 'cn-plus', catalog: {proof: first.value.proof, models: ['cn-plus', 'cn-fast']},
  })))).status;
  phase = 'incomplete-proof-refusal';
  responses.incomplete = (await readonly(before => request(edit(before, cn, {
    model: 'cn-plus', catalog: {proof: first.value.proof, models: ['cn-plus']},
  })))).status;
  assert.equal(responses.wrongAccount, 409); assert.equal(responses.incomplete, 409);
  phase = 'subject-proof-refusal';
  const peerUrl = new URL(url); peerUrl.pathname = '/connect';
  const peerLogin = await fetch(peerUrl, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const peerCookie = peerLogin.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  assert.ok(peerCookie && peerLogin.status === 302); await peerLogin.body?.cancel();
  responses.wrongSubject = (await readonly(before => request(edit(before, cn, {
    model: 'cn-plus', catalog: {proof: first.value.proof, models: ['cn-plus', 'cn-fast']},
  }), {peerCookie}))).status;
  assert.equal(responses.wrongSubject, 409);
  phase = 'first-catalog-save';
  const saved = await request(edit(current, cn, {
    model: 'cn-plus', catalog: {proof: first.value.proof, models: ['cn-plus', 'cn-fast']},
  }));
  assert.equal(saved.status, 200); assert.deepEqual(await snapshot(), saved.value);
  assert.deepEqual(row(saved.value, cn).models, ['cn-plus', 'cn-fast']);
  assert.deepEqual(row(saved.value, sg), row(current, sg));
  assert.equal(saved.value.activeId, current.activeId);
  assert.equal(nativeAccount(cn).apiKeyEnv, ref);
  assert.equal(nativeAccount(cn).models.find(model => model.id === 'cn-fast').contextWindow, 8192);
  const originalModels = structuredClone(nativeAccount(cn).models);
  phase = 'same-endpoint-edit';
  const sameEndpoint = await request(edit(saved.value, cn, {name: 'Renamed without discovery'}));
  assert.equal(sameEndpoint.status, 200); assert.deepEqual(nativeAccount(cn).models, originalModels);
  phase = 'credential-change';
  const credentialProof = await readonly(before => discover(before)); assert.equal(credentialProof.status, 200);
  keys.cn = freshKey();
  await ctx.credentials.set(ref, keys.cn);
  responses.changedCredential = (await readonly(before => request(edit(before, cn, {
    model: 'cn-fast', catalog: {proof: credentialProof.value.proof, models: ['cn-fast', 'cn-plus']},
  })))).status;
  assert.equal(responses.changedCredential, 409);
  phase = 'empty-preview-revocation';
  const proof = await readonly(before => discover(before)); assert.equal(proof.status, 200);
  mode = 'empty';
  responses.empty = (await readonly(before => discover(before))).status;
  assert.equal(responses.empty, 422);
  responses.revoked = (await readonly(before => request(edit(before, cn, {
    model: 'cn-fast', catalog: {proof: proof.value.proof, models: ['cn-fast', 'cn-plus']},
  })))).status;
  assert.equal(responses.revoked, 409);
  phase = 'refused-preview';
  mode = 'refused'; responses.refused = (await readonly(before => discover(before))).status;
  assert.equal(responses.refused, 502);
  phase = 'oversize-preview';
  mode = 'oversize'; responses.oversize = (await readonly(before => discover(before))).status;
  assert.equal(responses.oversize, 413);
  phase = 'stale-proof';
  mode = 'normal';
  const staleProof = await readonly(before => discover(before)); assert.equal(staleProof.status, 200);
  const changed = await request(edit(await snapshot(), sg, {name: 'Other writer'})); assert.equal(changed.status, 200);
  responses.stale = (await readonly(before => request(edit(before, cn, {
    model: 'cn-fast', catalog: {proof: staleProof.value.proof, models: ['cn-fast', 'cn-plus']},
  })))).status;
  assert.equal(responses.stale, 409);
  phase = 'inflight-stale-preview';
  mode = 'hold';
  const held = once(server, 'catalog-held', {signal: AbortSignal.timeout(3000)});
  const pending = discover(await snapshot());
  await held;
  await ctx.configEditor.edit(nativeEntry(), raw => ({...raw, providers: {...raw.providers,
    [sg]: {...raw.providers[sg], displayName: 'Concurrent native writer'},
  }}));
  release(); release = undefined;
  responses.inFlightStale = (await pending).status; assert.equal(responses.inFlightStale, 409);
  assert.deepEqual(nativeAccount(cn).models, originalModels);
  phase = 'endpoint-key-required';
  mode = 'normal';
  responses.missingKey = (await readonly(before => request(edit(before, cn, {
    baseURL: origin + '/sg/v1', model: 'cn-fast',
  }), {legacy: true}))).status;
  assert.equal(responses.missingKey, 400);
  phase = 'endpoint-model-rebuild';
  const beforeMove = await snapshot();
  const moved = await request(edit(beforeMove, cn, {baseURL: origin + '/sg/v1', model: 'cn-fast', secret: keys.sg}), {legacy: true});
  assert.equal(moved.status, 200);
  assert.deepEqual(nativeAccount(cn).models, [{id: 'cn-fast'}]);
  assert.notEqual(nativeAccount(cn).apiKeyEnv, ref);
  assert.deepEqual(row(await snapshot(), sg), row(beforeMove, sg));
  phase = 'new-endpoint-preview';
  const singapore = await readonly(before => discover(before));
  assert.equal(singapore.status, 200); assert.deepEqual(singapore.value.models, ['sg-fast', 'sg-plus']);
  phase = 'new-endpoint-catalog-save';
  const final = await request(edit(await snapshot(), cn, {
    model: 'sg-plus', catalog: {proof: singapore.value.proof, models: ['sg-plus', 'sg-fast']},
  }));
  assert.equal(final.status, 200); assert.deepEqual(await snapshot(), final.value);
  const finalModels = row(final.value, cn).models;
  assert.deepEqual(finalModels, ['sg-plus', 'sg-fast']);
  phase = 'export-and-revoke-during-discovery';
  const exported = await request({op: 'export', ...revisions(final.value)});
  assert.equal(exported.status, 200);
  const routes = exported.value[0].config.providers;
  assert.deepEqual(Object.keys(routes[cn]).sort(), ['api', 'apiKeyEnv', 'baseURL', 'displayName', 'models']);
  assert.deepEqual(routes[cn].models, finalModels.map(id => ({id})));
  assert.ok(!Object.values(keys).some(key => JSON.stringify(exported.value).includes(key)));
  mode = 'hold';
  const started = once(server, 'catalog-held', {signal: AbortSignal.timeout(3000)});
  const inFlight = discover(final.value);
  await started;
  const revoked = await request({op: 'revoke', id: cn, ...revisions(final.value)});
  assert.equal(revoked.status, 200);
  assert.equal(row(revoked.value, cn).configured, false);
  assert.deepEqual(row(revoked.value, sg), row(final.value, sg));
  assert.equal((await inFlight).status, 502);
  release = undefined;
  const count = receipts.sg;
  assert.equal((await discover(revoked.value)).status, 503);
  assert.equal(receipts.sg, count);
  mode = 'normal';
  assert.equal((await discover(revoked.value, sg)).status, 200);
  assert.equal(receipts.rejected, 0); assert.equal(host.network.blocked, 0);
  console.log('GXDE_ACCOUNT_CATALOG ' + JSON.stringify({responses, finalModels,
    nativeListRequests: {cn: receipts.cn, sg: receipts.sg}, rejectedListRequests: receipts.rejected,
    blockedNetworkOperations: host.network.blocked}));
} catch (error) {
  // contextProofOutput exposes only this fixed operation label, never native diagnostics or keys.
  console.error('GXDE_CONTEXT_CHECK_FAILED ' + phase);
  throw error;
} finally {
  release?.();
  try { await host?.close(); }
  finally { const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed; }
}
