import { afterEach, describe, expect, spyOn, test } from 'bun:test';
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Context } from '@deepseek-ai/cordis';
import LocalCredentialProvider from '@deepseek-ai/dsh-credentials-local';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { SessionId, SessionStore } from '@deepseek-ai/dsh-session';
import { markAgentLoopRequest } from '@deepseek-ai/dsh-llm';
import * as plugin from '../src/index.js';
import { costView } from '../src/panel.js';
import type { Account, Scope } from '../src/index.js';

// Executable synthetic responses follow the exact upstream sources named in this fixture.
const fixture = JSON.parse(readFileSync(new URL('../fixtures/providers.json', import.meta.url), 'utf8'));
const cleanups: Array<() => void | Promise<void>> = [];
afterEach(async () => {
  for (const cleanup of cleanups.splice(0).reverse()) await cleanup();
});

async function setup() {
  const directory = mkdtempSync(join(tmpdir(), 'gxde-account-cost-'));
  cleanups.push(() => rmSync(directory, { recursive: true, force: true }));
  const ctx = new Context();
  const credentials = await ctx.plugin(LocalCredentialProvider, { path: join(directory, 'credentials.yaml'), dshHome: directory, watch: false });
  cleanups.push(() => credentials.dispose());
  await ctx.credentials.set(credentialRef('GXDE_FIXTURE_A'), 'synthetic-account-a');
  await ctx.credentials.set(credentialRef('GXDE_FIXTURE_B'), 'synthetic-account-b');
  const config = { hostId: 'host-a', statePath: join(directory, 'accounts.json'), timeoutMs: 1000 };
  const fiber = await ctx.plugin(plugin, config);
  cleanups.push(() => fiber.dispose());
  return { ctx, service: ctx.get('gxdeAccountCost')!, config, directory, fiber };
}

function server(handler: (request: Request) => Response | Promise<Response>) {
  const instance = Bun.serve({ hostname: '127.0.0.1', port: 0, fetch: handler });
  cleanups.push(() => { instance.stop(true); });
  return instance.url.origin;
}

function account(baseUrl: string, patch: Partial<Account> = {}): Account {
  return {
    id: 'account-a', name: 'Named account', providerId: 'same-provider', protocol: 'openai',
    baseUrl, credentialRef: 'GXDE_FIXTURE_A', nativeProvider: 'native-account-a',
    models: [{ id: 'model-a', pricing: fixture.tariff }], ...patch,
  };
}

const scope: Scope = { hostId: 'host-a', workspaceId: 'workspace-a', sessionId: 'session-a' };

describe('real Cordis accounts and authenticated catalogs', () => {
  test('isolates duplicate providers, re-resolves rotated credentials, and restores only safe state', async () => {
    const { ctx, service, config, fiber } = await setup();
    const seen: string[] = [];
    const origin = server(request => {
      const auth = request.headers.get('authorization') ?? '';
      seen.push(auth);
      expect(new URL(request.url).pathname).toBe('/v1/models');
      return Response.json(auth.endsWith('account-b') ? { data: [{ id: 'private-b' }] } : fixture.openai);
    });
    service.saveAccount(account(`${origin}/v1/responses`));
    service.saveAccount(account(`${origin}/v1`, { id: 'account-b', name: 'Second same provider', credentialRef: 'GXDE_FIXTURE_B', nativeProvider: 'native-account-b' }));
    const [a, b] = await Promise.all([service.discoverModels('account-a'), service.discoverModels('account-b')]);
    expect(a).toEqual([{ id: 'model-a', contextWindowSize: 32768, priceDescription: 'Provider description, not a tariff' }, { id: 'model-b', contextWindowSize: 65536 }]);
    expect(b).toEqual([{ id: 'private-b' }]);
    expect(seen.sort()).toEqual(['Bearer synthetic-account-a', 'Bearer synthetic-account-b']);
    const refreshed = await service.refreshModels('account-a');
    expect(refreshed.models[0]?.pricing).toEqual(fixture.tariff);
    await ctx.credentials.set(credentialRef('GXDE_FIXTURE_A'), 'synthetic-rotated-a');
    await service.discoverModels('account-a');
    expect(seen.at(-1)).toBe('Bearer synthetic-rotated-a');
    service.saveRoute(scope, 'account-b', 'private-b');
    const stored = readFileSync(config.statePath, 'utf8');
    expect(stored).not.toContain('synthetic-');
    expect(statSync(config.statePath).mode & 0o777).toBe(0o600);
    await fiber.dispose();
    const restarted = await ctx.plugin(plugin, config);
    cleanups.push(() => restarted.dispose());
    const restored = ctx.get('gxdeAccountCost')!;
    expect(restored.listAccounts().map(value => value.id).sort()).toEqual(['account-a', 'account-b']);
    expect(restored.getRoute(scope)).toEqual({ scope, accountId: 'account-b', model: 'private-b' });
    await expect(service.discoverModels('account-a')).rejects.toThrow('disposed');
  });

  test('an empty upstream catalog cannot erase stored models through implicit adoption', async () => {
    const { service, config } = await setup();
    const base = server(() => Response.json({data: []}));
    const saved = service.saveAccount(account(base, {models: [{id: 'manual', maxTokens: 512}, {id: 'selected', pricing: fixture.tariff}]}));
    const route = service.saveRoute(scope, saved.id, 'selected');
    const before = readFileSync(config.statePath), inode = statSync(config.statePath, {bigint: true}).ino;
    expect(await service.discoverModels(saved.id)).toEqual([]);
    const preview = await service.previewModelCatalog(saved.id);
    expect(preview.models).toEqual([]);
    expect(() => preview.save()).toThrow('empty model catalog; existing models preserved');
    await expect(service.refreshModels(saved.id)).rejects.toThrow('empty model catalog; existing models preserved');
    expect(service.listAccounts()).toEqual([saved]);
    expect(service.getRoute(scope)).toEqual(route);
    expect(readFileSync(config.statePath)).toEqual(before);
    expect(statSync(config.statePath, {bigint: true}).ino).toBe(inode);
    expect(preview.save(['selected', 'manual']).models).toEqual([saved.models[1]!, saved.models[0]!]);
    expect((await service.previewModelCatalog(saved.id)).save([]).models).toEqual([]);
    expect((await service.refreshModels(saved.id)).models).toEqual([]);
  });

  test('uses native Anthropic/Gemini auth shapes and rejects credential-bearing endpoint URLs', async () => {
    const { service } = await setup();
    const requests: Array<{ path: string; auth: string | null; key: string | null }> = [];
    const origin = server(request => {
      const url = new URL(request.url);
      requests.push({ path: url.pathname, auth: request.headers.get('authorization'), key: request.headers.get('x-api-key') ?? url.searchParams.get('key') });
      if (url.pathname === '/v1/models') {
        expect(request.headers.get('anthropic-version')).toBe('2023-06-01');
        if (request.headers.has('x-api-key')) return Response.json({ error: 'Use bearer on this compatible host' }, { status: 401 });
        return Response.json(fixture.anthropic);
      }
      if (!url.searchParams.has('pageToken')) return Response.json({ ...fixture.gemini, nextPageToken: 'next' });
      expect(url.searchParams.get('pageToken')).toBe('next');
      return Response.json({ models: [{ name: 'models/gemini-page-two' }] });
    });
    service.saveAccount(account(`${origin}/v1`, { protocol: 'anthropic' }));
    service.saveAccount(account(`${origin}/v1beta`, { id: 'gemini', protocol: 'gemini', credentialRef: 'GXDE_FIXTURE_B', nativeProvider: 'native-gemini' }));
    expect(await service.discoverModels('account-a')).toEqual([{ id: 'claude-fixture', contextWindowSize: 200000 }]);
    expect(await service.discoverModels('gemini')).toEqual([{ id: 'gemini-fixture', contextWindowSize: 1048576 }, { id: 'gemini-page-two' }]);
    expect(requests).toEqual([
      { path: '/v1/models', auth: null, key: 'synthetic-account-a' },
      { path: '/v1/models', auth: 'Bearer synthetic-account-a', key: null },
      { path: '/v1beta/models', auth: null, key: 'synthetic-account-b' },
      { path: '/v1beta/models', auth: null, key: 'synthetic-account-b' },
    ]);
    expect(() => service.saveAccount(account('https://user:secret@example.com/v1'))).toThrow('without credentials');
    expect(() => service.saveAccount({ ...account(origin), apiKey: 'should-not-persist' } as Account)).toThrow('secrets belong');
    expect(() => service.saveAccount(account('http://example.com/v1'))).toThrow('requires HTTPS');
  });

  test('redacts provider failures and refuses authenticated redirects', async () => {
    const { service } = await setup();
    let leaked = false;
    const destination = server(() => { leaked = true; return Response.json(fixture.openai); });
    const origin = server(request => new URL(request.url).pathname === '/redirect/models'
      ? Response.redirect(`${destination}/models`)
      : Response.json({ error: request.headers.get('authorization') }, { status: 403 }));
    service.saveAccount(account(`${origin}/v1`));
    await expect(service.discoverModels('account-a')).rejects.toThrow('HTTP 403');
    try { await service.discoverModels('account-a'); } catch (error) { expect(String(error)).not.toContain('synthetic-account-a'); }
    service.saveAccount(account(`${origin}/redirect`));
    await expect(service.discoverModels('account-a')).rejects.toThrow('provider unreachable');
    expect(leaked).toBe(false);
  });
});

describe('provider billing snapshots', () => {
  test('reads official DeepSeek balances with real loopback transport, preserving currencies', async () => {
    const { ctx, directory } = await setup();
    const origin = server(request => {
      expect(new URL(request.url).pathname).toBe('/user/balance');
      expect(request.headers.get('authorization')).toBe('Bearer synthetic-account-a');
      return Response.json(fixture.deepseek);
    });
    // Replace transport routing, not the official URL/protocol or response parser. No live credential call.
    const service = new plugin.AccountCost(ctx, { hostId: 'host-a', statePath: join(directory, 'official.json') }, (url, init) => {
      expect(url).toBe('https://api.deepseek.com/user/balance');
      return fetch(origin + new URL(url).pathname, init);
    });
    cleanups.push(() => service.close());
    service.saveAccount(account('https://api.deepseek.com/v1'));
    const result = await service.readBilling('account-a');
    expect(result).toMatchObject({ kind: 'provider-billing', status: 'available', accountId: 'account-a', scope: 'account', origin: 'https://api.deepseek.com',
      source: '/user/balance', providerAvailable: true, cached: false, remaining: [
        { amount: 12.34, currency: 'CNY', granted: 0, toppedUp: 12.34 }, { amount: 2.5, currency: 'USD', granted: 0, toppedUp: 2.5 },
      ] });
    expect(service.summary(scope).requests).toBe(0);
  });

  test('reads the selected quota or used-only dashboard contract without inferring a currency', async () => {
    const { service } = await setup();
    let mode: 'quota' | 'unlimited' | 'dashboard' | 'missing' | 'denied' = 'quota';
    const origin = server(request => {
      const path = new URL(request.url).pathname;
      if (mode === 'denied') return Response.json({}, { status: 401 });
      if (path === '/api/status') {
        expect(request.headers.has('authorization')).toBe(false);
        return Response.json(fixture.gatewayStatus);
      }
      expect(request.headers.get('authorization')).toBe('Bearer synthetic-account-a');
      if ((mode === 'quota' || mode === 'unlimited') && path === '/api/usage/token/') return Response.json({ ...fixture.gatewayUsage, data: { ...fixture.gatewayUsage.data, unlimited_quota: mode === 'unlimited' } });
      if (mode === 'dashboard' && path === '/v1/dashboard/billing/usage') return Response.json(fixture.dashboard);
      return Response.json({}, { status: 404 });
    });
    service.saveAccount(account(`${origin}/v1`, { billing: 'gateway' }));
    expect(await service.readBilling('account-a')).toMatchObject({ status: 'available', scope: 'apiKey', used: [{ amount: 14, currency: 'CNY' }], remaining: [{ amount: 7, currency: 'CNY' }] });
    mode = 'unlimited';
    const unlimited = await service.readBilling('account-a', undefined, { refresh: true });
    expect(unlimited).toMatchObject({ status: 'available', unlimited: true });
    expect(unlimited.remaining).toBeUndefined();
    mode = 'dashboard';
    service.saveAccount(account(origin + '/v1', { billing: 'dashboard' }));
    expect(await service.readBilling('account-a')).toMatchObject({ status: 'available', scope: 'account', used: [{ amount: 12.34, currency: null }] });
    mode = 'missing';
    expect(await service.readBilling('account-a', undefined, { refresh: true })).toMatchObject({ status: 'unsupported', reason: 'unsupported-source', httpStatus: 404 });
    mode = 'denied';
    expect(await service.readBilling('account-a')).toMatchObject({ status: 'unavailable', reason: 'unauthorized', httpStatus: 401 });
  });

  test.each(['/api/status', '/api/usage/token/'])('does not switch billing contracts when %s returns HTML', async invalidPath => {
    const { service } = await setup();
    const paths: string[] = [];
    const origin = server(request => {
      const path = new URL(request.url).pathname;
      paths.push(path);
      if (path === invalidPath) return new Response('<html>Gateway landing page</html>', { status: 200, headers: { 'content-type': 'text/html' } });
      if (path === '/api/status') return Response.json(fixture.gatewayStatus);
      if (path === '/api/usage/token/') return Response.json(fixture.gatewayUsage);
      expect(request.headers.get('authorization')).toBe('Bearer synthetic-account-a');
      return Response.json(fixture.dashboard);
    });
    service.saveAccount(account(`${origin}/v1`, { billing: 'gateway' }));
    const result = await service.readBilling('account-a');
    expect(result).toMatchObject({ status: 'unavailable', reason: 'invalid-data', scope: 'apiKey', failedAt: invalidPath });
    expect(result.remaining).toBeUndefined();
    expect(paths).toEqual(invalidPath === '/api/status' ? ['/api/status'] : ['/api/status', '/api/usage/token/']);
  });

  test('cancelling the anonymous status read prevents the token request', async () => {
    const { service } = await setup();
    const cancellation = new AbortController();
    const paths: string[] = [];
    const origin = server(request => {
      paths.push(new URL(request.url).pathname);
      cancellation.abort();
      return new Response('<html>Gateway landing page</html>', { status: 200 });
    });
    service.saveAccount(account(`${origin}/v1`, { billing: 'gateway' }));
    expect(await service.readBilling('account-a', cancellation.signal)).toMatchObject({ status: 'unavailable', reason: 'cancelled' });
    expect(paths).toEqual(['/api/status']);
  });

  test('editing a selected account aborts the old read; its late successful response is not a current balance', async () => {
    const { ctx, directory } = await setup();
    const admitted = Promise.withResolvers<AbortSignal>(), delayed = Promise.withResolvers<Response>();
    const controlled = new plugin.AccountCost(ctx, { hostId: 'host-a', statePath: join(directory, 'edited.json') }, (_url, init) => {
      admitted.resolve(init.signal!); return delayed.promise;
    });
    cleanups.push(() => controlled.close());
    controlled.saveAccount(account('https://api.deepseek.com/v1'));
    const result = controlled.readBilling('account-a');
    const network = await admitted.promise;
    controlled.saveAccount(account('https://api.deepseek.com/v1', { billing: 'none' }));
    expect(network.aborted).toBe(true);
    delayed.resolve(Response.json(fixture.deepseek));
    const previous = await result;
    expect(previous).toMatchObject({ status: 'unavailable', reason: 'account-changed' });
    expect(previous.remaining).toBeUndefined();
    expect(await controlled.readBilling('account-a')).toMatchObject({ status: 'unsupported', reason: 'disabled' });
  });

  test('unsupported, disabled and tenant subpath accounts are rejected before credential resolution', async () => {
    const { service } = await setup();
    const lookup = spyOn(LocalCredentialProvider.prototype, 'resolve');
    try {
      for (const [url, mode, reason] of [
        ['https://api.deepseek.com.invalid/v1', 'auto', 'unsupported-source'],
        ['https://api.deepseek.com/private', 'auto', 'unsupported-source'],
        ['https://gateway.invalid/two-tenants/a/v1', 'gateway', 'unsupported-source'],
        ['https://api.deepseek.com/v1', 'none', 'disabled'],
      ] as const) {
        service.saveAccount(account(url, { billing: mode }));
        expect(await service.readBilling('account-a')).toMatchObject({ status: 'unsupported', reason });
      }
      expect(lookup).not.toHaveBeenCalled();
    } finally { lookup.mockRestore(); }
  });
});

describe('recorded request cost, not account balance', () => {
  test('does not call unsupported billing and calculates cached-token estimate independently of reported amount', async () => {
    const { service } = await setup();
    const origin = server(() => { throw new Error('Unsupported billing must not send credentials'); });
    service.saveAccount(account(`${origin}/v1`));
    expect((await service.readBilling('account-a')).status).toBe('unsupported');
    const row = service.recordProviderUsage(scope, 'account-a', 'model-a', 'request-1', fixture.usage);
    expect(row.usage).toEqual({ inputTokens: 600, outputTokens: 200, cacheReadTokens: 400, cacheWriteTokens: 0 });
    expect(row.reported).toEqual({ amount: 0.05, currency: 'USD' });
    expect(row.estimate.status).toBe('priced');
    expect(row.estimate.amount).toBeCloseTo(fixture.expectedEstimate, 12);
    service.recordProviderUsage(scope, 'account-a', 'model-a', 'request-1', fixture.usage);
    expect(service.summary(scope)).toMatchObject({ requests: 1, reported: { USD: { amount: 0.05, requests: 1 } }, estimated: { USD: { amount: fixture.expectedEstimate, requests: 1 } } });
    expect(service.summary(scope).charged).toEqual({ USD: { amount: 0.05, reportedRequests: 1, estimatedRequests: 0 } });
    expect(() => service.recordProviderUsage(scope, 'account-a', 'model-a', 'request-1', { ...fixture.usage, cost: 1 })).toThrow('conflicting request');
    expect(service.summary({ ...scope, workspaceId: 'different' }).requests).toBe(0);
  });

  test('preserves unknown counts/prices, explicit zero, distinct currencies and unknown reported currency', async () => {
    const { service } = await setup();
    service.saveAccount(account('https://gateway.example/v1'));
    const unknown = service.recordProviderUsage(scope, 'account-a', 'unknown-model', 'unknown', { cost: 0.02, prompt_tokens: 10 });
    expect(unknown.reported).toEqual({ amount: 0.02, currency: null });
    expect(unknown.estimate.amount).toBeNull();
    expect(unknown.estimate.missingDimensions).toContain('outputTokens');
    const missingCache = service.recordProviderUsage(scope, 'account-a', 'model-a', 'cache-unknown', { prompt_tokens: 100, completion_tokens: 20 });
    expect(missingCache.estimate.amount).toBeNull();
    expect(missingCache.estimate.missingDimensions).toContain('cacheReadTokens');
    const zero = service.recordProviderUsage(scope, 'account-a', 'model-a', 'zero', { prompt_tokens: 0, completion_tokens: 0, prompt_cache_hit_tokens: 0, cost: 0, currency: 'CNY' });
    expect(zero.estimate.amount).toBe(0);
    expect(zero.reported).toEqual({ amount: 0, currency: 'CNY' });
    const partial = service.recordRequest(scope, { id: 'cache-write', accountId: 'account-a', model: 'model-a', usage: { inputTokens: 100, outputTokens: 5, cacheReadTokens: 0, cacheWriteTokens: 50 }, partial: true });
    expect(partial.estimate.status).toBe('partial');
    expect(partial.estimate.missingPrices).toEqual(['cachedWrite']);
    expect(partial.estimate.amount).toBeNull();
    service.recordProviderUsage(scope, 'account-a', 'model-a', 'usd', fixture.usage);
    expect(Object.keys(service.summary(scope).reported).sort()).toEqual(['CNY', 'USD']);
    expect(service.summary(scope).unpricedRequests).toBe(3);
    const view = JSON.stringify(costView(service.summary(scope)));
    expect(view).toContain('Unknown is not zero');
    expect(view).not.toContain('GXDE_FIXTURE_A');
    expect(view).not.toContain('gateway.example');
    expect(view).not.toContain('account-a');
  });
});

describe('native events and session ownership', () => {
  test('a partial settlement needs a dispatch and keeps its captured tariff across account edits and restart', async () => {
    const { ctx, service, config, fiber } = await setup();
    service.saveAccount(account('https://a.example/v1'));
    service.saveAccount(account('https://b.example/v1', { id: 'account-b', credentialRef: 'GXDE_FIXTURE_B', nativeProvider: 'native-account-b' }));
    service.saveRoute(scope, 'account-b', 'new-ui-model');
    const sessionFiber = await ctx.plugin(SessionStore);
    cleanups.push(() => sessionFiber.dispose());
    const session = ctx.sessions.create(SessionId(scope.sessionId));
    const stream = [{ type: 'chunk' as const, time: 100, chunk: { type: 'usage' as const, usage: { inputTokens: 600, outputTokens: 200, cacheReadTokens: 400, cacheWriteTokens: 0 } } }];
    session.append('assistant/attempt', { turn: 0, step: 0, stream });
    expect(service.listRequests(scope)).toEqual([]);
    // Unit coverage of partial-attempt settlement; native-usage.test.ts supplies the actual inference path.
    service.captureDispatch(markAgentLoopRequest({ sessionId: session.id, provider: 'native-account-a', model: 'model-a', messages: [] }));
    service.saveAccount(account('https://a.example/v1', { models: [{ id: 'model-a', pricing: { ...fixture.tariff, input: 20, output: 80, cachedRead: 5 } }] }));
    const event = session.append('assistant/attempt', { turn: 1, step: 0, stream });
    expect(service.listRequests(scope)[0]).toMatchObject({ accountId: 'account-a', native: { provider: 'native-account-a', seq: event.seq, eventType: 'assistant/attempt' } });
    expect(service.summary(scope)).toMatchObject({ requests: 1, partialRequests: 1, unknownReportedRequests: 1, estimated: { USD: { amount: fixture.expectedEstimate } } });
    service.observe(session, event);
    expect(service.summary(scope).requests).toBe(1);
    await expect(service.applyRoute(scope)).rejects.toThrow('native session routing unavailable');
    expect(() => service.saveRoute({ ...scope, workspaceId: 'other' }, 'account-a', 'model-a')).toThrow('another scope');
    expect(() => service.getRoute({ ...scope, hostId: 'host-b' })).toThrow('host scope mismatch');
    service.recordProviderUsage(scope, 'account-a', 'unknown-model', 'unknown-unit', { cost: 0.05, prompt_tokens: 50 });
    await fiber.dispose();
    const next = await ctx.plugin(plugin, config);
    cleanups.push(() => next.dispose());
    expect(ctx.get('gxdeAccountCost')!.summary(scope)).toMatchObject({
      requests: 2, unknownReportedRequests: 2, unpricedRequests: 1,
      estimated: { USD: { amount: fixture.expectedEstimate, requests: 1 } },
    });
  });

  test('rejects corrupt persistence instead of silently dropping accounts', async () => {
    const { ctx, config, fiber } = await setup();
    await fiber.dispose();
    writeFileSync(config.statePath, '{broken', { mode: 0o600 });
    await expect(Promise.resolve(ctx.plugin(plugin, config))).rejects.toThrow('cannot load account state');
  });
});
