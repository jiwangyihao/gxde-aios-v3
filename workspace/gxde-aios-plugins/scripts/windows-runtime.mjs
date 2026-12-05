import { closeSync, fstatSync, lstatSync, openSync, readFileSync, readSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, relative, resolve } from 'node:path';

/** Inspect PE headers without loading foreign executables or addon fixtures. */
export function requireWindowsPE(path, arch = 'x64', executable = false) {
  let fd;
  try {
    if (arch !== 'x64') throw new Error('only Windows x64 is supported');
    fd = openSync(path, 'r');
    const stat = fstatSync(fd);
    if (!stat.isFile()) throw new Error('expected a regular PE file');
    const read = (length, offset) => {
      if (offset < 0 || offset + length > stat.size) throw new Error('truncated PE headers');
      const buffer = Buffer.alloc(length);
      if (readSync(fd, buffer, 0, length, offset) !== length) throw new Error('truncated PE headers');
      return buffer;
    };
    const dos = read(64, 0);
    if (dos.readUInt16LE(0) !== 0x5a4d) throw new Error('expected an MZ/PE image');
    const offset = dos.readUInt32LE(60);
    if (offset < 64) throw new Error('invalid PE header offset');
    const pe = read(24, offset);
    if (pe.readUInt32LE(0) !== 0x00004550 || pe.readUInt16LE(4) !== 0x8664) {
      throw new Error('PE machine does not match Windows x64');
    }
    const count = pe.readUInt16LE(6), optionalSize = pe.readUInt16LE(20), flags = pe.readUInt16LE(22);
    if (!count || optionalSize < 112 || !(flags & 2)) throw new Error('incomplete executable PE image');
    const optional = read(112, offset + 24);
    if (optional.readUInt16LE(0) !== 0x20b) throw new Error('expected PE32+');
    const dll = Boolean(flags & 0x2000);
    if (dll === executable) throw new Error(executable ? 'expected an executable, not a DLL' : 'expected a native DLL/addon');
    const imageSize = optional.readUInt32LE(56), entry = optional.readUInt32LE(16);
    if (!imageSize || (executable && (!entry || entry >= imageSize))) throw new Error('invalid PE image or entry point');
    const table = offset + 24 + optionalSize;
    if (table + count * 40 > stat.size) throw new Error('truncated PE section table');
    const section = Buffer.alloc(40);
    let executableEntry = !executable;
    for (let index = 0; index < count; index++) {
      if (readSync(fd, section, 0, 40, table + index * 40) !== 40) throw new Error('truncated PE section');
      const virtualSize = section.readUInt32LE(8), address = section.readUInt32LE(12);
      const rawSize = section.readUInt32LE(16), rawOffset = section.readUInt32LE(20);
      if (rawSize && (!rawOffset || rawOffset + rawSize > stat.size)) throw new Error('truncated PE section data');
      if (executable && (section.readUInt32LE(36) & 0x20000000)
        && entry >= address && entry < address + Math.max(virtualSize, rawSize)) executableEntry = true;
    }
    if (!executableEntry) throw new Error('PE entry point is not in an executable section');
    return { arch, executable, machine: 0x8664 };
  } catch (cause) {
    throw new Error(`Invalid Windows/${arch} native input ${path}: ${cause.message}`, { cause });
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}

/** Validate the pinned Windows startup dependencies from their real consumers.
 * Native addon loading happens only on native Windows, under the bundled Node;
 * it checks ABI and dependent DLL loading without opening a PTY or a desktop.
 */
export function requireWindowsDependencies(runtime, runtimeFile) {
  if (process.platform !== 'win32' || process.arch !== 'x64' || runtime.manifest.arch !== 'x64') {
    throw new Error('Windows dependency loading requires native Windows x64');
  }
  const anchor = join(runtime.root, 'package.json'), require = createRequire(anchor);
  const checked = new Set(), loaded = new Set();
  const file = (path, executable = false) => runtimeFile(path, executable);
  function module(specifier, from = anchor) {
    try { return file(createRequire(from).resolve(specifier)); }
    catch (cause) { throw new Error(`Required Windows dependency ${specifier} from ${relative(runtime.root, from)} is unavailable: ${cause.message}`, { cause }); }
  }
  function binary(path, executable = false) {
    const actual = file(path, executable);
    const identity = (executable ? 'exe:' : 'dll:') + actual;
    if (!checked.has(identity)) {
      requireWindowsPE(actual, 'x64', executable);
      checked.add(identity);
    }
    return actual;
  }
  function addon(path) {
    const actual = binary(path);
    if (!loaded.has(actual)) { require(actual); loaded.add(actual); }
    return actual;
  }
  const pty = module('node-pty', module('@deepseek-ai/dsh-subprocess-local'));
  let conpty;
  for (const name of ['conpty', 'conpty_console_list']) {
    // Same precedence as the pinned node-pty loader; do not skip a broken preferred addon.
    const candidates = ['build/Release', 'build/Debug', 'prebuilds/win32-x64']
      .flatMap(path => [join(dirname(pty), '..', path, name + '.node'), join(dirname(pty), path, name + '.node')]);
    const selected = candidates.find(path => lstatSync(path, { throwIfNoEntry: false }));
    if (!selected) throw new Error(`Required Windows ${name} addon is missing`);
    const actual = addon(selected);
    if (name === 'conpty') conpty = dirname(actual);
  }
  binary(join(conpty, 'conpty', 'conpty.dll'));
  binary(join(conpty, 'conpty', 'OpenConsole.exe'), true);

  const consumers = new Set();
  for (const consumer of ['@deepseek-ai/dsh-attachment-local', 'gxde-plugin-portal']) {
    const sharp = module('sharp', module(consumer));
    if (consumers.has(sharp)) continue;
    consumers.add(sharp);
    const wrapper = module('@img/sharp-win32-x64/sharp.node', sharp);
    let native = wrapper;
    if (!wrapper.endsWith('.node')) {
      const target = readFileSync(wrapper, 'utf8').match(/module\.exports\s*=\s*require\(\s*(['"])(\.\/[^'"]+\.node)\1\s*\)\s*;?\s*$/);
      if (!target) throw new Error(`Unsupported pinned sharp Windows wrapper ${wrapper}`);
      native = resolve(dirname(wrapper), target[2]);
    }
    addon(native);
    require(sharp);
  }
  // Windows JSONL publication and Win32 process ownership use Koffi, not POSIX flock.
  for (const consumer of ['@deepseek-ai/dsh-session-persistence-jsonl', '@deepseek-ai/dsh-win32-process']) {
    const koffi = module('koffi', module(consumer));
    if (consumers.has(koffi)) continue;
    consumers.add(koffi);
    const wrapper = module('@koromix/koffi-win32-x64', koffi);
    addon(join(dirname(wrapper), 'win32_x64', 'koffi.node'));
    require(koffi);
  }
  const ripgrep = module('@vscode/ripgrep', module('@deepseek-ai/dsh-tool-fs-search'));
  binary(module('@vscode/ripgrep-win32-x64/bin/rg.exe', ripgrep), true);
  return checked;
}
