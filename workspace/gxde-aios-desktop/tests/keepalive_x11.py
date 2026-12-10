#!/usr/bin/env python3
"""Installed GXDE K9 user entry + installed managed Host, private UID/X11 only.

The real distribution scheduler runs unmodified. No fake service, personal
session, account, model request, system installation or permission change.
"""
from __future__ import annotations
import argparse
from contextlib import ExitStack
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _run
from attachments.verify import boot_display, line, require, stop
from installed_entrypoints_x11 import gio_modules, wait

MAIN = '小埃同学'
SETTINGS = '工作台设置'
START, STOP, RESTART = '启动本机引擎', '停止本机引擎', '重启本机引擎'
OPTION = '登录后保活桌面与本机引擎'
MISSING = '保活需要本安装的受管引擎、GXDE K9 普通用户登录入口及其桌面任务。仍可手动启动应用与本机引擎。'
HOST_ARGS = ['web', '--no-open', '--host', '127.0.0.1', '--port', '0']


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(pid):
    proc = Path('/proc') / str(pid)
    try:
        fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z':
            return None
        require(proc.stat().st_uid == os.getuid(), 'Foreign process owner')
        for name in ('pid', 'net', 'mnt'):
            require((proc / 'ns' / name).readlink() == Path('/proc/self/ns', name).readlink(), 'Foreign namespace')
        executable = (proc / 'exe').stat()
        return {'pid': pid, 'parentPid': int(fields[1]), 'startTicks': int(fields[19]), 'uid': proc.stat().st_uid,
                'executable': str((proc / 'exe').resolve()), 'inode': executable.st_ino,
                'argv': [os.fsdecode(value) for value in (proc / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')]}
    except (FileNotFoundError, ProcessLookupError):
        return None


def processes(executable):
    found = []
    expected = str(executable.resolve())
    for path in Path('/proc').iterdir():
        if path.name.isdecimal():
            item = identity(int(path.name))
            if item and item['executable'] == expected:
                found.append(item)
    return found


def same_process(before):
    now = identity(before['pid'])
    return now is not None and all(now[key] == before[key] for key in ('startTicks', 'uid', 'executable', 'inode', 'argv'))


def send_signal(before, value):
    require(same_process(before), 'Refusing a replaced process')
    fd = os.pidfd_open(before['pid'])
    try:
        signal.pidfd_send_signal(fd, value)
    finally:
        os.close(fd)


def original_exit(pid, artifacts, timeout=12):
    def observed():
        try:
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited:
                return {'code': os.waitstatus_to_exitcode(status), 'source': 'waitpid'}
        except ChildProcessError:
            for path in artifacts.glob('exec-*.' + str(pid)):
                text = path.read_text()
                match = re.search(r'exit_group\((\d+)\)', text)
                if match:
                    return {'code': int(match[1]), 'source': path.name}
        return None
    return wait('original process exit ' + str(pid), observed, timeout)


def completed_hooks(artifacts, trace_prefix):
    completed = set()
    for path in artifacts.glob(trace_prefix + '.*'):
        text = path.read_text()
        if (re.search(r'execve\("[^"]+", \["bash", "/usr/share/gxde-k9/slimy/+gxde-aios-desktop\.slimy"\].* = 0', text)
                and 'exit_group(0)' in text and identity(int(path.suffix[1:])) is None):
            completed.add(path.name)
    return completed


def scheduled_attempts(artifacts):
    return [{'trace': path.name, 'call': row} for path in sorted(artifacts.glob('exec-*.*'))
            for row in path.read_text().splitlines()
            if row.startswith('execve(') and '"--daemon", "--k9"' in row]


def quiet_cycles(ui, scheduler, external, result, label, trace_prefix, desktop=None):
    origin = ui.args.artifacts / (trace_prefix + '.' + str(scheduler['pid']))
    require('"/usr/bin/gxde-k9"' in origin.read_text(), 'Trace does not belong to this scheduler')
    before = completed_hooks(ui.args.artifacts, trace_prefix)
    attempts = scheduled_attempts(ui.args.artifacts)

    def observed():
        require(same_process(scheduler) and same_process(external), 'Scheduler or independent control changed')
        current = processes(ui.app)
        require((len(current) == 1 and same_process(desktop)) if desktop else not current,
                'Unexpected desktop during ' + label)
        require(scheduled_attempts(ui.args.artifacts) == attempts, 'Unexpected K9 application attempt during ' + label)
        finished = completed_hooks(ui.args.artifacts, trace_prefix) - before
        return sorted(finished) if len(finished) >= 2 else None

    ticks = wait('two completed scheduler cycles: ' + label, observed, 13)
    result['stages'].append({'case': label, 'tracePrefix': trace_prefix, 'completedHookTraces': ticks,
                             'scheduler': identity(scheduler['pid']),
                             'scheduledAttemptsBefore': attempts,
                             'scheduledAttemptsAfter': scheduled_attempts(ui.args.artifacts),
                             'desktop': identity(desktop['pid']) if desktop else None,
                             'external': identity(external['pid'])})


def common(args):
    return ['--build', str(args.build), '--k9-root', str(args.k9_root), '--qml-root', str(args.qml_root),
            '--bernese-dir', str(args.bernese_dir), '--artifacts', str(args.artifacts),
            '--stage', str(args.stage), '--root', str(args.root), '--case', args.case,
            '--main-title', args.main_title]


def launch_entry(args):
    _private_environment(args.root)
    Gio, GLib, desktop_type = gio_modules()
    if args.entry == 'k9':
        entry = desktop_type.new_from_filename('/etc/xdg/autostart/gxde-k9.desktop')
        expected = args.stage / 'etc/xdg/autostart/gxde-k9.desktop'
    else:
        entry = desktop_type.new('gxde-aios-desktop.desktop')
        expected = args.stage / 'usr/share/applications/gxde-aios-desktop.desktop'
    require(entry is not None and Path(entry.get_filename()).resolve() == expected.resolve(), 'Wrong installed entry')
    context, received = Gio.AppLaunchContext(), []
    def launched(_context, _info, data):
        pid = data.unpack()['pid']
        received.append(int(pid.unpack() if hasattr(pid, 'unpack') else pid))
    context.connect('launched', launched)
    require(entry.launch([], context), 'Installed entry failed to launch')
    main_context = GLib.MainContext.default()
    while main_context.pending():
        main_context.iteration(False)
    require(len(received) == 1 and received[0] > 1, 'Missing Gio PID receipt')
    save(args.root / ('launch-' + args.sequence + '.json'),
         {'pid': received[0], 'entry': args.entry, 'fileSha256': digest(expected), 'exec': entry.get_commandline(),
          'sessionBusSha256': hashlib.sha256(os.environ['DBUS_SESSION_BUS_ADDRESS'].encode()).hexdigest(),
          'runtimeDirectory': os.environ['XDG_RUNTIME_DIR']})


class UI:
    def __init__(self, args, result):
        self.args, self.result = args, result
        self.access = _Accessibility()
        self.app = args.stage / 'usr/bin/gxde-aios-desktop'
        self.current = None
        self.sequence = 0

    def launch(self, entry='app', url=None):
        self.sequence += 1
        sequence = str(self.sequence)
        env = dict(os.environ)
        if url is not None:
            env['GXDE_DSH_LAUNCH_URL'] = url
        command = ['strace', '-D', '-ff', '-qq', '-s', '256', '-e', 'trace=execve,exit_group',
                   '-o', str(self.args.artifacts / ('exec-' + sequence)), '--', sys.executable, '-B',
                   str(Path(__file__).resolve()), *common(self.args), '--mode', 'launch',
                   '--entry', entry, '--sequence', sequence]
        with (self.args.artifacts / 'desktop.stderr').open('ab') as log:
            child = sp.run(command, env=env, cwd=self.args.root, stdout=sp.DEVNULL, stderr=log, timeout=8)
        require(child.returncode == 0, 'Gio launcher failed')
        receipt = json.loads((self.args.root / ('launch-' + sequence + '.json')).read_bytes())
        receipt['tracePrefix'] = 'exec-' + sequence
        self.result['launches'].append(receipt)
        if entry == 'app':
            if self.current is None:
                def entered():
                    item = identity(receipt['pid'])
                    return item if item and item['executable'] == str(self.app.resolve()) else None
                self.current = wait('installed desktop ELF', entered)
            else:
                require(same_process(self.current), 'Warm entry replaced the desktop')
                receipt['exit'] = original_exit(receipt['pid'], self.args.artifacts)
                require(receipt['exit']['code'] == 0, 'Warm entry did not exit normally')
            self.window(MAIN)
        return receipt

    def launch_session_entry(self, stack):
        self.sequence += 1
        sequence = str(self.sequence)
        runtime = self.args.root / ('entry-runtime-' + sequence)
        runtime.mkdir(mode=0o700)
        command = ['dbus-run-session', '--', 'strace', '-D', '-ff', '-qq', '-s', '256',
                   '-e', 'trace=execve,exit_group', '-o', str(self.args.artifacts / ('exec-' + sequence)),
                   '--', sys.executable, '-B', str(Path(__file__).resolve()), *common(self.args),
                   '--mode', 'session-launch', '--entry', 'k9', '--sequence', sequence]
        with (self.args.artifacts / 'session-entry.stderr').open('wb') as log:
            child = sp.Popen(command, env=dict(os.environ, XDG_RUNTIME_DIR=str(runtime)),
                             cwd=self.args.root, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=log)
        stack.callback(stop, child)
        receipt_path = self.args.root / ('launch-' + sequence + '.json')
        wait('new private session entry delivery', receipt_path.is_file)
        receipt = json.loads(receipt_path.read_bytes())
        receipt['tracePrefix'] = 'exec-' + sequence
        self.result['launches'].append(receipt)
        return child, receipt

    def window(self, title):
        if title == MAIN:
            title = self.args.main_title
        def found():
            output = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.current['pid']),
                             '--name', '^' + re.escape(title) + '$'], capture_output=True, text=True, timeout=3)
            require(output.returncode in (0, 1), 'Window query failed')
            ids = output.stdout.split()
            require(len(ids) <= 1, 'Ambiguous owned window')
            return ids[0] if ids else None
        return wait(title, found)

    def settings(self):
        xid = self.window(MAIN)
        _run('xdotool', 'windowactivate', '--sync', xid, 'key', '--clearmodifiers', 'ctrl+comma')
        self.window(SETTINGS)

    def nodes(self):
        require(same_process(self.current), 'Desktop identity changed during UI observation')
        return [node for node in self.access.nodes(self.current['pid']) if node.visible]

    def control(self, name):
        # Scroll only the owned settings viewport; never activate an off-viewport control.
        xid = self.window(SETTINGS)
        group = '桌面集成' if name == OPTION else '引擎连接'
        def entry():
            return next((n for n in self.access.nodes(self.current['pid'], role='list item')
                         if n.visible and n.name == group), None)
        target = wait(group, entry)
        if not target.states & (1 << 23):
            tx, ty, tw, th = target.rect
            _run('xdotool', 'mousemove', tx+tw//2, ty+th//2, 'click', 1)
            wait('selected ' + group, lambda: (n := entry()) and n.states & (1 << 23))
        geometry = dict(row.split('=', 1) for row in _run('xdotool', 'getwindowgeometry', '--shell', xid).splitlines())
        x, y, width, height = (int(geometry[key]) for key in ('X', 'Y', 'WIDTH', 'HEIGHT'))
        for _ in range(24):
            matches = [node for node in self.nodes() if node.name == name and 'Action' in node.interfaces]
            require(len(matches) <= 1, 'Ambiguous control ' + name)
            if matches:
                node = matches[0]
                left, top, w, h = node.rect
                if x <= left and left + w <= x + width and y + 50 <= top and top + h <= y + height - 16:
                    return node
                direction = '4' if top < y + 50 else '5'
            else:
                direction = '5'
            _run('xdotool', 'mousemove', x + width - 55, y + height // 2, 'click', '--repeat', '2', '--delay', '30', direction)
        raise AssertionError('Control not reachable in settings: ' + name)

    def click(self, name, *, enabled=True):
        node = self.control(name)
        require(node.enabled == enabled, 'Unexpected control authority: ' + name)
        x, y, width, height = node.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', '1')

    def state(self, name, enabled, checked=None):
        node = self.control(name)
        require(node.enabled == enabled and (checked is None or bool(node.states & _CHECKED) == checked),
                'Incorrect control state: ' + name)
        return {'enabled': node.enabled, 'checked': bool(node.states & _CHECKED)}

    def dismiss_settings(self):
        _run('xdotool', 'windowactivate', '--sync', self.window(SETTINGS), 'key', '--clearmodifiers', 'Escape')

    def close_window(self):
        _run('xdotool', 'windowactivate', '--sync', self.window(MAIN), 'key', '--clearmodifiers', 'alt+F4')
        def hidden():
            value = sp.run(['xdotool', 'search', '--onlyvisible', '--pid', str(self.current['pid']), '--name', '^' + re.escape(self.args.main_title) + '$'],
                           stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=3)
            require(value.returncode in (0, 1), 'Close observation failed')
            return value.returncode == 1
        wait('last window hidden or closed', hidden)

    def screenshot(self, label):
        from PIL import ImageGrab
        _private_environment(self.args.root)
        path = self.args.artifacts / (label + '.png')
        ImageGrab.grab(xdisplay=os.environ['DISPLAY']).save(path)
        self.result['screenshots'].append({'file': path.name, 'sha256': digest(path)})


def owned_host(ui, node, entry):
    def found():
        candidates = [item for item in processes(node) if item['parentPid'] == ui.current['pid']]
        require(len(candidates) <= 1, 'Multiple owned Hosts')
        if not candidates:
            return None
        item = candidates[0]
        require(item['argv'][1:] == [str(entry), *HOST_ARGS], 'Not the production installed Host command')
        return item
    return wait('installed owned Host', found, 35)


def external_host(root, node, entry, stack):
    directory = root / 'external'
    directory.mkdir(mode=0o700)
    env = dict(os.environ, HOME=str(directory), M9_TEST_HOME=str(directory),
               DSH_HOME=str(directory / 'dsh'), DSH_AGENTS_HOME=str(directory / 'agents'))
    for key, name in (('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'), ('XDG_CACHE_HOME', 'cache'), ('XDG_STATE_HOME', 'state')):
        path = directory / name
        path.mkdir(mode=0o700)
        env[key] = str(path)
    child = sp.Popen([str(node), str(entry), *HOST_ARGS], env=env, cwd=directory,
                     stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL)
    stack.callback(stop, child)
    total = 0
    while total < 65536:
        text = line(child.stdout.fileno(), 30)
        total += len(text)
        if text.startswith('dsh web: '):
            url = text[9:]
            parsed = urlsplit(url)
            require(parsed.hostname == '127.0.0.1' and parsed.port and re.fullmatch(r'token=[A-Za-z0-9_-]{43}', parsed.query), 'Invalid private bootstrap')
            return child, wait('external Host identity', lambda: identity(child.pid)), url
    raise AssertionError('External Host produced no bounded ready line')


def run_worker(args):
    root = args.root
    installed = args.case in ('installed', 'entry-reentry')
    reentry = args.case == 'entry-reentry'
    require(os.getuid() == os.geteuid() == (0 if args.case == 'root' else 1000), 'Unexpected private UID')
    for name in ('pid', 'net', 'mnt'):
        outer = os.environ.get('GXDE_KEEPALIVE_OUTER_' + name.upper())
        require(outer and os.readlink('/proc/self/ns/' + name) != outer, 'Refusing an unattested worker namespace')
    require(os.readlink('/proc/1/ns/pid') == os.readlink('/proc/self/ns/pid'), 'Missing private worker proc mount')
    capabilities = next(row.split()[1] for row in Path('/proc/self/status').read_text().splitlines() if row.startswith('CapEff:'))
    require(args.case == 'root' or int(capabilities, 16) == 0, 'Ordinary session retained setup capabilities')
    require(ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0, 'Cannot become private child subreaper')
    result = {'status': 'failed', 'case': args.case, 'uid': os.getuid(), 'launches': [], 'screenshots': [], 'stages': [],
              'limits': ['Private Linux/X11; actual installed entries, not a full desktop login.',
                         'No account, LLM request, host-system service change, or cross-platform claim.']}
    result['effectiveCapabilities'] = capabilities
    marker = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop/keepalive/k9-enabled'
    runtime = args.stage / 'usr/libexec/gxde-aios/host'
    manifest = json.loads((runtime / 'gxde-host-runtime.json').read_bytes())
    node, entry = (runtime / manifest['node']).resolve(), (runtime / manifest['entry']).resolve()
    ui = None
    try:
        with ExitStack() as stack:
            boot_display(stack, root)
            _private_environment(root)
            ui = UI(args, result)
            stack.callback(ui.access.close)
            if args.case == 'root':
                marker.parent.mkdir(mode=0o700, parents=True)
                marker.write_text('private root refusal control\n')
                marker.chmod(0o600)
                child = sp.run([str(ui.app), '--daemon', '--k9'], stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=5)
                require(child.returncode == 0 and not processes(ui.app) and not processes(node), 'Root scheduler admission was not refused')
                result.update(status='passed', rootAdmissionExit=child.returncode)
                return
            external, external_identity, url = external_host(root, node, entry, stack)
            require(external_identity['parentPid'] == os.getpid(), 'External Host is not independently owned')
            if installed:
                first_launch = ui.launch('k9')
                lock = Path('/tmp/GXDE/gxde-k9/1000/gxde-k9-daemon.lock')
                wait('real K9 lock', lock.is_file)
                scheduler = wait('real K9 identity', lambda: identity(int(lock.read_text())))
                require('/usr/bin/gxde-k9' in scheduler['argv'], 'Lock does not name the real scheduler')
                result['scheduler'] = scheduler
                result['schedulerSha256'] = digest(Path('/usr/bin/gxde-k9'))
                require(not marker.exists() and not processes(ui.app), 'Installation enabled keepalive without user choice')
            ui.launch()
            ui.settings()
            ui.state(OPTION, False, False)
            if args.case == 'missing':
                require(not Path('/usr/bin/gxde-k9').exists(), 'Missing-support control still contains K9')
                wait('visible missing-support explanation', lambda: any(MISSING in (n.name or n.text) for n in ui.nodes()))
                ui.screenshot('missing-support')
            ui.click(START)
            first_host = owned_host(ui, node, entry)
            wait('authenticated owned Host controls', lambda: ui.control(RESTART).enabled, 35)
            if installed:
                ui.state(OPTION, True, False)
                ui.click(OPTION)
                wait('GUI opt-in persisted', marker.is_file)
                ui.state(OPTION, True, True)
                require(marker.stat().st_uid == 1000 and marker.stat().st_mode & 0o077 == 0, 'Opt-in is not private')
                ui.screenshot('keepalive-requested')
                if reentry:
                    quiet_cycles(ui, scheduler, external_identity, result, 'already-running', first_launch['tracePrefix'], ui.current)
            else:
                ui.state(OPTION, False, False)
            first_desktop = ui.current
            ui.dismiss_settings()
            ui.close_window()
            require(same_process(first_desktop) and same_process(first_host), 'Closing last window stopped the owned Host')
            ui.launch()
            require(same_process(first_desktop) and same_process(first_host), 'Reopen changed owned process identity')
            ui.settings()
            ui.state(RESTART, True)
            result['stages'].append({'case': 'close-and-reopen', 'desktop': first_desktop, 'host': first_host,
                                     'sameDesktop': True, 'sameOwnedHost': True, 'connectedAfterReopen': True})
            if installed:
                before_restart = scheduled_attempts(args.artifacts)
                send_signal(first_desktop, signal.SIGKILL)
                result['crashedDesktopExit'] = original_exit(first_desktop['pid'], args.artifacts)
                require(result['crashedDesktopExit']['code'] == -signal.SIGKILL, 'Wrong controlled crash exit')
                wait('former owned Host exits on parent death', lambda: not same_process(first_host), 12)
                result['formerHostExit'] = original_exit(first_host['pid'], args.artifacts)
                require(result['formerHostExit']['code'] == 0, 'Former Host did not shut down normally')
                def restarted():
                    current = processes(ui.app)
                    require(len(current) <= 1, 'Duplicate scheduled desktops')
                    return current[0] if current else None
                ui.current = wait('actual K9 desktop restart', restarted, 15)
                require(ui.current['argv'][1:] == ['--daemon', '--k9'], 'K9 did not use the installed daemon entry')
                second_host = owned_host(ui, node, entry)
                require(second_host['pid'] != first_host['pid'] and same_process(external_identity), 'Restart adopted or stopped an external Host')
                if reentry:
                    require(len(scheduled_attempts(args.artifacts)) == len(before_restart) + 1,
                            'Missing or duplicate K9 recovery attempt')
                    quiet_cycles(ui, scheduler, external_identity, result, 'recovered-daemon-stable', first_launch['tracePrefix'], ui.current)
                ui.launch()
                ui.settings()
                wait('new owned Host connected', lambda: ui.control(RESTART).enabled, 35)
                result['stages'].append({'case': 'actual-k9-restart', 'desktop': ui.current, 'host': second_host,
                                         'externalUnchanged': True})
            current_host = owned_host(ui, node, entry)
            ui.click(STOP)
            wait('explicit stop reaps only owned Host', lambda: not same_process(current_host), 12)
            require(not marker.exists() and same_process(external_identity), 'Stop did not withdraw keepalive or changed external Host')
            ui.dismiss_settings()
            # --daemon deliberately remains resident; use the native tray Quit signal through
            # the existing GUI menu only when a tray is present. Here hide is expected, so
            # revoke the opt-in first and terminate only our recorded desktop for cleanup.
            if installed:
                send_signal(ui.current, signal.SIGTERM)
                result['stoppedDaemonExit'] = original_exit(ui.current['pid'], args.artifacts)
                require(result['stoppedDaemonExit']['code'] == -signal.SIGTERM, 'Unexpected daemon teardown exit')
            else:
                ui.close_window()
                result['manualDesktopExit'] = original_exit(ui.current['pid'], args.artifacts)
                require(result['manualDesktopExit']['code'] == 0, 'Manual last-window close did not exit normally')
            ui.current = None
            # Same real external Host before/after two installed entry launches.
            for attempt in range(0 if reentry else 2):
                ui.launch(url=url)
                ui.settings()
                wait('external login', lambda: any('已登录 DSH' in (n.name or n.text) for n in ui.nodes()), 25)
                for name in (STOP, RESTART, OPTION):
                    ui.state(name, False, False if name == OPTION else None)
                    ui.click(name, enabled=False)
                require(not [item for item in processes(node) if item['parentPid'] == ui.current['pid']], 'External Host was adopted')
                ui.dismiss_settings()
                ui.close_window()
                receipt = original_exit(ui.current['pid'], args.artifacts)
                require(receipt['code'] == 0 and same_process(external_identity), 'External Host changed after desktop close')
                result['stages'].append({'case': 'external-' + str(attempt + 1), 'external': external_identity,
                                         'desktopExit': receipt, 'stopEnabled': False, 'restartEnabled': False,
                                         'disabledControlAttempts': 3, 'externalUnchanged': True})
                ui.current = None
            if installed:
                if reentry:
                    quiet_cycles(ui, scheduler, external_identity, result, 'explicit-opt-out', first_launch['tracePrefix'])
                else:
                    # One fresh real scheduler cycle after opt-out, not a simulated hook call.
                    before = sum('gxde-aios-desktop.slimy' in row for path in args.artifacts.glob('exec-*.*') for row in path.read_text().splitlines())
                    wait('real post-opt-out scheduler cycle', lambda: sum('gxde-aios-desktop.slimy' in row for path in args.artifacts.glob('exec-*.*') for row in path.read_text().splitlines()) > before, 7)
                require(not processes(ui.app), 'K9 ignored explicit opt-out')
                result['postOptOutDesktopCount'] = 0
                send_signal(scheduler, signal.SIGTERM)
                result['schedulerExit'] = original_exit(scheduler['pid'], args.artifacts)
                require(result['schedulerExit']['code'] == 0, 'K9 cleanup did not complete its exit trap')
                if reentry:
                    require(not lock.exists() and not marker.exists(), 'Old scheduler or opt-in persisted')
                    # This is a real installed session-autostart prerequisite check, not a login claim.
                    dispatcher = Path('/usr/lib/x86_64-linux-gnu/openbox-xdg-autostart')
                    if dispatcher.is_file():
                        probe = sp.run([str(dispatcher), '--list', 'GXDE'], capture_output=True, timeout=5)
                        (args.artifacts / 'session-autostart.stdout').write_bytes(probe.stdout)
                        (args.artifacts / 'session-autostart.stderr').write_bytes(probe.stderr)
                        result['sessionAutostartProbe'] = {'entry': str(dispatcher), 'exit': probe.returncode,
                                                          'mode': 'list-only; no desktop-manager login executed'}
                    else:
                        result['sessionAutostartProbe'] = {'entry': str(dispatcher), 'status': 'not-installed'}
                    capsule, delivered = ui.launch_session_entry(stack)
                    wait('new session K9 lock', lock.is_file)
                    successor = wait('new session K9 identity', lambda: identity(int(lock.read_text())))
                    require(successor['pid'] != scheduler['pid'] and '/usr/bin/gxde-k9' in successor['argv'],
                            'The second entry did not start a fresh genuine scheduler')
                    first = result['launches'][0]
                    require(delivered['sessionBusSha256'] != first['sessionBusSha256']
                            and delivered['runtimeDirectory'] != first['runtimeDirectory'], 'Session boundary was not renewed')
                    require(delivered['fileSha256'] == first['fileSha256'], 'The packaged entry changed')
                    result['secondSessionScheduler'] = successor
                    quiet_cycles(ui, successor, external_identity, result, 'new-session-entry-after-opt-out', delivered['tracePrefix'])
                    require(capsule.poll() is None and not marker.exists(), 'Second session ended early or opt-in reappeared')
                    send_signal(successor, signal.SIGTERM)
                    result['secondSchedulerExit'] = original_exit(successor['pid'], args.artifacts)
                    require(result['secondSchedulerExit']['code'] == 0, 'Second scheduler cleanup failed')
                    capsule.stdin.write(b'close\n'); capsule.stdin.close()
                    require(capsule.wait(timeout=5) == 0, 'Private session capsule did not close')
            external.terminate()
            result['externalOwnerCleanupExit'] = external.wait(timeout=10)
            require(result['externalOwnerCleanupExit'] == 0, 'Independent Host cleanup did not exit normally')
            result['status'] = 'passed'
    except Exception as error:
        result['failure'] = {'type': type(error).__name__, 'message': str(error)}
        raise
    finally:
        save(args.artifacts / 'result.json', result)


def mount(*arguments):
    sp.run(['mount', *map(str, arguments)], check=True)


def shadow(root, directory, replacements, omitted=()):
    directory = Path(directory)
    name = str(directory).replace('/', '-')
    original, mirror = root / ('original' + name), root / ('mirror' + name)
    original.mkdir(); mirror.mkdir()
    mount('--bind', directory, original)
    mount('-o', 'remount,bind,ro', original)
    for source in original.iterdir():
        if source.name not in replacements and source.name not in omitted:
            target = (directory / source.name).resolve()
            if target.is_relative_to(directory):
                target = original / target.relative_to(directory)
            (mirror / source.name).symlink_to(target)
    for name, source in replacements.items():
        (mirror / name).symlink_to(source)
    mount('--bind', mirror, directory)


def namespace(args):
    for name in ('pid', 'net', 'mnt'):
        require(os.readlink('/proc/self/ns/' + name) != os.environ['GXDE_KEEPALIVE_OUTER_' + name.upper()], 'Refusing host namespace')
    require(os.readlink('/proc/1/ns/pid') == os.readlink('/proc/self/ns/pid'), 'Missing private proc mount')
    mount('--make-rprivate', '/')
    for path, mode in (('/tmp', '1777'), ('/run', '0755'), ('/mnt', '0755')):
        mount('-t', 'tmpfs', '-o', 'mode=' + mode, 'tmpfs', path)
    sockets = Path('/tmp/.X11-unix')
    sockets.mkdir(mode=0o1777)
    sockets.chmod(0o1777)
    guest = Path('/mnt/f056'); guest.mkdir()
    mount('--bind', args.root, guest)
    args.root = guest
    missing = args.case == 'missing'
    bins = {'gxde-aios-desktop': args.stage / 'usr/bin/gxde-aios-desktop'}
    if not missing:
        bins.update({name: args.stage / 'usr/bin' / name for name in ('gxde-k9', 'gxde-k9-chocker')})
    shadow(guest, '/usr/bin', bins, ('gxde-k9', 'gxde-k9-chocker'))
    shadow(guest, '/usr/share', {'gxde-k9': args.stage / 'usr/share/gxde-k9',
                                'applications': args.stage / 'usr/share/applications'})
    empty = guest / 'no-autostart'; empty.mkdir()
    shadow(guest, '/etc/xdg', {'autostart': empty if missing else args.stage / 'etc/xdg/autostart'})
    _run('ip', 'link', 'set', 'lo', 'up')
    require({item['ifname'] for item in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'}, 'Unexpected network interface')
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
           'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1',
           'QT_ACCESSIBILITY': '1', 'QML_DISABLE_DISK_CACHE': '1', 'XDG_CURRENT_DESKTOP': 'GXDE',
           'LD_LIBRARY_PATH': str(args.bernese_dir), 'QML_IMPORT_PATH': str(args.qml_root),
           'XDG_CONFIG_DIRS': '/etc/xdg', 'XDG_DATA_DIRS': '/usr/share', 'DSH_TELEMETRY_DISABLED': '1',
           'OTEL_SDK_DISABLED': 'true', 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/mnt/f056/no-system-bus'}
    for key, name in (('HOME', 'home'), ('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'), ('XDG_CACHE_HOME', 'cache'),
                      ('XDG_STATE_HOME', 'state'), ('XDG_RUNTIME_DIR', 'runtime'), ('TMPDIR', 'tmp'),
                      ('DSH_HOME', 'dsh'), ('DSH_AGENTS_HOME', 'agents')):
        path = guest / name; path.mkdir(mode=0o700)
        env[key] = str(path)
    env['M9_TEST_HOME'] = env['HOME']
    locale = guest / 'locale'; locale.mkdir()
    _run('localedef', '--no-archive', '-i', 'zh_CN', '-f', 'UTF-8', locale / 'zh_CN.UTF-8')
    env['LOCPATH'] = str(locale)
    for name in ('PID', 'NET', 'MNT'):
        env['GXDE_KEEPALIVE_OUTER_' + name] = os.environ['GXDE_KEEPALIVE_OUTER_' + name]
    # Prepare mounts as namespace-root, then map that sole UID to an ordinary
    # session UID. No host account or filesystem ownership is changed.
    command = ['/usr/bin/dbus-run-session', '--', sys.executable, '-B', str(Path(__file__).resolve()),
               *common(args), '--mode', 'worker']
    if args.case != 'root':
        command = ['/usr/bin/unshare', '--user', '--map-user=1000', '--map-group=1000', *command]
    os.execve(command[0], command, env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'k9-root', 'qml-root', 'bernese-dir', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    for name in ('stage', 'root'):
        parser.add_argument('--' + name, type=Path)
    parser.add_argument('--mode', choices=('outer', 'namespace', 'worker', 'launch', 'session-launch'), default='outer')
    parser.add_argument('--case', choices=('all', 'installed', 'missing', 'root', 'entry-reentry'), default='all')
    parser.add_argument('--entry', choices=('app', 'k9'), default='app')
    parser.add_argument('--sequence', default='0')
    parser.add_argument('--main-title', default=MAIN, help='Expected native title of the explicitly selected installed build')
    args = parser.parse_args()
    os.umask(0o077)
    if args.mode in ('launch', 'session-launch'):
        launch_entry(args)
        if args.mode == 'session-launch':
            require(sys.stdin.buffer.readline() == b'close\n', 'Private session capsule lost its supervisor')
        return
    if args.mode == 'namespace':
        namespace(args); return
    if args.mode == 'worker':
        run_worker(args); return
    for name in ('build', 'k9_root', 'qml_root', 'bernese_dir'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    args.artifacts.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts.resolve()))
    if args.stage is None:
        args.stage = output / 'payload'
        shutil.copytree(args.k9_root, args.stage, symlinks=True)
        command = ['cmake', '--install', str(args.build), '--component', 'Desktop', '--prefix', '/usr']
        with (output / 'install.log').open('wb') as log:
            installed = sp.run(command, env=dict(os.environ, DESTDIR=str(args.stage)), stdout=log, stderr=log, timeout=60)
        require(installed.returncode == 0, 'Private Desktop installation failed')
        installation = {'command': command, 'exit': installed.returncode, 'reused': False}
    else:
        args.stage = args.stage.resolve(strict=True)
        installation = {'reused': True, 'newInstallPerformed': False}
    app = args.stage / 'usr/bin/gxde-aios-desktop'
    built = args.build / 'gxde-aios-desktop'
    # CMake changes RUNPATH on installation; complete ELF bytes need not match.
    build_ids = [re.findall(r'Build ID: ([0-9a-f]+)', _run('readelf', '-n', path)) for path in (built, app)]
    require(len(build_ids[0]) == 1 and build_ids[0] == build_ids[1], 'Installed ELF build identity differs')
    installation.update(destdir=str(args.stage), buildId=build_ids[0][0], buildSha256=digest(built),
                        appSha256=digest(app), k9Sha256=digest(args.stage / 'usr/bin/gxde-k9'),
                        hookSha256=digest(args.stage / 'usr/share/gxde-k9/slimy/gxde-aios-desktop.slimy'))
    result = {'installation': installation, 'cases': {}}
    cases = ('installed', 'missing', 'root') if args.case == 'all' else (args.case,)
    for case in cases:
        args.case = case
        args.root = output / ('profile-' + case); args.root.mkdir(mode=0o700)
        args.artifacts = output / case; args.artifacts.mkdir()
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1'}
        for name in ('pid', 'net', 'mnt'):
            env['GXDE_KEEPALIVE_OUTER_' + name.upper()] = os.readlink('/proc/self/ns/' + name)
        command = ['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid',
                   '--fork', '--mount-proc', '--kill-child=KILL', sys.executable, '-B', str(Path(__file__).resolve()),
                   *common(args), '--mode', 'namespace']
        save(args.artifacts / 'command.json', command)
        with (args.artifacts / 'driver.log').open('wb') as log:
            child = sp.run(command, env=env, cwd=args.root, stdout=log, stderr=log, timeout=120)
        result['cases'][case] = {'exit': child.returncode, 'result': str(args.artifacts / 'result.json')}
        save(output / 'index.json', result)
        require(child.returncode == 0, 'Installed keepalive case failed: ' + str(args.artifacts))
    print('PASS: real installed GXDE K9, managed Host and private nonroot desktop:', output)


if __name__ == '__main__':
    main()
