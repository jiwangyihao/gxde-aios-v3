import { constants } from 'node:fs';
import { chmod, copyFile, lstat, mkdir, readFile, readdir, readlink, realpath } from 'node:fs/promises';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { assertSeparatePreparationPaths, canonicalPreparationPath, fileSha256, localPreparationPath } from './host-preparation.mjs';

const inside = (root, path) => { const tail = relative(root, path); return tail === '' || tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail); };
async function boundFile(root, path) {
  const actual = await realpath(path);
  if (!inside(root, actual) || !(await lstat(actual)).isFile()) throw new Error('Installed input leaves its source tree: ' + path);
  return actual;
}

/** Read only an explicitly identified successful install inside a completed preparation attempt.
 * The prior package may have failed. No installation command or old-tree write is performed here.
 */
export async function inspectInstalledInput({ candidateRoot, installedSource, receiptPath, receiptSha256, output, state }) {
  if (!/^[a-f0-9]{64}$/.test(receiptSha256 ?? '')) throw new Error('Installed input requires its approved preparation receipt SHA-256');
  const paths = { candidate: localPreparationPath(candidateRoot), installed: localPreparationPath(installedSource),
    priorState: dirname(localPreparationPath(receiptPath)), output: localPreparationPath(output), ...(state ? { state: localPreparationPath(state) } : {}) };
  assertSeparatePreparationPaths(paths);
  for (const [name, path] of Object.entries(paths)) paths[name] = await canonicalPreparationPath(path);
  assertSeparatePreparationPaths(paths);
  const file = await boundFile(paths.priorState, receiptPath);
  if ((await lstat(receiptPath)).isSymbolicLink() || await fileSha256(file) !== receiptSha256) throw new Error('Installed input receipt identity mismatch');
  const receipt = JSON.parse(await readFile(file, 'utf8'));
  if (receipt.kind !== 'gxde-native-windows-host-preparation' || !['failed', 'prepared-and-host-verified'].includes(receipt.status)
    || !Array.isArray(receipt.steps) || relative(await realpath(localPreparationPath(receipt.source)), paths.installed)) {
    throw new Error('Installed input is not the completed preparation source');
  }
  const priorOutput = await canonicalPreparationPath(localPreparationPath(receipt.output));
  assertSeparatePreparationPaths({ ...paths, priorOutput });
  const installed = receipt.steps.filter(step => step.name === 'install');
  if (installed.length !== 1 || installed[0].spawned !== true || installed[0].exitObserved !== true || installed[0].exit !== 0
    || installed[0].signal !== null || installed[0].timedOut || installed[0].aborted || installed[0].termination
    || installed[0].spawnError || installed[0].processError || installed[0].close?.code !== 0 || installed[0].close?.signal !== null
    || installed[0].args?.[0] !== 'install' || !['--production', '--frozen-lockfile', '--backend=copyfile'].every(flag => installed[0].args.includes(flag))) {
    throw new Error('Installed input requires an observed successful frozen production install');
  }
  const sourceManifest = JSON.parse(await readFile(join(paths.candidate, 'package.json'), 'utf8'));
  for (const [name, key] of [['package.json', 'manifestSha256'], ['bun.lock', 'lockSha256']]) {
    const current = await fileSha256(await boundFile(paths.candidate, join(paths.candidate, name)));
    if (current !== receipt[key] || current !== await fileSha256(await boundFile(paths.installed, join(paths.installed, name)))) {
      throw new Error('Installed source identity mismatch: ' + name);
    }
  }
  if (await fileSha256(await boundFile(paths.candidate, join(paths.candidate, 'bunfig.toml')))
    !== await fileSha256(await boundFile(paths.installed, join(paths.installed, 'bunfig.toml')))) throw new Error('Installed linker configuration changed');
  if (receipt.platform !== process.platform || receipt.arch !== process.arch || receipt.nodeVersion !== process.versions.node
    || receipt.nodeAbi !== process.versions.modules || sourceManifest.dependencies.node !== process.versions.node
    || sourceManifest.packageManager !== 'bun@' + receipt.bunVersion) throw new Error('Installed input toolchain does not match this native packager');
  if (![receipt.nodeSha256, receipt.bunSha256].every(value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value))) throw new Error('Installed input must retain both approved tool digests');
  if (relative(await realpath(localPreparationPath(installed[0].binary)), await realpath(localPreparationPath(receipt.bunExecutable)))
    || relative(await realpath(localPreparationPath(installed[0].cwd)), paths.installed)) throw new Error('Successful install does not belong to this source and Bun');
  if (relative(await realpath(localPreparationPath(receipt.nodeExecutable)), await realpath(process.execPath))) throw new Error('Use the approved original Node executable for package-only recovery');
  await fileSha256(process.execPath, receipt.nodeSha256);
  await fileSha256(localPreparationPath(receipt.bunExecutable), receipt.bunSha256);
  const modules = await realpath(join(paths.installed, 'node_modules'));
  if (!inside(paths.installed, modules) || !(await lstat(modules)).isDirectory()) throw new Error('Installed node_modules must remain inside the approved source');
  for (const [name, expected] of Object.entries(sourceManifest.dependencies)) {
    const pkg = JSON.parse(await readFile(await boundFile(paths.installed, join(modules, name, 'package.json')), 'utf8'));
    if (pkg.name !== name || typeof pkg.version !== 'string' || /^\d/.test(expected) && pkg.version !== expected) {
      throw new Error('Installed dependency version mismatch: ' + name);
    }
  }
  return { root: paths.installed, modules, candidateRoot: paths.candidate, receipt,
    provenance: { receiptSha256, manifestSha256: receipt.manifestSha256, lockSha256: receipt.lockSha256,
      platform: receipt.platform, arch: receipt.arch, nodeVersion: receipt.nodeVersion, nodeAbi: receipt.nodeAbi, bunVersion: receipt.bunVersion } };
}

async function compareRuntimeTree(candidate, installed, root) {
  const info = await lstat(candidate);
  if (info.isSymbolicLink()) throw new Error('Runtime input must not contain source links');
  const actual = await realpath(installed);
  if (!inside(root, actual)) throw new Error('Installed workspace input leaves its source');
  const other = await lstat(actual);
  if (info.isDirectory()) {
    if (!other.isDirectory()) throw new Error('Installed workspace directory mismatch');
    const names = await readdir(candidate);
    if (JSON.stringify(names.sort()) !== JSON.stringify((await readdir(actual)).sort())) throw new Error('Installed workspace file inventory mismatch');
    for (const name of names) await compareRuntimeTree(join(candidate, name), join(actual, name), root);
  } else if (!info.isFile() || !other.isFile() || info.size !== other.size || await fileSha256(candidate) !== await fileSha256(actual)) {
    throw new Error('Installed workspace runtime bytes differ: ' + relative(root, installed));
  }
}

/** Materialize the approved dependency graph into the new stage with independent file copies.
 * Only internal links are followed; unselected workspace links are discarded like the normal packager.
 */
export async function copyInstalledDependencies(input, staging, workspaces) {
  const discarded = workspaces.filter(workspace => !workspace.files).map(workspace => join(input.root, workspace.path));
  for (const workspace of workspaces) {
    const candidate = join(input.candidateRoot, workspace.path), installed = join(input.root, workspace.path);
    await compareRuntimeTree(join(candidate, 'package.json'), join(installed, 'package.json'), input.root);
    if (workspace.files) for (const file of workspace.files) await compareRuntimeTree(join(candidate, file), join(installed, file), input.root);
  }
  const destination = join(staging, 'node_modules');
  const unselected = new Set(workspaces.filter(workspace => !workspace.files).map(workspace => join(input.modules, workspace.manifest.name)));
  async function copy(source, target, ancestors = new Set()) {
    if (unselected.has(source)) return;
    const linkInfo = await lstat(source);
    if (linkInfo.isSymbolicLink()) {
      const raw = await readlink(source);
      const local = process.platform === 'win32' && /^\\\\\?\\[A-Za-z]:\\/.test(raw) ? raw.slice(4) : raw;
      const lexical = resolve(dirname(source), local);
      if (discarded.some(path => inside(path, lexical))) return;
      if (!inside(input.root, lexical)) throw new Error('Installed dependency link leaves its approved source: ' + source);
    }
    const actual = await realpath(source);
    if (!inside(input.root, actual)) throw new Error('Installed dependency link leaves its approved source: ' + source);
    if (discarded.some(path => inside(path, actual))) return;
    const info = await lstat(actual);
    if (info.isDirectory()) {
      if (ancestors.has(actual)) throw new Error('Cyclic installed dependency link');
      ancestors.add(actual);
      await mkdir(target, { mode: 0o700 });
      for (const name of await readdir(actual)) await copy(join(actual, name), join(target, name), ancestors);
      ancestors.delete(actual);
    } else if (info.isFile()) {
      await copyFile(actual, target, constants.COPYFILE_EXCL | constants.COPYFILE_FICLONE);
      await chmod(target, (info.mode & 0o777) | 0o200);
    } else throw new Error('Unsupported installed dependency file type');
  }
  await copy(input.modules, destination);
}
