#!/usr/bin/env python3
"""Run the installed Todo conflict journey once on an isolated disposable X11 seat."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import secrets
import shutil
import signal
import socket
import struct
import subprocess as sp
import sys
import tempfile
import time
import uuid

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from attachments.verify import line, stop
from installed_entrypoints_x11 import gio_modules, installed_processes, process_identity, wait
from todo_display.authority import Authority, fingerprint, require, save

SOURCE, BUILD, DEPS = map(Path, ('/mnt/source', '/mnt/build', '/mnt/deps'))
PROFILE, EVIDENCE = map(Path, ('/mnt/profile', '/mnt/evidence/todo-edit-conflict'))
NAMESPACES = ('user', 'mnt', 'pid', 'net', 'ipc', 'uts')
PRIVATE_DIRS = ('home', 'dsh', 'agents', 'run', 'data', 'config', 'cache', 'state', 'locale', 'f050', 'tmp')
SYSTEM_PATH = '/usr/bin:/usr/sbin:/bin:/sbin'
DESKTOP_ID = 'gxde-aios-todo.desktop'
TOOLS = ('bwrap', 'dbus-run-session', 'dbus-daemon', 'localedef', 'ip', 'Xvfb', 'openbox',
         'xdotool', 'xprop', 'xdpyinfo')


def journal(kind, **fields):
    with (EVIDENCE / 'children.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(kind=kind, monotonicNs=time.monotonic_ns(), **fields), ensure_ascii=False) + '\n')


def exit_status(code):
    return code if code >= 0 else 128 - code


def namespaces():
    result = {}
    for name in NAMESPACES:
        outer = os.environ.get('TODO_EDIT_CONFLICT_OUTER_' + name.upper(), '')
        inner = os.readlink('/proc/self/ns/' + name)
        require(outer.startswith(name + ':[') and outer != inner, 'Missing private ' + name + ' namespace')
        result[name] = dict(outer=outer, inner=inner)
    require(Path(__file__).resolve().is_relative_to(SOURCE)
            and os.environ.get('HOME') == str(PROFILE / 'home')
            and os.environ.get('F050_RUN') == str(EVIDENCE), 'Use the mounted isolated runner')
    return result


def prepare(args):
    namespaces()  # Never write profile files before proving isolation.
    for name in PRIVATE_DIRS:
        (PROFILE / name).mkdir(mode=0o700)
    uid, gid = os.getuid(), os.getgid()
    Path('/etc/passwd').write_text(f'todo-conflict:x:{uid}:{gid}:Disposable Todo:{PROFILE}/home:/bin/sh\n')
    Path('/etc/group').write_text(f'todo-conflict:x:{gid}:\n')
    Path('/etc/nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files\n')
    Path('/etc/hosts').write_text('127.0.0.1 localhost todo-conflict\n::1 localhost\n')
    Path('/etc/machine-id').write_text(uuid.uuid4().hex + '\n')
    code = sp.run(['localedef', '--no-archive', '-i', 'zh_CN', '-f', 'UTF-8',
                   str(PROFILE / 'locale/zh_CN.UTF-8')], timeout=30).returncode
    journal('localedef-exit', returncode=code)
    require(code == 0, 'Private Chinese locale preparation failed')
    os.environ.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
    command = ['dbus-run-session', '--', '/usr/bin/python3', '-B', str(Path(__file__).resolve()),
               '--inside', 'session', '--build-root', str(BUILD), '--deps', str(DEPS), '--artifacts', str(EVIDENCE)]
    child = sp.Popen(command, stdin=sp.DEVNULL)
    journal('start', name='dbus-run-session', pid=child.pid)
    code = child.wait()
    journal('exit', name='dbus-run-session', pid=child.pid, returncode=code)
    save(EVIDENCE / 'session-exit.json', dict(returncode=code, exitStatus=exit_status(code)))
    return code


def service(stack, name, command, *, pipe=False):
    child = sp.Popen(command, stdin=sp.DEVNULL, stdout=sp.PIPE if pipe else sp.DEVNULL, stderr=sp.DEVNULL)
    journal('start', name=name, pid=child.pid, command=command)
    def finish():
        running = child.poll() is None
        stop(child)
        if child.stdout:
            child.stdout.close()
        journal('exit', name=name, pid=child.pid, returncode=child.returncode,
                cleanupRequested=running, method='fixture service termination' if running else 'already exited')
    stack.callback(finish)
    return child


def display(stack):
    # The X cookie is a sealed memory object, never an evidence/profile file.
    fd = os.memfd_create('todo-xauthority', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    def field(value):
        return struct.pack('!H', len(value)) + value
    os.write(fd, struct.pack('!H', 65535) + field(b'') + field(b'')
             + field(b'MIT-MAGIC-COOKIE-1') + field(secrets.token_bytes(16)))
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SEAL | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_WRITE)
    auth = '/proc/' + str(os.getpid()) + '/fd/' + str(fd)
    x = service(stack, 'Xvfb', ['Xvfb', '-displayfd', '1', '-auth', auth, '-nolisten', 'tcp',
                               '-screen', '0', '1600x1000x24', '-dpi', '96', '-noreset', '-nolock'], pipe=True)
    number = line(x.stdout.fileno(), 16)
    require(number.isdecimal(), 'Xvfb did not allocate a private display')
    os.environ.update(DISPLAY=':' + number, XAUTHORITY=auth, GXDE_ATTACHMENT_XVFB_PID=str(x.pid))
    require(sp.run(['xdpyinfo'], stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=5).returncode == 0,
            'Private authenticated Xvfb is unavailable')
    wm = service(stack, 'openbox', ['openbox', '--sm-disable'])
    wait('private Openbox readiness', lambda: wm.poll() is None and 'window id #' in sp.check_output(
         ['xprop', '-root', '_NET_SUPPORTING_WM_CHECK'], text=True, timeout=3), timeout=6)
    bus = service(stack, 'accessibility-bus', ['dbus-daemon', '--session', '--nofork', '--nopidfile',
                  '--address=unix:path=' + str(PROFILE / 'run/access-bus'), '--print-address=1'], pipe=True)
    address = line(bus.stdout.fileno(), 5)
    require(address.startswith('unix:path=' + str(PROFILE / 'run/access-bus')), 'Not the private accessibility bus')
    os.environ['AT_SPI_BUS_ADDRESS'] = address
    # Standard accessibility discovery only; no Qt state or action is injected.
    sp.run(['xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', address], check=True, timeout=5)
    save(EVIDENCE / 'display.json', dict(display=os.environ['DISPLAY'], xauthority='sealed memfd; cookie omitted',
         xvfb=process_identity(x.pid, Path(shutil.which('Xvfb'))),
         openbox=process_identity(wm.pid, Path(shutil.which('openbox'))), accessibilityBusPid=bus.pid))
    return x, wm, bus


class GioChild:
    """waitpid owner for the real child created by Gio, not a second launcher."""
    def __init__(self, pid):
        self.pid, self.returncode = pid, None

    def poll(self):
        if self.returncode is None:
            child, status = os.waitpid(self.pid, os.WNOHANG)
            if child:
                self.returncode = os.waitstatus_to_exitcode(status)
        return self.returncode

    def wait(self, timeout=10):
        deadline = time.monotonic() + timeout
        while self.poll() is None:
            if time.monotonic() >= deadline:
                raise sp.TimeoutExpired('installed Gio child', timeout)
            time.sleep(.05)
        return self.returncode

    def terminate(self):
        os.kill(self.pid, signal.SIGTERM)

    def kill(self):
        os.kill(self.pid, signal.SIGKILL)


def launch(stack, authority, result):
    from ui import UI
    app = BUILD / 'install/bin/gxde-aios-desktop'
    require(not installed_processes(app), 'Expected one cold installed primary Qt process')
    Gio, GLib, desktop_type = gio_modules()
    entries = [entry for entry in Gio.AppInfo.get_all() if entry.get_id() == DESKTOP_ID]
    require(len(entries) == 1 and isinstance(entries[0], desktop_type), 'Installed Todo desktop ID is missing or ambiguous')
    entry, filename = entries[0], BUILD / 'install/share/applications' / DESKTOP_ID
    by_id = desktop_type.new(DESKTOP_ID)
    require(Path(entry.get_filename()).resolve(strict=True) == filename and entry.should_show()
            and by_id is not None and Path(by_id.get_filename()).resolve(strict=True) == filename,
            'Gio did not discover the installed Todo entry')
    keyfile = GLib.KeyFile()
    keyfile.load_from_file(str(filename), GLib.KeyFileFlags.NONE)
    require(keyfile.get_string('Desktop Entry', 'Exec') == 'gxde-aios-desktop --todo'
            and os.path.samefile(shutil.which(entry.get_executable()), app), 'Installed Todo Exec differs from the shipped entry')
    result['installedEntry'] = dict(desktopId=DESKTOP_ID, **fingerprint(filename), exec='gxde-aios-desktop --todo')
    context, receipts = Gio.AppLaunchContext(), []
    for key, value in authority.launch_env().items():
        context.setenv(key, value)  # Capability only in memory and the real child's environment.
    flags = GLib.SpawnFlags
    accepted = entry.launch_uris_as_manager([], context,
        flags.SEARCH_PATH | flags.DO_NOT_REAP_CHILD | flags.STDOUT_TO_DEV_NULL | flags.STDERR_TO_DEV_NULL,
        None, None, lambda _entry, pid, *_data: receipts.append(int(pid)), None)
    require(accepted and len(receipts) == 1 and receipts[0] > 1, 'Gio did not launch one installed child')
    process = GioChild(receipts[0])
    journal('start', name='primary-qt', pid=process.pid, desktopId=DESKTOP_ID)
    def finish():
        running = process.poll() is None
        stop(process)
        result.setdefault('qtExit', dict(pid=process.pid, normal=False, returncode=process.returncode,
                                         method='failure-only termination' if running else 'unexpected exit'))
        journal('exit', name='primary-qt', **result['qtExit'])
    stack.callback(finish)
    identity = wait('installed Gio child ELF', lambda: process_identity(process.pid, app))
    require(set(installed_processes(app)) == {process.pid}, 'A second installed desktop process appeared')
    argv = (Path('/proc') / str(process.pid) / 'cmdline').read_bytes().split(b'\0')[:-1]
    require(len(argv) == 2 and Path(os.fsdecode(argv[0])).name == app.name and argv[1] == b'--todo',
            'The unchanged installed desktop ID did not execute its Todo action')
    child_ns = {name: os.readlink('/proc/' + str(process.pid) + '/ns/' + name) for name in NAMESPACES}
    require(all(value == os.readlink('/proc/self/ns/' + name) for name, value in child_ns.items()),
            'Installed Qt process escaped the private namespaces')
    result['primary'] = dict(identity, executable=fingerprint(app), namespaces=child_ns, argv=[os.fsdecode(arg) for arg in argv])
    ui = UI(process, EVIDENCE)
    stack.callback(ui.access.close)
    return ui


def session(args):
    proof = namespaces()
    require((args.build_root, args.deps, args.artifacts) == (BUILD, DEPS, EVIDENCE), 'Inside paths must use mounted inputs')
    mounts = {}
    for record in Path('/proc/self/mountinfo').read_text().splitlines():
        before, after = record.split(' - ', 1)
        fields = before.split()
        mounts[fields[4]] = dict(type=after.split()[0], options=fields[5].split(','))
    for path in (SOURCE, BUILD, DEPS):
        require('ro' in mounts.get(str(path), {}).get('options', []), 'Input is not mounted read-only: ' + str(path))
    for path in (PROFILE, Path('/tmp'), Path('/run'), Path('/dev/shm')):
        require(mounts.get(str(path), {}).get('type') == 'tmpfs', 'Missing private tmpfs: ' + str(path))
    require(mounts.get('/proc', {}).get('type') == 'proc' and not Path('/run/dbus/system_bus_socket').exists(),
            'Private proc or system-bus isolation is missing')
    for name in PRIVATE_DIRS:
        path = PROFILE / name
        require(path.resolve(strict=True) == path and path.stat().st_mode & 0o077 == 0, 'Non-private profile directory')
    require(not any(os.environ.get(key) for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'AT_SPI_BUS_ADDRESS',
            'GXDE_DSH_LAUNCH_URL', 'SSH_AUTH_SOCK', 'NODE_OPTIONS', 'NODE_PATH', 'LD_PRELOAD', 'HTTP_PROXY', 'HTTPS_PROXY',
            'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy')), 'Inherited host session, capability or proxy')
    address = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
    require(address.startswith('unix:path=/tmp/') or address.startswith('unix:path=' + str(PROFILE / 'run') + '/'),
            'dbus-run-session did not create a private session socket')
    require({name for _, name in socket.if_nameindex()} == {'lo'}, 'Network is not private loopback only')
    invocation = json.loads((EVIDENCE / 'invocation.json').read_text())
    for expected in invocation['inputs']:
        actual = fingerprint(Path(expected['mountedPath']))
        require(all(actual[key] == expected[key] for key in ('sha256', 'bytes', 'device', 'inode')),
                'Prepared input changed before namespace entry: ' + expected['mountedPath'])
    save(EVIDENCE / 'isolation.json', dict(namespaces=proof, mounts=mounts, sessionBusAddress=address,
         systemBusAddress=os.environ['DBUS_SYSTEM_BUS_ADDRESS'], profile=str(PROFILE), uid=os.getuid(), gid=os.getgid()))
    result = dict(status='failed', journeyInvocations=0)
    try:
        with ExitStack() as stack:
            services = display(stack)
            authority = stack.enter_context(Authority(SOURCE, DEPS, PROFILE, EVIDENCE))
            before = authority.observations('before-primary-qt-launch')
            ui = launch(stack, authority, result)
            result['signedInQt'] = ui.attach(before['snapshot']['owner']['hostId'])
            require(ui.rows() == [], 'A virgin installed Qt client already contains rows')
            after = authority.observations('after-primary-qt-signed-in')
            reads = [row for row in after['gets'] if row['source'] == 'client'
                     and row['sequence'] > max((row['sequence'] for row in before['gets']), default=0)]
            require(reads and all(row.get('http') == 200 and not row.get('aborted') for row in reads)
                    and after['postCount'] == 0, 'Qt launch lacks an authenticated read-only native GET')
            result['signedInQt']['admission'] = dict(beforeClientGets=before['clientGetCount'],
                afterClientGets=after['clientGetCount'], reads=reads,
                attribution='primary-qt launch interval before peer-http starts; never native TCP-to-PID attribution')
            import journey
            result['journeyInvocations'] = 1
            journey_result = journey.run(ui, authority, EVIDENCE)
            require(isinstance(journey_result, dict) and journey_result.get('status') == 'passed',
                    'Conflict journey did not return its explicit passing result')
            result['journeyResult'] = dict(file='journey-result.json', status=journey_result['status'])
            result['journeyCompleted'] = True
            require(all(child.poll() is None for child in services), 'A private desktop service exited during the journey')
            app = BUILD / 'install/bin/gxde-aios-desktop'
            identity = process_identity(ui.proc.pid, app)
            require(identity is not None and all(identity[key] == result['primary'][key] for key in identity)
                    and set(installed_processes(app)) == {ui.proc.pid}, 'Original primary Qt identity changed')
            result['qtExit'] = ui.close()
        result['status'] = 'passed'
        return 0
    except Exception as error:
        # No traceback/local variables: the peer's authentication lives in memory.
        result['errorType'] = type(error).__name__
        result['error'] = re.sub(r'https?://\S+|dsh-auth-\S+|[?&](?:token|secret|password)=\S+|Bearer\s+\S+',
                                 '[capability omitted]', str(error), flags=re.I)
        return 1
    finally:
        save(EVIDENCE / 'session-result.json', result)


def runner(args):
    source = HERE.parents[2]
    build, deps = (path.resolve(strict=True) for path in (args.build_root, args.deps))
    require(build.is_dir() and deps.is_dir() and not build.is_relative_to(source), 'Use separate prepared build and dependency roots')
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    artifacts = args.artifacts.resolve(strict=True)
    require(not any(artifacts.is_relative_to(path) for path in (source, build, deps)), 'Keep evidence outside read-only inputs')
    tools = {name: shutil.which(name, path=SYSTEM_PATH) for name in TOOLS}
    require(all(tools.values()), 'Missing runtime prerequisites: ' + ', '.join(name for name, path in tools.items() if not path))
    files = [(build / rel, BUILD / rel) for rel in ('install/bin/gxde-aios-desktop',
             'install/share/applications/' + DESKTOP_ID, 'plugins/package.json', 'plugins/packages/todo/dist/index.js',
             'plugins/packages/todo/package.json', 'plugins/packages/todo/cordis.patch.yml')]
    files.append((build / 'desktop/tests/portal_drag_source', BUILD / 'desktop/tests/portal_drag_source'))
    files += [(deps / rel, DEPS / rel) for rel in ('node_modules/node/bin/node', 'node_modules/@deepseek-ai/dsh/package.json')]
    helpers = ('todo_edit_conflict/runner.py', 'todo_edit_conflict/ui.py', 'todo_edit_conflict/journey.py',
               'todo_display/authority.py', 'todo_authority/host.mjs', 'todo_authority/actor.py',
               'todo_authority/desktop.py', 'attachments/desktop.py', 'attachments/verify.py', 'installed_entrypoints_x11.py')
    files += [(source / 'gxde-aios-desktop/tests' / rel, SOURCE / 'gxde-aios-desktop/tests' / rel) for rel in helpers]
    files += [(source / 'gxde-aios-plugins/packages/todo' / rel, SOURCE / 'gxde-aios-plugins/packages/todo' / rel)
              for rel in ('package.json', 'cordis.patch.yml')]
    for path, _ in files:
        require(path.is_file(), 'Missing prepared input: ' + str(path))
    for path, root in ((build / 'install/bin/gxde-aios-desktop', build), (deps / 'node_modules/node/bin/node', deps)):
        require(path.resolve(strict=True).is_relative_to(root) and os.access(path, os.X_OK), 'Executable escaped its private payload')
        with path.open('rb') as stream:
            require(stream.read(4) == b'\x7fELF', 'Prepared executable is not the real ELF: ' + str(path))
    selected = [dict(fingerprint(path), mountedPath=str(mounted)) for path, mounted in files]
    out = Path(tempfile.mkdtemp(prefix='run-', dir=artifacts))
    print(out, flush=True)
    env = dict(PATH=str(BUILD / 'install/bin') + ':' + str(DEPS / 'node_modules/node/bin') + ':' + SYSTEM_PATH,
        LANG='C.UTF-8', LC_ALL='C.UTF-8', LANGUAGE='zh_CN:zh', TZ='UTC', USER='todo-conflict', LOGNAME='todo-conflict',
        HOME=str(PROFILE / 'home'), USERPROFILE=str(PROFILE / 'home'), M9_LANE='/mnt', M9_TEST_HOME=str(PROFILE / 'home'),
        DSH_HOME=str(PROFILE / 'dsh'), DSH_AGENTS_HOME=str(PROFILE / 'agents'), TMPDIR=str(PROFILE / 'tmp'),
        XDG_RUNTIME_DIR=str(PROFILE / 'run'), XDG_DATA_HOME=str(PROFILE / 'data'), XDG_CONFIG_HOME=str(PROFILE / 'config'),
        XDG_CACHE_HOME=str(PROFILE / 'cache'), XDG_STATE_HOME=str(PROFILE / 'state'),
        XDG_DATA_DIRS=str(BUILD / 'install/share') + ':/usr/share', XDG_CONFIG_DIRS='/etc/xdg',
        XDG_CURRENT_DESKTOP='OPENBOX', XDG_SESSION_TYPE='x11', LOCPATH=str(PROFILE / 'locale'),
        F050_SOURCE_ROOT=str(SOURCE), F050_BUILD_ROOT=str(BUILD), F050_DESKTOP=str(BUILD / 'install/bin/gxde-aios-desktop'),
        F050_PLUGIN=str(BUILD / 'plugins/packages/todo/dist/index.js'), F050_MODULES=str(DEPS / 'node_modules'),
        F050_STATE=str(PROFILE / 'f050'), F050_RUN=str(EVIDENCE), QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software',
        QT_QUICK_CONTROLS_STYLE='Fusion', QT_SCALE_FACTOR='1', QT_ACCESSIBILITY='1', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',
        GTK_USE_PORTAL='0', NO_PROXY='127.0.0.1,localhost', DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/no-system-bus',
        DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true', PYTHONDONTWRITEBYTECODE='1')
    for name in NAMESPACES:
        env['TODO_EDIT_CONFLICT_OUTER_' + name.upper()] = os.readlink('/proc/self/ns/' + name)
    for name in ('net', 'mnt', 'pid'):
        env['F050_OUTER_' + name.upper()] = env['TODO_EDIT_CONFLICT_OUTER_' + name.upper()]
    command = [tools['bwrap'], '--die-with-parent', '--new-session', '--unshare-all', '--clearenv', '--hostname', 'todo-conflict',
        '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/sbin', '/sbin',
        '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
        '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/etc', '--dir', '/etc/xdg',
        '--dir', '/var/lib/dbus', '--symlink', '/etc/machine-id', '/var/lib/dbus/machine-id', '--dir', '/home', '--dir', '/root',
        '--tmpfs', '/mnt', '--tmpfs', str(PROFILE), '--dir', '/mnt/evidence',
        '--ro-bind', str(source), str(SOURCE), '--ro-bind', str(build), str(BUILD), '--ro-bind', str(deps), str(DEPS),
        '--bind', str(out), str(EVIDENCE), '--chdir', str(PROFILE)]
    for path in ('/etc/ld.so.cache', '/etc/fonts', '/etc/xdg/openbox'):
        if Path(path).exists():
            command.extend(('--ro-bind', path, path))
    for key, value in env.items():
        command.extend(('--setenv', key, value))
    command.extend(('--', '/usr/bin/python3', '-B', str(SOURCE / Path(__file__).resolve().relative_to(source)),
                    '--inside', 'prepare', '--build-root', str(BUILD), '--deps', str(DEPS), '--artifacts', str(EVIDENCE)))
    save(out / 'invocation.json', dict(command=command, inputs=selected, runtimeTools=tools,
         nativeAuthority='unchanged tests/todo_authority/host.mjs', entrypoint=DESKTOP_ID,
         capabilityTransport='native stdout pipe to in-memory Gio context and independent HTTP login'))
    with (out / 'runner.stdout').open('xb') as stdout, (out / 'runner.stderr').open('xb') as stderr:
        child = sp.Popen(command, stdin=sp.DEVNULL, stdout=stdout, stderr=stderr,
                         env=dict(PATH=SYSTEM_PATH, LANG='C.UTF-8', LC_ALL='C.UTF-8'))
        code = child.wait()
    summary = dict(pid=child.pid, returncode=code, exitStatus=exit_status(code), passed=False)
    for key, name in (('session', 'session-result.json'), ('authority', 'authority-exit.json')):
        path = out / name
        if path.is_file():
            summary[key] = json.loads(path.read_text())
    summary['passed'] = (code == 0 and summary.get('session', {}).get('status') == 'passed'
                         and summary.get('authority', {}).get('normal') is True)
    save(out / 'runner-exit.json', summary)
    print('Todo conflict exit=' + str(code) + ' evidence=' + str(out), flush=True)
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-root', type=Path, required=True)
    parser.add_argument('--deps', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--inside', choices=('prepare', 'session'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return prepare(args) if args.inside == 'prepare' else session(args) if args.inside == 'session' else runner(args)


if __name__ == '__main__':
    try:
        sys.exit(exit_status(main()))
    except Exception as error:
        print(type(error).__name__ + ': ' + str(error), file=sys.stderr)
        sys.exit(2)
