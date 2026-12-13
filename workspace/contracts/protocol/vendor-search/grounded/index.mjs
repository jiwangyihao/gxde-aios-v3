// Optional DSH Web providers. Selection, tool admission and accounting stay with the Host.
import { AsyncLocalStorage } from 'node:async_hooks';
import { createHash } from 'node:crypto';
import z from '@deepseek-ai/schemastery';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { assertUsableApiKey } from '@deepseek-ai/dsh-llm';
import { appendPluginRecord } from '@deepseek-ai/dsh-session';
import { WebError } from '@deepseek-ai/dsh-web';
import { googleSearch } from './google.mjs';
import { dashScopeSearch } from './dashscope.mjs';
import { oneRequest } from './shared.mjs';

export const name = 'gxde-grounded-web';
export const inject = ['web', 'credentials', 'tools'];
const google = 'google-grounded', dash = 'dashscope';
const profile = () => z.object({
  baseURL:z.string().required(), model:z.string().required(), apiKeyEnv:z.string().role('credential-ref').required(),
});
export const Config = z.object({ google:profile(), dashscope:profile() });
const digest = text => createHash('sha256').update(text).digest('hex');
const dashOrigins = new Set(['https://dashscope.aliyuncs.com', 'https://dashscope-intl.aliyuncs.com', 'https://dashscope-us.aliyuncs.com']);

function binding(id, profile) {
  const { baseURL, model, apiKeyEnv } = profile;
  const url = new URL(baseURL);
  const local = url.protocol === 'http:' && url.hostname === '127.0.0.1' && url.port;
  const trusted = id === google ? url.origin === 'https://generativelanguage.googleapis.com' : dashOrigins.has(url.origin);
  const path = id === google ? '/' : '/compatible-mode/v1';
  if ((!trusted && !local) || url.username || url.password || url.search || url.hash || url.pathname !== path ||
      !/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$/.test(model)) throw new Error('Invalid ' + id + ' search endpoint or model');
  const ref = credentialRef(apiKeyEnv);
  const endpoint = id === google ? url.origin + '/v1beta/models/' + model + ':generateContent' : url.href + '/responses';
  return { ref, model, endpoint, baseURL:url.href };
}

export function apply(ctx, config) {
  const active = new AsyncLocalStorage();
  const targets = [[google, config.google, googleSearch], [dash, config.dashscope, dashScopeSearch]];
  const refs = new Set();
  ctx.on('tools/execute', (exec, next) => exec.name === 'web_search' ? active.run(exec, next) : next(), { global:true });
  for (const [id, spec, search] of targets) {
    if (!spec) continue;
    const target = binding(id, spec);
    if (refs.has(target.ref)) throw new Error('Search providers require distinct credential references');
    refs.add(target.ref);
    ctx.web.registerSearchProvider({
      id,
      available:() => ctx.web.config.searchProvider.get() === id,
      ready:async () => (await ctx.credentials.describe(target.ref)).configured,
      async search(request, signal) {
        signal?.throwIfAborted();
        const exec = active.getStore();
        const timeout = AbortSignal.timeout(30000);
        const stop = signal ? AbortSignal.any([signal, timeout]) : timeout;
        const value = await ctx.credentials.resolve(target.ref);
        if (!value) throw new WebError('Configure the selected search credential.', 'WEB_PROVIDER_CREDENTIAL_MISSING');
        const apiKey = assertUsableApiKey(value.value, name, target.ref);
        let reply;
        try {
          reply = await search({ ...target, apiKey, query:request.query, signal:stop,
            limit:request.maxResults ?? 8, send:oneRequest(target.endpoint, stop) });
          stop.throwIfAborted();
        } catch (error) {
          if (signal?.aborted) throw new WebError('Search cancelled.', 'WEB_ABORTED');
          if (error instanceof WebError) throw error;
          throw new WebError(id + (timeout.aborted ? ' search timed out.' : ' search failed.'), 'WEB_PROVIDER_ERROR');
        }
        const { result, evidence } = reply;
        // Absolute links survive DSH's reordering of sources across parallel queries.
        if (id === google && new Set(exec?.arguments?.queries ?? []).size > 1) {
          result.content += '\n' + result.sources.map((s, i) => '[' + (i+1) + '] ' + s.url).join('\n');
        }
        if (exec?.agent) appendPluginRecord(exec.agent.session, 'plugin:gxde-grounded-web/search', {
          callId:exec.callId, provider:id, model:target.model, querySha256:digest(request.query),
          answerSha256:digest(result.content ?? ''), urls:result.sources.map(s => s.url), ...evidence,
        });
        return result;
      },
    });
  }
}
