#!/usr/bin/env python3
"""Owned-file, physical-input journey through the installed manual Portal frame."""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import sys
import time

from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _CHECKED
from attachments.verify import line, require
from portal_popup_x11 import PORTAL, WindowAccessibility, same_caption
from portal_single_writer import desktop as w, remove_ack_x11 as ack
from portal_single_writer.manual_frame_input import FrameInput

EDGE_SCENES = ('manual-edge-roomy', 'manual-edge-narrow')
SCENES = ('manual-frame-roomy', 'manual-frame-narrow', *EDGE_SCENES)
INFO, EDITOR, HIDE = '查看文件信息', '本地处理结果', '隐藏传送门'
PASTE, CLOSE = '粘贴原始图片、文件或文本', '关闭'
FOCUSED = 1 << 12
ACCESSIBLE = 'org.a11y.atspi.Accessible'
COMPONENT = 'org.a11y.atspi.Component'
TEXT = 'org.a11y.atspi.Text'
PROPERTIES = 'org.freedesktop.DBus.Properties'


def inside(child, parent):
    x, y, width, height = child
    px, py, pw, ph = parent
    return width > 0 and height > 0 and px <= x and py <= y and x + width <= px + pw and y + height <= py + ph


def intersect(rects):
    x, y = max(r[0] for r in rects), max(r[1] for r in rects)
    right, bottom = min(r[0] + r[2] for r in rects), min(r[1] + r[3] for r in rects)
    return [x, y, max(0, right - x), max(0, bottom - y)]


def node_record(node):
    return {'name': node.name, 'text': node.text, 'rect': list(node.rect),
            'states': node.states, 'interfaces': sorted(node.interfaces)}


def safe_error(error):
    text = type(error).__name__ + ': ' + str(error)
    for secret in sorted(w.SECRETS, key=len, reverse=True):
        text = text.replace(secret, '[redacted capability]')
    return text


class Journey:
    def __init__(self, proof, report):
        self.proof, self.report = proof, report
        self.commands = w.RecordedCommands(report)
        self.accessibility = None
        self.app = self.input = self.host = None
        self.result_xid = None
        self.original = self.saved = self.storage = None
        self.phase('prepare-display')

    def phase(self, value):
        self.report['phase'] = value

    def wait(self, description, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while True:
            if self.app is not None:
                require(self.app.poll() is None, 'The real installed Qt process exited during ' + description)
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, 'Timed out: ' + description)
            time.sleep(.08)

    @property
    def caption(self):
        return INFO if self.result_xid else PORTAL

    def nodes(self, role=None):
        return self.accessibility.in_window(self.app.pid, self.caption, role=role)

    def window(self):
        if self.result_xid:
            # The scoped window precedes its equally titled dialog content.
            return self.nodes()[0]
        windows = [node for node in self.nodes() if same_caption(node.name, PORTAL)]
        require(len(windows) == 1, 'Missing or ambiguous process-owned Portal accessible window')
        return windows[0]

    def find(self, name, interface='Action'):
        def lookup():
            found = [node for node in self.nodes() if node.name == name
                     and (interface is None or interface in node.interfaces)
                     and (interface != 'Action' or node.enabled)]
            require(len(found) <= 1, 'Ambiguous control in ' + self.caption + ': ' + name)
            return found[0] if found else None
        return self.wait(self.caption + ' control ' + name, lookup)

    def reference(self, name, interface):
        """Read only: retain the actual accessible object and its ancestor clips."""
        root = self.accessibility._root(self.app.pid)
        require(root is not None, 'The installed Qt process has no accessibility root')
        call = self.accessibility._call
        owners = []
        for bus, path in call(*root, ACCESSIBLE, 'GetChildren'):
            ref = (str(bus) or root[0], str(path))
            if same_caption(str(call(*ref, PROPERTIES, 'Get', ACCESSIBLE, 'Name')), self.caption):
                owners.append(ref)
        require(len(owners) == 1, 'Missing or ambiguous accessible window owner')
        pending, seen, matches = [(owners[0], [])], set(), []
        while pending:
            ref, ancestors = pending.pop()
            if ref in seen or ref[1].endswith('/null'):
                continue
            seen.add(ref)
            require(len(seen) < 2500, 'Unexpectedly large private accessible tree')
            actual = str(call(*ref, PROPERTIES, 'Get', ACCESSIBLE, 'Name'))
            if actual == name:
                interfaces = {str(value).rsplit('.', 1)[-1] for value in call(*ref, ACCESSIBLE, 'GetInterfaces')}
                if interface in interfaces:
                    matches.append((ref, ancestors))
            pending.extend(((str(bus) or ref[0], str(path)), [*ancestors, ref])
                           for bus, path in call(*ref, ACCESSIBLE, 'GetChildren'))
        require(len(matches) == 1, 'Missing or ambiguous accessible object: ' + name)
        return matches[0]

    def native_rect(self, rect, window, client):
        x, y, width, height = rect
        wx, wy, ww, wh = window.rect
        require(ww > 0 and wh > 0, 'Accessible window has no coordinate extent')
        left = client[0] + math.floor((x - wx) * client[2] / ww)
        top = client[1] + math.floor((y - wy) * client[3] / wh)
        right = client[0] + math.ceil((x + width - wx) * client[2] / ww)
        bottom = client[1] + math.ceil((y + height - wy) * client[3] / wh)
        return [left, top, right - left, bottom - top]

    def client(self):
        if not self.result_xid:
            return self.input.frame()
        native = self.input.native
        geometry = native.geometry(self.result_xid)
        require(geometry and native.property(self.result_xid, '_NET_WM_PID') == [self.app.pid]
                and native.property(self.result_xid, 'WM_TRANSIENT_FOR') == [int(self.xid)],
                'Result is not a mapped transient of the installed Portal')
        return geometry['rect']

    def viewport(self, node, *, body=False):
        window, client, area = self.window(), self.client(), self.input.work_area()
        require(inside(client, area), 'Manual Portal client extends outside the usable work area')
        ref, ancestors = self.reference(node.name, 'Action' if 'Action' in node.interfaces else 'Text')
        rects, clips, chrome = [client, area], [], {}
        for ancestor in ancestors:
            role = str(self.accessibility._call(*ancestor, ACCESSIBLE, 'GetRoleName'))
            if role not in ('scroll pane', 'viewport') and not (body and role == 'panel'):
                continue
            rect = list(map(int, self.accessibility._call(
                *ancestor, COMPONENT, 'GetExtents', self.accessibility.dbus.UInt32(0))))
            if rect[2] > 0 and rect[3] > 0:
                native = self.native_rect(rect, window, client)
                rects.append(native)
                clips.append({'role': role, 'accessible': rect, 'native': native})
        if body:
            # The staging header and factory both scroll. Only row controls also
            # have the ListView clip, which anchors.fill the sibling drop area.
            require(clips, 'Missing accessible Portal body clip')
            if node.name.startswith(('选择 ', '固定 ', '取消固定 ', '内容操作 ', '拖出原始内容 ')):
                drop = self.find('暂存区放置区', interface=None)
                require(drop.visible and min(drop.rect[2:]) > 0, 'No visible staging list viewport')
                bounds = self.native_rect(drop.rect, window, client)
                rects.append(bounds)
                chrome = {'stagingList': bounds}
            require(min(intersect(rects)[2:]) > 0, 'Empty clipped Portal body viewport')
        return {'target': self.native_rect(node.rect, window, client), 'viewport': intersect(rects),
                'client': client, 'workArea': area, 'ancestorClips': clips, 'fixedChrome': chrome,
                'object': list(ref)}, window

    def visible(self, node, *, body=False):
        observed, window = self.viewport(node, body=body)
        if self.result_xid:
            x, y, width, height = observed['target']
            observed['point'] = [x + width // 2, y + height // 2]
        else:
            observed['point'] = self.input.point(node, window)
        require(node.visible and node.enabled and inside([*observed['point'], 1, 1], observed['viewport']),
                'Control center is clipped or obscured outside its actual viewport: ' + node.name)
        return observed

    def wheel(self, viewport, direction):
        x, y, width, height = viewport
        require(width > 24 and height > 24, 'No usable body viewport for a physical wheel gesture')
        self.commands.run('xdotool', 'mousemove', x + width - 12, y + height // 2, 'click', direction)
        time.sleep(.10)

    def reveal(self, name):
        deadline = time.monotonic() + 12
        for _ in range(24):
            node = self.find(name)
            geometry, _ = self.viewport(node, body=True)
            x, y, width, height = geometry['target']
            if node.visible and inside([x + width // 2, y + height // 2, 1, 1], geometry['viewport']):
                self.visible(node, body=True)
                return node
            require(time.monotonic() < deadline, 'Physical scrolling did not expose ' + name)
            direction = 4 if geometry['target'][1] < geometry['viewport'][1] else 5
            self.wheel(geometry['viewport'], direction)
        raise AssertionError('Physical scrolling did not expose ' + name)

    def tab_to(self, name):
        deadline = time.monotonic() + 18
        for presses in range(65):
            target = self.find(name)
            if target.states & FOCUSED:
                return presses
            require(time.monotonic() < deadline, 'Tab traversal did not reach ' + name)
            self.input.key('Tab')
            time.sleep(.04)
        raise AssertionError('Tab traversal did not reach ' + name)

    def mapped(self):
        return 'Map State: IsViewable' in self.commands.text('xwininfo', '-id', self.xid)

    def capture(self, tag, *, target=None, body=False):
        nodes = self.nodes()
        w.encoded([node_record(node) for node in nodes])
        xid = self.result_xid or self.xid
        info = self.commands.text('xwininfo', '-id', xid)
        observed = {'phase': tag, 'process': w.process(self.app.pid), 'xid': xid,
                    'client': self.client(), 'workArea': self.input.work_area(), 'mapped': 'Map State: IsViewable' in info,
                    'nativeFocus': self.commands.text('xdotool', 'getwindowfocus'),
                    'xwininfo': info,
                    'nodes': [node_record(node) for node in nodes]}
        if target is not None:
            observed['target'] = self.visible(target, body=body)
        self.input.snapshot(tag)
        observed['screenshotTag'] = tag
        self.report['steps'].append(observed)
        w.save(w.OUTPUT / (tag + '-ui.json'), observed)
        return observed

    def launch(self):
        self.phase('launch-installed-portal')
        self.accessibility = WindowAccessibility()
        app = Path(os.environ['W3_APP'])
        require(app == Path('/mnt/installation/bin/gxde-aios-desktop')
                and os.environ['W3_CLIPBOARD'] == '/mnt/helpers/portal_drag_source',
                'Only the private installed application and native clipboard helper may run')
        screen = list(map(int, self.commands.text('xdotool', 'getdisplaygeometry').split()))
        scale = float(os.environ['QT_SCALE_FACTOR'])
        wanted = ([1520, 1100], 1.5) if os.environ['W7_PORTAL_SCENE'].endswith('-roomy') else ([560, 920], 2.0)
        self.report['display'] = {'nativePixels': screen, 'qtScaleFactor': scale}
        require((screen, scale) == wanted, 'The real private display does not match the requested frame scene')
        self.host = self.proof.start_host('present')
        self.env = dict(os.environ, GXDE_DSH_LAUNCH_URL=self.host.launch_url,
                        LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8", LANGUAGE="zh_CN")
        self.app = self.proof.children.start([app, '--portal'], env=self.env)
        require((Path('/proc') / str(self.app.pid) / 'exe').resolve() == app,
                'Portal is not the requested installed Qt executable')
        pattern = '^' + re.escape(PORTAL) + r'( [—–] GXDE AIOS 桌面工作台)?$'
        def window_id():
            values = self.commands.text('xdotool', 'search', '--all', '--onlyvisible', '--pid', self.app.pid,
                                        '--name', pattern, allowed=(0, 1)).split()
            require(len(values) <= 1, 'More than one installed Portal window is visible')
            return values[0] if values else None
        self.xid = self.wait('installed Portal native client', window_id, 15)
        require(int(self.commands.text('xdotool', 'getwindowpid', self.xid)) == self.app.pid,
                'Portal X11 client is owned by a different process')
        self.input = FrameInput(self.app.pid, self.xid, self.report)
        self.find(HIDE)
        self.commands.run('xdotool', 'windowactivate', '--sync', self.xid)
        def attached():
            view = self.host.observe('native-attachment')
            return view if any(row['source'] == 'qt' and row['path'] == w.ROUTE
                               and row['method'] == 'GET' and row.get('status') == 200
                               for row in view['requests']) else None
        initial = self.wait('native authenticated staging acknowledgement', attached, 20)
        require(initial['snapshot']['revision'] == 0 and initial['snapshot']['items'] == [],
                'The manual-frame scene did not start with a private empty service')
        self.report['nativeHints'] = self.commands.text('xprop', '-id', self.xid, 'WM_NORMAL_HINTS', '_NET_FRAME_EXTENTS')
        if os.environ['W7_PORTAL_SCENE'] in EDGE_SCENES:
            expected = [24, 24, screen[0] - 36, screen[1] - 36]
            require(self.input.work_area() == expected, 'The WM did not apply the private reserved margins')
        self.capture('opening', target=self.find(HIDE))

    def stage(self):
        self.phase('native-clipboard-paste')
        directory = w.PROFILE / 'manual-frame-inputs'
        directory.mkdir(mode=0o700)
        name = 'W7FrameOwned' + '0123456789ABCDEF' * 10 + '.frameowned'
        require(160 <= len(name.encode('utf-8')) < 255 and not any(c.isspace() for c in name),
                'The private filename must be long and contain no break opportunities')
        self.original = directory / name
        self.original.write_bytes(bytes((index * 73 + 19) % 256 for index in range(521)))
        self.before = w.file_record(self.original, w.PROFILE)
        self.report['originalBefore'] = self.before
        owner = self.proof.children.start([os.environ['W3_CLIPBOARD'], '--offer-file', self.original],
                                         env=self.env, protocol=True)
        try:
            require(line(owner.stdout.fileno(), 5) == 'ready', 'Native clipboard helper did not own the real selection')
            actions = self.find('暂存区批量操作')
            self.visible(actions)
            self.input.click(actions, self.window())
            paste = self.find(PASTE)
            self.visible(paste)
            self.input.click(paste, self.window())
            def acknowledged():
                view = self.host.observe('clipboard-stage-ack')
                snapshot = view['snapshot']
                posts = [row for row in view['requests'] if row['path'] == w.ROUTE and row['method'] == 'POST']
                if (snapshot['revision'] == 1 and len(snapshot['items']) == 1 and posts
                        and all(row['source'] == 'qt' and row.get('status') == 200 for row in posts)):
                    return view
                return None
            view = self.wait('acknowledged native file staging', acknowledged, 20)
            self.saved = view['snapshot']
            entry, = self.saved['items']
            require(entry['name'] == name and entry['kind'] == 'file'
                    and entry['blob'] == {'sha256': self.before['sha256'], 'byteLength': self.before['byteLength']},
                    'Authoritative staged original differs from the private unknown binary')
            self.stage_posts = [row['order'] for row in view['requests']
                                if row['path'] == w.ROUTE and row['method'] == 'POST']
            row = self.reveal('选择 ' + name)
            if not row.states & _CHECKED:
                self.input.click(row, self.window())
            self.wait('explicitly selected visible original', lambda: self.selected())
        finally:
            self.proof.children.terminate(owner, 'native-file-offer-complete')
        self.storage = w.business_storage()
        self.action_object, _ = self.reference(INFO, 'Action')
        self.capture('staged-original', target=self.find('选择 ' + name), body=True)
        self.audit('staged-original')

    def selected(self):
        return {node.name[len('选择 '):] for node in self.nodes()
                if node.name.startswith('选择 ') and node.states & _CHECKED} == {self.original.name}

    def audit(self, tag):
        view = self.host.observe(tag)
        snapshot = view['snapshot']
        require(snapshot == self.saved and view['carrier']['status'] == 200
                and view['carrier']['body'] == {'ok': True, 'snapshot': snapshot},
                'Read-only frame or result interaction changed the acknowledged service snapshot')
        require(snapshot['scope']['workspaceId'] is None and snapshot['scope']['sessionId'] is None,
                'The journey escaped the global desktop staging bucket')
        posts = [row for row in view['requests'] if row['path'] == w.ROUTE and row['method'] == 'POST']
        post_orders = [row['order'] for row in posts]
        # File information reads original bytes using another POST on this route.
        # The stock observer exposes no op; unchanged service/storage below proves non-mutation.
        require(post_orders[:len(self.stage_posts)] == self.stage_posts
                and post_orders == sorted(set(post_orders))
                and all(row['source'] == 'qt' and row.get('status') == 200 for row in posts),
                'Staging-route POST evidence lost its history or contains a foreign or unsuccessful request')
        require(view['modelRequests'] == 0, 'The file-information journey requested a model')
        require(view['originals'] == [{'itemId': item['id'], **item['blob']} for item in snapshot['items']],
                'Authoritative original bytes do not match the staged digest and size')
        storage = w.business_storage()
        original = w.file_record(self.original, w.PROFILE)
        require(original == self.before and storage == self.storage,
                'An original, staged blob, or authoritative index changed bytes, identity, mtime, or mode')
        record = {'phase': tag, 'snapshot': snapshot, 'original': original, 'storage': storage,
                  'nativePosts': posts, 'additionalQtPostOrders': post_orders[len(self.stage_posts):],
                  'modelRequests': view['modelRequests']}
        self.report['checkpoints'].append(record)
        w.save(w.OUTPUT / (tag + '-authoritative.json'), record)

    def result_key(self, *keys):
        # FrameInput.key activates the Portal, stealing focus from its transient.
        focus = self.input.native.snapshot()
        require(focus['activeWindow'] == focus['focusWindow'] == self.result_xid
                and focus['focusPid'] == self.app.pid, 'Native focus left the result window')
        self.commands.run('xdotool', 'key', '--clearmodifiers', '--delay', 40, *keys)

    def result(self, tag):
        self.phase(tag)
        native = self.input.native
        def active_result():
            xid = native.active()
            if (xid and xid != int(self.xid) and native.property(xid, '_NET_WM_PID') == [self.app.pid]
                    and native.property(xid, 'WM_TRANSIENT_FOR') == [int(self.xid)]
                    and same_caption(native.property(xid, '_NET_WM_NAME'), INFO)):
                return xid
        self.result_xid = self.wait('active file information transient', active_result)
        editor = self.find(EDITOR, 'Text')
        text = editor.text.replace('\u2029', '\n')
        fields = ('文件名：' + self.original.name, '字节数：' + str(self.before['byteLength']),
                  'SHA-256：' + self.before['sha256'])
        require(all(field in text.splitlines() for field in fields),
                'Actual displayed file information differs from the owned filename, byte count, or digest')
        dialogs = [node for node in self.nodes('dialog') if node.visible]
        require(len(dialogs) == 1, 'The file information did not open one real visible result dialog')
        dialog = dialogs[0]
        window, client = self.window(), self.client()
        require(inside(self.native_rect(dialog.rect, window, client), client), 'Result dialog extends outside the client')
        # Qt Quick's AT-SPI text range extents may be empty even for painted glyphs.
        # Operate the real editor and observe the selection at the native clipboard instead.
        observed, _ = self.viewport(editor)
        close = self.find(CLOSE)
        footer_top = self.native_rect(close.rect, window, client)[1]
        dx, dy, dw, _ = self.native_rect(dialog.rect, window, client)
        clip = intersect([observed['viewport'], observed['target'], [dx, dy, dw, footer_top - dy]])
        require(min(clip[2:]) > 24, 'Result editor has no unobscured input area')
        # The document can remain scrolled on reopen; its origin need not be inside the popup.
        self.commands.run('xdotool', 'mousemove', clip[0] + clip[2] // 2, clip[1] + clip[3] // 2, 'click', 1)
        self.wait('focused result editor', lambda: self.find(EDITOR, 'Text').states & FOCUSED)
        self.result_key('ctrl+Home')
        self.capture(tag + '-start')
        self.commands.run(os.environ['W3_CLIPBOARD'], '--clear-clipboard')
        self.result_key('ctrl+shift+End', 'ctrl+c')
        copied = self.commands.run(os.environ['W3_CLIPBOARD'], '--read-clipboard').stdout.decode('utf-8')
        require(copied == text, 'Physical selection did not copy the complete file details')
        self.capture(tag + '-end')
        self.report['results'].append({'phase': tag, 'displayedText': text, 'editorViewport': clip,
                                       'dialog': node_record(dialog), 'copiedSha256': w.digest(copied.encode())})
        self.audit(tag)

    def dismiss(self, gesture, tag):
        self.phase(tag)
        if gesture == 'Close':
            close = self.find(CLOSE)
            observed = self.capture(tag + '-close-target', target=close)
            self.commands.run('xdotool', 'mousemove', *observed['target']['point'], 'click', 1)
        else:
            require(gesture == 'Escape', 'Unknown physical dismissal gesture')
            self.result_key('Escape')
        self.wait('real result dismissal', lambda: self.input.native.geometry(self.result_xid) is None
                  and not any(node.name == EDITOR and node.visible for node in self.nodes()))
        self.result_xid = None
        def restored():
            target = self.find(INFO)
            return target if target.states & FOCUSED else None
        target = self.wait('focus restored to original file-info action', restored, 5)
        require(self.reference(INFO, 'Action')[0] == self.action_object and self.selected(),
                'Dismissal replaced the original action or changed its selected file')
        require(int(self.commands.text('xdotool', 'getwindowfocus')) == int(self.xid),
                'Dismissal left native focus outside the real Portal client')
        self.capture(tag + '-restored-focus', target=target, body=True)

    def actions(self):
        for route, gesture, second in (('pointer', 'Close', 'Escape'), ('keyboard', 'Escape', 'Close')):
            self.phase(route + '-file-info-action')
            if route == 'pointer':
                target = self.reveal(INFO)
            else:
                self.reveal('选择 ' + self.original.name)
                header_tabs = self.tab_to(HIDE)
                self.capture('keyboard-header-focus', target=self.find(HIDE))
                action_tabs = self.tab_to(INFO)
                self.report['keyboardTraversal'] = {'headerTabs': header_tabs, 'actionTabs': action_tabs}
                target = self.find(INFO)
            self.capture(route + '-action-before-open', target=target, body=True)
            if route == 'pointer':
                self.input.click(target, self.window())
            else:
                self.input.key('space')
            self.result(route + '-result')
            self.dismiss(gesture, route + '-dismiss-' + gesture.lower())
            # No focus API or intervening Tab: prove the exact restored button works.
            self.input.key('space')
            self.result(route + '-keyboard-reopen')
            self.dismiss(second, route + '-dismiss-' + second.lower())

    def edge_controls(self, tag):
        row = '选择 ' + self.original.name
        for name in (row, '固定传送门面板'):
            node = self.reveal(name) if name == row else self.find(name)
            initial = bool(node.states & _CHECKED)
            for expected in (not initial, initial):
                target = self.find(name)
                self.visible(target, body=name == row)
                self.input.click(target, self.window())
                self.wait('physical toggle ' + name, lambda: bool(self.find(name).states & _CHECKED) == expected)
        self.capture(tag, target=self.find(HIDE))
        self.audit(tag)

    def hide(self):
        self.phase('physical-frame-edges')
        scene = os.environ['W7_PORTAL_SCENE']

        def title_point():
            # Resolve after resize: the window grid can precede the draggable staging header.
            return self.visible(self.find('暂存区', 'Text'), body=True)['point']

        settled = self.input.exercise_edges(scene, title_point)['framePx']
        if scene in EDGE_SCENES:
            self.edge_controls('settled-controls')
        self.capture('after-frame-edges', target=self.find(HIDE))
        self.audit('after-frame-edges')
        for gesture in ('pointer', 'keyboard'):
            self.phase(gesture + '-titlebar-hide')
            if gesture == 'keyboard':
                self.report['hideTabPresses'] = self.tab_to(HIDE)
            target = self.find(HIDE)
            self.capture(gesture + '-hide-target', target=target)
            if gesture == 'pointer':
                self.input.click(target, self.window())
            else:
                self.input.key('space')
            self.wait('native Portal unmapping after ' + gesture + ' Hide', lambda: not self.mapped(), 5)
            self.capture(gesture + '-hidden')
            self.audit(gesture + '-hidden')
            if gesture == 'pointer':
                self.phase('installed-portal-reactivation')
                activation = self.proof.children.start([os.environ['W3_APP'], '--portal'], env=self.env)
                require(self.proof.children.finish(activation, 'installed-portal-activation', timeout=8) == 0,
                        'Installed --portal activation did not acknowledge the existing daemon')
                self.wait('same native Portal remapped by installed activation', self.mapped, 10)
                require(int(self.commands.text('xdotool', 'getwindowpid', self.xid)) == self.app.pid,
                        'Activation replaced the original native Portal owner')
                self.find(HIDE)
                self.capture('reactivated', target=self.find(HIDE))
                self.audit('reactivated')
                if scene in EDGE_SCENES:
                    self.wait('restored settled frame', lambda: self.input.frame() == settled, 5)
                    self.edge_controls('reopened-controls')
                    return

    def failure_evidence(self):
        captures = []
        if self.report.get('displayAttested'):
            def screen():
                with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as image:
                    image.save(w.OUTPUT / 'failure-screen.png')
                self.report['failureScreenshot'] = 'failure-screen.png'
            captures.append(('screenshot', screen))
        if self.input is not None:
            captures.append(('raw-ui', lambda: self.capture('failure')))
        if self.host is not None and self.host.child.poll() is None:
            captures.append(('authoritative-host', lambda: self.host.observe('failure')))
        if self.original is not None:
            captures.append(('original', lambda: self.report.update(originalAfterFailure=w.file_record(self.original, w.PROFILE))))
        for kind, capture in captures:
            try:
                capture()
            except Exception as error:
                self.report['evidenceErrors'].append({'kind': kind, 'error': safe_error(error)})


def main():
    os.umask(0o077)
    report = {'status': 'failed', 'scene': os.environ.get('W7_PORTAL_SCENE'), 'children': [], 'commands': [],
              'cleanupErrors': [], 'infrastructure': [], 'steps': [], 'checkpoints': [], 'results': [], 'evidenceErrors': [],
              'launcherState': {'process': w.process(os.getpid()), 'parent': w.process(os.getppid()),
                                'environment': {key: os.environ.get(key) for key in (
                                    'W7_PORTAL_SCENE', 'W7_GEOMETRY', 'DISPLAY', 'QT_SCALE_FACTOR', 'QT_QPA_PLATFORM',
                                    'W3_APP', 'W3_CLIPBOARD', 'HOME', 'DSH_HOME', 'XDG_RUNTIME_DIR')},
                                'rawLaunchCapabilityPersisted': False}}
    proof = w.Proof(report)
    journey = Journey(proof, report)
    try:
        ack.Proof.prepare_display(proof, scenes=SCENES)
        report['displayAttested'] = True
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        journey.launch()
        journey.stage()
        if report['scene'] not in EDGE_SCENES:
            journey.actions()
        journey.hide()
        report.update(status='passed', phase='complete')
    except Exception as error:
        report['failure'] = {'phase': report['phase'], 'error': safe_error(error)}
        journey.failure_evidence()
    finally:
        report['processesBeforeCleanup'] = [w.process(child.pid) for child, _, _ in proof.children.live]
        try:
            proof.cleanup()
        except Exception as error:
            report['cleanupErrors'].append(safe_error(error))
        if journey.accessibility is not None:
            try:
                journey.accessibility.close()
            except Exception as error:
                report['cleanupErrors'].append(safe_error(error))
        if 'originalBefore' in report:
            try:
                report['originalAfterCleanup'] = w.file_record(journey.original, w.PROFILE)
                require(report['originalAfterCleanup'] == report['originalBefore'],
                        'The owned original changed before process cleanup completed')
            except Exception as error:
                report['cleanupErrors'].append(safe_error(error))
        if report['cleanupErrors']:
            report['status'] = 'failed'
        w.save(w.OUTPUT / 'result.json', report)
    if report['status'] != 'passed':
        failure = report.get('failure', {'phase': 'cleanup', 'error': '; '.join(report['cleanupErrors'])})
        print('FAIL ' + failure['phase'] + ': ' + failure['error'], file=sys.stderr, flush=True)
        return 1
    print('PASS: owned file information, restored focus, physical frame edges and two real Hide paths', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
