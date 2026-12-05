// Read-only witness loaded by the actual installed Host through its ordinary patch entry.
import assert from 'node:assert/strict';
import { readFileSync, realpathSync, renameSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { isAbsolute, join, relative } from 'node:path';

export const name = 'gxde-installed-remote-observer';
export const inject = ['gxdeRemoteCompanion', 'dshRemote', 'connection', 'webApp'];

import { pathToFileURL } from 'node:url';

export async function apply(ctx) {
  const root = realpathSync(process.env.GXDE_REMOTE_WITNESS_RUNTIME);
  const output = process.env.GXDE_REMOTE_WITNESS_STATE;
  const nodePackage = JSON.parse(readFileSync(join(root, 'node_modules/node/package.json'), 'utf8'));
  assert.equal(realpathSync(process.execPath), realpathSync(join(root, 'node_modules/node', nodePackage.bin.node)));
  assert.equal(realpathSync(process.argv[1]), realpathSync(process.env.GXDE_REMOTE_WITNESS_ENTRY));
  const packageRoot = realpathSync(process.env.GXDE_REMOTE_WITNESS_PACKAGES);
  const requireInstalled = createRequire(join(packageRoot, 'package.json'));
  const requireCompanion = createRequire(requireInstalled.resolve('gxde-plugin-remote-companion'));
  const modules = {};
  for (const name of ['gxde-plugin-remote-companion', 'ds-harness-remote']) {
    const resolved = realpathSync((name === 'ds-harness-remote' ? requireCompanion : requireInstalled).resolve(name));
    const path = relative(packageRoot, resolved);
    assert.ok(path && !path.startsWith('..') && !isAbsolute(path), 'Remote module must stay in the selected installation');
    modules[name] = path;
  }
  const loaderEntries = [];
  for (const entry of ctx.get('loader').entries()) {
    if (!['ds-harness-remote', 'gxde-plugin-remote-companion'].includes(entry.options.id)) continue;
    const resolver = entry.options.id === 'ds-harness-remote' ? requireCompanion : requireInstalled;
    const resolved = realpathSync(resolver.resolve(entry.options.id));
    const expected = await import(pathToFileURL(resolved).href);
    loaderEntries.push({ id: entry.options.id, name: entry.options.name,
      installedModule: relative(packageRoot, resolved), exportsMatch: entry.moduleNamespace?.apply === expected.apply });
  }
  writeFileSync(output + '.module-identities.json', JSON.stringify(loaderEntries), { mode: 0o600 });
  assert.ok(loaderEntries.every(entry => entry.exportsMatch), 'Native Loader imported a different installation');
  const counters = { modelRequests: 0, toolExecutions: 0, approvalRequests: 0 };
  ctx.on('llm/stream', (_, next) => { counters.modelRequests++; return next(); }, { global: true, prepend: true });
  ctx.on('tools/execute', (_, next) => { counters.toolExecutions++; return next(); }, { global: true, prepend: true });
  ctx.on('approval/request', (_, next) => { counters.approvalRequests++; return next(); }, { global: true, prepend: true });
  const save = () => {
    const status = ctx.gxdeRemoteCompanion.status();
    const view = { pid: process.pid, packageRoot, modules, loaderEntries, nativeBundles: ctx.get('profileContext').startedBundles,
      companion: { available: status.available, configured: status.configured, online: status.online,
        authorized: status.authorized, hasHostId: typeof status.hostId === 'string', pairingPresent: status.pairing !== null },
      desktopControlServicePresent: ctx.get('gxdeDesktopControl') !== undefined, counters };
    writeFileSync(output + '.pending', JSON.stringify(view), { mode: 0o600 });
    renameSync(output + '.pending', output);
  };
  save();
  const timer = setInterval(save, 75).unref();
  ctx.effect(() => () => { clearInterval(timer); save(); });
}
