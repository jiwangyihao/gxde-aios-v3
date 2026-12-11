#!/usr/bin/env node
// Native lifecycle checks for the installed ModelScope bundle. Production files
// are not patched, modules are not redirected, and no vendor requests are made.
// Usage: <installed-node> modelscope-profile-lifecycle-checks.mjs <installed-host> <private-output>
import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, realpath, writeFile } from 'node:fs/promises';
import { createRequire, syncBuiltinESMExports } from 'node:module';
import net from 'node:net';
import { isAbsolute, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { contextHome } from './context-host.mjs';

const script = fileURLToPath(import.meta.url);
const pkg = 'gxde-plugin-modelscope';
const ns = 'gxde-modelscope';
const model = { id: 'synthetic-owner/lifecycle-chat', name: 'Synthetic saved model', contextWindow: 4096, maxTokens: 128, input: ['text'] };
const updated = { ...model, name: 'Synthetic updated model', maxTokens: 256 };
const digest = value => createHash('sha256').update(value).digest('hex');
const receipt = result => ({ changed: result.changed, application: result.application,
  stage: result.stage, target: result.target, ...(result.enabled === undefined ? {} : { enabled: result.enabled }),
  ...(result.restartReason === undefined ? {} : { restartReason: result.restartReason }) });

async function exercise(phase, runtime) {
  const fresh = phase === 'install' || phase === 'pre-disabled';
  const { home } = await contextHome(fresh ? 'restartable' : 'reopen');
  const bin = join(home, 'empty-bin');
  if (fresh) await mkdir(bin, { mode: 0o700 });
  process.env.PATH = bin;
  const deny = () => { throw new Error('Lifecycle test denied external I/O'); };
  globalThis.fetch = deny;
  net.Socket.prototype.connect = deny;
  for (const method of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork']) {
    const original = childProcess[method];
    childProcess[method] = function (program, args, options) {
      assert.ok(method === 'spawnSync' && program === 'systemd-run' && options?.env?.PATH === bin,
        'Lifecycle test denies unrelated subprocesses');
      return original.call(this, program, args, options);
    };
  }
  syncBuiltinESMExports();
  const require = createRequire(join(runtime, 'package.json'));
  const { prepareProfile } = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh/profile-boot')).href);
  const { readProfileManifest, writeProfileBundles } = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-app-boot')).href);
  if (phase === 'pre-disabled') {
    // Separate admission case: the native profile already records this installed
    // package as disabled before GXDE's first provisioning. No provider row is inserted.
    const profile = prepareProfile('web');
    const manifest = readProfileManifest('dsh', profile.dir);
    writeProfileBundles(profile.dir, { ...manifest,
      dependencies: { ...manifest.dependencies, [pkg]: '0.1.0' },
      userMetadata: { modelscopeLifecycle: 'retained' },
    }, manifest.dsh.profile.bundles.filter(name => name !== pkg));
  }
  const safety = join(home, 'no-external-services.patch.json');
  if (fresh) await writeFile(safety, JSON.stringify([
    ...['session-title-llm', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
      'workspace-changes', 'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]), { flag: 'wx', mode: 0o600 });
  const { startHost } = await import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')).href);
  const host = await startHost({ args: ['--port', '0'], patchFiles: [safety] });
  try {
    const { ctx } = host;
    const profile = prepareProfile('web');
    const manifest = readProfileManifest('dsh', profile.dir);
    const native = ctx.get('pluginManager');
    assert.ok(native, 'Installed native pluginManager is required');
    const active = !['disabled', 'removed', 'pre-disabled'].includes(phase);
    assert.equal(ctx.llm.listConfigurableProviders().some(row => row.provider === 'modelscope'), active);
    assert.equal(ctx.llm.listProviders().some(row => row.id === 'modelscope'), active);
    assert.equal(ctx.get('profileContext').startedBundles.includes(pkg), active);
    assert.equal(manifest.gxdeHost.modelscope.version, 1);
    assert.equal(manifest.dsh.profile.bundles.includes(pkg), active);
    const forms = () => ctx.settings.describe().find(row => row.ns === ns);
    let change;
    let settingsDigest;
    if (active) {
      assert.ok(ctx.settings.writable && forms());
      assert.deepEqual(forms().value.providers.modelscope.models, phase === 'install' ? [] : [phase === 'update' ? model : updated]);
      if (phase === 'install' || phase === 'update') {
        await ctx.settings.mutate(ns, [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: [phase === 'install' ? model : updated] }], forms().revision);
      }
      const selected = phase === 'install' ? model : updated;
      assert.deepEqual(forms().value.providers.modelscope.models, [selected]);
      assert.ok((await ctx.llm.listModels('modelscope')).some(row => row.id === selected.id && row.name === selected.name));
      settingsDigest = digest(await readFile(profile.patchPath));
      if (phase === 'update') change = await native.setBundleEnabled(pkg, false);
      if (phase === 'reenabled') change = await native.removeBundle(pkg);
    } else {
      assert.equal(forms(), undefined);
      settingsDigest = digest(await readFile(profile.patchPath));
      if (phase === 'disabled') change = await native.setBundleEnabled(pkg, true);
      if (phase === 'pre-disabled') {
        assert.equal(manifest.gxdeHost.modelscope.mode, 'disabled');
        assert.equal(manifest.userMetadata.modelscopeLifecycle, 'retained');
        assert.equal(manifest.dependencies[pkg], '0.1.0');
      }
    }
    if (change) {
      assert.equal(change.changed, true);
      assert.ok(['applied', 'restart-required'].includes(change.application), JSON.stringify(change));
      assert.equal(change.error, undefined);
    }
    const after = readProfileManifest('dsh', profile.dir);
    if (phase === 'update' || phase === 'reenabled') assert.equal(after.dsh.profile.bundles.includes(pkg), false);
    if (phase === 'disabled') assert.equal(after.dsh.profile.bundles.includes(pkg), true);
    if (phase === 'removed') assert.ok(!Object.hasOwn(after.dependencies ?? {}, pkg));
    process.stdout.write('GXDE_MODELSCOPE_LIFECYCLE_RESULT ' + JSON.stringify({ phase, active,
      provisioning: manifest.gxdeHost.modelscope, settingsDigest,
      ...(change ? { receipt: receipt(change) } : {}), selectedAfter: after.dsh.profile.bundles.includes(pkg),
      transport: 'no vendor or synthetic inference request', authority: 'native Host-owned settings and pluginManager' }) + '\n');
  } finally {
    await host.shutdown.shutdown(0);
  }
}

async function run() {
  assert.equal(process.argv.length, 4);
  const [runtimeArg, evidence] = process.argv.slice(2);
  assert.ok(isAbsolute(runtimeArg) && isAbsolute(evidence));
  const runtime = await realpath(runtimeArg);
  const manifest = JSON.parse(await readFile(join(runtime, 'gxde-host-runtime.json')));
  const node = await realpath(join(runtime, manifest.node));
  assert.equal(await realpath(process.execPath), node);
  assert.ok(manifest.versions[pkg]);
  await mkdir(evidence, { recursive: true, mode: 0o700 });
  const owned = await mkdtemp(join(evidence, 'modelscope-native-lifecycle-'));
  const home = join(owned, 'home');
  const preDisabledHome = join(owned, 'pre-disabled-home');
  await Promise.all([home, preDisabledHome].map(path => mkdir(path, { mode: 0o700 })));
  const reports = [];
  for (const phase of ['install', 'update', 'disabled', 'reenabled', 'removed', 'pre-disabled']) {
    const childHome = phase === 'pre-disabled' ? preDisabledHome : home;
    const result = await new Promise((resolve, reject) => {
      const process = childProcess.spawn(node, [script, '--child', phase, runtime], { cwd: childHome,
        env: { HOME: childHome, DSH_HOME: join(childHome, 'dsh'), DSH_AGENTS_HOME: join(childHome, 'agents'), PATH: '', LANG: 'C.UTF-8',
          MODELSCOPE_ACCESS_TOKEN: 'synthetic-lifecycle-not-a-vendor-token', DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true' },
        stdio: ['ignore', 'pipe', 'pipe'] });
      let stdout = '', stderr = '';
      process.stdout.setEncoding('utf8').on('data', text => { stdout += text; });
      process.stderr.setEncoding('utf8').on('data', text => { stderr += text; });
      const timer = setTimeout(() => process.kill('SIGKILL'), 25_000);
      process.once('error', reject);
      process.once('close', code => {
        clearTimeout(timer);
        const marker = 'GXDE_MODELSCOPE_LIFECYCLE_RESULT ';
        const line = stdout.split('\n').find(line => line.startsWith(marker));
        if (code !== 0 || !line) reject(new Error(`Lifecycle ${phase} failed (${code})\n${stderr}\n${stdout}`));
        else resolve(JSON.parse(line.slice(marker.length)));
      });
    });
    reports.push(result);
  }
  assert.notEqual(reports[0].settingsDigest, reports[1].settingsDigest);
  assert.equal(reports[1].settingsDigest, reports[2].settingsDigest, 'Disabling must preserve saved model configuration');
  assert.equal(reports[1].settingsDigest, reports[3].settingsDigest, 'Re-enabling must reuse saved model configuration');
  const result = { package: pkg, version: manifest.versions[pkg], node: manifest.versions.node, reports };
  await writeFile(join(owned, 'results.json'), JSON.stringify(result, null, 2) + '\n', { mode: 0o600 });
  process.stdout.write(JSON.stringify(result, null, 2) + '\n');
}

if (process.argv[2] === '--child') await exercise(process.argv[3], process.argv[4]);
else await run();
