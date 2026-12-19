import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, realpath, rename, rm, symlink, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { packageHost } from '../scripts/package-host.mjs';
import { requireComputerUsePayload, requireControlOnlyPayload, requireInstalledComputerUse, requireInstalledPackages } from '../scripts/runtime-manifest.mjs';
import { computerUseFiles, readComputerUsePackage, requireComputerUseHelper } from '../scripts/computer-use-runtime.mjs';

const packageName = 'gxde-dsh-computer-use';
const registry = '@deepseek-ai/dsh-computer-use';
const cordis = '@deepseek-ai/cordis';
const files = ['index.mjs', 'safety.mjs', 'image.mjs', 'bridge.mjs', 'cordis.patch.yml', 'dist/safety.d.ts'];
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const patch = "- insert:\n    - id: computer-use\n      name: '@deepseek-ai/dsh-computer-use'\n    - id: gxde-computer-use-linux\n      name: gxde-dsh-computer-use\n      config:\n        helperPath: /usr/bin/gxde-computer-use\n";
async function put(path, content, mode = 0o644) {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, content, { mode });
  return path;
}

// Synthetic structure only: ELF headers and a load segment, not runnable machine code.
// These fixtures are never spawned and are not native execution or desktop-consent proof.
function elf(arch = process.arch) {
  const [wide, little, machine] = {
    x64: [true, true, 62], arm64: [true, true, 183], ia32: [false, true, 3], arm: [false, true, 40],
    ppc64: [true, true, 21], s390x: [true, false, 22], riscv64: [true, true, 243], loong64: [true, true, 258],
  }[arch];
  const bytes = Buffer.alloc(256), p = wide ? 64 : 52;
  const u16 = (value, offset) => little ? bytes.writeUInt16LE(value, offset) : bytes.writeUInt16BE(value, offset);
  const u32 = (value, offset) => little ? bytes.writeUInt32LE(value, offset) : bytes.writeUInt32BE(value, offset);
  const address = (value, offset) => wide
    ? (little ? bytes.writeBigUInt64LE(BigInt(value), offset) : bytes.writeBigUInt64BE(BigInt(value), offset)) : u32(value, offset);
  bytes.writeUInt32BE(0x7f454c46);
  bytes[4] = wide ? 2 : 1; bytes[5] = little ? 1 : 2; bytes[6] = 1;
  u16(3, 16); u16(machine, 18); u32(1, 20);
  address(0x10080, 24); address(p, wide ? 32 : 28);
  u16(p, wide ? 52 : 40); u16(wide ? 56 : 32, wide ? 54 : 42); u16(1, wide ? 56 : 44);
  u32(1, p); u32(5, p + (wide ? 4 : 24));
  address(0, p + (wide ? 8 : 4)); address(0x10000, p + (wide ? 16 : 8));
  address(bytes.length, p + (wide ? 32 : 16)); address(bytes.length, p + (wide ? 40 : 20));
  address(4096, p + (wide ? 48 : 28));
  return bytes;
}

async function providerFixture(directory, change = () => {}) {
  const manifest = {
    name: packageName, version: '1.0.2', type: 'module', main: './index.mjs', files,
    exports: { '.': './index.mjs', './safety': { types: './dist/safety.d.ts' }, './bridge': './bridge.mjs',
      './cordis.patch.yml': './cordis.patch.yml', './package.json': './package.json' },
    dsh: { bundle: { platforms: ['linux'], patch: './cordis.patch.yml' } },
    gxdeComputerUse: { launchBinding: 1 },
    peerDependencies: { [cordis]: '4.1.0', [registry]: '0.2.2-rc.1' },
  };
  change(manifest);
  await put(join(directory, 'package.json'), JSON.stringify(manifest));
  await put(join(directory, 'README.md'), 'Synthetic packed provider metadata; not native execution proof.\n');
  for (const file of files) await put(join(directory, file), file === 'cordis.patch.yml' ? patch : '// Synthetic resolution fixture; never imported.\n');
  return directory;
}

async function peerFixture(modules, name, version) {
  const directory = join(modules, name);
  await put(join(directory, 'package.json'), JSON.stringify({ name, version, type: 'module',
    exports: { '.': './index.js', './package.json': './package.json', './brand': './brand.js' } }));
  await put(join(directory, 'index.js'), '// Synthetic peer; never imported.\n');
  await put(join(directory, 'brand.js'), '// Synthetic brand; never imported.\n');
  return directory;
}

async function hostFixture(parent, capability = true) {
  const outside = await mkdtemp(join(parent, 'computer-use-structure-'));
  const root = join(outside, 'payload'), modules = join(root, 'node_modules');
  await put(join(root, 'package.json'), '{"private":true,"type":"module"}');
  for (const name of ['@deepseek-ai/dsh', '@deepseek-ai/dsh-app-boot', '@deepseek-ai/dsh-base',
    'dsh-go-bridge', '@gxde-aios/plugin-kit', 'gxde-plugin-workspace', 'gxde-plugin-portal',
    'gxde-plugin-modelscope', 'gxde-plugin-session-deletion',
    'gxde-plugin-todo', 'gxde-plugin-balance', 'gxde-plugin-remote-companion', 'ds-harness-remote']) {
    const packageRoot = join(modules, name);
    await put(join(packageRoot, 'package.json'), JSON.stringify({ name,
      exports: { '.': './index.js', './package.json': './package.json', './cordis.patch.yml': './cordis.patch.yml',
        './client': './index.js', './profile-boot': './index.js', './host': './index.js',
        './local-input': './index.js', './writer-lock': './index.js' } }));
    await put(join(packageRoot, 'index.js'), '// Synthetic Host entry; never imported.\n');
    await put(join(packageRoot, 'cordis.patch.yml'), name === 'gxde-plugin-remote-companion'
      ? JSON.stringify([{ insert: [{ id: 'ds-harness-remote', name: './../ds-harness-remote/index.js' },
        { id: 'gxde-plugin-remote-companion', name: './index.js' }] }]) : '[]');
  }
  const manifest = { platform: process.platform, arch: process.arch, versions: {} };
  const provider = join(modules, packageName);
  if (capability) {
    await providerFixture(provider);
    await peerFixture(modules, cordis, '4.1.0');
    await peerFixture(modules, registry, '0.2.2-rc.1');
    manifest.versions = { [packageName]: '1.0.2', [cordis]: '4.1.0', [registry]: '0.2.2-rc.1' };
    manifest.computerUse = { schemaVersion: 2, package: packageName, provider: 'gxde-computer-use-linux',
      helper: '/usr/bin/gxde-computer-use', helperVersion: '1.1.0', helperSha256: sha256(elf()),
      files: computerUseFiles(await realpath(root), 'linux') };
  }
  return { root, outside, modules, provider,
    runtime: { root: await realpath(root), require: createRequire(join(root, 'package.json')), manifest } };
}

export async function checkComputerUsePackage(parent) {
  const absent = await hostFixture(parent, false);
  requireInstalledPackages(absent.runtime);
  assert.throws(() => requireInstalledComputerUse(absent.runtime), /no packaged computer-use capability/);
  assert.throws(() => requireInstalledComputerUse(null), /no packaged computer-use capability/);
  const output = join(parent, 'never-published-computer-use');
  for (const options of [{ computerUseProvider: '/missing/provider' }, { computerUseHelper: '/missing/helper' }]) {
    await assert.rejects(packageHost({ output, ...options }), /must be supplied together|require native Linux/);
  }
  for (const arch of ['x64', 'arm64']) {
    const bytes = elf(arch), path = await put(join(parent, 'ELF ' + arch), bytes, 0o755);
    assert.equal(requireComputerUseHelper(path, arch), sha256(bytes));
    assert.throws(() => requireComputerUseHelper(path, arch === 'x64' ? 'arm64' : 'x64'), /does not match/);
  }
  for (const [label, change, expected] of [
    ['machine', bytes => bytes.writeUInt16LE(3, 18), /does not match/],
    ['OS ABI', bytes => { bytes[7] = 9; }, /native Linux ELF/],
    ['object', bytes => bytes.writeUInt16LE(1, 16), /executable or PIE/],
    ['program bounds', bytes => bytes.writeBigUInt64LE(4096n, 32), /program-header bounds/],
    ['segment bounds', bytes => bytes.writeBigUInt64LE(4096n, 96), /load-segment bounds/],
    ['entry', bytes => bytes.writeBigUInt64LE(0n, 24), /executable entry point/],
  ]) {
    const bytes = elf('x64'); change(bytes);
    const path = await put(join(parent, 'invalid ELF ' + label), bytes, 0o755);
    assert.throws(() => requireComputerUseHelper(path, 'x64'), expected);
  }
  const input = await providerFixture(join(parent, 'provider input'));
  const helper = await put(join(parent, 'input/usr/bin/gxde-computer-use'), elf(), 0o755);
  const options = { output, computerUse: true, computerUseVersion: '1.1.0', computerUseProvider: input, computerUseHelper: helper };
  if (process.platform !== 'linux') {
    await assert.rejects(packageHost(options), /require native Linux/);
    const foreign = await hostFixture(parent);
    assert.throws(() => requireInstalledComputerUse(foreign.runtime), /invalid computer-use capability/);
    return;
  }
  await assert.rejects(packageHost({ ...options, computerUse: false }), /must be supplied together/);
  await assert.rejects(packageHost({ ...options, computerUseVersion: '1.0.9' }), /Expected gxde-computer-use/);
  await assert.rejects(packageHost({ ...options, computerUseHelper: await put(join(parent, 'unmanaged'), elf(), 0o755) }), /non-linked/);
  if (process.arch === 'x64') await assert.rejects(packageHost(options), /helper SHA-256/);
  for (const override of [{ computerUseProvider: '' }, { computerUseProvider: null },
    { computerUseHelper: 'gxde-computer-use' }, { computerUseHelper: '' }]) {
    await assert.rejects(packageHost({ ...options, ...override }), /package directory.*absolute file/);
  }
  await assert.rejects(packageHost({ ...options, computerUseHelper: join(parent, 'missing helper') }), /ENOENT/);
  for (const [label, change] of [
    ['name', manifest => { manifest.name = 'wrong-provider'; }],
    ['version', manifest => { manifest.version = 'not-a-version'; }],
    ['wrong release', manifest => { manifest.version = '1.0.1'; }],
    ['legacy launch ABI', manifest => { delete manifest.gxdeComputerUse; }],
    ['invalid launch ABI', manifest => { manifest.gxdeComputerUse = null; }],
    ['unsupported launch ABI', manifest => { manifest.gxdeComputerUse.launchBinding = 2; }],
    ['string launch ABI', manifest => { manifest.gxdeComputerUse.launchBinding = '1'; }],
    ['platform', manifest => { manifest.dsh.bundle.platforms = ['darwin']; }],
    ['patch path', manifest => { manifest.dsh.bundle.patch = '../cordis.patch.yml'; }],
    ['export path', manifest => { manifest.exports['.'] = '../index.mjs'; }],
    ['files path', manifest => { manifest.files = [...files, '../escape']; }],
    ['Cordis peer', manifest => { manifest.peerDependencies[cordis] = '^4.1.0'; }],
    ['registry peer', manifest => { manifest.peerDependencies[registry] = '0.2.1'; }],
    ['runtime dependencies', manifest => { manifest.dependencies = { [cordis]: '4.1.0' }; }],
    ['optional dependencies', manifest => { manifest.optionalDependencies = { [registry]: '0.2.2-rc.1' }; }],
  ]) {
    const path = await providerFixture(join(parent, 'invalid provider ' + label), change);
    await assert.rejects(packageHost({ ...options, computerUseProvider: path }), /Invalid computer-use provider/, label);
  }
  const malformed = await providerFixture(join(parent, 'malformed metadata'));
  await writeFile(join(malformed, 'package.json'), '{');
  assert.throws(() => readComputerUsePackage(malformed), /Invalid computer-use provider/);
  for (const file of ['dist/safety.d.ts', 'README.md']) {
    const missing = await providerFixture(join(parent, 'missing ' + file.replaceAll('/', '-')));
    await rm(join(missing, file));
    await assert.rejects(packageHost({ ...options, computerUseProvider: missing }), /Invalid computer-use provider.*ENOENT/);
  }
  for (const file of ['index.mjs', 'package.json', 'README.md', 'cordis.patch.yml', 'dist/safety.d.ts']) {
    const path = await providerFixture(join(parent, 'escaping ' + file.replaceAll('/', '-')));
    const outside = await put(join(parent, 'external ' + file.replaceAll('/', '-')), await readFile(join(path, file)));
    await rm(join(path, file));
    await symlink(outside, join(path, file));
    await assert.rejects(packageHost({ ...options, computerUseProvider: path }), /inside its package/);
  }
  const alias = join(parent, 'provider alias');
  await symlink(input, alias);
  for (const path of [join(input, 'new-output'), join(alias, 'new-parent/new-output')]) {
    await assert.rejects(packageHost({ ...options, output: path }), /must not overlap/);
  }
  for (const [label, bytes, mode, expected] of [
    ['script', Buffer.from('#!/bin/sh\n' + '# Not a native helper.\n'.repeat(8)), 0o755, /native Linux ELF/],
    ['truncated', Buffer.from('\x7fELF'), 0o755, /truncated ELF/],
    ['nonexecutable', elf(), 0o644, /executable regular file/],
    ['wrong architecture', elf(process.arch === 'x64' ? 'arm64' : 'x64'), 0o755, /does not match/],
  ]) {
    const path = await put(join(parent, label, 'usr/bin/gxde-computer-use'), bytes, mode);
    await assert.rejects(packageHost({ ...options, computerUseHelper: path }), expected);
  }

  const valid = await hostFixture(parent);
  requireInstalledPackages(valid.runtime);
  assert.deepEqual(requireComputerUsePayload(valid.runtime), {
    helperPath: '/usr/bin/gxde-computer-use', patchPath: join(valid.provider, 'cordis.patch.yml'), providerName: 'gxde-computer-use-linux',
  });
  assert.equal(await readFile(join(valid.provider, 'cordis.patch.yml'), 'utf8'), patch);
  const solo = { ...valid.runtime, manifest: { ...valid.runtime.manifest, browserExecutable: null } };
  assert.equal(requireControlOnlyPayload(solo).providerName, 'gxde-computer-use-linux');
  for (const metadata of [{ browserExecutable: 'browsers/chrome' }, { browserRevision: '1243' },
    { versions: { ...solo.manifest.versions, 'playwright-core': '1.63.0' } }]) {
    assert.throws(() => requireControlOnlyPayload({ ...solo, manifest: { ...solo.manifest, ...metadata } }), /must not declare a browser/);
  }
  for (const path of ['browsers/stray', 'bin/chrome.exe', 'node_modules/.bin/playwright-mcp.exe',
    'scripts/browser-cache.mjs', 'scripts/browser-runtime.mjs', 'scripts/browser-pins.json',
    'node_modules/@deepseek-ai/dsh-browser-use/package.json', 'node_modules/@deepseek-ai/dsh-base/node_modules/playwright-core/package.json']) {
    const fixture = await hostFixture(parent);
    fixture.runtime.manifest.browserExecutable = null;
    await put(join(fixture.root, path), 'browser residue');
    assert.throws(() => requireControlOnlyPayload(fixture.runtime), /Control-only Host contains/, path);
    requireComputerUsePayload(fixture.runtime); // Probing control is independent of release-profile checks.
  }
  const metadata = join(solo.root, 'package.json');
  const original = await readFile(metadata);
  for (const record of [{ dependencies: { 'playwright-core': '1' } }, { optionalDependencies: { alias: 'npm:@playwright/mcp@0.0.80' } },
    { peerDependencies: { '@deepseek-ai/dsh-browser-use': '*' } }, { bundledDependencies: ['playwright'] },
    { main: './scripts/browser-runtime.mjs' }, { exports: { '.': { import: './node_modules/playwright/index.mjs' } } },
    { bin: { prepare: './scripts/browser-cache.mjs' } }, { scripts: { postinstall: 'npx playwright install' } }]) {
    await writeFile(metadata, JSON.stringify(record));
    assert.throws(() => requireControlOnlyPayload(solo), /browser reference/, JSON.stringify(record));
  }
  await writeFile(metadata, original);
  const nested = join(solo.root, 'node_modules/@deepseek-ai/dsh-base/node_modules/alias/package.json');
  await put(nested, JSON.stringify({ name: '@deepseek-ai/dsh-experimental-browser-use-runtime' }));
  assert.throws(() => requireControlOnlyPayload(solo), /browser reference.*alias/);
  await writeFile(nested, JSON.stringify({ name: 'default-browser', devDependencies: { playwright: '^1.49.0' },
    scripts: { 'install:ci': 'npm ci && npx playwright install --with-deps' } }));
  await put(join(solo.root, 'third_party/chromium/LICENSE'), 'attribution');
  assert.equal(requireControlOnlyPayload(solo).providerName, 'gxde-computer-use-linux');
  for (const broken of ['helper', 'provider']) {
    const fixture = await hostFixture(parent);
    fixture.runtime.manifest.browserExecutable = null;
    if (broken === 'helper') fixture.runtime.manifest.computerUse.helperVersion = '1.0.9';
    else await writeFile(join(fixture.provider, 'safety.mjs'), 'modified');
    assert.throws(() => requireControlOnlyPayload(fixture.runtime), /invalid computer-use capability|SHA-256/);
  }
  const unadvertised = { ...valid.runtime, manifest: { ...valid.runtime.manifest } };
  delete unadvertised.manifest.computerUse;
  requireInstalledPackages(unadvertised);
  assert.throws(() => requireInstalledComputerUse(unadvertised), /no packaged computer-use capability/);
  const moved = join(valid.outside, 'moved installation');
  await rename(valid.root, moved);
  const relocated = { ...valid.runtime, root: moved, require: createRequire(join(moved, 'package.json')) };
  assert.deepEqual(requireComputerUsePayload(relocated), {
    helperPath: '/usr/bin/gxde-computer-use', patchPath: join(moved, 'node_modules', packageName, 'cordis.patch.yml'),
    providerName: 'gxde-computer-use-linux',
  });

  for (const [label, mutate, expected] of [
    ['legacy capability', async fixture => { delete fixture.runtime.manifest.computerUse.schemaVersion; }, /invalid computer-use capability/],
    ['old independent deb', async fixture => { fixture.runtime.manifest.computerUse.helperVersion = '1.0.9'; }, /invalid computer-use capability/],
    ['bundled helper', async fixture => { fixture.runtime.manifest.computerUse.helper = 'bin/gxde-computer-use'; }, /invalid computer-use capability/],
    ['modified provider code', async fixture => writeFile(join(fixture.provider, 'safety.mjs'), 'changed'), /SHA-256/],
    ['incomplete digest set', async fixture => { fixture.runtime.manifest.computerUse.files = {}; }, /SHA-256/],
    ['helper path', async fixture => { fixture.runtime.manifest.computerUse.helper = '../gxde-computer-use'; }, /invalid computer-use capability manifest/],
    ['helper digest', async fixture => { fixture.runtime.manifest.computerUse.helperSha256 = 'invalid'; }, /invalid computer-use capability manifest/],
    ['package identity', async fixture => { fixture.runtime.manifest.computerUse.package = 'other'; }, /invalid computer-use capability manifest/],
    ['provider identity', async fixture => { fixture.runtime.manifest.computerUse.provider = 'other'; }, /invalid computer-use capability manifest/],
    ['null capability', async fixture => { fixture.runtime.manifest.computerUse = null; }, /invalid computer-use capability manifest/],
    ['provider version', async fixture => { fixture.runtime.manifest.versions[packageName] = '9.0.0'; }, /provider version does not match/],
    ['legacy provider', async fixture => providerFixture(fixture.provider, manifest => { delete manifest.gxdeComputerUse; }), /managed launch binding v1/],
    ['Cordis version', async fixture => peerFixture(fixture.modules, cordis, '4.2.0'), /exact peer/],
    ['registry version', async fixture => peerFixture(fixture.modules, registry, '0.2.2'), /exact peer/],
    ['recorded peer version', async fixture => { fixture.runtime.manifest.versions[registry] = '0.2.1'; }, /exact peer/],
    ['private Cordis', async fixture => peerFixture(join(fixture.provider, 'node_modules'), cordis, '4.1.0'), /one canonical peer installation/],
    ['private registry', async fixture => peerFixture(join(fixture.provider, 'node_modules'), registry, '0.2.2-rc.1'), /one canonical peer installation/],
    ['registry private Cordis', async fixture => peerFixture(join(fixture.modules, registry, 'node_modules'), cordis, '4.1.0'), /one canonical peer installation/],
    ['Mac capability', async fixture => { fixture.runtime.manifest.platform = 'darwin'; }, /matching native platform/],
    ['Windows capability', async fixture => { fixture.runtime.manifest.platform = 'win32'; }, /matching native platform/],
    ['foreign manifest architecture', async fixture => { fixture.runtime.manifest.arch = 'foreign'; }, /matching native platform/],
  ]) {
    const fixture = await hostFixture(parent);
    await mutate(fixture);
    assert.throws(() => requireInstalledComputerUse(fixture.runtime), expected, label);
    requireInstalledPackages(fixture.runtime); // Optional damage never makes the ordinary Host unavailable.
  }
  for (const file of ['index.mjs', 'cordis.patch.yml', 'dist/safety.d.ts']) {
    const fixture = await hostFixture(parent);
    await rm(join(fixture.provider, file));
    assert.throws(() => requireInstalledComputerUse(fixture.runtime), /Invalid computer-use provider.*ENOENT/, file);
  }
  for (const name of [packageName, cordis, registry]) {
    const fixture = await hostFixture(parent);
    const ancestor = join(fixture.outside, 'node_modules', name);
    await mkdir(dirname(ancestor), { recursive: true });
    await rename(join(fixture.modules, name), ancestor);
    assert.equal(fixture.runtime.require.resolve(name + '/package.json'), join(ancestor, 'package.json'));
    assert.throws(() => requireInstalledComputerUse(fixture.runtime), /missing, inaccessible or outside the managed payload/,
      name + ' must not use an ancestor installation');
  }
  for (const target of ['patch', 'brand']) {
    const fixture = await hostFixture(parent);
    const path = target === 'patch' ? join(fixture.provider, 'cordis.patch.yml')
      : join(fixture.modules, registry, 'brand.js');
    const outside = await put(join(fixture.outside, 'external file'), await readFile(path));
    await rm(path);
    await symlink(outside, path);
    assert.throws(() => requireInstalledComputerUse(fixture.runtime), /outside the managed payload|inside its package|relative file inside/, target);
  }
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const directory = await mkdtemp(join(process.env.HOME, 'computer-use-package-guards-'));
  try {
    await checkComputerUsePackage(directory);
    console.log('GXDE_COMPUTER_USE_STRUCTURAL_PACKAGE_GUARDS_VERIFIED');
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}
