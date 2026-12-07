#!/usr/bin/env python3
"""Run parity_core_stock against a read-only prepared stock runtime, without a GUI.

After integration/build:
  python3 -B tests/parity_core_stock.py --fixture <build>/tests/parity_core_stock \
    --runtime <prepared-runtime> --artifacts <private-evidence-directory>

Requires Linux user/mount/network/PID namespaces, unshare, mount, ip, Python 3,
Qt's fixture dependencies and the complete official prepared runtime. The runner
creates a fresh evidence subdirectory; it never overwrites retained evidence.
Optional --library-path directories provide the fixture's explicit Qt/library
search path. No inherited HOME, credentials, proxy, desktop or session bus survives.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

ROOT = Path('/tmp/g/parity-core')
DIRECTORIES = ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
               'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR')
# The same native offline rows as the distribution witness. No permissions or
# provider responses are supplied; model calls and external networking are absent.
DISABLED = ('session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
            'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
            'desktop-product-telemetry', 'product-analytics', 'directory-picker', 'open-in-app')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def write_json(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')


def runtime_file(runtime, relative):
    require(isinstance(relative, str) and relative and not Path(relative).is_absolute()
            and '..' not in Path(relative).parts, 'Invalid prepared runtime file entry')
    result = (runtime / relative).resolve(strict=True)
    require(result.is_relative_to(runtime) and result.is_file(), 'Runtime file escapes its prepared root')
    return result


def worker(args):
    # Close inherited bind-source descriptors before any stock Host is launched.
    for descriptor in os.environ.pop('GXDE_PARITY_CORE_FDS').split(','):
        os.close(int(descriptor))
    require(Path.cwd() == ROOT and ROOT.resolve() == ROOT, 'Private working root required')
    require(ROOT.stat().st_mode & 0o077 == 0, 'Owner-only private root required')
    for name in ('net', 'mnt', 'pid'):
        require(os.readlink('/proc/self/ns/' + name) != os.environ['GXDE_PARITY_CORE_OUTER_' + name.upper()],
                'Private namespace is missing: ' + name)
    require({name for _, name in socket.if_nameindex()} == {'lo'}, 'Only owned loopback may be present')
    for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'DBUS_SYSTEM_BUS_ADDRESS',
                'AT_SPI_BUS_ADDRESS', 'XAUTHORITY', 'NODE_OPTIONS', 'NODE_PATH', 'HTTP_PROXY', 'HTTPS_PROXY'):
        require(key not in os.environ, 'Ambient session setting must not reach the fixture: ' + key)
    runtime = ROOT / 'runtime'
    manifest = json.loads((runtime / 'gxde-host-runtime.json').read_text(encoding='utf-8'))
    require(manifest.get('schemaVersion') == 1 and manifest.get('platform') == 'linux', 'Linux runtime required')
    require(manifest.get('entry') == 'scripts/start-host.mjs', 'Production start-host recipe required')
    package = json.loads((runtime / 'node_modules/@deepseek-ai/dsh/package.json').read_text(encoding='utf-8'))
    require(package.get('version') == '0.2.2-rc.1', 'This witness requires the assigned official DSH version')
    node = runtime_file(runtime, manifest['node'])
    entry = runtime_file(runtime, manifest['entry'])
    require(os.access(node, os.X_OK), 'Prepared Node must be executable')
    environment = dict(os.environ)
    for owner in ('managed', 'external'):
        profile = ROOT / owner
        profile.mkdir(mode=0o700)
        for key in DIRECTORIES:
            directory = profile / key
            directory.mkdir(mode=0o700)
            if owner == 'managed':
                environment[key] = str(directory)
        overlay = [{'id': row, 'disabled': True} for row in DISABLED]
        overlay += [{'id': 'web-runtime', 'config': {'openBrowser': False, 'surfaceContext': False}},
                    {'id': 'session-controller', 'config': {'nativeOpen': False}}]
        # The native home overlay is loaded by the unchanged production CLI.
        # Its readiness URL must still be emitted to OwnedEngine's private pipe.
        write_json(profile / 'DSH_HOME/cordis.patch.yml', overlay)
    environment.update(GXDE_PARITY_CORE_ISOLATED='1', GXDE_PARITY_CORE_NODE=str(node),
                       GXDE_PARITY_CORE_ENTRY=str(entry), GXDE_DSH_NODE=str(node), GXDE_DSH_CLI=str(entry))
    exit_code = 2
    with (ROOT / 'evidence/qt-test.txt').open('xb') as log:
        try:
            result = subprocess.run([str(ROOT / 'parity_core_stock')], env=environment,
                                    cwd=ROOT / 'managed', stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT, timeout=95)
            exit_code = result.returncode
        except subprocess.TimeoutExpired:
            log.write(b'\nHeadless stock-Host fixture exceeded its bounded deadline.\n')
    receipt = ROOT / 'evidence/core.json'
    passed = exit_code == 0 and receipt.is_file() and json.loads(receipt.read_text())['status'] == 'passed'
    write_json(ROOT / 'evidence/run.json', {
        'status': 'passed' if passed else 'failed', 'fixtureExitCode': exit_code,
        'officialDshVersion': package['version'], 'recipe': manifest['entry'],
        'runtimeAccess': 'read-only bind mount', 'network': 'private namespace; dynamic loopback only',
        'profiles': 'two fresh synthetic HOME/DSH_HOME/DSH_AGENTS_HOME/XDG/TMPDIR trees',
        'guiUsed': False, 'credentialsInherited': False, 'inferenceRequested': False,
    })
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', type=Path)
    parser.add_argument('--runtime', type=Path)
    parser.add_argument('--artifacts', type=Path)
    parser.add_argument('--library-path', type=Path, action='append', default=[])
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    require(sys.platform == 'linux', 'This isolated witness is Linux-only')
    if args.worker:
        return worker(args)
    require(args.fixture and args.runtime and args.artifacts, '--fixture, --runtime and --artifacts are required')
    fixture = args.fixture.resolve(strict=True)
    runtime = args.runtime.resolve(strict=True)
    require(fixture.is_file() and os.access(fixture, os.X_OK), 'Built QCoreApplication fixture required')
    with fixture.open('rb') as stream:
        require(stream.read(4) == b'\x7fELF', 'Fixture must be the built ELF executable')
    require(runtime.is_dir() and (runtime / 'gxde-host-runtime.json').is_file(), 'Complete prepared runtime required')
    for command in ('unshare', 'mount', 'ip', 'sh'):
        require(shutil.which(command), 'Missing isolation prerequisite: ' + command)
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix='core-', dir=args.artifacts.resolve()))
    environment = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
                   'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'NO_COLOR': '1'}
    for name in ('net', 'mnt', 'pid'):
        environment['GXDE_PARITY_CORE_OUTER_' + name.upper()] = os.readlink('/proc/self/ns/' + name)
    fds = []

    def keep(path, directory=False):
        fd = os.open(path, os.O_RDONLY | (os.O_DIRECTORY if directory else 0))
        fds.append(fd)
        return fd

    try:
        runtime_fd, fixture_fd = keep(runtime, True), keep(fixture)
        script_fd, evidence_fd = keep(Path(__file__).resolve()), keep(evidence, True)
        shell = [
            'mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp',
            'ip link set lo up',
            'mkdir -m 700 /tmp/g /tmp/g/parity-core /tmp/g/parity-core/runtime /tmp/g/parity-core/evidence',
            f'mount --bind /proc/self/fd/{runtime_fd} {ROOT}/runtime',
            f'mount -o remount,bind,ro {ROOT}/runtime',
            f'mount --bind /proc/self/fd/{evidence_fd} {ROOT}/evidence',
            f'cp /proc/self/fd/{fixture_fd} {ROOT}/parity_core_stock',
            f'chmod 700 {ROOT}/parity_core_stock',
            f'cp /proc/self/fd/{script_fd} {ROOT}/parity_core_stock.py',
        ]
        libraries = []
        for index, path in enumerate(args.library_path):
            fd = keep(path.resolve(strict=True), True)
            target = f'{ROOT}/library-{index}'
            shell += [f'mkdir -m 700 {target}', f'mount --bind /proc/self/fd/{fd} {target}',
                      f'mount -o remount,bind,ro {target}']
            libraries.append(target)
        if libraries:
            environment['LD_LIBRARY_PATH'] = ':'.join(libraries)
        environment['GXDE_PARITY_CORE_FDS'] = ','.join(map(str, fds))
        shell += [f'cd {ROOT}', 'exec "$@"']
        with (evidence / 'isolation.txt').open('xb') as log:
            try:
                result = subprocess.run([
                    'unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private',
                    '--pid', '--fork', '--mount-proc', '--kill-child=KILL',
                    'sh', '-ec', '; '.join(shell), 'parity-core', sys.executable, '-I', '-B',
                    str(ROOT / 'parity_core_stock.py'), '--worker',
                ], env=environment, pass_fds=tuple(fds), stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT, timeout=110)
                exit_code = result.returncode
            except subprocess.TimeoutExpired:
                log.write(b'\nPrivate namespace wrapper exceeded its bounded deadline.\n')
                exit_code = 2
        print('Core lifecycle evidence: ' + str(evidence), flush=True)
        return exit_code
    finally:
        for fd in fds:
            os.close(fd)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print('Core lifecycle preparation failed: ' + str(error), file=sys.stderr)
        raise SystemExit(2)
