// Windows-input cases observe launch callbacks without executing PE; the optional native probe uses the current Node only.
// <Node> windows-node-license.mjs <official-Windows-Node-directory> [current-native-Node-LICENSE]
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { constants, existsSync } from 'node:fs';
import { chmod, copyFile, mkdir, mkdtemp, open, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { promisify } from 'node:util';
import { tmpdir } from 'node:os';
import { copyNativeNodeLicense, preparePackagedNode } from '../scripts/package-host.mjs';
import { fileSha256 } from '../scripts/host-preparation.mjs';
import { requireWindowsPE } from '../scripts/windows-runtime.mjs';

assert.ok(process.argv[2], 'Supply the exact official Windows Node directory');
const official = resolve(process.argv[2]);
const release = JSON.parse(await readFile(new URL('../scripts/windows-node-release.json', import.meta.url), 'utf8'));
const notices = await readFile(join(official, 'LICENSE'));
assert.equal(notices.length, release.licenseBytes);
assert.equal(await fileSha256(join(official, 'LICENSE')), release.licenseSha256);
const parent = await mkdtemp(join(tmpdir(), 'windows-node-license-'));
const results = [];
let serial = 0;
let nativeProbeExecuted = false;
async function capsule(version = release.version, arch = release.arch, binary = false) {
  const root = join(parent, 'stage-' + serial++, 'node_modules', 'node'), native = join(root, 'node_modules', 'node-win-' + arch);
  await mkdir(native, { recursive: true });
  await mkdir(join(root, 'bin'));
  await writeFile(join(root, 'package.json'), JSON.stringify({ name: 'node', version }));
  await writeFile(join(native, 'package.json'), JSON.stringify({ name: 'node-win-' + arch, version, bin: { node: 'bin/node.exe' } }));
  // The npm capsule has no LICENSE. Only the final bundled binary is consumed by this assembly check.
  if (binary) {
    await copyFile(join(official, 'node.exe'), join(root, 'bin/node.exe'), constants.COPYFILE_FICLONE);
    await chmod(join(root, 'bin/node.exe'), 0o755);
  }
  return root;
}
async function refused(label, root, distribution, expected, arch = 'x64') {
  await assert.rejects(copyNativeNodeLicense(root, 'win32', arch, distribution), expected);
  await assert.rejects(readFile(join(root, 'LICENSE')), { code: 'ENOENT' });
  results.push({ label, rejected: true, noLicensePublished: true });
}

// This is the same orchestration called by packageHost, not just the license-copy helper.
// The Windows launch callback is observed without executing the PE; publication is a real rename.
async function probeOrder(label, nodePackage, distribution, expectedFailure) {
  const staging = dirname(dirname(nodePackage)), output = join(parent, 'published-' + serial++);
  let starts = 0;
  const assemble = async () => {
    const prepared = await preparePackagedNode(staging, { node: release.version }, {
      platform: 'win32', arch: 'x64', nodeDistribution: distribution,
      launch: async file => {
        starts++;
        assert.deepEqual(await readFile(join(nodePackage, 'LICENSE')), notices, 'Complete notices must exist before the identity probe');
        return { stdout: JSON.stringify({ platform: 'win32', arch: 'x64', version: release.version, execPath: file }) };
      },
    });
    await rename(staging, output);
    return prepared;
  };
  if (expectedFailure) {
    await assert.rejects(assemble(), expectedFailure);
    assert.equal(starts, 0, 'Rejected candidate must never reach the launch callback');
    assert.equal(existsSync(output), false, 'Rejected candidate must not be published');
  } else {
    const prepared = await assemble();
    assert.equal(starts, 1, 'Admitted candidate must still run the identity probe');
    assert.equal(prepared.nodeLicense.sha256, release.licenseSha256);
    assert.deepEqual(await readFile(join(output, 'node_modules/node/LICENSE')), notices);
  }
  results.push({ label, startupCallbacks: starts, outputExists: existsSync(output), windowsProcessExecuted: false });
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

  await probeOrder('prelaunch missing LICENSE', await capsule(release.version, release.arch, true), missing, /official Node LICENSE.*missing/);
  const alteredCandidate = await capsule(release.version, release.arch, true);
  const candidateFile = join(alteredCandidate, 'bin/node.exe');
  const handle = await open(candidateFile, 'r+');
  try {
    const position = (await handle.stat()).size - 1, byte = Buffer.alloc(1);
    await handle.read(byte, 0, 1, position);
    byte[0] ^= 1;
    await handle.write(byte, 0, 1, position);
  } finally { await handle.close(); }
  assert.equal(requireWindowsPE(candidateFile, 'x64', true).machine, 0x8664, 'Digest rejection must exercise a still-valid x64 PE');
  await probeOrder('prelaunch valid PE with wrong digest', alteredCandidate, official, /tool SHA-256 mismatch/);
  await writeFile(join(wrong, 'LICENSE'), altered);
  await probeOrder('prelaunch incorrect complete LICENSE hash', await capsule(release.version, release.arch, true), wrong, /approved complete notices/);
  await probeOrder('prelaunch official binary mismatch', await capsule(release.version, release.arch, true), badSource, /tool SHA-256 mismatch/);
  await probeOrder('prelaunch matching official inputs', await capsule(release.version, release.arch, true), official);

  if (process.argv[3]) {
    const staging = join(parent, 'native-probe'), nodePackage = join(staging, 'node_modules/node');
    const family = process.platform === 'darwin' && process.arch === 'arm64' ? 'node-bin' : 'node';
    const platformName = process.platform === 'win32' ? 'win' : process.platform;
    const native = join(nodePackage, 'node_modules', family + '-' + platformName + '-' + process.arch);
    await mkdir(native, { recursive: true }); await mkdir(join(nodePackage, 'bin'));
    await writeFile(join(nodePackage, 'package.json'), JSON.stringify({ name: 'node', version: process.versions.node }));
    await writeFile(join(native, 'package.json'), JSON.stringify({ name: family + '-' + platformName + '-' + process.arch, version: process.versions.node }));
    await copyFile(resolve(process.argv[3]), join(native, 'LICENSE'));
    const binary = join(nodePackage, 'bin', process.platform === 'win32' ? 'node.exe' : 'node');
    await copyFile(process.execPath, binary, constants.COPYFILE_FICLONE); await chmod(binary, 0o755);
    let probes = 0;
    const execute = promisify(execFile);
    const prepared = await preparePackagedNode(staging, { node: process.versions.node }, {
      nodeDistribution: process.platform === 'win32' ? official : undefined,
      launch: async (...args) => { probes++; return execute(...args); },
    });
    assert.equal(probes, 1);
    nativeProbeExecuted = true;
    assert.equal(prepared.node, binary);
    assert.deepEqual(await readFile(join(nodePackage, 'LICENSE')), await readFile(resolve(process.argv[3])));
    console.log('GXDE_NATIVE_NODE_PROBE ' + JSON.stringify({ platform: process.platform, arch: process.arch, version: process.versions.node, probes, nativeProcessExecuted: true }));
  }
  console.log('GXDE_WINDOWS_NODE_LICENSE ' + JSON.stringify({ sourceVersion: release.version, sourceArchitecture: release.arch,
    nativeExecution: process.platform === 'win32' && nativeProbeExecuted, results }));
} finally {
  await rm(parent, { recursive: true, force: true });
}
