// Private, opt-in transport witness. The admitted stock route remains the only writer.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, realpathSync, statSync } from 'node:fs';
import { join } from 'node:path';

const route = '/api/gxde-portal/v1/staging';
const requestLimit = 48 * 1024 * 1024;
const responseLimit = 1024 * 1024;
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const freeze = value => {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    for (const child of Object.values(value)) freeze(child);
    Object.freeze(value);
  }
  return value;
};
const validIds = ids => Array.isArray(ids) && ids.length > 0 && ids.length <= 128
  && ids.every(id => typeof id === 'string' && id.length > 0 && id.length <= 1024 && !id.includes('\0'))
  && new Set(ids).size === ids.length;

// Observe the bridge's reads, not a competing data listener. Only metadata survives
// parsing; neither request content nor authentication headers enter evidence.
class Frame {
  chunks = [];
  size = 0;
  constructor(limit) { this.limit = limit; }
  add(chunk, encoding) {
    if (chunk == null) return;
    assert.ok(typeof chunk === 'string' || chunk instanceof Uint8Array);
    const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8')
      : Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
    assert.ok(this.size + bytes.length <= this.limit, 'bounded native frame required');
    this.size += bytes.length;
    this.chunks.push(bytes);
  }
  bytes() { return this.chunks.length === 1 ? this.chunks[0] : Buffer.concat(this.chunks, this.size); }
  clear() { this.chunks.length = 0; this.size = 0; }
}

export class RemoveAckWitness {
  sockets = new WeakMap();
  socketSequence = 0;
  cleanups = new Set();
  state = 'idle';
  failure = null;
  armed = null;
  gate = null;
  timer = null;
  disposed = false;

  constructor({ scene, portal, requests, onFailure }) {
    assert.ok(scene === 'remove-ack-normal' || scene === 'remove-ack-lost');
    assert.ok(portal);
    this.scene = scene;
    this.portal = portal;
    this.requests = requests;
    this.onFailure = onFailure;
    this.scope = freeze({ hostId: portal.hostId, workspaceId: null, sessionId: null });
    // The stock Portal inserted by this host has no dataDir override. Never inspect
    // another profile or expose the native index path in the receipt.
    assert.equal(process.env.DSH_HOME, '/mnt/profile/dsh');
    this.index = join(process.env.DSH_HOME, 'gxde', 'portal', 'hosts', hash(portal.hostId), 'index.json');
  }

  diskSnapshot() {
    assert.equal(realpathSync(this.index), this.index);
    const info = statSync(this.index);
    assert.ok(info.isFile() && info.size <= 4 * responseLimit);
    const index = JSON.parse(readFileSync(this.index, 'utf8'));
    assert.equal(index.version, 1);
    assert.equal(index.hostId, this.scope.hostId);
    assert.ok(Array.isArray(index.buckets));
    const buckets = index.buckets.filter(bucket => bucket.scope?.hostId === this.scope.hostId
      && bucket.scope.workspaceId === null && bucket.scope.sessionId === null);
    assert.equal(buckets.length, 1, 'exact native bucket required');
    const bucket = buckets[0];
    assert.deepEqual(Object.keys(bucket).sort(), ['items', 'revision', 'scope']);
    assert.deepEqual(bucket.scope, this.scope);
    assert.ok(Number.isSafeInteger(bucket.revision) && bucket.revision >= 0 && Array.isArray(bucket.items));
    assert.equal(new Set(bucket.items.map(item => item.id)).size, bucket.items.length);
    return freeze(bucket);
  }

  deadline(milliseconds, tag) {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.fail(tag), milliseconds);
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
    if (gate) {
      gate.row.gateFailure = tag;
      gate.restore();
      // Never close a server, a peer, or a pipelined sibling to repair a failed proof.
      if (!gate.res.destroyed && gate.socketState.active.size === 1 && gate.socketState.active.has(gate.res)) gate.res.destroy();
      gate.frame.clear();
    }
  }

  healthy() {
    assert.ok(!this.disposed && !this.failure, 'private remove witness unavailable');
  }

  arm(command) {
    this.healthy();
    assert.equal(this.state, 'idle', 'only one remove may be armed');
    assert.deepEqual(Object.keys(command).sort(), ['expectedRevision', 'itemIds', 'op']);
    assert.ok(validIds(command.itemIds), 'distinct named item identities required');
    assert.ok(Number.isSafeInteger(command.expectedRevision) && command.expectedRevision >= 0);
    const before = this.diskSnapshot();
    assert.deepEqual(before, this.portal.snapshot(this.scope), 'native index and service disagree before remove');
    assert.equal(before.revision, command.expectedRevision);
    const selected = new Set(command.itemIds);
    assert.equal(before.items.filter(item => selected.has(item.id)).length, selected.size);
    const ready = Promise.withResolvers();
    // A gate can fail before the controller asks for its receipt. Handle rejection
    // now; held-remove still awaits the original rejecting promise, with a deadline.
    ready.promise.catch(() => {});
    this.armed = { itemIds: freeze([...command.itemIds]), expectedRevision: command.expectedRevision, before, selected, ready };
    this.state = 'armed';
    this.deadline(15000, 'REMOVE_NOT_COMPLETED');
    return { ok: true, armed: { itemIds: this.armed.itemIds, expectedRevision: command.expectedRevision, scope: this.scope } };
  }

  async request(req, res, next) {
    let socketState = this.sockets.get(req.socket);
    if (!socketState) {
      socketState = { connection: `socket-${++this.socketSequence}`, active: new Set(), sources: new Set() };
      this.sockets.set(req.socket, socketState);
    }
    socketState.active.add(res);
    const pathname = new URL(req.url, 'http://127.0.0.1').pathname;
    let row, restoreInput = () => {};
    const finish = () => {
      if (row) Object.assign(row, { status: res.statusCode, finishedAt: Date.now() });
      cleanup();
    };
    const close = () => {
      if (row && !res.writableFinished) row.aborted = true;
      cleanup();
    };
    const cleanup = () => {
      restoreInput();
      socketState.active.delete(res);
      res.off('finish', finish);
      res.off('close', close);
      this.cleanups.delete(cleanup);
    };
    this.cleanups.add(cleanup);
    res.once('finish', finish);
    res.once('close', close);
    if (pathname === route) {
      assert.ok(this.requests.length < 2000, 'bounded private staging observations required');
      const source = req.headers['x-gxde-w7-peer'] === 'admission' ? 'peer'
        : req.headers['x-gxde-w3-observer'] === 'read-only' ? 'observer' : 'qt';
      row = { order: this.requests.length + 1, at: Date.now(), connection: socketState.connection,
        method: req.method, path: route, source };
      this.requests.push(row);
      socketState.sources.add(source);
      if (socketState.sources.size !== 1) this.fail('SHARED_ACTOR_CONNECTION');
      if (req.method === 'POST') {
        const frame = new Frame(requestLimit), originalRead = req.read;
        const responseBaseline = req.socket.bytesWritten;
        const read = function (...args) {
          const chunk = Reflect.apply(originalRead, this, args);
          try { frame.add(chunk); }
          catch { witness.fail('REQUEST_METADATA_FAILURE'); }
          return chunk;
        };
        const witness = this;
        const end = () => {
          try {
            const bytes = frame.bytes(), body = JSON.parse(bytes.toString('utf8'));
            assert.ok(['stage', 'remove', 'reorder', 'update', 'bytes'].includes(body.op));
            assert.ok(Number.isSafeInteger(body.expectedRevision) && body.expectedRevision >= 0);
            Object.assign(row, { op: body.op, expectedRevision: body.expectedRevision });
            if (body.op === 'remove') {
              assert.ok(validIds(body.itemIds));
              row.itemIds = freeze([...body.itemIds]);
              if (source === 'qt') witness.claim(req, res, row, socketState, hash(bytes), responseBaseline);
            }
          } catch { witness.fail('REQUEST_METADATA_FAILURE'); }
          finally { restoreInput(); }
        };
        restoreInput = () => {
          if (req.read === read) req.read = originalRead;
          req.off('end', end);
          frame.clear();
        };
        req.read = read;
        req.once('end', end);
      }
    }
    try {
      // Exactly one call, to the authenticated stock Connection carrier. No service
      // mutation, replacement route, request replay, or fabricated Response exists here.
      const result = await next();
      if (row) row.routeCompletedAt = Date.now();
      if (this.gate?.row === row && this.state === 'capturing') this.complete();
      return result;
    } catch (error) {
      if (this.gate?.row === row) this.fail('NATIVE_REMOVE_ROUTE_FAILURE');
      throw error;
    } finally { restoreInput(); }
  }

  claim(req, res, row, socketState, requestSha256, responseBaseline) {
    this.healthy();
    assert.equal(this.state, 'armed', 'unexpected or replayed Qt remove');
    const armed = this.armed;
    assert.equal(row.expectedRevision, armed.expectedRevision);
    assert.equal(row.itemIds.length, armed.selected.size);
    assert.ok(row.itemIds.every(id => armed.selected.has(id)), 'remove identity set differs from arm');
    assert.ok(!res.headersSent && !res.destroyed && !req.socket.destroyed);
    assert.equal(req.headers.expect, undefined, 'no pre-admission interim response permitted');
    assert.equal(req.socket.bytesWritten, responseBaseline, 'response bytes preceded the identity gate');
    assert.equal(socketState.active.size, 1, 'remove must own its response connection');
    const gate = { req, res, row, socket: req.socket, socketState, baseline: responseBaseline,
      requestSha256, frame: new Frame(responseLimit), ended: false, flush: false };
    const write = res.write, end = res.end, flushHeaders = res.flushHeaders;
    gate.restore = () => { res.write = write; res.end = end; res.flushHeaders = flushHeaders; };
    res.write = (chunk, encoding, callback) => {
      try {
        assert.ok(!gate.ended);
        gate.frame.add(chunk, encoding);
        const done = typeof encoding === 'function' ? encoding : callback;
        if (typeof done === 'function') process.nextTick(done);
        return true;
      } catch { this.fail('REMOVE_OUTPUT_FAILURE'); return false; }
    };
    res.end = (chunk, encoding, callback) => {
      try {
        assert.ok(!gate.ended);
        if (typeof chunk !== 'function') gate.frame.add(chunk, encoding);
        gate.endCallback = typeof chunk === 'function' ? chunk : typeof encoding === 'function' ? encoding : callback;
        gate.ended = true;
        row.status = res.statusCode;
        row.responseCompletedAt = Date.now();
      } catch { this.fail('REMOVE_OUTPUT_FAILURE'); }
      return res;
    };
    // writeHead only prepares Node's native headers. Prevent an explicit flush from
    // bypassing the body gate; no socket or server method is replaced.
    res.flushHeaders = () => { gate.flush = true; };
    const closed = () => {
      if (!['dropping', 'dropped', 'delivered', 'failed'].includes(this.state)) this.fail('REMOVE_CONNECTION_CLOSED');
    };
    res.once('close', closed);
    gate.removeCloseListener = () => res.off('close', closed);
    this.gate = gate;
    this.state = 'capturing';
    row.armedRemove = true;
  }

  unsent() {
    const gate = this.gate;
    assert.ok(gate && !gate.res.destroyed && !gate.socket.destroyed && !gate.res.writableEnded);
    assert.equal(gate.socketState.active.size, 1);
    assert.ok(gate.socketState.active.has(gate.res));
    assert.equal(gate.socket.bytesWritten - gate.baseline, 0, 'original response bytes escaped');
    assert.equal(gate.res.outputSize, 0, 'original response bytes queued outside the gate');
  }

  complete() {
    try {
      const gate = this.gate, armed = this.armed;
      assert.ok(gate.req.complete && gate.ended && gate.row.routeCompletedAt);
      assert.equal(gate.res.statusCode, 200, 'real remove was not accepted');
      this.unsent();
      const bytes = gate.frame.bytes(), body = JSON.parse(bytes.toString('utf8'));
      assert.equal(body.ok, true);
      assert.deepEqual(body.snapshot.scope, this.scope);
      assert.equal(body.snapshot.revision, armed.expectedRevision + 1);
      assert.deepEqual(body.snapshot.items, armed.before.items.filter(item => !armed.selected.has(item.id)),
        'remove changed a different identity set or modified a surviving item');
      // A separate synchronous native-index read, not a second service snapshot or
      // GET, freezes the authoritative n+1 bucket before any independent C commit.
      gate.diskSnapshot = this.diskSnapshot();
      assert.deepEqual(gate.diskSnapshot, body.snapshot, 'real response differs from native committed bucket');
      gate.receipt = freeze({ itemIds: gate.row.itemIds, expectedRevision: armed.expectedRevision,
        status: gate.res.statusCode, revision: body.snapshot.revision, scope: body.snapshot.scope,
        bodyBytes: bytes.length, bodySha256: hash(bytes), requestSha256: gate.requestSha256,
        sentBytes: 0, order: gate.row.order, connection: gate.row.connection, delivery: 'held' });
      if (this.scene === 'remove-ack-lost') {
        this.state = 'held';
        this.deadline(30000, 'HELD_REMOVE_EXPIRED');
        armed.ready.resolve();
      } else {
        this.state = 'delivering';
        this.deadline(5000, 'NORMAL_REMOVE_NOT_FINISHED');
        gate.res.once('finish', () => {
          try {
            assert.equal(this.state, 'delivering');
            const sentBytes = gate.socket.bytesWritten - gate.baseline;
            assert.ok(sentBytes > 0);
            gate.receipt = freeze({ ...gate.receipt, sentBytes, delivery: 'delivered' });
            this.state = 'delivered';
            clearTimeout(this.timer);
            gate.removeCloseListener();
            armed.ready.resolve();
          } catch { this.fail('NORMAL_REMOVE_DELIVERY_FAILURE'); }
        });
        gate.restore();
        if (gate.flush) gate.res.flushHeaders();
        for (const chunk of gate.frame.chunks) gate.res.write(chunk);
        gate.res.end(gate.endCallback);
        gate.frame.clear();
      }
    } catch { this.fail('REMOVE_COMMIT_WITNESS_FAILURE'); }
  }

  async held() {
    this.healthy();
    assert.equal(this.scene, 'remove-ack-lost');
    assert.ok(this.armed);
    await this.armed.ready.promise;
    this.healthy();
    assert.equal(this.state, 'held');
    this.unsent();
    return { ok: true, receipt: this.gate.receipt, diskSnapshot: this.gate.diskSnapshot };
  }

  async drop() {
    await this.held();
    const gate = this.gate, current = this.diskSnapshot();
    assert.equal(current.revision, gate.diskSnapshot.revision + 1, 'independent C must commit while remove is held');
    const retained = new Set(gate.diskSnapshot.items.map(item => item.id));
    assert.deepEqual(current.items.filter(item => retained.has(item.id)), gate.diskSnapshot.items);
    const added = current.items.filter(item => !retained.has(item.id));
    assert.equal(added.length, 1, 'exactly one independent C identity required');
    assert.ok(!this.armed.before.items.some(item => item.id === added[0].id));
    assert.ok(current.items.every(item => !this.armed.selected.has(item.id)));
    const peers = this.requests.filter(row => row.source === 'peer' && row.method === 'POST' && row.op === 'stage'
      && row.expectedRevision === gate.diskSnapshot.revision && row.status === 200 && row.finishedAt && !row.aborted);
    assert.equal(peers.length, 1, 'one independently admitted peer stage required');
    const peer = peers[0];
    assert.ok(peer.order > gate.row.order && peer.connection !== gate.row.connection);
    this.unsent();
    this.state = 'dropping';
    clearTimeout(this.timer);
    gate.restore();
    try {
      await new Promise((resolve, reject) => {
        const closed = () => { clearTimeout(timer); resolve(); };
        const timer = setTimeout(() => {
          gate.res.off('close', closed);
          reject(new Error('REMOVE_DROP_TIMEOUT'));
        }, 2000);
        gate.res.once('close', closed);
        // Only the original still-unfinished response owns this socket. No listener,
        // host, peer request, observer request, or other socket is stopped.
        gate.res.destroy();
      });
      assert.ok(gate.socket.destroyed && gate.res.destroyed);
      assert.equal(gate.socket.bytesWritten - gate.baseline, 0);
      gate.receipt = freeze({ ...gate.receipt, delivery: 'dropped' });
      gate.peerCommit = freeze({ order: peer.order, connection: peer.connection, revision: current.revision, itemIds: [added[0].id] });
      this.state = 'dropped';
      gate.removeCloseListener();
      gate.frame.clear();
      return { ok: true, receipt: gate.receipt, diskSnapshot: gate.diskSnapshot, peerCommit: gate.peerCommit };
    } catch (error) { this.fail('REMOVE_DROP_FAILURE'); throw error; }
  }

  evidence() {
    return { scene: this.scene, state: this.state, ...(this.failure && { failure: this.failure }),
      ...(this.gate?.receipt && { receipt: this.gate.receipt, diskSnapshot: this.gate.diskSnapshot }),
      ...(this.gate?.peerCommit && { peerCommit: this.gate.peerCommit }) };
  }

  dispose() {
    if (this.disposed) return;
    if (this.armed && !['delivered', 'dropped', 'failed'].includes(this.state)) this.fail('UNFINISHED_REMOVE_ON_DISPOSE');
    this.disposed = true;
    clearTimeout(this.timer);
    this.gate?.restore();
    this.gate?.removeCloseListener();
    this.gate?.frame.clear();
    for (const cleanup of this.cleanups) cleanup();
  }
}
