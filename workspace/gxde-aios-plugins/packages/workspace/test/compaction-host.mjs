// Native Host proof: all content, routes and usage counters are synthetic and local.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { MODEL, KNOWN, UNKNOWN, SUMMARY, WINDOW, OUTPUT_CAP, USAGE, THRESHOLD_RATIO, HEADROOM, THRESHOLD,
  bounded, localReceiver, LocalAdapter, localCompactionPreset } from '../../../test/context-loopback.mjs';
import { BasicCompactionEngine } from '@deepseek-ai/dsh-compaction-basic';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const PRESET = 'context-compaction-proof';
let phase = 'private-home';

function receipts(events) {
  return {
    starts: events.filter(event => event.type === 'compaction/start'),
    summaries: events.filter(event => event.type === 'compaction/summary'),
    ends: events.filter(event => event.type === 'compaction/end'),
    replacements: events.filter(event => event.type === 'user/message' && event.surfaceOp?.op === 'replace'),
  };
}
function receiptCounts(events) {
  return Object.fromEntries(Object.entries(receipts(events)).map(([key, value]) => [key, value.length]));
}
function assertIncomplete(events, ended) {
  const found = receipts(events);
  assert.equal(found.starts.length, 1);
  assert.equal(found.summaries.length, 0);
  assert.equal(found.replacements.length, 0);
  assert.equal(found.ends.length, ended ? 1 : 0);
  if (ended) {
    assert.equal(found.ends[0].data.compactionId, found.starts[0].data.compactionId);
    assert.ok(Object.hasOwn(found.ends[0].data, 'error'));
  }
}
function assertCompleted(events, before, after, owner) {
  const found = receipts(events);
  assert.deepEqual(receiptCounts(events), {starts: 1, summaries: 1, ends: 1, replacements: 1});
  const [start] = found.starts, [summary] = found.summaries, [end] = found.ends, [replacement] = found.replacements;
  assert.ok(start.seq < summary.seq && summary.seq < replacement.seq && replacement.seq < end.seq);
  assert.equal(summary.data.compactionId, start.data.compactionId);
  assert.equal(end.data.compactionId, start.data.compactionId);
  assert.equal(replacement.data.source.compactionId, start.data.compactionId);
  assert.equal(replacement.data.source.kind, 'compact-checkpoint');
  assert.equal(end.data.turn, start.data.turn);
  assert.equal(start.data.turn === null, owner === 'manual');
  assert.equal(Object.hasOwn(end.data, 'error'), false);
  assert.equal(summary.data.llmStreamCall, true);
  assert.equal(summary.data.provider, SUMMARY);
  assert.equal(summary.data.model, MODEL);
  const range = summary.data.shadowedRange;
  assert.deepEqual(replacement.surfaceOp, {op: 'replace', startSeq: range.start, endSeq: range.end});
  const left = before.nodes.findIndex(node => node.seq === range.start);
  const right = before.nodes.findIndex(node => node.seq === range.end);
  assert.ok(left >= 0 && right >= left);
  const shadowed = before.nodes.slice(left, right + 1).map(node => node.seq);
  assert.deepEqual(summary.data.shadowedSeqs, shadowed);
  assert.deepEqual(replacement.sourceEventSeqs, [start.seq, summary.seq, ...shadowed]);
  const visible = new Set(after.nodes.map(node => node.seq));
  assert.ok(visible.has(replacement.seq) && shadowed.every(seq => !visible.has(seq)));
  assert.ok(before.nodes.filter(node => !shadowed.includes(node.seq)).every(node => visible.has(node.seq)));
  assert.ok(after.totalTokens < before.totalTokens);
  return {correlated: true, replacementApplied: true, shadowedNodes: shadowed.length,
    shadowedTokens: summary.data.shadowedTokenCount, beforeTokens: before.totalTokens, afterTokens: after.totalTokens,
    ...receiptCounts(events)};
}

async function main() {
  const {home, workspace} = await contextHome();
  const versions = {};
  for (const name of ['dsh', 'dsh-compaction-basic', 'dsh-token-meter']) {
    const manifest = JSON.parse(await readFile(new URL(`../../../node_modules/@deepseek-ai/${name}/package.json`, import.meta.url), 'utf8'));
    assert.equal(manifest.version, '0.2.2-rc.1');
    versions[name] = manifest.version;
  }
  const receiver = await localReceiver();
  let host;
  try {
    phase = 'native-host';
    host = await startContextHost({home, workspace, allowedOrigins: [receiver.origin], patches: [localCompactionPreset(PRESET)]});
    const {ctx, rpc} = host;
    function compactor(agent) {
      const engine = ctx.agentPresets.serviceFor(agent, 'compaction');
      assert.ok(engine instanceof BasicCompactionEngine);
      assert.equal(engine.config.auto, true);
      assert.equal(engine.config.thresholdRatio, THRESHOLD_RATIO);
      assert.equal(engine.config.retainTokens, 0);
      assert.equal(engine.config.headroomTokens, HEADROOM);
      assert.equal(engine.config.summarizationProvider, SUMMARY);
      assert.equal(engine.config.summarizationModel, MODEL);
      return engine;
    }
    ctx.llm.registerAdapter([KNOWN, UNKNOWN, SUMMARY], new LocalAdapter(receiver.origin));
    const traces = [];
    ctx.on('agent/pre-step', ({agent}, next) => {
      const measurement = ctx.tokenMeter.measure(agent.session);
      traces.push({session: agent.session, routed: agent.session.requestHeader() !== undefined,
        tokens: measurement.totalTokens, baseline: measurement.baseline.kind});
      return next();
    }, {prepend: true});
    const opened = await ctx.gxdeWorkspace.openDirectory(workspace);
    async function create(provider) {
      const ref = await rpc('session/create', {request: {workspaceId: opened.ref.workspaceId, agentPreset: PRESET}});
      const resolved = await ctx.sessionController.resolveAgent(ref.sessionId);
      assert.ok(resolved.agent);
      await rpc('session/selectModel', {request: {sessionId: ref.sessionId, provider, model: MODEL}});
      return resolved.agent;
    }
    async function prompt(agent, text, idle = true) {
      const accepted = await rpc('session/prompt', {request: {sessionId: agent.session.id, requestId: randomUUID(),
        mode: 'queue', content: [{type: 'text', text}]}});
      assert.equal(accepted.accepted, true);
      if (idle) await bounded(agent.whenIdle());
    }
    async function events(agent) {
      const page = await rpc('session/events', {request: {address: {kind: 'session', sessionId: agent.session.id}, maxMessages: 100}});
      assert.equal(page.hasMore, false);
      return page.records.map(record => record.event);
    }
    async function resumeWithCheckpoint(agent, text) {
      const beforeSeq = (await events(agent)).at(-1).seq;
      const callOffset = receiver.calls.length;
      await prompt(agent, text);
      const calls = receiver.calls.slice(callOffset);
      assert.equal(calls.length, 1);
      assert.equal(calls[0].provider, KNOWN);
      assert.equal(calls[0].outcome, 'success');
      assert.equal(calls[0].sawSummary, true);
      const fresh = (await events(agent)).filter(event => event.seq > beforeSeq);
      const assistants = fresh.filter(event => event.type === 'assistant/message');
      const ends = fresh.filter(event => event.type === 'turn/end');
      assert.equal(assistants.length, 1);
      assert.equal(ends.length, 1);
      assert.equal(assistants[0].data.message.source.provider, KNOWN);
      assert.equal(assistants[0].data.message.source.model, MODEL);
      assert.ok(ends[0].seq > assistants[0].seq);
      assert.equal(ends[0].data.turn, assistants[0].data.turn);
      assert.equal(ends[0].data.reason.kind, 'completed');
      return {checkpointObserved: calls[0].sawSummary, freshAssistant: true, completedTurn: true};
    }
    async function projections(agent) {
      const value = await rpc('session/projections', {request: {sessionId: agent.session.id}});
      assert.equal(value.kind, 'sequenced');
      assert.ok(value.values.contextPressure);
      return value.values;
    }
    async function durable(agent, expected) {
      const handle = await ctx.sessionPersistence.open(agent.session.id, 'read');
      try {
        const stored = (await handle.read()).events;
        for (const event of expected) assert.deepEqual(stored.find(row => row.seq === event.seq), event);
        return true;
      } finally { await handle.close(); }
    }
    const measurement = agent => ctx.tokenMeter.measure(agent.session);
    const routedTraces = agent => traces.filter(trace => trace.session === agent.session && trace.routed);
    function routeAndUsage(view, log, provider) {
      const capacity = log.findLast(event => event.type === 'request/context').data;
      const header = log.findLast(event => event.type === 'request/header').data.header;
      assert.equal(header.config.maxTokens, OUTPUT_CAP);
      const assistant = log.findLast(event => event.type === 'assistant/message').data;
      assert.equal(capacity.provider, provider); assert.equal(capacity.model, MODEL);
      assert.equal(header.config.provider, provider); assert.equal(header.config.model, MODEL);
      assert.deepEqual(view.modelSelection.lastUsed, {provider, model: MODEL});
      assert.equal(assistant.message.source.provider, provider); assert.equal(assistant.message.source.model, MODEL);
      const usage = assistant.usage;
      assert.equal(usage.inputTokens, USAGE[provider].prompt - USAGE[provider].cached);
      assert.equal(usage.cacheReadTokens, USAGE[provider].cached);
      assert.equal(usage.outputTokens, USAGE[provider].output);
      assert.equal(view.contextPressure.pressureTokens, usage.inputTokens + usage.cacheReadTokens);
      assert.ok(view.contextPressure.projectedTokens > view.contextPressure.pressureTokens);
      if (provider === KNOWN) {
        assert.equal(capacity.contextWindow, WINDOW);
        assert.equal(view.contextPressure.contextWindow, WINDOW);
      } else {
        assert.equal(Object.hasOwn(capacity, 'contextWindow'), false);
        assert.equal(Object.hasOwn(view.contextPressure, 'contextWindow'), false);
      }
      return {route: provider === KNOWN ? 'known' : 'unknown', sameModel: true, providerAndModelCorrelated: true,
        window: provider === KNOWN ? WINDOW : null, windowState: provider === KNOWN ? 'reported' : 'absent',
        windowSource: provider === KNOWN ? 'fixture-adapter-declaration' : 'none',
        inputTokens: usage.inputTokens, cacheReadTokens: usage.cacheReadTokens, outputTokens: usage.outputTokens,
        reportedPromptTokens: view.contextPressure.pressureTokens, projectedTokens: view.contextPressure.projectedTokens};
    }

    phase = 'native-model-absence';
    const knownInfo = await ctx.llm.resolveModelInfo(KNOWN, MODEL);
    const unknownInfo = await ctx.llm.resolveModelInfo(UNKNOWN, MODEL);
    assert.equal(knownInfo.context.contextWindow, WINDOW);
    assert.equal(Object.hasOwn(unknownInfo, 'context'), false);
    assert.equal(knownInfo.id, unknownInfo.id);
    assert.notEqual(knownInfo.provider, unknownInfo.provider);

    phase = 'below-threshold';
    const known = await create(KNOWN);
    await prompt(known, 'Cedar notes. '.repeat(160));
    await prompt(known, 'Continue the synthetic notes.');
    const beforePressure = measurement(known);
    assert.ok(beforePressure.totalTokens < THRESHOLD);
    assert.equal(beforePressure.baseline.kind, 'estimated');
    const knownRoute = routeAndUsage(await projections(known), await events(known), KNOWN);
    assert.notEqual(beforePressure.totalTokens, knownRoute.reportedPromptTokens);
    assert.equal(receiver.count(SUMMARY), 0);
    assert.equal(receipts(await events(known)).starts.length, 0);
    assert.ok(routedTraces(known).length > 0 && routedTraces(known).every(trace => trace.tokens < THRESHOLD));

    // Pre-step pressure runs before this next prompt is admitted to the surface.
    // Price only a small synthetic addition, then let the FOLLOWING native step check it.
    const pressureText = 'c'.repeat(4 * (THRESHOLD - beforePressure.surfaceTokens + 32));
    assert.ok(pressureText.length > 0 && pressureText.length <= 4 * (THRESHOLD + 32));
    await prompt(known, pressureText);
    const atPressure = measurement(known), pressureView = (await projections(known)).contextPressure;
    assert.ok(atPressure.totalTokens >= THRESHOLD);
    assert.equal(atPressure.baseline.kind, 'estimated');
    assert.ok(pressureView.projectedTokens < THRESHOLD);
    assert.equal(receiver.count(SUMMARY), 0);
    assert.ok(routedTraces(known).every(trace => trace.tokens < THRESHOLD));
    const beforeThreshold = {largestCheckedTokens: Math.max(...routedTraces(known).map(trace => trace.tokens)),
      summaryCalls: receiver.count(SUMMARY), ...receiptCounts(await events(known))};

    phase = 'automatic-pending';
    const automaticPlan = receiver.plan();
    const beforeAutomaticLog = await events(known);
    await prompt(known, 'Continue after the pressure check.', false);
    await bounded(automaticPlan.started.promise);
    const pendingAutomatic = (await events(known)).filter(event => event.seq > beforeAutomaticLog.at(-1).seq);
    assertIncomplete(pendingAutomatic, false);
    assert.deepEqual(measurement(known).nodes, atPressure.nodes);
    assert.equal(routedTraces(known).at(-1).tokens, atPressure.totalTokens);
    assert.equal(receiver.count(KNOWN), 3);
    await assert.rejects(async () => compactor(known).compactNow(known, new AbortController().signal), error => error.code === 'busy');
    const pendingEvidence = {state: 'pending', success: false, summaryRequests: receiver.count(SUMMARY),
      competingManualCode: 'busy', ...receiptCounts(pendingAutomatic)};

    phase = 'automatic-completed';
    automaticPlan.response.resolve('success');
    await bounded(known.whenIdle());
    const automaticLog = (await events(known)).filter(event => event.seq > beforeAutomaticLog.at(-1).seq);
    const afterAutomatic = measurement(known);
    assert.ok(afterAutomatic.totalTokens < THRESHOLD);
    const automaticSuccess = assertCompleted(automaticLog, atPressure, afterAutomatic, 'automatic');
    await ctx.sessions.flush(known.session);
    automaticSuccess.durable = await durable(known, automaticLog);
    automaticSuccess.resume = await resumeWithCheckpoint(known, 'Use the remaining synthetic notes.');
    assert.equal(receipts(await events(known)).summaries.length, 1);
    automaticSuccess.remainingSurfaceUsable = true;

    phase = 'protected-route-switch';
    const switchBefore = await events(known), switchViewBefore = await projections(known);
    const unknownCallsBefore = receiver.count(UNKNOWN), summaryCallsBefore = receiver.count(SUMMARY);
    await rpc('session/selectModel', {request: {sessionId: known.session.id, provider: UNKNOWN, model: MODEL}});
    await prompt(known, 'Attempt the unsized synthetic route.');
    const switchAfter = await events(known), switchViewAfter = await projections(known);
    const switchedTargetRequests = receiver.count(UNKNOWN) - unknownCallsBefore;
    const switchCompactionSuccesses = receipts(switchAfter).summaries.length - receipts(switchBefore).summaries.length;
    const switchEnd = switchAfter.findLast(event => event.type === 'turn/end');
    assert.equal(switchEnd.data.reason.kind, 'error');
    assert.equal(switchEnd.data.reason.error.code, 'MODEL_SWITCH_COMPACTION_FAILED');
    for (const type of ['request/header', 'request/context']) {
      assert.deepEqual(switchAfter.findLast(event => event.type === type), switchBefore.findLast(event => event.type === type));
    }
    assert.equal(switchViewAfter.contextPressure.contextWindow, switchViewBefore.contextPressure.contextWindow);
    assert.equal(switchViewAfter.contextPressure.pressureTokens, switchViewBefore.contextPressure.pressureTokens);
    assert.deepEqual(switchViewAfter.modelSelection.lastUsed, {provider: KNOWN, model: MODEL});
    assert.deepEqual(switchViewAfter.modelSelection.next, {provider: UNKNOWN, model: MODEL});
    assert.equal(switchedTargetRequests, 0);
    assert.equal(receiver.count(SUMMARY), summaryCallsBefore);
    assert.deepEqual(receiptCounts(switchAfter), receiptCounts(switchBefore));

    phase = 'independent-unsized-session';
    const otherBefore = await projections(known);
    const unknown = await create(UNKNOWN);
    await prompt(unknown, 'Unsized synthetic notes.');
    await prompt(unknown, 'Continue the unsized synthetic notes.');
    const unknownRoute = routeAndUsage(await projections(unknown), await events(unknown), UNKNOWN);
    assert.equal(receiver.count(UNKNOWN), unknownCallsBefore + 2);
    assert.equal(receipts(await events(unknown)).starts.length, 0);
    const otherAfter = await projections(known);
    assert.deepEqual(otherAfter.contextPressure, otherBefore.contextPressure);
    assert.deepEqual(otherAfter.modelSelection, otherBefore.modelSelection);

    phase = 'manual-summary-failure';
    const manual = await create(KNOWN);
    await prompt(manual, 'Birch notes. '.repeat(160));
    const beforeManual = measurement(manual);
    assert.ok(beforeManual.totalTokens < THRESHOLD);
    const failurePlan = receiver.plan();
    const failureAttempt = compactor(manual).compactNow(manual, new AbortController().signal)
      .then(value => ({value}), error => ({error}));
    await bounded(failurePlan.started.promise);
    assertIncomplete(await events(manual), false);
    assert.equal(manual.status, 'idle'); // Maintenance status is not a success receipt.
    failurePlan.response.resolve('failure');
    const failed = await bounded(failureAttempt);
    assert.equal(failed.error?.code, 'summary');
    const failureLog = (await events(manual)).filter(event => event.type.startsWith('compaction/') || event.surfaceOp?.op === 'replace');
    assertIncomplete(failureLog, true);
    assert.deepEqual(measurement(manual).nodes, beforeManual.nodes);
    const failedDurable = await durable(manual, failureLog); // compactNow itself performed the flush.

    phase = 'manual-cancellation';
    const abortStart = (await events(manual)).at(-1).seq;
    const abortPlan = receiver.plan();
    const abortedAttempt = compactor(manual).compactNow(manual, new AbortController().signal)
      .then(value => ({value}), error => ({error}));
    await bounded(abortPlan.started.promise);
    assertIncomplete((await events(manual)).filter(event => event.seq > abortStart), false);
    await rpc('session/cancel', {request: {sessionId: manual.session.id}});
    const aborted = await bounded(abortedAttempt);
    assert.equal(aborted.error?.code, 'cancelled');
    await bounded(abortPlan.closed.promise);
    const abortedLog = (await events(manual)).filter(event => event.seq > abortStart);
    assertIncomplete(abortedLog, true);
    assert.deepEqual(measurement(manual).nodes, beforeManual.nodes);
    const abortedDurable = await durable(manual, abortedLog);

    phase = 'manual-completed';
    const manualStart = (await events(manual)).at(-1).seq;
    receiver.plan('success');
    const result = await bounded(compactor(manual).compactNow(manual, new AbortController().signal));
    assert.ok(result);
    const manualLog = (await events(manual)).filter(event => event.seq > manualStart);
    const manualSuccess = assertCompleted(manualLog, beforeManual, measurement(manual), 'manual');
    assert.equal(receipts(manualLog).starts[0].seq, result.startSeq);
    assert.equal(receipts(manualLog).summaries[0].seq, result.summarySeq);
    assert.equal(receipts(manualLog).ends[0].seq, result.endSeq);
    manualSuccess.durable = await durable(manual, manualLog);
    manualSuccess.resume = await resumeWithCheckpoint(manual, 'Continue after the manual checkpoint.');
    manualSuccess.remainingSurfaceUsable = true;
    assert.equal(receiver.failure, false);
    assert.equal(host.network.blocked, 0);
    const summaryCalls = receiver.calls.filter(call => call.provider === SUMMARY);
    assert.deepEqual(summaryCalls.map(call => call.outcome), ['success', 'failure', 'aborted', 'success']);

    return {
      versions, node: process.version,
      fixture: {content: 'synthetic', usage: 'deterministic local receiver counters', modelFees: false},
      sources: {
        consumer: '@deepseek-ai/dsh-api-session-controller: session/events, session/projections',
        capacity: '@deepseek-ai/dsh-llm: LlmAdapter.resolveModel / LlmRuntime.resolveModelInfo',
        pressure: '@deepseek-ai/dsh-token-meter/lib/index.js:449-496',
        measurement: '@deepseek-ai/dsh-token-meter/lib/index.js:846-888',
        threshold: '@deepseek-ai/dsh-compaction-basic/lib/index.js:124-145,932-979',
        transaction: '@deepseek-ai/dsh-compaction-basic/lib/index.js:450-520,628-674',
        manual: '@deepseek-ai/dsh-compaction-basic/lib/index.js:1002-1030',
        routeProtection: '@deepseek-ai/dsh-compaction-basic/lib/index.js:856-872',
        durable: '@deepseek-ai/dsh-session-persistence: open(read).read after native flush',
      },
      routes: {known: knownRoute, unknown: unknownRoute, otherSessionUnchanged: true,
        nativeMetadataAbsent: true, absentIsNotZeroOrBorrowed: true},
      pressure: {window: WINDOW, thresholdRatio: THRESHOLD_RATIO, reservedCompletionTokens: OUTPUT_CAP,
        headroomTokens: HEADROOM, thresholdTokens: THRESHOLD,
        reportedPromptTokens: pressureView.pressureTokens, projectedTokens: pressureView.projectedTokens,
        estimatedPressureTokens: atPressure.totalTokens, baseline: atPressure.baseline.kind,
        generatedPressureCharacters: pressureText.length},
      automatic: {beforeThreshold, pending: pendingEvidence, success: automaticSuccess},
      manual: {
        pendingIdleIsNotSuccess: true,
        failed: {code: failed.error.code, success: false, surfaceUnchanged: true, durable: failedDurable, ...receiptCounts(failureLog)},
        aborted: {code: aborted.error.code, success: false, surfaceUnchanged: true, durable: abortedDurable,
          receiverObservedAbort: true, ...receiptCounts(abortedLog)},
        success: manualSuccess,
      },
      switch: {selected: 'unknown', lastRequest: 'known', code: 'MODEL_SWITCH_COMPACTION_FAILED',
        previousRequestAndWindowPreserved: true, targetRequests: switchedTargetRequests,
        compactionSuccessesAdded: switchCompactionSuccesses, pendingSelectionIsNotLastRequest: true},
      receiver: {summaryRequests: summaryCalls.length, successfulSummaries: summaryCalls.filter(call => call.outcome === 'success').length,
        failedSummaries: summaryCalls.filter(call => call.outcome === 'failure').length,
        abortedSummaries: summaryCalls.filter(call => call.outcome === 'aborted').length, attributionVerified: true},
      networkBlocked: host.network.blocked,
      seams: [
        'With automatic protection enabled, switching an existing request route to an unsized route fails before a target request; successful known-to-unknown switching is not proved.',
        'contextPressure contains independent last-request capacity and usage slots, not the pending model selection or a compaction-success flag; correlate native request/model and transaction events.',
        'Projected prompt occupancy is not the BasicCompactionEngine decision value: the real token meter can reject undersized fixture usage and use its estimated pressure.',
      ],
    };
  } finally {
    try { await host?.close(); } finally { await receiver.close(); }
  }
}

try {
  const evidence = await main();
  console.log('GXDE_COMPACTION_VERIFIED ' + JSON.stringify(evidence));
} catch (error) {
  // Share only our fixed phase and line number, never the native message or stack.
  const line = /compaction-host[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  console.error('GXDE_CONTEXT_CHECK_FAILED ' + phase + '_' + (line ?? 'native'));
  process.exitCode = 1;
}
