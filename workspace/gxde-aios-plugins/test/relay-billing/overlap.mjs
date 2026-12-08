// One controlled credential-completion order, not a claim about the stock provider's HTTP scheduling.
import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { mock } from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';
import { startRelay } from './fixture.mjs';

const requireInstalled = createRequire('/runtime/package.json');
const { LocalCredentialProvider } = await import(pathToFileURL(requireInstalled.resolve('@deepseek-ai/dsh-credentials-local')));
const firstRead = Promise.withResolvers(), bothRead = Promise.withResolvers(), releaseReads = Promise.withResolvers();
const received = Promise.withResolvers(), releaseResponse = Promise.withResolvers();
const trace = { passed: false, scope: 'two real panel clients; only credential resolution timing is controlled',
  credentialReads: 0, upstreamCount: 0, terminals: {}, events: [] };
let lab, wrapped, responseReleased = false;
class Failure extends Error {}
function check(condition, code) { if (!condition) throw new Failure(code); }
async function bounded(promise, code) {
  let timer;
  try { return await Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new Failure(code)), 4500); })]); }
  finally { clearTimeout(timer); }
}
function observe(client, id, caller) {
  return client.settled(id).then(frame => {
    check(frame.pending === id, 'uncorrelated-terminal');
    trace.terminals[caller] = { type: frame.t, reason: frame.reason ?? null, afterRelease: responseReleased };
    trace.events.push(caller + ':' + frame.t);
    return frame;
  });
}
try {
  check(process.argv[2] === 'dashboard' && process.argv.length === 3, 'invalid-mode');
  lab = await startRelay('dashboard', async ({ path, account }) => {
    check(path === '/v1/dashboard/billing/usage' && account === 'A', 'wrong-upstream');
    ++trace.upstreamCount;
    trace.events.push('upstream-arrived'); received.resolve(); await releaseResponse.promise;
    return { body: { object: 'list', total_usage: 2481, currency: 'CNY' } };
  });
  await lab.select('A');
  const first = await lab.client(), second = await lab.client();
  // Arm after selection. Both calls read the actual local store; they return its unmodified results together.
  const resolve = LocalCredentialProvider.prototype.resolve;
  wrapped = mock.method(LocalCredentialProvider.prototype, 'resolve', function(ref) {
    const actual = resolve.call(this, ref);
    if (ref !== lab.credentialRef || trace.credentialReads >= 2) return actual;
    return actual.then(value => {
      check(value?.source === 'file', 'not-managed-credential');
      ++trace.credentialReads; trace.events.push('credential-read');
      (trace.credentialReads === 1 ? firstRead : bothRead).resolve();
      return releaseReads.promise.then(() => value);
    });
  });
  const firstId = await first.invoke(); await bounded(firstRead.promise, 'first-read-missing');
  const firstDone = observe(first, firstId, 'first');
  const secondId = await second.invoke(); await bounded(bothRead.promise, 'second-read-missing');
  check(firstId !== secondId && lab.requests.length === 0, 'admission-before-barrier');
  const secondDone = observe(second, secondId, 'second');
  wrapped.mock.restore(); wrapped = undefined;
  trace.events.push('release-both-reads'); releaseReads.resolve();
  await bounded(received.promise, 'upstream-missing');
  first.cancel(firstId);
  const cancelled = await firstDone;
  check(cancelled.t === 'void' && cancelled.reason === 'cancelled', 'first-not-cancelled');
  // The receiver still withholds its response. A pong fences earlier terminal frames on the survivor's own stream.
  await second.fence(); trace.events.push('survivor-pong');
  trace.survivorTerminalAtFence = trace.terminals.second?.type ?? null;
  responseReleased = true; trace.events.push('release-upstream'); releaseResponse.resolve();
  const survivor = await secondDone;
  check(trace.survivorTerminalAtFence === null && trace.terminals.second.afterRelease, 'survivor-finished-before-release');
  check(survivor.t === 'done', 'survivor-not-completed');
  // The official data feed may publish after the action terminal. This wait is only for the result, not for cancellation ordering.
  const deadline = performance.now() + 1500;
  for (;;) {
    const row = (await lab.view()).data.gateway;
    if (row.summary) {
      const used = row.summary.used;
      check(used?.length === 1 && used[0].amount === 24.81 && used[0].currency === 'CNY' && row.value === '24.81 CNY' && !row.summary.remaining, 'wrong-shared-result');
      trace.observedUsage = used[0]; break;
    }
    check(performance.now() < deadline, 'shared-result-not-published'); await delay(15);
  }
  check(trace.upstreamCount === 1 && lab.requests.length === 1 && lab.requests[0].status === 200, 'unexpected-receiver-count');
  trace.passed = true;
} catch (error) {
  trace.failure = error instanceof Failure ? error.message : 'fixture-or-transport';
} finally {
  wrapped?.mock.restore(); releaseReads.resolve(); releaseResponse.resolve();
  if (lab) {
    try { await lab.stop(); } catch { trace.passed = false; trace.failure ??= 'fixture-shutdown'; }
    trace.receipts = lab.requests.map(({ path, account, status }) => ({ path, account, status }));
    trace.counters = lab.counters;
  }
  await writeFile('/receipts/overlap.json', JSON.stringify(trace, null, 2) + '\n', { mode: 0o600 });
  process.exitCode = trace.passed ? 0 : 1;
}
