#!/usr/bin/env python3
"""F053: shipping --portal on two independent Xorg RandR outputs; physical gestures only."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from attachments.verify import require, stop
from geometry_output_server import Outputs, run, until
from portal_geometry_x11 import Geometry

PORTAL = '传送门 · GXDE AIOS'
A, B = 'DUMMY0', 'DUMMY1'


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def near(a, b, tolerance=3):
    return len(a) == len(b) and all(abs(x-y) <= tolerance for x,y in zip(a,b))


def inside(rect, space):
    x,y,w,h = rect; sx,sy,sw,sh = space
    return w > 0 and h > 0 and sx <= x and sy <= y and x+w <= sx+sw and y+h <= sy+sh


def integers(*cmd):
    value = run(*cmd).partition('=')[2]
    return [int(v) for v in re.findall(r'-?\d+', value)]


class Journey:
    def __init__(self, args, outputs, stack, result):
        self.args, self.outputs, self.stack, self.result = args, outputs, stack, result
        self.prefs = Path(os.environ['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop.conf'
        self.log = stack.enter_context((args.artifacts/'desktop.log').open('wb'))

    def setting(self):
        p = sp.run([self.args.reader,self.prefs], capture_output=True, timeout=3)
        return json.loads(p.stdout) if p.returncode == 0 else None

    def launch(self):
        # A default placement following the pointer or primary output must NOT pass for restoring B.
        ax,ay,_,_ = self.outputs.rows[A]['nativePx']
        run('xdotool','mousemove',ax+200,ay+180)
        parent, child = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.obs = self.stack.enter_context(parent); self.obs.settimeout(2)
        with child:
            env = dict(os.environ, LD_PRELOAD=str(self.args.observer), GXDE_TEST_PLACEMENT_FD=str(child.fileno()))
            self.app = sp.Popen([self.args.app,'--portal'],stdin=sp.DEVNULL,stdout=self.log,stderr=self.log,
                                pass_fds=(child.fileno(),),env=env)
        self.stack.callback(stop, self.app)
        proc = Path('/proc')/str(self.app.pid)
        until(lambda: self.app.poll() is None and (proc/'exe').resolve() == self.args.app, 'Wrong shipping program')
        require((proc/'cmdline').read_bytes().split(b'\0')[:-1] == [os.fsencode(self.args.app),b'--portal'], 'Wrong argv')
        self.result['launches'].append({'pid':self.app.pid,'exeSha256':sha(proc/'exe'), 'argv':['gxde-aios-desktop','--portal'],
                                      'observerSha256':sha(self.args.observer), 'pointerOutput':A})
        self.xid = self.mapped()

    def mapped(self):
        def lookup():
            require(self.app.poll() is None, 'Desktop exited before mapping its window')
            p = sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(self.app.pid),'--name','^'+PORTAL],
                       capture_output=True,text=True,timeout=3)
            ids = p.stdout.split()
            require(len(ids) <= 1, 'Ambiguous manual Portal')
            return ids[0] if ids else None
        return until(lookup, 'Manual Portal did not map')

    def native(self):
        text = run('xwininfo','-id',self.xid)
        require('Map State: IsViewable' in text and 'Override Redirect State: no' in text, 'Not a mapped managed client')
        require(integers('xprop','-id',self.xid,'_NET_WM_PID') == [self.app.pid], 'Window owner changed')
        x,y,w,h = [int(re.search(r'^\s*'+name+r':\s*(-?\d+)',text,re.M)[1]) for name in
                   ('Absolute upper-left X','Absolute upper-left Y','Width','Height')]
        margins = integers('xprop','-id',self.xid,'_NET_FRAME_EXTENTS')
        if len(margins) != 4: return None
        require(margins == [0,0,0,0], 'Manual Portal still has native WM decorations')
        l,r,t,b = margins
        frame = [x-l,y-t,w+l+r,h+t+b]
        match = [n for n,s in self.outputs.rows.items() if inside(frame,s['nativePx'])]
        work = integers('xprop','-root','_NET_WORKAREA')[:4]
        require(len(work)==4,'Missing window manager work area')
        return {'clientPx':[x,y,w,h],'framePx':frame,'frameMarginsPx':margins,'workAreaPx':work,
                'containedOutput':match[0] if len(match)==1 else None}

    def qt(self):
        self.obs.sendall(b's'); data = json.loads(self.obs.recv(32768))
        require(data['pid']==self.app.pid and data['qpa']=='xcb', 'Observation not from this xcb desktop')
        return data

    def sample(self):
        nat = self.native()
        if not nat: return None
        qt = self.qt(); window = qt.get('window')
        if not window: return None
        logical = window['logical']; client = nat['clientPx']
        if min(logical[2:]) <= 0: return None
        ratio = [client[j]/logical[j] for j in (2,3)]
        row = dict(pid=self.app.pid, xid=self.xid, native=nat, qt=qt, nativePixelsPerLogicalUnit=ratio,
                   randr=self.outputs.rows, stored=self.setting())
        self.result['lastObserved'] = row
        return row

    def wait_geometry(self, screen, dpr, requirement=lambda row:True, reason='geometry', *, whole=True):
        def matching():
            row = self.sample()
            if not row: return None
            nat, qt = row['native'],row['qt']; window=qt['window']; screens={s['name']:s for s in qt['screens']}
            if set(screens)!={A,B} or screen not in screens: return None
            if window['screen']!=screen or window['dpr']!=dpr or screens[screen]['dpr']!=dpr: return None
            if not near(row['nativePixelsPerLogicalUnit'],[dpr,dpr],.015): return None
            if whole and (nat['containedOutput']!=screen or not inside(nat['framePx'],nat['workAreaPx'])): return None
            return row if requirement(row) else None
        return until(matching,'Portal did not reach '+reason,timeout=7)

    def capture(self, stage, row):
        from PIL import ImageGrab
        x,y,w,h=row['native']['framePx']; path=self.args.artifacts/(stage+'.png')
        image=ImageGrab.grab(xdisplay=os.environ['DISPLAY'],bbox=(x,y,x+w,y+h)); image.save(path); image.close()
        row.update(stage=stage, screenshot={'file':path.name,'sha256':sha(path)})
        self.result['stages'].append(row)
        return row

    def move(self, target):
        row=until(self.sample,'No measured client for a physical header gesture');x,y,w,h=row['native']['clientPx']
        start=(x+w//2,y+round(22*row['qt']['window']['dpr']));delta=(target[0]-x,target[1]-y)
        run('xdotool','mousemove',*start,'mousedown',1)
        try:
            for step in range(1,7):
                run('xdotool','mousemove','--sync',start[0]+delta[0]*step//6,start[1]+delta[1]*step//6)
                time.sleep(.015)
            # Native move starts at DragHandler activation, not at the original press.
            # Keep the button held while measuring and correcting that lost motion.
            last=[None,time.monotonic()]
            def settled():
                native=self.native()
                if native!=last[0]: last[:]=[native,time.monotonic()]
                return native if native and native['clientPx'][:2]!=[x,y] and time.monotonic()-last[1]>=.05 else None
            moved=until(settled,'Client header drag did not start a native move')
            dx,dy=target[0]-moved['clientPx'][0],target[1]-moved['clientPx'][1]
            if dx or dy:
                pointer=run('xdotool','getmouselocation','--shell')
                px,py=[int(re.search(r'^'+key+r'=(-?\d+)$',pointer,re.M)[1]) for key in ('X','Y')]
                run('xdotool','mousemove','--sync',px+dx,py+dy)
            until(lambda:(native:=self.native()) and near(native['clientPx'][:2],target),
                  'Native client-header drag did not reach the requested origin')
        finally:
            run('xdotool','mouseup',1)

    def hide(self):
        run('xdotool','windowactivate','--sync',self.xid,'key','--clearmodifiers','alt+F4')
        until(lambda: not self.qt().get('window') and self.app.poll() is None, 'Portal did not hide without losing its process')

    def forward(self, intent):
        p=sp.run([self.args.app,intent],stdin=sp.DEVNULL,stdout=self.log,stderr=self.log,timeout=6)
        require(p.returncode==0,'Single-instance activation failed')
        if intent=='--portal': self.xid=self.mapped()

    def shutdown(self):
        self.forward('--chat')
        def main_xid():
            p=sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(self.app.pid),'--name','^GXDE AIOS · '],
                     capture_output=True,text=True,timeout=2)
            ids=p.stdout.split(); return ids[0] if len(ids)==1 else None
        main=until(main_xid,'Could not activate workspace for normal exit')
        run('xdotool','windowactivate','--sync',main,'key','--clearmodifiers','alt+F4')
        code=self.app.wait(timeout=6);self.result['exits'].append({'pid':self.app.pid,'exit':code});require(code==0,'Abnormal desktop exit')
        self.obs.close()

    def restored(self, stage, screen, dpr, saved):
        def correct(row):
            n=row['native'];ox,oy,ow,oh=row['randr'][screen]['nativePx']; l,r,t,b=n['frameMarginsPx']
            wx,wy,ww,wh=n['workAreaPx']; lowx=max(ox,wx); lowy=max(oy,wy)
            width=min(ox+ow,wx+ww)-lowx; height=min(oy+oh,wy+wh)-lowy
            cw=min(round(saved['size'][0]*dpr),width-l-r);ch=min(round(saved['size'][1]*dpr),height-t-b)
            x=lowx+max(0,min(round(saved['offset'][0]*dpr),width-cw-l-r));y=lowy+max(0,min(round(saved['offset'][1]*dpr),height-ch-t-b))
            row['expectedClientPx']=[x+l,y+t,cw,ch];row['savedInput']=saved
            return near(n['clientPx'], row['expectedClientPx'])
        return self.capture(stage,self.wait_geometry(screen,dpr,correct,stage))

    def run(self):
        self.launch(); initial=self.capture('initial',self.wait_geometry(A,1,reason='initial primary window'))
        ox,oy,_,_=self.outputs.rows[B]['nativePx']
        self.move((ox+360,oy+80))
        moved=self.capture('moved-to-secondary',self.wait_geometry(B,1,lambda r:near(r['native']['framePx'][:2],[ox+360,oy+80]),'user move to secondary'))
        require(near(moved['native']['clientPx'][2:],initial['native']['clientPx'][2:]),'Move unexpectedly resized window')
        x,y,cw,ch=moved['native']['clientPx'];inset=round(3*moved['qt']['window']['dpr'])
        Geometry.drag((x+cw-inset,y+ch-inset),(850-cw,630-ch))
        def saved_actual(row):
            s=row['stored']; fx,fy,_,_=row['native']['framePx']; size=row['native']['clientPx'][2:]
            return (near(size,[850,630]) and s and s['output'].get('name')==B and 'size' in s and
                    near(s['size'],size,1) and near(s['offset'],[fx-ox,fy-oy],1))
        chosen=self.capture('resized-and-written',self.wait_geometry(B,1,saved_actual,'confirmed offset and client size on disk'))
        saved=chosen['stored'];shutil.copyfile(self.prefs,self.args.artifacts/'after-gesture.ini')
        self.hide();self.forward('--portal');self.restored('same-process-secondary',B,1,saved)
        self.hide();self.shutdown();require(self.setting()==saved,'Normal shutdown did not preserve geometry')
        self.result['layouts'].append(self.outputs.layout(reversed_order=True,dense=True))
        self.launch(); cold=self.restored('cold-secondary-2x-at-new-origin',B,2,saved)
        require(cold['pid']!=chosen['pid'] and cold['randr'][A]['physicalDpi'][0]<100 and cold['randr'][B]['physicalDpi'][0]>185,
                'Missing real mixed-DPI cold launch')
        require(cold['expectedClientPx'][0] < saved['offset'][0]*2 and cold['expectedClientPx'][1] > 40,
                'Sample does not distinguish a clamped axis and a restored axis')
        self.hide();self.forward('--portal');self.restored('same-process-2x',B,2,saved)
        self.hide();self.result['layouts'].append(self.outputs.layout(reversed_order=False,dense=True));self.forward('--portal')
        self.restored('same-process-2x-relayout',B,2,saved)
        self.hide();self.shutdown()


def observe(args):
    root=args.worker
    require(Path.cwd()==root and Path(os.environ['HOME']).parent==root and root.stat().st_mode & 0o077==0,'Not a private profile')
    require(not any(k in os.environ for k in ('DISPLAY','WAYLAND_DISPLAY','QT_SCREEN_SCALE_FACTORS','QT_SCALE_FACTOR')) and
            all(os.readlink('/proc/self/ns/'+n)!=os.environ['GEOM_PARENT_'+n] for n in ('net','mnt','pid')),'Refusing inherited display or namespace')
    result={'feature':'F053','status':'failed','stages':[],'layouts':[],'launches':[],'exits':[],'qtDpiPolicy':'QT_USE_PHYSICAL_DPI=1; Round; no forced screen factors',
            'program':str(args.app),'programSha256':sha(args.app),'xorgSha256':sha(args.xorg),'driverSha256':sha(args.modules/'drivers/dummy_drv.so')}
    try:
        with ExitStack() as stack:
            outputs=Outputs(args,root,stack);result['layouts'].append(outputs.rows)
            Journey(args,outputs,stack,result).run()
        result['status']='passed'
    finally:
        (args.artifacts/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('app','reader','observer','xorg','xrandr','modules','artifacts'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--worker',type=Path,help=argparse.SUPPRESS);args=p.parse_args();os.umask(0o077)
    if args.worker:
        observe(args);return
    for key in ('app','reader','observer','xorg','xrandr','modules'):setattr(args,key,getattr(args,key).resolve(strict=True))
    args.artifacts.mkdir(exist_ok=True,parents=True);args.artifacts=Path(tempfile.mkdtemp(prefix='run-',dir=args.artifacts.resolve()))
    with tempfile.TemporaryDirectory(prefix='gxgeom-',dir='/tmp') as temp:
        root=Path(temp);env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8','QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software',
                             'QT_QUICK_CONTROLS_STYLE':'Fusion','QT_USE_PHYSICAL_DPI':'1','QT_SCALE_FACTOR_ROUNDING_POLICY':'Round','GTK_USE_PORTAL':'0',
                             'DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+temp+'/no-system-bus',**{'GEOM_PARENT_'+n:os.readlink('/proc/self/ns/'+n) for n in ('net','mnt','pid')}}
        if 'GXDE_TEST_XORG_LIBDIR' in os.environ:env['GXDE_TEST_XORG_LIBDIR']=os.environ['GXDE_TEST_XORG_LIBDIR']
        for key in ('HOME','XDG_RUNTIME_DIR','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_CACHE_HOME','DSH_HOME','DSH_AGENTS_HOME','TMPDIR'):
            path=root/key;path.mkdir(mode=0o700);env[key]=str(path)
        env['USERPROFILE']=env['HOME']
        cmd=[sys.executable,'-B',str(Path(__file__).resolve()),'--worker',temp]
        for key in ('app','reader','observer','xorg','xrandr','modules','artifacts'):cmd.extend(['--'+key,str(getattr(args,key))])
        sp.run(['unshare','--user','--map-root-user','--mount','--net','--pid','--fork','--mount-proc','--kill-child=KILL','sh','-ec',
                'mount --make-rprivate /; mount -t tmpfs -o mode=1777 tmpfs /tmp/.X11-unix; ip link set lo up; exec dbus-run-session -- "$@"',
                'private-f053',*cmd],cwd=root,env=env,check=True,timeout=105)
    print('PASS F053 private dual-output restoration:',args.artifacts)


if __name__=='__main__':main()
