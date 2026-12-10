import type { Context, Volatile } from '@deepseek-ai/cordis';
import type {} from '@deepseek-ai/cordis-plugin-loader';
import type {} from '@deepseek-ai/dsh-settings';
import z from '@deepseek-ai/schemastery';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { launchEnvironmentOf } from '@deepseek-ai/dsh-launch-environment';
import { LlmError, assertUsableApiKey, attributionHeaders, resolveImageAttachmentAccess, resolveRetryPolicy } from '@deepseek-ai/dsh-llm';
import type { LlmModelDiscoveryRequest, LlmDiscoveredModel } from '@deepseek-ai/dsh-llm';
import { PiAiAdapter } from '@deepseek-ai/dsh-llm-pi-ai';
import type { ResolvedPiAiProviderProfile } from '@deepseek-ai/dsh-llm-pi-ai';
import { InMemoryCredentialStore, defaultProviderAuthContext } from '@earendil-works/pi-ai';
import type { Model, Provider } from '@earendil-works/pi-ai';
import { openAICompletionsApi } from '@earendil-works/pi-ai/api/openai-completions.lazy';

// Vendor protocol: https://modelscope.cn/docs/model-service/API-Inference/intro
// Catalog: https://api-inference.modelscope.cn/v1/models (public, ids only).
// This is a GXDE DSH extension, not an upstream ModelScope/DeepSeek-authored package.
export const name = 'gxde-modelscope';
export const inject = ['llm'];
export const providerId = 'modelscope';
export const baseURL = 'https://api-inference.modelscope.cn/v1';
const origin = new URL(baseURL).origin;
const api = 'openai-completions';
const tokenRef = 'MODELSCOPE_ACCESS_TOKEN';
const displayName = 'ModelScope';
const modelId = /^[^/\s]+\/[^/\s]+$/;

const modelSchema = z.object({
  id: z.string().required(),
  name: z.string(),
  // The public listing does not disclose capacities. Never copy another vendor's
  // metadata for a matching model id or silently invent a million-token context.
  contextWindow: z.number().step(1).min(1).required(),
  maxTokens: z.number().step(1).min(1).required(),
  input: z.union([z.array(z.union(['text', 'image'])), z.const(undefined)]),
});
const profileSchema = z.object({
  apiKeyEnv: z.string().role('credential-ref').default(tokenRef),
  displayName: z.const(displayName).default(displayName),
  api: z.const(api).default(api),
  baseURL: z.string().default(baseURL),
  models: z.array(modelSchema).default([]),
});
export const Config = z.object({
  providers: z.object({ modelscope: profileSchema.default({}) }).default({}).volatile(),
});
interface ModelScopeModel {
  id: string;
  name?: string;
  contextWindow: number;
  maxTokens: number;
  input?: readonly ('text' | 'image')[];
}
interface Profiles {
  modelscope: {
    apiKeyEnv: string;
    displayName: string;
    api: string;
    baseURL: string;
    models: readonly ModelScopeModel[];
  };
}
export interface Config { providers: Volatile<Profiles> }

function validate(providers: Profiles): void {
  if (Object.keys(providers).some(key => key !== providerId)) {
    throw new LlmError('ModelScope owns only the modelscope provider route', 'INVALID_CONFIG');
  }
  const profile = providers.modelscope;
  if (profile.baseURL.replace(/\/$/, '') !== baseURL || profile.api !== api) {
    throw new LlmError('ModelScope requires its official API-Inference endpoint and chat protocol', 'INVALID_CONFIG');
  }
  credentialRef(profile.apiKeyEnv);
  const seen = new Set<string>();
  for (const model of profile.models) {
    if (!modelId.test(model.id) || seen.has(model.id)) {
      throw new LlmError('ModelScope model IDs must be unique namespace/name identifiers', 'INVALID_CONFIG');
    }
    if (model.input?.length === 0 || !Number.isSafeInteger(model.contextWindow) || !Number.isSafeInteger(model.maxTokens)
        || model.maxTokens > model.contextWindow) {
      throw new LlmError('ModelScope models need valid capacities and nonempty input modalities when specified', 'INVALID_CONFIG');
    }
    seen.add(model.id);
  }
}

function resolvedProfile(providers: Profiles): ResolvedPiAiProviderProfile {
  validate(providers);
  const profile = providers.modelscope;
  const models: Model<'openai-completions'>[] = profile.models.map(model => ({
    id: model.id, name: model.name ?? model.id, provider: providerId, api, baseUrl: baseURL,
    input: model.input ? [...model.input] : [], contextWindow: model.contextWindow, maxTokens: model.maxTokens,
    reasoning: false,
    // pi-ai requires these arithmetic slots. They are not vendor prices, do not
    // leave this transport as rates/charges, and are not exposed by discovery.
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    compat: { supportsDeveloperRole: false, maxTokensField: 'max_tokens' },
  }));
  const protocol = openAICompletionsApi();
  const piProvider: Provider = {
    id: providerId, name: displayName, baseUrl: baseURL,
    // A per-request key is resolved by DSH below. No pi-ai login or credential
    // persistence exists here; the official credentials service remains owner.
    auth: { apiKey: { name: 'ModelScope Access Token', resolve: async ({ credential }) => ({
      auth: credential?.key === undefined ? {} : { apiKey: credential.key },
      source: 'ModelScope Access Token',
    }) } },
    getModels: () => models,
    stream: (model, context, options) => protocol.stream(model, context, options),
    streamSimple: (model, context, options) => protocol.streamSimple(model, context, options),
  };
  // Older PiAiAdapter types do not declare routeMetadata. Pass the extra facts
  // structurally so the same provider also compiles against that release.
  const resolved = {
    provider: providerId, displayName, api, baseURL, piProvider,
    apiKeyEnv: credentialRef(profile.apiKeyEnv),
    configuredMaxTokens: new Map(profile.models.map(model => [model.id, model.maxTokens])),
    routeMetadata: new Map(models.map(model => [model.id, Object.freeze({
      // Admission and history projection must see what the transport accepts.
      // No declaration means no image support for calls, not catalog evidence.
      origin, contextWindow: model.contextWindow, inputModalities: Object.freeze(model.input),
    })])),
    modelErrors: new Map(), retryPolicy: resolveRetryPolicy(undefined, name),
    streamIdleTimeoutMs: 300_000, maxRequestImageBytes: 20 * 1024 * 1024,
    maxRequestImages: 50, imageOffloadCountQuantum: 10,
    requestImagePixelBudget: 2048 * 2048, requestImageMaxBytes: 1024 * 1024,
  };
  return resolved;
}

/** Public catalog interrogation only. No settings write, refresh cache or fallback list. */
async function discover(request: LlmModelDiscoveryRequest, signal?: AbortSignal): Promise<LlmDiscoveredModel[]> {
  if ((request.provider !== undefined && request.provider !== providerId)
      || (request.baseURL !== undefined && request.baseURL.replace(/\/$/, '') !== baseURL)
      || (request.api !== undefined && request.api !== api)) {
    throw new LlmError('ModelScope discovery accepts only its official API-Inference service', 'INVALID_CONFIG');
  }
  const timeout = AbortSignal.timeout(10_000);
  const headers = new Headers({ accept: 'application/json', ...attributionHeaders() });
  // No stored token is needed for the public directory. A one-shot token, if
  // explicitly supplied, is confined to the fixed origin and never persisted.
  if (request.apiKey !== undefined) headers.set('authorization', `Bearer ${assertUsableApiKey(request.apiKey, name, tokenRef)}`);
  let response: Response;
  let body: unknown;
  try {
    response = await fetch(`${baseURL}/models`, {
      headers, redirect: 'error', signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
    if (!response.ok) {
      await response.body?.cancel();
      throw new LlmError(`ModelScope catalog returned HTTP ${response.status}; saved models were not changed`, 'DISCOVERY_FAILED');
    }
    body = await response.json();
  } catch (error) {
    if (error instanceof LlmError) throw error;
    throw new LlmError(signal?.aborted ? 'ModelScope catalog request cancelled' : 'ModelScope catalog unavailable; saved models were not changed',
      signal?.aborted ? 'ABORTED' : 'DISCOVERY_FAILED');
  }
  if (body === null || typeof body !== 'object' || !('data' in body) || !Array.isArray(body.data)) {
    throw new LlmError('ModelScope returned an invalid model list; saved models were not changed', 'DISCOVERY_FAILED');
  }
  const ids = new Set<string>();
  const models: LlmDiscoveredModel[] = [];
  for (const row of body.data) {
    if (row === null || typeof row !== 'object' || typeof row.id !== 'string' || !modelId.test(row.id)) {
      throw new LlmError('ModelScope returned an invalid model ID; saved models were not changed', 'DISCOVERY_FAILED');
    }
    if (!ids.has(row.id)) { ids.add(row.id); models.push({ id: row.id }); }
  }
  return models;
}

export function apply(ctx: Context, config: Config): void {
  ctx.inject(['settings'], child => {
    child.effect(() => child.settings.configure({ auto: false }, ctx.fiber));
  });
  let previous: Profiles | undefined;
  let snapshot: ReadonlyMap<string, ResolvedPiAiProviderProfile>;
  const profiles = () => {
    const raw = config.providers.get();
    if (raw !== previous) {
      snapshot = new Map([[providerId, resolvedProfile(raw)]]);
      previous = raw;
    }
    return snapshot;
  };
  profiles();
  // This hook is run by the native config editor before the profile is written.
  // Empty discovery and failed requests never enter it; forced empty adoption
  // is rejected too, leaving both the active snapshot and durable profile intact.
  ctx.on('internal/config', (fiber, next) => {
    const raw = next();
    if (fiber !== ctx.fiber) return raw;
    const candidate = Config(raw).providers.get();
    validate(candidate);
    if (config.providers.get().modelscope.models.length && !candidate.modelscope.models.length) {
      throw new LlmError('An empty ModelScope catalog cannot replace saved models; disable the provider to stop using it', 'INVALID_CONFIG');
    }
    return raw;
  });
  const adapter = new PiAiAdapter({
    profiles,
    resolveApiKey: async (_provider, profile) => {
      const ref = profile.apiKeyEnv!;
      const credentials = ctx.get('credentials');
      const hit = credentials ? (await credentials.resolve(ref))?.value : launchEnvironmentOf(ctx).get(ref)?.value;
      if (!hit) throw new LlmError(`ModelScope needs an Access Token through ${ref}`, 'MISSING_CREDENTIAL');
      return assertUsableApiKey(hit, name, ref);
    },
    auth: { credentials: new InMemoryCredentialStore(), authContext: defaultProviderAuthContext() },
    resolveAttachments: () => ctx.get('attachments'),
    resolveImageAccess: (attachments, ref) => resolveImageAttachmentAccess(attachments,
      hostPath => ctx.get('fs')?.processPathFromHostPath(hostPath), ref),
  });
  const settingsNs = ctx.fiber.entry?.options.id ?? name;
  ctx.llm.registerAdapter([providerId], adapter);
  ctx.llm.registerConfigurableProviders([{
    provider: providerId, displayName, settingsNs, settingsPath: ['providers', providerId],
    declared: false, defaultBaseURL: baseURL, nativeAuth: { env: [tokenRef], oauth: false },
  }]);
  ctx.llm.registerModelDiscovery(settingsNs, discover);
}
