import { closeSync, existsSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute } from 'node:path';
import { randomUUID } from 'node:crypto';
import { count, currency, object, usageDimensions } from './accounting.js';
import { requestTime } from './catalog.js';
import type { Account, CatalogSnapshot, Estimate, Model, Money, NativeSettlement, RequestRecord, Route, Scope, State, Tariff, Usage } from './types.js';

export function text(value: unknown, field: string, limit = 512): string {
  if (typeof value !== 'string' || !value.trim() || value.length > limit || /[\x00-\x1f\x7f]/.test(value)) {
    throw new Error(`account-cost: invalid ${field}`);
  }
  return value;
}

function only(raw: Record<string, unknown>, allowed: readonly string[]): void {
  if (Object.keys(raw).some(key => !allowed.includes(key))) throw new Error('account-cost: unsupported configuration field (secrets belong in credentials)');
}

export function modelValue(value: unknown): Model {
  const raw = object(value);
  only(raw, ['id', 'name', 'maxTokens', 'inputModalities', 'contextWindowSize', 'priceDescription', 'pricing']);
  const model: Model = { id: text(raw.id, 'model id') };
  if (raw.name !== undefined) model.name = text(raw.name, 'model name');
  if (raw.maxTokens !== undefined) {
    if (typeof raw.maxTokens !== 'number' || !Number.isSafeInteger(raw.maxTokens) || raw.maxTokens <= 0) throw new Error('account-cost: invalid maximum output tokens');
    model.maxTokens = raw.maxTokens;
  }
  if (raw.inputModalities !== undefined) {
    if (!Array.isArray(raw.inputModalities) || !raw.inputModalities.length || !raw.inputModalities.every(value => value === 'text' || value === 'image')) throw new Error('account-cost: invalid model input modalities');
    model.inputModalities = [...new Set<'text' | 'image'>(raw.inputModalities)];
  }
  if (raw.contextWindowSize !== undefined) {
    if (!Number.isSafeInteger(raw.contextWindowSize) || Number(raw.contextWindowSize) <= 0) throw new Error('account-cost: invalid context window');
    model.contextWindowSize = raw.contextWindowSize as number;
  }
  if (raw.priceDescription !== undefined) {
    const note = raw.priceDescription;
    if (typeof note !== 'string' || !note.trim() || note.length > 4000 || /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/u.test(note)) throw new Error('account-cost: invalid price description');
    model.priceDescription = note;
  }
  if (raw.pricing !== undefined) {
    const input = object(raw.pricing);
    only(input, ['currency', 'source', 'input', 'output', 'cachedRead', 'cachedWrite']);
    const unit = currency(input.currency);
    if (!unit) throw new Error('account-cost: tariff needs an explicit ISO currency');
    const pricing: Tariff = { currency: unit, source: text(input.source, 'tariff source', 4000) };
    for (const field of ['input', 'output', 'cachedRead', 'cachedWrite'] as const) {
      const value = input[field];
      if (value === undefined) continue;
      if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) throw new Error('account-cost: invalid tariff');
      pricing[field] = value;
    }
    model.pricing = pricing;
  }
  return model;
}

function endpointUrl(value: unknown): string {
  const baseUrl = text(value, 'base URL', 2048);
  let url: URL;
  try { url = new URL(baseUrl); } catch { throw new Error('account-cost: invalid base URL'); }
  const loopback = ['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname);
  if ((url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback)) || url.username || url.password || url.search || url.hash) {
    throw new Error('account-cost: endpoint requires HTTPS (or loopback HTTP), without credentials/query/fragment');
  }
  return url.href.replace(/\/+$/, '');
}

export function accountValue(value: unknown): Account {
  const raw = object(value);
  only(raw, ['id', 'name', 'providerId', 'protocol', 'baseUrl', 'credentialRef', 'nativeProvider', 'billing', 'models']);
  if (!['openai', 'anthropic', 'gemini'].includes(String(raw.protocol))) throw new Error('account-cost: unsupported protocol');
  const baseUrl = endpointUrl(raw.baseUrl);
  const ref = text(raw.credentialRef, 'credential reference');
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(ref)) throw new Error('account-cost: invalid credential reference');
  if (!Array.isArray(raw.models)) throw new Error('account-cost: models must be an array');
  const models = raw.models.map(modelValue);
  if (new Set(models.map(model => model.id)).size !== models.length) throw new Error('account-cost: duplicate model');
  const account: Account = {
    id: text(raw.id, 'account id'), name: text(raw.name, 'account name'), providerId: text(raw.providerId, 'provider id'),
    protocol: raw.protocol as Account['protocol'], baseUrl, credentialRef: ref, models,
  };
  if (raw.nativeProvider !== undefined) account.nativeProvider = text(raw.nativeProvider, 'native provider');
  if (raw.billing !== undefined) {
    if (typeof raw.billing !== 'string' || !['auto', 'gateway', 'dashboard', 'none'].includes(raw.billing)) throw new Error('account-cost: invalid billing mode');
    account.billing = raw.billing as Account['billing'];
  }
  return account;
}

export function scopeValue(value: Scope): Scope {
  return { hostId: text(value.hostId, 'host id'), workspaceId: value.workspaceId === null ? null : text(value.workspaceId, 'workspace id'), sessionId: text(value.sessionId, 'session id') };
}

export function scopeKey(value: Scope): string {
  return JSON.stringify([value.hostId, value.workspaceId, value.sessionId]);
}

function storedScope(value: unknown): Scope {
  const raw = object(value);
  return { hostId: text(raw.hostId, 'host id'), workspaceId: raw.workspaceId === null ? null : text(raw.workspaceId, 'workspace id'), sessionId: text(raw.sessionId, 'session id') };
}

function routeValue(value: unknown): Route {
  const raw = object(value);
  return { scope: storedScope(raw.scope), accountId: text(raw.accountId, 'account id'), model: text(raw.model, 'model id') };
}

function storedCurrency(value: unknown): string | null {
  if (value === null) return null;
  const unit = currency(value);
  if (unit === null) throw new Error('account-cost: invalid stored currency');
  return unit;
}

function storedAmount(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) throw new Error('account-cost: invalid stored amount');
  return value;
}

function storedMissing(value: unknown, allowed: readonly string[]): string[] {
  if (!Array.isArray(value)) throw new Error('account-cost: invalid missing accounting dimensions');
  return value.map(item => {
    if (typeof item !== 'string' || !allowed.includes(item)) throw new Error('account-cost: invalid missing accounting dimension');
    return item;
  });
}

/** Validate the stored facts without calling the current resolver, even if an edition has since changed. */
function storedCatalog(value: unknown, at: number | undefined, via: CatalogSnapshot['via']): CatalogSnapshot {
  const raw = object(value);
  only(raw, ['version', 'fromInclusive', 'untilExclusive', 'timeZone', 'band', 'input', 'output', 'cachedRead', 'origin', 'via', 'perTokens', 'scheduleSource']);
  const fromInclusive = requestTime(raw.fromInclusive), untilExclusive = requestTime(raw.untilExclusive);
  const { origin, timeZone, band } = raw;
  if (at === undefined || !(fromInclusive <= at && at < untilExclusive) || raw.via !== via || raw.perTokens !== 1_000_000 ||
      (origin !== 'https://api.mistral.ai' && origin !== 'https://api.deepseek.com') ||
      (timeZone !== 'UTC' && timeZone !== 'Asia/Shanghai') || (band !== 'standard' && band !== 'peak' && band !== 'off-peak')) {
    throw new Error('account-cost: invalid stored catalog snapshot');
  }
  return { version: text(raw.version, 'catalog version'), fromInclusive, untilExclusive, origin, timeZone, band, via,
    ...(raw.scheduleSource === undefined ? {} : { scheduleSource: text(raw.scheduleSource, 'catalog schedule source', 4000) }),
    perTokens: 1_000_000, input: storedAmount(raw.input), output: storedAmount(raw.output), cachedRead: storedAmount(raw.cachedRead) };
}

function storedEstimate(value: unknown, at: number | undefined, usageSource: RequestRecord['usageSource']): Estimate {
  const raw = object(value);
  const status = raw.status;
  if (raw.kind !== 'tariff-estimate' || (status !== 'priced' && status !== 'partial' && status !== 'unpriced')) {
    throw new Error('account-cost: invalid stored estimate');
  }
  const estimate: Estimate = {
    kind: 'tariff-estimate', status, currency: storedCurrency(raw.currency),
    amount: raw.amount === null ? null : storedAmount(raw.amount),
    knownSubtotal: raw.knownSubtotal === null ? null : storedAmount(raw.knownSubtotal),
    missingDimensions: storedMissing(raw.missingDimensions, ['inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheWriteTokens']),
    missingPrices: storedMissing(raw.missingPrices, ['input', 'output', 'cachedRead', 'cachedWrite']),
  };
  if (raw.source !== undefined) estimate.source = text(raw.source, 'tariff source', 4000);
  if (raw.catalog !== undefined) {
    if (!estimate.source || !estimate.currency) throw new Error('account-cost: missing catalog source or currency');
    estimate.catalog = storedCatalog(raw.catalog, at, usageSource === 'provider' ? 'configured-account' : 'adapter-endpoint');
  }
  if (raw.catalogUnavailable !== undefined) {
    const miss = raw.catalogUnavailable;
    if (raw.catalog !== undefined || estimate.status !== 'unpriced' || estimate.currency !== null || estimate.source !== undefined ||
        (miss !== 'non-catalog-endpoint' && miss !== 'endpoint-unverified' && miss !== 'request-time-unknown' && miss !== 'no-covered-rate')) {
      throw new Error('account-cost: invalid stored catalog exclusion');
    }
    estimate.catalogUnavailable = miss;
  }
  if (status === 'priced'
    ? estimate.currency === null || estimate.amount === null || estimate.amount !== estimate.knownSubtotal || estimate.missingDimensions.length > 0 || estimate.missingPrices.length > 0
    : estimate.amount !== null || (status === 'partial' ? estimate.currency === null || estimate.knownSubtotal === null : estimate.knownSubtotal !== null)) {
    throw new Error('account-cost: inconsistent stored estimate');
  }
  return estimate;
}

function storedMoney(value: unknown): Money | null {
  if (value === null) return null;
  const raw = object(value);
  return { amount: storedAmount(raw.amount), currency: storedCurrency(raw.currency) };
}

function storedUsage(value: unknown): Usage {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error('account-cost: invalid stored usage');
  const raw = object(value);
  only(raw, usageDimensions);
  const usage: Usage = {};
  for (const field of usageDimensions) {
    if (raw[field] === undefined) continue;
    const tokens = count(raw[field]);
    if (tokens === undefined) throw new Error('account-cost: invalid stored token count');
    usage[field] = tokens;
  }
  return usage;
}

function storedNative(value: unknown): NativeSettlement {
  const raw = object(value);
  only(raw, ['provider', 'seq', 'turn', 'step', 'eventType', 'unverifiedZeroDimensions', 'reportedSource']);
  const seq = count(raw.seq);
  const turn = count(raw.turn);
  const step = count(raw.step);
  const eventType = raw.eventType;
  if (seq === undefined || turn === undefined || step === undefined || (eventType !== 'assistant/message' && eventType !== 'assistant/attempt')) {
    throw new Error('account-cost: invalid stored native settlement');
  }
  const native: NativeSettlement = { provider: text(raw.provider, 'native provider'), seq, turn, step, eventType };
  if (raw.reportedSource !== undefined) {
    const source = object(raw.reportedSource);
    only(source, ['field', 'baseUrl']);
    if (source.field !== 'usage.cost') throw new Error('account-cost: invalid reported fee source');
    native.reportedSource = { field: 'usage.cost', baseUrl: endpointUrl(source.baseUrl) };
  }
  if (raw.unverifiedZeroDimensions !== undefined) {
    const dimensions = storedMissing(raw.unverifiedZeroDimensions, ['inputTokens', 'outputTokens', 'totalTokens']) as NonNullable<NativeSettlement['unverifiedZeroDimensions']>;
    if (new Set(dimensions).size !== dimensions.length) throw new Error('account-cost: duplicate unverified zero dimension');
    native.unverifiedZeroDimensions = dimensions;
  }
  return native;
}

function restore(value: unknown): State {
  const raw = object(value);
  if (raw.version !== 1 || !Array.isArray(raw.accounts) || !Array.isArray(raw.routes) || !Array.isArray(raw.requests)) throw new Error('account-cost: invalid state');
  const accounts = raw.accounts.map(accountValue);
  if (new Set(accounts.map(account => account.id)).size !== accounts.length) throw new Error('account-cost: duplicate account id');
  const providers = accounts.flatMap(account => account.nativeProvider ? [account.nativeProvider] : []);
  if (new Set(providers).size !== providers.length) throw new Error('account-cost: native route cannot identify two accounts');
  const routes = raw.routes.map(routeValue);
  if (new Set(routes.map(route => JSON.stringify([route.scope.hostId, route.scope.sessionId]))).size !== routes.length || routes.some(route => !accounts.some(account => account.id === route.accountId))) throw new Error('account-cost: invalid stored routes');
  const identities = new Set<string>();
  const nativeIdentities = new Set<string>();
  const requests = raw.requests.map((value): RequestRecord => {
    const row = object(value);
    const usageSource = row.usageSource;
    const partial = row.partial;
    if ((usageSource !== 'provider' && usageSource !== 'native-normalized') || typeof partial !== 'boolean') {
      throw new Error('account-cost: invalid accounting record');
    }
    const requestedAt = row.requestedAt === undefined ? undefined : requestTime(row.requestedAt);
    const record: RequestRecord = {
      id: text(row.id, 'request id'), scope: storedScope(row.scope),
      accountId: text(row.accountId, 'account id'), model: text(row.model, 'model id'),
      ...(requestedAt === undefined ? {} : { requestedAt }),
      usage: storedUsage(row.usage), usageSource, partial,
      reported: storedMoney(row.reported), estimate: storedEstimate(row.estimate, requestedAt, usageSource),
    };
    if (row.native !== undefined) {
      const native = storedNative(row.native);
      if (usageSource !== 'native-normalized' || record.id !== 'native:' + native.seq || (native.eventType === 'assistant/attempt' && !partial)
        || (native.reportedSource && (record.reported === null || partial || native.eventType !== 'assistant/message'))
        || native.unverifiedZeroDimensions?.some(dimension => record.usage[dimension] !== undefined)) {
        throw new Error('account-cost: inconsistent stored native settlement');
      }
      record.native = native;
    }
    const identity = JSON.stringify([record.scope.hostId, record.scope.workspaceId, record.scope.sessionId, record.id]);
    if (identities.has(identity)) throw new Error('account-cost: duplicate request identity');
    identities.add(identity);
    // Older native rows have no provenance object, but their sequence IDs still identify one session event.
    if (usageSource === 'native-normalized' && /^native:\d+$/.test(record.id)) {
      const nativeIdentity = JSON.stringify([record.scope.hostId, record.scope.sessionId, record.id]);
      if (nativeIdentities.has(nativeIdentity)) throw new Error('account-cost: duplicate native request identity');
      nativeIdentities.add(nativeIdentity);
    }
    return record;
  });
  return { version: 1, accounts, routes, requests };
}

/** One writer per configured file. Atomic replacement preserves the previous complete state on crash. */
export class Store {
  state: State;
  constructor(readonly path: string) {
    if (!isAbsolute(path)) throw new Error('account-cost: statePath must be absolute');
    if (existsSync(path) && !lstatSync(path).isFile()) throw new Error('account-cost: statePath must be a regular file');
    try { this.state = restore(JSON.parse(readFileSync(path, 'utf8')) as unknown); }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw new Error('account-cost: cannot load account state');
      this.state = { version: 1, accounts: [], routes: [], requests: [] };
    }
  }

  save(state: State): void {
    const directory = dirname(this.path);
    mkdirSync(directory, { recursive: true, mode: 0o700 });
    const temporary = `${this.path}.${randomUUID()}.tmp`;
    let fd: number | undefined;
    try {
      fd = openSync(temporary, 'wx', 0o600);
      writeFileSync(fd, JSON.stringify(state));
      fsyncSync(fd);
      closeSync(fd);
      fd = undefined;
      renameSync(temporary, this.path);
      const dir = openSync(directory, 'r');
      try { fsyncSync(dir); } finally { closeSync(dir); }
      this.state = state;
    } catch {
      throw new Error('account-cost: cannot persist account state');
    } finally {
      if (fd !== undefined) closeSync(fd);
      if (existsSync(temporary)) unlinkSync(temporary);
    }
  }
}
