// F108: native tool policy/result subscriptions, not a legacy HookSystem adapter.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readFile, unlink, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';

export async function verifyToolHooks(env) {
  const {ctx, root, create, events} = env;
  const agent = await create();
  const sessionId = agent.session.id;
  assert.equal(agent.id, sessionId);
  assert.equal(agent.session.header.cwd, root.workspace);
  assert.equal(agent.ctx.tools.get('read', agent)?.name, 'read');
  const prefix = 'f108-tools-' + randomUUID();
  const fixture = join(root.workspace, prefix + '.txt');
  const text = 'A harmless readonly lifecycle fixture.';
  const args = {file_path:fixture};
  const stages = ['pre', 'execute', 'post', 'result'];
  const owned = new Set();
  const reports = [];
  let current;

  function own(dispose) { owned.add(dispose); return dispose; }
  async function disposeAll(disposers) {
    for (const dispose of disposers) { owned.delete(dispose); await dispose(); }
  }
  function record(stage, exec, result) {
    if (!current || exec?.callId !== current.callId) return;
    current.trace.push(stage);
    current.records.push({stage, exec, result});
  }
  function probes(label) {
    return [
      own(ctx.on('tools/pre-execute', (exec, next) => {
        record(label + ':pre', exec); return next();
      }, {prepend:true})),
      own(ctx.on('tools/execute', (exec, next) => {
        record(label + ':execute', exec); return next();
      }, {prepend:true})),
      own(ctx.on('tools/post-execute', (exec, _result, next) => {
        record(label + ':post', exec); return next();
      }, {prepend:true})),
      own(ctx.on('tools/result', exec => { record(label + ':result', exec); }, {prepend:true})),
    ];
  }
  function assertRead(result) {
    assert.equal(result.isError, false);
    assert.deepEqual(result.value, {
      path:fixture, offset:1, lines:[{number:1, text}], totalLines:1,
    });
    assert.ok(result.content.some(block => block.type === 'text' && block.text.includes(text)));
  }

  async function action(phase, mode = 'success', enabled = false) {
    env.mark('tool-' + phase);
    const state = {callId:prefix + '-' + phase, trace:[], records:[], observations:[], warnings:[]};
    current = state;
    const control = new AbortController();
    const disposers = [];
    const on = (event, handler, options) => disposers.push(own(ctx.on(event, handler, options)));
    const started = mode === 'cancel' ? Promise.withResolvers() : undefined;
    const faultMessage = 'F108_' + mode.toUpperCase() + '_HANDLER_FAILURE';
    const warningPrefix = 'tool "read" (' + state.callId + '): tools/result observer failed: ';
    let timer, removeAbortListener, elapsedMs;
    const matches = exec => exec?.callId === state.callId;
    const fail = (stage, exec) => {
      if (!matches(exec)) return;
      record('fault:' + stage, exec);
      throw new Error(faultMessage);
    };
    try {
      // Faults are real, call-scoped handlers; only one is installed per action.
      if (mode === 'pre') on('tools/pre-execute', (exec, next) => {
        fail('pre', exec); return next();
      }, {prepend:true});
      if (mode === 'post') on('tools/post-execute', (exec, _result, next) => {
        fail('post', exec); return next();
      }, {prepend:true});
      if (mode === 'final') on('tools/result', exec => { fail('result', exec); }, {prepend:true});
      if (mode === 'cancel') on('tools/pre-execute', async (exec, next) => {
        if (!matches(exec)) return next();
        record('cancel:enter', exec);
        // Preserve the installed policy decision; do not bypass permissions or invent a result.
        const decision = await next();
        try {
          await new Promise(resolve => {
            const aborted = () => { record('cancel:signal', exec); resolve(); };
            removeAbortListener = () => exec.signal.removeEventListener('abort', aborted);
            exec.signal.addEventListener('abort', aborted, {once:true});
            record('cancel:waiting', exec);
            started.resolve();
            if (exec.signal.aborted) aborted();
          });
        } finally { removeAbortListener?.(); }
        record('cancel:exit', exec);
        return decision;
      }, {prepend:true});

      disposers.push(own(ctx.logger.exporter({colors:false, export(message) {
        const value = message.args[0];
        if (typeof value !== 'string' || !value.startsWith(warningPrefix)) return;
        state.warnings.push({type:message.type, text:value});
        state.trace.push('warning');
      }})));
      on('fs/observed', (target, observation, actor) => {
        if (!matches(actor)) return;
        record('read', actor);
        state.observations.push({
          kind:observation.kind, version:observation.version, path:target.displayPath,
        });
      });
      // These audit listeners remain outside the faults and the switchable listeners.
      on('tools/pre-execute', (exec, next) => { record('pre', exec); return next(); }, {prepend:true});
      on('tools/execute', async (exec, next) => {
        record('execute', exec);
        const result = await next();
        record('dispatch-return', exec, result);
        return result;
      }, {prepend:true});
      on('tools/post-execute', (exec, result, next) => {
        record('post', exec, result); return next();
      }, {prepend:true});
      // Appending this observer also proves delivery continues after the throwing final observer.
      on('tools/result', (exec, result) => { record('result', exec, result); });

      let deadline;
      const start = performance.now();
      if (mode === 'cancel') deadline = new Promise((_resolve, reject) => {
        timer = setTimeout(() => {
          reject(new Error('F108 pre-execute cancellation exceeded its 800ms watchdog'));
          control.abort();
        }, 800);
      });
      let settled = false;
      // No log/turn/step is fabricated: this is a real call outside a model response.
      const pending = agent.ctx.tools.execute({agent, signal:control.signal,
        calls:[{type:'tool-call', id:state.callId, name:'read', arguments:JSON.stringify(args)}],
      }).finally(() => { settled = true; });
      let batch;
      if (mode === 'cancel') {
        await Promise.race([started.promise, pending, deadline]);
        assert.ok(state.trace.includes('cancel:waiting'));
        assert.equal(settled, false);
        assert.equal(control.signal.aborted, false);
        state.trace.push('owner:abort');
        control.abort();
        batch = await Promise.race([pending, deadline]);
        elapsedMs = Math.ceil(performance.now() - start);
        assert.ok(elapsedMs < 1000, 'Cooperative pre-execute cancellation must settle within one second');
      } else batch = await pending;
      clearTimeout(timer);

      assert.equal(batch.results.length, 1);
      assert.equal(batch.results[0].callId, state.callId);
      const {result} = batch.results[0];
      const count = stage => state.records.filter(row => row.stage === stage).length;
      const bodyRan = mode !== 'pre' && mode !== 'cancel';
      const counts = stages.map(count);
      assert.deepEqual(counts, mode === 'pre' ? [1,0,0,1] : mode === 'cancel' ? [1,0,1,1] : [1,1,1,1]);
      const observerCounts = ['old-a', 'old-b'].map(label => stages.map(stage => count(label + ':' + stage)));
      assert.deepEqual(observerCounts, enabled ? [[1,1,1,1],[1,1,1,1]] : [[0,0,0,0],[0,0,0,0]]);
      const extra = stage => enabled ? ['old-b:' + stage, 'old-a:' + stage] : [];
      const normalOrder = ['pre', ...extra('pre'), 'execute', ...extra('execute'), 'read', 'dispatch-return',
        'post', ...extra('post'), ...extra('result'), 'result'];
      const expectedOrder = mode === 'pre' ? ['pre','fault:pre','result']
        : mode === 'post' ? ['pre','execute','read','dispatch-return','post','fault:post','result']
        : mode === 'final' ? ['pre','execute','read','dispatch-return','post','fault:result','warning','result']
        : mode === 'cancel' ? ['pre','cancel:enter','cancel:waiting','owner:abort','cancel:signal','cancel:exit','post','result']
        : normalOrder;
      assert.deepEqual(state.trace, expectedOrder);

      const execution = state.records[0].exec;
      assert.equal(typeof execution.token, 'symbol');
      for (const row of state.records) {
        assert.equal(row.exec, execution);
        assert.equal(row.exec.callId, state.callId);
        assert.equal(row.exec.rootCallId, state.callId);
        assert.equal(row.exec.parent, undefined);
        assert.equal(row.exec.agent, agent);
        assert.equal(row.exec.agent.session.id, sessionId);
        assert.equal(row.exec.name, 'read');
        assert.deepEqual(row.exec.arguments, args);
      }
      assert.equal(execution.signal, control.signal);
      assert.ok(Object.isFrozen(execution));
      assert.ok(Object.isFrozen(result) && Object.isFrozen(result.content));
      assert.equal(state.records.find(row => row.stage === 'result').result, result);
      assert.equal(count('read'), bodyRan ? 1 : 0);
      assert.equal(count('dispatch-return'), bodyRan ? 1 : 0);
      assert.equal(state.observations.length, bodyRan ? 1 : 0);
      if (bodyRan) {
        const [observation] = state.observations;
        assert.equal(observation.kind, 'present');
        assert.equal(resolve(root.workspace, observation.path), fixture);
        assert.equal(typeof observation.version, 'string');
        assert.ok(observation.version.length > 0);
        assertRead(state.records.find(row => row.stage === 'dispatch-return').result);
        assertRead(state.records.find(row => row.stage === 'post').result);
      }
      if (mode === 'pre' || mode === 'post') {
        assert.equal(result.isError, true);
        assert.equal(Object.hasOwn(result, 'value'), false);
        assert.deepEqual(result.error, {message:faultMessage});
        assert.deepEqual(result.content, [{type:'text', text:'Error: ' + faultMessage}]);
      } else if (mode === 'cancel') {
        assert.equal(result.isError, true);
        assert.equal(Object.hasOwn(result, 'value'), false);
        assert.deepEqual(result.error, {message:'tool call aborted before dispatch',
          info:{name:'AbortError', code:'ABORTED_BEFORE_DISPATCH'}});
        assert.deepEqual(result.content, [{type:'text', text:'Error: tool call aborted before dispatch'}]);
        assert.deepEqual(state.records.find(row => row.stage === 'post').result.error, result.error);
      } else assertRead(result);
      assert.deepEqual(state.warnings, mode === 'final'
        ? [{type:'warn', text:warningPrefix + faultMessage}] : []);
      reports.push({phase, callId:state.callId, counts, observerCounts,
        bodyReads:state.observations.length, readback:bodyRan,
        outcome:result.isError ? (result.error.info?.code ?? mode + '-handler-error') : 'success',
        warnings:state.warnings.length,
        ...(mode === 'cancel' ? {elapsedMs, cancellation:'owner-after-hook-start'} : {}),
      });
    } finally {
      clearTimeout(timer);
      control.abort();
      removeAbortListener?.();
      await disposeAll(disposers.reverse());
      current = undefined;
    }
  }

  await writeFile(fixture, text, {flag:'wx', mode:0o600});
  try {
    const before = (await events(sessionId)).filter(row => row.type === 'tool/call' || row.type === 'tool/result');
    await action('before-registration');
    const old = [...probes('old-a'), ...probes('old-b')];
    try { await action('registered', 'success', true); }
    finally { await disposeAll(old.reverse()); }
    await action('disposed');
    // Pinned pipeline.js:375-434 and 521-541 normalize pre/post throws into tool errors;
    // 577-595 contains final-observer throws and warns without replacing the result.
    await action('pre-failure', 'pre');
    await action('post-failure', 'post');
    await action('final-observer-failure', 'final');
    // tools events.d.ts:8-12 requires cooperative gates, not legacy per-hook timeout races.
    await action('cooperative-cancellation', 'cancel');
    await action('recovery');
    assert.equal(await readFile(fixture, 'utf8'), text);
    const after = (await events(sessionId)).filter(row => row.type === 'tool/call' || row.type === 'tool/result');
    assert.deepEqual(after, before, 'Outside-turn native execution must not fabricate root tool journal events');
    return {sessionId, tool:'read', stages, cases:reports,
      successfulOrder:['pre','execute','fs/observed','dispatch-return','post','result'],
      registeredListenerOrder:['old-b','old-a'],
      addedRootToolJournalEvents:after.length - before.length,
      scope:'native-read-subscriptions; no legacy hook mapping or automatic per-hook timeout parity',
    };
  } finally {
    try { await disposeAll([...owned].reverse()); }
    finally { await unlink(fixture); }
  }
}
