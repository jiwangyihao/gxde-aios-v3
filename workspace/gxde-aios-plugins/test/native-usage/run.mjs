// Use the selected installation unchanged: only the fixture and context-host helper are staged.
// node test/native-usage/run.mjs [INSTALLED_NODE_MODULES]
// GXDE_NATIVE_USAGE_NODE_MODULES also selects an installation for the Bun wrappers.
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {copyFile, mkdir, mkdtemp, realpath, rm, symlink} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {basename, dirname, join, resolve} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {promisify} from 'node:util';

const execute = promisify(execFile), directory = dirname(fileURLToPath(import.meta.url));
const defaultModules = () => process.env.GXDE_NATIVE_USAGE_NODE_MODULES ?? resolve(directory, '../../node_modules');
const failurePrefix = 'GXDE_NATIVE_USAGE_FAILED ';
export const usageProofPrefix = 'GXDE_NATIVE_USAGE_PROOF ';

/** Separate pinned-Node processes, one test-owned HOME, and no inherited credentials or Node hooks. */
export async function runNativeFixture({script, prefix, phases = ['write', 'reopen'], files = [], nodeModules = defaultModules()}) {
  assert.equal(process.platform, 'linux', 'Native usage proofs require the local Linux host');
  assert.match(prefix, /^[A-Z][A-Z0-9_]+ $/);
  assert.ok(phases.length > 0 && phases.every(phase => /^[a-z0-9-]+$/.test(phase)));
  const modules = await realpath(resolve(nodeModules));
  const binary = await realpath(join(modules, 'node/bin/node'));
  const scripts = [script, ...files].map(url => fileURLToPath(url));
  assert.ok(scripts.every(path => dirname(path) === directory && basename(path).endsWith('.mjs')),
    'Only sibling native-usage fixtures may be staged');
  const scratch = await mkdtemp(join(tmpdir(), 'gxde-native-usage-'));
  try {
    const home = join(scratch, 'home'), staged = join(scratch, 'test/native-usage');
    await Promise.all([mkdir(home, {mode:0o700}), mkdir(staged, {recursive:true, mode:0o700})]);
    await symlink(modules, join(scratch, 'node_modules'), 'dir');
    await copyFile(resolve(directory, '../context-host.mjs'), join(scratch, 'test/context-host.mjs'));
    await Promise.all([...new Set(scripts)].map(path => copyFile(path, join(staged, basename(path)))));
    const env = {PATH:dirname(binary), HOME:home, USERPROFILE:home, DSH_HOME:join(home, 'dsh'),
      DSH_AGENTS_HOME:join(home, 'agents'), LANG:'C.UTF-8', LC_ALL:'C.UTF-8', CI:'true',
      OTEL_SDK_DISABLED:'true', DSH_TELEMETRY_DISABLED:'1'};
    const reports = [];
    for (const phase of phases) {
      let stdout;
      try {
        ({stdout} = await execute(binary, [join(staged, basename(scripts[0])), phase], {
          cwd:home, env, timeout:30000, killSignal:'SIGKILL', maxBuffer:512 * 1024,
        }));
      } catch (error) {
        const marker = /^GXDE_NATIVE_USAGE_FAILED ([a-z0-9-]{1,64})$/m.exec(error.stderr ?? '');
        throw new Error('Isolated native fixture failed: ' + (marker?.[1] ?? phase + '-process') + '; child diagnostics withheld');
      }
      const lines = stdout.trimEnd().split(/\r?\n/);
      if (lines.length !== 1 || !lines[0].startsWith(prefix)) throw new Error('Expected one sanitized native fixture report');
      try { reports.push(JSON.parse(lines[0].slice(prefix.length))); }
      catch { throw new Error('Invalid sanitized native fixture report'); }
    }
    return reports;
  } finally {
    await rm(scratch, {recursive:true, force:true});
  }
}

export async function runNativeUsage(nodeModules = defaultModules()) {
  const [live, cold] = await runNativeFixture({script:new URL('./host.mjs', import.meta.url), prefix:usageProofPrefix, nodeModules});
  assert.equal(live.phase, 'write'); assert.equal(cold.phase, 'reopen');
  assert.equal(live.modelRequests, 3); assert.equal(live.nativeStreams, 3);
  assert.equal(cold.modelRequests, 0); assert.equal(cold.nativeStreams, 0);
  assert.deepEqual(cold.cases, live.cases);
  return {live, cold};
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    assert.ok(process.argv.length <= 3, 'Pass only the installed node_modules directory');
    console.log(usageProofPrefix + JSON.stringify(await runNativeUsage(process.argv[2] ?? defaultModules())));
  } catch {
    console.error(failurePrefix + 'runner');
    process.exitCode = 1;
  }
}
