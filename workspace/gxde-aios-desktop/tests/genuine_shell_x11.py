#!/usr/bin/python3
"""Witness the shipping --chat window, never a gallery or a personal desktop.

Usage: /usr/bin/python3 -B tests/genuine_shell_x11.py --app /absolute/app-ELF \
    --qml-root /absolute/import-root --sdk /absolute/prefix --artifacts /new/output \
    [--compositor /absolute/private/xcompmgr]

The import root must contain QtQuick/Controls/Gxde/qmldir and its real DSOs;
--sdk supplies the Qt/GXTK/Bernese runtime library/plugin prefix. Prerequisites:
Python 3.11+, python3-pil, python3-dbus, Xvfb, Openbox, xcompmgr, xdotool,
x11-utils, dbus, util-linux, iproute2, Mesa software OpenGL, and CJK fonts.
User/mount/PID/network namespaces must be permitted. Nothing is installed.
An unpacked xcompmgr may be supplied with --compositor; no host installation is needed.
Both X11 compositor states are mandatory; a missing compositor is not a pass.
Only a syntax check is appropriate before the parent runs this real proof.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import ctypes as C
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from PIL import ImageGrab
from attachments.desktop import _private_environment, _run
from attachments.verify import boot_display, require, stop
from portal_popup_x11 import MAIN, Native, WindowAccessibility, XAttributes, digest, identity, save

NAMESPACES = ('user', 'mnt', 'net', 'pid')
# Short paths matter: QLocalServer and D-Bus use bounded Unix socket names.
PRIVATE_DIRS = {'HOME': 'h', 'TMPDIR': 't', 'XDG_RUNTIME_DIR': 'r', 'XDG_CONFIG_HOME': 'c',
                'XDG_DATA_HOME': 'd', 'XDG_CACHE_HOME': 'k', 'XDG_STATE_HOME': 's',
                'DSH_HOME': 'dsh', 'DSH_AGENTS_HOME': 'agents'}
FOCUSED = 1 << 12
MAXIMIZED = ('_NET_WM_STATE_MAXIMIZED_HORZ', '_NET_WM_STATE_MAXIMIZED_VERT')
STATES = (*MAXIMIZED, '_NET_WM_STATE_HIDDEN', '_NET_WM_STATE_FULLSCREEN')
DRAFT = 'GX7 private draft 0123456789'
BACKGROUND = ((55, 100, 145), (165, 100, 55))

# Reviewed upstream c69c9a0e4ac39a3521f990e241ef0cd4adf71623, not a
# replacement implementation. GXMainWindow.frameRect includes shadow margins
# (28, 20, 28, 36) only when decorated; it has zero margins when maximized or
# without compositing. GXTitleBar.barHeight is 40. Its right-anchored Row ends
# in minimizeButton/maximizeButton/closeButton (quitFullscreenButton is hidden).
# impl/TitleBarButton uses 40x40 SVGs via ImageButton's implicit size. These
# genuine buttons are Qt.NoFocus and unnamed in AT-SPI: use their real layout,
# NOT guessed accessible labels, WM decoration buttons, or product hooks.
BAR_HEIGHT = BUTTON_WIDTH = 40
MARGINS = (28, 20, 28, 36)
BUTTONS = {'minimize': 2, 'maximize': 1, 'restore': 1, 'close': 0}


def wait(label, predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, 'Timed out: ' + label)
        time.sleep(.05)


def profile(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    result = {}
    for name, directory in PRIVATE_DIRS.items():
        path = root / directory
        path.mkdir(mode=0o700)
        result[name] = str(path)
    return result


def environment(root, args):
    libs = [args.sdk / 'lib', args.sdk / 'lib64']
    if (args.sdk / 'lib').is_dir():
        libs += sorted(p for p in (args.sdk / 'lib').iterdir() if p.name.endswith('-linux-gnu'))
    plugins = [args.sdk / 'plugins', *(p / 'qt6/plugins' for p in libs)]
    qml = [args.qml_root, args.sdk / 'qml', *(p / 'qt6/qml' for p in libs)]
    # DesktopTranslations deliberately installs English for C locales. Pin
    # the source-language locale used by MAIN and the real AT-SPI labels.
    env = dict(profile(root), PATH='/usr/bin:/bin', LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8',
               PYTHONDONTWRITEBYTECODE='1', QT_QPA_PLATFORM='xcb', XDG_SESSION_TYPE='x11',
               QT_SCALE_FACTOR='1', QT_FONT_DPI='96', QT_ACCESSIBILITY='1',
               QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', QML_IMPORT_TRACE='1', QT_DEBUG_PLUGINS='1',
               QML_DISABLE_DISK_CACHE='1', QSG_INFO='1', QSG_RHI_BACKEND='opengl',
               QT_OPENGL='software', LIBGL_ALWAYS_SOFTWARE='1',
               DBUS_SYSTEM_BUS_ADDRESS='unix:path=' + str(root / 'no-system-bus'))
    env.update(LD_LIBRARY_PATH=os.pathsep.join(str(p) for p in libs if p.is_dir()),
               QT_PLUGIN_PATH=os.pathsep.join(str(p) for p in plugins if p.is_dir()),
               QML_IMPORT_PATH=os.pathsep.join(dict.fromkeys(str(p) for p in qml if p.is_dir())),
               MESA_SHADER_CACHE_DIR=str(Path(env['XDG_CACHE_HOME']) / 'mesa'))
    # Do not force QT_QUICK_CONTROLS_STYLE: the shipping application's own
    # choice must load Gxde, rather than being repaired by the witness.
    return env


def module_files(args):
    module = args.qml_root / 'QtQuick/Controls/Gxde'
    qmldir = module / 'qmldir'
    text = qmldir.read_text()
    require(re.search(r'^module\s+QtQuick\.Controls\.Gxde\s*$', text, re.M),
            '--qml-root must be the genuine installed QML import root')
    plugins = re.findall(r'^(?:optional\s+)?plugin\s+(\S+)(?:[ \t]+(\S+))?[ \t]*$', text, re.M)
    require(len(plugins) == 1, 'Expected one real dynamic Gxde QML plugin')
    name, subdir = plugins[0]
    plugin = (module / (subdir or '.') / ('lib' + name + '.so')).resolve(strict=True)
    backing = (module / 'libgxde_style_plugin.so').resolve(strict=True)
    require(plugin != backing, 'The QML plugin and GXTK backing library must be distinct')
    return qmldir, plugin, backing


class Background:
    """Own only the private root pixmap, never an application surface.

    Publishing _XROOTPMAP_ID makes the two colors observable by xcompmgr too;
    xsetroot alone need not update a compositor's cached root picture.
    """
    def __init__(self, native):
        self.n = native
        pointer, ulong, uint = C.c_void_p, C.c_ulong, C.c_uint
        signatures = {
            'XCreatePixmap': ([pointer, ulong, uint, uint, uint], ulong),
            'XCreateGC': ([pointer, ulong, ulong, pointer], pointer),
            'XSetForeground': ([pointer, pointer, ulong], C.c_int),
            'XFillRectangle': ([pointer, ulong, pointer, C.c_int, C.c_int, uint, uint], C.c_int),
            'XSetWindowBackgroundPixmap': ([pointer, ulong, ulong], C.c_int),
            'XChangeProperty': ([pointer, ulong, ulong, ulong, C.c_int, C.c_int, pointer, C.c_int], C.c_int),
            'XClearWindow': ([pointer, ulong], C.c_int),
            'XFreeGC': ([pointer, pointer], C.c_int),
            'XFreePixmap': ([pointer, ulong], C.c_int),
        }
        for name, (params, result) in signatures.items():
            fn = getattr(native.x, name)
            fn.argtypes, fn.restype = params, result
        attr = XAttributes()
        require(native.x.XGetWindowAttributes(native.display, native.root, C.byref(attr))
                and attr.depth == 24, 'Expected the private 24-bit Xvfb root')
        self.pixmap = native.x.XCreatePixmap(native.display, native.root, 1, 1, 24)
        self.gc = native.x.XCreateGC(native.display, self.pixmap, 0, None)
        require(self.pixmap and self.gc, 'Cannot allocate private root background')

    def set(self, rgb):
        n = self.n
        pixel = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]
        n.x.XSetForeground(n.display, self.gc, pixel)
        n.x.XFillRectangle(n.display, self.pixmap, self.gc, 0, 0, 1, 1)
        n.x.XSetWindowBackgroundPixmap(n.display, n.root, self.pixmap)
        value = C.c_ulong(self.pixmap)
        for name in ('_XROOTPMAP_ID', 'ESETROOT_PMAP_ID'):
            n.x.XChangeProperty(n.display, n.root, n.atom(name), n.atom('PIXMAP'), 32, 0,
                                C.byref(value), 1)
        n.x.XClearWindow(n.display, n.root)
        n.x.XSync(n.display, 0)

    def close(self):
        self.n.x.XFreeGC(self.n.display, self.gc)
        self.n.x.XFreePixmap(self.n.display, self.pixmap)


def luminance(rgb):
    channels = [v / 255 for v in rgb[:3]]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))


def contrast(image, box):
    with image.crop(box).convert('RGB') as crop:
        counts = Counter(crop.getdata())
    background = counts.most_common(1)[0][0]
    base = luminance(background)
    ratios = [(max(base, luminance(rgb)) + .05) / (min(base, luminance(rgb)) + .05)
              for rgb, count in counts.items() if count >= 3]
    ink = sum(count for rgb, count in counts.items()
              if (max(base, luminance(rgb)) + .05) / (min(base, luminance(rgb)) + .05) >= 4.5)
    return {'box': box, 'backgroundRgb': background, 'maximumContrast': max(ratios),
            'pixelsAtLeast4_5To1': ink}


def node_receipt(node):
    return {'name': node.name, 'text': node.text, 'rect': node.rect, 'enabled': node.enabled,
            'focused': bool(node.states & FOCUSED), 'states': node.states,
            'interfaces': sorted(node.interfaces)}


class Witness:
    def __init__(self, args, root, native, access, background, composited, stack, report):
        self.args, self.root, self.n, self.access = args, root, native, access
        self.background, self.composited = background, composited
        self.out = args.artifacts / ('composited' if composited else 'no-compositor')
        self.out.mkdir(mode=0o700)
        self.row = {'case': self.out.name, 'status': 'failed', 'argv': [str(args.app), '--chat'],
                    'inputs': [], 'scenes': [], 'closePolicy': 'interactive --chat, no tray: normal exit'}
        report['cases'].append(self.row)
        self.env = dict(os.environ, **profile(root / ('p' if composited else 'n')))
        self.log_path = self.out / 'desktop.log'
        self.log = stack.enter_context(self.log_path.open('xb'))
        self.app = sp.Popen([args.app, '--chat'], env=self.env, cwd=self.env['HOME'],
                            stdin=sp.DEVNULL, stdout=self.log, stderr=self.log)
        stack.callback(stop, self.app)
        self.xid = 0

    def alive(self):
        require(self.app.poll() is None, 'Shipping --chat exited before completing the witness')
        proc = Path('/proc') / str(self.app.pid)
        require((proc / 'exe').resolve(strict=True) == self.args.app, 'Unexpected executable owns --chat')
        require(all(os.readlink(proc / 'ns' / name) == os.readlink('/proc/self/ns/' + name)
                    for name in NAMESPACES), 'Application escaped private namespaces')
        children = (proc / 'task' / str(self.app.pid) / 'children').read_text().split()
        require(not children, 'Offline --chat unexpectedly started a child/host process: ' + repr(children))
        return proc

    def state(self):
        self.n.pump()
        attr = XAttributes()
        exists = bool(self.xid and self.n.x.XGetWindowAttributes(self.n.display, self.xid, C.byref(attr)))
        flags = self.n.property(self.xid, '_NET_WM_STATE') or [] if exists else []
        return {'xid': self.xid, 'exists': exists, 'mapState': attr.map_state if exists else None,
                'depth': attr.depth if exists else None, 'geometry': self.n.geometry(self.xid) if exists else None,
                'managed': self.xid in (self.n.property(self.n.root, '_NET_CLIENT_LIST') or []),
                'states': [name for name in STATES if self.n.atom(name) in flags],
                'wmState': self.n.property(self.xid, 'WM_STATE') if exists else None,
                'frameExtents': self.n.property(self.xid, '_NET_FRAME_EXTENTS') if exists else None,
                'compositorOwner': int(self.n.x.XGetSelectionOwner(self.n.display, self.n.atom('_NET_WM_CM_S0'))),
                **self.n.snapshot()}

    def focused(self):
        self.alive()
        state = self.state()
        return state if state['activeWindow'] == state['focusWindow'] == self.xid else None

    def capture(self, stage):
        # Paint settling is not a success criterion: native state and pixel
        # assertions below decide success. Capture only this attested display.
        time.sleep(.20)
        state = self.state()
        if state['exists']:
            (self.out / (stage + '.xprop.txt')).write_text(_run(
                'xprop', '-id', self.xid, '_NET_WM_PID', '_NET_WM_NAME', 'WM_CLASS', 'WM_STATE',
                '_NET_WM_STATE', '_NET_FRAME_EXTENTS', 'WM_PROTOCOLS', '_MOTIF_WM_HINTS') + '\n')
            (self.out / (stage + '.xwininfo.txt')).write_text(_run('xwininfo', '-id', self.xid) + '\n')
        image = ImageGrab.grab(xdisplay=os.environ['DISPLAY'])
        path = self.out / (stage + '.png')
        image.save(path)
        self.row['scenes'].append({'stage': stage, **state, 'image': path.name, 'sha256': digest(path),
                                   'rawFullPrivateDesktop': True})
        return image

    def input(self, label, *args):
        event = {'observedNs': time.monotonic_ns(), 'action': label, 'xdotool': list(args)}
        self.row['inputs'].append(event)
        with (self.out / 'input.jsonl').open('a') as stream:
            stream.write(json.dumps(event) + '\n')
        _run('xdotool', *args)

    def frame(self):
        state = self.state()
        require(state['geometry'] and state['managed'] and not state['geometry']['overrideRedirect'],
                'Workspace is not a mapped, ordinary WM-managed client')
        require(not any(state['frameExtents'] or []), 'WM decorations are not the upstream client titlebar')
        x, y, width, height = state['geometry']['rect']
        margins = MARGINS if self.composited and not any(s in state['states'] for s in MAXIMIZED) else (0, 0, 0, 0)
        left, top, right, bottom = margins
        return (x + left, y + top, width - left - right, height - top - bottom)

    def button(self, name):
        x, y, width, _ = self.frame()
        box = [x + width - BUTTON_WIDTH * (BUTTONS[name] + 1), y, BUTTON_WIDTH, BAR_HEIGHT]
        self.row['inputs'].append({'upstreamControl': 'GXMainWindow.titlebar.' +
                                  ('maximize' if name == 'restore' else name) + 'Button', 'rect': box})
        self.input('physical ' + name + ' button', 'mousemove', '--sync', box[0] + 20, box[1] + 20, 'click', 1)

    def field(self):
        self.alive()
        found = [node for node in self.access.in_window(self.app.pid, MAIN)
                 if node.visible and node.name == '消息草稿' and 'Text' in node.interfaces]
        require(len(found) <= 1, 'Ambiguous visible workspace draft editor')
        return found[0] if found else None

    def workspace(self):
        def ready():
            nodes = self.access.in_window(self.app.pid, MAIN)
            return nodes if {'连接 DSH', '桌面菜单', '搜索会话或工作目录', '消息草稿'} <= {
                node.name for node in nodes if node.visible} else None
        nodes = wait('real offline workspace controls', ready)
        save(self.out / 'workspace-accessibility.json', [node_receipt(n) for n in nodes if n.visible])
        require(any(n.name == '连接 DSH' and n.enabled for n in nodes), 'Workspace is not offline')
        require(not any(n.name == '创建会话' and n.enabled for n in nodes), 'A host action became enabled offline')
        field = wait('visible draft field', self.field)
        require(field.enabled and not field.text, 'The isolated offline editor must start empty and enabled')
        x, y, width, height = field.rect
        fx, fy, fw, fh = self.frame()
        require(width >= 180 and height >= 24 and fx <= x and fy + BAR_HEIGHT <= y
                and x + width <= fx + fw and y + height <= fy + fh, 'Draft is clipped or outside the workspace')
        self.input('focus real draft', 'mousemove', '--sync', x + 24, y + 12, 'click', 1)
        wait('AT-SPI draft focus', lambda: (n := self.field()) and n.states & FOCUSED)
        with self.capture('draft-before') as before:
            self.input('type local text, never submit', 'type', '--clearmodifiers', '--delay', 18, '--', DRAFT)
            wait('keyboard input in actual draft', lambda: (n := self.field()) and n.text == DRAFT and n.states & FOCUSED)
            with self.capture('draft-focused') as after:
                box = (x + 5, y + 4, x + min(width - 5, 300), y + min(height - 4, 25))
                with before.crop(box).convert('RGB') as a, after.crop(box).convert('RGB') as b:
                    changed = sum(max(abs(c - d) for c, d in zip(p, q)) > 24
                                  for p, q in zip(a.getdata(), b.getdata()))
                measurement = contrast(after, box)
                require(changed >= 80 and measurement['pixelsAtLeast4_5To1'] >= 30,
                        'Focused draft text did not visibly render at readable contrast')
                self.row['readability'] = {**measurement, 'changedPixelsAfterTyping': changed,
                                           'focusedEditor': node_receipt(self.field())}

    def loaded(self):
        proc = self.alive()
        maps = (proc / 'maps').read_text()
        (self.out / 'loaded.maps').write_text(maps)
        qmldir, plugin, backing = module_files(self.args)
        paths = set()
        for line in maps.splitlines():
            parts = line.split(None, 5)
            if len(parts) == 6 and 'x' in parts[1] and parts[5].startswith('/'):
                path = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), parts[5])
                name = Path(path.removesuffix(' (deleted)')).name
                # Qt's executable JIT memfds are not file-backed DSOs. Keep
                # them in the raw maps receipt, not in this library identity check.
                if name in (plugin.name, backing.name) or ('bernese' in name.lower() and '.so' in name):
                    require(not path.endswith(' (deleted)'), 'Required loaded library was deleted: ' + path)
                    paths.add(Path(path).resolve(strict=True))
        require(plugin in paths and backing in paths, 'Real Gxde plugin AND backing DSO are not mapped')
        bernese = sorted(p for p in paths if 'bernese' in p.name.lower() and '.so' in p.name)
        require(bernese and all(p.is_relative_to(self.args.sdk) for p in bernese),
                'Real Bernese must be loaded from the supplied SDK, not a host substitute')
        trace = self.log_path.read_text(errors='replace')
        require('QtQuick.Controls.Gxde' in trace, 'Missing actual Gxde module load trace')
        lines = {}
        for name in ('GXMainWindow', 'GXTitleBar', 'TitleBarButton'):
            lines[name] = [line for line in trace.splitlines()
                           if name + '.qml' in line and 'QtQuick/Controls/Gxde' in line]
            require(lines[name], 'No load-traced genuine ' + name)
        legacy_imports = [line for line in trace.splitlines()
                          if re.search(r'addLibraryImport:.*[\"\s]GxdeKit[\"\s]', line)]
        self.row['legacyKitImportsObserved'] = len(legacy_imports)
        require(not legacy_imports, 'The formal Desktop loaded the retired GxdeKit module')
        (self.out / 'loaded-qmldir.txt').write_text(qmldir.read_text())
        self.row['moduleIdentity'] = {'module': 'QtQuick.Controls.Gxde', 'qmldir': identity(qmldir),
                                      'plugin': identity(plugin), 'backing': identity(backing),
                                      'bernese': [identity(p) for p in bernese], 'typeLoadLines': lines}
        self.row['process'] = {'pid': self.app.pid, 'exe': identity(proc / 'exe'),
                               'cmdline': (proc / 'cmdline').read_bytes().decode().split('\0')[:-1],
                               'startTime': (proc / 'stat').read_text().rsplit(') ', 1)[1].split()[19]}
        require(self.row['process']['exe']['sha256'] == digest(self.args.app), 'Loaded ELF differs from --app')

    def decoration(self):
        self.input('park pointer off client', 'mousemove', '--sync', 1500, 980)
        x, y, width, height = self.frame()
        state = self.state()
        cx, cy, cw, ch = state['geometry']['rect']
        require(0 <= cx and 0 <= cy and cx + cw <= 1600 and cy + ch <= 1000,
                'Cannot witness a clipped/off-screen client')
        require(bool(state['compositorOwner']) == self.composited, 'Unexpected X11 compositor state')
        if self.composited:
            require(state['depth'] == 32, 'Composited client has no ARGB visual')
        screen_w, screen_h = self.n.geometry(self.n.root)['rect'][2:]
        corners = ((5, 5), (screen_w-6, 5), (5, screen_h-6), (screen_w-6, screen_h-6))
        distance = lambda p: max(cx-p[0], p[0]-(cx+cw-1), cy-p[1], p[1]-(cy+ch-1))
        root_point = max(corners, key=distance)
        require(distance(root_point) > 20, 'No exposed private desktop background outside the client and its shadow')
        positions = {'root': root_point, 'cornerLeft': (x + 1, y + 1),
                     'cornerRight': (x + width - 2, y + 1), 'interior': (x + width // 3, y + 3),
                     'topEdgeLeft': (x + 20, y + 1), 'topEdgeRight': (x + width - 21, y + 1),
                     'topEdgeCenter': (x + width // 3, y + 1)}
        if self.composited:
            positions.update(outerMargin=(cx + 2, cy + 2), shadow=(x - 8, y + 18))
        # Sample both sides of the upstream 12px radius. A square inset can
        # expose corner tips too, but cannot have opaque straight edges on
        # those same rows and a retreating, flattening curved boundary.
        curve_rows = (1, 3, 5, 8, 11)
        edges = {'left': (x, 1), 'right': (x + width - 1, -1)}
        samples, curve_samples = [], []
        for index, rgb in enumerate(BACKGROUND):
            self.background.set(rgb)
            with self.capture('decoration-background-' + str(index)) as image:
                samples.append({name: list(image.getpixel(pos)[:3]) for name, pos in positions.items()})
                curve_samples.append({side: [
                    [list(image.getpixel((origin + direction * column, y + row))[:3])
                     for column in range(17)] for row in curve_rows]
                    for side, (origin, direction) in edges.items()})
                if index == 0:
                    for name in ('minimize', 'maximize', 'close'):
                        bx = x + width - BUTTON_WIDTH * (BUTTONS[name] + 1)
                        measurement = contrast(image, (bx + 10, y + 10, bx + 30, y + 30))
                        require(measurement['pixelsAtLeast4_5To1'] >= 4, 'Missing visible titlebar glyph: ' + name)
                    title = contrast(image, (x + width // 2 - 155, y + 8, x + width // 2 + 155, y + 32))
                    require(title['pixelsAtLeast4_5To1'] >= 30, 'Native client title is not visibly readable')
                    self.row['titleReadability'] = title
        delta = {name: max(abs(a - b) for a, b in zip(samples[0][name], samples[1][name])) for name in positions}
        curve_delta = {side: [
            [max(abs(a - b) for a, b in zip(before, after))
             for before, after in zip(curve_samples[0][side][index], curve_samples[1][side][index])]
            for index in range(len(curve_rows))] for side in edges}
        observation = {'composited': self.composited, 'frameRectFromUpstreamLayout': [x, y, width, height],
                       'samplePositions': positions, 'backgroundSamples': samples, 'pixelDeltas': delta,
                       'cornerScanlines': {'rowOffsets': curve_rows, 'columnOffsets': list(range(17)),
                                           'originsAndDirections': edges, 'backgroundSamples': curve_samples,
                                           'pixelDeltas': curve_delta, 'opaqueBoundaries': {}},
                       'roundedClientProved': False,
                       'mode': 'ARGB rounded client and shadow' if self.composited else 'opaque square X11 fallback'}
        self.row['decoration'] = observation
        require(delta['root'] >= 80 and delta['interior'] <= 3, 'Root stimulus or opaque client interior is missing')
        require(all(delta[name] <= 3 for name in ('topEdgeLeft', 'topEdgeRight', 'topEdgeCenter')),
                'Straight top edges are not opaque on the same scanline as the corner tips')
        if self.composited:
            require(delta['outerMargin'] >= 60 and delta['cornerLeft'] >= 12 and delta['cornerRight'] >= 12,
                    'Client corners did not reveal the changing background through a real rounded mask')
            for side, scanlines in curve_delta.items():
                boundaries = []
                observation['cornerScanlines']['opaqueBoundaries'][side] = boundaries
                for row, values in zip(curve_rows, scanlines):
                    require(values[-1] <= 3 and (row > 5 or values[0] >= 12),
                            f'{side} corner row {row} lacks transparent outer pixels and an opaque inner edge')
                    first_opaque = next(column for column, value in enumerate(values) if value <= 3)
                    boundaries.append(first_opaque)
                    require(all(value <= 3 for value in values[first_opaque:]),
                            f'{side} corner row {row} does not transition monotonically into opaque content')
                require(boundaries[0] - boundaries[-1] >= 4 and len(set(boundaries)) >= 3
                        and all(a >= b for a, b in zip(boundaries, boundaries[1:])),
                        f'{side} corner has a square/inset boundary instead of a rounded transition')
                early_slope = (boundaries[0] - boundaries[1]) / (curve_rows[1] - curve_rows[0])
                late_slope = (boundaries[-2] - boundaries[-1]) / (curve_rows[-1] - curve_rows[-2])
                require(early_slope >= late_slope + .25,
                        f'{side} corner boundary does not flatten toward the straight side')
            require(luminance(samples[0]['shadow']) + .015 < luminance(samples[0]['root']),
                    'Client-owned shadow is not visibly decorated')
        else:
            require(all(value <= 3 for scanlines in curve_delta.values() for values in scanlines for value in values),
                    'Non-composited corner scanlines are not uniformly opaque')
            require(delta['cornerLeft'] <= 3 and delta['cornerRight'] <= 3,
                    'Non-composited fallback did not remain opaque and square')
            require(all(max(abs(a - b) for a, b in zip(samples[0][name], samples[0]['interior'])) <= 12
                        for name in ('cornerLeft', 'cornerRight')), 'Non-composited titlebar has broken/black corners')
        observation['roundedClientProved'] = self.composited
        self.background.set(BACKGROUND[0])

    def drag(self):
        before = self.state()['geometry']['rect']
        x, y, width, _ = self.frame()
        dx = 80 if before[0] + before[2] + 100 < 1600 else -80
        dy = 60 if before[1] + before[3] + 80 < 1000 else -60
        require(before[0] + dx >= 12 and before[1] + dy >= 12, 'No safe on-screen titlebar drag path')
        px, py = x + width // 3, y + BAR_HEIGHT // 2
        self.input('press upstream titlebar', 'mousemove', '--sync', px, py, 'mousedown', 1)
        try:
            require(self.n.snapshot()['button1Down'], 'XTEST press did not reach the private X server')
            for step in range(1, 9):
                self.input('held titlebar motion', 'mousemove', '--sync', px + dx * step // 8, py + dy * step // 8)
                time.sleep(.035)
        finally:
            self.input('release titlebar', 'mouseup', 1)
        def moved():
            self.alive()
            current = self.state()['geometry']
            if not current:
                return None
            after = current['rect']
            return after if abs(after[0] - before[0] - dx) <= 16 and abs(after[1] - before[1] - dy) <= 16 else None
        after = wait('actual titlebar-driven geometry translation', moved)
        require(after[2:] == before[2:] and not self.n.snapshot()['button1Down'], 'Drag resized the client or left a held button')
        require(not any(s in self.state()['states'] for s in MAXIMIZED), 'Drag accidentally maximized instead of moving')
        wait('focus after titlebar drag', self.focused)
        self.row['drag'] = {'before': before, 'after': after, 'requestedDelta': [dx, dy],
                            'observedDelta': [after[0] - before[0], after[1] - before[1]]}
        self.capture('dragged').close()

    def window_states(self):
        normal = self.state()['geometry']['rect']
        self.button('maximize')
        def maximized():
            self.alive()
            s = self.state()
            return s if all(flag in s['states'] for flag in MAXIMIZED) and s['geometry'] else None
        maximum = wait('both EWMH maximize states', maximized)
        workarea = (self.n.property(self.n.root, '_NET_WORKAREA') or [])[:4]
        require(len(workarea) == 4 and all(abs(a - b) <= 2 for a, b in zip(maximum['geometry']['rect'], workarea))
                and maximum['geometry']['rect'][2:] != normal[2:], 'Maximize did not actually fill the WM work area')
        wait('focus after maximize', self.focused)
        self.capture('maximized').close()
        self.button('restore')
        def normal_again():
            self.alive()
            s = self.state()
            return s if s['geometry'] and not any(flag in s['states'] for flag in MAXIMIZED) and all(
                abs(a - b) <= 2 for a, b in zip(s['geometry']['rect'], normal)) else None
        wait('restore button returns actual normal geometry', normal_again)
        wait('focus after restore', self.focused)
        self.capture('restored').close()
        self.button('minimize')
        def minimized():
            self.alive()
            s = self.state()
            return s if s['mapState'] in (0, 1) and '_NET_WM_STATE_HIDDEN' in s['states'] and s['wmState'] and s['wmState'][0] == 3 else None
        # XGetWindowAttributes uses IsUnmapped=0, IsUnviewable=1, IsViewable=2.
        hidden = wait('real iconification and unmap', minimized)
        require(hidden['activeWindow'] != self.xid and hidden['focusWindow'] != self.xid,
                'Minimized client still owns native keyboard focus')
        self.capture('minimized').close()
        self.row['inputs'].append({'shippingIntent': '--chat', 'purpose': 'restore the same minimized primary'})
        forwarded = sp.run([self.args.app, '--chat'], env=self.env, cwd=self.env['HOME'], stdin=sp.DEVNULL,
                           stdout=self.log, stderr=self.log, timeout=8)
        require(forwarded.returncode == 0, 'Ordinary --chat restore forwarding failed')
        wait('same native client restored by --chat', normal_again)
        wait('focus restored by --chat', self.focused)
        proc = self.alive()
        require((proc / 'stat').read_text().rsplit(') ', 1)[1].split()[19] == self.row['process']['startTime'],
                'Restore replaced the original primary process')
        require('_NET_WM_STATE_HIDDEN' not in self.state()['states'], 'Restored client retains hidden EWMH state')
        wait('draft survives minimize/restore with focus', lambda: (n := self.field()) and n.text == DRAFT and n.states & FOCUSED)
        self.input('keyboard after restore', 'type', '--clearmodifiers', '--delay', 18, '--', ' restored')
        wait('restored editor really receives keys', lambda: (n := self.field()) and n.text == DRAFT + ' restored')
        self.capture('intent-restored').close()
        self.row['restoreIntent'] = {'secondaryExit': forwarded.returncode, 'samePid': self.app.pid, 'sameXid': self.xid}
        self.button('close')
        code = self.app.wait(timeout=8)
        require(code == 0, 'The real close button did not normally exit interactive --chat without a tray')
        wait('closed client leaves WM client list', lambda: self.xid not in (self.n.property(self.n.root, '_NET_CLIENT_LIST') or []))
        self.capture('closed').close()
        self.row['closeExitCode'] = code

    def run(self):
        def mapped():
            self.alive()
            self.n.pump()
            return self.n.window(self.app.pid, MAIN)
        self.xid = wait('shipping --chat workspace window', mapped)['xid']
        wait('initial native focus', self.focused)
        require(self.n.atom('WM_DELETE_WINDOW') in (self.n.property(self.xid, 'WM_PROTOCOLS') or []),
                'Workspace has no ordinary close protocol')
        require(not self.state()['states'], 'Fresh --chat did not open in normal window state')
        self.loaded()
        def painted():
            self.alive()
            x, y, width, _ = self.frame()
            with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as image:
                return contrast(image, (x + width - 30, y + 10, x + width - 10, y + 30))[
                    'pixelsAtLeast4_5To1'] >= 4
        wait('first painted upstream titlebar', painted)
        self.decoration()
        self.workspace()
        self.drag()
        self.window_states()
        self.row['status'] = 'passed'


def observe(args):
    root = Path.cwd()
    report = {'status': 'failed', 'binary': identity(args.app), 'driver': identity(Path(__file__).resolve()),
              'locale': {'LANG': os.environ.get('LANG'), 'LC_ALL': os.environ.get('LC_ALL')}, 'cases': [],
              'scope': 'Shipping --chat, real upstream client titlebar, no tray, offline private X11',
              'hostStarted': False, 'providerInvoked': False,
              'limits': ['Openbox plus xcompmgr, not GXDE/KWin/Wayland or a blur-material acceptance.',
                         'Loaded paths and hashes identify supplied SDK binaries; not a reproducible-build attestation.']}
    try:
        outer = json.loads((root / 'namespaces.json').read_text())
        private = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
        require(all(private[name] != outer[name] for name in NAMESPACES)
                and not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY')
                and Path(os.environ['HOME']).parent == root and root.stat().st_mode & 0o077 == 0,
                'Refusing personal namespaces, display or profile')
        require({entry['ifname'] for entry in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'},
                'Network namespace is not loopback-only')
        report['isolation'] = {'outerNamespaces': outer, 'privateNamespaces': private, 'interfaces': ['lo']}
        with ExitStack() as stack:
            boot_display(stack, root, isolated_socket_dir=True)
            report['isolation']['xvfbPid'] = _private_environment(root)
            native = Native(root)
            stack.callback(native.close)
            access = WindowAccessibility()
            stack.callback(access.close)
            background = Background(native)
            stack.callback(background.close)
            background.set(BACKGROUND[0])
            owner = lambda name: int(native.x.XGetSelectionOwner(native.display, native.atom(name)))
            require(owner('_NET_SYSTEM_TRAY_S0') == owner('_NET_WM_CM_S0') == 0,
                    'Expected a clean no-tray, initially non-composited private desktop')
            wm = native.property(native.root, '_NET_SUPPORTING_WM_CHECK')
            require(wm and native.property(wm[0], '_NET_WM_NAME') == 'Openbox', 'Private Openbox is not managing the display')
            report['isolation'].update(windowManager='Openbox', trayOwner=0)
            try:
                for composited in (False, True):
                    with ExitStack() as case_stack:
                        if composited:
                            log = case_stack.enter_context((args.artifacts / 'compositor.log').open('xb'))
                            compositor = sp.Popen([args.compositor, '-n'], stdin=sp.DEVNULL, stdout=log, stderr=log)
                            case_stack.callback(stop, compositor)
                            def compositor_ready():
                                require(compositor.poll() is None, 'Private xcompmgr exited during startup')
                                return owner('_NET_WM_CM_S0')
                            selection = wait('real compositing manager selection', compositor_ready)
                            report['compositor'] = {'argv': [str(args.compositor), '-n'], 'pid': compositor.pid,
                                                    'selectionOwner': selection, 'addsServerShadows': False}
                        witness = Witness(args, root, native, access, background, composited, case_stack, report)
                        try:
                            witness.run()
                        except Exception:
                            # Capture before ExitStack tears down the failed application.
                            with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as image:
                                image.save(args.artifacts / 'failure-private-display.png')
                            raise
                        require(owner('_NET_SYSTEM_TRAY_S0') == 0, 'Unexpected tray changed the interactive close policy')
            finally:
                save(args.artifacts / 'native-events.json', native.events)
                save(args.artifacts / 'native-errors.json', native.errors)
        report['status'] = 'passed'
    except Exception as error:
        report['failure'] = {'type': type(error).__name__, 'message': str(error)}
        raise
    finally:
        save(args.artifacts / 'result.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--app', type=Path, required=True, help='actual shipping ELF, not a launcher script')
    parser.add_argument('--qml-root', type=Path, required=True, help='import root containing QtQuick/Controls/Gxde')
    parser.add_argument('--sdk', type=Path, required=True, help='Qt/GXTK/Bernese runtime installation prefix')
    parser.add_argument('--artifacts', type=Path, required=True, help='new private directory for raw receipts')
    parser.add_argument('--compositor', type=Path, default=Path('/usr/bin/xcompmgr'),
                        help='xcompmgr ELF; an unpacked private executable is supported')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for name in ('app', 'qml_root', 'sdk', 'compositor'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    args.artifacts = args.artifacts.resolve()
    if args.worker:
        observe(args)
        return
    require(args.sdk.is_dir() and args.qml_root.is_dir(), 'SDK and import root must be directories')
    with args.app.open('rb') as stream:
        require(stream.read(4) == b'\x7fELF' and os.access(args.app, os.X_OK), '--app must be an executable shipping ELF')
    require(os.access(args.compositor, os.X_OK), '--compositor must name an executable xcompmgr')
    module_files(args)
    required = ('unshare', 'mount', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox',
                'xdpyinfo', 'xprop', 'xwininfo', 'xdotool')
    missing = [name for name in required if not shutil.which(name, path='/usr/bin:/bin')]
    require(not missing, 'Missing private-witness prerequisites (nothing was installed): ' + ', '.join(missing))
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='g7-', dir='/tmp') as directory:
        root = Path(directory)
        save(root / 'namespaces.json', {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        env = environment(root, args)
        command = ['unshare', '--user', '--map-root-user', '--mount', '--propagation', 'private',
                   '--net', '--pid', '--fork', '--mount-proc', '--kill-child=KILL', 'sh', '-ec',
                   'mount -t tmpfs -o mode=1777 tmpfs /tmp/.X11-unix; ip link set lo up; '
                   'exec dbus-run-session -- "$@"', 'genuine-shell', sys.executable, '-B', str(Path(__file__).resolve()),
                   '--worker', '--app', str(args.app), '--qml-root', str(args.qml_root),
                   '--sdk', str(args.sdk), '--artifacts', str(args.artifacts), '--compositor', str(args.compositor)]
        with (args.artifacts / 'launcher.log').open('xb') as log:
            try:
                sp.run(command, env=env, cwd=root, stdin=sp.DEVNULL, stdout=log, stderr=log,
                       check=True, timeout=120)
            except (OSError, sp.SubprocessError) as error:
                if not (args.artifacts / 'result.json').exists():
                    save(args.artifacts / 'result.json', {'status': 'failed', 'stage': 'isolated-launcher',
                         'failure': {'type': type(error).__name__, 'message': str(error)}})
                raise
    print('PASS: actual --chat movement, states, focus, module identity and both X11 decoration modes:', args.artifacts)


if __name__ == '__main__':
    main()
