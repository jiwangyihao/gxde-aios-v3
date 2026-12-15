// Linux: node test/installed-portal-media.mjs ABSOLUTE_INSTALLED_HOST
// Exercise the installed voice bundle, its provider selection and recording API.
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, readFileSync, readlinkSync, realpathSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { contextHome } from './context-host.mjs';

const runtime = '/mnt/host';
const node = runtime + '/node_modules/node/bin/node';
const home = '/tmp/profile';
const bundle = '@deepseek-ai/dsh-experimental-voice-input-bundle';
const providerId = 'sensevoice-local';
const phases = ['select', 'selected-cold', 'disabled-cold'];
const read = path => JSON.parse(readFileSync(path));

function server(input) {
  assert.ok(isAbsolute(input), 'Expected the installed Host directory');
  const host = realpathSync(input);
  const manifest = read(join(host, 'gxde-host-runtime.json'));
  assert.equal(manifest.versions['@deepseek-ai/dsh'], '0.2.2-rc.1');
  assert.equal(manifest.node, 'node_modules/node/bin/node');
  const args = ['--unshare-all', '--unshare-user', '--new-session', '--die-with-parent', '--clearenv',
    '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr',
    '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
    '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run', '--dir', '/etc',
    '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind', host, runtime,
    '--ro-bind', import.meta.filename, '/mnt/check.mjs',
    '--ro-bind', join(import.meta.dirname, 'context-host.mjs'), '/mnt/context-host.mjs', '--chdir', '/tmp',
    '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'HOME', home,
    '--setenv', 'DSH_HOME', home + '/dsh', '--setenv', 'DSH_AGENTS_HOME', home + '/agents'];
  for (const ns of ['net', 'mnt', 'pid']) args.push('--setenv', `OUTER_${ns}`, readlinkSync(`/proc/self/ns/${ns}`));
  args.push('--', '/usr/bin/setpriv', '--no-new-privs', node, '/mnt/check.mjs', 'isolated');
  const result = spawnSync('/usr/bin/bwrap', args, { timeout: 65000, stdio: ['ignore', 'inherit', 'inherit'] });
  assert.ifError(result.error);
  assert.equal(result.signal, null);
  process.exitCode = result.status;
}

function isolated() {
  assert.equal(process.getuid(), 1000);
  assert.equal(process.execPath, node);
  assert.equal(import.meta.filename, '/mnt/check.mjs');
  for (const ns of ['net', 'mnt', 'pid']) {
    const outer = process.env[`OUTER_${ns}`];
    assert.ok(outer && outer !== readlinkSync(`/proc/self/ns/${ns}`));
  }
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  assert.equal(readFileSync('/proc/net/route', 'utf8').trim().split('\n').length, 1);
  assert.match(readFileSync('/proc/self/status', 'utf8'), /^NoNewPrivs:\s+1$/m);
}

function run() {
  isolated();
  mkdirSync(home, { mode: 0o700 });
  // Fixed local sources, including an actual video with an audio stream.
  execFileSync('/usr/bin/ffmpeg', ['-nostdin', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=teal:s=64x64:r=10',
    '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000', '-t', '0.25', '-c:v', 'mpeg4', '-c:a', 'aac', '/tmp/sample.mp4']);
  const streams = readStreams('/tmp/sample.mp4');
  assert.deepEqual(streams, ['audio', 'video']);
  const reports = [];
  for (const phase of phases) {
    const child = spawnSync(node, [import.meta.filename, phase], { cwd: home, timeout: 18000, stdio: ['ignore', 'pipe', 'pipe'] });
    assert.ifError(child.error);
    const result = read(`/tmp/${phase}.json`);
    console.log(JSON.stringify({ ...result, exit: child.status, signal: child.signal }));
    assert.equal(child.status, 0, phase);
    assert.equal(result.complete, true, phase);
    reports.push(result);
  }
  assert.equal(new Set(reports.map(r => r.pid)).size, phases.length);
}

function readStreams(path) {
  const data = execFileSync('/usr/bin/ffprobe', ['-v', 'error', '-show_entries', 'stream=codec_type', '-of', 'json', path]);
  return JSON.parse(data).streams.map(s => s.codec_type).sort();
}

function recording() {
  const data = Buffer.alloc(44 + 8000);
  data.write('RIFF'); data.writeUInt32LE(data.length - 8, 4); data.write('WAVEfmt ', 8);
  data.writeUInt32LE(16, 16); data.writeUInt16LE(1, 20); data.writeUInt16LE(1, 22);
  data.writeUInt32LE(16000, 24); data.writeUInt32LE(32000, 28); data.writeUInt16LE(2, 32); data.writeUInt16LE(16, 34);
  data.write('data', 36); data.writeUInt32LE(data.length - 44, 40);
  return data;
}

async function expectRefusal(operation, pattern) {
  let refusal;
  await assert.rejects(operation, error => {
    refusal = { code: error.code, reason: error.message };
    return pattern.test(error.message);
  });
  return refusal;
}

async function exercise(phase) {
  isolated();
  const fresh = phase === 'select';
  await contextHome(fresh ? 'restartable' : 'reopen');
  const report = { phase, pid: process.pid, complete: false };
  const req = createRequire(join(runtime, 'package.json'));
  const safety = join(home, 'private.patch.json');
  if (fresh) writeFileSync(safety, JSON.stringify([
    ...['session-title-llm', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics', 'workspace-changes',
      'directory-picker', 'open-in-app', 'ds-harness-remote', 'gxde-plugin-remote-companion', 'dsh-go-bridge'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]), { flag: 'wx', mode: 0o600 });
  let host;
  try {
    const { startHost } = await import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')));
    host = await startHost({ args: ['--port', '0'], patchFiles: [safety] });
    const { ctx } = host;
    const manager = ctx.get('pluginManager');
    const catalog = await manager.listBundles();
    const voice = catalog.find(row => row.name === bundle);
    assert.ok(voice.official && voice.optional && !voice.error);
    assert.equal(voice.availability, 'installation');
    const active = phase === 'selected-cold';
    assert.equal(voice.enabled, active);
    assert.equal(ctx.get('profileContext').startedBundles.includes(bundle), active);
    const registry = ctx.get('speechToText');
    const controller = ctx.get('speechController');
    report.voice = { availability: voice.availability, profileDependency: voice.installed, enabled: voice.enabled,
      version: voice.version, registry: !!registry, controller: !!controller };
    assert.equal(!!registry, active);
    assert.equal(!!controller, active);
    if (fresh) {
      const { OPTIONAL_BUNDLES, ON_DEMAND_BUNDLES } = await import(pathToFileURL(req.resolve('@deepseek-ai/dsh-official-bundles')));
      report.official = catalog.filter(row => row.official).map(row => row.name).sort();
      assert.deepEqual(report.official, [...OPTIONAL_BUNDLES, ...ON_DEMAND_BUNDLES].sort());
      report.registered = (await manager.listPlugins()).map(row => row.moduleName).sort();
    }
    const wav = recording(), video = readFileSync('/tmp/sample.mp4');
    let resolved;
    if (active) {
      const signal = AbortSignal.timeout(3500);
      for await (const state of controller.follow(signal)) {
        const provider = state.providers.find(p => p.id === providerId);
        assert.equal(provider.location, 'host-local');
        if (provider.preparation.phase === 'checking') continue;
        report.readiness = provider.preparation.phase;
        break;
      }
      assert.equal(report.readiness, 'unprepared');
      assert.equal(controller.catalog().selection.providerId, providerId);
      // The recording API is an independent control, not a Portal upload.
      const send = bytes => controller.transcribe({ audioBase64: bytes.toString('base64'), providerId }, signal);
      report.wav = await expectRefusal(() => send(wav), /Prepare the local speech provider/);
      report.mp4 = await expectRefusal(() => send(video), /canonical 16 kHz mono PCM16 WAV/);
      resolved = registry.resolve({ audio: wav, providerId });
    }
    if (fresh || active) {
      const change = await manager.setBundleEnabled(bundle, fresh);
      report.change = { changed: change.changed, application: change.application, error: change.error?.code,
        restartReason: change.restartReason, selected: (await manager.listBundles()).find(row => row.name === bundle).enabled,
        registryAfter: !!ctx.get('speechToText') };
      assert.ok(change.changed && !change.error && ['applied', 'restart-required'].includes(change.application));
      assert.equal(report.change.selected, fresh);
      if (change.application === 'applied') assert.equal(report.change.registryAfter, fresh);
      if (active && !report.change.registryAfter) {
        report.withdrawn = await expectRefusal(() => registry.transcribe(resolved, AbortSignal.timeout(2000)), /no longer registered/);
      }
    }
    report.complete = true;
  } catch (error) {
    report.error = { name: error.name, code: error.code, message: error.message.slice(0, 300) };
    throw error;
  } finally {
    writeFileSync(`/tmp/${phase}.json`, JSON.stringify(report), { flag: 'wx', mode: 0o600 });
    if (host) await host.shutdown.shutdown(report.complete ? 0 : 1);
  }
}

const argument = process.argv[2];
if (argument === 'isolated') run();
else if (phases.includes(argument)) await exercise(argument);
else server(argument);
