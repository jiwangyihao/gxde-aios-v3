import { createHash } from 'node:crypto';
import { accessSync, closeSync, constants, fstatSync, openSync, readFileSync, readSync, realpathSync, statSync } from 'node:fs';
import { isAbsolute, join, relative, sep } from 'node:path';
import { isDeepStrictEqual } from 'node:util';

export const computerUsePackage = 'gxde-dsh-computer-use';
export const computerUseProviderName = 'gxde-computer-use-linux';
export const computerUseHelper = 'bin/gxde-computer-use';
export const computerUsePeers = Object.freeze({
  '@deepseek-ai/cordis': '4.1.0',
  '@deepseek-ai/dsh-computer-use': '0.2.2-rc.1',
});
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
    if (typeof manifest.version !== 'string'
      || !/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([\da-zA-Z-]+(?:\.[\da-zA-Z-]+)*))?(?:\+[\da-zA-Z-]+(?:\.[\da-zA-Z-]+)*)?$/.test(manifest.version)
      || manifest.version.split('+')[0].split('-').slice(1).join('-').split('.').some(part => /^0\d+$/.test(part))) {
      throw new Error('provider requires a valid package version');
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
    const digest = createHash('sha256'), chunk = Buffer.allocUnsafe(64 * 1024);
    for (let offset = 0; offset < stat.size;) {
      const count = readSync(fd, chunk, 0, Math.min(chunk.length, stat.size - offset), offset);
      if (!count) throw new Error('truncated helper while hashing');
      digest.update(chunk.subarray(0, count));
      offset += count;
    }
    return digest.digest('hex');
  } catch (cause) {
    throw new Error(`Invalid Linux/${arch} computer-use helper ${path}: ${cause.message}`, { cause });
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}
