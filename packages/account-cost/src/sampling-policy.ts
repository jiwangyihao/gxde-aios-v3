import type { Context } from '@deepseek-ai/cordis';
import { apply as applyPiAi, type Config as PiAiConfig } from '@deepseek-ai/dsh-llm-pi-ai';

// In 0.2.2-rc.1 the adapter reads a model's maxTokens, but reads temperature only from
// GenerateOptions. There is no topP call control. Arbitrary metadata is not a sampling setting.
const unsupported = ['temperature', 'topP', 'top_p'] as const;
function checkRow(row: object, location: string): void {
  for (const field of unsupported) if (Object.hasOwn(row, field)) {
    throw new Error('llm-pi-ai: ' + field + ' is not supported as a saved sampling setting at ' + location + '. Remove this field; maxTokens is supported on a model.');
  }
}
function checkProfile(config: PiAiConfig): void {
  for (const [id, profile] of Object.entries(config.providers.get())) {
    const path = 'providers.' + id;
    checkRow(profile, path);
    profile.models?.forEach((model, index) => checkRow(model, path + '.models[' + index + ']'));
    for (const [model, override] of Object.entries(profile.modelOverrides ?? {})) checkRow(override, path + '.modelOverrides.' + model);
  }
}

/** Validate exactly the installed pi-ai plugin's native candidate; do not intercept RPC or rewrite requests. */
export function mountSamplingPolicy(ctx: Context): void {
  ctx.on('internal/config', (fiber, next) => {
    const result = next();
    // Activation of a historical profile must remain possible so its owner can inspect and repair it.
    // ConfigEditor calls resolveConfig on an ACTIVE fiber before any write; prepend sees the parsed candidate.
    if (fiber.runtime?.callback === applyPiAi && fiber.state === 2) checkProfile(result);
    return result;
  }, {prepend: true});
}
