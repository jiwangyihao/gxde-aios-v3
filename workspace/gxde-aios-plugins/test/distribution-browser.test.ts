import {expect, test} from 'bun:test';
import {execFile} from 'node:child_process';
import {copyFile, mkdir, mkdtemp, readdir, readlink, rm, symlink, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';

const root = fileURLToPath(new URL('..', import.meta.url));
const require = createRequire(import.meta.url);
const nodeManifest = require.resolve('node/package.json');
const node = join(dirname(nodeManifest), require(nodeManifest).bin.node);
const backend = '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp';
const navigate = 'mcp__playwright-mcp__browser_navigate';
type Mode = 'default-disabled' | 'missing-disabled' | 'missing-enabled' | 'enabled';

interface HostBoundaryEvidence {
  unauthenticated: {status: number; modelRequests: number; pageRequests: number; toolExecutionAttempts: number; sessionChanged: boolean};
  authenticated: {hostAuthenticated: boolean; replayedToModel: boolean; pendingApprovals: number};
}

// A real module layout, not a resolver hook: the original dependency tree is never moved or changed.
// All ordinary packages remain real package symlinks; the optional backend has no directory entry.
// The copied launcher and test are outside the repository so Node cannot fall back to its node_modules.
async function withoutBackend(directory: string) {
  const destination = join(directory, 'layout');
  await mkdir(join(destination, 'node_modules', '@deepseek-ai'), {recursive: true});
  for (const entry of await readdir(join(root, 'node_modules'), {withFileTypes: true})) {
    if (entry.name.startsWith('.')) continue;
    if (entry.name === '@deepseek-ai') {
      for (const name of await readdir(join(root, 'node_modules', entry.name))) {
        if (name === 'dsh-experimental-browser-use-playwright-mcp') continue;
        await symlink(join(root, 'node_modules', entry.name, name), join(destination, 'node_modules', entry.name, name), 'dir');
      }
    } else await symlink(join(root, 'node_modules', entry.name), join(destination, 'node_modules', entry.name), 'dir');
  }
  await copyFile(join(root, 'package.json'), join(destination, 'package.json'));
  for (const [folder, files] of Object.entries({scripts: ['start-host.mjs', 'local-profile.mjs', 'runtime-manifest.mjs',
    'native-runtime.mjs', 'windows-runtime.mjs', 'computer-use-runtime.mjs'],
    test: ['distribution-browser-host.mjs', 'distribution-browser-fixture.mjs']})) {
    await mkdir(join(destination, folder));
    for (const file of files) await copyFile(join(root, folder, file), join(destination, folder, file));
  }
  return join(destination, 'test', 'distribution-browser-host.mjs');
}

async function runCase(mode: Mode) {
  if (!process.env.M9_TEST_HOME) throw new Error('Set M9_TEST_HOME to the lane-owned browser test directory; no system-temp fallback is allowed');
  const base = resolve(process.env.M9_TEST_HOME);
  await mkdir(base, {recursive: true, mode: 0o700});
  const directory = await mkdtemp(join(base, 'distribution-browser-' + mode + '-'));
  try {
    const home = join(directory, 'home');
    const paths = {DSH_HOME: 'dsh', DSH_AGENTS_HOME: 'agents', XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache',
      XDG_DATA_HOME: 'data', XDG_STATE_HOME: 'state', XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp'};
    await mkdir(home, {mode: 0o700});
    for (const leaf of Object.values(paths)) await mkdir(join(home, leaf), {mode: 0o700});
    const script = mode.startsWith('missing-') ? await withoutBackend(directory) : join(root, 'test', 'distribution-browser-host.mjs');
    const env = {PATH: dirname(node) + ':/usr/bin:/bin', HOME: home, USERPROFILE: home, M9_TEST_HOME: home,
      ...Object.fromEntries(Object.entries(paths).map(([key, leaf]) => [key, join(home, leaf)])),
      CI: 'true', CHOKIDAR_USEPOLLING: 'true', DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true',
      PLAYWRIGHT_BROWSERS_PATH: join(home, 'cache', 'ms-playwright'),
      DBUS_SESSION_BUS_ADDRESS: 'unix:abstract=gxde-distribution-browser-private',
      DBUS_SYSTEM_BUS_ADDRESS: 'unix:abstract=gxde-distribution-browser-no-system-bus',
      GXDE_OUTER_NET: await readlink('/proc/self/ns/net'), GXDE_OUTER_PID: await readlink('/proc/self/ns/pid'),
      GXDE_OUTER_MNT: await readlink('/proc/self/ns/mnt'),
      ...(process.env.GXDE_CONTRACTS_DIR ? {GXDE_CONTRACTS_DIR: resolve(process.env.GXDE_CONTRACTS_DIR)} : {}),
      ...(mode === 'enabled' && process.env.M9_BROWSER_EXECUTABLE ? {M9_BROWSER_EXECUTABLE: resolve(process.env.M9_BROWSER_EXECUTABLE)} : {}),
    };
    let stdout: string;
    try {
      ({stdout} = await promisify(execFile)('/usr/bin/unshare', ['--user', '--map-root-user', '--mount', '--net', '--pid', '--fork',
        '--kill-child=KILL', '--mount-proc', '--', '/bin/sh', '-ec',
        'mount --make-rprivate /; mount --bind "$HOME/tmp" /tmp; export TMPDIR=/tmp; /usr/bin/ip link set lo up; exec "$@"',
        'gxde-distribution-browser', node, script, mode], {cwd: home, env, timeout: 45000, killSignal: 'SIGKILL', maxBuffer: 2 * 1024 * 1024}));
    } catch (error) {
      const failure = error as Error & {stdout?: string; stderr?: string};
      throw new Error(('Isolated browser case ' + mode + ' failed. Requires Linux user/net/PID namespaces, ip, pinned Node, '
        + 'built distribution packages, and (enabled case) lane-owned Chrome for Testing.\n'
        + (failure.stderr || failure.stdout || failure.message)).replace(/([?&]token=)[^\s&]+/gi, '$1[redacted]'));
    }
    const prefix = 'GXDE_DISTRIBUTION_BROWSER ';
    const rows = stdout.split('\n').filter(line => line.startsWith(prefix));
    expect(rows).toHaveLength(1);
    const result = JSON.parse(rows[0]!.slice(prefix.length));
    expect(result.mode).toBe(mode);
    if (process.env.GXDE_DISTRIBUTION_EVIDENCE_DIR) {
      const output = resolve(process.env.GXDE_DISTRIBUTION_EVIDENCE_DIR);
      await mkdir(output, {recursive: true, mode: 0o700});
      await writeFile(join(output, mode + '.json'), JSON.stringify({
        command: {executable: '/usr/bin/unshare', script, mode, node, cwd: home},
        exit: 0, result,
      }, null, 2) + '\n', {flag: 'wx', mode: 0o600});
    }
    return result;
  } finally { await rm(directory, {recursive: true, force: true}); }
}

function expectHostRefusal(result: HostBoundaryEvidence) {
  expect(result.unauthenticated).toEqual({status: 401, modelRequests: 0, pageRequests: 0, toolExecutionAttempts: 0, sessionChanged: false});
  expect(result.authenticated.hostAuthenticated).toBe(true);
  expect(result.authenticated.replayedToModel).toBe(true);
  expect(result.authenticated.pendingApprovals).toBe(0);
}

for (const mode of ['default-disabled', 'missing-disabled'] as const) {
  test.skipIf(process.platform !== 'linux')('official distribution browser: ' + mode + ' stays unavailable to a native Session', async () => {
    const result = await runCase(mode);
    expect(result.ready).toBe(false);
    expect(result.state).toBe('not-mounted');
    expect(result.packagePresent).toBe(mode === 'default-disabled');
    expect(result.provider).toBeNull();
    expect(result.toolNames).toEqual([]);
    expectHostRefusal(result);
    expect(result.authenticated.operation.status).toBe('unavailable');
    expect(result.authenticated.operation.diagnostic).toContain('unknown tool "' + navigate + '"');
    expect(result.authenticated.pageRequests).toBe(0);
    expect(result.authenticated.toolExecutionAttempts).toBe(1);
  }, 50000);
}

test.skipIf(process.platform !== 'linux')('explicit browser enablement fails loudly when the actual optional package is absent', async () => {
  const result = await runCase('missing-enabled');
  expect(result.packagePresent).toBe(false);
  expect(result.ready).toBe(false);
  expect(result.state).toBe('missing-package');
  expect(result.failure.code).toBe('ERR_MODULE_NOT_FOUND');
  expect(result.failure.message).toContain(backend);
}, 50000);

test.skipIf(process.platform !== 'linux')('official Playwright tools honor native Host authentication and report actual per-call approval behavior', async () => {
  const result = await runCase('enabled');
  expect(result.state).toBe('registered');
  expect(result.provider).toBe('playwright-mcp');
  expect(result.versions).toEqual({backend: '0.2.2-rc.1', mcp: '0.0.80'});
  expect(result.toolNames).toContain(navigate);
  expect(result.toolNames).toContain('mcp__playwright-mcp__browser_snapshot');
  expectHostRefusal(result);
  const actual = result.authenticated;
  expect(actual.perCallApproval).toBe('not-requested');
  expect(actual.approvalRequests).toBe(0);
  expect(actual.approvalOutcomes).toEqual([]);
  expect(actual.operation.status).toBe('local-page');
  expect(actual.operation.returnedText).toContain(actual.operation.marker);
  expect(actual.operation.navigationText).toContain('Owned distribution page');
  expect(actual.pageRequests).toBe(1);
  expect(actual.toolExecutionAttempts).toBe(2);
  expect(result.ready).toBe(true);
  console.log('Official browser: explicit enablement and real Host authentication enforced; navigation and snapshot did not request per-call approval. This is not an approval grant.');
}, 50000);
