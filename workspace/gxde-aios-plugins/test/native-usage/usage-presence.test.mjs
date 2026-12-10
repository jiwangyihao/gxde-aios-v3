// Use the newly built installation unchanged; no provider account, browser, or existing profile.
// GXDE_NATIVE_USAGE_NODE_MODULES=/path/to/host/node_modules bun test test/native-usage/usage-presence.test.mjs
import {test, expect} from 'bun:test';
import {runNativeFixture, usageProofPrefix} from './run.mjs';

test.skipIf(process.platform !== 'linux')('native OpenAI billing preserves unknown tokens, measured zeros and independent charges through cold reopen', async () => {
  const [live, cold] = await runNativeFixture({script:new URL('./host.mjs', import.meta.url),
    prefix:usageProofPrefix, phases:['presence-write', 'presence-reopen']});
  const inputOnly = {inputTokens:8, outputTokens:0, missingTokens:{output:true}};
  const outputOnly = {inputTokens:0, outputTokens:2, missingTokens:{input:true}};
  const billOnly = {inputTokens:0, outputTokens:0, missingTokens:{input:true, output:true}};
  const reported = amount => ({amount, currency:'CAD', source:'upstream'});
  const estimated = amount => ({amount, currency:'CAD', perTokens:1000, source:'custom'});
  // Every row is read from the real settled assistant/message, not synthesized from the wire plan.
  // Distinct sessions let the fresh Host check each lastUsage and billed total, including absent vs zero.
  const cases = [
    {id:'input-only', usage:inputOnly, reportedTotals:{}},
    {id:'output-only', usage:outputOnly, reportedTotals:{}},
    {id:'zero-input', usage:{inputTokens:0, outputTokens:2, totalTokens:2, estimatedCost:estimated(0.014)}, reportedTotals:{}},
    {id:'zero-output', usage:{inputTokens:8, outputTokens:0, totalTokens:8, estimatedCost:estimated(0.024)}, reportedTotals:{}},
    {id:'complete', usage:{inputTokens:8, outputTokens:2, totalTokens:10, estimatedCost:estimated(0.038)}, reportedTotals:{}},
    {id:'zero-tokens', usage:{inputTokens:0, outputTokens:0, totalTokens:0, zeroTokensReported:true,
      estimatedCost:estimated(0)}, reportedTotals:{}},
    {id:'input-only-reported-zero', usage:{...inputOnly, reportedCost:reported(0)}, reportedTotals:{CAD:0}},
    {id:'input-only-reported-positive', usage:{...inputOnly, reportedCost:reported(0.125)}, reportedTotals:{CAD:0.125}},
    {id:'output-only-reported-zero', usage:{...outputOnly, reportedCost:reported(0)}, reportedTotals:{CAD:0}},
    {id:'output-only-reported-positive', usage:{...outputOnly, reportedCost:reported(0.125)}, reportedTotals:{CAD:0.125}},
    {id:'bill-only-zero', usage:{...billOnly, reportedCost:reported(0)}, reportedTotals:{CAD:0}},
    {id:'bill-only-positive', usage:{...billOnly, reportedCost:reported(0.125)}, reportedTotals:{CAD:0.125}},
    {id:'bill-before-tokens', usage:{inputTokens:8, outputTokens:2, totalTokens:10,
      reportedCost:reported(0.125), estimatedCost:estimated(0.038)}, reportedTotals:{CAD:0.125}},
    {id:'bill-after-tokens-zero', usage:{inputTokens:8, outputTokens:2, totalTokens:10,
      reportedCost:reported(0), estimatedCost:estimated(0.038)}, reportedTotals:{CAD:0}},
    {id:'input-before-bill', usage:{...inputOnly, reportedCost:reported(0.125)}, reportedTotals:{CAD:0.125}},
    {id:'bill-before-input', usage:{...inputOnly, reportedCost:reported(0.125)}, reportedTotals:{CAD:0.125}},
    {id:'output-before-zero-bill', usage:{...outputOnly, reportedCost:reported(0)}, reportedTotals:{CAD:0}},
    {id:'zero-bill-before-output', usage:{...outputOnly, reportedCost:reported(0)}, reportedTotals:{CAD:0}},
    {id:'no-usage', usage:null, reportedTotals:{}},
  ];
  expect(live).toEqual({phase:'write', cases, modelRequests:cases.length, nativeStreams:cases.length, sameSession:false,
    authoritativeEvents:true, publicEvents:true, durableEvents:true, projections:true, blockedNetwork:0});
  expect(cold).toEqual({phase:'reopen', cases, modelRequests:0, nativeStreams:0,
    freshHost:true, durableEvents:true, publicEvents:true, projections:true, blockedNetwork:0});
}, 70000);
