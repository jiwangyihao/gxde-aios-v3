"""F109: server HOST NEW_OUTPUT enabled|default|siblings, or inside MODE in an existing private role.
0 = observed cancellation propagation (siblings also reopens the parent); 3 = default without it; 2 = refused inputs.
No device or lease operations. The parent that waits owns the outer exit receipt.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HOST = Path('/mnt/host')
CASES = Path('/mnt/cases/F109')
OUT = Path('/mnt/run')
NODE = 'node_modules/node/bin/node'
FILES = ('local-child-replay.py', 'local-child-cancel-host.mjs', 'local-child-installed.mjs', 'local-child-pins.json')
SIBLINGS = 'local-child-siblings.mjs'
PIN_SHA = 'b68091bc2e8f681e3ffee45a148e85840549855824fd62a9ff990a2736041d27'
DEFAULT_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'HOME': str(OUT / 'home')}


class Refused(Exception):
    pass


def need(ok, reason):
    if not ok:
        raise Refused(reason)


def save(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def pins():
    raw = (HERE / FILES[-1]).read_bytes()
    need(hashlib.sha256(raw).hexdigest() == PIN_SHA, 'wrong-pin-set')
    return json.loads(raw)


def admit(frozen, files):
    need(HERE == CASES and {p.name for p in HERE.iterdir()} == set(files)
         and all(stat.S_ISREG((HERE / n).lstat().st_mode) for n in files), 'case-members')
    need(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000, 'private-identity')
    home = OUT / 'home'
    env = {**DEFAULT_ENV, 'W9_PRODUCT_SHA': frozen['product'], 'W9_MATRIX_SHA': frozen['scenario']}
    namespaces = {kind: os.readlink('/proc/self/ns/' + kind) for kind in ('pid', 'net', 'mnt')}
    for kind, current in namespaces.items():
        key = 'W9_OUTER_' + kind.upper()
        env[key] = os.environ.get(key, '')
        need(re.fullmatch(kind + r':\[[1-9][0-9]*\]', env[key]) and env[key] != current
             and os.readlink('/proc/1/ns/' + kind) == current, 'unproven-' + kind)
    need(os.environ.get('PWD', str(home)) == str(home) and set(os.environ) <= set(env) | {'PWD'}
         and all(os.environ.get(k) == v for k, v in env.items()), 'unexpected-environment')
    need(Path.cwd() == home and set(os.listdir(OUT)) == {'home'} and not os.listdir(home), 'used-home')
    for directory in (OUT, home):
        info = directory.lstat()
        need(stat.S_ISDIR(info.st_mode) and info.st_uid == 1000 and stat.S_IMODE(info.st_mode) == 0o700,
             'not-private')
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    need(status['NoNewPrivs'].strip() == '1' and all(int(status['Cap'+k], 16) == 0
         for k in ('Inh', 'Prm', 'Eff', 'Bnd', 'Amb')), 'process-privileges')
    need(not any(os.isatty(fd) or stat.S_ISSOCK(os.fstat(fd).st_mode) for fd in (0, 1, 2)), 'stdio')
    need([n for _, n in socket.if_nameindex()] == ['lo'] and len(Path('/proc/net/route').read_text().splitlines()) == 1
         and all(line.split()[-1] == 'lo' for line in Path('/proc/net/ipv6_route').read_text().splitlines()), 'network')
    mounts = {}
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        guard, volume = line.split(' - ', 1)
        fields = guard.split()
        need(not any(v.startswith('shared:') for v in fields[6:]), 'shared-mount')
        mounts[Path(fields[4])] = (fields[5].split(','), volume.split()[0])
    for path in (Path('/usr'), HOST, CASES):
        need(path in mounts and all('ro' in v[0] for m, v in mounts.items() if m.is_relative_to(path)), 'input-mount')
    need(OUT in mounts and 'rw' in mounts[OUT][0] and mounts[Path('/proc')][1] == 'proc'
         and all(mounts[Path(p)][1] == 'tmpfs' for p in ('/tmp', '/run'))
         and not any(str(m).startswith(('/tmp/', '/run/')) for m in mounts), 'private-mounts')
    for name, expected in frozen['files'].items():
        path = HOST / name
        need(path.resolve(strict=True) == path and path.is_file() and digest(path) == expected, 'wrong-host:' + name)
    return namespaces


def collect(mode, native_exit, stdout, stderr, boundary):
    records = [s.removeprefix(b'GXDE_F109 ') for s in stdout.splitlines() if s.startswith(b'GXDE_F109 ')]
    error = next((line.decode('ascii') for line in stderr.splitlines()
                  if re.fullmatch(rb'F109_FAILED [a-zA-Z0-9_-]+', line)), None)
    expected = 0 if mode == 'enabled' else 3
    if native_exit != expected or len(records) != 1 or error:
        frames = re.findall(rb'/mnt/cases/F109/[a-zA-Z0-9.-]+:\d+', stderr)
        save(OUT / 'failure.json', {'status': 'INCOMPLETE', 'nativeExit': native_exit, 'records': len(records),
                                   'error': error, 'frames': [f.decode() for f in frames[:4]]})
        return 124 if native_exit == -signal.SIGKILL else 1
    case = json.loads(records[0])
    enabled = mode == 'enabled'
    target, neighbor = case['first'], case['neighbor']
    need(case['mode'] == ('cancel' if enabled else 'default') and case['installation']['disabled'] is not enabled
         and case['installation']['product'] == boundary['product'], 'activation-mismatch')
    need(target['parentTerminal']['kind'] == 'aborted' and target['journal']['cancelAck']['accepted'] is True
         and target['childTerminal']['kind'] == ('aborted' if enabled else 'completed')
         and target['fileWitness']['signalAborted'] is enabled
         and target['delivery']['successDigestDelivered'] is not enabled
         and case['afterFollowup']['firstCompletedEnds'] == (0 if enabled else 1), 'target-mismatch')
    need(target['parentId'] != neighbor['parentId'] and target['workspaceId'] != neighbor['workspaceId']
         and case['neighborAfterTarget']['readSha256'] == neighbor['scope']['sha256']
         and case['neighborAfterTarget']['signalAborted'] is False
         and neighbor['delivery']['successDigestDelivered'] and case['followup']['delivery']['successDigestDelivered']
         and all(row['fileWitness']['closedError'] == 'EBADF' and row['resource']['disposedEvents'] == 1
                 for row in (target, neighbor, case['followup'])), 'resource-mismatch')
    save(OUT / 'observations.json', {'schema': 'f109-installed-child-v1', 'mode': mode,
         'status': 'PASS' if enabled else 'NOT_ENABLED', 'passed': enabled, 'nativeExit': native_exit,
         'boundarySha256': digest(OUT / 'boundary.json'), 'deviceVerdict': None, 'case': case})
    return expected


def run_native(command, home, env, label):
    with subprocess.Popen(command, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, start_new_session=True) as child:
        try:
            stdout, stderr = child.communicate(timeout=36)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            stdout, stderr = child.communicate()
    save(OUT / (label + '.exit'), child.returncode)
    return child.returncode, stdout, stderr


def siblings(home, env):
    phases = []
    for phase in ('hot', 'cold'):
        command = [str(HOST / NODE), str(HERE / SIBLINGS), 'installed-cancel', phase]
        rc, _, _ = run_native(command, home, env, phase)
        if rc:
            return 124 if rc == -signal.SIGKILL else 1
        result = json.loads((OUT / (phase + '.json')).read_bytes())
        need(result['status'] == 'PASS' and result['phase'] == phase, 'incomplete-' + phase)
        phases.append(result)
    hot, cold = phases
    need(hot['pid'] != cold['pid'] and hot['installation'] == cold['installation'], 'not-cold')
    need(hot['parentId'] == cold['parentId'] and hot['journal'] == cold['journal'], 'history-mismatch')
    save(OUT / 'observations.json', {'status': 'PASS', 'mode': 'siblings', 'deviceVerdict': None,
         'sha256': {name: digest(OUT / name) for name in ('boundary.json', 'hot.json', 'cold.json')}})
    return 0


def inside(frozen, mode):
    files = (*FILES, SIBLINGS) if mode == 'siblings' else FILES
    namespaces = admit(frozen, files)
    with tempfile.TemporaryDirectory(prefix='f109-', dir='/tmp') as home:
        proof = {'schema': 'f109-installed-boundary-v1', 'mode': 'default' if mode == 'default' else 'cancel',
                 'product': frozen['product'], 'scenario': frozen['scenario'], 'expectedArchiveSha256': frozen['archiveSha256'],
                 'installed': frozen['files'], 'inputSha256': {file: digest(HERE / file) for file in files},
                 'namespaces': namespaces, 'uid': os.getuid(), 'home': home, 'interfaces': ['lo'], 'deviceVerdict': None}
        if mode == 'siblings':
            proof['siblings'] = True
        save(OUT / 'boundary.json', proof)
        env = {**DEFAULT_ENV, 'HOME': home, 'USERPROFILE': home, 'TZ': 'UTC', 'CI': 'true',
               'CHOKIDAR_USEPOLLING': 'true', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
               'DBUS_SYSTEM_BUS_ADDRESS': 'unix:abstract=f109-no-system', 'DBUS_SESSION_BUS_ADDRESS': 'unix:abstract=f109-no-session'}
        for key, name in {'DSH_HOME': 'dsh', 'DSH_AGENTS_HOME': 'agents', 'XDG_STATE_HOME': 'state',
                          'XDG_CONFIG_HOME': 'config', 'XDG_DATA_HOME': 'data', 'XDG_RUNTIME_DIR': 'runtime',
                          'XDG_CACHE_HOME': 'cache', 'TMPDIR': 'tmp'}.items():
            env[key] = str(Path(home) / name)
        if mode == 'siblings':
            code = siblings(home, env)
        else:
            command = [str(HOST / NODE), str(HERE / FILES[1]), 'installed-' + proof['mode']]
            code = collect(mode, *run_native(command, home, env, 'native'), proof)
    save(OUT / 'role.exit', code)
    return code


def server(frozen, host, output, mode):
    host, output = Path(host).resolve(strict=True), Path(output).resolve()
    need(not output.is_relative_to(host) and not output.is_relative_to(HERE), 'output-inside-input')
    output.mkdir(mode=0o700)
    (output / 'home').mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='f109-stage-') as temp:
        scratch = Path(temp)
        cases = scratch / 'F109'
        cases.mkdir(mode=0o700)
        for name in ((*FILES, SIBLINGS) if mode == 'siblings' else FILES):
            shutil.copyfile(HERE / name, cases / name)
        pw, group = scratch / 'passwd', scratch / 'group'
        pw.write_text('qa:x:1000:1000::/mnt/run/home:/bin/sh\n')
        group.write_text('qa:x:1000:\n')
        cmd = ['/usr/bin/timeout', '-k', '3s', '48s', '/usr/bin/bwrap', '--unshare-all', '--unshare-user',
               '--new-session', '--die-with-parent', '--clearenv', '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL',
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run',
               '--dir', '/etc', '--ro-bind', str(pw), '/etc/passwd', '--ro-bind', str(group), '/etc/group',
               '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind', str(host), str(HOST),
               '--ro-bind', str(cases), str(CASES), '--bind', str(output), str(OUT), '--chdir', DEFAULT_ENV['HOME']]
        env = {**DEFAULT_ENV, 'W9_PRODUCT_SHA': frozen['product'], 'W9_MATRIX_SHA': frozen['scenario'],
               **{'W9_OUTER_' + k.upper(): os.readlink('/proc/self/ns/' + k) for k in ('net', 'pid', 'mnt')}}
        for k, v in env.items():
            cmd.extend(['--setenv', k, v])
        cmd.extend(['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-IB', str(CASES / FILES[0]), 'inside', mode])
        rc = subprocess.run(cmd, stdin=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin'}).returncode
    save(output / 'outer.exit', rc)
    return rc


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    outer = commands.add_parser('server')
    outer.add_argument('host')
    outer.add_argument('output')
    for cmd in (outer, commands.add_parser('inside')):
        cmd.add_argument('mode', choices=('enabled', 'default', 'siblings'))
    args = parser.parse_args()
    try:
        frozen = pins()
        if args.command == 'inside':
            return inside(frozen, args.mode)
        return server(frozen, args.host, args.output, args.mode)
    except (Refused, OSError, ValueError, KeyError, TypeError) as exc:
        print('F109_REFUSED', str(exc) if isinstance(exc, Refused) else type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
