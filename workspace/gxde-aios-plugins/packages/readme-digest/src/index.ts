import { createHash } from 'node:crypto';
import { isAbsolute, join } from 'node:path';
import type { Context, Volatile } from '@deepseek-ai/cordis';
import type {} from '@deepseek-ai/cordis-plugin-loader';
import type { CommandInvocation, CommandResult } from '@deepseek-ai/dsh-commands';
import { CommandDefinitionId } from '@deepseek-ai/dsh-commands/brand';
import type { Workspace } from '@deepseek-ai/dsh-workspace';
import z from '@deepseek-ai/schemastery';
import {
  bindLocalDirectory, localInputPath, readLocalRegularFile, type LocalDirectory,
} from '@gxde-aios/plugin-kit/local-input';

export const name = 'gxde-plugin-readme-digest';
export const inject = ['commands', 'workspaceRegistry'];

export interface Config {
  readonly trustedDirectory: string;
}

interface ActiveConfig {
  readonly trustedDirectory: Volatile<string>;
}

export const Config = z.object({
  trustedDirectory: z.string().default('').volatile().description(
    'Installation-owner authorization for one exact absolute workspace directory, without symlinks, dot segments or a trailing separator. '
    + 'Allows only the SHA-256 digest of its README.md, up to 1 MiB (1,048,576 bytes). '
    + 'Empty denies all reads. The directory identity is fixed until this setting changes; clear to revoke, then regrant to renew the same path.',
  ),
});

// Bound memory and I/O per invocation; this is not a configurable expansion of the grant.
const maxReadmeBytes = 1024 * 1024;

function unavailable(): CommandResult {
  return { kind: 'error', text: 'README digest is unavailable.' };
}

async function bindTrustedDirectory(value: string): Promise<LocalDirectory | undefined> {
  try {
    // Validate spelling without filesystem probes, including when the default is empty.
    // Do not normalize an alias into authority for a different registered path.
    if (!isAbsolute(value) || localInputPath(value) !== value) return undefined;
    return await bindLocalDirectory(value);
  } catch {
    // Binding failure is permanent for this configuration, not a lazy retry on invocation.
    // Never surface a filesystem error, which can contain the configured directory.
    return undefined;
  }
}

function registeredWorkspace(ctx: Context, invocation: CommandInvocation): Workspace | undefined {
  const sessionId = invocation.agent.session.id;
  let owner: Workspace | undefined;
  for (const workspace of ctx.workspaceRegistry.list()) {
    if (!workspace.sessionIds.includes(sessionId)) continue;
    if (owner) return undefined;
    owner = workspace;
  }
  return owner;
}

export function apply(ctx: Context, config: ActiveConfig): void {
  // Binding starts on activation and each committed Settings value change, never on a command.
  // Invalid settings settle without rejection and stay denied until the value changes again.
  const bind = () => ({
    controller: new AbortController(),
    binding: bindTrustedDirectory(config.trustedDirectory.get()),
  });
  let authority = bind();
  ctx.effect(() => () => authority.controller.abort());
  ctx.on('loader/volatile-update', paths => {
    if (!paths.some(path => path.length === 1 && path[0] === 'trustedDirectory')) return;
    // Loader has committed the new snapshot. Revoke the old identity before any async work.
    authority.controller.abort();
    authority = bind();
  });

  ctx.commands.register({
    definitionId: CommandDefinitionId('gxde-plugin-readme-digest/readme-digest'),
    name: 'readme-digest',
    description: 'SHA-256 of the authorized workspace README.md (at most 1 MiB). No arguments.',
    // The native registry otherwise records arbitrary text before calling the handler.
    recordInput: false,
    async handler(invocation): Promise<CommandResult> {
      const active = authority;
      if (invocation.rawInput.length !== 0 || active.controller.signal.aborted || invocation.signal.aborted) {
        return unavailable();
      }
      const grant = await active.binding;
      if (!grant || active.controller.signal.aborted || invocation.signal.aborted) return unavailable();

      // Read only this session's unique registered workspace path; presets and user text
      // supply no authority. Other workspace paths and contents are never inspected.
      const owner = registeredWorkspace(ctx, invocation);
      if (!owner || owner.path !== grant.path) return unavailable();

      const signal = AbortSignal.any([active.controller.signal, invocation.signal]);
      let bytes: Buffer;
      try {
        bytes = await readLocalRegularFile(join(grant.path, 'README.md'), maxReadmeBytes, {
          root: grant, signal,
        });
      } catch {
        return unavailable();
      }
      // Reconfiguration, removal, cancellation or membership changes during I/O cannot
      // publish a result from a no-longer-authorized invocation.
      if (signal.aborted) return unavailable();
      const current = registeredWorkspace(ctx, invocation);
      if (!current || current.id !== owner.id || current.path !== grant.path) return unavailable();
      return { kind: 'success', text: createHash('sha256').update(bytes).digest('hex') + '  README.md' };
    },
  });
}
