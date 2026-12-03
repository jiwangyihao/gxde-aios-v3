import { randomUUID } from 'node:crypto';
import type { Context } from '@deepseek-ai/cordis';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import type { SessionSelectModelValue } from '@deepseek-ai/dsh-api-session-controller';
import { isAgentLoopRequest, type GenerateOptions } from '@deepseek-ai/dsh-llm';
import type {} from '@deepseek-ai/dsh-workspace';
import type { Session, SessionEvent } from '@deepseek-ai/dsh-session';
import { SessionId } from '@deepseek-ai/dsh-session/types';
import { dshHomePath } from '@deepseek-ai/dsh-home-paths';
import { resolveHostId } from '@gxde-aios/plugin-kit/host';
import { chargeFor, nativeUsage, normalizeUsage, object, providerUsage, reportedCurrency, usageDimensions } from './accounting.js';
import { catalogOrigin, estimateAt, requestTime } from './catalog.js';
import { NativeCatalogScope, type EndpointEvidence } from './native-catalog.js';
import { registerReceiptProvider } from './reported-provider.js';
import { discover, type Transport } from './providers.js';
import { readWindow, writeWindow } from './model-window.js';
import { mountSamplingPolicy } from './sampling-policy.js';
import { BalanceSnapshots } from './balance-cache.js';
import { billingFailure, billingTarget } from './balance-query.js';
import { BillingError, checkSignal, untilAbort } from 'gxde-plugin-balance/reader';
import { accountValue, modelValue, scopeKey, scopeValue, Store, text } from './store.js';
import { mountPanel } from './panel.js';
import type { Account, Billing, BillingReadOptions, Estimate, ModelCatalogPreview, Money, NativeSettlement, RequestRecord, Route, Scope, Usage } from './types.js';

export type * from './types.js';
export { chargeFor, estimate, providerUsage } from './accounting.js';
export const name = 'gxde-plugin-account-cost';
export const inject = ['credentials'];

export interface Config {
  /** Host-owned identity and private local file, never taken from a panel selection. */
  hostId?: string;
  statePath?: string;
  timeoutMs?: number;
  /** Explicit OpenAI Chat Completions routes owned by this plugin. Existing provider routes are never intercepted. */
  receiptProviders?: string[];
}

export interface RequestInput {
  id: string;
  accountId: string;
  model: string;
  usage: Usage;
  /** Instant of the actual request, not when a receipt was imported. Undated receipts cannot use dated catalogs. */
  requestedAt?: number;
  partial?: boolean;
  /** Explicit provider amount, not a tariff multiplication. */
  reported?: Money | null;
}

export interface TokenTally {
  /** Sum of known counts only. Null if no observation; never substitute zero for absence. */
  knownSubtotal: number | null;
  knownRequests: number;
  unknownRequests: number;
}

export interface Summary {
  requests: number;
  partialRequests: number;
  /** totalTokens and reasoningTokens are diagnostic; never add them to the disjoint tariff buckets. */
  tokens: Record<keyof Usage, TokenTally>;
  reported: Record<string, { amount: number; requests: number }>;
  estimated: Record<string, { amount: number; requests: number }>;
  unknownReportedRequests: number;
  unpricedRequests: number;
  /** One selected charge per request: valid reported first, else fully priced estimate, never both. */
  charged: Record<string, { amount: number; reportedRequests: number; estimatedRequests: number }>;
  unknownChargeRequests: number;
}

declare module '@deepseek-ai/cordis' {
  interface Context { gxdeAccountCost: AccountCost; }
}

interface Dispatch {
  scope: Scope;
  account: Account;
  provider: string;
  model: string;
  requestedAt: number;
  endpoint?: EndpointEvidence;
  receipt?: { ticket: string; money: Money };
  /** Next session log position when the real actor started this call. */
  fromSeq: number;
}

/** Trusted in-process service; uses the existing session ledger and never exposes credentials. */
export class AccountCost {
  readonly #store: Store;
  readonly #lifetime = new AbortController();
  readonly #timeout: number;
  readonly #balances: BalanceSnapshots;
  readonly #listeners = new Set<() => void>();
  readonly #receiptProviders?: ReadonlySet<string>;
  // Read indexes over the existing durable rows; neither is a second billing store.
  readonly #ledgers = new Map<string, Map<string, RequestRecord>>();
  readonly #settled = new Map<string, Map<string, RequestRecord>>();
  readonly #dispatch = new WeakMap<Session, Dispatch>();
  readonly #owners = new WeakMap<SessionEvent, string>();
  #closed = false;
  readonly hostId: string;

  constructor(private readonly ctx: Context, config: Config = {}, private readonly transport: Transport = (url, init) => fetch(url, init)) {
    this.hostId = text(resolveHostId(config.hostId), 'host id');
    this.#timeout = config.timeoutMs ?? 15_000;
    if (!Number.isSafeInteger(this.#timeout) || this.#timeout <= 0) throw new Error('account-cost: invalid timeout');
    this.#balances = new BalanceSnapshots(this.transport, this.#lifetime.signal, this.#timeout);
    this.#store = new Store(config.statePath ?? dshHomePath('gxde', 'account-cost', 'accounts.json'));
    for (const row of this.#store.state.requests) this.#index(row);
    const endpoints = new NativeCatalogScope();
    ctx.on('llm/stream', (request, next) => endpoints.stream(this.captureDispatch(request), next));
    ctx.on('llm-pi-ai/request-headers', (route, _headers, next) => { endpoints.observe(route); return next(); });
    if (config.receiptProviders !== undefined) {
      if (!Array.isArray(config.receiptProviders)) throw new TypeError('account-cost: receiptProviders must be a list of provider routes');
      const routes = new Set(config.receiptProviders.map(id => text(id, 'receipt provider')));
      if (routes.size !== config.receiptProviders.length) throw new Error('account-cost: duplicate receipt provider');
      this.#receiptProviders = routes;
      if (routes.size) ctx.inject(['llm'], child => {
        for (const provider of routes) registerReceiptProvider(child, provider,
          () => this.#store.state.accounts.find(a => a.nativeProvider === provider && a.protocol === 'openai'),
          (request, account) => this.#beginReceipt(request, account, endpoints.match(request)));
      });
    }
  }

  close(): void {
    this.#closed = true;
    this.#lifetime.abort();
    this.#listeners.clear();
  }

  onChange(callback: () => void): () => void {
    this.#listeners.add(callback);
    return () => { this.#listeners.delete(callback); };
  }

  #index(row: RequestRecord): void {
    if (row.scope.hostId !== this.hostId) return;
    const key = scopeKey(row.scope);
    let ledger = this.#ledgers.get(key);
    if (!ledger) this.#ledgers.set(key, ledger = new Map());
    ledger.set(row.id, row);
    if (row.usageSource === 'native-normalized' && /^native:\d+$/.test(row.id)) {
      let settled = this.#settled.get(row.scope.sessionId);
      if (!settled) this.#settled.set(row.scope.sessionId, settled = new Map());
      settled.set(row.id, row);
    }
  }

  #commit(state: Store['state'], added?: RequestRecord): void {
    this.#open();
    this.#store.save(state);
    if (added) this.#index(added);
    for (const listener of this.#listeners) {
      try { listener(); } catch { /* A view observer cannot roll back an already durable mutation. */ }
    }
  }

  #open(): void {
    if (this.#closed) throw new Error('account-cost: service disposed');
  }

  #scope(scope: Scope): Scope {
    this.#open();
    const accepted = scopeValue(scope);
    if (accepted.hostId !== this.hostId) throw new Error('account-cost: host scope mismatch');
    return accepted;
  }

  #account(id: string): Account {
    this.#open();
    const account = this.#store.state.accounts.find(account => account.id === id);
    if (!account) throw new Error('account-cost: account not found');
    return account;
  }

  listAccounts(): Account[] {
    this.#open();
    return structuredClone(this.#store.state.accounts);
  }

  /** Local JSON export of account configuration, without profile credential references or native adapter bindings. */
  exportAccounts(): string {
    this.#open();
    return JSON.stringify(this.#store.state.accounts.map(({ id, name, providerId, protocol, baseUrl, billing, models }) =>
      ({ id, name, providerId, protocol, baseUrl, billing, models })));
  }

  /** Read the exact bound adapter and the account catalog separately. Does not save or dispatch a prompt. */
  readModelWindow(accountId: string, model: string, signal?: AbortSignal) {
    return readWindow(this.ctx, this.#account(accountId), model, signal);
  }

  /** Edit only the adapter owner's native settings at the revision read by this caller. Null clears. */
  async setModelWindow(accountId: string, model: string, tokens: number | null, expectedRevision: number) {
    const account = this.#account(accountId);
    await writeWindow(this.ctx, account, model, tokens, expectedRevision);
    if (this.#account(accountId) !== account) throw new Error('account-cost: account changed during window edit');
    return readWindow(this.ctx, account, model);
  }

  saveAccount(input: Account): Account {
    this.#open();
    const account = accountValue(input);
    if (account.nativeProvider && this.#receiptProviders?.has(account.nativeProvider) && account.protocol !== 'openai') {
      throw new Error('account-cost: receipt provider requires an OpenAI-compatible account');
    }
    const current = this.#store.state;
    if (account.nativeProvider && current.accounts.some(item => item.id !== account.id && item.nativeProvider === account.nativeProvider)) {
      throw new Error('account-cost: native route cannot identify two accounts');
    }
    // Replace the row by ID in its existing slot; editing one of two equal labels must not move the other.
    const index = current.accounts.findIndex(item => item.id === account.id);
    const accounts = current.accounts.slice();
    const replaced = accounts[index];
    if (replaced) accounts[index] = account;
    else accounts.push(account);
    this.#commit({ ...current, accounts });
    if (replaced) this.#balances.forget(replaced);
    if (replaced?.nativeProvider !== account.nativeProvider) this.#catalogChanged(replaced?.nativeProvider);
    this.#catalogChanged(account.nativeProvider);
    return structuredClone(account);
  }

  deleteAccount(id: string): void {
    const removed = this.#account(id);
    const current = this.#store.state;
    this.#commit({ ...current, accounts: current.accounts.filter(account => account.id !== id), routes: current.routes.filter(route => route.accountId !== id) });
    this.#balances.forget(removed);
    this.#catalogChanged(removed.nativeProvider);
    // Credential references may be shared with other native plugins; never delete host secrets here.
  }

  #catalogChanged(provider?: string): void {
    if (provider && this.#receiptProviders?.has(provider)) this.ctx.emit('llm/models-updated', provider);
  }

  async #operation<T>(account: Account, operation: (key: string, signal: AbortSignal) => Promise<T>, signal?: AbortSignal): Promise<T> {
    this.#open();
    const lifetime = AbortSignal.any([this.#lifetime.signal, AbortSignal.timeout(this.#timeout), ...(signal ? [signal] : [])]);
    checkSignal(lifetime);
    const resolve = Promise.resolve().then(() => {
      checkSignal(lifetime);
      return this.ctx.credentials.resolve(credentialRef(account.credentialRef));
    });
    const hit = await untilAbort(resolve, lifetime).catch(() => { checkSignal(lifetime); throw new BillingError('credential-unavailable'); });
    checkSignal(lifetime);
    if (!this.#store.state.accounts.includes(account)) throw new BillingError('account-changed');
    const key = hit?.value.trim();
    if (!key || /[^\x21-\x7e]/.test(key)) throw new BillingError('credential-unavailable');
    return operation(key, lifetime);
  }

  async discoverModels(id: string, signal?: AbortSignal): Promise<Account['models']> {
    const account = this.#account(id);
    return this.#operation(account, (key, lifetime) => discover(account, key, this.transport, lifetime), signal);
  }

  /** Fetch once without writing. The editable selection is bound to this account generation, not its display name. */
  async previewModelCatalog(id: string, signal?: AbortSignal): Promise<ModelCatalogPreview> {
    const captured = this.#account(id);
    const models = await this.discoverModels(id, signal);
    const assertCurrent = () => {
      if (this.#account(id) !== captured) throw new Error('account-cost: account changed since catalog preview');
    };
    assertCurrent();
    const choices = new Map(captured.models.map(model => [model.id, model]));
    for (let i = 0; i < models.length; i++) {
      const found = models[i], saved = choices.get(found.id);
      // Omitted capability limits remain unknown. Only local tariffs and a saved description survive omission.
      if (saved) models[i] = modelValue({ ...found, pricing: saved.pricing, priceDescription: found.priceDescription ?? saved.priceDescription });
      choices.set(found.id, models[i]);
    }
    return {
      get models() { return structuredClone(models); },
      save: modelIds => {
        assertCurrent();
        if (modelIds === undefined && !models.length && captured.models.length) {
          throw new Error('account-cost: empty model catalog; existing models preserved');
        }
        const selected = modelIds === undefined ? models : modelIds.map(modelId => {
          const row = choices.get(modelId);
          if (!row) throw new Error('account-cost: selected model not in this account catalog preview');
          return row;
        });
        return this.saveAccount({ ...captured, models: selected });
      },
    };
  }

  /** Explicit adoption of the whole provider listing, using the same save as a selective editor. */
  async refreshModels(id: string, signal?: AbortSignal): Promise<Account> {
    return (await this.previewModelCatalog(id, signal)).save();
  }

  /** Explicit account-level query. Never probe for a contract or publish these balances into a session ledger. */
  async readBilling(id: string, signal?: AbortSignal, options: BillingReadOptions = {}): Promise<Billing> {
    const account = this.#account(id), target = billingTarget(account);
    if (!target.source) return billingFailure(target, new BillingError(account.billing === 'none' ? 'disabled' : 'unsupported-source'));
    const selected = { ...target, source: target.source };
    if (options.refresh === true) this.#balances.expire(account);
    try {
      const result = await this.#operation(account, (key, lifetime) => this.#balances.read(account, selected, key, lifetime), signal);
      if (!this.#store.state.accounts.includes(account)) throw new BillingError('account-changed');
      return result;
    } catch (e) {
      if (!(e instanceof BillingError)) throw e;
      if (e.reason === 'credential-unavailable') this.#balances.forget(account, e.reason);
      return billingFailure(target, e);
    }
  }

  /** Persist a local selection; this method makes no claim that the native engine changed. */
  saveRoute(scope: Scope, accountId: string, model: string): Route {
    const route: Route = { scope: this.#scope(scope), accountId: this.#account(accountId).id, model: text(model, 'model id') };
    const key = scopeKey(route.scope);
    // A native session has one route; ambiguous host/workspace aliases cannot own it twice.
    if (this.#store.state.routes.some(item => item.scope.hostId === route.scope.hostId && item.scope.sessionId === route.scope.sessionId && scopeKey(item.scope) !== key)) throw new Error('account-cost: session already belongs to another scope');
    this.#commit({ ...this.#store.state, routes: [...this.#store.state.routes.filter(item => scopeKey(item.scope) !== key), route] });
    return structuredClone(route);
  }

  getRoute(scope: Scope): Route | undefined {
    const key = scopeKey(this.#scope(scope));
    const route = this.#store.state.routes.find(item => scopeKey(item.scope) === key);
    return route ? structuredClone(route) : undefined;
  }

  /**
   * Calls the installed DSH 0.2.2-rc.1 SessionController.selectModel, also used by
   * native session/selectModel. DSH owns provider adapters, validation and log persistence.
   * An explicit effort must be advertised for this exact route and model. Omit it for the adapter default.
   * Its existing API also saves the next-session default in the background.
   */
  async applyRoute(scope: Scope, reasoningEffort?: string): Promise<SessionSelectModelValue> {
    const route = this.getRoute(scope);
    if (!route) throw new Error('account-cost: session route not selected');
    const account = this.#account(route.accountId);
    if (!account.nativeProvider) throw new Error('account-cost: account has no native provider binding');
    const native = this.ctx.get('sessionController');
    if (!native) throw new Error('account-cost: native session routing unavailable');
    return native.selectModel({ sessionId: SessionId(route.scope.sessionId), provider: account.nativeProvider, model: route.model,
      ...(reasoningEffort === undefined ? {} : { reasoningEffort }) });
  }

  /** Read-only local quote. Does not resolve credentials, discover a model, send a request or touch a ledger. */
  estimateRequest(accountId: string, model: string, usage: Usage, requestedAt: number): Estimate {
    return estimateAt(this.#account(accountId), text(model, 'model id'), normalizeUsage(usage), requestTime(requestedAt));
  }

  recordRequest(scope: Scope, input: RequestInput): RequestRecord {
    return structuredClone(this.#record(this.#scope(scope), this.#account(input.accountId), input));
  }

  #record(scope: Scope, account: Account, input: Omit<RequestInput, 'accountId'>,
      native?: { settlement: NativeSettlement; endpointVerified: boolean }): RequestRecord {
    const id = text(input.id, 'request id'), model = text(input.model, 'model id');
    if (!native && /^native:\d+$/.test(id)) throw new Error('account-cost: native settlement ids are reserved');
    let reported: Money | null = null;
    if (input.reported != null) {
      if (!Number.isFinite(input.reported.amount) || input.reported.amount < 0) throw new Error('account-cost: invalid reported cost');
      reported = { amount: input.reported.amount, currency: reportedCurrency(input.reported.currency) };
    }
    const usage = native ? input.usage : normalizeUsage(input.usage);
    const usageSource = native ? 'native-normalized' : 'provider';
    const requestedAt = input.requestedAt === undefined ? undefined : requestTime(input.requestedAt);
    const partial = input.partial ?? false;
    const previous = this.#ledgers.get(scopeKey(scope))?.get(id);
    if (previous) {
      if (previous.accountId !== account.id || previous.model !== model || previous.partial !== partial || previous.usageSource !== usageSource ||
          (requestedAt !== undefined && requestedAt !== previous.requestedAt) ||
          previous.reported?.amount !== reported?.amount || previous.reported?.currency !== reported?.currency ||
          usageDimensions.some(key => previous.usage[key] !== usage[key])) throw new Error('account-cost: conflicting request identity');
      return previous;
    }
    const record: RequestRecord = { id, scope, accountId: account.id, model, usage, usageSource, partial, reported,
      ...(requestedAt === undefined ? {} : { requestedAt }),
      estimate: estimateAt(account, model, usage, requestedAt, native?.endpointVerified),
      ...(native ? { native: native.settlement } : {}) };
    this.#commit({ ...this.#store.state, requests: [...this.#store.state.requests, record] }, record);
    return record;
  }

  /** Trusted raw-receipt consumer, not a substitute for evidence from a stock DSH response. */
  recordProviderUsage(scope: Scope, accountId: string, model: string, requestId: string, payload: unknown, partial = false, requestedAt?: number): RequestRecord {
    const account = this.#account(accountId);
    const { usage, reported } = providerUsage(account, payload);
    return structuredClone(this.#record(this.#scope(scope), account, { id: requestId, model, usage, reported, partial, requestedAt }));
  }

  #sessionScope(session: Session): Scope | undefined {
    const registry = this.ctx.get('workspaceRegistry');
    if (!registry) return this.#store.state.routes.find(r => r.scope.hostId === this.hostId && r.scope.sessionId === session.id)?.scope;
    // A native selection need not have gone through saveRoute. Use actual membership, never cwd or a UI tab.
    let workspaceId: string | null = null;
    for (const ws of registry.list()) if (ws.sessionIds.includes(session.id)) {
      if (workspaceId !== null) return undefined; // ambiguous ownership is not a billable scope
      workspaceId = ws.id;
    }
    return { hostId:this.hostId, workspaceId, sessionId:session.id };
  }

  /** At the native waterfall, capture only the identity/rate binding, not the prompt or raw transport. */
  captureDispatch(request: GenerateOptions): EndpointEvidence | undefined {
    if (this.#closed || !request.sessionId || request.purpose !== undefined || !isAgentLoopRequest(request)) return;
    const session = this.ctx.get('sessions')?.get(request.sessionId);
    if (!session) return;
    this.#dispatch.delete(session);
    const account = this.#store.state.accounts.find(a => a.nativeProvider === request.provider);
    if (!account) return; // A provider label or a model name alone does not identify a GXDE account.
    const scope = this.#sessionScope(session);
    if (!scope) return;
    const { provider, model } = request;
    const origin = account.models.find(entry => entry.id === model)?.pricing ? undefined : catalogOrigin(account.protocol, account.baseUrl);
    const accountBaseUrl = account.protocol === 'gemini' ? account.baseUrl : undefined;
    const endpoint = accountBaseUrl || origin || this.#receiptProviders?.has(provider)
      ? { sessionId: session.id, provider, model, protocol: account.protocol, origin, accountBaseUrl } : undefined;
    this.#dispatch.set(session, { scope, account, provider, model, fromSeq: session.seq, requestedAt: Date.now(), endpoint });
    return endpoint;
  }

  /** Only the adapter inside this exact agent-loop invocation can mint a receipt for its eventual successful finish. */
  #beginReceipt(request: GenerateOptions, account: Account, binding?: EndpointEvidence): ((money: Money) => string | undefined) | undefined {
    if (!binding || !request.sessionId) return;
    const session = this.ctx.get('sessions')?.get(request.sessionId);
    const call = session && this.#dispatch.get(session);
    if (!session || !call || call.endpoint !== binding || call.account !== account) return;
    return money => {
      if (this.#closed || request.signal?.aborted || this.#dispatch.get(session) !== call || call.receipt) return;
      const ticket = randomUUID();
      call.receipt = { ticket, money };
      return ticket;
    };
  }

  /** A settlement is one model attempt, not necessarily one prompt. Re-delivery carries no new charge. */
  observe(session: Session, event: SessionEvent): void {
    if (this.#closed || (event.type !== 'assistant/message' && event.type !== 'assistant/attempt')) return;
    if (!session.isOwnSeq(event.seq)) return;
    const owner = this.#owners.get(event);
    if (owner !== undefined && owner !== session.id) return;
    const id = 'native:' + event.seq;
    if (this.#settled.get(session.id)?.has(id)) return; // durable even after model/price/route changes or cold reopen
    const call = this.#dispatch.get(session);
    if (!call || event.seq < call.fromSeq) return; // never guess the current header for a historical/foreign attempt
    let reported: Money | undefined;
    if (event.type === 'assistant/message') {
      const source = event.data.message.source;
      if (source.provider !== call.provider || source.model !== call.model) return;
      if (call.receipt && !event.data.interrupted && object(object(source.replayState).response).gxdeChargeTicket === call.receipt.ticket) {
        reported = call.receipt.money;
      }
    }
    if (call.endpoint?.accountBaseUrl !== undefined && call.endpoint.verified !== true) {
      // Keep the native event, but do not assign it to an account whose endpoint was not confirmed.
      this.#dispatch.delete(session);
      return;
    }
    let raw = event.type === 'assistant/message' ? event.data.usage : undefined;
    if (raw === undefined) {
      for (let i = event.data.stream.length - 1; i >= 0; i--) {
        const row = event.data.stream[i];
        if (row.type === 'chunk' && row.chunk.type === 'usage') { raw = row.chunk.usage; break; }
      }
    }
    const { usage, unverifiedZeroDimensions } = nativeUsage(raw);
    const native: NativeSettlement = {
      provider: call.provider, seq: event.seq, turn: event.data.turn, step: event.data.step, eventType: event.type,
      ...(reported && { reportedSource: { field: 'usage.cost' as const, baseUrl: call.account.baseUrl } }),
      ...(unverifiedZeroDimensions.length ? { unverifiedZeroDimensions } : {}),
    };
    // Stock TokenUsage carries no money. Without a matching live provider receipt, reported remains null.
    this.#record(call.scope, call.account, {
      id, model: call.model, usage, reported, requestedAt: call.requestedAt, partial: event.type === 'assistant/attempt' || event.data.interrupted === true,
    }, { settlement: native, endpointVerified: call.endpoint?.verified === true });
    this.#owners.set(event, session.id);
    if (this.#dispatch.get(session) === call) this.#dispatch.delete(session);
  }

  /** Detached, ordered receipts scoped to one host/workspace/session; never include account credentials. */
  listRequests(scope: Scope): RequestRecord[] {
    const ledger = this.#ledgers.get(scopeKey(this.#scope(scope)));
    return ledger ? Array.from(ledger.values(), row => structuredClone(row)) : [];
  }

  summary(scope: Scope): Summary {
    const ledger = this.#ledgers.get(scopeKey(this.#scope(scope)));
    const tokens = Object.fromEntries(usageDimensions.map((key): [keyof Usage, TokenTally] =>
      [key, { knownSubtotal: null, knownRequests: 0, unknownRequests: 0 }])) as Summary['tokens'];
    const result: Summary = { requests: ledger?.size ?? 0, partialRequests: 0, tokens, reported: {}, estimated: {},
      unknownReportedRequests: 0, unpricedRequests: 0, charged: {}, unknownChargeRequests: 0 };
    if (!ledger) return result;
    for (const record of ledger.values()) {
      if (record.partial) result.partialRequests++;
      for (const key of usageDimensions) {
        const tally = tokens[key], count = record.usage[key];
        // A v1 row may still contain the adapter's mandatory zero; preserve the row but don't certify its wire origin.
        if (count === undefined || (count === 0 && !record.native && record.usageSource === 'native-normalized' &&
            (key === 'inputTokens' || key === 'outputTokens' || key === 'totalTokens'))) {
          tally.unknownRequests++;
          continue;
        }
        const sum = (tally.knownSubtotal ?? 0) + count;
        if (!Number.isSafeInteger(sum)) throw new Error('account-cost: token aggregate exceeds safe integer range');
        tally.knownSubtotal = sum;
        tally.knownRequests++;
      }
      const reportUnit = reportedCurrency(record.reported?.currency);
      if (record.reported && reportUnit) {
        const total = result.reported[reportUnit] ??= { amount: 0, requests: 0 };
        total.amount += record.reported.amount; total.requests++;
      } else result.unknownReportedRequests++;
      if (record.estimate.amount !== null && record.estimate.currency) {
        const total = result.estimated[record.estimate.currency] ??= { amount:0, requests:0 };
        total.amount += record.estimate.amount; total.requests++;
      } else result.unpricedRequests++;
      const selected = chargeFor(record);
      if (!selected) { result.unknownChargeRequests++; continue; }
      const total = result.charged[selected.currency] ??= { amount: 0, reportedRequests: 0, estimatedRequests: 0 };
      total.amount += selected.amount;
      if (selected.source === 'reported') total.reportedRequests++; else total.estimatedRequests++;
    }
    return result;
  }

  /** Native panel scopes only name a session. Never combine records from distinct workspace owners. */
  summaryForSession(sessionId: string | undefined): Summary | undefined {
    if (!sessionId) return undefined;
    const saved = this.#store.state.routes.find(r=>r.scope.hostId===this.hostId && r.scope.sessionId===sessionId);
    const live = this.ctx.get('sessions')?.get(SessionId(sessionId));
    if (live) {
      const scope = this.#sessionScope(live);
      return scope && (this.#ledgers.has(scopeKey(scope)) || saved?.scope.workspaceId === scope.workspaceId) ? this.summary(scope) : undefined;
    }
    if (saved) return this.summary(saved.scope);
    const records = this.#settled.get(sessionId);
    if (!records) return undefined;
    let scope: Scope | undefined;
    for (const record of records.values()) {
      if (scope && scope.workspaceId !== record.scope.workspaceId) return undefined;
      scope = record.scope;
    }
    return scope ? this.summary(scope) : undefined;
  }
}

export function apply(ctx: Context, config: Config = {}): void {
  const service = new AccountCost(ctx, config);
  ctx.effect(() => () => service.close());
  ctx.provide('gxdeAccountCost', service);
  mountSamplingPolicy(ctx);
  ctx.on('session/event', (session, event) => service.observe(session, event));
  mountPanel(ctx, service);
}
