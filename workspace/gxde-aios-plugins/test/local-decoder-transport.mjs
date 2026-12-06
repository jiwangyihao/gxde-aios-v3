// Opt-in managed QA process only. Install BEFORE importing the official Host or loading its model adapter.
import { AsyncLocalStorage } from 'node:async_hooks';
import { createRequire } from 'node:module';
import { realpath } from 'node:fs/promises';
import { isAbsolute, join, relative, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { check, ProbeFailure, safeFailure } from './managed-host-lifecycle.mjs';
import { isReverseOwnerClass, openDecoderOwner, readDecoderDescriptor, socketPorts } from './local-decoder-owner.mjs';
import { ModelDiscoveryTrace } from './local-model-discovery-trace.mjs';

// Only the invocation bound to this connector may carry a category; aggregate route stats never do.
export function recordDecoderRefusal(counters, scopedCounters, code, cause) {
  const refusal = new ProbeFailure(code);
  counters.refused++;
  counters.lastRefusal = code;
  if (scopedCounters) {
    scopedCounters.refused++;
    scopedCounters.lastRefusal = code;
    if (code === 'decoder-peer-not-original' && cause instanceof ProbeFailure && cause.code === code
      && isReverseOwnerClass(cause.reverseOwnerClass)) {
      scopedCounters.peerRefusalClasses ??= new WeakMap();
      scopedCounters.peerRefusalClasses.set(refusal, cause.reverseOwnerClass);
    }
  }
  return refusal;
}

// No preflight socket: the only successful result is delivery of this very socket to Undici.
function ownerConnector(dial, owner, port, counters, isClosed, scopedCounters) {
  const refuse = (code, cause) => recordDecoderRefusal(counters, scopedCounters, code, cause);
  return (options, deliver) => {
    if (isClosed() || options.protocol !== 'http:' || options.hostname !== '127.0.0.1'
      || Number(options.port) !== port || options.httpSocket || options.servername) {
      deliver(refuse('decoder-origin-refused'), null); return;
    }
    dial(options, (error, socket) => {
      if (error) { deliver(refuse('decoder-connect-failed'), null); return; }
      const verify = async () => {
        const [clientPort, serverPort] = socketPorts(socket, port);
        const deadline = performance.now() + 1000;
        // Windows' owner table and the accepted descriptor on Linux need not be visible at SYN completion.
        // Missing evidence may be sampled again on the same held socket, never by redialing.
        do {
          check(!isClosed(), 'decoder-guard-closed');
          await owner.alive();
          if (await owner.match(clientPort, serverPort)) {
            await owner.alive();
            check(!isClosed() && socketPorts(socket, port)[0] === clientPort, 'decoder-socket-changed');
            return;
          }
          socketPorts(socket, port);
          if (performance.now() >= deadline) break;
          await delay(20);
        } while (true);
        throw new ProbeFailure('decoder-peer-unproved');
      };
      verify().then(() => {
        counters.admitted++;
        if (scopedCounters) scopedCounters.admitted++;
        deliver(null, socket);
      }, cause => {
        socket.destroy();
        const code = cause instanceof ProbeFailure ? safeFailure(cause) : 'decoder-owner-check-unavailable';
        deliver(refuse(code, cause), null);
      });
    });
  };
}

export async function installDecoderGuard(runtime, descriptorPath, descriptorDigest) {
  const expected = await readDecoderDescriptor(descriptorPath, descriptorDigest);
  const origin = 'http://127.0.0.1:' + expected.port;
  const require = createRequire(join(runtime.root, 'package.json'));
  const file = await realpath(require.resolve('undici')), tail = relative(runtime.root, file);
  check(tail && tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail), 'installed-undici-required');
  const { Client, buildConnector, setGlobalDispatcher } = require(file);
  const owner = await openDecoderOwner(runtime, expected);
  const stats = { metadata: { admitted: 0, refused: 0 }, chat: { admitted: 0, refused: 0 }, routeRefused: 0 };
  const clients = {};
  const scopedClients = new Set();
  const discoveryScope = new AsyncLocalStorage();
  let closed = false;
  let createClient;
  try {
    const dial = buildConnector({ allowH2: false, timeout: 3000 });
    createClient = (kind, scopedCounters) => new Client(origin, { allowH2: false, pipelining: 0,
      connect: ownerConnector(dial, owner, expected.port, stats[kind], () => closed, scopedCounters) });
    for (const kind of ['metadata', 'chat']) clients[kind] = createClient(kind);
    // Node fetch (including the OpenAI SDK default fetch) uses this public dispatcher interface.
    // No fallback dispatcher, proxy, CONNECT, redirect target, foreign origin or arbitrary path.
    setGlobalDispatcher({ dispatch(opts, handler) {
      const selected = opts.method === 'GET' && opts.path === '/v1/models' ? 'metadata'
        : opts.method === 'POST' && opts.path === '/v1/chat/completions' ? 'chat' : null;
      if (closed || !selected || new URL(opts.origin).href !== origin + '/' || opts.upgrade) {
        stats.routeRefused++; throw new ProbeFailure('decoder-route-refused');
      }
      // Select before connection/queue work; the connector retains its own counters across async owner checks.
      const scopedClient = selected === 'metadata' ? discoveryScope.getStore() : undefined;
      return (scopedClient ?? clients[selected]).dispatch(opts, handler);
    } });
  } catch (error) { await owner.close(); throw error; }
  return { stats,
    createDiscovery() {
      let client;
      const trace = new ModelDiscoveryTrace(() => client !== undefined && discoveryScope.getStore() === client);
      const counters = { admitted: 0, refused: 0 };
      let started = false;
      return {
        async run(host, apiKey) {
          check(!started, 'decoder-discovery-already-started');
          started = true;
          client = createClient('metadata', counters);
          scopedClients.add(client);
          try {
            await discoveryScope.run(client, () => trace.run(host, origin, expected.model, counters, apiKey));
          } finally {
            try { await client.destroy(); }
            finally {
              scopedClients.delete(client);
              if (closed && !scopedClients.size) discoveryScope.disable();
            }
          }
        },
        snapshot() { return trace.snapshot(); },
      };
    },
    async close() {
      if (closed) return;
      closed = true; // Leave the dedicated process fail-closed; never restore an unguarded dispatcher.
      try {
        const destroying = Object.values(clients).map(client => client.destroy());
        for (const client of scopedClients) destroying.push(client.destroy());
        await Promise.all(destroying);
      } finally {
        if (!scopedClients.size) discoveryScope.disable();
        await owner.close();
      }
    },
  };
}
