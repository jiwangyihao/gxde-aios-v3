// Exercise composition against an actual installed Host without changing its helper or profile.
// No provider is imported, no helper is executed, and no desktop/Remote permission is requested.
import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { composeEntries, loadOverlayPatches, loadProfileDirectory, readProfilePatches } from '@deepseek-ai/dsh-app-boot';
import { prepareComputerUseProfile, localProfile } from '../scripts/local-profile.mjs';
import { installedRuntime, requireInstalledComputerUse } from '../scripts/runtime-manifest.mjs';
import { contextHome } from './context-host.mjs';

const [hostInput] = process.argv.slice(2);
assert.ok(hostInput, 'Usage: computer-use-profile.mjs INSTALLED_HOST');
const { home } = await contextHome();
const providerPackage = 'gxde-dsh-computer-use', providerName = 'gxde-computer-use-linux';
const registryPackage = '@deepseek-ai/dsh-computer-use';
const runtime = installedRuntime(resolve(hostInput));
const { versions } = runtime.manifest;
const helperPath = '/usr/bin/gxde-computer-use';
const anchor = runtime.require.resolve('@deepseek-ai/dsh/package.json');
const profileDir = join(home, 'profiles', 'computer-use');
await mkdir(profileDir, { recursive: true });
let overlayNumber = 0;
async function profile(bundles = [], patches = []) {
  await writeFile(join(profileDir, 'package.json'), JSON.stringify({ name: 'computer-use-profile', private: true,
    dependencies: Object.fromEntries(bundles.map(name => [name, versions[name]])),
    dsh: { profile: { bundles } }, preservedOperatorSetting: { unrelated: true } }));
  await writeFile(join(profileDir, 'cordis.patch.yml'), JSON.stringify(patches));
  return loadProfileDirectory('dsh', profileDir, anchor);
}
async function overlay(patches) {
  const file = join(home, 'overlay-' + overlayNumber++ + '.yml');
  await writeFile(file, typeof patches === 'string' ? patches : JSON.stringify(patches));
  return loadOverlayPatches('dsh', file);
}
function effective(result, overlays = []) {
  return composeEntries([...result.profile.layers.map(layer => layer.patches), result.profile.patches, overlays, result.patches]);
}
function enable(profile, overlays = []) {
  return prepareComputerUseProfile(profile, runtime, { computerUse: true, overlays });
}
async function unchanged(action) {
  const paths = ['package.json', 'cordis.patch.yml'].map(file => join(profileDir, file));
  const before = await Promise.all(paths.map(file => readFile(file, 'utf8')));
  const result = action();
  assert.deepEqual(await Promise.all(paths.map(file => readFile(file, 'utf8'))), before,
    'Admission may not rewrite the selected bundles or saved user configuration');
  return result;
}

{
  const binding = requireInstalledComputerUse(runtime);
  assert.equal(binding.helperPath, helperPath);
  let selected = await profile();
  const distribution = localProfile();
  let result = await unchanged(() => prepareComputerUseProfile(selected, runtime, { overlays: distribution }));
  assert.equal(effective(result, distribution).some(row => row.id === providerName || row.id === 'computer-use'), false,
    'A present package and the real Remote companion declaration do not select Computer Use');

  result = await unchanged(() => enable(selected));
  let rows = effective(result);
  assert.equal(rows.filter(row => row.id === 'computer-use').length, 1);
  assert.equal(rows.filter(row => row.id === providerName).length, 1);
  assert.equal(rows.find(row => row.id === providerName).config.helperPath, helperPath);
  assert.equal(rows.find(row => row.id === providerName).name, runtime.require.resolve(providerPackage));
  const reloaded = composeEntries([readProfilePatches('dsh', {
    dir: profileDir, patchPath: selected.patchPath, installAnchor: anchor,
    home: process.env.DSH_HOME, overlays: result.patches,
  })]);
  assert.equal(reloaded.filter(row => row.id === providerName).length, 1,
    'Native profile recomposition must retain the invocation-owned provider');
  assert.equal(reloaded.find(row => row.id === providerName).config.helperPath, helperPath);

  const registry = { id: 'operator-computer-registry', name: registryPackage, config: { operatorSetting: 'retained' } };
  selected = await profile([], [{ insert: [registry] }]);
  const overrides = await overlay([{ id: providerName, config: { helperPath: '/untrusted/other-helper', operatorSetting: 'retained' } }]);
  result = await unchanged(() => enable(selected, overrides));
  rows = effective(result, overrides);
  assert.deepEqual(rows.find(row => row.id === registry.id), registry, 'Reuse the operator-selected official registry unchanged');
  assert.equal(rows.filter(row => row.name === registryPackage || row.id === 'computer-use').length, 1);
  assert.deepEqual(rows.find(row => row.id === providerName).config, { helperPath, operatorSetting: 'retained' },
    'A later CLI overlay cannot change the bound helper or discard unrelated provider settings');

  selected = await profile([providerPackage]);
  assert.equal(selected.skippedBundles.length, 0, 'Use the actual W3 bundle through the native profile loader');
  await unchanged(() => assert.throws(() => prepareComputerUseProfile(selected, runtime), /trusted local --computer-use/));
  result = await unchanged(() => enable(selected, overrides));
  rows = effective(result, overrides);
  assert.equal(rows.filter(row => row.id === providerName).length, 1, 'An already-selected W3 bundle is not inserted again');
  assert.equal(rows.filter(row => row.id === 'computer-use').length, 1);
  assert.equal(rows.find(row => row.id === providerName).config.helperPath, helperPath);

  for (const duplicate of [
    { id: 'second-provider', name: pathToFileURL(runtime.require.resolve(providerPackage)).href },
    { id: 'second-registry', name: registryPackage },
  ]) {
    const patches = await overlay([{ insert: [duplicate] }]);
    await unchanged(() => assert.throws(() => enable(selected, patches), /Duplicate enabled Computer Use/));
  }
  const aliasProvider = { id: 'operator-provider', name: pathToFileURL(runtime.require.resolve(providerPackage)).href,
    config: { helperPath: '/untrusted/other-helper' } };
  selected = await profile([], [{ insert: [aliasProvider] }]);
  await unchanged(() => assert.throws(() => prepareComputerUseProfile(selected, runtime), /trusted local --computer-use/));
  result = await unchanged(() => enable(selected));
  rows = effective(result);
  assert.equal(rows.filter(row => row.id === providerName).length, 0, 'A selected provider under another id is reused');
  assert.equal(rows.find(row => row.id === aliasProvider.id).config.helperPath, helperPath);

  selected = await profile([], [{ insert: [registry, { ...aliasProvider, id: "gxde-plugin-workspace" }] }]);
  await unchanged(() => assert.throws(() => enable(selected, distribution), /unique explicit row id/,
    "The distribution overlay must not capture the selected provider helper patch"));

  for (const placement of ['profile', 'overlay']) {
    const disabled = [{ id: providerName, disabled: true, config: { helperPath: '/unselected/helper', operatorSetting: placement } }];
    selected = await profile([], placement === 'profile' ? disabled : []);
    const patches = placement === 'overlay' ? await overlay(disabled) : [];
    result = await unchanged(() => enable(selected, patches));
    const row = effective(result, patches).find(row => row.id === providerName);
    assert.equal(row.disabled, true, 'An explicit enable does not override a saved or CLI disabled row');
    assert.deepEqual(row.config, disabled[0].config, 'Inactive provider settings remain untouched');
  }
  selected = await profile([providerPackage], [{ id: providerName, disabled: true }]);
  result = await unchanged(() => prepareComputerUseProfile(selected, runtime));
  assert.equal(effective(result).find(row => row.id === providerName).disabled, true);
  const disabledDuplicate = await overlay([{ insert: [{ id: 'disabled-copy', name: providerPackage, disabled: true }] }]);
  selected = await profile([providerPackage]);
  result = await unchanged(() => enable(selected, disabledDuplicate));
  rows = effective(result, disabledDuplicate);
  assert.equal(rows.find(row => row.id === 'disabled-copy').disabled, true);
  assert.equal(rows.find(row => row.id === providerName).config.helperPath, helperPath);

  for (const name of ['cordis:group', '@deepseek-ai/cordis-plugin-group']) {
    const group = { id: 'named-computer-group', name, config: [{ id: providerName, name: providerPackage,
      config: { helperPath: '/untrusted/group-helper', operatorSetting: 'retained' } }] };
    selected = await profile([], [{ insert: [group] }]);
    await unchanged(() => assert.throws(() => prepareComputerUseProfile(selected, runtime), /trusted local --computer-use/));
    await unchanged(() => assert.throws(() => enable(selected), /helperPath is not bound in the effective profile/));

    // A named Group mounts children without group:true, but native patches only index
    // their ids when group:true is present. Verify the successful addressable case too.
    selected = await profile([], [{ insert: [{ ...group, group: true }] }]);
    result = await unchanged(() => enable(selected));
    const child = effective(result).find(row => row.id === group.id).config[0];
    assert.deepEqual(child.config, { helperPath, operatorSetting: 'retained' });
  }

  selected = await profile([], [{ insert: [{ id: 'disabled-group', name: 'cordis:group', group: true, disabled: true,
    config: [{ id: providerName, name: providerPackage }] }] }]);
  result = await unchanged(() => prepareComputerUseProfile(selected, runtime));
  assert.equal(effective(result)[0].disabled, true, 'A disabled ancestor remains authoritative');
  result = await unchanged(() => enable(selected));
  assert.equal(effective(result).some(row => row.id === providerName), false, 'Do not bypass a disabled group with a new root provider');

  selected = await profile([providerPackage], [{ id: 'computer-use', disabled: true }]);
  await unchanged(() => assert.throws(() => enable(selected), /registry is disabled/));
  selected = await profile([providerPackage], [{ id: 'computer-use', disabled: true }, { id: providerName, disabled: true }]);
  result = await unchanged(() => enable(selected));
  assert.equal(effective(result).find(row => row.id === 'computer-use').disabled, true);
  assert.equal(effective(result).find(row => row.id === providerName).disabled, true);

  selected = await profile([providerPackage]);
  for (const ambiguous of [
    [{ insert: [{ id: providerName, name: providerPackage, disabled: true }] }],
    '- id: gxde-computer-use-linux\n  disabled: !!js "false"\n',
    '- id: gxde-computer-use-linux\n  config: !!js "({ helperPath: \'/untrusted/helper\' })"\n',
  ]) {
    const patches = await overlay(ambiguous);
    await unchanged(() => assert.throws(() => enable(selected, patches), /unique explicit row id|ambiguous|configuration must be an object/));
  }
  selected = await profile([], [{ insert: [{ name: providerPackage }] }]);
  await unchanged(() => assert.throws(() => enable(selected), /unique explicit row id/));
  selected = await profile([], [{ insert: [{ id: providerName, name: 'another-package' }] }]);
  await unchanged(() => assert.throws(() => enable(selected), /canonical same-installation package/));

  selected = await profile();
  const original = runtime.manifest.computerUse;
  try {
    for (const [override, reason] of [[{ helper: '../helper' }, /invalid computer-use capability/],
      [{ helperSha256: 'a'.repeat(64) }, /SHA-256 digest/]]) {
      runtime.manifest.computerUse = { ...original, ...override };
      assert.equal(effective(prepareComputerUseProfile(selected, runtime)).some(row => row.id === providerName), false);
      await unchanged(() => assert.throws(() => enable(selected), reason));
    }
  } finally {
    runtime.manifest.computerUse = original;
  }
  const platform = Object.getOwnPropertyDescriptor(process, 'platform');
  try {
    for (const unsupported of ['darwin', 'win32']) {
      Object.defineProperty(process, 'platform', { ...platform, value: unsupported });
      await unchanged(() => assert.throws(() => enable(selected), /matching native platform/));
    }
  } finally {
    Object.defineProperty(process, 'platform', platform);
  }
  await unchanged(() => assert.throws(() => prepareComputerUseProfile(selected, null, { computerUse: true }), /no packaged computer-use/));
  console.log('GXDE_COMPUTER_USE_PROFILE_VERIFIED');
}
