// One stock Host, one captured AccountCost client and an independent, read-only loopback receiver.
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

async function observe() {
  const root = await contextHome();
  const values = { a: randomUUID(), b: randomUUID() };
  const prefix = 'GXDE_F080_LIVE_' + randomUUID().replaceAll('-', '') + '_';
  const refs = { a: credentialRef(prefix + 'A'), b: credentialRef(prefix + 'B') };
  const counts = () => ({ a: 0, b: 0, unexpected: 0, wrongCredential: 0 });
  const receipts = { setup: counts(), baseline: counts(), nextA: counts(), nextB: counts() };
  let phase = 'setup';
  const receiver = createServer((req, res) => {
    const tally = receipts[phase];
    const id = req.url === '/a/models' ? 'a' : req.url === '/b/models' ? 'b' : undefined;
    if (!id || req.method !== 'GET') { tally.unexpected++; res.writeHead(404).end(); return; }
    tally[id]++; // Count arrivals even when unauthorized; both original values remain valid at this receiver.
    if (req.headers.authorization !== 'Bearer ' + values[id]) { tally.wrongCredential++; res.writeHead(403).end(); return; }
    res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ data: [{ id: id + '-' + phase }] }));
  });
  receiver.listen(0, '127.0.0.1');
  await once(receiver, 'listening');
  let host;
  try {
    const origin = 'http://127.0.0.1:' + receiver.address().port;
    host = await startContextHost({ ...root, allowedOrigins: [origin], patches: [
      { id: 'llm-pi-ai', disabled: true },
      { insert: [{ id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'),
        config: { hostId: 'f080-live', statePath: join(root.home, 'accounts.json') } }] },
    ] });
    const { ctx, rpc } = host, accounts = ctx.gxdeAccountCost, store = ctx.credentials;
    const describe = () => Promise.all([store.describe(refs.a), store.describe(refs.b)]);
    const noFallback = (await describe()).every(info => !info.configured);
    if (!noFallback || values.a === values.b) throw new Error('Invalid private fixture');
    for (const id of ['a', 'b']) {
      await store.set(refs[id], values[id]);
      accounts.saveAccount({ id, name: 'Same label', providerId: 'same-provider', protocol: 'openai',
        baseUrl: origin + '/' + id, credentialRef: refs[id], models: [] });
    }
    const bothManaged = (await describe()).every(info => info.configured && info.source === 'file');
    const read = id => accounts.discoverModels(id);
    phase = 'baseline';
    const baselineA = isDeepStrictEqual(await read('a'), [{ id: 'a-baseline' }]);
    const baselineB = isDeepStrictEqual(await read('b'), [{ id: 'b-baseline' }]);

    phase = 'nextA';
    await rpc('credentials/unset', { ref: refs.a });
    let revokedRefused = false;
    try { await read('a'); } catch (error) { revokedRefused = error?.reason === 'credential-unavailable'; }
    phase = 'nextB';
    const survivingBFresh = isDeepStrictEqual(await read('b'), [{ id: 'b-nextB' }]);
    // Only inspect metadata after both requests. No reread, sleep or cache reset can help A fail.
    const [a, b] = await describe();
    return { facts: { noFallback, bothManaged, baselineA, baselineB, revokedRefused, survivingBFresh,
      aNoLongerConfigured: !a.configured, bStillManaged: b.configured && b.source === 'file',
      sameAccountClient: ctx.gxdeAccountCost === accounts, noBlockedOperations: host.network.blocked === 0 }, receipts };
  } finally {
    try { await host?.close(); } finally {
      await new Promise((resolve, reject) => { receiver.close(error => error ? reject(error) : resolve()); receiver.closeAllConnections(); });
    }
  }
}

try { console.log('GXDE_F080_LIVE ' + JSON.stringify(await observe())); }
catch { process.exitCode = 1; } // Never print a credential, request header or private response on failure.
