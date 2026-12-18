// Actual installed Host CLI; default and explicit local selection use separate private profiles.
import assert from 'node:assert/strict';
import { spawn, execFileSync } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const [runtimeArg, outputArg, unavailable] = process.argv.slice(2);
const runtime = resolve(runtimeArg), output = resolve(outputArg);
const manifest = JSON.parse(await readFile(join(runtime, 'gxde-host-runtime.json'), 'utf8'));
const records = [];
const node = join(runtime, manifest.node), entry = join(runtime, manifest.entry);
const options = { env: { PATH: '/not-a-helper-path', HOME: output }, timeout: 8000, stdio: 'pipe', encoding: 'utf8' };
if (unavailable) {
  for (const args of [['--check-computer-use'], ['web', '--computer-use', '--port', '0']]) {
    assert.throws(() => execFileSync(node, [entry, ...args], options), error => {
      assert.equal(error.status, 1);
      assert.match(error.stderr, new RegExp(unavailable, 'i'));
      assert.doesNotMatch(error.stdout, /http:\/\/127\.0\.0\.1/);
      console.log('GXDE_COMPUTER_USE_REFUSED', args[0], error.stderr.trim());
      return true;
    });
  }
} else {
  assert.deepEqual(JSON.parse(execFileSync(node, [entry, '--check-computer-use'], options)), {
    schemaVersion: 2, platform: 'linux', arch: process.arch, package: 'gxde-dsh-computer-use', provider: 'gxde-computer-use-linux',
  });
}
for (const selected of unavailable ? [false] : [false, true]) {
  const home = join(output, selected ? 'enabled-home' : 'default-home');
  await mkdir(home, { recursive: true, mode: 0o700 });
  const env = { PATH: '/not-a-helper-path', HOME: home, M9_TEST_HOME: home,
    DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
    XDG_CONFIG_HOME: join(home, 'config'), XDG_DATA_HOME: join(home, 'data'), XDG_STATE_HOME: join(home, 'state'),
    XDG_CACHE_HOME: join(home, 'cache'), XDG_RUNTIME_DIR: join(home, 'run'), TMPDIR: join(home, 'tmp'),
    LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true',
    GXDE_COMPUTER_USE_RUNTIME: runtime, GXDE_COMPUTER_USE_EXPECTED: selected ? 'enabled' : 'disabled' };
  for (const path of Object.values(env).filter(value => value.startsWith(home + '/'))) await mkdir(path, { recursive: true, mode: 0o700 });
  const overlay = join(home, 'observer.patch.json');
  await writeFile(overlay, JSON.stringify([
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { insert: [{ id: 'gxde-computer-use-installed-observer', name: fileURLToPath(new URL('./computer-use-installed-observer.mjs', import.meta.url)) }] },
  ]), { mode: 0o600 });
  const ready = Promise.withResolvers(), closed = Promise.withResolvers();
  const argv = [join(runtime, manifest.entry), 'web', ...(selected ? ['--computer-use'] : []), '--patch', overlay, '--port', '0'];
  const child = spawn(join(runtime, manifest.node), argv, { cwd: home, env, stdio: ['ignore', 'pipe', 'pipe'] });
  child.once('error', () => ready.reject(new Error('Installed Host could not spawn')));
  child.once('close', (code, signal) => { closed.resolve({ code, signal }); ready.reject(new Error('Installed Host exited before discovery')); });
  let pending = '';
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', chunk => {
    pending += chunk;
    if (pending.length > 1048576) return ready.reject(new Error('Excessive Host output'));
    const lines = pending.split('\n'); pending = lines.pop();
    for (const line of lines) if (line.startsWith('GXDE_N06_DISCOVERY ')) ready.resolve(JSON.parse(line.slice('GXDE_N06_DISCOVERY '.length)));
  });
  child.stderr.resume();
  const deadline = setTimeout(() => ready.reject(new Error('Installed Computer Use discovery timed out')), 15000);
  try {
    const observation = await ready.promise;
    assert.equal(observation.selected, selected);
    records.push(observation);
  } finally {
    clearTimeout(deadline);
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM');
    const kill = setTimeout(() => { if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL'); }, 10000);
    const result = await closed.promise.finally(() => clearTimeout(kill));
    assert.deepEqual(result, { code: 0, signal: null }, 'Installed Host must stop normally');
    if (records.at(-1)?.pid === child.pid) records.at(-1).exit = result;
  }
}
const proof = { schema: 'gxde.n06.installed-discovery.v1', runtime, versions: manifest.versions,
  computerUse: manifest.computerUse, records, scope: 'Actual default/explicit local CLI registration; no native input or GUI consent exercised here' };
await writeFile(join(output, 'result.json'), JSON.stringify(proof, null, 2) + '\n', { mode: 0o600 });
console.log('GXDE_INSTALLED_COMPUTER_USE ' + JSON.stringify({ defaultOff: !records[0].providerName,
  explicitLocalProvider: records[1]?.providerName ?? null, selectionRejected: Boolean(unavailable),
  normalExits: records.every(record => record.exit.code === 0), nativeInputExercised: false }));
