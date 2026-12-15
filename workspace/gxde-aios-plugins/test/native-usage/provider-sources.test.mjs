// Linux: GXDE_NATIVE_USAGE_NODE_MODULES=/path/to/host/node_modules bun test ./test/native-usage/provider-sources.test.mjs
// The shared runner stages the fixture and removes its private HOME after both processes exit.
import {test, expect} from 'bun:test';
import {runNativeFixture} from './run.mjs';

test.skipIf(process.platform !== 'linux')('F061/F069 native credential sources, unavailable selection and explicit account removal preserve the ordinary route', async () => {
  const [live, cold] = await runNativeFixture({script:new URL('./provider-sources-host.mjs', import.meta.url), prefix:'GXDE_PROVIDER_SOURCES '});
  expect(live.phase).toBe('write'); expect(cold.phase).toBe('reopen');
  expect(live.calls.map(({receiver, method, source}) => [receiver, method, source])).toEqual([
    ['google','POST','provider'], ['google','POST','ambientGemini'], ['google','POST','gateway'],
    ['vertex','POST','cloud'], ['vertex','POST','cloudRecord'], ['ordinary-local-account','POST','ordinary'],
    ['idealab','GET','idealab'], ['idealab','GET','idealab'], ['idealab','POST','idealab'],
    ['idealab','GET','idealab'], ['ordinary-local-account','POST','ordinary'],
  ]);
  expect(live.calls.filter(row => row.method === 'GET').map(row => row.listing)).toEqual(['nonempty','empty','unavailable']);
  expect(cold.calls.map(({receiver, method, source}) => [receiver, method, source])).toEqual([
    ['ordinary-local-account','POST','ordinary'], ['google','POST','provider'],
  ]);
  expect(live.refusals).toEqual({googleOAuth:'UNKNOWN_METHOD', gatewayKey:'MISSING_CREDENTIAL',
    gemmaRouter:'session/model-unavailable',
    gatewaySelection:'session/model-unavailable', vertexSelection:'session/model-unavailable',
    vertexWithoutReference:'session/model-unavailable',
    vertexKey:'MISSING_CREDENTIAL', idealabSelection:'session/model-unavailable', idealabStream:'NO_ADAPTER'});
  expect(cold.refusals).toEqual({idealabSelection:'session/model-unavailable', vertexSelection:'session/model-unavailable',
    idealabStream:'NO_ADAPTER', vertexKey:'MISSING_CREDENTIAL'});
  expect(live.catalog).toEqual({builtin:'absent', configured:['synthetic-configured-idealab'],
    listed:['synthetic-listed-idealab'], empty:[], unavailable:'llm/model-discovery-rejected',
    retainedAfterFailedDiscovery:true, operatorRemoved:true});
  expect(cold.idealabHistory.slice(0,live.idealabHistory.length)).toEqual(live.idealabHistory);
  expect(cold.ordinaryHistory.slice(0,live.ordinaryHistory.length)).toEqual(live.ordinaryHistory);
  expect(live.blocked).toBe(0); expect(cold.blocked).toBe(0);
  console.log('GXDE_PROVIDER_SOURCES_PROOF '+JSON.stringify({live,cold}));
}, 70000);
