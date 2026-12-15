#!/usr/bin/env python3
"""F032: genuine popup controls and external QDrag on an owned X11 desktop.

AT-SPI and Xlib only observe the product. Input is physical XTEST input through
xdotool, and --chat/--portal are the shipping application's ordinary CLI intents.
No preference/store writes, product hooks, remote host, or timing calibration.
"""
from __future__ import annotations

import argparse
import configparser
from contextlib import ExitStack
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import tempfile
import time

from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _run
from attachments.verify import boot_display, require, stop


MAIN = '小埃同学'
SETTINGS = '工作台设置'
PORTAL = '传送门 · GXDE AIOS'
SOURCE = 'W4 attachment drag source'
SWITCH = '拖动时自动弹出传送门'
PIN = '固定传送门面板'
NOTE = 'F032 private unpinned note'
# This is an upper-bound requirement for the short stimulus, not a measured
# production delay. The independently calibrated timing experiment is elsewhere.
SHORT_BOUND_NS = 80_000_000
HELD_SECONDS = .40
AFTER_SECONDS = .35


def same_caption(actual, title):
    # Qt may append its display name to the native client or accessible window title.
    return actual == title or (title != MAIN and actual in (title + ' — ' + MAIN, title + ' – ' + MAIN))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(path):
    info = path.stat()
    return {'path': str(path), 'sha256': digest(path), 'bytes': info.st_size,
            'device': info.st_dev, 'inode': info.st_ino, 'mtimeNs': info.st_mtime_ns}


# Xlib's public structures; unsigned long, rather than uint32, is important on LP64.
_COMMON = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int), ('display', C.c_void_p)]


class XAny(C.Structure):
    _fields_ = _COMMON + [('window', C.c_ulong)]


class XStructure(C.Structure):
    _fields_ = _COMMON + [('event', C.c_ulong), ('window', C.c_ulong), ('detail', C.c_int)]


class XFocus(C.Structure):
    _fields_ = _COMMON + [('window', C.c_ulong), ('mode', C.c_int), ('detail', C.c_int)]


class XProperty(C.Structure):
    _fields_ = _COMMON + [('window', C.c_ulong), ('atom', C.c_ulong), ('time', C.c_ulong), ('state', C.c_int)]


class XEvent(C.Union):
    _fields_ = [('type', C.c_int), ('any', XAny), ('structure', XStructure),
                ('focus', XFocus), ('property', XProperty), ('pad', C.c_long * 24)]


class XAttributes(C.Structure):
    _fields_ = [(name, C.c_int) for name in ('x', 'y', 'width', 'height', 'border_width', 'depth')] + [
        ('visual', C.c_void_p), ('root', C.c_ulong), ('window_class', C.c_int),
        ('bit_gravity', C.c_int), ('win_gravity', C.c_int), ('backing_store', C.c_int),
        ('backing_planes', C.c_ulong), ('backing_pixel', C.c_ulong), ('save_under', C.c_int),
        ('colormap', C.c_ulong), ('map_installed', C.c_int), ('map_state', C.c_int),
        ('all_event_masks', C.c_long), ('your_event_mask', C.c_long),
        ('do_not_propagate_mask', C.c_long), ('override_redirect', C.c_int), ('screen', C.c_void_p)]


class XError(C.Structure):
    _fields_ = [('type', C.c_int), ('display', C.c_void_p), ('resourceid', C.c_ulong),
                ('serial', C.c_ulong), ('error_code', C.c_ubyte),
                ('request_code', C.c_ubyte), ('minor_code', C.c_ubyte)]


class Native:
    """Subscribe before launching Qt; retain native events, not screenshot guesses.

    Root SubstructureNotify covers new override-redirect overlays. StructureNotify
    on existing clients also covers WM-reparented windows. Identity survives an
    unmap/destroy; unattributed maps fail negative observations rather than vanish.
    All timestamps below are observer monotonic times, not X-server/paint times.
    """
    def __init__(self, work):
        _private_environment(work)
        self.x = C.CDLL('libX11.so.6')
        pointer, window = C.c_void_p, C.c_ulong
        signatures = {
            'XOpenDisplay': ([C.c_char_p], pointer),
            'XDefaultRootWindow': ([pointer], window),
            'XInternAtom': ([pointer, C.c_char_p, C.c_int], window),
            'XSelectInput': ([pointer, window, C.c_long], C.c_int),
            'XSync': ([pointer, C.c_int], C.c_int),
            'XPending': ([pointer], C.c_int),
            'XNextEvent': ([pointer, C.POINTER(XEvent)], C.c_int),
            'XGetWindowAttributes': ([pointer, window, C.POINTER(XAttributes)], C.c_int),
            'XQueryTree': ([pointer, window, C.POINTER(window), C.POINTER(window),
                            C.POINTER(C.POINTER(window)), C.POINTER(C.c_uint)], C.c_int),
            'XGetWindowProperty': ([pointer, window, window, C.c_long, C.c_long, C.c_int, window,
                                   C.POINTER(window), C.POINTER(C.c_int), C.POINTER(window),
                                   C.POINTER(window), C.POINTER(C.POINTER(C.c_ubyte))], C.c_int),
            'XTranslateCoordinates': ([pointer, window, window, C.c_int, C.c_int,
                                       C.POINTER(C.c_int), C.POINTER(C.c_int), C.POINTER(window)], C.c_int),
            'XGetInputFocus': ([pointer, C.POINTER(window), C.POINTER(C.c_int)], C.c_int),
            'XGetSelectionOwner': ([pointer, window], window),
            'XQueryPointer': ([pointer, window, C.POINTER(window), C.POINTER(window),
                              C.POINTER(C.c_int), C.POINTER(C.c_int), C.POINTER(C.c_int),
                              C.POINTER(C.c_int), C.POINTER(C.c_uint)], C.c_int),
            'XFree': ([pointer], C.c_int),
            'XCloseDisplay': ([pointer], C.c_int),
            'XSetErrorHandler': ([pointer], pointer),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.x, name)
            function.argtypes, function.restype = args, result
        self.errors = []
        self.bad_windows = 0
        self.error_handler = C.CFUNCTYPE(C.c_int, pointer, C.POINTER(XError))(self.error)
        self.previous_handler = self.x.XSetErrorHandler(C.cast(self.error_handler, pointer))
        self.display = self.x.XOpenDisplay(os.environ['DISPLAY'].encode())
        require(self.display, 'Cannot connect to the attested Xvfb')
        self.root = self.x.XDefaultRootWindow(self.display)
        self.atoms = {}
        self.identities, self.watched, self.events, self.classes = {}, set(), [], {}
        self.subscribe(self.root, descend=True)
        self.pump()

    def error(self, display, error):
        item = error.contents
        if item.error_code == 3:  # A window can disappear between an event and an observation.
            self.bad_windows += 1
        else:
            self.errors.append({'code': item.error_code, 'request': item.request_code,
                                'minor': item.minor_code, 'resource': item.resourceid})
        return 0

    def atom(self, name):
        if name not in self.atoms:
            self.atoms[name] = self.x.XInternAtom(self.display, name.encode(), 0)
        return self.atoms[name]

    def property(self, xid, name):
        actual, count, remaining = C.c_ulong(), C.c_ulong(), C.c_ulong()
        fmt, data = C.c_int(), C.POINTER(C.c_ubyte)()
        status = self.x.XGetWindowProperty(self.display, xid, self.atom(name), 0, 1024, 0, 0,
                                           C.byref(actual), C.byref(fmt), C.byref(count),
                                           C.byref(remaining), C.byref(data))
        try:
            if status or not actual.value or not data:
                return None
            if fmt.value == 8:
                return C.string_at(data, count.value).decode('utf-8', errors='replace').rstrip('\0')
            if fmt.value == 32:
                return list(C.cast(data, C.POINTER(C.c_ulong))[:count.value])
            return None
        finally:
            if data:
                self.x.XFree(data)

    def tree(self, xid):
        root, parent, count = C.c_ulong(), C.c_ulong(), C.c_uint()
        children = C.POINTER(C.c_ulong)()
        ok = self.x.XQueryTree(self.display, xid, C.byref(root), C.byref(parent), C.byref(children), C.byref(count))
        try:
            return (parent.value, list(children[:count.value])) if ok else (0, [])
        finally:
            if children:
                self.x.XFree(children)

    def describe(self, xid):
        known = self.identities.setdefault(xid, {'xid': xid})
        if xid == self.root or not xid:
            return known
        for prop, key in (('_NET_WM_NAME', 'title'), ('WM_CLASS', 'wmClass')):
            value = self.property(xid, prop)
            if value:
                known[key] = value
        if not known.get('title'):
            title = self.property(xid, 'WM_NAME')
            if title:
                known['title'] = title
        pid = self.property(xid, '_NET_WM_PID')
        if pid:
            known.update(pid=pid[0], attribution='client-property')
        if not known.get('pid'):
            parent, children = self.tree(xid)
            # Focus may be a client child; MapNotify may instead describe its WM frame.
            relatives = ([parent] if parent and parent != self.root else []) + children
            for relative in relatives:
                owner = self.property(relative, '_NET_WM_PID')
                if owner:
                    known.update(pid=owner[0], attribution='native-tree', ownerWindow=relative)
                    break
        if not known.get('pid') and known.get('wmClass') in self.classes:
            known.update(pid=self.classes[known['wmClass']], attribution='owned-client-class')
        return known

    def subscribe(self, xid, *, descend=False):
        if xid not in self.watched:
            self.watched.add(xid)
            # StructureNotify | SubstructureNotify | FocusChange | PropertyChange.
            self.x.XSelectInput(self.display, xid, (1 << 17) | (1 << 19) | (1 << 21) | (1 << 22))
            self.describe(xid)
        if descend:
            for child in self.tree(xid)[1]:
                self.subscribe(child, descend=True)

    def pump(self):
        self.x.XSync(self.display, 0)
        while self.x.XPending(self.display):
            event = XEvent()
            self.x.XNextEvent(self.display, C.byref(event))
            kind = event.type
            if kind in (16, 21):  # CreateNotify / ReparentNotify.
                self.subscribe(event.structure.window)
            elif kind in (17, 18, 19):
                xid = event.structure.window
                owner = self.identities.setdefault(xid, {'xid': xid}) if kind == 17 else self.describe(xid)
                self.events.append({'kind': {17: 'destroy', 18: 'unmap', 19: 'map'}[kind],
                                    'observedNs': time.monotonic_ns(), 'serial': event.any.serial,
                                    'identity': owner})
                if kind == 17:
                    self.watched.discard(xid)
                elif kind == 19:
                    self.subscribe(xid, descend=True)
            elif kind in (9, 10):
                self.events.append({'kind': 'focus-in' if kind == 9 else 'focus-out',
                                    'observedNs': time.monotonic_ns(), 'mode': event.focus.mode,
                                    'detail': event.focus.detail, 'identity': self.describe(event.focus.window)})
            elif kind == 28:
                if event.property.window == self.root and event.property.atom == self.atom('_NET_CLIENT_LIST'):
                    # Openbox can reparent and map a client before we subscribe to the frame.
                    # Read the actual managed client XIDs, not the frame's title or coordinates.
                    for xid in self.property(self.root, '_NET_CLIENT_LIST') or []:
                        self.subscribe(xid)
                        self.describe(xid)
                if event.property.window == self.root and event.property.atom == self.atom('_NET_ACTIVE_WINDOW'):
                    self.events.append({'kind': 'active-window-property', 'observedNs': time.monotonic_ns(),
                                        'activeWindow': self.active(), 'serverPropertyTime': event.property.time})
                elif event.property.atom in {self.atom(name) for name in ('_NET_WM_PID', '_NET_WM_NAME', 'WM_NAME', 'WM_CLASS')}:
                    self.describe(event.property.window)
        require(not self.errors, 'Unexpected native X11 observer error: ' + repr(self.errors))

    def geometry(self, xid):
        attr = XAttributes()
        if not self.x.XGetWindowAttributes(self.display, xid, C.byref(attr)) or attr.map_state != 2:
            return None
        x, y, child = C.c_int(), C.c_int(), C.c_ulong()
        require(self.x.XTranslateCoordinates(self.display, xid, self.root, 0, 0,
                                              C.byref(x), C.byref(y), C.byref(child)), 'Cannot locate an owned client')
        return {'xid': xid, 'rect': [x.value, y.value, attr.width, attr.height],
                'overrideRedirect': bool(attr.override_redirect)}

    def window(self, pid, title):
        candidates = [self.geometry(xid) for xid, value in self.identities.items()
                      if value.get('pid') == pid and not value.get('ownerWindow') and same_caption(value.get('title'), title)]
        visible = [value for value in candidates if value]
        require(len(visible) <= 1, 'Ambiguous mapped owned window: ' + title)
        return visible[0] if visible else None

    def active(self):
        values = self.property(self.root, '_NET_ACTIVE_WINDOW')
        return values[0] if values else 0

    def selection(self):
        return self.x.XGetSelectionOwner(self.display, self.atom('XdndSelection'))

    def snapshot(self):
        focus, revert = C.c_ulong(), C.c_int()
        self.x.XGetInputFocus(self.display, C.byref(focus), C.byref(revert))
        root, child, mask = C.c_ulong(), C.c_ulong(), C.c_uint()
        rx, ry, wx, wy = C.c_int(), C.c_int(), C.c_int(), C.c_int()
        require(self.x.XQueryPointer(self.display, self.root, C.byref(root), C.byref(child),
                                    C.byref(rx), C.byref(ry), C.byref(wx), C.byref(wy), C.byref(mask)),
                'Cannot observe the private pointer')
        return {'observedNs': time.monotonic_ns(), 'focusWindow': focus.value,
                'focusPid': self.describe(focus.value).get('pid'), 'activeWindow': self.active(),
                'button1Down': bool(mask.value & (1 << 8)), 'xdndOwner': self.selection()}

    def mark(self):
        self.pump()
        return len(self.events)

    def close(self):
        self.x.XCloseDisplay(self.display)
        self.x.XSetErrorHandler(self.previous_handler)


class WindowAccessibility(_Accessibility):
    """Reuse the read-only walker, rooted at the actual owning accessible window."""
    scope = None

    def _root(self, pid):
        return self.scope if self.scope is not None else super()._root(pid)

    def in_window(self, pid, title, *, role=None):
        root = super()._root(pid)
        if root is None:
            return []
        bus, path = root
        owners = []
        for child_bus, child_path in self._call(bus, path, 'org.a11y.atspi.Accessible', 'GetChildren'):
            child_bus, child_path = str(child_bus) or bus, str(child_path)
            name = str(self._call(child_bus, child_path, 'org.freedesktop.DBus.Properties', 'Get',
                                  'org.a11y.atspi.Accessible', 'Name'))
            if same_caption(name, title):
                owners.append((child_bus, child_path))
        require(len(owners) <= 1, 'Ambiguous owning accessible window: ' + title)
        if not owners:
            return []
        self.scope = owners[0]
        try:
            return super().nodes(pid, role=role)
        finally:
            self.scope = None


class Proof:
    def __init__(self, args, root, stack, result, *, app_env=None):
        self.args, self.root, self.result = args, root, result
        self.native = Native(root); stack.callback(self.native.close)
        self.access = WindowAccessibility(); stack.callback(self.access.close)
        log = stack.enter_context((root / 'qt.log').open('wb'))
        self.app = sp.Popen([args.app, '--daemon'], stdout=log, stderr=log, env=app_env)
        report_timeout = getattr(args, 'grid_receipts', False)
        stack.callback(stop, self.app, report_timeout=report_timeout)
        self.source = None
        self.log, self.source_rows, self.source_buffer = log, [], b''
        self.down = False
        stack.callback(self.release_on_exit)
        self.until(lambda: self.access._root(self.app.pid), 'Shipping Qt accessibility did not start', 10)
        self.attest_binary(self.app, args.app, result['binaries']['app'])
        self.file = root / 'F032-original.txt'
        self.file.write_bytes(b'F032 test-owned original; never sent to any host.\nSecond original line.\n')
        self.file_hash = digest(self.file)
        self.source_log = args.artifacts / 'source-transactions.jsonl'
        output = stack.enter_context(self.source_log.open('xb'))
        self.source = sp.Popen([args.source, '--drag-file', self.file], stdout=output, stderr=log)
        stack.callback(stop, self.source, report_timeout=report_timeout)
        self.reader = stack.enter_context(self.source_log.open('rb'))
        self.until(lambda: self.read_source(), 'External source did not become ready')
        require(len(self.source_rows) == 1 and self.source_rows[0]['event'] == 'source-ready'
                and self.source_rows[0]['fileUrl'] == self.file.as_uri()
                and self.source_rows[0]['sourcePid'] == self.source.pid, 'Unexpected independent source receipt')
        self.attest_binary(self.source, args.source, result['binaries']['source'])
        require(self.source.pid != self.app.pid, 'QDrag must originate in a distinct process')
        source = self.until(lambda: self.window(SOURCE), 'Source did not actually map')
        self.source_xid = source['xid']
        _run('xdotool', 'windowsize', '--sync', self.source_xid, 350, 280,
             'windowmove', '--sync', self.source_xid, 40, 680)
        for pid, xid in ((self.source.pid, self.source_xid),):
            value = self.native.describe(xid)
            require(value.get('pid') == pid and value.get('wmClass'), 'Source native identity is incomplete')
            self.native.classes[value['wmClass']] = pid
        result['processes'] = {'desktopPid': self.app.pid, 'sourcePid': self.source.pid, 'sourceWindow': self.source_xid}
        result['original'] = {'name': self.file.name, 'sha256': self.file_hash, 'bytes': self.file.stat().st_size}

    def attest_binary(self, process, path, expected):
        executable = Path('/proc') / str(process.pid) / 'exe'
        info = executable.stat()
        require(executable.resolve() == path and info.st_dev == expected['device'] and info.st_ino == expected['inode'],
                'The mapped process is not the identified executable')
        require(os.readlink(f'/proc/{process.pid}/ns/net') == os.readlink('/proc/self/ns/net'),
                'A test actor escaped the private network namespace')

    def until(self, predicate, reason, seconds=5):
        end = time.monotonic() + seconds
        while True:
            for process in (self.app, self.source):
                require(process is None or process.poll() is None, 'Private Qt actor exited: ' + reason)
            self.native.pump()
            value = predicate()
            if value:
                return value
            require(time.monotonic() < end, reason)
            time.sleep(.003)

    def window(self, title):
        return self.native.window(self.source.pid if title == SOURCE else self.app.pid, title)

    def control(self, title, name, *, action=True, role=None):
        pid = self.source.pid if title == SOURCE else self.app.pid
        owner = '独立附件来源窗口' if title == SOURCE else title
        def find():
            window = self.window(title)
            if not window:
                return None
            x, y, width, height = window['rect']
            rows = [node for node in self.access.in_window(pid, owner, role=role) if node.visible and node.name == name
                    and (not action or ('Action' in node.interfaces and node.enabled))
                    and x <= node.rect[0] and y <= node.rect[1]
                    and node.rect[0] + node.rect[2] <= x + width
                    and node.rect[1] + node.rect[3] <= y + height]
            require(len(rows) <= 1, 'Ambiguous real control in ' + title + ': ' + name)
            return rows[0] if rows else None
        return self.until(find, 'Missing real control in ' + title + ': ' + name)

    def click(self, title, name, *, action=True):
        node = self.control(title, name, action=action)
        x, y, width, height = node.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        return node

    def checked(self, title, name=SWITCH):
        return bool(self.control(title, name).states & _CHECKED)

    def preference(self):
        path = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE' / 'gxde-aios-desktop.conf'
        if not path.exists():
            return None
        parser = configparser.RawConfigParser()
        parser.read(path, encoding='utf-8')
        if not parser.has_option('portal', 'enabled'):
            return None
        value = parser.get('portal', 'enabled')
        require(value in ('true', 'false'), 'Unexpected stored automatic-popup value')
        return value == 'true'

    def set_switch(self, title, value):
        control = self.control(title, SWITCH)
        before = bool(control.states & _CHECKED)
        require(before != value, 'This scenario must exercise a real checkbox transition')
        row = {'step': 'switch', 'ownerWindow': title, 'before': before, 'wanted': value,
               'rect': control.rect, 'storedBefore': self.preference()}
        self.result['steps'].append(row)
        x, y, width, height = control.rect
        row['point'] = [x + min(height // 2, width // 2), y + height // 2]
        _run('xdotool', 'mousemove', *row['point'], 'click', 1)
        def saved():
            row.update(after=self.checked(title), stored=self.preference())
            return row['after'] == value and row['stored'] == value
        self.until(saved, 'Checkbox and durable portal/enabled did not agree')
        row['crop'] = self.capture(title, SWITCH, f'switch-{len(self.result["steps"])}')

    def forward(self, option):
        result = sp.run([self.args.app, option], stdout=self.log, stderr=self.log, timeout=6)
        require(result.returncode == 0 and self.app.poll() is None, 'Shipping CLI intent did not forward: ' + option)

    def settings(self):
        self.forward('--chat')
        window = self.until(lambda: self.window(MAIN), 'Shipping workspace did not map')
        _run('xdotool', 'windowsize', '--sync', window['xid'], 800, 900,
             'windowmove', '--sync', window['xid'], 10, 40, 'windowactivate', '--sync', window['xid'])
        def connection_header():
            names = [node.name for node in self.access.in_window(self.app.pid, MAIN)
                     if node.visible and node.enabled and 'Action' in node.interfaces
                     and node.name in ('连接 DSH', 'DSH 已连接')]
            require(len(names) <= 1, 'Ambiguous genuine connection header')
            return names[0] if names else None
        header = self.until(connection_header, 'The genuine connection header is missing')
        self.click(MAIN, header)
        self.scroll_to_popup_switch(window)
        return header

    def scroll_to_popup_switch(self, window):
        dialog = self.until(lambda: self.window(SETTINGS), 'The native settings window did not map')
        require(self.native.property(dialog['xid'], 'WM_TRANSIENT_FOR') == [window['xid']],
                'Settings does not belong to the genuine workbench')
        tab = self.control(SETTINGS, '桌面集成', role='list item')
        tx, ty, tw, th = tab.rect
        _run('xdotool', 'mousemove', tx+tw//2, ty+th//2, 'click', 1)
        x, y, width, height = dialog['rect']
        low, high = y + 48, y + height - 28
        wheel_x, wheel_y = x + 3 * width // 4, (low + high) // 2
        require(low < high, 'No visible settings viewport')
        for _ in range(32):
            matches = [n for n in self.access.in_window(self.app.pid, SETTINGS) if n.name == SWITCH and n.enabled]
            require(len(matches) == 1, 'Expected exactly one automatic-popup control in settings')
            _, y, _, h = matches[0].rect
            if low <= y and y + h <= high:
                return
            _run('xdotool', 'mousemove', wheel_x, wheel_y, 'click', 5 if y + h > high else 4)
        raise AssertionError('The genuine settings page did not scroll the switch into view')

    def leave_settings(self):
        _run('xdotool', 'key', 'Escape')
        # Minimizing a workspace can hide its transient tool windows under a WM;
        # that would test a different policy from changing the popup preference.
        self.until(lambda: not self.window(SETTINGS), 'The genuine settings window did not close')

    def manual(self):
        self.forward('--portal')
        window = self.until(lambda: self.window(PORTAL), 'Manual Portal did not map')
        require(not window['overrideRedirect'], 'Manual Portal did not use the ordinary window path')
        _run('xdotool', 'windowsize', '--sync', window['xid'], 940, 850,
             'windowmove', '--sync', window['xid'], 650, 40)
        if not getattr(self.args, 'grid_receipts', False):
            self.control(PORTAL, SWITCH)
        return self.window(PORTAL)

    def hide(self):
        self.click(PORTAL, '隐藏传送门')
        self.until(lambda: not self.window(PORTAL), 'Actual Portal dismissal did not unmap')

    def capture(self, title, name, key, *, action=True):
        from PIL import ImageGrab
        node = self.control(title, name, action=action)
        window = self.window(title)
        pid = self.source.pid if title == SOURCE else self.app.pid
        require(window and self.native.describe(window['xid']).get('pid') == pid,
                'Refusing screenshot of an unowned window')
        x, y, width, height = node.rect
        require(0 < width <= 650 and 0 < height <= 300, 'Refusing an unexpectedly broad screenshot')
        path = self.args.artifacts / (key + '.png')
        with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        return {'file': path.name, 'sha256': digest(path), 'screenRect': list(node.rect),
                'ownerPid': pid, 'ownerWindow': window['xid'], 'control': name}

    def read_source(self):
        self.source_buffer += self.reader.read()
        parts = self.source_buffer.split(b'\n')
        self.source_buffer = parts.pop()
        for part in parts:
            self.source_rows.append(json.loads(part))
        return self.source_rows

    def desk(self):
        files = list(Path(os.environ['XDG_DATA_HOME']).rglob('desk.json'))
        require(len(files) <= 1, 'Ambiguous private desk manifest')
        return json.loads(files[0].read_bytes()).get('items', []) if files else []

    def original_unchanged(self):
        require(digest(self.file) == self.file_hash, 'A popup preference modified the source original')

    def observe(self, row, duration, condition):
        end = time.monotonic() + duration
        while True:
            self.native.pump()
            sample = self.native.snapshot()
            row.setdefault('samples', []).append(sample)
            condition(sample)
            if time.monotonic() >= end:
                break
            time.sleep(.015)

    def require_no_maps(self, mark):
        maps = [row for row in self.native.events[mark:] if row['kind'] == 'map']
        require(not any(row['identity'].get('pid') == self.app.pid for row in maps),
                'A shipping window mapped during a prohibited interval')
        require(all(row['identity'].get('pid') == self.source.pid for row in maps),
                'An unattributed native map prevents a no-transient-map conclusion')
        require(not self.window(PORTAL), 'Portal is mapped in a prohibited interval')

    def input(self, *args):
        record = {'argv': list(map(str, args)), 'beginNs': time.monotonic_ns()}
        self.result.setdefault('gestureInputs', []).append(record)
        try:
            return _run(*args)
        finally:
            record['endNs'] = time.monotonic_ns()

    def gesture(self, name, *, automatic=False, short=False, stage=False, preserved=None,
                escape=False, short_bound_ns=SHORT_BOUND_NS):
        row = {'step': name, 'heldSecondsRequested': None if short else HELD_SECONDS,
               'postReleaseSecondsRequested': AFTER_SECONDS, 'short': short,
               'shortBoundNs': short_bound_ns if short else None,
               'endAction': 'Escape-while-button1-held' if escape else 'physical-release',
               'inputBegin': len(self.result.get('gestureInputs', [])),
               'expected': 'automatic-map' if automatic else 'preserve-visible' if preserved else 'no-map'}
        self.result['steps'].append(row)  # Partial evidence survives every failure.
        node = self.control(SOURCE, '拖入原始文件')
        self.input('xdotool', 'windowactivate', '--sync', self.source_xid)
        self.until(lambda: self.native.active() == self.source_xid, 'Source did not regain focus')
        row['baseline'] = self.native.snapshot()
        require(row['baseline']['focusPid'] == self.source.pid and not row['baseline']['button1Down'],
                'Drag baseline is not the focused independent source with button up')
        self.read_source(); offset = len(self.source_rows)
        mark = self.native.mark(); row['nativeEventBegin'] = mark
        x, y, width, height = node.rect
        x += min(50, width // 3); y += height // 2
        self.input('xdotool', 'mousemove', x, y, 'mousedown', 1)
        self.down = True
        try:
            row['thresholdCommandBeginNs'] = time.monotonic_ns()
            self.input('xdotool', 'mousemove', x + 36, y)
            def started():
                self.read_source()
                return len(self.source_rows) == offset + 1 and self.native.selection()
            self.until(started, 'No new external QDrag with an Xdnd selection', 2)
            row['startObservedNs'] = time.monotonic_ns()
            offered = self.source_rows[offset]
            require(offered['event'] == 'drag-started' and offered['sourcePid'] == self.source.pid
                    and offered['formats'] == ['text/uri-list'] and offered['urls'] == [self.file.as_uri()],
                    'Physical drag did not offer the independent owned file URI')
            row['offered'] = offered
            self.native.pump()  # Attribute the live source's transient windows before release.
            if not short:
                def held(sample):
                    self.read_source()
                    require(len(self.source_rows) == offset + 1 and sample['button1Down'] and sample['xdndOwner'],
                            'Held gesture ended before its observation')
                    require(sample['focusPid'] == self.source.pid and sample['activeWindow'] == self.source_xid,
                            'Automatic popup took keyboard focus or active-window status from the drag source')
                    if not automatic and preserved is None:
                        self.require_no_maps(mark)
                    if preserved:
                        self.require_preserved(preserved, check_pin=False)
                self.observe(row, HELD_SECONDS, held)
                if automatic:
                    window = self.window(PORTAL)
                    require(window and window['overrideRedirect'], 'Enabled held gesture did not map the native automatic Portal')
                    require(any(event['kind'] == 'map' and event['identity'].get('pid') == self.app.pid
                                for event in self.native.events[mark:]), 'No native shipping MapNotify was observed')
                    row['heldPortal'] = window
                    row['crop'] = self.capture(PORTAL, SWITCH, name)
                else:
                    row['crop'] = self.capture(SOURCE, '拖入原始文件', name)
            if escape:
                row['beforeEscape'] = self.native.snapshot()
                require(row['beforeEscape']['button1Down'] and row['beforeEscape']['focusPid'] == self.source.pid
                        and row['beforeEscape']['activeWindow'] == self.source_xid,
                        'Escape must be sent to the independent source while button 1 remains held')
                row['escapeCommandBeginNs'] = time.monotonic_ns()
                self.input('xdotool', 'key', 'Escape')
                row['escapeCommandEndNs'] = time.monotonic_ns()
            elif stage:
                target = self.control(PORTAL, '暂存区放置区', action=False)
                tx, ty, tw, th = target.rect
                self.input('xdotool', 'mousemove', tx + tw // 2, ty + th // 2)
                time.sleep(.08)  # Let the real Xdnd target accept before physical release.
                self.input('xdotool', 'mouseup', 1)
            else:
                self.input('xdotool', 'mousemove', 1598, 998, 'mouseup', 1)
            if not escape:
                self.down = False
                row['releaseCommandEndNs'] = time.monotonic_ns()
            def finished():
                self.read_source()
                return len(self.source_rows) > offset + 1
            self.until(finished, 'External QDrag did not return after physical release', 3)
            row['returnObservedNs'] = time.monotonic_ns()
            transaction = self.source_rows[offset:]
            row['transaction'] = transaction
            require(len(transaction) == 2 and transaction[1]['event'] == 'drag-finished'
                    and transaction[1]['sourcePid'] == self.source.pid
                    and transaction[1]['dropAction'] == ('copy' if stage else 'ignore'),
                    'External QDrag returned an unexpected action or transaction count')
            if short:
                row['dragDurationUpperBoundNs'] = row['returnObservedNs'] - row['thresholdCommandBeginNs']
                require(row['dragDurationUpperBoundNs'] < short_bound_ns,
                        'Short drag start/return bracket exceeded its requested bound; not accepted as a short-gesture proof')
            if escape:
                row['returnedWhileHeld'] = self.native.snapshot()
                require(row['returnedWhileHeld']['button1Down'],
                        'Escape cancellation returned only after button 1 was released')
                self.input('xdotool', 'mouseup', 1)
                self.down = False
                row['releaseCommandEndNs'] = time.monotonic_ns()
            # Qt can retain XdndSelection for a late data request after QDrag::exec returned.
            # The source's matching return above and the physical release delimit this gesture.
            row['released'] = self.native.snapshot()
            require(not row['released']['button1Down'], 'Source returned before the physical release was observed')
            if stage:
                self.until(lambda: self.desk(), 'Real external drop did not stage its file')
                require(self.window(PORTAL), 'Staged content did not retain the automatic panel')
            elif automatic and preserved is None:
                self.until(lambda: not self.window(PORTAL), 'Empty automatic panel did not hide after source return')
                mark = self.native.mark(); row['postHideEventBegin'] = mark
            def after(sample):
                require(not sample['button1Down'], 'Physical mouse button remains held')
                if stage:
                    require(self.window(PORTAL), 'Staged automatic panel disappeared after drag end')
                elif preserved:
                    self.require_preserved(preserved, check_pin=False)
                else:
                    self.require_no_maps(mark)
            self.observe(row, AFTER_SECONDS, after)
            events = self.native.events[row['nativeEventBegin']:]
            require(not any(event['kind'] == 'focus-in' and event['mode'] == 0
                            and event['identity'].get('pid') == self.app.pid for event in events),
                    'Native FocusIn shows the shipping app took focus during the external gesture')
            if preserved:
                require(not any(event['kind'] in ('map', 'unmap')
                                and event['identity'].get('pid') == self.app.pid for event in events),
                        'Existing visible Portal was remapped or hidden during an external gesture')
            row['nativeEventEnd'] = len(self.native.events)
            row['passed'] = True
            self.original_unchanged()
        finally:
            self.release_on_exit()
            row['inputEnd'] = len(self.result.get('gestureInputs', []))
        return row

    def release_on_exit(self):
        if self.down:
            self.input('xdotool', 'mousemove', 1598, 998, 'mouseup', 1)
            self.down = False

    def preserved(self):
        window = self.window(PORTAL)
        require(window, 'No visible panel to preserve')
        return {'xid': window['xid'], 'items': self.desk(), 'panelPinned': self.checked(PORTAL, PIN)}

    def require_preserved(self, before, *, check_pin=True):
        window = self.window(PORTAL)
        require(window and window['xid'] == before['xid'] and self.desk() == before['items'],
                'Popup preference or gesture hid/replaced the panel or changed staged originals')
        if check_pin:
            require(self.checked(PORTAL, PIN) == before['panelPinned'], 'Popup switch changed the independent panel pin')
        self.original_unchanged()

    def pin_item(self):
        self.click(PORTAL, '内容操作 ' + self.file.name)
        def menu():
            rows = [node for node in self.access.nodes(self.app.pid, menu_item='固定，拖出后保留')
                    if node.visible and node.enabled]
            require(len(rows) <= 1, 'Ambiguous genuine pin menu item')
            return rows[0] if rows else None
        node = self.until(menu, 'Staged-file pin menu did not appear')
        x, y, width, height = node.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        self.until(lambda: any(item['name'] == self.file.name and item['pinned'] for item in self.desk()),
                   'Real row menu did not pin the staged file')

    def run(self):
        require(not self.window(PORTAL) and not self.desk() and self.preference() is None,
                'A fresh daemon must start without a Portal, contents or a stored automatic-popup preference')
        self.settings()
        require(self.checked(SETTINGS), 'Fresh genuine main switch did not reflect the enabled default')
        self.set_switch(SETTINGS, False); self.leave_settings()
        self.gesture('disabled-held-empty')
        manual = self.manual()
        require(not self.checked(PORTAL), 'Portal control did not reflect the main-window OFF setting')
        self.result['steps'].append({'step': 'manual-open-while-off-empty', 'window': manual,
                                     'crop': self.capture(PORTAL, SWITCH, 'manual-off-empty')})
        self.set_switch(PORTAL, True); self.hide()
        self.gesture('enabled-short-release', short=True)
        self.gesture('enabled-held-empty', automatic=True)
        require(not self.desk(), 'Cancelled external gestures staged unintended content')
        self.gesture('enabled-held-real-drop', automatic=True, stage=True)
        items = self.desk()
        require(len(items) == 1 and items[0]['name'] == self.file.name and not items[0]['pinned'],
                'The actual accepted external drop did not create one unpinned original')
        automatic = self.preserved()
        mark = self.native.mark()
        self.set_switch(PORTAL, False)
        self.require_preserved(automatic)
        self.native.pump()
        require(not any(event['kind'] in ('map', 'unmap')
                        and event['identity']['xid'] == automatic['xid']
                        for event in self.native.events[mark:]),
                'Disabling automatic popup transiently hid or remapped the staged automatic panel')
        self.result['steps'].append({'step': 'disable-retains-staged-automatic-panel', 'before': automatic,
                                     'after': self.preserved(), 'nativeEventBegin': mark,
                                     'nativeEventEnd': len(self.native.events)})
        manual = self.manual()
        require(not self.checked(PORTAL) and self.desk() == items, 'Manual OFF opening lost staged content')
        self.pin_item()
        self.click(PORTAL, '添加文本'); self.click(PORTAL, '待暂存文本', action=False)
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, NOTE)
        self.click(PORTAL, '保存')
        self.until(lambda: len(self.desk()) == 2, 'The real text dialog did not save its owned note')
        require(any(item.get('text') == NOTE and not item['pinned'] for item in self.desk()),
                'The unpinned note is not the exact UI input')
        self.click(PORTAL, PIN)
        self.until(lambda: self.checked(PORTAL, PIN), 'Real panel pin did not become checked')
        retained = self.preserved()
        self.gesture('disabled-held-existing-pinned-panel', preserved=retained)
        self.settings()
        require(not self.checked(SETTINGS), 'Main switch did not reflect the Portal OFF transition')
        for value in (True, False):
            mark = self.native.mark()
            self.set_switch(SETTINGS, value)
            self.require_preserved(retained)
            require(self.checked(PORTAL) == value, 'The other genuine switch did not synchronize')
            self.native.pump()
            require(not any(event['kind'] in ('map', 'unmap') and event['identity'].get('title') == PORTAL
                            for event in self.native.events[mark:]), 'Changing the switch remapped the pinned panel')
        self.leave_settings()
        self.result['steps'].append({'step': 'both-controls-preserve-pinned-and-unpinned-originals',
                                     'before': retained, 'after': self.preserved(),
                                     'pinCrop': self.capture(PORTAL, PIN, 'preserved-panel-pin'),
                                     'rowCrop': self.capture(PORTAL, '内容操作 ' + self.file.name, 'preserved-original')})
        self.hide()  # Explicit dismissal intentionally clears the panel pin, not item pins.
        self.settings(); self.set_switch(SETTINGS, True); self.leave_settings()
        self.gesture('enabled-held-hidden-nonempty')
        require(self.desk() == retained['items'], 'Hidden nonempty gesture modified staged originals')
        self.settings(); self.set_switch(SETTINGS, False); self.leave_settings()
        final = self.manual()
        require(not self.checked(PORTAL) and self.desk() == retained['items'],
                'Explicit manual OFF opening failed to retain the staged/pinned originals')
        self.result['steps'].append({'step': 'manual-open-while-off-retains-originals', 'window': final,
                                     'items': self.desk(), 'crop': self.capture(PORTAL, SWITCH, 'manual-off-retained')})
        self.original_unchanged()


def observe(args, root):
    result = {'feature': 'F032', 'status': 'failed', 'steps': [],
              'scope': 'Mapped shipping Qt application; physical independent QDrag; private Xvfb/Openbox/AT-SPI',
              'limits': ['Bounded native X11 map/focus observations, not first paint or other operating systems.',
                         'Short-drag interval is an observer bracket, not calibrated production latency.',
                         'Staging during the controlled admission wait is covered independently in tst_desk.',
                         'No test writes to application preferences or its running desk store.'],
              'binaries': {'app': identity(args.app), 'source': identity(args.source)}}
    if args.grid_receipts:
        result.update(feature='F031 external navigation receipts', functionExitCode=1, teardownExitCode=None)
    proof = None
    try:
        require(Path.cwd() == root and root.stat().st_mode & 0o077 == 0
                and Path(os.environ['HOME']).parent == root, 'Disposable private HOME is required')
        require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ
                and os.readlink('/proc/self/ns/net') != os.environ['GXDE_POPUP_OUTER_NET']
                and os.readlink('/proc/self/ns/pid') != os.environ['GXDE_POPUP_OUTER_PID'],
                'Refusing inherited host display/network/PID namespaces')
        require({name for _, name in socket.if_nameindex()} == {'lo'},
                'Private namespace has an unexpected network interface')
        with ExitStack() as stack:
            boot_display(stack, root)
            _private_environment(root)
            import dbus
            bus = dbus.SessionBus()
            daemon = dbus.Interface(bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus', introspect=False),
                                    'org.freedesktop.DBus')
            require(not daemon.NameHasOwner('org.gxde.Portal') and 'org.gxde.Portal' not in daemon.ListActivatableNames(),
                    'Unexpected external GXDE Portal service on the isolated bus')
            result['isolation'] = {'display': os.environ['DISPLAY'], 'xvfbPid': int(os.environ['GXDE_ATTACHMENT_XVFB_PID']),
                                   'network': 'private namespace; loopback only; no host configured',
                                   'pidNamespace': os.readlink('/proc/self/ns/pid'), 'inheritedDisplay': False}
            proof = Proof(args, root, stack, result)
            try:
                if args.grid_receipts:
                    from portal_grid_receipts import exercise
                    exercise(proof)
                else:
                    proof.run()
                result['status'] = 'passed'
                if args.grid_receipts:
                    result['functionExitCode'] = 0
                    save(args.artifacts / 'result.json', result)
            finally:
                proof.release_on_exit()
                proof.native.pump()
                save(args.artifacts / 'native-events.json', proof.native.events)
                result['nativeObservation'] = {'file': 'native-events.json', 'events': len(proof.native.events),
                                               'disappearedWindowReads': proof.native.bad_windows,
                                               'unexpectedXErrors': proof.native.errors,
                                               'timeDomain': 'observer CLOCK_MONOTONIC, except explicitly named serverPropertyTime'}
                result['sourceReceipt'] = 'source-transactions.jsonl'
            if args.batch_d1:
                from d1_native_controls import exercise
                results = exercise(proof, args.artifacts / 'native-controls')
                result['batchExitCodes'] = {feature: row['exitCode'] for feature, row in results.items()}
    except Exception as error:
        failure = {'type': type(error).__name__, 'message': str(error)[:1200]}
        if args.grid_receipts and result['status'] == 'passed':
            result['teardownFailure'] = failure
            result['teardownExitCode'] = 124 if isinstance(error, (sp.TimeoutExpired, TimeoutError)) else 2
        else:
            result.update(status='failed', failure=failure)
            raise
    else:
        if args.grid_receipts:
            result['teardownExitCode'] = 0
    finally:
        save(args.artifacts / 'result.json', result)
    return result


def grid_command(args, root, run, env):
    """Keep the installed bin/lib layout and run both Qt actors with the same system libraries."""
    tests = Path(__file__).resolve().parent
    prefix = args.app.parent.parent
    if args.app.parent.name == 'bin' and (prefix / 'share').is_dir():
        app = '/opt/gxde-aios/bin/' + args.app.name
        mounts = ['--ro-bind', prefix, '/opt/gxde-aios']
        if not args.gxtk7_import:
            env['QML_IMPORT_PATH'] = '/opt/gxde-aios/lib/qt6/qml'
    else:
        # CTest also passes a build-tree executable with no installation prefix.
        app = '/app/' + args.app.name
        mounts = ['--ro-bind', args.app, app]
    sdk = ['--gxtk7-import', *args.gxtk7_import] if args.gxtk7_import else []
    return ['bash', tests / 'x11-runtime.sh', *sdk, '--cap-drop', 'ALL',
            '--ro-bind', tests, '/tests', *mounts,
            '--ro-bind', args.source, '/drag', '--bind', root, root, '--chdir', root,
            '--bind', run, '/artifacts',
            *(arg for name, value in env.items() for arg in ('--setenv', name, value)),
            '--', 'sh', '-ec', 'ld.so --list "$1" >/dev/null; ld.so --list /drag >/dev/null; '
            'exec dbus-run-session -- /usr/bin/python3 -B /tests/portal_popup_x11.py --app "$@"',
            'private-grid', app, '--worker', root, '--grid-receipts',
            '--source', '/drag', '--artifacts', '/artifacts']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('app', 'source', 'artifacts'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--gxtk7-import', type=Path, nargs=2, metavar=('QML_ROOT', 'BERNESE_SONAME'),
                        help='GXTK7 import root and Bernese library for --grid-receipts')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--batch-d1', action='store_true', help='also exercise native controls and row order in this Qt process')
    group.add_argument('--grid-receipts', action='store_true', help='check external drag results on the navigation gate and tile')
    args = parser.parse_args(); os.umask(0o077)
    if args.gxtk7_import and not args.grid_receipts:
        parser.error('--gxtk7-import requires --grid-receipts')
    args.app = args.app.resolve(strict=True); args.source = args.source.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if args.worker:
        row = observe(args, args.worker.resolve(strict=True))
        if args.grid_receipts:
            sys.exit(row['teardownExitCode'])
        if any(row.get('batchExitCodes', {}).values()): sys.exit(2)
        return
    args.artifacts.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    print('Portal popup evidence:', run, flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix='gxde-popup-') as temporary:
            root = Path(temporary)
            env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
                   'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
                   'LC_MESSAGES': 'zh_CN.UTF-8', 'LANGUAGE': 'zh_CN',
                   'QT_ACCESSIBILITY': '1', 'QT_SCALE_FACTOR': '1', 'PYTHONDONTWRITEBYTECODE': '1',
                   'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0',
                   'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=' + temporary + '/no-system-bus',
                   'GXDE_POPUP_OUTER_NET': os.readlink('/proc/self/ns/net'),
                   'GXDE_POPUP_OUTER_PID': os.readlink('/proc/self/ns/pid')}
            for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
                directory = root / name; directory.mkdir(mode=0o700); env[name] = str(directory)
            env['USERPROFILE'] = env['HOME']
            if args.grid_receipts and (args.gxtk7_import or os.environ.get('GXDE_TEST_SYSROOT')):
                sp.run(grid_command(args, root, run, env), check=True, timeout=50)
            else:
                sp.run(['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '--mount-proc', '--kill-child=KILL',
                        'sh', '-ec', 'ip link set lo up; exec dbus-run-session -- "$@"', 'private-portal-popup',
                        sys.executable, '-B', str(Path(__file__).resolve()), '--worker', temporary,
                        '--app', str(args.app), '--source', str(args.source), '--artifacts', str(run),
                        *(['--batch-d1'] if args.batch_d1 else []), *(['--grid-receipts'] if args.grid_receipts else [])],
                       cwd=root, env=env, check=True, timeout=50 if args.grid_receipts else 165 if args.batch_d1 else 105)
    except (sp.SubprocessError, OSError) as error:
        path = run / 'result.json'
        feature = 'F031 external navigation receipts' if args.grid_receipts else 'F032'
        failure = json.loads(path.read_bytes()) if path.is_file() else {'feature': feature, 'steps': []}
        if args.grid_receipts and failure.get('functionExitCode') == 0:
            if not failure.get('teardownExitCode'):
                failure['teardownExitCode'] = 124 if isinstance(error, sp.TimeoutExpired) else 2
                failure['teardownFailure'] = {'type': type(error).__name__, 'code': getattr(error, 'returncode', None)}
                save(path, failure)
            sys.exit(failure['teardownExitCode'])
        failure['launcherFailure'] = {'type': type(error).__name__, 'code': getattr(error, 'returncode', None)}
        if not (failure.get('status') == 'passed' and any(failure.get('batchExitCodes', {}).values())):
            failure['status'] = 'failed'
        save(path, failure)
        raise
    print('PASS: external drag returned Ignore on both navigation surfaces' if args.grid_receipts else
          'PASS: real UI switches gate external drags without losing focus, manual access or staged originals', flush=True)


if __name__ == '__main__':
    main()
