// Static assembly proof using the real, checksum-verified Windows Node ZIP contents. No PE is executed.
// <Node> windows-node-license.mjs <official-Node-directory>
import assert from 'node:assert/strict';
import { constants } from 'node:fs';
import { copyFile, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { copyNativeNodeLicense } from '../scripts/package-host.mjs';
import { fileSha256 } from '../scripts/host-preparation.mjs';

assert.ok(process.argv[2], 'Supply the exact official Windows Node directory');
const official = resolve(process.argv[2]);
const release = JSON.parse(await readFile(new URL('../scripts/windows-node-release.json', import.meta.url), 'utf8'));
const notices = await readFile(join(official, 'LICENSE'));
assert.equal(notices.length, release.licenseBytes);
assert.equal(await fileSha256(join(official, 'LICENSE')), release.licenseSha256);
const parent = await mkdtemp(join(tmpdir(), 'windows-node-license-'));
const results = [];
let serial = 0;
async function capsule(version = release.version, arch = release.arch, binary = false) {
  const root = join(parent, 'capsule-' + serial++), native = join(root, 'node_modules', 'node-win-' + arch);
  await mkdir(native, { recursive: true });
  await mkdir(join(root, 'bin'));
  await writeFile(join(root, 'package.json'), JSON.stringify({ name: 'node', version }));
  await writeFile(join(native, 'package.json'), JSON.stringify({ name: 'node-win-' + arch, version, bin: { node: 'bin/node.exe' } }));
  // The npm capsule has no LICENSE. Only the final bundled binary is consumed by this assembly check.
  if (binary) await copyFile(join(official, 'node.exe'), join(root, 'bin/node.exe'), constants.COPYFILE_FICLONE);
  return root;
}
async function refused(label, root, distribution, expected, arch = 'x64') {
  await assert.rejects(copyNativeNodeLicense(root, 'win32', arch, distribution), expected);
  await assert.rejects(readFile(join(root, 'LICENSE')), { code: 'ENOENT' });
  results.push({ label, rejected: true, noLicensePublished: true });
}
try {
  const valid = await capsule(release.version, release.arch, true);
  const result = await copyNativeNodeLicense(valid, 'win32', 'x64', official);
  assert.deepEqual(await readFile(join(valid, 'LICENSE')), notices, 'All third-party notice bytes must survive assembly');
  assert.equal(result.version, release.version);
  assert.equal(result.arch, 'x64');
  assert.equal(result.sha256, release.licenseSha256);
  assert.equal(result.executableSha256, release.executableSha256);
  results.push({ label: 'official Windows release', copiedBytes: notices.length, licenseSha256: result.sha256, executableSha256: result.executableSha256 });

  const missing = join(parent, 'missing-license');
  await mkdir(missing);
  await refused('missing official LICENSE', await capsule(), missing, /official Node LICENSE.*missing/);

  const wrong = join(parent, 'wrong-license');
  await mkdir(wrong);
  const altered = Buffer.from(notices); altered[0] ^= 1;
  await writeFile(join(wrong, 'LICENSE'), altered);
  await refused('same-size incorrect notices', await capsule(), wrong, /approved complete notices/);
  await writeFile(join(wrong, 'LICENSE'), notices.subarray(0, 128));
  await refused('truncated notices', await capsule(), wrong, /approved complete notices/);

  await refused('wrong Node release', await capsule('24.11.0'), official, /version and architecture/);
  await refused('wrong architecture', await capsule(release.version, 'arm64'), official, /version and architecture/, 'arm64');

  const badBinary = await capsule();
  await writeFile(join(badBinary, 'bin/node.exe'), 'Not the approved Windows Node executable');
  await refused('packaged binary mismatch', badBinary, official, /tool SHA-256 mismatch/);

  const badSource = join(parent, 'wrong-official-binary');
  await mkdir(badSource);
  await writeFile(join(badSource, 'LICENSE'), notices);
  await writeFile(join(badSource, 'node.exe'), 'Not the approved distribution executable');
  await refused('distribution binary mismatch', await capsule(), badSource, /tool SHA-256 mismatch/);
  console.log('GXDE_WINDOWS_NODE_LICENSE ' + JSON.stringify({ sourceVersion: release.version, sourceArchitecture: release.arch, nativeExecution: false, results }));
} finally {
  await rm(parent, { recursive: true, force: true });
}
