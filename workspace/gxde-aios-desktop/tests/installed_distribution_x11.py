#!/usr/bin/env python3
"""Install, relocate and physically exercise the owned official DSH/browser lifecycle."""
import argparse
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

sys.dont_write_bytecode = True
from attachments.desktop import _CHECKED, _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require
from distribution_x11 import digest, private_directory, records, write_json

START, RESTART, STOP = '启动本机引擎', '重启本机引擎', '停止本机引擎'
BROWSER = '本次启用隔离浏览器工具'
NAMESPACES = ('net', 'mnt', 'pid')
TITLE = 'Installed browser witness'


def identity(pid):
    root = Path('/proc') / str(pid)
    fields = (root / 'stat').read_text().rsplit(') ', 1)[1].split()
    return {'pid': int(pid), 'startTicks': int(fields[19]), 'state': fields[0], 'parentPid': int(fields[1]),
            'executable': str((root / 'exe').resolve(strict=True)),
            'argv': [os.fsdecode(value) for value in (root / 'cmdline').read_bytes().split(b'\0') if value]}


def gone(process):
    try:
        fields = (Path('/proc') / str(process['pid']) / 'stat').read_text().rsplit(') ', 1)[1].split()
    except FileNotFoundError:
        return True
    return int(fields[19]) != process['startTicks']


def browser_processes(runtime, browser):
    found = []
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal():
            continue
        try:
            process = identity(path.name)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        executable = Path(process['executable'])
        args = process['argv']
        if browser.parent in executable.parents:
            process['role'] = 'chromium'
        elif len(args) > 1 and args[1].endswith('/@playwright/mcp/cli.js') and Path(args[1]).resolve().is_relative_to(runtime):
            process['role'] = 'mcp'
        else:
            continue
        found.append(process)
    return found


def control(ui, name, role='push button', enabled=None):
    def find():
        candidates = [node for node in ui.accessibility.nodes(ui.main.pid, role=role)
                      if node.visible and node.name == name]
        require(len(candidates) <= 1, 'Ambiguous owned control: ' + name)
        node = candidates[0] if candidates else None
        return node if node and (enabled is None or node.enabled == enabled) else None
    return ui.wait(name, find)


def click(ui, name, role='push button'):
    node = control(ui, name, role, True)
    x, y, width, height = node.rect
    _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
    return node


def settings(ui):
    if not any(node.name == START for node in ui.nodes()):
        ui.click('DSH 已连接' if any(node.name == 'DSH 已连接' for node in ui.nodes()) else '连接 DSH')
    ui.find('桌面管理的本机引擎')


def leave_settings(ui):
    ui.key('Escape')
    ui.absent('桌面管理的本机引擎')


def browser_choice(ui, value):
    checkbox = control(ui, BROWSER, 'check box', True)
    if bool(checkbox.states & _CHECKED) != value:
        click(ui, BROWSER, 'check box')
    ui.wait('explicit browser choice', lambda: bool(control(ui, BROWSER, 'check box').states & _CHECKED) == value)


def capture(ui, directory, name):
    from PIL import ImageGrab
    xid = ui.installed_xid
    raw = _run('xwininfo', '-id', xid)
    x, y, width, height = [int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', raw, re.M)[1])
                           for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
    path = directory / (name + '.png')
    ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']).save(path)
    nodes = [{'name': node.name, 'text': node.text, 'rect': list(node.rect), 'states': node.states,
              'enabled': node.enabled, 'interfaces': sorted(node.interfaces)} for node in ui.nodes()]
    write_json(directory / (name + '.json'), {'pid': ui.main.pid, 'xid': xid, 'nodes': nodes,
                                             'image': path.name, 'sha256': digest(path)})
    return {'stage': name, 'image': path.name, 'sha256': digest(path)}


def mounted(root):
    return [row for row in records(root / 'host-events.jsonl') if row['kind'] == 'mounted']


def observer(root, mount, command='state'):
    ready = next(row for row in records(root / 'host-events.jsonl')
                 if row['kind'] == 'observer-ready' and row['pid'] == mount['pid'])
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
        stream.settimeout(4)
        stream.connect(ready['socketPath'])
        pid, uid, _ = struct.unpack('3i', stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
        require(pid == mount['pid'] and uid == os.getuid(), 'Observer does not belong to the installed host')
        stream.sendall((command + '\n').encode())
        raw = bytearray()
        while b'\n' not in raw:
            chunk = stream.recv(4096)
            require(chunk and len(raw) + len(chunk) < 16384, 'Incomplete private observer response')
            raw.extend(chunk)
    value = json.loads(raw)
    require(value['pid'] == mount['pid'], 'Observer process changed')
    return value


class NativeApi:
    def __init__(self, launch):
        url = urlsplit(launch)
        require(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port, 'Non-local native host')
        self.port = url.port
        self.origin = 'http://127.0.0.1:' + str(url.port)
        peer = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            peer.request('GET', (url.path or '/') + '?' + url.query)
            response = peer.getresponse()
            self.cookie = next((value.split(';')[0] for key, value in response.getheaders()
                                if key.lower() == 'set-cookie' and value.startswith('dsh-auth-')), None)
            response.read()
            require(response.status in (302, 303) and self.cookie, 'Native login did not issue its cookie')
        finally:
            peer.close()

    def request(self, method, args, authenticated=True):
        ident = str(uuid4())
        headers = {'Content-Type': 'application/json', 'Origin': self.origin}
        if authenticated:
            headers['Cookie'] = self.cookie
        peer = http.client.HTTPConnection('127.0.0.1', self.port, timeout=8)
        try:
            body = {'type': 'client-request', 'method': method, 'rpcId': ident, 'payload': {'args': args}}
            peer.request('POST', '/api/' + method, json.dumps(body), headers)
            response = peer.getresponse()
            raw = response.read(2 * 1024 * 1024)
            return response.status, raw, ident
        finally:
            peer.close()

    def rpc(self, method, args):
        status, raw, ident = self.request(method, args)
        require(status == 200, 'Authenticated native RPC rejected: ' + method)
        value = json.loads(raw)
        require(value.get('rpcId') == ident and value.get('result', {}).get('ok') is True,
                'Native RPC returned an error: ' + method)
        return value['result']['value']


def start_owned(ui, root, runtime, manifest, enabled):
    settings(ui)
    previous = len(mounted(root))
    click(ui, START)
    mount = ui.wait('new installed host generation', lambda: mounted(root)[previous] if len(mounted(root)) > previous else None, 35)
    control(ui, START, enabled=False)
    control(ui, STOP, enabled=True)
    control(ui, RESTART, enabled=True)
    checkbox = control(ui, BROWSER, 'check box', False)
    require(bool(checkbox.states & _CHECKED) == enabled, 'Running browser selection changed')
    state = observer(root, mount)
    require(state['provider'] == ('playwright-mcp' if enabled else None), 'Actual browser provider differs from user choice')
    require('@deepseek-ai/dsh-base' in state['nativeBundles'] and all(state['services'].values()), 'Wrong installed distribution')
    process = identity(mount['pid'])
    require(process['parentPid'] == ui.main.pid, 'Host was not started by the real desktop')
    require(Path(process['executable']) == (runtime / manifest['node']).resolve(), 'Source or alternate Node was launched')
    require(Path(process['argv'][1]).resolve() == (runtime / manifest['entry']).resolve(), 'Source or alternate CLI was launched')
    require(('--browser-use' in process['argv']) == enabled, 'CLI browser flag differs from user choice')
    return mount, process, state


def stop_owned(ui, root, host, resources, port, profiles=()):
    settings(ui)
    click(ui, STOP)
    ui.wait('owned host and browser resources reaped', lambda: all(gone(value) for value in [host, *resources]), 15)
    ui.wait('isolated Chromium temporary profiles removed', lambda: all(not path.exists() for path in profiles))
    control(ui, START, enabled=True)
    control(ui, STOP, enabled=False)
    rows = records(root / 'host-events.jsonl')
    disposed = [index for index, row in enumerate(rows) if row['kind'] == 'disposed' and row['pid'] == host['pid']]
    exited = [index for index, row in enumerate(rows) if row['kind'] == 'process-exit' and row['pid'] == host['pid'] and row['code'] == 0]
    require(len(disposed) == len(exited) == 1 and disposed[0] < exited[0], 'Stock disposal and normal host exit were not observed')
    with socket.socket() as connection:
        connection.settimeout(1)
        require(connection.connect_ex(('127.0.0.1', port)) != 0, 'Stopped host listener remains open')
    return {'userAction': STOP, 'host': host, 'resources': resources, 'allGone': True,
            'temporaryBrowserProfiles': [str(path) for path in profiles], 'profilesRemovedBeforeFixtureCleanup': True,
            'stockDisposedBeforeExit': True, 'hostExit': 0, 'listenerClosed': True, 'fixtureCleanup': False}


def install(args, root, result):
    prefix, destdir = root / 'prefix-guard', root / 'destdir'
    prefix.mkdir(mode=0o700); destdir.mkdir(mode=0o700)
    command = ['cmake', '--install', str(args.build), '--component', 'Desktop', '--prefix', str(prefix)]
    with (args.artifacts / 'install.log').open('wb') as log:
        completed = sp.run(command, env=dict(os.environ, DESTDIR=str(destdir)), stdout=log, stderr=log, timeout=120)
    require(completed.returncode == 0 and not any(prefix.iterdir()), 'PREFIX/DESTDIR installation failed or escaped')
    staged = destdir / prefix.relative_to('/')
    for path in destdir.rglob('*'):
        if path.is_file() or path.is_symlink():
            require(path.resolve().is_relative_to(staged), 'Install output escapes the guarded prefix')
    relocated = root / 'relocated installation'
    staged.rename(relocated)
    runtime = relocated / args.libexecdir / 'gxde-aios/host'
    manifest = json.loads((runtime / 'gxde-host-runtime.json').read_bytes())
    node, browser = (runtime / manifest['node']).resolve(strict=True), (runtime / manifest['browserExecutable']).resolve(strict=True)
    app = (relocated / args.bindir / 'gxde-aios-desktop').resolve(strict=True)
    require(all(path.is_relative_to(relocated) for path in (node, browser, app)), 'Installed paths escape relocation')
    result['installation'] = {'command': command, 'destdir': str(destdir), 'exit': completed.returncode,
                              'originalPrefix': str(staged), 'relocatedPrefix': str(relocated),
                              'runtimeManifest': manifest, 'appSha256': digest(app), 'nodeSha256': digest(node)}
    for path in (args.source_root, args.payload):
        _run('mount', '-t', 'tmpfs', '-o', 'mode=0755,nosuid,nodev', 'tmpfs', path)
        require(not any(path.iterdir()), 'Source/preparation directory was not hidden')
    result['installation']['sourceAndPayloadHidden'] = True
    return app, runtime, manifest, node, browser


def launch_ui(app, runtime, fixture_root, project, root, artifacts, result):
    work = root / 'gui'; work.mkdir(mode=0o700)
    _private_environment(work)
    ui = _Desktop(app, app, work, {}, {}, artifacts)
    ui.env.update({key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'M9_TEST_HOME', 'DSH_HOME', 'DSH_AGENTS_HOME',
                  'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR')})
    ui.env.update(GXDE_INSTALLED_RUNTIME=str(runtime), GXDE_INSTALLED_WITNESS_ROOT=str(fixture_root))
    for key in ('GXDE_DSH_NODE', 'GXDE_DSH_CLI', 'GXDE_DSH_LAUNCH_URL', 'NODE_OPTIONS', 'NODE_PATH'):
        ui.env.pop(key, None)
    ui.main = sp.Popen([str(app), '--chat'], env=ui.env, cwd=project, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT)
    def read_output():
        with (artifacts / 'desktop.log').open('w', encoding='utf-8') as log:
            for raw in ui.main.stdout:
                text = re.sub(r'https?://[^\s<>"\']+', '[url omitted]', raw.decode('utf-8', errors='replace'))
                log.write(text)
    reader = threading.Thread(target=read_output, daemon=True); reader.start()
    ui.wait('installed Qt executable', lambda: Path('/proc', str(ui.main.pid), 'exe').exists())
    require(Path('/proc', str(ui.main.pid), 'exe').resolve() == app, 'Not the installed Qt executable')
    def window():
        found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid), '--name', '.'],
                       stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, timeout=3)
        candidates = [value for value in found.stdout.split()
                      if '_NET_WM_WINDOW_TYPE_NORMAL' in _run('xprop', '-id', value, '_NET_WM_WINDOW_TYPE')]
        require(len(candidates) <= 1, 'Ambiguous installed main window')
        return candidates[0] if candidates else None
    ui.installed_xid = ui.wait('installed mapped main window', window)
    _run('xdotool', 'windowsize', '--sync', ui.installed_xid, 1450, 920,
         'windowmove', '--sync', ui.installed_xid, 12, 25, 'windowraise', ui.installed_xid, 'windowfocus', '--sync', ui.installed_xid)
    result['desktop'] = identity(ui.main.pid)
    return ui, reader


def wait_failure(ui, before):
    def failure():
        texts = {node.text or node.name for node in ui.nodes()} - before
        return next((text for text in texts if re.search('缺失|缺少|路径越界|未找到|意外退出|无法启动|启动失败', text)), None)
    text = ui.wait('real installed dependency refusal', failure)
    control(ui, START, enabled=True); control(ui, STOP, enabled=False)
    return text


def dependency_failure(ui, root, runtime, manifest, browser, result, artifacts):
    settings(ui)
    browser_choice(ui, True)
    package = (runtime / 'node_modules/@deepseek-ai/dsh-experimental-browser-use-playwright-mcp').resolve(strict=True)
    require(package.is_relative_to(runtime), 'Missing-package target escapes the installed runtime')
    empty = root / 'missing-package'; empty.mkdir(mode=0o700)
    before_count = len(mounted(root)); before = {node.text or node.name for node in ui.nodes()}
    _run('mount', '--bind', empty, package)
    try:
        require(not (package / 'package.json').exists(), 'Package is not genuinely absent in the private view')
        click(ui, START)
        message = wait_failure(ui, before)
        require(len(mounted(root)) == before_count and not browser_processes(runtime, browser), 'Missing package started a usable host/browser')
        command = [str((runtime / manifest['node']).resolve()), str(runtime / manifest['entry']), 'web', '--browser-use', '--port', '0']
        completed = sp.run(command, env=ui.env, cwd=root, stdout=sp.PIPE, stderr=sp.PIPE, timeout=12)
        require(completed.returncode != 0 and b'dsh web: ' not in completed.stdout
                and b'dsh-experimental-browser-use-playwright-mcp' in completed.stderr, 'Installed CLI hid its missing dependency')
        (artifacts / 'missing-package.stderr').write_bytes(completed.stderr)
        result['missingPackage'] = {'uiMessage': message, 'cliExit': completed.returncode,
                                    'ordinaryResolutionFailure': True, 'noAlternateHost': True}
        result['screenshots'].append(capture(ui, artifacts, '06-missing-package-refusal'))
    finally:
        _run('umount', package)
    missing_node = root / 'missing-node'; missing_node.write_bytes(b''); missing_node.chmod(0o600)
    node = (runtime / manifest['node']).resolve(strict=True)
    before = {entry.text or entry.name for entry in ui.nodes()}
    _run('mount', '--bind', missing_node, node)
    try:
        click(ui, START)
        message = wait_failure(ui, before)
        require(len(mounted(root)) == before_count and not browser_processes(runtime, browser), 'Missing Node fell back to another host')
        result['missingNode'] = {'uiMessage': message, 'noAlternateHost': True, 'manifestNodeExecutable': os.access(node, os.X_OK)}
        require(not result['missingNode']['manifestNodeExecutable'], 'Node negative did not remove executable availability')
        result['screenshots'].append(capture(ui, artifacts, '07-missing-node-refusal'))
    finally:
        _run('umount', node)


def journey(args, root, stack, result):
    app, runtime, manifest, node, browser = install(args, root, result)
    fixture_root = root / 'observer'; fixture_root.mkdir(mode=0o700)
    project = root / 'project'; project.mkdir(mode=0o700)
    receiver_log = stack.enter_context((args.artifacts / 'receiver.log').open('wb'))
    receiver = sp.Popen([str(node), str(root / 'fixtures/installed-browser-receiver.mjs'), str(fixture_root), str(args.artifacts)],
                        env=os.environ, cwd=project, stdin=sp.PIPE, stdout=sp.PIPE, stderr=receiver_log)
    def stop_receiver():
        if receiver.poll() is None:
            try:
                receiver.stdin.write(b'quit\n'); receiver.stdin.flush(); receiver.wait(timeout=5)
            except (BrokenPipeError, sp.TimeoutExpired):
                receiver.kill(); receiver.wait(timeout=3)
        result['receiverCleanup'] = {'exit': receiver.returncode, 'fixtureCleanup': True}
        receiver.stdin.close(); receiver.stdout.close()
    stack.callback(stop_receiver)
    require(line(receiver.stdout.fileno(), 10) == 'INSTALLED_RECEIVER_READY', 'Local receiver did not start')
    setup = json.loads((fixture_root / 'receiver.json').read_bytes())
    disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
                'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
                'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis']
    patches = [{ 'id': value, 'disabled': True } for value in disabled] + setup['patches'] + [
        {'id': 'web-runtime', 'config': {'openBrowser': False, 'printUrl': True, 'surfaceContext': False}},
        {'id': 'session-controller', 'config': {'nativeOpen': False}},
        {'insert': [{'id': 'gxde-installed-lifecycle-observer', 'name': str(root / 'fixtures/installed-host-observer.mjs')}]}]
    patch = Path(os.environ['DSH_HOME']) / 'cordis.patch.yml'
    patch.write_text(json.dumps(patches), encoding='utf-8'); patch.chmod(0o600)
    boot_display(stack, root, isolated_socket_dir=True)
    ui, reader = launch_ui(app, runtime, fixture_root, project, root, args.artifacts, result)
    def stop_ui():
        before = ui.main.poll()
        ui.close(); reader.join(timeout=3)
        result['desktopCleanup'] = {'exitBeforeCleanup': before, 'exit': ui.main.returncode,
                                    'fixtureCleanup': True, 'naturalWindowExitClaimed': False}
        ui.main.stdout.close()
    stack.callback(stop_ui)
    try:
        result['stage'] = 'default-off-start'
        settings(ui)
        require(not control(ui, BROWSER, 'check box', True).states & _CHECKED, 'Browser was enabled by default')
        result['screenshots'].append(capture(ui, args.artifacts, '01-default-off'))
        mount, host, state = start_owned(ui, fixture_root, runtime, manifest, False)
        require(not browser_processes(runtime, browser), 'Default-off launch created browser resources')
        result['defaultOff'] = {'provider': state['provider'], 'host': host, 'services': state['services']}
        result['defaultStop'] = stop_owned(ui, fixture_root, host, [], state['port'])
        result['stage'] = 'explicit-enable'
        browser_choice(ui, True)
        result['screenshots'].append(capture(ui, args.artifacts, '02-explicit-browser-choice'))
        mount, host, state = start_owned(ui, fixture_root, runtime, manifest, True)
        login = observer(fixture_root, mount, 'login')
        api = NativeApi(login['launchUrl']); del login
        workspace = api.rpc('workspace/create', {'request': {'path': str(project)}})['workspace']['workspaceId']
        session = api.rpc('session/create', {'request': {'workspaceId': workspace, 'agentPreset': 'standard'}})['sessionId']
        api.rpc('session/rename', {'request': {'sessionId': session, 'title': TITLE}})
        api.rpc('session/selectModel', {'request': {'sessionId': session, 'provider': setup['provider'], 'model': setup['model']}})
        before = api.rpc('session/state', {'request': {'sessionId': session}})
        status, _, _ = api.request('session/prompt', {'request': {'sessionId': session, 'requestId': str(uuid4()),
                                  'mode': 'queue', 'content': [{'type': 'text', 'text': setup['prompt']}]}}, False)
        after = api.rpc('session/state', {'request': {'sessionId': session}})
        denied_state = observer(fixture_root, mount)
        require(status == 401 and before['cursor'] == after['cursor']
                and denied_state['counters'] == {'modelCalls': 0, 'toolAttempts': 0, 'approvalRequests': 0},
                'Unauthenticated request reached native execution')
        result['nativeRefusal'] = {'httpStatus': status, 'sessionUnchanged': True, 'counters': denied_state['counters']}
        result['stage'] = 'physical-native-read'
        leave_settings(ui)
        ui.click('打开会话：' + TITLE)
        ui.find('当前会话：' + TITLE)
        editor = ui.find('消息草稿')
        x, y, width, height = editor.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        ui.key('ctrl+a')
        typed = sp.run(['xdotool', 'type', '--clearmodifiers', '--file', '-'], input=setup['prompt'].encode(), timeout=5)
        require(typed.returncode == 0, 'Physical prompt input failed')
        ui.click('发送')
        ui.wait('snapshot-derived answer visibly returned to Qt',
                lambda: any('Installed browser read: ' + setup['marker'] in (node.text or node.name) for node in ui.nodes()), 25)
        def completed_receiver():
            value = json.loads((args.artifacts / 'receiver-result.json').read_bytes())
            require(not value.get('failure'), 'The real loopback receiver reported a failure')
            return value if value['completed'] else None
        receiver_result = ui.wait('completed real snapshot receiver', completed_receiver)
        require(receiver_result['completed'] and receiver_result['modelRequests'] == 3 and receiver_result['pageRequests'] == 1,
                'Real installed navigation/snapshot sequence did not finish')
        state = observer(fixture_root, mount)
        require(state['counters'] == {'modelCalls': 3, 'toolAttempts': 2, 'approvalRequests': 0}, 'Native tool/approval observations differ')
        resources = browser_processes(runtime, browser)
        require(any(row['role'] == 'mcp' for row in resources) and any(row['role'] == 'chromium' for row in resources),
                'No real installed MCP/Chromium resources were present before Stop')
        profiles = sorted({Path(value) for process in resources
                           for value in re.findall(r'--user-data-dir=([^\s]+)', ' '.join(process['argv']))})
        require(profiles and all(path.is_dir() and path.resolve().is_relative_to(Path('/tmp').resolve()) for path in profiles),
                'No private Chromium temporary profile was observed before Stop')
        result['read'] = {'host': host, 'provider': state['provider'], 'receiver': receiver_result,
                          'nativeCounters': state['counters'], 'perToolApproval': 'not-requested',
                          'approvalGrantClaimed': False, 'resourcesBeforeStop': resources,
                          'temporaryBrowserProfiles': [str(path) for path in profiles]}
        result['screenshots'].append(capture(ui, args.artifacts, '03-installed-browser-result'))
        result['stage'] = 'user-stop-and-cleanup'
        result['enabledStop'] = stop_owned(ui, fixture_root, host, resources, state['port'], profiles)
        require(receiver.poll() is None, 'Owned-engine Stop terminated the independent receiver')
        result['screenshots'].append(capture(ui, args.artifacts, '04-user-stopped'))
        result['stage'] = 'disable-and-restart'
        browser_choice(ui, False)
        mount, host, state = start_owned(ui, fixture_root, runtime, manifest, False)
        require(not browser_processes(runtime, browser), 'Disabled restart recreated browser resources')
        result['disabledAgain'] = {'provider': state['provider'], 'stop': stop_owned(ui, fixture_root, host, [], state['port'])}
        result['screenshots'].append(capture(ui, args.artifacts, '05-disabled-again'))
        result['stage'] = 'missing-managed-dependencies'
        dependency_failure(ui, fixture_root, runtime, manifest, browser, result, args.artifacts)
        require(not browser_processes(runtime, browser), 'Browser resources remain after refusal cases')
        result['status'] = 'passed'; result['stage'] = 'complete'
    except Exception:
        if ui.main.poll() is None:
            result['screenshots'].append(capture(ui, args.artifacts, 'failure-surface'))
        raise
    finally:
        source = fixture_root / 'host-events.jsonl'
        if source.exists():
            shutil.copy2(source, args.artifacts / 'host-events.jsonl')


def worker(args, root):
    private_directory(root)
    require(os.environ['HOME'] == os.environ['M9_TEST_HOME'], 'Private HOME not active')
    for name in NAMESPACES:
        require(os.readlink('/proc/self/ns/' + name) != os.environ['GXDE_INSTALLED_OUTER_' + name.upper()], 'Unisolated worker')
    require({row['ifname'] for row in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'}, 'External network interface present')
    result = {'status': 'failed', 'stage': 'install-and-relocate', 'screenshots': [],
              'scope': 'Installed and relocated Linux/X11 official host lifecycle, no user browser or per-tool approval claim'}
    try:
        with ExitStack() as stack:
            journey(args, root, stack, result)
    except Exception as error:
        result['status'] = 'failed'
        result['failure'] = {'stage': result['stage'], 'type': type(error).__name__, 'message': str(error)}
        print(json.dumps(result['failure'], ensure_ascii=False), file=sys.stderr)
    write_json(args.artifacts / 'result.json', result)
    return 0 if result['status'] == 'passed' else 1


def forwarded(args, script=None):
    command = [sys.executable, '-B', str(Path(script or __file__).resolve())]
    for key in ('build', 'payload', 'source_root', 'artifacts', 'bindir', 'libexecdir'):
        command += ['--' + key.replace('_', '-'), str(getattr(args, key))]
    return command


def prepare(args, root, script=None):
    private_directory(root)
    for name in NAMESPACES:
        require(os.readlink('/proc/self/ns/' + name) != os.environ['GXDE_INSTALLED_OUTER_' + name.upper()], 'Not a private namespace')
    _run('mount', '--make-rprivate', '/')
    lane = Path(os.environ['M9_LANE'])
    _run('mount', '-t', 'tmpfs', '-o', 'mode=0700,nosuid,nodev', 'tmpfs', lane / 'profile')
    temporary = root / 'tmp'; temporary.mkdir(mode=0o700)
    _run('mount', '--bind', temporary, '/tmp')
    (temporary / '.X11-unix').mkdir(mode=0o1777); (temporary / '.X11-unix').chmod(0o1777)
    home = Path(os.environ['M9_TEST_HOME'])
    paths = {'HOME': home, 'USERPROFILE': home, 'DSH_HOME': home / 'dsh', 'DSH_AGENTS_HOME': home / 'agents',
             'XDG_CONFIG_HOME': home / 'config', 'XDG_CACHE_HOME': home / 'cache', 'XDG_DATA_HOME': home / 'data',
             'XDG_STATE_HOME': home / 'state', 'XDG_RUNTIME_DIR': Path('/tmp/r'), 'TMPDIR': Path('/tmp')}
    for key, path in paths.items():
        path.mkdir(parents=True, exist_ok=True, mode=0o700); os.environ[key] = str(path)
    os.environ['DBUS_SYSTEM_BUS_ADDRESS'] = 'unix:path=' + str(root / 'no-system-bus')
    _run('ip', 'link', 'set', 'lo', 'up')
    os.execvp('dbus-run-session', ['dbus-run-session', '--', *forwarded(args, script), '--worker', str(root)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'payload', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--source-root', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--bindir', type=Path, default=Path('bin'))
    parser.add_argument('--libexecdir', type=Path, default=Path('libexec'))
    parser.add_argument('--namespace', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(); os.umask(0o077)
    for name in ('build', 'payload', 'source_root'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    args.artifacts = args.artifacts.resolve()
    for value in (args.bindir, args.libexecdir):
        require(not value.is_absolute() and '..' not in value.parts, 'Install directories must be prefix-relative')
    if args.namespace:
        prepare(args, args.namespace)
    if args.worker:
        return worker(args, args.worker)
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).absolute()
    require(home.is_relative_to(lane / 'profile') and args.artifacts.is_relative_to(lane), 'Witness escapes private lane')
    for folder in (lane / 'profile', lane / 'run', args.artifacts):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    print('Installed lifecycle evidence:', args.artifacts, flush=True)
    with tempfile.TemporaryDirectory(prefix='installed-', dir=lane / 'run') as directory:
        root = Path(directory)
        tests = root / 'tests'; (tests / 'attachments').mkdir(parents=True, mode=0o700)
        fixtures = root / 'fixtures'; fixtures.mkdir(mode=0o700)
        source_tests = args.source_root / 'workspace/gxde-aios-desktop/tests'
        for relative in ('installed_distribution_x11.py', 'distribution_x11.py', 'attachments/desktop.py', 'attachments/verify.py'):
            shutil.copy2(source_tests / relative, tests / relative)
        for name in ('installed-host-observer.mjs', 'installed-browser-receiver.mjs', 'distribution-browser-fixture.mjs'):
            shutil.copy2(args.source_root / 'workspace/gxde-aios-plugins/test' / name, fixtures / name)
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(home), 'M9_TEST_HOME': str(home), 'M9_LANE': str(lane),
               'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'QT_SCALE_FACTOR': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0', 'CHOKIDAR_USEPOLLING': 'true'}
        env.update({'GXDE_INSTALLED_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        command = ['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '--mount-proc',
                   '--kill-child=KILL', sys.executable, '-B', str(tests / 'installed_distribution_x11.py')]
        for name in ('build', 'payload', 'source_root', 'artifacts', 'bindir', 'libexecdir'):
            command += ['--' + name.replace('_', '-'), str(getattr(args, name))]
        command += ['--namespace', str(root)]
        with (args.artifacts / 'launcher.log').open('wb') as log:
            child = sp.Popen(command, cwd=root, env=env, stdout=log, stderr=sp.STDOUT, start_new_session=True)
            try:
                child.wait(timeout=210)
            except sp.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL); child.wait(timeout=5)
        write_json(args.artifacts / 'launcher-exit.json', {'exit': child.returncode, 'command': command})
    require(child.returncode == 0 and (args.artifacts / 'result.json').exists(), 'Installed lifecycle witness failed; originals retained')
    require(json.loads((args.artifacts / 'result.json').read_bytes())['status'] == 'passed', 'Installed lifecycle result is not passed')
    print('PASS: installed explicit Start, native browser readback, real Stop/resource cleanup, default-off and missing-dependency refusal')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
