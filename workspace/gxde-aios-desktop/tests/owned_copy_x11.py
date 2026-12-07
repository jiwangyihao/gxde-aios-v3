#!/usr/bin/env python3
"""F136: installed --chat copy follows actual managed-engine lifecycle, without a turn.

Run after integration, with the current W2 catalogs compiled into --app:
  /usr/bin/python3 -B tests/owned_copy_x11.py --app <prefix>/bin/gxde-aios-desktop \
    --install-prefix <prefix> --runtime <private-prepared-host> --sdk <Qt-GXTK-prefix> \
    --qml-root <genuine-QML-import-root> --catalog-en <W2-en.ts> --catalog-zh <W2-zh.ts> \
    --bilingual <W2-w6-bilingual.json> --source-root <desktop-source> --artifacts <new-dir>

Requires a managed build (-DGXDE_DSH_RUNTIME_DIR=<prepared-host>), target
`gxde-aios-desktop`, and the Desktop install component. No additional build target
or model service is needed. The default installed runtime location relative to
--app's directory is ../libexec/gxde-aios/host; use --runtime-relative for a custom
CMAKE_INSTALL_BINDIR/CMAKE_INSTALL_LIBEXECDIR layout. The runtime manifest, Node,
entry point and dependencies must already be genuinely installed, not wrappers.

Each locale gets fresh user/mount/net/PID namespaces, tmpfs /tmp, private D-Bus,
Xvfb/Openbox and HOME/DSH_HOME/XDG directories. Inputs must be outside /tmp (hidden
in the worker). Only the private installation copy lacks a runtime/manifest. The
supplied runtime is then bind-mounted read-only there; it is never edited. One
read-only observer is added through $DSH_HOME/cordis.patch.yml, reusing F022's
observer unchanged. Authentication uses its owner-only, memory-only handoff and
the stock HTTP login. The witness sends only inventory/history read RPCs. Native
buttons create one empty session and start/restart/stop the real installed Host.

No inference endpoint, credential, prompt, tool fixture, external Host, replay,
manual reconnect, product hook, or historical long journey is involved. Success
requires both zh_CN and en_US unless --locales explicitly narrows the run (reported
as partial coverage). Screenshots are real window crops, never reconstructed UI.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
from PIL import ImageGrab
from attachments.desktop import _private_environment
from attachments.verify import boot_display, require
from genuine_shell_x11 import NAMESPACES, PRIVATE_DIRS, environment, profile
from portal_popup_x11 import Native, WindowAccessibility, digest, identity

HERE = Path(__file__).resolve().parent
ROOT = Path('/tmp/g')
HOST = ROOT / 'host'
LAUNCH_ARGS = ['web', '--no-open', '--host', '127.0.0.1', '--port', '0']
CONTROL_SOURCES = ('启动本机引擎', '重启本机引擎', '停止本机引擎')
MISSING = '本安装的受管运行时缺失；请修复桌面安装。'
MANIFEST_MISSING = '本安装的受管运行时清单缺失或路径越界；请修复桌面安装。'
RUNNING = '本机引擎已连接；仅管理本桌面直接启动的进程。停止不会回滚已完成的工具操作。'
RESTORED = '本机引擎已重启并恢复原会话。停止不会回滚已完成的工具操作。'
STOPPED = '本机引擎已停止；已完成的工具操作不会回滚。'
FOCUSED, SELECTED = 1 << 12, 1 << 23

def module_files(args):
    layout_path = args.sdk / 'share/gxde-gxtk7-cross/layout.json'
    layout = json.loads(layout_path.read_text())
    require(layout.get('schema') == 'gxde.gxtk7-cross.layout.v1' and layout.get('platform') == 'linux',
            'Expected the supplied Linux GXTK SDK layout')
    module = (args.sdk / layout['module']['directory']).resolve(strict=True)
    require(module == (args.qml_root / 'QtQuick/Controls/Gxde').resolve(strict=True),
            'QML root does not match the SDK layout')
    qmldir = module / 'qmldir'
    plugins = re.findall(r'^(?:optional\s+)?plugin\s+(\S+)(?:[ \t]+(\S+))?[ \t]*$', qmldir.read_text(), re.M)
    require(len(plugins) == 1, 'Expected one declared genuine QML plugin')
    name, subdir = plugins[0]
    declared = (module / (subdir or '.') / ('lib' + name + '.so')).resolve(strict=True)
    binaries = []
    for role in ('plugin', 'backing'):
        records = [row for row in layout['files'] if row.get('role') == role]
        require(len(records) == 1, 'SDK layout has no unique ' + role)
        record = records[0]
        path = (args.sdk / record['path']).resolve(strict=True)
        require(path.is_relative_to(args.sdk) and path.stat().st_size == record['bytes']
                and digest(path) == record['sha256'], 'SDK binary does not match its frozen layout')
        binaries.append(path)
    require(binaries[0] == declared and binaries[0] != binaries[1], 'SDK plugin/backing identity mismatch')
    return qmldir, *binaries


def save(path, value):
    encoded = json.dumps(value, ensure_ascii=False, indent=2)
    require(not any(word in encoded.lower() for word in
                    ('token=', 'dsh-auth-', 'authorization:', 'set-cookie', 'bearer ')),
            'Refusing an artifact containing authentication material')
    path.write_text(encoded + '\n', encoding='utf-8')


def observations():
    path = HOST / 'observations.jsonl'
    # appendFileSync writes one whole row; do not parse an in-flight last line.
    return [json.loads(line) for line in path.read_bytes().splitlines(keepends=True)
            if line.endswith(b'\n')] if path.exists() else []


def mounts():
    return [row for row in observations() if row['kind'] == 'observer-mounted']


def counts():
    rows = observations()
    rpc = Counter(row['method'] for row in rows if row['kind'] == 'rpc')
    events = Counter(row['type'] for row in rows if row['kind'] == 'event')
    return {'promptRequests': rpc['prompt'], 'cancelRequests': rpc['cancel'],
            'replyRequests': rpc['event-reply'] + rpc['question-reply'],
            'modelCalls': sum(row['kind'] == 'model-call' for row in rows),
            'userMessages': events['user/message'], 'toolCalls': events['tool/call'],
            'toolResults': events['tool/result'], 'approvalsAsked': events['approval/asked'],
            'approvalsDecided': events['approval/decided']}


def no_work():
    result = counts()
    require(not any(result.values()), 'A copy/lifecycle action submitted prompt, model, tool or approval work')
    return result


def desktop_reads(generation):
    return [row for row in observations() if row['kind'] == 'read-finished'
            and row['generation'] == generation and row['reader'] == 'desktop'
            and row['path'] == '/api/session/list' and row['status'] == 200]


def process_state(pid):
    fields = (Path('/proc') / str(pid) / 'stat').read_text().rsplit(') ', 1)[1].split()
    return {'pid': pid, 'parentPid': int(fields[1]), 'startTicks': int(fields[19])}


def gone(record):
    try:
        return process_state(record['pid'])['startTicks'] != record['startTicks']
    except FileNotFoundError:
        return True


def children(pid):
    return sorted({int(child) for task in (Path('/proc') / str(pid) / 'task').iterdir()
                   for child in (task / 'children').read_text().split()})


def inet_sockets(pid):
    sockets = set()
    for fd in (Path('/proc') / str(pid) / 'fd').iterdir():
        try:
            target = fd.readlink().as_posix()
        except FileNotFoundError:
            continue
        if target.startswith('socket:['):
            sockets.add(target[8:-1])
    rows = []
    for protocol in ('tcp', 'tcp6', 'udp', 'udp6'):
        for line in (Path('/proc/net') / protocol).read_text().splitlines()[1:]:
            fields = line.split()
            if fields[9] in sockets:
                rows.append({'protocol': protocol, 'local': fields[1], 'remote': fields[2],
                             'state': fields[3], 'inode': fields[9]})
    return rows


class CopyText:
    def __init__(self, args):
        self.locale = args.locale
        self.catalogs = {}
        for language, path in (('en', args.catalog_en), ('zh', args.catalog_zh)):
            catalog = {}
            for context in ET.parse(path).getroot().findall('context'):
                for message in context.findall('message'):
                    translation = message.find('translation')
                    if translation is not None and translation.get('type') not in ('unfinished', 'obsolete', 'vanished'):
                        catalog[(context.findtext('name'), message.findtext('source'))] = ''.join(translation.itertext())
            self.catalogs[language] = catalog
        bilingual = json.loads(args.bilingual.read_text())
        for source in (MISSING, MANIFEST_MISSING, RESTORED):
            entries = [row for row in bilingual['entries'] if row['context'] == 'OwnedEngine' and row['source'] == source]
            require(len(entries) == 1, 'Missing/ambiguous exact W2 bilingual copy')
            for language in ('en', 'zh'):
                actual = self.catalogs[language].get(('OwnedEngine', source), source if language == 'zh' else None)
                require(actual == entries[0][language], 'Supplied W2 catalog disagrees with the exact bilingual copy')

    def __call__(self, context, source):
        if self.locale == 'zh_CN':
            return self.catalogs['zh'].get((context, source), source)  # No English fallback for a Chinese locale.
        value = self.catalogs['en'].get((context, source))
        if not value and context == 'OwnedEngine' and source in (RUNNING, STOPPED):
            return source  # Unchanged notices may legitimately use Qt's source fallback.
        require(bool(value), 'Missing finished English catalog key: ' + context + ' / ' + source)
        return value

    def status_origin(self, source):
        if self.locale == 'zh_CN':
            return 'source-language'
        return ('finished-catalog-translation' if self.catalogs['en'].get(('OwnedEngine', source))
                else 'qt-source-fallback')


class NativeReader:
    """Only stock authentication and native read RPCs; never create/select a session."""
    def __init__(self, mounted):
        self.pid, self.generation = mounted['pid'], mounted['generation']
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(4)
            channel.connect(str(HOST / f'observer-{self.pid}.sock'))
            owner, uid, _ = struct.unpack('3i', channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            require(owner == self.pid and uid == os.getuid(), 'Observer handoff belongs to another process')
            channel.sendall(b'login\n')
            raw = bytearray()
            while b'\n' not in raw:
                chunk = channel.recv(4096)
                require(chunk and len(raw) + len(chunk) < 16384, 'Observer login handoff did not complete')
                raw.extend(chunk)
        ready = json.loads(raw)
        require(ready['pid'] == self.pid and ready['generation'] == self.generation, 'Observer identity mismatch')
        endpoint = urlsplit(ready['launchUrl'])  # Authentication material stays in memory only.
        require(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1'
                and endpoint.port and not endpoint.username, 'Host is not private loopback')
        self.port = endpoint.port
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=4)
        try:
            connection.request('GET', (endpoint.path or '/') + '?' + endpoint.query)
            response = connection.getresponse()
            self.cookie = next((value.split(';')[0] for key, value in response.getheaders()
                                if key.lower() == 'set-cookie' and value.startswith('dsh-auth-')), None)
            response.read(65536)
            require(response.status in (302, 303) and self.cookie, 'Stock Host authentication failed')
        finally:
            connection.close()

    def rpc(self, method, args):
        require(method in ('session/list', 'session/events'), 'Observer may only read inventory/history')
        request_id = str(uuid4())
        body = {'type': 'client-request', 'rpcId': request_id, 'method': method, 'payload': {'args': args}}
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=4)
        try:
            connection.request('POST', '/api/' + method, json.dumps(body), {
                'Content-Type': 'application/json', 'Accept': 'application/json',
                'Cookie': self.cookie, 'X-W4-Observer': 'read-only'})
            response = connection.getresponse()
            raw = response.read(1024 * 1024)
            require(response.status == 200, 'Authenticated native read failed')
            value = json.loads(raw)
            require(value.get('rpcId') == request_id and value.get('result', {}).get('ok') is True,
                    'Native read returned no successful receipt')
            return value['result']['value']
        finally:
            connection.close()

    def inventory(self):
        return self.rpc('session/list', {'_request': {}})['items']

    def history(self, session):
        page = self.rpc('session/events', {'request': {
            'address': {'kind': 'session', 'sessionId': session}, 'maxMessages': 16}})
        # A no-turn session still has native initialization records; preserve them for the restart comparison.
        require(page['hasMore'] is False and isinstance(page['records'], list), 'Expected the complete no-turn native history')
        return {'records': page['records'], 'hasMore': page['hasMore']}


class Desktop:
    def __init__(self, args, app, env, native, access, text, result, label):
        self.args, self.app, self.n, self.access, self.tr = args, app, native, access, text
        self.main_title = text('Main', 'GXDE AIOS · 桌面工作台')
        self.settings_title = text('WorkbenchSettings', '工作台设置')
        self.title = self.main_title
        self.row = {'case': label, 'argv': [str(app), '--chat'], 'inputs': [], 'scenes': []}
        result['cases'].append(self.row)
        self.process = sp.Popen(self.row['argv'], env=env, cwd=HOST, stdin=sp.DEVNULL,
                                stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        self.row['process'] = process_state(self.process.pid)

    def cleanup(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except sp.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self.row['desktopExitCode'] = self.process.returncode

    def wait(self, label, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while True:
            require(self.process.poll() is None, 'Installed --chat exited while waiting for ' + label)
            self.n.pump()
            no_work()
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, 'Timed out: ' + label)
            time.sleep(.05)

    def caption(self, actual, title):
        return actual in (title, title + ' — ' + self.main_title, title + ' – ' + self.main_title)

    def window(self, title=None):
        title = title or self.title
        visible = [self.n.geometry(xid) for xid, row in self.n.identities.items()
                   if row.get('pid') == self.process.pid and not row.get('ownerWindow')
                   and self.caption(row.get('title'), title)]
        visible = [row for row in visible if row]
        require(len(visible) <= 1, 'Ambiguous owned native window')
        return visible[0] if visible else None

    def nodes(self):
        root = self.access._root(self.process.pid)
        if root is None:
            return []
        bus, path = root
        names = []
        for child_bus, child_path in self.access._call(bus, path, 'org.a11y.atspi.Accessible', 'GetChildren'):
            name = str(self.access._call(str(child_bus) or bus, str(child_path), 'org.freedesktop.DBus.Properties',
                                        'Get', 'org.a11y.atspi.Accessible', 'Name'))
            if self.caption(name, self.title):
                names.append(name)
        require(len(names) <= 1, 'Ambiguous accessible owning window')
        return [node for node in self.access.in_window(self.process.pid, names[0]) if node.visible] if names else []

    def find(self, name, action=False):
        def match():
            found = [node for node in self.nodes() if (node.name == name or (not action and node.text == name))
                     and (not action or ('Action' in node.interfaces and node.enabled))]
            require(not action or len(found) <= 1, 'Ambiguous native action: ' + name)
            return found[0] if found else None
        return self.wait(name, match)

    def input(self, *args):
        window = self.wait('active owned window', lambda: self.window())
        require(self.n.active() == window['xid'], 'Refusing input outside the owned active window')
        command = ['xdotool', *(str(arg) for arg in args)]
        completed = sp.run(command, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=4)
        self.row['inputs'].append({'argv': command, 'exitCode': completed.returncode,
                                   'window': window['xid'], 'observedNs': time.monotonic_ns()})
        require(completed.returncode == 0, 'Private physical input command failed')

    def click_node(self, node):
        x, y, width, height = node.rect
        wx, wy, ww, wh = self.window()['rect']
        require(node.enabled and wx <= x and wy <= y and x + width <= wx + ww and y + height <= wy + wh,
                'Native action is clipped or outside its owned window')
        self.input('mousemove', x + width // 2, y + height // 2, 'click', '1')

    def click(self, context, source):
        self.click_node(self.find(self.tr(context, source), action=True))

    def lifecycle(self, index):
        name = self.tr('WorkbenchSettings', CONTROL_SOURCES[index])
        # Tab is genuine focus navigation; the shipping settings scroller reveals
        # the focused button. Never invoke an accessibility action on clipped UI.
        for _ in range(24):
            focused = [node for node in self.nodes() if node.name == name and node.states & FOCUSED and node.enabled]
            if focused:
                self.input('key', '--clearmodifiers', 'space')
                return
            self.input('key', '--clearmodifiers', 'Tab')
        raise AssertionError('Lifecycle button was not keyboard reachable: ' + name)

    def controls(self, permissions):
        names = [self.tr('WorkbenchSettings', source) for source in CONTROL_SOURCES]
        def match():
            nodes = self.nodes()
            found = {name: [node for node in nodes if node.name == name and 'Action' in node.interfaces] for name in names}
            return {name: found[name][0] for name in names} if all(
                len(found[name]) == 1 and found[name][0].enabled == enabled
                for name, enabled in zip(names, permissions)) else None
        return self.wait('lifecycle permissions ' + str(permissions), match)

    def start(self):
        window = self.wait('installed --chat window', lambda: self.window())
        proc = Path('/proc') / str(self.process.pid)
        require((proc / 'exe').resolve(strict=True) == self.app, 'Window is not the copied installed executable')
        require(all(os.readlink(proc / 'ns' / name) == os.readlink('/proc/self/ns/' + name) for name in NAMESPACES),
                'Desktop escaped its private namespaces')
        # Native WM resize, not a QML property or product-state injection.
        command = ['xdotool', 'windowsize', '--sync', str(window['xid']), '1450', '940',
                   'windowmove', '--sync', str(window['xid']), '20', '20',
                   'windowactivate', '--sync', str(window['xid'])]
        completed = sp.run(command, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=4)
        self.row['inputs'].append({'argv': command, 'exitCode': completed.returncode})
        require(completed.returncode == 0, 'Could not arrange the private application window')
        self.find(self.tr('Main', '连接 DSH'), action=True)
        require(not children(self.process.pid) and not inet_sockets(self.process.pid) and not mounts(),
                'Desktop started or connected an engine before explicit Start')
        maps = (proc / 'maps').read_text()
        (self.args.artifacts / (self.row['case'] + '.maps')).write_text(maps)
        qmldir, plugin, backing = module_files(self.args)
        paths = {Path(line.split(None, 5)[5]).resolve() for line in maps.splitlines()
                 if len(line.split(None, 5)) == 6 and 'x' in line.split(None, 5)[1]
                 and line.split(None, 5)[5].startswith('/') and not line.endswith(' (deleted)')}
        bernese = [path for path in paths if 'bernese' in path.name.lower() and '.so' in path.name]
        require(plugin in paths and backing in paths and bernese and all(path.is_relative_to(self.args.sdk) for path in bernese),
                'The installed window did not load the supplied genuine GXTK/Bernese libraries')
        self.row['loadedControls'] = {'qmldir': identity(qmldir), 'plugin': identity(plugin),
                                      'backing': identity(backing), 'bernese': [identity(path) for path in sorted(bernese)]}

    def settings(self, connected):
        self.click('Main', 'DSH 已连接' if connected else '连接 DSH')
        self.title = self.settings_title
        self.wait('native workbench settings', lambda: self.window())
        self.find(self.tr('WorkbenchSettings', '桌面管理的本机引擎'))

    def leave_settings(self):
        self.input('key', '--clearmodifiers', 'Escape')
        self.wait('settings closes', lambda: not self.window())
        self.title = self.main_title
        self.wait('chat regains focus', lambda: self.window() and self.n.active() == self.window()['xid'])

    def capture(self, name, status=None, permissions=None):
        window = self.wait('evidence window', lambda: self.window())
        if status is not None:
            expected = self.tr('OwnedEngine', status)
            message = self.find(expected)
            controls = self.controls(permissions)
            heading = self.find(self.tr('WorkbenchSettings', '桌面管理的本机引擎'))
            nodes = [heading, message, *controls.values()]
            x0 = min(node.rect[0] for node in nodes) - 4
            y0 = min(node.rect[1] for node in nodes) - 4
            x1 = max(node.rect[0] + node.rect[2] for node in nodes) + 4
            y1 = max(node.rect[1] + node.rect[3] for node in nodes) + 4
            receipt = {'exactVisibleStatus': expected, 'statusRect': message.rect,
                       'statusSource': status, 'statusTextOrigin': self.tr.status_origin(status),
                       'controls': {key: {'enabled': node.enabled, 'rect': node.rect} for key, node in controls.items()}}
        else:
            x0, y0, width, height = window['rect']
            x1, y1 = x0 + width, y0 + height
            receipt = {}
        wx, wy, ww, wh = window['rect']
        require(0 <= x0 <= x1 <= 1600 and 0 <= y0 <= y1 <= 1000
                and wx <= x0 and wy <= y0 and x1 <= wx + ww and y1 <= wy + wh,
                'Evidence content is clipped or outside the actual native window')
        # Managed-engine crops never include the launch-link field. Whole chat
        # captures happen only with settings closed, without any login input.
        path = self.args.artifacts / (name + '.png')
        with ImageGrab.grab(bbox=(x0, y0, x1, y1), xdisplay=os.environ['DISPLAY']) as shot:
            shot.save(path)
        self.row['scenes'].append({'image': path.name, 'sha256': digest(path), 'crop': [x0, y0, x1, y1],
                                   'window': window, **receipt})

    def active_session(self, session):
        prefix, suffix = self.tr('ChatNavigation', '打开会话：%1').split('%1')
        def selected():
            rows = [node for node in self.nodes() if node.states & SELECTED and 'Action' in node.interfaces
                    and node.name.startswith(prefix) and node.name.endswith(suffix)]
            require(len(rows) <= 1, 'More than one native session row is selected')
            return rows[0] if rows else None
        row = self.wait('one selected native session row', selected)
        title = row.name[len(prefix):len(row.name) - len(suffix) if suffix else None]
        require(bool(title), 'The selected native row has no visible caption')
        self.find(self.tr('ChatWorkspace', '当前会话：%1').replace('%1', title))
        return {'sessionId': session['sessionId'], 'currentCaption': title, 'selected': True, 'rowRect': row.rect}

    def normal_close(self):
        self.input('key', '--clearmodifiers', 'alt+F4')
        code = self.process.wait(timeout=8)
        self.row['desktopExitCode'] = code
        require(code == 0, 'Interactive --chat did not close normally')


def quiet_without_engine(ui):
    samples = []
    deadline = time.monotonic() + .3
    while True:
        require(ui.process.poll() is None, 'Desktop exited during missing-runtime refusal')
        sample = {'observedNs': time.monotonic_ns(), 'children': children(ui.process.pid),
                  'inetSockets': inet_sockets(ui.process.pid)}
        require(not sample['children'] and not sample['inetSockets'] and not mounts(),
                'Missing runtime refusal launched a process or connected to an engine')
        samples.append(sample)
        if time.monotonic() >= deadline:
            return samples
        time.sleep(.05)


def child_identity(mounted, ui, runtime, manifest):
    record = process_state(mounted['pid'])
    proc = Path('/proc') / str(record['pid'])
    argv = [os.fsdecode(value) for value in (proc / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')]
    require(record['parentPid'] == mounted['parentPid'] == ui.process.pid, 'Managed Host is not the actual desktop child')
    node, entry = ((runtime / manifest[key]).resolve(strict=True) for key in ('node', 'entry'))
    require(node.is_relative_to(runtime) and entry.is_relative_to(runtime), 'Managed entry escapes its private mount')
    require((proc / 'exe').resolve(strict=True) == node and len(argv) == 2 + len(LAUNCH_ARGS)
            and Path(argv[1]).resolve(strict=True) == entry and argv[2:] == LAUNCH_ARGS,
            'Host did not use the installed Node and entry with the unmodified production arguments')
    require(all(os.readlink(proc / 'ns' / name) == os.readlink('/proc/self/ns/' + name) for name in NAMESPACES),
            'Managed child escaped the private namespaces')
    require(mounted['nodeVersion'] == 'v' + manifest['versions']['node'], 'Actual Node version differs from the installed manifest')
    return {**record, 'argv': argv, 'nodeVersion': mounted['nodeVersion']}


def clean_exit(record, replacement=None):
    rows = observations()
    disposed = [i for i, row in enumerate(rows) if row['kind'] == 'observer-disposed' and row['pid'] == record['pid']]
    exited = [i for i, row in enumerate(rows) if row['kind'] == 'process-exited'
              and row['pid'] == record['pid'] and row['code'] == 0]
    require(len(disposed) == len(exited) == 1 and disposed[0] < exited[0] and gone(record),
            'Owned Host was not disposed, normally exited and reaped')
    if replacement is not None:
        mounted = next(i for i, row in enumerate(rows) if row['kind'] == 'observer-mounted' and row['pid'] == replacement['pid'])
        require(exited[0] < mounted, 'Replacement started before the original whole-process exit')
    return {'pid': record['pid'], 'normalExitCode': 0, 'disposedReceiptIndex': disposed[0],
            'exitReceiptIndex': exited[0], 'reaped': True, 'beforeReplacement': replacement is not None}


def installation(args):
    prefix = ROOT / 'installation'
    relative_app = args.app.relative_to(args.install_prefix)
    source_runtime = Path(os.path.normpath(args.app.parent / args.runtime_relative))
    require(source_runtime.is_relative_to(args.install_prefix), 'Runtime layout escapes --install-prefix')
    # Copy the installed Desktop payload, excluding only its runtime. Never
    # remove/rename a descriptor in the supplied installation or dependency tree.
    shutil.copytree(args.install_prefix, prefix, symlinks=True,
                    ignore=lambda directory, names: [name for name in names if Path(directory) / name == source_runtime])
    app = (prefix / relative_app).resolve(strict=True)
    runtime = Path(os.path.normpath(app.parent / args.runtime_relative))
    require(app.is_relative_to(prefix) and runtime.resolve().is_relative_to(prefix) and not runtime.exists(),
            'Disposable installation is not self-contained or its runtime was not excluded')
    require(digest(app) == digest(args.app), 'Private installation does not contain the supplied installed ELF')
    return app, runtime


def missing_journey(ui, runtime):
    ui.start()
    ui.capture('01-installed-chat')
    ui.settings(False)
    ui.controls((True, False, False))
    ui.lifecycle(0)
    ui.find(ui.tr('OwnedEngine', MISSING))
    ui.capture('02-missing-runtime', MISSING, (True, False, False))
    ui.row['missingRuntime'] = {'samples': quiet_without_engine(ui), 'counts': no_work()}
    runtime.mkdir(mode=0o700, parents=True)
    ui.lifecycle(0)
    ui.find(ui.tr('OwnedEngine', MANIFEST_MISSING))
    ui.capture('03-missing-manifest', MANIFEST_MISSING, (True, False, False))
    ui.row['missingManifest'] = {'descriptorExists': (runtime / 'gxde-host-runtime.json').exists(),
                                'samples': quiet_without_engine(ui), 'counts': no_work()}
    require(not ui.row['missingManifest']['descriptorExists'], 'Negative copy accidentally has a runtime manifest')
    ui.leave_settings()
    ui.find(ui.tr('Main', '连接 DSH'), action=True)
    ui.normal_close()
    ui.row['status'] = 'passed'


def owned_journey(ui, runtime, manifest):
    ui.start()
    ui.settings(False)
    ui.controls((True, False, False))
    started = time.monotonic()
    ui.lifecycle(0)
    first_mount = ui.wait('first real managed Host', lambda: mounts()[0] if mounts() else None, 15)
    require(first_mount['generation'] == 1 and len(mounts()) == 1, 'Start did not launch exactly one Host')
    first_id = child_identity(first_mount, ui, runtime, manifest)
    ui.wait('first private observer socket', lambda: (HOST / f"observer-{first_id['pid']}.sock").is_socket())
    first = NativeReader(first_mount)
    ui.wait('desktop-authenticated inventory', lambda: desktop_reads(1))
    ui.find(ui.tr('OwnedEngine', RUNNING))
    ui.capture('04-started-owned-notice', RUNNING, (False, True, True))
    ui.row['start'] = {'child': first_id, 'seconds': round(time.monotonic() - started, 3),
                       'qtAuthenticatedInventoryReads': len(desktop_reads(1)), 'counts': no_work()}
    require(first.inventory() == [], 'The private native profile already contains a conversation')
    ui.leave_settings()
    ui.find(ui.tr('Main', 'DSH 已连接'), action=True)
    new_name = ui.tr('ChatNavigation', '新建会话')
    buttons = ui.wait('native new-session action', lambda: [node for node in ui.nodes()
                      if node.name == new_name and node.enabled and 'Action' in node.interfaces])
    # The sidebar and welcome panel expose the same real action. Choose the
    # leftmost one, without submitting the composer or relying on product IDs.
    ui.click_node(min(buttons, key=lambda node: node.rect[0]))
    ui.title = ui.tr('ChatWorkspace', '新建 Chat 会话')
    ui.wait('native empty-session dialog', lambda: ui.window())
    ui.click('ChatWorkspace', '确认')
    ui.wait('session dialog closes', lambda: not ui.window())
    ui.title = ui.main_title
    def created():
        inventory = first.inventory()
        require(len(inventory) <= 1, 'Native action created more than one conversation')
        return inventory[0] if inventory else None
    session = ui.wait('one native conversation', created)
    require(not session['running'], 'Empty conversation unexpectedly started a turn')
    source = session['sessionId']
    ui.row['emptySession'] = {'selectedBefore': ui.active_session(session), 'historyBefore': first.history(source),
                              'counts': no_work(), 'createdThroughNativeDialog': True}
    ui.capture('05-empty-selected-conversation')
    ui.settings(True)
    ui.controls((False, True, True))
    started = time.monotonic()
    ui.lifecycle(1)
    second_mount = ui.wait('replacement real managed Host', lambda: mounts()[1] if len(mounts()) >= 2 else None, 15)
    require(len(mounts()) == 2 and first_id['pid'] != second_mount['pid'], 'Restart did not replace exactly one child')
    ui.wait('original Host reaped', lambda: gone(first_id))
    second_id = child_identity(second_mount, ui, runtime, manifest)
    exit_receipt = clean_exit(first_id, second_id)
    ui.wait('replacement private observer socket', lambda: (HOST / f"observer-{second_id['pid']}.sock").is_socket())
    second = NativeReader(second_mount)
    inventory = second.inventory()
    require(len(inventory) == 1 and inventory[0]['sessionId'] == source and not inventory[0]['running'],
            'Restart lost, replaced, duplicated or ran the original empty conversation')
    history = second.history(source)
    ui.wait('replacement desktop-authenticated inventory', lambda: desktop_reads(2))
    ui.find(ui.tr('OwnedEngine', RESTORED))
    ui.capture('06-restored-session-copy', RESTORED, (False, True, True))
    ui.leave_settings()
    ui.row['restart'] = {'oldExit': exit_receipt, 'newChild': second_id,
                         'secondsThroughRestore': round(time.monotonic() - started, 3),
                         'selectedAfter': ui.active_session(inventory[0]), 'historyAfter': history,
                         'qtAuthenticatedInventoryReads': len(desktop_reads(2)),
                         'manualReconnections': 0, 'manualSelectionsAfterRestart': 0, 'counts': no_work()}
    require(history == ui.row['emptySession']['historyBefore'], 'Restart changed native empty history')
    ui.capture('07-restored-empty-conversation')
    ui.settings(True)
    ui.controls((False, True, True))
    ui.lifecycle(2)
    ui.wait('stopped Host reaped', lambda: gone(second_id), 12)
    exit_receipt = clean_exit(second_id)
    ui.find(ui.tr('OwnedEngine', STOPPED))
    ui.capture('08-stopped-irreversible-notice', STOPPED, (True, False, False))
    ui.wait('desktop connection fully closed', lambda: not inet_sockets(ui.process.pid))
    require(not children(ui.process.pid) and len(mounts()) == 2, 'Stop left or launched a managed child')
    ui.row['stop'] = {**exit_receipt, 'remainingChildren': children(ui.process.pid),
                      'remainingInetSockets': inet_sockets(ui.process.pid), 'counts': no_work()}
    ui.leave_settings()
    ui.find(ui.tr('Main', '连接 DSH'), action=True)
    ui.normal_close()
    ui.row['status'] = 'passed'


def worker(args):
    result = {'status': 'failed', 'feature': 'F136', 'locale': args.locale, 'cases': [],
              'scope': 'Installed --chat -> native settings -> managed-engine visible copy; one empty conversation.',
              'limits': ['Private Linux/X11/Openbox only; not an operator desktop or a model/tool-effect acceptance.',
                         'Zero prompt/model/tool receipts; no model receiver or inference endpoint is started.',
                         'Missing-runtime process/socket observations are bounded samples plus actual refusal UI.',
                         'Source/catalog hashes identify supplied inputs, not a reproducible-build attestation.',
                         'Changed copy strictly matches W2 bilingual entries. Only the unchanged running/stopped notices '
                         'allow Qt source fallback when no finished English translation exists; each scene records the origin.']}
    stage = 'private-infrastructure'
    try:
        require(Path.cwd() == ROOT and not ROOT.stat().st_mode & 0o077
                and Path(os.environ['HOME']).parent == ROOT
                and 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ,
                'Refusing a non-private working directory, profile or inherited display')
        outer = {name: os.environ['W6_OUTER_' + name.upper()] for name in NAMESPACES}
        private = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
        require(all(outer[name] != private[name] for name in NAMESPACES), 'Missing private namespaces')
        interfaces = json.loads(sp.check_output(['ip', '-j', 'link', 'show']))
        require({row['ifname'] for row in interfaces} == {'lo'}, 'Network namespace is not loopback-only')
        result['isolation'] = {'outerNamespaces': outer, 'privateNamespaces': private, 'interfaces': ['lo']}
        text = CopyText(args)
        app, runtime = installation(args)
        env = dict(os.environ, **profile(HOST), W4_OWNED_ROOT=str(HOST),
                   DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true', NO_COLOR='1')
        observer = HERE / 'owned_restart_observer.mjs'
        patch = HOST / 'dsh/cordis.patch.yml'
        patch.write_text(json.dumps([{'insert': [{'id': 'w4-owned-restart-observer', 'name': str(observer)}]}]) + '\n')
        result['installation'] = {'copiedApp': identity(app), 'runtimeRelative': args.runtime_relative,
                                   'runtimeSource': str(args.runtime), 'runtimeMount': str(runtime),
                                   'observer': identity(observer), 'privateHomePatch': identity(patch)}
        with ExitStack() as stack:
            boot_display(stack, ROOT, isolated_socket_dir=True)
            result['isolation']['xvfbPid'] = _private_environment(ROOT)
            # The display and buses were created after the per-app profile.
            for key in ('DISPLAY', 'XAUTHORITY', 'GXDE_ATTACHMENT_XVFB_PID', 'AT_SPI_BUS_ADDRESS'):
                env[key] = os.environ[key]
            native = Native(ROOT)
            stack.callback(native.close)
            access = WindowAccessibility()
            stack.callback(access.close)
            require(not native.x.XGetSelectionOwner(native.display, native.atom('_NET_SYSTEM_TRAY_S0')),
                    'Unexpected tray changed the private --chat close policy')
            version_command = [str(app), '--version']
            version = sp.run(version_command, env=env, cwd=HOST, stdout=sp.PIPE, stderr=sp.DEVNULL,
                             text=True, timeout=5)
            result['packageVersion'] = {'argv': version_command, 'exitCode': version.returncode, 'stdout': version.stdout.strip()}
            require(version.returncode == 0 and re.fullmatch(r'gxde-aios-desktop \S+', version.stdout.strip()),
                    'Installed application did not report its package version')
            try:
                stage = 'installed-missing-runtime-and-manifest'
                with ExitStack() as case_stack:
                    ui = Desktop(args, app, env, native, access, text, result, 'missing')
                    case_stack.callback(ui.cleanup)
                    missing_journey(ui, runtime)
                stage = 'read-only-private-runtime-mount'
                commands = [['mount', '--bind', str(args.runtime), str(runtime)],
                            ['mount', '-o', 'remount,bind,ro', str(runtime)]]
                result['runtimeMountCommands'] = []
                for command in commands:
                    completed = sp.run(command, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=5)
                    result['runtimeMountCommands'].append({'argv': command, 'exitCode': completed.returncode})
                    require(completed.returncode == 0, 'Could not mount the supplied runtime read-only')
                manifest = json.loads((runtime / 'gxde-host-runtime.json').read_text())
                stage = 'installed-start-empty-session-restart-stop'
                with ExitStack() as case_stack:
                    ui = Desktop(args, app, env, native, access, text, result, 'owned')
                    case_stack.callback(ui.cleanup)
                    owned_journey(ui, runtime, manifest)
                result['status'] = 'passed'
            finally:
                native.pump()
                save(args.artifacts / 'native-events.json', native.events)
                save(args.artifacts / 'native-errors.json', native.errors)
    except Exception as error:
        result['failureStage'] = stage
        result['failureType'] = type(error).__name__
        import traceback
        result['failureTrace'] = [{'file': Path(frame.filename).name, 'function': frame.name, 'line': frame.lineno}
                                  for frame in traceback.extract_tb(error.__traceback__)]
        if isinstance(error, sp.TimeoutExpired):
            result['timeout'] = {'executable': Path(error.cmd[0]).name if isinstance(error.cmd, (tuple, list)) else 'shell',
                                 'seconds': error.timeout}
        # Library exceptions can embed HTTP headers or credentials. Only this
        # driver's fixed assertions may be exported; no raw third-party repr.
        if isinstance(error, AssertionError):
            result['failure'] = str(error)
    result['nativeObservations'] = observations()
    result['receiptCounts'] = counts()
    save(args.artifacts / 'result.json', result)
    print('F136 owned-copy ' + args.locale + ': ' + result['status'], flush=True)
    return 0 if result['status'] == 'passed' else 1


def input_identity(args):
    manifest_path = args.runtime / 'gxde-host-runtime.json'
    manifest = json.loads(manifest_path.read_text())
    require(manifest.get('schemaVersion') == 1 and manifest.get('platform') == 'linux', 'Expected a prepared installed Linux Host')
    runtime_files = {}
    for key in ('node', 'entry'):
        path = (args.runtime / manifest[key]).resolve(strict=True)
        require(path.is_relative_to(args.runtime), 'Installed runtime entry escapes --runtime')
        runtime_files[key] = identity(path)
    revision_command = ['git', '-C', str(args.source_root), 'rev-parse', 'HEAD']
    revision = sp.run(revision_command, text=True, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=5)
    require(revision.returncode == 0 and re.fullmatch(r'[0-9a-f]{40,64}', revision.stdout.strip()),
            '--source-root must identify the source checkout used for the installation')
    sources = ('src/engine/OwnedEngine.cpp', 'qml/WorkbenchSettings.qml', 'qml/ChatWorkspace.qml',
               'qml/ChatNavigation.qml', 'app/DesktopTranslations.cpp', 'CMakeLists.txt', 'cmake/ManagedHostRuntime.cmake')
    return {'installedApp': identity(args.app), 'runtimeManifest': identity(manifest_path),
            'runtimePackageVersions': manifest['versions'], 'runtimeFiles': runtime_files,
            'catalogs': {'en': identity(args.catalog_en), 'zh': identity(args.catalog_zh), 'bilingual': identity(args.bilingual)},
            'sourceRevision': {'argv': revision_command, 'exitCode': revision.returncode, 'stdout': revision.stdout.strip()},
            'sourceFiles': {name: identity(args.source_root / name) for name in sources},
            'helpers': {name: identity(HERE / name) for name in ('owned_copy_x11.py', 'owned_restart_observer.mjs',
                         'genuine_shell_x11.py', 'portal_popup_x11.py', 'attachments/desktop.py', 'attachments/verify.py')}}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('app', 'install-prefix', 'runtime', 'sdk', 'qml-root', 'catalog-en', 'catalog-zh', 'bilingual', 'source-root', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--runtime-relative', default='../libexec/gxde-aios/host')
    parser.add_argument('--locales', nargs='+', choices=('zh_CN', 'en_US'), default=['zh_CN', 'en_US'])
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--locale', choices=('zh_CN', 'en_US'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for name in ('app', 'install_prefix', 'runtime', 'sdk', 'qml_root', 'catalog_en', 'catalog_zh', 'bilingual', 'source_root'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    args.artifacts = args.artifacts.resolve()
    require(not Path(args.runtime_relative).is_absolute(), '--runtime-relative must be compiled relative to the executable directory')
    if args.worker:
        require(args.locale is not None, 'Worker requires one explicit locale')
        return worker(args)
    require(args.app.is_relative_to(args.install_prefix), '--app must be inside the actual installation prefix')
    require(not args.artifacts.is_relative_to(args.install_prefix), 'Artifacts must not be inside the installation being copied')
    inputs = [Path(__file__).resolve(), args.app, args.install_prefix, args.runtime, args.sdk, args.qml_root,
              args.catalog_en, args.catalog_zh, args.bilingual, args.source_root]
    require(not any(path.is_relative_to('/tmp') for path in inputs), 'Inputs must be outside the private worker\'s hidden /tmp')
    with args.app.open('rb') as binary:
        require(binary.read(4) == b'\x7fELF' and os.access(args.app, os.X_OK), '--app must be the installed ELF, not a wrapper')
    for command in ('git', 'unshare', 'mount', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox', 'xdotool', 'xprop', 'xdpyinfo'):
        require(shutil.which(command, path='/usr/bin:/bin'), 'Missing isolated witness prerequisite: ' + command)
    module_files(args)
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=False)
    summary = {'status': 'failed', 'feature': 'F136', 'inputs': input_identity(args), 'runs': [],
               'bilingualCoverageRequested': set(args.locales) == {'zh_CN', 'en_US'}}
    try:
        for locale in dict.fromkeys(args.locales):
            out = args.artifacts / locale
            out.mkdir(mode=0o700)
            with tempfile.TemporaryDirectory(prefix='owned-copy-') as temporary:
                env = environment(Path(temporary), args)
                env.update({key: str(ROOT / directory) for key, directory in PRIVATE_DIRS.items()})
                env.update(LANG=locale + '.UTF-8', LC_ALL=locale + '.UTF-8',
                           DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/g/no-system-bus',
                           MESA_SHADER_CACHE_DIR='/tmp/g/k/mesa',
                           W1_OUTER_NET=os.readlink('/proc/self/ns/net'),
                           W1_OUTER_MNT=os.readlink('/proc/self/ns/mnt'), W4_OUTER_PID=os.readlink('/proc/self/ns/pid'))
                env.update({'W6_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
                for key in ('QML_IMPORT_TRACE', 'QT_DEBUG_PLUGINS', 'QSG_INFO'):
                    env.pop(key, None)
                with ExitStack() as descriptors:
                    fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
                    descriptors.callback(os.close, fd)
                    env['W6_OUTPUT_FD'] = str(fd)
                    shell = ('mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp; ip link set lo up; '
                             'mkdir -m 700 /tmp/g /tmp/g/artifacts ' + ' '.join(str(ROOT / name) for name in PRIVATE_DIRS.values()) + '; '
                             'mount --bind /proc/self/fd/$W6_OUTPUT_FD /tmp/g/artifacts; '
                             'eval "exec $W6_OUTPUT_FD<&-"; unset W6_OUTPUT_FD; '
                             'cd /tmp/g; exec dbus-run-session -- "$@"')
                    command = ['unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private',
                               '--pid', '--fork', '--mount-proc', '--kill-child=KILL', 'sh', '-ec', shell, 'owned-copy',
                               sys.executable, '-B', str(Path(__file__).resolve()), '--worker', '--locale', locale]
                    for name in ('app', 'install_prefix', 'runtime', 'sdk', 'qml_root', 'catalog_en', 'catalog_zh', 'bilingual', 'source_root'):
                        command.extend(('--' + name.replace('_', '-'), str(getattr(args, name))))
                    command.extend(('--artifacts', '/tmp/g/artifacts', '--runtime-relative', args.runtime_relative))
                    run = {'locale': locale, 'argv': command}
                    summary['runs'].append(run)
                    started = time.monotonic()
                    with (out / 'launcher.log').open('xb') as log:
                        try:
                            completed = sp.run(command, env=env, stdin=sp.DEVNULL, stdout=log, stderr=log,
                                               pass_fds=(fd,), timeout=75)
                            run['exitCode'] = completed.returncode
                        except sp.TimeoutExpired:
                            run['timeoutSeconds'] = 75
                            run['exitCode'] = None
                    run['seconds'] = round(time.monotonic() - started, 3)
                    path = out / 'result.json'
                    run['result'] = str(path.relative_to(args.artifacts))
                    run['status'] = json.loads(path.read_text())['status'] if path.exists() else 'failed-before-result'
        passed = all(run['exitCode'] == 0 and run['status'] == 'passed' for run in summary['runs'])
        summary['status'] = ('passed' if summary['bilingualCoverageRequested'] else 'passed-subset') if passed else 'failed'
    finally:
        save(args.artifacts / 'summary.json', summary)
    print('F136 owned-copy ' + summary['status'] + ': ' + str(args.artifacts), flush=True)
    return 0 if summary['status'].startswith('passed') else 1


if __name__ == '__main__':
    raise SystemExit(main())
