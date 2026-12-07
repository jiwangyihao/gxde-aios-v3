#!/usr/bin/env python3
"""Private physical-input witness; never calls panel actions or edits Qt state."""
from contextlib import ExitStack
import ctypes as C
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import time
import traceback
from urllib.parse import parse_qs, urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as seat
from attachments.desktop import _CHECKED, _Desktop, _run
from balance_observation import (
    _ACCESSIBLE, _PROPERTIES, _ancestry_current, _scan, _window_current,
    capture_window_baseline, find_opened_window,
)

APP = Path('/app/desktop')
RECEIPTS = Path('/receipts')
FOCUSED, FOCUSABLE, ENABLED, SENSITIVE = (1 << n for n in (12, 11, 8, 24))
SCROLL_NAMES = {'Extension panel content', '扩展面板内容'}
CONTROLS = {'Close': 'close', '关闭': 'close', 'Refresh extension': 'reload',
            '刷新扩展': 'reload', 'Copy summary': 'copy', '复制统计': 'copy'}
ROWS = tuple(f'row-{n:02}' for n in range(1, 34)) + ('row-inserted',)
USAGE_LABELS = tuple(f'reading-usage-{n:02}' for n in range(1, 9))
FIELDS = {'revision', 'readingPosts', 'usagePosts', 'actions', 'usageUpdates'}
UNSAFE = re.compile(r'https?://|\bBearer\s|authorization|credential|api[-_ ]?key|launchUrl|\btoken\s*[:=]', re.I)


class _XImage(C.Structure):
    # Public Xlib image prefix; the remaining function table stays owned by Xlib.
    _fields_ = [('width', C.c_int), ('height', C.c_int), ('xoffset', C.c_int), ('format', C.c_int),
                ('data', C.c_void_p), ('byte_order', C.c_int), ('bitmap_unit', C.c_int),
                ('bitmap_bit_order', C.c_int), ('bitmap_pad', C.c_int), ('depth', C.c_int),
                ('bytes_per_line', C.c_int), ('bits_per_pixel', C.c_int),
                ('red_mask', C.c_ulong), ('green_mask', C.c_ulong), ('blue_mask', C.c_ulong)]


_X11 = C.CDLL('libX11.so.6')


def _xbind(name, result, *args):
    function = getattr(_X11, name)
    function.restype, function.argtypes = result, list(args)


_xbind('XOpenDisplay', C.c_void_p, C.c_char_p)
_xbind('XCloseDisplay', C.c_int, C.c_void_p)
_xbind('XGetGeometry', C.c_int, C.c_void_p, C.c_ulong, C.POINTER(C.c_ulong),
       C.POINTER(C.c_int), C.POINTER(C.c_int), C.POINTER(C.c_uint), C.POINTER(C.c_uint),
       C.POINTER(C.c_uint), C.POINTER(C.c_uint))
_xbind('XTranslateCoordinates', C.c_int, C.c_void_p, C.c_ulong, C.c_ulong, C.c_int, C.c_int,
       C.POINTER(C.c_int), C.POINTER(C.c_int), C.POINTER(C.c_ulong))
_xbind('XGetImage', C.POINTER(_XImage), C.c_void_p, C.c_ulong, C.c_int, C.c_int,
       C.c_uint, C.c_uint, C.c_ulong, C.c_int)
_xbind('XDestroyImage', C.c_int, C.POINTER(_XImage))


def _panel_pixels(xid, viewport, expected_window):
    """Read only this client window's viewport, never root/display pixels."""
    from PIL import Image
    display = _X11.XOpenDisplay(None)
    require(display, 'capture-private-display')
    image = None
    try:
        root, child = C.c_ulong(), C.c_ulong()
        parent_x, parent_y, origin_x, origin_y = (C.c_int() for _ in range(4))
        width, height, border, depth = (C.c_uint() for _ in range(4))
        require(_X11.XGetGeometry(display, int(xid), C.byref(root), C.byref(parent_x), C.byref(parent_y),
                                 C.byref(width), C.byref(height), C.byref(border), C.byref(depth)),
                'capture-window-geometry')
        require(_X11.XTranslateCoordinates(display, int(xid), root.value, 0, 0,
                                          C.byref(origin_x), C.byref(origin_y), C.byref(child)),
                'capture-window-origin')
        actual_window = (origin_x.value, origin_y.value, width.value, height.value)
        require(same_rect(actual_window, expected_window, tolerance=0), 'capture-window-bounds-match')
        x, y, crop_width, crop_height = viewport
        x, y = x - origin_x.value, y - origin_y.value
        require(0 <= x < x + crop_width <= width.value and 0 <= y < y + crop_height <= height.value,
                'capture-viewport-in-client')
        # XGetImage's drawable is the verified panel XID, and its request is already
        # cropped. No full-window or root image is acquired, even temporarily.
        image = _X11.XGetImage(display, int(xid), x, y, crop_width, crop_height, C.c_ulong(-1).value, 2)
        require(image, 'capture-viewport-image')
        pixels = image.contents
        require((pixels.width, pixels.height) == (crop_width, crop_height)
                and pixels.xoffset == 0 and pixels.format == 2 and pixels.data
                and pixels.depth in (24, 32) and pixels.bits_per_pixel == 32 and pixels.byte_order == 0
                and pixels.bytes_per_line == crop_width * 4
                and (pixels.red_mask, pixels.green_mask, pixels.blue_mask) == (0xff0000, 0xff00, 0xff),
                'capture-private-xvfb-pixel-format')
        buffer = (C.c_ubyte * (pixels.bytes_per_line * crop_height)).from_address(pixels.data)
        # Decode directly from the bounded XImage buffer; no intermediate display copy.
        shot = Image.frombytes('RGB', (crop_width, crop_height), buffer, 'raw', 'BGRX', pixels.bytes_per_line, 1)
        return shot, (x, y, crop_width, crop_height)
    finally:
        if image:
            _X11.XDestroyImage(image)
        _X11.XCloseDisplay(display)


def require(value, check):
    if not value:
        raise AssertionError(check)


def bounds(rect):
    x, y, width, height = rect
    return x, y, x + width, y + height


def intersects(rect, viewport):
    x, y, right, bottom = bounds(rect)
    vx, vy, vr, vb = bounds(viewport)
    return x < vr and right > vx and y < vb and bottom > vy


def action_names(access, ref, node):
    # Qt exports the Action interface even for some static labels. Only the
    # actions actually advertised by this accessible object are meaningful.
    if 'Action' not in node.interfaces:
        return []
    api = 'org.a11y.atspi.Action'
    count = int(access._call(*ref, _PROPERTIES, 'Get', api, 'NActions'))
    require(0 <= count <= 16, 'unexpected-accessible-action-count')
    return [str(access._call(*ref, api, 'GetName', access.dbus.Int32(i))).casefold() for i in range(count)]


def same_rect(first, second, tolerance=2):
    return len(first) == len(second) == 4 and all(abs(a - b) <= tolerance for a, b in zip(first, second))


def owned_windows(ui):
    found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid)],
                   text=True, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=3)
    require(found.returncode in (0, 1), 'owned-window-discovery')
    return set(found.stdout.split())


def active_owned(ui, xid):
    return (_run('xdotool', 'getactivewindow') == xid
            and _run('xdotool', 'getwindowpid', xid) == str(ui.main.pid))


def find_any(ui, names, role=None, *, action=False):
    def find():
        matches = [node for node in ui.accessibility.nodes(ui.main.pid, role=role)
                   if node.visible and node.name in names
                   and (not action or node.enabled and 'Action' in node.interfaces)]
        require(not (action or role in {'push button', 'menu item'}) or len(matches) <= 1,
                'ambiguous-native-control')
        return matches[0] if matches else None
    return ui.wait('allowlisted native control', find)


def physical_click(ui, node, xid):
    require(active_owned(ui, xid) and node.visible and node.enabled, 'physical-control-owner')
    x, y, width, height = node.rect
    _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)


def finish_host(child, run_id, timeout=12):
    # Closing the command pipe requests shutdown. A stock forceExit(0) skips
    # the child's post-await receipt; SIGTERM during timeout cleanup can also exit 0.
    timed_out = termination_requested = False
    try:
        tail, _ = child.communicate(timeout=timeout)
    except sp.TimeoutExpired as exc:
        timed_out = True
        tail = exc.output or b''
        if child.poll() is None:
            termination_requested = True
            seat.stop(child)
    finally:
        child.stdin.close()
        child.stdout.close()
    expected = json.dumps({'shutdownComplete': run_id}, separators=(',', ':')).encode('ascii') + b'\n'
    matched = run_id is not None and tail == expected
    return {'runId': run_id, 'completionMatched': matched, 'timedOut': timed_out,
            'terminationRequested': termination_requested, 'exitCode': child.returncode,
            'orderly': matched and not timed_out and not termination_requested and child.returncode == 0}


class Host:
    def __init__(self, stack, record):
        self.record = record
        self.run_id = None
        home = Path('/work/host')
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                   DSH_HOME=str(home / 'dsh'), DSH_AGENTS_HOME=str(home / 'agents'))
        for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
            env.pop(key, None)
        self.child = sp.Popen(['/runtime/node_modules/node/bin/node', '/tests/panel_reading/host.mjs'],
                              cwd=home, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                              stderr=sp.DEVNULL, bufsize=0)
        stack.callback(self.close)
        ready = json.loads(seat.bounded_line(self.child.stdout.fileno(), 40))
        require(set(ready) == {'ready', 'runId', 'launchUrl', 'sessionTitle'}
                and ready['ready'] is True and ready['sessionTitle'] == 'Panel reading'
                and isinstance(ready['runId'], str) and re.fullmatch(r'[0-9a-f]{32}', ready['runId']),
                'host-ready-contract')
        self.run_id = ready['runId']
        require(type(ready['launchUrl']) is str, 'launch-capability-type')
        url = urlsplit(ready['launchUrl'])
        require(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port
                and not url.username and not url.password, 'private-host-origin')
        self.launch_url = ready.pop('launchUrl')
        self.secrets = (self.launch_url, *(value for values in parse_qs(url.query).values()
                                         for value in values if len(value) >= 8))

    def command(self, op='observe'):
        require(op in {'observe', 'middle', 'end', 'remove', 'usage'}, 'private-command')
        require(self.child.poll() is None, 'host-live')
        self.child.stdin.write((op + '\n').encode('ascii'))
        self.child.stdin.flush()
        value = json.loads(seat.bounded_line(self.child.stdout.fileno(), 12))
        require(type(value) is dict and set(value) == FIELDS, 'host-reply-contract')
        require(all(type(value[key]) is int and value[key] >= 0 for key in FIELDS - {'actions'}), 'host-counters')
        require(type(value['actions']) is list and len(value['actions']) <= 64
                and all(type(item) is str and item in ROWS for item in value['actions']), 'host-action-items')
        return value

    def close(self):
        if 'hostShutdown' not in self.record:
            result = finish_host(self.child, self.run_id)
            self.record.update(hostShutdown=result, hostExit=result['exitCode'])
        return self.record['hostShutdown']['orderly']


@dataclass
class Sample:
    tree: object
    rows: dict
    controls: dict
    models: dict
    public: dict
    safe: bool


class Panel:
    def __init__(self, ui, host, main, titles, package, scope):
        self.ui, self.host, self.scope = ui, host, scope
        self.instances = {}
        self.package, self.titles = package, titles
        control = find_any(ui, titles, 'push button')
        before = capture_window_baseline(ui.accessibility, ui.main.pid)
        require(before is not None, 'accessible-window-baseline')
        prior_x = owned_windows(ui)
        physical_click(ui, control, main)
        self.window = ui.wait('new owned accessible panel',
                              lambda: find_opened_window(ui.accessibility, ui.main.pid, before))
        def new_active():
            active = _run('xdotool', 'getactivewindow')
            return active if owned_windows(ui) - prior_x == {active} and active_owned(ui, active) else None
        self.xid = ui.wait('one new visible native panel window', new_active)
        scope['ownerBoundNewWindow'] = True

    def key(self, name):
        require(active_owned(self.ui, self.xid)
                and _window_current(self.ui.accessibility, self.ui.main.pid, self.window), 'panel-input-scope')
        _run('xdotool', 'key', '--clearmodifiers', name)

    def sample(self):
        access, pid = self.ui.accessibility, self.ui.main.pid
        require(active_owned(self.ui, self.xid) and _window_current(access, pid, self.window), 'panel-observation-scope')
        tree = _scan(access, pid, self.window.ref)
        text, safe = {}, True
        for ref, node in tree.nodes.items():
            require(_ancestry_current(access, tree, ref), 'panel-observation-ancestry')
            name = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
            description = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description'))
            text[ref] = (name, description)
            if any(UNSAFE.search(value) or any(secret in value for secret in self.host.secrets)
                   for value in (name, description)):
                safe = False
        require(_window_current(access, pid, self.window) and active_owned(self.ui, self.xid), 'panel-observation-still-owned')
        viewports = [node.rect for ref, node in tree.nodes.items()
                     if text[ref][0] in SCROLL_NAMES and node.role != 'scroll bar'
                     and node.rect[2] > 100 and node.rect[3] > 100]
        self.scope['latestMetadata'] = {
            'bounds': tree.nodes[tree.root].rect, 'nodeCount': len(tree.nodes),
            'viewportCandidates': viewports,
            'scrollRects': [node.rect for node in tree.nodes.values()
                            if node.role in {'scroll pane', 'scroll bar'}],
        }
        require(len(viewports) == 1, 'native-panel-viewport')
        viewport = viewports[0]
        window_bounds = tree.nodes[tree.root].rect
        require(seat.inside(viewport, bounds(window_bounds)), 'viewport-in-owned-window')
        titles = any(name in self.titles for name, _ in text.values())
        attribution = any(name in {f'Extension · {self.package}', f'扩展 · {self.package}'}
                          for name, _ in text.values())
        public = {'bounds': window_bounds, 'viewport': viewport, 'nodeCount': len(tree.nodes),
                  'windowStates': tree.nodes[tree.root].states,
                  'titleMatched': titles, 'packageMatched': attribution, 'privacySafe': safe,
                  'rows': {}, 'models': {}, 'controls': {}, 'focus': [], 'scrollbars': []}
        rows, controls, models = {}, {}, {}
        def details(ref, body=True):
            node = tree.nodes[ref]
            if ref not in self.instances:
                self.instances[ref] = len(self.instances) + 1
            area = viewport if body else window_bounds
            actions = action_names(access, ref, node)
            return {'instance': self.instances[ref], 'rect': node.rect, 'states': node.states,
                    'visible': bool(node.visible and seat.inside(node.rect, bounds(area))),
                    'intersects': bool(node.visible and intersects(node.rect, area)),
                    'focused': bool(node.states & FOCUSED), 'role': node.role, 'actions': actions,
                    'operable': bool(node.states & ENABLED and node.states & SENSITIVE and
                                     any(a in ('press', 'click', 'toggle', 'activate') for a in actions))}
        for ref, node in tree.nodes.items():
            name, description = text[ref]
            item = description.removeprefix('Item ')
            if description.startswith('Item ') and item in ROWS and 'Action' in node.interfaces:
                require(item not in rows, 'duplicate-readable-item-identity')
                rows[item] = ref
                value = details(ref)
                expected = ('Shared title' if item in {'row-16', 'row-17'} else
                            'Inserted reading row' if item == 'row-inserted' else f'Reading row {item[-2:]}')
                value.update(titleMatched=name == expected, detailMatched=description == 'Item ' + item)
                public['rows'][item] = value
            control = CONTROLS.get(name)
            if control and node.role == 'push button' and 'Action' in node.interfaces:
                require(control not in controls, 'duplicate-panel-control')
                controls[control] = ref
                public['controls'][control] = details(ref, body=control != 'close')
            match = re.fullmatch(r'(reading-usage-0[1-8])\s*·\s*([0-9]+(?:\.[0-9]+)?[kM]?)', name)
            if match:
                label, reading = match.groups()
                require(label not in models, 'duplicate-model-readout')
                models[label] = ref
                public['models'][label] = dict(details(ref), reading=reading)
            if node.role == 'scroll bar':
                bar = details(ref)
                if 'Value' in node.interfaces:
                    values = {}
                    for prop in ('MinimumValue', 'MaximumValue', 'CurrentValue'):
                        value = float(access._call(*ref, _PROPERTIES, 'Get', 'org.a11y.atspi.Value', prop))
                        require(math.isfinite(value), 'finite-scroll-reading')
                        values[prop] = value
                    bar['values'] = values
                public['scrollbars'].append(bar)
        row_refs = {ref: item for item, ref in rows.items()}
        control_refs = {ref: name for name, ref in controls.items()}
        for ref, node in tree.nodes.items():
            if ref == tree.root or not node.states & FOCUSED:
                continue
            kind = ('row' if ref in row_refs else 'control' if ref in control_refs else
                    'scroll' if text[ref][0] in SCROLL_NAMES else 'other')
            entry = dict(details(ref, body=control_refs.get(ref) != 'close'), kind=kind)
            if kind == 'row':
                entry['item'] = row_refs[ref]
            elif kind == 'control':
                entry['control'] = control_refs[ref]
            elif kind == 'scroll':
                entry['operable'] = bool(node.states & ENABLED and node.states & SENSITIVE and node.states & FOCUSABLE)
            public['focus'].append(entry)
        return Sample(tree, rows, controls, models, public, safe)

    def observe(self, name):
        sample = self.sample()
        self.scope['observations'][name] = {'panel': sample.public, 'host': self.host.command()}
        return sample

    def wait(self, name, predicate):
        # The final unsuccessful sample remains a distinct raw state in the receipt.
        return self.ui.wait(name, lambda: (sample if predicate(sample) else None)
                            if (sample := self.observe(name)) else None)

    @staticmethod
    def keyboard_target(node):
        # Tab focus is observed here; activation is witnessed by Return and the Host receipt.
        return bool(node and node['focused'] and node['visible'] and
                    node['states'] & ENABLED and node['states'] & SENSITIVE)

    def tab_to(self, kind, identity):
        for _ in range(72):
            sample = self.sample()
            group = sample.public['rows' if kind == 'row' else 'controls']
            node = group.get(identity)
            if self.keyboard_target(node):
                return sample
            self.key('Tab')
        self.scope['observations']['navigationFailure'] = {'panel': self.sample().public,
                                                           'host': self.host.command()}
        raise AssertionError('physical-tab-target')

    def middle(self):
        self.tab_to('row', 'row-16')
        for _ in range(14):
            sample = self.sample()
            target = sample.public['rows']['row-16']
            viewport = sample.public['viewport']
            center = target['rect'][1] + target['rect'][3] / 2
            desired = viewport[1] + viewport[3] / 2
            if target['visible'] and abs(center - desired) <= viewport[3] * .15:
                return sample
            require(active_owned(self.ui, self.xid), 'wheel-owner')
            x, y, width, height = viewport
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 5 if center > desired else 4)
            time.sleep(.06)
        raise AssertionError('physical-middle-position')

    def capture(self, sample, filename):
        require(sample.safe and sample.public['titleMatched'] and sample.public['packageMatched'], 'safe-panel-capture')
        require(active_owned(self.ui, self.xid) and _window_current(self.ui.accessibility, self.ui.main.pid, self.window),
                'capture-owned-panel')
        area = bounds(sample.public['viewport'])
        require(0 <= area[0] < area[2] <= self.ui.screen[0]
                and 0 <= area[1] < area[3] <= self.ui.screen[1], 'cropped-screen-bounds')
        shot, window_rect = _panel_pixels(self.xid, sample.public['viewport'], sample.public['bounds'])
        with shot:
            require(active_owned(self.ui, self.xid)
                    and _window_current(self.ui.accessibility, self.ui.main.pid, self.window), 'capture-still-owned-panel')
            shot.save(RECEIPTS / filename)
        self.scope.setdefault('screenshots', []).append({
            'path': filename, 'rect': sample.public['viewport'], 'windowRelativeRect': window_rect,
            'method': 'XGetImage verified panel XID; viewport-only request and buffer',
        })

    def close(self):
        self.key('Escape')
        self.ui.wait('owned panel closed', lambda: not _window_current(self.ui.accessibility, self.ui.main.pid, self.window))


def check(scope, name, value):
    scope['checks'][name] = bool(value)


def no_invokes(before, after):
    return all(after[key] == before[key] for key in ('readingPosts', 'usagePosts', 'actions'))


def focused(sample, item):
    row = sample.public['rows'].get(item)
    return Panel.keyboard_target(row) and row['titleMatched'] and row['detailMatched']


def quiet(panel, name):
    # Let the real queued UI update/action dispatch finish, with no intervening input.
    end = time.monotonic() + .65
    while time.monotonic() < end:
        panel.observe(name)
        time.sleep(.08)
    return panel.observe(name)


def explicit(panel, scope, identity, counter, name):
    before = panel.host.command()
    panel.key('Return')
    expected = before[counter] + 1
    def received():
        value = panel.host.command()
        scope[name] = value
        return value if value[counter] >= expected else None
    panel.ui.wait('bounded explicit activation', received, timeout=8)
    quiet(panel, name + 'Settled')
    after = scope['observations'][name + 'Settled']['host']
    scope[name] = after
    expected_actions = before['actions'] + ([identity] if counter == 'readingPosts' else [])
    check(scope, name + 'ExactlyOnce', after[counter] == expected and after['actions'] == expected_actions
          and after['usagePosts' if counter == 'readingPosts' else 'readingPosts']
          == before['usagePosts' if counter == 'readingPosts' else 'readingPosts'])


def enable_panels(ui, main, record):
    physical_click(ui, find_any(ui, {'Desktop menu', '桌面菜单'}, 'push button'), main)
    physical_click(ui, find_any(ui, {'Extensions', '扩展'}, 'menu item'), main)
    find_any(ui, {'Community extensions', '社区扩展'})
    settings = _run('xdotool', 'getactivewindow')
    require(settings != main and active_owned(ui, settings), 'owned-settings-window')
    record['nativeEnablement'] = {}
    for key, titles in (('reading', {'Reading list'}), ('usage', {'Usage', '用量'})):
        def toggle():
            items = [node for node in ui.accessibility.nodes(ui.main.pid, role='check box')
                     if node.name in titles and node.enabled]
            require(len(items) <= 1, 'ambiguous-native-switch')
            return items[0] if items else None
        ui.wait('native extension switch', toggle)
        for _ in range(96):
            require(active_owned(ui, settings), 'native-settings-input-owner')
            node = toggle()
            if node and node.states & FOCUSED:
                initially = bool(node.states & _CHECKED)
                if not initially:
                    ui.key('space')
                ui.wait('native extension enabled', lambda: (current := toggle()) and current.states & _CHECKED)
                record['nativeEnablement'][key] = {'initiallyEnabled': initially, 'enabled': True,
                                                    'physicalKeyboard': True, 'rect': node.rect}
                break
            ui.key('Tab')
        else:
            raise AssertionError('native-switch-keyboard-reachable')
    ui.key('Escape')
    ui.wait('settings closed', lambda: active_owned(ui, main))


def reading(panel, scope):
    scope['stage'] = 'initial-middle'
    panel.wait('initialDocument', lambda s: len(s.rows) == 32 and s.public['titleMatched'] and s.public['packageMatched'])
    panel.middle()
    before = panel.observe('beforeMiddle')
    twins = [before.public['rows'][item] for item in ('row-16', 'row-17')]
    check(scope, 'initialMiddleRow16', focused(before, 'row-16')
          and not before.public['rows']['row-01']['intersects'] and not before.public['rows']['row-32']['intersects'])
    check(scope, 'duplicateTitlesDistinctDetails', all(row['titleMatched'] and row['detailMatched'] and row['visible'] for row in twins)
          and before.rows['row-16'] != before.rows['row-17'])
    initial = scope['observations']['beforeMiddle']['host']
    check(scope, 'initialNoInvokes', initial == {'revision': 0, 'readingPosts': 0, 'usagePosts': 0, 'actions': [], 'usageUpdates': 0})
    panel.capture(before, 'reading-before-middle.png')
    scope['stage'] = 'passive-middle-insertion'
    scope['updates']['middle'] = panel.host.command('middle')
    panel.wait('middleArrived', lambda s: 'row-inserted' in s.rows and len(s.rows) == 33)
    after = quiet(panel, 'afterMiddle')
    check(scope, 'middleRevision', scope['updates']['middle']['revision'] == 1)
    check(scope, 'insertedAboveOriginal', after.public['rows']['row-inserted']['rect'][1]
          + after.public['rows']['row-inserted']['rect'][3] <= after.public['rows']['row-16']['rect'][1] + 2)
    check(scope, 'middleNoInvokes', no_invokes(initial, scope['observations']['afterMiddle']['host']))
    check(scope, 'middleRetainsOriginalItem', focused(after, 'row-16') and not after.public['rows']['row-17']['focused'])
    check(scope, 'middleRetainsViewport', same_rect(before.public['viewport'], after.public['viewport'])
          and same_rect(before.public['rows']['row-16']['rect'], after.public['rows']['row-16']['rect']))
    panel.capture(after, 'reading-after-middle.png')
    scope['stage'] = 'explicit-row16'
    # A failed retention check remains failed even if deliberate navigation lets later cases run.
    scope['row16RequiredRenavigation'] = not focused(after, 'row-16')
    panel.tab_to('row', 'row-16')
    panel.observe('beforeExplicit16')
    explicit(panel, scope, 'row-16', 'readingPosts', 'explicit16')
    scope['stage'] = 'tail-append'
    panel.key('End')
    tail = panel.wait('beforeEnd', lambda s: s.public['rows'].get('row-32', {}).get('visible')
                      and s.public['controls'].get('reload', {}).get('visible'))
    tail_counts = scope['observations']['beforeEnd']['host']
    scope['updates']['end'] = panel.host.command('end')
    panel.wait('endArrived', lambda s: 'row-33' in s.rows and len(s.rows) == 34)
    appended = quiet(panel, 'afterEnd')
    check(scope, 'endRevision', scope['updates']['end']['revision'] == 2)
    check(scope, 'endNoInvokes', no_invokes(tail_counts, scope['observations']['afterEnd']['host']))
    check(scope, 'tailRetainedAtBottom', appended.public['rows']['row-32']['visible']
          and appended.public['rows']['row-33']['visible']
          and same_rect(tail.public['rows']['row-32']['rect'], appended.public['rows']['row-33']['rect'])
          and same_rect(tail.public['controls']['reload']['rect'], appended.public['controls']['reload']['rect']))
    panel.capture(appended, 'reading-after-end.png')
    scope['stage'] = 'focused-item-removal'
    panel.middle()
    removed_before = panel.observe('beforeRemove')
    require(focused(removed_before, 'row-16'), 'removal-starts-on-original-item')
    remove_counts = scope['observations']['beforeRemove']['host']
    scope['updates']['remove'] = panel.host.command('remove')
    panel.wait('removeArrived', lambda s: 'row-16' not in s.rows and 'row-17' in s.rows and len(s.rows) == 33)
    removed = quiet(panel, 'afterRemove')
    check(scope, 'removeRevision', scope['updates']['remove']['revision'] == 3)
    check(scope, 'removeNoInvokes', no_invokes(remove_counts, scope['observations']['afterRemove']['host']))
    focus = removed.public['focus']
    check(scope, 'visibleOperableNonAliasFallback', len(focus) == 1 and focus[0]['visible'] and focus[0]['operable']
          and (focus[0]['kind'] == 'scroll' or focus[0].get('control') in {'close', 'reload'}))
    check(scope, 'twinNotFocusedOrActivated', not removed.public['rows']['row-17']['focused']
          and scope['observations']['afterRemove']['host']['actions'] == ['row-16'])
    panel.capture(removed, 'reading-after-remove.png')
    scope['stage'] = 'explicit-row17'
    panel.tab_to('row', 'row-17')
    selected = panel.observe('beforeExplicit17')
    check(scope, 'twinExplicitlyNavigated', focused(selected, 'row-17') and 'row-16' not in selected.rows
          and no_invokes(remove_counts, scope['observations']['beforeExplicit17']['host']))
    explicit(panel, scope, 'row-17', 'readingPosts', 'explicit17')
    check(scope, 'onlyTwoCorrectReadingActions', scope['explicit17']['actions'] == ['row-16', 'row-17']
          and scope['explicit17']['readingPosts'] == 2 and scope['explicit17']['usagePosts'] == 0)
    scope['stage'] = 'complete'


def usage(panel, scope):
    scope['stage'] = 'upstream-model-readouts'
    initial = panel.wait('initialDocument', lambda s: len(s.models) == 8 and s.public['titleMatched'] and s.public['packageMatched'])
    check(scope, 'eightOriginalReadouts', all(initial.public['models'][label]['reading'] == str(900 - n * 100)
          for n, label in enumerate(USAGE_LABELS, 1)))
    check(scope, 'modelsReadOnly', all(item['role'] in ('label', 'static', 'text') and
          set(item['actions']) <= {'setfocus'} for item in initial.public['models'].values()))
    check(scope, 'copyAdvertisesActivation', initial.public['controls']['copy']['operable'])
    panel.key('End')
    before = panel.wait('beforeUsage', lambda s: s.public['models'].get(USAGE_LABELS[-1], {}).get('visible')
                        and s.public['controls'].get('copy', {}).get('visible')
                        and s.public['controls'].get('reload', {}).get('visible'))
    previous = scope['observations']['beforeUsage']['host']
    check(scope, 'initialActualEndReading', before.public['models'][USAGE_LABELS[-1]]['reading'] == '100')
    panel.capture(before, 'usage-before-update.png')
    scope['stage'] = 'public-usage-operation'
    scope['updates']['usage'] = panel.host.command('usage')
    panel.wait('usageArrived', lambda s: s.public['models'].get(USAGE_LABELS[-1], {}).get('reading') == '175')
    after = quiet(panel, 'afterUsage')
    current = scope['observations']['afterUsage']['host']
    check(scope, 'actualUsageFeedAdvanced', current['usageUpdates'] == previous['usageUpdates'] + 1
          and current['revision'] == previous['revision'])
    check(scope, 'usageNoAutomaticInvokes', no_invokes(previous, current))
    check(scope, 'actualChangedVisibleReading', after.public['models'][USAGE_LABELS[-1]]['visible']
          and after.public['models'][USAGE_LABELS[-1]]['reading'] == '175')
    ordered = tuple(sorted(after.models, key=lambda label: after.public['models'][label]['rect'][1]))
    check(scope, 'unchangedLabelsAndOrder', ordered == USAGE_LABELS)
    check(scope, 'usageRetainsEndViewport', same_rect(before.public['viewport'], after.public['viewport'])
          and same_rect(before.public['models'][USAGE_LABELS[-1]]['rect'], after.public['models'][USAGE_LABELS[-1]]['rect'])
          and same_rect(before.public['controls']['copy']['rect'], after.public['controls']['copy']['rect'])
          and same_rect(before.public['controls']['reload']['rect'], after.public['controls']['reload']['rect']))
    def focus_kind(sample):
        return [(item['kind'], item.get('control'), item.get('item')) for item in sample.public['focus']]
    check(scope, 'usageFocusUnchanged', bool(before.public['focus']) and focus_kind(before) == focus_kind(after)
          and all(item['visible'] for item in after.public['focus']))
    panel.capture(after, 'usage-after-update.png')
    scope['stage'] = 'explicit-upstream-copy'
    panel.tab_to('control', 'copy')
    panel.observe('beforeExplicitCopy')
    check(scope, 'copyNavigationNoInvokes', no_invokes(previous, scope['observations']['beforeExplicitCopy']['host']))
    explicit(panel, scope, None, 'usagePosts', 'explicitCopy')
    check(scope, 'oneUpstreamCopyOnly', scope['explicitCopy']['usagePosts'] == 1)
    scope['stage'] = 'complete'


def run_scope(ui, host, main, record, name, titles, package, exercise):
    scope = {'stage': 'open-native-panel', 'passed': False, 'checks': {}, 'observations': {}, 'updates': {}}
    if name == 'reading':
        scope['source'] = 'explicit test-only local Cordis package; not a stock ecosystem panel'
        scope['identityBasis'] = 'fixture item IDs distinguished through their actual accessible Item row-NN details'
    else:
        scope['source'] = 'unmodified dsh-go-example-usage ecosystem package loaded on stock Host'
        scope['identityBasis'] = 'visible model labels and readouts only; upstream model rows have no stable IDs or actions'
    record[name] = scope
    panel = None
    try:
        panel = Panel(ui, host, main, titles, package, scope)
        exercise(panel, scope)
    except WitnessDeadline:
        raise
    except Exception as exc:
        scope['failure'] = {'stage': scope['stage'], 'type': type(exc).__name__,
                            'trace': [f'{Path(frame.filename).name}:{frame.lineno}' for frame in traceback.extract_tb(exc.__traceback__)]}
        if panel is not None:
            try:
                failed = panel.observe('failureState')
                if failed.safe and failed.public['titleMatched'] and failed.public['packageMatched']:
                    panel.capture(failed, name + '-failure.png')
            except Exception as diagnostic:
                scope['failureObservationType'] = type(diagnostic).__name__
    finally:
        if panel is not None:
            panel.close()
    scope['passed'] = 'failure' not in scope and bool(scope['checks']) and all(scope['checks'].values())


def exercise(record, stack):
    seat.isolated()
    seat.ROOT.mkdir(parents=True, mode=0o700)
    seat.private_display(stack)
    seat.attest_display()
    record['isolatedPrivateSeat'] = True
    record['stage'] = 'stock-host-ready'
    host = Host(stack, record)
    work = Path('/work/ui')
    work.mkdir(mode=0o700)
    ui = _Desktop(APP, APP, work, {}, {}, RECEIPTS)
    stack.callback(ui.close)
    ui.main = sp.Popen([str(APP), '--chat'], cwd=work, env=dict(ui.env, GXDE_DSH_LAUNCH_URL=host.launch_url),
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    del host.launch_url
    record['stage'] = 'owned-installed-window'
    seat.main_window(ui, sp.DEVNULL)
    main = _run('xdotool', 'getactivewindow')
    require(active_owned(ui, main) and os.path.samefile(Path('/proc') / str(ui.main.pid) / 'exe', APP), 'installed-actor')
    record['installedStockChatActor'] = True
    find_any(ui, {'DSH connected', 'DSH 已连接'})
    physical_click(ui, find_any(ui, {'Open conversation: Panel reading', '打开会话：Panel reading'}, action=True), main)
    find_any(ui, {'Current conversation: Panel reading', '当前会话：Panel reading'})
    record['selectedSyntheticSession'] = True
    record['stage'] = 'native-settings'
    enable_panels(ui, main, record)
    record['stage'] = 'direct-test-package'
    run_scope(ui, host, main, record, 'reading', {'Reading list'}, 'gxde-test-panel-reading', reading)
    record['stage'] = 'unmodified-upstream-package'
    run_scope(ui, host, main, record, 'usage', {'Usage', '用量'}, 'dsh-go-example-usage', usage)
    record['stage'] = 'orderly-private-shutdown'
    require(active_owned(ui, main), 'shutdown-main-owner')
    ui.key('alt+F4')
    record['qtExit'] = ui.main.wait(timeout=8)
    record['final'] = host.command()
    orderly = host.close()
    require(record['qtExit'] == 0 and orderly, 'orderly-exit')
    record['finalExpectedCounters'] = record['final'] == {
        'revision': 3, 'readingPosts': 2, 'usagePosts': 1,
        'actions': ['row-16', 'row-17'], 'usageUpdates': 1,
    }
    record['passed'] = record['reading']['passed'] and record['usage']['passed'] and record['finalExpectedCounters']
    record['stage'] = 'complete'


class WitnessDeadline(TimeoutError):
    pass


def deadline(_signum, _frame):
    raise WitnessDeadline('private-witness-deadline')


if __name__ == '__main__':
    record = {'schemaVersion': 1, 'stage': 'setup', 'passed': False,
              'directHttpInvocation': False, 'fabricatedUiEvents': False, 'outsidePanelCapture': False}
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(220)
    try:
        with ExitStack() as stack:
            exercise(record, stack)
    except Exception as exc:
        record['failure'] = {'stage': record['stage'], 'type': type(exc).__name__,
                             'trace': [f'{Path(frame.filename).name}:{frame.lineno}' for frame in traceback.extract_tb(exc.__traceback__)]}
        record['passed'] = False
    finally:
        signal.alarm(0)
    print(json.dumps(record, separators=(',', ':')))
    sys.exit(0 if record['passed'] else 1)
