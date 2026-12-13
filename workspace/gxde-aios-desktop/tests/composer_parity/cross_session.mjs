// The original desktop is the only mux client and the only prompt writer.
import assert from 'node:assert/strict';
import {once} from 'node:events';
import {join} from 'node:path';
import {observeReconnect} from '../session_accounting/reconnect-host.mjs';
import {REMOTE_STREAM_MUX_PATH} from '/runtime/node_modules/@deepseek-ai/dsh-api-gateway/lib/types/stream-protocol.js';

const userIds = events => events.filter(event => event.type === 'user/message' && event.data.source?.kind === 'user')
  .map(event => event.data.source.rpcId);

export async function crossSession(ctx, state, cold, read, problems) {
  const sessions = {}, work = join(state, 'work');
  const before = await read();
  assert.equal(before.sessions.length, cold ? 2 : 0);
  const ref = cold ? null : (await ctx.gxdeWorkspace.openDirectory(work)).ref;
  for (const [key, title] of [['A', 'F010 Alpha'], ['B', 'F010 Bravo']]) {
    if (cold) {
      const stored = before.sessions.filter(row => row.title === title);
      assert.equal(stored.length, 1);
      sessions[key] = {title, sessionId: stored[0].sessionId};
    } else {
      const {sessionId} = await ctx.gxdeWorkspace.createSession(ref);
      await ctx.sessionController.rename({sessionId, title});
      sessions[key] = {title, sessionId};
    }
  }
  const ids = {A: sessions.A.sessionId, B: sessions.B.sessionId};
  assert.ok(ids.A && ids.B && ids.A !== ids.B);
  const server = ctx.webServer.server;
  const mux = observeReconnect(server, {ids, failed: () => problems.push('FOLLOW_OBSERVATION_FAILED'),
    snapshot(sessionId, opening) {
      const events = opening.records.filter(row => row.type === 'event').map(row => row.event);
      return {sessionId, requestIds: userIds(events), completed: events.filter(event =>
        event.type === 'turn/end' && event.data.reason.kind === 'completed').length};
    }});
  const live = new Set();
  const upgraded = (request, socket) => {
    if (request.url?.split('?', 1)[0] !== REMOTE_STREAM_MUX_PATH) return;
    live.add(socket);
    socket.once('close', () => live.delete(socket));
  };
  server.on('upgrade', upgraded);
  function original() {
    assert.ok(!cold && mux.connections.length === 1 && live.size === 1);
    const [connection] = mux.connections, [socket] = live;
    assert.ok(!socket.destroyed && socket.remoteAddress === '127.0.0.1' && connection.closedOrder === null);
    assert.ok(connection.follows.some(follow => follow.sessionId === ids.A && follow.snapshot && !follow.closedOrder));
    return socket;
  }
  let dropped;
  return {sessions, connections: mux.connections,
    async drop(hold, view) {
      const {native} = hold.record;
      assert.ok(!dropped && native.ok && native.accepted && native.status === 200 && native.sessionId === ids.A);
      assert.equal(view.counts.prompts, 1);
      assert.equal(view.counts.model, 1);
      assert.equal(view.pending.length, 1);
      assert.ok(view.sessions.find(row => row.sessionId === ids.A).running);
      const session = ctx.sessions.get(ids.A);
      await ctx.sessions.flush(session);
      const handle = await ctx.sessionPersistence.open(ids.A, 'read');
      let stored;
      try { stored = await handle.read(); } finally { await handle.close(); }
      assert.deepEqual(userIds(stored.events), [native.requestId]);
      const {response, writtenBefore} = hold;
      const sent = response.socket.bytesWritten - writtenBefore;
      assert.equal(sent, 0);
      assert.ok(!response.writableFinished && !response.destroyed && native.wireBytes > 0);
      const socket = original();
      assert.notEqual(socket, response.socket);
      clearTimeout(hold.timer);
      const closed = once(response, 'close');
      response.destroy();
      await closed;
      assert.equal(original(), socket);
      assert.ok(!response.writableFinished && !hold.record.finishedAt && !hold.record.releasedAt);
      dropped = {requestId: native.requestId, sessionId: ids.A, sent, storedEvents: stored.events.length,
        muxStillOpen: true, at: Date.now()};
      hold.record.dropped = dropped;
      return dropped;
    },
    cut() {
      assert.ok(dropped);
      original().destroy();
      return {cut: mux.connections[0].id, at: Date.now()};
    },
    dispose() { server.off('upgrade', upgraded); mux.dispose(); },
  };
}
