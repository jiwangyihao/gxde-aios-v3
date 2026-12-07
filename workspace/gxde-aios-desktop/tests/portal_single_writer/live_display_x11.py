#!/usr/bin/env python3
"""Exercise a mapped, authenticated manual Portal across real RandR and WM events."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess as sp
import sys
import sysconfig
import time
from types import SimpleNamespace

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS / 'd1'))
from portal_single_writer import desktop as host_api
from attachments.desktop import _Accessibility, _CHECKED
from attachments.verify import require, line
from geometry_output_server import Outputs, run, until
from geometry_outputs_x11 import inside, integers

A, B = 'DUMMY0', 'DUMMY1'
FOCUSED, FOCUSABLE = 1 << 12, 1 << 11
PREFIX = Path('/mnt/x11')
XR = PREFIX / 'bin/xrandr'


class Host(host_api.Host):
    def record(self, phase, value):
        # Only expose the revision and the action. The reader sees full originals in memory.
        host_api.event('host-observation', phase=phase, revision=value['snapshot']['revision'])


def change_margin(bottom, left=0, top=0):
    directory = Path(os.environ['XDG_CONFIG_HOME']) / 'openbox'
    directory.mkdir(exist_ok=True)
    (directory / 'rc.xml').write_text('<openbox_config xmlns="http://openbox.org/3.4/rc">'
        f'<margins><left>{left}</left><right>0</right><top>{top}</top>'
        f'<bottom>{bottom}</bottom></margins></openbox_config>')


def active_outputs():
    rows = re.findall(r'^(\S+) connected (?:primary )?(\d+)x(\d+)\+(\d+)\+(\d+)', run(XR, '--query'), re.M)
    return {name: [int(x), int(y), int(width), int(height)] for name, width, height, x, y in rows}


class LiveWindow:
    def __init__(self, stack, children, host):
        self.host = host
        self.at = _Accessibility()
        stack.callback(self.at.close)
        self.sock, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        stack.callback(self.sock.close)
        self.sock.settimeout(3)
        with peer:
            env = dict(os.environ, LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', GXDE_DSH_LAUNCH_URL=host.launch_url,
                       LD_PRELOAD='/mnt/placement-observer.so', GXDE_TEST_PLACEMENT_FD=str(peer.fileno()))
            self.app = children.start([os.environ['W3_APP'], '--portal'], env=env, pass_fds=(peer.fileno(),))
        def mapped():
            require(self.app.poll() is None, 'Installed Portal exited before mapping')
            ids = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.app.pid), '--name', '^传送门'],
                         capture_output=True, text=True, timeout=3).stdout.split()
            require(len(ids) <= 1, 'Ambiguous Portal window')
            return ids[0] if ids else None
        self.xid = until(mapped, 'No shipping manual Portal', 12)
        require((Path('/proc') / str(self.app.pid) / 'exe').resolve() == Path(os.environ['W3_APP']).resolve(), 'Wrong ELF')

    def qt(self):
        self.sock.sendall(b's'); view = json.loads(self.sock.recv(32768))
        require(view['pid'] == self.app.pid and view['qpa'] == 'xcb', 'Wrong Qt observer')
        return view

    def read_native(self, xid=None):
        xid = self.xid if xid is None else xid
        text = run('xwininfo', '-id', xid)
        require('Map State: IsViewable' in text and 'Override Redirect State: no' in text, 'Manual window not mapped/managed')
        require(integers('xprop', '-id', xid, '_NET_WM_PID') == [self.app.pid], 'Portal native identity changed')
        x, y, w, h = [int(re.search(r'^\s*' + key + r':\s*(-?\d+)', text, re.M)[1]) for key in
                      ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
        l, r, t, b = integers('xprop', '-id', xid, '_NET_FRAME_EXTENTS')
        desktop, = integers('xprop', '-root', '_NET_CURRENT_DESKTOP')
        space = integers('xprop', '-root', '_NET_WORKAREA')[desktop*4:desktop*4+4]
        return {'client': [x, y, w, h], 'frame': [x-l, y-t, w+l+r, h+t+b], 'work': space,
                'active': int(run('xdotool', 'getactivewindow')) == int(xid)}

    def control(self, name, *, edit=False):
        matches = [n for n in self.at.nodes(self.app.pid) if n.name == name and n.visible and n.enabled and
                   ('Text' in n.interfaces if edit else 'Action' in n.interfaces and 'Text' not in n.interfaces
                    and n.states & FOCUSABLE)]
        require(len(matches) <= 1, 'Ambiguous enabled control')
        return matches[0] if matches else None

    def click(self, name, *, edit=False):
        try:
            n = until(lambda: self.control(name, edit=edit), 'Missing actionable control: ' + name)
        except AssertionError:
            host_api.save(host_api.OUTPUT / 'control-lookup.json', {
                'expected': name, 'window': self.qt(), 'native': self.read_native(),
                'candidates': [{'rect': node.rect, 'states': node.states, 'interfaces': sorted(node.interfaces)}
                               for node in self.at.nodes(self.app.pid) if node.name == name],
            })
            raise
        x,y,w,h = n.rect
        run('xdotool', 'mousemove', x+w//2, y+h//2, 'click', 1)

    def stage(self):
        def admitted():
            view = self.host.observe('initial-qt-read')
            return any(r['source']=='qt' and r['method']=='GET' and r['path']==host_api.ROUTE and r.get('status')==200
                       for r in view['requests']) and view['snapshot']['revision']==0 and view['snapshot']['items']==[]
        until(admitted, 'No admitted Qt read of empty service', 15)
        self.text = 'display-' + secrets.token_hex(5)
        self.click('添加文本'); self.click('待暂存文本', edit=True)
        run('xdotool', 'type', '--clearmodifiers', self.text)
        until(lambda: (n:=self.control('待暂存文本', edit=True)) and n.text==self.text, 'Private input did not reach draft')
        self.click('保存')
        self.saved = until(lambda: (s if (s:=self.host.observe('save-ack')['snapshot'])['revision']==1 else None),
                           'No confirmed service save')
        entry, = self.saved['items']; require(entry['kind']=='text' and entry['text']==self.text, 'Wrong saved content')
        self.labels = {'row':'选择 '+entry['name'], 'preview':'预览 '+entry['name'], 'menu':'内容操作 '+entry['name'],
                       'add':'添加文本','close':'隐藏传送门','remove':'移除','organize':'暂存区批量操作'}
        until(lambda: (n:=self.control(self.labels['row'])) and n.states & _CHECKED, 'Saved row not visibly selected')
        self.storage = host_api.business_storage()
        require(bool(self.storage), 'No persisted service storage')

    def focus_row(self):
        for count in range(36):
            row = self.control(self.labels['row'])
            if row and row.states & FOCUSED:
                require(row.states & _CHECKED, 'Keyboard landed on an unselected row')
                return count
            require(self.read_native()['active'], 'Will not send keys to a different native window')
            run('xdotool', 'key', '--clearmodifiers', 'Tab'); time.sleep(.05)
        raise AssertionError('Could not return to the selected row using Tab')

    def mark(self, report, label, output, outputs, bottom=0):
        def sample():
            native, qt, physical = self.read_native(), self.qt(), active_outputs()
            win = qt.get('window') or {}; screens = {s['name']:s for s in qt['screens']}
            # Preserve the actual last geometry when diagnosing a failed live transition.
            report['lastGeometry'] = {'phase':label, 'native':native,'qt':qt,'outputs':physical}
            if set(physical)!=set(outputs) or set(screens)!=set(outputs) or win.get('screen')!=output: return None
            if not native['active'] or not inside(native['frame'], physical[output]) or not inside(native['frame'],native['work']): return None
            if bottom and native['work'] != [0,0,physical[A][2],physical[A][3]-bottom]: return None
            if win['dpr']!=1 or win['logicalFrame']!=native['frame'] or not inside(win['logicalFrame'],screens[output]['work']): return None
            if bottom and screens[output]['work']!=native['work']: return None
            return report['lastGeometry']
        stage = dict(until(sample, 'Frame, Qt work area or native focus failed at '+label, 8))
        controls = {}
        # Refreshing AT-SPI extents may trail a native ConfigureNotify.
        def visible_controls():
            nodes = self.at.nodes(self.app.pid)
            for key,name in self.labels.items():
                hits=[n for n in nodes if n.name==name and n.visible and n.enabled and n.states & FOCUSABLE
                      and 'Action' in n.interfaces and 'Text' not in n.interfaces]
                if len(hits)!=1 or not inside(hits[0].rect,stage['native']['client']) or not inside(hits[0].rect,stage['native']['work']):
                    report['controlMismatch']={'phase':label,'control':key,'rects':[n.rect for n in hits]};return False
                controls[key]={'rect':list(hits[0].rect),'focused':bool(hits[0].states & FOCUSED)}
                if key=='row' and not hits[0].states & _CHECKED:return False
            return True
        until(visible_controls,'Control outside the live work area at '+label,4)
        stage['controls']=controls
        # Always test a real return, not a focus bit which never changed.
        self.focus_row(); run('xdotool','key','--clearmodifiers','Tab')
        until(lambda: not self.control(self.labels['row']).states & FOCUSED,'Tab did not leave row')
        stage['tabsBackToCheckedRow']=self.focus_row()
        run('xdotool','key','--clearmodifiers','Delete')
        until(lambda:self.control('确认移除'),'Selected row did not receive the keyboard action')
        run('xdotool','key','--clearmodifiers','Escape')
        until(lambda:(n:=self.control(self.labels['row'])) and n.states & FOCUSED and n.states & _CHECKED,
              'Cancel did not restore keyboard focus to the selected row')
        view = self.host.observe(label)
        require(view['snapshot']==self.saved and view['carrier']['status']==200 and
                view['carrier']['body']=={'ok':True,'snapshot': self.saved}, 'Service IDs, revision or content changed')
        posts=[r for r in view['requests'] if r['path']==host_api.ROUTE and r['method']=='POST']
        require(len(posts)==1 and posts[0]['source']=='qt' and posts[0].get('status')==200
                and host_api.business_storage()==self.storage, 'Unexpected staging write during display/focus operation')
        stage.update(itemId=self.saved['items'][0]['id'], revision=self.saved['revision'],
                     contentSha256=host_api.digest(self.text.encode()), stagingPosts=len(posts),
                     returnedToCheckedRow=True, storageUnchanged=True)
        report['stages'].append(stage)
        return stage


def cold_output_restore(stack, children, host, initial, report):
    prefs = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
    def saved():
        result = sp.run(['/mnt/placement-read', prefs], capture_output=True, timeout=3)
        return json.loads(result.stdout) if result.returncode == 0 else None

    def close(ui):
        require(ui.read_native()['active'], 'Refusing to close a window other than this Portal')
        run('xdotool', 'key', 'alt+F4')
        code = children.finish(ui.app, 'normal-portal-close')
        report['closes'].append({'pid': ui.app.pid, 'xid': ui.xid, 'exit': code})
        require(code == 0, 'Normal Portal close did not exit cleanly')

    # The saved offset is legal on B but would put the frame outside A on both axes.
    bx, by, _, _ = active_outputs()[B]
    run('xdotool', 'windowsize', '--sync', initial.xid, 710, 490,
        'windowmove', '--sync', initial.xid, bx + 1100, by + 730)
    def chosen():
        data = saved()
        frame = initial.read_native()['frame']
        return (data if data and data['output']['name'] == B and data.get('size') == [710, 490]
                and data['offset'] == [frame[0]-bx, frame[1]-by] == [1100, 730] else None)
    wanted = until(chosen, 'Source screen, offset and client size were not persisted')
    report['savedPlacement'] = wanted
    report['closes'] = []
    ui = initial
    for label, output in [('cold-saved-output-present', B), ('cold-saved-output-absent', A)]:
        close(ui)
        require(saved() == wanted, 'Normal close changed the saved placement before the layout transition')
        if output == A:
            run(XR, '--output', B, '--off')
        topology = active_outputs()
        require(set(topology) == ({A, B} if output == B else {A}), 'Wrong actual RandR topology')
        run('xdotool', 'mousemove', 90, 100)  # Always on A, never at the saved position.
        ui = LiveWindow(stack, children, host)
        require(all(ui.app.pid != r['pid'] for r in report['closes']), 'Restart reused a still-live desktop')
        # Use actual decorations and the intersection with the current WM work area.
        def restored():
            actual = ui.read_native(); win = ui.qt().get('window') or {}
            if not actual['active'] or win.get('screen') != output or win['dpr'] != 1: return None
            x, y, w, h = topology[output]; wx, wy, ww, wh = actual['work']
            left, top, right, bottom = max(x, wx), max(y, wy), min(x+w, wx+ww), min(y+h, wy+wh)
            fw, fh = actual['frame'][2:]; dx, dy = wanted['offset']
            expected = [min(left+dx, right-fw), min(top+dy, bottom-fh), fw, fh]
            if (actual['client'][2:] != wanted['size'] or actual['frame'] != expected or
                    not inside(expected, topology[output]) or not inside(expected, actual['work'])): return None
            if output == A: require(expected[0] < left+dx and expected[1] < top+dy, 'Both axes must really clamp')
            return {'expectedFrame': expected, 'native': actual, 'qtWindow': win, 'outputs': topology}
        observed = until(restored, 'Wrong cold frame on '+output, 10)
        ui.labels, ui.text, ui.saved, ui.storage = initial.labels, initial.text, initial.saved, initial.storage
        row = until(lambda: ui.control(ui.labels['row']), 'Original row missing after cold read')
        explicitly_selected = not bool(row.states & _CHECKED)
        if explicitly_selected: ui.click(ui.labels['row'])  # Selection is UI state, not a write.
        checked = ui.mark(report, label, output, topology)
        checked.update(observed, pid=ui.app.pid, xid=ui.xid, selectedAfterReopen=explicitly_selected)
    close(ui)


def open_item_outputs(stack, children, ui, report):
    def checkpoint(phase, window=ui):
        observed = window.host.observe(phase)
        writes = [r for r in observed['requests'] if r['path'] == host_api.ROUTE and r['method'] != 'GET']
        require(observed['carrier']['status'] == 200 and observed['carrier']['body'] == {'ok': True, 'snapshot': ui.saved}
                and observed['snapshot'] == ui.saved, 'Original staging snapshot changed at ' + phase)
        require(len(writes) == 1 and writes[0]['method'] == 'POST' and writes[0]['source'] == 'qt'
                and writes[0]['status'] == 200 and host_api.business_storage() == ui.storage,
                'Unexpected business write at ' + phase)
        report['checkpoints'].append({'phase': phase, 'pid': window.app.pid, 'xid': window.xid,
                                      'id': ui.saved['items'][0]['id'], 'revision': ui.saved['revision'],
                                      'stagingWrites': len(writes), 'storageUnchanged': True})
        return observed

    def key(window, stroke):
        require(run('xdotool', 'getactivewindow') == str(int(window)), 'Refusing input to a different window')
        run('xdotool', 'key', '--clearmodifiers', stroke)

    def tab_to(window, name):
        for count in range(48):
            node = window.control(name)
            if node and node.states & FOCUSED:
                return node
            key(window.xid, 'Tab')
            time.sleep(.04)
        raise AssertionError('Tab did not reach ' + name)

    def sample(phase, screen, names, work=None, modal=None):
        def measured():
            native = ui.read_native()
            qt = ui.qt(); win = qt.get('window') or {}; outputs = active_outputs()
            screens = {s['name']: s for s in qt['screens']}
            report['lastSample'] = {'phase': phase, 'native': native, 'qt': qt,
                                    'outputs': outputs, 'active': run('xdotool', 'getactivewindow'),
                                    'modal': ui.read_native(modal) if modal else None}
            if (screen not in screens or set(screens) != set(outputs) or win.get('screen') != screen
                    or win['logicalFrame'] != native['frame'] or win['dpr'] != 1): return None
            if work and (screens[screen]['work'] != work or native['work'] != work): return None
            active = str(int(run('xdotool', 'getactivewindow')))
            if active != str(int(modal or ui.xid)): return None
            frames = [native['frame']]
            if modal: frames.append(ui.read_native(modal)['frame'])
            areas = [outputs[screen], native['work'], screens[screen]['work']]
            if not all(inside(frame, area) for frame in frames for area in areas): return None
            controls = {}
            for name in names:
                node = ui.control(name, edit=name == '原始文本')
                if not node or not inside(node.rect, frames[-1]) or not all(inside(node.rect, a) for a in areas): return None
                controls[name] = list(node.rect)
                if name == '原始文本' and node.text != ui.text: return None
            return {'phase': phase, 'outputs': outputs, 'work': native['work'], 'screen': screen,
                    'portalFrame': frames[0], 'modalFrame': frames[-1] if modal else None,
                    'activeXid': active, 'controls': controls}
        result = until(measured, 'Open dialog or its controls not usable at ' + phase, 8)
        report['geometry'].append(result)
        checkpoint(phase)
        return result

    def check_footer(window, phase):
        pin = '固定传送门面板'; node = tab_to(window, pin); checked = bool(node.states & _CHECKED)
        frame = window.read_native(); require(all(inside(node.rect, r) for r in (frame['client'], frame['work'])),
                                               'Focused bottom action is out of reach')
        for expected in (not checked, checked):
            key(window.xid, 'space')
            until(lambda: (p := window.control(pin)) and p.states & FOCUSED and bool(p.states & _CHECKED) == expected,
                  'Keyboard did not toggle the actual panel pin')
        report['footer'].append({'phase': phase, 'pinRect': list(node.rect), 'initialChecked': checked,
                                 'toggledAndRestored': True})
        checkpoint(phase, window)

    def close(window):
        key(window.xid, 'alt+F4')
        code = children.finish(window.app, 'normal-manual-close')
        report['closes'].append({'pid': window.app.pid, 'xid': window.xid, 'exit': code})
        require(code == 0, 'Closing manual Portal did not exit normally')

    report.update(checkpoints=[], geometry=[], footer=[], closes=[])
    report['original'] = {'id': ui.saved['items'][0]['id'], 'sha256': host_api.digest(ui.text.encode())}
    checkpoint('staged')
    bx, by, _, _ = active_outputs()[B]
    require(bx > 0, 'The selected output must have a nonzero origin')
    run('xdotool', 'windowsize', '--sync', ui.xid, 688, 576, 'windowmove', '--sync', ui.xid, bx + 180, by + 130)
    ui.focus_row(); key(ui.xid, 'Delete')
    buttons = ('取消', '确认移除')
    first = sample('confirmation-on-secondary', B, buttons)
    require(set(first['outputs']) == {A, B} and ui.control('取消').states & FOCUSED, 'Missing original focused confirmation')
    run(XR, '--output', B, '--off')
    after = sample('same-confirmation-after-output-removal', A, buttons)
    require(set(after['outputs']) == {A} and ui.control('取消').states & FOCUSED, 'Live output removal lost the cancel action')
    key(ui.xid, 'space')  # Use the existing focus, never click or activate the owner to repair it.
    until(lambda: not ui.control('确认移除') and (r := ui.control(ui.labels['row'])) and r.states & FOCUSED and r.states & _CHECKED,
          'Cancelling after output loss did not restore the checked row')
    check_footer(ui, 'footer-after-removal')

    ax, ay, aw, ah = after['outputs'][A]; height = ui.read_native()['frame'][3]
    run('xdotool', 'windowmove', '--sync', ui.xid, ax + 12, ay + ah - height - 6)
    opener = ui.labels['preview']; tab_to(ui, opener); key(ui.xid, 'space')
    def preview():
        active = run('xdotool', 'getactivewindow')
        if int(active) == int(ui.xid) or run('xdotool', 'getwindowpid', active) != str(ui.app.pid): return None
        parent = re.search(r'0x[0-9a-fA-F]+', run('xprop', '-id', active, 'WM_TRANSIENT_FOR'))
        return active if parent and int(parent[0], 16) == int(ui.xid) and ui.control('原始文本', edit=True) else None
    child = until(preview, 'No active item preview transient for this Portal')
    preview_controls = ('原始文本', '关闭预览')
    before = sample('preview-before-inset', A, preview_controls, modal=child)
    left, top, bottom = 64, 32, 256
    inset = [ax+left, ay+top, aw-left, ah-top-bottom]
    require(not inside(before['portalFrame'], inset) and not inside(before['modalFrame'], inset),
            'Inset did not constrain both of the original windows')
    change_margin(bottom, left, top); run('openbox', '--reconfigure')
    sample('same-preview-after-inset', A, preview_controls, work=inset, modal=child)
    key(child, 'Escape')
    until(lambda: ui.read_native()['active'] and (p := ui.control(opener)) and p.states & FOCUSED
          and (r := ui.control(ui.labels['row'])) and r.states & _CHECKED, 'Preview close lost its opener or selection')
    check_footer(ui, 'footer-after-inset')
    close(ui)
    before_open = checkpoint('manual-closed')
    order = max(r['order'] for r in before_open['requests'])
    cold = LiveWindow(stack, children, ui.host)
    require(cold.app.pid != ui.app.pid, 'The cold entry reused the previous process')
    until(lambda: any(r['order'] > order and r['source'] == 'qt' and r['path'] == host_api.ROUTE and
                      r['method'] == 'GET' and r.get('status') == 200 for r in cold.host.observe('cold-read')['requests']),
          'The new installed process did not read the service')
    cold.labels, cold.text, cold.saved, cold.storage = ui.labels, ui.text, ui.saved, ui.storage
    row = until(lambda: cold.control(cold.labels['row']), 'Cold Portal is missing its original item')
    selected = bool(row.states & _CHECKED)
    if not selected: cold.click(cold.labels['row'])
    restored = cold.mark(report, 'cold-surviving-output', A, (A,))
    require(restored['native']['work'] == inset and inside(restored['native']['frame'], inset), 'Cold frame outside work area')
    restored.update(pid=cold.app.pid, selectedAtLaunch=selected)
    check_footer(cold, 'cold-footer'); close(cold); checkpoint('final', cold)


def main():
    os.umask(0o077)
    scene = os.environ.get('W7_PORTAL_SCENE')
    report={'test':'portal-live-displays','status':'failed','children':[],'stages':[]}
    try:
        require(scene in ('live-displays', 'cold-outputs', 'open-item-output') and 'DISPLAY' not in os.environ and
                all(os.readlink('/proc/self/ns/'+n)!=os.environ['W3_OUTER_'+n.upper()] for n in ('user','net','mnt','pid')),
                'Private launcher and new namespaces required')
        os.environ['GXDE_TEST_XORG_LIBDIR']=str(PREFIX / 'lib' / sysconfig.get_config_var('MULTIARCH'))
        change_margin(0)
        with ExitStack() as stack:
            args=SimpleNamespace(xrandr=XR,xorg=PREFIX/'lib/xorg/Xorg',modules=PREFIX/'lib/xorg/modules',artifacts=host_api.OUTPUT)
            Outputs(args,host_api.PROFILE/'x11',stack)
            children=host_api.Children(report);stack.callback(children.cleanup)
            address='unix:path='+str(host_api.PROFILE/'x11/access-bus')
            bus=children.start(['dbus-daemon','--session','--nofork','--nopidfile','--address='+address,'--print-address=1'],protocol=True)
            observed=line(bus.stdout.fileno(),4);require(observed.startswith(address),'Not the private access bus')
            os.environ['AT_SPI_BUS_ADDRESS']=observed
            run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',observed)
            host=Host(children,'present',1);stack.callback(host.close)
            ui=LiveWindow(stack,children,host);report.update(portalPid=ui.app.pid,xid=ui.xid,hostPid=host.child.pid,
                        runtime=host.initial['runtime'], desktopSha256=host_api.file_record(Path(os.environ['W3_APP']), Path(os.environ['W3_APP']).parent)['sha256'])
            ui.stage()
            loaded = [Path(s.rsplit(None,1)[-1]) for s in Path('/proc',str(ui.app.pid),'maps').read_text().splitlines() if '/' in s]
            report['loadedLibraries']={tag:next(p.name for p in loaded if tag in p.name) for tag in
                                       ('libQt6Quick.so','libgxde_style_pluginplugin.so','libgxde_style_plugin.so','libgxde-bernese-qt6.so')}
            if scene == 'cold-outputs':
                report['test'] = 'portal-cold-outputs'
                cold_output_restore(stack, children, host, ui, report)
            elif scene == 'open-item-output':
                report['test'] = 'portal-open-item-output'
                open_item_outputs(stack, children, ui, report)
            else:
                # Only arrange preconditions. No positioning or activation command repairs a tested transition.
                run('xdotool','windowmove','--sync',ui.xid,2200,1000)
                ui.mark(report,'selected-on-secondary',B,(A,B))
                run(XR,'--output',B,'--off')
                moved=ui.mark(report,'active-output-removed',A,(A,))
                ax,ay,aw,ah=moved['outputs'][A];_,_,cw,ch=moved['native']['frame']
                run('xdotool','windowmove','--sync',ui.xid,ax+40,ay+ah-ch-6)
                before=ui.mark(report,'before-workarea-change',A,(A,))
                require(not inside(before['native']['frame'],[ax,ay,aw,ah-128]),'Work area change would not constrain this window')
                change_margin(128);run('openbox','--reconfigure')
                ui.mark(report,'workarea-shrunk',A,(A,),bottom=128)
                ui.click('隐藏传送门')
                until(lambda:not ui.qt().get('window'),'Hide control did not operate on the surviving window')
                if ui.app.poll() is None: children.terminate(ui.app,'owned-tray-process-after-hide')
                else: children.finish(ui.app,'native-exit')
            host.close()
        require(not any(row.get('forcedKill') for row in report['children']),'Forced child termination')
        report['status']='passed'
    except Exception as error:
        report['error']={'type':type(error).__name__, 'message':str(error) if isinstance(error,AssertionError) else 'Private display witness failed; see phase/trace',
                         'line':__import__('traceback').extract_tb(error.__traceback__)[-1].lineno}
    host_api.save(host_api.OUTPUT/'result.json',report)
    print(report['status'],report.get('error',{}),flush=True)
    return int(report['status']!='passed')


if __name__=='__main__':
    sys.exit(main())
