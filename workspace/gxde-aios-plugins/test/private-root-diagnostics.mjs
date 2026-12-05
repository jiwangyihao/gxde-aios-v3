// Linux filesystem faults and Windows case-folded layout checks; no native Windows ACL execution.
// <bundled-node> private-root-diagnostics.mjs <existing-installed-runtime>
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { lstat, mkdir, mkdtemp, readFile, readdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve, win32 } from 'node:path';
import { fileURLToPath } from 'node:url';
import { assertBundledNode, createWindowsBootstrap, inspectRuntime, privateEnvironment, privateRootDiagnostic, reserveRoot, safeFailure } from './managed-host-lifecycle.mjs';

assert.equal(process.platform, 'linux', 'This fault fixture does not run Windows ACL operations');
assert.ok(process.argv[2], 'Supply an existing validated runtime');
const runtime = await inspectRuntime(resolve(process.argv[2]));
await assertBundledNode(runtime);
const parent = await mkdtemp(join(tmpdir(), 'private-root-diagnostics-'));
const results = [];
try {
  for (const name of ['appdata', 'localappdata']) {
    const root = join(parent, 'collision-' + name), operations = [];
    let operation = 'unknown', generationsStarted = 0, failure;
    const proceed = async () => {
      await reserveRoot(root, runtime, randomUUID(), current => {
        operation = current; operations.push(current);
        if (current === 'create-directory:' + name) {
          // Inject a collision in the owned fixture, then let the production mkdir perform the refusal.
          if (name === 'appdata') mkdirSync(join(root, name));
          else writeFileSync(join(root, name), 'owned fixture file, not an adoptable directory');
        }
      });
      generationsStarted++;
    };
    await assert.rejects(proceed(), error => {
      assert.equal(error.code, 'EEXIST');
      failure = { code: safeFailure(error), ...privateRootDiagnostic(operation, error) };
      return true;
    });
    assert.equal(failure.operation, 'create-directory:' + name);
    assert.equal(failure.errorCategory, 'already-exists');
    assert.equal(generationsStarted, 0);
    assert.equal(existsSync(join(root, 'receipts')), false);
    assert.equal(existsSync(join(root, '.managed-host-lifecycle-owner.json')), true);
    assert.equal((await lstat(join(root, 'appdata'))).isDirectory(), true);
    if (name === 'appdata') {
      assert.equal(operations.includes('create-directory:localappdata'), false);
      assert.equal(existsSync(join(root, 'localappdata')), false);
    } else {
      assert.equal(operations.includes('create-directory:appdata'), true);
      assert.equal((await lstat(join(root, 'localappdata'))).isFile(), true);
    }
    assert.equal(JSON.stringify(failure).includes(root), false);
    results.push({ case: name + ' collision', ...failure, generationsStarted,
      localappdataOperationReached: operations.includes('create-directory:localappdata') });
  }

  const normal = join(parent, 'normal'), runId = randomUUID(), operations = [];
  const reserved = await reserveRoot(normal, runtime, runId, operation => operations.push(operation));
  assert.equal(reserved.root, normal);
  assert.equal(operations.at(-1), 'complete');
  assert.deepEqual(JSON.parse(await readFile(join(normal, '.managed-host-lifecycle-owner.json'), 'utf8')), { schemaVersion: 1, runId });
  assert.equal((await lstat(normal)).mode & 0o077, 0);
  const before = await readdir(normal);
  await assert.rejects(reserveRoot(normal, runtime, randomUUID()), { code: 'probe-root-must-not-exist' });
  assert.deepEqual(await readdir(normal), before);
  assert.equal(JSON.parse(await readFile(join(normal, '.managed-host-lifecycle-owner.json'), 'utf8')).runId, runId);
  results.push({ case: 'normal preparation and exclusive reuse refusal', ownerRetained: true, existingRootRejected: true });

  const layoutRoot = join(parent, 'bootstrap-layout');
  await mkdir(layoutRoot, { mode: 0o700 });
  const bootstrap = await createWindowsBootstrap(layoutRoot, runtime.node);
  const businessAppdata = privateEnvironment(layoutRoot, runtime.node).APPDATA;
  const derivedAppdata = join(bootstrap.env.USERPROFILE, 'AppData');
  // Linux can keep AppData and appdata distinct. Explicitly compare their Windows aliases too.
  const windowsAlias = path => win32.normalize(path).toLowerCase();
  assert.notEqual(windowsAlias(derivedAppdata), windowsAlias(businessAppdata));
  assert.equal(dirname(bootstrap.cwd), layoutRoot);
  assert.equal(bootstrap.env.USERPROFILE, bootstrap.cwd);
  assert.equal(bootstrap.env.GXDE_LIFECYCLE_PRIVATE_ROOT, layoutRoot);
  assert.equal((await lstat(bootstrap.cwd)).mode & 0o077, 0);
  await mkdir(derivedAppdata);
  await writeFile(join(derivedAppdata, 'startup-marker'), 'retain this earlier bootstrap profile');
  await mkdir(businessAppdata, { mode: 0o700 });
  await writeFile(join(businessAppdata, 'business-marker'), 'owned runtime data');
  await assert.rejects(mkdir(businessAppdata), { code: 'EEXIST' });
  const reopened = await createWindowsBootstrap(layoutRoot, runtime.node);
  assert.notEqual(windowsAlias(reopened.cwd), windowsAlias(bootstrap.cwd));
  assert.equal(existsSync(join(reopened.env.USERPROFILE, 'AppData', 'startup-marker')), false);
  assert.equal(await readFile(join(derivedAppdata, 'startup-marker'), 'utf8'), 'retain this earlier bootstrap profile');
  assert.equal(await readFile(join(businessAppdata, 'business-marker'), 'utf8'), 'owned runtime data');
  results.push({ case: 'Windows AppData aliases and fresh bootstrap on reopen', comparison: 'win32 case-folded paths',
    derivedAppdataSeparated: true, businessDirectoryCreatedExclusively: true, priorProfilePreserved: true,
    freshProfileOnReopen: true, nativeWindowsExecuted: false });

  const linkTarget = join(parent, 'alias-target');
  await mkdir(linkTarget, { mode: 0o700 });
  await writeFile(join(linkTarget, 'sentinel'), 'do not change aliased data');
  const rootAlias = join(parent, 'root-alias');
  await symlink(linkTarget, rootAlias, 'junction');
  await assert.rejects(reserveRoot(rootAlias, runtime, randomUUID()), { code: 'probe-root-must-not-exist' });
  assert.equal((await lstat(rootAlias)).isSymbolicLink(), true);
  assert.deepEqual(await readdir(linkTarget), ['sentinel']);
  results.push({ case: 'existing root alias rejected', fixture: 'Linux symlink', targetUntouched: true });
  const parentAlias = join(parent, 'parent-alias');
  await symlink(linkTarget, parentAlias, 'junction');
  await assert.rejects(reserveRoot(join(parentAlias, 'new-root'), runtime, randomUUID()), { code: 'canonical-probe-parent-required' });
  assert.equal(existsSync(join(linkTarget, 'new-root')), false);
  assert.equal(await readFile(join(linkTarget, 'sentinel'), 'utf8'), 'do not change aliased data');
  results.push({ case: 'aliased parent rejected before creation', fixture: 'Linux symlink', targetUntouched: true });

  const secret = 'DO_NOT_EXPOSE_PATH_IDENTITY_OR_ACL';
  const unknown = { code: secret, message: secret, path: secret, identity: secret, acl: secret, stack: secret };
  assert.deepEqual(privateRootDiagnostic(secret, unknown), { operation: 'unknown', errorCategory: 'unknown' });
  const denied = privateRootDiagnostic('create-directory:localappdata', { ...unknown, code: 'EACCES' });
  assert.deepEqual(denied, { operation: 'create-directory:localappdata', errorCategory: 'access-denied' });
  assert.equal(JSON.stringify(denied).includes(secret), false);
  assert.deepEqual(privateRootDiagnostic('create-root', { code: '__proto__' }), { operation: 'create-root', errorCategory: 'unknown' });
  assert.deepEqual(privateRootDiagnostic('create-windows-bootstrap', { ...unknown, code: 'EACCES' }),
    { operation: 'create-windows-bootstrap', errorCategory: 'access-denied' });
  results.push({ case: 'diagnostic privacy', onlyFixedOperationAndCategory: true });

  // Run the real driver: a file as the parent causes a genuine mkdir ENOTDIR before any generation.
  const notDirectory = join(parent, secret);
  await writeFile(notDirectory, 'keep this fixture');
  let bootstrapOperation = 'unknown';
  await assert.rejects(createWindowsBootstrap(notDirectory, runtime.node, operation => { bootstrapOperation = operation; }), error => {
    assert.equal(error.code, 'ENOTDIR');
    assert.deepEqual(privateRootDiagnostic(bootstrapOperation, error),
      { operation: 'create-windows-bootstrap', errorCategory: 'not-a-directory' });
    return true;
  });
  results.push({ case: 'bootstrap creation error retains fixed private diagnostic',
    operation: bootstrapOperation, errorCategory: 'not-a-directory' });
  const driver = fileURLToPath(new URL('./managed-host-lifecycle.mjs', import.meta.url));
  const run = await new Promise(resolveResult => execFile(runtime.node, [driver, runtime.root, join(notDirectory, 'probe')], {
    cwd: parent, env: privateEnvironment(parent, runtime.node, true), timeout: 10000, maxBuffer: 1024 * 1024,
  }, (error, stdout) => resolveResult({ exit: error?.code ?? 0, signal: error?.signal ?? null, stdout })));
  assert.equal(run.exit, 1);
  assert.equal(run.signal, null);
  const report = JSON.parse(run.stdout.trim());
  assert.equal(report.ok, false);
  assert.deepEqual(report.failure, { phase: 'private-root', code: 'operation-failed', operation: 'create-root', errorCategory: 'not-a-directory' });
  assert.deepEqual(report.generations, []);
  assert.equal(report.probeRoot, null);
  assert.equal(run.stdout.includes(secret), false);
  assert.equal(run.stdout.includes(parent), false);
  assert.equal(await readFile(notDirectory, 'utf8'), 'keep this fixture');
  results.push({ case: 'real driver raw filesystem error', exit: run.exit, failure: report.failure, generationsStarted: report.generations.length, pathsRedacted: true });
  console.log('GXDE_PRIVATE_ROOT_DIAGNOSTICS ' + JSON.stringify({ scope: 'Linux filesystem faults and win32 case-folded path comparisons; no Host or Windows ACL started', results }));
} finally {
  await rm(parent, { recursive: true, force: true });
}
