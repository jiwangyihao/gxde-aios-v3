import { randomBytes, randomUUID } from 'node:crypto';
import { join } from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { symbols, type Context } from '@deepseek-ai/cordis';
import { withFileLock } from '@deepseek-ai/dsh-atomic-write';
import { readProfilePatches, type ProfileContext } from '@deepseek-ai/dsh-app-boot';
import type { ConnectionFetchRoute, HostConnectionHandle, PeerScope } from '@deepseek-ai/dsh-client-connection';
import type { ConfigEditor } from '@deepseek-ai/dsh-config-editor';
import type { CredentialInfo, CredentialProvider, CredentialRef } from '@deepseek-ai/dsh-credentials';
import type { SettingsDescriptor, SettingsForms } from '@deepseek-ai/dsh-settings';
import type { AgentDefaultModelConfig } from '@deepseek-ai/dsh-agent-default-model';
import type { LlmConfigurableProvider, LlmProviderInfo, LlmRuntime } from '@deepseek-ai/dsh-llm';
import type { ModelSelection } from '@deepseek-ai/dsh-agent';
import type { Entry } from '@deepseek-ai/cordis-plugin-loader';
import { tokenPlanContextWindow } from './token-plan-capacity.js';

const headers = { 'Cache-Control': 'no-store' };
const accountId = /^gxde-account-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const maxAccounts = 64;
const maxModels = 64;
const maxBodyBytes = 24 * 1024;
const maxCatalogProofs = 32;
const catalogLifetime = 5 * 60 * 1000;
const modelFields = ['id', 'name', 'contextWindow', 'maxTokens', 'input', 'pricing', 'priceDescription', 'reasoningEfforts', 'compat'];
type ObjectValue = Record<string, unknown>;
type Authorize = () => PeerScope;

class AccountFailure extends Error {
  constructor(readonly status: number, readonly code: string) { super(code); }
}
const invalid = () => new AccountFailure(400, 'invalid-request');
const conflict = () => new AccountFailure(409, 'conflict');
const unavailable = () => new AccountFailure(503, 'unavailable');
const partial = () => new AccountFailure(500, 'partial-failure');
const isObject = (value: unknown): value is ObjectValue => value !== null && typeof value === 'object' && !Array.isArray(value);
const only = (value: ObjectValue, keys: readonly string[]) => Object.keys(value).every(key => keys.includes(key));
const revision = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;

function text(value: unknown, max: number): string {
  if (typeof value !== 'string') throw invalid();
  const result = value.trim();
  if (!result || result.length > max || /[\u0000-\u001f\u007f]/.test(result)) throw invalid();
  return result;
}

function endpoint(value: unknown): string {
  const result = text(value, 2048);
  if (/[\s\\?#]/.test(result)) throw invalid();
  let url: URL;
  try { url = new URL(result); } catch { throw invalid(); }
  const authority = result.match(/^[a-z]+:\/\/([^/]*)/i)?.[1];
  const loopback = url.hostname === 'localhost' || url.hostname === '[::1]' || /^127(?:\.\d{1,3}){3}$/.test(url.hostname);
  if (!authority || authority.includes('@') || url.username || url.password || url.search || url.hash
    || (url.protocol !== 'https:' && (url.protocol !== 'http:' || !loopback))) throw invalid();
  // Keep the submitted spelling for desktop readback; comparisons use URL.href.
  return result;
}

interface Action {
  op: 'create' | 'edit' | 'delete' | 'switch' | 'revoke' | 'export' | 'discover';
  revision: number;
  defaultRevision: number;
  id?: string;
  name?: string;
  baseURL?: string;
  model?: string;
  defaultModel?: string;
  secret?: string;
  catalog?: { proof: string; models: string[] };
}

async function readAction(request: Request): Promise<Action> {
  if (request.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'application/json') throw invalid();
  const declared = request.headers.get('content-length');
  if (declared !== null && (!/^\d+$/.test(declared) || Number(declared) > maxBodyBytes)) throw new AccountFailure(413, 'limit');
  const reader = request.body?.getReader();
  if (!reader) throw invalid();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxBodyBytes) {
        await reader.cancel();
        throw new AccountFailure(413, 'limit');
      }
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  let input: unknown;
  try { input = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks, size))); }
  catch { throw invalid(); } // JSON/UTF-8 exceptions can contain the submitted secret. Never forward them.
  if (!isObject(input) || !revision(input.revision) || !revision(input.defaultRevision)) throw invalid();
  const base = ['op', 'revision', 'defaultRevision'];
  if (input.op !== 'create' && input.op !== 'edit' && input.op !== 'delete' && input.op !== 'switch'
    && input.op !== 'revoke' && input.op !== 'export' && input.op !== 'discover') throw invalid();
  const editing = input.op === 'create' || input.op === 'edit';
  const addressed = input.op !== 'create' && input.op !== 'export';
  if (!only(input, [...base, ...(addressed ? ['id'] : []), ...(editing ? ['name', 'baseURL', 'model', 'secret'] : []),
    ...(input.op === 'edit' ? ['catalog', 'defaultModel'] : []), ...(input.op === 'discover' ? ['baseURL'] : [])])) throw invalid();
  const result: Action = { op: input.op, revision: input.revision, defaultRevision: input.defaultRevision };
  if (addressed) {
    if (typeof input.id !== 'string' || !accountId.test(input.id)) throw invalid();
    result.id = input.id;
  }
  if (input.op === 'discover') result.baseURL = endpoint(input.baseURL);
  if (input.catalog !== undefined) {
    const catalog = input.catalog;
    if (!isObject(catalog) || !only(catalog, ['proof', 'models']) || typeof catalog.proof !== 'string'
      || !/^[0-9a-f]{48}$/.test(catalog.proof) || !Array.isArray(catalog.models)
      || !catalog.models.length || catalog.models.length > maxModels) throw invalid();
    const models = catalog.models.map(value => text(value, 256));
    if (!isDeepStrictEqual(models, catalog.models) || new Set(models).size !== models.length) throw invalid();
    result.catalog = { proof: catalog.proof, models };
  }
  if (editing) {
    result.name = text(input.name, 128);
    result.baseURL = endpoint(input.baseURL);
    result.model = text(input.model, 256);
    if (input.defaultModel !== undefined) {
      result.defaultModel = text(input.defaultModel, 256);
      if (result.defaultModel !== result.model) throw invalid();
    }
    if (input.secret !== undefined) {
      if (typeof input.secret !== 'string' || input.secret.length > 16384) throw invalid();
      const secret = input.secret.trim();
      if (secret && !/^[\x21-\x7e]+$/.test(secret)) throw invalid();
      if (secret) result.secret = secret;
    }
    if (input.op === 'create' && !result.secret) throw invalid();
  }
  return result;
}

interface Native {
  settings: SettingsForms;
  editor: ConfigEditor;
  credentials: CredentialProvider;
  defaults: AgentDefaultModelConfig;
  llm: LlmRuntime;
  profile: ProfileContext;
}

function nativeServices(ctx: Context): Native {
  const settings = ctx.get('settings');
  const editor = ctx.get('configEditor');
  const credentials = ctx.get('credentials');
  const defaults = ctx.get('agentDefaultModel');
  const llm = ctx.get('llm');
  const profile = ctx.get('profileContext');
  if (!settings || !editor || !credentials || !defaults || !llm || !profile || !settings.writable
    || typeof settings.describe !== 'function' || typeof editor.edit !== 'function'
    || typeof editor.entries !== 'function' || typeof editor.configuration !== 'function'
    || typeof credentials.describe !== 'function' || typeof credentials.set !== 'function' || typeof credentials.unset !== 'function'
    || typeof defaults.currentSelection !== 'function' || typeof llm.listConfigurableProviders !== 'function'
    || typeof llm.listProviders !== 'function' || typeof llm.resolveModelInfo !== 'function' || typeof llm.resolveCallConfig !== 'function'
    || editor.documentPath !== profile.patchPath) throw unavailable();
  return { settings, editor, credentials, defaults, llm, profile };
}

interface Configuration {
  native: Native;
  providerEntry: Entry;
  defaultEntry: Entry;
  providerFiber: Entry['fiber'];
  defaultFiber: Entry['fiber'];
  providers: Pick<SettingsDescriptor, 'ns' | 'revision' | 'value' | 'base' | 'user'>;
  defaults: Configuration['providers'];
  selection: ModelSelection;
  directory: LlmConfigurableProvider[];
  routes: LlmProviderInfo[];
}

interface ReferenceDocuments {
  rows: { entry: Entry; inherited: ObjectValue; override: ObjectValue }[];
  patches: unknown;
}

function dictionary(value: unknown): ObjectValue {
  if (value === undefined) return {};
  if (!isObject(value)) throw conflict();
  return value;
}
function providers(value: unknown): ObjectValue { return dictionary(dictionary(value).providers); }
// Keep the context-bound proxies for calls; only comparisons use Cordis's underlying instance identity.
function identity(value: object | undefined): object | undefined {
  return value && (Reflect.get(value, symbols.original) ?? value);
}
function sameIdentity(a: object | undefined, b: object | undefined): boolean { return identity(a) === identity(b); }
function sameNative(a: Native, b: Native): boolean {
  return sameIdentity(a.settings, b.settings) && sameIdentity(a.editor, b.editor) && sameIdentity(a.credentials, b.credentials)
    && sameIdentity(a.defaults, b.defaults) && sameIdentity(a.llm, b.llm) && sameIdentity(a.profile, b.profile);
}
function sameConfiguration(a: Configuration, b: Configuration): boolean {
  return sameNative(a.native, b.native) && sameIdentity(a.providerEntry, b.providerEntry) && sameIdentity(a.defaultEntry, b.defaultEntry)
    && sameIdentity(a.providerFiber, b.providerFiber) && sameIdentity(a.defaultFiber, b.defaultFiber)
    && isDeepStrictEqual(a.providers, b.providers) && isDeepStrictEqual(a.defaults, b.defaults)
    && isDeepStrictEqual(a.selection, b.selection) && isDeepStrictEqual(a.directory, b.directory) && isDeepStrictEqual(a.routes, b.routes);
}

interface ManagedAccount {
  id: string;
  profile: ObjectValue & { models: ObjectValue[] };
  ref: CredentialRef;
  name: string;
  baseURL: string;
  model: string;
  configured: boolean;
  credential: CredentialInfo;
  credentialVersion: number;
}
type CredentialGeneration = Pick<ManagedAccount, 'ref' | 'credentialVersion'>;
interface State { config: Configuration; accounts: ManagedAccount[]; documents: ReferenceDocuments }
interface ExportedProvider {
  displayName: string;
  api: 'openai-completions';
  baseURL: string;
  apiKeyEnv: CredentialRef;
  models: { id: string }[];
}
interface NativePatch {
  id: string;
  config: { providers: Record<string, ExportedProvider> } | { provider: string; model: string };
}
interface OperationResult {
  state: State;
  patches?: NativePatch[];
  retired?: { ref: CredentialRef; version: number };
}
interface Snapshot {
  accounts: { id: string; name: string; baseURL: string; model: string; configured: boolean; models?: string[] }[];
  activeId: string;
  defaultSelection?: ModelSelection;
  revision: number;
  defaultRevision: number;
}
interface CatalogProof {
  subject: PeerScope;
  state: State;
  id: string;
  baseURL: string;
  revision: number;
  defaultRevision: number;
  models: ObjectValue[];
  expires: number;
}

function referencePrefix(id: string): string { return `GXDE_ACCOUNT_${id.slice('gxde-account-'.length).replaceAll('-', '_').toUpperCase()}_KEY_`; }
function isOwnedReference(id: string, value: unknown): value is CredentialRef {
  return typeof value === 'string' && value.startsWith(referencePrefix(id))
    && /^[0-9A-F]{8}_[0-9A-F]{4}_4[0-9A-F]{3}_[89AB][0-9A-F]{3}_[0-9A-F]{12}$/.test(value.slice(referencePrefix(id).length));
}

/** A reference is exclusive only when no other native configuration slot names it. */
function references(value: unknown, ref: string, allowed: readonly string[] = [], path: string[] = []): boolean {
  if (value === ref) return !isDeepStrictEqual(path, allowed);
  if (!value || typeof value !== 'object') return false;
  return Object.entries(value).some(([key, child]) => references(child, ref, allowed, [...path, key]));
}
function patchReferences(value: unknown, ref: string, ns: string, id?: string): boolean {
  if (!Array.isArray(value)) throw unavailable();
  return value.some(row => {
    if (!isObject(row)) throw unavailable();
    if (row.group === true && Array.isArray(row.config)) {
      const { config, ...rest } = row;
      return references(rest, ref) || patchReferences(config, ref, ns, id);
    }
    return references(row, ref, id !== undefined && row.id === ns ? ['config', 'providers', id, 'apiKeyEnv'] : []);
  });
}

function sameDocuments(a: ReferenceDocuments, b: ReferenceDocuments): boolean {
  return a.rows.length === b.rows.length && a.rows.every((row, index) => sameIdentity(row.entry, b.rows[index].entry)
    && isDeepStrictEqual(row.inherited, b.rows[index].inherited) && isDeepStrictEqual(row.override, b.rows[index].override))
    && isDeepStrictEqual(a.patches, b.patches);
}

function ownsRoute(config: Configuration, id: string): boolean {
  const route = config.directory.find(row => row.provider === id);
  return route?.settingsNs === config.providers.ns && route.declared === true && route.error === undefined
    && isDeepStrictEqual(route.settingsPath, ['providers', id]) && config.routes.some(row => row.id === id);
}

function containsCredential(value: unknown, secret: string): boolean {
  if (typeof value === 'string') return value.includes(secret);
  if (Array.isArray(value)) return value.some(item => containsCredential(item, secret));
  if (isObject(value)) {
    for (const key in value) {
      if (key.includes(secret) || containsCredential(value[key], secret)) return true;
    }
  }
  return false;
}

/** No persistence here: rows, credentials and defaults are always reconstructed from their native owners. */
class AccountRoute {
  private queue: Promise<void> = Promise.resolve();
  private pending = 0;
  private closed = false;
  private credentialVersions = new Map<string, number>();
  // Short-lived evidence of one native discovery, never an account/catalog source.
  private catalogs = new Map<string, CatalogProof>();
  private discoveries = new Set<{ id: string; subject: PeerScope; controller: AbortController }>();
  private lifetime = new AbortController();
  private last?: { config: Configuration; accountFacts: unknown; defaultFacts: unknown; revision: number; defaultRevision: number };

  constructor(private readonly ctx: Context, private readonly connection: HostConnectionHandle) {
    ctx.effect(() => () => { this.closed = true; this.lifetime.abort(); this.catalogs.clear(); });
    ctx.on('credentials/reference-updated', ref => {
      if (ref.startsWith('GXDE_ACCOUNT_')) this.credentialVersions.set(ref, (this.credentialVersions.get(ref) ?? 0) + 1);
    });
  }

  private authorize(request: Request): Authorize {
    let peer: PeerScope | undefined;
    const check = () => {
      if (this.closed || request.signal.aborted || !sameIdentity(this.ctx.get('connection'), this.connection)) throw unavailable();
      const admission = this.connection.admit(request);
      if ('rejection' in admission || admission.peer.principal.kind !== 'owner' || admission.peer.signal.aborted
        || (peer !== undefined && !sameIdentity(peer, admission.peer))) throw new AccountFailure(403, 'forbidden');
      peer = admission.peer;
      return peer;
    };
    check();
    return check;
  }

  private inspect(): Configuration {
    const native = nativeServices(this.ctx);
    const entries = native.editor.entries();
    const owner = (name: string) => {
      const matches = entries.filter(entry => entry.options.name === name && entry.fiber?.state === 2 && !entry.disabled);
      if (matches.length !== 1) throw unavailable();
      return matches[0];
    };
    const providerEntry = owner('@deepseek-ai/dsh-llm-pi-ai');
    const defaultEntry = owner('@deepseek-ai/dsh-agent-default-model');
    const descriptors = native.settings.describe({ redactSecrets: true });
    const descriptor = (entry: Entry) => {
      const rows = descriptors.filter(row => row.ns === entry.options.id);
      if (rows.length !== 1 || !revision(rows[0].revision)) throw unavailable();
      // describe() creates a new form schema even when the native revision and all layers are unchanged.
      // Schema object identity is not a version of the user's settings.
      const { ns, revision: rev, value, base, user } = rows[0];
      return { ns, revision: rev, value, base, user };
    };
    const providerConfig = descriptor(providerEntry);
    const defaults = descriptor(defaultEntry);
    const selection = native.defaults.currentSelection();
    const defaultValue = dictionary(defaults.value);
    if (defaultValue.provider !== selection.provider || defaultValue.model !== selection.model
      || defaultValue.reasoningEffort !== selection.reasoningEffort) throw unavailable();
    const directory = native.llm.listConfigurableProviders();
    if (!directory.some(row => row.settingsNs === providerConfig.ns)) throw unavailable();
    return { native, providerEntry, defaultEntry, providerFiber: providerEntry.fiber, defaultFiber: defaultEntry.fiber,
      providers: providerConfig, defaults, selection, directory, routes: native.llm.listProviders() };
  }

  private referenceDocuments(config: Configuration): ReferenceDocuments {
    return { rows: config.native.editor.configuration(), patches: readProfilePatches('dsh', config.native.profile) };
  }

  private exclusive(config: Configuration, ref: CredentialRef, id?: string,
    documents = this.referenceDocuments(config)): void {
    for (const row of documents.rows) {
      const allowed = id !== undefined && sameIdentity(row.entry, config.providerEntry) ? ['providers', id, 'apiKeyEnv'] : [];
      if ([row.entry.options.config, row.inherited, row.override].some(value => references(value, ref, allowed))) throw conflict();
    }
    // Includes not yet reconciled into the Loader, disabled entries and command-line/home layers count too.
    if (patchReferences(documents.patches, ref, config.providers.ns, id)) throw conflict();
  }

  private async read(authorize: Authorize): Promise<State> {
    authorize();
    const config = this.inspect();
    const user = providers(config.providers.user);
    const base = providers(config.providers.base);
    const live = providers(config.providers.value);
    const documents = this.referenceDocuments(config);
    const accounts: ManagedAccount[] = [];
    for (const [id, raw] of Object.entries(user)) {
      if (!accountId.test(id)) continue;
      if (Object.hasOwn(base, id) || !isObject(raw) || !only(raw, ['api', 'apiKeyEnv', 'displayName', 'baseURL', 'models'])
        || raw.api !== 'openai-completions' || !isOwnedReference(id, raw.apiKeyEnv) || !Array.isArray(raw.models)
        || raw.models.length === 0 || raw.models.length > maxModels) throw conflict();
      const models: ObjectValue[] = [];
      const seen = new Set<string>();
      for (const item of raw.models) {
        if (!isObject(item) || !only(item, modelFields)) throw conflict();
        const model = text(item.id, 256);
        if (model !== item.id || seen.has(model)) throw conflict();
        seen.add(model);
        models.push(item);
      }
      const name = text(raw.displayName, 128);
      const baseURL = endpoint(raw.baseURL);
      if (name !== raw.displayName || baseURL !== raw.baseURL) throw conflict();
      const effective = dictionary(live[id]);
      // ConfigEditor exposes explicit rows. The resolved form additionally materializes defaults
      // such as input/compat even for an id-only model; those defaults must not become user overrides.
      const effectiveModels = effective.models;
      if (effective.api !== raw.api || effective.apiKeyEnv !== raw.apiKeyEnv || effective.displayName !== name
        || effective.baseURL !== baseURL || !isDeepStrictEqual(providers(config.providerEntry.options.config)[id], raw)
        || !Array.isArray(effectiveModels) || effectiveModels.length !== models.length
        || models.some((model, index) => effectiveModels[index]?.id !== model.id)) throw conflict();
      const ref = raw.apiKeyEnv;
      this.exclusive(config, ref, id, documents);
      const credentialVersion = this.credentialVersions.get(ref) ?? 0;
      const credential = await config.native.credentials.describe(ref);
      authorize();
      if (!credential.writable || (credential.configured && credential.source !== 'file')) throw unavailable();
      let serviceable = false;
      if (ownsRoute(config, id)) {
        try {
          const model = await config.native.llm.resolveModelInfo(id, models[0].id as string);
          serviceable = model.provider === id && model.id === models[0].id;
        } catch { /* A native catalog refusal is an unconfigured route, never a fabricated working account. */ }
      }
      accounts.push({ id, profile: { ...raw, models }, ref, name, baseURL, model: models[0].id as string,
        configured: credential.configured && serviceable, credential, credentialVersion });
    }
    if (accounts.length > maxAccounts) throw new AccountFailure(413, 'limit');
    const state = { config, accounts, documents };
    this.fresh(state, authorize);
    return state;
  }

  private fresh(state: State, authorize: Authorize, documents = false): Configuration {
    authorize();
    const current = this.inspect();
    if (!sameConfiguration(state.config, current)
      || state.accounts.some(row => row.credentialVersion !== (this.credentialVersions.get(row.ref) ?? 0))
      || (documents && !sameDocuments(state.documents, this.referenceDocuments(current)))) throw conflict();
    return current;
  }

  private snapshot(state: State, catalog = false, selection = false): Snapshot {
    const { config, accounts } = state;
    const accountFacts = [config.providers, config.directory, config.routes,
      accounts.map(row => [row.id, row.credential, row.credentialVersion, row.configured])];
    const defaultFacts = [config.defaults, config.selection];
    const sameOwners = this.last && sameNative(this.last.config.native, config.native)
      && sameIdentity(this.last.config.providerEntry, config.providerEntry) && sameIdentity(this.last.config.providerFiber, config.providerFiber)
      && sameIdentity(this.last.config.defaultEntry, config.defaultEntry) && sameIdentity(this.last.config.defaultFiber, config.defaultFiber);
    // Native revisions restart with the host. Opaque process-scoped tokens revoke old desktop drafts as well.
    const token = () => randomBytes(6).readUIntBE(0, 6);
    const rev = sameOwners && isDeepStrictEqual(this.last!.accountFacts, accountFacts) ? this.last!.revision : token();
    const def = sameOwners && isDeepStrictEqual(this.last!.defaultFacts, defaultFacts) ? this.last!.defaultRevision : token();
    this.last = { config, accountFacts, defaultFacts, revision: rev, defaultRevision: def };
    return { accounts: accounts.map(({ id, name, baseURL, model, configured, profile }) => ({ id, name, baseURL, model, configured,
      ...(catalog ? { models: profile.models.map(row => row.id as string) } : {}) })),
      activeId: accounts.find(row => row.id === config.selection.provider)?.id ?? '',
      ...(selection ? { defaultSelection: config.selection } : {}),
      revision: rev, defaultRevision: def };
  }

  private async startDiscovery(action: Action, authorize: Authorize, requestSignal: AbortSignal) {
    const subject = authorize();
    for (const [token, proof] of this.catalogs) {
      if (proof.expires <= performance.now() || proof.subject.signal.aborted
        || (proof.id === action.id && sameIdentity(proof.subject, subject))) this.catalogs.delete(token);
    }
    const state = await this.read(authorize);
    const before = this.snapshot(state);
    if (action.revision !== before.revision || action.defaultRevision !== before.defaultRevision) throw conflict();
    const account = state.accounts.find(row => row.id === action.id);
    if (!account) throw new AccountFailure(404, 'not-found');
    // The caller cannot direct a stored key to any other URL, including another path at the same origin.
    if (action.baseURL !== account.baseURL) throw invalid();
    if (!account.configured || typeof state.config.native.llm.discoverModels !== 'function') throw unavailable();
    this.exclusive(this.fresh(state, authorize), account.ref, account.id);
    // Only admission is serialized. An upstream listing must not hold the account write queue.
    for (const pending of this.discoveries) {
      if (pending.id === account.id && sameIdentity(pending.subject, subject)) pending.controller.abort();
    }
    const pending = { id: account.id, subject, controller: new AbortController() };
    this.discoveries.add(pending);
    const signal = AbortSignal.any([requestSignal, subject.signal, this.lifetime.signal, pending.controller.signal, AbortSignal.timeout(15_000)]);
    return { discovery: this.fetchCatalog(state, account, before, subject, authorize, signal)
      .finally(() => this.discoveries.delete(pending)) };
  }

  private async fetchCatalog(state: State, account: ManagedAccount, before: Snapshot, subject: PeerScope,
    authorize: Authorize, signal: AbortSignal) {
    let discovered;
    try {
      // This is the implementation behind native llm/discoverModels. The saved custom provider resolves
      // its own apiKeyEnv; no key is read here and no default/session/catalog route is substituted.
      discovered = await state.config.native.llm.discoverModels(state.config.providers.ns, {
        provider: account.id, baseURL: account.baseURL, api: 'openai-completions',
      }, signal);
    } catch {
      this.fresh(state, authorize);
      throw new AccountFailure(502, 'discovery-failed');
    }
    this.fresh(state, authorize);
    if (signal.aborted) throw new AccountFailure(502, 'discovery-failed');
    if (!Array.isArray(discovered) || !discovered.length) throw new AccountFailure(422, 'catalog-empty');
    if (discovered.length > maxModels) throw new AccountFailure(413, 'limit');
    const seen = new Set<string>();
    const models: ObjectValue[] = discovered.map(model => {
      if (typeof model.id !== 'string' || !model.id || model.id.length > 256 || model.id.trim() !== model.id
        || /[\u0000-\u001f\u007f]/.test(model.id) || seen.has(model.id)) throw new AccountFailure(502, 'catalog-invalid');
      seen.add(model.id);
      // No stored field proves manual provenance. Omitted supplier facts stay unknown,
      // even when the saved credential and full URL have not changed.
      const row: ObjectValue = { id: model.id };
      for (const key of ['name', 'contextWindow', 'maxTokens', 'pricing', 'priceDescription'] as const) {
        if (model[key] !== undefined) row[key] = model[key];
      }
      if (model.inputModalities !== undefined) row.input = model.inputModalities;
      return row;
    });
    if (Buffer.byteLength(JSON.stringify(models)) > maxBodyBytes) throw new AccountFailure(413, 'limit');
    while (this.catalogs.size >= maxCatalogProofs) this.catalogs.delete(this.catalogs.keys().next().value!);
    const proof = randomBytes(24).toString('hex');
    this.catalogs.set(proof, { subject, state, id: account.id, baseURL: account.baseURL,
      revision: before.revision, defaultRevision: before.defaultRevision, models, expires: performance.now() + catalogLifetime });
    return { id: account.id, baseURL: account.baseURL, revision: before.revision, defaultRevision: before.defaultRevision,
      proof, models: models.map(row => row.id as string) };
  }

  private assertCatalog(proof: CatalogProof, action: Action, authorize: Authorize): void {
    if (!sameIdentity(proof.subject, authorize()) || proof.expires <= performance.now()
      || action.id !== proof.id || action.baseURL !== proof.baseURL || action.revision !== proof.revision
      || action.defaultRevision !== proof.defaultRevision || !proof.models.some(row => row.id === action.model)
      || !isDeepStrictEqual(action.catalog!.models, [action.model, ...proof.models.filter(row => row.id !== action.model).map(row => row.id)])) throw conflict();
    this.fresh(proof.state, authorize);
  }

  private assertCredential(ref: CredentialRef, version: number): void {
    if ((this.credentialVersions.get(ref) ?? 0) !== version) throw conflict();
  }

  private async stageCredential(state: State, id: string, secret: string | undefined, authorize: Authorize): Promise<CredentialGeneration> {
    const ref = `${referencePrefix(id)}${randomUUID().replaceAll('-', '_').toUpperCase()}` as CredentialRef;
    const version = this.credentialVersions.get(ref) ?? 0;
    // The native provider notifies once for the committed set. Never adopt a later
    // writer's generation merely because describe() still reports a configured key.
    const staged = { ref, credentialVersion: version + Number(secret !== undefined) };
    await withFileLock(join(state.config.native.profile.dir, 'package.json'), async () => {
      const config = this.fresh(state, authorize);
      this.exclusive(config, ref);
      this.assertCredential(ref, version);
      const before = await config.native.credentials.describe(ref);
      this.fresh(state, authorize);
      this.assertCredential(ref, version);
      if (before.configured || !before.writable) throw conflict();
      if (secret === undefined) {
        if (typeof config.native.credentials.resolve !== 'function') throw unavailable();
        const resolved = await config.native.credentials.resolve(ref);
        this.fresh(state, authorize);
        if (before.source !== undefined || resolved !== undefined || (this.credentialVersions.get(ref) ?? 0) !== 0) throw conflict();
        return; // An absent native reference, not a blank credential or an ambient-auth profile.
      }
      try {
        await config.native.credentials.set(ref, secret);
        this.assertCredential(ref, staged.credentialVersion);
        const after = await config.native.credentials.describe(ref);
        this.fresh(state, authorize);
        this.assertCredential(ref, staged.credentialVersion);
        if (!after.configured || !after.writable || after.source !== 'file') throw partial();
      } catch (error) {
        // The new reference is not live yet. Remove it under the same profile fence or report an uncertain partial write.
        try {
          authorize();
          const current = this.inspect();
          if (!sameNative(config.native, current.native)) throw conflict();
          this.exclusive(current, ref);
          this.assertCredential(ref, staged.credentialVersion);
          const info = await config.native.credentials.describe(ref);
          authorize();
          const retiring = this.inspect();
          if (!sameConfiguration(current, retiring) || !info.configured || !info.writable || info.source !== 'file') throw conflict();
          this.assertCredential(ref, staged.credentialVersion);
          this.exclusive(retiring, ref);
          await config.native.credentials.unset(ref);
          if ((await config.native.credentials.describe(ref)).configured
            || (this.credentialVersions.get(ref) ?? 0) !== staged.credentialVersion + 1) throw partial();
        } catch { throw partial(); }
        throw error instanceof AccountFailure ? error : new AccountFailure(500, 'mutation-failed');
      }
    });
    return staged;
  }

  private async retire(credential: CredentialGeneration, native: Native, authorize: Authorize, expected?: State): Promise<void> {
    const { ref, credentialVersion } = credential;
    // Same lock used by ConfigEditor: another native writer cannot adopt a reference between the scan and unset.
    await withFileLock(join(native.profile.dir, 'package.json'), async () => {
      authorize();
      const config = expected ? this.fresh(expected, authorize) : this.inspect();
      if (!sameNative(native, config.native)) throw conflict();
      this.exclusive(config, ref);
      this.assertCredential(ref, credentialVersion);
      const info = await native.credentials.describe(ref);
      authorize();
      const current = expected ? this.fresh(expected, authorize) : this.inspect();
      if (!sameConfiguration(config, current) || credentialVersion !== (this.credentialVersions.get(ref) ?? 0)
        || !info.writable || (info.configured && info.source !== 'file')) throw conflict();
      this.exclusive(current, ref);
      await native.credentials.unset(ref);
      const after = await native.credentials.describe(ref);
      if (after.configured || (this.credentialVersions.get(ref) ?? 0) !== credentialVersion + Number(info.configured)) throw partial();
      // Keep generations monotonic: stale cleanup must never match a reused reference.
    });
  }

  private async writeConfig(state: State, kind: 'providers' | 'defaults', authorize: Authorize,
    change: (raw: ObjectValue, config: Configuration) => ObjectValue): Promise<State> {
    const entry = kind === 'providers' ? state.config.providerEntry : state.config.defaultEntry;
    let attempted = false;
    let intended: ObjectValue | undefined;
    try {
      await state.config.native.editor.edit(entry, raw => {
        // ConfigEditor invokes this inside its native HMR/profile lock AFTER disk reconciliation.
        // Check BOTH expected native revisions, owner instances, credential generations and the full layered views here.
        const config = this.fresh(state, authorize);
        intended = change(raw, config);
        attempted = true;
        return intended;
      });
      const after = await this.read(authorize);
      // Readback may observe a later credential writer. It must not replace the
      // generations that authorized this write, especially before retiring an old key.
      for (const account of state.accounts) this.assertCredential(account.ref, account.credentialVersion);
      if (kind === 'providers') this.assertDefault(state.config, after.config);
      else this.assertProviders(state.config, after.config);
      const actual = kind === 'providers' ? after.config.providerEntry : after.config.defaultEntry;
      if (!sameIdentity(actual, entry) || !isDeepStrictEqual(actual.options.config ?? {}, intended)) throw partial();
      return after;
    } catch (error) {
      if (attempted) throw partial();
      throw error;
    }
  }

  private assertProviders(expected: Configuration, current: Configuration): void {
    if (!sameNative(expected.native, current.native) || !sameIdentity(expected.providerEntry, current.providerEntry)
      || !sameIdentity(expected.providerFiber, current.providerFiber) || !isDeepStrictEqual(expected.providers, current.providers)
      || !isDeepStrictEqual(expected.directory, current.directory) || !isDeepStrictEqual(expected.routes, current.routes)) throw conflict();
  }

  private assertDefault(expected: Configuration, current: Configuration): void {
    if (!sameNative(expected.native, current.native) || !sameIdentity(expected.defaultEntry, current.defaultEntry)
      || !sameIdentity(expected.defaultFiber, current.defaultFiber) || !isDeepStrictEqual(expected.defaults, current.defaults)
      || !isDeepStrictEqual(expected.selection, current.selection)) throw conflict();
  }

  private async setDefault(state: State, account: ManagedAccount, authorize: Authorize,
    expectedDefault: Configuration = state.config, model = account.model): Promise<State> {
    this.assertDefault(expectedDefault, state.config);
    if (!account.configured) throw unavailable();
    const selection: ModelSelection = { provider: account.id, model };
    try {
      const effort = expectedDefault.selection.reasoningEffort;
      if (effort !== undefined) {
        const info = await state.config.native.llm.resolveModelInfo(account.id, model);
        this.fresh(state, authorize);
        if (info.reasoning?.efforts.some(row => row.id === effort)) selection.reasoningEffort = effort;
      }
      await state.config.native.llm.resolveCallConfig(selection);
    } catch (error) {
      this.fresh(state, authorize);
      throw error instanceof AccountFailure ? error : new AccountFailure(422, 'invalid-selection');
    }
    this.fresh(state, authorize);
    if (isDeepStrictEqual(state.config.selection, selection)) return state;
    const after = await this.writeConfig(state, 'defaults', authorize, (_raw, current) => {
      // The native default owner saves a complete selection, not a merge with old effort.
      // Retain that behavior while checking the expected owner/revision under its editor lock.
      this.assertDefault(expectedDefault, current);
      return { ...selection };
    });
    if (!isDeepStrictEqual(after.config.selection, selection)) throw partial();
    return after;
  }

  private async protectExport(state: State, patches: NativePatch[], authorize: Authorize): Promise<void> {
    const credentials = state.config.native.credentials;
    if (typeof credentials.resolve !== 'function') throw unavailable();
    for (const account of state.accounts) {
      // Values stay inside the native host and this iteration; no cache, public state or diagnostics receive them.
      const resolved = await credentials.resolve(account.ref);
      const info = await credentials.describe(account.ref);
      this.fresh(state, authorize);
      if (!isDeepStrictEqual(info, account.credential) || info.configured !== (resolved !== undefined)
        || info.source !== resolved?.source) throw conflict();
      if (resolved && containsCredential(patches, resolved.value)) throw conflict();
    }
  }

  private async exportConfig(state: State, authorize: Authorize): Promise<OperationResult> {
    const { config, accounts } = state;
    for (const ns of [config.providers.ns, config.defaults.ns]) {
      if (!ns || ns.length > 256 || ns.trim() !== ns || /[\u0000-\u001f\u007f]/.test(ns)) throw conflict();
    }
    if (config.providers.ns === config.defaults.ns) throw conflict();
    const routes: Record<string, ExportedProvider> = {};
    for (const account of accounts) {
      if (!ownsRoute(config, account.id)) throw unavailable();
      routes[account.id] = { displayName: account.name, api: 'openai-completions', baseURL: account.baseURL,
        apiKeyEnv: account.ref, models: account.profile.models.map(model => ({ id: model.id as string })) };
    }
    // Native profile patches, not a dump of SettingsDescriptor or a credential backup.
    const patches: NativePatch[] = [{ id: config.providers.ns, config: { providers: routes } }];
    const selected = accounts.find(account => account.id === config.selection.provider);
    if (selected?.profile.models.some(model => model.id === config.selection.model)) {
      patches.push({ id: config.defaults.ns, config: { provider: selected.id, model: config.selection.model } });
    }
    await this.protectExport(state, patches, authorize);
    const current = await this.read(authorize);
    if (!sameConfiguration(config, current.config) || !isDeepStrictEqual(accounts, current.accounts)
      || !sameDocuments(state.documents, current.documents)) throw conflict();
    await this.protectExport(current, patches, authorize);
    return { state: current, patches };
  }

  private async emptyReference(state: State, ref: CredentialRef, authorize: Authorize): Promise<void> {
    const credentials = state.config.native.credentials;
    if (typeof credentials.resolve !== 'function') throw unavailable();
    const info = await credentials.describe(ref);
    const resolved = await credentials.resolve(ref);
    this.fresh(state, authorize);
    if (!info.writable || info.configured || info.source !== undefined || resolved !== undefined
      || (this.credentialVersions.get(ref) ?? 0) !== 0) throw conflict();
  }

  private assertRevoked(before: State, after: State, account: ManagedAccount, ref: CredentialRef): void {
    this.assertDefault(before.config, after.config);
    if (!sameIdentity(before.config.providerEntry, after.config.providerEntry)
      || !sameIdentity(before.config.providerFiber, after.config.providerFiber)
      || !isDeepStrictEqual(before.config.providers.base, after.config.providers.base)
      || !isDeepStrictEqual(before.config.directory, after.config.directory)
      || !isDeepStrictEqual(before.config.routes, after.config.routes)
      || before.accounts.length !== after.accounts.length) throw conflict();
    for (let index = 0; index < before.accounts.length; ++index) {
      const previous = before.accounts[index];
      const current = after.accounts[index];
      if (previous.id !== account.id) {
        if (!isDeepStrictEqual(previous, current)) throw conflict();
      } else if (current.id !== account.id || current.ref !== ref || current.configured || current.credential.configured
        || !current.credential.writable || current.credential.source !== undefined || current.credentialVersion !== 0
        || !isDeepStrictEqual(current.profile, { ...account.profile, apiKeyEnv: ref }) || !ownsRoute(after.config, current.id)) throw conflict();
    }
  }

  private async revoke(state: State, account: ManagedAccount, authorize: Authorize): Promise<OperationResult> {
    if (!ownsRoute(state.config, account.id)) throw unavailable();
    for (const pending of this.discoveries) {
      if (pending.id === account.id) pending.controller.abort();
    }
    for (const [token, proof] of this.catalogs) {
      if (proof.id === account.id) this.catalogs.delete(token);
    }
    const before = state;
    const native = state.config.native;
    const { ref } = await this.stageCredential(state, account.id, undefined, authorize);
    let changed = false;
    let retiredVersion = account.credentialVersion;
    try {
      state = await this.writeConfig(state, 'providers', authorize, (raw, current) => {
        this.assertDefault(before.config, current);
        if (!isDeepStrictEqual(providers(current.providers.user)[account.id], account.profile)
          || (this.credentialVersions.get(ref) ?? 0) !== 0) throw conflict();
        this.exclusive(current, account.ref, account.id);
        this.exclusive(current, ref);
        return { ...raw, providers: { ...providers(raw), [account.id]: { ...account.profile, apiKeyEnv: ref } } };
      });
      changed = true;
      this.assertRevoked(before, state, account, ref);
      // Detach first. Never unset a live reference and accidentally restore its ambient fallback.
      await withFileLock(join(native.profile.dir, 'package.json'), async () => {
        this.fresh(state, authorize, true);
        this.exclusive(state.config, account.ref);
        await this.emptyReference(state, ref, authorize);
        const previous = await native.credentials.describe(account.ref);
        this.fresh(state, authorize, true);
        if (!isDeepStrictEqual(previous, account.credential)
          || (this.credentialVersions.get(account.ref) ?? 0) !== account.credentialVersion) throw conflict();
        await native.credentials.unset(account.ref);
        retiredVersion = this.credentialVersions.get(account.ref) ?? 0;
        // unset() reconciles its own store under its native lock. An additional generation means
        // an external value changed there: the seam has no conditional-unset API, so report partial.
        if (retiredVersion !== account.credentialVersion + (account.credential.configured ? 1 : 0)) throw partial();
        const retired = await native.credentials.describe(account.ref);
        const resolved = await native.credentials.resolve(account.ref);
        this.fresh(state, authorize, true);
        // The official local provider gives its stored file slot precedence over these ambient layers.
        // A fallback on this detached reference is not a failed revocation of the live route.
        if (!retired.writable || retired.configured !== (resolved !== undefined) || retired.source !== resolved?.source
          || (retired.configured && !['env', 'project-env', 'user-env'].includes(retired.source!))) throw partial();
        const after = await this.read(authorize);
        if (!sameConfiguration(state.config, after.config) || !sameDocuments(state.documents, after.documents)) throw partial();
        this.assertRevoked(before, after, account, ref);
        await this.emptyReference(after, ref, authorize);
        this.fresh(after, authorize, true);
        if ((this.credentialVersions.get(account.ref) ?? 0) !== retiredVersion) throw partial();
        state = after;
      });
      return { state, retired: { ref: account.ref, version: retiredVersion } };
    } catch (error) {
      // Once detached, keep the safe new routing. Never restore an old credential or a stale default as rollback.
      if (changed || (error instanceof AccountFailure && error.code === 'partial-failure')) throw partial();
      throw error;
    }
  }

  private async mutate(action: Action, authorize: Authorize): Promise<OperationResult> {
    // The same endpoint can expose different upstream accounts to different keys.
    // Discovery attests the saved credential, never a replacement supplied at Save.
    if (action.catalog && action.secret) {
      const proof = this.catalogs.get(action.catalog.proof);
      if (proof && sameIdentity(proof.subject, authorize())) this.catalogs.delete(action.catalog.proof);
      throw new AccountFailure(400, 'catalog-credential-change');
    }
    let state = await this.read(authorize);
    const before = this.snapshot(state);
    if (action.revision !== before.revision || action.defaultRevision !== before.defaultRevision) throw conflict();
    if (action.op === 'export') return this.exportConfig(state, authorize);
    const account = action.op === 'create' ? undefined : state.accounts.find(row => row.id === action.id);
    if (action.op !== 'create' && !account) throw new AccountFailure(404, 'not-found');
    if (action.op === 'revoke') return this.revoke(state, account!, authorize);
    if (action.op === 'switch') return { state: await this.setDefault(state, account!, authorize) };
    if (action.op === 'delete' && state.config.selection.provider === account!.id) throw new AccountFailure(409, 'active-account');
    if (action.op === 'create' && state.accounts.length >= maxAccounts) throw new AccountFailure(413, 'limit');
    const sameEndpoint = account !== undefined && action.baseURL !== undefined && new URL(action.baseURL).href === new URL(account.baseURL).href;
    if (action.op === 'edit' && !sameEndpoint && !action.secret) throw invalid();
    const catalog = action.catalog ? this.catalogs.get(action.catalog.proof) : undefined;
    if (action.catalog) {
      if (!catalog) throw conflict();
      this.assertCatalog(catalog, action, authorize);
      this.catalogs.delete(action.catalog.proof); // One attempt only, including failed or cancelled writes.
    }
    const id = account?.id ?? `gxde-account-${randomUUID()}`;
    const wasActive = state.config.selection.provider === id;
    const originalDefault = state.config;
    if (action.defaultModel !== undefined && !wasActive) throw invalid();
    // Without a replacement key, this known default-selection refusal must precede
    // even the provider rename/model reorder, not become a partial write afterwards.
    if (action.defaultModel !== undefined && !action.secret && !account!.credential.configured) throw unavailable();
    if (catalog && wasActive && action.defaultModel === undefined
      && !catalog.models.some(row => row.id === originalDefault.selection.model)) throw new AccountFailure(409, 'active-account');
    const models: ObjectValue[] = [];
    if (action.op !== 'delete') {
      // A replacement credential at the same URL may represent a different upstream account.
      // Only the submitted bootstrap and the independently owned native default survive it.
      const previousModels = catalog?.models ?? (sameEndpoint && !action.secret ? account!.profile.models : []);
      const preferredId = action.model!;
      const retainedDefault = wasActive && action.defaultModel === undefined ? originalDefault.selection.model : undefined;
      let hasDefault = retainedDefault === preferredId;
      models.push({ id: preferredId });
      // Fill capacity only on the outgoing rows, never on a discovery proof or live owner snapshot.
      const withCapacity = (row: ObjectValue) => {
        if (row.contextWindow !== undefined) return row;
        const contextWindow = tokenPlanContextWindow(action.baseURL!, row.id as string);
        return contextWindow === undefined ? row : { ...row, contextWindow };
      };
      for (const row of previousModels) {
        if (row.id === preferredId) models[0] = row;
        else models.push(withCapacity(row));
        if (row.id === retainedDefault) hasDefault = true;
      }
      models[0] = withCapacity(models[0]);
      if (retainedDefault !== undefined && !hasDefault) models.push(withCapacity({ id: retainedDefault }));
      if (models.length > maxModels) throw new AccountFailure(413, 'limit');
    }
    const native = state.config.native;
    let staged: CredentialGeneration | undefined;
    let changed = false;
    try {
      if (action.secret) staged = await this.stageCredential(state, id, action.secret, authorize);
      const ref = staged?.ref ?? account?.ref;
      const next = action.op === 'delete' ? undefined
        : { api: 'openai-completions', apiKeyEnv: ref!, displayName: action.name!, baseURL: action.baseURL!, models };
      state = await this.writeConfig(state, 'providers', authorize, (raw, current) => {
        const routes = { ...providers(raw) };
        if (account) {
          if (!isDeepStrictEqual(providers(current.providers.user)[id], account.profile)) throw conflict();
          if (catalog) this.assertCatalog(catalog, action, authorize);
          this.exclusive(current, account.ref, id);
        } else if (Object.hasOwn(routes, id) || Object.hasOwn(providers(current.providers.base), id)
          || current.directory.some(row => row.provider === id) || current.routes.some(row => row.id === id)) throw conflict();
        if (staged) {
          this.assertCredential(staged.ref, staged.credentialVersion);
          this.exclusive(current, staged.ref);
        }
        if (next) routes[id] = next;
        else {
          if (current.selection.provider === id) throw new AccountFailure(409, 'active-account');
          delete routes[id];
        }
        return { ...raw, providers: routes };
      });
      changed = true;
      if (next) {
        const saved = state.accounts.find(row => row.id === id);
        if (!saved || !isDeepStrictEqual(saved.profile, next)
          || (staged && (!saved.configured || saved.credentialVersion !== staged.credentialVersion))) throw partial();
        if (wasActive) {
          this.assertDefault(originalDefault, state.config);
          if (action.defaultModel !== undefined || catalog || staged || !sameEndpoint)
            state = await this.setDefault(state, saved, authorize, originalDefault, action.defaultModel ?? originalDefault.selection.model);
        }
      } else if (state.accounts.some(row => row.id === id)) throw partial();
      if (account && (action.op === 'delete' || staged)) await this.retire(account, native, authorize, state);
      this.fresh(state, authorize);
      return { state };
    } catch (error) {
      if (staged) {
        try { await this.retire(staged, native, authorize); }
        catch { throw partial(); } // A now-live or shared reference must never be deleted as rollback.
      }
      if (changed || (error instanceof AccountFailure && error.code === 'partial-failure')) throw partial();
      throw error;
    }
  }

  readonly route: ConnectionFetchRoute = {
    path: '/api/gxde/accounts', methods: ['GET', 'POST'], requestBody: 'buffered',
    fetch: async request => {
      try {
        const authorize = this.authorize(request);
        const url = new URL(request.url);
        if (url.hash || [...url.searchParams].some(([key, value]) => (key !== 'catalog' && key !== 'selection')
          || value !== '1' || url.searchParams.getAll(key).length !== 1)) throw invalid();
        const includeCatalog = url.searchParams.has('catalog');
        const includeSelection = url.searchParams.has('selection');
        if (request.method !== 'GET' && request.method !== 'POST') throw new AccountFailure(405, 'invalid-request');
        if (this.pending >= 32) throw unavailable();
        ++this.pending;
        const operation = this.queue.then(async () => {
          authorize();
          const action = request.method === 'POST' ? await readAction(request) : undefined;
          if (action?.op === 'discover') return this.startDiscovery(action, authorize, request.signal);
          const result: OperationResult = action ? await this.mutate(action, authorize) : { state: await this.read(authorize) };
          try {
            this.fresh(result.state, authorize, result.patches !== undefined || result.retired !== undefined);
            if (result.retired && (this.credentialVersions.get(result.retired.ref) ?? 0) !== result.retired.version) throw partial();
            authorize();
            const response = Response.json(result.patches ?? this.snapshot(result.state, includeCatalog, includeSelection), { headers });
            if (result.retired) this.credentialVersions.delete(result.retired.ref);
            return response;
          } catch (error) {
            if (result.retired) throw partial();
            throw error;
          }
        });
        this.queue = operation.then(() => {}, () => {});
        try {
          const result = await operation;
          if (result instanceof Response) return result;
          const discovery = await result.discovery;
          authorize();
          return Response.json(discovery, { headers });
        } finally { --this.pending; }
      } catch (error) {
        // Native parsers and providers may include credentials in their diagnostics. This is a closed, value-free boundary.
        const failure = error instanceof AccountFailure ? error : new AccountFailure(500, 'mutation-failed');
        return Response.json({ error: { code: failure.code } }, { status: failure.status, headers });
      }
    },
  };
}

export function mountAccounts(ctx: Context): void {
  const service = new AccountRoute(ctx, ctx.connection);
  ctx.effect(() => ctx.connection.fetch.register(service.route), 'gxde-workspace: owner account settings route');
}
