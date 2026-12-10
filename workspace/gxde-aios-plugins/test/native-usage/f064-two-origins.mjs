// Product: node test/native-usage/f064-two-origins.mjs [--denominators]
// Installed: GXDE_NATIVE_USAGE_NODE_MODULES=/installed/node_modules node test/native-usage/f064-two-origins.mjs [--denominators]
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {runNativeFixture} from './run.mjs';

export async function runF064({denominators = false, nodeModules} = {}) {
  const phases = denominators ? ['denominators-write', 'denominators-reopen'] : ['write', 'reopen'];
  const [live, cold] = await runNativeFixture({
    script: new URL('./f064-host.mjs', import.meta.url), prefix: 'GXDE_F064 ', phases, nodeModules,
  });
  const scenario = denominators ? 'denominators' : 'complementary';
  assert.equal(live.fixture, 'F064');
  assert.equal(cold.fixture, 'F064');
  assert.equal(live.scenario, scenario);
  assert.equal(cold.scenario, scenario);
  assert.equal(live.phase, phases[0]);
  assert.equal(cold.phase, phases[1]);
  assert.equal(live.inferenceRequests, 2);
  assert.equal(live.discoveryRequests, 2);
  assert.equal(cold.inferenceRequests, 0);
  assert.equal(cold.cold, true);
  assert.equal(new Set(live.rows.map(row => row.origin)).size, 2);
  assert.deepEqual(cold.rows, live.rows, 'Cold native projections retain the original routes and rates');
  assert.equal(live.unchangedHistoryAfterRateEdit, true);
  assert.equal(cold.unchangedHistoryAfterRateEdit, true);
  assert.equal(cold.explicitZeroAndUnsetCachePreserved, true);
  return {live, cold};
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    const args = process.argv.slice(2);
    assert.ok(args.length === 0 || (args.length === 1 && args[0] === '--denominators'), 'Pass only --denominators, if needed');
    const result = await runF064({denominators: args[0] === '--denominators'});
    console.log('GXDE_F064_PROOF ' + JSON.stringify(result));
  } catch (error) {
    const stage = /^Isolated native fixture failed: ([a-z0-9-]{1,64});/.exec(error?.message ?? '')?.[1] ?? 'runner';
    console.error('GXDE_NATIVE_USAGE_FAILED ' + stage);
    process.exitCode = 1;
  }
}
