// Opt-in copy witness. The stock admitted route handles every request exactly once.
// As in the remove/save witnesses, only one native response is withheld; a real
// desktop logout, not this controller, must close its still-unfinished socket.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, realpathSync } from 'node:fs';
import { join } from 'node:path';

const route = '/api/gxde-portal/v1/staging';
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
class Frame {
  chunks = [];
  size = 0;
  add(chunk, encoding) {
    if (chunk == null || typeof chunk === 'function') return;
    assert.ok(typeof chunk === 'string' || chunk instanceof Uint8Array);
    const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8')
      : Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
    assert.ok(this.size + bytes.length <= 1024 * 1024, 'bounded private feedback frame required');
    this.chunks.push(bytes);
    this.size += bytes.length;
  }
  bytes() { return this.chunks.length === 1 ? this.chunks[0] : Buffer.concat(this.chunks, this.size); }
  clear() { this.chunks.length = 0; this.size = 0; }
}

export class PinResetWitness {
  sockets = new WeakMap();
  socketSequence = 0;
  cleanups = new Set();
  state = 'idle';
  failure = null;
  armed = null;
  gate = null;
  receipt = null;
  timer = null;
  disposed = false;

  constructor({ portal, requests, onFailure }) {
    assert.ok(portal);
    assert.equal(process.env.W7_PORTAL_SCENE, 'copy-feedback-reset');
    assert.equal(process.env.DSH_HOME, '/mnt/profile/dsh');
    Object.assign(this, { portal, requests, onFailure });
    this.scope = { hostId: portal.hostId, workspaceId: null, sessionId: null };
    this.index = join(process.env.DSH_HOME, 'gxde', 'portal', 'hosts', hash(portal.hostId), 'index.json');
  }

  disk() {
    assert.equal(realpathSync(this.index), this.index);
    const bytes = readFileSync(this.index);
    assert.ok(bytes.length <= 4 * 1024 * 1024);
    const value = JSON.parse(bytes);
    assert.equal(value.version, 1);
    assert.equal(value.hostId, this.scope.hostId);
    assert.equal(value.buckets.length, 1);
    assert.deepEqual(value.buckets[0].scope, this.scope);
    return value.buckets[0];
  }

  healthy() { assert.ok(!this.failure && !this.disposed, 'private pin witness unavailable'); }
  deadline(ms, tag) {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.fail(tag), ms);
    this.timer.unref();
  }
  fail(tag) {
    if (this.failure || this.disposed) return;
    this.failure = tag;
    this.state = 'failed';
    clearTimeout(this.timer);
    this.armed?.ready.reject(new Error(tag));
    this.armed?.closed.reject(new Error(tag));
    this.onFailure();
    if (this.gate) this.gate.res.destroy();
  }

  arm(command) {
    this.healthy();
    assert.equal(this.state, 'idle');
    assert.deepEqual(Object.keys(command).sort(), ['expectedRevision', 'itemId', 'op']);
    assert.ok(typeof command.itemId === 'string' && command.itemId.length > 0 && command.itemId.length <= 1024);
    assert.ok(Number.isSafeInteger(command.expectedRevision) && command.expectedRevision >= 0);
    const before = this.disk();
    assert.deepEqual(before, this.portal.snapshot(this.scope));
    assert.equal(before.revision, command.expectedRevision);
    assert.equal(before.items.find(item => item.id === command.itemId)?.pinned, false);
    const ready = Promise.withResolvers(), closed = Promise.withResolvers();
    ready.promise.catch(() => {});
    closed.promise.catch(() => {});
    this.armed = { ...command, before, ready, closed };
    this.state = 'armed';
    this.deadline(15000, 'PIN_NOT_COMPLETED');
    return { ok: true, itemId: command.itemId, expectedRevision: command.expectedRevision };
  }

  async request(req, res, next) {
    let socketState = this.sockets.get(req.socket);
    if (!socketState) {
      socketState = { connection: `pin-socket-${++this.socketSequence}`, active: new Set(), sources: new Set() };
      this.sockets.set(req.socket, socketState);
    }
    socketState.active.add(res);
    const baseline = req.socket.bytesWritten;
    let row, frame, gated = false, restoreInput = () => {}, restoreOutput = () => {};
    const cleanup = () => {
      restoreInput(); restoreOutput(); frame?.clear();
      socketState.active.delete(res);
      res.off('finish', finish); res.off('close', close);
      this.cleanups.delete(cleanup);
    };
    const finish = () => {
      try {
        if (row) {
          assert.ok(!gated, 'held native pin response reached the wire');
          row.status = res.statusCode;
          row.finishedAt = Date.now();
          row.sentBytes = req.socket.bytesWritten - baseline;
          row.delivery = 'delivered';
        }
      } catch { this.fail('PIN_UNEXPECTED_DELIVERY'); }
      finally { cleanup(); }
    };
    const close = () => {
      if (row && !res.writableFinished) row.aborted = true;
      if (gated && this.state !== 'failed') {
        try {
          assert.equal(this.state, 'awaiting-client-reset');
          assert.equal(req.socket.bytesWritten - baseline, 0);
          assert.ok(req.socket.destroyed && res.destroyed && !res.writableFinished);
          assert.deepEqual(this.disk(), this.receipt.diskSnapshot);
          row.delivery = 'client-reset';
          row.closedAt = Date.now();
          this.receipt = { ...this.receipt, delivery: 'client-reset', closedAt: row.closedAt };
          this.state = 'client-reset';
          clearTimeout(this.timer);
          this.armed.closed.resolve();
        } catch { this.fail('PIN_UNEXPECTED_CONNECTION_CLOSE'); }
      }
      cleanup();
    };
    this.cleanups.add(cleanup);
    res.once('finish', finish); res.once('close', close);
    if (new URL(req.url, 'http://127.0.0.1').pathname === route) {
      assert.ok(this.requests.length < 2000);
      const source = req.headers['x-gxde-w3-observer'] === 'read-only' ? 'observer'
        : req.headers['x-gxde-w7-peer'] === 'admission' ? 'peer' : 'qt';
      socketState.sources.add(source);
      if (socketState.sources.size !== 1) this.fail('SHARED_PIN_ACTOR_CONNECTION');
      row = { order: this.requests.length + 1, at: Date.now(), path: route, method: req.method,
        source, connection: socketState.connection };
      this.requests.push(row);
      if (req.method === 'POST') {
        const input = new Frame(), originalRead = req.read;
        const witness = this;
        const read = function (...args) {
          const chunk = Reflect.apply(originalRead, this, args);
          try { input.add(chunk); } catch { witness.fail('PIN_REQUEST_TOO_LARGE'); }
          return chunk;
        };
        const parsed = () => {
          try {
            const bytes = input.bytes(), body = JSON.parse(bytes);
            assert.ok(['stage', 'update', 'remove', 'reorder', 'bytes'].includes(body.op));
            assert.ok(Number.isSafeInteger(body.expectedRevision));
            Object.assign(row, { op: body.op, expectedRevision: body.expectedRevision,
              requestBytes: bytes.length, requestSha256: hash(bytes), requestComplete: req.complete });
            if (source === 'qt' && this.armed) {
              this.healthy();
              assert.equal(this.state, 'armed', 'unexpected or replayed Qt mutation');
              assert.deepEqual(body, { op: 'update', expectedRevision: this.armed.expectedRevision,
                itemId: this.armed.itemId, patch: { pinned: true } });
              row.itemId = body.itemId;
              row.patch = body.patch;
              assert.equal(req.headers.expect, undefined);
              assert.ok(!res.headersSent && !res.destroyed && !req.socket.destroyed);
              assert.equal(req.socket.bytesWritten, baseline);
              assert.equal(socketState.active.size, 1);
              gated = true;
              frame = new Frame();
              const write = res.write, end = res.end, flush = res.flushHeaders;
              restoreOutput = () => { res.write = write; res.end = end; res.flushHeaders = flush; };
              res.write = (chunk, encoding, callback) => {
                try { assert.ok(!row.responseCompletedAt); frame.add(chunk, encoding); }
                catch { this.fail('PIN_OUTPUT_FAILURE'); return false; }
                const done = typeof encoding === 'function' ? encoding : callback;
                if (typeof done === 'function') process.nextTick(done);
                return true;
              };
              res.end = (chunk, encoding) => {
                try {
                  assert.ok(!row.responseCompletedAt);
                  frame.add(chunk, encoding);
                  row.status = res.statusCode;
                  row.responseCompletedAt = Date.now();
                } catch { this.fail('PIN_OUTPUT_FAILURE'); }
                return res;
              };
              res.flushHeaders = () => {};
              this.gate = { req, res, row, socket: req.socket, socketState, baseline, frame };
              this.state = 'capturing';
            }
          } catch { this.fail('PIN_REQUEST_METADATA_FAILURE'); }
          finally { restoreInput(); }
        };
        restoreInput = () => { if (req.read === read) req.read = originalRead; req.off('end', parsed); input.clear(); };
        req.read = read;
        req.once('end', parsed);
      }
    }
    try {
      const result = await next(); // Original authenticated carrier, exactly once.
      if (row) row.routeCompletedAt = Date.now();
      if (gated && this.state === 'capturing') this.complete();
      return result;
    } catch (error) { if (gated) this.fail('NATIVE_PIN_ROUTE_FAILURE'); throw error; }
    finally { restoreInput(); }
  }

  unsent() {
    const gate = this.gate;
    assert.ok(gate && !gate.res.destroyed && !gate.socket.destroyed && !gate.res.writableEnded);
    assert.equal(gate.socketState.active.size, 1);
    assert.ok(gate.socketState.active.has(gate.res));
    assert.equal(gate.socket.bytesWritten - gate.baseline, 0);
    assert.equal(gate.res.outputSize, 0);
  }
  complete() {
    try {
      const { row, frame } = this.gate;
      assert.ok(row.requestComplete && row.responseCompletedAt && row.routeCompletedAt);
      assert.equal(row.status, 200);
      this.unsent();
      const bytes = frame.bytes(), body = JSON.parse(bytes), disk = this.disk();
      assert.equal(body.ok, true);
      assert.deepEqual(body.snapshot, disk);
      const updated = disk.items.find(item => item.id === this.armed.itemId);
      assert.ok(Number.isSafeInteger(updated?.updatedAt)
        && updated.updatedAt >= row.at && updated.updatedAt <= row.responseCompletedAt);
      assert.deepEqual(disk, { ...this.armed.before, revision: this.armed.expectedRevision + 1,
        items: this.armed.before.items.map(item => item.id === this.armed.itemId
          ? { ...item, pinned: true, updatedAt: updated.updatedAt } : item) });
      Object.assign(row, { delivery: 'held', sentBytes: 0 });
      this.receipt = { ...row, body, bodyBytes: bytes.length, bodySha256: hash(bytes), diskSnapshot: disk };
      this.state = 'held';
      this.deadline(30000, 'HELD_PIN_EXPIRED');
      this.armed.ready.resolve();
    } catch { this.fail('PIN_COMMIT_WITNESS_FAILURE'); }
  }
  async held() {
    this.healthy();
    assert.ok(this.armed);
    await this.armed.ready.promise;
    this.healthy();
    assert.equal(this.state, 'held');
    this.unsent();
    return { ok: true, ...this.evidence() };
  }
  async expectReset() {
    await this.held();
    this.state = 'awaiting-client-reset';
    this.deadline(15000, 'CLIENT_RESET_NOT_OBSERVED');
    return { ok: true, ...this.evidence() };
  }
  async reset() {
    this.healthy();
    assert.ok(this.armed);
    await this.armed.closed.promise;
    this.healthy();
    assert.equal(this.state, 'client-reset');
    return { ok: true, ...this.evidence() };
  }
  evidence() {
    return { state: this.state, ...(this.failure && { failure: this.failure }),
      ...(this.receipt && { receipt: this.receipt }) };
  }
  dispose() {
    if (this.disposed) return;
    if (this.armed && !['client-reset', 'failed'].includes(this.state)) this.fail('UNFINISHED_PIN_ON_DISPOSE');
    this.disposed = true;
    clearTimeout(this.timer);
    for (const cleanup of this.cleanups) cleanup();
  }
}
