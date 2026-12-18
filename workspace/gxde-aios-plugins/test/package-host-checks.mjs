import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { chmod, mkdir, mkdtemp, readFile, realpath, rm, symlink, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { copyNativeNodeLicense, packageHost } from '../scripts/package-host.mjs';
import { installedRuntime, managedBrowserConfig, requireComputerUsePayload, requireInstalledHost, requireInstalledPackages, requireInstalledNativeModules, runtimeFile, runtimeManifestName, runtimeModule } from '../scripts/runtime-manifest.mjs';
import { computerUseTargets } from '../scripts/computer-use-runtime.mjs';
import { requireMachO, requireNativeEnvironment, requireNodeIdentity } from '../scripts/native-runtime.mjs';
import { checkComputerUsePackage } from './computer-use-package-checks.mjs';
import { checkWindowsRuntime } from './windows-runtime-checks.mjs';

// File-only fixtures: valid 64-bit Mach-O headers and bounded load commands, never executable proof.
function macho(arch, type = 8, little = true, { subtype = arch === 'x64' ? 3 : 0,
  versions = [{ command: 0x32, platform: 1 }] } = {}) {
  const commandLength = ({ command, tools = 0 }) => command === 0x32 ? 24 + tools * 8 : 16;
  const bytes = Buffer.alloc((type === 2 ? 152 : 128) + versions.reduce((size, version) => size + commandLength(version), 0));
  const uint = (value, offset) => little ? bytes.writeUInt32LE(value, offset) : bytes.writeUInt32BE(value, offset);
  uint(0xfeedfacf, 0);
  uint(arch === 'x64' ? 0x01000007 : 0x0100000c, 4);
  uint(subtype, 8);
  uint(type, 12);
  uint((type === 2 ? 3 : 2) + versions.length, 16);
  uint(bytes.length - 32, 20);
  uint(0x19, 32); // LC_SEGMENT_64
  uint(72, 36);
  bytes.write('__TEXT', 40, 'ascii');
  uint(0x1b, 104); // LC_UUID
  uint(24, 108);
  if (type === 2) { uint(0x80000028, 128); uint(24, 132); } // LC_MAIN
  let position = type === 2 ? 152 : 128;
  for (const version of versions) {
    const { command, platform, tools = 0 } = version, length = commandLength(version);
    uint(command, position); uint(length, position + 4);
    if (command === 0x32) {
      uint(platform, position + 8); uint(tools, position + 20);
      for (let tool = 0; tool < tools; tool++) {
        uint(tool + 1, position + 24 + tool * 8); uint(0x10000, position + 28 + tool * 8);
      }
    }
    position += length;
  }
  return bytes;
}

function universal(slices, wide = false, little = false) {
  const bytes = Buffer.alloc((slices.length + 1) * 4096);
  const uint = (value, offset) => little ? bytes.writeUInt32LE(value, offset) : bytes.writeUInt32BE(value, offset);
  uint(wide ? 0xcafebabf : 0xcafebabe, 0);
  uint(slices.length, 4);
  for (const [index, slice] of slices.entries()) {
    const entry = 8 + index * (wide ? 32 : 20), offset = (index + 1) * 4096;
    const sliceUint = slice.readUInt32BE(0) === 0xcffaedfe ? position => slice.readUInt32LE(position) : position => slice.readUInt32BE(position);
    uint(sliceUint(4), entry);
    uint(sliceUint(8), entry + 4);
    if (wide) {
      if (little) { bytes.writeBigUInt64LE(BigInt(offset), entry + 8); bytes.writeBigUInt64LE(BigInt(slice.length), entry + 16); }
      else { bytes.writeBigUInt64BE(BigInt(offset), entry + 8); bytes.writeBigUInt64BE(BigInt(slice.length), entry + 16); }
      uint(12, entry + 24);
    } else { uint(offset, entry + 8); uint(slice.length, entry + 12); uint(12, entry + 16); }
    slice.copy(bytes, offset);
  }
  return bytes;
}

async function put(path, content, mode = 0o644) {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, content, { mode });
  return path;
}

async function nativeFixture(parent, arch, suffix = '') {
  const directory = join(parent, `Darwin ${arch} moved payload${suffix}`);
  await mkdir(directory);
  const root = await realpath(directory);
  await put(join(root, 'package.json'), '{"private":true}');
  const modules = join(root, 'node_modules');
  async function pkg(name, options = {}) {
    const path = join(modules, name), main = options.main ?? 'lib/index.js';
    await put(join(path, 'package.json'), JSON.stringify({ name, version: '0.2.2-rc.1', main, ...options }));
    await put(join(path, main), 'module.exports = {};\n');
    return path;
  }
  for (const name of ['@deepseek-ai/dsh-session-persistence-jsonl', '@deepseek-ai/dsh-subprocess-local',
    '@deepseek-ai/dsh-attachment-local', 'gxde-plugin-portal', '@deepseek-ai/dsh-tool-fs-search',
    '@deepseek-ai/dsh-office-to-pdf', '@deepseek-ai/dsh-skill-office']) await pkg(name);
  const flock = await pkg('@deepseek-ai/node-addon-system', { exports: { './flock': './lib/flock.js' } });
  await put(join(flock, 'lib/flock.js'), '// Lazy flock entry.\n');
  const system = await pkg(`@deepseek-ai/node-addon-system-darwin-${arch}`, { version: '0.1.2' });
  const pty = await pkg('node-pty', { version: '1.2.0-beta.15' });
  const sharp = await pkg('sharp', { main: 'dist/index.cjs', version: '0.35.5' });
  const sharpNative = await pkg(`@img/sharp-darwin-${arch}`, { main: 'index.cjs', version: '0.35.5',
    exports: { './sharp.node': './index.cjs' } });
  const sharpLeaf = `./lib/sharp-darwin-${arch}-0.35.5.node`;
  await put(join(sharpNative, 'index.cjs'), `try { require.resolve('@img/sharp-libvips-darwin-${arch}/binary'); } catch {}\nmodule.exports = require('${sharpLeaf}');\n`);
  const vips = await pkg(`@img/sharp-libvips-darwin-${arch}`, { version: '1.3.4',
    exports: { './binary': './lib/libvips-cpp.8.dylib' } });
  await pkg('@vscode/ripgrep', { version: '1.18.0' });
  const rg = await pkg(`@vscode/ripgrep-darwin-${arch}`, { version: '1.18.0' });
  await pkg('@deepseek-ai/libreoffice-kit', { version: '0.1.5' });
  const office = await pkg(`@deepseek-ai/libreoffice-kit-darwin-${arch}`, { version: '0.1.5' });
  const engine = { kind: 'native', executable: 'bin/libreoffice-kit', programDirectory: 'program' };
  const files = { [engine.executable]: createHash('sha256').update(macho(arch, 2)).digest('hex'),
    'program/libmergedlo.dylib': createHash('sha256').update(macho(arch, 6)).digest('hex') };
  const metadata = { schemaVersion: 1, version: '0.1.5', status: 'built', platform: `darwin-${arch}`, engine, files };
  await put(join(office, 'prebuilds.json'), JSON.stringify(metadata));
  const paths = [
    [join(system, 'bin/system.node'), 8],
    [join(pty, `prebuilds/darwin-${arch}/pty.node`), 8],
    [join(pty, `prebuilds/darwin-${arch}/spawn-helper`), 2],
    [join(sharpNative, sharpLeaf), 8],
    [join(vips, 'lib/libvips-cpp.8.dylib'), 6],
    [join(rg, 'bin/rg'), 2],
    [join(office, engine.executable), 2],
    [join(office, engine.programDirectory, 'libmergedlo.dylib'), 6],
  ];
  for (const [path, type] of paths) await put(path, macho(arch, type), type === 2 ? 0o755 : 0o644);
  // node-pty publishes all targets; Linux/Windows and the other Mac arch must not be validated as selected.
  await put(join(pty, 'prebuilds/linux-x64/pty.node'), Buffer.from('\x7fELFnot-Mach-O'));
  await put(join(pty, `prebuilds/darwin-${arch === 'x64' ? 'arm64' : 'x64'}/pty.node`), macho(arch === 'x64' ? 'arm64' : 'x64'));
  const runtime = { root, require: createRequire(join(root, 'package.json')), manifest: { platform: 'darwin', arch } };
  return { runtime, paths, pty, sharp, office, metadata };
}

const directory = await mkdtemp(join(process.env.HOME, 'runtime-package-guards-'));
try {
  await checkComputerUsePackage(directory);
  await checkWindowsRuntime(directory);
  const output = join(directory, 'existing');
  await mkdir(output);
  const original = Buffer.from('Owned directory contents must not be replaced.\n');
  await writeFile(join(output, 'owner-data'), original);
  await assert.rejects(packageHost({ output }), /new or empty directory/);
  assert.deepEqual(await readFile(join(output, 'owner-data')), original);

  const empty = join(directory, 'empty');
  await mkdir(empty);
  const alias = join(directory, 'output-link');
  await symlink(empty, alias);
  await assert.rejects(packageHost({ output: alias }), /not a symlink/);
  assert.equal(await realpath(alias), empty);

  const runtime = { root: await realpath(empty), require: createRequire(import.meta.url) };
  await symlink(join(output, 'owner-data'), join(empty, 'escaped-browser'));
  assert.throws(() => runtimeFile(runtime, 'escaped-browser', 'managed Chromium executable', true), /outside the managed payload/);
  assert.throws(() => runtimeFile(runtime, '../existing/owner-data', 'entry'), /relative file inside/);
  // A deterministic dependency outside this payload must not become an ancestor/source fallback.
  await put(join(output, 'node_modules/escape-test/package.json'), '{"name":"escape-test","main":"index.js"}');
  await put(join(output, 'node_modules/escape-test/index.js'), 'module.exports = {};\n');
  runtime.require = createRequire(join(output, 'package.json'));
  assert.throws(() => runtimeModule(runtime, 'escape-test'), /relative file inside/);

  // File-resolution fixtures only: every required entry must remain inside its payload.
  // In particular, a source checkout above an installation must never repair missing Remote files.
  for (const [target, file] of [
    ['gxde-plugin-modelscope', 'dist/index.js'],
    ['gxde-plugin-modelscope', 'cordis.patch.yml'],
    ['gxde-plugin-session-deletion', 'index.mjs'],
    ['gxde-plugin-remote-companion', 'dist/index.js'],
    ['gxde-plugin-remote-companion', 'cordis.patch.yml'],
    ['ds-harness-remote', 'dist/index.js'],
    ['ds-harness-remote', 'dist/client.js'],
    ['ds-harness-remote', 'cordis.patch.yml'],
  ]) for (const failure of ['missing', 'ancestor', 'symlink', 'bundle-path', 'bundle-missing', 'bundle-name']) {
    if (failure.startsWith('bundle-') && (target !== 'gxde-plugin-remote-companion' || file !== 'cordis.patch.yml')) continue;
    const fixture = await mkdtemp(join(directory, 'remote-files-'));
    const payload = join(fixture, 'payload');
    await put(join(payload, 'package.json'), '{"private":true}');
    for (const name of ['@deepseek-ai/dsh', '@deepseek-ai/dsh-app-boot', '@deepseek-ai/dsh-base',
      'dsh-go-bridge', '@gxde-aios/plugin-kit', 'gxde-plugin-workspace', 'gxde-plugin-portal',
      'gxde-plugin-modelscope', 'gxde-plugin-session-deletion',
      'gxde-plugin-todo', 'gxde-plugin-balance', 'gxde-plugin-remote-companion', 'ds-harness-remote']) {
      const packageRoot = join(failure === 'ancestor' && name === target ? fixture : payload, 'node_modules', name);
      const main = name === 'gxde-plugin-session-deletion' ? 'index.mjs' : 'dist/index.js';
      const exports = { '.': './' + main, './package.json': './package.json',
        './cordis.patch.yml': './cordis.patch.yml', './client': './dist/client.js',
        './profile-boot': './dist/index.js', './host': './dist/index.js',
        './local-input': './dist/index.js', './writer-lock': './dist/index.js' };
      await put(join(packageRoot, 'package.json'), JSON.stringify({ name, exports }));
      for (const entry of [main, 'dist/client.js', 'cordis.patch.yml']) {
        if (failure === 'missing' && name === target && entry === file) continue;
        const path = join(packageRoot, entry);
        if (failure === 'symlink' && name === target && entry === file) {
          const outside = join(fixture, 'outside');
          await put(outside, '// Not part of the payload.');
          await mkdir(dirname(path), { recursive: true });
          await symlink(outside, path);
        } else if (name === 'gxde-plugin-remote-companion' && entry === 'cordis.patch.yml') {
          const nativeName = failure === 'bundle-path' ? './../../../outside'
            : failure === 'bundle-missing' ? './missing.js'
            : failure === 'bundle-name' ? 'ds-harness-remote' : './../ds-harness-remote/dist/index.js';
          await put(path, JSON.stringify([{ insert: [
            { id: 'ds-harness-remote', name: nativeName },
            { id: 'gxde-plugin-remote-companion', name: './dist/index.js' },
          ] }]));
        } else await put(path, entry.endsWith('.yml') ? '[]' : '// File-resolution fixture, never imported.');
      }
    }
    const installed = { root: payload, require: createRequire(join(payload, 'package.json')) };
    assert.throws(() => requireInstalledPackages(installed),
      error => /missing required package|relative file inside|outside the managed payload|requires one materialized companion bundle entry/.test(error.message)
        && (failure.startsWith('bundle-') || error.message.includes(target)),
      target + '/' + file + ' must fail closed: ' + failure);
  }
  await symlink(join(empty, 'missing-manifest'), join(empty, runtimeManifestName));
  assert.throws(() => installedRuntime(empty), /manifest is missing/);

  // Directory-only installer fixtures: no platform is spoofed and no target binary runs.
  for (const [platform, arch, nativeName, decoyName] of [
    ['darwin', 'arm64', 'node-bin-darwin-arm64', 'node-darwin-arm64'],
    ['darwin', 'x64', 'node-darwin-x64', 'node-bin-darwin-x64'],
    ['linux', 'x64', 'node-linux-x64', 'node-bin-linux-x64'],
  ]) {
    const nodePackage = join(directory, platform + ' ' + arch + ' moved prefix', 'node');
    await mkdir(nodePackage, { recursive: true });
    await writeFile(join(nodePackage, 'package.json'), JSON.stringify({ name: 'node' }));
    for (const name of [nativeName, decoyName]) {
      const native = join(nodePackage, 'node_modules', name);
      await mkdir(native, { recursive: true });
      await writeFile(join(native, 'package.json'), JSON.stringify({ name }));
      await writeFile(join(native, 'LICENSE'), name + ' license\n');
    }
    await copyNativeNodeLicense(nodePackage, platform, arch);
    assert.equal(await readFile(join(nodePackage, 'LICENSE'), 'utf8'), nativeName + ' license\n');
    assert.equal(await readFile(join(nodePackage, 'node_modules', decoyName, 'LICENSE'), 'utf8'), decoyName + ' license\n');
  }

  const binaryPath = join(directory, 'binary fixture');
  for (const arch of ['x64', 'arm64']) {
    for (const type of [2, 6, 8]) {
      for (const little of [true, false]) for (const versions of [
        [{ command: 0x32, platform: 1 }], [{ command: 0x24 }],
      ]) {
        await put(binaryPath, macho(arch, type, little, { versions }));
        assert.deepEqual(requireMachO(binaryPath, arch, type === 2), { arch, fileType: type, sliceOffset: 0, universal: false });
        assert.throws(() => requireMachO(binaryPath, arch === 'x64' ? 'arm64' : 'x64', type === 2), /does not match/);
      }
      for (const wide of [false, true]) for (const little of [false, true]) {
        await put(binaryPath, universal([macho('x64', type, little), macho('arm64', type, little)], wide, little));
        assert.deepEqual(requireMachO(binaryPath, arch, type === 2), {
          arch, fileType: type, sliceOffset: arch === 'x64' ? 4096 : 8192, universal: true,
        });
      }
    }

    for (const little of [true, false]) for (const versions of [
      [{ command: 0x32, platform: 1, tools: 2 }],
      [{ command: 0x24 }, { command: 0x32, platform: 1 }],
      [{ command: 0x32, platform: 1 }, { command: 0x24 }],
    ]) {
      await put(binaryPath, macho(arch, 8, little, { versions }));
      assert.deepEqual(requireMachO(binaryPath, arch), { arch, fileType: 8, sliceOffset: 0, universal: false });
    }

    for (const versions of [
      [],
      ...[0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 0xffffffff].map(platform => [{ command: 0x32, platform }]),
      ...[0x25, 0x2f, 0x30].map(command => [{ command }]),
    ]) {
      for (const little of [true, false]) {
        const wrongPlatform = macho(arch, 8, little, { versions });
        for (const invalid of [wrongPlatform, universal([wrongPlatform])]) {
          await put(binaryPath, invalid);
          assert.throws(() => requireMachO(binaryPath, arch), error => error.message.includes('macOS')
            && error.message.includes(binaryPath) && error.message.includes('Recreate the managed payload'));
        }
      }
    }

    for (const subtype of arch === 'x64'
      ? [0, 4, 8, 0x80000008, 0x01000003, 0xff000003]
      : [1, 2, 0x80000002, 0x81000002, 0x80000000, 0x01000000]) {
      const specialized = macho(arch, 8, true, { subtype });
      for (const invalid of [specialized, universal([specialized])]) {
        await put(binaryPath, invalid);
        assert.throws(() => requireMachO(binaryPath, arch), error => error.message.includes(`generic ${arch} baseline`)
          && error.message.includes(binaryPath) && error.message.includes('Recreate the managed payload'));
      }
    }

    // LIB64 is baseline-compatible on x86_64, not permission to mask arbitrary capability/ABI bits.
    for (const subtype of arch === 'x64' ? [3, 0x80000003] : [0]) for (const little of [true, false]) {
      const generic = macho(arch, 8, little, { subtype });
      await put(binaryPath, generic);
      assert.deepEqual(requireMachO(binaryPath, arch), { arch, fileType: 8, sliceOffset: 0, universal: false });
      const otherCPU = macho(arch === 'x64' ? 'arm64' : 'x64', 8, little);
      for (const wide of [false, true]) {
        for (const specialist of [arch === 'x64' ? 8 : 2, arch === 'x64' ? 0x80000008 : 0x80000002]) {
          const sibling = macho(arch, 8, little, { subtype: specialist });
          for (const slices of [[sibling, generic], [generic, sibling]]) {
            await put(binaryPath, universal(slices, wide, little));
            assert.deepEqual(requireMachO(binaryPath, arch), {
              arch, fileType: 8, sliceOffset: slices[0] === generic ? 4096 : 8192, universal: true,
            });
          }
        }
        for (const duplicate of [generic,
          macho(arch, 8, little, { subtype: (subtype ^ 0x80000000) >>> 0 }),
          macho(arch, 8, little, { subtype: (subtype | 0x01000000) >>> 0 }),
          macho(arch, 8, little, { versions: [{ command: 0x32, platform: 7 }] }),
          macho(arch, 8, little, { versions: [{ command: 0x25 }] }),
          macho(arch, 8, little, { versions: [] }),
        ]) {
          for (const slices of [[generic, duplicate], [duplicate, generic]]) {
            await put(binaryPath, universal(slices, wide, little));
            assert.throws(() => requireMachO(binaryPath, arch), /duplicate universal Mach-O architecture/);
          }
        }
        // The file passed to the OS is invalid even if the duplicates are not the requested CPU.
        await put(binaryPath, universal([generic, otherCPU, otherCPU], wide, little));
        assert.throws(() => requireMachO(binaryPath, arch), /duplicate universal Mach-O architecture/);
      }
    }

    for (const pair of [
      [{ command: 0x32, platform: 1 }, { command: 0x32, platform: 2 }],
      [{ command: 0x32, platform: 0 }, { command: 0x32, platform: 1 }],
      [{ command: 0x24 }, { command: 0x32, platform: 7 }],
      [{ command: 0x25 }, { command: 0x32, platform: 1 }],
      [{ command: 0x24 }, { command: 0x2f }],
    ]) {
      for (const versions of [pair, [pair[1], pair[0]]]) {
        const conflict = macho(arch, 8, true, { subtype: arch === 'x64' ? 8 : 2, versions }), generic = macho(arch);
        for (const invalid of [conflict, universal([conflict]), universal([conflict, generic]), universal([generic, conflict])]) {
          await put(binaryPath, invalid);
          assert.throws(() => requireMachO(binaryPath, arch), error => error.message.includes('conflicting Mach-O platforms')
            && error.message.includes(binaryPath) && error.message.includes('Recreate the managed payload'));
        }
      }
    }
  }
  const truncated = macho('x64').subarray(0, 40);
  const badCommand = macho('x64'); badCommand.writeUInt32LE(4, 36);
  const badCPU = universal([macho('arm64')]); badCPU.writeUInt32BE(0x01000007, 8);
  const badBounds = universal([macho('x64')]); badBounds.writeUInt32BE(badBounds.length + 1, 16);
  const overlap = universal([macho('x64'), macho('arm64')]); overlap.writeUInt32BE(4096, 36);
  const badSubtype = universal([macho('x64')]); badSubtype.writeUInt32BE(0x80000003, 12);
  const shortBuild = macho('x64'); shortBuild.writeUInt32LE(16, 132);
  const missingTool = macho('x64'); missingTool.writeUInt32LE(1, 148);
  const overflowingTools = macho('x64'); overflowingTools.writeUInt32LE(0xffffffff, 148);
  const surplusTool = macho('x64', 8, true, { versions: [{ command: 0x32, platform: 1, tools: 1 }] });
  surplusTool.writeUInt32LE(0, 148);
  const shortLegacy = macho('x64', 8, true, { versions: [{ command: 0x24 }] }); shortLegacy.writeUInt32LE(8, 132);
  const longLegacy = macho('x64', 8, true, { versions: [{ command: 0x24 }, { command: 0x24 }] }); longLegacy.writeUInt32LE(24, 132);
  const malformedSibling = macho('arm64', 8, true, { subtype: 2, versions: [{ command: 0x32, platform: 2 }] });
  malformedSibling.writeUInt32LE(1, 148);
  for (const invalid of [Buffer.from('\x7fELF' + 'x'.repeat(128)), Buffer.from('MZ' + 'x'.repeat(128)),
    Buffer.from('#!/bin/sh\necho fake Node\n'), Buffer.alloc(0), truncated, badCommand, badCPU, badBounds, overlap,
    badSubtype, shortBuild, missingTool, overflowingTools, surplusTool, shortLegacy, longLegacy,
    universal([macho('x64'), missingTool]), universal([macho('x64'), malformedSibling]), universal([malformedSibling, macho('x64')])]) {
    await put(binaryPath, invalid);
    assert.throws(() => requireMachO(binaryPath, 'x64'), error => error.message.includes(binaryPath) && error.message.includes('Recreate the managed payload'));
  }
  await put(binaryPath, universal([macho('arm64')]));
  assert.throws(() => requireMachO(binaryPath, 'x64'), /no x64 slice/);
  await put(binaryPath, macho('x64', 8));
  assert.throws(() => requireMachO(binaryPath, 'x64', true), /not an executable/);

  for (const arch of ['x64', 'arm64']) {
    const { runtime: native, paths, pty, sharp, office, metadata } = await nativeFixture(directory, arch);
    assert.deepEqual([...requireInstalledNativeModules(native)].sort(), paths.map(([path]) => path).sort());
    const otherArch = arch === 'x64' ? 'arm64' : 'x64';
    for (const [path, type] of paths) {
      await writeFile(path, macho(otherArch, type));
      assert.throws(() => requireInstalledNativeModules(native), error => error.message.includes(path) && error.message.includes('does not match'));
      await writeFile(path, macho(arch, type));
    }
    const helper = paths[2][0];
    await chmod(helper, 0o644);
    assert.throws(() => requireInstalledNativeModules(native), /spawn-helper.*Recreate/);
    await chmod(helper, 0o755);
    await rm(helper);
    assert.throws(() => requireInstalledNativeModules(native), /spawn-helper.*Recreate/);
    // X_OK alone must not let spawn-helper alias the already-validated pty.node bundle.
    const addonPath = paths[1][0];
    await chmod(addonPath, 0o755);
    await symlink(addonPath, helper);
    assert.throws(() => requireInstalledNativeModules(native), error => error.message.includes(addonPath) && error.message.includes('not an executable'));
    await rm(helper);
    await chmod(addonPath, 0o644);
    await put(helper, macho(arch, 2), 0o755);
    const preferred = join(pty, 'build/Release/pty.node');
    await put(preferred, macho(otherArch));
    assert.throws(() => requireInstalledNativeModules(native), error => error.message.includes(preferred));
    await rm(join(pty, 'build'), { recursive: true });
    // Build the nested case before its first resolution; Node caches successful package lookups.
    const { runtime: nested } = await nativeFixture(directory, arch, ' nested');
    const nestedPty = join(nested.root, 'node_modules/@deepseek-ai/dsh-subprocess-local/node_modules/node-pty');
    await put(join(nestedPty, 'package.json'), '{"name":"node-pty","main":"lib/index.js"}');
    await put(join(nestedPty, 'lib/index.js'), 'module.exports = {};\n');
    await put(join(nestedPty, `prebuilds/darwin-${arch}/pty.node`), macho(otherArch));
    assert.throws(() => requireInstalledNativeModules(nested), error => error.message.includes(nestedPty));
    const shadow = join(sharp, 'src/build/Release', `sharp-darwin-${arch}-0.35.5.node`);
    await put(shadow, Buffer.from('\x7fELF' + 'x'.repeat(128)));
    assert.throws(() => requireInstalledNativeModules(native), error => error.message.includes(shadow) && error.message.includes('not ELF'));
    await rm(join(sharp, 'src'), { recursive: true });
    await writeFile(join(office, 'prebuilds.json'), JSON.stringify({ ...metadata, engine: { ...metadata.engine, kind: 'wasm' } }));
    assert.throws(() => requireInstalledNativeModules(native), /incomplete native engine/);
    await writeFile(join(office, 'prebuilds.json'), JSON.stringify(metadata));
    const library = paths[7][0];
    await rm(library);
    assert.throws(() => requireInstalledNativeModules(native), error => error.message.includes(library) && error.message.includes('Recreate'));
    await put(library, macho(arch, 6));
    const addon = paths[0][0];
    await rm(addon);
    await symlink(binaryPath, addon);
    assert.throws(() => requireInstalledNativeModules(native), /outside the managed payload/);
  }

  for (const env of [{ npm_config_arch: 'arm64' }, { NPM_CONFIG_TARGET_ARCH: 'arm64' }, { npm_config_platform: 'linux' }]) {
    assert.throws(() => requireNativeEnvironment('darwin', 'x64', env), /unset .*native packaging\/runtime environment/);
  }
  const identity = { platform: process.platform, arch: process.arch, version: process.versions.node, execPath: process.execPath };
  for (const observed of [{ ...identity, arch: 'other' }, { ...identity, platform: 'other' },
    { ...identity, version: '0.0.0' }, { ...identity, execPath: binaryPath }]) {
    assert.throws(() => requireNodeIdentity(process.execPath, identity, observed), /Launch with the bundled Node/);
  }
  // Even a same-version Node outside the payload must not be allowed to start its plugins.
  const launcherRoot = join(directory, 'managed launcher');
  await put(join(launcherRoot, 'node'), macho(process.arch === 'arm64' ? 'arm64' : 'x64', 2), 0o755);
  await put(join(launcherRoot, 'start.mjs'), '// Fixture only.\n');
  const launchManifest = { schemaVersion: 1, platform: process.platform, arch: process.arch, node: 'node', entry: 'start.mjs',
    browserExecutable: null, versions: { node: process.versions.node } };
  await put(join(launcherRoot, runtimeManifestName), JSON.stringify(launchManifest));
  assert.throws(() => requireInstalledHost(installedRuntime(launcherRoot)), /Launch with the bundled Node/);
  assert.throws(() => managedBrowserConfig(installedRuntime(launcherRoot)), /no managed Chromium.*--browser-cache/);
  await writeFile(join(launcherRoot, runtimeManifestName), JSON.stringify({ ...launchManifest, arch: 'x64;arm64' }));
  assert.throws(() => installedRuntime(launcherRoot), /unsupported schema, platform or architecture/);
  await writeFile(join(launcherRoot, runtimeManifestName), JSON.stringify({ ...launchManifest, browserExecutable: '../binary fixture' }));
  const damaged = installedRuntime(launcherRoot);
  assert.throws(() => managedBrowserConfig(damaged), /--browser-use.*relative file inside/);
  await writeFile(join(launcherRoot, runtimeManifestName), JSON.stringify({ ...launchManifest, browserExecutable: 'node',
    versions: { ...launchManifest.versions, chromium: null, '@deepseek-ai/dsh-computer-use': null,
      [computerUseTargets[process.platform].package]: null } }));
  const wrongVersion = installedRuntime(launcherRoot);
  assert.throws(() => managedBrowserConfig(wrongVersion), /--browser-use.*Expected Chromium/);
  assert.throws(() => requireComputerUsePayload(wrongVersion), /no packaged computer-use capability/);
  await writeFile(join(launcherRoot, runtimeManifestName), JSON.stringify({ ...launchManifest,
    versions: { ...wrongVersion.manifest.versions, '@deepseek-ai/dsh-base': null } }));
  assert.throws(() => installedRuntime(launcherRoot), /missing its package versions/);
  const browserOutput = join(directory, 'browser-output');
  await assert.rejects(packageHost({ output: browserOutput, browserCache: '' }), /--browser-cache/);
  const cache = join(directory, 'browser-cache');
  await mkdir(cache);
  await symlink(launcherRoot, join(cache, 'chromium-1243'));
  await assert.rejects(packageHost({ output: browserOutput, browserCache: cache }), /--browser-cache.*not a link/);
  console.log('GXDE_RUNTIME_PACKAGE_GUARDS_VERIFIED');
} finally {
  await rm(directory, { recursive: true, force: true });
}
