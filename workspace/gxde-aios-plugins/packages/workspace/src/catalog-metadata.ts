import { createHmac, randomBytes, randomUUID } from 'node:crypto';
import { isDeepStrictEqual } from 'node:util';
import type { Context } from '@deepseek-ai/cordis';
import { Remote, RemoteError, TypertRemoteService, type PeerScope } from '@deepseek-ai/dsh-typert-protocol';
import type {} from '@deepseek-ai/dsh-api-gateway';
import type {} from '@deepseek-ai/dsh-api-remote-access';
import type {} from '@deepseek-ai/dsh-config-editor';
import type { LlmConfigurableProvider } from '@deepseek-ai/dsh-llm';
import type { SettingsDescriptor, SettingsPathOp } from '@deepseek-ai/dsh-settings';

export interface CatalogSelection { provider: string }
export interface CatalogVersion extends CatalogSelection {
  subject: string;
  revision: number;
  snapshot: string;
  discoveryTokens?: Record<string, string>;
}
export interface CatalogWrite extends CatalogVersion { models: Record<string, unknown>[] }
export interface CatalogView extends CatalogVersion {
  settingsNs: string;
  settingsPath: string[];
  origin: string;
  modelsPresent: boolean;
  models: Record<string, unknown>[];
}

declare module '@deepseek-ai/cordis' {
  interface Context { catalogMetadata: CatalogMetadataController }
}
declare module '@deepseek-ai/dsh-typert-protocol' {
  interface RemoteErrorDetailsMap {
    'catalog/invalid': { field?: string };
    'catalog/unavailable': {};
    'catalog/conflict': {};
    'catalog/subject-changed': {};
    'catalog/discovery-failed': {};
    'catalog/write-rejected': {};
    'catalog/save-unconfirmed': {};
  }
}

type Data = Record<string, unknown>;
type Schema = ((value: unknown) => unknown) & {
  type: string;
  value?: unknown;
  dict?: Record<string, Schema>;
  inner?: Schema;
  list?: Schema[];
  meta?: { role?: string };
};
interface Selection {
  descriptor: SettingsDescriptor;
  path: string[];
  route: Data;
  modelSchema: Schema;
  origin: string;
  endpoint: string;
  api?: string;
}
const unsafeKeys: Record<string, boolean> = { ['__proto__']: true, prototype: true, constructor: true };
const versionFields = ['provider', 'subject', 'revision', 'snapshot', 'discoveryTokens'];

function record(value: unknown): value is Data {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function invalid(field?: string): never {
  throw new RemoteError('catalog/invalid', `Invalid model catalog metadata${field ? ` (${field})` : ''}; no settings were changed.`, field ? { field } : {});
}
function unconfirmed(): never {
  throw new RemoteError('catalog/save-unconfirmed',
    'The settings write may have committed, but its readback could not confirm this save. Read the catalog again before editing.', {});
}
function object(value: unknown, fields: string[]): asserts value is Data {
  if (!record(value) || Object.keys(value).some(key => !fields.includes(key))) invalid();
}
function provider(value: unknown): asserts value is string {
  if (typeof value !== 'string' || !value.trim() || Object.hasOwn(unsafeKeys, value)) invalid('provider');
}
function at(value: unknown, path: readonly string[]): unknown {
  for (const key of path) {
    if (!record(value) || !Object.hasOwn(value, key)) return undefined;
    value = value[key];
  }
  return value;
}
function schemaAt(schema: Schema, path: readonly string[]): Schema | undefined {
  let node: Schema | undefined = schema;
  for (const key of path) node = node?.type === 'dict' ? node.inner : node?.dict?.[key];
  return node;
}
function originOf(value: unknown): string {
  if (typeof value !== 'string') throw new RemoteError('catalog/unavailable', 'The selected provider has no declared endpoint.', {});
  try {
    const url = new URL(value);
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) invalid('endpoint');
    return url.origin;
  } catch (error) {
    if (error instanceof RemoteError) throw error;
    invalid('endpoint');
  }
}
/** Refuse unsupported fields instead of letting a schema silently discard metadata. */
function declared(schema: Schema, value: unknown, path: string, partial = false): void {
  if (schema.meta?.role === 'secret' || schema.meta?.role === 'credential-ref') invalid(path);
  if (value === null) {
    if (schema.type === 'const' && schema.value === null
      || schema.type === 'union' && schema.list?.some(branch => branch.type === 'const' && branch.value === null)) return;
    invalid(path);
  }
  if (!partial) { try { schema(value); } catch { invalid(path); } }
  if (schema.type === 'union') {
    const branch = schema.list?.find(candidate => {
      try { candidate(value); return true; } catch { return false; }
    });
    if (!branch) invalid(path);
    declared(branch, value, path);
  } else if (schema.type === 'object' && record(value)) {
    for (const [key, child] of Object.entries(value)) {
      const field = Object.hasOwn(schema.dict ?? {}, key) ? schema.dict?.[key] : undefined;
      if (!field || Object.hasOwn(unsafeKeys, key)) invalid(path);
      declared(field, child, `${path}.${key}`);
    }
  } else if (schema.type === 'dict' && record(value) && schema.inner) {
    for (const [key, child] of Object.entries(value)) {
      if (Object.hasOwn(unsafeKeys, key)) invalid(path);
      declared(schema.inner, child, path);
    }
  } else if (schema.type === 'array' && Array.isArray(value) && schema.inner) {
    for (const child of value) declared(schema.inner, child, path);
  }
}
function models(value: unknown, selection: Selection, draft = false): asserts value is Data[] {
  if (!Array.isArray(value)) invalid('models');
  const ids = new Set<string>();
  for (const row of value) {
    if (!record(row) || typeof row.id !== 'string' || !row.id.trim() || ids.has(row.id)) invalid('models.id');
    ids.add(row.id);
    declared(selection.modelSchema, row, 'models', draft);
    for (const key of ['contextWindow', 'maxTokens']) {
      if (Object.hasOwn(row, key) && (!Number.isSafeInteger(row[key]) || Number(row[key]) < 1)) invalid(`models.${key}`);
    }
    if (Object.hasOwn(row, 'pricing')) {
      const price = row.pricing;
      if (!record(price) || typeof price.currency !== 'string' || !/^[A-Z]{3}$/.test(price.currency)
        || !Number.isSafeInteger(price.perTokens) || Number(price.perTokens) <= 0
        || !['input', 'output'].every(key => typeof price[key] === 'number' && Number.isFinite(price[key]) && price[key] >= 0)
        || !['cachedRead', 'cachedWrite'].every(key => !Object.hasOwn(price, key)
          || typeof price[key] === 'number' && Number.isFinite(price[key]) && price[key] >= 0)
        || price.origin !== selection.origin || !['custom', 'provider'].includes(String(price.source))
        || typeof price.revision !== 'string' || !price.revision.trim()) invalid('models.pricing');
    }
  }
}

/** Narrow catalog editor over the official directory, Remote authority and Settings writer. */
export class CatalogMetadataController extends TypertRemoteService {
  static inject = ['llm', 'settings', 'configEditor', 'remoteAccess', 'typertGateway'];
  private readonly generation = randomBytes(32);

  constructor(ctx: Context) {
    super(ctx, 'catalogMetadata', { namespace: 'catalogMetadata' });
  }

  private peer(): PeerScope {
    const invocation = this.ctx.invocation;
    if (!invocation || invocation.peer.signal.aborted || invocation.signal.aborted) {
      throw new RemoteError('catalog/subject-changed', 'The settings caller is no longer active. Read the catalog again.', {});
    }
    return invocation.peer;
  }

  private authorize(action: 'settings/describe' | 'settings/mutate' | 'llm/discoverModels' | 'llm/listConfigurableProviders', args: Data): PeerScope {
    const peer = this.peer();
    const resources = [{ kind: 'global' as const }];
    const decision = this.ctx.remoteAccess.decide({ principal: peer.principal, action, resources, args });
    if (decision.kind !== 'allow') {
      throw new RemoteError('remote-access/denied', 'Official settings permission is required.', {
        action, reason: decision.reason,
      });
    }
    return peer;
  }

  private locate(owner: LlmConfigurableProvider, descriptors: SettingsDescriptor[],
    entries: ReturnType<Context['configEditor']['entries']>): Selection {
    if (owner.settingsPath.some(key => Object.hasOwn(unsafeKeys, key))) {
      throw new RemoteError('catalog/unavailable', 'The selected provider has no official catalog settings owner.', {});
    }
    const descriptor = descriptors.find(row => row.ns === owner.settingsNs);
    const entry = entries.find(row => row.options.id === owner.settingsNs);
    const route = at(entry?.options.config, owner.settingsPath);
    const effective = at(descriptor?.value, owner.settingsPath);
    const schema = entry?.fiber?.runtime?.Config;
    const modelSchema = typeof schema === 'function'
      ? schemaAt(schema as unknown as Schema, [...owner.settingsPath, 'models'])?.inner : undefined;
    if (!descriptor || !record(effective) || !modelSchema || modelSchema.type !== 'object') {
      throw new RemoteError('catalog/unavailable', 'Declare this provider in its official settings before editing its catalog.', {});
    }
    const endpoint = effective.baseURL ?? owner.defaultBaseURL;
    const origin = originOf(endpoint);
    return { descriptor, path: [...owner.settingsPath], route: record(route) ? route : {}, modelSchema,
      origin, endpoint: endpoint as string, ...(typeof effective.api === 'string' ? { api: effective.api } : {}) };
  }

  private select(id: string): Selection {
    const owner = this.ctx.llm.listConfigurableProviders().find(row => row.provider === id);
    if (!owner) throw new RemoteError('catalog/unavailable', 'The selected provider is no longer registered.', {});
    return this.locate(owner, this.ctx.settings.describe({ redactSecrets: true }), this.ctx.configEditor.entries());
  }

  private view(id: string, selected: Selection, peer: PeerScope): CatalogView {
    const present = Object.hasOwn(selected.route, 'models');
    const rows = present ? selected.route.models : [];
    models(rows, selected);
    return {
      provider: id, settingsNs: selected.descriptor.ns, settingsPath: selected.path,
      origin: selected.origin, subject: peer.id, revision: selected.descriptor.revision,
      snapshot: createHmac('sha256', this.generation).update(JSON.stringify([
        peer.id, id, selected.descriptor.ns, selected.path, selected.descriptor.revision, selected.route,
        selected.endpoint, selected.api,
      ])).digest('hex'),
      modelsPresent: present, models: structuredClone(rows),
    };
  }

  private quoteToken(view: CatalogVersion, row: Data): string {
    // Each model's proof stands alone; editing a sibling must not relabel this quote.
    // Data provenance only: this token never grants permission to write settings.
    const price = Object.entries(row.pricing as Data).sort(([a], [b]) => a.localeCompare(b));
    return createHmac('sha256', this.generation).update(JSON.stringify([view.snapshot, row.id, price])).digest('hex');
  }

  private current(request: CatalogVersion): { selected: Selection; view: CatalogView; peer: PeerScope } {
    provider(request.provider);
    if (typeof request.subject !== 'string' || !Number.isSafeInteger(request.revision) || request.revision < 0
      || typeof request.snapshot !== 'string') invalid();
    if (request.discoveryTokens !== undefined && (!record(request.discoveryTokens)
      || Object.values(request.discoveryTokens).some(token => typeof token !== 'string'))) invalid('discoveryTokens');
    const peer = this.authorize('settings/describe', {});
    if (request.subject !== peer.id) {
      throw new RemoteError('catalog/subject-changed', 'This catalog was read by a different settings caller. Read it again.', {});
    }
    const selected = this.select(request.provider), view = this.view(request.provider, selected, peer);
    if (request.revision !== view.revision || request.snapshot !== view.snapshot) {
      throw new RemoteError('catalog/conflict', 'The provider or catalog changed. Read it again before saving.', {});
    }
    return { selected, view, peer };
  }

  @Remote
  list(): { providers: { provider: string; label: string }[] } {
    this.authorize('settings/describe', {});
    this.authorize('llm/listConfigurableProviders', {});
    const descriptors = this.ctx.settings.describe({ redactSecrets: true }), entries = this.ctx.configEditor.entries();
    const providers = this.ctx.llm.listConfigurableProviders().flatMap(owner => {
      const descriptor = descriptors.find(row => row.ns === owner.settingsNs);
      if (!record(at(descriptor?.value, owner.settingsPath))) return [];
      try { this.locate(owner, descriptors, entries); }
      catch (error) {
        if (error instanceof RemoteError && ['catalog/unavailable', 'catalog/invalid'].includes(error.code)) return [];
        throw error;
      }
      return [{ provider: owner.provider, label: owner.displayName }];
    });
    return { providers };
  }

  @Remote
  read(request: CatalogSelection): CatalogView {
    object(request, ['provider']);
    provider(request.provider);
    const peer = this.authorize('settings/describe', {});
    return this.view(request.provider, this.select(request.provider), peer);
  }

  @Remote
  async discover(request: CatalogVersion): Promise<CatalogView> {
    object(request, versionFields);
    const { selected, view } = this.current(request);
    const discovery = { provider: request.provider, baseURL: selected.endpoint, ...(selected.api ? { api: selected.api } : {}) };
    const args = { settingsNs: view.settingsNs, request: discovery };
    this.authorize('llm/discoverModels', args);
    let rows: unknown;
    try {
      rows = await this.ctx.typertGateway.invoke({ namespace: 'llm', method: 'discoverModels', args,
        peer: this.peer(), signal: this.ctx.invocation!.signal });
    } catch {
      throw new RemoteError('catalog/discovery-failed', 'The official provider discovery failed; the saved catalog is unchanged.', {});
    }
    this.current(request);
    if (!Array.isArray(rows)) invalid('models');
    const candidates: Data[] = rows.map(row => {
      if (!record(row)) invalid('models');
      const { inputModalities, price_description, ...metadata } = row;
      return { ...metadata, ...(inputModalities === undefined ? {} : { input: inputModalities }),
        ...(price_description === undefined ? {} : { priceDescription: price_description }) };
    });
    models(candidates, selected, true);
    const discoveryTokens: Record<string, string> = Object.create(null);
    for (const row of candidates) if (row.pricing !== undefined) discoveryTokens[String(row.id)] = this.quoteToken(view, row);
    // An empty successful discovery is a candidate, never an implicit clear operation.
    return { ...view, modelsPresent: true, models: candidates, discoveryTokens };
  }

  @Remote
  async save(request: CatalogWrite): Promise<CatalogView> {
    object(request, [...versionFields, 'models']);
    const { selected, view, peer } = this.current(request);
    models(request.models, selected);
    let rows = request.models;
    const previous = new Map(view.models.map(row => [row.id, row.pricing]));
    for (let index = 0; index < rows.length; index++) {
      const row = rows[index];
      if (row.pricing === undefined || isDeepStrictEqual(row.pricing, previous.get(row.id))) continue;
      const token = request.discoveryTokens && Object.hasOwn(request.discoveryTokens, String(row.id))
        ? request.discoveryTokens[String(row.id)] : undefined;
      if (token !== undefined && token === this.quoteToken(view, row)) continue;
      if (rows === request.models) rows = rows.slice();
      rows[index] = { ...row, pricing: { ...(row.pricing as Data), source: 'custom', revision: randomUUID() } };
    }
    const ops: SettingsPathOp[] = [{ op: 'set', path: [...selected.path, 'models'], value: rows }];
    const args = { ns: view.settingsNs, ops, expectedRevision: request.revision };
    this.authorize('settings/mutate', args);
    let committedRevision: unknown;
    try {
      // Gateway uses the same admitted peer; Settings owns the file lock, CAS, validation and rollback.
      const committed = await this.ctx.typertGateway.invoke({ namespace: 'settings', method: 'mutate', args,
        peer, signal: this.ctx.invocation!.signal });
      committedRevision = record(committed) ? committed.revision : undefined;
    } catch (error) {
      if (error instanceof RemoteError && ['settings/conflict', 'remote-access/denied'].includes(error.code)) throw error;
      throw new RemoteError('catalog/write-rejected', 'The official settings writer rejected the catalog; no save was acknowledged.', {});
    }
    let receipt: CatalogView;
    try { receipt = this.read({ provider: request.provider }); }
    catch { unconfirmed(); }
    if (receipt.subject !== view.subject || receipt.settingsNs !== view.settingsNs || receipt.origin !== view.origin
      || receipt.revision !== committedRevision || !isDeepStrictEqual(receipt.settingsPath, view.settingsPath)
      || !isDeepStrictEqual(receipt.models, rows)) unconfirmed();
    return receipt;
  }
}

export default CatalogMetadataController;
