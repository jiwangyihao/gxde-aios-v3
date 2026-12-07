// Disposable official Host witness: session controls only, no LLM turns or external endpoints.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {LlmAdapter} from '@deepseek-ai/dsh-llm';
import {contextHome, startContextHost} from './context-host.mjs';

const alpha = 'parity-options-alpha', beta = 'parity-options-beta', plain = 'parity-options-plain';
const shared = 'same-model-id', other = 'second-model-id';
const alphaReasoning = {efforts:[
  {id:'brief', name:'Brief'},
  {id:'deep', name:'Deep', description:'Synthetic deliberate mode'},
], defaultEffort:'brief'};
const betaReasoning = {efforts:[{id:'steady', name:'Steady'}]};

class OptionsAdapter extends LlmAdapter {
  modelRequests = 0;
  async listModels(provider) {
    return Promise.all((provider === alpha ? [shared, other] : [shared])
      .map(model => this.resolveModel(provider, model)));
  }
  async resolveModel(provider, model, signal) {
    signal?.throwIfAborted();
    assert.ok([alpha, beta, plain].includes(provider));
    assert.ok(model === shared || provider === alpha && model === other);
    return {provider, id:model, name:model, inputModalities:['text'],
      ...(provider === plain ? {} : {reasoning:provider === alpha ? alphaReasoning : betaReasoning})};
  }
  async *stream() {
    ++this.modelRequests;
    throw new Error('Session option controls must not request an LLM turn');
  }
}

let host, stage = 'isolation';
try {
  const root = await contextHome();
  stage = 'boot';
  host = await startContextHost({...root, patches:[
    {id:'llm-pi-ai', disabled:true},
    {id:'agent-default-model', config:{provider:alpha, model:shared}},
  ]});
  const {ctx, rpc, rpcFrame} = host;
  const adapter = new OptionsAdapter();
  ctx.llm.registerAdapter([alpha, beta, plain], adapter);
  stage = 'catalog';
  const catalog = await rpc('session/modelCatalog');
  const catalogModel = (provider, model) => catalog.groups.find(group => group.id === provider)
    ?.models.find(entry => entry.id === model);
  assert.deepEqual(catalogModel(alpha, shared)?.reasoning, alphaReasoning);
  assert.deepEqual(catalogModel(beta, shared)?.reasoning, betaReasoning);
  assert.equal(catalogModel(plain, shared)?.reasoning, undefined);
  const {workspace} = await rpc('workspace/create', {request:{path:root.workspace}});
  const create = async () => (await rpc('session/create', {request:{
    workspaceId:workspace.workspaceId, sessionId:randomUUID(), agentPreset:'standard',
  }})).sessionId;
  const first = await create(), second = await create();
  assert.notEqual(first, second);
  const projections = async id => {
    const value = await rpc('session/projections', {request:{sessionId:id}});
    assert.equal(value.kind, 'sequenced');
    return value.values;
  };
  const next = async id => (await projections(id)).modelSelection?.next;
  const select = async (id, provider, model, reasoningEffort) => {
    const selection = {provider, model, ...(reasoningEffort === undefined ? {} : {reasoningEffort})};
    const receipt = await rpc('session/selectModel', {request:{sessionId:id, ...selection}});
    assert.deepEqual(receipt.selected, selection);
    assert.deepEqual(await next(id), selection); // Durable native projection, not the RPC echo.
    return selection;
  };

  stage = 'model-provider-readback';
  await select(first, alpha, shared);
  await select(second, beta, shared);
  const untouchedSecond = await projections(second);
  await select(first, alpha, other);
  await select(first, alpha, shared, 'deep');
  assert.deepEqual(await projections(second), untouchedSecond);
  await select(first, beta, shared, 'steady');
  assert.deepEqual(await next(second), {provider:beta, model:shared});
  await select(first, beta, shared);
  assert.equal((await next(first)).reasoningEffort, undefined); // No manufactured default.
  await select(first, alpha, shared, 'brief');

  stage = 'unsupported-effort';
  const beforeRejected = await next(first);
  for (const rejected of [
    {provider:alpha, model:shared, reasoningEffort:'steady'},
    {provider:plain, model:shared, reasoningEffort:'deep'},
    {provider:alpha, model:'absent-model', reasoningEffort:'brief'},
    {provider:'absent-provider', model:shared, reasoningEffort:'brief'},
  ]) {
    const frame = await rpcFrame('session/selectModel', {request:{sessionId:first, ...rejected}});
    assert.equal(frame.result.ok, false);
    assert.deepEqual(await next(first), beforeRejected);
    assert.deepEqual(await projections(second), untouchedSecond);
  }

  stage = 'permission-readback';
  const permissions = await rpc('permissionPresets/catalog');
  const beforePermission = (await projections(first)).permissions?.currentValue;
  const chosen = permissions.options.find(option => option.value !== beforePermission);
  assert.ok(chosen, 'The stock Host must offer a real alternative permission preset');
  const change = await rpc('commands/execute', {agentId:first,
    line:'/permission ' + chosen.value, submittedAttachments:[]});
  assert.equal(change.result.kind, 'success');
  assert.equal((await projections(first)).permissions?.currentValue, chosen.value);
  assert.deepEqual(await projections(second), untouchedSecond);
  const invalid = await rpc('commands/execute', {agentId:first,
    line:'/permission absent-preset-' + randomUUID(), submittedAttachments:[]});
  assert.equal(invalid.result.kind, 'error');
  assert.equal((await projections(first)).permissions?.currentValue, chosen.value);
  assert.deepEqual(await next(first), beforeRejected);

  stage = 'cross-session-readback';
  await select(second, alpha, other, 'deep');
  assert.deepEqual(await next(first), beforeRejected);
  assert.equal((await projections(first)).permissions?.currentValue, chosen.value);
  assert.equal(adapter.modelRequests, 0);
  assert.equal(host.network.blocked, 0);
  const report = {nativeCatalog:true, modelProviderReadback:true, supportedEffortReadback:true,
    noInventedDefault:true, unsupportedEffortUnchanged:true, permissionReadback:true,
    crossSessionIsolation:true, modelRequests:adapter.modelRequests, blockedNetwork:host.network.blocked};
  stage = 'shutdown';
  await host.close(); host = undefined;
  console.log('GXDE_SESSION_OPTIONS_PROOF ' + JSON.stringify(report));
} catch {
  console.error('GXDE_CONTEXT_CHECK_FAILED session-options-' + stage);
  process.exitCode = 1;
} finally {
  if (host) await host.close();
}
