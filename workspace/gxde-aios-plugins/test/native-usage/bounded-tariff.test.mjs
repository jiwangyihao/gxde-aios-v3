import {expect, test} from 'bun:test';
import {runNativeFixture} from './run.mjs';

test.skipIf(process.platform !== 'linux')('F085 keeps DeepSeek projections out of native history but available to explicit comparison', async () => {
  const [live, cold] = await runNativeFixture({
    script:new URL('./bounded-tariff-host.mjs', import.meta.url), prefix:'GXDE_BOUNDED_TARIFF_PROOF ',
  });
  expect(live).toMatchObject({cold:false, requests:5, streams:5, historyUnchanged:true, blockedNetwork:0});
  expect(cold).toEqual({...live, cold:true, requests:0, streams:0});
}, 65000);
