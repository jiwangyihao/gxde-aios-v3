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

const headers = { 'Cache-Control': 'no-store' };
const accountId = /^gxde-account-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const maxAccounts = 64;
const maxModels = 64;
const maxBodyBytes = 24 * 1024;
const modelFields = ['id', 'name', 'contextWindow', 'maxTokens', 'input', 'pricing', 'priceDescription', 'reasoningEfforts', 'compat'];
type ObjectValue = Record<string, unknown>;
type Authorize = () => void;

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
  op: 'create' | 'edit' | 'delete' | 'switch';
  revision: number;
  defaultRevision: number;
  id?: string;
  name?: string;
  baseURL?: string;
  model?: string;
  secret?: string;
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
  if (input.op !== 'create' && input.op !== 'edit' && input.op !== 'delete' && input.op !== 'switch') throw invalid();
  const editing = input.op === 'create' || input.op === 'edit';
  if (!only(input, [...base, ...(input.op === 'create' ? [] : ['id']), ...(editing ? ['name', 'baseURL', 'model', 'secret'] : [])])) throw invalid();
  const result: Action = { op: input.op, revision: input.revision, defaultRevision: input.defaultRevision };
  if (input.op !== 'create') {
    if (typeof input.id !== 'string' || !accountId.test(input.id)) throw invalid();
    result.id = input.id;
  }
  if (editing) {
    result.name = text(input.name, 128);
    result.baseURL = endpoint(input.baseURL);
    result.model = text(input.model, 256);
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
interface State { config: Configuration; accounts: ManagedAccount[] }
interface Snapshot {
  accounts: { id: string; name: string; baseURL: string; model: string; configured: boolean }[];
  activeId: string;
  revision: number;
  defaultRevision: number;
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

/** No persistence here: rows, credentials and defaults are always reconstructed from their native owners. */
class AccountRoute {
  private queue: Promise<void> = Promise.resolve();
  private pending = 0;
  private closed = false;
  private credentialVersions = new Map<string, number>();
  private last?: { config: Configuration; accountFacts: unknown; defaultFacts: unknown; revision: number; defaultRevision: number };

  constructor(private readonly ctx: Context, private readonly connection: HostConnectionHandle) {
    ctx.effect(() => () => { this.closed = true; });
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
      const route = config.directory.find(row => row.provider === id);
      const owned = route?.settingsNs === config.providers.ns && route.declared === true && route.error === undefined
        && isDeepStrictEqual(route.settingsPath, ['providers', id]) && config.routes.some(row => row.id === id);
      let serviceable = false;
      if (owned) {
        try {
          const model = await config.native.llm.resolveModelInfo(id, models[0].id as string);
          serviceable = model.provider === id && model.id === models[0].id;
        } catch { /* A native catalog refusal is an unconfigured route, never a fabricated working account. */ }
      }
      accounts.push({ id, profile: { ...raw, models }, ref, name, baseURL, model: models[0].id as string,
        configured: credential.configured && serviceable, credential, credentialVersion });
    }
    if (accounts.length > maxAccounts) throw new AccountFailure(413, 'limit');
    const state = { config, accounts };
    this.fresh(state, authorize);
    return state;
  }

  private fresh(state: State, authorize: Authorize): Configuration {
    authorize();
    const current = this.inspect();
    if (!sameConfiguration(state.config, current)
      || state.accounts.some(row => row.credentialVersion !== (this.credentialVersions.get(row.ref) ?? 0))) throw conflict();
    return current;
  }

  private snapshot(state: State): Snapshot {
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
    return { accounts: accounts.map(({ id, name, baseURL, model, configured }) => ({ id, name, baseURL, model, configured })),
      activeId: accounts.find(row => row.id === config.selection.provider && row.model === config.selection.model)?.id ?? '',
      revision: rev, defaultRevision: def };
  }

  private async stageCredential(state: State, id: string, secret: string, authorize: Authorize): Promise<CredentialRef> {
    const ref = `${referencePrefix(id)}${randomUUID().replaceAll('-', '_').toUpperCase()}` as CredentialRef;
    await withFileLock(join(state.config.native.profile.dir, 'package.json'), async () => {
      const config = this.fresh(state, authorize);
      this.exclusive(config, ref);
      const before = await config.native.credentials.describe(ref);
      this.fresh(state, authorize);
      if (before.configured || !before.writable) throw conflict();
      try {
        await config.native.credentials.set(ref, secret);
        const after = await config.native.credentials.describe(ref);
        this.fresh(state, authorize);
        if (!after.configured || !after.writable || after.source !== 'file') throw partial();
      } catch (error) {
        // The new reference is not live yet. Remove it under the same profile fence or report an uncertain partial write.
        try {
          authorize();
          const current = this.inspect();
          if (!sameNative(config.native, current.native)) throw conflict();
          this.exclusive(current, ref);
          await config.native.credentials.unset(ref);
          if ((await config.native.credentials.describe(ref)).configured) throw partial();
          this.credentialVersions.delete(ref);
        } catch { throw partial(); }
        throw error instanceof AccountFailure ? error : new AccountFailure(500, 'mutation-failed');
      }
    });
    return ref;
  }

  private async retire(ref: CredentialRef, native: Native, authorize: Authorize, expected?: State): Promise<void> {
    // Same lock used by ConfigEditor: another native writer cannot adopt a reference between the scan and unset.
    await withFileLock(join(native.profile.dir, 'package.json'), async () => {
      authorize();
      const config = expected ? this.fresh(expected, authorize) : this.inspect();
      if (!sameNative(native, config.native)) throw conflict();
      this.exclusive(config, ref);
      const info = await native.credentials.describe(ref);
      authorize();
      if (!info.writable || (info.configured && info.source !== 'file')) throw conflict();
      await native.credentials.unset(ref);
      const after = await native.credentials.describe(ref);
      if (after.configured) throw partial();
      this.credentialVersions.delete(ref);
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
      const actual = kind === 'providers' ? after.config.providerEntry : after.config.defaultEntry;
      if (!sameIdentity(actual, entry) || !isDeepStrictEqual(actual.options.config ?? {}, intended)) throw partial();
      return after;
    } catch (error) {
      if (attempted) throw partial();
      throw error;
    }
  }

  private assertDefault(expected: Configuration, current: Configuration): void {
    if (!sameNative(expected.native, current.native) || !sameIdentity(expected.defaultEntry, current.defaultEntry)
      || !sameIdentity(expected.defaultFiber, current.defaultFiber) || !isDeepStrictEqual(expected.defaults, current.defaults)
      || !isDeepStrictEqual(expected.selection, current.selection)) throw conflict();
  }

  private async setDefault(state: State, account: ManagedAccount, authorize: Authorize,
    expectedDefault: Configuration = state.config): Promise<State> {
    this.assertDefault(expectedDefault, state.config);
    if (!account.configured) throw unavailable();
    await state.config.native.llm.resolveCallConfig({ ...expectedDefault.selection, provider: account.id, model: account.model });
    this.fresh(state, authorize);
    const after = await this.writeConfig(state, 'defaults', authorize, (raw, current) => {
      // A provider edit cannot adopt a newer default revision and switch another writer's selection back.
      this.assertDefault(expectedDefault, current);
      return { ...raw, provider: account.id, model: account.model };
    });
    if (after.config.selection.provider !== account.id || after.config.selection.model !== account.model) throw partial();
    return after;
  }

  private async mutate(action: Action, authorize: Authorize): Promise<Snapshot> {
    let state = await this.read(authorize);
    const before = this.snapshot(state);
    if (action.revision !== before.revision || action.defaultRevision !== before.defaultRevision) throw conflict();
    const account = action.op === 'create' ? undefined : state.accounts.find(row => row.id === action.id);
    if (action.op !== 'create' && !account) throw new AccountFailure(404, 'not-found');
    if (action.op === 'switch') return this.snapshot(await this.setDefault(state, account!, authorize));
    if (action.op === 'delete' && state.config.selection.provider === account!.id) throw new AccountFailure(409, 'active-account');
    if (action.op === 'create' && state.accounts.length >= maxAccounts) throw new AccountFailure(413, 'limit');
    if (action.op === 'edit' && new URL(action.baseURL!).href !== new URL(account!.baseURL).href && !action.secret) throw invalid();
    const id = account?.id ?? `gxde-account-${randomUUID()}`;
    const wasActive = state.config.selection.provider === id;
    const originalDefault = state.config;
    const native = state.config.native;
    let staged: CredentialRef | undefined;
    let changed = false;
    try {
      if (action.secret) staged = await this.stageCredential(state, id, action.secret, authorize);
      const ref = staged ?? account?.ref;
      let next: ObjectValue | undefined;
      if (action.op !== 'delete') {
        const previousModels = account?.profile.models ?? [];
        const selected = previousModels.find(row => row.id === action.model) ?? { id: action.model! };
        const models = [selected, ...previousModels.filter(row => row.id !== action.model)];
        if (models.length > maxModels) throw new AccountFailure(413, 'limit');
        next = { api: 'openai-completions', apiKeyEnv: ref!, displayName: action.name!, baseURL: action.baseURL!, models };
      }
      state = await this.writeConfig(state, 'providers', authorize, (raw, current) => {
        const routes = { ...providers(raw) };
        if (account) {
          if (!isDeepStrictEqual(providers(current.providers.user)[id], account.profile)) throw conflict();
          this.exclusive(current, account.ref, id);
        } else if (Object.hasOwn(routes, id) || Object.hasOwn(providers(current.providers.base), id)
          || current.directory.some(row => row.provider === id) || current.routes.some(row => row.id === id)) throw conflict();
        if (staged) this.exclusive(current, staged);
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
        if (!saved || !isDeepStrictEqual(saved.profile, next) || (staged && !saved.configured)) throw partial();
        if (wasActive) {
          this.assertDefault(originalDefault, state.config);
          if (state.config.selection.model !== saved.model) state = await this.setDefault(state, saved, authorize, originalDefault);
        }
      } else if (state.accounts.some(row => row.id === id)) throw partial();
      if (account && (action.op === 'delete' || staged)) await this.retire(account.ref, native, authorize, state);
      this.fresh(state, authorize);
      return this.snapshot(state);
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
        if (new URL(request.url).search || new URL(request.url).hash) throw invalid();
        if (request.method !== 'GET' && request.method !== 'POST') throw new AccountFailure(405, 'invalid-request');
        if (this.pending >= 32) throw unavailable();
        ++this.pending;
        const operation = this.queue.then(async () => {
          authorize();
          const result = request.method === 'GET' ? this.snapshot(await this.read(authorize))
            : await this.mutate(await readAction(request), authorize);
          authorize();
          return Response.json(result, { headers });
        });
        this.queue = operation.then(() => {}, () => {});
        try { return await operation; } finally { --this.pending; }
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
