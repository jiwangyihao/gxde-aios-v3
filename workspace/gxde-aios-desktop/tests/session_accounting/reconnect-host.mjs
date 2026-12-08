// Passive observations of the stock mux, never a second client or a Session follow.
import assert from 'node:assert/strict';
import wsConstants from '/runtime/node_modules/ws/lib/constants.js';
import { REMOTE_STREAM_MUX_PATH, parseRemoteStreamClientMessage, parseRemoteStreamServerMessage }
  from '/runtime/node_modules/@deepseek-ai/dsh-api-gateway/lib/types/stream-protocol.js';

export function observeReconnect(server, { ids, snapshot, failed }) {
  const connections = [], active = new Map();
  let order = 0, followCount = 0;
  const capture = action => {
    try { action(); } catch (error) { failed(error); }
  };
  const upgraded = (request, socket) => {
    if (request.url?.split('?', 1)[0] !== REMOTE_STREAM_MUX_PATH) return;
    capture(() => {
      // The preceding stock upgrade handler has synchronously admitted and bound ws.
      // This is ws's own socket identity, not another acceptor or a wire decoder.
      const websocket = socket[wsConstants.kWebSocket];
      assert.ok(websocket);
      assert.equal(websocket.readyState, 1);
      assert.equal(socket.remoteAddress, '127.0.0.1');
      assert.ok(connections.length < 8, 'connection observation bound exceeded');
      const connection = { id: connections.length + 1, openedOrder: ++order, closedOrder: null, follows: [] };
      connections.push(connection);
      const streams = new Map();
      const received = (data, binary) => capture(() => {
        assert.equal(binary, false);
        assert.ok(Buffer.isBuffer(data) && data.length <= 1024 * 1024);
        const message = parseRemoteStreamClientMessage(data.toString('utf8'));
        if (message.type === 'open' && message.endpoint === 'session/follow') {
          const request = message.payload?.args?.request, address = request?.address;
          assert.equal(address?.kind, 'session');
          assert.ok(Object.values(ids).includes(address.sessionId));
          assert.ok(message.streamId.length <= 128);
          assert.ok(followCount < 32, 'follow observation bound exceeded');
          followCount++;
          const follow = { streamId: message.streamId, sessionId: address.sessionId,
            openedOrder: ++order, closedOrder: null, cancelledOrder: null, closeReason: null,
            snapshotOrder: null, snapshotCursor: null, snapshot: null };
          connection.follows.push(follow);
          streams.set(message.streamId, { follow, maxMessages: request.maxMessages ?? null });
        } else if (message.type === 'cancel') {
          const entry = streams.get(message.streamId);
          if (entry) entry.follow.cancelledOrder ??= ++order;
        }
      });
      const sent = data => {
        assert.equal(typeof data, 'string');
        assert.ok(Buffer.byteLength(data) <= 1024 * 1024);
        const message = parseRemoteStreamServerMessage(data), entry = streams.get(message.streamId);
        if (!entry) return;
        const { follow, maxMessages } = entry;
        if (message.type === 'item' && message.value?.type === 'snapshot') {
          const opening = message.value;
          assert.equal(opening.header.id, follow.sessionId);
          assert.equal(follow.snapshot, null, 'duplicate opening snapshot');
          assert.ok(Number.isSafeInteger(opening.cursor));
          assert.equal(opening.cursor, opening.projections.asOfSeq);
          assert.ok(opening.records.length <= 128);
          const observed = snapshot(follow.sessionId, opening, maxMessages);
          follow.snapshot = observed;
          follow.snapshotCursor = opening.cursor;
          follow.snapshotOrder = ++order;
        } else if (message.type === 'end' || message.type === 'error') {
          follow.closedOrder ??= ++order;
          follow.closeReason ??= 'stream-' + message.type;
        }
      };
      const originalSend = websocket.send;
      const observedSend = function (data, options, callback) {
        if (typeof options === 'function') { callback = options; options = undefined; }
        // Preserve the exact payload, options, return value, and native completion.
        // A successful write is transport evidence, not a claim that Qt painted it.
        return originalSend.call(this, data, options, function (error) {
          if (!error) capture(() => sent(data));
          return callback?.call(this, error);
        });
      };
      const detach = () => {
        websocket.removeListener('message', received);
        if (websocket.send === observedSend) websocket.send = originalSend;
        socket.removeListener('close', closed);
        active.delete(websocket);
      };
      const closed = () => {
        connection.closedOrder = ++order;
        for (const { follow } of streams.values()) {
          if (follow.closedOrder === null) {
            follow.closedOrder = connection.closedOrder;
            follow.closeReason = 'socket-close';
          }
        }
        detach();
      };
      websocket.on('message', received);
      websocket.send = observedSend;
      socket.once('close', closed);
      active.set(websocket, detach);
    });
  };
  server.on('upgrade', upgraded);
  return { connections, dispose() {
    server.removeListener('upgrade', upgraded);
    for (const detach of active.values()) detach();
  } };
}
