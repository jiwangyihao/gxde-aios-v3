import {test, expect} from 'bun:test';
import {runNativeFixture} from './run.mjs';

test('F060 distinguishes Gemini token absence from zero through the native session and cold reopen', async () => {
  const [live, cold] = await runNativeFixture({script:new URL('./gemini-host.mjs', import.meta.url), prefix:'GXDE_GEMINI_USAGE '});
  const usage = (inputTokens, outputTokens, totalTokens) => ({inputTokens, outputTokens, totalTokens});
  const cases = {
    initial:[['missing', null]],
    alpha:[['cumulative', usage(40, 4, 44)], ['continuation', null]],
    other:[['zero', usage(0, 0, 0)]],
    tenant:[['trailing-missing', usage(47, 5, 60)]],
  };
  cases.tenant[0][1].cacheReadTokens = 8;
  expect(live).toEqual({phase:'write', cases, requests:5, streams:5, toolRuns:1});
  expect(cold).toEqual({phase:'reopen', cases, requests:0, streams:0, toolRuns:0});
}, 70000);
