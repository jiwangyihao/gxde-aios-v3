import type { Context } from '@deepseek-ai/cordis';
import z from '@deepseek-ai/schemastery';
import { LlmAdapter, resolveRetryPolicy, type GenerateOptions, type RequestMessage } from '@deepseek-ai/dsh-llm';

/** Optional Cordis entry. A session must explicitly select this provider; ordinary routes are untouched. */
export const name = 'gxde-gemma-router';
export const inject = ['llm'];
export const Config = z.object({
  provider: z.string(), fallbackModel: z.string(), flashModel: z.string(), proModel: z.string(), classifierOrigin: z.string(),
});
interface Settings { provider: string; fallbackModel: string; flashModel: string; proModel: string; classifierOrigin?: string }
const classifier = 'gemma3-1b-gpu-custom';
const routeId = 'auto';
const noRetry = resolveRetryPolicy({ mode: 'normal', maxRetries: 0 }, name);

function endpoint(origin: string): URL {
  const url = new URL(origin);
  if (url.protocol !== 'http:' || !['127.0.0.1', '[::1]'].includes(url.hostname) || !url.port ||
      url.pathname !== '/' || url.username || url.password || url.search || url.hash) {
    throw new Error('Gemma requires an explicit loopback HTTP origin and port.');
  }
  return new URL('/v1beta/models/' + classifier + ':generateContent', url);
}

// Like GemmaClassifierStrategy, take four recent non-tool turns plus the current human request.
// Do not pass system prompts, injected user-role context, attachments, tool output or hidden reasoning.
function classifierText(messages: readonly RequestMessage[]): string | undefined {
  const turns: { role: 'user' | 'assistant'; text: string }[] = [];
  for (let i = messages.length - 1; i >= Math.max(0, messages.length - 21) && turns.length < 5; i--) {
    const m = messages[i];
    if (m.role === 'system' || m.role === 'developer' || (m.role === 'user' && m.source && m.source.kind !== 'user')) continue;
    if (!turns.length && m.role !== 'user') return; // A tool continuation is not a fresh user request.
    if (m.role === 'tool' || m.content.some(part => part.type === 'tool-call')) continue;
    let text = '';
    for (const part of m.content) {
      if (part.type !== 'text' || !part.text) continue;
      if (text) text += '\n';
      text += part.text.slice(0, 4096 - text.length);
      if (text.length >= 4096) break;
    }
    if (!text.trim()) { if (!turns.length) return; continue; }
    turns.push({ role: m.role, text });
  }
  if (!turns.length) return;
  const [current, ...history] = turns;
  return JSON.stringify({ history: history.reverse(), request: current.text });
}

// Bound the local protocol response independently of the requested generation budget.
async function replyText(response: Response): Promise<string> {
  if (!response.body) return '';
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let bytes = 0, text = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return text + decoder.decode();
      bytes += value.byteLength;
      if (bytes > 32768) { await reader.cancel(); return ''; }
      text += decoder.decode(value, { stream: true });
    }
  } finally { reader.releaseLock(); }
}

type Decision = 'flash' | 'pro' | 'unreachable' | 'timeout' | 'invalid-response' | 'http-error';
async function classify(url: URL, input: string, lifetime: AbortSignal): Promise<Decision> {
  const deadline = AbortSignal.timeout(3000);
  try {
    const res = await fetch(url, { method: 'POST', redirect: 'error', credentials: 'omit', signal: AbortSignal.any([lifetime, deadline]),
      headers: { 'content-type': 'application/json' }, body: JSON.stringify({
        systemInstruction: { parts: [{ text: 'Classify the current user request in context. Choose flash for simple, bounded work or pro for complex, multi-step work. Return only JSON with string reasoning and model_choice (flash or pro).' }] },
        contents: [{ role: 'user', parts: [{ text: input }] }],
        generationConfig: { responseMimeType: 'application/json', temperature: 0, maxOutputTokens: 256 },
      }) });
    if (!res.ok) { await res.body?.cancel(); return 'http-error'; }
    const text = await replyText(res);
    try {
      const candidate = JSON.parse(text)?.candidates?.[0];
      if (candidate?.finishReason && candidate.finishReason !== 'STOP') return 'invalid-response';
      const parts = candidate?.content?.parts;
      if (!Array.isArray(parts)) return 'invalid-response';
      const answer = JSON.parse(parts.filter(p => p && !p.thought && typeof p.text === 'string').map(p => p.text).join(''));
      if (typeof answer?.reasoning !== 'string') return 'invalid-response';
      return answer.model_choice === 'flash' || answer.model_choice === 'pro' ? answer.model_choice : 'invalid-response';
    } catch { return 'invalid-response'; }
  } catch {
    lifetime.throwIfAborted(); // Cancelling a turn must never issue a fallback request.
    return deadline.aborted ? 'timeout' : 'unreachable';
  }
}

/** Only model ids from this operator's single provider may be selected, never a route supplied by model text. */
export function apply(ctx: Context, config: Settings): void {
  if (!config || ![config.provider, config.fallbackModel, config.flashModel, config.proModel].every(x => typeof x === 'string' && x.trim()) || config.provider === name) {
    throw new Error('Gemma routing requires a distinct native provider and explicit fallback, flash and pro models.');
  }
  const target = config.classifierOrigin === undefined ? undefined : endpoint(config.classifierOrigin);
  const lifetime = new AbortController();
  ctx.effect(() => () => lifetime.abort());
  const model = { provider: name, id: routeId, name: 'Auto (optional local Gemma)', inputModalities: ['text'] as const };
  ctx.llm.registerAdapter([name], new class extends LlmAdapter {
    override async listModels() { return [model]; }
    override async resolveModel(_provider: string, id: string) {
      if (id !== routeId) throw new Error('Unknown Gemma routing model.');
      return model;
    }
    override providerRetryPolicy() { return noRetry; }
    override async *stream(options: GenerateOptions) {
      const signal = options.signal ? AbortSignal.any([options.signal, lifetime.signal]) : lifetime.signal;
      signal.throwIfAborted();
      const input = target && options.purpose === undefined ? classifierText(options.messages) : undefined;
      const decision = target && input ? await classify(target, input, signal) : undefined;
      signal.throwIfAborted();
      if (decision && decision !== 'flash' && decision !== 'pro') ctx.logger.warn('Local Gemma classification failed (%s); using configured fallback.', decision);
      const selected = decision === 'flash' ? config.flashModel : decision === 'pro' ? config.proModel : config.fallbackModel;
      for await (const chunk of ctx.llm.stream({ ...options, provider: config.provider, model: selected, signal })) {
        // Target-specific replay state must not be attributed to the virtual auto route.
        if (chunk.type === 'finish' && chunk.replayState !== undefined) yield { type: 'finish' as const, reason: chunk.reason };
        else yield chunk;
      }
    }
  }());
}
