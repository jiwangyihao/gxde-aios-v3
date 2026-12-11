import {expect, test} from 'bun:test';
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
