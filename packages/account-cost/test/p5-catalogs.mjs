import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {readFile, stat} from 'node:fs/promises';

const idealab = 'p5-idealab', modelscope = 'p5-modelscope';
const model = 'modelscope-shared', second = 'modelscope-local';
export const accounts = [
  {key: idealab, feature: 'F069', models: [{id: 'idealab-private', contextWindow: 262144, maxTokens: 128}],
    directory: [{id: 'idealab-private', display_name: 'Private Idealab test', context_window: 262144}]},
  {key: modelscope, feature: 'F071', models: [model, second].map(id => ({id, contextWindow: 262144, maxTokens: 128})),
    directory: [model, second].map(id => ({id, display_name: id, context_window: 262144}))},
];
const hash = value => createHash('sha256').update(value).digest('hex');

async function modelScope(e) {
  const scope = await e.session(); await e.select(scope, modelscope, model);
  const active = (await e.ctx.sessionController.resolveAgent(scope.sessionId)).agent;
  let notices = 0; const off = e.cost.onChange(() => {notices++;});
  async function snapshot() {
    const [bytes, info] = await Promise.all([readFile(e.statePath), stat(e.statePath, {bigint: true})]);
    return {account: e.saved(modelscope), sha256: hash(bytes), identity: [info.dev, info.ino, info.size, info.mtimeNs, info.ctimeNs].map(String),
      route: e.cost.getRoute(scope), active: active.model.current(), notices};
  }
  try {
    const before = await snapshot();
    e.directory(modelscope, {data: []});
    assert.deepEqual(await e.cost.discoverModels(modelscope), []);
    const preview = await e.cost.previewModelCatalog(modelscope); assert.deepEqual(preview.models, []);
    assert.deepEqual(await snapshot(), before);
    let defaultRefusal;
    assert.throws(() => preview.save(), error => {defaultRefusal = error.message; return /empty model catalog/.test(error.message);});
    assert.deepEqual(await snapshot(), before);
    let refreshRefusal;
    await assert.rejects(() => e.cost.refreshModels(modelscope), error => {refreshRefusal = error.message; return /empty model catalog/.test(error.message);});
    const afterEmpty = await snapshot(); assert.deepEqual(afterEmpty, before);
    const failures = [];
    for (const [name, body, status, message] of [
      ['unauthorized', {error: {message: 'Synthetic refusal'}}, 401, 'HTTP 401'],
      ['invalid-directory', {data: {}}, 200, 'invalid model catalog'],
    ]) {
      e.directory(modelscope, body, status);
      let diagnostic;
      await assert.rejects(() => e.cost.refreshModels(modelscope), error => {diagnostic = error.message; return error.message.includes(message);});
      const after = await snapshot(); assert.deepEqual(after, before);
      failures.push({name, status, diagnostic, preserved: after});
    }
    e.assertReceivers();
    const requestId = randomUUID(), marker = 'P5 retained ModelScope ' + requestId, reply = 'Retained model works ' + requestId;
    const cursor = (await e.rpc('session/state', {request: {sessionId: scope.sessionId}})).cursor, start = e.receipts.length;
    e.handle(modelscope, ({body, res, receipt}) => {
      assert.equal(body.model, model);
      const matched = body.messages.some(m => m.role === 'user' && (typeof m.content === 'string' ? m.content : m.content.filter(p => p.type === 'text').map(p => p.text).join('')) === marker);
      assert.ok(matched); Object.assign(receipt, {requestId, sessionId: scope.sessionId, markerMatched: true, status: 200});
      const chunk = (delta, finish_reason) => 'data: ' + JSON.stringify({id: requestId, object: 'chat.completion.chunk', created: 1700000000,
        model, choices: [{index: 0, delta, finish_reason}]}) + '\n\n';
      res.writeHead(200, {'content-type': 'text/event-stream'}).end(chunk({role: 'assistant', content: reply}, null) + chunk({}, 'stop') + 'data: [DONE]\n\n');
    });
    assert.ok((await e.rpc('session/prompt', {request: {sessionId: scope.sessionId, requestId, mode: 'queue', content: [{type: 'text', text: marker}]}})).accepted);
    assert.equal((await e.rpc('session/wait', {request: {sessionId: scope.sessionId, timeoutMs: 5000}})).reason, 'idle');
    e.assertReceivers(); const events = (await e.events(scope)).filter(event => event.seq > cursor);
    const user = events.find(event => event.type === 'user/message' && event.data.source?.rpcId === requestId);
    const answer = events.findLast(event => event.type === 'assistant/message'), end = events.findLast(event => event.type === 'turn/end');
    assert.ok(user && answer && user.seq < answer.seq && answer.seq < end.seq);
    assert.equal(end.data.reason.kind, 'completed'); assert.equal(answer.data.message.source.provider, modelscope);
    assert.equal(answer.data.message.content.filter(p => p.type === 'text').map(p => p.text).join(''), reply);
    assert.equal(e.receipts.length - start, 1); assert.equal(e.receipts[start].accountId, modelscope);
    const retainedRequest = {requestId, sessionId: scope.sessionId, receiptId: e.receipts[start].id, answerSeq: answer.seq, terminal: end.data.reason.kind};
    e.directory(modelscope, {data: []});
    const explicit = (await e.cost.previewModelCatalog(modelscope)).save([second, model]);
    assert.deepEqual(explicit.models.map(m => m.id), [second, model]);
    const explicitNotice = notices;
    const deleted = (await e.cost.previewModelCatalog(modelscope)).save([]);
    assert.deepEqual(deleted.models, []); assert.equal(notices, explicitNotice + 1);
    assert.deepEqual(JSON.parse(await readFile(e.statePath, 'utf8')).accounts.find(a => a.id === modelscope).models, []);
    const alreadyEmpty = await e.cost.refreshModels(modelscope);
    assert.deepEqual(alreadyEmpty.models, []);
    return {result: 'passed', accountId: modelscope, passiveEmpty: [], before, afterEmpty,
      defaultRefusal, refreshRefusal, failureCases: failures, retainedRequest,
      explicitSavedIds: explicit.models.map(m => m.id), explicitDeletedIds: deleted.models.map(m => m.id), alreadyEmptyRefreshAccepted: true,
      limits: ['Native service preview/save, persisted state and retained route consumption only; not a commercial ModelScope directory or Qt editor.',
        'Explicit ID selection and explicit empty selection are intentional user writes, not automatic adoption of an empty remote listing.']};
  } finally {off();}
}

async function idealabAvailability(e) {
  const saved = e.saved(idealab), scope = await e.session(), configuredCatalog = await e.catalog(idealab);
  assert.ok(configuredCatalog.some(m => m.id === 'idealab-private'));
  assert.ok(saved.models.some(m => m.id === 'idealab-private'));
  await e.select(scope, idealab, 'idealab-private');
  e.directory(idealab, {error: {message: 'Synthetic unsupported directory'}}, 404);
  let unsupported;
  await assert.rejects(() => e.cost.discoverModels(idealab), error => {unsupported = error.message; return error.message.includes('HTTP 404');});
  assert.deepEqual(e.saved(idealab), saved);
  const before = e.receipts.length, disabled = await e.disable(idealab);
  assert.deepEqual(disabled.catalog, []);
  let refusal;
  await assert.rejects(() => e.select(scope, idealab, 'idealab-private'), error => {refusal = {code: error.code}; return error.code === 'session/model-unavailable';});
  assert.equal(e.receipts.length, before); assert.deepEqual(e.saved(idealab), saved);
  // An explicit operator choice restores a supported default for later independent scenarios, never an inference fallback.
  await e.select(scope, modelscope, model);
  return {result: 'passed', accountId: idealab,
    configured: {accountExists: true, nativeCatalog: configuredCatalog}, discovered: {models: saved.models},
    unsupported: {diagnostic: unsupported, accountConfigurationPreserved: true},
    disabled: {...disabled, selectorRefusal: refusal, receiptCountBefore: before, receiptCountAfter: before, metadataPreserved: true},
    limits: ['A real native settings action removes the unsupported account route; this is explicit operator disable, not automatic classification or deletion of credentials.',
      'Only configured/discovered/disabled states of a controlled route are proved; no Idealab entitlement, built-in provider preset or Qt status UI is claimed.']};
}

export async function run(e) {
  const F071 = await modelScope(e), F069 = await idealabAvailability(e);
  return {F069, F071};
}
