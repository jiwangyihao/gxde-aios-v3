import type { Context } from '@deepseek-ai/cordis';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import {
  LlmAdapter, LlmError, attributionHeaders, normalizeApiKey, resolveRetryPolicy,
  type GenerateOptions, type LlmModelInfo, type LlmResolvedModelInfo, type PreparedAdapterCall,
  type StreamChunk, type TokenUsage,
} from '@deepseek-ai/dsh-llm';
import type { Api, AssistantMessage as PiAssistant, Model as PiModel } from '@earendil-works/pi-ai';
import { object, providerMoney, providerUsage } from './accounting.js';
import { untilAbort } from 'gxde-plugin-balance/reader';
import type { Account, Model, Money } from './types.js';

type BeginReceipt = (request: GenerateOptions, account: Account) => ((money: Money) => string | undefined) | undefined;
type Binding = { account: Account; model: Model; endpoint: URL };
type CompletedReason = 'stop' | 'length' | 'toolUse';

function cancelled(signal: AbortSignal): void {
  if (signal.aborted) throw new LlmError('account-cost: request cancelled', 'ABORTED');
}

function endpoint(account: Account): URL {
  let url: URL;
  try { url = new URL(account.baseUrl); } catch {
    throw new LlmError('account-cost: invalid receipt provider endpoint', 'INVALID_CONFIG');
  }
  const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  if ((url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback)) ||
      url.username || url.password || url.search || url.hash) {
    throw new LlmError('account-cost: receipt provider requires HTTPS or loopback HTTP without URL credentials, query or fragment', 'INVALID_CONFIG');
  }
  return url;
}

function metadata(provider: string, model: Model): LlmResolvedModelInfo {
  return {
    provider, id: model.id, name: model.name ?? model.id,
    // A catalog's image capability does not authorize this adapter to read or upload attachments.
    inputModalities: model.inputModalities === undefined || model.inputModalities.includes('text') ? ['text'] : [],
    systemPromptUpdate: 'in-history',
    ...(model.contextWindowSize === undefined ? {} : { context: { contextWindow: model.contextWindowSize } }),
    ...(model.maxTokens === undefined ? {} : { defaultMaxTokens: model.maxTokens }),
  };
}

function piModel(provider: string, { account, model }: Binding): PiModel<'openai-completions'> {
  return {
    api: 'openai-completions', provider, id: model.id, name: model.name ?? model.id,
    baseUrl: account.baseUrl, input: ['text'], reasoning: false,
    // Required SDK fields only: unknown limits are not advertised or sent as request limits.
    contextWindow: model.contextWindowSize ?? 0, maxTokens: model.maxTokens ?? 0,
    // Pi's synthetic price table and derived costs are never used as accounting evidence.
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    compat: {
      supportsStore: false, supportsDeveloperRole: false, supportsReasoningEffort: false,
      supportsUsageInStreaming: true, supportsFinishReason: true, maxTokensField: 'max_tokens',
      requiresToolResultName: false, requiresAssistantAfterToolResult: false,
      requiresNonNullAssistantContent: false, requiresToolsWithToolHistory: false,
      requiresThinkingAsText: false, requiresReasoningContentOnAssistantMessages: false,
      thinkingFormat: 'openai', supportsThinkingTokenBudget: false,
      supportsStrictMode: false, supportsOpenAIGrammarTools: false,
      supportsMidConvoSystemMessages: true, supportsMidConvoToolAdditions: false,
      zaiToolStream: false, sendSessionAffinityHeaders: false,
      promptCacheKeyMode: 'disabled', supportsLongCacheRetention: false,
    },
  };
}

/** One invocation's genuine parsed wire observations, before Pi invents defaults or estimates. */
class RequestObservation {
  #money: Money | undefined;
  #ambiguous = false;
  #responseId: string | undefined;
  #finish: CompletedReason | undefined;
  usage: TokenUsage | undefined;

  constructor(private readonly account: Account, private readonly model: PiModel<'openai-completions'>) {}

  #reject(): void {
    this.#ambiguous = true;
    this.#money = undefined;
  }

  observe(payload: unknown, model: PiModel<Api>): void {
    if (model !== this.model) this.#reject();
    const event = object(payload);
    if (event.error !== undefined && event.error !== null) this.#reject();
    if (event.model !== undefined && event.model !== this.model.id) this.#reject();
    if (event.id !== undefined) {
      if (typeof event.id !== 'string' || !event.id || (this.#responseId !== undefined && event.id !== this.#responseId)) this.#reject();
      else this.#responseId = event.id;
    }
    if (event.choices !== undefined) {
      if (!Array.isArray(event.choices) || event.choices.length > 1) this.#reject();
      else for (const value of event.choices) {
        const choice = object(value);
        if (choice.index !== undefined && choice.index !== 0) this.#reject();
        // The public SDK implements structured tool_calls, not legacy function_call deltas.
        if (object(choice.delta).function_call !== undefined) {
          throw new LlmError('account-cost: legacy function-call responses are unsupported', 'UNSUPPORTED_CONTENT');
        }
        const reason = choice.finish_reason;
        if (reason === undefined || reason === null) continue;
        const finish = reason === 'stop' || reason === 'end' ? 'stop'
          : reason === 'length' ? 'length' : reason === 'tool_calls' ? 'toolUse' : undefined;
        if (finish === undefined || (this.#finish !== undefined && finish !== this.#finish)) this.#reject();
        else this.#finish = finish;
      }
    }
    // Never inspect choice.usage, text, headers, Pi's normalized message, or any other request.
    if (event.usage === undefined || event.usage === null) return;
    if (typeof event.usage !== 'object' || Array.isArray(event.usage)) { this.#reject(); this.usage = undefined; return; }
    const raw = object(event.usage);
    const { usage } = providerUsage(this.account, raw);
    this.usage = usage.inputTokens === undefined || usage.outputTokens === undefined ? undefined
      : { ...usage, inputTokens: usage.inputTokens, outputTokens: usage.outputTokens };
    if (!Object.hasOwn(raw, 'cost')) return;
    const money = providerMoney(this.account.baseUrl, raw);
    if (!money || (this.#money !== undefined &&
        (money.amount !== this.#money.amount || money.currency !== this.#money.currency))) this.#reject();
    else if (!this.#ambiguous) this.#money = money;
  }

  completed(message: PiAssistant): Money | undefined {
    if (this.#ambiguous || this.#finish !== message.stopReason ||
        message.api !== this.model.api || message.provider !== this.model.provider || message.model !== this.model.id ||
        (this.#responseId !== undefined && message.responseId !== this.#responseId)) return;
    return this.#money;
  }
}

/** This fetch belongs only to this request. Redirects cannot forward its credential to another origin. */
function requestFetch(binding: Binding, key: string, signal: AbortSignal, checkAccount: () => void): typeof globalThis.fetch {
  const path = binding.endpoint.pathname.replace(/\/+$/, '') + '/chat/completions';
  async function send(fetch: typeof globalThis.fetch, _receiver: unknown, [input, init]: Parameters<typeof globalThis.fetch>) {
    const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url);
    if (url.origin !== binding.endpoint.origin || url.pathname !== path || url.search || url.hash || url.username || url.password) {
      throw new LlmError('account-cost: receipt provider request escaped its configured endpoint', 'INVALID_REQUEST');
    }
    // No await between this check and fetch: an edit during credential/SDK resolution cannot leak an old send.
    checkAccount();
    const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
    // The official OpenAI client can discover these account selectors from process.env.
    // Only this saved account's explicitly resolved bearer credential may authorize this route.
    for (const name of ['openai-organization', 'openai-project', 'cookie', 'proxy-authorization']) headers.delete(name);
    headers.set('authorization', `Bearer ${key}`);
    for (const [name, value] of Object.entries(attributionHeaders())) headers.set(name, value);
    return fetch(input, {
      ...init, headers, redirect: 'error', credentials: 'omit', signal: init?.signal ?? signal,
    });
  }
  // Preserve native fetch members (including Bun's preconnect) on the request-local wrapper.
  return new Proxy(globalThis.fetch, { apply: send });
}

function failed(signal: AbortSignal, status?: number, beforeSend?: LlmError): StreamChunk {
  if (beforeSend && !signal.aborted) return { type: 'finish', reason: { kind: 'error', failure: { code: beforeSend.code, message: beforeSend.message } } };
  const aborted = signal.aborted;
  const code = aborted ? 'ABORTED' : status === 401 || status === 403 ? 'AUTH' : status === 429 ? 'RATE_LIMIT' : 'PROVIDER_ERROR';
  return {
    type: 'finish', reason: {
      kind: aborted ? 'aborted' : 'error',
      failure: { code, message: aborted ? 'account-cost: request cancelled' : 'account-cost: provider request failed' },
    },
  };
}

/** Register a new owned Chat Completions route; stock adapters and their requests are never intercepted. */
export function registerReceiptProvider(
  ctx: Context, provider: string, lookup: () => Account | undefined, beginReceipt: BeginReceipt,
): void {
  const lifetime = new AbortController();
  const retryPolicy = resolveRetryPolicy({ mode: 'normal', maxRetries: 0 }, 'account-cost receipt provider');

  function accountFor(requestedProvider: string, account = lookup()): Account {
    if (requestedProvider !== provider) throw new LlmError('account-cost: receipt provider route mismatch', 'INVALID_REQUEST');
    if (!account || account.nativeProvider !== provider || account.protocol !== 'openai') {
      throw new LlmError('account-cost: receipt provider needs one matching saved OpenAI account', 'INVALID_CONFIG');
    }
    return account;
  }

  function bind(requestedProvider: string, modelId: string): Binding {
    cancelled(lifetime.signal);
    const account = accountFor(requestedProvider);
    const model = account.models.find(item => item.id === modelId);
    if (!model) throw new LlmError('account-cost: model is absent from the saved receipt account', 'MODEL_NOT_FOUND');
    if (model.inputModalities !== undefined && !model.inputModalities.includes('text')) {
      throw new LlmError('account-cost: saved model does not support this text chat route', 'UNSUPPORTED_CONTENT');
    }
    return { account, model, endpoint: endpoint(account) };
  }

  async function* streamBound(options: GenerateOptions, binding: Binding): AsyncIterable<StreamChunk> {
    const consumer = new AbortController();
    const signal = AbortSignal.any([lifetime.signal, consumer.signal, ...(options.signal ? [options.signal] : [])]);
    let refusal: LlmError | undefined;
    const checkAccount = () => {
      if (lookup() === binding.account) return;
      refusal = new LlmError('account-cost: account changed or was removed before dispatch; prepare the request again', 'INVALID_PREPARED_CALL');
      throw refusal;
    };
    try {
      cancelled(signal);
      if (options.provider !== provider || options.model !== binding.model.id) {
        throw new LlmError('account-cost: prepared receipt provider call mismatch', 'INVALID_PREPARED_CALL');
      }
      if (options.reasoningEffort !== undefined) {
        throw new LlmError('account-cost: saved receipt models do not declare selectable reasoning efforts', 'UNSUPPORTED_OPTION');
      }
      const maxTokens = options.maxTokens ?? binding.model.maxTokens;
      if (maxTokens !== undefined && (!Number.isSafeInteger(maxTokens) || maxTokens <= 0)) {
        throw new LlmError('account-cost: invalid maximum output tokens', 'INVALID_REQUEST');
      }
      if (options.temperature !== undefined && (!Number.isFinite(options.temperature) || options.temperature < 0)) {
        throw new LlmError('account-cost: invalid temperature', 'INVALID_REQUEST');
      }
      if (options.stop !== undefined && (options.stop.length > 4 || options.stop.some(value => typeof value !== 'string' || !value))) {
        throw new LlmError('account-cost: invalid Chat Completions stop sequences', 'INVALID_REQUEST');
      }
      // Both conversion and the heavy SDK implementation load only for explicit owned routes.
      const { openAiContext, OpenAiBlocks, openAiReplay } = await untilAbort(import('./reported-blocks.js'), signal);
      const context = openAiContext(options);
      cancelled(signal);
      // Pass the exact generation returned by lookup, not a clone or a fresh lookup after an await.
      checkAccount();
      const accept = beginReceipt(options, binding.account);
      let key: string;
      try {
        const resolved = await untilAbort(ctx.credentials.resolve(credentialRef(binding.account.credentialRef)), signal);
        if (!resolved) throw new Error();
        const checked = normalizeApiKey(resolved.value);
        if (!checked.ok) throw new Error();
        key = checked.value;
      } catch {
        cancelled(signal);
        throw new LlmError('account-cost: receipt provider credential unavailable or invalid', 'INVALID_CREDENTIAL');
      }
      cancelled(signal);
      const { stream } = await untilAbort(import('@earendil-works/pi-ai/api/openai-completions'), signal);
      cancelled(signal);
      const model = piModel(provider, binding);
      const observed = new RequestObservation(binding.account, model);
      const blocks = new OpenAiBlocks();
      let status: number | undefined;
      // The SDK's error messages may contain provider bodies or echoed credentials. None cross this boundary.
      try {
        const events = stream(model, context, {
          apiKey: key, signal, maxRetries: 0, fetch: requestFetch(binding, key, signal, checkAccount),
          headers: attributionHeaders(), cacheRetention: 'none',
          ...(options.temperature === undefined ? {} : { temperature: options.temperature }),
          ...(maxTokens === undefined ? {} : { maxTokens }),
          ...(options.stop === undefined ? {} : { samplingParams: { stop: options.stop } }),
          onResponse: response => { status = response.status; },
          onProviderStreamEvent: (payload, actualModel) => observed.observe(payload, actualModel),
        });
        for await (const event of events) {
          if (signal.aborted || event.type === 'error') {
            yield failed(signal, status, refusal);
            return;
          }
          if (event.type === 'done') {
            const reason = event.reason === 'stop' ? 'stop' : event.reason === 'length' ? 'max-tokens'
              : event.reason === 'toolUse' ? 'tool-calls' : undefined;
            if (reason === undefined || (blocks.malformedTools && event.reason !== 'length') ||
                (event.reason === 'toolUse' && !blocks.completedToolCall) ||
                (event.reason === 'stop' && event.message.content.length === 0)) {
              yield failed(signal, status);
              return;
            }
            if (observed.usage) yield { type: 'usage', usage: observed.usage };
            if (signal.aborted) { yield failed(signal, status); return; }
            const money = observed.completed(event.message);
            const ticket = money === undefined ? undefined : accept?.(money);
            const replay = openAiReplay(event.message);
            yield {
              type: 'finish', reason: { kind: reason },
              replayState: { ...replay, response: { ...replay.response, ...(ticket === undefined ? {} : { gxdeChargeTicket: ticket }) } },
            };
            return;
          }
          const chunk = blocks.chunk(event);
          if (chunk) yield chunk;
        }
        yield failed(signal, status);
      } catch {
        yield failed(signal, status, refusal);
      }
    } finally {
      // Closing the native iterator also cancels Pi's independently running network producer.
      consumer.abort();
    }
  }

  const adapter = new class extends LlmAdapter {
    override providerInfo(requestedProvider: string) {
      return { id: requestedProvider, name: lookup()?.name ?? provider };
    }

    override providerRetryPolicy() { return retryPolicy; }

    override async listModels(requestedProvider: string): Promise<readonly LlmModelInfo[]> {
      const account = lookup();
      if (!account) return [];
      return accountFor(requestedProvider, account).models.map(model => metadata(provider, model));
    }

    override async resolveModel(requestedProvider: string, modelId: string, signal?: AbortSignal): Promise<LlmResolvedModelInfo> {
      if (signal) cancelled(signal);
      return metadata(provider, bind(requestedProvider, modelId).model);
    }

    override async prepareCall(requestedProvider: string, modelId: string, signal?: AbortSignal): Promise<PreparedAdapterCall> {
      if (signal) cancelled(signal);
      const binding = bind(requestedProvider, modelId);
      return { model: metadata(provider, binding.model), stream: options => streamBound(options, binding) };
    }

    override stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
      return streamBound(options, bind(options.provider, options.model));
    }
  }();
  // Native owner registry rejects duplicate routes atomically and disposes this registration with its fiber.
  ctx.llm.registerAdapter([provider], adapter);
  ctx.effect(() => () => lifetime.abort());
}
