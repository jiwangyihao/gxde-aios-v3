"""Run an installed Host in a fresh server-only namespace; never attach to a user browser or profile."""
import argparse
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
NODE = 'node_modules/node/bin/node'
WORKER = 'scripts/gxde-restricted-worker'
MODES = ('available', 'client', 'unavailable', 'upgrade')


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def checksum(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def save(path, data):
    with path.open('x') as output:
        json.dump(data, output, indent=2)
        output.write('\n')


def canonical(path):
    value = Path(path)
    need(value.is_absolute() and value.resolve(strict=True) == value, 'canonical-runtime-path-required')
    return value


def browser_binary(directory):
    if directory is None:
        return None
    directory = canonical(directory)
    need(directory.is_dir(), 'browser-directory-required')
    candidates = [directory / name for name in ('chrome', 'headless_shell', 'chrome-headless-shell') if (directory / name).is_file()]
    need(len(candidates) == 1, 'one-stock-browser-executable-required')
    executable = canonical(candidates[0])
    need(executable.parent == directory and os.access(executable, os.X_OK), 'browser-executable-required')
    with executable.open('rb') as binary:
        need(binary.read(4) == b'\x7fELF', 'native-browser-required')
    return executable


def mounts():
    result = {}
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields, fs = line.split(' - ', 1)
        parts = fields.split()
        mount = parts[4]
        for encoded, decoded in (('\\040', ' '), ('\\011', '\t'), ('\\012', '\n'), ('\\134', '\\')):
            mount = mount.replace(encoded, decoded)
        result[Path(mount)] = (parts[5].split(','), fs.split()[0])
    return result


def deny_new_filters():
    # Only further restrict this private process and its own descendants; never replace product results.
    class Insn(ctypes.Structure):
        _fields_ = [('code', ctypes.c_ushort), ('jt', ctypes.c_ubyte), ('jf', ctypes.c_ubyte), ('k', ctypes.c_uint32)]

    class Program(ctypes.Structure):
        _fields_ = [('len', ctypes.c_ushort), ('filter', ctypes.POINTER(Insn))]

    need(os.uname().machine == 'x86_64', 'x64-negative-control')
    # x86-64 seccomp(317), or prctl(157, PR_SET_SECCOMP=22).
    rows = (Insn * 10)(Insn(0x20, 0, 0, 4), Insn(0x15, 1, 0, 0xc000003e), Insn(6, 0, 0, 0x80000000),
                       Insn(0x20, 0, 0, 0), Insn(0x15, 3, 0, 317), Insn(0x15, 0, 3, 157), Insn(0x20, 0, 0, 16),
                       Insn(0x15, 0, 1, 22), Insn(6, 0, 0, 0x50000 | errno.EPERM), Insn(6, 0, 0, 0x7fff0000))
    libc = ctypes.CDLL(None, use_errno=True)
    program = Program(len(rows), rows)
    need(libc.prctl(22, 2, ctypes.byref(program), 0, 0) == 0, 'install-private-negative-control')
    need(libc.prctl(22, 2, ctypes.byref(program), 0, 0) == -1 and ctypes.get_errno() == errno.EPERM, 'nested-filter-not-refused')


def inside(args):
    host, output, home = map(canonical, (args.host_root, args.output_dir, args.home_dir))
    previous = canonical(args.previous_host) if args.previous_host else None
    browser = browser_binary(args.browser_dir)
    mode = args.mode
    need((mode == 'upgrade') == (previous is not None), 'upgrade-requires-explicit-previous-installation')
    need(mode != 'client' or browser is not None, 'client-requires-browser-dir')
    need(os.getuid() == os.getgid() == os.geteuid() == os.getegid() == 1000, 'requires-private-unprivileged-user')
    need(home.parent == output and Path.cwd() == home and os.environ.get('HOME') == str(home)
         and os.environ.get('DSH_HOME') == str(home / 'dsh'), 'private-cwd-inputs')
    for path in (home, output):
        info = path.lstat()
        need(path.is_dir() and info.st_uid == 1000 and info.st_mode & 0o777 == 0o700, 'private-result-directory')
    need(not list(home.iterdir()) and {path.name for path in output.iterdir()} <= {'home', 'launcher.log', 'native.private.log'}, 'nonempty-profile-or-outputs')
    need(not any(os.getenv(key) for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'SSH_AUTH_SOCK', 'LD_PRELOAD', 'NODE_OPTIONS'))
         and not any(key.lower().endswith(('_proxy', '_api_key', '_access_token')) for key in os.environ), 'ambient-user-input')
    namespaces = {key: os.readlink('/proc/self/ns/' + key) for key in ('net', 'pid', 'mnt')}
    for key, value in namespaces.items():
        outer = os.environ.get('F107_OUTER_' + key.upper(), '')
        need(outer.startswith(key + ':[') and outer.endswith(']') and outer[len(key) + 2:-1].isdigit() and outer != value, 'shared-' + key)
    need(namespaces['pid'] == os.readlink('/proc/1/ns/pid') and {name for _, name in socket.if_nameindex()} == {'lo'}
         and len(Path('/proc/net/route').read_text().splitlines()) == 1
         and all(line.split()[-1] == 'lo' for line in Path('/proc/net/ipv6_route').read_text().splitlines()), 'private-proc-and-loopback')
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
    need(status['NoNewPrivs'].strip() == '1' and all(int(status['Cap' + key], 16) == 0 for key in ('Bnd', 'Inh', 'Prm', 'Eff', 'Amb')), 'privilege-boundary')
    mounted = mounts()
    inputs = [host, HERE, Path('/usr')]
    if previous:
        inputs.append(previous)
    if browser:
        inputs.append(browser.parent)
    for path in inputs:
        covering = max((mount for mount in mounted if path.is_relative_to(mount)), key=lambda mount: len(mount.parts))
        need('ro' in mounted[covering][0] and all('ro' in value[0] for mount, value in mounted.items() if mount.is_relative_to(path)), 'inputs-not-read-only')
    need(mounted[output][0].count('rw') == 1 and mounted[Path('/tmp')][1] == mounted[Path('/run')][1] == 'tmpfs', 'private-scratch')
    need(not any(str(path).startswith(('/run/', '/tmp/')) and not any(path.is_relative_to(root) for root in [*inputs, output])
                 for path in mounted), 'host-services-exposed')
    manifest = json.loads((host / 'gxde-host-runtime.json').read_bytes())
    binding = manifest.get('restrictedCommands', {})
    need(manifest['platform'] == 'linux' and manifest['arch'] == 'x64' and manifest['node'] == NODE
         and manifest['versions']['node'] == '24.12.0', 'installed-host-identity')
    need(binding.get('format') == 'gxde.restricted-command.v1' and binding.get('worker') == WORKER
         and checksum(host / WORKER) == binding.get('workerSha256'), 'packaged-worker-identity')
    if previous:
        # Optional historical input only: the actual original Host creates the legacy registry.
        pins = {'gxde-host-runtime.json': 'ef19865cc06c49d9ef6de0f9026fce0b3f23d5f8e616027ebd536f220507c6f6',
                'scripts/restricted-manager.mjs': '88cdbecf370838d7ca1f073ef23c3bafc33b6f0dbc72b2098c58219e9523c7f4',
                'scripts/restricted-runtime.mjs': '4825db1ef11f10d413b38e91ad22245dd60f4ab28965fbfde79bfe392395b459',
                'scripts/start-host.mjs': '7586e45aaf421c4e49c23c0d367d5a2bd28bb731afc1105abc9bde23a12c14e1',
                WORKER: '6aac5cb0e90c3b7e0f227ac41f1381b9339d652c03ed7d48cb77caf1627c2be8',
                NODE: '16143bdaa79716e871d3d9b2f50ce680bca293eba7f0c3fc1d004ed2258fc839'}
        need(all(checksum(previous / path) == value for path, value in pins.items()), 'wrong-previous-build')
        need(pins[WORKER] != binding['workerSha256'], 'upgrade-requires-different-worker-image')
    if mode == 'unavailable':
        deny_new_filters()
    evidence = {'row': 'F107', 'private': True, 'mode': mode, 'uid': 1000, 'ns': namespaces, 'interfaces': ['lo'], 'freshHome': True,
                'workerSha256': binding['workerSha256'], 'nodeSha256': checksum(host / NODE), 'hostManifestSha256': checksum(host / 'gxde-host-runtime.json'),
                'installed': {name: checksum(host / 'scripts' / name) for name in ('start-host.mjs', 'restricted-control.mjs', 'restricted-manager.mjs', 'restricted-runtime.mjs')},
                'physicalVerdict': None, 'newFilterInstallationRefusedByKernel': mode == 'unavailable',
                'privateShmFixture': mounted.get(Path('/dev/shm'), (None, None))[1] == 'tmpfs',
                'layout': {'hostRoot': str(host), 'outputDir': str(output), 'homeDir': str(home), 'configPath': str(home / 'offline.patch.json'),
                           'previousHostRoot': str(previous) if previous else None, 'browserExecutable': str(browser) if browser else None}}
    if previous:
        evidence['previousWorkerSha256'] = pins[WORKER]
    if browser:
        evidence['browserSha256'] = checksum(browser)
    save(output / 'boundary.json', evidence)
    env = dict(HOME=str(home), USERPROFILE=str(home), PATH=str((host / NODE).parent) + ':/usr/bin:/bin',
               LANG='C.UTF-8', LC_ALL='C.UTF-8', TZ='UTC', DSH_PERMISSION_MODE='read-only', DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true')
    rc = sp.run([str(host / NODE), str(HERE / 'verify.mjs'), '--boundary', str(output / 'boundary.json')], cwd=home, env=env,
                stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=210).returncode
    save(output / 'native.exit', rc)
    if rc:
        return rc if rc > 0 else 128 - rc
    result = json.loads((output / 'observations.json').read_bytes())
    need(result.get('row') == 'F107' and result.get('mode') == mode and result.get('passed') is True, 'incomplete-role-report')
    return 0


def server(args):
    need((args.mode == 'upgrade') == (args.previous_host is not None), 'upgrade-requires-explicit-previous-installation')
    host = Path(args.host).resolve(strict=True)
    output = Path(args.output).resolve()
    previous = Path(args.previous_host).resolve(strict=True) if args.previous_host else None
    browser_dir = Path(args.browser_dir).resolve(strict=True) if args.browser_dir else None
    browser = browser_binary(browser_dir)
    need(args.mode != 'client' or browser is not None, 'client-requires-browser-dir')
    inputs = [host, HERE, *([previous] if previous else []), *([browser_dir] if browser_dir else [])]
    need(all(path.is_dir() and not output.is_relative_to(path) and not path.is_relative_to(output) for path in inputs), 'output-overlaps-input')
    output.mkdir(mode=0o700)
    home = output / 'home'
    home.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='f107-private-system-') as scratch:
        scratch = Path(scratch)
        need(not any(character in str(home) for character in ':\n\r'), 'private-home-passwd-field')
        (scratch / 'passwd').write_text('qa:x:1000:1000::' + str(home) + ':/bin/sh\n')
        (scratch / 'group').write_text('qa:x:1000:\n')
        command = ['/usr/bin/timeout', '-k', '5s', '225s', '/usr/bin/bwrap', '--unshare-all', '--unshare-user', '--uid', '1000', '--gid', '1000',
                   '--cap-drop', 'ALL', '--die-with-parent', '--new-session', '--clearenv', '--ro-bind', '/usr', '/usr',
                   '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
                   '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/dev/shm', '--dir', '/etc',
                   '--ro-bind', str(scratch / 'passwd'), '/etc/passwd', '--ro-bind', str(scratch / 'group'), '/etc/group',
                   '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind-try', '/etc/fonts', '/etc/fonts']
        # Preserve the caller's real canonical layout; no hidden aliases for input or output paths.
        for path in inputs:
            command += ['--ro-bind', str(path), str(path)]
        command += ['--bind', str(output), str(output), '--chdir', str(home), '--setenv', 'HOME', str(home),
                    '--setenv', 'DSH_HOME', str(home / 'dsh'), '--setenv', 'PATH', '/usr/bin:/bin']
        for key in ('net', 'pid', 'mnt'):
            command += ['--setenv', 'F107_OUTER_' + key.upper(), os.readlink('/proc/self/ns/' + key)]
        command += ['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-IB', str(HERE / 'replay.py'), 'inside', args.mode,
                    '--host-root', str(host), '--output-dir', str(output), '--home-dir', str(home)]
        if previous:
            command += ['--previous-host', str(previous)]
        if browser_dir:
            command += ['--browser-dir', str(browser_dir)]
        rc = sp.run(command, env={'PATH': '/usr/bin:/bin'}, stdin=sp.DEVNULL).returncode
    save(output / 'outer.exit', rc)
    return rc


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    profiles = parser.add_subparsers(dest='sub', required=True)
    outer = profiles.add_parser('server')
    outer.add_argument('host')
    outer.add_argument('output', help='New exclusive output directory, never reused between modes')
    inner = profiles.add_parser('inside', help='Use only in an already isolated executor with the same validated layout contract')
    for flag in ('host-root', 'output-dir', 'home-dir'):
        inner.add_argument('--' + flag, required=True)
    for profile in (outer, inner):
        profile.add_argument('mode', choices=MODES, nargs='?', default='available')
        profile.add_argument('--previous-host', help='Optional known-hash original installation, required only for upgrade')
        profile.add_argument('--browser-dir', help='Read-only stock Chromium directory; required for client, never a user profile')
    args = parser.parse_args()
    try:
        return inside(args) if args.sub == 'inside' else server(args)
    except (OSError, KeyError, ValueError, sp.TimeoutExpired) as error:
        print('F107 role refused: ' + (str(error) if type(error) is ValueError else type(error).__name__), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
