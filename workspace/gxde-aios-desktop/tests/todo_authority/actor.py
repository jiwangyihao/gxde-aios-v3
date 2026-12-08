#!/usr/bin/env python3
"""One real shipping Qt process: AT-SPI reads only; all UI input is physical XTEST."""
from collections import deque
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess as sp
import sys
from threading import Thread
import time

sys.dont_write_bytecode = True
from desktop import client_storage, journal, projection, record, require, safe_error, stamp

# Reuse production's private-screen attestation and registration-free AT-SPI
# reader rather than maintaining a second accessibility implementation.
_screen_path = Path(__file__).resolve().parents[1] / 'attachments/desktop.py'
_screen_spec = importlib.util.spec_from_file_location('todo_authority_attachment_screen', _screen_path)
_screen = importlib.util.module_from_spec(_screen_spec)
sys.modules[_screen_spec.name] = _screen
_screen_spec.loader.exec_module(_screen)

ACCESSIBLE = 'org.a11y.atspi.Accessible'
ROOT = '/org/a11y/atspi/accessible/root'
CHECKED, ENABLED, FOCUSED, SENSITIVE, SHOWING, VISIBLE = (1 << n for n in (4, 8, 12, 24, 25, 30))
ROW = re.compile(r'^共享待办：(.*)，(已完成|未完成)$', re.DOTALL)
IDENTITY = re.compile(r'^ID=(.+); revision=(\d+)$')
ROW_ACTIONS = {'checkbox': ('完成：', '标为未完成：')}


def _contains(outer, inner):
    x, y, width, height = inner
    left, top, row_width, row_height = outer
    return (width > 0 and height > 0 and left <= x and top <= y
            and x + width <= left + row_width + 1 and y + height <= top + row_height + 1)


def send(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def run(*args, input_text=None):
    result = sp.run([str(arg) for arg in args], input=input_text, text=True,
                    stdout=sp.PIPE, stderr=sp.PIPE, timeout=8)
    require(result.returncode == 0, 'Physical desktop command failed: ' + str(args[0]) + ' (' + str(result.returncode) + ')')
    return result.stdout.strip()


def private_display():
    display = re.fullmatch(r':(\d+)(?:\.0)?', os.environ.get('DISPLAY', ''))
    require(display is not None, 'xvfb-run must supply a private local display')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.connect(b'\0/tmp/.X11-unix/X' + display[1].encode())
        pid, uid, _ = struct.unpack('3i', probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
    require(uid == os.getuid(), 'Xvfb peer must belong to the private runner')
    address = os.environ['DBUS_SESSION_BUS_ADDRESS']
    os.environ['AT_SPI_BUS_ADDRESS'] = address
    os.environ['GXDE_ATTACHMENT_XVFB_PID'] = str(pid)
    _screen._private_environment(Path(os.environ['F050_STATE']))
    args = Path('/proc/' + str(pid) + '/cmdline').read_bytes().split(b'\0')
    require(b'-nolisten' in args and b'tcp' in args, 'Private Xvfb must not listen on TCP')
    run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', address)
    return pid, address


@dataclass(frozen=True)
class Node:
    name: str
    text: str
    rect: tuple
    states: int
    description: str

    @property
    def visible(self):
        x, y, width, height = self.rect
        return bool(self.states & VISIBLE and self.states & SHOWING and width > 0 and height > 0 and x >= 0 and y >= 0)

    @property
    def enabled(self):
        return bool(self.states & ENABLED and self.states & SENSITIVE)


class Accessibility(_screen._Accessibility):
    """Production read-only traversal plus real Todo row/status Descriptions."""
    def __init__(self, pid):
        super().__init__()
        self.pid = pid
        self.names, self.descriptions = {}, {}

    def _call(self, bus, path, interface, method, *args):
        value = super()._call(bus, path, interface, method, *args)
        if interface == 'org.freedesktop.DBus.Properties' and method == 'Get' and args == (ACCESSIBLE, 'Name'):
            self.names[bus, path] = str(value)
        elif interface == ACCESSIBLE and method == 'GetInterfaces' and self.names.get((bus, path)) == 'DSH 启动链接':
            # A protected launch field, if exported, is metadata-only to this reader.
            return [item for item in value if str(item) != 'org.a11y.atspi.Text']
        elif interface == 'org.a11y.atspi.Component' and method == 'GetExtents':
            name = self.names.get((bus, path), '')
            if ROW.fullmatch(name) or name.startswith('共享所有者：') or name == '等待待办主机':
                self.descriptions[name, tuple(map(int, value))] = str(super()._call(
                    bus, path, 'org.freedesktop.DBus.Properties', 'Get', ACCESSIBLE, 'Description'))
        return value

    def nodes(self, *, role=None):
        self.names.clear()
        self.descriptions.clear()
        nodes = super().nodes(self.pid, role=role)
        return [Node(node.name, node.text, node.rect, node.states,
                     self.descriptions.get((node.name, node.rect), '')) for node in nodes if node.visible]


class Client:
    def __init__(self, proc, access, diagnostics, prefix):
        self.proc, self.access, self.diagnostics, self.prefix = proc, access, diagnostics, prefix
        self.original_session = None
        self.proof, self.actions = Path(os.environ['F050_RUN']), []
        self.todo_window = None

    def wait(self, predicate, message, seconds=12):
        deadline = time.monotonic() + seconds
        while True:
            require(self.proc.poll() is None, 'Original Qt process exited while ' + message + ': ' + str(self.proc.returncode))
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, 'UI did not reach ' + message)
            time.sleep(.08)

    def find(self, name, enabled=False, role=None):
        def match():
            found = [node for node in self.access.nodes(role=role) if node.name == name and (not enabled or node.enabled)]
            require(len(found) <= 1, 'Ambiguous visible control: ' + name)
            return found[0] if found else None
        try:
            return self.wait(match, name)
        except AssertionError as error:
            visible = [(n.name, n.rect) for n in self.access.nodes() if n.name]
            raise AssertionError(safe_error(error) + '; controls=' + json.dumps(visible, ensure_ascii=False) +
                                 '; Qt=' + json.dumps(list(self.diagnostics), ensure_ascii=False)) from None

    def action(self, kind, *args, input_text=None, **details):
        entry = dict(sequence=len(self.actions) + 1, kind=kind, qtPid=self.proc.pid, argv=['xdotool', *map(str, args)],
                     started=stamp(), **details)
        self.actions.append(entry)
        journal(self.proof / (self.prefix + '-actions.jsonl'), dict(stage='before', **entry))
        run('xdotool', *args, input_text=input_text)
        entry['finished'] = stamp()
        journal(self.proof / (self.prefix + '-actions.jsonl'), dict(stage='after', **entry))

    def _click_node(self, node, kind, **details):
        require(node.enabled, 'Physical target is disabled: ' + node.name)
        x, y, width, height = node.rect
        self.action(kind, 'mousemove', x + width // 2, y + height // 2, 'click', 1,
                    accessibleName=node.name, rect=list(node.rect), point=[x + width // 2, y + height // 2], **details)

    def click(self, name, kind='click'):
        self._click_node(self.find(name, enabled=True), kind)

    def focus(self, name):
        for _ in range(64):
            node = self.find(name, enabled=True)
            if node.states & FOCUSED:
                return node
            self.action('keyboard-focus', 'key', '--clearmodifiers', 'Tab', requestedName=name)
            time.sleep(.04)
        raise AssertionError('Named control is not reachable by physical Tab: ' + name)

    def fill(self, name, text, keyboard=False):
        if name == '新的待办内容' and not any(node.name == name for node in self.access.nodes()):
            self.action('open-quick-entry', 'key', '--clearmodifiers', 'ctrl+n')
            self.wait(lambda: self.find(name).states & FOCUSED, 'Ctrl+N exposes and focuses the quick draft')
        if keyboard:
            self.focus(name)
        else:
            self.click(name)
        self.wait(lambda: self.find(name).states & FOCUSED, 'physical field focus: ' + name)
        self.action('select-text', 'key', '--clearmodifiers', 'ctrl+a', accessibleName=name)
        self.action('type', 'type', '--clearmodifiers', '--delay', 2, '--', text, accessibleName=name)
        self.wait(lambda: self.find(name).text == text, 'typed field readback')

    def windows(self):
        result = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.proc.pid)],
                        text=True, stdout=sp.PIPE, stderr=sp.PIPE, timeout=8)
        require(result.returncode in (0, 1), 'Cannot enumerate original Qt PID windows')
        return result.stdout.splitlines()

    def window_info(self, ident):
        require(int(run('xdotool', 'getwindowpid', ident)) == self.proc.pid, 'Window belongs to another Qt process')
        # XTEST and AT-SPI use root-space client coordinates. Decorations must not offset hit tests.
        info = run('xwininfo', '-id', ident)
        geometry = {key: int(re.search(r'^\s*' + label + r':\s*(-?\d+)', info, re.M)[1])
                    for key, label in [('x', 'Absolute upper-left X'), ('y', 'Absolute upper-left Y'),
                                       ('width', 'Width'), ('height', 'Height')]}
        return dict(id=ident, name=run('xdotool', 'getwindowname', ident), pid=self.proc.pid, geometry=geometry)

    def new_entry_window(self):
        def mapped():
            found = [self.window_info(ident) for ident in self.windows()
                     if re.fullmatch(r'新建待办(?: [—–-] .+)?', run('xdotool', 'getwindowname', ident))]
            require(len(found) <= 1, 'More than one native new-entry window belongs to the original Qt process')
            if not found:
                return None
            window = found[0]
            parent = re.search(r'window id # (0x[0-9a-fA-F]+)',
                               run('xprop', '-id', window['id'], 'WM_TRANSIENT_FOR'))
            require(window['id'] != self.todo_window and parent
                    and int(parent[1], 16) == int(self.todo_window),
                    'New entry must be an independent native transient of the original Todo window')
            return dict(window, transientFor=str(int(parent[1], 16)))
        return self.wait(mapped, 'original-process native new-entry transient')

    def _row_control(self, nodes, row, name):
        found = [node for node in nodes if node.name == name and _contains(row.rect, node.rect)]
        require(len(found) == 1, 'Missing unique physical control within ' + row.description + ': ' + name)
        control = found[0]
        require(not any(item is not row and ROW.fullmatch(item.name) and _contains(item.rect, control.rect)
                        for item in nodes), 'Control geometry belongs to more than one Todo row: ' + name)
        return control

    def row_control(self, ident, kind, nodes=None, enabled=False):
        def observed(nodes):
            rows = [node for node in nodes if (identity := IDENTITY.fullmatch(node.description))
                    and identity[1] == ident]
            require(len(rows) <= 1, 'Duplicate UI stable ID: ' + ident)
            if not rows:
                return None
            row = rows[0]
            label = ROW.fullmatch(row.name)
            require(label is not None, 'ID-bearing control is not a Todo row: ' + ident)
            name = label[1] if kind == 'label' else ROW_ACTIONS[kind][label[2] == '已完成'] + label[1]
            control = self._row_control(nodes, row, name)
            return control if not enabled or control.enabled else None
        if nodes is not None:
            return observed(nodes)
        return self.wait(lambda: observed(self.access.nodes()), kind + ' in Todo ID=' + ident)

    def focus_row_control(self, ident, kind):
        for _ in range(64):
            node = self.row_control(ident, kind, enabled=True)
            if node.states & FOCUSED:
                return node
            self.action('keyboard-focus', 'key', '--clearmodifiers', 'Tab', requestedId=ident,
                        requestedName=node.name, requestedControl=kind)
            time.sleep(.04)
        raise AssertionError('Row control is not reachable by physical Tab: ' + ident + ' ' + kind)

    def open_row_menu(self, source, keyboard=False):
        if keyboard:
            self.focus_row_control(source['id'], 'checkbox')
        nodes = self.access.nodes()
        description = f"ID={source['id']}; revision={source['revision']}"
        rows = [node for node in nodes if node.description == description]
        require(len(rows) == 1, 'Context-menu origin lost its captured stable ID/revision')
        label = ROW.fullmatch(rows[0].name)
        require(label and label[1] == source['text'] and (label[2] == '已完成') == source['done'],
                'Context-menu origin changed before the physical gesture')
        control = self.row_control(source['id'], 'checkbox' if keyboard else 'label', nodes=nodes)
        require(control is not None and control.enabled, 'The ID-bound context-menu target is unavailable')
        previous = set(self.windows())
        if keyboard:
            require(control.states & FOCUSED, 'Keyboard context menu lost its original checkbox focus')
            self.action('keyboard-original-row-menu', 'key', '--clearmodifiers', 'shift+F10', captured=source)
        else:
            x, y, width, height = control.rect
            self.action('right-click-original-row-label', 'mousemove', x + width // 2, y + height // 2, 'click', 3,
                        accessibleName=control.name, rect=list(control.rect), captured=source)
        def mapped():
            windows = set(self.windows()) - previous
            require(len(windows) <= 1, 'More than one native popup opened for the captured Todo row')
            return self.window_info(windows.pop()) if windows else None
        return self.wait(mapped, 'native context menu belonging to the original Qt process')

    def rows(self, nodes=None):
        nodes = self.access.nodes() if nodes is None else nodes
        result = []
        for node in nodes:
            label = ROW.fullmatch(node.name)
            if not label:
                continue
            identity = IDENTITY.fullmatch(node.description)
            require(identity is not None, 'Shared row must expose actual stable ID and revision')
            ident, revision = identity.groups()
            checkbox = self._row_control(nodes, node, ROW_ACTIONS['checkbox'][label[2] == '已完成'] + label[1])
            result.append(dict(id=ident, text=label[1], done=label[2] == '已完成', revision=int(revision),
                               checked=bool(checkbox.states & CHECKED), rect=list(node.rect),
                               checkboxRect=list(checkbox.rect), checkboxAccessibleName=checkbox.name,
                               accessibleName=node.name, accessibleDescription=node.description))
        result.sort(key=lambda row: (row['rect'][1], row['rect'][0]))
        require(len({row['id'] for row in result}) == len(result), 'Duplicate UI stable IDs')
        return result

    def editor(self, nodes=None):
        nodes = self.access.nodes() if nodes is None else nodes
        fields = [node for node in nodes if node.name == '编辑待办内容']
        if not fields:
            return None
        require(len(fields) == 1, 'Missing unique shared text editor')
        return dict(text=fields[0].text, rect=list(fields[0].rect))

    def capture(self, label, value):
        require(re.fullmatch(r'[a-zA-Z0-9-]+', label), 'Invalid evidence label')
        from PIL import ImageGrab
        base = self.prefix + '-' + label
        window = self.window_info(self.todo_window)
        geometry = window['geometry']
        image = ImageGrab.grab(xdisplay=os.environ['DISPLAY'])
        try:
            image.save(self.proof / (base + '.png'))
            crop = image.crop((geometry['x'], geometry['y'], geometry['x'] + geometry['width'], geometry['y'] + geometry['height']))
            try:
                crop.save(self.proof / (base + '-todo.png'))
            finally:
                crop.close()
        finally:
            image.close()
        value = dict(value, observed=stamp(), screenshot=base + '.png', todoScreenshot=base + '-todo.png',
                     readback=base + '.json', todoWindow=window)
        nodes = self.access.nodes()
        record(self.proof / (base + '.json'), dict(value, visibleControls=[dict(name=n.name,
            text='[launch capability omitted]' if n.name == 'DSH 启动链接' else n.text,
            rect=list(n.rect), enabled=n.enabled, focused=bool(n.states & FOCUSED), description=n.description)
            for n in nodes if n.name or n.text]))
        return value

    def view(self, snapshot, artifact):
        expected, owner, last = projection(snapshot), snapshot['owner']['hostId'], []
        self.find('共享所有者：' + owner)
        def matches():
            last[:] = self.rows()
            return [{key: row[key] for key in ('id', 'text', 'done', 'revision')} for row in last] == expected and all(
                row['done'] == row['checked'] for row in last)
        try:
            self.wait(matches, 'screen-ordered owner rows, revisions and completion states')
            time.sleep(.2)
            self.wait(matches, 'stable screen-ordered row readback')
        except AssertionError as error:
            raise AssertionError(str(error) + '; expected=' + json.dumps(expected) + '; actual=' + json.dumps(last)) from None
        return self.capture(artifact, dict(ownerId=owner, rows=last, editor=self.editor(), qtPid=self.proc.pid,
                            rowHeights=[row['rect'][3] for row in last],
                            localStorage=client_storage(Path(os.environ['XDG_CONFIG_HOME']).parent),
                            observation='AT-SPI Properties.Get; actual rows sorted by screen y then x'))

    def open_todo(self, snapshot, generation):
        self.find('共享所有者：' + snapshot['owner']['hostId'])
        windows = self.windows()
        require(len(windows) == 1, 'Bare --todo must map only its native Todo window, without a workspace detour')
        self.todo_window = windows[0]
        initial = self.view(snapshot, 'first-open' if generation == 1 else 'cold-first-open')
        require(not self.actions, 'Default first read must require no navigation, mode selection or typing')
        return dict(defaultShared=True, initialView=initial, todoWindow=self.window_info(self.todo_window),
                    startupNavigation='none; untouched argv --todo, no source selection or profile edits')

    def ack_state(self, command):
        stage, expected = command['stage'], projection(command['snapshot'])
        require(stage in ('pending', 'disconnected', 'reconnected', 'reviewed', 'finished'), 'Unknown acknowledgement review stage')
        unknown_owner = stage in ('disconnected', 'reconnected')
        sent_name = '上次新增内容：' + command['sentText']
        pending_status = '新增结果待确认。请刷新列表，看看这条待办是否已添加。'
        reviewed_status = '已刷新列表。如果事项已添加，请点“结束核对”；如需重新提交，请点“重新编辑上次新增”。'
        status_by_stage = {
            'pending': pending_status,
            'disconnected': '新增结果待确认。重新连接原主机，再刷新列表。',
            'reconnected': pending_status,
            'reviewed': reviewed_status,
        }
        review_messages = set(status_by_stage.values())
        def matches():
            nodes = self.access.nodes()
            def named(name):
                found = [node for node in nodes if node.name == name]
                require(len(found) <= 1, 'Ambiguous acknowledgement control: ' + name)
                return found[0] if found else None
            field, add = named('新的待办内容'), named('添加')
            draft_text = field.text if field else ''
            submit_enabled = bool(add and add.enabled)
            owner = named('共享所有者：' + command['snapshot']['owner']['hostId'])
            footer = named('等待待办主机') if unknown_owner else owner
            sent, finish, reedit = (named(name) for name in (sent_name, '结束核对', '重新编辑上次新增'))
            refresh = named('刷新共享待办')
            rows = self.rows(nodes)
            statuses = [value for node in nodes for value in (node.name, node.text) if value in review_messages]
            confirmed = any(node.name == '待办已添加。' or node.text == '待办已添加。'
                            or (node.name.startswith('共享所有者：') and '待办已添加。' in node.description)
                            for node in nodes)
            if (not footer or (unknown_owner and owner) or draft_text != command['text']
                    or projection(dict(items=rows)) != expected):
                return None
            if not all(row['done'] == row['checked'] for row in rows):
                return None
            if stage == 'finished':
                if (sent or finish or reedit or statuses or submit_enabled != bool(draft_text)
                        or bool(field) != bool(add) or (not draft_text and field)):
                    return None
            else:
                if not field or not add or not sent or add.enabled or confirmed or set(statuses) != {status_by_stage[stage]}:
                    return None
                if stage == 'reviewed':
                    if not finish or not finish.enabled or not reedit or reedit.enabled != (not field.text):
                        return None
                elif any(control and control.enabled for control in (finish, reedit)):
                    return None
                if unknown_owner and (not refresh or refresh.enabled != (stage == 'reconnected')):
                    return None
            return dict(stage=stage, draftText=draft_text, sentText=sent.name[len('上次新增内容：'):] if sent else None,
                        submitEnabled=submit_enabled, reviewStatus=list(dict.fromkeys(statuses)),
                        confirmedSuccess=confirmed, footerStatus=footer.description,
                        finishEnabled=finish.enabled if finish else False, reeditEnabled=reedit.enabled if reedit else False,
                        refreshEnabled=refresh.enabled if refresh else False, rows=rows,
                        ownerId=command['snapshot']['owner']['hostId'] if owner else None, qtPid=self.proc.pid,
                        observation='read-only AT-SPI names/text/states and stable ID/revision descriptions')
        value = self.wait(matches, stage + ' acknowledgement review with separate unsent draft', seconds=25)
        return self.capture(command['artifact'], value)

    def activate_todo_input(self):
        # AT-SPI item focus and the native recipient of XTEST keys must agree.
        run('xdotool', 'windowactivate', '--sync', self.todo_window)
        require(run('xdotool', 'getactivewindow') == self.todo_window, 'Private seat has the wrong active window')

    def ack_connection(self, command, launch_url):
        reconnecting = command['op'] == 'ack-relogin'
        require(command['stage'] == ('reconnected' if reconnecting else 'disconnected'), 'Wrong connection checkpoint')
        require(self.windows() == [self.todo_window], 'Start the connection action from the original sole Todo window')
        self.activate_todo_input()
        self.click('连接待办主机', kind='open-product-connection-settings')
        settings = self.find('工作台设置')
        settings_windows = [self.window_info(window) for window in self.windows()
                            if '工作台设置' in run('xdotool', 'getwindowname', window)]
        require(len(settings_windows) == 1, 'Bind the physical login to the sole original-Qt settings window')
        settings_window = settings_windows[0]
        self.action('activate-product-connection-settings', 'windowactivate', '--sync', settings_window['id'])
        require(run('xdotool', 'getactivewindow') == settings_window['id'], 'Login settings must be the actual active X window')
        require(any(node.name == '引擎连接' and node.states & FOCUSED for node in self.access.nodes()),
                'The real engine-connection section must be selected before login/logout')
        current_session = None
        if reconnecting:
            require(not self.find('断开').enabled, 'Relogin must follow an observed real product logout')
            require(not self.find('连接').enabled, 'An empty disconnected login form must not submit yet')
            # Reuse f142/settings_x11.py Desktop.login: never read the masked field.
            hint = self.find('启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。')
            button = self.find('连接')
            left, top, width, height = hint.rect
            require(button.rect[1] > top + height and _contains(settings.rect, hint.rect) and
                    _contains(settings.rect, button.rect), 'Launch editor must lie between its controls in this settings window')
            point = [left + width // 2, (top + height + button.rect[1]) // 2]
            self.action('focus-private-launch-field', 'mousemove', *point, 'click', 1,
                        settingsWindow=settings_window, point=point, hintRect=list(hint.rect), buttonRect=list(button.rect),
                        target='native masked launch editor between the observed instruction and login button')
            self.action('clear-private-launch-field', 'key', '--clearmodifiers', 'ctrl+a')
            self.action('type-private-launch-capability', 'type', '--clearmodifiers', '--delay', 2, '--file', '-',
                        input_text=launch_url, input='anonymous stdin; capability omitted')
            self.find('连接', enabled=True)
            self.click('连接', kind='explicit-product-login')
            status = self.find('已登录 DSH').name
            self.find('断开', enabled=True)
            self.wait(lambda: not self.find('连接').enabled, 'authenticated login form returns to its idle state')
            current_session = self.find(self.original_session).name
        else:
            def selected_session():
                names = [node.name for node in self.access.nodes() if node.name.startswith('当前会话：')]
                require(len(names) <= 1, 'A single desktop host must have one current native chat')
                return names[0] if names else None
            self.original_session = self.wait(selected_session, 'original current native chat before logout')
            self.click('断开', kind='explicit-product-logout')
            status = self.find('尚未连接 DSH').name
            self.wait(lambda: not self.find('断开').enabled, 'product logout disables Disconnect')
        self.focus('添加聊天宿主')
        self.action('close-product-connection-settings', 'key', '--clearmodifiers', 'Escape')
        self.wait(lambda: not any(n.name == '工作台设置' for n in self.access.nodes()), 'connection settings closed')
        workbench = [window for window in self.windows() if window != self.todo_window]
        require(len(workbench) == 1, 'Connection settings must open exactly one actual product workbench')
        window = self.window_info(workbench[0])
        require(window['name'] == '小埃同学', 'Do not close an unrelated Qt window')
        self.action('close-connection-workbench', 'windowactivate', '--sync', workbench[0],
                    'key', '--clearmodifiers', 'alt+F4')
        self.wait(lambda: self.windows() == [self.todo_window], 'original Todo remains after closing connection workbench')
        run('xdotool', 'windowactivate', '--sync', self.todo_window)
        value = self.ack_state(command)
        return dict(value, connection=dict(status=status, qtPid=self.proc.pid, todoWindow=self.todo_window,
                    currentSessionBeforeLogout=self.original_session,
                    currentSessionAfterLogin=current_session,
                    workbench=window, mechanism='physical product logout/login; no process restart or state injection'))


    def command(self, command):
        op, keyboard = command['op'], command.get('keyboard', False)
        if op == 'view':
            return self.view(command['snapshot'], command['artifact'])
        if op not in ('view', 'draft-state', 'ack-state') and self.todo_window:
            self.activate_todo_input()
        if op in ('add', 'add-dialog', 'submit-draft'):
            before_ids = {row['id'] for row in self.rows()}
            field, button = '新的待办内容', '添加'
            new_window = None
            if op == 'add-dialog':
                require(self.find(field).text == command['preserveDraft'], 'Independent add must not replace the quick draft')
                self._click_node(self.find('新建待办', enabled=True, role='push button'), 'explicit-independent-new-entry')
                field, button = '新待办内容', '确定'
                new_window = self.new_entry_window()
                self.wait(lambda: self.find(field).states & FOCUSED
                          and run('xdotool', 'getactivewindow') == run('xdotool', 'getwindowfocus') == new_window['id'],
                          'independent new-entry field and XID receive native keyboard input')
                require(self.find(field).text == '', 'Each independent new-entry dialog starts empty')
                self.fill(field, command['text'], keyboard)
                self.capture(command['artifact'] + '-typed', dict(typedText=self.find(field).text,
                             quickDraft=self.find('新的待办内容').text, submitted=False, qtPid=self.proc.pid,
                             newEntryWindow=new_window))
            elif op == 'submit-draft':
                require(self.find(field).text == command['text'], 'Save the original retained draft without replacing or retyping it')
                self.focus(field)
            else:
                if keyboard:
                    self.action('keyboard-new', 'key', '--clearmodifiers', 'ctrl+n')
                    self.wait(lambda: self.find(field).states & FOCUSED, 'Ctrl+N focuses the compact new field')
                self.fill(field, command['text'], keyboard)
            require(self.find(button).enabled, 'Only an explicitly enabled add may be submitted')
            if keyboard:
                self.action('keyboard-add', 'key', '--clearmodifiers', 'Return', accessibleName=field)
            else:
                self.click(button)
            if op == 'add-dialog':
                self.wait(lambda: not any(n.name == field for n in self.access.nodes())
                          and new_window['id'] not in self.windows(), 'confirmed independent add closes its native window')
                self.wait(lambda: self.find('新建待办', role='push button').states & FOCUSED
                          and run('xdotool', 'getactivewindow') == run('xdotool', 'getwindowfocus') == self.todo_window,
                          'confirmed independent add restores its original opener and native focus')
            added = self.wait(lambda: [row for row in self.rows() if row['id'] not in before_ids], 'host-returned added row')
            require(len(added) == 1 and added[0]['text'] == command['text'] and added[0]['done'] is False,
                    'Unexpected visible row after physical add')
            def saved_status():
                return next(('待办已添加。' for n in self.access.nodes() if n.name.startswith('共享所有者：')
                             and '待办已添加。' in n.description), None)
            status = self.wait(saved_status, 'normal saved acknowledgement on the actual Todo header count')
            if op != 'add-dialog':
                self.wait(lambda: not any(n.name in ('新的待办内容', '添加') for n in self.access.nodes()),
                          'confirmed inline add closes the quick editor')
            draft = next((n.text for n in self.access.nodes() if n.name == '新的待办内容'), '')
            require(draft == (command['preserveDraft'] if op == 'add-dialog' else ''),
                    'Only the submitted field may clear after confirmed saving')
            value = dict(submittedText=command['text'], addedRow=added[0], keyboard=keyboard,
                         draftText=draft, saveStatus=status, qtPid=self.proc.pid, newEntryWindow=new_window)
            return self.capture(command['artifact'], value) if command.get('artifact') else value
        if op == 'submit-add':
            field = self.find('新的待办内容', enabled=True)
            require(field.text == command['text'] and self.find('添加').enabled,
                    'Submit only the original physically typed draft, without replacing or retyping it')
            before = self.rows()
            if keyboard:
                self.focus('新的待办内容')
                self.action('keyboard-submit-held-add', 'key', '--clearmodifiers', 'Return', accessibleName='新的待办内容')
            else:
                self.click('添加', kind='submit-held-add')
            self.wait(lambda: not self.find('添加').enabled, 'outstanding native add disables submission')
            require(self.find('新的待办内容').text == command['text'], 'Outstanding add retains its locked submitted field')
            require(not any(n.name.startswith('共享所有者：') and '待办已添加。' in n.description
                            for n in self.access.nodes()),
                    'An outstanding reply must not display the normal saved confirmation')
            return self.capture(command['artifact'], dict(submittedText=field.text, beforeRows=before, rows=self.rows(),
                                qtPid=self.proc.pid, submitEnabled=False, keyboard=keyboard))
        if op == 'ack-refresh':
            return self.click('刷新共享待办', kind='explicit-ack-authority-refresh')
        if op in ('ack-state', 'ack-return', 'ack-finish'):
            if op == 'ack-return':
                require(command['stage'] in ('pending', 'reviewed'), 'Blind Return is only tested while review gates submission')
                require(self.find('新的待办内容').text == command['text'] and not self.find('添加').enabled,
                        'Do not submit an unrelated draft after review has ended')
                self.focus('新的待办内容')
                self.action('ack-review-blind-return', 'key', '--clearmodifiers', 'Return', accessibleName='新的待办内容')
            elif op == 'ack-finish':
                require(command['stage'] == 'finished', 'End review must not resubmit or copy the old add')
                self.click('结束核对', kind='explicit-end-ack-review')
            return self.ack_state(command)
        if op == 'toggle':
            before = self.rows()
            target = next((row for row in before if row['id'] == command['id']), None)
            require(target is not None, 'Target checkbox is not in the real visible rows')
            if keyboard:
                control = self.focus_row_control(target['id'], 'checkbox')
                self.action('keyboard-check', 'key', '--clearmodifiers', 'space',
                            accessibleName=control.name, id=target['id'])
            else:
                self._click_node(self.row_control(target['id'], 'checkbox', enabled=True), 'click', id=target['id'])
            self.wait(lambda: any(row['id'] == target['id'] and row['revision'] > target['revision'] and
                                  row['done'] is not target['done'] and row['checked'] == row['done'] for row in self.rows()),
                      'host-returned checkbox completion revision')
            return dict(sourceRow=target, beforeRows=before, keyboard=keyboard)
        if op in ('edit-open', 'delete-open'):
            source = next((row for row in self.rows() if row['id'] == command['id']), None)
            require(source is not None, 'Captured operation target is not visible')
            owners = [node.name.removeprefix('共享所有者：') for node in self.access.nodes() if node.name.startswith('共享所有者：')]
            require(len(owners) == 1, 'No unambiguous visible owner handle')
            editing = op == 'edit-open'
            self.open_row_menu(source, keyboard=keyboard)
            self.click('编辑' if editing else '删除', kind='menu-' + op)
            captured = dict(ownerId=owners[0], **{key: source[key] for key in ('id', 'text', 'done', 'revision')})
            if editing:
                self.find('编辑待办内容')
                return dict(self.editor(), captured=captured, keyboard=keyboard)
            self.find('删除', enabled=True)
            return self.capture(command['artifact'], dict(captured=captured, keyboard=keyboard, confirmationOpen=True))
        if op == 'edit-text':
            self.fill('编辑待办内容', command['text'], keyboard)
            return self.capture(command['artifact'], self.editor())
        if op == 'edit-save':
            before = self.editor()
            require(before is not None, 'No captured editor to save')
            if keyboard:
                self.action('keyboard-save', 'key', '--clearmodifiers', 'ctrl+Return', accessibleName='编辑待办内容')
            else:
                self.click('保存')
            return dict(submittedForm=before, keyboard=keyboard)
        if op == 'edit-cancel':
            if keyboard:
                self.action('keyboard-abandon-draft', 'key', '--clearmodifiers', 'Escape')
            else:
                self.click('取消')
            self.wait(lambda: self.editor() is None, 'editor explicitly abandoned without reapplying draft')
            return dict(editorClosed=True, keyboard=keyboard)
        if op == 'delete-confirm':
            if keyboard:
                self.wait(lambda: self.find('删除', enabled=True).states & FOCUSED, 'delete confirmation has keyboard focus')
                self.action('keyboard-confirm-delete', 'key', '--clearmodifiers', 'Return', accessibleName='删除')
            else:
                self.click('删除')
            self.wait(lambda: all(row['id'] != command['id'] for row in self.rows()), 'host-returned removal of the captured stable ID')
            return dict(removedId=command['id'], keyboard=keyboard)
        if op == 'draft-add':
            self.fill('新的待办内容', command['text'], keyboard)
            return self.capture(command['artifact'], dict(draftText=self.find('新的待办内容').text, rows=self.rows()))
        if op == 'draft-clear':
            self.click('新的待办内容')
            self.action('explicitly-abandon-quick-draft', 'key', '--clearmodifiers', 'ctrl+a', 'BackSpace',
                        accessibleName='新的待办内容')
            self.wait(lambda: self.find('新的待办内容').text == '', 'quick draft explicitly abandoned')
            return self.capture(command['artifact'], dict(draftText='', rows=self.rows()))
        if op == 'draft-state':
            editing = command.get('editor', False)
            field, button = ('编辑待办内容', '保存') if editing else ('新的待办内容', '添加')
            self.wait(lambda: self.find(field).text == command['text'], 'unsaved visible draft retained')
            status = None
            if command.get('unavailable'):
                self.wait(lambda: not self.find(button).enabled, 'unavailable native writer disables ' + button, seconds=25)
                def unavailable_status():
                    for node in self.access.nodes():
                        for value in (node.name, node.text):
                            if value and value not in ('共享待办 · 由主机保存', '正在等待主机确认…') and re.search(
                                    r'未连接|未就绪|不可用|不能写入|无法|失败|拒绝|离线|network|refused|unavailable|disconnected|closed|failed', value, re.I):
                                return value
                    return None
                status = self.wait(unavailable_status, 'visible unavailable authority status')
            if command.get('attempt'):
                self.focus(field)
                self.action('offline-save-attempt' if editing else 'offline-add-attempt',
                            'key', '--clearmodifiers', 'ctrl+Return' if editing else 'Return', accessibleName=field)
                self.wait(lambda: self.find(field).text == command['text'], 'Return preserves the rejected draft')
            return self.capture(command['artifact'], dict(draftText=self.find(field).text, editor=self.editor(),
                submitEnabled=self.find(button).enabled, unavailableStatus=status, rows=self.rows()))
        if op == 'refresh':
            require(self.editor() is None, 'Explicitly close the modal editor before reaching Refresh')
            self.click('刷新共享待办', kind='explicit-authority-refresh')
            control = self.row_control(command['snapshot']['items'][0]['id'], 'checkbox', enabled=True)
            return dict(self.view(command['snapshot'], command['artifact']), completionControlEnabled=control.enabled)
        if op == 'quit':
            require(self.editor() is None, 'Do not silently discard a failed proof draft during normal shutdown')
            self.window_info(self.todo_window)
            require(self.windows() == [self.todo_window], 'Default --todo must have only its original window at shutdown')
            self.action('close-todo', 'windowactivate', '--sync', self.todo_window, 'key', '--clearmodifiers', 'alt+F4')
            code = self.proc.wait(timeout=10)
            require(code == 0, 'Normal --todo Alt+F4 did not exit the original Qt process zero')
            return dict(qtExit=code, normal=True, method='Openbox Alt+F4 sole --todo window; original Qt waitpid',
                        qtPid=self.proc.pid, closedAt=stamp())
        raise ValueError('Unsupported physical UI operation: ' + op)


def main():
    os.umask(0o077)
    who, generation = os.environ['F050_ROLE'], int(os.environ['F050_GENERATION'])
    require(who in ('A', 'B') and generation in (1, 3), 'Only the two assigned GUI clients are permitted')
    app = Path(os.environ['F050_DESKTOP'])
    require(len(sys.argv) == 2 and Path(sys.argv[1]) == app and app.resolve(strict=True) == app, 'Use the designated actual Qt ELF')
    require(Path(os.environ['XDG_CONFIG_HOME']) == Path(os.environ['F050_STATE']) / 'clients' / who / 'config', 'Incorrect isolated client profile')
    require(os.environ['LANG'] == os.environ['LC_ALL'] == 'C.UTF-8', 'Known driver locale required')
    xpid, address = private_display()
    config = json.loads(sys.stdin.readline())
    prefix = who + '-g' + str(generation)
    status = dict(actorPid=os.getpid(), xvfbPid=xpid, started=stamp())
    proc, access, ui = None, None, None
    # Isolate the application's data without hiding Openbox's installed theme and keymap from the WM.
    wm_env = dict(os.environ, XDG_DATA_DIRS='/usr/local/share:/usr/share', XDG_CONFIG_DIRS='/etc/xdg')
    wm_log = Path(os.environ['F050_RUN']) / (prefix + '-openbox.log')
    with wm_log.open('wb') as log:
        wm = sp.Popen(['openbox', '--sm-disable', '--config-file', '/etc/xdg/openbox/rc.xml'],
                      env=wm_env, stdout=log, stderr=log)
    code = 0
    try:
        deadline = time.monotonic() + 10
        while not re.search(r'window id # 0x[1-9a-fA-F][0-9a-fA-F]*', run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK')):
            require(wm.poll() is None and time.monotonic() < deadline, 'Private Openbox did not acquire the display')
            time.sleep(.05)
        qt_env = dict(os.environ, LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8',
                      LOCPATH=str(Path(os.environ['F050_STATE']) / 'locale'), GXDE_DSH_LAUNCH_URL=config['url'])
        proc = sp.Popen([str(app), '--todo'], env=qt_env,
                        stdout=sp.DEVNULL, stderr=sp.PIPE)
        status['qtPid'] = proc.pid
        diagnostics = deque(maxlen=8)
        def collect_qml():
            for data in proc.stderr:
                line = data.decode('utf-8', errors='replace').strip()
                if 'TodoWindow.qml:' in line and not re.search(r'http|cookie|token|bearer|secret|password', line, re.I):
                    diagnostics.append(line[:320])
        Thread(target=collect_qml, daemon=True).start()
        access = Accessibility(proc.pid)
        ui = Client(proc, access, diagnostics, prefix)
        initial = ui.open_todo(config['snapshot'], generation)
        require(Path('/proc/' + str(proc.pid) + '/exe').resolve() == app, 'Not the original shipping Qt ELF process')
        argv = [os.fsdecode(arg) for arg in Path('/proc/' + str(proc.pid) + '/cmdline').read_bytes().split(b'\0') if arg]
        require(argv == [str(app), '--todo'], 'The real product process must retain untouched --todo argv')
        send(dict(ready=True, pid=proc.pid, actorPid=os.getpid(), argv=argv, display=os.environ['DISPLAY'],
                  xvfbPid=xpid, home=os.environ['HOME'], xdg=os.environ['XDG_CONFIG_HOME'],
                  dbusSha256=hashlib.sha256(address.encode()).hexdigest(),
                  locale=qt_env['LC_ALL'], actions=list(ui.actions), **initial))
        for line in sys.stdin:
            command, start = json.loads(line), len(ui.actions)
            try:
                if command['op'] in ('ack-disconnect', 'ack-relogin'):
                    value = ui.ack_connection(command, config['url'])
                else:
                    value = ui.command(command)
                send(dict(value=value, actions=ui.actions[start:]))
                if command['op'] == 'quit':
                    status['shutdown'] = value
                    break
            except Exception as error:
                failure = dict(error=safe_error(error), operation=command['op'], **stamp())
                try:
                    failure['surface'] = ui.capture('failure-' + str(start), dict(rows=ui.rows(), editor=ui.editor()))
                except Exception as capture_error:
                    failure['captureError'] = safe_error(capture_error)
                journal(ui.proof / (prefix + '-failures.jsonl'), failure)
                send(dict(error=failure['error'], evidence=prefix + '-failures.jsonl', actions=ui.actions[start:]))
                if command['op'] == 'quit':
                    code = 2
                    break
    except Exception as error:
        code = 2
        status['error'] = safe_error(error)
        send(dict(ready=False, error=status['error']))
    finally:
        forced = proc is not None and proc.poll() is None
        if forced:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
        if access is not None:
            access.close()
        wm.terminate()
        try:
            wm.wait(timeout=3)
        except sp.TimeoutExpired:
            wm.kill()
            wm.wait(timeout=3)
        status.update(qtExit=proc.returncode if proc is not None else None, actorExit=code, openboxExit=wm.returncode,
                      forcedQtCleanup=forced, finished=stamp())
        record(Path(os.environ['F050_RUN']) / (prefix + '-process.json'), status)
    return code


if __name__ == '__main__':
    try:
        exit_code = main()
    except Exception as error:
        send(dict(ready=False, error=safe_error(error)))
        exit_code = 2
    raise SystemExit(exit_code)
