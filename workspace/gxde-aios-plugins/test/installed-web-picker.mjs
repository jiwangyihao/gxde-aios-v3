// Installed-only stock Web regression. Run with the installation's pinned Node:
// node installed-web-picker.mjs HOST_ROOT NEW_PRIVATE_EVIDENCE_DIR CHROMIUM [PLAYWRIGHT_ENTRY]
// No browser download, build, source-package import, or product configuration is performed here.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createHash, randomUUID} from 'node:crypto';
import {access, mkdir, open, readFile, realpath, writeFile} from 'node:fs/promises';
import {constants} from 'node:fs';
import {createRequire} from 'node:module';
import {basename, dirname, isAbsolute, join, relative, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const directory = dirname(fileURLToPath(import.meta.url));
const inside = (parent, path) => {
  const suffix = relative(parent, path);
  return suffix === '' || suffix !== '..' && !suffix.startsWith('../') && !isAbsolute(suffix);
};
const json = (path, value) => writeFile(path, JSON.stringify(value, null, 2) + '\n', {flag: 'wx', mode: 0o600});

async function phase(binary, script, phaseName, env, root) {
  const logs = await Promise.all(['stdout', 'stderr'].map(name => open(join(root, phaseName + '-' + name + '.private.log'), 'wx', 0o600)));
  try {
    await new Promise((resolvePhase, reject) => {
      const child = spawn(binary, [script, phaseName], {cwd: env.HOME, env, detached: true,
        stdio: ['ignore', logs[0].fd, logs[1].fd]});
      const deadline = setTimeout(() => {
        try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') reject(error); }
      }, phaseName === 'write' ? 60000 : 30000);
      child.once('error', error => { clearTimeout(deadline); reject(error); });
      child.once('close', (code, signal) => {
        clearTimeout(deadline);
        if (code === 0 && signal === null) resolvePhase();
        else reject(new Error('Installed picker ' + phaseName + ' failed; inspect private failure/log artifacts'));
      });
    });
  } finally { await Promise.all(logs.map(log => log.close())); }
  return JSON.parse(await readFile(join(root, phaseName + '.private.json'), 'utf8'));
}

async function main() {
  assert.equal(process.platform, 'linux');
  assert.equal(process.version, 'v24.12.0', 'Use the unchanged installed Node');
  assert.ok(process.argv.length === 5 || process.argv.length === 6,
    'Pass HOST_ROOT NEW_PRIVATE_EVIDENCE_DIR CHROMIUM [PLAYWRIGHT_ENTRY]');
  process.umask(0o077);
  const installation = await realpath(resolve(process.argv[2]));
  const binary = await realpath(join(installation, 'node_modules/node/bin/node'));
  assert.equal(await realpath(process.execPath), binary, 'Launch with this installation\'s Node');
  const chromium = await realpath(resolve(process.argv[4]));
  await access(chromium, constants.X_OK);
  const installedRequire = createRequire(join(installation, 'package.json'));
  const playwright = await realpath(process.argv[5] ? resolve(process.argv[5]) : installedRequire.resolve('playwright'));
  const requestedRoot = resolve(process.argv[3]);
  const root = join(await realpath(dirname(requestedRoot)), basename(requestedRoot));
  const scriptDirectory = await realpath(directory);
  let sourceWorktree;
  if (basename(scriptDirectory) === 'test' && basename(dirname(scriptDirectory)) === 'gxde-aios-plugins'
    && basename(resolve(scriptDirectory, '../..')) === 'workspace') {
    const candidate = resolve(scriptDirectory, '../../..');
    try {
      await access(join(candidate, '.git'));
      sourceWorktree = candidate;
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  assert.ok(!inside(scriptDirectory, root) && !inside(installation, root)
    && (sourceWorktree === undefined || !inside(sourceWorktree, root)),
    'All evidence, profiles, logs and browser state must stay outside the script directory, source worktree and installation');
  await mkdir(root, {mode: 0o700}); // Deliberately refuse an existing evidence directory.
  const home = join(root, 'home');
  await mkdir(home, {mode: 0o700});
  const script = join(directory, 'installed-web-picker-host.mjs');
  const paths = [join(installation, 'gxde-host-runtime.json'), join(installation, 'scripts/start-host.mjs'),
    installedRequire.resolve('@deepseek-ai/dsh-client-ui-settings-models/client'),
    installedRequire.resolve('@deepseek-ai/dsh-llm-pi-ai'), script, fileURLToPath(import.meta.url)];
  const identities = [];
  for (const path of paths) identities.push({path, sha256: createHash('sha256').update(await readFile(path)).digest('hex')});
  await json(join(root, 'inputs.private.json'), {installation, binary, node: process.version, chromium, playwright, identities});
  const env = {PATH: dirname(binary) + ':/usr/bin:/bin', HOME: home, USERPROFILE: home,
    DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
    LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', CI: 'true', CHOKIDAR_USEPOLLING: 'true',
    DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true', PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: '1',
    GXDE_PICKER_FIXTURE_KEY: randomUUID(),
    GXDE_PICKER_INSTALLATION: installation, GXDE_PICKER_ROOT: root,
    GXDE_PICKER_CHROMIUM: chromium, GXDE_PICKER_PLAYWRIGHT: playwright};
  const live = await phase(binary, script, 'write', env, root);
  const cold = await phase(binary, script, 'reopen', env, root);
  assert.notEqual(live.pid, cold.pid);
  assert.equal(live.discoveryRequests, 1);
  assert.equal(live.inferenceRequests, 1);
  assert.equal(cold.inferenceRequests, 0);
  // The settings revision protects writes in one Host process; compare the actual stored and effective values after restart.
  for (const key of ['owner', 'user', 'value']) assert.deepEqual(cold.owner[key], live.after[key]);
  assert.deepEqual(cold.descriptor, live.descriptor);
  assert.deepEqual(cold.session, live.session);
  await json(join(root, 'result.private.json'), {schema: 'gxde.installed-stock-web-picker.v1',
    private: true, live, cold, identities,
    scope: 'Real stock DOM selection and commit; controlled loopback inference, not a commercial tariff or desktop receipt.'});
  process.stdout.write('GXDE_INSTALLED_WEB_PICKER ' + JSON.stringify({ok: true,
    discoveryRequests: 1, inferenceRequests: 1, coldInferenceRequests: 0,
    commitLabel: live.commitLabel, receipt: 'result.private.json',
    actions: 'ui-actions.private.json', trace: 'browser-trace.private.zip'}) + '\n');
}

if (process.argv[2] === '--help') {
  process.stdout.write('Usage: INSTALLED_NODE installed-web-picker.mjs HOST_ROOT NEW_PRIVATE_EVIDENCE_DIR CHROMIUM [PLAYWRIGHT_ENTRY]\n'
    + 'Requires unchanged Node v24.12.0, a local Chromium executable and installed Playwright. No downloads.\n'
    + 'Run in a loopback-only server sandbox. Evidence parent must exist; evidence directory must not exist.\n'
    + 'All screenshots, ARIA snapshots, trace, logs, owner revisions and cold-read receipts remain private there.\n');
} else {
  try { await main(); }
  catch (error) {
    process.stderr.write('GXDE_INSTALLED_WEB_PICKER_FAILED ' + error.message + '\n');
    process.exitCode = 1;
  }
}
