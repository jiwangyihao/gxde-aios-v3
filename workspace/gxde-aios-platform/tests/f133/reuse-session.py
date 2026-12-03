#!/usr/bin/python3
"""Run owned clients on stock nested KWin. The outer seat has no data device."""
import base64
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import socket
import stat
import struct
import subprocess as sp
import sys
import time
import traceback
from uuid import uuid4

import dbus
from reuse_audit import audit

E = Path('/evidence')
RUN = Path('/run/f135')
HOME = Path('/tmp/f135-home')
SIZE = (1664, 960)
PARENT = 'f133-parent'
INNER = 'f135-reuse'


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def save(name, obj):
    (E/name).write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n')


class Session:
    def __init__(self, stack, result):
        self.stack, self.r = stack, result
        self.selector = stack.enter_context(selectors.DefaultSelector())
        self.peers = {}
        self.events = (E/'events.jsonl').open('w', buffering=1)
        stack.callback(self.events.close)
        self.r['processes'], self.r['marks'] = {}, {}

    def log(self, tag, **values):
        row = dict(event=tag, monotonicNs=time.monotonic_ns(), **values)
        self.events.write(json.dumps(row, ensure_ascii=False)+'\n')
        return row

    def start(self, name, argv, env, protocol=False):
        errname = name+'-wayland.log' if protocol else name+'.stderr'
        err = self.stack.enter_context((E/errname).open('wb'))
        stdout = self.stack.enter_context((E/(name+'.stdout')).open('wb'))
        process = sp.Popen(argv, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=err, bufsize=0)
        row = self.r['processes'][name] = dict(pid=process.pid, argv=argv, stderr=errname, exit=None)
        self.peers[name] = dict(p=process, buf=b'', rows=[], stdout=stdout)
        self.selector.register(process.stdout, selectors.EVENT_READ, name)
        def stop():
            if process.poll() is None:
                process.terminate()
                try: process.wait(2)
                except sp.TimeoutExpired:
                    process.kill(); process.wait(2)
            row['exit'] = process.returncode
            (E/(name+'.exit')).write_text(str(process.returncode)+'\n')
        self.stack.callback(stop)
        self.log('start', peer=name, pid=process.pid)
        return process

    def pump(self, timeout):
        for key,_ in self.selector.select(timeout):
            peer=self.peers[key.data]; part=os.read(key.fileobj.fileno(),65536)
            if not part:
                self.selector.unregister(key.fileobj); continue
            peer['stdout'].write(part);peer['stdout'].flush();peer['buf']+=part
            while b'\n' in peer['buf']:
                line,peer['buf']=peer['buf'].split(b'\n',1)
                if key.data not in ('parent','source','target') or not line.strip(): continue
                row=json.loads(line);peer['rows'].append(row);self.log('observation',peer=key.data,row=row)
                need(row.get('e')!='error',f'{key.data} reported {row}')

    def until(self, sample, reason, seconds=4, require=()):
        deadline=time.monotonic()+seconds
        while True:
            self.pump(0)
            val=sample()
            if val: return val
            for name in require:
                need(self.peers[name]['p'].poll() is None, f'{name} exited before {reason}')
            need(time.monotonic()<deadline,reason)
            self.pump(.025)

    def send(self, name, command):
        p=self.peers[name]['p'];need(p.poll() is None,name+' exited')
        p.stdin.write(command);p.stdin.flush()

    def observe(self,name,predicate,after=0,timeout=4):
        rows=self.peers[name]['rows']
        return self.until(lambda: next((r for r in rows[after:] if predicate(r)),None),
                          name+' expected observation not received',timeout,(name,))

    def ask(self,name,command,event):
        first=len(self.peers[name]['rows']);self.send(name,command)
        return self.observe(name,lambda r:r.get('e')==event,first,2)

    def state(self):return self.ask('source',b'p','state')
    def target(self):return self.ask('target',b's','summary')

    def input(self, op, ident, point=None):
        args=[op,str(ident)]
        if point is not None:
            x,y=map(round,point);need(0<=x<SIZE[0] and 0<=y<SIZE[1],'outside private output');args.extend((str(x),str(y)))
        first=len(self.peers['parent']['rows']);self.send('parent',(' '.join(args)+'\n').encode())
        ack=self.observe('parent',lambda r:r.get('e')=='ack' and r.get('op')==op and r.get('id')==ident,first)
        self.log('touch-input',op=op,contact=ident,point=point,ack=ack)

    def mark(self,name):
        self.r['marks'][name]={s:(E/(s+'-wayland.log')).stat().st_size for s in ('source','target')}
        self.log('mark',name=name,offsets=self.r['marks'][name]);return self.r['marks'][name]

    def checkpoint(self,name):
        value={'source':self.state(),'target':self.target()}
        self.r[name]=self.log('checkpoint',name=name,**value)
        return value

    def fresh(self,predicate,reason,timeout=3):
        def sample():
            state=self.state();return state if predicate(state) else None
        return self.until(sample,reason,timeout,('source','kwin','parent'))


def peer_socket(s,name,component):
    path=RUN/name;p=s.peers[component]['p']
    s.until(lambda:path.is_socket(),name+' private socket was not created',8,(component,))
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(2);c.connect(str(path));pid,uid,gid=struct.unpack('3i',c.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    need(pid==p.pid and uid==os.getuid() and Path(f'/proc/{pid}/exe').samefile(p.args[0]),'unexpected private socket peer: '+name)
    return dict(path=str(path),pid=pid,uid=uid,gid=gid)


def isolation():
    need(Path.home()==HOME and os.getenv('XDG_RUNTIME_DIR')==str(RUN) and os.getenv('DSH_HOME')==str(HOME/'dsh'),'not the F133 sandbox')
    need(not any(os.getenv(k) for k in ('DISPLAY','WAYLAND_DISPLAY','WAYLAND_SOCKET','DBUS_SESSION_BUS_ADDRESS','DBUS_SYSTEM_BUS_ADDRESS')),'inherited desktop socket')
    ns={}
    for typ,var in [('pid','F135_OUTER_PID'),('net','F135_OUTER_NET'),('mnt','F133_OUTER_MNT'),('ipc','F133_OUTER_IPC')]:
        inner=os.readlink('/proc/self/ns/'+typ);outer=os.environ[var];need(outer.startswith(typ+':[') and inner!=outer,'missing '+typ+' isolation');ns[typ]=[outer,inner]
    need(all(not Path(p).exists() for p in ('/dev/input','/dev/uinput','/dev/dri','/run/user','/run/dbus/system_bus_socket')),'host device or bus visible')
    mounts=Path('/proc/self/mountinfo').read_text();(E/'mountinfo').write_text(mounts)
    for part in ('/kwin','/wlr'):
        need(any(line.split()[4]==part and 'ro' in line.split()[5].split(',') for line in mounts.splitlines()),'writable runtime '+part)
    return dict(namespaces=ns,hostDesktop=False,hostInput=False,runtimeReadOnly=True)


def geometry(s,bus,pids):
    # Only place the two owned fixture windows, once, before any input. Measure
    # the resulting client geometries rather than assuming placement succeeded.
    positions={str(pids['source']):[48,40], str(pids['target']):[1210,285]}
    src=HOME/'f133_geometry.js'; src.write_text('const positions='+json.dumps(positions)+';\n'+'''const rows = [];
for (const w of workspace.windowList()) {
    const pos = positions[String(w.pid)];
    if (!pos) continue;
    const frame = w.frameGeometry, before = w.clientGeometry;
    const old = [before.x,before.y,before.width,before.height];
    w.frameGeometry = {x:pos[0],y:pos[1],width:frame.width,height:frame.height};
    const r = w.clientGeometry;
    rows.push({pid:w.pid,title:w.caption,app:String(w.resourceClass),before:old,rect:[r.x,r.y,r.width,r.height]});
}
console.warn("F133-GEOMETRY " + JSON.stringify(rows));
''')
    m=dbus.Interface(bus.get_object('org.kde.KWin','/Scripting'),'org.kde.kwin.Scripting')
    ident=int(m.loadScript(str(src),timeout=3));need(ident>=0,'geometry observer not loaded')
    dbus.Interface(bus.get_object('org.kde.KWin',f'/Scripting/Script{ident}'),'org.kde.kwin.Script').run(timeout=4)
    def latest():
        for line in reversed((E/'kwin.stderr').read_text(errors='replace').splitlines()):
            if 'F133-GEOMETRY ' in line: return json.loads(line.split('F133-GEOMETRY ',1)[1])
    rows=s.until(latest,'no actual KWin window geometry',4,('kwin',));s.r['kwinWindows']=rows
    out={}
    for name,pid in pids.items():
        candidates=[row for row in rows if row.get('pid')==pid];need(len(candidates)==1,'window identity not unique: '+name)
        rect=candidates[0]['rect'];need(len(rect)==4 and all(isinstance(x,(int,float)) for x in rect) and min(rect[2:])>0,'invalid KWin client rect');out[name]=rect
    return out


def scenario(s):
    result=s.r;result['isolation']=isolation();os.umask(0o077)
    for loc in (HOME,RUN,HOME/'empty',HOME/'config',HOME/'cache',HOME/'data',HOME/'state',HOME/'dsh'):
        loc.mkdir(mode=0o700,exist_ok=True,parents=True)
    # Initial placement is assigned by KWin before any contact. Require measured geometry.
    (HOME/'config/kwinrc').write_text('[Compositing]\nBackend=QPainter\n[Windows]\nFocusPolicy=ClickToFocus\nWindowPlacement=Smart\n[Effect-overview]\nBorderActivate=9\n')
    config=RUN/'bus.conf'; config.write_text('<busconfig><type>session</type><listen>unix:path=/run/f135/bus</listen><auth>EXTERNAL</auth><policy context="default"><allow user="*"/><allow own="*"/><allow send_destination="*"/><allow receive_sender="*"/></policy></busconfig>')
    save('dbus-config.json',{'text':config.read_text()});env=dict(os.environ);s.start('dbus',['/usr/bin/dbus-daemon','--nofork','--nopidfile','--config-file='+str(config)],env)
    result['busSocket']=peer_socket(s,'bus','dbus');env['DBUS_SESSION_BUS_ADDRESS']='unix:path='+str(RUN/'bus');arch=os.environ['F133_ARCH']
    parent=s.start('parent',['/w5/parent'],dict(env,LD_LIBRARY_PATH='/wlr/usr/lib/'+arch,WLR_BACKENDS='headless',WLR_RENDERER='pixman'))
    s.observe('parent',lambda r:r.get('e')=='listening')
    kwenv=dict(env,LD_LIBRARY_PATH='/kwin/usr/lib/'+arch,QT_PLUGIN_PATH='/kwin/usr/lib/'+arch+'/qt6/plugins',XDG_DATA_DIRS='/kwin/usr/share:/usr/share',KWIN_COMPOSE='Q',LIBGL_ALWAYS_SOFTWARE='1',QT_LOGGING_RULES='js.warning=true;kwin_scripting.warning=true',XDG_SESSION_TYPE='wayland')
    kwin=s.start('kwin',['/kwin/usr/bin/kwin_wayland','--wayland-display',PARENT,'--socket',INNER,'--width',str(SIZE[0]),'--height',str(SIZE[1]),'--no-global-shortcuts','--no-lockscreen','--no-kactivities'],kwenv)
    result['innerSocket']=peer_socket(s,INNER,'kwin');out=s.observe('parent',lambda r:r.get('e')=='ready',timeout=8);result['parentOutput']=out
    need((out['width'],out['height'])==SIZE and out['pid']==kwin.pid,'KWin is not the sole mapped host output')
    bus=dbus.bus.BusConnection(env['DBUS_SESSION_BUS_ADDRESS']);db=bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus');bi=dbus.Interface(db,'org.freedesktop.DBus')
    s.until(lambda:bool(bi.NameHasOwner('org.kde.KWin')), 'KWin has no private bus owner',4,('kwin',));need(int(bi.GetConnectionUnixProcessID('org.kde.KWin'))==kwin.pid,'incorrect KWin owner')
    runid=uuid4().hex[:12];a=('F133 A '+runid+' · 取消这份').encode();b=('F133 B '+runid+' · 唯一收件 café').encode()
    expected={'A':a,'B':b};result['samples']={k:dict(utf8=v.decode(),length=len(v),sha256=hashlib.sha256(v).hexdigest()) for k,v in expected.items()}
    ce=dict(env,WAYLAND_DISPLAY=INNER,QT_QPA_PLATFORM='wayland',QT_WAYLAND_DISABLE_WINDOWDECORATION='1',QT_WAYLAND_SHELL_INTEGRATION='xdg-shell',WAYLAND_DEBUG='client',XDG_SESSION_TYPE='wayland')
    target=s.start('target',['/w5/sink','observe-touch'],ce,True);tr=s.observe('target',lambda r:r.get('e')=='ready');need('F133_SAMPLE_A' not in ce and 'F133_SAMPLE_B' not in ce,'samples disclosed to receiver')
    source=s.start('source',['/w5/source','reuse'],dict(ce,F133_SAMPLE_A=a.decode(),F133_SAMPLE_B=b.decode()),True);sr=s.observe('source',lambda r:r.get('e')=='ready',timeout=9)
    need(sr['pid']==source.pid and source.pid!=target.pid and sr['qpa']=='wayland' and sr['a']!=sr['b'] and sr['hashA']==result['samples']['A']['sha256'] and sr['hashB']==result['samples']['B']['sha256'],'unattributed source rows');result['ready']={'source':sr,'target':tr}
    rect=geometry(s,bus,{'source':source.pid,'target':target.pid});result['geometry']=rect
    sx,sy,sw,sh=rect['source'];tx,ty,tw,th=rect['target'];need((sw,sh)==(sr['width'],sr['height']) and (tw,th)==(tr['width'],tr['height']),'client and compositor sizes disagree')
    dest=[tx+tw/2,ty+th/2];need(not(sx<=dest[0]<sx+sw and sy<=dest[1]<sy+sh),'target drop point is covered by the source')
    def point(state,key):
        x,y=state[key];need(0<=x<sw and 0<=y<sh,'missing visible handle/tile '+key);return [sx+x,sy+y]
    def tap(k,ident):
        st=s.state();pos=point(st,'tap'+k);offset=len(s.peers['source']['rows']);s.input('D',ident,pos)
        s.observe('source',lambda r:r.get('e')=='touch' and r['phase']=='down' and r['touchscreen'] and r['spontaneous'],offset)
        s.input('U',ident);return s.fresh(lambda r:r['currentId']==st[k.lower()],k+' not selected by independent touch')
    def start(k,ident):
        st=s.state();x,y=point(st,'handle'+k);offset=len(s.peers['source']['rows']);s.input('D',ident,[x,y]);s.observe('source',lambda r:r.get('e')=='touch' and r['phase']=='down' and r['spontaneous'] and r['touchscreen'],offset)
        for delta in (6,24,50):
            s.input('M',ident,[x+delta,y]);s.pump(.04)
        signal=s.observe('source',lambda r:r.get('e')=='begin' and r['id']==st[k.lower()],offset)
        need(signal['dragging'] and signal['currentId']==st[k.lower()],k+' did not start from its selected handle')
        trace=E/'source-wayland.log';mark=result['marks']['before'+k]['source']
        def admitted():
            with trace.open('rb') as f:
                f.seek(mark); records=f.read().splitlines()
            request=None
            for line in records:
                start=re.search(rb'->\s+(wl_data_device[#@]\d+)\.start_drag\(wl_data_source[#@]\d+, (wl_surface[#@]\d+), [^,]+, (\d+)\)',line)
                if start: request=(start,line)
                elif request is not None:
                    match,raw=request
                    if re.search(rb'\s'+re.escape(match[1])+rb'\.enter\(\d+, '+re.escape(match[2])+rb',',line):
                        return {'start':raw.decode(),'originEnter':line.decode(),'serial':int(match[3])}
        result[k+'NativeAdmission']=s.until(admitted,k+' start_drag was not admitted on the original surface',3,('kwin','source'))
        at=len(s.peers['target']['rows']);s.input('M',ident,dest)
        # Some compositors defer focus over a newly hit target until another motion.
        s.input('M',ident,[dest[0]+2,dest[1]]);hov=s.observe('target',lambda r:r.get('e')=='hover' and r.get('willing') and r.get('offered')=='text/plain',at)
        need(hov['reads']==0,k+' payload read during hover');result[k+'Start']={'begin':signal,'hover':hov,'contact':ident}
    result['selectedA']=tap('A',6);s.mark('beforeA');start('A',7)
    ac=s.checkpoint('heldA');need(ac['source']['startsA']==1 and ac['source']['draggingA'] and ac['target']['enters']==1 and ac['target']['reads']==ac['target']['drops']==0,'A was not the sole original drag')
    before_cancel=len(s.peers['source']['rows'])
    s.mark('beforeCancel');s.input('C',7)
    # Touch cancellation can have an empty point list; the wire audit binds it
    # to the sole contact. Do not depend on its ordering against dragFinished.
    result['qtCancelBeforeNewContact']=s.observe('source',lambda r: r.get('e')=='touch'
        and r['phase']=='cancel' and r['touchscreen'] and r['spontaneous'],before_cancel)
    result['aReturnedBeforeNewContact']=s.fresh(lambda r:r['returnsA']==r['finishesA']==1
        and r['draggingA'] is False and not r['activeA'] and r['startsB']==0,
        'A drag did not end and return before any next contact')
    cancelled=s.checkpoint('cancelledA');need(cancelled['target']['drops']==cancelled['target']['reads']==cancelled['target']['accepts']==0 and cancelled['source']['keptA'] and cancelled['source']['keptB'],'A caused delivery or lost a row')
    s.mark('beforeB');result['selectedB']=tap('B',21);need(result['selectedB']['startsB']==0,'selecting B already started a drag');start('B',22)
    bh=s.checkpoint('heldB');need(bh['source']['startsA']==bh['source']['startsB']==1 and bh['source']['returnsA']==1 and bh['source']['draggingB'] and bh['target']['reads']==bh['target']['drops']==0,'B not held without early transfer')
    s.mark('beforeUp');s.input('U',22);got=s.observe('target',lambda r:r.get('e')=='drop');result['receipt']=got
    actual=base64.b64decode(got['bytes64'],validate=True);need(got['eof'] and got['mime']=='text/plain' and actual==b and actual!=a and got['sha256']==hashlib.sha256(actual).hexdigest() and got['length']==len(actual),'receiver did not read exactly B to EOF')
    result['bReturn']=s.fresh(lambda r:r['returnsB']==1 and not r['activeB'],'B drag did not return');end=s.checkpoint('afterReleaseB');need(end['target']['reads']==end['target']['drops']==end['target']['accepts']==1,'not exactly one independent delivery')
    s.send('source',b'q');target.stdin.close();s.until(lambda:source.poll() is not None and target.poll() is not None,'clients did not close normally',5);need(source.returncode==target.returncode==0,'client close failure');s.mark('afterB')
    report=audit(E,result['marks']);save('wire-audit.json',report);result['wireFacts']=report['facts'];need(report['passed'],'wire evidence incomplete: '+str(report.get('errors')))
    s.ask('parent',b'Q\n','ack')
    kwin.terminate()  # After both clients have exited and their final protocol traces are closed.
    s.until(lambda:kwin.poll() is not None and parent.poll() is not None,'nested compositor shutdown failed',5)
    need(parent.returncode==0,'parent did not close after the verified KWin peer')
    result['passed']=True


if __name__=='__main__':
    result={'feature':'F133','case':'stock-KWin-virtual-touch-cancel-reuse','passed':False,'scope':'Virtual touch, stock nested KWin; no physical digitizer or GXDE desktop. Qt cleanup and recipient EOF are independent observations.'}
    try:
        with ExitStack() as stack:
            session=Session(stack,result)
            try:scenario(session)
            except Exception:
                for name,read in [('source',session.state),('target',session.target)]:
                    if name in session.peers and session.peers[name]['p'].poll() is None:
                        try:result.setdefault('beforeCleanup',{})[name]=read()
                        except Exception as e:result.setdefault('beforeCleanup',{})[name]={'error':str(e)}
                raise
    except Exception as e:
        result['error']=str(e);traceback.print_exc()
    result['exitCode']=0 if result['passed'] else 1
    save('result.json',result);sys.exit(result['exitCode'])
