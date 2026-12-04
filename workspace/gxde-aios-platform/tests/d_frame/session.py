#!/usr/bin/python3
"""Bounded real-WM decoration witness; never connects to an inherited display/bus.

Build only the leaf target:
  cmake -S tests/d_frame -B <private-build> -G Ninja
  cmake --build <private-build> --target d_frame_client -j2
Run with /usr/bin/python3 session.py --client <private-build>/d_frame_client
  --kwin-root <extracted-kwin-root> --breeze-root <extracted-breeze-root>
  --schemes <data-dir-containing-color-schemes> --out <fresh-private-directory>

Requires unshare/mount, Xvfb, Openbox, Python Pillow and python3-dbus. KWin and
Breeze are supplied read-only, not installed. --renderer-probe uses xmessage
instead of the product client and proves ONLY renderer startup/native frames.
For guard cases use --mode kwin --guard no-xres|foreign-display|oxygen. Supply
the no-XRes client for the first, and --oxygen-root for the actual Oxygen plugin.
All private configuration is written BEFORE starting a WM; there is no live
settings mutation, fake capability advertisement, or self-drawn decoration.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import select
import shlex
import signal
import subprocess as sp
import time
import traceback
import xml.etree.ElementTree as ET

from PIL import ImageGrab, ImageStat

SCHEME = '_KDE_NET_WM_COLOR_SCHEME'
LEGACY = ('_DEEPIN_CHAMELEON', '_DEEPIN_CHAMELEON_THEME', '_DEEPIN_THEME', '_GTK_THEME_VARIANT', '_XSETTINGS_SETTINGS')
NAMESPACES = ('net', 'mnt', 'pid', 'ipc')


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def until(reason, predicate, timeout=7):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError('Timed out: ' + reason)


def line(stream, timeout=7):
    require(select.select([stream], [], [], timeout)[0], 'Timed out waiting for child output')
    value = stream.readline()
    require(value, 'Child closed its output')
    return value.decode().strip()


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except sp.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


class ClientMessage(C.Structure):
    _fields_ = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int),
                ('display', C.c_void_p), ('window', C.c_ulong), ('message_type', C.c_ulong),
                ('format', C.c_int), ('data', C.c_long * 5)]


class XEvent(C.Union):
    _fields_ = [('client', ClientMessage), ('pad', C.c_long * 24)]


class Native:
    """Read native geometry/properties; only activation and explicit client inputs write X11."""
    def __init__(self):
        self.x = C.CDLL('libX11.so.6')
        p, u, i = C.c_void_p, C.c_ulong, C.c_int
        signatures = {
            'XOpenDisplay': ([C.c_char_p], p), 'XDefaultRootWindow': ([p], u),
            'XCloseDisplay': ([p], i), 'XFlush': ([p], i), 'XSync': ([p, i], i),
            'XInternAtom': ([p, C.c_char_p, i], u), 'XGetAtomName': ([p, u], p),
            'XFree': ([p], i),
            'XGetWindowProperty': ([p, u, u, C.c_long, C.c_long, i, u, C.POINTER(u),
                                    C.POINTER(i), C.POINTER(u), C.POINTER(u), C.POINTER(p)], i),
            'XGetGeometry': ([p, u, C.POINTER(u), C.POINTER(i), C.POINTER(i),
                              C.POINTER(C.c_uint), C.POINTER(C.c_uint), C.POINTER(C.c_uint),
                              C.POINTER(C.c_uint)], i),
            'XTranslateCoordinates': ([p, u, u, i, i, C.POINTER(i), C.POINTER(i), C.POINTER(u)], i),
            'XQueryTree': ([p, u, C.POINTER(u), C.POINTER(u), C.POINTER(C.POINTER(u)),
                            C.POINTER(C.c_uint)], i),
            'XSendEvent': ([p, u, i, C.c_long, C.POINTER(XEvent)], i),
            'XChangeProperty': ([p, u, u, u, i, i, p, i], i),
            'XWarpPointer': ([p, u, u, i, i, C.c_uint, C.c_uint, i, i], i),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.x, name)
            function.argtypes, function.restype = arguments, result
        self.display = self.x.XOpenDisplay(None)
        require(self.display, 'Cannot open private Xvfb')
        self.root = self.x.XDefaultRootWindow(self.display)
        self.x.XWarpPointer(self.display, 0, self.root, 0, 0, 0, 0, 1340, 740)
        self.x.XFlush(self.display)

    def close(self):
        self.x.XCloseDisplay(self.display)

    def atom(self, name, create=False):
        return self.x.XInternAtom(self.display, name.encode(), not create)

    def atom_name(self, atom):
        pointer = self.x.XGetAtomName(self.display, atom)
        require(pointer, 'Invalid native atom')
        try:
            return C.string_at(pointer).decode()
        finally:
            self.x.XFree(pointer)

    def prop(self, window, name):
        atom = self.atom(name)
        if not atom:
            return None
        kind, size, count, remaining = C.c_ulong(), C.c_int(), C.c_ulong(), C.c_ulong()
        pointer = C.c_void_p()
        status = self.x.XGetWindowProperty(self.display, window, atom, 0, 16384, False, 0,
                                           C.byref(kind), C.byref(size), C.byref(count),
                                           C.byref(remaining), C.byref(pointer))
        require(status == 0 and remaining.value == 0, 'Unreadable/truncated X property: ' + name)
        try:
            if not kind.value:
                return None
            value = {'type': self.atom_name(kind.value), 'format': size.value}
            if size.value == 32:
                value['values'] = list(C.cast(pointer, C.POINTER(C.c_ulong))[:count.value])
            else:
                raw = C.string_at(pointer, count.value * size.value // 8)
                value['hex'] = raw.hex()
                if size.value == 8:
                    value['text'] = raw.decode('utf-8', errors='replace')
            return value
        finally:
            if pointer:
                self.x.XFree(pointer)

    def values(self, window, name):
        return (self.prop(window, name) or {}).get('values', [])

    def active(self):
        return next(iter(self.values(self.root, '_NET_ACTIVE_WINDOW')), 0)

    def activate(self, window):
        event = XEvent()
        event.client.type = 33
        event.client.send_event = True
        event.client.display = self.display
        event.client.window = window
        event.client.message_type = self.atom('_NET_ACTIVE_WINDOW')
        event.client.format = 32
        event.client.data[0], event.client.data[1], event.client.data[2] = 2, 0, self.active()
        require(self.x.XSendEvent(self.display, self.root, False, (1 << 20) | (1 << 19),
                                  C.byref(event)), 'EWMH activation request failed')
        self.x.XFlush(self.display)
        until('stable active window', lambda: self.active() == window)
        time.sleep(.30)  # Let genuine decoration activation animation settle.

    def seed_previous(self, window, path):
        require(window != self.root, 'Never write root properties')
        data = os.fsencode(path)
        self.x.XChangeProperty(self.display, window, self.atom(SCHEME, True), self.atom('STRING', True),
                               8, 0, C.c_char_p(data), len(data))
        self.x.XSync(self.display, False)

    def geometry(self, window):
        root, child = C.c_ulong(), C.c_ulong()
        x, y, rx, ry = C.c_int(), C.c_int(), C.c_int(), C.c_int()
        width, height, border, depth = (C.c_uint() for _ in range(4))
        require(self.x.XGetGeometry(self.display, window, C.byref(root), C.byref(x), C.byref(y),
                                    C.byref(width), C.byref(height), C.byref(border), C.byref(depth)),
                'Native geometry unavailable')
        require(self.x.XTranslateCoordinates(self.display, window, self.root, 0, 0,
                                             C.byref(rx), C.byref(ry), C.byref(child)), 'No root coordinates')
        return [rx.value, ry.value, width.value, height.value]

    def parent(self, window):
        root, parent, count = C.c_ulong(), C.c_ulong(), C.c_uint()
        children = C.POINTER(C.c_ulong)()
        require(self.x.XQueryTree(self.display, window, C.byref(root), C.byref(parent),
                                  C.byref(children), C.byref(count)), 'Native parent unavailable')
        if children:
            self.x.XFree(children)
        return parent.value

    def frame(self, window):
        until('mapped decorated client', lambda: window in self.values(self.root, '_NET_CLIENT_LIST')
              and len(self.values(window, '_NET_FRAME_EXTENTS')) == 4)
        extents = self.values(window, '_NET_FRAME_EXTENTS')
        left, right, top, bottom = extents
        require(top >= 12, 'No real titlebar: frame extents are insufficient')
        geometry = self.geometry(window)
        ancestors, parent = [], self.parent(window)
        while parent and parent != self.root:
            require(len(ancestors) < 8, 'Unexpected native frame hierarchy')
            ancestors.append({'xid': parent, 'geometry': self.geometry(parent)})
            parent = self.parent(parent)
        require(ancestors, 'WM has not reparented this client into a native frame')
        x, y, width, height = geometry
        frame = [x - left, y - top, width + left + right, height + top + bottom]
        fx, fy, fw, fh = ancestors[-1]['geometry']
        require(fx <= frame[0] and fy <= frame[1] and fx + fw >= x + width + right
                and fy + fh >= y + height + bottom, 'Extents are not inside the actual native frame')
        # Avoid icons, buttons, corners, and the bottom separator. Text is tolerated
        # by a modal-color sample rather than selected pixels or a property oracle.
        region = [x + 44, y - top + 3, x + width - 120, y - 3]
        require(region[0] < region[2] and region[1] < region[3] <= y,
                'Sampling rectangle must be entirely outside the client')
        return {'xid': window, 'clientGeometry': geometry, 'nativeAncestors': ancestors,
                'frameGeometry': frame, 'extents': extents, 'sampleBox': region,
                'schemeProperty': self.prop(window, SCHEME),
                'pidProperty': self.prop(window, '_NET_WM_PID'),
                'legacyProperties': {name: self.prop(window, name) for name in LEGACY},
                'motifHints': self.prop(window, '_MOTIF_WM_HINTS'),
                'windowType': self.prop(window, '_NET_WM_WINDOW_TYPE')}

    def manager(self):
        check = self.values(self.root, '_NET_SUPPORTING_WM_CHECK')
        if not check:
            return None
        support = check[0]
        require(self.values(support, '_NET_SUPPORTING_WM_CHECK') == [support], 'WM check is not self-referential')
        return {'supportWindow': support, 'name': self.prop(support, '_NET_WM_NAME'),
                'pid': self.prop(support, '_NET_WM_PID'),
                'supportedAtoms': [self.atom_name(a) for a in self.values(self.root, '_NET_SUPPORTED')],
                'legacyRootProperties': {name: self.prop(self.root, name) for name in LEGACY}}


def pixels(image, box):
    crop = image.crop(box).convert('RGB')
    count, rgb = max(crop.getcolors(crop.width * crop.height), key=lambda item: item[0])
    return {'modalRgb': list(rgb), 'modalFraction': count / (crop.width * crop.height),
            'meanRgb': ImageStat.Stat(crop).mean, 'sha256': hashlib.sha256(crop.tobytes()).hexdigest()}


def capture(native, windows, active, destination):
    native.activate(active)
    frames = {name: native.frame(window) for name, window in windows.items()}
    samples, previous = [], None
    end = time.monotonic() + 4
    while time.monotonic() < end:
        before = native.active()
        image = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
        after = native.active()
        measurements = {name: pixels(image, frame['sampleBox']) for name, frame in frames.items()}
        signature = [measurements[name]['sha256'] for name in sorted(frames)]
        if before != active or after != active or signature != previous:
            samples = []
        if before == active == after:
            samples.append({'activeBefore': before, 'activeAfter': after, 'pixels': measurements})
        previous = signature
        if len(samples) == 3:
            break
        time.sleep(.08)
    require(len(samples) == 3, 'Decoration pixels/activation did not stabilize for three consecutive samples')
    image.save(destination)
    for name, frame in frames.items():
        frame['pixels'] = samples[-1]['pixels'][name]
        frame['active'] = frame['xid'] == active
        x, y, width, height = frame['clientGeometry']
        frame['clientCenterRgb'] = list(image.getpixel((x + width // 2, y + height // 2)))
        require(all(v >= 0 for v in frame['sampleBox']) and frame['sampleBox'][2] <= image.width
                and frame['sampleBox'][3] <= image.height, 'Frame sample outside private screen')
    return {'activeWindow': active, 'windows': frames, 'stableSamples': samples, 'screenshot': destination.name}


class Actor:
    def __init__(self, stack, executable, role, root):
        self.process = sp.Popen([str(executable), role], stdin=sp.PIPE, stdout=sp.PIPE,
                                stderr=stack.enter_context((root / (role + '.log')).open('w')))
        stack.callback(stop, self.process)
        self.ready = self.receive()
        require(self.ready['op'] == 'ready', 'Actor did not announce readiness')

    def receive(self):
        reply = json.loads(line(self.process.stdout))
        require('error' not in reply, 'Actor protocol error: ' + str(reply))
        return reply

    def command(self, op, **values):
        self.process.stdin.write((json.dumps(dict(op=op, **values)) + '\n').encode())
        self.process.stdin.flush()
        return self.receive()


def config_hashes(root):
    return {str(p.relative_to(root / 'config')): digest(p) for p in sorted((root / 'config').rglob('*'))
            if p.is_file() and p.name in ('kwinrc', 'kdeglobals', 'breezerc', 'openbox.xml')}


def assert_results(result):
    stages = {row['name']: row for row in result['stages']}
    checks = {}

    def frame(stage, role, active=True):
        view = role if active else ('control' if role == 'target' else 'target')
        return stages[stage][view + 'Active']['windows'][role]

    def rgb(stage, role='target', active=True):
        return frame(stage, role, active)['pixels']['modalRgb']

    def same(a, b):
        return max(abs(x - y) for x, y in zip(a, b)) <= 3

    def equal_pixels(a, b, role='target'):
        return all(same(rgb(a, role, state), rgb(b, role, state)) for state in (True, False))

    supported = result['mode'] == 'kwin' and result['guard'] is None
    expected = 'Ok' if supported else 'Unsupported'
    explicit = ('light', 'dark', 'dark-before-recreate', 'recreated', 'previous-light')
    checks['explicitStatus'] = all(stages[s]['actor']['status']['code'] == expected for s in explicit)
    checks['followStatus'] = all(stages[s]['actor']['status']['code'] == 'Ok'
                                 for s in ('follow', 'follow-after-recreate', 'previous-follow'))
    checks['unrelatedProcess'] = stages['baseline']['actor']['pid'] != result['controlActor']['pid']
    checks['controlNeverCallsWindowEffects'] = result['controlActor']['requests'] == []
    checks['controlPropertyPreserved'] = all(frame(s, 'control')['schemeProperty'] ==
                                           frame('baseline', 'control')['schemeProperty'] for s in stages)
    checks['controlPixelsPreservedSameActivity'] = all(equal_pixels(s, 'baseline', 'control') for s in stages)
    checks['noLegacyHintsAdded'] = all(frame(s, role)['legacyProperties'] == frame('baseline', role)['legacyProperties']
                                       for s in stages for role in ('target', 'control'))
    checks['nativeFramePolicyUnchanged'] = all(frame(s, role)['motifHints'] == frame('baseline', role)['motifHints']
                                               and frame(s, role)['windowType'] == frame('baseline', role)['windowType']
                                               for s in stages for role in ('target', 'control'))
    checks['clientPixelsRemainClientOnly'] = all(frame(s, role)['clientCenterRgb'] == [18, 164, 186]
                                                 for s in stages for role in ('target', 'control'))
    checks['followRestoresAbsentProperty'] = all(frame(s, 'target')['schemeProperty'] is None
                                                 for s in ('baseline', 'follow', 'follow-after-recreate'))
    checks['followRestoresPixels'] = equal_pixels('follow', 'baseline') and equal_pixels('follow-after-recreate', 'baseline')
    checks['previousPropertyPreservedExactly'] = (frame('previous-follow', 'target')['schemeProperty'] ==
                                                  frame('previous', 'target')['schemeProperty'])
    checks['previousPixelsRestored'] = equal_pixels('previous-follow', 'previous')
    recreated, old = stages['recreated']['actor'], stages['dark-before-recreate']['actor']
    checks['surfaceActuallyRecreated'] = recreated['xid'] != old['xid'] and recreated['generation'] > old['generation']
    checks['surfaceCreatedReapplies'] = (len(recreated['requests']) == len(old['requests']) + 1
                                        and recreated['requests'][-1]['reason'] == 'surface-created')
    checks['recreatedFrameMatchesDark'] = equal_pixels('recreated', 'dark')
    checks['privateSettingsUnchangedWhileTesting'] = result['configBefore'] == result['configAfter']
    checks['rootCapabilitiesUnchanged'] = (result['managerBefore']['supportedAtoms'] == result['managerAfter']['supportedAtoms']
                                          and result['managerBefore']['legacyRootProperties'] == result['managerAfter']['legacyRootProperties'])
    if supported:
        checks['breezeHasMeasuredFlatBackground'] = all(frame(s, role, state)['pixels']['modalFraction'] >= .30
            for s in stages for role in ('target', 'control') for state in (True, False))
        luminance = lambda color: sum(a * b for a, b in zip(color, (.2126, .7152, .0722)))
        checks['realLightDarkContrastSameActivity'] = all(luminance(rgb('light', active=state)) > 160
            and luminance(rgb('dark', active=state)) < 100
            and luminance(rgb('light', active=state)) - luminance(rgb('dark', active=state)) > 70
            for state in (True, False))
        checks['previousOverrideIsVisiblyLight'] = equal_pixels('previous-light', 'light')
        checks['previousSchemeWasVisiblyDark'] = equal_pixels('previous', 'dark')
        checks['defaultTargetMatchesUnrelatedControlSameActivity'] = all(
            same(rgb('baseline', 'target', state), rgb('baseline', 'control', state)) for state in (True, False))
    else:
        # A preexisting external hint may affect a genuine decorator even when this
        # client cannot verify it. Compare with the pixels before *our* request.
        checks['unsupportedPixelsRemainNativeDefault'] = all(
            frame(s, 'target', state)['pixels']['sha256'] ==
            frame('previous' if s.startswith('previous') else 'baseline', 'target', state)['pixels']['sha256']
            for s in stages for state in (True, False))
        checks['unsupportedDoesNotWriteProperty'] = all(frame(s, 'target')['schemeProperty'] is None
            for s in ('light', 'dark', 'dark-before-recreate', 'recreated'))
        checks['unsupportedPreservesPreviousProperty'] = frame('previous-light', 'target')['schemeProperty'] == frame('previous', 'target')['schemeProperty']
    result['checks'] = checks
    require(all(checks.values()), 'Failed assertions: ' + ', '.join(k for k, v in checks.items() if not v))


def start_display(stack, root, log_name):
    reader, writer = os.pipe()
    with os.fdopen(reader, 'rb', buffering=0) as stream:
        try:
            process = sp.Popen(['Xvfb', '-displayfd', str(writer), '-screen', '0', '1360x760x24',
                                '-nolisten', 'tcp', '-noreset', '-ac'], pass_fds=(writer,),
                               stdout=stack.enter_context((root / log_name).open('w')), stderr=sp.STDOUT)
            stack.callback(stop, process)
        finally:
            os.close(writer)
        number = line(stream)
    require(number.isdigit(), 'Xvfb did not allocate a private display')
    return ':' + number


def worker(args):
    root = args.out
    result = {'mode': args.mode, 'guard': args.guard, 'rendererProbeOnly': args.renderer_probe, 'stages': [], 'passed': False,
              'claims': 'Pixels are sampled outside genuine reparented native clients; properties alone never prove a color.'}
    try:
        with contextlib.ExitStack() as stack:
            ns = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
            outer = json.loads(os.environ['D_FRAME_OUTER_NS'])
            require(all(ns[name] != outer[name] for name in NAMESPACES), 'Private namespaces mandatory')
            require(os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:path=/run/d-frame/bus'),
                    'Not the private bus')
            result['isolation'] = {'namespaces': ns, 'outerNamespaces': outer, 'environment': dict(os.environ)}
            os.environ['DISPLAY'] = start_display(stack, root, 'xvfb.log')
            result['isolation']['display'] = os.environ['DISPLAY']
            native = Native()
            stack.callback(native.close)
            manager_env = dict(os.environ)
            if args.mode == 'kwin':
                kwin, breeze = root / 'inputs/kwin', root / 'inputs/breeze'
                plugin_root = root / 'inputs/oxygen' if args.guard == 'oxygen' else breeze
                plugin = 'org.kde.oxygen' if args.guard == 'oxygen' else 'org.kde.breeze'
                libs = [str(p / 'usr/lib/x86_64-linux-gnu') for p in dict.fromkeys((plugin_root, breeze, kwin))]
                manager_env.update(LD_LIBRARY_PATH=':'.join(libs), QT_PLUGIN_PATH=':'.join(p + '/qt6/plugins' for p in libs),
                                   LIBGL_ALWAYS_SOFTWARE='1')
                argv = [str(kwin / 'usr/bin/kwin_x11')]
            else:
                argv = ['/usr/bin/openbox', '--sm-disable', '--config-file', str(root / 'config/openbox.xml')]
            manager = sp.Popen(argv, env=manager_env, stdout=stack.enter_context((root / 'wm.log').open('w')), stderr=sp.STDOUT)
            stack.callback(stop, manager)

            def ready():
                require(manager.poll() is None, 'Genuine WM exited during startup; see wm.log')
                return native.manager()

            result['managerBefore'] = until('genuine window manager', ready)
            name = (result['managerBefore']['name'] or {}).get('text', '')
            require(('KWin' if args.mode == 'kwin' else 'Openbox').lower() in name.lower(), 'Unexpected actual manager')
            executable = Path(os.readlink(f'/proc/{manager.pid}/exe'))
            result['managerProcess'] = {'pid': manager.pid, 'argv': argv, 'exe': str(executable),
                                        'sha256': digest(executable), 'environment': manager_env}
            if args.mode == 'kwin':
                import dbus
                bus = dbus.SessionBus()
                owner_pid = bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus').GetConnectionUnixProcessID(
                    'org.kde.KWin', dbus_interface='org.freedesktop.DBus')
                require(int(owner_pid) == manager.pid, 'Support information is not from the launched KWin')
                support = str(bus.get_object('org.kde.KWin', '/KWin').supportInformation(dbus_interface='org.kde.KWin'))
                (root / 'kwin-support.txt').write_text(support)
                maps = Path(f'/proc/{manager.pid}/maps').read_text()
                (root / 'wm-maps.txt').write_text(maps)
                loaded = sorted({row.split()[-1] for row in maps.splitlines() if plugin + '.so' in row})
                expected = plugin_root / 'usr/lib/x86_64-linux-gnu/qt6/plugins/org.kde.kdecoration3' / (plugin + '.so')
                require('Plugin: ' + plugin + '\n' in support and str(expected) in loaded,
                        'Both the actual support report and mapped decoration must match ' + plugin)
                result['renderer'] = {'plugin': plugin, 'loadedPaths': loaded,
                                      'sha256': digest(expected), 'supportInformation': 'kwin-support.txt',
                                      'processMaps': 'wm-maps.txt', 'dbusOwnerPid': int(owner_pid)}
                if args.guard == 'foreign-display':
                    # A real KWin/Breeze owns the shared private bus on the first X
                    # server. The target and its genuine Openbox frame live on another.
                    result['foreignKWin'] = {'display': os.environ['DISPLAY'], 'manager': result['managerBefore'],
                                              'process': result['managerProcess'], 'renderer': result['renderer']}
                    bus_manager = manager
                    os.environ['DISPLAY'] = start_display(stack, root, 'target-xvfb.log')
                    result['isolation']['display'] = os.environ['DISPLAY']
                    require(os.environ['DISPLAY'] != result['foreignKWin']['display'], 'Distinct X servers required')
                    native = Native()
                    stack.callback(native.close)
                    argv = ['/usr/bin/openbox', '--sm-disable', '--config-file', str(root / 'config/openbox.xml')]
                    manager = sp.Popen(argv, stdout=stack.enter_context((root / 'target-wm.log').open('w')), stderr=sp.STDOUT)
                    stack.callback(stop, manager)
                    result['managerBefore'] = until('target display manager', ready)
                    require(result['managerBefore']['name']['text'] == 'Openbox' and bus_manager.pid != manager.pid,
                            'The bus must not identify the WM on the target display')
                    executable = Path(os.readlink(f'/proc/{manager.pid}/exe'))
                    result['managerProcess'] = {'pid': manager.pid, 'argv': argv, 'exe': str(executable), 'sha256': digest(executable)}
                    result['renderer'] = {'implementation': 'Openbox built-in native decoration', 'exeSha256': digest(executable)}
            else:
                result['renderer'] = {'implementation': 'Openbox built-in native decoration',
                                      'exeSha256': digest(executable), 'config': 'config/openbox.xml'}
            if args.renderer_probe:
                result['configBefore'] = config_hashes(root)
                windows = {}
                for role, x in (('target', 90), ('control', 760)):
                    process = sp.Popen(['/usr/bin/xmessage', '-title', 'D-FRAME ' + role,
                                        '-geometry', f'440x260+{x}+180', 'External native decoration probe'],
                                       stdout=sp.DEVNULL, stderr=stack.enter_context((root / (role + '.log')).open('w')))
                    stack.callback(stop, process)

                    def find():
                        require(process.poll() is None, 'xmessage renderer probe exited')
                        for window in native.values(native.root, '_NET_CLIENT_LIST'):
                            title = native.prop(window, '_NET_WM_NAME') or native.prop(window, 'WM_NAME') or {}
                            if title.get('text') == 'D-FRAME ' + role:
                                return window
                        return None

                    windows[role] = until('external probe window', find)
                result['stages'].append({'name': 'renderer-only',
                    'targetActive': capture(native, windows, windows['target'], root / 'probe-target-active.png'),
                    'controlActive': capture(native, windows, windows['control'], root / 'probe-control-active.png')})
            else:
                executable = root / 'inputs/client' / args.client.name
                control = Actor(stack, executable, 'control', root)
                if args.mode == 'kwin':
                    # KWin saves its initial output layout asynchronously. Wait before
                    # creating the target so the full kwinrc hash remains meaningful.
                    until('KWin saved its initial private output layout',
                          lambda: '\ntiles=' in (root / 'config/kwinrc').read_text(), timeout=15)
                result['configBefore'] = config_hashes(root)
                target = Actor(stack, executable, 'target', root)
                windows = {'target': target.ready['xid'], 'control': control.ready['xid']}

                def stage(name, reply):
                    windows['target'] = reply['xid']
                    row = {'name': name, 'actor': reply,
                           'targetActive': capture(native, windows, windows['target'], root / (name + '-target-active.png')),
                           'controlActive': capture(native, windows, windows['control'], root / (name + '-control-active.png'))}
                    result['stages'].append(row)
                    save(root / 'observation.json', result)

                stage('baseline', target.ready)
                for preference in ('light', 'dark', 'follow'):
                    stage(preference, target.command('set', scheme=preference))
                stage('dark-before-recreate', target.command('set', scheme='dark'))
                stage('recreated', target.command('recreate'))
                stage('follow-after-recreate', target.command('set', scheme='follow'))
                native.seed_previous(windows['target'], root / 'inputs/schemes/color-schemes/BreezeDark.colors')
                stage('previous', target.command('snapshot'))
                stage('previous-light', target.command('set', scheme='light'))
                stage('previous-follow', target.command('set', scheme='follow'))
                result['controlActor'] = control.command('snapshot')
                for actor in (target, control):
                    actor.command('quit')
                    require(actor.process.wait(timeout=3) == 0, 'Qt actor did not exit cleanly')
            result['managerAfter'] = native.manager()
            result['configAfter'] = config_hashes(root)
            require(manager.poll() is None, 'WM exited before completion')
            if args.guard == 'foreign-display':
                require(bus_manager.poll() is None, 'Foreign KWin left before completing the identity test')
            if not args.renderer_probe:
                assert_results(result)
            result['passed'] = True
    except Exception as error:
        result['error'] = str(error)
        result['traceback'] = traceback.format_exc()
    save(root / 'observation.json', result)
    print(json.dumps({'mode': args.mode, 'passed': result['passed'], 'error': result.get('error')}), flush=True)
    return 0 if result['passed'] else 1


def launch(args, root, mode):
    root.mkdir(mode=0o700)
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'QT_QPA_PLATFORM': 'xcb',
           'QT_SCALE_FACTOR': '1', 'QT_ACCESSIBILITY': '0', 'NO_AT_BRIDGE': '1', 'GSETTINGS_BACKEND': 'memory',
           'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1', 'XDG_CURRENT_DESKTOP': 'D-FRAME-PRIVATE',
           'D_FRAME_OUT': str(root), 'D_FRAME_OUTER_NS': json.dumps({n: os.readlink('/proc/self/ns/' + n) for n in NAMESPACES}),
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/d-frame/no-system-bus'}
    for key, leaf in (('HOME', 'home'), ('XDG_CONFIG_HOME', 'config'), ('XDG_CACHE_HOME', 'cache'),
                      ('XDG_STATE_HOME', 'state'), ('XDG_DATA_HOME', 'data'), ('XDG_RUNTIME_DIR', 'runtime'),
                      ('XDG_CONFIG_DIRS', 'empty-config'), ('TMPDIR', 'tmp')):
        (root / leaf).mkdir(mode=0o700)
        env[key] = str(root / leaf)
    # sockaddr_un is short; /run is replaced inside the private mount namespace.
    env['XDG_RUNTIME_DIR'] = '/run/d-frame'
    (root / 'runtime/authority').touch()
    env['XAUTHORITY'] = str(root / 'runtime/authority')
    inputs = {'fixture': Path(__file__).resolve().parent, 'schemes': args.schemes}
    if args.client:
        inputs['client'] = args.client.parent
    if mode == 'kwin':
        inputs.update(kwin=args.kwin_root, breeze=args.breeze_root)
    if args.guard == 'oxygen':
        inputs['oxygen'] = args.oxygen_root
    data_dirs = [str(root / 'inputs/schemes')]
    if mode == 'kwin':
        data_dirs += [str(root / 'inputs/kwin/usr/share'), str(root / 'inputs/breeze/usr/share')]
    env['XDG_DATA_DIRS'] = ':'.join(data_dirs + ['/usr/share'])
    bus = ET.Element('busconfig')
    ET.SubElement(bus, 'type').text = 'session'
    ET.SubElement(bus, 'listen').text = 'unix:path=/run/d-frame/bus'
    ET.SubElement(bus, 'auth').text = 'EXTERNAL'
    policy = ET.SubElement(bus, 'policy', context='default')
    ET.SubElement(policy, 'allow', send_destination='*')
    ET.SubElement(policy, 'allow', receive_sender='*')
    ET.SubElement(policy, 'allow', own='*')
    # No host service-activation directories: KWin cannot start personal daemons.
    ET.ElementTree(bus).write(root / 'bus.conf', encoding='utf-8', xml_declaration=True)
    (root / 'config/kdeglobals').write_bytes((args.schemes / 'color-schemes/BreezeLight.colors').read_bytes())
    plugin = 'org.kde.oxygen' if args.guard == 'oxygen' else 'org.kde.breeze'
    (root / 'config/kwinrc').write_text(f'[Compositing]\nEnabled=false\n[org.kde.kdecoration2]\nlibrary={plugin}\nNoPlugin=false\n[Windows]\nFocusPolicy=ClickToFocus\n')
    (root / 'config/openbox.xml').write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><theme><name>Clearlooks</name><titleLayout>NLIMC</titleLayout></theme><focus><focusNew>yes</focusNew></focus></openbox_config>\n')
    worker_args = ['/usr/bin/python3', str(root / 'inputs/fixture/session.py'), '--worker', '--mode', mode,
                   '--out', str(root), '--schemes', str(root / 'inputs/schemes')]
    if args.guard:
        worker_args += ['--guard', args.guard]
    if args.renderer_probe:
        worker_args.append('--renderer-probe')
    if args.client:
        worker_args += ['--client', str(root / 'inputs/client' / args.client.name)]
    mounts = []
    for name, source in inputs.items():
        destination = root / 'inputs' / name
        destination.mkdir(parents=True)
        mounts += ['mount --bind ' + shlex.join([str(source), str(destination)]),
                   'mount -o remount,bind,ro ' + shlex.quote(str(destination))]
    mounts += ['mount -t tmpfs -o mode=1777 tmpfs /tmp', 'mkdir -m 1777 /tmp/.X11-unix',
               'mount -t tmpfs -o mode=0755 tmpfs /run', 'mount -t tmpfs -o mode=1777 tmpfs /dev/shm']
    mounts += ['mkdir -m 0700 /run/d-frame',
               'mount --bind ' + shlex.join([str(root / 'runtime'), '/run/d-frame'])]
    command = ['dbus-run-session', '--config-file', str(root / 'bus.conf'), '--'] + worker_args
    shell = '; '.join(mounts) + '; exec ' + shlex.join(command)
    argv = ['unshare', '--user', '--map-root-user', '--net', '--ipc', '--mount', '--propagation', 'private',
            '--pid', '--fork', '--mount-proc', '--kill-child=KILL', 'sh', '-ec', shell]
    save(root / 'invocation.json', {'argv': argv, 'environment': env, 'readonlyInputs': {k: str(v) for k, v in inputs.items()},
                                  'timeoutSeconds': 30 if args.renderer_probe else 90})
    with (root / 'launcher.log').open('w') as log:
        process = sp.Popen(argv, env=env, cwd=root, stdout=log, stderr=sp.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=30 if args.renderer_probe else 90)
        except sp.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)
            code = 124
    save(root / 'launcher-result.json', {'exitCode': code})
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--client', type=Path)
    parser.add_argument('--kwin-root', type=Path)
    parser.add_argument('--breeze-root', type=Path)
    parser.add_argument('--schemes', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--mode', choices=('both', 'kwin', 'openbox'), default='both')
    parser.add_argument('--guard', choices=('no-xres', 'foreign-display', 'oxygen'))
    parser.add_argument('--oxygen-root', type=Path)
    parser.add_argument('--renderer-probe', action='store_true')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    if args.worker:
        return worker(args)
    require(args.renderer_probe or args.client, '--client is required except in renderer-only mode')
    require(not args.guard or (args.mode == 'kwin' and not args.renderer_probe), 'Guard cases require the real KWin session and client')
    if args.guard == 'oxygen':
        require(args.oxygen_root is not None, 'Supply --oxygen-root with the genuine Oxygen decoration')
        args.oxygen_root = args.oxygen_root.resolve(strict=True)
    args.out = args.out.resolve()
    require(not any(args.out.is_relative_to(p) for p in (Path('/tmp'), Path('/run'), Path('/dev/shm'))),
            'Output must be outside the tmpfs-covered host socket/runtime paths')
    args.schemes = args.schemes.resolve(strict=True)
    for scheme in ('BreezeLight', 'BreezeDark'):
        require((args.schemes / 'color-schemes' / (scheme + '.colors')).is_file(), 'Missing real scheme: ' + scheme)
    if args.client:
        args.client = args.client.resolve(strict=True)
        if args.guard == 'no-xres':
            dynamic = sp.check_output(['readelf', '-d', str(args.client)], text=True)
            require('libxcb-res.so' not in dynamic, 'Use a client actually built without xcb-res')
    if args.mode != 'openbox':
        require(args.kwin_root and args.breeze_root, 'Explicit read-only KWin and Breeze roots required')
        args.kwin_root, args.breeze_root = args.kwin_root.resolve(strict=True), args.breeze_root.resolve(strict=True)
        require((args.kwin_root / 'usr/bin/kwin_x11').is_file(), 'No genuine kwin_x11 in supplied root')
        require((args.breeze_root / 'usr/lib/x86_64-linux-gnu/qt6/plugins/org.kde.kdecoration3/org.kde.breeze.so').is_file(),
                'No genuine Breeze KDecoration3 plug-in in supplied root')
    require(not args.out.is_relative_to(Path(__file__).resolve().parent), 'Evidence must not be stored among fixture sources')
    args.out.mkdir(mode=0o700)
    manifest = {'rendererProbeOnly': args.renderer_probe, 'guard': args.guard, 'source': str(Path(__file__).resolve()),
                'fixtureFiles': {p.name: digest(p) for p in Path(__file__).resolve().parent.iterdir() if p.is_file()},
                'schemeFiles': {p.name: digest(p) for p in (args.schemes / 'color-schemes').glob('Breeze*.colors')},
                'runs': []}
    if args.client:
        manifest['client'] = {'path': str(args.client), 'sha256': digest(args.client)}
        linkage = args.client.parent / 'd-frame-linkage.txt'
        require(linkage.is_file(), 'Build client with this leaf CMake target; linkage receipt required')
        manifest['linkage'] = linkage.read_text()
        library = next(Path(row.partition('=')[2]) for row in linkage.read_text().splitlines() if row.startswith('WindowEffects='))
        manifest['windowEffectsArchive'] = {'path': str(library), 'sha256': digest(library)}
        manifest['buildAssociation'] = 'Actual production CMake target; caller must rebuild after product edits.'
    save(args.out / 'manifest.json', manifest)
    for mode in (('kwin', 'openbox') if args.mode == 'both' else (args.mode,)):
        code = launch(args, args.out / mode, mode)
        manifest['runs'].append({'mode': mode, 'exitCode': code})
        save(args.out / 'manifest.json', manifest)
    passed = all(row['exitCode'] == 0 for row in manifest['runs'])
    print(json.dumps({'out': str(args.out), 'passed': passed, 'rendererProbeOnly': args.renderer_probe}), flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
