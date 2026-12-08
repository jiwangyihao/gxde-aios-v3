#!/usr/bin/env python3
"""Observe compact shipping --todo on private X11 at 168 DPI against an authenticated DSH host."""
import argparse
from contextlib import ExitStack
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess as sp
import sys
import tempfile
import time

from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _require, _run
from attachments.verify import line, stop
from todo_compact_surface import measure_surface, start_compositor

TITLE, QUICK, SEARCH = '待办 · GXDE AIOS', '新的待办内容', '筛选待办文本'
FILTER, CLEAR, EMPTY, MISS, NO_STATE = '按完成状态筛选', '清除筛选', '没有待办', '本次搜索无结果', '没有符合条件的待办'
SHORT, LONG = 'Cedar meeting', 'Ledger-' + 'LongUnbrokenSegment' * 12 + '-NeedleTail'
DELETE, FOCUSABLE, FOCUSED = '删除待办：', 1 << 11, 1 << 12
PLUS, HIDE, EXPAND, COLLAPSE, OPERATIONS = '新建待办', '隐藏待办窗口', '展开待办筛选', '收起待办筛选', '待办窗口操作'
NEW_EDITOR, NEW_ADD, ON_TOP, CLEAR_DONE = '新待办内容', '确定', '待办窗口始终置顶', '清理已完成'
THIRD, FOURTH, FIFTH, SIXTH = 'Maple completed', 'Birch space', 'Willow return', 'Pine pointer'
SCALE = 1.75
TITLE_PATTERN = '^' + re.escape(TITLE) + r'( [—–] GXDE AIOS 桌面工作台)?$'
ROOT_CONTROLS = (PLUS, HIDE, COLLAPSE, OPERATIONS, QUICK, '添加', SEARCH, FILTER, CLEAR)
ROW_ACTIONS = {'checkbox': ('完成：', '标为未完成：')}
ENDPOINT = '/api/gxde-todo/v1/users'
ROW = re.compile(r'^共享待办：(.*)，(已完成|未完成)$', re.DOTALL)
IDENTITY = re.compile(r'^ID=(.+); revision=(\d+)$')


def save(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(path)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def until(reason, check, timeout=8):
    ends = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        _require(time.monotonic() < ends, 'Timeout: ' + reason)
        time.sleep(.06)


def window(pid):
    p = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(pid), '--name', TITLE_PATTERN],
               capture_output=True, text=True, timeout=3)
    ids = p.stdout.split()
    _require(p.returncode in (0, 1) and len(ids) <= 1, 'Ambiguous native Todo window')
    return ids[0] if ids else None


def native_rect(xid):
    raw = _run('xwininfo', '-id', xid)
    return tuple(int(re.search(r'^\s*' + label + r':\s*(-?\d+)', raw, re.M)[1])
                 for label in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))


def work_area():
    def published():
        raw = _run('xprop', '-root', '_NET_CURRENT_DESKTOP', '_NET_WORKAREA')
        desktop = re.search(r'^_NET_CURRENT_DESKTOP\(CARDINAL\)\s*=\s*(\d+)\s*$', raw, re.M)
        work = re.search(r'^_NET_WORKAREA\(CARDINAL\)\s*=\s*(-?\d+(?:,\s*-?\d+)*)\s*$', raw, re.M)
        # Openbox can publish its supporting window before either of these properties.
        if not desktop or not work:
            return None
        index = int(desktop[1])*4
        values = [int(n) for n in work[1].split(',')]
        area = tuple(values[index:index+4])
        return area if len(area) == 4 and area[2] > 0 and area[3] > 0 else None
    return until('WM current-desktop and work-area publication', published)


def contains(outer, inner):
    x, y, w, h = inner
    ox, oy, ow, oh = outer
    return w > 0 and h > 0 and ox <= x and oy <= y and x+w <= ox+ow+1 and y+h <= oy+oh+1


def desktop_environment():
    return dict(os.environ, LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', LOCPATH='/mnt/profile/locale')


class _TodoAccessibility(_Accessibility):
    """Read the same public row descriptions as the authority witness."""
    def __init__(self):
        super().__init__()
        self.names, self.descriptions = {}, {}

    def _call(self, bus, path, interface, method, *args):
        value = super()._call(bus, path, interface, method, *args)
        accessible = 'org.a11y.atspi.Accessible'
        if interface == 'org.freedesktop.DBus.Properties' and method == 'Get' and args == (accessible, 'Name'):
            self.names[bus, path] = str(value)
        elif interface == 'org.a11y.atspi.Component' and method == 'GetExtents':
            name = self.names.get((bus, path), '')
            if ROW.fullmatch(name) or name.startswith('共享所有者：'):
                self.descriptions[name, tuple(map(int, value))] = str(super()._call(
                    bus, path, 'org.freedesktop.DBus.Properties', 'Get', accessible, 'Description'))
        return value

    def nodes(self, pid, **options):
        self.names.clear()
        self.descriptions.clear()
        return super().nodes(pid, **options)


class HostProtocol:
    def __init__(self, process):
        self.process = process
        self.buffer = bytearray()

    def read(self, timeout):
        # Observations include the complete POST ledger and each receipt's snapshot.
        # Keep framing across reads without the startup helper's 8 KiB size limit.
        deadline, start = time.monotonic() + timeout, 0
        while True:
            end = self.buffer.find(b'\n', start)
            if end >= 0:
                message = self.buffer[:end]
                del self.buffer[:end+1]
                return json.loads(message)
            start = len(self.buffer)
            remaining = deadline - time.monotonic()
            _require(remaining > 0 and select.select([self.process.stdout], [], [], remaining)[0],
                     'Authenticated Todo host reply timed out')
            chunk = os.read(self.process.stdout.fileno(), 65536)
            _require(chunk, 'Authenticated Todo host closed its reply pipe (exit=' + str(self.process.poll()) + ')')
            self.buffer.extend(chunk)

    def ask(self, value, timeout):
        _require(self.process.poll() is None, 'The authenticated Todo host exited during observation')
        self.process.stdin.write((json.dumps(value) + '\n').encode())
        self.process.stdin.flush()
        return self.read(timeout)


class Todo:
    def __init__(self, process, access, directory, report, host, *, scheme='light', composited=False, limited=False):
        self.host = host
        self.process, self.access, self.out, self.report = process, access, directory, report
        self.scheme, self.composited, self.limited = scheme, composited, limited
        self.app = Path(process.args[0])
        self.entry = None
        self.xid = until('native --todo window', lambda: window(process.pid))
        _require(int(_run('xdotool', 'getwindowpid', self.xid)) == process.pid, 'Wrong native window PID')
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        self.refresh_geometry()
        self.report['nativeWindow'] = dict(pid=process.pid, xid=self.xid, native=self.view, accessible=self.ui_window)

    def nodes(self, *, role=None):
        _require(self.process.poll() is None, 'The Todo process exited during observation')
        return [n for n in self.access.nodes(self.process.pid, role=role) if n.visible]

    def find(self, name, *, focused=False, focusable=False):
        role = 'push button' if name in (PLUS, HIDE, NEW_ADD) else None
        def match():
            matches = [n for n in self.nodes(role=role) if n.name == name and (not focused or n.states & FOCUSED)
                       and (not focusable or n.states & FOCUSABLE)]
            _require(len(matches) <= 1, 'Ambiguous control: ' + name)
            return matches[0] if matches else None
        return until(('focused ' if focused else 'visible ') + name, match)

    def find_count(self, text):
        def match():
            matches = [n for n in self.nodes() if n.name.startswith('共享所有者：') and n.text == text]
            _require(len(matches) <= 1, 'Ambiguous header count: ' + text)
            return matches[0] if matches else None
        return until('visual Todo header count ' + text, match)

    def refresh_geometry(self):
        # Content, filter expansion and work-area constraints legitimately resize this window.
        previous, since = None, time.monotonic()
        def settled():
            nonlocal previous, since
            rect = native_rect(self.xid)
            roots = [n.rect for n in self.nodes() if re.fullmatch(TITLE_PATTERN, n.name)]
            _require(len(roots) <= 1, 'Ambiguous accessible Todo window')
            current = (rect, roots[0] if roots else None)
            if current != previous:
                previous, since = current, time.monotonic()
            return current if current[1] and time.monotonic()-since >= .18 else None
        self.view, self.ui_window = until('settled native/accessibility geometry', settled)
        self.sx, self.sy = self.view[2]/self.ui_window[2], self.view[3]/self.ui_window[3]
        _require(abs(self.sx-self.sy) < .04 and min(abs(self.sx-1), abs(self.sx-SCALE)) < .04,
                 'Unmatched accessible/native geometry')
        _require(contains(work_area(), self.view), 'Todo extends outside the actual WM work area')
        return self.view

    def input_owned(self):
        active = _run('xdotool', 'getactivewindow')
        if active != self.xid:
            transient = _run('xprop', '-id', active, 'WM_TRANSIENT_FOR')
            parent = re.search(r'window id # (0x[0-9a-fA-F]+)', transient)
            _require(int(_run('xdotool', 'getwindowpid', active)) == self.process.pid
                     and parent and int(parent[1], 16) == int(self.xid), 'Input would leave Todo and its popup')

    def key(self, keys):
        self.input_owned()
        _run('xdotool', 'key', '--clearmodifiers', keys)

    def type(self, text):
        self.input_owned()
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', text)

    def new_entry_ids(self):
        result = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.process.pid),
                         '--name', '^新建待办$'], capture_output=True, text=True, timeout=3)
        ids = result.stdout.split()
        _require(result.returncode in (0, 1) and len(ids) <= 1, 'Ambiguous native new-entry window')
        return ids

    def bind_new_entry(self):
        field = self.find(NEW_EDITOR, focused=True)
        ident, = until('independent native new-entry XID', self.new_entry_ids)
        parent = re.search(r'window id # (0x[0-9a-fA-F]+)', _run('xprop', '-id', ident, 'WM_TRANSIENT_FOR'))
        _require(ident != self.xid and int(_run('xdotool', 'getwindowpid', ident)) == self.process.pid
                 and parent and int(parent[1], 16) == int(self.xid),
                 'New entry must be an independent transient of this original Todo window')
        roots = [node for role in ('frame', 'dialog') for node in self.nodes(role=role)
                 if node.name == PLUS and contains(node.rect, field.rect)]
        _require(len(roots) == 1, 'The real new-entry text field has no unique native accessibility window')
        native, accessible = native_rect(ident), roots[0].rect
        sx, sy = native[2] / accessible[2], native[3] / accessible[3]
        _require(abs(sx - sy) < .04 and abs(sx - self.sx) < .04, 'New-entry native/accessibility scales differ')
        _require(contains(work_area(), native), 'The independent new-entry window escapes the native work area')
        until('native input focus on the new-entry transient', lambda:
              _run('xdotool', 'getactivewindow') == _run('xdotool', 'getwindowfocus') == ident)
        self.entry = dict(xid=ident, pid=self.process.pid, transientFor=self.xid, native=native, accessible=accessible)
        return self.entry

    def closed_new_entry(self):
        _require(self.entry is not None, 'No captured independent new-entry window to close')
        until('host-confirmed native new-entry closure', lambda:
              not self.new_entry_ids() and not any(node.name == NEW_EDITOR for node in self.nodes()))
        until('original opener and native Todo focus restored', lambda:
              _run('xdotool', 'getactivewindow') == _run('xdotool', 'getwindowfocus') == self.xid
              and self.find(PLUS, focused=True))
        self.entry = None

    def box(self, n):
        x, y, w, h = n.rect
        native, accessible, sx, sy = self.view, self.ui_window, self.sx, self.sy
        if n.name in (NEW_EDITOR, NEW_ADD, '取消') and self.entry is not None:
            native, accessible = self.entry['native'], self.entry['accessible']
            sx, sy = native[2] / accessible[2], native[3] / accessible[3]
        return (native[0] + round((x - accessible[0]) * sx),
                native[1] + round((y - accessible[1]) * sy), round(w * sx), round(h * sy))

    def click(self, name):
        self.refresh_geometry()
        n = self.find(name, focusable=name in (PLUS, HIDE))
        bounds = (self.view if name in ROOT_CONTROLS or name.startswith(DELETE) else
                  self.entry['native'] if self.entry and name in (NEW_EDITOR, NEW_ADD, '取消') else work_area())
        return self._click_node(n, bounds)

    def _click_node(self, node, bounds, button=1):
        _require(node.enabled, 'Disabled action: ' + node.name)
        rect = self.box(node)
        _require(contains(bounds, rect), 'Action is clipped or outside the owned surface: ' + node.name)
        x, y, w, h = rect
        _run('xdotool', 'mousemove', x+w//2, y+h//2, 'click', button)
        return rect

    def click_row_control(self, ident, kind='checkbox', button=1):
        self.refresh_geometry()
        return self._click_node(self.row_control(ident, kind), self.view, button)

    def focus_by_tab(self, name):
        # Reopening under the pointer can show a tooltip with the button's accessible name.
        self.find(name, focusable=True)
        trace = []
        for count in range(64):
            nodes = self.nodes(role='push button' if name in (PLUS, HIDE) else None)
            trace.append([n.name for n in nodes if n.states & FOCUSED])
            if any(n.name == name and n.states & FOCUSED for n in nodes):
                self.report.setdefault('keyboardReachability', []).append(dict(control=name, tabs=count, trace=trace))
                return count
            self.key('Tab')
        raise AssertionError('Tab could not reach ' + name)

    def visible_rows(self):
        return [row['text'] for row in self.business_rows(self.nodes())]

    def _row_control(self, nodes, row, name):
        found = [node for node in nodes if node.name == name and contains(row.rect, node.rect)]
        _require(len(found) == 1, 'Missing unique physical control within Todo row: ' + name)
        control = found[0]
        _require(not any(item is not row and ROW.fullmatch(item.name) and contains(item.rect, control.rect)
                         for item in nodes), 'Control geometry belongs to more than one Todo row: ' + name)
        return control

    def row_control(self, ident, kind, nodes=None, enabled=False):
        def observed(nodes):
            rows = [node for node in nodes
                    if (identity := IDENTITY.fullmatch(self.access.descriptions.get((node.name, node.rect), '')))
                    and identity[1] == ident and contains(self.view, self.box(node))]
            _require(len(rows) <= 1, 'Duplicate visible business ID: ' + ident)
            if not rows:
                return None
            row = rows[0]
            label = ROW.fullmatch(row.name)
            _require(label is not None, 'ID-bearing control is not a Todo row: ' + ident)
            name = label[1] if kind == 'label' else ROW_ACTIONS[kind][label[2] == '已完成'] + label[1]
            control = self._row_control(nodes, row, name)
            return control if not enabled or control.enabled else None
        if nodes is not None:
            return observed(nodes)
        return until(kind + ' in Todo ID=' + ident, lambda: observed(self.nodes()))

    def business_rows(self, nodes):
        rows = []
        for node in sorted(nodes, key=lambda n: (n.rect[1], n.rect[0])):
            label = ROW.fullmatch(node.name)
            if not label or not contains(self.view, self.box(node)):
                continue
            description = self.access.descriptions.get((node.name, node.rect), '')
            identity = IDENTITY.fullmatch(description)
            _require(identity, 'Visible shared row is missing its actual ID/revision')
            ident, revision = identity.groups()
            checkbox = self._row_control(nodes, node, ROW_ACTIONS['checkbox'][label[2] == '已完成'] + label[1])
            rows.append(dict(id=ident, text=label[1], done=label[2] == '已完成', revision=int(revision),
                checked=bool(checkbox.states & _CHECKED), checkboxAccessibleName=checkbox.name,
                accessibleName=node.name, accessibleDescription=description, native=self.box(node)))
        _require(len({row['id'] for row in rows}) == len(rows), 'Duplicate visible business IDs')
        return rows

    def rows(self, expected):
        self.refresh_geometry()
        until('visible rows ' + repr(expected), lambda: self.visible_rows() == expected)

    def observation(self):
        reply = self.host.ask(dict(op='observe', phase='search-checkpoint'), 10)
        _require(reply.get('observer') == dict(method='GET', path=ENDPOINT, http=200, authenticated=True),
                 'Search must observe the exact authenticated native Todo route')
        _require(reply['disk']['items'] == reply['snapshot']['items']
                 and reply['postCount'] == len(reply['writes']) and reply['pendingPosts'] == 0,
                 'Host checkpoint disagrees with durable rows or the drained POST ledger')
        _require(not self.disk().get('todos'), 'Qt persisted a second user Todo list')
        return reply

    def inventory(self):
        return self.observation()['snapshot']['items']

    def disk(self):
        # Only geometry/on-top preferences and absence of a second business list are read here.
        paths = list(Path(os.environ['XDG_DATA_HOME']).rglob('desk.json'))
        _require(len(paths) <= 1, 'Multiple native stores')
        return json.loads(paths[0].read_bytes()) if paths else {}

    def snap(self, name, *, surface=False, offline_state=None):
        from PIL import ImageGrab
        self.refresh_geometry()
        x, y, w, h = self.view
        path = self.out / (name + '.png')
        with ImageGrab.grab(bbox=(x, y, x+w, y+h), xdisplay=os.environ['DISPLAY']).convert('RGB') as client:
            client.save(path)
            if name == '01-empty':
                # Observe this window's rendered pixels, not merely its requested preference.
                gray = client.convert('L').getextrema()
                colors = client.getcolors(client.width * client.height)
                count, rgb = max(colors, key=lambda item: item[0])
        nodes = self.nodes()
        controls = []
        for n in nodes:
            if n.name in ROOT_CONTROLS or n.name in (NEW_EDITOR, NEW_ADD, '取消', '编辑待办内容', CLEAR_DONE, ON_TOP) or n.name.startswith((DELETE, *ROW_ACTIONS['checkbox'])):
                rect = self.box(n)
                controls.append(dict(name=n.name, accessible=n.rect, native=rect,
                    logical=[round((rect[0]-x)/SCALE, 3), round((rect[1]-y)/SCALE, 3),
                             round(rect[2]/SCALE, 3), round(rect[3]/SCALE, 3)],
                    text=n.text, enabled=n.enabled, checked=bool(n.states & _CHECKED), focused=bool(n.states & FOCUSED),
                    insideClient=contains(self.view, rect)))
        business_rows = self.business_rows(nodes)
        state = self.observation() if offline_state is None else None
        stage = dict(screenshot=path.name, sha256=sha(path), native=self.view,
            logicalSize=[round(w/SCALE, 3), round(h/SCALE, 3)], accessible=self.ui_window,
            accessibilityToNative=[self.sx, self.sy], workAreaNative=work_area(), controls=controls,
            visibleRows=self.visible_rows(), businessRows=business_rows,
            focus=[n.name for n in nodes if n.states & FOCUSED],
            messages=[n.name for n in nodes if n.name in (EMPTY, MISS, NO_STATE)],
            clearVisible=any(n.name == CLEAR for n in nodes), authorityAvailable=state is not None)
        self.report['stages'][name] = stage
        if state is not None:
            stage.update(stored=state['snapshot']['items'], hostSnapshot=state['snapshot'],
                         nativePostCount=state['postCount'], hostDiskSha256=state['disk']['sha256'])
        else:
            _require(self.host.process.poll() == 0, 'Offline capture requires an observed normal host exit')
            stage.update(lastConfirmedHostSnapshot=offline_state['snapshot'],
                         nativePostCountAtShutdown=offline_state['postCount'])
        if name in ('01-empty', '02-populated', '03-confirmed', 'completed', 'more-menu', 'edit-dialog'):
            edges = _run('xprop', '-id', self.xid, '_NET_FRAME_EXTENTS')
            parts = re.search(r'=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)$', edges)
            _require(parts, 'Missing actual WM frame extents')
            extents = list(map(int, parts.groups()))
            _require(extents == [0, 0, 0, 0], 'Shipping Todo must have no external WM frame')
            # The public window is frameless: the client crop is the whole actual window.
            stage.update(frameExtents=extents, outerRect=[x, y, x+w, y+h],
                         windowScreenshot=path.name, windowSha256=stage['sha256'])
        if name == '01-empty':
            stage.update(dominantRgb=rgb, dominantPixelCount=count, grayscaleRange=gray)
            _require(max(rgb) < 110 if self.scheme == 'dark' else min(rgb) > 150,
                     'Rendered window does not match the requested application scheme: ' + str(rgb))
        save(self.out/'result.json', self.report)
        if surface:
            stage['surface'] = measure_surface(self.process.pid, self.xid, self.scheme, self.composited, self.out, name)
            save(self.out/'result.json', self.report)
        return stage

    def clear_by_keyboard(self):
        count = self.focus_by_tab(CLEAR)
        self.key('Return')
        self.find(SEARCH, focused=True)
        self.report.setdefault('clearTabCounts', []).append(count)

    def select_completed(self, capture=False):
        self.click(FILTER)
        if capture:
            self.find('已完成')
            self.snap('state-menu')
        self.key('End'); self.key('Return')

    def added(self, title, before):
        # Called only after the UI acknowledges the mutation, never across an in-flight POST.
        state = self.observation()
        todos, previous = state['snapshot']['items'], before['snapshot']['items']
        _require(len(todos) == len(previous)+1 and todos[0]['text'] == title,
                 'Host did not add exactly one row with the exact submitted text')
        _require(todos[1:] == previous and not todos[0]['done']
                 and todos[0]['id'] not in {row['id'] for row in previous}, 'Addition rewrote or duplicated another row')
        writes = state['writes'][before['postCount']:]
        _require(len(writes) == 1, 'One physical confirmation must issue exactly one native POST')
        receipt = writes[0]
        _require(receipt['method'] == 'POST' and receipt['path'] == ENDPOINT and receipt['http'] == 200
                 and receipt['authenticated'] is True and receipt['request'] == dict(op='add', owner=before['snapshot']['owner'], text=title)
                 and receipt['response']['ok'] is True and receipt['response']['snapshot'] == state['snapshot'],
                 'Physical addition did not receive the exact authenticated native owner receipt')
        self.report.setdefault('nativeAdditions', []).append(dict(id=todos[0]['id'], receipt=receipt))
        return todos[0]

    def add_while_opening_dialog(self, inline, dialog_text):
        before = self.observation()
        seq = before['postCount'] + 1
        _require(self.host.ask({'op': 'hold-next-reply'}, 5) == {'armed': seq}, 'Wrong reply barrier')
        self.key('ctrl+n'); self.find(QUICK, focused=True); self.type(inline); self.key('Return')
        held = self.host.ask(dict(op='wait-held-reply', sequence=seq), 12)
        _require(held['held']['http'] == 200 and held['held']['bytes'] > 0
                 and [r['text'] for r in held['disk']['items']] == [inline],
                 'Real plugin must persist the item before its native reply is released')
        self.click(PLUS)
        new_window = self.bind_new_entry()
        prefix, suffix = dialog_text[:-5], dialog_text[-5:]
        self.type(prefix)
        _require(self.find(NEW_EDITOR, focused=True).text == prefix and not self.find(NEW_ADD).enabled,
                 'Second editor must accept input while the inline POST awaits acknowledgement')
        _require(self.host.ask(dict(op='release-held-reply', sequence=seq), 8) == {'released': held['held']},
                 'Did not release the same native response')
        until('inline acknowledgement processed with dialog open', lambda: self.find(NEW_ADD).enabled)
        _require(self.find(NEW_EDITOR, focused=True).text == prefix
                 and _run('xdotool', 'getactivewindow') == _run('xdotool', 'getwindowfocus') == new_window['xid'],
                 'Late reply moved native focus or discarded independent input')
        # No click, tab or focus call: the suffix must reach the already-focused editor.
        self.type(suffix)
        _require(self.find(NEW_EDITOR, focused=True).text == dialog_text, 'Typing after the late reply reached the wrong field')
        first = self.added(inline, before)
        state = self.observation()
        _require(state['postCount'] == seq and state['disk'] == held['disk'], 'Late reply replayed or changed the write')
        self.snap('late-inline-ack-with-modal-input')
        self.report['lateInlineAcknowledgement'] = dict(sequence=seq, receipt=held['held'], itemId=first['id'],
            focusedEditor=NEW_EDITOR, newEntryWindow=new_window, beforeRelease=prefix, afterTyping=dialog_text,
            postCountBefore=before['postCount'], postCountAfter=state['postCount'], diskSha256=held['disk']['sha256'])
        self.key('Return')
        self.closed_new_entry()
        second = self.added(dialog_text, state)
        self.report.setdefault('additions', []).extend([
            dict(id=first['id'], text=inline, opener='Ctrl+N', submit='Return'),
            dict(id=second['id'], text=dialog_text, opener='pointer', submit='Return')])
        return first, second

    def add_inline(self, title, *, pointer=False):
        before = self.observation()
        self.key('ctrl+n')
        if pointer:
            self.click(QUICK)
        self.find(QUICK, focused=True)
        self.type(title)
        _require(self.find(QUICK).text == title, 'Inline editor lost exact text')
        if pointer:
            self.click('添加')
        else:
            self.key('Return')
        until('host-confirmed quick editor closure', lambda: not any(n.name in (QUICK, '添加') for n in self.nodes()))
        self.find(PLUS, focused=True)
        row = self.added(title, before)
        self.report.setdefault('additions', []).append(dict(id=row['id'], text=title,
            opener='Ctrl+N', submit='pointer 添加' if pointer else 'Return'))

    def add_dialog(self, title, *, opener, submit):
        before = self.observation()
        if opener == 'pointer':
            button = self.click(PLUS)
        else:
            self.focus_by_tab(PLUS)
            button = self.box(self.find(PLUS, focused=True))
            self.key(opener)
        new_window = self.bind_new_entry()
        self.find(NEW_ADD); self.find('取消')
        self.type(title)
        _require(self.find(NEW_EDITOR).text == title, 'New-item dialog lost exact text')
        self.snap('add-dialog-' + opener + '-' + submit)
        if submit == 'pointer':
            self.click(NEW_ADD)
        else:
            self.key(submit)
        self.closed_new_entry()
        row = self.added(title, before)
        self.report.setdefault('additions', []).append(dict(id=row['id'], text=title, opener=opener, submit=submit,
                                                          button=button, newEntryWindow=new_window))
        return row

    def hide_and_reopen(self, method):
        before = self.observation()
        self.refresh_geometry()
        old_size = self.view[2:]
        if method == 'pointer':
            self.click(HIDE)
        elif method == 'Escape':
            self.key('Escape')
        else:
            self.focus_by_tab(HIDE)
            self.key(method)
        record = dict(method=method, pid=self.process.pid, xid=self.xid)
        self.report.setdefault('hideReopen', []).append(record)
        def hidden():
            _require(self.process.poll() is None, 'Hide exited the desktop instead of hiding Todo')
            return window(self.process.pid) is None
        until('Todo hides without exiting', hidden)
        native = _run('xwininfo', '-id', self.xid)
        _require(re.search(r'Map State:\s*IsUnMapped', native), 'Hide did not unmap the original XID')
        record['hiddenWmState'] = _run('xprop', '-id', self.xid, 'WM_STATE')
        _require('Iconic' not in record['hiddenWmState'], 'Hide minimized Todo instead of hiding it')
        record['hiddenAlive'] = self.process.poll() is None
        with (self.out/('reopen-' + method + '.log')).open('wb') as log:
            secondary = sp.Popen([str(self.app), '--todo'], env=desktop_environment(), stdout=log, stderr=log)
            record['entryPid'] = secondary.pid
            try:
                record['entryExit'] = secondary.wait(timeout=8)
            finally:
                if secondary.poll() is None:
                    stop(secondary)
                    record['entryCleanupExit'] = secondary.returncode
        _require(record['entryExit'] == 0, 'Official --todo reentry failed')
        xid = until('official --todo reopens original window', lambda: window(self.process.pid))
        _require(self.process.poll() is None and xid == self.xid
                 and int(_run('xdotool', 'getwindowpid', xid)) == self.process.pid, 'Reentry replaced the original PID or XID')
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        self.rows([row['text'] for row in before['snapshot']['items']])
        stage = self.snap('reopened-' + method)
        _require(self.view[2:] == old_size and stage['hostSnapshot'] == before['snapshot']
                 and stage['nativePostCount'] == before['postCount'], 'Hide/reopen changed size or host inventory')
        record.update(reopenedPid=self.process.pid, reopenedXid=xid, native=self.view)

    def height_cap(self):
        original = self.inventory()
        sizes = []
        for count in range(len(original)+1, 13):
            self.add_inline('Capacity row ' + str(count))
            rect = self.refresh_geometry()
            sizes.append(dict(items=count, native=rect, logicalHeight=round(rect[3]/SCALE, 3)))
        _require(len(sizes) >= 3 and max(s['native'][3] for s in sizes[-3:])-min(s['native'][3] for s in sizes[-3:]) <= 1,
                 'Natural list growth did not reach a stable height cap')
        _require(sizes[-1]['native'][3] > self.report['stages']['02-populated']['native'][3],
                 'Adding rows never grew the natural window height')
        _require(self.inventory()[-len(original):] == original, 'Height-cap additions changed earlier IDs or contents')
        area = work_area()
        available = area[3]/SCALE
        two_height = self.report['stages']['02-populated']['native'][3]/SCALE
        pitch = self.report['compactDimensions']['rowPitchLogical']
        four_height, six_height = two_height + 2*pitch, two_height + 4*pitch
        final_height = sizes[-1]['native'][3]/SCALE
        if self.limited:
            _require(four_height < available < six_height,
                     f'Constrained work area {available} must lie between natural four/six-row heights {four_height}/{six_height}')
            _require(abs(sizes[-1]['native'][3]-area[3]) <= 2 and final_height < six_height,
                     'Limited plateau did not reach the actual work-area boundary below the natural six-row cap')
        else:
            _require(available > six_height and abs(final_height-six_height) <= 4/SCALE,
                     f'Normal plateau {final_height} did not reach the natural six-row height {six_height}')
        stage = self.snap('10-height-cap', surface=True)
        self.report['heightCap'] = dict(limited=self.limited, workAreaNative=area,
            workAreaLogical=[round(value/SCALE, 3) for value in area], samples=sizes,
            measuredTwoItemHeightLogical=two_height, measuredRowPitchLogical=pitch,
            naturalFourItemHeightLogical=four_height, naturalSixItemHeightLogical=six_height,
            limitSource='work-area' if self.limited else 'six-row natural limit',
            finalLogicalSize=stage['logicalSize'], containedInWorkArea=contains(area, self.view))
        self.focus_by_tab(PLUS); self.focus_by_tab(HIDE)

    def ready_empty(self):
        count = self.find_count('0 项')
        _require('待办已同步。' in self.access.descriptions.get((count.name, count.rect), ''),
                 'Ready status is not available on the header count')
        self.rows([])
        for name in (PLUS, HIDE, OPERATIONS, '待办'):
            self.find(name)
        self.find(PLUS, focused=True)
        _require(not self.inventory() and not any(n.name in (QUICK, '添加', EXPAND, COLLAPSE, SEARCH, FILTER,
                 EMPTY, MISS, NO_STATE, CLEAR, '待办已同步。', '输入后按回车，或用 + 新建。')
                 or '所有待办已完成' in n.name for n in self.nodes()), 'Idle Todo exposed editing, filters or an empty/sync footer')
        empty = self.snap('01-empty', surface=True)
        width, height = empty['logicalSize']
        _require(304 <= width <= 336 and height < 160, f'Empty Todo is not compact: {empty["logicalSize"]}')
        logical = until('recorded logical client geometry', lambda: self.disk().get('todoGeometry', {}).get('width'))
        ratio = self.view[2]/logical
        _require(abs(ratio-SCALE) < .02, f'Qt client has physical/logical ratio {ratio}, not {SCALE}')
        self.report.update(logicalClientWidth=logical, deviceRatio=ratio, logicalScaleSource='explicit QT_SCREEN_SCALE_FACTORS')
        self.find('共享所有者：' + empty['hostSnapshot']['owner']['hostId'])
        return empty

    def run_smoke(self):
        self.ready_empty()
        before = self.observation()
        _require(before['postCount'] == 0 and not before['snapshot']['items'], 'Smoke must start with a virgin owner')
        self.key('ctrl+n'); self.find(QUICK, focused=True); self.type(SHORT)
        _require(self.find(QUICK, focused=True).text == SHORT and self.find('添加').enabled,
                 'Ready inline draft lost its text or writable authority')
        draft = self.snap('02-input-only')
        _require(draft['hostSnapshot'] == before['snapshot'] and draft['nativePostCount'] == 0
                 and draft['hostDiskSha256'] == before['disk']['sha256'] and not draft['businessRows'],
                 'Typing a draft wrote a Todo or displayed an optimistic row')
        self.report['inputOnly'] = dict(text=SHORT, nativePostCount=0, screenshot=draft['screenshot'])
        self.key('Return')
        until('single host-confirmed quick editor closure', lambda: not any(n.name in (QUICK, '添加') for n in self.nodes()))
        self.find(PLUS, focused=True)
        row = self.added(SHORT, before)
        self.rows([SHORT]); self.find_count('1 项')
        accepted = self.snap('03-confirmed')
        fields = ('id', 'text', 'done', 'revision')
        expected = [{key: row[key] for key in fields}]
        _require([{key: item[key] for key in fields} for item in accepted['businessRows']] == expected
                 and all(item['checked'] == item['done'] for item in accepted['businessRows'])
                 and accepted['nativePostCount'] == 1,
                 'Visible ID/text/done/revision or POST count differs from the one confirmed host row')
        self.report['singleConfirmation'] = dict(keys=['Ctrl+N', 'Return'], rows=expected,
            nativePostCount=accepted['nativePostCount'], screenshot=accepted['screenshot'])

        offline_text = SHORT + ' - offline draft'
        self.key('ctrl+n'); self.find(QUICK, focused=True); self.type(offline_text)
        state = self.observation()
        _require(self.find(QUICK, focused=True).text == offline_text
                 and state['snapshot'] == accepted['hostSnapshot'] and state['postCount'] == 1
                 and state['disk']['sha256'] == accepted['hostDiskSha256'], 'Second unconfirmed draft changed authority')
        _require(self.host.ask(dict(op='quit'), 15).get('bye') and self.host.process.wait(timeout=10) == 0,
                 'Offline witness requires the real host to drain and exit normally')
        self.report['hostExit'] = self.host.process.returncode
        ledger = self.out/'host-1.jsonl'
        records = [json.loads(entry) for entry in ledger.read_text(encoding='utf-8').splitlines()]
        final = next(entry for entry in reversed(records) if entry['kind'] == 'final-observation')
        exited = next(entry for entry in reversed(records) if entry['kind'] == 'process-exit')
        _require(final['snapshot'] == state['snapshot'] and final['disk'] == state['disk']
                 and final['writes'] == state['writes'] and final['postCount'] == 1
                 and exited['code'] == 0 and exited['shutdownComplete'] and exited['quitRequested']
                 and exited['postCount'] == 1, 'Host shutdown changed the single-write ledger')
        ledger_sha = sha(ledger)
        until('offline authority disables add', lambda: not self.find('添加').enabled)
        def unavailable_status():
            return next((value for node in self.nodes() for value in (node.name, node.text)
                if value and re.search(r'未连接|未就绪|不可用|不能写入|无法|失败|拒绝|离线|refused|unavailable|disconnected|closed|failed',
                                       value, re.I)), None)
        status = until('visible unavailable authority status', unavailable_status)
        _require(self.find(QUICK, focused=True).text == offline_text, 'Host loss discarded or moved the existing draft')
        self.type(' - kept')
        offline_text += ' - kept'
        self.key('Return')
        time.sleep(.2)  # Observe the queued physical key after the unavailable handler runs.
        _require(self.find(QUICK, focused=True).text == offline_text and not self.find('添加').enabled,
                 'Rejected offline Return cleared the draft or re-enabled writes')
        path = Path(state['disk']['path'])
        _require(path == Path(os.environ['DSH_HOME'])/'gxde/todo/state.json', 'Wrong private authoritative database')
        data = path.read_bytes()
        durable = json.loads(data)
        _require(hashlib.sha256(data).hexdigest() == state['disk']['sha256']
                 and durable['users'] == state['snapshot']['items']
                 and all(durable[key] == [] for key in ('agents', 'links', 'imports'))
                 and sha(ledger) == ledger_sha and not self.disk().get('todos'),
                 'Offline input changed durable owner rows, the stopped ledger, or a local business store')
        offline = self.snap('04-offline-rejected', offline_state=state)
        visible = [{key: item[key] for key in fields} for item in offline['businessRows']]
        # Authentication loss may hide the old snapshot; any remaining row must still be confirmed.
        _require(window(self.process.pid) == self.xid and all(item in expected for item in visible)
                 and all(item['checked'] == item['done'] for item in offline['businessRows']),
                 'Offline attempt replaced the window or showed an unconfirmed business row')
        self.report['offlineRejection'] = dict(pid=self.process.pid, xid=self.xid, hostExit=0,
            draftBeforeShutdown=SHORT + ' - offline draft', draftAfterReturn=offline_text,
            submitEnabled=False, status=status, rows=visible, lastConfirmedRows=expected, nativePostCountAtShutdown=1,
            hostDiskSha256=state['disk']['sha256'], hostLedgerSha256=ledger_sha,
            screenshot=offline['screenshot'], observation='host exited before Return; durable bytes and final POST ledger unchanged')
        # Abandon the proved draft explicitly, rather than discarding it implicitly on close.
        self.key('ctrl+a'); self.key('BackSpace')
        until('explicitly abandoned offline draft', lambda: self.find(QUICK).text == '')

    def run(self):
        empty = self.ready_empty()
        width, height = empty['logicalSize']
        _, long_row = self.add_while_opening_dialog(SHORT, LONG)
        order = [LONG, SHORT]
        self.rows(order); self.find_count('2 项')
        populated = self.snap('02-populated', surface=True)
        _require(abs(populated['logicalSize'][0]-width) <= 1 and height < populated['logicalSize'][1] < 185,
                 f'Two-item natural size is not compact/growing: {populated["logicalSize"]}')
        actions = sorted((c for c in populated['controls'] if c['name'].startswith(ROW_ACTIONS['checkbox'])), key=lambda c: c['native'][1])
        _require(len(actions) == 2 and all(c['insideClient'] for c in actions), 'Two row checkboxes are not fully visible')
        pitch = (actions[1]['native'][1]-actions[0]['native'][1])/SCALE
        _require(35.5 <= pitch <= 40.5, f'Rows are not 36–40 logical pixels apart: {pitch}')
        self.report['compactDimensions'] = dict(empty=empty['logicalSize'], two=populated['logicalSize'], rowPitchLogical=pitch)
        prior = self.observation()
        self.click(OPERATIONS)
        _require(not self.find(EXPAND).states & _CHECKED, 'Window menu reported filters expanded while hidden')
        self.click(EXPAND); self.find(SEARCH, focused=True)
        _require(self.find(COLLAPSE).states & _CHECKED, 'Filter toggle is not checkable/expanded')
        self.select_completed(capture=True); self.find(NO_STATE); self.rows([])
        self.snap('03-state-only-zero')
        self.clear_by_keyboard(); self.rows(order)
        state = self.observation()
        _require(state['snapshot'] == prior['snapshot'] and state['postCount'] == prior['postCount'],
                 'State-only filtering changed data or submitted a mutation')
        long_id = long_row['id']
        checkbox = self.click_row_control(long_id)
        until('host-confirmed long-row completion', lambda: self.row_control(long_id, 'checkbox').states & _CHECKED)
        baseline = self.observation()
        _require([(i['text'], i['done']) for i in baseline['snapshot']['items']] == [(LONG, True), (SHORT, False)],
                 'Completion changed the wrong row')
        self.snap('completed')
        context_target = self.click_row_control(long_id, 'label', button=3)
        _require(checkbox[0]+checkbox[2] <= context_target[0], 'Checkbox overlaps the ID-bound context-menu label')
        self.find('编辑'); self.snap('more-menu')
        self.click('编辑')
        editor = self.find('编辑待办内容', focused=True)
        _require(editor.text == LONG, 'Long row action opened a different or truncated item')
        self.snap('edit-dialog')
        draft = LONG + '-cancelled-edit'
        self.key('ctrl+a'); self.type(draft)
        # A wrapped TextArea scrolls its origin above the viewport as the user types.
        # Return to the first line by keyboard; this neither sets focus nor changes the draft.
        self.key('ctrl+Home')
        _require(self.find('编辑待办内容', focused=True).text == draft, 'Long edit draft or focus was lost')
        self.snap('long-edit-before-cancel')
        self.key('Escape')
        until('editor dismissed without hiding Todo', lambda: window(self.process.pid) == self.xid
              and not any(n.name == '编辑待办内容' for n in self.nodes()))
        state = self.observation()
        _require(state['snapshot'] == baseline['snapshot'] and state['postCount'] == baseline['postCount'],
                 'Cancelling edit changed text, IDs or completion state')
        self.report['longRowActions'] = dict(checkbox=checkbox, contextTarget=context_target, editorText=LONG, cancelledDraft=draft,
                                            unchangedAfterCancel=baseline['snapshot']['items'])
        self.key('ctrl+f'); self.find(SEARCH, focused=True)
        _require(self.find(COLLAPSE).states & _CHECKED, 'Ctrl+F did not expand filters')
        self.type('needletail'); self.rows([LONG]); self.snap('04-tail-match')
        self.key('ctrl+a'); self.type('absent-token-xyz'); self.find(MISS); self.rows([])
        self.select_completed(); self.find(MISS); self.rows([])
        _require(not any(n.name == EMPTY for n in self.nodes()), 'Filtered list claimed there are no todos')
        self.snap('05-compound-zero')
        self.clear_by_keyboard(); self.rows(order)
        _require(self.find(SEARCH).text == '' and not any(n.name in (EMPTY, MISS, NO_STATE, CLEAR) for n in self.nodes()),
                 'Clear did not remove both filters and the no-match state')
        self.snap('06-restored')
        # No mouse, Tab, focus manipulation, surface-helper call or other input between clear and typing.
        self.type('CEDAR'); self.rows([SHORT]); self.find(SEARCH, focused=True)
        self.snap('07-keyboard-continues')
        state = self.observation()
        _require(state['snapshot'] == baseline['snapshot'] and state['postCount'] == baseline['postCount'],
                 'Search or clear rewrote an ID, text, order, revision or completion state')
        self.report['unchangedRows'] = baseline['snapshot']['items']
        self.clear_by_keyboard(); self.rows(order)
        self.focus_by_tab(COLLAPSE); self.key('space')
        until('filters collapse', lambda: not any(n.name == SEARCH for n in self.nodes()))
        _require(not any(n.name in (EXPAND, COLLAPSE, SEARCH, FILTER, CLEAR) for n in self.nodes()),
                 'Collapsed filters left a permanent filter row or toggle')
        third_row = self.add_dialog(THIRD, opener='pointer', submit='pointer')
        self.add_dialog(FOURTH, opener='space', submit='pointer')
        self.add_dialog(FIFTH, opener='Return', submit='Return')
        self.add_inline(SIXTH, pointer=True)
        third_id = third_row['id']
        self.click_row_control(third_id)
        until('host-confirmed second completed item', lambda: self.row_control(third_id, 'checkbox').states & _CHECKED)
        before_clear = self.inventory()
        _require({row['id'] for row in before_clear if row['done']} == {long_id, third_id}, 'Wrong completed IDs')
        before_clear_rect = self.refresh_geometry()
        self.click(OPERATIONS)
        self.find(CLEAR_DONE)
        _require(bool(self.find(ON_TOP).states & _CHECKED) == bool(self.disk().get('todoOnTop', True)),
                 'Always-on-top menu state differs from the existing preference')
        self.snap('window-operations')
        self.click(CLEAR_DONE)
        self.confirm_completed(before_clear, before_clear_rect)
        for method in ('pointer', 'space', 'Return', 'Escape'):
            self.hide_and_reopen(method)
        self.height_cap()

    def confirm_completed(self, before_clear, before_clear_rect):
        self.find('取消', focused=True)
        self.click('确认清理')
        remaining = [row for row in before_clear if not row['done']]
        self.rows([row['text'] for row in remaining])
        _require(self.inventory() == remaining, 'Clearing completed rows removed or changed other IDs')
        cleared = self.snap('08-completed-cleared')
        _require(cleared['native'][3] < before_clear_rect[3], 'Removing completed rows did not shrink the window naturally')
        self.report['clearCompleted'] = dict(before=before_clear, after=remaining,
            removedIds=[row['id'] for row in before_clear if row['done']], beforeNative=before_clear_rect,
            afterNative=cleared['native'])

    def close_standard(self):
        # The observation host is external; no tray, owned Host or active turn is staged here.
        self.report['standardClose'] = dict(method='physical Openbox Alt+F4', pid=self.process.pid, xid=self.xid)
        self.key('alt+F4')
        code = self.process.wait(timeout=8)
        self.report['standardClose']['exit'] = code
        _require(code == 0, f'Standard final-window close failed: {code}')


def worker(app, out, scheme='light', limited=False, compositor=None, p1_smoke=False):
    setup = f'{scheme}-{"composited" if compositor else "opaque"}-{"limited" if limited else "normal"}'
    report = dict(passed=False, stages={}, appSha256=sha(app), setup=setup, scheme=scheme, limited=limited,
        case='p1-smoke' if p1_smoke else 'compact-search',
        scope='compact shipping --todo; authenticated native user Todo authority; no local business store',
        cleanupScope=('same-window offline rejection, explicit draft abandonment, standard nonresident close' if p1_smoke
                      else 'hide/reentry before standard nonresident close; signals only after failure'))
    try:
        _require(all(os.readlink('/proc/self/ns/'+k) != os.environ['SEARCH_OUTER_'+k] for k in ('net', 'mnt', 'pid')),
                 'Missing private namespaces')
        _require({x['ifname'] for x in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'}, 'Network is not loopback-only')
        _require(Path(os.environ['HOME']) == Path('/mnt/profile/home') and os.environ['HOME'] == os.environ['M9_TEST_HOME']
                 and os.environ['DSH_HOME'] == '/mnt/profile/dsh', 'Unexpected private profile')
        os.environ['GXDE_ATTACHMENT_XVFB_PID'] = Path('/tmp/.X'+os.environ['DISPLAY'].split(':')[1]+'-lock').read_text().strip()
        with ExitStack() as stack:
            host = HostProtocol(sp.Popen(['/mnt/deps/node_modules/node/bin/node', str(Path(os.environ['F050_SOURCE_ROOT']) /
                                         'gxde-aios-desktop/tests/todo_authority/host.mjs'), '1'], stdin=sp.PIPE, stdout=sp.PIPE))
            stack.callback(stop, host.process)
            ready = host.read(30)
            _require(ready.get('ready') and ready.get('url'), 'Native user Todo host did not start: ' + str(ready.get('error')))
            report['host'] = dict(pid=ready['pid'], origin=ready['origin'], owner=ready['owner'], plugin=ready['plugin'])
            wm_log = stack.enter_context((out/'openbox.log').open('wb'))
            wm = sp.Popen(['openbox', '--sm-disable'], stdout=wm_log, stderr=wm_log)
            stack.callback(stop, wm)
            until('private WM', lambda: 'window id #' in _run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'))
            _run('xprop', '-root', '-f', 'RESOURCE_MANAGER', '8s', '-set', 'RESOURCE_MANAGER', 'Xft.dpi:\t168\n')
            bus = sp.Popen(['dbus-daemon', '--session', '--nofork', '--nopidfile', '--address=unix:path=/mnt/profile/a11y', '--print-address=1'], stdout=sp.PIPE)
            stack.callback(stop, bus); os.environ['AT_SPI_BUS_ADDRESS'] = line(bus.stdout.fileno(), 5)
            _run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
            _private_environment(out)
            report['compositor'] = start_compositor(stack, str(compositor) if compositor else None)
            _require(report['compositor']['active'] == bool(compositor), 'Compositor setup differs from the requested case')
            info = _run('xdpyinfo'); dpi = re.search(r'resolution:\s*(\d+)x(\d+) dots per inch', info)
            _require(dpi and all(abs(int(n)-168) <= 1 for n in dpi.groups()), 'Wrong X server DPI')
            _require(os.environ.get('QT_SCREEN_SCALE_FACTORS') == str(SCALE), 'Logical-size measurements require the explicit Qt scale')
            report['screen'] = dict(xdpyinfoDpi=list(map(int, dpi.groups())), xft=_run('xprop', '-root', 'RESOURCE_MANAGER'),
                size=_run('xdotool', 'getdisplaygeometry'), workAreaNative=work_area(), qtScreenScale=SCALE)
            settings = Path(os.environ['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop.conf'
            settings.parent.mkdir(parents=True, exist_ok=True)
            _require(not settings.exists(), 'Theme settings are not a fresh disposable profile')
            settings.write_text('[ChatAppearance]\nscheme=' + scheme + '\n', encoding='utf-8')
            report['themeSetting'] = dict(file=str(settings), key='ChatAppearance/scheme', value=scheme, beforeSha256=sha(settings))
            access = _TodoAccessibility(); stack.callback(access.close)
            with (out/'desktop.log').open('wb') as log:
                proc = sp.Popen([str(app), '--todo'], env=dict(desktop_environment(), GXDE_DSH_LAUNCH_URL=ready['url']), stdout=log, stderr=log)
                try:
                    _require(Path('/proc', str(proc.pid), 'exe').resolve() == app, 'Wrong desktop executable')
                    journey = Todo(proc, access, out, report, host, scheme=scheme, composited=bool(compositor), limited=limited)
                    if p1_smoke:
                        journey.run_smoke()
                    else:
                        journey.run()
                    saved = configparser.ConfigParser(); saved.read(settings, encoding='utf-8')
                    _require(saved.get('ChatAppearance', 'scheme') == scheme, 'The selected application theme changed')
                    report['themeSetting']['afterSha256'] = sha(settings)
                    journey.close_standard()
                    _require(not journey.disk().get('todos'), 'Closing Todo persisted a local business list')
                finally:
                    if proc.poll() is None:
                        report['failureCleanup'] = 'SIGTERM, then SIGKILL only if needed; not a successful close observation'
                        stop(proc)
                    report['desktopCleanupExit'] = proc.returncode
            if not p1_smoke:
                _require(host.ask(dict(op='quit'), 15).get('bye') and host.process.wait(timeout=10) == 0, 'Native host shutdown failed')
                report['hostExit'] = host.process.returncode
            report['passed'] = True
    except Exception as exc:
        report['failure'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        save(out/'result.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--build-root', type=Path, default=os.environ.get('F050_BUILD_ROOT'),
                        help='Matching F050 root containing plugins/ (default: F050_BUILD_ROOT or APP/../..)')
    parser.add_argument('--deps', type=Path, help='Private Node/DSH dependency root containing node_modules/ (default: M9_LANE/deps)')
    parser.add_argument('--scheme', choices=('light', 'dark'), default='light')
    parser.add_argument('--limited', action='store_true', help='Use a constrained 1280x490 native-pixel work area')
    parser.add_argument('--compositor', type=Path, help='Verified xcompmgr executable; omitted means verified opaque fallback')
    parser.add_argument('--p1-smoke', action='store_true',
                        help='Short ready-empty theme/frame proof, keyboard draft/one POST, same-window offline rejection')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    a = parser.parse_args(); os.umask(0o077)
    if a.worker:
        worker(a.app, a.artifacts, a.scheme, a.limited, a.compositor, a.p1_smoke)
        return 0
    app = a.app.resolve(strict=True)
    build = (a.build_root or app.parent.parent).resolve(strict=True)
    source = Path(__file__).resolve().parents[2]
    if a.deps is None and not os.environ.get('M9_LANE'):
        parser.error('supply --deps or M9_LANE for the authenticated native Todo host')
    modules = (a.deps or Path(os.environ['M9_LANE'])/'deps').resolve(strict=True)
    plugin = build/'plugins/packages/todo/dist/index.js'
    _require((modules/'node_modules/node/bin/node').is_file() and plugin.is_file()
             and (build/'plugins/packages/plugin-kit/dist').is_dir() and not build.is_relative_to(source),
             'Use the matching candidate desktop, separate compiled Todo/plugin-kit build and private Node/DSH dependencies')
    compositor = a.compositor.resolve(strict=True) if a.compositor else None
    a.artifacts.mkdir(parents=True, exist_ok=True)
    setup = f'{a.scheme}-{"composited" if compositor else "opaque"}-{"limited" if a.limited else "normal"}'
    if a.p1_smoke:
        setup = 'p1-smoke-' + setup
    out = Path(tempfile.mkdtemp(prefix='run-' + setup + '-', dir=a.artifacts.resolve()))
    print(out, flush=True)
    argv = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--clearenv', '--ro-bind', '/usr', '/usr',
        '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64', '--symlink', 'usr/sbin', '/sbin',
        '--ro-bind', '/etc', '/etc', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/mnt',
        '--dir', '/mnt/profile', '--ro-bind', str(source), str(source), '--ro-bind', str(build), str(build),
        '--ro-bind', str(modules), '/mnt/deps', '--ro-bind', str(modules), str(modules),
        '--bind', str(out), '/mnt/evidence/search', '--chdir', '/mnt/profile']
    if not app.is_relative_to(build):
        argv.extend(('--ro-bind', str(app.parent), str(app.parent)))
    if compositor:
        argv.extend(('--ro-bind', str(compositor), '/mnt/xcompmgr'))
    env = dict(PATH='/mnt/deps/node_modules/node/bin:/usr/bin:/bin', LANG='C.UTF-8', LC_ALL='C.UTF-8', M9_LANE='/mnt', M9_TEST_HOME='/mnt/profile/home', HOME='/mnt/profile/home',
        DSH_HOME='/mnt/profile/dsh', DSH_AGENTS_HOME='/mnt/profile/agents', XDG_RUNTIME_DIR='/mnt/profile/run', XDG_DATA_HOME='/mnt/profile/data',
        XDG_CONFIG_HOME='/mnt/profile/config', XDG_CACHE_HOME='/mnt/profile/cache', XDG_STATE_HOME='/mnt/profile/state', TMPDIR='/tmp',
        QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_QUICK_CONTROLS_STYLE='Fusion', QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough',
        QT_SCREEN_SCALE_FACTORS=str(SCALE), QT_SCALE_FACTOR='1',
        QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', QT_ACCESSIBILITY='1', GTK_USE_PORTAL='0', DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/no-system-bus',
        DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true', PYTHONDONTWRITEBYTECODE='1')
    env.update({'SEARCH_OUTER_'+k: os.readlink('/proc/self/ns/'+k) for k in ('net', 'mnt', 'pid')})
    env.update({'F050_OUTER_'+k.upper(): os.readlink('/proc/self/ns/'+k) for k in ('net', 'mnt', 'pid')})
    env.update(F050_SOURCE_ROOT=str(source), F050_BUILD_ROOT=str(build), F050_MODULES='/mnt/deps/node_modules',
               F050_STATE='/mnt/profile/f050', F050_RUN='/mnt/evidence/search', F050_PLUGIN=str(plugin), F050_DESKTOP=str(app))
    for k, v in env.items():
        argv.extend(('--setenv', k, v))
    screen = '1280x490x24' if a.limited else '2560x1600x24'
    argv += ['--', '/bin/sh', '-ec', 'umask 077; mkdir -p home dsh agents run data config cache state locale f050; '
        'localedef --no-archive -i zh_CN -f UTF-8 /mnt/profile/locale/zh_CN.UTF-8; exec "$@"', 'todo-search',
        'xvfb-run', '-a', '-e', '/mnt/evidence/search/xvfb.log', '-s', '-screen 0 ' + screen + ' -dpi 168 -nolisten tcp -noreset',
        'dbus-run-session', '--', '/usr/bin/python3', '-B', str(Path(__file__).resolve()),
        '--worker', '--app', str(app), '--artifacts', '/mnt/evidence/search', '--scheme', a.scheme]
    if a.p1_smoke:
        argv.append('--p1-smoke')
    if a.limited:
        argv.append('--limited')
    if compositor:
        argv.extend(('--compositor', '/mnt/xcompmgr'))
    save(out/'invocation.json', dict(setup=setup, command=argv, app=str(app), appSha256=sha(app),
        sourceRoot=str(source), buildRoot=str(build), deps=str(modules), pluginSha256=sha(plugin),
        compositor=str(compositor) if compositor else None, compositorSha256=sha(compositor) if compositor else None))
    with (out/'runner.log').open('wb') as log:
        code = sp.run(argv, stdout=log, stderr=sp.STDOUT).returncode
    (out/'runner.exit').write_text(str(code) + '\n')
    print('search witness', setup, 'exit:', code, flush=True)
    if (out/'result.json').is_file():
        report = json.loads((out/'result.json').read_bytes())
        for name in ('01-empty', '02-input-only', '03-confirmed', '04-offline-rejected',
                     '02-populated', '08-completed-cleared', '10-height-cap'):
            stage = report.get('stages', {}).get(name)
            if stage:
                print(name, 'native:', stage['native'], 'logical:', stage['logicalSize'], 'screenshot:', out/stage['screenshot'], flush=True)
        if a.p1_smoke:
            print('single confirmation:', json.dumps(report.get('singleConfirmation'), ensure_ascii=False), flush=True)
            print('offline rejection:', json.dumps(report.get('offlineRejection'), ensure_ascii=False), flush=True)
        print('desktop exit:', report.get('desktopCleanupExit'), 'host exit:', report.get('hostExit'),
              'passed:', report.get('passed'), flush=True)
    return code


if __name__=='__main__':
    sys.exit(main())
