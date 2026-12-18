// Public source launcher/CLI admission: an unavailable capability must fail before native startup.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { contextHome } from './context-host.mjs';

const { home } = await contextHome();
process.env.M9_TEST_HOME = home;
const { startHost } = await import('../scripts/start-host.mjs');
const { installedRuntime } = await import('../scripts/runtime-manifest.mjs');
assert.equal(installedRuntime(), null, 'Run this unavailable-capability probe from the source checkout');
const { prepareProfile } = await import('@deepseek-ai/dsh/profile-boot');
const selected = prepareProfile('web');
const manifestPath = join(selected.dir, 'package.json');
const savedManifest = await readFile(manifestPath, 'utf8');
for (const computerUse of ['true', 1, null]) {
  await assert.rejects(startHost({ computerUse, args: ['--port', '0'] }), /explicit local boolean selection/);
}
await assert.rejects(startHost({ computerUse: true, args: ['--port', '0'] }), /no packaged computer-use capability/);
const entry = fileURLToPath(new URL('../scripts/start-host.mjs', import.meta.url));
const invoke = promisify(execFile);
async function rejected(args, expected) {
  await assert.rejects(invoke(process.execPath, [entry, 'web', ...args, '--port', '0'], {
    cwd: home, env: { ...process.env, PATH: join(home, 'no-path-helpers') }, timeout: 5000,
  }), error => {
    assert.equal(error.code, 1);
    assert.match(error.stderr, expected);
    assert.doesNotMatch(error.stdout, /http:\/\/127\.0\.0\.1:\d+|dsh web: /,
      'Rejected admission must not publish a running Host');
    return true;
  });
}
await rejected(['--computer-use'], /no packaged computer-use capability/);
await assert.rejects(invoke(process.execPath, [entry, '--check-computer-use'], { cwd: home }), /no packaged computer-use/);
for (const name of ['gxde-dsh-windows-consent', '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native',
  '@deepseek-ai/dsh-experimental-cua-macos', '@deepseek-ai/dsh-cua-bundle', 'dsh-codex-computer-use']) {
  const path = join(home, 'native.patch.json');
  await writeFile(path, JSON.stringify([{ insert: [{ id: 'profile-provider', name }] }]));
  await rejected(['--patch', path], /trusted local --computer-use/);
}
const overlay = join(home, 'selected-provider.patch.json');
const saved = JSON.stringify([{ insert: [{ id: 'gxde-computer-use-linux', name: 'gxde-dsh-computer-use',
  config: { helperPath: '/usr/bin/gxde-computer-use' } }] }]);
await writeFile(overlay, saved, { mode: 0o600 });
await assert.rejects(startHost({ patchFiles: [overlay], args: ['--port', '0'] }), /trusted local --computer-use/);
await rejected(['--patch', overlay], /trusted local --computer-use/);
await writeFile(selected.patchPath, saved, { mode: 0o600 });
await assert.rejects(startHost({ args: ['--port', '0'] }), /trusted local --computer-use/);
assert.equal(await readFile(overlay, 'utf8'), saved, 'Fail-closed admission must not rewrite the user overlay');

assert.equal(await readFile(selected.patchPath, 'utf8'), saved, 'An existing selected provider is rejected without rewriting its profile');
assert.equal(await readFile(manifestPath, 'utf8'), savedManifest, 'Rejected admission must precede Remote provisioning writes');
console.log('GXDE_COMPUTER_USE_CLI_VERIFIED');