// Real owner create/save over native source catalogs; this is not a fresh discovery/proof test.
// Vendor HTTPS URLs are inert configuration: contextHost permits only the owned Host loopback.
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const cn = 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1';
const sg = 'https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1';
const cases = [
  {label: 'cn', baseURL: cn, explicit: 8192, supported: true},
  {label: 'sg', baseURL: sg, explicit: 16384, supported: true},
  {label: 'qwencloud', baseURL: 'https://token-plan.maas.qwencloudapi.com/compatible-mode/v1', explicit: 32768},
  {label: 'wrong-path', baseURL: cn + '/other', explicit: 65536},
];
const peer = {label: 'peer', baseURL: cn, explicit: 131072};
const owners = [...cases, peer];
const selected = 'MiniMax-M2.5';
const hash = value => createHash('sha256').update(value).digest('hex');
const revisions = value => ({revision: value.revision, defaultRevision: value.defaultRevision});
const accountRow = (value, id) => value.accounts.find(row => row.id === id);
const sourceModels = owner => [
  {id: 'qwen3.6-plus', name: owner.label + ' explicit', contextWindow: owner.explicit, maxTokens: 64, input: ['text'], reasoningEfforts: false},
  {id: 'kimi-k2.6'},
  {id: 'glm-5.1', name: owner.label + ' sparse', maxTokens: 128, input: ['text', 'image']},
  {id: selected},
  {id: 'qwen3.7-plus'},
  {id: 'unknown-model'},
  {id: 'minimax-m2.5'},
];

let host, failed = false, stage = 'startup';
try {
  host = await startContextHost(await contextHome());
  const {ctx} = host;
  const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  const login = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  assert.ok([302, 303].includes(login.status) && cookie); await login.body?.cancel();
  async function request(body) {
    const response = await fetch(new URL('/api/gxde/accounts?catalog=1&selection=1', url.origin), {
      method: body === undefined ? 'GET' : 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: {cookie, ...(body === undefined ? {} : {'content-type': 'application/json'})},
      ...(body === undefined ? {} : {body: JSON.stringify(body)}),
    });
    assert.equal(response.status, 200);
    return response.json();
  }
  const nativeEntry = () => {
    const entries = ctx.configEditor.entries().filter(entry => entry.options.name === '@deepseek-ai/dsh-llm-pi-ai');
    assert.equal(entries.length, 1); return entries[0];
  };
  const nativeProviders = () => nativeEntry().options.config.providers;
  const profile = id => nativeProviders()[id];
  const disk = async () => hash(await readFile(ctx.get('profileContext').patchPath));

  for (const owner of owners) {
    stage = owner.label + '-create';
    const before = await request(), secret = randomBytes(24).toString('hex');
    const result = await request({op: 'create', ...revisions(before), name: 'Synthetic capacity account',
      baseURL: owner.baseURL, model: 'bootstrap', secret});
    const added = result.accounts.filter(row => !accountRow(before, row.id));
    assert.equal(added.length, 1);
    owner.id = added[0].id; owner.ref = profile(owner.id).apiKeyEnv; owner.keyHash = hash(secret);
    owner.models = sourceModels(owner);
  }
  assert.equal(new Set(owners.map(owner => owner.ref)).size, owners.length);
  stage = 'source-config';
  // Native ConfigEditor supplies pre-existing source rows; account identity and credentials came from the real owner.
  await ctx.configEditor.edit(nativeEntry(), raw => ({...raw, providers: {...raw.providers,
    ...Object.fromEntries(owners.map(owner => [owner.id, {...raw.providers[owner.id], models: owner.models}])),
  }}));
  async function assertCredentials() {
    for (const owner of owners) {
      assert.equal(profile(owner.id).apiKeyEnv, owner.ref);
      const {configured, source, writable} = await ctx.credentials.describe(owner.ref);
      assert.deepEqual({configured, source, writable}, {configured: true, source: 'file', writable: true});
      const resolved = await ctx.credentials.resolve(owner.ref);
      assert.ok(resolved && resolved.source === 'file');
      assert.equal(hash(resolved.value), owner.keyHash);
    }
  }
  await assertCredentials();
  stage = 'active-selection';
  const selection = await request();
  const switched = await request({op: 'switch', ...revisions(selection), id: cases[0].id});
  assert.equal(switched.activeId, cases[0].id);
  assert.deepEqual(switched.defaultSelection, {provider: cases[0].id, model: 'qwen3.6-plus'});
  let credentialEvents = 0;
  ctx.on('credentials/reference-updated', () => { credentialEvents++; }, {global: true});
  const initial = structuredClone(nativeProviders()), checksum = await disk();
  await request();
  assert.deepEqual(nativeProviders(), initial); assert.equal(await disk(), checksum);
  for (const owner of owners) assert.deepEqual(profile(owner.id).models, owner.models);

  const observations = {};
  for (const owner of cases) {
    stage = owner.label + '-save';
    const before = await request(), row = accountRow(before, owner.id);
    const held = profile(owner.id), heldSnapshot = structuredClone(held);
    const otherProviders = () => Object.fromEntries(Object.entries(nativeProviders()).filter(([id]) => id !== owner.id));
    const others = structuredClone(otherProviders()), events = credentialEvents;
    const result = await request({op: 'edit', ...revisions(before), id: owner.id, name: row.name, baseURL: row.baseURL, model: selected});
    const windows = owner.supported
      ? [owner.explicit, 262144, 202752, 196608, 1000000, undefined, undefined]
      : [owner.explicit, undefined, undefined, undefined, undefined, undefined, undefined];
    const expected = owner.models.map((model, index) => windows[index] === undefined ? model : {...model, contextWindow: windows[index]});
    const ordered = [expected[3], ...expected.filter(model => model.id !== selected)];
    assert.deepEqual(profile(owner.id), {...heldSnapshot, models: ordered});
    assert.deepEqual(held, heldSnapshot, 'Saving must not enrich an independently held native source snapshot');
    assert.equal(accountRow(result, owner.id).model, selected);
    assert.deepEqual(accountRow(result, owner.id).models, ordered.map(model => model.id));
    assert.deepEqual(await request(), result);

    stage = owner.label + '-native-models';
    for (const model of ordered) {
      // Adapter execution defaults are not evidence of declared capacity for id-only rows.
      if (model.contextWindow === undefined) continue;
      const info = await ctx.llm.resolveModelInfo(owner.id, model.id);
      assert.equal(info.provider, owner.id); assert.equal(info.id, model.id);
      assert.equal(info.context?.contextWindow, model.contextWindow);
    }
    stage = owner.label + '-isolation';
    assert.deepEqual(otherProviders(), others);
    assert.deepEqual(result.accounts.filter(account => account.id !== owner.id), before.accounts.filter(account => account.id !== owner.id));
    assert.equal(result.activeId, before.activeId);
    assert.deepEqual(result.defaultSelection, before.defaultSelection);
    assert.deepEqual(ctx.agentDefaultModel.currentSelection(), before.defaultSelection);
    await assertCredentials(); assert.equal(credentialEvents, events);
    const savedModels = profile(owner.id).models;
    observations[owner.label] = {models: savedModels.map(model => model.id), windows: savedModels.map(model => model.contextWindow ?? null)};
  }
  assert.deepEqual(profile(peer.id), initial[peer.id]);
  assert.equal(host.network.blocked, 0);
  console.log('GXDE_TOKEN_PLAN_CATALOG ' + JSON.stringify({cases: observations, blockedNetworkOperations: host.network.blocked}));
} catch {
  failed = true; console.error('GXDE_CONTEXT_CHECK_FAILED ' + stage);
} finally {
  try { await host?.close(); }
  catch { failed = true; console.error('GXDE_CONTEXT_CHECK_FAILED native-shutdown'); }
  process.exitCode = failed ? 1 : 0;
}
