// Read-only admission, before contextHome or any installed Host module is loaded.
import {lstat, readFile, readdir, readlink, realpath, stat, statfs} from 'node:fs/promises';
import {isAbsolute, join} from 'node:path';
import {isatty} from 'node:tty';

const kinds = ['pid', 'net', 'mnt'];
const pathEnvironment = {DSH_HOME: 'dsh', DSH_AGENTS_HOME: 'agents', USERPROFILE: '', PWD: '',
  XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data', XDG_STATE_HOME: 'state',
  XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp'};
const allowedEnvironment = new Set(['HOME', ...Object.keys(pathEnvironment),
  ...kinds.map(kind => 'GXDE_OUTER_' + kind.toUpperCase()), 'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ',
  'CI', 'USER', 'LOGNAME', 'SHELL', 'SHLVL', '_', 'TERM', 'NODE_ENV', 'NO_COLOR', 'FORCE_COLOR',
  'CHOKIDAR_USEPOLLING', 'DSH_TELEMETRY_DISABLED', 'OTEL_SDK_DISABLED']);
const zero6 = '00000000000000000000000000000000', loopback6 = zero6.slice(0, -1) + '1';

function need(value) { if (!value) throw new Error('slot'); }
function namespaceId(value, kind) {
  if (typeof value !== 'string') return undefined;
  const match = new RegExp('^' + kind + ':\\[([1-9][0-9]{0,19})\\]$').exec(value);
  return match?.[0] === value ? match[1] : undefined;
}
async function procText(path) {
  need((await statfs(path)).type === 0x9fa0); // PROC_SUPER_MAGIC: not a substituted ordinary file.
  return readFile(path, 'utf8');
}
function statusFields(text) {
  const fields = Object.create(null);
  for (const line of text.trimEnd().split('\n')) {
    const colon = line.indexOf(':'); need(colon > 0);
    fields[line.slice(0, colon)] = line.slice(colon + 1).trim();
  }
  return fields;
}

export async function requireJobSlot() {
  let reason = 'platform';
  try {
    need(process.platform === 'linux');
    const outer = {}, namespaces = {};
    for (const kind of kinds) {
      reason = 'outer-' + kind;
      outer[kind] = process.env['GXDE_OUTER_' + kind.toUpperCase()];
      need(namespaceId(outer[kind], kind));
    }

    reason = 'environment';
    for (const key of Object.keys(process.env)) need(allowedEnvironment.has(key));
    need(process.execArgv.length === 0); // No preloads, inspector, or alternate runtime policy.
    if (process.env.PATH !== undefined) need(process.env.PATH.split(':').every(part => isAbsolute(part)));
    if (process.env.TERM !== undefined) need(process.env.TERM === 'dumb');
    for (const [key, values] of Object.entries({CI: ['1', 'true'], NODE_ENV: ['test', 'production'],
      NO_COLOR: ['1'], FORCE_COLOR: ['0'], CHOKIDAR_USEPOLLING: ['true'], DSH_TELEMETRY_DISABLED: ['1'],
      OTEL_SDK_DISABLED: ['true']})) {
      if (process.env[key] !== undefined) need(values.includes(process.env[key]));
    }

    reason = 'home';
    const home = process.cwd();
    need(isAbsolute(home) && process.env.HOME === home && home !== '/');
    for (const [key, leaf] of Object.entries(pathEnvironment)) {
      if (key === 'DSH_HOME' || key === 'DSH_AGENTS_HOME' || process.env[key] !== undefined)
        need(process.env[key] === join(home, leaf));
    }
    need(await realpath(home) === home);
    const homeInfo = await lstat(home);
    need(homeInfo.isDirectory() && (homeInfo.mode & 0o7777) === 0o700 && homeInfo.uid === process.geteuid());
    need((await readdir(home)).length === 0);

    for (const kind of kinds) {
      reason = kind + '-namespace';
      const path = '/proc/self/ns/' + kind, reaper = '/proc/1/ns/' + kind;
      const value = await readlink(path), id = namespaceId(value, kind);
      need(id && value !== outer[kind] && await readlink(reaper) === value);
      // Namespace symlinks must resolve to real nsfs inodes, including PID 1's.
      need((await statfs(path)).type === 0x6e736673 && (await statfs(reaper)).type === 0x6e736673);
      const current = await stat(path, {bigint: true}), init = await stat(reaper, {bigint: true});
      need(current.ino.toString() === id && current.ino === init.ino && current.dev === init.dev);
      namespaces[kind] = value;
    }

    reason = 'private-proc';
    need(await readlink('/proc/self') === String(process.pid));
    const status = statusFields(await procText('/proc/self/status'));
    const reaperStatus = statusFields(await procText('/proc/1/status'));
    for (const key of ['Pid', 'Tgid', 'NSpid', 'NStgid']) {
      need(status[key] === String(process.pid) && reaperStatus[key] === '1');
    }
    // A private PID namespace paired with an outer /proc is not an admitted slot.
    need((await statfs('/proc')).type === 0x9fa0);
    reason = 'private-mounts';
    let rootMount = false, procMount = false;
    for (const line of (await procText('/proc/self/mountinfo')).trimEnd().split('\n')) {
      const fields = line.split(' '), separator = fields.indexOf('-');
      need(separator >= 6 && fields.length >= separator + 4);
      // A bwrap slave bind can receive mounts from its master, but only a shared mount propagates back out.
      for (const option of fields.slice(6, separator)) need(!option.startsWith('shared:'));
      if (fields[4] === '/') rootMount = true;
      if (fields[4] === '/proc') {
        need(fields[3] === '/' && fields[separator + 1] === 'proc'); procMount = true;
      }
    }
    need(rootMount && procMount);

    reason = 'identity';
    const uid = process.getuid(), gid = process.getgid();
    need(uid > 0 && gid > 0 && process.geteuid() === uid && process.getegid() === gid);
    for (const [key, id] of [['Uid', uid], ['Gid', gid]]) {
      const values = status[key]?.split(/\s+/);
      need(values?.length === 4 && values.every(value => value === String(id)));
    }
    need(typeof status.Groups === 'string' && status.Groups.split(/\s+/).filter(Boolean).every(group => /^[1-9][0-9]*$/.test(group)));
    reason = 'no-new-privileges'; need(status.NoNewPrivs === '1');
    reason = 'capabilities';
    for (const key of ['CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb']) need(/^0+$/.test(status[key] ?? ''));

    reason = 'stdio';
    for (const fd of [0, 1, 2]) {
      need(!isatty(fd));
      const info = await stat('/proc/self/fd/' + fd);
      need(info.isFIFO() || info.isFile() || (info.isCharacterDevice() && info.rdev === 259)); // /dev/null only.
    }
    const task = await procText('/proc/self/stat'), endName = task.lastIndexOf(') ');
    need(endName > 0);
    const taskFields = task.slice(endName + 2).trim().split(/\s+/);
    need(taskFields[4] === '0' && taskFields[5] === '-1'); // No controlling terminal either.
    reason = 'inherited-socket';
    for (const fd of await readdir('/proc/self/fd')) {
      try { need(!(await readlink('/proc/self/fd/' + fd)).startsWith('socket:[')); }
      catch (error) { if (error.code !== 'ENOENT') throw error; } // A closed enumeration fd is harmless.
    }

    reason = 'interfaces';
    const deviceRows = (await procText('/proc/self/net/dev')).trimEnd().split('\n');
    need(deviceRows.length >= 2 && deviceRows[0].includes('Inter-') && deviceRows[1].includes('face'));
    const interfaces = [];
    for (const line of deviceRows.slice(2)) {
      const match = /^\s*([^:\s]+):\s*([0-9]+(?:\s+[0-9]+){15})\s*$/.exec(line);
      need(match); interfaces.push(match[1]);
    }
    need(interfaces.length === 1 && interfaces[0] === 'lo'); // Unlike getifaddrs, includes down interfaces.

    reason = 'ipv4-routes';
    const routes4 = (await procText('/proc/self/net/route')).trimEnd().split('\n');
    need(routes4[0].trim().split(/\s+/).join(' ') === 'Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT');
    for (const line of routes4.slice(1)) {
      const row = line.trim().split(/\s+/);
      need(row.length === 11 && row[0] === 'lo' && /^[0-9a-f]{6}7f$/i.test(row[1]) && row[2] === '00000000' &&
        /^[0-9a-f]{1,8}$/i.test(row[3]) && !(parseInt(row[3], 16) & 2) && /^[0-9a-f]{6}ff$/i.test(row[7]));
    }
    // route exposes the main table; fib_trie also covers local addresses and other IPv4 tables.
    let leaf = false;
    for (const line of (await procText('/proc/self/net/fib_trie')).trimEnd().split('\n')) {
      if (!line || /^(Main|Local|Id [0-9]+):$/.test(line)) { leaf = false; continue; }
      if (/^\s*\+-- [0-9.]+\/[0-9]+ [0-9]+ [0-9]+ [0-9]+$/.test(line)) { leaf = false; continue; }
      const address = /^\s*\|-- (127(?:\.[0-9]{1,3}){3})$/.exec(line);
      if (address) { leaf = true; continue; }
      const route = /^\s*\/([0-9]+) (host|link|universe) [A-Z]+$/.exec(line);
      need(leaf && route && Number(route[1]) >= 8 && Number(route[1]) <= 32);
    }

    reason = 'ipv6-routes';
    for (const line of (await procText('/proc/self/net/ipv6_route')).trim().split('\n').filter(Boolean)) {
      const row = line.trim().split(/\s+/);
      need(row.length === 10 && row[9] === 'lo');
      for (const index of [0, 2, 4]) need(/^[0-9a-f]{32}$/i.test(row[index]));
      for (const index of [1, 3]) need(/^[0-9a-f]{2}$/i.test(row[index]));
      for (const index of [5, 6, 7, 8]) need(/^[0-9a-f]{8}$/i.test(row[index]));
      need(row[2] === zero6 && row[3] === '00' && row[4] === zero6);
      const flags = parseInt(row[8], 16);
      need(!(flags & 2) && ((row[0] === loopback6 && row[1] === '80') ||
        (row[0] === zero6 && row[1] === '00' && (flags & 0x200) && !(flags & 1)))); // Kernel's lo reject sentinel.
    }
    for (const line of (await procText('/proc/self/net/if_inet6')).trim().split('\n').filter(Boolean)) {
      const row = line.trim().split(/\s+/);
      need(row.length === 6 && row[0] === loopback6 && row[2] === '80' && row[3] === '10' && row[5] === 'lo');
    }
    return {namespaces, outer, interfaces, home, pid: process.pid, reaperPid: 1, uid, gid,
      noNewPrivileges: true, capabilities: 'none'};
  } catch {
    // No kernel path, environment value, credentials, or raw OS error crosses the refusal boundary.
    throw new Error(reason);
  }
}
