// Copyright 2025 Google LLC
// Copyright 2025 Qwen
// Copyright 2026 Qwen Team
// Modifications Copyright 2026 CharOfString <root@charofstring.cc>
// SPDX-License-Identifier: Apache-2.0
// GXDE AIOS local adaptation: extracts Token Plan capacity facts for account saves.
// See ../NOTICE-alibaba-presets.txt, ../NOTICE-alibaba-presets-upstream.txt,
// and ../LICENSE-alibaba-presets.txt.
// Only the two Alibaba ModelStudio Token Plan endpoints in the pinned provider preset.
// Source: GXDE-OS/gxde-ai-core 13ed7b77a4e2004c4f246f971c6714e30cc454f0,
// packages/core/src/providers/presets.ts:322–541.
// This is declared model capacity, not an entitlement, price, or measured remaining quota.
const tokenPlanEndpoints = new Set([
  'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1',
  'https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1',
]);
const capacity = new Map<string, number>();
for (const [tokens, ids] of [
  [1_000_000, ['qwen3.7-plus', 'qwen3.6-plus', 'qwen3.7-max', 'qwen3.8-max', 'qwen3.6-flash',
    'deepseek-v4-pro', 'deepseek-v4-flash-0731', 'deepseek-v4.1-flash', 'deepseek-v4.1-flash-1017',
    'glm-5.3', 'glm-5.2', 'qwen3.8-flash', 'deepseek-v4-pro-0813']],
  [262_144, ['kimi-k2.7-code', 'kimi-k2.6', 'kimi-k2.5']],
  [202_752, ['glm-5.1', 'glm-5']],
  [196_608, ['MiniMax-M2.5']],
] as const) for (const id of ids) capacity.set(id, tokens);

export function tokenPlanContextWindow(baseURL: string, model: string): number | undefined {
  return tokenPlanEndpoints.has(baseURL) ? capacity.get(model) : undefined;
}
