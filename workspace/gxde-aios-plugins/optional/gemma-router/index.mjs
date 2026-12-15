import { LlmAdapter, resolveRetryPolicy } from '@deepseek-ai/dsh-llm';
import { appendPluginRecord } from '@deepseek-ai/dsh-session';
import { classify } from '@earendil-works/pi-ai/api/llama-cpp-classify';

export const name = 'gxde-gemma-router';
export const inject = ['llm', 'sessions'];
const auto = { provider: name, id: 'auto', name: 'Auto (local Gemma)', inputModalities: ['text'] };
const noRetry = resolveRetryPolicy({ mode: 'normal', maxRetries: 0 }, name);
const questions = { route: { type: 'choice', instructions: 'Select a model for this request.',
  criteria: { flash: 'A short, bounded question', pro: 'Complex reasoning or multiple dependent steps' } } };

function localClassifier(value) {
  if (!value) return;
  const url = new URL(value);
  if (url.protocol !== 'http:' || !['127.0.0.1', '[::1]'].includes(url.hostname) || !url.port ||
      url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('Gemma requires a local HTTP origin with an explicit port');
  }
  return { type: 'classifier', api: 'llama-cpp-classify', provider: 'local-llama',
    id: 'gemma3-1b-gpu-custom', baseUrl: url.origin, input: ['text'] };
}

// Never classify a system instruction, a tool continuation or an injected runtime message.
function userText(messages) {
  for (let i = messages.length - 1; i >= 0; --i) {
    const message = messages[i];
    if (message.role === 'assistant' || message.role === 'tool') break;
    if (message.role !== 'user' || message.source && message.source.kind !== 'user') continue;
    return message.content.filter(part => part.type === 'text').map(part => part.text).join('\n').slice(0, 4096).trim();
  }
}

async function decide(classifier, text, signal) {
  if (!classifier) return 'unconfigured';
  const timeout = AbortSignal.timeout(3000);
  const result = await classify(classifier, { state: { request: text }, questions }, {
    signal: AbortSignal.any([signal, timeout]), maxRetries: 0,
    fetch: (url, options) => fetch(url, { ...options, redirect: 'error', credentials: 'omit' }),
  });
  signal.throwIfAborted();
  if (timeout.aborted) return 'timeout';
  if (result.stopReason !== 'stop') return 'unavailable';
  const answer = result.answers.route;
  return answer?.type === 'choice' && ['flash', 'pro'].includes(answer.choice) ? answer.choice : 'invalid-answer';
}

export function apply(ctx, {
  provider = process.env.GXDE_GEMMA_PROVIDER,
  flashModel = process.env.GXDE_GEMMA_FLASH_MODEL,
  proModel = process.env.GXDE_GEMMA_PRO_MODEL,
  fallbackModel = process.env.GXDE_GEMMA_FALLBACK_MODEL ?? flashModel,
  classifierOrigin = process.env.GXDE_GEMMA_CLASSIFIER_ORIGIN,
} = {}) {
  if (provider === name || flashModel === proModel || ![provider, flashModel, proModel, fallbackModel]
    .every(value => typeof value === 'string' && value.trim() === value && value.length)) {
    throw new Error('Configure a native provider, distinct flash and pro models and a fallback model');
  }
  const classifier = localClassifier(classifierOrigin);
  const targets = [...new Set([flashModel, proModel, fallbackModel])];
  const lifetime = new AbortController();
  ctx.effect(() => () => lifetime.abort());
  ctx.llm.registerAdapter([name], new class extends LlmAdapter {
    providerRetryPolicy() { return noRetry; }
    async listModels() {
      const models = await ctx.llm.listModels(provider);
      return targets.every(id => models.some(m => m.id === id)) ? [auto] : [];
    }
    async resolveModel(_provider, id, signal) {
      if (id !== auto.id) throw new Error('Unknown local Gemma route');
      // DSH budgets the input before classification. It must fit every possible target.
      const models = await Promise.all(targets.map(target => ctx.llm.resolveModelInfo(provider, target, signal)));
      if (models.some(m => !m.context?.contextWindow)) throw new Error('Gemma routing requires target context windows');
      const contextWindow = Math.min(...models.map(m => m.context.contextWindow));
      const caps = models.flatMap(m => m.defaultMaxTokens === undefined ? [] : [m.defaultMaxTokens]);
      return { ...auto, context: { contextWindow }, ...(caps.length ? { defaultMaxTokens: Math.min(...caps) } : {}) };
    }
    async *stream(options) {
      const signal = options.signal ? AbortSignal.any([lifetime.signal, options.signal]) : lifetime.signal;
      signal.throwIfAborted();
      const text = options.purpose === undefined && userText(options.messages);
      const decision = text ? await decide(classifier, text, signal) : 'not-applicable';
      signal.throwIfAborted();
      const model = decision === 'flash' ? flashModel : decision === 'pro' ? proModel : fallbackModel;
      const fallback = decision !== 'flash' && decision !== 'pro';
      const session = options.sessionId && ctx.sessions.get(options.sessionId);
      if (session) appendPluginRecord(session, 'plugin:gxde-gemma-router/decision', { decision, fallback, provider, model });
      if (fallback && text) ctx.logger.warn('Gemma classification: %s; using configured fallback model', decision);
      const call = await ctx.llm.prepareCall({ provider, model, maxTokens: options.maxTokens,
        temperature: options.temperature, stop: options.stop }, signal);
      signal.throwIfAborted();
      for await (const chunk of call.stream({ ...options, ...call.config, signal })) {
        // Native replay state belongs to the chosen model, never to the virtual route.
        if (chunk.type === 'finish' && chunk.replayState !== undefined) yield { type: 'finish', reason: chunk.reason };
        else yield chunk;
      }
    }
  }());
}
