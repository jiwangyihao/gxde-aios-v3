import assert from 'node:assert/strict';
import { lstat, mkdir, readFile, rename, symlink, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { finishLinks } from '../scripts/package-host.mjs';
import { requireWindowsDependencies, requireWindowsPE } from '../scripts/windows-runtime.mjs';

// Structural PE fixtures only. They contain no runnable program and are never loaded.
function pe(executable = true) {
  const bytes = Buffer.alloc(1024), offset = 128, optional = offset + 24, section = optional + 240;
  bytes.writeUInt16LE(0x5a4d, 0);
  bytes.writeUInt32LE(offset, 60);
  bytes.writeUInt32LE(0x00004550, offset);
  bytes.writeUInt16LE(0x8664, offset + 4);
  bytes.writeUInt16LE(1, offset + 6);
  bytes.writeUInt16LE(240, offset + 20);
  bytes.writeUInt16LE(executable ? 0x22 : 0x2022, offset + 22);
  bytes.writeUInt16LE(0x20b, optional);
  bytes.writeUInt32LE(0x1000, optional + 16);
  bytes.writeUInt32LE(0x2000, optional + 56);
  bytes.writeUInt32LE(0x200, section + 8);
  bytes.writeUInt32LE(0x1000, section + 12);
  bytes.writeUInt32LE(0x200, section + 16);
  bytes.writeUInt32LE(0x200, section + 20);
  bytes.writeUInt32LE(0x60000020, section + 36);
  return bytes;
}

export async function checkWindowsRuntime(parent) {
  const binary = join(parent, 'Windows native header fixture');
  for (const executable of [true, false]) {
    await writeFile(binary, pe(executable));
    assert.deepEqual(requireWindowsPE(binary, 'x64', executable), { arch: 'x64', executable, machine: 0x8664 });
    assert.throws(() => requireWindowsPE(binary, 'x64', !executable), /expected an executable|expected a native DLL/);
    assert.throws(() => requireWindowsPE(binary, 'arm64', executable), /only Windows x64/);
  }
  for (const [label, mutate, message] of [
    ['foreign executable', bytes => bytes.writeUInt32LE(0x464c457f, 0), /MZ\/PE/],
    ['x86 machine', bytes => bytes.writeUInt16LE(0x14c, 132), /machine does not match/],
    ['ARM machine', bytes => bytes.writeUInt16LE(0xaa64, 132), /machine does not match/],
    ['PE32', bytes => bytes.writeUInt16LE(0x10b, 152), /PE32\+/],
    ['header offset', bytes => bytes.writeUInt32LE(0xfffffff0, 60), /truncated/],
    ['no sections', bytes => bytes.writeUInt16LE(0, 134), /incomplete/],
    ['short optional header', bytes => bytes.writeUInt16LE(1, 148), /incomplete/],
    ['truncated table', bytes => bytes.writeUInt16LE(100, 134), /section table/],
    ['truncated data', bytes => bytes.writeUInt32LE(0xfffffff0, 412), /section data/],
    ['no entry point', bytes => bytes.writeUInt32LE(0, 168), /entry point/],
    ['nonexecutable entry', bytes => bytes.writeUInt32LE(0x40000040, 428), /executable section/],
  ]) {
    const bytes = pe(); mutate(bytes); await writeFile(binary, bytes);
    assert.throws(() => requireWindowsPE(binary, 'x64', true), message, label);
  }
  await writeFile(binary, Buffer.from('MZ'));
  assert.throws(() => requireWindowsPE(binary, 'x64', true), /truncated/);
  if (process.platform !== 'win32') {
    assert.throws(() => requireWindowsDependencies({ manifest: { arch: 'x64' } }, () => {
      throw new Error('A foreign addon must never be opened');
    }), /requires native Windows x64/);
  }

  const root = join(parent, 'Windows movable payload'), target = join(root, 'packages', 'fixture');
  await mkdir(target, { recursive: true });
  await writeFile(join(target, 'data'), 'Portable fixture contents, not a service.');
  await mkdir(join(root, 'node_modules'));
  const alias = join(root, 'node_modules', 'fixture');
  await symlink(target, alias, 'junction');
  await finishLinks(root, [], false, 'win32');
  assert.equal((await lstat(alias)).isSymbolicLink(), false, 'A Windows payload cannot retain a staging-root junction');
  const moved = root + ' moved 空格';
  await rename(root, moved);
  assert.equal(await readFile(join(moved, 'node_modules', 'fixture', 'data'), 'utf8'), 'Portable fixture contents, not a service.');

  const outside = join(parent, 'outside payload');
  await mkdir(outside);
  const escape = join(moved, 'escape');
  await symlink(outside, escape, 'junction');
  await assert.rejects(finishLinks(moved, [], false, 'win32'), /leaves the payload/);
  assert.equal((await lstat(escape)).isSymbolicLink(), true, 'Reject an escaping link before replacing it');
}
