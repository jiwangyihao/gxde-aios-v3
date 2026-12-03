import { object } from './accounting.js';
import type { Account, Model } from './types.js';

export type Transport = (url: string, init: RequestInit) => Promise<Response>;
export type JsonReply = { status: number; body: unknown };

/** Never retain provider bodies in errors: gateways sometimes echo request credentials. */
export async function requestJson(transport: Transport, url: string, headers: HeadersInit, signal: AbortSignal): Promise<JsonReply> {
  let response: Response;
  try {
    response = await transport(url, { headers, redirect: 'error', signal });
  } catch {
    throw new Error(signal.aborted ? 'account-cost: request cancelled' : 'account-cost: provider unreachable');
  }
  if (!response.ok) {
    await response.body?.cancel();
    return { status: response.status, body: null };
  }
  try {
    return { status: response.status, body: await response.json() as unknown };
  } catch {
    throw new Error('account-cost: invalid provider JSON');
  }
}

export function versioned(base: string, version: string): string {
  const root = base.replace(/\/+$/, '');
  return root.endsWith(`/${version}`) ? root : `${root}/${version}`;
}

function catalogText(value: unknown, key: string, limit: number, multiline = false): string | undefined {
  if (typeof value !== 'string' || !value.trim()) return undefined;
  const result = value.replaceAll(key, '[redacted]').slice(0, limit);
  return (multiline ? /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/u : /[\x00-\x1f\x7f]/u).test(result) || !result.trim() ? undefined : result;
}

const positiveLimit = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value > 0;

/** Protocol shapes from gxde-ai-core packages/cli/src/acp/providerModels.ts. */
export async function discover(account: Account, key: string, transport: Transport, signal: AbortSignal): Promise<Model[]> {
  const url = new URL(account.protocol === 'openai'
    ? `${account.baseUrl.replace(/\/responses\/?$/, '').replace(/\/+$/, '')}/models`
    : `${versioned(account.baseUrl, account.protocol === 'anthropic' ? 'v1' : 'v1beta')}/models`);
  let headers: Record<string, string> = account.protocol === 'anthropic'
    ? { 'x-api-key': key, 'anthropic-version': '2023-06-01' }
    : account.protocol === 'openai' ? { Authorization: `Bearer ${key}` } : {};
  if (account.protocol === 'gemini') url.searchParams.set('key', key);
  const models = new Map<string, Model>();
  const cursors = new Set<string>();
  for (let page = 0; page < 100; page++) {
    let reply = await requestJson(transport, url.href, headers, signal);
    if (account.protocol === 'anthropic' && (reply.status === 401 || reply.status === 403) && 'x-api-key' in headers) {
      headers = { Authorization: `Bearer ${key}`, 'anthropic-version': '2023-06-01' };
      reply = await requestJson(transport, url.href, headers, signal);
    }
    if (reply.status < 200 || reply.status >= 300) throw new Error(`account-cost: model discovery HTTP ${reply.status}`);
    const root = object(reply.body);
    const entries = Array.isArray(reply.body) ? reply.body : root.data ?? root.models;
    if (!Array.isArray(entries)) throw new Error('account-cost: invalid model catalog');
    for (const entry of entries) {
      const row = object(entry);
      const candidate = typeof entry === 'string' ? entry : row.id ?? row.name;
      if (typeof candidate !== 'string') continue;
      const id = candidate.replace(/^models\//, '').trim();
      if (!id || id.length > 512 || /[\x00-\x1f\x7f]/u.test(id) || id.includes(key) || models.has(id)) continue;
      const model: Model = { id };
      const context = [row.context_window, row.context_length, row.max_context_length, row.inputTokenLimit, row.contextWindow].find(positiveLimit);
      if (context !== undefined) model.contextWindowSize = context;
      const name = catalogText(row.display_name ?? row.displayName ?? (typeof row.id === 'string' ? row.name : undefined), key, 512);
      if (name !== undefined) model.name = name;
      const maxTokens = [row.maxOutputTokens, row.max_output_tokens, row.maxTokens, row.max_tokens, row.outputTokenLimit].find(positiveLimit);
      if (maxTokens !== undefined) model.maxTokens = maxTokens;
      const inputs = row.inputModalities ?? row.input_modalities;
      if (Array.isArray(inputs) && inputs.length && inputs.every(v => v === 'text' || v === 'image')) model.inputModalities = [...new Set<'text' | 'image'>(inputs)];
      const price = catalogText(row.price_description, key, 4000, true);
      if (price !== undefined) model.priceDescription = price;
      models.set(id, model);
    }
    const cursor = account.protocol === 'gemini' ? root.nextPageToken
      : account.protocol === 'anthropic' && root.has_more === true ? root.last_id : undefined;
    if (cursor === undefined || cursor === null || cursor === '') {
      if (account.protocol === 'anthropic' && root.has_more === true) throw new Error('account-cost: invalid catalog pagination');
      return [...models.values()];
    }
    if (typeof cursor !== 'string' || cursors.has(cursor)) throw new Error('account-cost: invalid catalog pagination');
    cursors.add(cursor);
    url.searchParams.set(account.protocol === 'gemini' ? 'pageToken' : 'after_id', cursor);
  }
  throw new Error('account-cost: catalog pagination limit exceeded');
}
