// W5 owner regressions: real authenticated Host operations, native read-only observations, no inference.
// Invoke through account-owner-regressions.test.ts so diagnostics stay inside disposable pinned-Node children.
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { readFile, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { symbols } from '@deepseek-ai/cordis';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const freshSecret = () => randomBytes(24).toString('hex');
const hash = value => createHash('sha256').update(value).digest('hex');
const revisions = value => ({revision: value.revision, defaultRevision: value.defaultRevision});
const accountRow = (value, id) => value.accounts.find(row => row.id === id);
const quote = {currency: 'USD', perTokens: 1000000, input: 2, output: 4, cachedRead: 1, revision: 'owned-A'};
const supplierRows = [
  {id: 'shared', name: 'Owned A shared', context_window: 8192, max_output_tokens: 128,
    inputModalities: ['text', 'image'], pricing: quote, price_description: 'Owned A synthetic quote'},
  {id: 'only-a'},
];

async function receiver(port, hashes, listings) {
  const counts = {A: 0, B: 0, unexpected: 0};
  const server = createServer((request, response) => {
    const authorization = request.headers.authorization;
    const owner = typeof authorization === 'string' && authorization.startsWith('Bearer ')
      ? Object.keys(hashes).find(label => hashes[label] === hash(authorization.slice(7))) : undefined;
    if (request.method !== 'GET' || request.url !== '/catalog/v1/models' || !owner || !listings[owner]
      || request.headers.cookie || request.socket.remoteAddress !== '127.0.0.1') {
      counts.unexpected++; response.writeHead(403).end(); return;
    }
    counts[owner]++;
    response.writeHead(200, {'content-type': 'application/json'}).end(JSON.stringify({data: listings[owner]}));
  });
  server.listen(port, '127.0.0.1'); await once(server, 'listening');
  return {counts, port: server.address().port, origin: 'http://127.0.0.1:' + server.address().port,
    async close() { const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed; }};
}

let host, upstream, report, failed = false, stage = 'isolation';
try {
  const [scenario, phase, race] = process.argv.slice(2);
  assert.ok(['credential', 'default', 'effort', 'generation'].includes(scenario));
  assert.ok(['write', 'catalog', 'cold'].includes(phase) && !(['effort', 'generation'].includes(scenario) && phase === 'catalog'));
  if (scenario === 'generation') assert.ok(['staged-bind', 'old-retire', 'staged-cleanup', 'default-readback', 'provider-readback', 'default-owner'].includes(race));
  const cold = phase !== 'write';
  const isolation = await contextHome(cold ? 'reopen' : 'restartable');
  const statePath = join(isolation.home, 'account-owner-expectations.json');
  let saved = cold ? JSON.parse(await readFile(statePath, 'utf8')) : {scenario, race, pids: []};
  assert.equal(saved.scenario, scenario);
  assert.equal(saved.race, race);
  assert.ok(!saved.pids.includes(process.pid), 'Expected a separate native process');
  if (cold) assert.equal(saved.phase, phase === 'catalog' || ['effort', 'generation'].includes(scenario) ? 'write' : 'catalog');
  const keys = cold ? undefined : {A: freshSecret(), B: freshSecret()};
  if (phase !== 'cold') {
    const hashes = cold ? {B: saved.keyHash} : {A: hash(keys.A), B: hash(keys.B)};
    const listings = scenario === 'credential' ? {A: supplierRows, B: [{id: 'shared'}, {id: 'only-b'}]}
      : scenario === 'default' ? {B: [{id: 'first'}, {id: 'replacement'}]} : {};
    upstream = await receiver(cold ? saved.port : 0, hashes, listings);
    if (cold) assert.equal(upstream.origin + '/catalog/v1', saved.baseURL);
    else Object.assign(saved, {port: upstream.port, baseURL: upstream.origin + '/catalog/v1', keyHash: hashes.B});
  }
  stage = scenario + '-' + phase + '-boot';
  host = await startContextHost({...isolation, allowedOrigins: upstream ? [upstream.origin] : []});
  const {ctx} = host;
  const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  const login = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  assert.ok([302, 303].includes(login.status) && cookie); await login.body?.cancel();
  let credentialEvents = 0;
  ctx.on('credentials/reference-updated', () => { credentialEvents++; }, {global: true});
  async function request(body, query = '?catalog=1&selection=1') {
    const response = await fetch(new URL('/api/gxde/accounts' + query, url.origin), {
      method: body === undefined ? 'GET' : 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: {cookie, ...(body === undefined ? {} : {'content-type': 'application/json'})},
      ...(body === undefined ? {} : {body: JSON.stringify(body)}),
    });
    assert.ok(response.headers.get('content-type')?.startsWith('application/json'));
    return {status: response.status, value: await response.json()};
  }
  async function snapshot(query) {
    const result = await request(undefined, query); assert.equal(result.status, 200); return result.value;
  }
  const entry = name => {
    const matches = ctx.configEditor.entries().filter(row => row.options.name === name);
    assert.equal(matches.length, 1); return matches[0];
  };
  const providerEntry = () => entry('@deepseek-ai/dsh-llm-pi-ai');
  const nativeProviders = () => providerEntry().options.config.providers;
  const profile = id => { const value = nativeProviders()[id]; assert.ok(value); return value; };
  const defaultDescriptor = () => {
    const ns = entry('@deepseek-ai/dsh-agent-default-model').options.id;
    const matches = ctx.settings.describe({redactSecrets: true}).filter(row => row.ns === ns);
    assert.equal(matches.length, 1); return matches[0];
  };
  const disk = async () => hash(await readFile(ctx.get('profileContext').patchPath));
  async function readonly(operation) {
    const before = await snapshot(), checksum = await disk(), events = credentialEvents;
    const result = await operation(before);
    assert.deepEqual(await snapshot(), before); assert.equal(await disk(), checksum); assert.equal(credentialEvents, events);
    return result;
  }
  async function create(name, model, secret) {
    const before = await snapshot();
    const result = await request({op: 'create', ...revisions(before), name, model, baseURL: saved.baseURL, secret});
    assert.equal(result.status, 200);
    const added = result.value.accounts.filter(row => !accountRow(before, row.id));
    assert.equal(added.length, 1); return added[0].id;
  }
  async function edit(id, fields = {}) {
    const before = await snapshot(), row = accountRow(before, id); assert.ok(row);
    return request({op: 'edit', ...revisions(before), id, name: row.name, baseURL: row.baseURL, model: row.model, ...fields});
  }
  async function discover(id) {
    const result = await readonly(before => request({op: 'discover', ...revisions(before), id, baseURL: accountRow(before, id).baseURL}));
    assert.equal(result.status, 200); return result.value;
  }
  async function saveCatalog(id, listing, fields = {}) {
    return edit(id, {model: listing.models[0], catalog: {proof: listing.proof, models: listing.models}, ...fields});
  }
  async function credentialFacts(ref) {
    const {configured, source, writable} = await ctx.credentials.describe(ref);
    return {configured, ...(source === undefined ? {} : {source}), writable};
  }
  async function addUnrelated() {
    const peer = await create('Unrelated account owner', 'unrelated', freshSecret());
    const other = 'account-regression-unrelated-provider';
    const ref = credentialRef('OWNED_ACCOUNT_REGRESSION_' + randomBytes(12).toString('hex').toUpperCase());
    await ctx.credentials.set(ref, freshSecret());
    await ctx.configEditor.edit(providerEntry(), raw => ({...raw, providers: {...raw.providers,
      [other]: {api: 'openai-completions', apiKeyEnv: ref, displayName: 'Unrelated native owner', baseURL: saved.baseURL,
        models: [{id: 'unrelated-native', contextWindow: 16384, maxTokens: 64, input: ['text'], reasoningEfforts: false}]},
    }}));
    return {peer, other};
  }
  const otherProviders = excluded => Object.fromEntries(Object.entries(nativeProviders()).filter(([id]) => !excluded.includes(id)));
  async function nativeCredentialDigest(ref) {
    const resolved = await ctx.credentials.resolve(ref);
    assert.ok(resolved); assert.equal(resolved.source, 'file');
    return hash(resolved.value);
  }
  async function captureGuard(excluded, unrelated) {
    const refs = [profile(unrelated.peer).apiKeyEnv, profile(unrelated.other).apiKeyEnv];
    return {excluded, providers: structuredClone(otherProviders(excluded)),
      peer: structuredClone(accountRow(await snapshot(), unrelated.peer)),
      credentials: await Promise.all(refs.map(async ref => ({ref, facts: await credentialFacts(ref), digest: await nativeCredentialDigest(ref)})))};
  }
  async function assertGuard() {
    assert.deepEqual(otherProviders(saved.guard.excluded), saved.guard.providers);
    assert.deepEqual(accountRow(await snapshot(), saved.guard.peer.id), saved.guard.peer);
    for (const {ref, facts, digest} of saved.guard.credentials) {
      assert.deepEqual(await credentialFacts(ref), facts);
      assert.equal(await nativeCredentialDigest(ref), digest, 'An unrelated native credential value changed');
    }
  }
  async function assertSelection(expected) {
    assert.deepEqual(ctx.agentDefaultModel.currentSelection(), expected);
    // The native writable user layer, not just the account route's success receipt.
    assert.deepEqual(defaultDescriptor().user, expected);
    const value = defaultDescriptor().value;
    assert.equal(value.provider, expected.provider); assert.equal(value.model, expected.model);
    assert.equal(value.reasoningEffort, expected.reasoningEffort);
    const current = await snapshot(); assert.deepEqual(current.defaultSelection, expected);
    assert.equal(current.activeId, current.accounts.some(row => row.id === expected.provider) ? expected.provider : '');
    return current;
  }
  async function selectThroughOwner(selection) {
    await ctx.llm.resolveCallConfig(selection);
    await ctx.agentDefaultModel.saveSelection(selection);
    await assertSelection(selection);
  }
  async function assertReferences() {
    assert.notEqual(saved.oldRef, saved.ref); assert.equal(profile(saved.id).apiKeyEnv, saved.ref);
    assert.equal(Object.values(nativeProviders()).filter(row => row.apiKeyEnv === saved.ref).length, 1);
    assert.equal(Object.values(nativeProviders()).filter(row => row.apiKeyEnv === saved.oldRef).length, 0);
    assert.deepEqual(await credentialFacts(saved.ref), {configured: true, source: 'file', writable: true});
    assert.equal((await credentialFacts(saved.oldRef)).configured, false);
    if (saved.missingRef !== undefined) {
      assert.notEqual(saved.ref, saved.missingRef);
      assert.equal(Object.values(nativeProviders()).filter(row => row.apiKeyEnv === saved.missingRef).length, 0);
      assert.equal((await credentialFacts(saved.missingRef)).configured, false);
    }
  }
  async function assertIdOnly(ids) {
    assert.deepEqual(profile(saved.id).models, ids.map(id => ({id})));
    assert.deepEqual(accountRow(await snapshot(), saved.id).models, ids);
    for (const id of ids) {
      const info = await ctx.llm.resolveModelInfo(saved.id, id);
      assert.equal(info.provider, saved.id); assert.equal(info.id, id); assert.equal(info.name, id);
      for (const field of ['context', 'defaultMaxTokens', 'inputModalities', 'pricing', 'priceDescription'])
        assert.equal(Object.hasOwn(info, field), false, 'A supplier field survived in native metadata');
    }
  }
  report = {scenario, phase, cold};

  if (scenario === 'credential') {
    if (phase === 'write') {
      stage = 'credential-create';
      saved.id = await create('Owned rotating account', 'shared', keys.A);
      const unrelated = await addUnrelated();
      saved.selection = {provider: unrelated.other, model: 'unrelated-native'};
      await selectThroughOwner(saved.selection);
      saved.guard = await captureGuard([saved.id], unrelated);
      saved.oldRef = profile(saved.id).apiKeyEnv;
      stage = 'credential-A-catalog';
      const first = await discover(saved.id); assert.deepEqual(first.models, ['shared', 'only-a']);
      const accepted = await saveCatalog(saved.id, first); assert.equal(accepted.status, 200);
      const expected = {id: 'shared', name: 'Owned A shared', contextWindow: 8192, maxTokens: 128,
        input: ['text', 'image'], pricing: {...quote, origin: upstream.origin, source: 'provider'}, priceDescription: 'Owned A synthetic quote'};
      assert.deepEqual(profile(saved.id).models, [expected, {id: 'only-a'}]);
      const native = await ctx.llm.resolveModelInfo(saved.id, 'shared');
      assert.deepEqual(native.context, {contextWindow: 8192}); assert.equal(native.defaultMaxTokens, 128);
      assert.deepEqual(native.inputModalities, expected.input); assert.deepEqual(native.pricing, expected.pricing);
      assert.equal(native.name, expected.name); assert.equal(native.priceDescription, expected.priceDescription);
      stage = 'credential-same-url-rotation';
      const rotated = await edit(saved.id, {secret: keys.B}); assert.equal(rotated.status, 200);
      assert.equal(profile(saved.id).baseURL, saved.baseURL); saved.ref = profile(saved.id).apiKeyEnv;
      await assertIdOnly(['shared']);
    } else if (phase === 'catalog') {
      stage = 'credential-cold-rotation';
      await assertIdOnly(['shared']); await assertReferences(); await assertSelection(saved.selection); await assertGuard();
      report.coldRotationVerified = true;
      stage = 'credential-B-catalog';
      const next = await discover(saved.id); assert.deepEqual(next.models, ['shared', 'only-b']);
      const accepted = await saveCatalog(saved.id, next); assert.equal(accepted.status, 200);
      await assertIdOnly(['shared', 'only-b']);
    } else {
      stage = 'credential-cold-catalog';
      await assertIdOnly(['shared', 'only-b']);
    }
    await assertReferences(); await assertSelection(saved.selection);
    report.supplierFieldsAbsent = true;
    report.exclusiveFreshReference = true; report.retiredReferenceUnconfigured = true;
  } else if (scenario === 'default') {
    if (phase === 'write') {
      stage = 'default-secondary-owner';
      saved.id = await create('Owned multi-model account', 'secondary', keys.A);
      const first = await edit(saved.id, {model: 'first'}); assert.equal(first.status, 200);
      assert.deepEqual(profile(saved.id).models.map(row => row.id), ['first', 'secondary']);
      const unrelated = await addUnrelated();
      saved.selection = {provider: saved.id, model: 'secondary'};
      await selectThroughOwner(saved.selection);
      saved.guard = await captureGuard([saved.id], unrelated); saved.oldRef = profile(saved.id).apiKeyEnv;
      const originalModels = structuredClone(profile(saved.id).models);
      stage = 'default-rename';
      const renamed = await edit(saved.id, {name: 'Renamed multi-model account'}); assert.equal(renamed.status, 200);
      assert.deepEqual(renamed.value.defaultSelection, saved.selection); assert.equal(renamed.value.activeId, saved.id);
      assert.equal(accountRow(renamed.value, saved.id).model, 'first');
      assert.deepEqual(profile(saved.id).models, originalModels); assert.equal(profile(saved.id).apiKeyEnv, saved.oldRef);
      await assertSelection(saved.selection);
      for (const query of ['', '?catalog=1']) {
        const legacy = await snapshot(query); assert.equal(legacy.activeId, saved.id);
        assert.equal(Object.hasOwn(legacy, 'defaultSelection'), false);
      }
      stage = 'default-rotate';
      const rotated = await edit(saved.id, {secret: keys.B}); assert.equal(rotated.status, 200);
      saved.ref = profile(saved.id).apiKeyEnv;
      assert.equal(rotated.value.activeId, saved.id); assert.deepEqual(rotated.value.defaultSelection, saved.selection);
      await assertIdOnly(['first', 'secondary']); await assertReferences(); await assertSelection(saved.selection);
      report.ordinaryRotationPreserved = true;
      stage = 'default-unconfigured-explicit-refusal';
      saved.missingRef = saved.ref;
      await ctx.credentials.unset(saved.missingRef);
      assert.equal((await credentialFacts(saved.missingRef)).configured, false);
      const unconfiguredProviders = structuredClone(nativeProviders());
      const unconfiguredDefault = structuredClone(defaultDescriptor().user);
      const unavailable = await readonly(() => edit(saved.id, {name: 'Rejected unconfigured edit',
        model: 'unconfigured-target', defaultModel: 'unconfigured-target'}));
      assert.equal(unavailable.status, 503); assert.equal(unavailable.value.error.code, 'unavailable');
      assert.deepEqual(nativeProviders(), unconfiguredProviders);
      assert.deepEqual(defaultDescriptor().user, unconfiguredDefault);
      await assertSelection(saved.selection);
      Object.assign(report, {unconfiguredExplicitEdit: 503, unconfiguredRefusalUnchanged: true});
      stage = 'default-replacement-key-repair';
      const repaired = await edit(saved.id, {secret: keys.B}); assert.equal(repaired.status, 200);
      saved.ref = profile(saved.id).apiKeyEnv;
      assert.equal(repaired.value.activeId, saved.id); assert.deepEqual(repaired.value.defaultSelection, saved.selection);
      await assertIdOnly(['first', 'secondary']); report.replacementRepairPreserved = true;
    } else if (phase === 'catalog') {
      stage = 'default-cold-secondary';
      await assertIdOnly(['first', 'secondary']); await assertReferences(); await assertSelection(saved.selection); await assertGuard();
      report.coldSecondaryVerified = true;
      stage = 'default-excluding-catalog';
      const listing = await discover(saved.id); assert.deepEqual(listing.models, ['first', 'replacement']);
      const refused = await readonly(() => saveCatalog(saved.id, listing));
      assert.equal(refused.status, 409); assert.equal(refused.value.error.code, 'active-account');
      await assertIdOnly(['first', 'secondary']); await assertReferences(); await assertSelection(saved.selection); await assertGuard();
      Object.assign(report, {refusedCatalog: refused.status, refusalCode: refused.value.error.code, refusalUnchanged: true});
      stage = 'default-explicit-selection';
      const fresh = await discover(saved.id);
      const accepted = await saveCatalog(saved.id, fresh, {defaultModel: 'first'}); assert.equal(accepted.status, 200);
      saved.selection = {provider: saved.id, model: 'first'};
      assert.equal(accepted.value.activeId, saved.id); assert.deepEqual(accepted.value.defaultSelection, saved.selection);
      await assertIdOnly(['first', 'replacement']); report.explicitSelectionSaved = true;
    } else {
      stage = 'default-cold-explicit-selection';
      await assertIdOnly(['first', 'replacement']);
    }
    await assertReferences(); await assertSelection(saved.selection);
    report.defaultModel = saved.selection.model; report.activeIdConfirmed = true; report.defaultSelectionConfirmed = true;
  } else if (scenario === 'effort') {
    if (phase === 'write') {
      stage = 'effort-create';
      saved.source = await create('Owned high source', 'high-source', keys.A);
      saved.id = await create('Owned plain destination', 'plain', keys.B);
      const unrelated = await addUnrelated();
      await ctx.configEditor.edit(providerEntry(), raw => ({...raw, providers: {...raw.providers,
        [saved.source]: {...raw.providers[saved.source], models: [{id: 'high-source', reasoningEfforts: {high: 'high'}}]},
        [saved.id]: {...raw.providers[saved.id], models: [{id: 'plain', reasoningEfforts: false}]},
      }}));
      saved.ref = profile(saved.id).apiKeyEnv; saved.sourceRef = profile(saved.source).apiKeyEnv;
      stage = 'effort-source-high';
      const high = {provider: saved.source, model: 'high-source', reasoningEffort: 'high'};
      const resolved = await ctx.llm.resolveCallConfig(high); assert.equal(resolved.reasoningEffort, 'high');
      await selectThroughOwner(high);
      saved.guard = await captureGuard([], unrelated);
      saved.selection = {provider: saved.id, model: 'plain'};
      stage = 'effort-destination-admission';
      await assert.rejects(ctx.llm.resolveCallConfig({...saved.selection, reasoningEffort: 'high'}),
        error => error?.code === 'UNSUPPORTED_REASONING_EFFORT');
      const plain = await ctx.llm.resolveCallConfig(saved.selection);
      assert.equal(Object.hasOwn(plain, 'reasoningEffort'), false);
      stage = 'effort-switch';
      const switched = await request({op: 'switch', ...revisions(await snapshot()), id: saved.id});
      assert.equal(switched.status, 200); assert.equal(switched.value.activeId, saved.id);
      assert.deepEqual(switched.value.defaultSelection, saved.selection);
      Object.assign(report, {sourceAcceptedHigh: true, destinationRejectedHigh: true, destinationAcceptedAbsentEffort: true});
    }
    stage = 'effort-persisted-optional-value';
    const current = await assertSelection(saved.selection);
    assert.equal(Object.hasOwn(ctx.agentDefaultModel.currentSelection(), 'reasoningEffort'), false);
    assert.equal(Object.hasOwn(defaultDescriptor().user, 'reasoningEffort'), false);
    assert.equal(Object.hasOwn(current.defaultSelection, 'reasoningEffort'), false);
    const resolved = await ctx.llm.resolveCallConfig(ctx.agentDefaultModel.currentSelection());
    assert.equal(resolved.provider, saved.id); assert.equal(resolved.model, 'plain');
    assert.equal(Object.hasOwn(resolved, 'reasoningEffort'), false);
    assert.equal(profile(saved.id).apiKeyEnv, saved.ref); assert.equal(profile(saved.source).apiKeyEnv, saved.sourceRef);
    assert.notEqual(saved.ref, saved.sourceRef);
    assert.deepEqual(await credentialFacts(saved.ref), {configured: true, source: 'file', writable: true});
    report.defaultModel = 'plain'; report.reasoningEffortPresent = false; report.destinationReferenceConfirmed = true;
  } else {
    const defaultBoundary = race === 'default-readback' || race === 'provider-readback';
    const ownerRace = race === 'provider-readback' || race === 'default-owner';
    const activeRotation = defaultBoundary || race === 'default-owner';
    if (phase === 'write') {
      stage = 'generation-create';
      saved.id = await create('Owned generation account', 'shared', keys.A);
      const unrelated = await addUnrelated();
      saved.selection = activeRotation ? {provider: saved.id, model: 'shared'}
        : {provider: unrelated.other, model: 'unrelated-native'};
      await selectThroughOwner(saved.selection);
      saved.guard = await captureGuard([saved.id], unrelated);
      saved.oldRef = profile(saved.id).apiKeyEnv;
      const beforeProfile = structuredClone(profile(saved.id));
      const beforeDefault = structuredClone(defaultDescriptor().user), beforeDisk = await disk();
      const newer = freshSecret(), concurrentOld = freshSecret();
      const restorers = [];
      // Scheduling only: every intercepted operation still calls the original native implementation.
      // No synthetic metadata, credential result, notification, or write receipt is supplied.
      function around(service, key, operation) {
        const owner = Reflect.get(service, symbols.original) ?? service;
        const descriptor = Object.getOwnPropertyDescriptor(owner, key), method = owner[key];
        Object.defineProperty(owner, key, {configurable: true, writable: true,
          value: function(...args) { return operation(() => Reflect.apply(method, this, args), args); }});
        restorers.push(() => {
          if (descriptor) Object.defineProperty(owner, key, descriptor);
          else delete owner[key];
        });
      }
      const prefix = 'GXDE_ACCOUNT_' + saved.id.slice('gxde-account-'.length).replaceAll('-', '_').toUpperCase() + '_KEY_';
      let stagedRef, enteredEdit = false, updated = false, invalidated = false;
      const observedRefs = new Set();
      restorers.push(ctx.on('credentials/reference-updated', ref => {
        if (ref.startsWith(prefix) && ref !== saved.oldRef) {
          observedRefs.add(ref); stagedRef ??= ref;
        }
      }, {global: true}));
      let outcome;
      try {
        if (race === 'staged-cleanup') {
          around(ctx.credentials, 'describe', async (nativeDescribe, [ref]) => {
            const actual = await nativeDescribe();
            if (ref === stagedRef && !invalidated) {
              assert.equal(profile(saved.id).apiKeyEnv, saved.oldRef);
              invalidated = true;
              // The credentials file has a separate native lock. Do not recurse into the profile fence.
              await ctx.credentials.set(saved.oldRef, concurrentOld);
            } else if (ref === stagedRef && !updated) {
              assert.ok(invalidated); assert.equal(profile(saved.id).apiKeyEnv, saved.oldRef);
              updated = true;
              // This is the cleanup describe, after fresh(state) rejected the old-reference update.
              await ctx.credentials.set(stagedRef, newer);
            }
            return actual;
          });
        } else {
          around(ctx.configEditor, 'edit', async (nativeEdit, [target]) => {
            const ownerName = defaultBoundary ? '@deepseek-ai/dsh-agent-default-model' : '@deepseek-ai/dsh-llm-pi-ai';
            if (target.options.name !== ownerName || enteredEdit) return nativeEdit();
            enteredEdit = true; assert.ok(stagedRef);
            if (defaultBoundary) {
              assert.equal(profile(saved.id).apiKeyEnv, stagedRef);
              const result = await nativeEdit();
              const intended = {provider: saved.id, model: 'replacement'};
              assert.deepEqual(ctx.agentDefaultModel.currentSelection(), intended);
              assert.deepEqual(defaultDescriptor().user, intended);
              if (race === 'default-readback') await ctx.credentials.set(stagedRef, newer);
              else {
                saved.concurrentProfile = {...profile(saved.id), baseURL: new URL('/concurrent/v1', saved.baseURL).href,
                  models: [{id: 'replacement'}, {id: 'concurrent'}]};
                await ctx.configEditor.edit(providerEntry(), raw => ({...raw, providers: {...raw.providers,
                  [saved.id]: saved.concurrentProfile,
                }}));
              }
              updated = true;
              return result;
            }
            assert.equal(profile(saved.id).apiKeyEnv, saved.oldRef);
            if (race === 'staged-bind') {
              // Commit before native ConfigEditor's guarded callback can return a replacement config.
              await ctx.credentials.set(stagedRef, newer); updated = true;
            }
            const result = await nativeEdit();
            if (race === 'old-retire') {
              // Original ConfigEditor has persisted and reconciled the new provider; retirement has not begun.
              assert.equal(profile(saved.id).apiKeyEnv, stagedRef);
              await ctx.credentials.set(saved.oldRef, newer); updated = true;
            } else if (race === 'default-owner') {
              assert.equal(profile(saved.id).apiKeyEnv, stagedRef);
              saved.concurrentSelection = {provider: unrelated.peer, model: 'unrelated'};
              await ctx.llm.resolveCallConfig(saved.concurrentSelection);
              await ctx.agentDefaultModel.saveSelection(saved.concurrentSelection);
              updated = true;
            }
            return result;
          });
        }
        stage = 'generation-' + race + '-interleave';
        outcome = await edit(saved.id, {secret: keys.B,
          ...(activeRotation ? {model: 'replacement', defaultModel: 'replacement'} : {})});
      } finally {
        for (const restore of restorers.reverse()) restore();
      }
      assert.equal(observedRefs.size, 1); assert.ok(stagedRef); assert.ok(updated);
      assert.equal(enteredEdit, race !== 'staged-cleanup');
      assert.equal(invalidated, race === 'staged-cleanup');
      assert.ok(outcome.status === 409 && outcome.value.error?.code === 'conflict'
        || outcome.status === 500 && outcome.value.error?.code === 'partial-failure');
      if (race !== 'staged-bind') {
        assert.equal(outcome.status, 500); assert.equal(outcome.value.error.code, 'partial-failure');
      }
      if (!activeRotation) assert.deepEqual(defaultDescriptor().user, beforeDefault);
      if (race === 'old-retire') {
        assert.equal(profile(saved.id).apiKeyEnv, stagedRef);
        assert.deepEqual(profile(saved.id), {...beforeProfile, apiKeyEnv: stagedRef});
      } else if (activeRotation) {
        const intended = {...beforeProfile, apiKeyEnv: stagedRef, models: [{id: 'replacement'}]};
        assert.deepEqual(profile(saved.id), race === 'provider-readback' ? saved.concurrentProfile : intended);
        saved.selection = race === 'default-owner' ? saved.concurrentSelection : {provider: saved.id, model: 'replacement'};
        assert.deepEqual(defaultDescriptor().user, saved.selection);
      } else {
        assert.deepEqual(profile(saved.id), beforeProfile);
        assert.equal(await disk(), beforeDisk, 'A pre-bind refusal must not write provider/default configuration');
      }
      saved.stagedRef = stagedRef;
      saved.stagedValueHash = hash(race === 'old-retire' || ownerRace ? keys.B : newer);
      saved.oldValueHash = hash(race === 'old-retire' ? newer : race === 'staged-cleanup' ? concurrentOld : keys.A);
      saved.targetAfter = structuredClone(profile(saved.id));
      saved.refusalStatus = outcome.status; saved.refusalCode = outcome.value.error.code;
    }
    stage = 'generation-' + race + '-native-readback';
    assert.deepEqual(profile(saved.id), saved.targetAfter);
    assert.notEqual(saved.oldRef, saved.stagedRef);
    for (const [ref, expectedHash] of [[saved.oldRef, saved.oldValueHash], [saved.stagedRef, saved.stagedValueHash]]) {
      assert.deepEqual(await credentialFacts(ref), {configured: true, source: 'file', writable: true});
      const resolved = await ctx.credentials.resolve(ref);
      assert.ok(resolved); assert.equal(resolved.source, 'file');
      assert.equal(hash(resolved.value), expectedHash, 'Native credential value changed or was deleted');
    }
    await assertSelection(saved.selection);
    Object.assign(report, {generationRace: race, refusalStatus: saved.refusalStatus, refusalCode: saved.refusalCode,
      newerCredentialRetained: !ownerRace, concurrentOwnerChangeRetained: ownerRace,
      bothReferencesRetained: true, oldReferenceUnretired: true,
      defaultUnchanged: !activeRotation, providerUnchanged: !activeRotation && race !== 'old-retire'});
  }
  stage = scenario + '-' + phase + '-unchanged-owners';
  await assertGuard();
  const counts = upstream?.counts ?? {A: 0, B: 0, unexpected: 0};
  assert.equal(counts.unexpected, 0); assert.equal(host.network.blocked, 0);
  Object.assign(report, {models: profile(saved.id).models.map(row => row.id), unrelatedUnchanged: true,
    nativeListRequests: {A: counts.A, B: counts.B}, unexpectedRequests: counts.unexpected,
    blockedNetworkOperations: host.network.blocked});
  if (phase !== 'cold') {
    saved.phase = phase; saved.pids.push(process.pid);
    // Expectations contain only synthetic identities, references and a one-way fixture key hash, never a secret or path.
    await writeFile(statePath, JSON.stringify(saved), {mode: 0o600});
  }
} catch {
  failed = true; console.error('GXDE_CONTEXT_CHECK_FAILED ' + stage);
} finally {
  try { await host?.close(); }
  catch { failed = true; console.error('GXDE_CONTEXT_CHECK_FAILED native-shutdown'); }
  try { await upstream?.close(); }
  catch { failed = true; console.error('GXDE_CONTEXT_CHECK_FAILED fixture-shutdown'); }
  process.exitCode = failed ? 1 : 0;
}
if (!failed) console.log('GXDE_ACCOUNT_OWNER ' + JSON.stringify(report));
