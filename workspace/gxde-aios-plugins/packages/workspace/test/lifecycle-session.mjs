import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { installModelSelection } from '@deepseek-ai/dsh-agent';

async function bounded(operation, phase) {
  let timer;
  try {
    return await Promise.race([operation, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`F108 session ${phase} did not settle`)), 5000);
    })]);
  } finally {
    clearTimeout(timer);
  }
}

export async function verifySessionHooks(env) {
  const { ctx, root, events } = env;
  const ids = Object.fromEntries(['normal', 'off', 'veto', 'async', 'dispose', 'afterFaults']
    .map(phase => [phase, `session-${randomUUID()}`]));
  const ownedIds = new Set(Object.values(ids));
  const subscriptions = new Set(), handles = new Set(), stopped = [];
  const persistence = ctx.get('sessionPersistence'), query = ctx.get('sessionQuery');
  assert.ok(persistence && query, 'The disposable Web Host must provide native passive persistence reads');
  const preset = await bounded(ctx.agentPresets.resolve(), 'default preset resolution');
  const defaults = ctx.agentDefaultModel;
  const agentOptions = {
    get provider() { return defaults.currentSelection().provider; },
    get model() { return defaults.currentSelection().model; },
    get reasoningEffort() { return defaults.currentSelection().reasoningEffort; },
  };

  const track = off => { subscriptions.add(off); return off; };
  async function stop(offs) {
    for (const off of offs) if (subscriptions.delete(off)) await off();
  }
  function released(id) {
    assert.equal(ctx.agents.get(id), undefined, 'Agent remained registered after release');
    assert.equal(ctx.sessions.get(id), undefined, 'Session remained live after release');
  }
  async function createOwned(id) {
    // session/create returns only a bare Agent. The same public factory gives this
    // slice its own teardown capability, without unloading any Host plugin.
    const handle = await bounded(ctx.agents.create({
      sessionId: id,
      meta: { cwd: root.workspace, agentPreset: preset.id },
      agentOptions,
      signal: AbortSignal.timeout(4000),
      setup: async agentCtx => {
        installModelSelection(agentCtx);
        await ctx.agentPresets.mount(agentCtx, preset.id);
      },
    }), 'native creation');
    handles.add(handle);
    const { agent } = handle;
    assert.equal(agent.id, id);
    assert.equal(agent.session.id, id);
    assert.ok(ctx.agents.get(id) === agent, 'Factory result is not the live Agent');
    assert.ok(ctx.sessions.get(id) === agent.session, 'Factory result is not the live Session');
    assert.equal(agent.status, 'idle');
    assert.equal(ctx.agentPresets.presetForSession(agent.session), preset.id);
    return handle;
  }
  async function release(handle) {
    await bounded(handle.dispose(), 'native release');
    handles.delete(handle);
    released(handle.agent.id);
  }
  async function passive(id, before) {
    const observation = await bounded(query.observeSession(id, {
      projectionMode: 'none', signal: AbortSignal.timeout(4000),
    }), 'passive persisted observation');
    try {
      assert.equal(observation.source, 'prepared');
      assert.equal(observation.header.id, id);
      assert.equal(observation.header.cwd, root.workspace);
      const persisted = await bounded(events(id), 'passive controller history');
      assert.ok(Array.isArray(persisted));
      assert.deepEqual(persisted, before, 'Releasing an idle Agent changed its native history');
      assert.equal(observation.events.length, persisted.length);
      assert.equal(observation.cursor, persisted.length - 1);
      released(id);
      return { source: observation.source, eventCount: persisted.length, reactivated: false };
    } finally {
      observation[Symbol.dispose]();
    }
  }
  async function ordinary(id) {
    const handle = await createOwned(id);
    const before = await bounded(events(id), 'live controller history');
    assert.ok(Array.isArray(before));
    await release(handle);
    return { id: handle.agent.id, released: true, persisted: await passive(id, before) };
  }

  function watch(fault, failure, gate) {
    const rows = [], offs = [];
    const on = (name, callback) => offs.push(track(ctx.on(name, callback)));
    function sessionRow(edge, session) {
      rows.push({
        edge, id: session.id, session,
        sessionLive: ctx.sessions.get(session.id) === session,
        agentLive: ctx.agents.get(session.id) !== undefined,
      });
    }
    const sessionObserver = edge => session => {
      if (ownedIds.has(session.id)) sessionRow(edge, session);
    };
    on('session/created', sessionObserver('session/created:first'));
    on('session/disposed', sessionObserver('session/disposed:first'));
    on('agent/created', ({ agent, source }) => {
      if (!ownedIds.has(agent.id)) return;
      rows.push({ edge: 'agent/created', id: agent.id, agent, session: agent.session, source,
        sessionLive: ctx.sessions.get(agent.id) === agent.session, agentLive: ctx.agents.get(agent.id) === agent });
    });
    on('agent/disposed', ({ agent }) => {
      if (!ownedIds.has(agent.id)) return;
      rows.push({ edge: 'agent/disposed', id: agent.id, agent, session: agent.session,
        sessionLive: ctx.sessions.get(agent.id) === agent.session, agentLive: ctx.agents.get(agent.id) !== undefined });
    });
    if (fault === 'veto') on('session/created', session => {
      if (!ownedIds.has(session.id)) return;
      sessionRow('session/created:fault', session);
      throw failure;
    });
    if (fault === 'async') on('session/created', async session => {
      if (!ownedIds.has(session.id)) return;
      sessionRow('session/created:fault', session);
      await gate.promise;
      throw failure;
    });
    if (fault === 'dispose') on('session/disposed', session => {
      if (!ownedIds.has(session.id)) return;
      sessionRow('session/disposed:fault', session);
      throw failure;
    });
    on('session/created', sessionObserver('session/created:last'));
    on('session/disposed', sessionObserver('session/disposed:last'));
    return { rows, offs };
  }
  function diagnostic(id, event, outcome, failure) {
    const ready = Promise.withResolvers();
    let count = 0;
    const expected = `session "${id}": ${event} listener ${outcome}: ${String(failure)}`;
    const off = track(ctx.logger.exporter({ colors: false, export(row) {
      if (row.type !== 'warn' || row.args[0] !== expected) return;
      count++;
      ready.resolve();
    } }));
    return { ready: ready.promise, off, get count() { return count; } };
  }
  function evidence(observer, id, fault) {
    const expected = ['session/created:first'];
    if (fault === 'veto' || fault === 'async') expected.push('session/created:fault');
    if (fault !== 'veto') expected.push('session/created:last', 'agent/created', 'agent/disposed');
    expected.push('session/disposed:first');
    if (fault === 'dispose') expected.push('session/disposed:fault');
    expected.push('session/disposed:last');
    const order = observer.rows.map(row => row.edge);
    assert.deepEqual(order, expected);
    const session = observer.rows[0].session;
    const agentRow = observer.rows.find(row => row.edge === 'agent/created');
    for (const row of observer.rows) {
      assert.equal(row.id, id);
      assert.ok(row.session === session, 'Lifecycle edges refer to different Session objects');
      if (row.edge.startsWith('session/created')) {
        assert.equal(row.sessionLive, true);
        assert.equal(row.agentLive, false);
      } else if (row.edge.startsWith('session/disposed')) {
        assert.equal(row.sessionLive, false);
        assert.equal(row.agentLive, false);
      } else {
        assert.equal(row.sessionLive, true);
        assert.equal(row.agentLive, row.edge === 'agent/created');
        assert.ok(row.agent === agentRow.agent, 'Agent disposal identity differs from creation');
      }
    }
    if (agentRow) assert.equal(agentRow.source, 'startup');
    const count = edge => observer.rows.reduce((n, row) => n + Number(row.edge === edge), 0);
    return {
      id: observer.rows[0].id,
      counts: {
        sessionCreated: count('session/created:first'), sessionDisposed: count('session/disposed:first'),
        creationTail: count('session/created:last'), disposalTail: count('session/disposed:last'),
        agentCreated: count('agent/created'), agentDisposed: count('agent/disposed'),
        faults: count('session/created:fault') + count('session/disposed:fault'),
      },
      order, agentSource: agentRow?.source ?? null,
    };
  }
  async function stopObserver(observer) {
    await stop(observer.offs);
    stopped.push({ rows: observer.rows, count: observer.rows.length });
  }
  function unchanged() {
    for (const observer of stopped) assert.equal(observer.rows.length, observer.count,
      'An unsubscribed hook ran during a later owned action');
  }

  try {
    const normalObserver = watch();
    let normal;
    try {
      normal = { ...await ordinary(ids.normal), ...evidence(normalObserver, ids.normal) };
    } finally {
      await stopObserver(normalObserver);
    }
    const off = { ...await ordinary(ids.off), oldHookInvocations: 0 };
    unchanged();

    const vetoFailure = new Error('F108 intentional synchronous session creation veto');
    const vetoObserver = watch('veto', vetoFailure);
    let veto;
    try {
      await assert.rejects(() => createOwned(ids.veto), error => error === vetoFailure);
      released(ids.veto);
      // The native factory stores its preparation before announcing the live Session. A veto rolls back publication, not storage.
      const stored = await bounded(persistence.stat(ids.veto), 'rollback stat');
      assert.equal(stored?.header.id, ids.veto);
      const prepared = vetoObserver.rows[0].session.snapshotEvents(0);
      assert.ok(!prepared.some(row => row.type === 'turn/start' || row.type === 'assistant/message'));
      veto = { ...evidence(vetoObserver, ids.veto, 'veto'), refused: true, rolledBack: true,
        persisted: await passive(ids.veto, prepared), preparedTypes: prepared.map(row => row.type) };
    } finally {
      await stopObserver(vetoObserver);
    }

    const gate = Promise.withResolvers();
    const asyncFailure = new Error('F108 intentional asynchronous session creation rejection');
    const asyncObserver = watch('async', asyncFailure, gate);
    const asyncDiagnostic = diagnostic(ids.async, 'session/created', 'rejected', asyncFailure);
    let asynchronous;
    try {
      const handle = await createOwned(ids.async);
      const before = await bounded(events(ids.async), 'async live history');
      assert.ok(Array.isArray(before));
      assert.equal(asyncDiagnostic.count, 0);
      // The native creation has succeeded while its non-awaited observer is
      // still pending. Only now allow the real returned Promise to reject.
      gate.resolve();
      await bounded(asyncDiagnostic.ready, 'async rejection diagnostic');
      await release(handle);
      asynchronous = { ...evidence(asyncObserver, ids.async, 'async'), createdBeforeRejection: true,
        released: true, diagnostics: asyncDiagnostic.count, persisted: await passive(ids.async, before) };
      assert.equal(asyncDiagnostic.count, 1);
    } finally {
      gate.resolve();
      await stopObserver(asyncObserver);
      await stop([asyncDiagnostic.off]);
    }

    const disposeFailure = new Error('F108 intentional session disposal observer throw');
    const disposeObserver = watch('dispose', disposeFailure);
    const disposeDiagnostic = diagnostic(ids.dispose, 'session/disposed', 'threw', disposeFailure);
    let dispose;
    try {
      const outcome = await ordinary(ids.dispose);
      await bounded(disposeDiagnostic.ready, 'disposal diagnostic');
      assert.equal(disposeDiagnostic.count, 1);
      dispose = { ...outcome, ...evidence(disposeObserver, ids.dispose, 'dispose'), diagnostics: disposeDiagnostic.count };
    } finally {
      await stopObserver(disposeObserver);
      await stop([disposeDiagnostic.off]);
    }

    const afterFaults = { ...await ordinary(ids.afterFaults), oldHookInvocations: 0 };
    unchanged();
    return {
      entrypoint: 'agents.create / AgentHandle.dispose', preset: preset.id,
      normal, off, veto, async: asynchronous, dispose, afterFaults,
      semantics: { session: 'live-store publication and detachment', agentSource: normal.agentSource,
        sessionStartSourcePayload: false, disposalReasonPayload: false },
    };
  } finally {
    try {
      for (const handle of handles) await release(handle);
    } finally {
      await stop(subscriptions);
    }
  }
}
