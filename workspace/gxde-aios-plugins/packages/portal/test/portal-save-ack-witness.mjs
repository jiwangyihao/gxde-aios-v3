// Opt-in save receipt witness: the stock authenticated route is always the only writer.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, realpathSync } from 'node:fs';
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
    assert.ok(this.size + bytes.length <= 1024 * 1024, 'bounded save witness frame required');
    this.chunks.push(bytes);
    this.size += bytes.length;
  }
  bytes() { return this.chunks.length === 1 ? this.chunks[0] : Buffer.concat(this.chunks, this.size); }
  clear() { this.chunks.length = 0; this.size = 0; }
}

export class SaveAckWitness {
  sockets = new WeakMap();
  socketSequence = 0;
  cleanups = new Set();
  state = 'idle';
  armed = null;
  gate = null;
  receipt = null;
  failure = null;
  timer = null;
  disposed = false;

  constructor({ scene, portal, requests, onFailure }) {
    assert.match(scene, /^save-ack-(text|result)-(normal|local|refused|lost)$/);
    this.scene = scene;
    this.kind = scene.split('-').at(-1);
    assert.equal(Boolean(portal), this.kind !== 'local');
    Object.assign(this, { portal, requests, onFailure });
    if (portal) {
      this.scope = { hostId: portal.hostId, workspaceId: null, sessionId: null };
      assert.equal(process.env.DSH_HOME, '/mnt/profile/dsh');
      this.index = join(process.env.DSH_HOME, 'gxde', 'portal', 'hosts', hash(portal.hostId), 'index.json');
    }
  }

  disk() {
    if (!this.index || !existsSync(this.index)) return null;
    assert.equal(realpathSync(this.index), this.index);
    const bytes = readFileSync(this.index);
    assert.ok(bytes.length <= 4 * 1024 * 1024);
    const state = JSON.parse(bytes);
    assert.equal(state.version, 1);
    assert.equal(state.hostId, this.scope.hostId);
    assert.equal(state.buckets.length, 1);
    assert.deepEqual(state.buckets[0].scope, this.scope);
    return state.buckets[0];
  }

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
    this.onFailure();
    const gate = this.gate;
    if (gate && gate.socketState.active.size === 1 && gate.socketState.active.has(gate.res)) gate.res.destroy();
  }

  healthy() { assert.ok(!this.failure && !this.disposed, 'save witness unavailable'); }

  arm(command) {
    this.healthy();
    assert.equal(this.state, 'idle');
    assert.notEqual(this.kind, 'local');
    assert.deepEqual(Object.keys(command).sort(), ['expectedRevision', 'op', 'textSha256']);
    assert.ok(Number.isSafeInteger(command.expectedRevision) && command.expectedRevision >= 0);
    assert.match(command.textSha256, /^[a-f0-9]{64}$/);
    const before = this.portal.snapshot(this.scope), disk = this.disk();
    if (disk) assert.deepEqual(disk, before);
    else assert.deepEqual(before, { scope: this.scope, revision: 0, items: [] });
    assert.equal(before.revision, command.expectedRevision + Number(this.kind === 'refused'));
    const ready = Promise.withResolvers();
    ready.promise.catch(() => {});
    this.armed = { ...command, before, disk, ready };
    this.state = 'armed';
    this.deadline(15000, 'SAVE_NOT_COMPLETED');
    return { ok: true, expectedRevision: command.expectedRevision, actualRevision: before.revision };
  }

  async request(req, res, next) {
    let socketState = this.sockets.get(req.socket);
    if (!socketState) {
      socketState = { connection: `save-socket-${++this.socketSequence}`, active: new Set(), sources: new Set() };
      this.sockets.set(req.socket, socketState);
    }
    socketState.active.add(res);
    let restoreInput = () => {}, restoreOutput = () => {}, frame, row, gated = false;
    const baseline = req.socket.bytesWritten;
    const cleanup = () => {
      restoreInput(); restoreOutput(); frame?.clear();
      socketState.active.delete(res);
      res.off('finish', finish); res.off('close', close);
      this.cleanups.delete(cleanup);
    };
    const finish = () => {
      try {
        if (row) {
          this.response(row, frame, req.socket.bytesWritten - baseline, 'delivered');
          row.finishedAt = Date.now();
          if (row.armedSave) this.complete(row);
        }
      } catch { this.fail('SAVE_RESPONSE_WITNESS_FAILURE'); }
      finally { cleanup(); }
    };
    const close = () => {
      if (row && !res.writableFinished) row.aborted = true;
      if (gated && !['dropping', 'dropped', 'failed'].includes(this.state)) this.fail('SAVE_CLOSED_BEFORE_RELEASE');
      cleanup();
    };
    this.cleanups.add(cleanup);
    res.once('finish', finish); res.once('close', close);
    if (new URL(req.url, 'http://127.0.0.1').pathname === route) {
      assert.ok(this.requests.length < 2000);
      const source = req.headers['x-gxde-w7-peer'] === 'admission' ? 'peer'
        : req.headers['x-gxde-w3-observer'] === 'read-only' ? 'observer' : 'qt';
      socketState.sources.add(source);
      if (socketState.sources.size !== 1) this.fail('SHARED_SAVE_ACTOR_CONNECTION');
      row = { order: this.requests.length + 1, at: Date.now(), path: route, method: req.method,
        source, connection: socketState.connection };
      this.requests.push(row);
      frame = new Frame();
      const write = res.write, end = res.end, flush = res.flushHeaders;
      restoreOutput = () => { res.write = write; res.end = end; res.flushHeaders = flush; };
      res.write = (chunk, encoding, callback) => {
        try { frame.add(chunk, encoding); }
        catch { this.fail('SAVE_OUTPUT_TOO_LARGE'); return false; }
        if (!gated) return Reflect.apply(write, res, [chunk, encoding, callback]);
        const done = typeof encoding === 'function' ? encoding : callback;
        if (typeof done === 'function') process.nextTick(done);
        return true;
      };
      res.end = (chunk, encoding, callback) => {
        try {
          assert.ok(!row.responseCompletedAt);
          frame.add(chunk, encoding);
          row.status = res.statusCode;
          row.responseCompletedAt = Date.now();
        } catch { this.fail('SAVE_OUTPUT_FAILURE'); }
        if (gated) return res;
        return Reflect.apply(end, res, [chunk, encoding, callback]);
      };
      res.flushHeaders = () => { if (!gated) return Reflect.apply(flush, res, []); };
      if (req.method === 'POST') {
        const input = new Frame(), originalRead = req.read;
        const witness = this;
        const read = function (...args) {
          const chunk = Reflect.apply(originalRead, this, args);
          try { input.add(chunk); } catch { witness.fail('SAVE_REQUEST_TOO_LARGE'); }
          return chunk;
        };
        const parsed = () => {
          try {
            const bytes = input.bytes(), body = JSON.parse(bytes);
            assert.ok(Number.isSafeInteger(body.expectedRevision));
            Object.assign(row, { op: body.op, expectedRevision: body.expectedRevision,
              requestBytes: bytes.length, requestSha256: hash(bytes), requestComplete: req.complete });
            if (source === 'qt') {
              this.healthy();
              assert.equal(this.state, 'armed', 'unexpected or replayed Qt stage');
              assert.equal(body.op, 'stage');
              assert.equal(body.expectedRevision, this.armed.expectedRevision);
              assert.equal(body.items.length, 1);
              assert.equal(body.items[0].kind, 'text');
              assert.equal(hash(body.items[0].text), this.armed.textSha256);
              row.textSha256 = this.armed.textSha256;
              row.armedSave = true;
              assert.equal(req.headers.expect, undefined);
              assert.ok(!res.headersSent && !res.destroyed && !req.socket.destroyed);
              assert.equal(req.socket.bytesWritten, baseline);
              assert.equal(socketState.active.size, 1);
              this.state = 'capturing';
              if (this.kind === 'lost') {
                gated = true;
                this.gate = { req, res, row, socket: req.socket, socketState, baseline, frame, restoreOutput };
              }
            }
          } catch { this.fail('SAVE_REQUEST_METADATA_FAILURE'); }
          finally { restoreInput(); }
        };
        restoreInput = () => { if (req.read === read) req.read = originalRead; req.off('end', parsed); input.clear(); };
        req.read = read;
        req.once('end', parsed);
      }
    }
    try {
      // One invocation of the original authenticated Connection route: never a replay or service write.
      const result = await next();
      if (row) row.routeCompletedAt = Date.now();
      if (gated && this.state === 'capturing') {
        this.unsent();
        this.response(row, frame, 0, 'held');
        this.complete(row);
      }
      return result;
    } catch (error) { if (gated) this.fail('NATIVE_SAVE_ROUTE_FAILURE'); throw error; }
    finally { restoreInput(); }
  }

  response(row, frame, sentBytes, delivery) {
    const bytes = frame.bytes();
    let body = null;
    try { body = JSON.parse(bytes); } catch { /* Absent native routes can return HTML, not a service receipt. */ }
    Object.assign(row, { body, bodyBytes: bytes.length, bodySha256: hash(bytes), sentBytes, delivery });
    if (delivery === 'delivered') assert.ok(sentBytes > 0);
  }

  complete(row) {
    this.healthy();
    assert.ok(row.requestComplete && row.responseCompletedAt);
    const disk = this.disk(), body = row.body;
    if (this.kind === 'refused') {
      assert.equal(row.status, 409);
      assert.deepEqual(body, { ok: false, code: 'portal/revision' });
      assert.deepEqual(disk, this.armed.disk);
    } else {
      assert.equal(row.status, 200);
      assert.equal(body.ok, true);
      assert.equal(body.snapshot.revision, this.armed.expectedRevision + 1);
      assert.deepEqual(body.snapshot, disk);
      assert.equal(body.itemIds.length, 1);
      const added = body.snapshot.items.filter(item => body.itemIds.includes(item.id));
      assert.equal(added.length, 1);
      assert.equal(added[0].kind, 'text');
      assert.equal(hash(added[0].text), this.armed.textSha256);
      assert.deepEqual(body.snapshot.items.filter(item => !body.itemIds.includes(item.id)), this.armed.before.items);
    }
    this.receipt = { order: row.order, connection: row.connection, status: row.status, body: row.body,
      bodyBytes: row.bodyBytes, bodySha256: row.bodySha256, requestBytes: row.requestBytes,
      requestSha256: row.requestSha256, expectedRevision: row.expectedRevision,
      sentBytes: row.sentBytes, delivery: row.delivery, diskSnapshot: disk };
    this.state = row.delivery;
    clearTimeout(this.timer);
    if (this.state === 'held') this.deadline(30000, 'HELD_SAVE_EXPIRED');
    this.armed.ready.resolve();
  }

  unsent() {
    const gate = this.gate;
    assert.ok(gate && !gate.res.destroyed && !gate.socket.destroyed && !gate.res.writableEnded);
    assert.equal(gate.socketState.active.size, 1);
    assert.ok(gate.socketState.active.has(gate.res));
    assert.equal(gate.socket.bytesWritten - gate.baseline, 0);
    assert.equal(gate.res.outputSize, 0);
  }

  async held() {
    this.healthy();
    assert.equal(this.kind, 'lost');
    assert.ok(this.armed);
    await this.armed.ready.promise;
    this.healthy();
    assert.equal(this.state, 'held');
    this.unsent();
    return { ok: true, ...this.evidence() };
  }

  async drop() {
    await this.held();
    assert.deepEqual(this.disk(), this.receipt.diskSnapshot);
    const gate = this.gate;
    this.state = 'dropping';
    clearTimeout(this.timer);
    gate.restoreOutput();
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('SAVE_DROP_TIMEOUT')), 2000);
      gate.res.once('close', () => { clearTimeout(timer); resolve(); });
      gate.res.destroy();
    });
    assert.ok(gate.socket.destroyed && gate.res.destroyed);
    assert.equal(gate.socket.bytesWritten - gate.baseline, 0);
    this.state = 'dropped';
    gate.row.delivery = 'dropped';
    this.receipt = { ...this.receipt, delivery: 'dropped' };
    return { ok: true, ...this.evidence() };
  }

  evidence() {
    return { scene: this.scene, state: this.state, ...(this.failure && { failure: this.failure }),
      ...(this.receipt && { receipt: this.receipt }) };
  }

  dispose() {
    if (this.disposed) return;
    if (this.armed && !['delivered', 'dropped', 'failed'].includes(this.state)) this.fail('UNFINISHED_SAVE_ON_DISPOSE');
    this.disposed = true;
    clearTimeout(this.timer);
    for (const cleanup of this.cleanups) cleanup();
  }
}
