import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import test from 'node:test';
import {fileURLToPath} from 'node:url';

const entry = fileURLToPath(new URL('./configure.mjs', import.meta.url));
const generate = (...args) => spawnSync(process.execPath, [entry, ...args], {encoding: 'utf8', env: {}});
const models = ['qwen3.8-max', 'qwen3.7-plus', 'qwen3.8-flash', 'deepseek-v4-pro-0813',
  'deepseek-v4.1-flash', 'kimi-k3', 'glm-5.3'].map(id => ({id}));

for (const [region, host] of [['cn-qianwenai', 'maas.qianwenaiapi.com'], ['intl-qwencloud', 'maas.qwencloudapi.com']]) {
  test(`${region}: declares Standard with its own endpoint and credential reference`, () => {
    const {status, stdout, stderr} = generate(region);
    assert.equal(status, 0, stderr);
    assert.deepEqual(JSON.parse(stdout), [{id: 'llm-pi-ai', config: {providers: {'qwencloud-standard': {
      displayName: 'QwenCloud · Standard API Key', baseURL: `https://${host}/compatible-mode/v1`,
      api: 'openai-completions', apiKeyEnv: 'QWENCLOUD_API_KEY', models,
    }}}}]);
  });
}

test('missing region and Token Plan ID do not produce a Standard patch', () => {
  for (const args of [[], ['qwen-token-plan']]) {
    const {status, stdout} = generate(...args);
    assert.equal(status, 2);
    assert.equal(stdout, '');
  }
});
