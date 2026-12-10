// Requires the frozen installation and built workspace plugin; no provider account or client.
// Installed package: GXDE_NATIVE_USAGE_NODE_MODULES=/path/to/host/node_modules bun test test/native-usage/reported-cost.test.mjs
import {test, expect} from 'bun:test';
import {runNativeUsage} from './run.mjs';

test.skipIf(process.platform !== 'linux')('F082 preserves native reported zero, absence and positive cost through events, projections and cold reopen', async () => {
  const {live, cold} = await runNativeUsage();
  const cases = [
    {id:'explicit-zero', usage:{inputTokens:8, outputTokens:2, totalTokens:10,
      reportedCost:{amount:0, currency:'USD', source:'upstream'}}},
    {id:'missing', usage:{inputTokens:8, outputTokens:2, totalTokens:10}},
    {id:'positive', usage:{inputTokens:8, outputTokens:2, totalTokens:10,
      reportedCost:{amount:0.125, currency:'USD', source:'upstream'}}},
  ];
  expect(live).toEqual({phase:'write', cases, modelRequests:3, nativeStreams:3, sameSession:true,
    authoritativeEvents:true, publicEvents:true, durableEvents:true, projections:true, blockedNetwork:0});
  expect(cold).toEqual({phase:'reopen', cases, modelRequests:0, nativeStreams:0,
    freshHost:true, durableEvents:true, publicEvents:true, projections:true, blockedNetwork:0});
}, 70000);
