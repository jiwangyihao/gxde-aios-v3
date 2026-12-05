#!/usr/bin/env python3
"""Candidate-only P1 Portal witnesses on a disposable high-DPI X11 desktop.

M9_LANE=/owned/lane M9_TEST_HOME=/owned/lane/profile/home /usr/bin/python3 -B \
  tests/p1_portal/visual_x11.py --app /build/gxde-aios-desktop \
  --source /build/portal_drag_source --artifacts /owned/lane/evidence/p1

Both official appearance preferences run by default; --theme light|dark selects
one, and --dpi defaults to 144. No host, model, downloads, QML injection, theme
library, system-theme changes, or W9 device access. Nothing resizes the Portal.
Dependencies are the existing attachment driver's Python PIL/dbus modules plus
unshare, ip, mount, Xvfb, openbox, dbus-daemon, xdotool, xprop, xwininfo, xdpyinfo.
Exit codes: 2 inputs/dependencies, 10 isolation, 20 missing/ambiguous UI target,
30 interaction/store, 40 theme observation, 41 changed pinned input, 70 driver,
124 outer timeout. A zero exit is functional evidence, never visual approval.
"""
from __future__ import annotations

import argparse
from configparser import ConfigParser
from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
from dataclasses import replace
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import struct
import subprocess as sp
import sys
import tempfile
import time
import traceback

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS / 'attachments'))
from desktop import _CHECKED, _private_environment, _run
from native_portal import digest
from portal_factory import FactoryPortal
from verify import line, records, stop

FOCUSED = 1 << 12
TITLE = '传送门 · GXDE AIOS'
DROP = '暂存区放置区'  # Shipping deskStagingDrop's accessible name.
PREFERENCE = Path('config/GXDE/gxde-aios-desktop.conf')
STYLE_SCOPE = 'Candidate captures only; original comparison pending; no W9 style signoff.'
EXIT_CODES = {'input': 2, 'isolation': 10, 'missing-target': 20, 'interaction': 30,
              'theme': 40, 'pin': 41, 'driver': 70, 'timeout': 124}


class Failure(RuntimeError):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category
        self.exit_code = EXIT_CODES[category]


def require(condition, message, category='interaction'):
    if not condition:
        raise Failure(category, message)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def failure(error):
    category = getattr(error, 'category', 'interaction' if isinstance(error, AssertionError) else 'driver')
    return {'category': category,
            'exitCode': getattr(error, 'exit_code', EXIT_CODES[category]),
            'type': type(error).__name__, 'message': str(error), 'traceback': traceback.format_exc()}


def pin(path, *, elf=False):
    path = path.resolve(strict=True)
    if elf:
        with path.open('rb') as stream:
            require(stream.read(4) == b'\x7fELF', 'Expected an actual ELF: ' + str(path), 'input')
    info = path.stat()
    return {'path': str(path), 'sha256': digest(path), 'bytes': info.st_size,
            'mtimeNs': info.st_mtime_ns, 'inode': info.st_ino}


def node_record(node):
    return {'name': node.name, 'text': node.text, 'rect': list(node.rect),
            'states': node.states, 'interfaces': sorted(node.interfaces),
            'visible': node.visible, 'enabled': node.enabled,
            'focused': bool(node.states & FOCUSED), 'checked': bool(node.states & _CHECKED)}


def rectangle(xid):
    raw = _run('xwininfo', '-id', xid)
    labels = ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')
    return tuple(int(re.search(r'^\s*' + label + r':\s*(-?\d+)', raw, re.M)[1]) for label in labels), raw


def inside(inner, outer):
    x, y, w, h = inner
    a, b, c, d = outer
    return w > 0 and h > 0 and a <= x and b <= y and x + w <= a + c and y + h <= b + d


def network_snapshot():
    names = ('dev', 'tcp', 'tcp6', 'udp', 'udp6')
    return {name: (Path('/proc/net') / name).read_text() for name in names}


class Witness(FactoryPortal):
    """Reuse production AT-SPI/physical input and QDrag receipts, not its sizing."""
    def __init__(self, args, root, result, inputs):
        super().__init__(args, root)
        self.args, self.result, self.inputs = args, result, inputs
        self.home = Path(os.environ['M9_TEST_HOME'])
        # _Desktop's default sandbox and scale are for its older 96-DPI fixture.
        for key in ('HOME', 'DSH_HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR',
                    'QT_SCALE_FACTOR', 'QT_FONT_DPI', 'QT_SCALE_FACTOR_ROUNDING_POLICY'):
            self.env[key] = os.environ[key]
        self.scale = args.dpi / 96
        self.drag_stage = None
        self.offer_index = 0

    def flush(self):
        save(self.artifacts / 'result.json', self.result)

    def phase(self, name):
        self.result['stage'] = name
        self.flush()

    def wait(self, description, predicate, timeout=8, *, category='interaction'):
        deadline = time.monotonic() + timeout
        while True:
            for child in (self.main, self.drag_source):
                require(child is None or child.poll() is None,
                        'Native process exited while ' + description)
            value = predicate()
            if value:
                return value
            if time.monotonic() >= deadline:
                raise Failure(category, 'Did not reach: ' + description)
            time.sleep(.08)

    def nodes(self, pid=None):
        # Qt AT-SPI gives logical screen coordinates. XTest, xwininfo and screen grabs use pixels.
        nodes = super().nodes(pid)
        if self.scale == 1:
            return nodes
        return [replace(n, rect=tuple(round(v * self.scale) for v in n.rect)) for n in nodes]

    def find(self, name, *, pid=None, action=False):
        def lookup():
            found = [n for n in self.nodes(pid) if n.name == name and
                     (not action or ('Action' in n.interfaces and n.enabled))]
            require(not action or len(found) <= 1, 'Ambiguous visible target: ' + name, 'missing-target')
            return found[0] if found else None
        return self.wait('visible target ' + name, lookup, category='missing-target')

    def track(self, child, kind, expected):
        proc = Path('/proc') / str(child.pid)
        actual = pin(proc / 'exe', elf=True)
        require(actual['sha256'] == expected['sha256'], 'Running ELF differs from pin: ' + kind, 'pin')
        row = {'kind': kind, 'pid': child.pid, 'exe': actual,
               'argv': [os.fsdecode(part) for part in (proc / 'cmdline').read_bytes().split(b'\0') if part]}
        self.result['processes'].append(row)
        self.flush()
        return row

    def stop(self, child):
        if child is None:
            return
        already = child.poll()
        stop(child)
        for row in self.result['processes']:
            if row['pid'] == child.pid:
                row.update(exitCode=child.returncode,
                           stopReason='already exited' if already is not None else 'witness cleanup; not a lifecycle assertion')
        self.flush()

    def natural_window(self, pid, title):
        def lookup():
            found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(pid),
                            '--name', '^' + re.escape(title) + '$'], text=True,
                           stdout=sp.PIPE, stderr=sp.PIPE, timeout=3)
            require(found.returncode in (0, 1), 'Native window lookup failed: ' + found.stderr)
            values = found.stdout.split()
            require(len(values) <= 1, 'Ambiguous native window: ' + title, 'missing-target')
            return values[0] if values else None
        xid = self.wait('native window ' + title, lookup, 12, category='missing-target')
        require(int(_run('xdotool', 'getwindowpid', xid)) == pid, 'Native window has a foreign owner')
        return xid

    def launch(self):
        with (self.artifacts / 'desktop.log').open('xb') as log:
            self.main = sp.Popen([self.app, '--portal'], cwd=self.work, env=self.env, stdout=log, stderr=log)
        row = self.track(self.main, 'shipping --portal', self.inputs['app'])
        self.xid = self.natural_window(self.main.pid, TITLE)
        row['xid'] = self.xid
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        self.find('添加文本', action=True)
        self.find(DROP)
        maps = (Path('/proc') / str(self.main.pid) / 'maps').read_text()
        (self.artifacts / 'desktop.maps').write_text(maps)
        libraries = sorted({line.split(None, 5)[5] for line in maps.splitlines()
                            if len(line.split(None, 5)) == 6 and '/libQt6' in line.split(None, 5)[5]})
        self.result['qtRuntime'] = [pin(Path(path)) for path in libraries]
        require(any('libQt6Core.so.' in path for path in libraries), 'No actual Qt 6 runtime in process maps')
        self.result['initialClientRect'] = list(rectangle(self.xid)[0])
        top = self.find(TITLE)
        require(all(abs(a - b) <= 2 for a, b in zip(top.rect, self.result['initialClientRect'])),
                'Qt accessible window does not match the observed native client at this scale')
        self.result['atspiPhysicalWindowRect'] = list(top.rect)
        self.result['portalResizeRequests'] = []

    def source_window(self):
        if not any(row['pid'] == self.drag_source.pid for row in self.result['processes']):
            self.track(self.drag_source, 'independent QDrag', self.inputs['source'])
        xid = self.natural_window(self.drag_source.pid, 'W4 attachment drag source')
        px, py, pw, ph = rectangle(self.xid)[0]
        _, _, sw, sh = rectangle(xid)[0]
        # Move only the independent helper, never the product window or its size.
        if px >= sw + 48:
            x = 16
        elif self.screen[0] - px - pw >= sw + 48:
            x = self.screen[0] - sw - 32
        else:
            raise Failure('interaction', 'Natural Portal leaves no unobstructed side for the independent QDrag source')
        _run('xdotool', 'windowmove', '--sync', xid, x, 48,
             'windowraise', xid, 'windowactivate', '--sync', xid)
        return xid

    def drag(self, source_name, destination):
        self.source_window()
        origin = self.find(source_name, pid=self.drag_source.pid, action=True).rect
        target = self.find(destination).rect
        sx, sy = origin[0] + origin[2] // 2, origin[1] + origin[3] // 2
        tx, ty = target[0] + target[2] // 2, target[1] + target[3] // 2
        require(not inside((tx, ty, 1, 1), origin), 'QDrag source obscures the real target')
        _run('xdotool', 'mousemove', sx, sy, 'mousedown', 1)
        try:
            _run('xdotool', 'mousemove', sx - 32, sy)
            self.wait('native QDrag started', lambda: records(self.source_log)[-1]['event'] == 'drag-started')
            for step in range(1, 13):
                _run('xdotool', 'mousemove', round(sx + (tx - sx) * step / 12),
                     round(sy + (ty - sy) * step / 12))
                time.sleep(.025)
            time.sleep(.15)  # A held, real native drag; allow the hover frame to paint.
            self.capture(self.drag_stage, desktop=True,
                         extra={'sourceRect': list(origin), 'target': destination,
                                'targetRect': list(target), 'pointer': [tx, ty], 'button1Held': True,
                                'nativeReceipt': records(self.source_log)[-1]})
        finally:
            _run('xdotool', 'mouseup', 1)

    @contextmanager
    def offer(self, mode, path):
        self.offer_index += 1
        stem = 'clipboard-' + str(self.offer_index)
        output = self.artifacts / (stem + '.stdout')
        with output.open('xb') as out, (self.artifacts / (stem + '.stderr')).open('xb') as err:
            owner = sp.Popen([self.source, mode, path], env=self.env, stdout=out, stderr=err)
            try:
                self.track(owner, 'independent clipboard input', self.inputs['source'])
                def ready():
                    require(owner.poll() is None, 'Clipboard helper exited before selection ownership')
                    return output.read_bytes() == b'ready\n'
                self.wait('private clipboard ownership receipt', ready)
                yield
            finally:
                self.stop(owner)

    def key(self, sequence):
        self.result['keys'].append({'stage': self.result['stage'], 'sequence': sequence})
        super().key(sequence)

    def focus(self, name):
        return next((node for node in self.nodes() if node.name == name and node.states & FOCUSED), None)

    def tab_to(self, name, limit=50):
        self.find(name, action=True)
        for _ in range(limit):
            if self.focus(name):
                return
            self.key('Tab')
        require(self.focus(name), 'Keyboard could not reach ' + name)

    def store(self):
        saved = self.saved()
        return saved if saved else (None, [])

    def expected(self, names, checked):
        def settled():
            saved = self.store()
            if [row['name'] for row in saved[1]] != names or self.checked() != set(checked):
                return None
            return saved
        return self.wait('persisted order and actual checked rows: ' + repr(names), settled)

    def capture(self, key, *, desktop=False, extra=None):
        from PIL import ImageGrab
        self.phase(key)
        time.sleep(.10)  # Rendering only; state preconditions are checked by the caller.
        client, raw_info = rectangle(self.xid)
        require(int(_run('xdotool', 'getwindowpid', self.xid)) == self.main.pid, 'Capture window has a foreign owner')
        require('Map State: IsViewable' in raw_info and 'Override Redirect State: no' in raw_info,
                'Manual Portal is not a mapped managed client')
        raw_extents = _run('xprop', '-id', self.xid, '_NET_FRAME_EXTENTS')
        extents = re.search(r'=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)', raw_extents)
        require(extents is not None, 'WM supplied no measured frame extents for manual Portal')
        left, right, top, bottom = map(int, extents.groups())
        require([left, right, top, bottom] == [0, 0, 0, 0], 'Manual Portal still has native WM decorations')
        x, y, w, h = client
        frame = (x - left, y - top, w + left + right, h + top + bottom)
        state = {'stage': key, 'pid': self.main.pid, 'xid': self.xid,
                 'theme': self.args.theme, 'requestedDpi': self.args.dpi,
                 'configuredQtScale': self.args.dpi / 96,
                 'clientLogicalSizeAtConfiguredScale': [w * 96 / self.args.dpi, h * 96 / self.args.dpi],
                 'frameExtents': [left, right, top, bottom],
                 'decorationCapture': 'whole managed frameless client',
                 'xwininfo': raw_info, 'xprop': raw_extents,
                 'nativeFocusXid': _run('xdotool', 'getwindowfocus'),
                 'pointer': _run('xdotool', 'getmouselocation', '--shell'),
                 'scope': STYLE_SCOPE, 'extra': extra or {}}
        nodes = self.nodes()
        state['controls'] = [node_record(node) for node in nodes]
        state['focused'] = [node_record(node) for node in nodes if node.states & FOCUSED]
        manifest, rows = self.store()
        state['orderedItems'] = [{key: row.get(key) for key in ('id', 'name', 'kind', 'mime', 'url', 'blob')} for row in rows]
        state['checkedIds'] = [row['id'] for row in rows if row['name'] in self.checked()]
        state['selectionSource'] = 'Live AT-SPI checked rows mapped to persisted IDs; selection is not a stored preference.'
        if manifest:
            raw = manifest.read_bytes()
            copy = self.artifacts / (key + '.desk.json')
            copy.write_bytes(raw)
            state['store'] = {'path': str(manifest), 'snapshot': copy.name,
                              'sha256': hashlib.sha256(raw).hexdigest()}
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
            if desktop or not inside(frame, (0, 0, *screen.size)):
                path = self.artifacts / (key + '.desktop.png')
                screen.save(path)
                state['desktop'] = {'file': path.name, 'sha256': digest(path),
                                    'pixels': list(screen.size), 'mode': screen.mode, 'format': 'PNG'}
            require(inside(frame, (0, 0, *screen.size)), 'Natural frameless Portal extends beyond the private screen')
            boundaries = (('window', frame), ('client', client))
            for role, rect in boundaries:
                a, b, c, d = rect
                # Exact whole native boundaries; no control crop, annotation, resize or repaint.
                with screen.crop((a, b, a + c, b + d)) as image:
                    path = self.artifacts / (key + '.' + role + '.png')
                    image.save(path)
                    if image.mode == 'RGB':
                        histogram = image.histogram()
                    else:
                        with image.convert('RGB') as rgb_image:
                            histogram = rgb_image.histogram()
                    rgb = [sum(i * count for i, count in enumerate(histogram[channel * 256:(channel + 1) * 256])) / (c * d)
                           for channel in range(3)]
                    state[role] = {'file': path.name, 'sha256': digest(path), 'rect': list(rect),
                                   'pixels': list(image.size), 'format': 'PNG', 'mode': image.mode,
                                   'averageRgb': rgb,
                                   'averageLuma': sum(a * b for a, b in zip(rgb, (.2126, .7152, .0722)))}
        save(self.artifacts / (key + '.state.json'), state)
        self.result['captures'].append(state)
        self.flush()
        return state

    def focused_state(self, key, name, order, checked):
        node = self.wait('keyboard focus ' + name, lambda: self.focus(name))
        require(node.enabled and _run('xdotool', 'getwindowfocus') == self.xid,
                'Accessible focus is not in the active shipping Portal')
        self.expected(order, checked)
        shown = sorted((n for n in self.nodes() if n.name.startswith('选择 ')), key=lambda n: n.rect[1])
        require([n.name[3:] for n in shown] == order, 'Visible row order differs from the store')
        shot = self.capture(key)
        require(inside(node.rect, shot['client']['rect']), 'Focused control is clipped outside the native client')
        return shot

    def admit(self, path, key, count):
        self.phase('drop-' + key)
        ready = self.start_file_source(path, key)
        self.drag_stage = key + '-drag-hover'
        transaction = self.drag_file(path, DROP)
        require(transaction['returned']['dropAction'] == 'copy', 'Target did not return native Qt CopyAction')
        self.find('内容操作 ' + path.name, action=True)
        def persisted():
            saved = self.store()
            return saved if len(saved[1]) == count and any(row['name'] == path.name for row in saved[1]) else None
        manifest, rows = self.wait('exact native drop stored once', persisted)
        row, = [row for row in rows if row['name'] == path.name]
        require(row['url'] == path.as_uri() and self.checked() == {path.name}, 'Dropped URI or actual selection differs')
        blob = row.get('blob', '')
        require(blob and Path(blob).name == blob, 'Drop did not retain an owned original')
        owned = manifest.parent / 'originals' / blob
        require(digest(owned) == digest(path) and owned.stat().st_size == path.stat().st_size,
                'Stored original differs from the independent offered bytes')
        self.result['drops'].append({'source': ready, 'transaction': transaction, 'item': row,
                                     'sourcePin': pin(path), 'ownedOriginal': pin(owned), 'checkedIds': [row['id']]})
        self.flush()
        return row

    def remove_dialog(self, count):
        self.key('Delete')
        self.find(f'移除 {count} 项暂存记录？')
        self.wait('safe default Cancel', lambda: self.focus('取消'))
        require(self.focus('取消').enabled and not self.focus('确认移除'), 'Destructive modal default is not Cancel')

    def run(self, samples):
        self.phase('launch')
        self.launch()
        self.expected([], [])
        empty = self.capture('01-natural-empty')
        self.result['emptyCapture'] = empty['client']
        value = ConfigParser()
        preference = self.home / PREFERENCE
        value.read(preference, encoding='utf-8')
        require(value.get('ChatAppearance', 'scheme') == self.args.theme, 'Private official scheme preference was not preserved', 'theme')
        self.result['appearance'] = {'file': str(preference), 'pin': pin(preference),
                                     'section': 'ChatAppearance', 'key': 'scheme', 'value': self.args.theme,
                                     'observedEmptyClientLuma': empty['client']['averageLuma'],
                                     'nativeDecoration': 'Managed manual frameless Portal with measured zero WM extents; private Openbox.'}
        luma = empty['client']['averageLuma']
        require(luma > 128 if self.args.theme == 'light' else luma < 128,
                'Visible empty Portal does not show the requested light/dark palette', 'theme')
        self.admit(samples['image'], '02-image', 1)
        self.capture('03-image-stored', desktop=True)
        self.stop(self.drag_source)
        self.drag_source = None
        self.admit(samples['file'], '04-file', 2)
        self.stop(self.drag_source)
        self.drag_source = None
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        note = 'P1 portal note'
        text = samples['text'].read_text(encoding='utf-8')
        self.stage_text(text, note)
        order = [note, samples['file'].name, samples['image'].name]
        manifest, rows = self.expected(order, [note])
        require({row['kind'] for row in rows} == {'text', 'file', 'image'}, 'Three distinct native content types were not retained')
        require(rows[0]['text'] == text, 'Manual text lost bytes or whitespace')
        self.result['ids'] = {row['name']: row['id'] for row in rows}
        self.capture('05-populated-types')
        target = self.find('选择 ' + samples['file'].name, action=True)
        x, y, w, h = target.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2)
        self.capture('06-hover-row', extra={'hoverTarget': node_record(target)})
        _run('xdotool', 'mousemove', 1, 1)
        self.tab_to('选择 ' + note)
        self.key('space')
        self.key('Down')
        selected = samples['file'].name
        self.wait('file row reached with Down', lambda: self.focus('选择 ' + selected))
        self.key('space')
        self.focused_state('07-selected-focused-row', '选择 ' + selected, order, [selected])
        self.click('内容操作 ' + selected)
        self.wait('native row menu item', lambda: self.menu_item('查看文件信息'), category='missing-target')
        self.capture('08-open-row-menu', desktop=True)
        self.key('Escape')
        self.wait('row menu dismissed', lambda: not self.menu_item('查看文件信息'))
        _run('xdotool', 'mousemove', 1, 1)
        self.tab_to('选择 ' + selected)
        self.key('alt+Down')
        self.focused_state('09-keyboard-reorder-down', '选择 ' + selected,
                           [order[0], order[2], order[1]], [selected])
        self.key('alt+Up')
        before = self.focused_state('10-keyboard-reorder-back', '选择 ' + selected, order, [selected])
        self.remove_dialog(1)
        self.capture('11-cancel-default-modal', desktop=True)
        self.key('Escape')
        self.absent('确认移除')
        after = self.focused_state('12-cancel-restores-original', '选择 ' + selected, order, [selected])
        require(after['store']['sha256'] == before['store']['sha256'], 'Cancel changed the original persisted manifest')
        self.remove_dialog(1)
        self.tab_to('确认移除', limit=5)
        self.capture('13-confirm-modal', desktop=True, extra={'safeInitialFocus': '取消'})
        self.key('space')
        self.absent('确认移除')
        survivor = samples['image'].name
        self.focused_state('14-next-survivor', '选择 ' + survivor, [note, survivor], [])
        self.key('ctrl+a')
        self.expected([note, survivor], [note, survivor])
        self.remove_dialog(2)
        self.tab_to('确认移除', limit=5)
        self.capture('15-clear-all-confirm-modal', desktop=True, extra={'safeInitialFocus': '取消'})
        self.key('space')
        self.absent('确认移除')
        self.focused_state('16-clear-all-usable-add', '添加文本', [], [])
        self.key('space')
        self.wait('editor focus after empty Add', lambda: self.focus('待暂存文本'))
        typed = 'Keyboard remains usable'
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', typed)
        self.wait('physically typed editor contents', lambda: any(n.name == '待暂存文本' and n.text == typed for n in self.nodes()))
        self.capture('17-add-editor-keyboard', desktop=True)
        self.click('取消')
        self.absent('待暂存文本')
        self.expected([], [])
        for key, path in samples.items():
            require(digest(path) == self.inputs['samples'][key]['sha256'], 'Original sample changed: ' + key, 'pin')
        require(digest(Path('/proc') / str(self.main.pid) / 'exe') == self.inputs['app']['sha256'], 'Running app changed', 'pin')
        self.result['status'] = 'functional-witness-complete'
        self.result['stage'] = 'complete'
        self.flush()


def start_service(stack, result, root, name, argv, *, pipe=False):
    log = stack.enter_context((root / (name + '.log')).open('xb'))
    child = sp.Popen(argv, stdout=sp.PIPE if pipe else log, stderr=log)
    row = {'name': name, 'pid': child.pid, 'argv': argv}
    result['services'].append(row)
    def finish():
        stop(child)
        row['exitCode'] = child.returncode
        if child.stdout:
            child.stdout.close()
    stack.callback(finish)
    return child


def boot_private(stack, args, result):
    root = args.worker
    # Short socket aliases exist only in this namespace; their backing is profile/<run>/tmp.
    for key, basename in (('DBUS_SESSION_BUS_ADDRESS', 'session-bus'), ('AT_SPI_BUS_ADDRESS', 'a11y-bus')):
        address = 'unix:path=/tmp/' + basename
        bus = start_service(stack, result, args.artifacts, basename,
                            ['dbus-daemon', '--session', '--nofork', '--nopidfile',
                             '--address=' + address, '--print-address=1'], pipe=True)
        actual = line(bus.stdout.fileno(), 5)
        require(actual.startswith(address + ','), 'Unexpected private bus address', 'isolation')
        os.environ[key] = actual
    auth = root / 'Xauthority'
    def field(data):
        return struct.pack('!H', len(data)) + data
    auth.write_bytes(struct.pack('!H', 65535) + field(b'') + field(b'') +
                     field(b'MIT-MAGIC-COOKIE-1') + field(secrets.token_bytes(16)))
    auth.chmod(0o600)
    scale = args.dpi / 96
    dimensions = f'{math.ceil(1920 * scale)}x{math.ceil(1200 * scale)}x24'
    server = start_service(stack, result, args.artifacts, 'xvfb',
                           ['Xvfb', '-displayfd', '1', '-auth', str(auth), '-nolisten', 'tcp',
                            '-screen', '0', dimensions, '-dpi', str(args.dpi), '-noreset', '-nolock'], pipe=True)
    number = line(server.stdout.fileno(), 12)
    require(number.isdecimal(), 'Private Xvfb did not allocate a display', 'isolation')
    os.environ.update(DISPLAY=':' + number, XAUTHORITY=str(auth), GXDE_ATTACHMENT_XVFB_PID=str(server.pid))
    _private_environment(root)
    _run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
    wm = start_service(stack, result, args.artifacts, 'openbox', ['openbox', '--sm-disable'])
    deadline = time.monotonic() + 5
    while 'window id #' not in _run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'):
        require(wm.poll() is None and time.monotonic() < deadline, 'Private WM did not start', 'isolation')
        time.sleep(.05)
    display_info = _run('xdpyinfo')
    (args.artifacts / 'xdpyinfo.txt').write_text(display_info)
    result['display'] = {'name': os.environ['DISPLAY'], 'xvfbPid': server.pid,
                         'requestedDpi': args.dpi, 'highDpi': args.dpi > 96,
                         'serverDpi': re.findall(r'resolution:\s*(\d+x\d+) dots per inch', display_info),
                         'qtScaleFactor': os.environ['QT_SCALE_FACTOR'], 'qtFontDpi': os.environ['QT_FONT_DPI']}
    result['environment'] = dict(os.environ)


def worker(args):
    result = {'status': 'failed', 'stage': 'isolation', 'theme': args.theme, 'scope': STYLE_SCOPE,
              'processes': [], 'services': [], 'captures': [], 'drops': [], 'keys': []}
    ui = None
    try:
        lane = Path(os.environ['M9_LANE']).resolve(strict=True)
        home = Path(os.environ['M9_TEST_HOME']).resolve(strict=True)
        require(Path.cwd() == args.worker and args.worker.is_relative_to(lane / 'profile'), 'Private worker path mismatch', 'isolation')
        require(Path(os.environ['HOME']) == home and Path(os.environ['DSH_HOME']) == lane / 'profile/dsh', 'Profile environment mismatch', 'isolation')
        for namespace in ('net', 'pid', 'mnt'):
            current = os.readlink('/proc/self/ns/' + namespace)
            require(current != os.environ['P1_OUTER_' + namespace.upper()], 'Inherited host namespace: ' + namespace, 'isolation')
            result[namespace + 'Namespace'] = current
        interfaces = {row.split(':')[0].strip() for row in Path('/proc/net/dev').read_text().splitlines() if ':' in row}
        require(interfaces == {'lo'}, 'Unexpected private network interfaces', 'isolation')
        (args.artifacts / 'mountinfo.txt').write_text(Path('/proc/self/mountinfo').read_text())
        inputs = json.loads((args.artifacts.parent / 'inputs.json').read_text())
        for key in ('app', 'source'):
            require(digest(getattr(args, key)) == inputs[key]['sha256'], 'Changed pinned ELF: ' + key, 'pin')
        for item in [inputs['driver'], *inputs['sharedDrivers']]:
            require(digest(Path(item['path'])) == item['sha256'], 'Changed pinned driver: ' + item['path'], 'pin')
        samples = {key: Path(value['path']) for key, value in inputs['samples'].items()}
        for key, path in samples.items():
            require(digest(path) == inputs['samples'][key]['sha256'], 'Changed pinned sample: ' + key, 'pin')
        result['inputs'] = inputs
        result['networkBefore'] = network_snapshot()
        with ExitStack() as stack:
            boot_private(stack, args, result)
            version = sp.run([args.app, '--version'], cwd=args.worker, env=os.environ,
                             stdout=sp.PIPE, stderr=sp.PIPE, timeout=8)
            (args.artifacts / 'version.stdout').write_bytes(version.stdout)
            (args.artifacts / 'version.stderr').write_bytes(version.stderr)
            result['version'] = {'argv': [str(args.app), '--version'], 'exitCode': version.returncode,
                                 'stdout': version.stdout.decode('utf-8', errors='replace'),
                                 'appSha256': inputs['app']['sha256']}
            require(version.returncode == 0 and version.stdout.strip(), 'Shipping --version did not succeed')
            ui = Witness(args, args.worker, result, inputs)
            try:
                ui.run(samples)
            except Exception:
                # A missing title/control must still leave the unmodified private screen.
                try:
                    from PIL import ImageGrab
                    raw_path = args.artifacts / 'failure.raw-desktop.png'
                    with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
                        screen.save(raw_path)
                        result['rawFailureScreen'] = {'file': raw_path.name, 'sha256': digest(raw_path),
                                                      'pixels': list(screen.size), 'mode': screen.mode}
                except Exception as raw_error:
                    result['rawFailureCaptureError'] = failure(raw_error)
                if ui.main is not None and ui.main.poll() is None and getattr(ui, 'xid', None):
                    failed_stage = result['stage']
                    try:
                        ui.capture('failure', desktop=True, extra={'failedStage': failed_stage})
                    except Exception as capture_error:
                        result['failureCaptureError'] = failure(capture_error)
                    result['stage'] = failed_stage
                raise
            finally:
                ui.close()
            result['networkAfter'] = network_snapshot()
            require(result['networkBefore']['dev'] == result['networkAfter']['dev'],
                    'Scenario unexpectedly generated private IP traffic', 'isolation')
    except Exception as error:
        result.update(status='failed', failure=failure(error))
        return result['failure']['exitCode']
    finally:
        save(args.artifacts / 'result.json', result)
    return 0


def make_samples(directory):
    from PIL import Image, PngImagePlugin
    directory.mkdir(mode=0o700)
    image = directory / 'p1-color-blocks.png'
    with Image.new('RGB', (192, 128), (235, 241, 246)) as pixels:
        for color, box in [((42, 126, 184), (16, 16, 88, 60)), ((40, 145, 98), (104, 16, 176, 60)),
                           ((204, 132, 40), (16, 76, 88, 112)), ((136, 82, 154), (104, 76, 176, 112))]:
            pixels.paste(color, box)
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text('Description', 'Self-made P1 Portal color-block specimen; no third-party artwork.')
        pixels.save(image, pnginfo=metadata, dpi=(96, 96))
    opaque = directory / 'p1-benign-data.bin'
    opaque.write_bytes(b'P1 Portal non-executable benign sample\n\x00' + bytes(range(256)))
    text = directory / 'p1-note.txt'
    text.write_bytes('P1 portal note\n仅在本机暂存；保留原文与末尾空格。  '.encode('utf-8'))
    samples = {key: pin(path) for key, path in [('image', image), ('file', opaque), ('text', text)]}
    with Image.open(image) as picture:
        samples['image']['picture'] = {'pixels': list(picture.size), 'mode': picture.mode,
                                        'format': picture.format, 'metadata': picture.info}
    return samples


def private_environment(lane, home, dpi):
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(home), 'USERPROFILE': str(home),
           'M9_LANE': str(lane), 'M9_TEST_HOME': str(home), 'DSH_HOME': str(lane / 'profile/dsh'),
           'TMPDIR': '/tmp', 'XDG_RUNTIME_DIR': '/tmp/r', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software',
           'QT_SCALE_FACTOR': str(dpi / 96), 'QT_FONT_DPI': '96',
           'QT_SCALE_FACTOR_ROUNDING_POLICY': 'PassThrough', 'QT_AUTO_SCREEN_SCALE_FACTOR': '0',
           'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
           'QT_LOGGING_RULES': 'qt.qpa.screen=true', 'GTK_USE_PORTAL': '0',
           'PYTHONDONTWRITEBYTECODE': '1', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/tmp/no-system-bus'}
    for key, name in [('XDG_DATA_HOME', 'data'), ('XDG_CONFIG_HOME', 'config'),
                      ('XDG_CACHE_HOME', 'cache'), ('XDG_STATE_HOME', 'state')]:
        env[key] = str(home / name)
    for namespace in ('net', 'pid', 'mnt'):
        env['P1_OUTER_' + namespace.upper()] = os.readlink('/proc/self/ns/' + namespace)
    return env


def launch_theme(args, theme, lane, home, out):
    artifacts = out / theme
    artifacts.mkdir(mode=0o700)
    root = Path(tempfile.mkdtemp(prefix='p1-portal-' + theme + '-', dir=lane / 'profile'))
    for name in ('home', 'dsh', 'tmp', 'tmp/r', 'tmp/.X11-unix',
                 'home/data', 'home/config', 'home/cache', 'home/state', 'home/config/GXDE'):
        (root / name).mkdir(mode=0o700)
    (root / 'tmp/.X11-unix').chmod(0o1777)
    # This is the official persisted setting, confined to a new profile before app startup.
    preference = root / 'home' / PREFERENCE
    preference.write_text('[ChatAppearance]\nscheme=' + theme + '\nuseBackdrop=false\nreduceMotion=true\n', encoding='utf-8')
    env = private_environment(lane, home, args.dpi)
    command = ['unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private',
               '--pid', '--fork', '--mount-proc', '--kill-child=KILL', 'sh', '-ec',
               'ip link set lo up; mount --bind "$1/home" "$HOME"; '
               'mount --bind "$1/dsh" "$DSH_HOME"; mount --bind "$1/tmp" /tmp; '
               'chmod 1777 /tmp/.X11-unix; shift; exec "$@"',
               'p1-portal-private', str(root), sys.executable, '-B', str(Path(__file__).resolve()),
               '--worker', str(root), '--app', str(args.app), '--source', str(args.source),
               '--artifacts', str(artifacts), '--theme', theme, '--dpi', str(args.dpi)]
    launch = {'theme': theme, 'command': command, 'environment': env, 'cwd': str(root),
              'retainedProfile': str(root), 'runtimeSocketBacking': str(root / 'tmp/r'),
              'originalHomeMountTarget': str(home), 'appearanceSeed': pin(preference),
              'scope': STYLE_SCOPE}
    save(artifacts / 'launch.json', launch)
    with (artifacts / 'worker.log').open('xb') as log:
        process = sp.Popen(command, cwd=root, env=env, stdin=sp.DEVNULL,
                           stdout=log, stderr=sp.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=180)
        except sp.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=3)
            except sp.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=3)
            code = EXIT_CODES['timeout']
    (artifacts / 'worker.exit').write_text(str(process.returncode) + '\n')
    path = artifacts / 'result.json'
    if path.exists():
        result = json.loads(path.read_text())
    else:
        category = 'timeout' if code == EXIT_CODES['timeout'] else 'isolation'
        code = EXIT_CODES[category]
        result = {'status': 'failed', 'stage': 'launcher',
                  'failure': {'category': category, 'exitCode': code,
                              'message': 'Worker did not produce a result; see retained worker.log'}}
        save(path, result)
    launch.update(exitCode=code, processExitCode=process.returncode)
    save(artifacts / 'launch.json', launch)
    return {'theme': theme, 'exitCode': code, 'result': str(path), 'retainedProfile': str(root),
            'status': result['status'] if code == 0 else 'failed',
            'failure': result.get('failure'), 'emptyCapture': result.get('emptyCapture'),
            'appSha256': result.get('inputs', {}).get('app', {}).get('sha256')}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('app', 'source', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--theme', choices=('light', 'dark'), help='Default: separate light AND dark private profiles')
    parser.add_argument('--dpi', type=int, default=144, help='X server DPI and explicit Qt scale relative to 96 (default: 144)')
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    summary = None
    out = None
    try:
        args.app = args.app.resolve(strict=True)
        args.source = args.source.resolve(strict=True)
        args.artifacts = args.artifacts.resolve()
        require(96 <= args.dpi <= 240, '--dpi must be between 96 and 240', 'input')
        if args.worker:
            args.worker = args.worker.resolve(strict=True)
            require(args.theme is not None, 'Worker needs an explicit theme', 'input')
            return worker(args)
        lane = Path(os.environ['M9_LANE']).resolve(strict=True)
        home = Path(os.environ['M9_TEST_HOME']).resolve()
        require(home.is_relative_to(lane / 'profile') and home != lane / 'profile', 'M9_TEST_HOME must be below M9_LANE/profile', 'input')
        require(args.artifacts.is_relative_to(lane / 'evidence'), '--artifacts must be under M9_LANE/evidence', 'input')
        require(not home.is_relative_to(lane / 'profile/dsh') and not (lane / 'profile/dsh').is_relative_to(home), 'Home and DSH mount targets must be disjoint', 'input')
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        (lane / 'profile/dsh').mkdir(parents=True, exist_ok=True, mode=0o700)
        args.artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
        out = Path(tempfile.mkdtemp(prefix='p1-portal-', dir=args.artifacts))
        summary = {'status': 'failed', 'scope': STYLE_SCOPE, 'themes': [],
                   'requestedDpi': args.dpi, 'highDpi': args.dpi > 96, 'artifacts': str(out)}
        save(out / 'summary.json', summary)
        dependencies = ('unshare', 'ip', 'mount', 'Xvfb', 'openbox', 'dbus-daemon', 'xdotool', 'xprop', 'xwininfo', 'xdpyinfo')
        require(all(shutil.which(name, path='/usr/bin:/bin') for name in dependencies),
                'Missing dependency: ' + ', '.join(name for name in dependencies if not shutil.which(name, path='/usr/bin:/bin')), 'input')
        inputs = {'app': pin(args.app, elf=True), 'source': pin(args.source, elf=True),
                  'driver': pin(Path(__file__)),
                  'sharedDrivers': [pin(TESTS / 'attachments' / name) for name in
                                    ('desktop.py', 'native_portal.py', 'portal_factory.py', 'portal_links.py', 'verify.py')],
                  'samples': make_samples(out / 'samples'),
                  'interactionReference': '5626c402bb773b6afdaef0300ed5af5d18dfcc1a (design only; old entry is never run)'}
        save(out / 'inputs.json', inputs)
        for theme in (args.theme,) if args.theme else ('light', 'dark'):
            summary['themes'].append(launch_theme(args, theme, lane, home, out))
            save(out / 'summary.json', summary)
        code = next((row['exitCode'] for row in summary['themes'] if row['exitCode']), 0)
        require(digest(args.app) == inputs['app']['sha256'] and digest(args.source) == inputs['source']['sha256'],
                'A pinned ELF changed during collection', 'pin')
        if code == 0 and len(summary['themes']) == 2:
            light, dark = summary['themes']
            require(light['appSha256'] == dark['appSha256'] == inputs['app']['sha256'], 'Themes used different running ELFs', 'pin')
            first, second = light['emptyCapture'], dark['emptyCapture']
            require(first['sha256'] != second['sha256'] and first['averageLuma'] > second['averageLuma'] + 40,
                    'The two official theme preferences did not produce distinctly light/dark Portal clients', 'theme')
            summary['twoThemeObservation'] = {'commonElfSha256': inputs['app']['sha256'],
                                             'lightLuma': first['averageLuma'], 'darkLuma': second['averageLuma'],
                                             'meaning': 'Runtime color-scheme distinction only, not style/readability/equivalence approval.'}
        summary.update(status='functional-witness-complete' if code == 0 else 'failed', exitCode=code)
        return code if 0 <= code <= 255 else EXIT_CODES['driver']
    except Exception as error:
        info = failure(error)
        if summary is not None:
            summary.update(status='failed', exitCode=info['exitCode'], failure=info)
        else:
            print(json.dumps(info, ensure_ascii=False), file=sys.stderr)
        return info['exitCode']
    finally:
        if summary is not None:
            save(out / 'summary.json', summary)
            print(str(out / 'summary.json'), flush=True)


if __name__ == '__main__':
    sys.exit(main())
