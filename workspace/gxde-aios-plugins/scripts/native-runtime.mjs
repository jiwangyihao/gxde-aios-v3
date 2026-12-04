import { closeSync, fstatSync, lstatSync, openSync, readFileSync, readSync, realpathSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';

const darwinCPUs = { x64: 0x01000007, arm64: 0x0100000c };
// LC_VERSION_MIN_MACOSX, IPHONEOS, TVOS and WATCHOS map to their LC_BUILD_VERSION platforms.
const legacyMachOPlatforms = { 0x24: 1, 0x25: 2, 0x2f: 3, 0x30: 4 };
const inside = (root, path) => {
  const value = relative(root, path);
  return value !== '..' && !value.startsWith('..' + sep) && !isAbsolute(value);
};
const remedy = arch => `Recreate the managed payload with the frozen production lock and native optional dependencies on Darwin/${arch}; do not copy binaries from another platform or architecture.`;

/** Reject installer/loader overrides rather than stamping a cross-target payload as native. */
export function requireNativeEnvironment(platform = process.platform, arch = process.arch, env = process.env) {
  const expected = { npm_config_arch: arch, npm_config_target_arch: arch, npm_config_cpu: arch,
    npm_config_platform: platform, npm_config_target_platform: platform, npm_config_os: platform };
  for (const [key, value] of Object.entries(env)) {
    const native = expected[key.toLowerCase()];
    if (native && value && value !== native) {
      throw new Error(`${key}=${value} selects a different target from ${platform}/${arch}; unset ${key} and use the native packaging/runtime environment.`);
    }
  }
}

/** A matching version alone must not allow a system Node (or Bun) to own the managed host. */
export function requireNodeIdentity(node, expected, actual) {
  if (actual.platform !== expected.platform || actual.arch !== expected.arch || actual.version !== expected.version
    || typeof actual.execPath !== 'string' || realpathSync(actual.execPath) !== realpathSync(node)) {
    throw new Error(`Managed Node ${node} requires ${expected.platform}/${expected.arch} Node ${expected.version}; observed ${actual.platform}/${actual.arch} Node ${actual.version} at ${actual.execPath}. Launch with the bundled Node, or recreate the payload on the matching native host.`);
  }
}

/** Inspect bounded headers, not entire binaries. Never execute a foreign fixture or trust a fat table alone. */
export function requireMachO(path, arch, executable = false) {
  let fd;
  try {
    const cpu = darwinCPUs[arch];
    if (!cpu) throw new Error(`unsupported architecture ${arch}`);
    // CPU_SUBTYPE_*_ALL: x86_64 is 3 (optionally LIB64), arm64 is 0, without pointer-auth ABI bits.
    const baseline = subtype => arch === 'x64' ? (subtype & 0x7fffffff) === 3 : subtype === 0;
    fd = openSync(path, 'r');
    const status = fstatSync(fd);
    if (!status.isFile()) throw new Error('not a regular file');
    const bytes = Buffer.allocUnsafe(32);
    function read(offset, length) {
      if (offset < 0 || offset > status.size - length || readSync(fd, bytes, 0, length, offset) !== length) {
        throw new Error('truncated Mach-O header or load commands');
      }
    }
    function thin(offset, size) {
      if (size < 32) throw new Error('truncated Mach-O slice');
      read(offset, 32);
      const magic = bytes.readUInt32BE(0);
      if (magic !== 0xcffaedfe && magic !== 0xfeedfacf) throw new Error('expected a 64-bit Mach-O slice, not ELF, PE, a script or data');
      const uint = magic === 0xcffaedfe ? position => bytes.readUInt32LE(position) : position => bytes.readUInt32BE(position);
      const sliceCPU = uint(4), subtype = uint(8), fileType = uint(12), commands = uint(16), commandBytes = uint(20);
      if (executable ? fileType !== 2 : fileType !== 6 && fileType !== 8) {
        throw new Error(`Mach-O file type ${fileType} is not ${executable ? 'an executable' : 'a dylib or bundle'}`);
      }
      if (!commands || commandBytes < commands * 8 || commandBytes > size - 32) throw new Error('invalid Mach-O load-command bounds');
      let position = offset + 32, platform;
      const end = position + commandBytes;
      for (let index = 0; index < commands; index++) {
        if (position > end - 8) throw new Error('truncated Mach-O load command');
        read(position, 8);
        const command = uint(0), length = uint(4);
        if (length < 8 || length % 8 || length > end - position) throw new Error('invalid Mach-O load-command size');
        let declaredPlatform;
        if (command === 0x32) { // LC_BUILD_VERSION
          if (length < 24) throw new Error('invalid LC_BUILD_VERSION size');
          read(position, 24);
          if (length !== 24 + uint(20) * 8) throw new Error('invalid LC_BUILD_VERSION tool count');
          declaredPlatform = uint(8);
        } else if (legacyMachOPlatforms[command] !== undefined) {
          if (length !== 16) throw new Error('invalid LC_VERSION_MIN size');
          declaredPlatform = legacyMachOPlatforms[command];
        }
        if (declaredPlatform !== undefined) {
          if (platform !== undefined && platform !== declaredPlatform) {
            throw new Error(`conflicting Mach-O platforms ${platform} and ${declaredPlatform} in slice at offset ${offset}`);
          }
          platform = declaredPlatform;
        }
        position += length;
      }
      if (position !== end) throw new Error('inconsistent Mach-O load-command count');
      return { cpu: sliceCPU, subtype, fileType, platform, sliceOffset: offset };
    }
    read(0, 8);
    const magic = bytes.readUInt32BE(0);
    const fat = [0xcafebabe, 0xbebafeca, 0xcafebabf, 0xbfbafeca].includes(magic);
    let selected;
    if (!fat) {
      selected = thin(0, status.size);
      if (selected.cpu !== cpu) throw new Error(`Mach-O CPU 0x${selected.cpu.toString(16)} does not match ${arch}`);
    } else {
      const little = magic === 0xbebafeca || magic === 0xbfbafeca;
      const wide = magic === 0xcafebabf || magic === 0xbfbafeca;
      const uint = position => little ? bytes.readUInt32LE(position) : bytes.readUInt32BE(position);
      const uint64 = position => Number(little ? bytes.readBigUInt64LE(position) : bytes.readBigUInt64BE(position));
      const count = uint(4), width = wide ? 32 : 20, tableEnd = 8 + count * width;
      if (!count || count > 64 || tableEnd > status.size) throw new Error('invalid universal Mach-O architecture table');
      let rejected;
      const entries = [];
      for (let index = 0; index < count; index++) {
        read(8 + index * width, width);
        const declaredCPU = uint(0), subtype = uint(4);
        const offset = wide ? uint64(8) : uint(8), size = wide ? uint64(16) : uint(12), alignment = uint(wide ? 24 : 16);
        if (!Number.isSafeInteger(offset) || !Number.isSafeInteger(size) || size < 32 || offset < tableEnd
          || offset > status.size - size || alignment > 52 || offset % (2 ** alignment)) {
          throw new Error('invalid universal Mach-O slice bounds');
        }
        // lipo identifies an architecture by CPU and the low 24 subtype bits, not capabilities or platform.
        const baseSubtype = subtype & 0x00ffffff;
        for (const entry of entries) {
          if (declaredCPU === entry.cpu && baseSubtype === entry.baseSubtype) {
            throw new Error('duplicate universal Mach-O architecture');
          }
          if (offset < entry.end && offset + size > entry.start) throw new Error('overlapping universal Mach-O slices');
        }
        entries.push({ cpu: declaredCPU, baseSubtype, start: offset, end: offset + size });
        const slice = thin(offset, size);
        if (slice.cpu !== declaredCPU || slice.subtype !== subtype) throw new Error('universal Mach-O table disagrees with its slice header');
        if (declaredCPU === cpu) {
          if (baseline(slice.subtype) && slice.platform === 1) selected ??= slice;
          else rejected ??= slice;
        }
      }
      selected ??= rejected;
      if (!selected) throw new Error(`universal Mach-O has no ${arch} slice`);
    }
    if (!baseline(selected.subtype)) {
      throw new Error(`Mach-O CPU subtype 0x${selected.subtype.toString(16)} is not the generic ${arch} baseline`);
    }
    if (selected.platform !== 1) {
      throw new Error(selected.platform === undefined
        ? 'Mach-O slice has no macOS platform declaration (LC_BUILD_VERSION or LC_VERSION_MIN_MACOSX)'
        : `Mach-O platform ${selected.platform} is not macOS (PLATFORM_MACOS)`);
    }
    return { arch, fileType: selected.fileType, sliceOffset: selected.sliceOffset, universal: fat };
  } catch (cause) {
    throw new Error(`Invalid Darwin/${arch} native input ${path}: ${cause.message}. ${remedy(arch)}`, { cause });
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}

/** Pinned DSH 0.2.2-rc.1 web/Portal native edges, resolved from their actual consumers, not the root hoist. */
export function requireDarwinDependencies(runtime, runtimeFile) {
  const { root, manifest: { arch } } = runtime;
  const anchor = join(root, 'package.json');
  const checked = new Set();
  const checkedExecutables = new Set();
  const file = (path, executable = false) => runtimeFile(path, executable);
  const json = path => JSON.parse(readFileSync(file(path), 'utf8'));
  function module(specifier, from = anchor) {
    try { return file(createRequire(from).resolve(specifier)); }
    catch (cause) {
      throw new Error(`Required native dependency ${specifier} from ${relative(root, from)} is unavailable inside the payload: ${cause.message}. ${remedy(arch)}`, { cause });
    }
  }
  function binary(path, executable = false) {
    const actual = file(path, executable);
    // An in-payload alias must not reuse an addon's validation for an executable (or vice versa).
    if (!checked.has(actual) || checkedExecutables.has(actual) !== executable) {
      requireMachO(actual, arch, executable);
      checked.add(actual);
      if (executable) checkedExecutables.add(actual);
      else checkedExecutables.delete(actual);
    }
    return actual;
  }
  function first(paths) {
    const selected = paths.find(path => lstatSync(path, { throwIfNoEntry: false }));
    if (!selected) throw new Error(`Required native input is missing: ${paths.join(', ')}. ${remedy(arch)}`);
    return selected;
  }

  const persistence = module('@deepseek-ai/dsh-session-persistence-jsonl');
  const flock = module('@deepseek-ai/node-addon-system/flock', persistence);
  const system = module(`@deepseek-ai/node-addon-system-darwin-${arch}/package.json`, flock);
  binary(join(dirname(system), 'bin', 'system.node'));

  const subprocess = module('@deepseek-ai/dsh-subprocess-local');
  const pty = module('node-pty', subprocess);
  // node-pty 1.2.0-beta.15 checks Release, Debug, then this platform's prebuild,
  // each relative to its package root and then its lib directory. Do not skip a broken preferred binary.
  const ptyBinary = first(['build/Release', 'build/Debug', `prebuilds/darwin-${arch}`]
    .flatMap(path => [join(dirname(pty), '..', path, 'pty.node'), join(dirname(pty), path, 'pty.node')]));
  binary(ptyBinary);
  binary(join(dirname(ptyBinary), 'spawn-helper'), true);

  // Both the stock attachment provider and Portal use sharp, potentially at different nesting depths.
  const selectedPackages = new Set();
  for (const consumer of ['@deepseek-ai/dsh-attachment-local', 'gxde-plugin-portal']) {
    const sharp = module('sharp', module(consumer));
    if (selectedPackages.has(sharp)) continue;
    selectedPackages.add(sharp);
    const sharpRoot = resolve(dirname(sharp), '..');
    const { version } = json(join(sharpRoot, 'package.json'));
    const local = [join(sharpRoot, 'src/build/Release', `sharp-darwin-${arch}-${version}.node`),
      join(sharpRoot, 'src/build/Release', `sharp-wasm32-${version}.node`)]
      .find(path => lstatSync(path, { throwIfNoEntry: false }));
    if (local) {
      binary(local);
    } else {
      const wrapper = module(`@img/sharp-darwin-${arch}/sharp.node`, sharp);
      if (wrapper.endsWith('.node')) binary(wrapper);
      else {
        // 0.35.5 exports an index.cjs wrapper, not the addon, through /sharp.node.
        const target = readFileSync(wrapper, 'utf8').match(/module\.exports\s*=\s*require\(\s*(['"])(\.\/[^'"]+\.node)\1\s*\)\s*;?\s*$/);
        if (!target) throw new Error(`Unsupported pinned sharp native wrapper ${wrapper}. ${remedy(arch)}`);
        binary(resolve(dirname(wrapper), target[2]));
      }
      binary(module(`@img/sharp-libvips-darwin-${arch}/binary`, wrapper));
    }
  }

  const search = module('@deepseek-ai/dsh-tool-fs-search');
  const ripgrep = module('@vscode/ripgrep', search);
  binary(module(`@vscode/ripgrep-darwin-${arch}/bin/rg`, ripgrep), true);

  // LibreOfficeKit 0.1.5 requires its native engine on Darwin; WASM is a Linux fallback only.
  for (const consumer of ['@deepseek-ai/dsh-office-to-pdf', '@deepseek-ai/dsh-skill-office']) {
    const kit = module('@deepseek-ai/libreoffice-kit/package.json', module(consumer));
    if (selectedPackages.has(kit)) continue;
    selectedPackages.add(kit);
    const name = `@deepseek-ai/libreoffice-kit-darwin-${arch}`;
    const packageFile = module(name + '/package.json', kit), engineRoot = dirname(packageFile);
    const pkg = json(packageFile), metadataPath = join(engineRoot, 'prebuilds.json'), metadata = json(metadataPath);
    if (pkg.name !== name || pkg.version !== json(kit).version || metadata.version !== pkg.version
      || metadata.schemaVersion !== 1 || metadata.status !== 'built' || metadata.platform !== `darwin-${arch}`
      || metadata.engine?.kind !== 'native') {
      throw new Error(`Incompatible or incomplete native engine ${metadataPath}. ${remedy(arch)}`);
    }
    function asset(value) {
      if (typeof value !== 'string' || !value || isAbsolute(value) || value.includes('\\')
        || value.split('/').some(part => !part || part === '.' || part === '..')) {
        throw new Error(`Invalid native engine asset ${value} in ${metadataPath}. ${remedy(arch)}`);
      }
      const path = realpathSync(join(engineRoot, value));
      if (!inside(engineRoot, path)) throw new Error(`Native engine asset leaves ${engineRoot}: ${value}. ${remedy(arch)}`);
      return path;
    }
    binary(asset(metadata.engine.executable), true);
    const inventory = metadata.files;
    if (!inventory || typeof inventory !== 'object' || Array.isArray(inventory)
      || !Object.hasOwn(inventory, metadata.engine.executable)
      || !Object.keys(inventory).some(path => path.startsWith(metadata.engine.programDirectory + '/'))) {
      throw new Error(`Missing native engine file inventory in ${metadataPath}. ${remedy(arch)}`);
    }
    const program = asset(metadata.engine.programDirectory);
    if (!statSync(program).isDirectory()) throw new Error(`Native engine program directory is invalid: ${program}. ${remedy(arch)}`);
    // Use the pinned package's inventory: scanning only surviving files would accept a missing dylib.
    for (const path of Object.keys(inventory)) {
      if (/\.(?:dylib|so)(?:\.|$)|\.node$/.test(path)) binary(asset(path));
    }
  }
  // Koffi's DSH uses are Linux execve / Win32 APIs; receipt PDF extraction explicitly blocks canvas.
  // Neither these nor the other node-pty platform prebuilds are Darwin host requirements.
  return checked;
}
