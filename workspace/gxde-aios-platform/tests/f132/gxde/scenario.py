#!/usr/bin/python3
"""A single held pointer gesture on the nested compositor. Never select a host display."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import subprocess
import sys
import time

import dbus

E = Path('/evidence')
SERVICE = 'org.gxde.Portal'
OBJECT = '/org/gxde/Portal'
PEERS = {'source': ('F132 cross source', 'org.gxde.F132.CrossSource', 'WL-1'),
         'target': ('F132 cross receiver', 'org.gxde.F132.CrossReceiver', 'WL-2')}


def require(value, reason):
    if not value:
        raise RuntimeError(reason)
    return value


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def trace_marks():
    marks = {}
    for role in ('source','target','pointer'):
        with (E/(role+'.wire')).open('rb',buffering=0) as trace:
            fd = trace.fileno(); end = os.fstat(fd).st_size
            require(end > 0, role+': empty native trace at gesture boundary')
            if os.pread(fd,1,end-1) != b'\n':
                start = max(0,end-131072)
                last = os.pread(fd,end-start,start).rfind(b'\n')
                require(last >= 0, role+': no complete native event at boundary')
                end = start+last+1
            marks[role] = end
    return marks


def contains(rect, pt):
    return all(rect[axis] <= n < rect[axis] + rect[extent]
               for axis,extent,n in zip(('x','y'),('width','height'),pt))


def center(rect):
    return [rect['x'] + rect['width']//2, rect['y'] + rect['height']//2]


class Peer:
    def __init__(self, name, args, env):
        self.name = name
        self.wire = (E/(name+'.wire')).open('wb', buffering=0)
        self.stdout = (E/(name+'.stdout')).open('wb', buffering=0)
        self.p = subprocess.Popen(['/probe/'+name,*args], env=env, cwd='/tmp', bufsize=0,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.wire)
        self.buf = b''
        self.last = None

    def line(self, seconds=4):
        end = time.monotonic()+seconds
        while b'\n' not in self.buf:
            require(len(self.buf)<65536, self.name+': oversized frame')
            left = end-time.monotonic()
            require(left>0 and select.select([self.p.stdout],[],[],left)[0], self.name+': response timeout')
            piece = os.read(self.p.stdout.fileno(),65536)
            require(piece, f'{self.name}: EOF (exit {self.p.poll()})')
            self.stdout.write(piece)
            self.buf += piece
        data,self.buf = self.buf.split(b'\n',1)
        row = json.loads(data)
        require(isinstance(row,dict) and row.get('ok') is not False, self.name+': unsuccessful reply: '+repr(row))
        self.last = row
        return row

    def call(self, command):
        self.p.stdin.write(command.encode() + (b'\n' if self.name=='pointer' else b''))
        self.p.stdin.flush()
        return self.line()

    def close(self, normal):
        try:
            if normal and self.p.poll() is None:
                self.call('Q' if self.name=='pointer' else 'q')
            self.p.stdin.close()
            try:
                return self.p.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self.p.terminate()
                try:return self.p.wait(timeout=1)
                except subprocess.TimeoutExpired:self.p.kill();return self.p.wait(timeout=2)
        finally:
            self.wire.close(); self.stdout.close(); self.p.stdout.close()


class Run:
    def __init__(self, mode):
        self.result = {'mode':mode,'passed':False,'stage':'admission','stages':{},'exits':{},'positions':{},'participants':{}}
        self.clients = {}
        self.native = json.loads((E/'native-ready.json').read_bytes())
        self.log = (E/'transactions.jsonl').open('w',encoding='utf-8',buffering=1)
        self.text = 'F132 — 跨输出原件 '+secrets.token_hex(32)+'\nsecond line: '+mode+'\n'
        self.payload = self.text.encode()
        self.result['inputs'] = {'mime':'text/plain','bytes64':base64.b64encode(self.payload).decode(),
                                 'bytes':len(self.payload),'sha256':sha(self.payload)}

    def event(self, event, **kw):
        self.log.write(json.dumps({'ns':time.monotonic_ns(),'event':event,**kw}, ensure_ascii=False)+'\n')

    def init(self):
        require(self.result['mode'] in ('equal','mixed') and os.getcwd()=='/tmp' and
                os.environ.get('HOME')=='/tmp/f132-home' and os.environ.get('XDG_RUNTIME_DIR')=='/run/f132' and
                os.environ.get('WAYLAND_DISPLAY')=='wayland-0' and not os.environ.get('WAYLAND_SOCKET') and
                not os.environ.get('DISPLAY') and os.environ.get('DBUS_SESSION_BUS_ADDRESS')=='unix:path=/run/f132/bus',
                'not the private F132 display and bus')
        for kind in ('pid','mnt','net'):
            outer=os.environ.get('F132_OUTER_'+kind.upper());require(outer and outer!=os.readlink('/proc/self/ns/'+kind),'missing namespace isolation: '+kind)
        self.bus=dbus.SessionBus(private=True)
        self.api=dbus.Interface(self.bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus',introspect=False),'org.freedesktop.DBus')
        self.owner=str(self.api.GetNameOwner(SERVICE,timeout=2)); require(self.owner==self.native['owner'],'compositor owner disagrees with supervisor')
        pid=int(self.api.GetConnectionUnixProcessID(self.owner,timeout=2));require(pid==self.native['compositorPid'] and
              os.path.samefile(f'/proc/{pid}/exe','/gx/usr/bin/gxde-wlcom') and int(self.api.GetConnectionUnixUser(self.owner,timeout=2))==os.getuid(), 'foreign compositor owner')
        self.portal=dbus.Interface(self.bus.get_object(self.owner,OBJECT,introspect=False),SERVICE)
        self.screens={s['name']:s for s in self.native['outputs']}
        require(set(self.screens)=={'WL-1','WL-2'} and len(self.native['outputs'])==2,'two actual GXDE outputs required')
        self.left,self.right=(self.screens[n] for n in ('WL-1','WL-2'))
        require(self.left['x']==self.left['y']==self.right['y']==0 and self.right['x']==self.left['width'] and
                self.left['scale']==1 and self.right['scale']==(2 if self.result['mode']=='mixed' else 1) and
                all(s['width']>0 and s['height']>0 and abs(s['width']*s['scale']-s['pixelWidth'])<=1 and
                    abs(s['height']*s['scale']-s['pixelHeight'])<=1 for s in self.screens.values()),'actual output geometry/scale mismatch')
        self.w=self.right['x']+self.right['width'];self.h=max(self.left['height'],self.right['height'])
        self.result.update(owner=self.owner,compositorPid=pid,outputs=self.native['outputs'],controllerPid=os.getpid(),
                           beginRect=[self.right['x']+8,self.right['y']+8,120,56])
        self.result['initialNative']={'windows':self.rows('ListWindows'),'layout':self.rows('GetLayout')}
        require(not any(self.result['initialNative'].values()),'private compositor not empty before its owned participants')

    def rows(self, method):
        require(method in ('ListWindows','GetLayout'),'controller may only read native state')
        return [{'uuid':str(row[0]),'title':str(row[1]),'appId':str(row[2]),**dict(zip(('x','y','width','height'),map(int,row[3:])))}
                for row in getattr(self.portal,method)(timeout=2)]

    def launch(self, name):
        env={**os.environ,'WAYLAND_DEBUG':'client'};env.pop('F132_TEXT',None)
        if name=='source':env['F132_TEXT']=self.text
        args=[PEERS[name][2]] if name in PEERS else []
        peer=Peer(name,args,env);self.clients[name]=peer
        row=peer.line(8);require(row['e']=='ready' and row['pid']==peer.p.pid,name+': identity mismatch at launch')
        if name=='pointer':require(not row['held'] and not peer.call('S')['held'],'private pointer not idle')
        require(os.path.samefile(f'/proc/{peer.p.pid}/exe','/probe/'+name),name+': different binary')
        self.result['participants'][name]={'pid':peer.p.pid,'exe':os.readlink(f'/proc/{peer.p.pid}/exe'),'ready':row}

    def state(self):
        require(str(self.api.GetNameOwner(SERVICE,timeout=2))==self.owner,'Portal owner changed')
        v={key:p.call('S' if key=='pointer' else 's') for key,p in self.clients.items()}
        require(all(st['pid']==self.clients[key].p.pid for key,st in v.items()),'observation from a different participant')
        v.update(windows=self.rows('ListWindows'),layout=self.rows('GetLayout'),ns=time.monotonic_ns());return v

    def until(self,name,fn,seconds=4):
        self.result['stage']=name;end=time.monotonic()+seconds
        while True:
            st=self.state();self.result['lastObservation']=st
            if fn(st):self.event('observation',stage=name,nsObserved=st['ns']);return st
            require(time.monotonic()<end,name+': state did not settle');time.sleep(.025)

    def point(self,xy):
        require(any(contains(r,xy) for r in self.screens.values()),'pointer outside both owned outputs')
        return self.pointer('M '+' '.join(map(str,(*xy,self.w,self.h))))

    def pointer(self,cmd):
        self.event('pointer-command',command=cmd);r=self.clients['pointer'].call(cmd)
        require(r.get('op')==cmd[0],'pointer command/reply mismatch');self.event('pointer-reply',command=cmd,state=r);return r

    @staticmethod
    def unread(peer):
        return peer['drops']==peer['reads']==peer['accepts']==0 and not peer.get('bytes64') and not peer.get('receivedMime') and not peer.get('eof') and not peer.get('error')

    @staticmethod
    def held(st):
        return st['pointer']['held'] and st['source']['presses']==st['source']['starts']==1 and st['source']['dragging'] and st['source']['finishes']==0

    def observe(self,kind,st):
        self.result['stages'][kind]=st;self.event('stage',stage=kind);save(E/'scenario.json',self.result)

    @staticmethod
    def clear_point(area, obstacles):
        # Pick the centre of the largest clear cell, not an edge pixel. All coordinates
        # are actual global logical rectangles from this compositor instance.
        axes=[]
        for axis,extent in (('x','width'),('y','height')):
            lo,hi=area[axis],area[axis]+area[extent]
            cuts=sorted({lo,hi}|{edge for r in obstacles for edge in (r[axis],r[axis]+r[extent]) if lo<edge<hi})
            axes.append([(a,b) for a,b in zip(cuts,cuts[1:]) if b-a>=6])
        cells=[]
        for x1,x2 in axes[0]:
            for y1,y2 in axes[1]:
                pt=[(x1+x2)//2,(y1+y2)//2]
                if not any(contains(r,pt) for r in obstacles):cells.append(((x2-x1)*(y2-y1),pt))
        return max(cells)[1] if cells else None

    def launch_all(self):
        self.launch('consumer');ready=self.clients['consumer'].last;self.result['caller']=ready['caller']
        require(ready['owner']==self.owner and self.result['caller']!=self.owner and
                int(self.api.GetConnectionUnixProcessID(ready['caller'],timeout=2))==self.clients['consumer'].p.pid,'consumer owner binding mismatch')
        self.launch('pointer')
        for name in ('target','source'):
            # Before the gesture, set the seat output for natural window placement.
            self.point(center(self.screens[PEERS[name][2]]))
            self.launch(name);title,app,out=PEERS[name]
            def mapped(st):
                return st[name].get('output')==out and any((r['title'],r['appId'])==(title,app) and contains(self.screens[out],center(r)) for r in st['windows'])
            st=self.until(name+'-mapped',mapped);r=[r for r in st['windows'] if (r['title'],r['appId'])==(title,app)];require(len(r)==1 and r[0]['uuid'],name+': ambiguous native window')
            self.result[name+'Uuid']=r[0]['uuid'];self.result[name+'Pid']=self.clients[name].p.pid
            if name=='target':
                self.clients['consumer'].call('g')
                alternate_title='F132 other choice';alternate_app='org.gxde.F132.CrossChooser'
                def second_choice(st):
                    rows=[row for row in st['windows'] if (row['appId'],row['title'])==(alternate_app,alternate_title)]
                    return st['consumer']['alternateMapped'] and len(rows)==1 and contains(self.right,center(rows[0]))
                live=self.until('second-grid-candidate',second_choice)
                self.result['alternateUuid']=next(row['uuid'] for row in live['windows'] if row['title']==alternate_title and row['appId']==alternate_app)
        st=self.state();s=st['source'];require(s['originalMime']=='text/plain' and base64.b64decode(s['originalBytes64'],validate=True)==self.payload and s['originalSha256']==sha(self.payload),'source did not originate expected data')
        require(s['output']=='WL-1' and st['target']['output']=='WL-2' and {r['uuid'] for r in st['windows']}=={self.result[k] for k in ('sourceUuid','targetUuid','alternateUuid')} and not st['layout'],'foreign or misplaced window before press')
        geo=next(r for r in st['windows'] if r['uuid']==self.result['sourceUuid']);p=center(geo);other=[p[0]+min(64,geo['width']//4),p[1]]
        require(other[0]-p[0]>=24 and contains(geo,other) and contains(self.left,p) and contains(self.left,other),'not an owned source drag path')
        self.result['positions'].update(press=p,drag=other);self.point(p);st=self.state();require(not st['pointer']['held'] and st['source']['presses']==st['source']['starts']==0 and self.unread(st['target']) and not st['target']['enters'],'input not idle before press');self.observe('beforePress',st)
        self.result['pressMarks']=trace_marks();save(E/'scenario.json',self.result)
        self.pointer('D');self.until('pressed',lambda v:v['pointer']['held'] and v['source']['presses']==1 and v['source']['starts']==0)
        self.point(other);st=self.until('source-held',lambda v:self.held(v) and v['consumer']['starts']==1)
        require(st['consumer']['ends']==st['consumer']['drops']==0 and not st['layout'] and self.unread(st['target']) and not st['target']['enters'],'premature target or Portal activity');self.observe('sourceHeld',st)

    def select_and_release(self):
        # GXDE builds its overview for input_current_output(seat) at BeginPortal.
        # Cross while still held without visiting the receiver's real window.
        windows=self.rows('ListWindows');target_rect=next(r for r in windows if r['uuid']==self.result['targetUuid'])
        transit=self.clear_point(self.right,windows)
        require(transit is not None,'no neutral route onto the destination output')
        self.result['positions']['transit']=transit;self.point(transit);st=self.state()
        require(self.held(st) and self.unread(st['target']) and not st['target']['enters'] and not st['layout'],'direct window entry before native grid admission')
        self.observe('atDestination',st)
        self.result['stage']='begin-portal';reply=self.clients['consumer'].call('b');self.event('consumer-begin',reply=reply)
        require(reply['called'] and reply['granted'], 'production BeginPortal refused: '+str(reply.get('reason')))
        target=self.result['targetUuid']; previous=None; stable_since=0
        def layout(st):
            nonlocal previous,stable_since
            require(self.held(st) and self.unread(st['target']) and not st['target']['enters'],'gesture lost or receiver entered before grid selection')
            signature=sorted((r['uuid'],r['x'],r['y'],r['width'],r['height']) for r in st['layout'])
            if signature!=previous:previous=signature;stable_since=time.monotonic()
            return time.monotonic()-stable_since>=.20 and st['consumer']['granted'] and {self.result['alternateUuid'],target}<={r['uuid'] for r in st['layout']}
        granted=self.until('native-grid',layout);self.result['layout']=granted['layout'];self.result['stages']['granted']=granted
        require(all(r['uuid'] in (target,self.result['alternateUuid'],self.result['sourceUuid']) for r in granted['layout']),'unowned native grid member')
        tiles=[r for r in granted['layout'] if r['uuid']==target];require(len(tiles)==1 and tiles[0]['title']==PEERS['target'][0],'ambiguous target thumbnail')
        tile=tiles[0];reserved=dict(zip(('x','y','width','height'),self.result['beginRect']))
        point=self.clear_point(tile,[target_rect,reserved]+[r for r in granted['layout'] if r['uuid']!=target])
        require(point is not None and contains(self.right,point),'target tile has no genuine cross-output selection point outside its ordinary window')
        self.result['selectedOutsideOrdinaryTarget']=True
        self.result['positions']['selection']=point;self.point(point)
        def entered(st):
            require(self.held(st) and self.unread(st['target']) and st['consumer']['granted'],'original gesture ended before selection')
            return st['target']['enters']>0 and st['target']['willing'] and 'text/plain' in st['target']['offered']
        self.until('grid-selection',entered)
        # A missing compositor frame must not preempt the original button-up.
        # Capture both outputs during the same held interval; report visual
        # failures separately, after collecting the receiver and source terminals.
        captures = {}; children = {}; deadline = time.monotonic()+3
        try:
            for output in ('WL-1','WL-2'):
                png = E/('held-'+output+'.png')
                with (E/('capture-'+output+'.wire')).open('wb') as err:
                    children[output] = subprocess.Popen(['/lab/usr/bin/grim','-o',output,str(png)],
                        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=err)
            for output,child in children.items():
                timed_out = False
                try: code = child.wait(timeout=max(0,deadline-time.monotonic()))
                except subprocess.TimeoutExpired:
                    timed_out = True; child.kill(); code = child.wait()
                png = E/('held-'+output+'.png')
                captures[output] = {'exit':code,'timedOut':timed_out,'png':png.name if code==0 and png.is_file() else None}
        finally:
            for child in children.values():
                if child.poll() is None: child.kill();child.wait()
        self.result['heldCaptures'] = captures
        selected=self.state();require(entered(selected) and selected['layout']==granted['layout'] and selected['consumer']['drops']==selected['consumer']['ends']==0,'selection changed before release');self.observe('gridSelected',selected)
        self.result['releaseMarks']=trace_marks();save(E/'scenario.json',self.result)
        self.result['stage']='release';self.result['releaseCommandNs']=time.monotonic_ns();self.pointer('U')
        def complete(st):
            for c in ('source','target'):require(not st[c].get('error'),c+' reported '+str(st[c].get('error')))
            return (not st['pointer']['held'] and st['source']['finishes']==1 and not st['source']['dragging'] and st['target']['reads']==1 and st['target']['eof'] and st['consumer']['ends']==1 and st['consumer']['drops']==1 and not st['layout'])
        final=self.until('terminal',complete);self.observe('released',final);recv=final['target'];src=final['source'];cons=final['consumer']
        require(src['starts']==src['presses']==src['finishes']==1 and src['action'] in ('copy','ignore') and src['originalBytes64']==self.result['inputs']['bytes64'],'source terminal or original data not attributable')
        require(recv['drops']==recv['accepts']==recv['reads']==1 and recv['receivedMime']=='text/plain' and base64.b64decode(recv['bytes64'],validate=True)==self.payload,'receiver did not read the original MIME/bytes to EOF')
        require(cons['accepted'] and cons['droppedUuid']==target and cons['starts']==cons['ends']==cons['drops']==1,'terminal Portal target disagrees with receiving client')
        self.result['terminal']={'sourceAction':src['action'],'sourceFinishCount':src['finishes'],'acceptedUuid':cons['droppedUuid'],'enters':recv['enters'],'drops':recv['drops'],'reads':recv['reads'],'mime':recv['receivedMime'],'bytes':len(self.payload),'sha256':sha(base64.b64decode(recv['bytes64'])),'eof':recv['eof']}
        self.result['stage']='terminal-visual-evidence'
        require(all(row['png'] for row in captures.values()),'transfer completed, but a held-output screenshot was unavailable')

    def run(self):
        clean=False
        try:
            self.init();self.launch_all();self.select_and_release();clean=True
        except Exception as exc:
            self.result.update(error=str(exc),errorType=type(exc).__name__)
        finally:
            for name,peer in reversed(self.clients.items()):
                try:
                    code=peer.close(clean);self.result['exits'][name]=code
                    (E/(name+'.rc')).write_text(str(code)+'\n')
                    if clean and code!=0:self.result.setdefault('cleanupErrors',[]).append(f'{name} exited {code}')
                except Exception as exc:
                    self.result.setdefault('cleanupErrors',[]).append(f'{name}: {exc}')
            self.log.close()
        self.result['passed']=clean and not self.result.get('cleanupErrors')
        if self.result['passed']:self.result['stage']='complete'
        save(E/'scenario.json',self.result)
        print(json.dumps({k:self.result.get(k) for k in ('mode','passed','stage','error','terminal','exits')}),flush=True)
        return 0 if self.result['passed'] else 1


if __name__=='__main__':
    if len(sys.argv)!=2:sys.exit(64)
    sys.exit(Run(sys.argv[1]).run())
