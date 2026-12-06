import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ProbeFailure } from './managed-host-lifecycle.mjs';
import { ModelDiscoveryTrace } from './local-model-discovery-trace.mjs';

// Isolate only the exception/counter boundary here. Native discovery is exercised by managed-model-readiness-checks.mjs.
const origin = 'http://127.0.0.1:12345', model = 'qa-model', secret = 'private-error-sentinel';
const empty = { stage: 'no-admission-observed', admitted: 0, refused: 0, reason: null,
  requests: 0, sent: 0, httpStatus: null, responses: 0, completed: 0, transportErrors: 0,
  deadlineReached: false, modelCount: null, expectedModelMatched: null };
const host = discoverModels => ({ ctx: { get: () => ({ discoverModels }) } });
const nativeError = (code, cause) => Object.assign(new Error(secret, { cause }), { code });

async function rejected(error, metadata = { admitted: 0, refused: 0 }, observe = () => {}) {
  const trace = new ModelDiscoveryTrace(() => false);
  await assert.rejects(trace.run(host(async () => { observe(); throw error; }), origin, model, metadata),
    caught => caught === error);
  return trace.snapshot();
}

test('unknown and private exception fields never become discovery output or an HTTP status', async () => {
  const errors = [
    Object.assign(new Error(secret), { code: secret, name: secret, path: secret, body: secret,
      headers: { authorization: secret }, status: 401, statusCode: 401, response: { status: 401 } }),
    new ProbeFailure(secret),
    new ProbeFailure('decoder-connect-failed:' + secret),
    nativeError(new String('DISCOVERY_FAILED')),
  ];
  for (const error of errors) assert.deepEqual(await rejected(error), empty);
});

test('native discovery reasons survive private ProbeFailure causes without exposing them', async () => {
  for (const code of ['NO_DISCOVERY', 'INVALID_DISCOVERY', 'DISCOVERY_UNSUPPORTED', 'DISCOVERY_FAILED', 'ABORTED', 'INVALID_CREDENTIAL']) {
    assert.deepEqual(await rejected(nativeError(code, new ProbeFailure(secret))), { ...empty, reason: code });
  }
  const cyclic = nativeError('DISCOVERY_FAILED'); cyclic.cause = cyclic;
  assert.deepEqual(await rejected(cyclic), { ...empty, reason: 'DISCOVERY_FAILED' });
});

test('a guard refusal inside the native fetch wrappers takes precedence without inventing headers', async () => {
  const error = nativeError('DISCOVERY_FAILED', new TypeError(secret, { cause: new ProbeFailure('decoder-route-refused') }));
  assert.deepEqual(await rejected(error), { ...empty, reason: 'decoder-route-refused' });
});

test('an unrecognized counter reason cannot escape even when the current call was refused', async () => {
  const metadata = { admitted: 0, refused: 0 };
  const snapshot = await rejected(nativeError('DISCOVERY_FAILED', new ProbeFailure(secret)), metadata, () => {
    metadata.refused++; metadata.lastRefusal = secret;
  });
  assert.deepEqual(snapshot, { ...empty, refused: 1, reason: 'DISCOVERY_FAILED' });
});

test('invocation-owned counters retain each failure and a later successful result', async () => {
  for (let attempt = 0; attempt < 2; attempt++) {
    const metadata = { admitted: 0, refused: 0 };
    const snapshot = await rejected(nativeError('DISCOVERY_FAILED'), metadata, () => {
      metadata.refused++; metadata.lastRefusal = 'decoder-connect-failed';
    });
    assert.deepEqual(snapshot, { ...empty, refused: 1, reason: 'decoder-connect-failed' });
  }
  assert.deepEqual(await rejected(nativeError('NO_DISCOVERY')), { ...empty, reason: 'NO_DISCOVERY' });
  assert.deepEqual(await rejected(new ProbeFailure(secret)), empty);
  const success = new ModelDiscoveryTrace(() => false);
  const metadata = { admitted: 0, refused: 0 };
  await success.run(host(async () => { metadata.admitted++; return [{ id: model }]; }), origin, model, metadata);
  const snapshot = success.snapshot();
  assert.equal(snapshot.admitted, 1); assert.equal(snapshot.refused, 0); assert.equal(snapshot.reason, null);
  assert.equal(snapshot.expectedModelMatched, true);
});
