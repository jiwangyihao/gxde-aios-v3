.pragma library

// Copyright 2025 Google LLC
// Copyright 2025 Qwen
// Copyright 2026 Qwen Team
// Modifications Copyright 2026 CharOfString <root@charofstring.cc>
// SPDX-License-Identifier: Apache-2.0
// GXDE AIOS local adaptation: reshapes Alibaba presets for the QML account
// editor, with localized region choices and endpoint matching, not provider routes.
// Source: GXDE-OS/gxde-ai-core 13ed7b77a4e2004c4f246f971c6714e30cc454f0,
// packages/core/src/providers/presets.ts (Qwen Code reference: 64b2554801e45bef1d1482325cdf35d80a0ba79e).
// License and notices: ../../gxde-aios-plugins/packages/workspace/
// LICENSE-alibaba-presets.txt, NOTICE-alibaba-presets-upstream.txt,
// NOTICE-alibaba-presets.txt.
var plans = [
    {
        id: "coding-plan",
        label: "Alibaba ModelStudio · Coding Plan",
        regions: [
            { id: "aliyun", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "China (Beijing)"),
              url: "https://coding.dashscope.aliyuncs.com/v1" },
            { id: "alibabacloud", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "Singapore (International)"),
              url: "https://coding-intl.dashscope.aliyuncs.com/v1" }
        ],
        models: ["qwen3.5-plus", "qwen3.6-plus", "qwen3.7-plus", "glm-5", "kimi-k2.5",
                 "MiniMax-M2.5", "qwen3-coder-plus", "qwen3-coder-next", "qwen3-max-2026-01-23", "glm-4.7"]
    },
    {
        id: "alibabaStandard",
        label: "Alibaba ModelStudio · Standard API Key",
        regions: [
            { id: "cn-beijing", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "China (Beijing)"),
              url: "https://dashscope.aliyuncs.com/compatible-mode/v1" },
            { id: "sg-singapore", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "Singapore"),
              url: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1" },
            { id: "us-virginia", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "US (Virginia)"),
              url: "https://dashscope-us.aliyuncs.com/compatible-mode/v1" },
            { id: "cn-hongkong", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "China (Hong Kong)"),
              url: "https://cn-hongkong.dashscope.aliyuncs.com/compatible-mode/v1" }
        ],
        models: ["qwen3.6-plus", "qwen3.7-plus", "qwen3.7-max", "glm-5.3", "glm-5.2", "glm-5.1",
                 "deepseek-v4-pro", "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017", "qwen3.8-max",
                 "qwen3.8-max-0902", "qwen3.8-flash", "deepseek-v4-pro-0813", "deepseek-v4-flash-0731",
                 "kimi-k3", "kimi-k2.7-code", "kimi-k2.6"]
    },
    {
        id: "token-plan",
        label: "Alibaba ModelStudio · Token Plan",
        regions: [
            { id: "cn-beijing", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "China (Beijing)"),
              url: "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1" },
            { id: "ap-southeast-1", label: QT_TRANSLATE_NOOP("ModelAccountSettingsPage", "Singapore (International)"),
              url: "https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1" }
        ],
        models: ["qwen3.7-plus", "qwen3.6-plus", "qwen3.7-max", "qwen3.8-max", "qwen3.6-flash",
                 "deepseek-v4-pro", "deepseek-v4-flash-0731", "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017",
                 "kimi-k2.7-code", "kimi-k2.6", "kimi-k2.5", "glm-5.3", "glm-5.2", "glm-5.1", "glm-5",
                 "MiniMax-M2.5", "qwen3.8-flash", "deepseek-v4-pro-0813"]
    }
]

function matchEndpoint(endpoint) {
    for (var type = 0; type < plans.length; ++type) {
        var regions = plans[type].regions
        for (var region = 0; region < regions.length; ++region) {
            if (regions[region].url === endpoint)
                return { typeIndex: type + 1, regionIndex: region }
        }
    }
    return { typeIndex: 0, regionIndex: 0 }
}
