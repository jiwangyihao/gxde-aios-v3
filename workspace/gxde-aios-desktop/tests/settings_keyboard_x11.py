#!/usr/bin/env python3
"""Offline keyboard/geometry acceptance for the shipping Qt settings dialog on a private X11 display."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

from PIL import ImageGrab
from attachments.desktop import _CHECKED, _private_environment, _run
from attachments.verify import boot_display, require
from f142.settings_x11 import Desktop, digest, _FOCUSED

TABS = ('引擎连接', '远程设备', '社区扩展', '模型请求', '数据目录', '连接代理')
HEADINGS = (('连接到 DSH',), ('Remote access', '远程访问'), ('Extensions', '扩展', '原生扩展'),
            ('模型请求参数',), ('桌面数据目录',), ('桌面到 DSH 的连接代理',))
SELECTED = 1 << 23


def snapshot(n):
    return {'name': n.name, 'role': n.role, 'rect': n.rect, 'enabled': n.enabled,
            'focused': bool(n.states & _FOCUSED), 'selected': bool(n.states & SELECTED), 'checked': bool(n.states & _CHECKED)}


def one(nodes, description):
    require(len(nodes) == 1, f'Expected exactly one {description}, got {len(nodes)}'); return nodes[0]


class SettingsWindow(Desktop):
    def observe_focus(self, names):
        return next((n for n in self.nodes() if n.states & _FOCUSED and n.name in names), None)

    def nav(self, key):
        require(key in ('Tab', 'shift+Tab', 'Left', 'Right', 'Escape'), 'Not a navigation key')
        self.record['keys'].append(key); self.key(key)

    def tab_to(self, names, limit, backwards=False):
        for count in range(limit + 1):
            node = self.observe_focus(names)
            if node: return count, node
            if count != limit: self.nav('shift+Tab' if backwards else 'Tab')
        focused = [n.name or n.role for n in self.nodes() if n.states & _FOCUSED]
        raise AssertionError(f'Could not tab to {names}; focused: {focused}')

    def press_opener(self):
        _, opener = self.tab_to(('桌面菜单',), 48)
        require(opener.role == 'push button' and opener.enabled, 'Desktop menu opener must be a focused real button')
        self.record['opener'] = snapshot(opener); self.record['keys'].append('Space@桌面菜单'); self.key('space')
        action = self.wait('focused Settings menu action', lambda: self.observe_focus(('设置',)), 4)
        require(action.role == 'menu item' and action.enabled, 'Settings must be the focused real menu item')
        self.record['menuAction'] = snapshot(action); self.record['keys'].append('Return@设置'); self.key('Return')
        self.absent('设置')

    def page(self, index):
        def selected():
            nodes = self.nodes(); tabs = [n for n in nodes if n.role == 'page tab' and n.name in TABS]
            if len(tabs) != len(TABS): return None
            active = [n for n in tabs if n.states & SELECTED]
            if len(active) != 1 or active[0].name != TABS[index] or not active[0].states & _FOCUSED: return None
            headings = [n for n in nodes if n.role == 'heading' and n.name in HEADINGS[index]]
            if len(headings) != 1: return None
            require(sorted(n.name for n in tabs) == sorted(TABS), 'Duplicate or missing visible page tab')
            return {'tab': snapshot(active[0]), 'heading': snapshot(headings[0])}
        result = self.wait('selected and keyboard-focused ' + TABS[index], selected, 5)
        self.record['pages'].append(result)

    def page_controls(self, index, names):
        count, control = self.tab_to(names, 3)
        require(count and control.enabled, 'Keyboard did not enter an enabled control on the active page')
        self.record['controls'].append(snapshot(control))
        for _ in range(count): self.nav('shift+Tab')
        self.page(index)
        return control

    def screenshot(self, file):
        require(int(_run('xdotool', 'getactivewindow')) == int(self.xid), 'Private application is not frontmost')
        b = self.bounds
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
            require(screen.width >= b[2] and screen.height >= b[3], 'Client exceeds the private display')
            image = screen.crop(b).convert('RGB')
        image.save(self.artifacts / file)
        return image

    def extension_geometry(self):
        nodes = self.nodes()
        title = one([n for n in nodes if n.role == 'heading' and n.name in HEADINGS[2]], 'visible extensions heading')
        button = one([n for n in nodes if n.role == 'push button' and n.name in ('Refresh native extensions','刷新原生扩展')], 'visible refresh button')
        tx, ty, _, th = title.rect; bx, by, _, _ = button.rect
        body = one([n for n in nodes if n.role in ('label','static','text') and len(n.name) > 40 and
                    ty + th <= n.rect[1] < by and n.rect[0] >= tx - 2], 'description between heading and refresh button')
        x, y, width, height = body.rect
        require(title.rect[1] + th < y and y + height < by, 'Description overlaps the heading or refresh control')
        image = self.screenshot('community.png')
        left, top, right, bottom = self.bounds
        def pixels(node):
            a, b, w, h = node.rect
            return tuple(round(value*self.scale) - offset for value, offset in zip((a,b,a+w,b+h),(left,top,left,top)))
        for n in (title, body, button):
            a,b,c,d = pixels(n); require(0 <= a < c <= image.width and 0 <= b < d <= image.height, 'Visible node is clipped by the client')
        ink = image.crop(pixels(body)).convert('L'); ink_rows = []
        for row in range(ink.height):
            lo,hi = ink.crop((0,row,ink.width,row+1)).getextrema()
            if hi-lo >= 32: ink_rows.append(row)
        require(ink_rows, 'Body has no visible text in the actual window')
        groups = [[ink_rows[0]]]
        for r in ink_rows[1:]:
            if r-groups[-1][-1] > max(3,round(3*self.scale)): groups.append([])
            groups[-1].append(r)
        lines = [[g[0],g[-1]] for g in groups if g[-1]-g[0] >= 3*self.scale]
        require(len(lines) >= 2, 'Expected actual rendered, wrapped body lines')
        self.record['community'] = {'title':snapshot(title),'body':snapshot(body),'next':snapshot(button),
            'gapAboveDip':y-ty-th,'gapBelowDip':by-y-height,'bodyInkBandsPx':lines,'image':'community.png','sha256':digest(self.artifacts/'community.png')}

    def run_case(self, scale):
        self.scale = scale; self.record = {'requestedScale':scale,'keys':[],'pages':[],'controls':[]}
        self.env.update(QT_SCALE_FACTOR=str(scale), QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough')
        require(not any(self.env.get(k) for k in ('GXDE_DSH_LAUNCH_URL','WAYLAND_DISPLAY')), 'Not an offline private launch')
        self.env['USERPROFILE'] = str(self.home)
        with (self.artifacts/'desktop.log').open('xb') as log:
            self.main = sp.Popen([self.app,'--chat'],cwd=self.work,env=self.env,stdout=log,stderr=log)
            try:
                self.xid = self.window(self.main.pid, 'GXDE AIOS · 桌面工作台', 12, 28, round(740*scale), round(520*scale))
                self.find('桌面菜单',action=True)
                exe = Path('/proc')/str(self.main.pid)/'exe'; require(exe.resolve() == self.app, 'Unexpected window owner')
                info = _run('xwininfo','-id',self.xid)
                x,y,w,h = [int(re.search(r'^\s*'+k+r':\s*(-?\d+)',info,re.M)[1]) for k in ('Absolute upper-left X','Absolute upper-left Y','Width','Height')]
                self.bounds=(x,y,x+w,y+h); frame=one([n for n in self.nodes() if n.name=='GXDE AIOS · 桌面工作台' and n.role in ('frame','window')], 'workbench frame')
                require(abs(frame.rect[2]-740)<=2 and abs(w/frame.rect[2]-scale)<.02 and abs(h/frame.rect[3]-scale)<.02, 'Requested narrow geometry or scale was not applied')
                self.record.update(pid=self.main.pid,xid=self.xid,loadedExeSha256=digest(exe),frameDip=frame.rect,clientPx=self.bounds,measuredScale=w/frame.rect[2])
                self.press_opener(); self.page(0)
                for idx in range(1,len(TABS)):
                    self.nav('Right'); self.page(idx)
                    if idx==2: self.extension_geometry()
                    if idx==4:
                        self.screenshot('data.png').close()
                        field=self.page_controls(idx,('新数据目录',)); require(field.role in ('text','entry'), 'Data directory editor has the wrong role')
                        _,field=self.tab_to(('新数据目录',),3); self.nav('Tab'); browse=self.observe_focus(('浏览目录…',))
                        require(browse and browse.role=='push button', 'Tab after the editor must reach Browse without invoking it')
                        self.record['controls'].append(snapshot(browse)); self.nav('shift+Tab'); self.tab_to((TABS[idx],),3,True); self.page(idx)
                self.nav('Right'); self.page(0); self.nav('Left'); self.page(5)
                _,radio=self.tab_to(('直接连接',),3); require(radio.role=='radio button' and radio.states & _CHECKED, 'Direct route is not the checked, focused radio')
                self.record['controls'].append(snapshot(radio)); self.nav('Escape'); self.absent(TABS[5]); self.absent('直接连接')
                back=self.wait('focus returned to Desktop menu',lambda:self.observe_focus(('桌面菜单',)),4)
                require(back.role==self.record['opener']['role'], 'Escape did not restore the opener'); self.record['returnedTo']=snapshot(back)
                self.find('连接 DSH',action=True); self.key('alt+F4'); self.record['exit']=self.main.wait(timeout=5); require(self.record['exit']==0,'Desktop exited abnormally')
            finally:
                self.stop(self.main); self.accessibility.close()
                self.record['dataImageSha256'] = digest(self.artifacts/'data.png') if (self.artifacts/'data.png').is_file() else None
                (self.artifacts/'case.json').write_text(json.dumps(self.record,ensure_ascii=False,indent=2)+'\n')


def exercise(app, output, root):
    outer=json.loads((root/'namespaces.json').read_bytes()); private={k:os.readlink('/proc/self/ns/'+k) for k in outer}
    require(all(outer[k]!=private[k] for k in outer) and not os.environ.get('DISPLAY') and Path(os.environ['HOME']).parent==root,
            'No personal display or namespace fallback')
    require([v['ifname'] for v in json.loads(sp.check_output(['ip','-j','link','show']))]==['lo'],'External network available')
    sock=root/'x11'; sock.mkdir(); sock.chmod(0o1777); sp.run(['mount','--bind',sock,'/tmp/.X11-unix'],check=True)
    with ExitStack() as stack:
        boot_display(stack,root,isolated_socket_dir=True); _private_environment(root)
        for scale in (1,1.75):
            name='scale-'+str(scale); work=root/name; work.mkdir(); dest=output/name; dest.mkdir()
            SettingsWindow(app,work,dest,{}).run_case(scale)
    (output/'isolation.json').write_text(json.dumps({'outer':outer,'private':private,'network':['lo'],'hostStarted':False})+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--app',type=Path,required=True); parser.add_argument('--artifacts',type=Path,required=True); parser.add_argument('--worker',type=Path)
    args=parser.parse_args(); os.umask(0o077); app=args.app.resolve(strict=True); output=args.artifacts.resolve()
    if args.worker: exercise(app,output,args.worker)
    else:
        output.mkdir(parents=True,exist_ok=True); dest=Path(tempfile.mkdtemp(prefix='window-',dir=output)); print(dest,flush=True)
        with tempfile.TemporaryDirectory(prefix='settings-',dir='/tmp') as temp:
            root=Path(temp); (root/'namespaces.json').write_text(json.dumps({k:os.readlink('/proc/self/ns/'+k) for k in ('user','mnt','net')}))
            env={'PATH':'/usr/bin:/bin','LANG':'zh_CN.UTF-8','LC_ALL':'zh_CN.UTF-8','QT_QUICK_CONTROLS_STYLE':'Fusion','QT_QPA_PLATFORM':'xcb',
                 'QT_QUICK_BACKEND':'software','PYTHONDONTWRITEBYTECODE':'1','DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+temp+'/no-system'}
            for k in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR'):
                sub=root/k; sub.mkdir(mode=0o700); env[k]=str(sub)
            sp.run(['unshare','--user','--map-root-user','--mount','--propagation','private','--net','--fork','--kill-child=KILL',
                    'sh','-ec','ip link set lo up; exec dbus-run-session -- "$@"','private-settings',sys.executable,'-B',
                    Path(__file__).resolve(),'--worker',root,'--app',app,'--artifacts',dest],cwd=root,env=env,check=True,timeout=110)
