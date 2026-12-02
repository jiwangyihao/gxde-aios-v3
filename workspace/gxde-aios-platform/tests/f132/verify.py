#!/usr/bin/python3
"""Run one native drag on two private labwc outputs. Only the receiver can attest delivery."""
import base64
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import subprocess as sp
import sys
import time
from uuid import uuid4

import dbus
from PIL import Image
from pixel_observer import matches

BIN = '/pkg/usr/bin/'
E = Path('/evidence')
LEFT, RIGHT = 'HEADLESS-2', 'HEADLESS-1'
TARGET = 'org.gxde.F132.Receiver'


def need(ok, reason):
    if not ok:
        raise AssertionError(reason)


def wait_for(fn, reason, seconds=3):
    end = time.monotonic() + seconds
    while True:
        value = fn()
        if value:
            return value
        need(time.monotonic() < end, reason)
        time.sleep(.035)


def run(*args, check=True):
    return sp.run(args, stdout=sp.PIPE, stderr=sp.PIPE, check=check, timeout=5)


def log(stage, **values):
    row = dict(stage=stage, timeNs=time.monotonic_ns(), **values)
    with (E/'events.jsonl').open('a') as f:
        f.write(json.dumps(row, ensure_ascii=False)+'\n')
    return row


def child(stack, args, err, **kw):
    proc = sp.Popen(args, stderr=err, **kw)
    def stop():
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(1.5)
            except sp.TimeoutExpired: proc.kill(); proc.wait(1.5)
    stack.callback(stop)
    return proc


class Channel:
    def __init__(self, stack, exe, err, *args):
        self.exe = exe
        self.proc = child(stack,[exe,*args],err,stdin=sp.PIPE,stdout=sp.PIPE,bufsize=0)
        self.buffer = b''

    def send(self, data):
        need(self.proc.poll() is None, f'{self.exe} exited ({self.proc.returncode})')
        self.proc.stdin.write(data); self.proc.stdin.flush()

    def line(self):
        deadline = time.monotonic()+4
        while b'\n' not in self.buffer:
            need(select.select([self.proc.stdout],[],[],max(0,deadline-time.monotonic()))[0], 'no response from '+self.exe)
            part=os.read(self.proc.stdout.fileno(),16384); need(part, 'EOF from '+self.exe); self.buffer+=part
        line,self.buffer=self.buffer.split(b'\n',1)
        return line.decode()

    def state(self, visual=False):
        self.send(b'v' if visual else b's'); row=json.loads(self.line())
        need(row['e']=='state' and row['pid']==self.proc.pid and row['qpa']=='wayland' and Path(f'/proc/{self.proc.pid}/exe').samefile(self.exe), 'unattributed native state')
        return row

    def end(self):
        self.send(b'q'); need(self.proc.wait(3)==0, self.exe+' did not exit normally')


class Pointer:
    def __init__(self, stack, err, width, height):
        self.ch=Channel(stack,'/probe/pointer',err); self.width=width; self.height=height; self.held=False; self.sequence=[]

    def op(self, cmd, *args):
        line=' '.join(map(str,(cmd,*args))); self.ch.send((line+'\n').encode())
        ack=json.loads(self.ch.line())
        need(ack.get('ok') is True and ack.get('op')==cmd and ack.get('held')==(True if cmd=='D' else False if cmd=='U' else self.held),
             'native pointer transaction disagrees with '+line)
        self.sequence.append(dict(op=cmd,args=list(args),ack=ack)); log('pointer',op=cmd,args=list(args),ack=ack)

    def move(self, point):
        x,y=map(round,point); need(0<=x<self.width and 0<=y<self.height,'pointer outside owned outputs')
        self.op('M',x,y,self.width,self.height)

    def press(self):
        need(not self.held,'already held');self.op('D');self.held=True

    def release(self):
        need(self.held,'not held');self.op('U');self.held=False

    def click(self, point):
        self.move(point);self.press();self.release()


def screens():
    raw=json.loads(run(BIN+'wlr-randr','--json').stdout); out={}
    for head in raw:
        if not head['enabled']: continue
        modes=[m for m in head['modes'] if m['current']];need(len(modes)==1 and head['transform']=='normal','unexpected native mode')
        width,height=modes[0]['width'],modes[0]['height']; scale=head['scale']
        out[head['name']]={'geometry':[head['position']['x'],head['position']['y'],int(width/scale),int(height/scale)],'dpr':scale,'pixels':[width,height]}
    return out


def active(appid):
    return run(BIN+'wlrctl','toplevel','find','app_id:'+appid,'state:active',check=False).returncode==0


def locate(ch, layout, head, stage):
    # Qt's global surface origin is not authoritative on xdg_toplevel. Match a small part of this client's own rendering to the real output pixels.
    before=wait_for(lambda:(s if (s:=ch.state()).get('exposed') and s.get('screen')==head else None),'client not on intended output '+head)
    s=ch.state(True);role=s['role'];need(s['anchorSaved'] and s['visible'] and s['exposed'] and s['screen']==before['screen'],'missing reference pixels: '+stage)
    need(set(s['screens'])==set(layout) and all(info['geometry']==layout[name]['geometry'] and info['dpr']==layout[name]['dpr'] for name,info in s['screens'].items()),'Qt and compositor disagree on output layout')
    with Image.open(E/(role+'-anchor.png')) as ref: anchor=ref.convert('RGB')
    ax,ay,aw,ah=s['anchor'];hits=[]
    for name,h in layout.items():
        factor=h['dpr']; pic=Image.open(io.BytesIO(run(BIN+'grim','-s',str(factor),'-o',name,'-t','ppm','-').stdout)).convert('RGB')
        need(list(pic.size)==h['pixels'], 'compositor copy has unexpected pixel dimensions')
        desired=(round(aw*factor),round(ah*factor));ref=anchor if anchor.size==desired else anchor.resize(desired,Image.Resampling.NEAREST)
        for x,y in matches(pic,ref):
            if name!=head: raise AssertionError('reference pixels on unexpected output')
            ox,oy,_,_=h['geometry'];origin=[ox+x/factor-ax,oy+y/factor-ay];hits.append(origin)
            pic.crop((x,y,x+desired[0],y+desired[1])).save(E/(stage+'-output.png'))
    need(len(hits)==1,'reference header not uniquely visible for '+stage+' (hits='+str(len(hits))+')')
    log(stage,role=role,origin=hits[0],qt=s)
    return hits[0],s


def center(origin,rect):
    x,y,w,h=rect;need(w>0 and h>0,'empty control rectangle')
    return [origin[0]+x+w/2,origin[1]+y+h/2]


def control(app,name):
    return wait_for(lambda:(r if (r:=app.state().get('controls',{}).get(name)) and len(r)==4 and r[2]>0 and r[3]>0 else None),'missing production control '+name)


def configure(stack,mode,err,result):
    need(os.getenv('HOME')=='/tmp/f132-home' and os.getenv('XDG_RUNTIME_DIR')=='/run/f132' and os.getenv('XDG_CURRENT_DESKTOP')=='W5-F132' and
         os.getenv('WLR_BACKENDS')=='headless' and os.getenv('WLR_HEADLESS_OUTPUTS')=='2' and not any(os.getenv(k) for k in ('DISPLAY','WAYLAND_SOCKET','WAYLAND_DISPLAY','QT_SCALE_FACTOR')),'not a private fresh dual-output environment')
    for kind in ('pid','net'):
        outer=os.getenv('F132_OUTER_'+kind.upper());need(outer and outer!=os.readlink('/proc/self/ns/'+kind),'namespace isolation missing')
    bus=dbus.SessionBus(); owner=bool(bus.name_has_owner('org.gxde.Portal')); activatable='org.gxde.Portal' in bus.list_activatable_names()
    need(not owner and not activatable,'unexpected GXDE service');result.update(gxdeOwner=owner,gxdeActivatable=activatable)
    Path('/tmp/labwc/rc.xml').write_text('<labwc_config><keyboard><keybind key="F9"><action name="MoveToOutput" output="HEADLESS-2"/></keybind><keybind key="F10"><action name="MoveToOutput" output="HEADLESS-1"/></keybind></keyboard></labwc_config>')
    lab=child(stack,[BIN+'labwc','-C','/tmp/labwc'],err,stdout=err);sock=Path('/run/f132/wayland-0')
    def ready():
        need(lab.poll() is None,'Labwc exited');return sock.exists() and stat.S_ISSOCK(sock.stat().st_mode)
    wait_for(ready,'no private Wayland socket')
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(sock)); pid,uid,_=struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    need(pid==lab.pid and uid==os.getuid() and Path(f'/proc/{pid}/exe').samefile(BIN+'labwc'),'invalid socket peer')
    os.environ['WAYLAND_DISPLAY']='wayland-0'
    scale=1 if mode=='equal' else 2
    run(BIN+'wlr-randr','--output',LEFT,'--pos','0,0','--scale','1','--output',RIGHT,'--pos','1280,0','--scale',str(scale))
    layout=screens();need(set(layout)=={LEFT,RIGHT} and layout[LEFT]['geometry']==[0,0,1280,720] and layout[RIGHT]['geometry']==[1280,0,1280//scale,720//scale] and layout[RIGHT]['dpr']==scale,'did not get requested independent outputs')
    registry=run(BIN+'wayland-info').stdout.decode();(E/'registry.txt').write_text(registry)
    interfaces={k:int(v) for k,v in re.findall(r"interface: '([^']+)',\s+version:\s*(\d+)",registry)}
    need(interfaces.get('zwlr_foreign_toplevel_manager_v1',0)>0 and interfaces.get('zwlr_virtual_pointer_manager_v1',0)>0,'missing Wayland grid/input protocol')
    result.update(layout=layout,compositorPid=pid,compositorVersion=run(BIN+'labwc','--version').stdout.decode().strip(),treeland=interfaces.get('treeland_dde_shell_manager_v1',0))
    child(stack,[BIN+'wtype','-s','55000'],err,stdout=err)
    return layout


def place(peer,output,appid):
    wait_for(lambda:run(BIN+'wlrctl','toplevel','find','app_id:'+appid,check=False).returncode==0,'window not advertised: '+appid)
    run(BIN+'wlrctl','toplevel','focus','app_id:'+appid);wait_for(lambda:active(appid),'window did not acquire setup focus')
    run(BIN+'wtype','-k','F9' if output==LEFT else 'F10')
    wait_for(lambda:peer.state().get('screen')==output,'window not on setup output')


def run_case(stack, route, mode, result):
    err=stack.enter_context((E/'session.log').open('wb')); layout=configure(stack,mode,err,result)
    pointer=Pointer(stack,err,1280+layout[RIGHT]['geometry'][2],720)
    receiver=Channel(stack,'/probe/receiver',err);place(receiver,RIGHT,TARGET)
    app=Channel(stack,'/probe/desktop',err,'--portal')
    # ExitStack unwinds this before stopping the pointer, app, receiver or compositor.
    # A device teardown/release is never a delivery observation for a failed case.
    def capture_failure(exc_type, exc, traceback):
        if exc_type is None:
            return False
        last={'buttonHeld':pointer.held, 'commands':list(pointer.sequence)}
        for name,peer in (('portal',app),('target',receiver)):
            try:
                last[name]=peer.state()
            except (AssertionError, OSError, ValueError) as read_error:
                last[name]={'observationError':str(read_error),'exit':peer.proc.poll()}
        result['beforeTeardown']=log('failure-before-cleanup',**last)
        return False
    stack.push(capture_failure)
    wait_for(lambda:(s:=app.state()).get('exposed') and s.get('visible'),'production Portal not mapped')
    listing=run(BIN+'wlrctl','toplevel','list').stdout.decode().splitlines(); others=[l.split(':',1)[0] for l in listing if not l.startswith(TARGET+':')]
    need(len(others)==1 and others[0], 'expected exactly one production toplevel in addition to the independent receiver: '+repr(listing))
    place(app,LEFT,others[0]);src_origin,src=locate(app,layout,LEFT,'portal-before');dst_origin,dst=locate(receiver,layout,RIGHT,'receiver-before')
    need(src['role']=='portal' and dst['role']=='receiver' and app.proc.pid!=receiver.proc.pid and dst['reads']==dst['drops']==0,'not independent clean participants')
    result.update(sourcePid=app.proc.pid,receiverPid=receiver.proc.pid,sourceOutput=LEFT,targetOutput=RIGHT,sourceOrigin=src_origin,targetOrigin=dst_origin,nativeListing=listing)
    # All placement and focus commands end here. Nothing beyond here can activate, restore, minimize or show the recipient on behalf of the grid.
    text='F132 '+route+' '+mode+' '+uuid4().hex[:12]+'  café';raw=text.encode();digest=hashlib.sha256(raw).hexdigest()
    pointer.click(center(src_origin,control(app,'add'))); pointer.click(center(src_origin,control(app,'entry')))
    run(BIN+'wtype',text);pointer.click(center(src_origin,control(app,'save')))
    staged=wait_for(lambda:(s if (s:=app.state()).get('selectedId') and s.get('controls',{}).get('handle') else None),'input was not saved through the real Portal UI')
    result.update(setup=staged,expectedSha256=digest,expectedBytes64=base64.b64encode(raw).decode())
    need(staged['storedSha256']==digest and staged['storedLength']==len(raw) and staged['storedMime']=='text/plain',
         'the selected production row does not contain the original UTF-8 bytes')
    selected=staged['selectedId']; handle=center(src_origin,control(app,'handle'));gate=center(src_origin,control(app,'gridGate'))
    pointer.move(handle);pointer.press();pointer.move([handle[0]+34,handle[1]])
    start=wait_for(lambda:(s if (s:=app.state()).get('dragRunning') and s.get('dragStarts')==1 else None),'real selected Portal handle did not initiate one native drag')
    result['nativeStart']=log('native-start',source=start,buttonHeld=pointer.held)
    if route=='grid':
        pointer.move(gate);pointer.move([gate[0]+4,gate[1]])
        def gate_state():
            s=app.state();result['gateObservation']=s
            return s if s.get('gridActive') and s.get('controls',{}).get('targetTile') else None
        # A drag begun on this window can have different routing from a drag re-entering it.
        # Preserve the first approach, then try a fresh native surface entry with the same held button.
        try:
            g=wait_for(gate_state,'first approach did not expose a target row',1.6)
            result['gateAdmission']='within-source'
        except AssertionError as exc:
            if str(exc)!='first approach did not expose a target row': raise
            result['firstGateApproach']=log('first-gate-approach',source=result['gateObservation'],buttonHeld=pointer.held)
            lx,ly,lw,lh=layout[LEFT]['geometry']; sw,sh=src['client']
            outside=next(([x,gate[1]] for x in (lx+1,lx+lw-2) if not src_origin[0]<=x<src_origin[0]+sw),None)
            need(outside and ly<=gate[1]<ly+lh and src_origin[1]<=gate[1]<src_origin[1]+sh,'no verified blank approach to the gate on the source output')
            pointer.move(outside);time.sleep(.12)
            pointer.move(gate);pointer.move([gate[0]-3,gate[1]])
            g=wait_for(gate_state,'no target row after both an in-window approach and native re-entry at the measured gate',3.5)
            result['gateAdmission']='after-native-reentry'
        rows=g['rows'];targets=[r for r in rows if r.get('appId')==TARGET]
        need(len(targets)==1 and targets[0].get('id') and targets[0].get('sessionKey'),'target identity missing from snapshot')
        tile=targets[0]; result['heldGrid']=log('grid-ready',row=tile,source=g,receiver=receiver.state(),buttonHeld=pointer.held)
        pointer.move(center(src_origin,g['controls']['targetTile']))
        def selected_target():
            s=app.state();result['choiceObservation']=s
            return s if not s['gridActive'] and s.get('activatedId')==tile['id'] and active(TARGET) else None
        choice=wait_for(selected_target,'native target did not become active through its original grid tile',3.5)
        result['gridSelected']=log('grid-selected',source=choice,buttonHeld=pointer.held)
    dest=[dst_origin[i]+dst['client'][i]/2 for i in (0,1)];pointer.move(dest);pointer.move([dest[0]+2,dest[1]])
    hover=wait_for(lambda:(s if (s:=receiver.state()).get('willing') and s.get('enters',0)>0 else None),'independent target did not negotiate text/plain on its output')
    need('text/plain' in hover['offeredMime'] and hover['drops']==hover['reads']==0 and pointer.held,'MIME missing or payload read before release')
    result['hover']=log('before-native-release',target=hover,point=dest,buttonHeld=True,source=app.state())
    pointer.release(); response=wait_for(lambda:(s if (s:=receiver.state()).get('drops',0)>0 else None),'no native drop after releasing on independent target')
    result['receipt']=response
    need(response['drops']==response['reads']==response['accepts']==1 and response['receivedMime']=='text/plain' and response['length']==len(raw) and response['sha256']==digest and base64.b64decode(response['bytes64'],validate=True)==raw,'wrong MIME, original bytes, or number of deliveries')
    terminal=wait_for(lambda:(s if (s:=app.state()).get('dragFinishes')==1 and not s['dragRunning'] else None),'source did not return from original drag');result['sourceTerminal']=terminal
    need(terminal['dragStarts']==1 and terminal['selectedId']==selected,'unrelated or multiple source drags')
    result.update(gestureCommands=pointer.sequence,passed=True);log('native-transfer-complete',sha256=digest,length=len(raw),route=route)
    app.end();receiver.end();pointer.op('Q');need(pointer.ch.proc.wait(3)==0,'pointer did not exit normally')


if __name__=='__main__':
    route,mode=sys.argv[1:];need(route in ('direct','grid') and mode in ('equal','mixed'),'unknown private case')
    result={'case':'F132','route':route,'scale':mode,'passed':False,'boundary':'two private native virtual outputs; not physical monitors, GXDE compositor/DTK previews or proof of anything about Todo'}
    try:
        with ExitStack() as stack:run_case(stack,route,mode,result)
    except Exception as e:
        result.update(passed=False,error=str(e));raise
    finally:
        (E/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print('F132',route,mode,'passed' if result['passed'] else result.get('error','failed'),flush=True)
