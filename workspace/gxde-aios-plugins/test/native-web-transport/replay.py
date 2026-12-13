"""Linux, isolated Web: replay.py HOST CHROMIUM NEW_OUTPUT loopback|remote|custom."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
PIN = HERE.parent / 'native-search-switch' / 'pins.json'
PIN_SHA = '5f0767342a51a94145bc0fa935779f92d8a01db08bf78d704514fb46d274a27a'
ADDRESS = '192.0.2.10/32'
ENV = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')


def ip(*args):
    return subprocess.check_output(['/usr/bin/ip', *args], env=ENV, text=True)


def link(up):
    if up:
        ip('addr', 'add', ADDRESS, 'dev', 'qa0')
        ip('link', 'set', 'qa1', 'up')
        ip('link', 'set', 'qa0', 'up')
    else:
        # Link down alone leaves a local route to the Host on Linux.
        ip('addr', 'del', ADDRESS, 'dev', 'qa0')
        ip('link', 'set', 'qa0', 'down')
        ip('link', 'set', 'qa1', 'down')
    need(not ip('-4', 'route') and not ip('-6', 'route'), 'unexpected route outside the local table')
    local = json.loads(ip('-j', '-4', 'route', 'list', 'table', 'local'))
    addresses = [r['dst'] for r in local if r['dev'] != 'lo']
    need(addresses == (['192.0.2.10'] if up else []), 'unexpected link state')
    return {'up': up, 'nonLoopback': addresses, 'atNs': time.monotonic_ns()}


def isolated(args, host, chrome, output):
    # The supervisor owns only a fresh pair in a fresh network namespace. No
    # operator interfaces are mounted or changed; neither end has a gateway.
    net = os.readlink('/proc/self/ns/net')
    need(net != args.isolated and socket.if_nameindex() == [(1, 'lo')], 'not a fresh network namespace')
    ip('link', 'set', 'lo', 'up')
    ip('link', 'add', 'qa0', 'type', 'veth', 'peer', 'name', 'qa1')
    for name in ('qa0', 'qa1'):
        ip('link', 'set', name, 'addrgenmode', 'none')
    trace = [link(True)]
    with tempfile.TemporaryDirectory(prefix='transport-') as tmp:
        pw, group = Path(tmp) / 'passwd', Path(tmp) / 'group'
        pw.write_text('qa:x:1000:1000::/private:/bin/sh\n')
        group.write_text('qa:x:1000:\n')
        cmd = ['/usr/bin/timeout', '-k', '3', '65', '/usr/bin/bwrap', '--unshare-all', '--share-net',
               '--unshare-user', '--new-session', '--die-with-parent', '--clearenv', '--uid', '1000', '--gid', '1000',
               '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin',
               '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
               '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/private', '--dir', '/etc',
               '--ro-bind', str(pw), '/etc/passwd', '--ro-bind', str(group), '/etc/group',
               '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind-try', '/etc/fonts', '/etc/fonts',
               '--ro-bind', str(host), '/host', '--ro-bind', str(chrome.parent), '/browser',
               '--ro-bind', str(HERE / 'transport.mjs'), '/case.mjs', '--bind', str(output), '/out', '--chdir', '/private']
        env = {**ENV, 'HOME': '/private', 'USERPROFILE': '/private', 'DSH_HOME': '/private/dsh',
               'DSH_AGENTS_HOME': '/private/agents', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
               'CI': 'true', 'TMPDIR': '/tmp', 'TZ': 'UTC', 'CHOKIDAR_USEPOLLING': 'true',
               'DBUS_SESSION_BUS_ADDRESS': 'unix:abstract=transport-no-bus', 'EXPECTED_NET': net}
        for kind in ('CONFIG_HOME', 'STATE_HOME', 'CACHE_HOME', 'DATA_HOME', 'RUNTIME_DIR'):
            env['XDG_' + kind] = '/private/' + kind.lower()
        for name, value in env.items():
            cmd.extend(['--setenv', name, value])
        cmd.extend(['--', '/usr/bin/setpriv', '--no-new-privs', '/host/node_modules/node/bin/node', '/case.mjs', args.mode])
        with subprocess.Popen(cmd, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True) as child:
            for line in child.stdout:
                if line not in ('F095:down\n', 'F095:up\n'):
                    continue
                up = line == 'F095:up\n'
                need(len(trace) == (2 if up else 1), 'unexpected link transition')
                trace.append(link(up))
                child.stdin.write(line)
                child.stdin.flush()
            code = child.wait()
    save(output / 'link.json', {'net': net, 'trace': trace, 'workerExit': code})
    if code:
        return code if code > 0 else 128 - code
    result = json.loads((output / 'transport.json').read_bytes())
    need(len(trace) == 3 and result['status'] == 'PASS' and result['mode'] == args.mode
         and result['disposed'] and result['browserClosed'] and not result['ownerAfterClose'], 'incomplete observation')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', type=Path)
    parser.add_argument('chromium', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('mode', choices=['loopback', 'remote', 'custom'])
    parser.add_argument('--isolated', help=argparse.SUPPRESS)
    args = parser.parse_args()
    host, chrome, output = args.host.resolve(strict=True), args.chromium.resolve(strict=True), args.output.resolve()
    if args.isolated:
        # The outside launcher is the sole writer of this run's boundary.
        proof = json.loads((output / 'boundary.json').read_bytes())
        need(proof['outerNet'] == args.isolated and proof['mode'] == args.mode, 'isolation mismatch')
        return isolated(args, host, chrome, output)
    need(not any(output.is_relative_to(p) for p in (host, chrome.parent, HERE)), 'output overlaps input')
    need(digest(PIN) == PIN_SHA, 'wrong installed Host pins')
    pins = json.loads(PIN.read_bytes())
    files = {**pins['files'], **pins['unready']['files']}
    for name, expected in files.items():
        path = host / name
        need(path.resolve(strict=True) == path and digest(path) == expected, 'installed file mismatch: ' + name)
    need(chrome.name == 'chrome' and digest(chrome) == pins['browserSha256'], 'unexpected Chromium')
    output.mkdir(mode=0o700)
    outer = os.readlink('/proc/self/ns/net')
    save(output / 'boundary.json', {'mode': args.mode, 'outerNet': outer, 'product': pins['unready']['product'],
         'tree': pins['unready']['tree'], 'browserSha256': pins['browserSha256'], 'installed': files,
         'inputs': {name: digest(HERE / name) for name in ('transport.mjs', 'replay.py')}, 'deviceVerdict': None})
    cmd = ['/usr/bin/unshare', '-Urn', '--fork', '/usr/bin/python3', '-IB', str(Path(__file__).resolve()),
           str(host), str(chrome), str(output), args.mode, '--isolated', outer]
    code = subprocess.run(cmd, env=ENV, stdin=subprocess.DEVNULL).returncode
    save(output / 'outer.exit', code)
    return code


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(main())
