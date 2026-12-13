// The selected DSH provider owns exactly one request. SDK defaults must not
// silently follow a redirect, retry, or add a second provider's authorization.
import { WebError } from '@deepseek-ai/dsh-web';

export function webSource(raw, title) {
  if (typeof raw !== 'string' || raw.length > 4096 || !/^https?:\/\//i.test(raw) || /[\s\\]/.test(raw)) return;
  let url;
  try { url = new URL(raw); } catch { return; }
  if (url.username || url.password) return;
  const label = typeof title === 'string' ? title.replace(/\s+/g, ' ').trim().slice(0, 512) : '';
  return { url:url.href, ...(label ? { title:label } : {}) };
}

export function oneRequest(endpoint, signal) {
  let sent = false;
  return async (input, init) => {
    const request = new Request(input, init);
    if (sent || request.url !== endpoint || request.method !== 'POST') {
      throw new WebError('Unexpected search dispatch.', 'WEB_PROVIDER_ERROR');
    }
    sent = true;
    const res = await fetch(request, { redirect:'error', signal:AbortSignal.any([request.signal, signal]) });
    if (!res.ok || !res.body) {
      await res.body?.cancel();
      throw new WebError('Search endpoint returned HTTP ' + res.status, 'WEB_PROVIDER_ERROR');
    }
    let bytes = 0;
    const body = res.body.pipeThrough(new TransformStream({
      transform(chunk, controller) {
        bytes += chunk.byteLength;
        if (bytes > 2 * 1024 * 1024) throw new WebError('Search response too large.', 'WEB_PROVIDER_ERROR');
        controller.enqueue(chunk);
      },
    }));
    return new Response(body, {status:res.status, headers:res.headers});
  };
}
