import assert from 'node:assert/strict';
import { test } from 'node:test';
import { assertOriginalWindowsPeer, isReverseOwnerClass } from './local-decoder-owner.mjs';
import { recordDecoderRefusal } from './local-decoder-transport.mjs';
import { ModelDiscoveryTrace } from './local-model-discovery-trace.mjs';
import { ProbeFailure } from './managed-host-lifecycle.mjs';

// Synthetic values exercise the Windows rejection decision, not native Windows API execution.
const original = 71, hostPid = 79, other = 83, model = 'qa-peer-class';
const origin = 'http://127.0.0.1:12345', secret = 'private-peer-class-sentinel';
const fresh = () => ({ admitted: 0, refused: 0 });
const host = discoverModels => ({ ctx: { get: () => ({ discoverModels }) } });
const wrapped = error => Object.assign(new Error(secret, { cause: new TypeError(secret, { cause: error }) }), { code: 'DISCOVERY_FAILED' });
function mismatch(owner, currentHost) {
  if (arguments.length === 1) currentHost = hostPid;
  let failure;
  try { assertOriginalWindowsPeer(owner, original, currentHost); }
  catch (error) { failure = error; }
  assert.ok(failure instanceof ProbeFailure);
  assert.equal(failure.code, 'decoder-peer-not-original');
  return failure;
}
async function rejectedTrace(route, scoped, code, cause) {
  const trace = new ModelDiscoveryTrace(() => false);
  const delivered = recordDecoderRefusal(route, scoped, code, cause);
  await assert.rejects(trace.run(host(async () => { throw wrapped(delivered); }), origin, model, scoped));
  return trace;
}
function absent(value) { assert.equal(Object.hasOwn(value, 'reverseOwnerClass'), false); }

for (const [category, value] of [['zero', 0], ['current-host', hostPid], ['other-nonzero', other]]) {
  test('only the rejected connection exposes ' + category, async () => {
    const cause = mismatch(value), route = fresh(), scoped = fresh();
    assert.equal(cause.reverseOwnerClass, category);
    assert.deepEqual(Object.keys(cause).sort(), ['code', 'reverseOwnerClass']);
    const trace = await rejectedTrace(route, scoped, cause.code, cause);
    const snapshot = trace.snapshot();
    assert.equal(snapshot.reason, 'decoder-peer-not-original');
    assert.equal(snapshot.refused, 1); assert.equal(snapshot.admitted, 0);
    assert.equal(snapshot.reverseOwnerClass, category);
    assert.equal(snapshot.httpStatus, null); assert.equal(snapshot.requests, 0);
    assert.equal(snapshot.sent, 0); assert.equal(snapshot.responses, 0);
    assert.deepEqual(route, { admitted: 0, refused: 1, lastRefusal: cause.code });
    assert.ok(!JSON.stringify(snapshot).includes(secret));
  });
}

test('the original owner retains the original successful decision and no category', async () => {
  assertOriginalWindowsPeer(original, original, hostPid);
  assertOriginalWindowsPeer(original, original, undefined);
  const scoped = fresh(), trace = new ModelDiscoveryTrace(() => false);
  await trace.run(host(async () => { scoped.admitted++; return [{ id: model }]; }), origin, model, scoped);
  assert.equal(trace.snapshot().expectedModelMatched, true);
  absent(trace.snapshot());
});

test('unreliable owner or Host values are rejected without coercing unknown to zero', async () => {
  for (const value of [undefined, null, NaN, Infinity, -1, 0x100000000, false, '0', {}, new Number(0)]) {
    const cause = mismatch(value);
    absent(cause);
    absent((await rejectedTrace(fresh(), fresh(), cause.code, cause)).snapshot());
  }
  for (const value of [undefined, null, 0, -1, NaN, '79', 0x100000000]) {
    const cause = mismatch(other, value);
    absent(cause);
    absent((await rejectedTrace(fresh(), fresh(), cause.code, cause)).snapshot());
  }
});

test('only the finite strings from the actual peer refusal are retained', async () => {
  for (const value of [secret, 'ZERO', 'zero:' + secret, null, 0, false, {}, new String('zero')]) {
    assert.equal(isReverseOwnerClass(value), false);
    const cause = mismatch(other); cause.reverseOwnerClass = value;
    const scoped = fresh();
    const snapshot = (await rejectedTrace(fresh(), scoped, cause.code, cause)).snapshot();
    absent(scoped); absent(snapshot);
    assert.ok(!JSON.stringify(snapshot).includes(secret));
  }
  const ordinary = Object.assign(new Error(secret), { code: 'decoder-peer-not-original', reverseOwnerClass: 'zero' });
  absent((await rejectedTrace(fresh(), fresh(), ordinary.code, ordinary)).snapshot());
});

test('other failures and later refusals cannot carry a prior category', async () => {
  const route = fresh(), scoped = fresh(), cause = mismatch(0);
  recordDecoderRefusal(route, scoped, cause.code, cause);
  assert.equal(scoped.reverseOwnerClass, 'zero');
  const otherFailure = Object.assign(new ProbeFailure('decoder-connect-failed'), { reverseOwnerClass: 'current-host' });
  const snapshot = (await rejectedTrace(route, scoped, otherFailure.code, otherFailure)).snapshot();
  assert.equal(snapshot.reason, 'decoder-connect-failed');
  assert.equal(snapshot.refused, 2); absent(scoped); absent(snapshot); absent(route);
});

test('an unassociated exception or a completed successful call never exposes a category', async () => {
  const route = fresh(), scoped = fresh(), cause = mismatch(other);
  recordDecoderRefusal(route, undefined, cause.code, cause);
  const trace = new ModelDiscoveryTrace(() => false);
  await assert.rejects(trace.run(host(async () => { throw wrapped(cause); }), origin, model, scoped));
  assert.equal(trace.snapshot().refused, 0); absent(trace.snapshot()); absent(route);

  const successCounters = fresh(), success = new ModelDiscoveryTrace(() => false);
  await success.run(host(async () => {
    recordDecoderRefusal(route, successCounters, cause.code, cause);
    successCounters.admitted++;
    return [{ id: model }];
  }), origin, model, successCounters);
  assert.equal(success.snapshot().expectedModelMatched, true);
  absent(success.snapshot());
});

test('overlapping failure observations stay with their own invocation, not aggregate late refusals', async () => {
  const route = fresh(), first = fresh(), second = fresh(), third = fresh();
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  const firstTrace = new ModelDiscoveryTrace(() => false);
  const firstOutcome = firstTrace.run(host(async () => {
    const cause = mismatch(0);
    const delivered = recordDecoderRefusal(route, first, cause.code, cause);
    entered.resolve();
    await release.promise;
    throw wrapped(delivered);
  }), origin, model, first);
  const firstRejected = assert.rejects(firstOutcome);
  await entered.promise;
  const secondCause = mismatch(hostPid);
  const secondTrace = await rejectedTrace(route, second, secondCause.code, secondCause);
  const secondSnapshot = secondTrace.snapshot();
  const thirdCause = mismatch(other);
  const thirdTrace = await rejectedTrace(route, third, thirdCause.code, thirdCause);
  const thirdSnapshot = thirdTrace.snapshot();
  recordDecoderRefusal(route, undefined, thirdCause.code, thirdCause);
  release.resolve(); await firstRejected;
  assert.equal(firstTrace.snapshot().reverseOwnerClass, 'zero');
  assert.equal(secondSnapshot.reverseOwnerClass, 'current-host');
  assert.equal(thirdSnapshot.reverseOwnerClass, 'other-nonzero');
  for (const snapshot of [firstTrace.snapshot(), secondSnapshot, thirdSnapshot]) {
    assert.equal(snapshot.refused, 1); assert.equal(snapshot.admitted, 0);
    assert.equal(snapshot.reason, 'decoder-peer-not-original');
    assert.equal(snapshot.httpStatus, null);
    assert.ok(!JSON.stringify(snapshot).includes(secret));
  }
  assert.deepEqual(secondTrace.snapshot(), secondSnapshot);
  assert.deepEqual(thirdTrace.snapshot(), thirdSnapshot);
  assert.equal(route.refused, 4); absent(route);
  const next = new ModelDiscoveryTrace(() => false), nextCounters = fresh();
  await next.run(host(async () => { nextCounters.admitted++; return [{ id: model }]; }), origin, model, nextCounters);
  absent(next.snapshot());
  assert.equal(firstTrace.snapshot().reverseOwnerClass, 'zero');
});
