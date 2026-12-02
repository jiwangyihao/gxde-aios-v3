"""F136/F137 witnesses for the existing F032 private desktop, not a new launcher.

Call exercise(proof, artifacts) after Proof.run(), before its ExitStack closes.
Only physical XTEST input changes the product; AT-SPI and desk.json are read-only.
The returned mapping and F136.json/F137.json retain independent original outcomes.
A zero exitCode means the stated scope passed, not that the whole coverage row is signed.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import time
import traceback

from attachments.desktop import _ACCESSIBLE, _CHECKED, _Node, _private_environment, _run
from attachments.verify import require
from portal_popup_x11 import MAIN, PORTAL, SWITCH, digest, same_caption, save

_FOCUSABLE, _FOCUSED = 1 << 11, 1 << 12
_PROPERTIES = 'org.freedesktop.DBus.Properties'
_TEXT = 'org.a11y.atspi.Text'
_CONTENTS = (
    'F137 Alpha -  two spaces stay',
    'F137 Bravo - literal <&> and [brackets]',
    'F137 Charlie - exact final payload',
)


def _failure(error):
    return {'type': type(error).__name__, 'message': str(error), 'traceback': traceback.format_exc()}


def _inside(inner, outer):
    x, y, width, height = inner
    a, b, w, h = outer
    return width > 0 and height > 0 and a <= x and b <= y and x + width <= a + w and y + height <= b + h


@dataclass(frozen=True)
class _Control(_Node):
    bus: str
    path: str
    parent: str | None
    role: str

    def record(self):
        return {'name': self.name, 'role': self.role, 'rect': list(self.rect),
                'states': self.states, 'visible': self.visible, 'enabled': self.enabled,
                'focusable': bool(self.states & _FOCUSABLE), 'focused': bool(self.states & _FOCUSED),
                'interfaces': sorted(self.interfaces), 'bus': self.bus, 'path': self.path, 'parent': self.parent}


class _Witness:
    def __init__(self, proof, artifacts, result):
        self.proof, self.artifacts, self.result = proof, artifacts, result
        self.access = proof.access
        self.before = None
        self.preference_before = None
        self.owned = []
        self.known, self.expected = {}, []

    def flush(self):
        save(self.artifacts / (self.result['feature'] + '.json'), self.result)

    @contextmanager
    def check(self, name):
        row = {'check': name, 'status': 'failed'}
        self.result['checks'].append(row)
        self.flush()
        try:
            yield row
            row['status'] = 'passed'
        except Exception as error:
            row['failure'] = _failure(error)
            raise
        finally:
            self.flush()

    def attest(self):
        with self.check('reuse-attested-private-process') as row:
            root = self.proof.root.resolve(strict=True)
            _private_environment(root)
            require(Path.cwd() == root and not root.stat().st_mode & 0o077,
                    'Only the existing disposable F032 worker may run these witnesses')
            for key in ('HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME'):
                require(Path(os.environ[key]).resolve().parent == root, 'Inherited profile: ' + key)
            for kind, key in (('net', 'GXDE_POPUP_OUTER_NET'), ('pid', 'GXDE_POPUP_OUTER_PID')):
                require(os.readlink('/proc/self/ns/' + kind) != os.environ[key], 'Inherited host ' + kind + ' namespace')
            require(self.proof.app.poll() is None, 'The original Qt process is no longer running')
            require(self.proof.app.pid == self.proof.result['processes']['desktopPid'], 'Qt process was replaced')
            self.before = self.proof.desk()
            self.preference_before = self.proof.preference()
            require(isinstance(self.preference_before, bool), 'Call after the final F032 manual step')
            row.update(pid=self.proof.app.pid, display=os.environ['DISPLAY'],
                       xvfbPid=int(os.environ['GXDE_ATTACHMENT_XVFB_PID']),
                       app=self.proof.result['binaries']['app'])
            self.result['inputs']['existingItems'] = self.before
            self.result['inputs']['automaticPopupBefore'] = self.preference_before

    def tree(self, title=None):
        """Read role and identity metadata missing from the shared minimal walker.

        As in the existing F011 observer, retire an entire traversal if Qt replaces
        a delegate. Never silently drop a row from an ordering observation.
        """
        def complete():
            root = self.access._root(self.proof.app.pid)
            if root is None:
                return None
            try:
                if title is not None:
                    bus, path = root
                    owners = []
                    for child_bus, child_path in self.access._call(bus, path, _ACCESSIBLE, 'GetChildren'):
                        ref = str(child_bus) or bus, str(child_path)
                        name = str(self.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
                        if same_caption(name, title):
                            owners.append(ref)
                    require(len(owners) <= 1, 'Ambiguous accessible owner: ' + title)
                    if not owners:
                        return None
                    root = owners[0]
                pending, seen, nodes = [(root, None)], set(), []
                while pending:
                    (bus, path), parent = pending.pop()
                    if (bus, path) in seen or path.endswith('/null'):
                        continue
                    seen.add((bus, path))
                    require(len(seen) < 2500, 'Unbounded private accessibility tree')
                    call = lambda interface, method, *args: self.access._call(bus, path, interface, method, *args)
                    name = str(call(_PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
                    interfaces = frozenset(str(v).rsplit('.', 1)[-1] for v in call(_ACCESSIBLE, 'GetInterfaces'))
                    state = sum(int(v) << (32 * i) for i, v in enumerate(call(_ACCESSIBLE, 'GetState')))
                    rect = tuple(int(v) for v in call('org.a11y.atspi.Component', 'GetExtents', self.access.dbus.UInt32(0))) if 'Component' in interfaces else (0, 0, 0, 0)
                    nodes.append(_Control(name, '', rect, state, interfaces, bus, path, parent,
                                          str(call(_ACCESSIBLE, 'GetRoleName'))))
                    pending.extend(((str(child[0]) or bus, str(child[1])), path)
                                   for child in reversed(call(_ACCESSIBLE, 'GetChildren')))
                return (nodes,)
            except self.access.dbus.DBusException as error:
                if error.get_dbus_name() not in ('org.freedesktop.DBus.Error.UnknownObject',
                        'org.freedesktop.DBus.Error.UnknownInterface', 'org.freedesktop.DBus.Error.ServiceUnknown'):
                    raise
                return None
        return self.proof.until(complete, 'No complete native accessibility observation')[0]

    def control(self, title, name, role):
        def find():
            matches = [node for node in self.tree(title) if node.name == name and node.visible and node.role == role]
            require(len(matches) <= 1, 'Ambiguous accessible control: ' + name)
            return matches[0] if matches else None
        return self.proof.until(find, 'Missing visible ' + role + ': ' + name)

    def state(self, node):
        values = self.access._call(node.bus, node.path, _ACCESSIBLE, 'GetState')
        return sum(int(v) << (32 * i) for i, v in enumerate(values))

    def text(self, node):
        count = int(self.access._call(node.bus, node.path, _PROPERTIES, 'Get', _TEXT, 'CharacterCount'))
        return str(self.access._call(node.bus, node.path, _TEXT, 'GetText',
                                    self.access.dbus.Int32(0), self.access.dbus.Int32(count)))

    def key(self, key):
        _run('xdotool', 'key', '--clearmodifiers', key)

    def activate(self, title):
        window = self.proof.until(lambda: self.proof.window(title), 'Native window is not mapped: ' + title)
        require(not window['overrideRedirect'], 'This witness requires an ordinary native window')
        _run('xdotool', 'windowactivate', '--sync', window['xid'])
        self.proof.until(lambda: self.proof.native.active() == window['xid'], 'Owned window did not activate')
        return window

    def focus(self, title, name, role):
        node = self.control(title, name, role)
        require(node.enabled and node.states & _FOCUSABLE, 'Control is not keyboard focusable: ' + name)
        window = self.activate(title)
        for presses in range(81):
            if self.state(node) & _FOCUSED:
                current = self.control(title, name, role)
                native = self.proof.native.snapshot()
                require(current.states & _FOCUSED and native['focusPid'] == self.proof.app.pid,
                        'Accessibility focus and native process focus disagree')
                return {'control': current.record(), 'tabPresses': presses, 'native': native, 'window': window}
            require(presses < 80, 'Tab navigation never reached: ' + name)
            self.key('Tab')
            time.sleep(.015)

    def crop(self, title, rect, name):
        from PIL import ImageGrab
        window = self.proof.window(title)
        require(window and _inside(rect, window['rect']), 'Refusing a crop outside the owned native window')
        x, y, width, height = rect
        path = self.artifacts / name
        with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        return {'file': name, 'sha256': digest(path), 'rect': list(rect),
                'pid': self.proof.app.pid, 'window': window['xid']}

    def portal(self):
        self.proof.manual()
        window = self.activate(PORTAL)
        # Keep the user-sized viewport; the order check scrolls when a row is clipped.
        _run('xdotool', 'windowsize', '--sync', window['xid'], 940, 940,
             'windowmove', '--sync', window['xid'], 620, 25)
        return self.proof.window(PORTAL)

    def native_controls(self):
        with self.check('settings-native-role-focus-keyboard') as row:
            if self.proof.window(PORTAL):
                self.proof.hide()
            self.proof.forward('--chat')
            main = self.activate(MAIN)
            _run('xdotool', 'windowsize', '--sync', main['xid'], 800, 900,
                 'windowmove', '--sync', main['xid'], 10, 40)
            row['opener'] = self.focus(MAIN, '连接 DSH', 'push button')
            self.key('space')
            dialog = self.control(MAIN, '工作台设置', 'dialog')
            row['dialog'] = dialog.record()
            tab = self.control(MAIN, '引擎连接', 'page tab')
            row['initialTab'] = tab.record()
            require(tab.states & _FOCUSED, 'Settings did not give its initial tab accessible focus')
            row['settingsTabs'] = [n.record() for n in self.tree(MAIN) if n.visible and n.role == 'page tab']
            # Scroll only the genuine settings page; never activate its connection/engine buttons.
            x, y, width, height = dialog.rect
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2,
                 'click', '--repeat', 18, '--delay', 15, 5)
            row['checkboxFocus'] = self.focus(MAIN, SWITCH, 'check box')
            before = bool(self.control(MAIN, SWITCH, 'check box').states & _CHECKED)
            require(before == self.preference_before, 'Settings disagrees with the existing preference')
            self.key('space')
            self.proof.until(lambda: self.proof.preference() == (not before)
                             and self.proof.checked(MAIN) == (not before), 'Space did not change and persist the native setting')
            node = self.control(MAIN, SWITCH, 'check box')
            row['afterSpace'] = node.record()
            row['storedAfterSpace'] = self.proof.preference()
            require(node.states & _FOCUSED, 'Keyboard activation lost checkbox focus')
            row['crop'] = self.crop(MAIN, node.rect, 'F136-settings.png')
            self.key('space')
            self.proof.until(lambda: self.proof.preference() == before and self.proof.checked(MAIN) == before,
                             'Second Space did not restore the original native setting')
            self.proof.leave_settings()
            restored = self.control(MAIN, '连接 DSH', 'push button')
            row['focusAfterEscape'] = restored.record()
            require(restored.states & _FOCUSED, 'Closing settings did not restore the keyboard opener focus')

        with self.check('independent-portal-dialog-keyboard-edit-and-cancel') as row:
            portal = self.portal()
            require(portal['xid'] != main['xid'], 'Portal is not an independent native window')
            row['nativeWindow'] = portal
            row['opener'] = self.focus(PORTAL, '添加文本', 'push button')
            self.key('space')
            row['dialog'] = self.control(PORTAL, '添加文本或链接', 'dialog').record()
            field = self.control(PORTAL, '待暂存文本', 'text')
            row['editor'] = field.record()
            row['editableTextInterfaceAdvertised'] = 'EditableText' in field.interfaces
            require(field.states & _FOCUSED and field.states & (1 << 7) and 'Text' in field.interfaces,
                    'Focused editor lacks the editable state or the AT-SPI text readback interface')
            if not row['editableTextInterfaceAdvertised']:
                self.result['limits'].append('AT-SPI EditableText is not advertised; the following is physical keyboard editing with independent Text readback, not an AT-SPI mutation.')
            sample = self.result['inputs']['cancelledText']
            self.key('ctrl+a')
            _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, sample)
            self.proof.until(lambda: self.text(field) == sample, 'Keyboard text did not reach the real native editor')
            row['visibleText'] = self.text(field)
            row['crop'] = self.crop(PORTAL, field.rect, 'F136-portal-editor.png')
            self.key('Escape')
            self.proof.until(lambda: not any(n.visible and n.name == '待暂存文本' for n in self.tree(PORTAL)),
                             'Escape did not dismiss the native edit dialog')
            restored = self.control(PORTAL, '添加文本', 'push button')
            row['focusAfterEscape'] = restored.record()
            require(restored.states & _FOCUSED, 'Closing the editor did not restore its keyboard opener focus')
            require(self.proof.desk() == self.before, 'Cancelling the editor changed staged contents')

    def stored(self, label):
        files = list(Path(os.environ['XDG_DATA_HOME']).rglob('desk.json'))
        require(len(files) == 1, 'Expected exactly one private desk manifest')
        raw = files[0].read_bytes()
        name = self.result['feature'] + '-' + label + '-desk.json'
        (self.artifacts / name).write_bytes(raw)
        state = json.loads(raw)
        return state['items'], {'file': name, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}

    @staticmethod
    def scroll_rows(area, button, count=1):
        x, y, w, h = area
        _run('xdotool', 'mousemove', x + w // 3, y + h // 2, 'click', '--repeat', count, '--delay', 30, button)

    def activate_row_control(self, name, row):
        area = self.proof.control(PORTAL, '暂存区放置区', action=False).rect
        for attempt in range(2 * len(self.known) + 3):
            hits = [n for n in self.tree(PORTAL) if n.name == name and n.enabled and 'Action' in n.interfaces]
            require(len(hits) <= 1, 'Ambiguous row action: ' + name)
            if hits and hits[0].visible and _inside(hits[0].rect, area):
                node = hits[0]
                action = 'org.a11y.atspi.Action'
                count = int(self.access._call(node.bus, node.path, _PROPERTIES, 'Get', action, 'NActions'))
                names = [str(self.access._call(node.bus, node.path, action, 'GetName', self.access.dbus.Int32(i)))
                         for i in range(count)]
                activation = row['activation'] = {'control': node.record(), 'offeredActions': names}
                buttons = [i for i, value in enumerate(names) if value.casefold() in ('press', 'click')]
                require(len(buttons) == 1, 'No unique native press action for ' + name + ': ' + repr(names))
                activation['action'] = names[buttons[0]]
                activation['accepted'] = bool(self.access._call(node.bus, node.path, action, 'DoAction',
                                                                self.access.dbus.Int32(buttons[0])))
                require(activation['accepted'], 'Real accessible button refused activation: ' + name)
                return
            if not hits and attempt == 0:
                self.scroll_rows(area, 4, len(self.known))
            else:
                self.scroll_rows(area, 4 if hits and hits[0].rect[1] < area[1] else 5)
        raise AssertionError('Cannot reveal the real row action: ' + name)

    def stationary_rows(self, area):
        # GetExtents is an individual D-Bus call for each delegate. A single
        # tree walk while a Flickable is moving is not a geometric snapshot.
        previous = None
        def observe():
            nonlocal previous
            rows = [n for n in self.tree(PORTAL) if n.role == 'list item' and n.visible and _inside(n.rect, area)]
            geometry = [(n.path, n.name, n.rect) for n in rows]
            if geometry and geometry == previous:
                return rows
            previous = geometry
            return None
        return self.proof.until(observe, 'Staging viewport never reached a stationary accessible layout')

    def order(self, label):
        with self.check('visible-and-stored-order-' + label) as row:
            stored, row['manifest'] = self.stored(label)
            row['storedIds'] = [item['id'] for item in stored]
            row['expectedIds'] = list(self.expected)
            require(row['storedIds'] == self.expected, 'Persisted order differs from the requested move')
            require({item['id']: item for item in stored} == self.known,
                    'A move changed stable identity, pin, content, or an unrelated original')
            area = self.proof.control(PORTAL, '暂存区放置区', action=False).rect
            labels = [self.known[i]['name'] + ('，已固定' if self.known[i]['pinned'] else '') for i in self.expected]
            require(len(set(labels)) == len(labels), 'Order witness requires distinct displayed fixture labels')
            row.update(expectedLabels=labels, visibleLabels=[], pages=[])
            self.scroll_rows(area, 4, len(labels))
            for page in range(2 * len(labels) + 2):
                nodes = self.stationary_rows(area)
                visible = sorted(nodes, key=lambda n: n.rect[1])
                names = [n.name for n in visible]
                row['pages'].append({'rows': [n.record() for n in nodes], 'crop': self.crop(PORTAL, area, f'F137-{label}-{page}.png')})
                require([n.path for n in nodes] == [n.path for n in visible], 'Accessible traversal differs from visual row order')
                require(all(a.rect[1] + a.rect[3] <= b.rect[1] for a, b in zip(visible, visible[1:])), 'Visible rows overlap')
                start = labels.index(names[0]); end = start + len(names)
                require(start <= len(row['visibleLabels']) and labels[start:end] == names, 'Missing or reordered row across viewports')
                if end > len(row['visibleLabels']): row['visibleLabels'].extend(names[len(row['visibleLabels']) - start:])
                if row['visibleLabels'] == labels: break
                self.scroll_rows(area, 5)
            require(row['visibleLabels'] == labels, 'Scrolling did not expose the entire stable-ID order')

    def menu(self, item, row):
        self.activate_row_control('内容操作 ' + item['name'], row)
        def visible_menu():
            nodes = [n for n in self.tree() if n.visible and n.role == 'menu item']
            return sorted(nodes, key=lambda n: (n.rect[1], n.rect[0])) if nodes else None
        nodes = self.proof.until(visible_menu, 'The actual row context menu did not appear')
        row['menu'] = [n.record() for n in nodes]
        pin = '取消固定' if item['pinned'] else '固定，拖出后保留'
        require([n.name for n in nodes[-4:]] == [pin, '上移', '下移', '移除暂存记录'],
                'Actual row menu order/pin label differs from the native actions')
        return {n.name: n for n in nodes}

    def menu_key(self, nodes, name, row):
        target = nodes[name]
        require(target.enabled, 'Requested menu action is disabled: ' + name)
        self.key('Home')
        for presses in range(len(nodes) + 2):
            if self.state(target) & _FOCUSED:
                row['keyboard'] = {'key': 'Return', 'downPresses': presses,
                                   'target': target.record(), 'focusedStates': self.state(target),
                                   'native': self.proof.native.snapshot()}
                require(row['keyboard']['native']['focusPid'] == self.proof.app.pid,
                        'Menu keyboard input is not owned by the Qt process')
                self.key('Return')
                return
            self.key('Down')
            time.sleep(.015)
        raise AssertionError('Keyboard focus never reached menu action: ' + name)

    def add(self, text):
        with self.check('create-owned-text-' + str(len(self.owned))) as row:
            row['input'] = text
            self.proof.click(PORTAL, '添加文本')
            self.proof.click(PORTAL, '待暂存文本', action=False)
            self.key('ctrl+a')
            _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, text)
            self.proof.click(PORTAL, '保存')
            items = self.proof.until(lambda: items if len(items := self.proof.desk()) == len(self.expected) + 1 else None,
                                     'Native text dialog did not save exactly one item')
            added = [item for item in items if item['id'] not in self.known]
            require(len(added) == 1, 'New content did not acquire one independent stable ID')
            item = added[0]
            self.owned.append(item['id'])
            row['stored'] = item
            require(item['text'] == text and not item['pinned'], 'Native editor did not preserve the exact unpinned input')
            self.known[item['id']] = item
            self.expected.insert(0, item['id'])

    def move(self, item_id, delta, label):
        with self.check('keyboard-move-' + label) as row:
            item = self.known[item_id]
            old = self.expected.index(item_id)
            target = old + delta
            require(0 <= target < len(self.expected), 'Witness requested an invalid move')
            nodes = self.menu(item, row)
            self.menu_key(nodes, '上移' if delta < 0 else '下移', row)
            self.expected.pop(old)
            self.expected.insert(target, item_id)
            self.proof.until(lambda: [v['id'] for v in self.proof.desk()] == self.expected,
                             'Keyboard row move did not take effect')
        self.order(label)

    def boundary(self, item_id, action, label):
        with self.check('disabled-ordering-boundary-' + label) as row:
            nodes = self.menu(self.known[item_id], row)
            target = nodes[action]
            require(not target.enabled, 'Boundary menu action is unexpectedly enabled')
            require(nodes['下移' if action == '上移' else '上移'].enabled, 'Inward boundary move is unavailable')
            row['disabled'] = target.record()
            x, y, width, height = target.rect
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
            self.key('Escape')
            # Some native menu styles dismiss on a disabled click; manual reopening
            # is ordinary UI, not a replacement for the unchanged-order assertion.
            if not self.proof.window(PORTAL):
                self.portal()
        self.order(label)

    def reorder(self):
        self.portal()
        require(not any(item.get('text') in _CONTENTS for item in self.before), 'Owned fixture names already exist')
        self.known = {item['id']: item for item in self.before}
        self.expected = [item['id'] for item in self.before]
        for text in _CONTENTS:
            self.add(text)
        self.order('created')
        alpha, bravo, charlie = self.owned
        with self.check('pin-does-not-reorder-or-change-identity') as row:
            nodes = self.menu(self.known[bravo], row)
            self.menu_key(nodes, '固定，拖出后保留', row)
            self.known[bravo] = dict(self.known[bravo], pinned=True)
            self.proof.until(lambda: any(v['id'] == bravo and v['pinned'] for v in self.proof.desk()),
                             'Keyboard menu action did not pin its exact row')
        self.order('pinned')
        self.boundary(charlie, '上移', 'head-boundary')
        self.move(bravo, -1, 'pinned-to-head')
        self.move(bravo, 1, 'pinned-back-down')
        for index in range(len(self.expected) - 1 - self.expected.index(alpha)):
            self.move(alpha, 1, 'toward-tail-' + str(index))
        self.boundary(alpha, '下移', 'tail-boundary')
        self.move(alpha, -1, 'tail-back-up')
        with self.check('same-process-window-reopen') as row:
            row['pid'] = self.proof.app.pid
            row['before'] = self.proof.window(PORTAL)
            self.proof.hide()
            row['after'] = self.portal()
            require(self.proof.app.poll() is None, 'Reopen replaced or lost the running Qt process')
        self.order('reopened')
        for item_id in self.owned:
            with self.check('reopened-original-text-' + str(self.owned.index(item_id))) as row:
                item = self.known[item_id]
                self.activate_row_control('预览 ' + item['name'], row)
                node = self.control(PORTAL, '原始文本', 'text')
                row.update(id=item_id, control=node.record(), expectedText=item['text'], actualText=self.text(node))
                require(row['actualText'] == row['expectedText'], 'Reopened visible preview lost the original text')
                self.key('Escape')
                self.proof.until(lambda: not any(n.visible and n.name == '原始文本' for n in self.tree(PORTAL)),
                                 'Native preview did not close')

    def cleanup(self):
        if self.before is None:
            return
        with self.check('restore-owned-inputs-without-touching-f032-originals') as row:
            for title in (MAIN, PORTAL):
                if self.proof.window(title):
                    self.activate(title)
                    self.key('Escape')
            if self.owned:
                self.portal()
                for item_id in self.owned:
                    item = next((v for v in self.proof.desk() if v['id'] == item_id), None)
                    if item is not None:
                        action = {}
                        row.setdefault('removed', []).append(action)
                        nodes = self.menu(item, action)
                        self.menu_key(nodes, '移除暂存记录', action)
                        self.proof.until(lambda: all(v['id'] != item_id for v in self.proof.desk()),
                                         'Could not remove a witness-owned fixture through its row menu')
            if self.proof.preference() != self.preference_before:
                self.proof.settings()
                self.proof.click(MAIN, SWITCH)
                self.proof.until(lambda: self.proof.preference() == self.preference_before, 'Could not restore popup preference')
                self.proof.leave_settings()
            self.portal()
            row['remainingItems'] = self.proof.desk()
            row['automaticPopupAfter'] = self.proof.preference()
            require(row['remainingItems'] == self.before, 'Unrelated F032 originals, pins or relative order changed')
            self.proof.original_unchanged()


def exercise(proof, artifacts):
    """Return {F136: result, F137: result}; a failed row never cancels the other.

    artifacts is a fresh dedicated directory in the caller's evidence run. No app,
    display, bus, profile, test hook, or standalone F032 invocation is created.
    Scope successes retain status=partial-evidence and exitCode=0; they do not
    claim full account migration, session navigation, or a new cold-process test.
    """
    artifacts = Path(artifacts)
    artifacts.mkdir(parents=True, exist_ok=True)
    results = {}
    for feature, method in (('F136', 'native_controls'), ('F137', 'reorder')):
        result = {'feature': feature, 'status': 'failed', 'exitCode': 1, 'inputs': {}, 'checks': [],
                  'scope': 'Shipping Qt controls on the same attested private X11/AT-SPI process as F032',
                  'limits': ['Linux X11 only; no other OS or assistive-technology client claimed.',
                             'No F140 or previously signed routine is re-signed by this witness.']}
        if feature == 'F136':
            result['inputs']['cancelledText'] = 'F136 keyboard edit - cancel must leave no staged item'
            result['limits'] += ['Settings and an independent Portal editor only; Todo is not exercised.',
                                 'Account management remains a separate missing/gated capability; these native settings are not fully migrated provider-account editing.']
        else:
            result['inputs']['textFixtures'] = list(_CONTENTS)
            result['dependencyDecision'] = 'Do not add an unused DReorderListWidget dependency or an empty adapter: the existing Qt Portal list and row menu implement the witnessed reorder operation.'
            result['limits'] += ['Session navigation is out of scope; no unrelated session/Todo port is credited.',
                                 'Reopen is native hide/show in the same PID, with on-disk order observed before and after; not a new cold-process reload.']
            result['existingCoverage'] = {
                'ctest': 'desk', 'source': 'tests/tst_desk.cpp',
                'cases': ['multitypePersistenceKeepsOriginals', 'duplicateMovesPreserveIdentityAndPin', 'internalReorderDoesNotConsume'],
                'scope': 'Existing store reconstruction, multi-type original/pin preservation, deduplication and internal-drag custody; not repeated here.',
                'receiptSelection': 'Reuse a version-matched retained CTest desk receipt; this witness does not execute or re-sign these cases.'}
        results[feature] = result
        witness = _Witness(proof, artifacts, result)
        witness.flush()
        try:
            witness.attest()
            getattr(witness, method)()
            result.update(status='partial-evidence', exitCode=0, observedScopePassed=True)
        except Exception as error:
            result['failure'] = _failure(error)
        finally:
            if witness.before is not None:
                try:
                    items, receipt = witness.stored('before-cleanup')
                    result['beforeCleanup'] = {'items': items, 'manifest': receipt}
                    if result['exitCode']:
                        result['beforeCleanup']['accessibility'] = [n.record() for n in witness.tree()]
                    witness.flush()
                except Exception as error:
                    result.update(status='failed', exitCode=1, observedScopePassed=False,
                                  evidenceFailure=_failure(error))
            try:
                witness.cleanup()
            except Exception as error:
                result.update(status='failed', exitCode=1, observedScopePassed=False, cleanupFailure=_failure(error))
            witness.flush()
    return results
