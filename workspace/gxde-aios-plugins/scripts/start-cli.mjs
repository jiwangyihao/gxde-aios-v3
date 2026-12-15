#!/usr/bin/env node
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { installedRuntime, requireInstalledHost, runtimeModule } from './runtime-manifest.mjs';

const tui = '@deepseek-harness-tui/dsh-tui';
const base = '@deepseek-ai/dsh-base';
const profileName = 'gxde-aios-tui';
const usage = 'Usage: gxde-aios-cli tui [--patch FILE ...] [--] [prompt ...]\n'
  + '       gxde-aios-cli headless [DSH launcher and headless options] [task]\n'
  + '       gxde-aios-cli acp (--new | --resume ID | --list) [--name LABEL] [--patch FILE ...] [--prompt TEXT]\n'
  + 'tui requires an interactive Linux terminal. For pipes or JSON output, use headless.\n';

// The upstream TUI skips unrecognized flags. Do not submit their values as a prompt.
function tuiArguments(args) {
  const patchFiles = [];
  let i = 0;
  while (args[i] === '--patch') {
    const file = args[i + 1];
    if (!file || file.startsWith('-')) throw new Error('--patch needs a file path');
    patchFiles.push(file);
    i += 2;
  }
  const inner = args.slice(i);
  for (const token of inner) {
    if (token === '--') break;
    if (token.startsWith('-')) throw new Error(`unsupported tui option: ${token.split('=', 1)[0]}; use -- before literal prompt text`);
  }
  return { patchFiles, args: inner };
}

async function main([mode, ...args]) {
  if ((mode === '--help' || mode === '-h') && !args.length ||
      mode === 'tui' && args.length === 1 && ['--help', '-h'].includes(args[0])) {
    process.stdout.write(usage);
    return;
  }
  if (!['tui', 'headless', 'acp'].includes(mode)) throw new Error(usage.trimEnd());
  const runtime = installedRuntime();
  if (!runtime) throw new Error('the packaged DSH runtime is required; run the installed gxde-aios-cli');
  requireInstalledHost(runtime);
  if (mode === 'acp') {
    const { runAcp } = await import('./acp-client.mjs');
    return runAcp(runtime, args);
  }
  if (mode === 'headless') {
    const { runCli } = await import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh/lib/bin.js')).href);
    return runCli(); // Keep the parser, argv, stdio, signals and exit status in the native process.
  }
  const options = tuiArguments(args);
  if (process.platform !== 'linux') throw new Error('this managed tui is supported on Linux only');
  if (!process.stdin.isTTY || !process.stdout.isTTY) throw new Error('tui requires a terminal on both stdin and stdout; use headless for pipes');
  runtimeModule(runtime, tui + '/cordis.patch.yml');
  const { initProfile, loadLayeredEnv, loadProfileDirectory, resolveProfileDir } = await import('@deepseek-ai/dsh-app-boot');
  const { runProfile } = await import('@deepseek-ai/dsh/profile-boot');
  const dir = resolveProfileDir(profileName);
  const installAnchor = join(runtime.root, 'package.json');
  initProfile(dir, [base, tui]); // Native first-run initialization preserves existing profile files.
  const profile = loadProfileDirectory('dsh', dir, installAnchor);
  for (const name of [base, tui]) {
    if (!profile.layers.some(layer => layer.packageName === name)) {
      const skipped = profile.skippedBundles.find(bundle => bundle.packageName === name);
      throw new Error(`${name}: ${skipped?.reason ?? `not enabled in profile ${profileName}`}`);
    }
  }
  const { ctx, shutdown } = await runProfile({ profile: profileName, resolvedProfile: { profile, installAnchor },
    environment: loadLayeredEnv('dsh'), ...options });
  const loader = ctx.get('loader');
  if (loader) for (const entry of loader.entries()) {
    if (entry.options.id === 'dsh-tui' && entry.options.name === tui && !entry.disabled && entry.fiber?.state === 2) return;
  }
  process.stderr.write('gxde-aios-cli: the dsh-tui renderer is not active in this profile\n');
  await shutdown.shutdown(1);
}

try { await main(process.argv.slice(2)); }
catch (error) {
  process.stderr.write(`gxde-aios-cli: ${error.message}\n`);
  process.exitCode = 1;
}
