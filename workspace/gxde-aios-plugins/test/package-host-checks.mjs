import assert from 'node:assert/strict';
import { mkdir, mkdtemp, readFile, realpath, rm, symlink, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { packageHost } from '../scripts/package-host.mjs';
import { installedRuntime, runtimeFile, runtimeManifestName, runtimeModule } from '../scripts/runtime-manifest.mjs';

const directory = await mkdtemp(join(process.env.HOME, 'runtime-package-guards-'));
try {
  const output = join(directory, 'existing');
  await mkdir(output);
  const original = Buffer.from('Owned directory contents must not be replaced.\n');
  await writeFile(join(output, 'owner-data'), original);
  await assert.rejects(packageHost({ output }), /new or empty directory/);
  assert.deepEqual(await readFile(join(output, 'owner-data')), original);

  const empty = join(directory, 'empty');
  await mkdir(empty);
  const alias = join(directory, 'output-link');
  await symlink(empty, alias);
  await assert.rejects(packageHost({ output: alias }), /not a symlink/);
  assert.equal(await realpath(alias), empty);

  const runtime = { root: await realpath(empty), require: createRequire(import.meta.url) };
  await symlink(join(output, 'owner-data'), join(empty, 'escaped-browser'));
  assert.throws(() => runtimeFile(runtime, 'escaped-browser', 'managed Chromium executable', true), /outside the managed payload/);
  assert.throws(() => runtimeFile(runtime, '../existing/owner-data', 'entry'), /relative file inside/);
  // Resolve a real installed dependency outside this payload: it must not become a source fallback.
  assert.throws(() => runtimeModule(runtime, '@deepseek-ai/dsh-app-boot'), /relative file inside/);

  await symlink(join(empty, 'missing-manifest'), join(empty, runtimeManifestName));
  assert.throws(() => installedRuntime(empty), /manifest is missing/);
  console.log('GXDE_RUNTIME_PACKAGE_GUARDS_VERIFIED');
} finally {
  await rm(directory, { recursive: true, force: true });
}
