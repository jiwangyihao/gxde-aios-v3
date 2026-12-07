#!/usr/bin/env python3
"""Witness the real distribution's workspace document in the shipping native Qt UI.

Run after plugin/app builds join. Requires Node 24, Xvfb, Openbox, dbus, xdotool,
python3-dbus/Pillow and user/mount/net/pid namespaces. Never uses a user display.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qsl, urlsplit

sys.dont_write_bytecode = True

from attachments.desktop import _CHECKED, _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require

PACKAGE = 'gxde-plugin-workspace'
PANEL_PATH = '/dsh-go/v1/views/' + PACKAGE + '/group'
NAMESPACES = ('net', 'mnt', 'pid')


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def records(path):
    if not path.exists():
        return []
    # The native observer appends each complete row synchronously.
    return [json.loads(row) for row in path.read_bytes().splitlines(keepends=True) if row.endswith(b'\n')]


def contained(path, parent):
    return path != parent and path.is_relative_to(parent)


def private_directory(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            'Expected an owner-only witness directory')
    require(path.resolve() == path, 'Private paths must be canonical, not symlink aliases')


def inside(rect, bounds):
    x, y, w, h = rect
    left, top, right, bottom = bounds
    return w > 0 and h > 0 and left <= x < x + w <= right and top <= y < y + h <= bottom


def scrub(text, ready):
    url = urlsplit(ready['launchUrl'])
    secrets = [ready['launchUrl'], url.fragment, *(value for _, value in parse_qsl(url.query))]
    for value in secrets:
        if value:
            text = text.replace(value, '[credential omitted]')
    text = re.sub(r'https?://[^\s<>"\']+', '[url omitted]', text)
    return re.sub(r'(?i)\b(Bearer\s+|(?:token|authorization|cookie)\s*[:=]\s*)[^\s,;]+',
                  r'\1[credential omitted]', text)


def launch_desktop(ui, ready, result):
    # Reuse the existing physical-input/AT-SPI helper, but capture stderr through
    # a redacting pipe rather than its optional raw diagnostic file.
    ui.env.update({key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'M9_TEST_HOME',
                   'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')})
    ui.home = Path(ui.env['HOME'])
    env = dict(ui.env, GXDE_DSH_LAUNCH_URL=ready['launchUrl'])
    ui.main = sp.Popen([str(ui.app), '--chat'], env=env, cwd=ui.work, stdout=sp.PIPE, stderr=sp.STDOUT)
    errors = []

    def save_output():
        try:
            with (ui.artifacts / 'desktop.log').open('w', encoding='utf-8') as log:
                for raw in ui.main.stdout:
                    log.write(scrub(raw.decode('utf-8', errors='replace'), ready))
        except Exception as error:
            errors.append(type(error).__name__)

    reader = threading.Thread(target=save_output, name='private-qt-output', daemon=True)
    reader.start()
    result['desktop'] = {'pid': ui.main.pid, 'mode': '--chat', 'executableSha256': digest(ui.app)}
    return reader, errors


def stop_desktop(ui, reader, errors, result):
    child = ui.main
    before = child.poll() if child else None
    cleanup = {'exitBeforeCleanup': before, 'cleanupRequested': child is not None and before is None,
               'naturalExitClaimed': False, 'method': 'already-exited'}
    if child and before is None:
        cleanup['method'] = 'supervisor-SIGTERM'
        child.terminate()
        try:
            child.wait(timeout=5)
        except sp.TimeoutExpired:
            cleanup['method'] = 'supervisor-SIGKILL-after-timeout'
            child.kill()
            child.wait(timeout=3)
    cleanup['returncode'] = child.returncode if child else None
    if reader:
        reader.join(timeout=3)
        cleanup['logReaderFinished'] = not reader.is_alive()
    if child and (reader is None or not reader.is_alive()):
        child.stdout.close()
    cleanup['logCaptureErrors'] = errors
    result.setdefault('cleanup', {})['desktop'] = cleanup
    ui.close()


def stop_host(host, result):
    before = host.poll()
    cleanup = {'exitBeforeCleanup': before, 'cleanupRequested': before is None,
               'naturalExitClaimed': False, 'method': 'already-exited'}
    if before is None:
        cleanup['method'] = 'supervisor-stdin-quit / stock shutdown'
        try:
            host.stdin.write(b'quit\n')
            host.stdin.flush()
            host.wait(timeout=8)
        except (BrokenPipeError, sp.TimeoutExpired):
            cleanup['method'] = 'supervisor-SIGTERM-after-timeout'
            host.terminate()
            try:
                host.wait(timeout=3)
            except sp.TimeoutExpired:
                cleanup['method'] = 'supervisor-SIGKILL-after-timeout'
                host.kill()
                host.wait(timeout=3)
    cleanup['returncode'] = host.returncode
    host.stdin.close()
    host.stdout.close()
    result.setdefault('cleanup', {})['host'] = cleanup


def visible_window(ui, title):
    result = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid),
                     '--name', '^' + re.escape(title) + '$'], text=True, stdout=sp.PIPE,
                    stderr=sp.DEVNULL, timeout=3)
    require(result.returncode in (0, 1), 'Cannot inspect the owned native windows')
    windows = result.stdout.split()
    require(len(windows) <= 1, 'Duplicate visible window: ' + title)
    return windows[0] if windows else None


def window_area(xid):
    geometry = _run('xwininfo', '-id', xid)
    x, y, width, height = [int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', geometry, re.M)[1])
                           for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
    require(x >= 0 and y >= 0 and width > 0 and height > 0, 'Native window is not on the owned screen')
    return (x, y, x + width, y + height)


def enable_workspace(ui, result):
    ui.open_desktop_route('桌面菜单', '扩展')
    ui.find('社区扩展')

    xid = ui.wait('real settings window', lambda: visible_window(ui, '工作台设置'))
    x, y, right, bottom = window_area(xid)
    width, height = right - x, bottom - y
    # Stay inside the real scroll body, above the standard dialog footer.
    viewport = (x + 16, y + 72, right - 16, bottom - 64)

    def workspace_switch():
        candidates = [node for node in ui.accessibility.nodes(ui.main.pid, role='check box')
                      if node.name == 'Workspace' and node.visible and node.enabled and inside(node.rect, viewport)]
        require(len(candidates) <= 1, 'Ambiguous Workspace control inside the settings dialog')
        return candidates[0] if candidates else None

    switch = None
    for _ in range(16):
        switch = workspace_switch()
        if switch:
            break
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', '--repeat', 3, '--delay', 80, 5)
        time.sleep(.12)
    require(switch is not None, 'The real Workspace extension switch is not reachable in settings')
    initially_enabled = bool(switch.states & _CHECKED)
    if not initially_enabled:
        sx, sy, sw, sh = switch.rect
        _run('xdotool', 'mousemove', sx + sw // 2, sy + sh // 2, 'click', 1)
        ui.wait('Workspace switch enabled by physical click',
                lambda: (current := workspace_switch()) and current.states & _CHECKED)
    result['enablement'] = {'control': switch.name, 'rect': list(switch.rect),
                            'initiallyEnabled': initially_enabled, 'enabledByPhysicalClick': not initially_enabled}
    ui.key('Escape')
    ui.absent('社区扩展')


def capture_panel(ui, area, document, request_id):
    from PIL import ImageGrab
    # Both strings are read from the shipping application's accessibility tree.
    # The expected label comes from the captured *Qt request's* real bridge response.
    label = document['data']['label']
    text = ui.find(label)
    attribution = ui.find('Plugin content · ' + PACKAGE)
    require((text.text or text.name) == label, 'Visible text differs from the bridge document')
    require(inside(text.rect, area) and inside(attribution.rect, area), 'Plugin labels lie outside the native window')
    image = ImageGrab.grab(bbox=area, xdisplay=os.environ['DISPLAY']).convert('RGB')
    x, y, w, h = text.rect
    crop = image.crop((x - area[0], y - area[1], x + w - area[0], y + h - area[1]))
    low, high = crop.convert('L').getextrema()
    require(high - low >= 30, 'Accessible plugin text did not paint visible ink')
    screenshot = ui.artifacts / 'workspace-panel.png'
    textshot = ui.artifacts / 'workspace-text.png'
    image.save(screenshot)
    crop.save(textshot)
    visible = {'requestId': request_id, 'source': 'Read-only AT-SPI from the shipping Qt PID; physical X11 screenshot',
               'nodes': [{'name': node.name, 'text': node.text, 'rect': list(node.rect),
                          'states': node.states, 'interfaces': sorted(node.interfaces)} for node in (attribution, text)],
               'windowBounds': list(area), 'screenshot': screenshot.name, 'textCrop': textshot.name,
               'screenshotSha256': hashlib.sha256(screenshot.read_bytes()).hexdigest(),
               'textCropSha256': hashlib.sha256(textshot.read_bytes()).hexdigest()}
    write_json(ui.artifacts / 'visible-plugin.json', visible)
    return visible


def exercise(args, root):
    private_directory(root)
    require(Path.cwd() == root and os.environ['HOME'] == os.environ['M9_TEST_HOME'], 'Private profile is not active')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ and 'XAUTHORITY' not in os.environ,
            'Refusing an inherited desktop')
    identities = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
    require(all(identities[name] != os.environ['GXDE_DISTRIBUTION_OUTER_' + name.upper()] for name in NAMESPACES),
            'Private network/mount/PID namespaces are required')
    require(os.readlink('/proc/1/ns/pid') == identities['pid'], 'Private /proc is required')
    require({row['ifname'] for row in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'},
            'The witness must have no external network interface')
    result = {'status': 'failed', 'scope': 'Real distribution, stock web/base profile, shipping Qt XCB/software native plugin renderer',
              'isolation': identities, 'claims': {'portalTodoStorageMigration': False, 'naturalProductExit': False},
              'stage': 'start-stock-distribution'}
    host_dir = root / 'host'; host_dir.mkdir(mode=0o700)
    receipts = args.artifacts / 'host'; receipts.mkdir(mode=0o700)
    wire_file = receipts / 'requests.jsonl'
    try:
        with ExitStack() as stack:
            host_env = dict(os.environ)
            for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
                host_env.pop(key, None)
            host = sp.Popen([str(args.node), str(args.host), str(host_dir), str(receipts)], env=host_env, cwd=root,
                            stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0,
                            stderr=stack.enter_context((args.artifacts / 'host-launch.log').open('wb')))
            stack.callback(stop_host, host, result)
            require(line(host.stdout.fileno(), 35) == 'DISTRIBUTION_HOST_READY', 'Stock distribution did not become ready')
            ready_file = host_dir / 'ready.json'
            info = ready_file.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
                    'Authenticated readiness must be in an owner-only 0600 file')
            ready = json.loads(ready_file.read_bytes())
            url = urlsplit(ready['launchUrl'])
            require(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and not url.username,
                    'Refusing a non-private host URL')
            startup = json.loads((receipts / 'startup.json').read_bytes())
            require(startup['profile'] == 'web' and '@deepseek-ai/dsh-base' in startup['startedBundles']
                    and not startup['browserUse'], 'Witness did not boot the official distribution profile')
            result['hostStartup'] = startup
            result['stage'] = 'start-shipping-qt'
            boot_display(stack, root, isolated_socket_dir=True)
            work = root / 'ui'; work.mkdir(mode=0o700); _private_environment(work)
            ui = _Desktop(args.app, args.app, work, {}, ready, args.artifacts)
            reader, log_errors = None, []
            stack.callback(lambda: stop_desktop(ui, reader, log_errors, result))
            reader, log_errors = launch_desktop(ui, ready, result)
            ui.wait('shipping desktop executable', lambda: (Path('/proc') / str(ui.main.pid) / 'exe').exists())
            require((Path('/proc') / str(ui.main.pid) / 'exe').resolve() == args.app, 'Not the supplied shipping executable')
            def owned_main_window():
                found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid), '--name', '.'],
                               stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, timeout=3)
                windows = [window for window in found.stdout.split()
                           if '_NET_WM_WINDOW_TYPE_NORMAL' in _run('xprop', '-id', window, '_NET_WM_WINDOW_TYPE')]
                require(len(windows) <= 1, 'Ambiguous visible main window in the owned Qt process')
                return (windows[0], _run('xdotool', 'getwindowname', windows[0]).strip()) if windows else None

            xid, title = ui.wait('owned mapped main window', owned_main_window)
            require(int(_run('xdotool', 'getwindowpid', xid)) == ui.main.pid, 'Window belongs to another process')
            _run('xdotool', 'windowsize', '--sync', xid, 1450, 920,
                 'windowmove', '--sync', xid, 12, 25, 'windowraise', xid, 'windowfocus', '--sync', xid)
            result['desktop']['observedTitle'] = title
            geometry = _run('xwininfo', '-id', xid)
            x, y, width, height = [int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', geometry, re.M)[1])
                                   for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
            area = (x, y, x + width, y + height)
            result['desktop']['xid'] = xid
            ui.find('DSH 已连接')
            ui.click('打开会话：' + ready['sessionTitle'])
            ui.find('当前会话：' + ready['sessionTitle'])
            result['stage'] = 'enable-native-workspace'
            ui.wait('actual Qt contribution discovery', lambda: any(row.get('workspaceContribution')
                    for row in records(wire_file) if row['phase'] == 'response'))
            before = records(wire_file)
            require(not any(row['path'] == PANEL_PATH for row in before), 'A group view was requested before the actual panel control')
            contribution = next(row['workspaceContribution'] for row in before if row.get('workspaceContribution'))
            require(contribution['state'] == 'ok' and contribution['native']
                    and any(panel['id'] == 'group' and panel['ready'] for panel in contribution['contributes']['panels']),
                    'Qt did not discover a ready native workspace panel')
            enable_workspace(ui, result)
            result['stage'] = 'open-genuine-group-panel'
            clicked_at = int(time.time() * 1000)
            def panel_action():
                controls = [node for node in ui.accessibility.nodes(ui.main.pid, role='push button')
                            if node.visible and node.enabled and node.name == 'Workspace']
                require(len(controls) <= 1, 'Ambiguous native Workspace panel button')
                return controls[0] if controls else None

            control = ui.wait('native Workspace panel button', panel_action)
            cx, cy, cw, ch = control.rect
            _run('xdotool', 'mousemove', cx + cw // 2, cy + ch // 2, 'click', 1)
            result['panelControl'] = {'name': control.name, 'rect': list(control.rect), 'clickedAt': clicked_at}

            def panel_response():
                return next((row for row in records(wire_file) if row['phase'] == 'response' and row['path'] == PANEL_PATH
                             and row['at'] >= clicked_at), None)

            response = ui.wait('real Qt group-view response', panel_response)
            require(response['statusCode'] == 200 and 'document' in response and not response.get('captureError'),
                    'The real bridge did not deliver a readable workspace document')
            request = next(row for row in records(wire_file) if row['requestId'] == response['requestId'] and row['phase'] == 'request')
            require(request['method'] == 'GET' and request['query'].get('sessionId') == ready['sessionId'],
                    'The group-view request did not carry the selected native session')
            document = response['document']
            require(document['v'] == 1 and document['pkg'] == PACKAGE and document['id'] == 'group', 'Wrong plugin document identity')
            require(document['view']['type'] == 'text' and document['view']['text'] == {'$': 'data.label'}
                    and document['data']['label'] == 'Code workspace', 'The workspace document is not its real native data binding')
            result['stage'] = 'read-visible-plugin-document'
            ui.find('Reload panel')
            _run('xdotool', 'mousemove', x + 20, y + 20)
            result['visible'] = capture_panel(ui, area, document, response['requestId'])
            result['viewReceipt'] = {'request': request, 'response': response}
            write_json(args.artifacts / 'view-receipt.json', result['viewReceipt'])
            require(host.poll() is None and ui.main.poll() is None, 'A product exited before evidence collection completed')
            result.update(status='passed', stage='witness-collected')
        cleanup = result['cleanup']
        lifecycle = records(receipts / 'lifecycle.jsonl')
        require(cleanup['host']['returncode'] == 0 and any(row['phase'] == 'stock-shutdown-returned' for row in lifecycle),
                'Stock host cleanup did not complete; this is not a natural product exit claim')
        require(cleanup['desktop']['logReaderFinished'] and not cleanup['desktop']['logCaptureErrors'], 'Qt diagnostic capture failed')
        result['stage'] = 'complete'
    except Exception as error:
        result['status'] = 'failed'
        result['failure'] = {'stage': result['stage'], 'type': type(error).__name__,
                             'check': str(error) if isinstance(error, AssertionError) else type(error).__name__}
        print(json.dumps(result['failure'], ensure_ascii=False), file=sys.stderr)
    finally:
        write_json(args.artifacts / 'result.json', result)
    return 0 if result['status'] == 'passed' else 1


def argv_for(args):
    command = [sys.executable, '-B', str(Path(__file__).resolve())]
    for key in ('app', 'node', 'host', 'artifacts'):
        command += ['--' + key, str(getattr(args, key))]
    if args.qt_prefix:
        command += ['--qt-prefix', str(args.qt_prefix)]
    return command


def prepare(args, root):
    lane = Path(os.environ['M9_LANE'])
    private_directory(root)
    require(Path.cwd() == root, 'Private launcher directory mismatch')
    require(not any(key in os.environ for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS')),
            'Refusing inherited display/auth/session-bus state')
    for name in NAMESPACES:
        require(os.readlink('/proc/self/ns/' + name) != os.environ['GXDE_DISTRIBUTION_OUTER_' + name.upper()],
                'Refusing to mount or start a desktop in an outer namespace')
    _run('mount', '--make-rprivate', '/')
    # Hide earlier lane profiles without reading, changing or deleting them.
    _run('mount', '-t', 'tmpfs', '-o', 'mode=0700,nosuid,nodev', 'tmpfs', lane / 'profile')
    temporary = root / 'tmp'; temporary.mkdir(mode=0o700)
    # A short in-lane TMPDIR keeps Qt's 34-byte local-server name below sun_path.
    # /tmp is a private alias backed by this same lane directory, not the host's /tmp.
    _run('mount', '--bind', temporary, lane / 'tmp' / 't')
    _run('mount', '--bind', temporary, '/tmp')
    (temporary / '.X11-unix').mkdir(mode=0o1777)
    (temporary / '.X11-unix').chmod(0o1777)
    home = Path(os.environ['M9_TEST_HOME'])
    paths = {'HOME': home, 'USERPROFILE': home, 'DSH_HOME': lane / 'profile' / 'dsh',
             'DSH_AGENTS_HOME': lane / 'profile' / 'agents', 'XDG_CONFIG_HOME': home / 'config',
             'XDG_CACHE_HOME': home / 'cache', 'XDG_DATA_HOME': home / 'data', 'XDG_STATE_HOME': home / 'state',
             'TMPDIR': lane / 'tmp' / 't', 'XDG_RUNTIME_DIR': lane / 'tmp' / 't' / 'r'}
    for key, path in paths.items():
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.environ[key] = str(path)
    os.environ['DBUS_SYSTEM_BUS_ADDRESS'] = 'unix:path=' + str(root / 'no-system-bus')
    _run('ip', 'link', 'set', 'lo', 'up')
    require({row['ifname'] for row in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'}, 'Unexpected external interface')
    os.execvp('dbus-run-session', ['dbus-run-session', '--', *argv_for(args), '--worker', str(root)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('app', 'node', 'artifacts'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--host', type=Path, default=Path(__file__).resolve().parents[2] / 'gxde-aios-plugins/test/distribution-ui-host.mjs')
    parser.add_argument('--qt-prefix', type=Path, help='Optional installed Qt prefix containing lib/, plugins/ and qml/')
    parser.add_argument('--namespace', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for key in ('app', 'node', 'host'):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    if args.qt_prefix:
        args.qt_prefix = args.qt_prefix.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if args.namespace:
        prepare(args, args.namespace.resolve(strict=True))
    if args.worker:
        return exercise(args, args.worker.resolve(strict=True))
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).absolute()
    require(contained(home, lane / 'profile') and home.resolve() == home, 'M9_TEST_HOME must be private to this lane profile')
    require(contained(args.artifacts, lane), 'Evidence must stay beneath M9_LANE')
    require(os.access(args.app, os.X_OK) and os.access(args.node, os.X_OK), 'Built shipping app and Node 24 executable required')
    for command in ('unshare', 'mount', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox', 'xdotool', 'xprop', 'xwininfo', 'xdpyinfo'):
        require(shutil.which(command), 'Missing focused-witness prerequisite: ' + command)
    for directory in (lane / 'profile', lane / 'run', lane / 'tmp' / 't', args.artifacts):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        require(directory.resolve() == directory, 'Refusing a symlinked lane directory')
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    print('Distribution UI evidence:', args.artifacts, flush=True)
    with tempfile.TemporaryDirectory(prefix='dui-', dir=lane / 'run') as directory:
        root = Path(directory)
        env = {'PATH': str(args.node.parent) + ':/usr/bin:/bin', 'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8',
               'M9_LANE': str(lane), 'M9_TEST_HOME': str(home), 'PYTHONDONTWRITEBYTECODE': '1', 'CI': 'true',
               'HOME': str(home), 'USERPROFILE': str(home),
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'QT_SCALE_FACTOR': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0',
               'CHOKIDAR_USEPOLLING': 'true'}
        env.update({'GXDE_DISTRIBUTION_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        if args.qt_prefix:
            for key, subdir in (('LD_LIBRARY_PATH', 'lib'), ('QT_PLUGIN_PATH', 'plugins'), ('QML2_IMPORT_PATH', 'qml')):
                path = args.qt_prefix / subdir
                require(path.is_dir(), 'Installed Qt prefix is missing ' + subdir)
                env[key] = str(path)
        command = ['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '--mount-proc',
                   '--kill-child=KILL', *argv_for(args), '--namespace', str(root)]
        timed_out = False
        with (args.artifacts / 'launcher.log').open('wb') as log:
            child = sp.Popen(command, cwd=root, env=env, stdout=log, stderr=sp.STDOUT, start_new_session=True)
            try:
                child.wait(timeout=140)
            except sp.TimeoutExpired:
                timed_out = True
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except sp.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
        write_json(args.artifacts / 'launcher-exit.json', {'returncode': child.returncode, 'timedOut': timed_out,
                   'scope': 'Private namespace supervisor, not a natural Qt/DSH product-exit result'})
    result_file = args.artifacts / 'result.json'
    if child.returncode != 0 or timed_out or not result_file.exists():
        print('FAIL: private distribution witness did not complete; see launcher.log and result.json', file=sys.stderr)
        return 1
    require(json.loads(result_file.read_bytes())['status'] == 'passed', 'Native plugin witness failed')
    print('PASS: real workspace document rendered by the shipping native Qt app; cleanup exits recorded separately')
    return 0


if __name__ == '__main__':
    sys.exit(main())
