// Installed-only bootstrap for the shared F109 scenario. No workspace checkout is on the module path.
import assert from 'node:assert/strict';
import { mkdir, readFile, readlink, readdir, writeFile } from 'node:fs/promises';
import { join, relative } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const install = '/mnt/host';
const plugin = 'gxde-local-child-cancel';
export const mode = process.argv[2] === 'installed-cancel' ? 'cancel' : 'default';
export const root = { home: process.cwd(), workspace: join(process.cwd(), 'workspace') };
assert.equal(process.execPath, install + '/node_modules/node/bin/node');
assert.equal(process.getuid(), 1000);
assert.equal(process.env.HOME, root.home);
assert.match(root.home, /^\/tmp\/f109-[a-zA-Z0-9_-]+$/);
assert.equal(fileURLToPath(import.meta.url), '/mnt/cases/F109/local-child-installed.mjs');
const proof = JSON.parse(await readFile('/mnt/run/boundary.json', 'utf8'));
assert.equal(proof.mode, mode);
assert.equal(proof.home, root.home);
for (const ns of ['pid', 'net', 'mnt']) {
  assert.equal(await readlink('/proc/self/ns/' + ns), proof.namespaces[ns]);
}
const reopening = proof.siblings === true && process.argv[3] === 'cold';
if (reopening) {
  const hot = JSON.parse(await readFile('/mnt/run/hot.json', 'utf8'));
  assert.equal(hot.status, 'PASS');
  assert.equal(hot.home, root.home);
  assert.notEqual(hot.pid, process.pid);
} else assert.deepEqual(await readdir(root.home), []);
// startHost uses mkdtemp below TMPDIR. Provision only inside the verified empty HOME.
for (const key of ['DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_STATE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
  'XDG_RUNTIME_DIR', 'XDG_CACHE_HOME', 'TMPDIR']) {
  const dir = process.env[key];
  assert.match(relative(root.home, dir), /^[a-z]+$/);
  if (!reopening) await mkdir(dir, { mode: 0o700 });
}
const { installedRuntime, runtimeModule } = await import('/mnt/host/scripts/runtime-manifest.mjs');
const runtime = installedRuntime();
assert.equal(runtime.root, install);
export const resolveModule = name => pathToFileURL(runtimeModule(runtime, name)).href;

export async function boot(patches) {
  const { startHost } = await import('/mnt/host/scripts/start-host.mjs');
  const { localWorkspaceLayer } = await import('/mnt/host/scripts/local-profile.mjs');
  const distribution = localWorkspaceLayer().flatMap(p => p.insert ?? []).filter(row => row.id === plugin);
  assert.equal(distribution.length, 1);
  assert.equal(distribution[0].disabled, true);
  const module = runtimeModule(runtime, 'gxde-plugin-workspace/local-child-cancel');
  assert.equal(distribution[0].name, module);
  const installedPath = relative(install, module);
  assert.equal(installedPath, 'packages/workspace/dist/local-child-cancel.js');
  if (!reopening) await mkdir(root.workspace, { mode: 0o700 });
  const overlay = join(root.home, 'child.patch.json');
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry',
    'product-analytics', 'workspace-changes', 'directory-picker', 'open-in-app', 'ds-harness-remote',
    'gxde-plugin-remote-companion', 'dsh-go-bridge'];
  // The only difference between the two profiles is enabling the *existing* distribution entry by id.
  const optIn = mode === 'cancel' ? [{ id: plugin, disabled: false }] : [];
  const profile = JSON.stringify([
    ...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } }, ...patches, ...optIn,
  ]);
  if (reopening) assert.equal(await readFile(overlay, 'utf8'), profile);
  else await writeFile(overlay, profile, { flag: 'wx', mode: 0o600 });
  const host = await startHost({ args: ['--port', '0'], patchFiles: [overlay] });
  try {
    const { ctx } = host;
    assert.ok(ctx.gxdeWorkspace && ctx.profileContext.name === 'web');
    const origin = new URL(ctx.webApp.getAdvertisedUrl());
    assert.equal(origin.hostname, '127.0.0.1');
    const entries = [...ctx.loader.entries()].filter(row => row.options.id === plugin);
    assert.equal(entries.length, 1);
    const [entry] = entries;
    assert.equal(entry.options.name, pathToFileURL(module).href);
    assert.equal(entry.disabled, mode === 'default');
    if (entry.disabled) assert.ok(!entry.fiber);
    else assert.equal(entry.fiber.state, 2);
    return {
      ctx, close: code => host.shutdown.shutdown(code),
      installation: { product: proof.product, entry: runtime.manifest.entry, profile: ctx.profileContext.name,
        plugin, module: installedPath, sha256: proof.installed[installedPath], declaredDisabled: distribution[0].disabled,
        optIn, disabled: entry.disabled, fiberState: entry.fiber?.state ?? null, loopback: origin.hostname },
    };
  } catch (error) {
    await host.shutdown.shutdown(1);
    throw error;
  }
}
