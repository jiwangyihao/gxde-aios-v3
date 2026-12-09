/// <reference lib="es2024.promise" />
import { randomBytes, randomUUID } from 'node:crypto';
import { constants, closeSync, fstatSync, lstatSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import { createServer, request } from 'node:https';
import { once } from 'node:events';
import type { IncomingMessage, ServerResponse } from 'node:http';
import type { TLSSocket } from 'node:tls';
import { join } from 'node:path';
import { deserialize, serialize } from 'node:v8';
import { errorCode, resolveLimits, StagingCapacityError } from './storage.js';
import type { ImportStamp, Limits } from './storage.js';
import { PortalError } from './types.js';
import type { PortalConfig, PortalScope, PortalSnapshot, StagedItem } from './types.js';
import type { PortalService } from './index.js';
import { stagingRoute } from './route.js';

// The original desktop route handles stage, bytes, pin, reorder and remove. Native Host
// consumers also prepare scoped transactions. Only the elected service may commit them.
export interface PreparedCommit {
  scope: PortalScope; revision: number; items: StagedItem[];
  blobs?: ReadonlyMap<string, Uint8Array>; stamp?: ImportStamp;
}
export const commitFromHost = Symbol('commit from local Host');
export interface WriterPeer {
  readonly alive: boolean;
  read(scope: PortalScope): Promise<PortalSnapshot>;
  commit(change: PreparedCommit): Promise<PortalSnapshot>;
  refresh(): Promise<void>;
}
export interface RouteResult { status: number; body: unknown }
type Role = 'desktop' | 'host';
interface Address { hostId: string; port: number; desktop: string; host: string }
const fileName = 'local-writer.json';
const policy = { minVersion: 'TLSv1.2', maxVersion: 'TLSv1.2', ciphers: 'PSK-AES128-GCM-SHA256' } as const;
const routePath = '/api/gxde-portal/v1/staging';
const routeLimit = 48 * 1024 * 1024;
const unavailable = () => new PortalError('unavailable', 'The local Portal writer is unavailable.');

function privateRoot(root: string): void {
  const st = lstatSync(root);
  if (!st.isDirectory() || (process.getuid && (st.uid !== process.getuid() || (st.mode & 0o022)))) throw unavailable();
}
function address(root: string, hostId: string): Address {
  privateRoot(root);
  const fd = openSync(join(root, fileName), constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0));
  try {
    const st = fstatSync(fd);
    if (!st.isFile() || st.size > 4096 || (process.getuid && (st.uid !== process.getuid() || (st.mode & 0o077)))) throw unavailable();
    const data = JSON.parse(readFileSync(fd, 'utf8')) as Address;
    if (data.hostId !== hostId || !Number.isInteger(data.port) || data.port < 1 || data.port > 65535
      || typeof data.desktop !== 'string' || !/^[0-9a-f]{64}$/.test(data.desktop)
      || typeof data.host !== 'string' || !/^[0-9a-f]{64}$/.test(data.host)) throw unavailable();
    return data;
  } finally { closeSync(fd); }
}
async function collect(input: IncomingMessage, limit: number): Promise<Buffer> {
  let size = 0;
  const parts: Buffer[] = [];
  for await (const chunk of input) {
    size += chunk.length;
    if (size > limit) throw new PortalError('limit', 'Local staging message exceeds its limit.');
    parts.push(chunk);
  }
  return parts.length === 1 ? parts[0] : Buffer.concat(parts, size);
}
function respond(res: ServerResponse, status: number, body: unknown): void {
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(body));
}

/** Publish only while owning writer.sqlite; the next owner can safely replace a stale address. */
export async function publishWriter(service: PortalService, root: string, limits: Limits, onIdle?: () => void) {
  privateRoot(root);
  const secrets = { desktop: randomBytes(32), host: randomBytes(32) };
  const roles = new WeakMap<TLSSocket, Role>();
  const route = stagingRoute(service);
  const leases = new Set<ServerResponse>();
  let timer: NodeJS.Timeout | undefined, closing = false;
  const idle = (ms: number) => {
    clearTimeout(timer);
    if (!closing && onIdle && !leases.size) timer = setTimeout(onIdle, ms);
  };
  // Mutual PSK authentication binds each connection to this store generation before
  // any payload is sent. Reuse of a dead writer's TCP port cannot disclose a draft.
  const server = createServer({ ...policy, handshakeTimeout: 3000, pskCallback(socket, identity) {
    if (identity !== 'desktop' && identity !== 'host') return null;
    roles.set(socket, identity);
    return secrets[identity];
  } }, async (req, res) => {
    try {
      if (closing) throw unavailable();
      const role = roles.get(req.socket as TLSSocket);
      if (!role) { respond(res, 403, { ok: false }); return; }
      if (req.method === 'GET' && req.url === '/lease') {
        leases.add(res); clearTimeout(timer);
        res.once('close', () => { leases.delete(res); idle(3000); });
        res.writeHead(200, { 'Content-Type': 'application/x-ndjson', 'Cache-Control': 'no-store' });
        res.write(JSON.stringify({ hostId: service.hostId, limits }) + '\n');
      } else if (req.url === routePath && (req.method === 'GET' || req.method === 'POST')) {
        const body = req.method === 'POST' ? (await collect(req, routeLimit)).toString('utf8') : undefined;
        const result = await route.fetch(new Request('http://127.0.0.1' + routePath, { method: req.method,
          headers: { 'Content-Type': 'application/json' }, body }));
        res.writeHead(result.status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
        res.end(Buffer.from(await result.arrayBuffer()));
      } else if (req.method === 'POST' && req.url === '/snapshot' && role === 'host') {
        const scope = JSON.parse((await collect(req, 16384)).toString('utf8'));
        respond(res, 200, await service.readSnapshot(scope));
      } else if (req.method === 'POST' && req.url === '/commit' && role === 'host') {
        // A scoped native mutation contains items and bytes already admitted by the Host.
        // The writer checks their binding and revision again, in its own operation queue.
        const change = deserialize(await collect(req, 2 * limits.maxStoredBytes + routeLimit));
        respond(res, 200, await service[commitFromHost](change));
      } else respond(res, 404, { ok: false });
    } catch (err) {
      if (res.headersSent) { res.destroy(); return; }
      const code = err instanceof PortalError ? err.code : 'unavailable';
      respond(res, code === 'revision' ? 409 : code === 'limit' ? 413 : code === 'invalid' ? 400 : 503,
        { ok: false, code, ...(err instanceof StagingCapacityError ? { maxItems: err.maxItems } : {}) });
    }
  });
  server.headersTimeout = 5000;
  server.requestTimeout = 30000;
  const path = join(root, fileName), temp = path + '.' + randomUUID();
  try {
    const listening = once(server, 'listening');
    server.listen(0, '127.0.0.1');
    await listening;
    const addr = server.address();
    if (!addr || typeof addr === 'string' || addr.address !== '127.0.0.1') throw unavailable();
    writeFileSync(temp, JSON.stringify({ hostId: service.hostId, port: addr.port,
      desktop: secrets.desktop.toString('hex'), host: secrets.host.toString('hex') }), { flag: 'wx', mode: 0o600 });
    renameSync(temp, path);
    idle(10000);
  } catch (err) {
    server.close();
    try { unlinkSync(temp); } catch (cleanup) { if (errorCode(cleanup) !== 'ENOENT') throw cleanup; }
    throw err;
  }
  return async () => {
    closing = true; clearTimeout(timer);
    for (const lease of leases) lease.end();
    // Release the endpoint and drain accepted work before dropping the actual writer lock.
    try { unlinkSync(path); } catch (err) { if (errorCode(err) !== 'ENOENT') throw err; }
    const stopped = once(server, 'close');
    server.close();
    server.closeIdleConnections();
    await stopped;
  };
}

export async function connectWriter(root: string, hostId: string, role: Role) {
  const addr = address(root, hostId);
  const key = Buffer.from(addr[role], 'hex');
  function send(path: string, method: string, body?: Buffer): Promise<IncomingMessage> {
    const pending = Promise.withResolvers<IncomingMessage>();
    const options = { ...policy, hostname: '127.0.0.1', port: addr.port, path, method, agent: false as const,
      // The PSK-only cipher suite authenticates the peer without an X.509 certificate.
      rejectUnauthorized: false, pskCallback: () => ({ identity: role, psk: key }),
      headers: { 'Content-Type': path === '/commit' ? 'application/octet-stream' : 'application/json',
        ...(body ? { 'Content-Length': body.byteLength } : {}) } };
    const req = request(options, res => {
      if (path === '/lease') req.setTimeout(0);
      pending.resolve(res);
    });
    req.setTimeout(10000, () => req.destroy(unavailable()));
    req.once('error', pending.reject);
    req.end(body);
    return pending.promise;
  }
  const lease = await send('/lease', 'GET');
  let live = true;
  const closed = Promise.withResolvers<void>();
  lease.once('close', () => { live = false; closed.resolve(); });
  lease.on('error', () => lease.destroy());
  try {
    if (lease.statusCode !== 200) throw unavailable();
    const greetingFrame = Promise.withResolvers<Buffer>();
    const timer = setTimeout(() => lease.destroy(unavailable()), 5000);
    const parts: Buffer[] = []; let length = 0;
    function data(part: Buffer) {
      length += part.length;
      if (length > 4096) { lease.destroy(unavailable()); return; }
      parts.push(part);
      if (part.includes(10)) { lease.off('data', data); greetingFrame.resolve(Buffer.concat(parts)); }
    }
    lease.on('data', data);
    lease.once('close', () => greetingFrame.reject(unavailable()));
    const hello = await greetingFrame.promise.finally(() => clearTimeout(timer));
    const greeting = JSON.parse(hello.toString('utf8'));
    if (greeting.hostId !== hostId) throw unavailable();
    const limits = resolveLimits(greeting.limits as PortalConfig);
    async function nativeSnapshot(path: '/commit' | '/snapshot', body: Buffer): Promise<PortalSnapshot> {
      if (role !== 'host' || !live) throw unavailable();
      const res = await send(path, 'POST', body);
      const reply = JSON.parse((await collect(res, 2 * limits.maxStoredBytes + routeLimit)).toString('utf8'));
      if (res.statusCode === 200) return reply as PortalSnapshot;
      if (reply.code === 'limit' && Number.isSafeInteger(reply.maxItems)) throw new StagingCapacityError(reply.maxItems);
      throw new PortalError(reply.code ?? 'unavailable', 'Local Portal transaction refused.');
    }
    return { hostId, limits, closed: closed.promise, get alive() { return live; }, close() { lease.destroy(); return closed.promise; },
      async request(method: 'GET' | 'POST', value?: unknown): Promise<RouteResult> {
        if (!live) throw unavailable();
        const res = await send(routePath, method, method === 'POST' ? Buffer.from(JSON.stringify(value)) : undefined);
        const body = JSON.parse((await collect(res, 2 * limits.maxStoredBytes + routeLimit)).toString('utf8'));
        return { status: res.statusCode!, body };
      },
      read(scope: PortalScope) { return nativeSnapshot('/snapshot', Buffer.from(JSON.stringify(scope))); },
      commit(change: PreparedCommit) { return nativeSnapshot('/commit', serialize(change)); } };
  } catch (err) { lease.destroy(); throw err; }
}
