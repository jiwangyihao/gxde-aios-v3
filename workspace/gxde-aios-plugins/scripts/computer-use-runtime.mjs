import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { accessSync, closeSync, constants, fstatSync, lstatSync, openSync, readFileSync, readdirSync, readSync, realpathSync, statSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { isAbsolute, join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

export const computerUsePackage = 'gxde-dsh-computer-use';
export const computerUseProviderName = 'gxde-computer-use-linux';
export const computerUseHelper = '/usr/bin/gxde-computer-use';
export const computerUseHelperVersion = '1.1.0';
export const windowsConsent = 'gxde-dsh-windows-consent';
export const windowsAdapter = '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native';
export const macAdapter = '@deepseek-ai/dsh-experimental-cua-macos';
export const macBundle = '@deepseek-ai/dsh-cua-bundle';
export const macUI = '@deepseek-ai/dsh-cua';
export const consentFiles = ['package.json', 'index.mjs', 'gate.mjs', 'local.mjs', 'local-safety.ps1'];
const dshVersion = '0.2.2-rc.1';
export const computerUsePeers = Object.freeze({
  '@deepseek-ai/cordis': '4.1.0',
  '@deepseek-ai/dsh-computer-use': dshVersion,
});
export const windowsToolPeers = Object.freeze({
  '@deepseek-ai/dsh-tools': dshVersion,
  '@deepseek-ai/dsh-system-prompt': dshVersion,
});
const driver = '@trycua/cua-driver', nativeDriver = '@trycua/cua-driver-win32-x64-msvc';
const nativeBridge = '@ubjs/node-win32-x64-msvc';
export const computerUseTargets = {
  linux: { package: computerUsePackage, provider: computerUseProviderName, versions: { [computerUsePackage]: '1.0.2' } },
  win32: { package: windowsConsent, provider: 'cua-driver-native', versions: {
    [windowsConsent]: '1.0.0', [windowsAdapter]: dshVersion, [driver]: '0.28.0', [nativeDriver]: '0.28.0',
    '@ubjs/core': '0.31.0-3', '@ubjs/node': '0.31.0-3', [nativeBridge]: '0.31.0-3',
  } },
  darwin: { package: macAdapter, provider: 'dsh-cua', versions: {
    [macAdapter]: dshVersion, [macBundle]: dshVersion, [macUI]: dshVersion,
  } },
};

// Cordis Include and reload can import entries absent from the initial composed profile.
// Keep the upstream modules intact. Only the managed entry below can import the native
// provider, and only Windows consent may load the raw SDK adapter into isolated tools.
let guarded = false;
export function guardNativeComputerUse(root) {
  if (guarded || !['win32', 'darwin'].includes(process.platform)) return;
  const local = path => pathToFileURL(join(root, 'node_modules', path)).href;
  const consent = local(windowsConsent + '/index.mjs');
  const adapter = local(windowsAdapter + '/lib/index.js');
  const mac = local(macAdapter + '/lib/index.js');
  registerHooks({ resolve(specifier, context, next) {
    const resolved = next(specifier, context);
    const url = resolved.url;
    if ((url.startsWith(consent) || url.startsWith(mac)) && context.parentURL !== import.meta.url
      || url.startsWith(adapter) && context.parentURL !== consent) {
      throw new Error('Native Computer Use must be loaded by its managed local consent entry');
    }
    return resolved;
  } });
  guarded = true;
}

export const name = 'gxde-native-computer-use';
// An awaited Cordis child can still be pending when an injection is absent.
export const inject = process.platform === 'win32' ? ['tools', 'computerUse', 'systemPrompt'] : [];
export async function apply(ctx, config = {}) {
  const choice = ctx.root.get('launchEnvironment')?.gxdeComputerUse;
  if (!Object.isFrozen(choice) || choice?.version !== 1 || choice.enabled !== true
    || choice.provider !== computerUseTargets[process.platform]?.provider || Object.keys(config).length) {
    throw new Error('Native Computer Use requires the local Host selection without configuration overrides');
  }
  if (process.platform === 'win32') {
    await ctx.plugin(await import(windowsConsent), {});
    requireWindowsConsent(ctx);
  } else if (process.platform === 'darwin') await ctx.plugin(await import(macAdapter), { agentPreset: 'ptc' });
  else throw new Error('Native Computer Use entry is only available on Windows and macOS');
}

export function requireWindowsConsent(ctx) {
  const tools = ctx.get('tools');
  if (ctx.get('computerUse')?.providerName !== computerUseTargets.win32.provider
    || ctx.get('gxdeWindowsSafety')?.snapshot().state !== 'idle'
    || !tools?.get('gxde_windows_request_permission')
    || !['get_window_state', 'click', 'type_text'].every(method => tools.get('cua_driver_native__' + method))) {
    throw new Error('Windows Computer Use requires active local consent and guarded native tools');
  }
}

/** Resolve only the official binary selected by this SDK release, not a sibling installation. */
export function nativeComputerUseFiles(platform, arch) {
  if (platform === 'win32' && arch === 'x64') return {
    [`${nativeDriver}/cua_driver_sdk.dll`]: 'db217a8dbbcfd1ec49de6d73e1623a3959c0b5806412d8d5ad0058868c72da69',
    [`${nativeDriver}/cua_driver_node_runtime.node`]: '22ae819c5deda97f8267f2f1fb531ed821ff941c7dd8e71c46607c3d07caf4ea',
    [`${nativeBridge}/uniffi-runtime-napi.win32-x64-msvc.node`]: 'b38574a3b3076521b8d127d92357cc96667930a83fd9cd6d656b6d165de75801',
  };
  if (platform === 'darwin' && ['x64', 'arm64'].includes(arch)) {
    const [bundle, digest] = arch === 'arm64'
      ? ['f0879ec551751eaefd3402b3980575207183f0bf60590e02fb1591e34b740644', '87800c34d6fcacd26cf58b127c317df012245f6cace2d0b409452cb521c5f18d']
      : ['848ea303966d41561060de50cc12e51e729f68dbb71035ea460b353b821cf34d', 'a78065453fff3be060b07ff65eaa327213ddda6706d15e20d589f5fc5504a90a'];
    return { [`${macAdapter}/native/bin/darwin-${arch}/${bundle}/DSH Computer Use.app/Contents/MacOS/dsh-cua-native`]: digest };
  }
  throw new Error(`Unsupported native computer-use target ${platform}/${arch}`);
}

/** The payload owns these packages outright. Do not follow links, junctions or private SDK copies. */
export function computerUseFiles(root, platform) {
  const files = {};
  const chunk = Buffer.allocUnsafe(64 * 1024);
  function visit(path) {
    const directory = join(root, path);
    if (realpathSync(directory) !== directory) throw new Error(`Non-canonical computer-use directory: ${path}`);
    for (const member of readdirSync(directory, { withFileTypes: true })) {
      const child = `${path}/${member.name}`;
      if (member.isDirectory()) {
        if (member.name !== 'node_modules') visit(child);
        else if (readdirSync(join(root, child)).some(name => ['@deepseek-ai', '@trycua', '@ubjs'].includes(name))) {
          throw new Error('Installed computer-use requires one canonical peer installation; private SDK copies are not allowed');
        }
      } else if (member.isFile()) {
        const fd = openSync(join(root, child), 'r');
        try { files[child] = sha256(fd, fstatSync(fd).size, chunk); }
        finally { closeSync(fd); }
      } else throw new Error(`Invalid computer-use file or link: ${child}`);
    }
  }
  for (const name of Object.keys(computerUseTargets[platform].versions)) visit(`node_modules/${name}`);
  return files;
}

function sha256(fd, size, chunk) {
  const digest = createHash('sha256');
  for (let offset = 0; offset < size;) {
    const count = readSync(fd, chunk, 0, Math.min(chunk.length, size - offset), offset);
    if (!count) throw new Error('truncated computer-use file while hashing');
    digest.update(chunk.subarray(0, count));
    offset += count;
  }
  return digest.digest('hex');
}

/** The standalone deb owns the helper. Ignore PATH, DPKG_ROOT and caller-supplied package databases. */
export function requireSystemComputerUse(capability) {
  const path = computerUseHelper;
  const stat = lstatSync(path, { throwIfNoEntry: false });
  if (!stat) throw new Error('Installed computer-use helper is missing: ' + path);
  if (!stat.isFile() || stat.uid !== 0 || stat.mode & 0o022 || realpathSync(path) !== path) {
    throw new Error('Computer-use requires the root-owned, non-writable standalone helper at ' + path);
  }
  const query = execFileSync('/usr/bin/dpkg-query', ['--show', '--showformat=${Status}\n${Version}\n${db-fsys:Files}', 'gxde-computer-use'], {
    encoding: 'utf8', env: { LC_ALL: 'C' }, stdio: ['ignore', 'pipe', 'pipe'], timeout: 3000,
  });
  const [status, version, ...paths] = query.split('\n');
  if (status !== 'install ok installed' || version !== capability.helperVersion || !paths.includes(' ' + path)) {
    throw new Error(`Computer-use requires installed gxde-computer-use (= ${capability.helperVersion}) owning ${path}`);
  }
  if (requireComputerUseHelper(path) !== capability.helperSha256) {
    throw new Error('Installed computer-use helper SHA-256 digest does not match the runtime manifest');
  }
}

const runtimeFiles = ['index.mjs', 'safety.mjs', 'image.mjs', 'bridge.mjs', 'cordis.patch.yml', 'dist/safety.d.ts'];
const packageExports = {
  '.': './index.mjs', './safety': { types: './dist/safety.d.ts' }, './bridge': './bridge.mjs',
  './cordis.patch.yml': './cordis.patch.yml', './package.json': './package.json',
};
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const inside = (root, path) => {
  const value = relative(root, path);
  return value !== '' && value !== '..' && !value.startsWith('..' + sep) && !isAbsolute(value);
};

/** The installed W3 pack has a fixed runtime contract, not an installable dependency graph. */
export function readComputerUsePackage(directory) {
  try {
    directory = realpathSync(directory);
    if (!statSync(directory).isDirectory()) throw new Error('provider input must be a package directory');
    const files = new Map();
    // npm also packs metadata and README independently of the declared runtime files.
    for (const name of ['package.json', 'README.md', ...runtimeFiles]) {
      const path = realpathSync(join(directory, name));
      if (!inside(directory, path) || !statSync(path).isFile()) {
        throw new Error(`provider file is not a regular file inside its package: ${name}`);
      }
      accessSync(path, constants.R_OK);
      files.set(name, path);
    }
    const manifest = JSON.parse(readFileSync(files.get('package.json'), 'utf8'));
    if (!record(manifest) || manifest.name !== computerUsePackage || manifest.type !== 'module'
      || manifest.main !== './index.mjs' || !isDeepStrictEqual(manifest.exports, packageExports)) {
      throw new Error(`expected ${computerUsePackage} with its materialized runtime exports`);
    }
    if (manifest.version !== computerUseTargets.linux.versions[computerUsePackage]) {
      throw new Error('provider version does not match the reviewed Linux package');
    }
    if (!record(manifest.gxdeComputerUse) || manifest.gxdeComputerUse.launchBinding !== 1) {
      throw new Error('provider must support managed launch binding v1; install the reviewed successor package');
    }
    if (!Array.isArray(manifest.files) || manifest.files.length !== runtimeFiles.length
      || !isDeepStrictEqual(new Set(manifest.files), new Set(runtimeFiles))) {
      throw new Error('provider must declare only its materialized runtime files');
    }
    if (!isDeepStrictEqual(manifest.dsh?.bundle?.platforms, ['linux'])
      || manifest.dsh?.bundle?.patch !== './cordis.patch.yml'
      || (manifest.os !== undefined && !isDeepStrictEqual(manifest.os, ['linux']))) {
      throw new Error('provider must declare the Linux computer-use bundle and its package-local patch');
    }
    for (const key of ['dependencies', 'optionalDependencies', 'peerDependenciesMeta']) {
      if (manifest[key] !== undefined && (!record(manifest[key]) || Object.keys(manifest[key]).length)) {
        throw new Error(`provider must not carry ${key}; reuse the installation-owned peers`);
      }
    }
    for (const key of ['bundleDependencies', 'bundledDependencies']) {
      if (manifest[key] !== undefined && manifest[key] !== false
        && (!Array.isArray(manifest[key]) || manifest[key].length)) {
        throw new Error('provider must not carry bundled dependencies');
      }
    }
    if (!isDeepStrictEqual(manifest.peerDependencies, computerUsePeers)) {
      throw new Error('provider requires exact Cordis 4.1.0 and official computer-use 0.2.2-rc.1 peers');
    }
    return { directory, manifest, files };
  } catch (cause) {
    throw new Error(`Invalid computer-use provider ${directory}: ${cause.message}`, { cause });
  }
}

// ELF class, byte order and e_machine for native Linux Node architectures.
const elfTargets = {
  x64: [2, 1, 62], arm64: [2, 1, 183], ia32: [1, 1, 3], arm: [1, 1, 40],
  ppc64: [2, 1, 21], s390x: [2, 2, 22], riscv64: [2, 1, 243], loong64: [2, 1, 258],
};

/** Inspect native ELF structure without executing it, then hash the same open file in bounded chunks. */
export function requireComputerUseHelper(path, arch = process.arch) {
  let fd;
  try {
    const target = elfTargets[arch];
    if (!target) throw new Error('unsupported native helper architecture');
    fd = openSync(path, 'r');
    const stat = fstatSync(fd);
    if (!stat.isFile() || !(stat.mode & 0o111)) throw new Error('helper must be an executable regular file');
    accessSync(path, constants.X_OK);
    const header = Buffer.alloc(64);
    const take = (bytes, offset) => {
      if (readSync(fd, bytes, 0, bytes.length, offset) !== bytes.length) throw new Error('truncated ELF input');
    };
    take(header, 0);
    if (header.readUInt32BE(0) !== 0x7f454c46 || header[6] !== 1 || ![0, 3].includes(header[7]) || header[8] !== 0) {
      throw new Error('helper must be a native Linux ELF executable, not a script or foreign binary');
    }
    if (header[4] !== target[0] || header[5] !== target[1]) throw new Error('ELF class or byte order does not match the native architecture');
    const wide = header[4] === 2, little = header[5] === 1;
    const u16 = (bytes, offset) => little ? bytes.readUInt16LE(offset) : bytes.readUInt16BE(offset);
    const u32 = (bytes, offset) => little ? bytes.readUInt32LE(offset) : bytes.readUInt32BE(offset);
    const address = (bytes, offset) => wide
      ? (little ? bytes.readBigUInt64LE(offset) : bytes.readBigUInt64BE(offset)) : BigInt(u32(bytes, offset));
    if (u16(header, 18) !== target[2]) throw new Error('ELF machine does not match the native architecture');
    if (![2, 3].includes(u16(header, 16)) || u32(header, 20) !== 1) throw new Error('ELF must be an executable or PIE');
    const headerSize = wide ? 64 : 52, programSize = wide ? 56 : 32;
    const entry = address(header, 24), programOffset = address(header, wide ? 32 : 28);
    const programCount = u16(header, wide ? 56 : 44);
    if (u16(header, wide ? 52 : 40) !== headerSize || u16(header, wide ? 54 : 42) !== programSize
      || !programCount || programCount === 0xffff || programOffset < BigInt(headerSize)
      || programOffset + BigInt(programSize * programCount) > BigInt(stat.size)) {
      throw new Error('invalid ELF program-header bounds');
    }
    const program = Buffer.alloc(programSize);
    let executableEntry = false;
    for (let index = 0; index < programCount; index++) {
      take(program, Number(programOffset) + index * programSize);
      if (u32(program, 0) !== 1) continue; // PT_LOAD
      const offset = address(program, wide ? 8 : 4), virtual = address(program, wide ? 16 : 8);
      const size = address(program, wide ? 32 : 16), memory = address(program, wide ? 40 : 20);
      if (offset + size > BigInt(stat.size) || size > memory) throw new Error('invalid ELF load-segment bounds');
      if ((u32(program, wide ? 4 : 24) & 1) && entry !== 0n && entry >= virtual && entry - virtual < size) executableEntry = true;
    }
    if (!executableEntry) throw new Error('ELF has no file-backed executable entry point');
    return sha256(fd, stat.size, Buffer.allocUnsafe(64 * 1024));
  } catch (cause) {
    throw new Error(`Invalid Linux/${arch} computer-use helper ${path}: ${cause.message}`, { cause });
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}
