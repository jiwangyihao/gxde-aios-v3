// Source: node test/native-usage/historical.mjs mistral|deepseek|both [INSTALLED_NODE_MODULES]
// With no path, run.mjs selects GXDE_NATIVE_USAGE_NODE_MODULES or this checkout's node_modules.
// Only sibling fixtures/context-host are staged; the selected installed payload is never patched.
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {runNativeFixture} from './run.mjs';
import {historicalProofPrefix} from './historical-cases.mjs';

export async function runHistoricalUsage(mode = 'both', nodeModules) {
  assert.ok(['mistral', 'deepseek', 'both'].includes(mode), 'Choose mistral, deepseek, or both');
  const [live, cold] = await runNativeFixture({
    script:new URL('./historical-host.mjs', import.meta.url), prefix:historicalProofPrefix,
    phases:['write-' + mode, 'reopen-' + mode], files:[new URL('./historical-cases.mjs', import.meta.url)],
    ...(nodeModules === undefined ? {} : {nodeModules}),
  });
  assert.equal(live.phase, 'write'); assert.equal(cold.phase, 'reopen');
  assert.equal(live.mode, mode); assert.equal(cold.mode, mode);
  assert.equal(live.modelRequests, 1); assert.equal(live.nativeStreams, 1);
  assert.equal(cold.modelRequests, 0); assert.equal(cold.nativeStreams, 0); assert.equal(cold.freshHost, true);
  assert.deepEqual(cold.measured, live.measured);
  assert.deepEqual(cold.comparisons, live.comparisons);
  assert.deepEqual(live.comparisons.map(row => row.scenario), mode === 'both' ? ['mistral', 'deepseek'] : [mode]);
  for (const proof of [live, cold]) {
    for (const key of ['nonActivating', 'historyUnchanged', 'projectionUnchanged', 'actualRouteUnchanged']) assert.equal(proof[key], true);
    assert.equal(proof.blockedNetwork, 0);
  }
  return {live, cold};
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    assert.ok(process.argv.length <= 4, 'Pass a mode and optional installed node_modules directory');
    console.log(historicalProofPrefix + JSON.stringify(await runHistoricalUsage(process.argv[2] ?? 'both', process.argv[3])));
  } catch (error) {
    const child = /^Isolated native fixture failed: ([a-z0-9-]{1,64}); child diagnostics withheld$/.exec(error?.message ?? '');
    console.error('GXDE_NATIVE_USAGE_FAILED ' + (child?.[1] ?? 'historical-runner'));
    process.exitCode = 1;
  }
}
