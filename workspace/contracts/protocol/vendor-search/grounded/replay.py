"""F090/F091: server HOST NEW_OUTPUT ROW, or inside ROW in an admitted private role.
The parent owns the actual outer wait and cleanup. No seat or device operations.
"""
import argparse
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HOST = Path('/mnt/host')
CASES = Path('/mnt/cases')
OUT = Path('/mnt/run')
NODE = 'node_modules/node/bin/node'
FILES = ('host.mjs', 'pins.json', 'replay.py', 'install.py', 'index.mjs', 'shared.mjs', 'google.mjs', 'dashscope.mjs', 'vectors.mjs')
PIN_SHA = 'db05b8f1ae428a3134449c559295ee3ee17fdcfccc477c1dbf4e19b572b7bce5'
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
    raw = (HERE / 'pins.json').read_bytes()
    need(hashlib.sha256(raw).hexdigest() == PIN_SHA, 'wrong-pin-set')
    return json.loads(raw)


def admit(frozen, row):
    cases = CASES / row
    need(HERE == cases and {p.name for p in HERE.iterdir()} == set(FILES)
         and all(stat.S_ISREG((HERE / n).lstat().st_mode) for n in FILES), 'case-members')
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
    for path in (Path('/usr'), HOST, cases):
        need(path in mounts and all('ro' in v[0] for m, v in mounts.items() if m.is_relative_to(path)), 'input-mount')
    need(OUT in mounts and 'rw' in mounts[OUT][0] and mounts[Path('/proc')][1] == 'proc'
         and all(mounts[Path(p)][1] == 'tmpfs' for p in ('/tmp', '/run'))
         and not any(str(m).startswith(('/tmp/', '/run/')) for m in mounts), 'private-mounts')
    for name, expected in frozen['files'].items():
        path = HOST / name
        need(path.resolve(strict=True) == path and path.is_file() and digest(path) == expected, 'wrong-host:' + name)
    return namespaces


def run_host(home, phase):
    env = {**DEFAULT_ENV, 'HOME': home, 'USERPROFILE': home, 'TZ': 'UTC', 'CI': 'true',
           'CHOKIDAR_USEPOLLING': 'true', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:abstract=grounded-no-system',
           'DBUS_SESSION_BUS_ADDRESS': 'unix:abstract=grounded-no-session'}
    for key, name in {'DSH_HOME': 'dsh', 'DSH_AGENTS_HOME': 'agents', 'XDG_STATE_HOME': 'state',
                      'XDG_CONFIG_HOME': 'config', 'XDG_DATA_HOME': 'data', 'XDG_RUNTIME_DIR': 'runtime',
                      'XDG_CACHE_HOME': 'cache', 'TMPDIR': 'tmp'}.items():
        env[key] = str(Path(home) / name)
    with subprocess.Popen([str(HOST / NODE), str(HERE / 'host.mjs'), phase], cwd=home, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, start_new_session=True) as child:
        try:
            return child.wait(timeout=36)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            return 124


def inside(frozen, row, paired):
    namespaces = admit(frozen, row)
    spec = importlib.util.spec_from_file_location('grounded_install', HERE / 'install.py')
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    patch = installer.install(HOST, Path('/tmp/grounded'))
    for name in installer.FILES:
        need(digest(patch.parent / name) == digest(HERE / name), 'installed-byte-mismatch')
    with tempfile.TemporaryDirectory(prefix='grounded-', dir='/tmp') as home:
        proof = {'schema': 'grounded-search-v1', 'row': row, 'registrationSha256': digest(patch), 'product': frozen['product'], 'scenario': frozen['scenario'],
                 'expectedArchiveSha256': frozen['archiveSha256'], 'installed': frozen['files'],
                 'inputSha256': {n: digest(HERE / n) for n in FILES}, 'uid': os.getuid(),
                 'namespaces': namespaces, 'home': home, 'interfaces': ['lo'], 'deviceVerdict': None}
        if paired:
            proof['paired'] = True
        save(OUT / 'boundary.json', proof)
        reports = {}
        for phase in ('hot', 'cold'):
            rc = run_host(home, phase)
            save(OUT / (phase + '.exit'), rc)
            if rc:
                break
            report = json.loads((OUT / (phase + '.json')).read_bytes())
            need(report['row'] == row and report['phase'] == phase and report['status'] == 'PASS' and report['disposed']
                 and report['boundarySha256'] == digest(OUT / 'boundary.json')
                 and report['blocked'] == report['invalidRequests'] == 0, 'incomplete-' + phase)
            reports[phase] = report
        save(OUT / 'native.exit', rc)
        if rc == 0:
            hot, cold = reports['hot'], reports['cold']
            need(hot['pid'] != cold['pid'] and hot['sessionId'] == cold['sessionId']
                 and hot['history'] == cold['history'] and not cold['wire'], 'cold-replay')
            provider = 'google' if row == 'F090' else 'dashscope'
            need([item['receiver'] for item in hot['wire']] == ['model', provider, 'model']
                 and hot['history']['searchCount'] == (2 if paired else 1) and hot['history']['toolCalls'] == 1
                 and hot['history']['replySha256'] == hot['wire'][-1]['replySha256'], 'wrong-dispatch')
            save(OUT / 'observations.json', {'schema': 'grounded-session-search-v1', 'row': row, 'status': 'PASS',
                 'boundarySha256': digest(OUT / 'boundary.json'), 'deviceVerdict': None,
                 'results': {k: digest(OUT / (k + '.json')) for k in reports}})
    code = rc if rc >= 0 else 128 - rc
    save(OUT / 'role.exit', code)
    return code


def server(frozen, host, output, row, paired):
    cases = CASES / row
    host, output = Path(host).resolve(strict=True), Path(output).resolve()
    need(not output.is_relative_to(host) and not output.is_relative_to(HERE), 'output-inside-input')
    output.mkdir(mode=0o700)
    (output / 'home').mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='grounded-stage-') as temp:
        scratch = Path(temp)
        pw, group = scratch / 'passwd', scratch / 'group'
        pw.write_text('qa:x:1000:1000::/mnt/run/home:/bin/sh\n')
        group.write_text('qa:x:1000:\n')
        cmd = ['/usr/bin/timeout', '-k', '3s', '120s', '/usr/bin/bwrap', '--unshare-all', '--unshare-user',
               '--new-session', '--die-with-parent', '--clearenv', '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL',
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run',
               '--dir', '/etc', '--ro-bind', str(pw), '/etc/passwd', '--ro-bind', str(group), '/etc/group',
               '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind', str(host), str(HOST),
               '--ro-bind', str(HERE), str(cases), '--bind', str(output), str(OUT), '--chdir', DEFAULT_ENV['HOME']]
        env = {**DEFAULT_ENV, 'W9_PRODUCT_SHA': frozen['product'], 'W9_MATRIX_SHA': frozen['scenario'],
               **{'W9_OUTER_' + k.upper(): os.readlink('/proc/self/ns/' + k) for k in ('net', 'pid', 'mnt')}}
        for k, v in env.items():
            cmd.extend(['--setenv', k, v])
        cmd.extend(['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-IB', str(cases / 'replay.py'), 'inside', row])
        if paired:
            cmd.append('--paired')
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env={'PATH': '/usr/bin:/bin'})
    rc = result.returncode
    if result.stderr:
        sys.stderr.buffer.write(result.stderr)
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
        cmd.add_argument('row', choices=('F090', 'F091'))
        cmd.add_argument('--paired', action='store_true', help='F091: two completed search IDs, one repeated in final output')
    args = parser.parse_args()
    if args.paired and args.row != 'F091':
        parser.error('--paired requires F091')
    try:
        frozen = pins()
        if args.command == 'inside':
            return inside(frozen, args.row, args.paired)
        return server(frozen, args.host, args.output, args.row, args.paired)
    except (Refused, OSError, ValueError, KeyError, TypeError) as exc:
        print('GROUNDED_REFUSED', str(exc) if isinstance(exc, Refused) else type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
