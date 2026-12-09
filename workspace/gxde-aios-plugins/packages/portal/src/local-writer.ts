import type { Context } from '@deepseek-ai/cordis';
import { resolveHostId } from '@gxde-aios/plugin-kit/host';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { resolve, join } from 'node:path';
import { setTimeout as pause } from 'node:timers/promises';
import { PortalService } from './index.js';
import { defaultDataDir, digest, resolveLimits } from './storage.js';
import { connectWriter, publishWriter } from './writer-transport.js';
import type { PreparedCommit, WriterPeer } from './writer-transport.js';
import { PortalError } from './types.js';
import type { PortalConfig } from './types.js';

function identity(config: PortalConfig) {
  const hostId = resolveHostId(config.hostId, config.dataDir);
  return { hostId, root: join(resolve(config.dataDir ?? defaultDataDir()), 'hosts', digest(hostId)) };
}
function isBusy(error: unknown) { return error instanceof PortalError && error.code === 'busy'; }
async function attach(root: string, hostId: string, role: 'desktop' | 'host') {
  // A competing startup owns the real lock before its authenticated listener is published.
  // Retry only discovery, never a business request or a failed mutation.
  const end = Date.now() + 3000;
  for (;;) {
    try { return await connectWriter(root, hostId, role); }
    catch (error) {
      const code = (error as NodeJS.ErrnoException)?.code;
      if (code !== 'ENOENT' && code !== 'ECONNREFUSED' && code !== 'ECONNRESET') throw error;
      if (Date.now() >= end) throw new PortalError('unavailable', 'The existing Portal writer cannot be reached.');
      await pause(35);
    }
  }
}

/** A stock Host owns the store if first, otherwise uses the already-running writer for every commit. */
export async function mountLocalWriter(ctx: Context, config: PortalConfig, mount: (ctx: Context, service: PortalService, close?: () => Promise<void>) => void) {
  const { root, hostId } = identity(config);
  let service: PortalService;
  try { service = new PortalService({ ...config, hostId }); }
  catch (error) {
    if (!isBusy(error)) throw error;
    let connection = await attach(root, hostId, 'host');
    let opening: Promise<void> | undefined, disposed = false;
    const peer: WriterPeer = {
      get alive() { return !disposed && connection.alive; },
      commit(change: PreparedCommit) { return connection.commit(change); },
      read(scope) { return connection.read(scope); },
      refresh() {
        if (disposed) return Promise.reject(new PortalError('closed', 'Portal service is disposed.'));
        return opening ??= acquireClient(config, 'host').then(async next => {
          if (disposed) await next.close(); else connection = next;
        }).finally(() => { opening = undefined; });
      },
    };
    service = new PortalService({ ...config, ...connection.limits, hostId }, peer);
    mount(ctx, service, async () => {
      disposed = true;
      try { await connection.close(); } finally { await service.close(); }
    });
    return;
  }
  try {
    const close = await publishWriter(service, root, resolveLimits(config));
    mount(ctx, service, async () => { try { await close(); } finally { await service.close(); } });
  } catch (error) { await service.close(); throw error; }
}

export async function runStandalone(config: PortalConfig) {
  const { root, hostId } = identity(config);
  let service: PortalService;
  try { service = new PortalService({ ...config, hostId }); }
  catch (err) { if (isBusy(err)) return 'busy'; throw err; }
  try {
    let close: () => Promise<void>;
    let closing = false;
    const stop = async () => {
      if (closing) return;
      closing = true;
      try { await close(); } finally { await service.close(); }
    };
    close = await publishWriter(service, root, resolveLimits(config), () => { void stop(); });
    process.once('SIGTERM', stop); process.once('SIGINT', stop);
    return 'ready';
  } catch (error) { await service.close(); throw error; }
}

async function acquireClient(config: PortalConfig, role: 'desktop' | 'host') {
  const { root, hostId } = identity(config);
  let link;
  try { link = await connectWriter(root, hostId, role); }
  catch (error) {
    const code = (error as NodeJS.ErrnoException)?.code;
    if (code !== 'ENOENT' && code !== 'ECONNREFUSED' && code !== 'ECONNRESET') throw error;
    const entry = fileURLToPath(new URL('./standalone.js', import.meta.url));
    const child = spawn(process.execPath, [entry], { detached: true, stdio: ['ignore','ignore','ignore','ipc'], windowsHide: true });
    const started = Promise.withResolvers<void>();
    const timer = setTimeout(() => started.reject(new PortalError('unavailable', 'Local staging startup timed out.')), 5000);
    child.once('message', message => {
      if (message === 'ready' || message === 'busy') started.resolve();
      else started.reject(new PortalError('unavailable', 'Local staging could not start.'));
    });
    child.once('error', started.reject);
    child.send(config, error => { if (error) started.reject(error); });
    child.once('exit', () => started.reject(new PortalError('unavailable', 'Local staging process exited.')));
    try { await started.promise; }
    finally { clearTimeout(timer); if (child.connected) child.disconnect(); child.unref(); }
    link = await attach(root, hostId, role);
  }
  return link;
}

/** Explicit desktop activation; the writer outlives individual client pipes. */
export async function openLocalStaging() {
  const link = await acquireClient({}, 'desktop');
  return { hostId: link.hostId, request: link.request, close: link.close, closed: link.closed };
}
