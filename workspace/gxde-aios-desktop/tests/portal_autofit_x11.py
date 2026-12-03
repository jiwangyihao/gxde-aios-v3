#!/usr/bin/env python3
"""Observe the shipping automatic Portal around an external QDrag. X11 only, private desktop."""
import argparse
import configparser
import ctypes as C
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import traceback

from portal_popup_x11 import PORTAL, SOURCE, PIN, Proof, identity, require, save, _run
from attachments.verify import boot_display

GATE = '窗口跃迁区'
CANCEL = '取消窗口选择'
LOWER = '打开独立待办窗口'


def inside(rect, bounds):
    x, y, w, h = rect
    a, b, width, height = bounds
    return w > 0 and h > 0 and a <= x and b <= y and x + w <= a + width and y + h <= b + height


class Geometry(Proof):
    def workarea(self):
        n = self.native
        which = n.property(n.root, '_NET_CURRENT_DESKTOP')[0]
        area = n.property(n.root, '_NET_WORKAREA')[4 * which:4 * which + 4]
        require(len(area) == 4 and min(area[2:]) > 0, 'No valid WM work area')
        return area

    def hit_path(self, x, y):
        # Ask the server which surface is actually at this point without moving the drag over a button.
        n = self.native
        window, chain = n.root, []
        while True:
            rx, ry, child = C.c_int(), C.c_int(), C.c_ulong()
            if not n.x.XTranslateCoordinates(n.display, n.root, window, x, y, C.byref(rx), C.byref(ry), C.byref(child)) or not child.value:
                return chain
            window = child.value
            chain.append(window)

    def controls(self):
        return [n for n in self.access.in_window(self.app.pid, PORTAL) if n.visible]

    def settle(self, opened, previous=None):
        stable = [None, 0.0]
        def observed():
            w = self.window(PORTAL)
            if not w:
                return None
            names = {n.name for n in self.controls()}
            if ((CANCEL in names) != opened or (opened and not any(n.startswith('切换到窗口：') for n in names))
                    or (previous is not None and ((w['rect'][3] <= previous) if opened else (w['rect'][3] >= previous)))):
                stable[0] = None
                return None
            stamp = time.monotonic()
            if stable[0] != w['rect']:
                stable[:] = [w['rect'], stamp]
            return w if stamp - stable[1] >= .06 else None
        return self.until(observed, 'Native Portal/grid did not settle ' + ('expanded' if opened else 'collapsed'))

    def measure(self, row, stage):
        from PIL import ImageGrab
        n = self.native
        n.pump()
        w = self.window(PORTAL)
        require(w is not None, 'No mapped shipping Portal to measure')
        area = self.workarea()
        controls = []
        for node in self.controls():
            if node.name not in (GATE, CANCEL, PIN, LOWER, '添加文本') and not node.name.startswith('切换到窗口：'):
                continue
            x, y, width, height = node.rect
            hit = self.hit_path(x + width // 2, y + height // 2)
            controls.append(dict(name=node.name, rect=node.rect, enabled=node.enabled, hitPath=hit,
                                 reachable=node.enabled and inside(node.rect, area) and inside(node.rect, w['rect']) and w['xid'] in hit))
        shot = self.args.artifacts / (row['case'] + '-' + stage + '.png')
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
            screen.save(shot)
        observed = dict(window=w, workarea=area, input=n.snapshot(), controls=controls, inside=inside(w['rect'], area),
                        lowerReachable=any(c['name'] == LOWER and c['reachable'] for c in controls), screenshot=shot.name)
        row[stage] = observed
        save(self.args.artifacts / 'result.json', self.result)
        return observed

    def automatic(self, where):
        n = self.native
        require(not self.window(PORTAL), 'Auto case must start hidden')
        area = self.workarea()
        ax, ay, aw, ah = area
        tx, ty = ax + aw // 3, ay + (ah - 12 if where == 'bottom' else ah // 8)
        row = {'case': where, 'triggerPointer': [tx, ty]}
        self.result['cases'].append(row)
        _run('xdotool', 'windowactivate', '--sync', self.source_xid)
        self.until(lambda: n.active() == self.source_xid, 'Independent drag source not active')
        button = self.control(SOURCE, '拖入原始文件')
        x, y, w, h = button.rect
        x += w // 2; y += h // 2
        self.read_source(); offset = len(self.source_rows); mark = n.mark()
        row['focusBefore'] = n.snapshot()
        try:
            self.down = True
            _run('xdotool', 'mousemove', x, y, 'mousedown', 1, 'mousemove', x + 36, y, 'mousemove', tx, ty)
            def started():
                self.read_source()
                return len(self.source_rows) > offset and n.selection()
            self.until(started, 'Independent source did not start a QDrag')
            require(self.source_rows[offset]['event'] == 'drag-started' and self.source_rows[offset]['urls'] == [self.file.as_uri()], 'Wrong external drag')
            self.settle(False)
            before = self.measure(row, 'before')
            require(before['window']['overrideRedirect'] and before['input']['button1Down'] and before['input']['xdndOwner'], 'Not the automatic held-drag overlay')
            require(before['inside'] and before['lowerReachable'], 'Initial panel does not fit the real work area')
            left, top, width, height = before['window']['rect']
            if where == 'bottom':
                require(abs(top + height - (ay + ah)) <= 1, 'Gesture did not actually show at the bottom edge')
            gate = self.control(PORTAL, GATE, action=False)
            gx, gy, gw, gh = gate.rect
            _run('xdotool', 'mousemove', gx + gw // 2, gy + gh // 2)
            self.settle(True, height)
            expanded = self.measure(row, 'expanded')
            # Leave the navigation gate/grid without dropping or selecting a tile. The same automatic window must shrink.
            _run('xdotool', 'mousemove', ax + aw - 8, ay + 8)
            self.settle(False, expanded['window']['rect'][3])
            collapsed = self.measure(row, 'collapsed')
            _run('xdotool', 'mouseup', 1); self.down = False
            def returned():
                self.read_source()
                return self.source_rows[offset + 1:]
            row['returned'] = self.until(returned, 'No external drag-finished receipt')[0]
            self.until(lambda: not self.window(PORTAL), 'Empty automatic Portal did not unmap on release')
            require(row['returned']['event'] == 'drag-finished' and row['returned']['dropAction'] == 'ignore', 'Navigation accepted source content')
            n.pump()
            row['portalFocusIn'] = [e for e in n.events[mark:] if e['kind'] == 'focus-in' and e['mode'] == 0 and e['identity'].get('pid') == self.app.pid]
            frames = (before, expanded, collapsed)
            require(all(f['window']['xid'] == before['window']['xid'] and f['input']['focusPid'] == self.source.pid
                        and f['input']['activeWindow'] == self.source_xid and f['input']['button1Down'] for f in frames)
                    and not row['portalFocusIn'], 'Overlay remapped or stole focus')
            targets = [c for c in expanded['controls'] if c['name'].startswith('切换到窗口：')]
            checks = {'expansionFits': expanded['inside'], 'expandedFooterReachable': expanded['lowerReachable'],
                      'pickerReachable': bool(targets) and all(c['reachable'] for c in targets),
                      'cancelReachable': any(c['name'] == CANCEL and c['reachable'] for c in expanded['controls']),
                      'collapsedFits': collapsed['inside'] and collapsed['lowerReachable'],
                      'collapseRestoresRectangle': collapsed['window']['rect'] == before['window']['rect']}
            if where == 'roomy':
                checks['roomyOriginStable'] = all(f['window']['rect'][:2] == [left, top] for f in frames)
            row['checks'] = checks
        finally:
            self.release_on_exit()

    def manual_case(self):
        row = {'case': 'manual'}; self.result['cases'].append(row)
        self.forward('--portal')
        w = self.until(lambda: self.window(PORTAL), 'Manual window did not map')
        require(not w['overrideRedirect'], 'Manual window mapped as passive overlay')
        _run('xdotool', 'windowsize', '--sync', w['xid'], 636, 508, 'windowmove', '--sync', w['xid'], 208, 106,
             'windowactivate', '--sync', w['xid'])
        def saved():
            pref = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
            cp = configparser.RawConfigParser(); cp.read(pref)
            current = self.window(PORTAL)
            return cp.has_option('panel', 'manualSize') and current and current['rect'][2:] == [636, 508]
        self.until(saved, 'User-selected size was not saved')
        before = self.measure(row, 'before')
        for action, next_action, key in [('更多操作','收起操作','expanded'),('收起操作','更多操作','collapsed')]:
            self.click(PORTAL, action); self.control(PORTAL, next_action)
            self.measure(row, key)
        self.hide(); self.forward('--portal'); self.control(PORTAL, '添加文本')
        restored = self.measure(row, 'reopened')
        row['checks'] = {'manualGeometryAndFocus': all(f['window']['rect'] == before['window']['rect'] and
            f['inside'] and f['lowerReachable'] and not f['window']['overrideRedirect'] and f['input']['focusPid'] == self.app.pid
            for f in (before, row['expanded'], row['collapsed'], restored))}


def worker(a):
    result = {'status':'incomplete', 'cases':[], 'binaries':{k:identity(getattr(a,k)) for k in ('app','source')}, 'scope':'Physical X11 input on private Qt windows at 96 DPI; no storage or delivery test.'}
    try:
        for ns in ('net','pid','mnt'):
            require(os.readlink('/proc/self/ns/'+ns) != os.environ['OUTER_'+ns], 'Not in a private '+ns+' namespace')
        require({r['ifname'] for r in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'} and not os.getenv('DISPLAY'), 'Refusing inherited desktop/network')
        require(os.environ['HOME'] == os.environ['M9_TEST_HOME'] and Path(os.environ['DSH_HOME']) == Path(os.environ['M9_LANE'])/'profile/dsh', 'Wrong profile')
        root = Path('/tmp/observe'); root.mkdir(mode=0o700)
        with ExitStack() as stack:
            boot_display(stack, root, isolated_socket_dir=True)
            proof = Geometry(a, root, stack, result)
            try:
                for where in a.cases:
                    if where == 'manual': proof.manual_case()
                    else: proof.automatic(where)
                    save(a.artifacts/'result.json', result)
            finally:
                proof.release_on_exit(); proof.native.pump(); save(a.artifacts/'events.json', proof.native.events)
        result['status'] = 'passed' if all(all(row['checks'].values()) for row in result['cases']) else 'geometry-failed'
        return int(result['status'] != 'passed')
    except Exception:
        result['error'] = traceback.format_exc(); print(result['error'], file=sys.stderr); return 2
    finally:
        save(a.artifacts/'result.json',result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('app','source','artifacts'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--cases',choices=('bottom','roomy','manual'),nargs='+',default=['bottom','roomy','manual'])
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    a=parser.parse_args();os.umask(0o077);a.app=a.app.resolve(strict=True);a.source=a.source.resolve(strict=True);a.artifacts=a.artifacts.resolve()
    if a.worker:return worker(a)
    lane=Path(os.environ['M9_LANE']).resolve(strict=True);home=Path(os.environ['M9_TEST_HOME']).resolve(strict=True)
    require(home.is_relative_to(lane/'profile') and home != lane/'profile' and a.artifacts.is_relative_to(lane/'evidence'), 'Use W7 private home and evidence paths')
    a.artifacts.mkdir(mode=0o700,parents=True,exist_ok=False)
    prof=Path(tempfile.mkdtemp(prefix='autogrid-',dir=lane/'profile'))
    for sub in ('dsh','tmp','tmp/r','tmp/.X11-unix','home','home/config','home/config/openbox','home/data','home/cache','home/state'):(prof/sub).mkdir(mode=0o700)
    (prof/'tmp/.X11-unix').chmod(0o1777)
    # Real WM margins, not a made-up clipping rectangle. Sample _NET_WORKAREA for each frame.
    (prof/'home/config/openbox/rc.xml').write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><margins><top>18</top><bottom>52</bottom></margins></openbox_config>')
    env=dict(PATH='/usr/bin:/bin',HOME=str(home),USERPROFILE=str(home),M9_TEST_HOME=str(home),M9_LANE=str(lane),DSH_HOME=str(lane/'profile/dsh'),
             QT_QPA_PLATFORM='xcb',QT_SCALE_FACTOR='1',QT_FONT_DPI='96',QT_QUICK_BACKEND='software',QT_ACCESSIBILITY='1',
             LANG='C.UTF-8',LC_ALL='C.UTF-8',LANGUAGE='zh_CN',TMPDIR='/tmp',XDG_RUNTIME_DIR='/tmp/r',PYTHONDONTWRITEBYTECODE='1',
             DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true',DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/no-system-bus')
    env.update({'XDG_'+v+'_HOME':str(home/s) for v,s in (('CONFIG','config'),('DATA','data'),('CACHE','cache'),('STATE','state'))})
    env.update({'OUTER_'+n:os.readlink('/proc/self/ns/'+n) for n in ('net','pid','mnt')})
    cmd=['unshare','--user','--map-root-user','--net','--mount','--propagation','private','--pid','--fork','--mount-proc','--kill-child=KILL','sh','-ec',
         'ip link set lo up; mount --bind "$1/tmp" /tmp; mount --bind "$1/dsh" "$DSH_HOME"; mount --bind "$1/home" "$HOME"; shift; exec dbus-run-session -- "$@"',
         'autogrid',str(prof),sys.executable,'-B',str(Path(__file__).resolve()),'--worker','--app',str(a.app),'--source',str(a.source),'--artifacts',str(a.artifacts),'--cases',*a.cases]
    save(a.artifacts/'launch.json',dict(command=cmd,env=env,profile=str(prof)))
    with (a.artifacts/'worker.log').open('xb') as log:
        rc=sp.run(cmd,cwd=prof,env=env,stdin=sp.DEVNULL,stdout=log,stderr=log,timeout=95).returncode
    (a.artifacts/'worker.exit').write_text(str(rc)+'\n');print(a.artifacts/'result.json',flush=True);return rc


if __name__=='__main__':sys.exit(main())
