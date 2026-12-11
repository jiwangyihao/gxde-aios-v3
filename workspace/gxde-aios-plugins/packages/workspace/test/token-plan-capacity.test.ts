import {expect, test} from 'bun:test';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';
import {tokenPlanContextWindow} from '../src/token-plan-capacity.js';

const cn = 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1';
const sg = 'https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1';
test('known Alibaba Token Plan models have distinct native capacities in both regions', () => {
  for (const endpoint of [cn, sg]) {
    expect(tokenPlanContextWindow(endpoint, 'qwen3.6-plus')).toBe(1_000_000);
    expect(tokenPlanContextWindow(endpoint, 'kimi-k2.6')).toBe(262_144);
    expect(tokenPlanContextWindow(endpoint, 'glm-5.1')).toBe(202_752);
    expect(tokenPlanContextWindow(endpoint, 'MiniMax-M2.5')).toBe(196_608);
    expect(tokenPlanContextWindow(endpoint, 'unknown-model')).toBeUndefined();
  }
});
test('Standard, QwenCloud, and unrelated paths never inherit token-plan capacity', () => {
  for (const endpoint of ['https://dashscope.aliyuncs.com/compatible-mode/v1',
    'https://token-plan.maas.qwencloudapi.com/compatible-mode/v1', cn + '/other'])
    expect(tokenPlanContextWindow(endpoint, 'qwen3.6-plus')).toBeUndefined();
});

test('F067: authorized owner saves enrich complete Token Plan catalogs without changing other owners', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-token-plan-catalog-'));
  try {
    const prefix = 'GXDE_TOKEN_PLAN_CATALOG ';
    const line = await contextProofOutput(new URL('./token-plan-catalog-host.mjs', import.meta.url), home, prefix);
    const report = JSON.parse(line.slice(prefix.length));
    const ids = ['MiniMax-M2.5', 'qwen3.6-plus', 'kimi-k2.6', 'glm-5.1', 'qwen3.7-plus', 'unknown-model', 'minimax-m2.5'];
    expect(report.cases).toEqual({
      cn: {models: ids, windows: [196608, 8192, 262144, 202752, 1000000, null, null]},
      sg: {models: ids, windows: [196608, 16384, 262144, 202752, 1000000, null, null]},
      qwencloud: {models: ids, windows: [null, 32768, null, null, null, null, null]},
      'wrong-path': {models: ids, windows: [null, 65536, null, null, null, null, null]},
    });
    expect(report.blockedNetworkOperations).toBe(0);
  } finally { await rm(home, {recursive: true, force: true}); }
}, 30_000);
