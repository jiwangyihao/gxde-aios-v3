// Generate native DSH configuration, not a provider implementation. No keys are read or written.
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';

const endpoints = Object.freeze({
  'cn-qianwenai': 'https://maas.qianwenaiapi.com/compatible-mode/v1',
  'intl-qwencloud': 'https://maas.qwencloudapi.com/compatible-mode/v1',
});

// IDs from QwenCloud Standard in GXDE-OS/gxde-ai-core, 13ed7b77, presets.ts:733–825.
// These are configured model IDs, not this installed Host's built-in catalog or a live entitlement list.
const modelIds = Object.freeze(['qwen3.8-max', 'qwen3.7-plus', 'qwen3.8-flash', 'deepseek-v4-pro-0813',
  'deepseek-v4.1-flash', 'kimi-k3', 'glm-5.3']);

export const standardId = 'qwencloud-standard';
export function standardPatch(region) {
  if (!Object.hasOwn(endpoints, region)) throw new TypeError('Choose cn-qianwenai or intl-qwencloud');
  return [{id:'llm-pi-ai', config:{providers:{[standardId]:{
    displayName: 'QwenCloud · Standard API Key',
    baseURL: endpoints[region], api: 'openai-completions', apiKeyEnv: 'QWENCLOUD_API_KEY',
    models: modelIds.map(id => ({id})),
  }}}}];
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const args=process.argv.slice(2);
  if (args.length===1 && args[0]==='--help') {
    console.log('Usage: node configure.mjs cn-qianwenai|intl-qwencloud > standard.patch.json');
  } else if (args.length!==1 || !Object.hasOwn(endpoints,args[0])) {
    console.error('Usage: node configure.mjs cn-qianwenai|intl-qwencloud'); process.exitCode=2;
  } else {
    console.log(JSON.stringify(standardPatch(args[0]),null,2));
  }
}
