// Opt-in managed QA process only. Install BEFORE importing the official Host or loading its model adapter.
import { createRequire } from 'node:module';
import { realpath } from 'node:fs/promises';
import { isAbsolute, join, relative, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { check, ProbeFailure, safeFailure } from './managed-host-lifecycle.mjs';
import { openDecoderOwner, readDecoderDescriptor, socketPorts } from './local-decoder-owner.mjs';

// No preflight socket: the only successful result is delivery of this very socket to Undici.
function ownerConnector(dial, owner, port, counters, isClosed) {
  return (options, deliver) => {
    if (isClosed() || options.protocol !== 'http:' || options.hostname !== '127.0.0.1'
      || Number(options.port) !== port || options.httpSocket || options.servername) {
      counters.refused++; deliver(new ProbeFailure('decoder-origin-refused'), null); return;
    }
    dial(options, (error, socket) => {
      if (error) { counters.refused++; deliver(new ProbeFailure('decoder-connect-failed'), null); return; }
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
      verify().then(() => { counters.admitted++; deliver(null, socket); }, cause => {
        socket.destroy(); counters.refused++;
        const code = cause instanceof ProbeFailure ? safeFailure(cause) : 'decoder-owner-check-unavailable';
        counters.lastRefusal = code; deliver(new ProbeFailure(code), null);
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
  let closed = false;
  try {
    const dial = buildConnector({ allowH2: false, timeout: 3000 });
    for (const kind of ['metadata', 'chat']) {
      clients[kind] = new Client(origin, { allowH2: false, pipelining: 0,
        connect: ownerConnector(dial, owner, expected.port, stats[kind], () => closed) });
    }
    // Node fetch (including the OpenAI SDK default fetch) uses this public dispatcher interface.
    // No fallback dispatcher, proxy, CONNECT, redirect target, foreign origin or arbitrary path.
    setGlobalDispatcher({ dispatch(opts, handler) {
      const selected = opts.method === 'GET' && opts.path === '/v1/models' ? 'metadata'
        : opts.method === 'POST' && opts.path === '/v1/chat/completions' ? 'chat' : null;
      if (closed || !selected || new URL(opts.origin).href !== origin + '/' || opts.upgrade) {
        stats.routeRefused++; throw new ProbeFailure('decoder-route-refused');
      }
      return clients[selected].dispatch(opts, handler);
    } });
  } catch (error) { await owner.close(); throw error; }
  return { stats,
    async discover(host) {
      // No stored route/credential supplied: ask the official adapter to list this endpoint, not its catalog.
      const before = stats.metadata.admitted;
      const models = await host.ctx.get('llm').discoverModels('llm-pi-ai', { baseURL: origin + '/v1', api: 'openai-completions' }, AbortSignal.timeout(6000));
      check(stats.metadata.admitted === before + 1 && models.some(m => m.id === expected.model), 'verified-model-not-advertised');
    },
    async close() {
      if (closed) return;
      closed = true; // Leave the dedicated process fail-closed; never restore an unguarded dispatcher.
      try { await Promise.all(Object.values(clients).map(client => client.destroy())); }
      finally { await owner.close(); }
    },
  };
}
