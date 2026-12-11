#!/usr/bin/env node
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import { chmod, copyFile, lstat, mkdir, readdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs, promisify } from 'node:util';

const run = promisify(execFile);
const sourceDirectory = dirname(fileURLToPath(import.meta.url));
const sourceNames = ['restricted-worker.c', 'restricted-worker-abi.h', 'restricted-worker-build.mjs'];
const compiler = '/usr/bin/cc', linker = '/usr/bin/ld';
const environment = { PATH: '/usr/bin:/bin', LC_ALL: 'C', SOURCE_DATE_EPOCH: '0' };
const compilerToolArgs = ['-m64', '-B/usr/bin/'];
const compileArgs = ['-std=c11', '-O2', ...compilerToolArgs, '-march=x86-64', '-mtune=generic',
  '-ffreestanding', '-fno-builtin', '-fno-tree-loop-distribute-patterns', '-nostdinc',
  '-fno-stack-protector', '-fno-stack-clash-protection', '-fno-asynchronous-unwind-tables',
  '-fno-unwind-tables', '-fno-pie', '-fno-pic', '-fno-lto', '-fno-ident', '-fcf-protection=none',
  '-mno-red-zone', '-Wall', '-Wextra', '-Werror', '-save-temps=obj',
  '-MD', '-MF', 'restricted-worker.d', '-MT', 'restricted-worker.o', '-v',
  '-c', 'restricted-worker.c', '-o', 'restricted-worker.o'];
const emulation = 'elf_x86_64';
const linkOptions = ['-m', emulation, '-static', '--no-undefined', '--fatal-warnings',
  '--build-id=none', '-z', 'noexecstack'];
const linkArgs = [...linkOptions, '-Map', 'restricted-worker.map', '--cref', '--trace',
  '-o', '../gxde-restricted-worker', 'restricted-worker.o'];
const layoutArgs = [...linkOptions, '--verbose'];
const need = (condition, message) => { if (!condition) throw new Error(`Restricted worker build: ${message}`); };
const json = value => JSON.stringify(value, null, 2) + '\n';
const execute = (file, args, cwd) => run(file, args, { cwd, env: environment, timeout: 30000, maxBuffer: 4 * 1024 * 1024 });
const fingerprint = bytes => ({ bytes: Buffer.byteLength(bytes), sha256: createHash('sha256').update(bytes).digest('hex') });

async function identity(directory, path) {
  const bytes = await readFile(resolve(directory, path));
  return { path, ...fingerprint(bytes) };
}

async function toolIdentity(path, cwd) {
  const resolved = await realpath(path);
  const version = (await execute(path, ['--version'], cwd)).stdout.trim();
  return { ...await identity(cwd, path), resolved, version };
}

async function defaultLinkerLayout(directory) {
  const verbose = await execute(linker, layoutArgs, directory);
  const parts = verbose.stdout.split(/^={10,}\r?$/m);
  need(parts.length === 3 && /using internal linker script:/.test(parts[0])
    && parts[2].trim() === '', 'expected GNU ld built-in default layout');
  const supportedEmulations = parts[0].split(/\r?\n/).filter(line => /^\s+[a-zA-Z0-9_-]+$/.test(line)).map(line => line.trim());
  need(supportedEmulations.includes(emulation), 'native linker lacks the selected emulation');
  // Record the actual system layout without shipping or treating its text as an object input.
  return { kind: 'binutils-built-in', emulation, supportedEmulations,
    query: { executable: linker, args: layoutArgs, cwd: '.', environment },
    stdout: fingerprint(verbose.stdout), stderr: fingerprint(verbose.stderr),
    scriptBetweenSeparatorLines: fingerprint(parts[1]), scriptBodyBundled: false };
}

// Check the actual bytes, not a compiler's success message or a filename suffix.
function inspectElf(bytes, type) {
  const range = (offset, size) => need(Number.isSafeInteger(offset) && Number.isSafeInteger(size)
    && offset >= 0 && size >= 0 && offset <= bytes.length && size <= bytes.length - offset, 'ELF bounds');
  const u64 = offset => {
    const value = bytes.readBigUInt64LE(offset);
    need(value <= BigInt(Number.MAX_SAFE_INTEGER), 'ELF integer exceeds safe range');
    return Number(value);
  };
  range(0, 64);
  need(bytes.subarray(0, 7).equals(Buffer.from([0x7f, 0x45, 0x4c, 0x46, 2, 1, 1]))
    && bytes.readUInt16LE(16) === type && bytes.readUInt16LE(18) === 62
    && bytes.readUInt32LE(20) === 1 && bytes.readUInt16LE(52) === 64, 'expected ELF64 little-endian x86-64');
  const entry = u64(24), phoff = u64(32), shoff = u64(40);
  const phsize = bytes.readUInt16LE(54), phcount = bytes.readUInt16LE(56);
  const shsize = bytes.readUInt16LE(58), shcount = bytes.readUInt16LE(60), namesIndex = bytes.readUInt16LE(62);
  need(shoff >= 64 && shsize === 64 && shcount > 1 && namesIndex > 0 && namesIndex < shcount, 'missing section table');
  range(shoff, shsize * shcount);
  const sections = [];
  for (let i = 0; i < shcount; ++i) {
    const p = shoff + i * shsize;
    const section = { nameOffset: bytes.readUInt32LE(p), type: bytes.readUInt32LE(p + 4),
      flags: u64(p + 8), address: u64(p + 16), offset: u64(p + 24), size: u64(p + 32),
      link: bytes.readUInt32LE(p + 40), entrySize: u64(p + 56) };
    if (section.type !== 8) range(section.offset, section.size);
    need(section.type !== 6 && section.type !== 11, 'dynamic linking section');
    sections.push(section);
  }
  const string = (table, offset) => {
    need(table?.type === 3 && offset < table.size, 'invalid ELF string table');
    const start = table.offset + offset, end = bytes.indexOf(0, start);
    need(end >= start && end < table.offset + table.size, 'unterminated ELF name');
    return bytes.toString('utf8', start, end);
  };
  for (const section of sections) section.name = string(sections[namesIndex], section.nameOffset);
  const tables = sections.filter(section => section.type === 2);
  need(tables.length === 1, 'expected retained symbol table');
  let startSymbol;
  for (const table of tables) {
    need(table.entrySize === 24 && table.size >= 24 && table.size % 24 === 0, 'invalid symbol table');
    for (let p = table.offset; p < table.offset + table.size; p += 24) {
      const nameOffset = bytes.readUInt32LE(p), index = bytes.readUInt16LE(p + 6);
      const name = string(sections[table.link], nameOffset);
      // ELF's first all-zero symbol is the sole allowed SHN_UNDEF entry.
      if (index === 0) need(p === table.offset && bytes.subarray(p, p + 24).every(byte => byte === 0), `undefined symbol: ${name}`);
      if (name === '_start') { need(index > 0 && index < shcount, 'undefined entry'); startSymbol = u64(p + 8); }
    }
  }
  need(startSymbol !== undefined, 'missing _start');
  const programHeaders = [];
  if (type === 1) {
    need(phcount === 0 && phoff === 0, 'relocatable object contains program headers');
  } else {
    need(phoff >= 64 && phsize === 56 && phcount >= 4 && phcount <= 7, 'unexpected executable program headers');
    range(phoff, phsize * phcount);
    for (let i = 0; i < phcount; ++i) {
      const p = phoff + i * phsize;
      const header = { type: bytes.readUInt32LE(p), flags: bytes.readUInt32LE(p + 4), offset: u64(p + 8),
        address: u64(p + 16), fileSize: u64(p + 32), memorySize: u64(p + 40), alignment: u64(p + 48) };
      range(header.offset, header.fileSize);
      need(header.memorySize >= header.fileSize && Number.isSafeInteger(header.address + header.memorySize), 'invalid load size');
      need([1, 6, 0x6474e551, 0x6474e552].includes(header.type), 'unexpected program header (including interpreter/dynamic linking)');
      programHeaders.push(header);
    }
    const loads = programHeaders.filter(header => header.type === 1);
    const stacks = programHeaders.filter(header => header.type === 0x6474e551);
    const relro = programHeaders.filter(header => header.type === 0x6474e552);
    const phdr = programHeaders.filter(header => header.type === 6);
    need(['5,4,6', '4,5,4,6'].includes(loads.map(header => header.flags).join(','))
      && stacks.length === 1 && stacks[0].flags === 6
      && relro.length <= 1 && phdr.length <= 1, 'expected native RX/R/RW or R/RX/R/RW loads and non-executable stack');
    for (let i = 0; i < loads.length; ++i) {
      const load = loads[i], alignment = BigInt(load.alignment);
      need(load.memorySize > 0 && load.memorySize <= 32 * 1024 * 1024
        && alignment >= 4096n && (alignment & (alignment - 1n)) === 0n
        && load.address % load.alignment === load.offset % load.alignment, 'invalid load extent/alignment');
      if (i > 0) need(Math.ceil((loads[i - 1].address + loads[i - 1].memorySize) / 4096)
        <= Math.floor(load.address / 4096), 'overlapping load pages');
    }
    const executable = loads.find(header => header.flags === 5), writable = loads.find(header => header.flags === 6);
    need(loads[0].offset === 0 && loads[0].fileSize >= phoff + phsize * phcount
      && entry === startSymbol && entry >= executable.address && entry < executable.address + executable.fileSize, 'entry not in executable load');
    for (const header of relro) need(header.flags === 4 && header.memorySize > 0
      && header.address >= writable.address && header.address + header.memorySize <= writable.address + writable.memorySize,
    'RELRO must describe a non-executable part of the writable load');
    for (const header of phdr) need(header.flags === 4 && header.offset === phoff
      && header.address === loads[0].address + phoff
      && header.fileSize === phsize * phcount && header.memorySize === header.fileSize, 'invalid mapped program-header table');
    const allowedSections = new Set(['', '.text', '.rodata', '.data', '.data.rel.ro', '.bss', '.symtab', '.strtab', '.shstrtab']);
    for (const section of sections) {
      need(allowedSections.has(section.name), `unexpected executable section: ${section.name}`);
      if ((section.flags & 2) === 0 || section.size === 0) continue;
      need((section.flags & 5) !== 5 && Number.isSafeInteger(section.address + section.size), 'writable-executable or invalid section');
      const load = loads.find(header => section.address >= header.address
        && section.address + section.size <= header.address + header.memorySize);
      need(load && (!(section.flags & 1) || (load.flags & 2)) && (!(section.flags & 4) || (load.flags & 1)), 'section load/permissions mismatch');
      if (section.type !== 8) need(section.offset === load.offset + section.address - load.address
        && section.offset + section.size <= load.offset + load.fileSize, 'section exceeds file-backed load');
    }
    need(sections.some(section => section.name === '.text') && sections.some(section => section.name === '.bss'), 'missing worker sections');
  }
  return { class: 'ELF64', byteOrder: 'little', machine: 'EM_X86_64', type: type === 1 ? 'ET_REL' : 'ET_EXEC',
    entry, undefinedSymbols: [], dynamicLinking: false, programHeaders, sections };
}

const linuxRoot = 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/';
const abiReferences = [
  ['arch/x86/entry/syscalls/syscall_64.tbl', 'GPL-2.0 WITH Linux-syscall-note', 'syscall numbers; x86-64 only, x32 rejected'],
  ['arch/x86/include/uapi/asm/stat.h', 'GPL-2.0 WITH Linux-syscall-note', '144-byte fstat result and mode offset 24'],
  ['arch/x86/include/uapi/asm/signal.h', 'GPL-2.0 WITH Linux-syscall-note', 'signal numbers, SA_RESTORER and x86-64 rt_sigaction layout'],
  ['include/uapi/linux/seccomp.h', 'GPL-2.0 WITH Linux-syscall-note', 'seccomp data layout, mode and action constants'],
  ['include/uapi/linux/filter.h', 'GPL-2.0 WITH Linux-syscall-note', 'classic BPF instruction/program layouts and four-field initializer interface'],
  ['include/uapi/linux/bpf_common.h', 'GPL-2.0 WITH Linux-syscall-note', 'classic BPF instruction opcode values'],
  ['include/uapi/asm-generic/resource.h', 'GPL-2.0 WITH Linux-syscall-note', 'resource limit numbers'],
  ['include/uapi/linux/prctl.h', 'GPL-2.0 WITH Linux-syscall-note', 'no-new-privileges, parent-death and ambient-capability operations'],
  ['include/uapi/linux/capability.h', 'GPL-2.0 WITH Linux-syscall-note', 'capability v3 number and header/data layouts'],
  ['include/uapi/asm-generic/socket.h', 'GPL-2.0 WITH Linux-syscall-note', 'SOL_SOCKET, SO_TYPE and SO_DOMAIN'],
  ['include/uapi/asm-generic/errno-base.h', 'GPL-2.0 WITH Linux-syscall-note', 'EINTR and EINVAL values'],
  ['include/uapi/linux/audit.h', 'GPL-2.0+ WITH Linux-syscall-note', 'AUDIT_ARCH_X86_64 value'],
].map(([path, upstreamSpdx, elements]) => ({ url: `${linuxRoot}${path}?h=v6.12`, upstreamSpdx, elements, included: false }));
const legal = {
  scope: 'This material describes this worker only; it is not the Host dependency notice inventory or release authorization.',
  firstParty: { files: sourceNames, licenseGrant: null,
    notice: 'No first-party license grant was found in this source package metadata. Existing ownership and terms are unchanged. Source and binary release authorization require separate project review; neither follows from this build.' },
  compilation: { systemHeaders: [], compilerHeaders: [], includedUapiHeaders: [], copiedThirdPartyHeaderFiles: [],
    runtimeLibraries: [], crtObjects: [], archiveMembers: [],
    abiUse: 'restricted-worker-abi.h locally declares only the required numeric ABI constants and data layouts, plus first-party syscall/entry glue. Those constants, layouts and filter instructions are compiled; no upstream header bodies, inline functions or runtime library objects are compiled or linked. The dependency file and preprocessed source record the actual translation unit.',
    interpretation: 'The following are exact reference-file notices, not a blanket license assigned to the worker, a claim that a syscall exception covers all kernel code, or an independent legal admission.' },
  abiReferences,
  additionalAbiReferences: ['https://man7.org/linux/man-pages/man2/syscall.2.html',
    'https://man7.org/linux/man-pages/man2/getrlimit.2.html', 'https://man7.org/linux/man-pages/man2/socket.2.html',
    'https://man7.org/linux/man-pages/man7/inode.7.html'],
  licenseReferences: {
    linuxGpl2: `${linuxRoot}LICENSES/preferred/GPL-2.0?h=v6.12`,
    linuxSyscallNote: `${linuxRoot}LICENSES/exceptions/Linux-syscall-note?h=v6.12`,
    linuxLicensingRules: 'https://docs.kernel.org/process/license-rules.html',
    gcc: 'https://gcc.gnu.org/git/?p=gcc.git;a=blob;f=COPYING3;hb=HEAD',
    gccRuntimeException: 'https://gcc.gnu.org/git/?p=gcc.git;a=blob;f=COPYING.RUNTIME;hb=HEAD',
    gccOutputDiscussion: 'https://www.gnu.org/licenses/gcc-exception-3.1-faq.html',
    binutils: 'https://sourceware.org/git/?p=binutils-gdb.git;a=blob;f=COPYING3;hb=HEAD',
    binutilsDefaultLayout: 'https://sourceware.org/binutils/docs/ld/Scripts.html',
  },
  toolchain: 'Compiler, frontend, assembler and linker are build tools, not payload files. Their identities and versions are recorded. No GCC runtime library exception is relied upon to redistribute a runtime library: none is linked. Toolchain references do not establish licensing of generated first-party output.',
  linkerLayout: 'GNU ld uses its recorded native elf_x86_64 built-in default script, not a supplied script. Only hashes and sizes of the complete --verbose output and its delimited script are retained; no third-party script body is bundled or claimed as a linked object. Default SEARCH_DIR directives are not library requests: argv supplies one explicit object and no -l, -L or -T.',
};

/** Only the opt-in package path calls this. Never execute the worker while packaging. */
export async function buildRestrictedWorker(outputDirectory) {
  need(process.platform === 'linux' && process.arch === 'x64', 'requires native Linux x64; no fallback worker');
  const output = resolve(outputDirectory), directory = join(output, 'restricted-worker-build');
  // The caller supplies a fresh staging directory. Do not overwrite any existing worker/build.
  try { await lstat(join(output, 'gxde-restricted-worker')); throw new Error('Restricted worker build: output already exists'); }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
  await mkdir(directory);
  for (const name of sourceNames) await copyFile(join(sourceDirectory, name), join(directory, name), constants.COPYFILE_EXCL);
  const cc = await toolIdentity(compiler, directory), ld = await toolIdentity(linker, directory);
  need(/Free Software Foundation/.test(cc.version) && !/clang/i.test(cc.version) && /^GNU ld /m.test(ld.version), 'GNU C and GNU ld are required');
  const defaultLayout = await defaultLinkerLayout(directory);
  const target = (await execute(compiler, ['-dumpmachine'], directory)).stdout.trim();
  need(/^x86_64-.*linux/.test(target), 'compiler target is not Linux x86-64');
  const frontendArgs = [...compilerToolArgs, '-print-prog-name=cc1'];
  const frontendPath = (await execute(compiler, frontendArgs, directory)).stdout.trim();
  need(isAbsolute(frontendPath), 'compiler frontend path is not explicit');
  const frontend = { ...await identity(directory, frontendPath), resolved: await realpath(frontendPath),
    selection: { executable: compiler, args: frontendArgs } };
  const assemblerArgs = [...compilerToolArgs, '-print-prog-name=as'];
  const assemblerPath = (await execute(compiler, assemblerArgs, directory)).stdout.trim();
  need(isAbsolute(assemblerPath), 'compiler assembler path is not explicit');
  const assembler = { ...await toolIdentity(assemblerPath, directory),
    selection: { executable: compiler, args: assemblerArgs } };
  const compile = await execute(compiler, compileArgs, directory);
  await writeFile(join(directory, 'compiler.stdout.log'), compile.stdout, { flag: 'wx' });
  await writeFile(join(directory, 'compiler.stderr.log'), compile.stderr, { flag: 'wx' });
  const dependencies = (await readFile(join(directory, 'restricted-worker.d'), 'utf8')).replace(/\\\r?\n/g, ' ').trim();
  need(dependencies.startsWith('restricted-worker.o:'), 'unexpected compiler dependency target');
  const includedFiles = [...new Set(dependencies.slice(dependencies.indexOf(':') + 1).trim().split(/\s+/))].sort();
  need(includedFiles.join(',') === ['restricted-worker-abi.h', 'restricted-worker.c'].join(','), 'unexpected compiler/header dependency');
  const object = inspectElf(await readFile(join(directory, 'restricted-worker.o')), 1);
  const link = await execute(linker, linkArgs, directory);
  await writeFile(join(directory, 'linker.stdout.log'), link.stdout, { flag: 'wx' });
  await writeFile(join(directory, 'linker.stderr.log'), link.stderr, { flag: 'wx' });
  const trace = link.stdout.trim().split(/\r?\n/);
  const map = await readFile(join(directory, 'restricted-worker.map'), 'utf8');
  const loads = [...map.matchAll(/^LOAD (.+)$/gm)].map(match => match[1].trim());
  need(trace.length === 1 && trace[0] === 'restricted-worker.o'
    && loads.length === 1 && loads[0] === 'restricted-worker.o'
    && !/^Archive member included/m.test(map), 'linker loaded something other than the sole owned object');
  const worker = inspectElf(await readFile(join(output, 'gxde-restricted-worker')), 2);
  await chmod(join(output, 'gxde-restricted-worker'), 0o755);
  await writeFile(join(directory, 'elf-check.json'), json({ object, worker }), { flag: 'wx' });
  await writeFile(join(directory, 'LEGAL.json'), json(legal), { flag: 'wx' });
  const relinkArgs = linkArgs.map(value => value === '../gxde-restricted-worker' ? 'gxde-restricted-worker.relinked' : value);
  const shell = values => values.map(value => `'${value.replaceAll("'", "'\\''")}'`).join(' ');
  await writeFile(join(directory, 'REBUILD.txt'), [
    'GXDE restricted worker: native Linux x86-64, no libc, libgcc, CRT or system headers.',
    'Read LEGAL.json before redistribution. These commands do not grant source or binary release rights.',
    'provenance.json contains SHA-256/size identities, actual argv/environment, dependency list, tool versions and map/load evidence.',
    'The exact source, local ABI declarations, preprocessed C, assembly and sole relocatable object are included. No supplied linker script is used or included.',
    'Rebuild in a NEW EMPTY directory using a native GNU C compiler at /usr/bin/cc and GNU ld at /usr/bin/ld:',
    '  node restricted-worker-build.mjs --output /absolute/new-empty-directory',
    'Run that command from this directory; it copies these archived sources and never executes the worker.',
    'For a bit-for-bit comparison, use the same compiler/frontend/assembler/linker identities and flags recorded in provenance.json.',
    'GNU ld uses its native elf_x86_64 built-in layout. provenance.json.link.defaultLayout records supported emulations, query argv, and SHA-256/byte lengths of the full --verbose stdout/stderr and script bytes between separator lines; no script body is bundled.',
    'To reproduce the full default-layout stdout hash (same linker, environment and directory):',
    '  env -i PATH=/usr/bin:/bin LC_ALL=C SOURCE_DATE_EPOCH=0 ' + shell([linker, ...layoutArgs]) + ' | sha256sum',
    'To relink only, copy this directory first, cd into the copy, then run (no compiler, -T, -l or -L):',
    '  env -i PATH=/usr/bin:/bin LC_ALL=C SOURCE_DATE_EPOCH=0 ' + shell([linker, ...relinkArgs]),
    'Compare SHA-256 of gxde-restricted-worker.relinked with provenance.json.worker.sha256; do not overwrite the shipped binary.',
    'Independently inspect readelf -h -l -S -s -d -r, the retained section/symbol tables, linker.stdout.log and restricted-worker.map.',
    'Expected: ELF64 x86-64 ET_EXEC, native R/RX/R/RW or RX/R/RW non-overlapping loads, non-executable stack, no writable-executable mappings, interpreter/dynamic sections/undefined symbols. Only valid mapped PHDR and non-executable RELRO headers may additionally occur.',
    'Expected map LOAD and trace: restricted-worker.o only. No archive members, startup objects, libgcc or libc. Missing tools, extra headers, extra link inputs or unexpected ELF shape fail packaging; no fallback.',
    'Packaging does not claim worker behavior testing, a legal admission, or independent verification of these build checks.',
    '',
  ].join('\n'), { flag: 'wx' });
  const artifacts = [];
  for (const name of (await readdir(directory)).sort()) artifacts.push(await identity(directory, name));
  const provenance = {
    schemaVersion: 1, format: 'gxde.restricted-worker-build.v1', target: 'linux-x64',
    worker: await identity(directory, '../gxde-restricted-worker'),
    sources: artifacts.filter(file => sourceNames.includes(file.path)),
    toolchain: { compiler: cc, frontend, assembler, linker: ld, target },
    compile: { executable: compiler, args: compileArgs, cwd: '.', environment, includedFiles,
      dependencyFile: 'restricted-worker.d', stdout: 'compiler.stdout.log', stderr: 'compiler.stderr.log' },
    link: { executable: linker, args: linkArgs, cwd: '.', environment,
      inputs: [artifacts.find(file => file.path === 'restricted-worker.o')], suppliedScript: null, defaultLayout,
      librarySearchRequested: false, libraries: [], archiveMembers: [], crtObjects: [],
      map: 'restricted-worker.map', stdout: 'linker.stdout.log', stderr: 'linker.stderr.log', loads, trace },
    checks: 'elf-check.json', legal: 'LEGAL.json', instructions: 'REBUILD.txt', artifacts,
    independentVerification: false,
  };
  await writeFile(join(directory, 'provenance.json'), json(provenance), { flag: 'wx' });
  return provenance;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const { values } = parseArgs({ options: { output: { type: 'string' } } });
    need(typeof values.output === 'string' && values.output.length > 0, '--output <new-or-empty-directory> is required');
    need(process.platform === 'linux' && process.arch === 'x64', 'requires native Linux x64');
    const directory = resolve(values.output);
    try {
      const status = await lstat(directory);
      need(status.isDirectory() && !status.isSymbolicLink() && (await readdir(directory)).length === 0, '--output must be a new or empty real directory');
    } catch (error) { if (error.code !== 'ENOENT') throw error; await mkdir(directory, { recursive: true }); }
    const result = await buildRestrictedWorker(directory);
    process.stdout.write(json({ worker: result.worker, provenance: 'restricted-worker-build/provenance.json' }));
  } catch (error) {
    process.stderr.write(`${error.message}\n${error.stderr || ''}`);
    process.exitCode = 1;
  }
}
