"""F095: replay.py HOST CHROMIUM NEW_OUTPUT. Private Linux server only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HOST = Path('/mnt/host')
CASES = Path('/mnt/cases/F095')
OUT = Path('/mnt/run')
BROWSER = Path('/mnt/browser/chrome')
NODE = 'node_modules/node/bin/node'
FILES = ('host.mjs', 'client.mjs', 'pins.json', 'replay.py')
PIN_SHA = 'f2ce1901840086cf3e12223c358947272693d876b5acacbd381abba28238c9e1'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')


def inside():
    require(HERE == CASES and set(HERE.iterdir()) == {HERE / f for f in FILES}, 'wrong case directory')
    require(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000, 'wrong identity')
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    require(status['NoNewPrivs'].strip() == '1' and all(int(status['Cap' + k], 16) == 0
            for k in ('Inh', 'Prm', 'Eff', 'Bnd', 'Amb')), 'process privileges')
    namespaces = {key: os.readlink('/proc/self/ns/' + key) for key in ('net', 'pid', 'mnt')}
    for key, ns in namespaces.items():
        require(ns == os.readlink('/proc/1/ns/' + key) and ns != os.environ['OUTER_' + key], 'shared namespace')
    require([name for _, name in socket.if_nameindex()] == ['lo'] and
            len(Path('/proc/net/route').read_text().splitlines()) == 1, 'network not isolated')
    for path in (HERE, HOST, BROWSER.parent):
        require(os.statvfs(path).f_flag & os.ST_RDONLY, 'writable input')
    require(not any(OUT.iterdir()) and not any(os.isatty(i) for i in range(3)), 'fresh noninteractive output required')
    require(digest(HERE / 'pins.json') == PIN_SHA, 'wrong pins')
    pins = json.loads((HERE / 'pins.json').read_bytes())
    for name, expected in pins['files'].items():
        path = HOST / name
        require(path.resolve(strict=True) == path and digest(path) == expected, 'installed file mismatch: ' + name)
    require(digest(BROWSER) == pins['browserSha256'], 'wrong Chromium')
    with tempfile.TemporaryDirectory(prefix='f095-switch-', dir='/tmp') as home:
        proof = {**pins, 'schema': 'f095-switch-v1', 'home': home, 'namespaces': namespaces,
                 'inputSha256': {n: digest(HERE / n) for n in FILES}, 'uid': os.getuid(),
                 'interfaces': ['lo'], 'deviceVerdict': None}
        save(OUT / 'boundary.json', proof)
        env = {'PATH': '/usr/bin:/bin', 'HOME': home, 'USERPROFILE': home, 'LANG': 'C.UTF-8', 'TZ': 'UTC',
               'LC_ALL': 'C.UTF-8', 'CI': 'true', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
               'CHOKIDAR_USEPOLLING': 'true', 'DBUS_SESSION_BUS_ADDRESS': 'unix:abstract=f095-no-session',
               'DBUS_SYSTEM_BUS_ADDRESS': 'unix:abstract=f095-no-system'}
        for key, name in {'DSH_HOME': 'dsh', 'DSH_AGENTS_HOME': 'agents', 'XDG_STATE_HOME': 'state',
                          'XDG_CONFIG_HOME': 'config', 'XDG_CACHE_HOME': 'cache', 'XDG_DATA_HOME': 'data',
                          'XDG_RUNTIME_DIR': 'runtime', 'TMPDIR': 'tmp'}.items():
            env[key] = str(Path(home) / name)
        reports = {}
        for phase in ('hot', 'cold'):
            result = subprocess.run([HOST / NODE, HERE / 'host.mjs', phase], cwd=home, env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            save(OUT / (phase + '.exit'), result.returncode)
            if result.returncode:
                return result.returncode if result.returncode > 0 else 128 - result.returncode
            data = json.loads((OUT / (phase + '.json')).read_bytes())
            require(data['phase'] == phase and data['status'] == 'PASS' and data['disposed'] and
                    data['boundarySha256'] == digest(OUT / 'boundary.json') and
                    data['blocked'] == data['invalidRequests'] == 0, 'incomplete ' + phase)
            reports[phase] = data
        hot, cold = reports['hot'], reports['cold']
        require(hot['pid'] != cold['pid'] and hot['sessionId'] == cold['sessionId'] and
                hot['history'] == cold['history'] and not cold['wire'] and not cold['liveToolResults'], 'cold replay')
        require([r['receiver'] for r in hot['wire']] == [name for provider in ('api', 'messages', 'messages', 'api')
                for name in ('model', provider, 'model')], 'unexpected dispatch')
        require(hot['clientExit'] == 0 and hot['liveToolResults'] == 4 and
                [turn['toolError'] for turn in hot['history']] == [None, 'WEB_PROVIDER_ERROR', 'WEB_PROVIDER_ERROR', None],
                'wrong tool history')
        save(OUT / 'observations.json', {'schema': proof['schema'], 'status': 'PASS', 'deviceVerdict': None,
             'sha256': {n: digest(OUT / n) for n in ('boundary.json', 'hot.json', 'cold.json', 'client.json')}})
    return 0


def server():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', type=Path)
    parser.add_argument('chromium', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    host, chrome, output = args.host.resolve(strict=True), args.chromium.resolve(strict=True), args.output.resolve()
    require(chrome.name == BROWSER.name and chrome.is_file(), 'expected stock Chromium executable')
    require(not any(output.is_relative_to(d) for d in (HERE, host, chrome.parent)), 'output overlaps input')
    output.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='f095-stage-') as temp:
        pw, group = Path(temp) / 'passwd', Path(temp) / 'group'
        pw.write_text('qa:x:1000:1000::/mnt/profile:/bin/sh\n')
        group.write_text('qa:x:1000:\n')
        command = ['/usr/bin/timeout', '-k', '4s', '150s', '/usr/bin/bwrap', '--unshare-all', '--unshare-user',
                   '--new-session', '--die-with-parent', '--clearenv', '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL',
                   '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
                   '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm',
                   '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/mnt/profile', '--dir', '/etc',
                   '--ro-bind', str(pw), '/etc/passwd', '--ro-bind', str(group), '/etc/group',
                   '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind-try', '/etc/fonts', '/etc/fonts',
                   '--ro-bind', str(host), str(HOST), '--ro-bind', str(chrome.parent), str(BROWSER.parent),
                   '--ro-bind', str(HERE), str(CASES), '--bind', str(output), str(OUT), '--chdir', '/mnt/profile',
                   '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'HOME', '/mnt/profile']
        for kind in ('pid', 'mnt', 'net'):
            command.extend(['--setenv', 'OUTER_' + kind, os.readlink('/proc/self/ns/' + kind)])
        command.extend(['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-IB', str(CASES / 'replay.py'), 'inside'])
        result = subprocess.run(command, env={'PATH': '/usr/bin:/bin'}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    save(output / 'outer.exit', result.returncode)
    return result.returncode


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(inside() if sys.argv[1:] == ['inside'] else server())
