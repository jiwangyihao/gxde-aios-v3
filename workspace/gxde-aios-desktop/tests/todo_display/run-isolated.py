#!/usr/bin/env python3
"""Run the installed Todo display journey in one disposable Linux namespace.

Usage: run-isolated.py --runner --build-root BUILD --deps DEPS
                       --xorg-root XORG_PREFIX --artifacts EVIDENCE

BUILD must contain the real Desktop component installation in install/{bin,share}
from cmake --install BUILD/desktop --component Desktop --prefix BUILD/install,
and the matching public Todo/plugin-kit packages in plugins/. DEPS contains the
prepared Node >=24.9 and stock DSH 0.2.2-rc.1 node_modules. XORG_PREFIX contains
usr/lib/xorg/Xorg, its dummy modules, usr/bin/xrandr and private runtime libraries.
No compilation, package installation, executable copying or host display access
is performed here. Locale preparation happens only in the disposable profile.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess as sp
import sys
import sysconfig
import tempfile
import uuid


SOURCE = Path('/mnt/source')
BUILD = Path('/mnt/build')
DEPS = Path('/mnt/deps')
XORG = Path('/mnt/xorg')
PROFILE = Path('/mnt/profile')
EVIDENCE = Path('/mnt/evidence/todo-display')
NAMESPACES = ('user', 'mnt', 'pid', 'net', 'ipc', 'uts')
PRIVATE_DIRS = ('home', 'dsh', 'agents', 'run', 'data', 'config', 'cache', 'state', 'locale', 'f050', 'tmp')
SYSTEM_PATH = '/usr/bin:/usr/sbin:/bin:/sbin'
TOOLS = ('bwrap', 'dbus-run-session', 'dbus-daemon', 'python3', 'localedef', 'ip',
         'openbox', 'xdotool', 'xprop', 'xwininfo', 'xdpyinfo')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def save(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def fingerprint(path, mounted_path):
    with path.open('rb') as stream:
        info = os.fstat(stream.fileno())
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return dict(path=str(path), mountedPath=str(mounted_path), sha256=digest,
                device=info.st_dev, inode=info.st_ino, bytes=info.st_size)


def exit_status(code):
    return code if code >= 0 else 128 - code


def namespace_proof():
    result = {}
    for name in NAMESPACES:
        outer = os.environ.get('TODO_DISPLAY_OUTER_' + name.upper())
        inner = os.readlink('/proc/self/ns/' + name)
        require(outer is not None and outer.startswith(name + ':[') and inner != outer,
                'Missing private ' + name + ' namespace; use --runner')
        result[name] = dict(outer=outer, inner=inner)
    require(Path(__file__).resolve().is_relative_to(SOURCE)
            and os.environ.get('HOME') == str(PROFILE / 'home')
            and os.environ.get('F050_RUN') == str(EVIDENCE), 'Use the isolated mounted launcher')
    return result


def mounts():
    result = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        before, after = line.split(' - ', 1)
        fields, filesystem = before.split(), after.split()
        result.append(dict(path=fields[4], root=fields[3], options=fields[5].split(','),
                           type=filesystem[0], source=filesystem[1]))
    return result


def prepare(args):
    # Validate isolation before writing anything or starting any subprocess.
    namespace_proof()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for name in PRIVATE_DIRS:
        (PROFILE / name).mkdir(mode=0o700)
    uid, gid = os.getuid(), os.getgid()
    Path('/etc/passwd').write_text(f'todo-display:x:{uid}:{gid}:Disposable Todo display:{PROFILE}/home:/bin/sh\n')
    Path('/etc/group').write_text(f'todo-display:x:{gid}:\n')
    Path('/etc/nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files\n')
    Path('/etc/hosts').write_text('127.0.0.1 localhost todo-display\n::1 localhost\n')
    Path('/etc/machine-id').write_text(uuid.uuid4().hex + '\n')
    # Do not bind the host's /etc/dbus-1, passwd, credentials, machine ID or
    # resolver. dbus-run-session uses the installed /usr/share session policy.
    interfaces = json.loads(sp.check_output(['ip', '-j', 'link'], text=True, timeout=5))
    require(len(interfaces) == 1 and interfaces[0]['ifname'] == 'lo' and 'UP' in interfaces[0]['flags'],
            'Bubblewrap must provide an enabled private loopback and no other network interface')
    locale_argv = ['localedef', '--no-archive', '-i', 'zh_CN', '-f', 'UTF-8', str(PROFILE / 'locale/zh_CN.UTF-8')]
    code = sp.run(locale_argv, timeout=30).returncode
    save(EVIDENCE / 'preparation.json', dict(localeCommand=locale_argv, localeExit=code, interfaces=interfaces))
    if code != 0:
        return code
    os.environ.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
    argv = ['dbus-run-session', '--', '/usr/bin/python3', '-B', str(Path(__file__).resolve()),
            '--inside', 'session', '--build-root', str(BUILD), '--deps', str(DEPS),
            '--xorg-root', str(XORG), '--artifacts', str(EVIDENCE)]
    os.execvpe(argv[0], argv, os.environ)


def session(args):
    namespaces = namespace_proof()
    require((args.build_root, args.deps, args.xorg_root, args.artifacts) == (BUILD, DEPS, XORG, EVIDENCE),
            'Inside arguments must select the mounted inputs')
    records = mounts()
    by_path = {row['path']: row for row in records}
    for path in (SOURCE, BUILD, DEPS, XORG):
        require(str(path) in by_path and 'ro' in by_path[str(path)]['options'], 'Input mount is not read-only: ' + str(path))
    for path in (PROFILE, Path('/tmp'), Path('/run'), Path('/dev/shm')):
        require(by_path.get(str(path), {}).get('type') == 'tmpfs', 'Missing private tmpfs: ' + str(path))
    require(by_path.get('/proc', {}).get('type') == 'proc', 'Missing private proc mount')
    require(not Path('/run/dbus/system_bus_socket').exists(), 'A system D-Bus socket entered the namespace')
    require(not any(os.environ.get(key) for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'AT_SPI_BUS_ADDRESS',
            'GXDE_DSH_LAUNCH_URL', 'SSH_AUTH_SOCK', 'NODE_OPTIONS', 'NODE_PATH', 'LD_PRELOAD',
            'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy')),
            'A host display, capability, injection or proxy environment entered the namespace')
    for name in PRIVATE_DIRS:
        path = PROFILE / name
        require(path.resolve(strict=True) == path and path.stat().st_mode & 0o077 == 0,
                'Private profile directory is not owner-only: ' + str(path))
    address = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
    require(address.startswith('unix:path=/tmp/') or address.startswith('unix:path=' + str(PROFILE / 'run') + '/'),
            'dbus-run-session did not create a private session socket')
    interfaces = json.loads(sp.check_output(['ip', '-j', 'link'], text=True, timeout=5))
    require({row['ifname'] for row in interfaces} == {'lo'}, 'Private network is not loopback-only')
    invocation = json.loads((EVIDENCE / 'invocation.json').read_text())
    installed = next(row for row in invocation['inputs'] if row['mountedPath'] == str(BUILD / 'install/bin/gxde-aios-desktop'))
    actual = fingerprint(BUILD / 'install/bin/gxde-aios-desktop', BUILD / 'install/bin/gxde-aios-desktop')
    require(all(actual[key] == installed[key] for key in ('sha256', 'device', 'inode', 'bytes')),
            'Installed Desktop changed between input capture and namespace entry')
    save(EVIDENCE / 'isolation.json', dict(namespaces=namespaces, mounts=records, interfaces=interfaces,
         profile=str(PROFILE), privateDirectoryMode='0700', uid=os.getuid(), gid=os.getgid(), pid=os.getpid(),
         systemBusAddress=os.environ['DBUS_SYSTEM_BUS_ADDRESS'], sessionBusAddress=address,
         installedDesktop=actual, sourceRoot=str(SOURCE), buildRoot=str(BUILD), deps=str(DEPS), xorgRoot=str(XORG),
         sharedJourneyProcess=True, displayOwner='journey.py starts and attests private dummy Xorg'))
    worker = [sys.executable, '-B', str(Path(__file__).with_name('journey.py')), '--worker',
              '--build-root', str(BUILD), '--deps', str(DEPS), '--artifacts', str(EVIDENCE)]
    code = sp.run(worker, stdin=sp.DEVNULL).returncode
    save(EVIDENCE / 'journey-exit.json', dict(command=worker, returncode=code, exitStatus=exit_status(code)))
    return code


def inputs(source, build, deps, xorg):
    triplet = sysconfig.get_config_var('MULTIARCH')
    require(isinstance(triplet, str) and triplet, 'The private Xorg library prefix requires a Linux multiarch triplet')
    fixed = [
        (build / 'install/bin/gxde-aios-desktop', BUILD / 'install/bin/gxde-aios-desktop'),
        (build / 'desktop/gxde-aios-desktop', BUILD / 'desktop/gxde-aios-desktop'),
        (build / 'plugins/package.json', BUILD / 'plugins/package.json'),
        (build / 'plugins/packages/todo/dist/index.js', BUILD / 'plugins/packages/todo/dist/index.js'),
        (build / 'plugins/packages/todo/package.json', BUILD / 'plugins/packages/todo/package.json'),
        (build / 'plugins/packages/todo/cordis.patch.yml', BUILD / 'plugins/packages/todo/cordis.patch.yml'),
        (deps / 'node_modules/node/bin/node', DEPS / 'node_modules/node/bin/node'),
        (deps / 'node_modules/node/package.json', DEPS / 'node_modules/node/package.json'),
        (deps / 'node_modules/@deepseek-ai/dsh/package.json', DEPS / 'node_modules/@deepseek-ai/dsh/package.json'),
        (xorg / 'usr/lib/xorg/Xorg', XORG / 'usr/lib/xorg/Xorg'),
        (xorg / 'usr/bin/xrandr', XORG / 'usr/bin/xrandr'),
        (xorg / 'usr/lib/xorg/modules/drivers/dummy_drv.so', XORG / 'usr/lib/xorg/modules/drivers/dummy_drv.so'),
    ]
    for name in ('run-isolated.py', 'authority.py', 'journey.py'):
        rel = Path('gxde-aios-desktop/tests/todo_display') / name
        fixed.append((source / rel, SOURCE / rel))
    for rel in ('gxde-aios-desktop/tests/todo_authority/host.mjs',
                'gxde-aios-desktop/tests/d1/geometry_output_server.py', 'gxde-aios-desktop/tests/d1/geometry_dummy.conf',
                'gxde-aios-plugins/packages/todo/package.json', 'gxde-aios-plugins/packages/todo/cordis.patch.yml'):
        fixed.append((source / rel, SOURCE / rel))
    for path, _ in fixed:
        require(path.is_file(), 'Missing prepared input: ' + str(path))
    for path, root in ((build / 'install/bin/gxde-aios-desktop', build),
                       (build / 'desktop/gxde-aios-desktop', build),
                       (deps / 'node_modules/node/bin/node', deps),
                       (xorg / 'usr/lib/xorg/Xorg', xorg), (xorg / 'usr/bin/xrandr', xorg)):
        require(path.resolve(strict=True).is_relative_to(root) and os.access(path, os.X_OK),
                'Use an executable within its designated private payload: ' + str(path))
        with path.open('rb') as stream:
            require(stream.read(4) == b'\x7fELF', 'Expected the real ELF, not a wrapper or copied launcher: ' + str(path))
    manifest = json.loads((deps / 'node_modules/@deepseek-ai/dsh/package.json').read_text())
    require(manifest.get('version') == '0.2.2-rc.1', 'The stock authority requires prepared DSH 0.2.2-rc.1')
    kit = build / 'plugins/packages/plugin-kit/dist'
    require(kit.is_dir() and any(kit.glob('*.js')), 'Prepare the matching public plugin-kit dist under BUILD/plugins')
    for path in sorted(kit.rglob('*.js')):
        fixed.append((path, BUILD / path.relative_to(build)))
    applications = build / 'install/share/applications'
    require(applications.is_dir() and any(applications.glob('*.desktop')),
            'Install the actual Desktop component under BUILD/install before running')
    for path in sorted(applications.glob('*.desktop')):
        fixed.append((path, BUILD / path.relative_to(build)))
    libdir = xorg / 'usr/lib' / triplet
    require(libdir.is_dir(), 'Missing private Xorg libraries: ' + str(libdir))
    for path in sorted(libdir.iterdir()):
        if path.is_file() and not path.is_symlink():
            fixed.append((path, XORG / path.relative_to(xorg)))
    return [fingerprint(path, mounted) for path, mounted in fixed], triplet


def runner(args):
    source = Path(__file__).resolve().parents[3]
    build, deps, xorg = (path.resolve(strict=True) for path in (args.build_root, args.deps, args.xorg_root))
    require(all(path.is_dir() for path in (build, deps, xorg)), 'Build, dependencies and Xorg roots must be directories')
    require(not build.is_relative_to(source), 'Use a build root outside the registered source workspace')
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    artifacts = args.artifacts.resolve(strict=True)
    require(not any(artifacts.is_relative_to(path) for path in (source, build, deps, xorg)),
            'Keep evidence separate from read-only source and dependency payloads')
    tools = {}
    for name in TOOLS:
        tools[name] = shutil.which(name, path=SYSTEM_PATH)
        require(tools[name] is not None, 'Missing system runtime prerequisite: ' + name)
    selected, triplet = inputs(source, build, deps, xorg)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    out = Path(tempfile.mkdtemp(prefix='run-' + stamp + '-', dir=artifacts))
    print(out, flush=True)
    env = dict(
        PATH=str(BUILD / 'install/bin') + ':' + str(DEPS / 'node_modules/node/bin') + ':' + SYSTEM_PATH,
        LANG='C.UTF-8', LC_ALL='C.UTF-8', LANGUAGE='zh_CN:zh', TZ='UTC',
        HOME=str(PROFILE / 'home'), USERPROFILE=str(PROFILE / 'home'), USER='todo-display', LOGNAME='todo-display',
        M9_LANE='/mnt', M9_TEST_HOME=str(PROFILE / 'home'), DSH_HOME=str(PROFILE / 'dsh'),
        DSH_AGENTS_HOME=str(PROFILE / 'agents'), TMPDIR=str(PROFILE / 'tmp'),
        XDG_RUNTIME_DIR=str(PROFILE / 'run'), XDG_DATA_HOME=str(PROFILE / 'data'),
        XDG_CONFIG_HOME=str(PROFILE / 'config'), XDG_CACHE_HOME=str(PROFILE / 'cache'), XDG_STATE_HOME=str(PROFILE / 'state'),
        XDG_DATA_DIRS=str(BUILD / 'install/share') + ':/usr/share', XDG_CONFIG_DIRS='/etc/xdg',
        XDG_CURRENT_DESKTOP='OPENBOX', XDG_SESSION_TYPE='x11', LOCPATH=str(PROFILE / 'locale'),
        F050_SOURCE_ROOT=str(SOURCE), F050_BUILD_ROOT=str(BUILD), F050_DESKTOP=str(BUILD / 'install/bin/gxde-aios-desktop'),
        F050_PLUGIN=str(BUILD / 'plugins/packages/todo/dist/index.js'), F050_MODULES=str(DEPS / 'node_modules'),
        F050_STATE=str(PROFILE / 'f050'), F050_RUN=str(EVIDENCE),
        TODO_DISPLAY_SOURCE_ROOT=str(SOURCE), TODO_DISPLAY_PRODUCT_ROOT=str(SOURCE / 'gxde-aios-desktop'),
        TODO_DISPLAY_INSTALL_ROOT=str(BUILD / 'install'), TODO_DISPLAY_PLUGINS_ROOT=str(BUILD / 'plugins'),
        TODO_DISPLAY_STATE_ROOT=str(PROFILE), TODO_DISPLAY_NAMESPACE_PROOF=str(EVIDENCE / 'isolation.json'),
        TODO_DISPLAY_PREFS_PATH=str(PROFILE / 'data/GXDE/gxde-aios-desktop/desk/desk.json'),
        TODO_DISPLAY_XORG_ROOT=str(XORG), TODO_DISPLAY_XORG=str(XORG / 'usr/lib/xorg/Xorg'),
        TODO_DISPLAY_XRANDR=str(XORG / 'usr/bin/xrandr'), TODO_DISPLAY_XORG_MODULES=str(XORG / 'usr/lib/xorg/modules'),
        GXDE_TEST_XORG_LIBDIR=str(XORG / 'usr/lib' / triplet),
        QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_QUICK_CONTROLS_STYLE='Fusion', QT_SCALE_FACTOR='1',
        QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough', QT_ACCESSIBILITY='1', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',
        GTK_USE_PORTAL='0', NO_PROXY='127.0.0.1,localhost', DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/no-system-bus',
        DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true', PYTHONDONTWRITEBYTECODE='1',
    )
    for name in NAMESPACES:
        env['TODO_DISPLAY_OUTER_' + name.upper()] = os.readlink('/proc/self/ns/' + name)
    for name in ('net', 'mnt', 'pid'):
        env['F050_OUTER_' + name.upper()] = env['TODO_DISPLAY_OUTER_' + name.upper()]
    argv = [tools['bwrap'], '--die-with-parent', '--new-session', '--unshare-all', '--clearenv',
            '--hostname', 'todo-display', '--ro-bind', '/usr', '/usr',
            '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/sbin', '/sbin',
            '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
            '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run',
            '--tmpfs', '/etc', '--dir', '/etc/xdg', '--dir', '/var/lib/dbus',
            '--symlink', '/etc/machine-id', '/var/lib/dbus/machine-id', '--dir', '/home', '--dir', '/root',
            '--tmpfs', '/mnt', '--tmpfs', str(PROFILE), '--dir', '/mnt/evidence',
            '--ro-bind', str(source), str(SOURCE), '--ro-bind', str(build), str(BUILD),
            '--ro-bind', str(deps), str(DEPS), '--ro-bind', str(xorg), str(XORG),
            '--bind', str(out), str(EVIDENCE), '--chdir', str(PROFILE)]
    for path in ('/etc/ld.so.cache', '/etc/fonts', '/etc/xdg/openbox'):
        if Path(path).exists():
            argv.extend(('--ro-bind', path, path))
    for key, value in env.items():
        argv.extend(('--setenv', key, value))
    argv.extend(('--', '/usr/bin/python3', '-B', str(SOURCE / Path(__file__).resolve().relative_to(source)),
                 '--inside', 'prepare', '--build-root', str(BUILD), '--deps', str(DEPS),
                 '--xorg-root', str(XORG), '--artifacts', str(EVIDENCE)))
    # These arguments contain only paths and a newly constructed allowlist of
    # non-secret settings. Never dump inherited env, /proc/*/environ or execve.
    save(out / 'invocation.json', dict(inputArgv=sys.argv, command=argv, inputs=selected,
         sourceRoot=str(source), buildRoot=str(build), deps=str(deps), xorgRoot=str(xorg), runtimeTools=tools,
         installedComponent='Desktop', nativeAuthority='unchanged todo_authority/host.mjs',
         capabilityTransport='host stdout pipe -> in-memory Gio launch context only'))
    with (out / 'runner.stdout').open('xb') as stdout, (out / 'runner.stderr').open('xb') as stderr:
        code = sp.run(argv, stdin=sp.DEVNULL, stdout=stdout, stderr=stderr,
                      env={'PATH': SYSTEM_PATH, 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'}).returncode
    (out / 'runner.exit').write_text(str(code) + '\n')
    summary = dict(returncode=code, exitStatus=exit_status(code), passed=False)
    for key, relative in (('journey', 'journey/result.json'), ('authorityExit', 'authority-exit.json')):
        path = out / relative
        if path.is_file():
            try:
                summary[key] = json.loads(path.read_text())
                summary[key + 'File'] = fingerprint(path, EVIDENCE / relative)
            except (OSError, ValueError) as error:
                summary[key + 'Error'] = type(error).__name__
    summary['passed'] = (code == 0 and summary.get('journey', {}).get('status') == 'passed'
                         and summary.get('authorityExit', {}).get('normal') is True)
    save(out / 'runner-exit.json', summary)
    print('Todo display exit=' + str(code) + ' evidence=' + str(out), flush=True)
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--runner', action='store_true', help='Run the full isolated installed-entry journey (default)')
    parser.add_argument('--build-root', type=Path, required=True, help='Prepared root containing desktop/, install/ and plugins/')
    parser.add_argument('--deps', type=Path, required=True, help='Prepared private Node/DSH dependency root containing node_modules/')
    parser.add_argument('--xorg-root', type=Path, required=True, help='Private unpacked Xorg/dummy/xrandr runtime prefix')
    parser.add_argument('--artifacts', type=Path, required=True, help='Parent evidence directory; each run gets a fresh child')
    parser.add_argument('--inside', choices=('prepare', 'session'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if args.inside == 'prepare':
        return prepare(args)
    if args.inside == 'session':
        return session(args)
    return runner(args)


if __name__ == '__main__':
    try:
        sys.exit(exit_status(main()))
    except (OSError, RuntimeError, sp.TimeoutExpired) as error:
        # All launcher errors concern public paths or pre-capability setup.
        print(type(error).__name__ + ': ' + str(error), file=sys.stderr)
        sys.exit(2)
