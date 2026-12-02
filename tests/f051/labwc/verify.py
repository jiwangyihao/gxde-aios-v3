#!/usr/bin/python3
"""Observe the shipping --todo window and independent compositor pixels. Never set window or saved geometry."""
from contextlib import ExitStack
from pathlib import Path
import hashlib
import io
import json
import os
import select
import socket
import stat
import struct
import subprocess as sp
import sys
import time

import numpy as np
from PIL import Image

E = Path('/evidence')
BIN = '/pkg/usr/bin/'
APP = '/w5/desktop'
STORE = Path('/tmp/f051-home/.local/share/GXDE/gxde-aios-desktop/desk/desk.json')


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


def until(fn, reason, seconds=4):
    end = time.monotonic() + seconds
    while True:
        value = fn()
        if value:
            return value
        require(time.monotonic() < end, reason)
        time.sleep(.04)


def emit(stage, **data):
    row = dict(stage=stage, ms=time.monotonic_ns()//1_000_000, **data)
    with (E/'events.jsonl').open('a') as out:
        out.write(json.dumps(row, ensure_ascii=False)+'\n')
    return row


def run(*args):
    return sp.run(list(map(str,args)), check=True, stdout=sp.PIPE, stderr=sp.PIPE, timeout=5).stdout


def spawn(stack,args,log,**kw):
    proc = sp.Popen(args, stderr=log, **kw)
    def stop():
        if proc.poll() is not None:
            return
        proc.terminate()
        try: proc.wait(2)
        except sp.TimeoutExpired: proc.kill(); proc.wait(2)
    stack.callback(stop)
    return proc


def attest():
    require(os.environ['HOME']=='/tmp/f051-home' and os.environ['XDG_RUNTIME_DIR']=='/run/f051' and
            os.environ.get('WLR_BACKENDS')=='headless' and os.environ.get('WLR_HEADLESS_OUTPUTS')=='2' and
            os.environ.get('XDG_CURRENT_DESKTOP')=='W5-F051-DUAL' and os.environ['QT_QPA_PLATFORM']=='wayland' and
            not any(os.getenv(k) for k in ('DISPLAY','WAYLAND_DISPLAY','WAYLAND_SOCKET','QT_SCALE_FACTOR')),
            'not the private dual-output session')
    for kind in ('pid','net'):
        outer=os.environ.get('F051_OUTER_'+kind.upper())
        require(outer and outer!=os.readlink('/proc/self/ns/'+kind),'host namespace')
    require(not STORE.exists(), 'refusing an existing profile')


def heads():
    raw=json.loads(run(BIN+'wlr-randr','--json'))
    result={}
    for h in raw:
        if not h['enabled']: continue
        modes=[m for m in h['modes'] if m['current']]
        require(len(modes)==1 and h['transform']=='normal' and h['scale']==1,'unexpected private output mode')
        m=modes[0];result[h['name']]=[h['position']['x'],h['position']['y'],m['width'],m['height']]
    return result


class Todo:
    def __init__(self,stack,log):
        self.proc=spawn(stack,[APP,'--todo'],log,stdin=sp.PIPE,stdout=sp.PIPE,bufsize=0)
        self.pending=b''
    def sample(self,cmd=b's'):
        require(self.proc.poll() is None,'primary exited before sample')
        self.proc.stdin.write(cmd);self.proc.stdin.flush()
        end=time.monotonic()+3
        while b'\n' not in self.pending:
            require(select.select([self.proc.stdout],[],[],max(0,end-time.monotonic()))[0],'missing Qt observation')
            chunk=os.read(self.proc.stdout.fileno(),16384);require(chunk,'primary closed observation pipe'); self.pending+=chunk
        line,self.pending=self.pending.split(b'\n',1);s=json.loads(line)
        require(s['pid']==self.proc.pid and s['qpa']=='wayland' and s['manifest']==str(STORE),'wrong process, QPA or profile')
        return s
    def shown(self,layout):
        def sample():
            s=self.sample();screens=s['screens']
            return s if set(screens)==set(layout) and s.get('exposed') and s.get('visible') and all(
                v['geometry']==layout[name] and set(v['siblings'])==set(layout) and v['dpr']==1 for name,v in screens.items()) else None
        return until(sample,'production Qt desktop did not expose the expected outputs')
    def close(self):
        last=self.sample(b'q');require(last.get('productionCloseHid') and self.proc.wait(3)==0,'normal production close failed')
        return last


def disk():
    if not STORE.exists():return {'present':False,'geometry':None,'todos':[]}
    require(STORE.resolve()==STORE and STORE.is_file(),'unexpected private store path')
    raw=STORE.read_bytes();doc=json.loads(raw);g=doc.get('todoGeometry') or {}
    return {'present':True,'sha256':hashlib.sha256(raw).hexdigest(),
            'geometry':[g[k] for k in ('x','y','width','height')] if all(k in g for k in ('x','y','width','height')) else None,
            'todos':[x['text'] for x in doc['todos']], 'onTopPreference':doc.get('todoOnTop')}


def matches(picture,anchor):
    # Spatial/color anchors find candidates; verify the full 178x44 header at each match.
    a=np.asarray(anchor.convert('L'),dtype=np.int16); im=np.asarray(picture.convert('L'),dtype=np.int16)
    h,w=a.shape;H,W=im.shape;require(h<H and w<W and int(a.max())-int(a.min())>40,'app header has no distinctive pixels')
    candidates=np.ones((H-h+1,W-w+1),dtype=bool)
    for y0 in range(0,h,9):
        for x0 in range(0,w,27):
            cell=a[y0:y0+9,x0:x0+27]
            if int(cell.max())-int(cell.min())<20:continue
            y,x=np.unravel_index(cell.argmin(),cell.shape);y+=y0;x+=x0
            candidates &= np.abs(im[y:y+H-h+1,x:x+W-w+1]-a[y,x])<=3
    ys,xs=np.nonzero(candidates);require(len(xs)<1200,'ambiguous compositor anchor')
    return [(int(x),int(y)) for y,x in zip(ys,xs) if np.mean(np.abs(im[y:y+h,x:x+w]-a)<=3)>.995]


def locate(app,layout,stage,expected=None):
    app.shown(layout)
    s=app.sample(b'v');require(s.get('anchorSaved') and s['visible'] and s['exposed'],'no owned application header available')
    anchor=Image.open(E/'app-anchor.png').convert('RGB');hits=[]
    for name,(ox,oy,width,height) in layout.items():
        image=Image.open(io.BytesIO(run(BIN+'grim','-o',name,'-t','ppm','-'))).convert('RGB')
        require(image.size==(width,height),'screencopy pixel mode differs from output manager')
        for x,y in matches(image,anchor):
            ax,ay,aw,ah=s['anchor']; left,top=x-ax,y-ay; cw,ch=s['clientSize']; margins=s['frameMargins']
            require(aw==anchor.width and ah==anchor.height and len(margins)==4,'unexpected anchor geometry')
            frame=[left-margins[0],top-margins[1],cw+margins[0]+margins[2],ch+margins[1]+margins[3]]
            controls={}
            for ctrl,info in s['controls'].items():
                cx,cy,ww,hh=info['local']; point=[left+cx+ww//2,top+cy+hh//2]
                controls[ctrl]={'centerInOutput':point,'usable':info['visible'] and info['enabled'] and 0<=point[0]<width and 0<=point[1]<height}
            hits.append(dict(output=name,clientLocal=[left,top,cw,ch],clientGlobal=[ox+left,oy+top,cw,ch],frameLocal=frame,
                            wholeFrame=frame[0]>=0 and frame[1]>=0 and frame[0]+frame[2]<=width and frame[1]+frame[3]<=height,
                            controls=controls))
            image.crop((x,y,x+aw,y+ah)).save(E/(stage+'-displayed-header.png'))
    require(len(hits)==1,'expected exactly one output to show the production header, observed '+str(len(hits)))
    hit=hits[0];require(not expected or hit['output']==expected,'native window appeared on '+hit['output']+' instead of '+str(expected))
    require(hit['wholeFrame'] and set(hit['controls'])=={'todoOnTop','todoNewText','todoFilter'} and
            all(c['usable'] for c in hit['controls'].values()),'todo frame or required controls not within the output')
    sample=emit(stage,qt=s,compositor=hit,outputs=layout,store=disk());return sample


def main(stack,kind,result):
    attest();log=stack.enter_context((E/'session.log').open('wb'))
    # These are real WM actions for its current focused client; no window rule or product observer moves Todo or fabricates a rectangle.
    Path('/tmp/labwc/rc.xml').write_text('<labwc_config><keyboard><keybind key="F9"><action name="MoveToOutput" output="HEADLESS-1"/></keybind><keybind key="F10"><action name="MoveToOutput" output="HEADLESS-2"/></keybind></keyboard></labwc_config>')
    lab=spawn(stack,[BIN+'labwc','-C','/tmp/labwc'],log,stdout=log);sock=Path('/run/f051/wayland-0')
    def running():
        require(lab.poll() is None,'private Labwc failed');return sock.exists() and stat.S_ISSOCK(sock.stat().st_mode)
    until(running,'no private compositor socket')
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(sock));pid,uid,_=struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    require(pid==lab.pid and uid==os.getuid() and Path(f'/proc/{pid}/exe').samefile(BIN+'labwc'),'foreign display socket')
    os.environ['WAYLAND_DISPLAY']=sock.name
    layout=heads();ordered=sorted(layout,key=lambda name:layout[name][0]);require(len(ordered)==2 and set(ordered)=={'HEADLESS-1','HEADLESS-2'},'two enabled independent heads required')
    keep,remove=ordered
    require(layout[keep][0]+layout[keep][2]<=layout[remove][0] and layout[keep][2:]==layout[remove][2:],'overlapping or mirrored heads')
    result['initialOutputs']=layout;result['retainedOutput']=keep;result['removedOutput']=remove
    holder=spawn(stack,[BIN+'wtype','-s','48000'],log,stdout=log)
    app=Todo(stack,log);ready=app.shown(layout);result['twoScreensInProduction']=ready['screens']
    listing=run(BIN+'wlrctl','toplevel','list').decode().splitlines();require(len(listing)==1 and '待办' in listing[0],'unexpected private foreground windows')
    def move(name):
        # F9/F10 are compositor bindings. Independently check the resulting screen and pixels rather than assuming it moved.
        run(BIN+'wtype','-k','F9' if name=='HEADLESS-1' else 'F10')
        until(lambda:app.sample().get('screen')==name,'Qt window did not enter output '+name)
        time.sleep(.4)  # beyond the production 300 ms placement save; never inject a saved rect
    move(keep);result['onRetainedBefore']=locate(app,layout,'first-output',keep)
    move(remove);result['beforeWithdrawal']=locate(app,layout,'chosen-secondary',remove)
    # Put a test-owned item into the real product. Its existence and value are checked via the product's own persisted state.
    seed='F051 '+kind+' before withdrawal';run(BIN+'wtype','-M','ctrl','-k','n','-m','ctrl');run(BIN+'wtype',seed);run(BIN+'wtype','-k','Return')
    until(lambda:disk()['todos']==[seed],'initial todo was not saved from the native keyboard')
    result['savedOnSecondary']=disk();oldpid=app.proc.pid
    if kind=='cold':
        result['closedOnSecondary']=app.close();result['beforeOfflineChange']=disk();require(app.proc.poll()==0,'first primary still running')
    run(BIN+'wlr-randr','--output',remove,'--off');surviving=until(lambda:(v if (v:=heads())=={keep:layout[keep]} else None),'surviving output changed or independent withdrawal failed')
    result['remainingOutputs']=surviving
    if kind=='cold':
        require(result['beforeOfflineChange']==disk(),'private profile changed while desktop was stopped')
        app=Todo(stack,log);require(app.proc.pid!=oldpid,'cold test did not use a new process')
    observed=app.shown(surviving)
    result['actualScreenRemoval']=kind=='live' and remove in observed['removed'] and app.proc.pid==oldpid
    if kind=='live':require(result['actualScreenRemoval'],'same process never reported the withdrawn screen')
    result['recovered']=locate(app,surviving,'recovered-on-survivor',keep)
    marker='F051 '+kind+' after withdrawal';run(BIN+'wtype','-M','ctrl','-k','n','-m','ctrl');run(BIN+'wtype',marker);run(BIN+'wtype','-k','Return')
    until(lambda:disk()['todos']==[seed,marker] or sorted(disk()['todos'])==sorted([seed,marker]),'recovered window did not save the second item')
    result['closedAfterRecovery']=app.close();result['finalStore']=disk()
    require(holder.poll() is None and sorted(result['finalStore']['todos'])==sorted([seed,marker]),'contents or keyboard unavailable at final check')
    result.update(passed=True,samePrimary=(oldpid==app.proc.pid),firstPid=oldpid,finalPid=app.proc.pid,
                  acceptance='physical client located by native screencopy on the surviving virtual output; real keyboard entry before and after; persistence reported separately')


if __name__=='__main__':
    kind=sys.argv[1];require(kind in ('live','cold'),'invalid case')
    result={'case':'F051','ordering':kind,'passed':False,'boundary':'two native virtual outputs in one private wlroots desktop; no physical connectors, mixed DPI, UKUI or cross-platform claim'}
    try:
        with ExitStack() as stack:main(stack,kind,result)
    except Exception as exc:
        result['error']=str(exc);raise
    finally:
        (E/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print('F051',kind,'passed' if result['passed'] else result.get('error','failed'),flush=True)
