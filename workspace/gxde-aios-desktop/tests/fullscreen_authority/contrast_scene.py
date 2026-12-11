"""Native maximized/fullscreen contrast in the private compositor managed by run.py."""
import configparser
import hashlib
import json
import os
from pathlib import Path
import signal
import re
import subprocess as sp
import sys
import time
import traceback
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scene import (APP, PEER, ROOT, ACTIVE, FOCUSED, COMPONENT, ACCESSIBLE, PROPERTIES, WLRCTL, Accessibility,
                   Child, Failure, Host, PrivateSession, Wayland, assert_fresh, assert_running,
                   fresh_home, pending, require, wait_for, write_result)

CHECKED = 1 << 4
POLICY = '全屏时隐藏传送门'
PIN = '固定传送门面板'

class PortalService:
    """Observe only the attested compositor; never publish fullscreen signals."""
    def __init__(self, private, report):
        import dbus
        from dbus.mainloop.glib import DBusGMainLoop
        from gi.repository import GLib
        DBusGMainLoop(set_as_default=True)
        self.private, self.context = private, GLib.MainContext.default()
        self.bus = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])
        self.daemon = dbus.Interface(self.bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus"),
                                     "org.freedesktop.DBus")
        self.owner = str(self.daemon.GetNameOwner("org.gxde.Portal", timeout=2))
        self.pid = int(self.daemon.GetConnectionUnixProcessID(self.owner, timeout=2))
        require(self.pid == private.wayland_pid, "portal-signal-owner-not-compositor")
        proxy = self.bus.get_object(self.owner, "/org/gxde/Portal", introspect=False)
        self.native = dbus.Interface(proxy, "org.gxde.Portal")
        xml = str(dbus.Interface(proxy, "org.freedesktop.DBus.Introspectable").Introspect(timeout=2))
        Path("/evidence/portal-introspection.xml").write_text(xml)
        self.events = report.setdefault("fullscreenSignals", [])
        self.match = self.bus.add_signal_receiver(self.changed, signal_name="FullscreenChanged",
            dbus_interface="org.gxde.Portal", bus_name=self.owner, path="/org/gxde/Portal",
            sender_keyword="sender")
        socket_info = Path("/run/f052/wayland-0").stat()
        report["portalService"] = {"owner": self.owner, "pid": self.pid,
            "waylandSocket": "/run/f052/wayland-0", "socketInode": socket_info.st_ino,
            "socketUid": socket_info.st_uid, "namespaces": private.space,
            "subscriptionMonotonicNs": time.monotonic_ns(),
            "introspectionSha256": hashlib.sha256(xml.encode()).hexdigest(),
            "declaresFullscreenChanged": 'name="FullscreenChanged"' in xml}

    def changed(self, value, sender):
        require(str(sender) == self.owner and int(value) in (0, 1), "foreign-fullscreen-signal")
        self.events.append({"sender": str(sender), "fullscreen": bool(value),
                            "observedMonotonicNs": time.monotonic_ns()})

    def attest(self):
        self.private.attest()
        require(str(self.daemon.GetNameOwner("org.gxde.Portal", timeout=2)) == self.owner
                and int(self.daemon.GetConnectionUnixProcessID(self.owner, timeout=2)) == self.pid,
                "portal-service-owner-changed")
        while self.context.pending():
            self.context.iteration(False)

    def windows(self):
        self.attest()
        return [[str(value) if index < 3 else int(value) for index, value in enumerate(row)]
                for row in self.native.ListWindows(timeout=2)]

    def close(self):
        self.match.remove()
        self.bus.close()


class PanelRaster:
    """Match the interior of this run's pinned, app-owned panel in compositor output.
    Never write pixels to disk. The owned fullscreen helper is the negative control.
    """
    def __init__(self, wm, rect):
        import numpy as np
        self.np, self.wm = np, wm
        frame, self.shape = self.raster()
        x, y, width, height = map(int, rect)
        require(width >= 250 and height >= 180 and x >= 0 and y >= 0
                and x + width <= self.shape[0] and y + height <= self.shape[1], 'unusable-owned-reference-region')
        # Exclude decorations, resize borders, and cursor; retain multiple rows of actual panel text/controls.
        ref = frame[(y + 22)//2:(y + height - 12)//2, (x + 15)//2:(x + width - 15)//2].copy()
        self.rh, self.rw = ref.shape
        self.fp = hashlib.sha256(ref.tobytes()).hexdigest()
        self.energy = float(np.sum(ref * ref))
        require(self.energy > 5000 and np.count_nonzero(ref > 10) >= 100, 'untextured-panel-reference')
        self.fshape = frame.shape
        self.ft = np.fft.rfft2(ref, s=self.fshape)

    def capture(self):
        from io import BytesIO
        from PIL import Image

        self.wm.owned()
        result = sp.run(['/lab/usr/bin/grim', '-s', '1', '-t', 'ppm', '-o', 'WL-1', '-'],
                        env=self.wm.private.control_env, cwd='/tmp', stdout=sp.PIPE, stderr=sp.DEVNULL,
                        stdin=sp.DEVNULL, timeout=5)
        require(result.returncode == 0 and result.stdout.startswith(b'P6') and len(result.stdout) <= 12*1024**2,
                'private-output-capture-failed')
        img = Image.open(BytesIO(result.stdout))
        require(img.width <= 2048 and img.height <= 2048, 'unbounded-private-output')
        return img.convert('RGB')

    def raster(self):
        from PIL import Image

        img = self.capture()
        np = self.np
        size = img.size
        scaled = np.asarray(img.convert('L').resize((img.width//2,img.height//2), Image.Resampling.BOX), dtype=np.float32)
        grad = np.abs(np.diff(scaled, axis=1, prepend=scaled[:,:1])) + np.abs(np.diff(scaled, axis=0, prepend=scaled[:1,:]))
        return grad, size

    def observe(self):
        np = self.np
        frame, size = self.raster()
        require(size == self.shape, 'private-output-mode-changed')
        h, w = self.rh, self.rw
        power = np.pad(np.cumsum(np.cumsum(frame.astype(np.float64)**2, axis=0),axis=1), ((1,0),(1,0)))
        energy = power[h:,w:] + power[:-h,:-w] - power[:-h,w:] - power[h:,:-w]
        hits = np.fft.irfft2(np.fft.rfft2(frame) * np.conj(self.ft), s=self.fshape)
        scores = hits[:energy.shape[0],:energy.shape[1]] / np.sqrt(np.maximum(1, energy)*self.energy)
        y, x = np.unravel_index(int(np.argmax(scores)), scores.shape)
        score = round(float(scores[y,x]), 4)
        return {'reference': self.fp, 'score': score, 'match': score >= .76,
                'distinctlyAbsent': score <= .52, 'x': 2*int(x), 'y': 2*int(y), 'captureExit': 0}

    def restored_panel(self, fullscreen_frame, panel):
        from PIL import ImageChops

        frame = self.capture()
        require(frame.size == fullscreen_frame.size, 'private-output-mode-changed')
        bounds = ImageChops.difference(fullscreen_frame, frame).getbbox()
        width, height = panel.rect[2:]
        # The peer paints the same buffer at maximized and fullscreen size.
        # Returning in a passive layer can change the panel width, position and styling.
        visible = bool(bounds and width > 0 and height > 0
                       and abs(bounds[2] - bounds[0] - width) <= 4
                       and abs(bounds[3] - bounds[1] - height) <= 4)
        return {'changedBounds': bounds, 'panelSize': (width, height), 'visible': visible}


class Windows(Accessibility):
    """Read the public Qt accessibility tree; always bind it to this installation's PID."""
    def roots(self):
        self.desktop.owned()
        if self.root is None:
            found = []
            for name in self.bus.list_names():
                if not name.startswith(':') or self.owner(name) != self.desktop.process.pid:
                    continue
                try:
                    self.call(name, ROOT, ACCESSIBLE, 'GetChildren')
                except self.dbus.DBusException as e:
                    if e.get_dbus_name() not in ('org.freedesktop.DBus.Error.UnknownObject', 'org.freedesktop.DBus.Error.UnknownMethod', 'org.freedesktop.DBus.Error.UnknownInterface'):
                        raise
                    continue
                found.append(str(name))
            require(len(found) <= 1, 'ambiguous-qt-process')
            if not found: return []
            self.root = (found[0], ROOT)
        require(self.owner(self.root[0]) == self.desktop.process.pid, 'qt-bus-owner-changed')
        return [self.node(str(bus) or self.root[0], str(path)) for bus,path in self.call(*self.root, ACCESSIBLE, 'GetChildren')]

    def locate(self, fragment, exclude=()):
        nodes = [n for n in self.roots() if n.visible and fragment in n.name and n.path not in exclude]
        require(len(nodes) <= 1, 'ambiguous-qt-window')
        return nodes[0] if nodes else None

    def control(self, frame, name, role=None):
        self.desktop.owned()
        require(self.owner(frame.bus) == self.desktop.process.pid, 'foreign-qt-control')
        todo, seen = [(frame.bus, frame.path)], set()
        while todo:
            bus, path = todo.pop()
            if path.endswith('/null') or path in seen: continue
            seen.add(path)
            require(bus == frame.bus and len(seen) < 1400, 'foreign-or-oversize-control-tree')
            try:
                node = self.node(bus, path)
                if node.name == name and node.visible and (role is None or self.call(bus,path,ACCESSIBLE,'GetRoleName') == role): return node
                todo.extend((str(b) or bus,str(p)) for b,p in self.call(bus,path,ACCESSIBLE,'GetChildren'))
            except self.dbus.DBusException as err:
                if err.get_dbus_name()=='org.freedesktop.DBus.Error.UnknownObject':return None
                raise
        return None

    def action(self, frame, name, operation, role=None):
        node = wait_for('missing-control-'+name, lambda:self.control(frame,name,role), 8)
        require(node.enabled and 'Action' in node.interfaces, 'control-not-actionable-'+name)
        iface='org.a11y.atspi.Action'
        n=int(self.call(node.bus,node.path,PROPERTIES,'Get',iface,'NActions'))
        require(0 < n <= 16, 'invalid-action-count')
        actions=[str(self.call(node.bus,node.path,iface,'GetName',self.dbus.Int32(i))).casefold() for i in range(n)]
        require(actions.count(operation)==1, 'unavailable-action-'+name)
        require(self.call(node.bus,node.path,iface,'DoAction',self.dbus.Int32(actions.index(operation))), 'refused-qt-action-'+name)
        return node


class Monitor(Wayland):
    def __init__(self, private, service):
        super().__init__(private)
        self.service = service

    def owned(self):
        self.private.attest(); self.service.attest()
        for c in self.clients: c.owned()


class Installed(Child):
    def __init__(self, private, host):
        home=fresh_home('/tmp/f052-contrast-desktop')
        self.env=private.gui_environment(home,desktop=True)
        super().__init__([APP,'--daemon'],dict(self.env,GXDE_DSH_LAUNCH_URL=host.ready.pop('launchUrl')),home,private.space)
        self.home=home
        sock='/tmp/gxde-aios-'+hashlib.sha256(str(home/'data/GXDE/gxde-aios-desktop').encode()).hexdigest()[:24]
        wait_for('installed-daemon-not-ready',lambda:Path(sock).exists())
        require(private.socket_owner(sock)==self.process.pid,'foreign-singleton-owner')

    def forward(self,flag):
        require(flag in ('--chat','--portal'),'unbound-entry');self.owned()
        r=sp.run([APP,flag],env=self.env,cwd=self.home,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=8)
        require(r.returncode==0,'forwarded-entry-failed');self.owned()


class Probe(Child):
    app_id='org.gxde.F052.Contrast'
    title='F052 owned state contrast'
    def __init__(self, private, children):
        home=fresh_home('/tmp/f052-contrast-foreground')
        with Path("/evidence/foreground.stderr").open("xb") as errors:
            super().__init__([PEER],private.gui_environment(home),home,private.space,pipe=True,stderr=errors)
        children.append(self)
        self.private=private
        self.initial=self.receive()
        require(self.initial['op']=='R' and self.initial['pid']==self.process.pid and self.initial['compositorPid']==private.wayland_pid,'unbound-foreground')
    def command(self,op):
        require(op in ('M','F','X','S','Q'),'unexpected-peer-input')
        self.send(op.encode());row=self.receive()
        require(row['op']==op and all(row[k]==self.initial[k] for k in ('pid','compositorPid','surface','toplevel')),'foreground-identity-changed')
        return row


def one(rows, label):
    require(len(rows) <= 1, 'ambiguous-'+label)
    return rows[0] if rows else None


def test(report, children, observers):
    private=PrivateSession();svc=PortalService(private,report);observers.append(svc)
    # A headless seat may have no keyboard. Keep a real device present, with no key events.
    def seat_capabilities():
        private.attest()
        data = sp.check_output(['/lab/usr/bin/wayland-info'], env=private.control_env, timeout=4, stderr=sp.DEVNULL)
        require(len(data) < 512 * 1024, 'unbounded-registry')
        blocks = [s for s in re.split(r"(?m)^(?=interface: ')", data.decode()) if s.startswith("interface: 'wl_seat'")]
        require(len(blocks) == 1, 'ambiguous-private-seat')
        cap = re.search(r'(?m)^\s*capabilities:\s*([^\n]*)', blocks[0])
        return cap.group(1).split() if cap else []
    initial_caps = seat_capabilities()
    report['seat'] = {'initial': initial_caps, 'keyboardFixture': None}
    if 'keyboard' not in initial_caps:
        kb_home = fresh_home('/tmp/f052-seat')
        kb = Child(['/lab/usr/bin/wtype', '-s', '170000'], private.control_env, kb_home, private.space)
        children.append(kb)
        report['seat']['keyboardFixture'] = {'pid': kb.process.pid, 'argv': ['/lab/usr/bin/wtype', '-s', '170000']}
        def ready_seat():
            kb.owned()
            caps = seat_capabilities()
            report['seat']['observed'] = caps
            return 'keyboard' in caps
        wait_for('private-seat-never-advertised-keyboard', ready_seat, 5)
    wm=Monitor(private,svc);require(not wm.listing(),'preexisting-native-windows')
    host=Host(private,children);first=host.ask('observe');assert_fresh(first)
    desk=Installed(private,host);children.append(desk);wm.clients.append(desk)
    qt=Windows(private,desk);observers.append(qt)
    desk.forward('--chat'); chat=wait_for('no-owned-chat',lambda:qt.locate('小埃同学'))
    chatwl=wait_for('no-chat-toplevel',lambda:one(wm.listing(),'chat'))
    desk.forward('--portal'); panel=wait_for('no-owned-portal',lambda:qt.locate('传送门'))
    panelwl=wait_for('no-portal-toplevel',lambda:one([r for r in wm.listing() if r!=chatwl],'portal'))
    def focus(w):
        private.command(WLRCTL,'toplevel','focus','app_id:'+w[0],'title:'+w[1])
        wait_for('foreground-setup-failed',lambda:private.command(WLRCTL,'toplevel','find','app_id:'+w[0],'title:'+w[1],'state:active',allowed=(0,1)).returncode==0)
    def native_panel():return [r for r in svc.windows() if (r[2],r[1])==panelwl]
    def check_node(frame,label):return wait_for('missing-checkbox-'+label,lambda:qt.control(frame,label))
    require(not check_node(panel,PIN).states & CHECKED,'panel-already-pinned')
    qt.action(panel,PIN,'toggle');wait_for('pin-not-checked',lambda:check_node(panel,PIN).states & CHECKED)
    bounds=wait_for('missing-native-panel-bounds',lambda:one(native_panel(),'panel-bounds'))
    raster=PanelRaster(wm,bounds[3:]);report['reference']=raster.observe();require(report['reference']['match'],'panel-baseline-not-drawn')
    report['inputEvents']=[]
    def setting(want):
        focus(chatwl);qt.action(chat,'设置','press')
        dialog=wait_for('settings-did-not-open',lambda:qt.locate('设置'))
        dlgwl=wait_for('ambiguous-settings-toplevel',lambda:one([r for r in wm.listing() if '设置' in r[1]],'settings'))
        qt.action(dialog,'桌面集成','press','list item')
        node=check_node(dialog,POLICY);before=bool(node.states & CHECKED)
        pref_path = desk.home / 'config/GXDE/gxde-aios-desktop.conf'
        def stored():
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read(pref_path, encoding='utf-8')
            return cfg.getboolean('panel', 'hideOnFullscreen', fallback=None)
        record = {'frame': dialog.name, 'control': node.name, 'initial': before,
                  'initialStored': stored(), 'requested': want, 'input': None}
        report.setdefault('settings', []).append(record)
        if before != want:
            require(private.command(WLRCTL, 'toplevel', 'find', 'app_id:'+dlgwl[0], 'title:'+dlgwl[1],
                                    'state:active', allowed=(0, 1)).returncode == 0, 'settings-not-active')
            require(qt.call(node.bus, node.path, COMPONENT, 'GrabFocus'), 'policy-control-focus-refused')
            wait_for('policy-control-not-focused', lambda: qt.node(node.bus, node.path).states & FOCUSED)
            private.command(WLRCTL, 'keyboard', 'type', ' ')
            record['input'] = 'Space'
        def applied():
            current = check_node(dialog, POLICY)
            record.update(checked=bool(current.states & CHECKED), stored=stored())
            return record['checked'] == want and record['stored'] is want
        wait_for('policy-not-committed-by-control', applied, 4)
        private.command(WLRCTL,'toplevel','close','app_id:'+dlgwl[0],'title:'+dlgwl[1])
        wait_for('settings-not-closed',lambda:dlgwl not in wm.listing())
    setting(True)
    run=host.ask('start');assert_running(run['A']);require(run['B']==first['B'],'job-mutated-other-session')
    host.ask('request');base=wait_for('missing-pending-approval',lambda:(s if pending((s:=host.ask('observe'))['B']) else None))
    require(base['A']==run['A'] and base['A']['sessionId']!=base['B']['sessionId'],'invalid-baseline-authority')
    report['baseline']=base
    peer=Probe(private,children);wm.clients.append(peer);peerwl=(peer.app_id,peer.title)
    wait_for('native-foreground-not-mapped',lambda:peerwl in wm.listing());focus(peerwl)
    def peer_native():return one([r for r in svc.windows() if (r[2],r[1])==peerwl],'foreground-uuid')
    peer_id=wait_for('no-attested-foreground-uuid',peer_native)[0]
    report['identity']={'desktopPid':desk.process.pid,'desktopStart':desk.identity[1],'foregroundPid':peer.process.pid,'foregroundStart':peer.identity[1],'uuid':peer_id,'toplevel':peer.initial['toplevel'],'wlSurface':peer.initial['surface'],'compositorPid':private.wayland_pid}
    def active_roles():
        actual=wm.listing();roles={chatwl:'chat',panelwl:'portal',peerwl:'foreground'}
        require(all(row in roles for row in actual),'unowned-managed-toplevel')
        return [roles[(aid,title)] for aid,title in actual if private.command(WLRCTL,'toplevel','find','app_id:'+aid,'title:'+title,'state:active',allowed=(0,1)).returncode==0]
    fullscreen_frame = None
    def observe(label,mx,full,policy,previous=None):
        nonlocal fullscreen_frame
        wm.owned();before=host.ask('observe');require(before==base,'business-state-changed-before-'+label)
        def configured():
            state=peer.command('S');report['lastConfigure']={'at':label,**state}
            return state if (mx is None or state['maximized']==mx) and state['fullscreen']==full and (previous is None or state['configures']>previous['configures']) else None
        state=wait_for('compositor-did-not-configure-'+label,configured,4)
        require(peer_native()[0]==peer_id,'native-foreground-identity-changed-'+label)
        roles_before=active_roles()
        restored_pixels = None
        # Do not synthesize visibility from a native role, accessibility, or the requested state.
        deadline=time.monotonic()+1.5
        while True:
            flags={'active':wm.state(peer,'active'),'maximized':wm.state(peer,'maximized'),'fullscreen':wm.state(peer,'fullscreen')}
            pixels = raster.observe()
            nodes = native_panel()
            frame = qt.locate('传送门')
            visible = frame is not None
            if policy and full and not visible and pixels['distinctlyAbsent']:
                fullscreen_frame = raster.capture()
                break
            if policy and label == 'return-to-maximized' and frame and fullscreen_frame is not None:
                restored_pixels = raster.restored_panel(fullscreen_frame, frame)
                if restored_pixels['visible']:
                    break
            elif not (full and policy) and visible and pixels['match']:
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(.05)
        again=peer.command('S');active=active_roles();after=host.ask('observe');svc.attest()
        require(all(again[k]==state[k] for k in ('maximized','fullscreen')), 'state-changed-during-capture-'+label)
        require(after==before==base,'business-state-changed-during-'+label)
        row={'state':label,'policy':policy,'xdgConfigure':again,'foreignToplevel':flags,'foregroundUuid':peer_id,
             'focus':{'activeRolesBefore':roles_before,'activeRoles':active,'keyboardFocusedBefore':state['keyboardFocused'],
                      'keyboardFocused':again['keyboardFocused'],'keyboardEnterCount':again['enters'],'keyboardLeaveCount':again['leaves']},
             'portal':{'nativeRegistered':bool(nodes),'accessibleShowing':visible,'pixels':pixels},
             'signalCount':len(svc.events),'A':after['A'],'B':after['B']}
        if restored_pixels is not None:
            row['portal']['restoredPixels'] = restored_pixels
        report['stages'].append(row)
        return again
    start=observe('ordinary',False,False,True)
    def request(op):
        report['inputEvents'].append({'command':op,'beforeSignals':len(svc.events),'atNs':time.monotonic_ns()});return peer.command(op)
    request('M');maxed=observe('maximized',True,False,True,start)
    request('F');full=observe('fullscreen-from-maximized',None,True,True,maxed)
    request('X');back=observe('return-to-maximized',True,False,True,full)
    focus_kept = (start['keyboardFocused'] and back['keyboardFocused'] and back['leaves']==start['leaves']
                  and back['enters']==start['enters'] and all(row['focus']['keyboardFocused']
                  and row['focus']['activeRoles']==['foreground'] for row in report['stages']))
    # One OFF interval is the negative policy control, not a second passive restore test.
    setting(False);require(host.ask('observe')==base,'settings-decided-approval');focus(peerwl)
    pre=observe('off-maximized',True,False,False);request('F');off=observe('off-fullscreen',None,True,False,pre)
    request('X');off_back=observe('off-return-to-maximized',True,False,False,off)
    # The foreground must keep its keyboard through OFF too; counters catch a leave followed by a compensating enter.
    off_kept = (pre['keyboardFocused'] and off_back['keyboardFocused']
                and (pre['enters'], pre['leaves']) == (off_back['enters'], off_back['leaves'])
                and all(row['focus']['keyboardFocused'] and row['focus']['activeRoles'] == ['foreground']
                        for row in report['stages'] if not row['policy']))
    stage={r['state']:r for r in report['stages']};on=stage['fullscreen-from-maximized']['portal'];off=stage['off-fullscreen']['portal']
    report['policyResult']={'onHidden':not on['accessibleShowing'] and not on['nativeRegistered'] and on['pixels']['distinctlyAbsent'],
                            'foregroundKeptKeyboardThroughFourStates':focus_kept,
                            'foregroundKeptKeyboardWithPolicyOff':off_kept,
                            'maximizedNotPolicyHidden':stage['maximized']['portal']['accessibleShowing'],
                            'drawnOnReturningToMaximized':stage['return-to-maximized']['portal'].get('restoredPixels', {}).get('visible', False),
                            'offRetained':off['accessibleShowing']}
    # Only a genuine forwarded --portal may replace the passive layer with a focusable toplevel.
    before_open = peer.command('S')
    require(before_open['keyboardFocused'] and active_roles() == ['foreground'], 'no-owned-focus-before-explicit-open')
    intent_at = time.monotonic_ns()
    desk.forward('--portal')
    def explicit_focus():
        state = peer.command('S')
        frame = qt.locate('传送门')
        if (frame and frame.states & ACTIVE and active_roles() == ['portal'] and native_panel()
                and not state['keyboardFocused'] and state['leaves'] == before_open['leaves'] + 1):
            return frame
        return None
    reopened = wait_for('explicit-portal-did-not-gain-focus', explicit_focus)
    pin = check_node(reopened, PIN)
    require(pin.states & CHECKED and qt.call(pin.bus, pin.path, COMPONENT, 'GrabFocus'), 'cannot-focus-explicit-panel-control')
    wait_for('explicit-panel-control-not-focused', lambda: qt.node(pin.bus, pin.path).states & FOCUSED)
    private.command(WLRCTL, 'keyboard', 'type', ' ')
    wait_for('explicit-panel-keyboard-input-not-applied', lambda: not (check_node(reopened, PIN).states & CHECKED))
    report['explicitPortal'] = {'requestedNs': intent_at, 'foregroundBefore': before_open, 'foregroundAfter': peer.command('S'),
                                'activeRoles': active_roles(), 'panelControlChanged': True}
    require(host.ask('observe') == base, 'explicit-open-changed-job-or-approval')
    finished=host.ask('finish');require(finished['A']==dict(base['A'],status='completed',finishes=1,resultMatches=True) and finished['B']==base['B'],'settlement-changed-authority')
    report['afterNaturalCompletion']=finished
    # The observation is over; do not click either decision on the pending real approval.
    require(peer.command('Q')['op']=='Q' and peer.exited()==0,'foreground-quit-failed')
    report['ok']=all(report['policyResult'].values())
    if not report['ok']:report['error']='observed-policy-or-paint-gap'


def main():
    report={'case':'F052-native-maximize-contrast','ok':False,'stages':[]};children=[];observers=[]
    def interrupt(_signum,_frame):raise Failure('bounded-private-run-interrupted')
    for n in (signal.SIGALRM,signal.SIGINT,signal.SIGTERM):signal.signal(n,interrupt)
    signal.alarm(155)
    try:test(report,children,observers)
    except Exception as e:
        report['error']=str(e) if isinstance(e,Failure) else type(e).__name__
        report['where']=[(Path(f.filename).name,f.lineno,f.name) for f in traceback.extract_tb(e.__traceback__)]
    finally:
        signal.alarm(0)
        report['teardown']=[{'pid':c.process.pid,'code':c.stop()} for c in reversed(children)]
        for ob in reversed(observers):ob.close()
        write_result(report)
    return 0 if report['ok'] else 1

if __name__=='__main__':sys.exit(main())
