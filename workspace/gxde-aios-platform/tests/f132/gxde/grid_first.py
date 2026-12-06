#!/usr/bin/python3
"""Native WL-1 grid admission before the sole held gesture crosses onto WL-2."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

import dbus
import dbus.lowlevel

from scenario import E, OBJECT, PEERS, SERVICE, Run, center, contains, require, save, sha, trace_marks
from grid_first_audit import CAPTURE_MODES, MOTION_FRAMES, cursor_receipt, motion_receipt

CHOICES = ('F132 other choice', 'F132 source choice 2')
CHOOSER = 'org.gxde.F132.CrossChooser'
BOUNDARY = 'org.gxde.F132.GridFirst'


class GridFirst(Run):
    def init(self):
        require(self.result['mode'] in ('grid-first', 'grid-first-mixed') and os.getcwd() == '/tmp' and
                os.environ.get('HOME') == '/tmp/f132-home' and os.environ.get('XDG_RUNTIME_DIR') == '/run/f132' and
                os.environ.get('WAYLAND_DISPLAY') == 'wayland-0' and not os.environ.get('WAYLAND_SOCKET') and
                not os.environ.get('DISPLAY') and os.environ.get('DBUS_SESSION_BUS_ADDRESS') == 'unix:path=/run/f132/bus',
                'not the private grid-first display and bus')
        for kind in ('pid', 'mnt', 'net', 'ipc', 'uts', 'user'):
            outer = os.environ.get('F132_OUTER_' + kind.upper())
            require(outer and outer != os.readlink('/proc/self/ns/' + kind), 'missing private namespace: ' + kind)
        self.bus = dbus.SessionBus(private=True)
        self.api = dbus.Interface(self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus', introspect=False), 'org.freedesktop.DBus')
        self.owner = str(self.api.GetNameOwner(SERVICE, timeout=2))
        require(int(self.api.GetConnectionUnixProcessID(str(self.bus.get_unique_name()), timeout=2)) == os.getpid(),
                'observer unique name is not bound to this scenario process')
        pid = int(self.api.GetConnectionUnixProcessID(self.owner, timeout=2))
        require(self.owner == self.native['owner'] and pid == self.native['compositorPid'] and
                os.path.samefile(f'/proc/{pid}/exe', '/gx/usr/bin/gxde-wlcom') and
                int(self.api.GetConnectionUnixUser(self.owner, timeout=2)) == os.getuid(), 'foreign native Portal owner')
        self.portal = dbus.Interface(self.bus.get_object(self.owner, OBJECT, introspect=False), SERVICE)
        self.screens = {s['name']: s for s in self.native['outputs']}
        require(set(self.screens) == {'WL-1', 'WL-2'} and len(self.native['outputs']) == 2, 'two native outputs required')
        self.left, self.right = (self.screens[n] for n in ('WL-1', 'WL-2'))
        require(self.left['x'] == self.left['y'] == self.right['y'] == 0 and self.right['x'] == self.left['width'] and
                self.left['scale'] == 1 and self.right['scale'] == (2 if self.result['mode'] == 'grid-first-mixed' else 1) and
                all(s['width'] * s['scale'] == s['pixelWidth'] and s['height'] * s['scale'] == s['pixelHeight'] and
                    s['width'] >= 320 and s['height'] >= 240 for s in self.screens.values()), 'wrong native output geometry')
        self.w = self.right['x'] + self.right['width']; self.h = max(self.left['height'], self.right['height'])
        self.result.update(owner=self.owner, compositorPid=pid, outputs=self.native['outputs'], controllerPid=os.getpid(),
                           controllerCaller=str(self.bus.get_unique_name()), beginRect=[8, 8, 120, 56],
                           observationSeconds=.4, outcome=None, migration=None, delivery=False, captures={})
        self.result['initialNative'] = {'windows': self.rows('ListWindows'), 'layout': self.rows('GetLayout')}
        require(not any(self.result['initialNative'].values()), 'native session not empty before owned participants')

    def observe(self, kind, st):
        # Run.observe retains its argument; one native state can label several
        # stages, each of which must retain its own wire and bus boundaries.
        st = st.copy()
        st['wireMarks'] = trace_marks()
        if kind == 'beforePress':
            with (E / 'consumer.wire').open('rb') as wire:
                st['wireMarks']['consumer'] = sum(len(line) for line in wire if line.endswith(b'\n'))
        token = secrets.token_hex(16)
        marker = dbus.lowlevel.SignalMessage('/org/gxde/F132/GridFirst', BOUNDARY, 'Observed')
        marker.append(kind, token, signature='ss')
        serial = self.bus.send_message(marker); self.bus.flush(); self.api.GetId(timeout=2)
        st['boundary'] = {'sender': self.result['controllerCaller'], 'serial': int(serial), 'stage': kind, 'token': token}
        super().observe(kind, st)

    def launch_all(self):
        self.launch('consumer'); ready = self.clients['consumer'].last; self.result['caller'] = ready['caller']
        require(ready['owner'] == self.owner and ready['caller'] != self.owner and
                int(self.api.GetConnectionUnixProcessID(ready['caller'], timeout=2)) == self.clients['consumer'].p.pid,
                'consumer is not bound to the real owner')
        self.launch('pointer')
        self.point(center(self.right)); self.launch('target')
        self.until('target-mapped', lambda st: st['target']['output'] == 'WL-2' and any(
            (r['title'], r['appId']) == PEERS['target'][:2] and contains(self.right, center(r)) for r in st['windows']))
        self.point(center(self.left)); self.clients['consumer'].call('a')
        st = self.until('source-choices-mapped', lambda st: st['consumer']['alternateMapped'] and st['consumer']['companionMapped'] and
                        all(sum(r['title'] == title and r['appId'] == CHOOSER and contains(self.left, center(r)) for r in st['windows']) == 1 for title in CHOICES))
        self.result['choiceUuids'] = [next(r['uuid'] for r in st['windows'] if r['title'] == title and r['appId'] == CHOOSER) for title in CHOICES]
        self.launch('source')
        st = self.until('source-mapped', lambda st: st['source']['output'] == 'WL-1' and st['source']['fullscreen'] and
                        any((r['title'], r['appId']) == PEERS['source'][:2] for r in st['windows']))
        for name in ('source', 'target'):
            rows = [r for r in st['windows'] if (r['title'], r['appId']) == PEERS[name][:2]]
            require(len(rows) == 1 and rows[0]['uuid'], 'ambiguous native ' + name)
            self.result[name + 'Uuid'] = rows[0]['uuid']; self.result[name + 'Pid'] = self.clients[name].p.pid
        self.owned = set(self.result['choiceUuids']) | {self.result['sourceUuid'], self.result['targetUuid']}
        require(len(self.owned) == 4 and {r['uuid'] for r in st['windows']} == self.owned and not st['layout'], 'foreign or missing ordinary window')
        source = st['source']
        require(source['originalMime'] == 'text/plain' and base64.b64decode(source['originalBytes64'], validate=True) == self.payload and
                source['originalSha256'] == sha(self.payload), 'original source data not attributable')
        rect = next(r for r in st['windows'] if r['uuid'] == self.result['sourceUuid'])
        press = center(rect); drag = [press[0] + min(64, rect['width'] // 4), press[1]]
        require(drag[0] - press[0] >= 24 and contains(rect, drag) and contains(self.left, press) and contains(self.left, drag), 'invalid source path')
        self.result['positions'].update(press=press, drag=drag)
        self.point(press); st = self.state()
        require(not st['pointer']['held'] and source['presses'] == source['starts'] == 0 and self.unread(st['target']) and not st['target']['enters'], 'not idle before gesture')
        self.observe('beforePress', st); self.result['pressMarks'] = trace_marks(); save(E / 'scenario.json', self.result)
        self.pointer('D'); self.until('pressed', lambda st: st['pointer']['held'] and st['source']['presses'] == 1 and not st['source']['starts'])
        self.point(drag)
        st = self.until('original-drag-held', lambda st: self.held(st) and st['consumer']['starts'] == 1)
        require(not st['layout'] and not st['consumer']['called'] and self.unread(st['target']) and not st['target']['enters'], 'premature admission or data')
        self.observe('sourceHeld', st)
        fence = self.clients['target'].call('t')
        require(fence['e'] == 'synced' and fence['pid'] == self.result['targetPid'] and self.unread(fence)
                and not fence['enters'], 'receiver did not fence its native display queue before admission')

    def untouched(self, st, allow_closed=False):
        src, dst, cons = st['source'], st['target'], st['consumer']
        require(st['pointer']['held'] and src['presses'] == src['starts'] == 1 and src['finishes'] in (0, 1) and
                not src['error'] and not dst['error'] and self.unread(dst) and not dst['enters'] and cons['drops'] == 0,
                'original gesture changed, or target entered/read without inspected selection')
        if not allow_closed or not cons['closes']:
            require(self.held(st) and cons['starts'] == 1 and cons['ends'] == 0, 'original native drag is no longer live')
        require({r['uuid'] for r in st['windows']} == self.owned and all(r['uuid'] in self.owned for r in st['layout']), 'unowned or missing native window')
        return True

    def capture_pose(self, label, output, point):
        # The pointer roundtrip only orders input. Observe its actual location
        # on both outputs using stable frames before and after cursor inclusion.
        before = self.state(); self.untouched(before, allow_closed=True); self.observe(label + 'Capture', before)
        capture = self.result['captures'][label] = {'point': point, 'output': output, 'frames': {}, 'startedNs': time.monotonic_ns()}
        modes = CAPTURE_MODES if label == 'before' else MOTION_FRAMES
        for variant, include_cursor in modes.items():
            if variant == 'moved':
                self.point(self.result['positions']['motionControl'])
                middle = self.state(); self.untouched(middle, allow_closed=True)
                require(middle['layout'] == before['layout'], 'neutral control changed the grid layout')
            children = {}
            try:
                deadline = time.monotonic() + 3
                for name in ('WL-1', 'WL-2'):
                    stem = f'grid-{label}-{name}-{variant}'
                    path = E / (stem + '.ppm')
                    argv = ['/lab/usr/bin/grim', '-t', 'ppm', '-o', name]
                    if self.result['mode'] == 'grid-first-mixed':
                        argv += ['-s', str(int(self.screens[name]['scale']))]
                    if include_cursor: argv += ['-c']
                    argv += [str(path)]
                    with (E / (stem + '.wire')).open('wb') as wire:
                        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=wire)
                    children[name] = child
                    require(os.path.samefile(f'/proc/{child.pid}/exe', '/lab/usr/bin/grim'), 'foreign capture child')
                    capture['frames'][stem] = {'argv': argv, 'pid': child.pid, 'exe': '/lab/usr/bin/grim', 'exit': None}
                for name, child in children.items():
                    stem = f'grid-{label}-{name}-{variant}'
                    timed_out = False
                    try: code = child.wait(timeout=max(0, deadline - time.monotonic()))
                    except subprocess.TimeoutExpired:
                        timed_out = True; child.kill(); code = child.wait()
                    capture['frames'][stem].update(exit=code, timedOut=timed_out)
                    save(E / 'scenario.json', self.result)
                    require(code == 0 and not timed_out, 'native cursor capture failed: ' + stem)
            finally:
                for child in children.values():
                    if child.poll() is None: child.kill(); child.wait()
        after = self.state(); self.untouched(after, allow_closed=True)
        require(after['layout'] == before['layout'] and all(after['consumer'][k] == before['consumer'][k] for k in ('starts', 'ends', 'drops', 'closes')), 'native state changed across cursor captures')
        self.observe(label + 'CaptureEnd', after)
        capture['finishedNs'] = time.monotonic_ns()
        capture['cursor'] = (cursor_receipt(E, label, self.native['outputs'], output, point) if label == 'before' else
                             motion_receipt(E, self.native['outputs'], point, self.result['positions']['motionControl']))
        save(E / 'scenario.json', self.result)
        return after

    def select_and_release(self):
        self.result['stage'] = 'source-output-admission'
        reply = self.clients['consumer'].call('l'); self.result['admission'] = reply; self.event('consumer-begin', reply=reply)
        st = self.state(); self.observe('admission', st)
        require(reply['called'] and reply['beginCount'] == 1 and reply['beginRect'] == self.result['beginRect'], 'no original source-side show attempt')
        if not reply['granted']:
            # Other Status failures are never accepted as a denial. The auditor
            # additionally requires the real owner's one Boolean-false reply.
            require(reply['code'] == 2 and reply['reason'] == 'The compositor refused BeginPortal' and not st['layout'] and
                    not st['consumer']['mapped'], 'failure is not an explicit native BeginPortal refusal')
            self.result.update(outcome='refused', migration='not-tested', delivery=False)
            self.cancel_and_release(st)
            return
        require(reply['code'] == 0, 'non-OK admission')
        choices = set(self.result['choiceUuids'])
        def opened(st):
            self.untouched(st)
            return st['consumer']['granted'] and st['consumer']['mapped'] and st['consumer']['exposed'] and choices <= {r['uuid'] for r in st['layout']}
        first = None
        def source_settled(st):
            nonlocal first
            if not opened(st):
                first = None
                return False
            require(all(contains(self.left, center(r)) for r in st['layout']), 'grid did not open on WL-1')
            # GetLayout includes the overview animation. Start the witness interval
            # at the last changed frame, not at the first exposed frame.
            if first is None or first['layout'] != st['layout']:
                first = st
                self.observe('gridBefore', st)
            return st['ns'] - first['ns'] >= self.result['observationSeconds'] * 1_000_000_000
        stable = self.until('stable-grid-on-source', source_settled)
        self.observe('beforeCross', stable)
        before = self.capture_pose('before', 'WL-1', self.result['positions']['drag'])
        require(before['layout'] == stable['layout'], 'grid changed before crossing')
        # Keep away from ordinary windows and reserve a margin for the cursor.
        candidates = [[self.right['x'] + 48, self.right['height'] - 96], [self.w - 48, self.right['height'] - 96]]
        transit = next((p for p in candidates if contains(self.right, p) and not any(contains(r, p) for r in before['windows'])), None)
        if transit is None: transit = self.clear_point(self.right, before['windows'])
        require(transit is not None, 'no clear WL-2 transit outside ordinary windows')
        self.result['positions']['transit'] = transit; self.point(transit)
        st = self.state(); self.untouched(st, allow_closed=True); self.observe('afterCross', st)
        previous = None; since = 0
        def settled(st):
            nonlocal previous, since
            self.untouched(st, allow_closed=True)
            signature = (st['layout'], st['consumer']['ends'], st['consumer']['closes'])
            if signature != previous:
                previous = signature; since = time.monotonic(); self.observe('afterSettledStart', st)
            return time.monotonic() - since >= self.result['observationSeconds']
        st = self.until('settled-after-cross', settled); self.observe('afterSettled', st)
        # Only measure a held translation over unoccupied desktop. Neither the
        # ordinary receiver nor an offered thumbnail may be traversed here.
        obstacles = st['windows'] + st['layout']
        for dx, dy in ((160, 0), (-160, 0), (0, -160), (0, 160)):
            path = ([transit[0] + dx * i // 160, transit[1] + dy * i // 160] for i in range(161))
            if all(contains(self.right, p) and not any(contains(r, p) for r in obstacles) for p in path):
                self.result['positions']['motionControl'] = [transit[0] + dx, transit[1] + dy]; break
        else: raise RuntimeError('no unoccupied same-output control path')
        after = self.capture_pose('after', 'WL-2', transit)
        require(after['layout'] == st['layout'], 'layout changed after settling')
        self.result['migration'] = ('did-migrate' if any(contains(self.right, center(r)) for r in after['layout']) else
                                    'closed' if not after['layout'] else 'source-output-only')
        tiles = [r for r in after['layout'] if r['uuid'] == self.result['targetUuid'] and contains(self.right, center(r))]
        self.result['targetOffered'] = bool(tiles)
        if not tiles:
            if not after['layout']:
                require(after['consumer']['closes'] == 1 and not after['consumer']['mapped'], 'empty layout without an actual PortalClosed is not a verified negative')
                self.result['outcome'] = 'closed'
            else:
                require(after['consumer']['closes'] == after['consumer']['ends'] == 0 and after['consumer']['granted'] and self.held(after), 'not-offered requires the original live grant')
                self.result['outcome'] = 'not-offered'
            self.cancel_and_release(after)
            return
        require(len(tiles) == 1 and self.held(after) and after['consumer']['granted'] and after['consumer']['mapped'] and
                after['consumer']['exposed'] and after['consumer']['ends'] == after['consumer']['closes'] == 0, 'offered target without original live grant')
        target = next(r for r in after['windows'] if r['uuid'] == self.result['targetUuid'])
        reserved = dict(zip(('x', 'y', 'width', 'height'), self.result['beginRect']))
        point = self.clear_point(tiles[0], [target, reserved] + [r for r in after['layout'] if r['uuid'] != self.result['targetUuid']])
        require(point is not None and contains(self.right, point), 'no safe actual target tile point outside its ordinary window')
        self.result['positions']['selection'] = point; self.result['selectedOutsideOrdinaryTarget'] = True
        self.result['layout'] = after['layout']; self.point(point)
        def entered(st):
            require(self.held(st) and self.unread(st['target']) and st['consumer']['granted'] and
                    st['consumer']['ends'] == st['consumer']['closes'] == st['consumer']['drops'] == 0 and st['layout'] == after['layout'], 'grant or actual layout changed before release')
            return st['target']['enters'] > 0 and st['target']['willing'] and 'text/plain' in st['target']['offered']
        selected = self.until('actual-grid-selection', entered); self.observe('gridSelected', selected)
        self.release()
        final = self.until('delivered-terminal', lambda st: not st['pointer']['held'] and st['source']['finishes'] == 1 and
                           not st['source']['dragging'] and st['target']['eof'] and st['consumer']['ends'] == st['consumer']['drops'] == 1 and not st['layout'])
        self.observe('released', final); src, dst, cons = (final[r] for r in ('source', 'target', 'consumer'))
        require(not src['error'] and not dst['error'] and src['presses'] == src['starts'] == src['finishes'] == 1 and
                dst['drops'] == dst['reads'] == dst['accepts'] == 1 and dst['receivedMime'] == 'text/plain' and
                base64.b64decode(dst['bytes64'], validate=True) == self.payload and cons['accepted'] and cons['droppedUuid'] == self.result['targetUuid'], 'no original native byte/EOF delivery')
        self.result.update(outcome='delivered', delivery=True)
        self.result['terminal'] = {'outcome': 'delivered', 'sourceAction': src['action'], 'sha256': sha(self.payload), 'bytes': len(self.payload), 'eof': dst['eof']}

    def release(self):
        self.result['releaseMarks'] = trace_marks(); self.result['releaseCommandNs'] = time.monotonic_ns()
        save(E / 'scenario.json', self.result); self.pointer('U')

    def cancel_and_release(self, st):
        self.observe('beforeCancel', st)
        self.event('consumer-hide', reply=self.clients['consumer'].call('h'))
        expected_notices = int(self.result['outcome'] == 'not-offered')
        def cancelled(st):
            cons = st['consumer']
            # CancelPortal can report PortalDropped("", false) without a destination
            # or data transfer. Require that exact terminal, never just its signal name.
            require(self.unread(st['target']) and not st['target']['enters'] and cons['drops'] <= expected_notices
                    and not cons['accepted'] and cons['droppedUuid'] == '', 'unexpected destination or data on cancellation')
            return not st['layout'] and not cons['mapped'] and cons['drops'] == expected_notices
        st = self.until('cancelled-layout', cancelled)
        neutral = self.result['positions'].get('transit') or self.clear_point(self.right, st['windows'])
        require(neutral is not None and contains(self.right, neutral) and not any(contains(r, neutral) for r in st['windows']), 'no neutral release location')
        self.result['positions']['neutralRelease'] = neutral; self.point(neutral)
        st = self.state()
        require(st['pointer']['held'] and cancelled(st), 'not safely cancelled before neutral release')
        self.observe('beforeRelease', st); self.release()
        final = self.until('cancelled-terminal', lambda st: not st['pointer']['held'] and st['source']['finishes'] == 1 and
                           not st['source']['dragging'] and st['consumer']['ends'] == 1 and not st['layout'])
        self.observe('released', final)
        require(cancelled(final) and final['source']['action'] == 'ignore'
                and final['source']['presses'] == final['source']['starts'] == 1 and not final['source']['error'],
                'cancellation did not preserve fail-closed original data')
        self.result['terminal'] = {'outcome': self.result['outcome'], 'migration': self.result['migration'], 'delivery': False,
                                   'sourceAction': final['source']['action'], 'targetDrops': final['target']['drops'],
                                   'targetAccepts': final['target']['accepts'], 'targetReads': final['target']['reads'],
                                   'portalDropNotifications': final['consumer']['drops'], 'accepted': final['consumer']['accepted'],
                                   'destinationUuid': final['consumer']['droppedUuid'],
                                   'neutralRelease': neutral}


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in ('grid-first', 'grid-first-mixed'): raise SystemExit(64)
    raise SystemExit(GridFirst(sys.argv[1]).run())
