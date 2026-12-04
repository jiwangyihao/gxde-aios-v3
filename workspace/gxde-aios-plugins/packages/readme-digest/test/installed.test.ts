import { expect, test } from 'bun:test';
import { execFile } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { copyFile, mkdir, mkdtemp, readFile, readlink, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const project = fileURLToPath(new URL('../../../', import.meta.url));
const probe = fileURLToPath(new URL('.', import.meta.url));
const packageRoot = fileURLToPath(new URL('..', import.meta.url));
const node = join(project, 'node_modules/node/bin/node');
const name = 'gxde-plugin-readme-digest';
const sha = async (file: string) => createHash('sha256').update(await readFile(file)).digest('hex');
interface Report {
  mode: 'fresh' | 'cold'; ok: boolean;
  counts: { success: number; error: number; absent: number; pairedCommands: number; turnStarts: number; modelRequests: number; toolResults: number; packageAdds: number; packageRemoves: number };
}

test.skipIf(process.platform !== 'linux')('F107: an installed package enforces and revokes its own directory grant; removal survives a cold host', async () => {
  const temp = await mkdtemp(join(tmpdir(), 'gxde-digest-install-'));
  try {
    const profile = join(temp, 'profile'), etc = join(temp, 'etc');
    await Promise.all([profile, etc].map(dir => mkdir(dir, { mode: 0o700 })));
    for (const dir of ['config', 'cache', 'data', 'state', 'run', 'tmp']) await mkdir(join(profile, dir), { mode: 0o700 });
    await Promise.all([
      writeFile(join(etc, 'machine-id'), randomUUID().replaceAll('-', '') + '\n'),
      writeFile(join(etc, 'hosts'), '127.0.0.1 localhost\n::1 localhost\n'),
    ]);
    const runtime = process.env.GXDE_F107_RUNTIME ? await realpath(process.env.GXDE_F107_RUNTIME) : join(temp, 'runtime');
    if (!process.env.GXDE_F107_RUNTIME) await exec(node, [join(project, 'scripts/package-host.mjs'), '--output', runtime], { cwd: project, timeout: 60_000 });
    const runtimeManifest = join(runtime, 'gxde-host-runtime.json');
    const distribution = JSON.parse(await readFile(runtimeManifest, 'utf8'));
    expect(distribution.versions['@deepseek-ai/dsh']).toBe('0.2.2-rc.1');
    expect(distribution.versions[name]).toBeUndefined(); // Not a built-in bundle.
    const pnpm = await realpath(join(project, 'node_modules/pnpm'));
    expect(JSON.parse(await readFile(join(pnpm, 'package.json'), 'utf8')).version).toBe('10.28.2');
    const { stdout } = await exec('npm', ['pack', '--offline', '--ignore-scripts', '--workspaces=false', '--pack-destination', temp, '--json'], {
      cwd: packageRoot, timeout: 15_000, env: { PATH: dirname(node) + ':/usr/bin:/bin', HOME: temp, npm_config_userconfig: join(temp, 'user.npmrc'), npm_config_globalconfig: join(temp, 'global.npmrc'), npm_config_cache: join(temp, 'npm-cache') },
    });
    const [packed] = JSON.parse(stdout) as Array<{name: string; version: string; filename: string; files: {path: string}[]}>;
    expect(packed?.name).toBe(name);
    const archive = join(temp, packed!.filename);
    const files = packed!.files.map(({path}) => path);
    expect(files.sort()).toEqual(['cordis.patch.yml', 'dist/index.d.ts', 'dist/index.js', 'package.json']);
    const vars: Record<string, string> = {
      GXDE_OUTER_NET: await readlink('/proc/self/ns/net'), GXDE_OUTER_PID: await readlink('/proc/self/ns/pid'),
      PATH: '/mnt/runtime/node_modules/node/bin:/mnt/bin:/usr/bin:/bin', HOME: '/mnt/profile', USERPROFILE: '/mnt/profile',
      DSH_HOME: '/mnt/profile/dsh', DSH_AGENTS_HOME: '/mnt/profile/agents', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8',
      XDG_DATA_HOME: '/mnt/profile/data', XDG_CONFIG_HOME: '/mnt/profile/config', XDG_CACHE_HOME: '/mnt/profile/cache',
      XDG_STATE_HOME: '/mnt/profile/state', XDG_RUNTIME_DIR: '/mnt/profile/run', TMPDIR: '/mnt/profile/tmp', CI:'true',
      DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true', NO_UPDATE_NOTIFIER: '1', NPM_CONFIG_OFFLINE: 'true',
      NPM_CONFIG_IGNORE_SCRIPTS: 'true', NPM_CONFIG_AUTO_INSTALL_PEERS: 'false', NPM_CONFIG_MANAGE_PACKAGE_MANAGER_VERSIONS: 'false',
      NPM_CONFIG_REGISTRY: 'http://127.0.0.1:1/', DBUS_SYSTEM_BUS_ADDRESS: 'unix:path=/run/no-system-bus',
    };
    const isolate = ['--die-with-parent', '--new-session', '--unshare-all', '--uid', '0', '--gid', '0', '--cap-drop', 'ALL', '--clearenv',
      '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--ro-bind-try', '/lib', '/lib', '--ro-bind-try', '/lib64', '/lib64',
      '--ro-bind', etc, '/etc', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run', '--dir', '/mnt', '--dir', '/mnt/bin',
      '--ro-bind', runtime, '/mnt/runtime', '--ro-bind', pnpm, '/mnt/pnpm', '--symlink', '/mnt/pnpm/bin/pnpm.cjs', '/mnt/bin/pnpm',
      '--ro-bind', archive, '/mnt/package.tgz', '--ro-bind', probe, '/mnt/probe', '--bind', profile, '/mnt/profile', '--chdir', '/mnt/profile',
      ...Object.entries(vars).flatMap(([key, value]) => ['--setenv', key, value]), '--', '/usr/bin/dbus-run-session', '--config-file=/usr/share/dbus-1/session.conf', '--',
      '/mnt/runtime/node_modules/node/bin/node', '/mnt/probe/installed-host.mjs', '/mnt/runtime', '/mnt/package.tgz'];
    const evidence = process.env.GXDE_EXTENSION_EVIDENCE_DIR ? resolve(process.env.GXDE_EXTENSION_EVIDENCE_DIR) : undefined;
    if (evidence) {
      await mkdir(evidence, { recursive:true, mode:0o700 });
      await writeFile(join(evidence, 'installed-inputs.json'), JSON.stringify({package:name, version:packed!.version, files,
        archiveSha256:await sha(archive), runtimeManifestSha256:await sha(runtimeManifest), probeSha256:await sha(join(probe, 'installed-host.mjs')),
        runtimeEntry:distribution.entry, runtimeNodeSha256:await sha(join(runtime, distribution.node)), pnpm:'10.28.2' }, null, 2) + '\n', {flag:'wx',mode:0o600});
      await copyFile(archive, join(evidence, packed!.filename));
    }
    const run = async (mode: Report['mode']) => {
      let output: string;
      try { ({stdout:output} = await exec('/usr/bin/bwrap', [...isolate, mode], { cwd:temp, env:{PATH:'/usr/bin:/bin'}, timeout:45_000, killSignal:'SIGKILL',maxBuffer:2*1024*1024 })); }
      catch (error) {
        const e=error as {stderr?:string;stdout?:string;code?:string|number;signal?:string};
        const marker = /^GXDE_F107_FAILED ([a-zA-Z0-9_.:-]{1,140})$/m.exec(e.stderr??'')?.[1];
        const sys = /^(?:bwrap|dbus-run-session):[^\r\n]{1,180}$/m.exec(e.stderr??'')?.[0];
        throw Error('Private F107 '+mode+' failed: '+(marker??sys??'installed verifier')+'; exit '+String(e.code??e.signal??'unknown'));
      }
      const tagged = output.split('\n').filter(s => s.startsWith('GXDE_F107 '));
      expect(tagged).toHaveLength(1);
      const report = JSON.parse(tagged[0]!.slice('GXDE_F107 '.length)) as Report;
      expect(report.mode).toBe(mode); expect(report.ok).toBe(true);
      expect(report.counts.modelRequests).toBe(0); expect(report.counts.turnStarts).toBe(0); expect(report.counts.toolResults).toBe(0);
      if (evidence) await writeFile(join(evidence,'installed-'+mode+'.json'),JSON.stringify(report,null,2)+'\n',{flag:'wx',mode:0o600});
      return report.counts;
    };
    const live=await run('fresh');
    expect(live.success).toBeGreaterThanOrEqual(1); expect(live.error).toBeGreaterThanOrEqual(3);
    expect(live.absent).toBeGreaterThanOrEqual(2); expect(live.pairedCommands).toBe(live.success+live.error);
    expect([live.packageAdds,live.packageRemoves]).toEqual([1,1]);
    const cold=await run('cold'); expect(cold.absent).toBeGreaterThanOrEqual(1);
    expect([cold.success,cold.error,cold.packageAdds,cold.packageRemoves]).toEqual([0,0,0,0]);
  } finally { await rm(temp, { recursive:true,force:true }); }
}, 150_000);
