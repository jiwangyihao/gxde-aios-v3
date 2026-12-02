#!/usr/bin/python3
"""One real automatic Portal, one zero-payload external drag pad; no action or signal IPC into the product."""
from contextlib import ExitStack
from pathlib import Path
import json
import os
import re
import select
import socket
import struct
import subprocess as sp
import time

import dbus
import desktop as gui  # frozen, read-only AT-SPI client; connects only to our fresh private bus

E = Path('/evidence')
TITLE = '^传送门 · GXDE AIOS$'
PIN = '固定传送门面板'
SAMPLE = 'F032-owned-bootstrap'
result = {'case': 'F032', 'scope': 'empty automatic panel pin, private X11/XFixes/Openbox', 'steps': []}


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


def until(predicate, reason, seconds=5):
    end = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < end, reason)
        time.sleep(.04)


def record(phase, **values):
    row = dict(step=phase, ms=time.monotonic_ns()//1_000_000, **values)
    result['steps'].append(row)
    with (E/'events.jsonl').open('a') as f:
        f.write(json.dumps(row, ensure_ascii=False)+'\n')
    print('F032:', phase, flush=True)


def run(*args):
    return sp.check_output(list(map(str, args)), text=True, stderr=sp.DEVNULL, timeout=5).strip()


def owned(pid, path):
    try:
        return Path(f'/proc/{pid}/exe').samefile(path)
    except FileNotFoundError:
        return False


def start(stack, *cmd, **options):
    proc = sp.Popen(list(map(str,cmd)), **options)
    def stop():
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(2)
            except sp.TimeoutExpired: proc.kill(); proc.wait(2)
    stack.callback(stop)
    return proc


def attest():
    require(os.environ['DISPLAY']==':96' and os.environ['HOME']=='/tmp/f032-home' and os.environ['QT_QPA_PLATFORM']=='xcb' and
            not os.getenv('WAYLAND_DISPLAY') and not os.getenv('WAYLAND_SOCKET'), 'not the isolated X11 environment')
    for suffix in ('pid','net'):
        require(os.environ['F032_OUTER_'+suffix.upper()] != os.readlink('/proc/self/ns/'+suffix), 'not the private namespace')
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(b'\0/tmp/.X11-unix/X96'); pid,uid,_ = struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    require(owned(pid,'/usr/bin/Xvfb') and uid==os.getuid(), 'X endpoint is not our Xvfb')
    os.environ['GXDE_ATTACHMENT_XVFB_PID']=str(pid)
    require('XFIXES' in run('xdpyinfo','-queryExtensions'), 'no XFixes observer on this display')
    return pid


def native(xid):
    raw = run('xwininfo','-id',xid)
    def integer(key): return int(re.search(r'^\s*'+key+r':\s*(-?\d+)',raw,re.M)[1])
    return {'xid':int(xid),'viewable':'Map State: IsViewable' in raw,'overrideRedirect':'Override Redirect State: yes' in raw,
            'rect':[integer('Absolute upper-left X'),integer('Absolute upper-left Y'),integer('Width'),integer('Height')]}


class Pad:
    def __init__(self, stack, log):
        self.proc=start(stack,'/w5/drag','--source',stdin=sp.PIPE,stdout=sp.PIPE,stderr=log,bufsize=0)
        self.buf=b''; self.lines=[]
        os.set_blocking(self.proc.stdout.fileno(),False)
        self.xid=int(until(lambda: self.find('ready '),'drag pad did not map').split()[1]);require(owned(self.proc.pid,'/w5/drag'),'wrong drag peer')
        require(int(run('xdotool','getwindowpid',self.xid))==self.proc.pid,'unattributed source window')
    def find(self, prefix):
        require(self.proc.poll() is None,'drag pad exited')
        while True:
            try: block=os.read(self.proc.stdout.fileno(),8192)
            except BlockingIOError: break
            if not block: break
            self.buf+=block
        parts=self.buf.split(b'\n');self.buf=parts.pop()
        self.lines.extend(b.decode() for b in parts)
        require(not any(v.startswith('data-request ') for v in self.lines),'a payload request reached the opaque source')
        return next((s for s in self.lines if s.startswith(prefix)),None)
    def done(self,n):
        text=until(lambda:self.find(f'return {n} '),'drag did not terminate')
        self.proc.stdin.write(b's'); self.proc.stdin.flush()
        summary=until(lambda:self.find(f'source-summary {n} '),'missing source-side summary')
        require(summary==f'source-summary {n} 0 0','source still dragging or retrieved payload')
        return {'return':text,'sourceSummary':summary}


def verify(stack):
    xvfb=attest();work=Path('/tmp/f032-panel-ui');work.mkdir(mode=0o700)
    log=stack.enter_context((E/'runtime.log').open('wb'))
    ax=start(stack,'dbus-daemon','--session','--nofork','--nopidfile','--address=unix:path=/run/f032/a11y','--print-address=1',stdout=sp.PIPE,stderr=log)
    require(select.select([ax.stdout],[],[],4)[0],'no private accessibility bus'); address=ax.stdout.readline().decode().strip()
    require(address.startswith('unix:path=/run/f032/a11y'),'unexpected accessibility endpoint')
    os.environ.update(AT_SPI_BUS_ADDRESS=address,QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',QT_ACCESSIBILITY='1')
    run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',address);gui._private_environment(work)
    wm=start(stack,'openbox','--sm-disable',stdout=log,stderr=log)
    until(lambda:'window id #' in run('xprop','-root','_NET_SUPPORTING_WM_CHECK'),'private WM not ready')
    bus=dbus.SessionBus(); daemon=dbus.Interface(bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus',introspect=False),'org.freedesktop.DBus')
    require(not daemon.NameHasOwner('org.gxde.Portal') and 'org.gxde.Portal' not in daemon.ListActivatableNames(),'unexpected GXDE service')
    env=dict(os.environ, XDG_CONFIG_HOME=str(work/'config'), XDG_DATA_HOME=str(work/'data'), XDG_CACHE_HOME=str(work/'cache'))
    for k in ('XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_CACHE_HOME'): Path(env[k]).mkdir(mode=0o700)
    app=start(stack,'/w5/desktop','--daemon',env=env,stdout=log,stderr=log)
    until(lambda:owned(app.pid,'/w5/desktop'),'not the frozen primary')
    access=gui._Accessibility();stack.callback(access.close)
    until(lambda:access._root(app.pid),'private primary not reachable')
    def window():
        require(app.poll() is None,'primary exited')
        q=sp.run(['xdotool','search','--onlyvisible','--all','--pid',str(app.pid),'--name',TITLE],text=True,stdout=sp.PIPE,stderr=sp.DEVNULL,timeout=2)
        if q.returncode==1:return None
        require(q.returncode==0 and len(q.stdout.split())==1,'ambiguous product Portal window')
        w=native(int(q.stdout.strip()));require(int(run('xdotool','getwindowpid',w['xid']))==app.pid and w['viewable'],'Portal PID or native map mismatch');return w
    def control(match):
        name=(lambda s:s==match) if isinstance(match,str) else match
        def find():
            rows=[n for n in access.nodes(app.pid) if n.visible and n.enabled and name(n.name)]
            if len(rows)>1:
                actions=[n for n in rows if 'Action' in n.interfaces]
                if len(actions)==1:rows=actions
            require(len(rows)<=1,'ambiguous visible product control: '+str(match))
            return rows[0] if rows else None
        return until(find,'missing visible product control: '+str(match),5)
    def click(match):
        node=control(match);x,y,w,h=node.rect
        run('xdotool','mousemove',x+w//2,y+h//2,'click','1');return node
    def pin():return bool(control(PIN).states & gui._CHECKED)
    def capture(name):
        w=window();panel=control(PIN);x,y,wide,high=panel.rect;left,top,pw,ph=w['rect'];dx=x-left;dy=y-top
        require(0<=dx and 0<=dy and 0<wide<=260 and 0<high<=95 and dx+wide<=pw and dy+high<=ph,'checkbox crop outside private Portal')
        run('import','-silent','-window',hex(w['xid']),'-crop',f'{wide}x{high}+{dx}+{dy}','+repage',E/(name+'.png'))
    record('private-session',xvfb=xvfb,wm=wm.pid,desktopPid=app.pid,gxdeOwner=False,network='private; no remote configured')
    require(not window(),'daemon unexpectedly opened Portal before manual setup')
    forward=sp.run(['/w5/desktop','--portal'],env=env,stdout=log,stderr=log,timeout=5);require(forward.returncode==0,'--portal did not forward')
    manual=until(window,'manual Portal did not map');require(not manual['overrideRedirect'],'manual setup did not use ordinary window')
    click('添加文本');entry=control('待暂存文本');x,y,w,h=entry.rect
    run('xdotool','mousemove',x+w//2,y+h//2,'click','1');run('xdotool','type','--clearmodifiers',SAMPLE);click('保存')
    manifest=until(lambda:next((p for p in (work/'data').rglob('desk.json') if p.is_file()),None),'production save did not create own manifest')
    def stored():return json.loads(manifest.read_text())['items']
    rows=stored();require(len(rows)==1 and rows[0]['text']==SAMPLE and not rows[0]['pinned'],'not the one unpinned bootstrap item')
    item=rows[0]['id'];record('own-row-via-manual-ui',itemId=item,count=1)
    click('隐藏传送门');until(lambda:not window(),'manual dismissal did not actually unmap Portal')
    pad=Pad(stack,log)
    def gesture(n,sourceY,previous=None):
        run('xdotool','windowmove',pad.xid,18,sourceY);time.sleep(.08)
        sx,sy,_,_=native(pad.xid)['rect'];sx+=14;sy+=40
        if previous:
            x,y,w,h=previous['rect'];require(not(x<=sx+30<x+w and y<=sy<y+h),'drag origin obscured by prior overlay')
        run('xdotool','mousemove',sx,sy,'mousedown',1)
        try:
            until(lambda:pad.find(f'press {n}'),'owned drag pad did not receive press')
            run('xdotool','mousemove',sx+30,sy)
            until(lambda:pad.find(f'exec {n}'),'no real QDrag from this gesture')
            def following():
                w=window()
                if not w or not w['overrideRedirect']:return None
                if previous and abs(w['rect'][1]-previous['rect'][1])<25:return None
                return w
            mapped=until(following,'production automatic Portal did not map/reposition for the new drag')
            run('xdotool','mousemove',3,1150)  # empty corner, outside every owned content target
        finally:run('xdotool','mouseup',1)
        src=pad.done(n);record('external-drag-ended',round=n,sourcePid=pad.proc.pid,sourceWindow=pad.xid,heldPanel=mapped,**src)
        return mapped
    gesture(1,105);boot=until(window,'bootstrap row did not retain automatic Portal after drag')
    require(boot['overrideRedirect'] and len(stored())==1 and not pin(),'bootstrap did not reach unpinned automatic panel')
    click(PIN);until(pin,'actual checkbox did not become checked');capture('pinned')
    click(lambda s:s.startswith('内容操作 '));click('移除暂存记录')
    until(lambda:not stored(),'own bootstrap row was not removed through the menu')
    require(pin() and window(),'fixed empty panel did not remain available after removing setup row')
    record('empty-pinned',map=window(),count=0,checked=True,removedOwnedId=item)
    held=gesture(2,285,boot)
    # Observe after the peer returned, not during the gesture. The next unpinned branch has the same delay and uses the same peer.
    time.sleep(.45);kept=window();require(kept and kept['xid']==held['xid'] and pin() and not stored(),'empty pinned automatic panel did not remain mapped')
    record('after-pinned-end',count=0,checked=True,map=kept)
    click(PIN);until(lambda:not pin(),'actual checkbox did not become unchecked');capture('unpinned');off=window()
    require(off and not stored(),'unpinned baseline must be empty and mapped before next gesture')
    record('empty-unpinned',count=0,checked=False,map=off)
    last=gesture(3,65,off);until(lambda:not window(),'same empty unpinned automatic panel did not unmap after drag end',3)
    time.sleep(.45);require(not window() and not stored(),'Portal reappeared or row count changed')
    record('after-unpinned-end',count=0,map=None,lastXid=last['xid'],sourcePayloadRequests=0)
    result.update(passed=True,desktopPid=app.pid,sourcePid=pad.proc.pid,pinnedAfterEnd='mapped',unpinnedAfterEnd='unmapped',
                  bytesRequested=0,scopeLimit='Panel pin is not the global quick-entry preference, a delay measurement, or cross-platform privacy certification.')


if __name__=='__main__':
    try:
        with ExitStack() as stack:verify(stack)
    except Exception as exc:
        result.update(passed=False,error=str(exc));raise
    finally:
        (E/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
