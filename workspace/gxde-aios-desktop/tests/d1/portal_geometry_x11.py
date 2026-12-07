#!/usr/bin/env python3
"""F053: shipping manual Portal geometry on an owned X11 desktop.

python3 -B tests/d1/portal_geometry_x11.py --app <exe> --artifacts <directory>
Uses real client-header/corner gestures and the genuine hide control, never writes app
preferences or calls product hooks. Cross-PID QT_SCALE_FACTOR=1 -> 1.25 is an
explicit Qt scaling stimulus, NOT evidence of live output-DPI propagation.
The existing Wayland trace remains the evidence for that unsupported boundary.
"""
from __future__ import annotations

import argparse
import configparser
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _private_environment, _run
from attachments.verify import boot_display, require, stop
from portal_popup_x11 import Native, WindowAccessibility, PORTAL, identity, save

WAYLAND_EVIDENCE = 'build/f053-size-wcyrgfbm/handoff-ryn6sx8s/evidence/run/result.json'


def near(actual, expected, tolerance=2):
    return all(abs(a - b) <= tolerance for a, b in zip(actual, expected))


class Geometry:
    def __init__(self, args, root, stack, result):
        self.args, self.stack, self.result = args, stack, result
        self.native = Native(root); stack.callback(self.native.close)
        self.access = WindowAccessibility(); stack.callback(self.access.close)
        self.log = stack.enter_context((args.artifacts / 'qt.log').open('wb'))
        self.app = None
        self.scale = 1.0

    def until(self, predicate, reason, seconds=6):
        deadline = time.monotonic() + seconds
        while True:
            require(self.app is None or self.app.poll() is None, 'Shipping application exited: ' + reason)
            self.native.pump()
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, reason)
            time.sleep(.01)

    def preferences(self):
        path = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE' / 'gxde-aios-desktop.conf'
        parser = configparser.RawConfigParser(); parser.optionxform = str
        parser.read(path, encoding='utf-8')
        return {key: parser.get('panel', key) for key in ('manualSize', 'manualPlacement')
                if parser.has_option('panel', key)}

    def geometry(self):
        window = self.native.window(self.app.pid, PORTAL)
        if not window:
            return None
        require(not window['overrideRedirect'], 'Manual Portal is not an ordinary managed window')
        margins = self.native.property(window['xid'], '_NET_FRAME_EXTENTS')
        if not margins or len(margins) != 4:
            return None
        require(margins == [0, 0, 0, 0], 'Manual Portal still has native WM decorations')
        desktop = (self.native.property(self.native.root, '_NET_CURRENT_DESKTOP') or [0])[0]
        areas = self.native.property(self.native.root, '_NET_WORKAREA') or []
        work = areas[desktop * 4:desktop * 4 + 4]
        require(len(work) == 4, 'Window manager did not publish its native work-area boundary')
        x, y, width, height = window['rect']; left, right, top, bottom = margins
        return {'pid': self.app.pid, 'xid': window['xid'], 'clientPx': window['rect'],
                'framePx': [x - left, y - top, width + left + right, height + top + bottom],
                'marginsPx': margins, 'workPx': work, 'configuredQtScale': self.scale}

    def snapshot(self, name, expected=None):
        def ready():
            row = self.geometry()
            return row if row and (expected is None or near(row['clientPx'], expected)) else None
        row = self.until(ready, 'Native geometry did not restore at ' + name)
        x, y, width, height = row['framePx']; wx, wy, ww, wh = row['workPx']
        require(wx <= x and wy <= y and x + width <= wx + ww and y + height <= wy + wh,
                'The visible frameless client escaped the available work area at ' + name)
        from PIL import ImageGrab
        path = self.args.artifacts / (name + '.png')
        with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        row.update(step=name, image=path.name)
        self.result['steps'].append(row)
        return row

    def launch(self, scale):
        self.scale = scale
        env = dict(os.environ, QT_SCALE_FACTOR=str(scale), QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough')
        self.app = sp.Popen([self.args.app, '--portal'], env=env, stdout=self.log, stderr=self.log)
        self.stack.callback(stop, self.app)
        executable = Path('/proc') / str(self.app.pid) / 'exe'
        self.until(lambda: executable.exists(), 'Shipping process did not start')
        require(executable.resolve() == self.args.app, 'Launched process is not the requested shipping binary')
        self.until(lambda: self.geometry(), 'Managed manual Portal did not map with measured zero frame extents')

    def reopen(self):
        child = sp.run([self.args.app, '--portal'], stdout=self.log, stderr=self.log, timeout=6)
        require(child.returncode == 0, 'Ordinary --portal activation failed')

    def hide(self):
        # Qt exposes screen-logical extents on this QPA. Map the *observed*
        # accessible client to its native pixels instead of assuming unit DPR.
        def locate():
            nodes = self.access.in_window(self.app.pid, PORTAL)
            if not nodes or not nodes[0].visible:
                return None
            buttons = [n for n in nodes if n.name == '隐藏传送门' and n.visible and n.enabled and 'Action' in n.interfaces]
            require(len(buttons) <= 1, 'Ambiguous genuine hide control')
            native = self.geometry()
            return (nodes[0].rect, buttons[0].rect, native) if buttons and native else None
        client, button, native = self.until(locate, 'No mapped Portal with its accessible hide control')
        ax, ay, aw, ah = client; bx, by, bw, bh = button
        nx, ny, nw, nh = native['clientPx']
        require(aw > 0 and ah > 0 and ax <= bx < bx + bw <= ax + aw and ay <= by < by + bh <= ay + ah,
                'Accessible hide control is outside its client')
        point = [nx + round((bx - ax + bw / 2) * nw / aw), ny + round((by - ay + bh / 2) * nh / ah)]
        require(nx <= point[0] < nx + nw and ny <= point[1] < ny + nh, 'Hide input is outside the owned native window')
        self.result.setdefault('hideInputs', []).append({'native': native, 'accessibleWindow': client, 'button': button, 'pointPx': point})
        _run('xdotool', 'mousemove', *point, 'click', 1)
        self.until(lambda: not self.native.window(self.app.pid, PORTAL), 'The hide control did not unmap Portal')

    @staticmethod
    def drag(start, delta):
        _run('xdotool', 'mousemove', *start, 'mousedown', 1)
        try:
            for step in range(1, 7):
                _run('xdotool', 'mousemove', '--sync', start[0] + delta[0] * step // 6,
                     start[1] + delta[1] * step // 6)
                time.sleep(.015)
        finally:
            _run('xdotool', 'mouseup', 1)

    def first_open(self, top):
        # Native pixels; Smart placement is left alone (no forced window position).
        expected = [37, top, 2504, 1600 - top - 674]
        def work_area():
            desktop = self.native.property(self.native.root, '_NET_CURRENT_DESKTOP')
            areas = self.native.property(self.native.root, '_NET_WORKAREA') or []
            return areas[4 * desktop[0]:4 * desktop[0] + 4] if desktop else []
        self.until(lambda: work_area() == expected, 'Openbox did not reserve the requested edges')
        require(not self.preferences(), 'First-open test inherited a manual placement')
        self.launch(1.75)
        self.until(lambda: any(n.visible and n.name == '添加文本' for n in self.access.in_window(self.app.pid, PORTAL)),
                   'Empty manual Portal never displayed its Add text control')
        first = self.snapshot('empty-first-open')
        require(first['workPx'] == expected, 'The native work area changed during first open')
        # A natural first open need not write a preference. Check the native
        # frame first; only the following deliberate header drag must persist.
        settled_since = time.monotonic()
        def stationary():
            nonlocal settled_since
            row = self.geometry()
            if not row or row['framePx'] != first['framePx']:
                settled_since = time.monotonic()
                return False
            return time.monotonic() - settled_since >= .6
        self.until(stationary, 'First-open frame did not remain in its initial fitted position')
        self.snapshot('empty-settled', first['clientPx'])
        x, y, width, _ = first['clientPx']
        before_move = self.preferences().get('manualPlacement')
        self.drag((x + width // 3, y + round(22 * self.scale)), (150, 0))
        self.until(lambda: (row := self.geometry()) and abs(row['clientPx'][0] - x) > 50,
                   'The user could not move the empty Portal by its header')
        chosen = self.snapshot('user-position')
        self.until(lambda: (p := self.preferences().get('manualPlacement')) and p != before_move,
                   'The confirmed user move was not saved')
        first_pid = self.app.pid
        stop(self.app)  # Private cold restart. No hide-control or natural-exit claim here.
        self.launch(1.75)
        require(self.app.pid != first_pid, 'First-open position check requires a new process')
        self.until(lambda: (row := self.geometry()) and near(row['framePx'][:2], chosen['framePx'][:2]),
                   'A cold manual open did not restore the user-selected position')
        self.snapshot('user-position-reopened')

    def run(self):
        self.launch(1.0)
        # Let the initial native configure settle before the user's first gesture.
        self.until(lambda: 'manualPlacement' in self.preferences(), 'Initial accepted local placement was not stored')
        initial = self.snapshot('initial')
        x, y, width, _ = initial['clientPx']
        fx, fy, _, _ = initial['framePx']; wx, wy, _, _ = initial['workPx']
        self.drag((x + width // 2, y + round(22 * self.scale)), (wx + 480 - fx, wy + 150 - fy))
        moved = self.until(lambda: (row := self.geometry())
                           and not near(row['clientPx'][:2], initial['clientPx'][:2], 20) and row,
                           'A real client-header drag did not displace Portal')
        require(near(moved['clientPx'][2:], initial['clientPx'][2:]), 'Moving unexpectedly resized Portal')
        x, y, width, height = moved['clientPx']
        inset = round(3 * self.scale)
        self.drag((x + width - inset, y + height - inset), (66, 32))
        self.until(lambda: (row := self.geometry()) and row['clientPx'][2] > moved['clientPx'][2] + 30
                   and row['clientPx'][3] > moved['clientPx'][3] + 15,
                   'A real inset client-corner drag did not resize Portal')
        chosen = self.snapshot('user-displaced-resized')
        self.hide()  # No save-debounce wait after the last user geometry change.
        self.until(lambda: len(self.preferences()) == 2, 'Manual geometry preferences were not durably written')
        stored = self.preferences()
        self.result['preferencesAfterGesture'] = stored
        self.reopen()
        self.snapshot('same-pid-reopen', chosen['clientPx'])

        # A maximized frame must not replace the user's normal placement/size.
        row = self.geometry(); x, y, width, _ = row['clientPx']
        _run('xdotool', 'mousemove', x + width // 2, y + round(22 * self.scale),
             'click', '--repeat', 2, '--delay', 80, 1)
        maximized = {self.native.atom('_NET_WM_STATE_MAXIMIZED_HORZ'), self.native.atom('_NET_WM_STATE_MAXIMIZED_VERT')}
        self.until(lambda: maximized.issubset(set(self.native.property(row['xid'], '_NET_WM_STATE') or [])),
                   'Genuine client-header double-click did not maximize Portal')
        self.hide()
        require(self.preferences() == stored, 'Maximized geometry overwrote normal manual preferences')
        first_pid = self.app.pid; stop(self.app)

        self.launch(1.25)
        require(self.app.pid != first_pid, 'The scale-change stage must be a fresh process')
        # Compare independent native pixels, not a preference echo. The fresh
        # managed window must still report zero WM decoration margins.
        def scaled():
            row = self.geometry()
            if not row:
                return None
            wx, wy, ww, wh = row['workPx']; left, right, top, bottom = row['marginsPx']
            width, height = (round(value * 1.25) for value in chosen['clientPx'][2:])
            width = min(width, ww - left - right); height = min(height, wh - top - bottom)
            offset = [chosen['framePx'][axis] - chosen['workPx'][axis] for axis in (0, 1)]
            x = wx + min(round(offset[0] * 1.25), ww - width - left - right) + left
            y = wy + min(round(offset[1] * 1.25), wh - height - top - bottom) + top
            self.result['coldReadback'] = {'observed': row, 'expectedClientPx': [x, y, width, height]}
            return [x, y, width, height] if near(row['clientPx'], [x, y, width, height]) else None
        expected = self.until(scaled, 'Fresh-PID changed-scale position/size did not restore and clamp')
        require(expected[2] > chosen['clientPx'][2] * 1.15, 'Configured Qt scaling had no observable native effect')
        changed = self.snapshot('changed-scale-fresh-pid', expected)
        self.hide(); self.reopen()
        self.snapshot('changed-scale-same-pid-reopen', changed['clientPx'])
        self.hide()
        self.result.update(userMoveObserved=True, userResizeObserved=True, placementRetainedOnReopen=True,
                           sizeRetainedOnReopen=True, placementRestoredOnRestart=True, sizeRestoredOnRestart=True,
                           changedScaleNativeGeometryVerified=True, maximizedGeometryExcluded=True)


def observe(args, root):
    result = {'feature': 'F053', 'status': 'failed', 'steps': [], 'binary': identity(args.app),
              'scope': 'Shipping Qt manual frameless Portal; private Xvfb/Openbox; physical client-header and inset-corner input',
              'scaleStimulus': 'Fresh PID at QT_SCALE_FACTOR=1.25 after 1.0; not a live output scale change',
              'unsupportedWaylandEvidence': WAYLAND_EVIDENCE,
              'limits': ['No Wayland position claim or rerun; its retained trace remains partial.',
                         'No live mixed-DPI/hotplug, physical monitor, Windows or macOS claim.']}
    try:
        require(Path.cwd() == root and Path(os.environ['HOME']).parent == root and root.stat().st_mode & 0o077 == 0,
                'A disposable private HOME is required')
        require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ
                and os.readlink('/proc/self/ns/net') != os.environ['GXDE_GEOMETRY_OUTER_NET']
                and os.readlink('/proc/self/ns/pid') != os.environ['GXDE_GEOMETRY_OUTER_PID'],
                'Refusing inherited host display, network or PID namespace')
        require({row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'},
                'Unexpected non-loopback interface in the private namespace')
        with ExitStack() as stack:
            if args.first_open:
                top = 300 if args.first_open == 'inset' else 24
                cfg = Path(os.environ['XDG_CONFIG_HOME']) / 'openbox' / 'rc.xml'
                cfg.parent.mkdir(mode=0o700)
                cfg.write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><margins>'
                               f'<left>37</left><right>19</right><top>{top}</top><bottom>674</bottom>'
                               '</margins><placement><policy>Smart</policy></placement></openbox_config>')
                boot_display(stack, root, screen_size=(2560, 1600))
                result.update(scope='Natural first open on a fresh private X11 work area', scaleStimulus='QT_SCALE_FACTOR=1.75')
            else:
                boot_display(stack, root)
            _private_environment(root)
            proof = Geometry(args, root, stack, result)
            if args.first_open:
                proof.first_open(top)
            else:
                proof.run()
            result['status'] = 'passed'
    except Exception as error:
        result['failure'] = {'type': type(error).__name__, 'message': str(error)[:1200]}
        raise
    finally:
        save(args.artifacts / 'result.json', result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--first-open', choices=('normal', 'inset'))
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(); os.umask(0o077)
    args.app = args.app.resolve(strict=True); args.artifacts = args.artifacts.resolve()
    if args.worker:
        observe(args, args.worker.resolve(strict=True))
        return
    args.artifacts.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    print('Portal geometry evidence:', run, flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix='gxde-geometry-') as temporary:
            root = Path(temporary)
            env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'QT_QPA_PLATFORM': 'xcb',
                   'LC_MESSAGES': 'zh_CN.UTF-8', 'LANGUAGE': 'zh_CN',
                   'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion', 'QT_ACCESSIBILITY': '1',
                   'PYTHONDONTWRITEBYTECODE': '1', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
                   'GTK_USE_PORTAL': '0', 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=' + temporary + '/no-system-bus',
                   'GXDE_GEOMETRY_OUTER_NET': os.readlink('/proc/self/ns/net'),
                   'GXDE_GEOMETRY_OUTER_PID': os.readlink('/proc/self/ns/pid')}
            for key in ('HOME', 'DSH_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME',
                        'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
                directory = root / key; directory.mkdir(mode=0o700); env[key] = str(directory)
            env['USERPROFILE'] = env['HOME']
            sp.run(['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '--mount-proc',
                    '--kill-child=KILL', 'sh', '-ec', 'ip link set lo up; exec dbus-run-session -- "$@"',
                    'private-portal-geometry', sys.executable, '-B', str(Path(__file__).resolve()),
                   '--worker', temporary, '--app', str(args.app), '--artifacts', str(run),
                   *(['--first-open', args.first_open] if args.first_open else [])],
                   cwd=root, env=env, check=True, timeout=55)
    except (sp.SubprocessError, OSError) as error:
        path = run / 'result.json'
        result = json.loads(path.read_bytes()) if path.exists() else {'feature': 'F053', 'steps': []}
        result.update(status='failed', launcherFailure={'type': type(error).__name__, 'code': getattr(error, 'returncode', None)})
        save(path, result)
        raise
    print('PASS: natural empty Portal stayed inside the native work area' if args.first_open else
          'PASS: observed manual geometry survived reopen and changed-scale restart', flush=True)


if __name__ == '__main__':
    main()
