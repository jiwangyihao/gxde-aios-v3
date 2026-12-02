import type { Context } from '@deepseek-ai/cordis';
import type {} from '@deepseek-ai/dsh-llm';
import { SettingsConflictError, type SettingsPathOp } from '@deepseek-ai/dsh-settings';
import { object } from './accounting.js';
import { text } from './store.js';
import type { Account, ModelWindow } from './types.js';

const positive = (n: unknown): number | null => typeof n === 'number' && Number.isSafeInteger(n) && n > 0 ? n : null;
function member(node: unknown, key: string): unknown {
  return node !== null && typeof node === 'object' && Object.hasOwn(node, key) ? Reflect.get(node, key) : undefined;
}
function at(node: unknown, path: readonly string[]): unknown { return path.reduce<unknown>(member, node); }
function list(profile: unknown): unknown[] { const rows = member(profile, 'models'); return Array.isArray(rows) ? rows : []; }
function modelEntry(profile: unknown, id: string): unknown {
  const rows = list(profile);
  return rows.length ? rows.find(r => member(r, 'id') === id) : member(member(profile, 'modelOverrides'), id);
}

/** The configurable-provider directory, not the GXDE display name or a guessed plugin namespace, owns the edit address. */
function locate(ctx: Context, account: Account, id: string) {
  text(id, 'model id');
  const model = account.models.find(row => row.id === id);
  if (!model) throw new Error('account-cost: model not in this account catalog');
  const provider = account.nativeProvider, runtime = ctx.get('llm'), settings = ctx.get('settings');
  const active = provider !== undefined && runtime?.listProviders().some(row => row.id === provider);
  const owner = active ? runtime!.listConfigurableProviders().find(row => row.provider === provider) : undefined;
  const section = owner && settings?.describe({redactSecrets: true}).find(s => s.ns === owner.settingsNs);
  if (!owner || !section || !settings) return { model, active, runtime };
  const path = owner.settingsPath, profile = at(section.value, path), base = at(section.base, path), user = at(section.user, path);
  const rows = list(profile), index = rows.findIndex(row => member(row, 'id') === id);
  const keyed = rows.length === 0 && (member(profile, 'modelOverrides') !== undefined || owner.declared === false);
  const rowPath = index >= 0 ? [...path, 'models', String(index)] : keyed ? [...path, 'modelOverrides', id] : null;
  const inherited = positive(member(modelEntry(base, id), 'contextWindow'));
  const explicit = positive(member(modelEntry(user, id), 'contextWindow'));
  // DSH persists a whole resolved row when a sibling changes; equal-to-base is not evidence of a distinct override.
  const override = explicit === inherited ? null : explicit;
  return { model, active, runtime, edit: { settings, section, rowPath, index, base, user, inherited, override } };
}

export async function readWindow(ctx: Context, account: Account, id: string, signal?: AbortSignal): Promise<ModelWindow> {
  signal?.throwIfAborted();
  const {model, active, runtime, edit} = locate(ctx, account, id);
  let actual: number | null = null, resolved = false;
  if (active && runtime && account.nativeProvider) {
    try {
      const info = await runtime.resolveModelInfo(account.nativeProvider, id, signal);
      actual = positive(info.context?.contextWindow); resolved = true;
    } catch (error) {
      // Adoption of a catalog row does not register an adapter/model with DSH.
      if (member(error, 'code') !== 'UNKNOWN_MODEL') throw error;
    }
  }
  const inherited = edit?.inherited ?? null, override = edit?.override ?? null;
  const configured = override ?? inherited, known = actual !== null && actual === configured ? actual : null;
  return {accountId:account.id, model:id, nativeProvider:account.nativeProvider ?? null, catalogWindow:model.contextWindowSize ?? null,
    inheritedWindow:inherited, overrideWindow:override, runtimeWindow:actual, knownWindow:known,
    source:known === null ? (actual === null ? 'unknown' : 'adapter-only') : override === null ? 'profile' : 'user-override',
    revision:edit?.section.revision ?? null, writable:!!(resolved && edit?.rowPath && edit.settings.writable)};
}

export async function writeWindow(ctx: Context, account: Account, id: string, tokens: number | null, expectedRevision: number): Promise<void> {
  if (tokens !== null && positive(tokens) === null) throw new RangeError('account-cost: context window must be a positive safe integer');
  if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0) throw new RangeError('account-cost: native settings revision required');
  const {edit} = locate(ctx, account, id);
  if (!edit?.rowPath || !edit.settings.writable) throw new Error('account-cost: no writable native model window for this account and model');
  const {settings, section, rowPath, index, inherited, override} = edit;
  if (section.revision !== expectedRevision) throw new SettingsConflictError(section.ns, expectedRevision, section.revision);
  if (tokens === null && override === null) return;
  const path = [...rowPath, 'contextWindow'];
  let op: SettingsPathOp;
  if (tokens !== null || inherited !== null) op = {op:'set', path, value:tokens ?? inherited};
  else if (index >= 0 && positive(member(list(edit.base)[index], 'contextWindow')) !== null) {
    // Native unset inherits by array index. A user-reordered/new model must NOT inherit a different model's number.
    // Replace this one stored public model row, not the provider, preserving every other field. Never replay a redacted secret.
    const row = modelEntry(edit.user, id);
    if (member(row, 'id') !== id || section.secrets?.some(s => s.set && rowPath.every((k, i) => s.path[i] === k))) {
      throw new Error('account-cost: cannot safely clear the reordered model row');
    }
    const {contextWindow: _removed, ...rest} = object(row);
    op = {op:'set', path:rowPath, value:rest};
  } else if (index < 0 && Object.keys(object(modelEntry(edit.user, id))).length === 1 && modelEntry(edit.base, id) === undefined) {
    op = {op:'unset', path:rowPath};
  } else op = {op:'unset', path};
  await settings.mutate(section.ns, [op], expectedRevision);
}
