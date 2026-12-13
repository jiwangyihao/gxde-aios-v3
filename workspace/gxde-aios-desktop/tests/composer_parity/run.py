#!/usr/bin/env python3
"""Installed --chat composer parity on a disposable X11 seat and real local DSH."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def inside(driver):
    profile = Path('/mnt/profile')
    assert not list(profile.iterdir()), 'A virgin profile is required'
    for name in ('home', 'dsh', 'agents', 'config', 'data', 'cache', 'state', 'run', 'f014', 'locale'):
        (profile / name).mkdir(mode=0o700)
    Path('/mnt/tmp').mkdir(mode=0o700)
    sp.run(['localedef', '--no-archive', '-i', 'zh_CN', '-f', 'UTF-8', '/mnt/profile/locale/zh_CN.UTF-8'],
           check=True, timeout=30)
    env = dict(os.environ, LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', LANGUAGE='zh_CN:zh',
               LOCPATH='/mnt/profile/locale')
    command = ['xvfb-run', '-a', '-e', '/mnt/evidence/xvfb.stderr', '-s',
               '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset', 'dbus-run-session', '--',
               '/usr/bin/python3', '-B', str(HERE / driver)]
    return sp.call(command, env=env)


def main():
    os.umask(0o077)
    drivers = {'--offline-home': 'offline_home.py', '--cross-session': 'cross_session.py'}
    if sys.argv[1:] == ['--inside']:
        return inside('seat.py')
    if len(sys.argv) == 3 and sys.argv[1] == '--inside':
        return inside(drivers[sys.argv[2]])
    parser = argparse.ArgumentParser(description=__doc__)
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument('--offline-home', action='store_true', help='Offline empty/filled drafts and same-session reconnect')
    cases.add_argument('--cross-session', action='store_true', help='Lost admission, refollow, second session and cold history')
    for name in ('rootfs', 'sdk', 'runtime', 'install', 'work', 'artifacts'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    app = args.install / 'usr/bin/gxde-aios-desktop'
    assert app.is_file() and os.access(app, os.X_OK), 'Supply an already installed candidate; this runner never builds'
    out = args.artifacts.resolve(); out.mkdir(parents=True, exist_ok=False)
    work = args.work.resolve(); work.mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix='composer-', dir=work))
    command = ['bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--cap-drop', 'ALL', '--clearenv']
    rootfs = args.rootfs.resolve(strict=True)
    if rootfs == Path('/'):
        for folder in ('/usr', '/bin', '/sbin', '/lib', '/lib64'):
            path = Path(folder)
            if path.is_symlink(): command += ['--symlink', os.readlink(path), folder]
            elif path.is_dir(): command += ['--ro-bind', folder, folder]
        command += ['--dir', '/etc']
        for path in ('/etc/ld.so.cache','/etc/fonts','/etc/X11','/etc/dbus-1','/etc/passwd','/etc/group','/etc/localtime'):
            if Path(path).exists(): command += ['--ro-bind', str(Path(path).resolve()), path]
        # xvfb-run uses awk for terminal width. Keep the private /etc otherwise minimal.
        if Path('/etc/alternatives/awk').is_symlink():
            command += ['--dir', '/etc/alternatives', '--symlink', os.readlink('/etc/alternatives/awk'), '/etc/alternatives/awk']
    elif args.cross_session:
        # Keep / writable only in the namespace for the stock mux observer's /runtime alias.
        for name in ('usr', 'bin', 'sbin', 'lib', 'lib64', 'etc', 'var'):
            path = rootfs / name
            if path.is_symlink(): command += ['--symlink', os.readlink(path), '/' + name]
            elif path.is_dir(): command += ['--ro-bind', str(path), '/' + name]
    else:
        command += ['--ro-bind', str(rootfs), '/']
    command += ['--dev', '/dev', '--proc', '/proc', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/mnt']
    for source, name in ((HERE.parents[2], 'source'), (args.install, 'install'),
                         (args.runtime, 'runtime'), (args.sdk, 'sdk')):
        command += ['--ro-bind', str(source.resolve(strict=True)), '/mnt/' + name]
    if args.cross_session:
        command += ['--symlink', '/mnt/runtime', '/runtime', '--setenv', 'F010_CROSS_SESSION', '1']
    command += ['--bind', str(profile), '/mnt/profile', '--bind', str(out), '/mnt/evidence',
                '--chdir', '/mnt/profile']
    env = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'HOME': '/mnt/profile/home', 'M9_TEST_HOME': '/mnt/profile/home', 'USERPROFILE': '/mnt/profile/home',
           'DSH_HOME': '/mnt/profile/dsh', 'DSH_AGENTS_HOME': '/mnt/profile/agents', 'M9_LANE': '/mnt',
           'F014_STATE': '/mnt/profile/f014', 'F014_CASE': 'exit',
           'GXDE_DSH_NODE': '/mnt/runtime/node_modules/node/bin/node',
           'GXDE_DSH_CLI': '/mnt/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/no-system-bus', 'TMPDIR': '/mnt/tmp',
           'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_SCALE_FACTOR': '1',
           'QT_AUTO_SCREEN_SCALE_FACTOR': '0', 'QT_ACCESSIBILITY': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1',
           'QML_IMPORT_PATH': '/mnt/sdk/lib/qt6/qml', 'LD_LIBRARY_PATH': '/mnt/sdk/lib', 'GTK_USE_PORTAL': '0',
           'PYTHONDONTWRITEBYTECODE': '1', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
           'NO_PROXY': '127.0.0.1,localhost'}
    for key, name in (('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'), ('XDG_STATE_HOME', 'state'),
                      ('XDG_CACHE_HOME', 'cache'), ('XDG_RUNTIME_DIR', 'run')):
        env[key] = '/mnt/profile/' + name
    for ns in ('net', 'mnt', 'pid'):
        env['F014_OUTER_' + ns.upper()] = os.readlink('/proc/self/ns/' + ns)
    for key, value in env.items():
        command += ['--setenv', key, value]
    command += ['--', '/usr/bin/python3', '-B', '/mnt/source/gxde-aios-desktop/tests/composer_parity/run.py', '--inside']
    if args.offline_home: command.append('--offline-home')
    if args.cross_session: command.append('--cross-session')
    with app.open('rb') as stream:
        binary_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    provenance = {'installed': str(app.resolve()), 'installedSha256': binary_hash,
                  'sources': {}, 'argv': command, 'profile': str(profile)}
    for path in [*HERE.glob('*.py'), HERE / 'host.mjs', HERE.parent / 'window_turn/observer.mjs',
                 HERE.parent / 'window_turn/ui.py', HERE.parent / 'window_turn/desktop.py',
                 HERE.parent / 'attachments/desktop.py']:
        provenance['sources'][str(path.relative_to(HERE.parents[1]))] = hashlib.sha256(path.read_bytes()).hexdigest()
    if args.cross_session:
        for path in (HERE / 'cross_session.mjs', HERE.parent / 'session_accounting/reconnect-host.mjs'):
            provenance['sources'][str(path.relative_to(HERE.parents[1]))] = hashlib.sha256(path.read_bytes()).hexdigest()
        for name, path in [('runtime', args.runtime / 'gxde-host-runtime.json'),
                           ('sdk', args.sdk / 'share/gxtk7/sdk-manifest.json')]:
            provenance[name + 'Sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    save(out / 'provenance.json', provenance)
    with (out / 'launcher.stdout').open('wb') as stdout, (out / 'launcher.stderr').open('wb') as stderr:
        code = sp.call(command, stdout=stdout, stderr=stderr)
    save(out / 'exit.json', {'exit': code, 'profile': str(profile)})
    print(json.dumps({'exit': code, 'evidence': str(out)}, ensure_ascii=False))
    return code


if __name__ == '__main__':
    sys.exit(main())
