import { AsyncLocalStorage } from 'node:async_hooks';
import type { Context } from '@deepseek-ai/cordis';
import type {} from '@deepseek-ai/dsh-client-connection';
import type {} from '@deepseek-ai/dsh-session';
import type { ForkReceipts } from './fork-sources.js';

// Metadata frames only. Exceeding this ceiling drops the observation, never the native request/response.
const MAX_FRAME_BYTES = 64 * 1024;
const object = (x: unknown): x is Record<string, unknown> => x !== null && typeof x === 'object' && !Array.isArray(x);
class Frame {
  private chunks: Buffer[] = [];
  private bytes = 0;
  add(chunk: unknown, encoding?: unknown): void {
    if (this.bytes > MAX_FRAME_BYTES || (typeof chunk !== 'string' && !(chunk instanceof Uint8Array))) return;
    const codec = typeof encoding === 'string' && Buffer.isEncoding(encoding) ? encoding : 'utf8';
    this.bytes += typeof chunk === 'string' ? Buffer.byteLength(chunk, codec) : chunk.byteLength;
    if (this.bytes > MAX_FRAME_BYTES) { this.chunks = []; return; }
    if (typeof chunk === 'string') this.chunks.push(Buffer.from(chunk, codec));
    else this.chunks.push(Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength));
  }
  json(): Record<string, unknown> | undefined {
    if (!this.chunks.length) return;
    const data = this.chunks.length === 1 ? this.chunks[0]! : Buffer.concat(this.chunks, this.bytes);
    try { const value: unknown = JSON.parse(data.toString('utf8')); return object(value) ? value : undefined; }
    catch { return undefined; }
  }
}

/** Only the installed Connection's authenticated node:http carrier has this boundary. Never take over an RPC route. */
export function mountForkReceipts(ctx: Context, store: ForkReceipts): void {
  const created = new AsyncLocalStorage<Set<string>>();
  ctx.on('session/created', session => {
    if (session.header.isSeeded && session.header.origin === undefined) created.getStore()?.add(session.id);
  }, {global:true});
  ctx.effect(() => async () => { created.disable(); await store.drain(); });
  ctx.on('connection/request', async (req, res, next) => {
    if (req.method !== 'POST' || req.url?.split('?', 1)[0] !== '/api/session/fork' ||
        req.headers['content-type']?.split(';', 1)[0]?.trim().toLowerCase() !== 'application/json') return next();
    const request = new Frame(), response = new Frame(), children = new Set<string>();
    let replyEnded = false;
    // Observe the read that the bridge itself performs, not a second data consumer. Observe the outgoing
    // bytes ABOVE compression. The original methods, chunks, callbacks, backpressure and exceptions are preserved.
    const read = req.read, write = res.write, end = res.end;
    req.read = new Proxy(read, {apply(fn, self, args) {
      const chunk = Reflect.apply(fn, self, args); request.add(chunk); return chunk;
    }});
    res.write = new Proxy(write, {apply(fn, self, args) {
      response.add(args[0], args[1]); return Reflect.apply(fn, self, args);
    }});
    res.end = new Proxy(end, {apply(fn, self, args) {
      response.add(args[0], args[1]);
      const result = Reflect.apply(fn, self, args);
      replyEnded = true;
      return result;
    }});
    try {
      await created.run(children, next);
    } finally {
      req.read = read; res.write = write; res.end = end;
    }
    // The gzip layer can finish the socket later. The receipt is for the ended business reply, not network delivery.
    if (!children.size || !req.complete || !replyEnded || res.statusCode !== 200) return;
    const input = request.json(), output = response.json();
    if (input?.type !== 'client-request' || input.method !== 'session/fork' || typeof input.rpcId !== 'string' ||
        output?.type !== 'server-response' || output.rpcId !== input.rpcId || !object(output.result) ||
        output.result.ok !== true || !object(output.result.value) || !object(input.payload) ||
        !object(input.payload.args) || !object(input.payload.args.request)) return;
    const source = input.payload.args.request.sessionId, child = output.result.value.sessionId;
    if (typeof child !== 'string' || typeof source !== 'string' || !source || child === source || !children.has(child)) return;
    // Native success is already authoritative. A local receipt I/O failure must not invite a second fork.
    try { await store.publish(child, source); }
    catch { ctx.logger.warn('Could not persist an observed session/fork receipt; do not retry the fork to repair its history.'); }
  });
}
