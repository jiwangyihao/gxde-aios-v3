#!/usr/bin/env node
import { readFileSync } from 'node:fs';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { registerHooks } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setImmediate } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';
import { installedRuntime, requireInstalledHost, requireInstalledNode, requireInstalledComputerUse } from './runtime-manifest.mjs';
import { guardNativeComputerUse, requireWindowsConsent } from './computer-use-runtime.mjs';

/** Start the stock web profile; user overlays precede the installation-owned helper binding. */
export function startHost(options = {}) {
  return launchHost(options);
}

async function launchHost({ browserUse = false, computerUse = false, restrictedExtensions = false, args = [], patchFiles = [] }, startupSignal) {
  if (typeof computerUse !== 'boolean') throw new TypeError('computerUse must be an explicit local boolean selection');
  if (typeof restrictedExtensions !== 'boolean') throw new TypeError('restrictedExtensions must be an explicit local boolean selection');
  if (restrictedExtensions && (process.platform !== 'linux' || process.arch !== 'x64')) throw new Error('F107_ISOLATION: this restricted command build requires Linux x64');
  const runtime = installedRuntime();
  if (runtime) requireInstalledHost(runtime);
  if (restrictedExtensions && !runtime?.manifest.restrictedCommands) throw new Error('F107_ISOLATION: install a Host packaged with --restricted-commands');
  const computerUseBinding = computerUse ? requireInstalledComputerUse(runtime) : null;
  if (runtime) guardNativeComputerUse(runtime.root);
  // Let the private pipe deliver EOF queued during synchronous payload checks.
  if (startupSignal) {
    await setImmediate();
    startupSignal.throwIfAborted();
    if (runtime) shareDesktopSchemas(runtime.root);
  }
  const [{ loadLayeredEnv, loadOptionalPatches, loadOverlayPatches }, { INSTALL_ANCHOR, homePatchPath, prepareProfile, runProfile }, { localProfile, prepareRemoteCompanionProfile, prepareModelScopeProfile, prepareComputerUseProfile }] = await Promise.all([
    import('@deepseek-ai/dsh-app-boot'), import('@deepseek-ai/dsh/profile-boot'), import('./local-profile.mjs'),
  ]);
  startupSignal?.throwIfAborted();
  // Native runProfile publishes this application-owned snapshot before mounting any entry.
  // Keep the original environment lookup closures; configuration and process.env cannot select this capability.
  const environment = Object.freeze({
    ...loadLayeredEnv('dsh'),
    gxdeComputerUse: Object.freeze(!computerUseBinding ? { version: 1, enabled: false }
      : process.platform === 'linux'
        ? { version: 1, enabled: true, helperPath: computerUseBinding.helperPath,
          helperSha256: runtime.manifest.computerUse.helperSha256 }
        : { version: 1, enabled: true, provider: computerUseBinding.providerName }),
  });
  const homeOverlays = loadOptionalPatches('dsh', homePatchPath()) ?? [];
  const userOverlays = patchFiles.flatMap(path => loadOverlayPatches('dsh', path));
  const prepared = prepareProfile('web');
  // Diagnose visible unselected entries before Remote provisioning can write the user's profile.
  // Include/reload admission is enforced by the provider against the root snapshot, not this scan.
  if (!computerUse) prepareComputerUseProfile(prepared, runtime, { overlays: [...homeOverlays, ...userOverlays] });
  // Supply functions receive launch layers only to avoid duplicate registrations;
  // only profile-owned selections/rows may become a durable reuse decision.
  const providers = prepareModelScopeProfile(prepared, INSTALL_ANCHOR, [...homeOverlays, ...userOverlays]);
  const remote = prepareRemoteCompanionProfile(providers, INSTALL_ANCHOR, [...homeOverlays, ...userOverlays]);
  if (startupSignal) {
    await setImmediate();
    startupSignal.throwIfAborted();
  }
  const patches = localProfile({ browserUse, remoteCompanion: remote.remoteCompanion,
    browserProfile: remote.profile, browserHome: homeOverlays, browserOverlays: userOverlays });
  // Bind selected entries against the same complete patch order that runProfile will apply.
  const admitted = computerUse ? prepareComputerUseProfile(remote.profile, runtime, {
    computerUse, binding: computerUseBinding, overlays: [...homeOverlays, ...patches, ...userOverlays],
  }) : { profile: remote.profile, patches: [] };
  const profile = admitted.profile;
  const computerUsePatches = admitted.patches;
  const directory = await mkdtemp(join(tmpdir(), 'gxde-aios-host-'));
  try {
    const overlay = join(directory, 'distribution.patch.json');
    await writeFile(overlay, JSON.stringify(patches), { mode: 0o600, flag: 'wx' });
    const binding = join(directory, 'computer-use.patch.json');
    if (computerUsePatches.length) await writeFile(binding, JSON.stringify(computerUsePatches), { mode: 0o600, flag: 'wx' });
    startupSignal?.throwIfAborted();
    // runProfile reads overlays into its native profile context before returning.
    // The stock loader, authentication, readiness and shutdown remain authoritative.
    const host = await runProfile({
      profile: 'web',
      environment,
      startupSignal,
      resolvedProfile: { profile, installAnchor: INSTALL_ANCHOR },
      patchFiles: [overlay, ...patchFiles, ...(computerUsePatches.length ? [binding] : [])],
      args: ['--no-open', '--host', '127.0.0.1', ...args],
    });
    try {
      if (startupSignal?.aborted) return host;
      if (computerUse && process.platform === 'win32') requireWindowsConsent(host.ctx);
      if (restrictedExtensions) {
        const {attachRestrictedControl} = await import('./restricted-control.mjs');
        await attachRestrictedControl(host.ctx);
      }
    } catch (cause) {
      await host.shutdown.shutdown(1);
      throw cause;
    }
    return host;
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

// Windows materializes a private copy of the same locked Zod tree per DSH
// package. Node caches by URL, so otherwise each copy compiles every locale.
function shareDesktopSchemas(root) {
  const scope = pathToFileURL(join(root, 'node_modules', '@deepseek-ai')).href + '/';
  const entries = new Map();
  registerHooks({ resolve(specifier, context, next) {
    const resolved = next(specifier, context);
    if ((specifier !== 'zod' && !specifier.startsWith('zod/')) || !resolved.url.startsWith(scope)) return resolved;
    // Respect Node's exports/conditions, the separate root Zod and external plugins.
    const match = /^([^/]+\/node_modules\/zod\/)(.+)$/.exec(resolved.url.slice(scope.length));
    if (!match || !context.parentURL?.startsWith(scope)) return resolved;
    const metadata = new URL(scope + match[1] + 'package.json');
    const { name, version } = JSON.parse(readFileSync(metadata, 'utf8'));
    if (name !== 'zod' || !version) return resolved;
    const key = `${version}:${match[2]}`;
    const shared = entries.get(key);
    if (shared) return { ...resolved, url: shared };
    entries.set(key, resolved.url);
    return resolved;
  } });
}

async function runWindowsDesktop(options) {
  // Only OwnedEngine holds the write end. Observe EOF before any Host work,
  // not just after runProfile has mounted every plugin and published readiness.
  const owner = new AbortController();
  let pipeError;
  const closed = new Promise(resolve => {
    const stop = () => { owner.abort(); resolve(); };
    process.stdin.once('end', stop);
    process.stdin.once('error', error => { pipeError = error; stop(); });
  });
  process.stdin.resume();
  try {
    const host = await launchHost(options, owner.signal);
    await closed;
    await host.shutdown.shutdown(pipeError ? 1 : 0);
  } catch (error) {
    // boot wraps a cancelled loader wait after disposing its partial tree.
    const { aborted, reason } = owner.signal;
    if (!aborted || (error !== reason && error?.cause !== reason)) throw error;
  } finally {
    process.stdin.destroy();
  }
  if (pipeError) throw pipeError;
}

function launchOptions(argv) {
  const options = { browserUse: false, computerUse: false, restrictedExtensions: false, args: [], patchFiles: [] };
  let index = argv[0] === 'web' ? 1 : 0;
  if (index === 0 && argv[0] && !argv[0].startsWith('-')) {
    throw new TypeError('gxde-aios-host supports the official web profile only');
  }
  for (; index < argv.length; index++) {
    const argument = argv[index];
    if (argument === '--browser-use') options.browserUse = true;
    else if (argument === '--computer-use') options.computerUse = true;
    else if (argument === '--restricted-extensions') options.restrictedExtensions = true;
    else if (argument === '--patch') {
      const path = argv[++index];
      if (!path || path.startsWith('--')) throw new TypeError('--patch needs a file path');
      options.patchFiles.push(path);
    } else options.args.push(argument);
  }
  return options;
}

if (import.meta.main) {
  const argv = process.argv.slice(2);
  if (argv.includes('--help') || argv.includes('-h')) {
    process.stdout.write('Usage: gxde-aios-host [web] [--browser-use] [--computer-use] [--restricted-extensions] [--patch FILE] [web options]\n'
      + 'Optional Linux x64 restricted commands: use a Host packaged with --restricted-commands, start with --restricted-extensions. Local administration:\n'
      + '  gxde-aios-host extension install FILE | list | enable|disable|remove ID SHA256\n'
      + '  gxde-aios-host extension grant ID SHA256 read|write|get RESOURCE TARGET | revoke ID SHA256 read|write|get RESOURCE\n'
      + 'Starts official dsh-base/web with Portal, Todo and the native account balance panel.\n'
      + 'Balance uses DSH credentials. To add a New API balance, supply --patch FILE with an overlay row\n'
      + '  {"id":"gxde-plugin-balance","config":{"gateway":{"origin":"https://gateway.example","credentialRef":"RELAY_API_KEY"}}}.\n'
      + 'Leave gateway.source as "token" (default) for key quota, or set it to "dashboard" for account usage, not remaining balance.\n'
      + 'Use a dedicated credential reference, never a key value. Open 账户余额 in the desktop extensions.\n'
      + 'Remote companion uses native local pairing/settings; configure its Server URL there to opt in.\n'
      + 'Remote terminals, model tools, host control and Codex/ACP backends are disabled by default.\n'
      + 'Browser use is off by default; --browser-use enables the official isolated Chromium backend.\n'
      + 'Computer Use is off by default; --computer-use requires the installed platform backend.\n'
      + '  gxde-aios-host --check-computer-use   Check this installation without starting a profile or requesting consent.\n'
      + 'It does not grant desktop consent, confirm input or enable Computer Use through Remote pairing.\n'
      + 'Remaining options go to DSH web, including --host, --port and --no-open.\n');
  } else if (argv.includes('--check-computer-use')) {
    try {
      if (argv.length !== 1) throw new TypeError('--check-computer-use must be used alone');
      const runtime = installedRuntime();
      if (runtime) requireInstalledNode(runtime);
      requireInstalledComputerUse(runtime);
      const { schemaVersion, package: packageName, provider } = runtime.manifest.computerUse;
      process.stdout.write(JSON.stringify({ schemaVersion, platform: process.platform, arch: process.arch, package: packageName, provider }) + '\n');
    } catch (error) {
      process.stderr.write('gxde-aios-host: ' + error.message + '\n');
      process.exitCode = 1;
    }
  } else if (argv[0] === 'extension') {
    const {extensionCLI} = await import('./restricted-control.mjs');
    process.exitCode = await extensionCLI(argv.slice(1));
  } else {
    try {
      const desktop = process.platform === 'win32' && argv[0] === '--windows-desktop-stdin';
      if (desktop) await runWindowsDesktop(launchOptions(argv.slice(1)));
      else await startHost(launchOptions(argv));
    } catch (error) {
      process.stderr.write('gxde-aios-host: ' + (error instanceof Error ? error.message : String(error)) + '\n');
      process.exitCode = 1;
    }
  }
}
