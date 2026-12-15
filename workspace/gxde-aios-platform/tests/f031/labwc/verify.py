#!/usr/bin/python3
"""Private labwc and native editors are independent witnesses to the production Qt grid."""
from contextlib import ExitStack
from pathlib import Path
import json
import os
import re
import select
import socket
import stat
import struct
import subprocess as sp
import sys
import time

import dbus

E = Path('/evidence')
APP = '/probe/client'
PKG = '/pkg/usr/bin/'
ROLES = 'ABG'
IDS = {r: 'org.gxde.F031.' + r for r in ROLES}


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def wait_for(fn, reason, timeout=4):
    end = time.monotonic() + timeout
    while True:
        value = fn()
        if value:
            return value
        require(time.monotonic() < end, reason)
        time.sleep(.025)


def record(event, **fields):
    row = dict(event=event, ms=time.monotonic_ns()//1_000_000, **fields)
    with (E/'events.jsonl').open('a') as f:
        f.write(json.dumps(row, ensure_ascii=False)+'\n')
    return row


def run(*args, check=True):
    return sp.run(list(map(str,args)), stdout=sp.PIPE, stderr=sp.PIPE, text=True, timeout=4, check=check)


def own(stack, args, **kwargs):
    p = sp.Popen(args, **kwargs)
    def stop():
        if p.poll() is None:
            p.terminate()
            try: p.wait(1.5)
            except sp.TimeoutExpired:
                p.kill(); p.wait(1.5)
                raise
    stack.callback(stop)
    return p


def attest():
    require(os.environ.get('HOME')=='/tmp/f031-home' and os.environ.get('XDG_RUNTIME_DIR')=='/run/f031' and
            os.environ.get('QT_QPA_PLATFORM')=='wayland' and os.environ.get('WLR_BACKENDS')=='headless' and
            os.environ.get('XDG_CURRENT_DESKTOP')=='W5-F031' and not (os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY') or os.getenv('WAYLAND_SOCKET')),
            'not a fresh private compositor invocation')
    for kind in ('pid','net'):
        outer=os.environ.get('F031_OUTER_'+kind.upper()); require(outer and outer != os.readlink('/proc/self/ns/'+kind), 'host namespace')
    bus=dbus.SessionBus(); require(not bus.name_has_owner('org.gxde.Portal') and 'org.gxde.Portal' not in bus.list_activatable_names(), 'foreign compositor portal service')


class Peer:
    def __init__(self,stack,log,role):
        self.role=role
        self.p=own(stack,[APP,role],stdin=sp.PIPE,stdout=sp.PIPE,stderr=log,bufsize=0)
        self.buf=b'';self.rows=[]
        os.set_blocking(self.p.stdout.fileno(),False)
        self.ready=self.response('ready',0,6)
        require(self.ready['qpa']=='wayland' and self.ready['pid']==self.p.pid and Path(f'/proc/{self.p.pid}/exe').samefile(APP), 'wrong native client')

    def drain(self):
        while True:
            try: part=os.read(self.p.stdout.fileno(),16384)
            except BlockingIOError: break
            if not part: break
            self.buf+=part
        lines=self.buf.split(b'\n'); self.buf=lines.pop()
        for line in lines:
            row=json.loads(line); require(row['pid']==self.p.pid, 'stale client row'); self.rows.append(row)
            record('client',role=self.role,row=row)

    def response(self,event,offset,timeout=5):
        def find():
            self.drain()
            row=next((r for r in self.rows[offset:] if r['e']==event),None)
            require(row or self.p.poll() is None, f'{self.role} exited before {event}: {self.p.returncode}')
            return row
        return wait_for(find, f'{self.role}: missing {event} response',timeout)

    def command(self,byte,event,timeout=5):
        self.drain(); offset=len(self.rows); self.p.stdin.write(byte); self.p.stdin.flush()
        return self.response(event,offset,timeout)

    def close(self):
        self.p.stdin.write(b'q');self.p.stdin.flush();return self.p.wait(2)==0


def ctl(action,role,*states,check=True):
    return run(PKG+'wlrctl','toplevel',action,'app_id:'+IDS[role],*('state:'+s for s in states),check=check)


def has(role,state):
    r=ctl('find',role,state,check=False)
    require(r.returncode in (0,1) and not r.stderr.strip(), 'independent toplevel query failed: '+r.stderr)
    return r.returncode==0


def observe(expected):
    def read():
        for role,(visibility,activation) in expected.items():
            if not has(role,visibility) or not has(role,activation):return None
        return {role:{'minimized':has(role,'minimized'),'active':has(role,'active')} for role in ROLES}
    rows=wait_for(read,'real compositor state did not match '+str(expected),2.5)
    for role,(visibility,activation) in expected.items():
        require(rows[role]=={'minimized':visibility=='minimized','active':activation=='active'}, 'window state changed during read')
    return rows


def text_state(peers):return {r:p.command(b's','editor') for r,p in peers.items()}


def main(stack,op,result):
    attest()
    log=stack.enter_context((E/'session.log').open('wb'))
    compositor=own(stack,[PKG+'labwc','-C','/tmp/compositor'],stdout=log,stderr=log)
    sock=Path('/run/f031/wayland-0')
    def socket_ready():
        require(compositor.poll() is None,'labwc exited before accepting clients')
        return sock.exists() and stat.S_ISSOCK(sock.stat().st_mode)
    wait_for(socket_ready,'private Wayland socket not ready')
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(sock));pid,uid,_=struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    require(pid==compositor.pid and uid==os.getuid() and Path(f'/proc/{pid}/exe').samefile(PKG+'labwc'),'socket is not owned by the isolated Labwc')
    os.environ['WAYLAND_DISPLAY']=sock.name
    registry=run(PKG+'wayland-info').stdout;(E/'registry.txt').write_text(registry)
    versions={k:int(v) for k,v in re.findall(r"interface: '([^']+)',\s+version:\s*(\d+)",registry)}
    required={'wl_seat':1,'xdg_wm_base':1,'zwlr_foreign_toplevel_manager_v1':3,'zwlr_layer_shell_v1':1,'zwp_virtual_keyboard_manager_v1':1}
    require(all(versions.get(k,0)>=v for k,v in required.items()),'required protocols not advertised by this display')
    result['compositor']=record('compositor',pid=pid,version=run(PKG+'labwc','--version').stdout.strip(),protocols={k:versions[k] for k in required},outputs=run(PKG+'wlrctl','output','list').stdout.strip())
    # A persistent private virtual keyboard keeps the native seat keyboard capability across all phases.
    keyboard=own(stack,[PKG+'wtype','-s','40000'],stdout=log,stderr=log)
    peers={}
    for role in 'GBA':
        peers[role]=Peer(stack,log,role)
        wait_for(lambda:ctl('find',role,check=False).returncode==0,'native app id not present: '+role)
    require(len({p.p.pid for p in peers.values()})==3,'editors not independent processes')
    portal=Peer(stack,log,'grid'); result['portalReady']=portal.ready
    require(portal.ready['presented'] and portal.ready['available'] and portal.ready['automatic'] and portal.ready['requiresDrag'] and not portal.ready['gridActive'] and portal.ready['staging']==0,'compiled production grid was not presented and ready')
    ctl('minimize','G'); wait_for(lambda:has('G','minimized'),'could not minimize guard for baseline')
    ctl('focus','A'); baseline={r:('minimized' if r=='G' else 'unminimized','active' if r=='A' else 'inactive') for r in ROLES}
    result['before']=observe(baseline)
    # From this point on, no focus, minimize or other management command is used by the referee.
    run(PKG+'wtype','-d','20','a'); before=wait_for(lambda:(s if (s:=text_state(peers))['A']['text']=='a' else None),'original editor did not receive baseline key')
    require(before['B']['text']==before['G']['text']=='' and before['A']['active'] and before['A']['fieldFocus'], 'initial key was not exclusive to original editor')
    require(before['A']['title']==before['B']['title'] and before['A']['appId']!=before['B']['appId'],'twins were not visibly same-title and independently identifiable')
    result['editorBaseline']=before
    result['nativeListingBefore']=run(PKG+'wlrctl','toplevel','list').stdout.splitlines()
    held=portal.command(b'g','held',7);result['gridHeld']=held
    require(held['enterAccepted'] and held['gridActive'] and not held['busy'] and held['laidOut'] and held['gridCaptured'] and not held['status'] and held['contentRequests']==0,'real production grid did not admit and render the held case')
    rows=held['rows'];by_app={r['appId']:r for r in rows}
    require(len(rows)==len(by_app)==2 and set(by_app)=={IDS['A'],IDS['B']},'snapshot included a foreign, minimized or duplicate window')
    a,b=by_app[IDS['A']],by_app[IDS['B']]
    # The native title can contain Qt's application-display-name suffix. Compare like with like.
    require(a['title'] and a['title']==b['title'], 'foreign-toplevel twins have different displayed titles')
    for role,row in (('A',a),('B',b)):
        run(PKG+'wlrctl','toplevel','find','app_id:'+IDS[role],'title:'+row['title'])
    require(a['active'] and not b['active'] and not a['minimized'] and not b['minimized'],'snapshot does not preserve the native pre-grid state')
    require(a['id'] and b['id'] and a['id']!=b['id'] and a['sessionKey']==b['sessionKey']==held['sessionKey'] and held['sessionKey'] and held['tile']==b and held['selectedCandidate']==b['id'],'wrong snapshot identity on the visible production tile')
    result['whileHeld']=observe({r:('minimized','inactive') for r in ROLES})
    outcome=portal.command(b's' if op=='select' else b'c','terminal',7);result['terminal']=outcome
    require(outcome['action']==op and outcome['inputAccepted'] and not outcome['active'] and not outcome['busy'] and not outcome['rowsRemaining'] and not outcome['failureCount'] and not outcome['status'] and outcome['contentRequests']==outcome['staging']==0,'grid did not finish cleanly, or touched content')
    selected=op=='select';dest='B' if selected else 'A'
    require(outcome['activationCount']==int(selected) and outcome['activatedId']==(b['id'] if selected else '') and outcome['panelVisible']==(not selected),'selection/cancel action was ambiguous')
    result['after']=observe({r:('minimized' if r=='G' else 'unminimized','active' if r==dest else 'inactive') for r in ROLES})
    run(PKG+'wtype','-d','20','z'); after=wait_for(lambda:(s if (s:=text_state(peers))[dest]['text'].endswith('z') else None),'final key not received by expected editor')
    wanted={'A':'a' if selected else 'az','B':'z' if selected else '','G':''}
    require({r:after[r]['text'] for r in ROLES}==wanted and after[dest]['fieldFocus'] and after[dest]['windowFocus'] and after[dest]['active'],'editor results disagree with independently observed active window')
    result['editorAfter']=after
    clients = [portal, *peers.values()]
    require(keyboard.poll() is None and all(peer.p.poll() is None for peer in clients),
            'test participant exited before verification finished')
    result.update(passed=True,keyDestination=dest,guardRemainedMinimized=True,contentRequests=0)
    result['functionExitCode'] = 0
    save_result(result)
    for peer in clients:
        require(peer.close(), f'{peer.role} failed to exit cleanly')


def save_result(result):
    (E/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    op=sys.argv[1];require(op in ('select','cancel'),'unknown operation')
    result={'case':'F031','action':op,'passed':False,'scope':'compiled PortalWindow / real wlr foreign-toplevel; Qt-local held drag input at the grid, not a native data drop, GXDE service or physical screen'}
    result.update(functionExitCode=1, teardownExitCode=None)
    try:
        with ExitStack() as stack:main(stack,op,result)
    except Exception as exc:
        if not result['passed']:
            result['error'] = str(exc)
            raise
        result['teardownFailure'] = {'type': type(exc).__name__, 'message': str(exc)}
        result['teardownExitCode'] = 124 if isinstance(exc, (sp.TimeoutExpired, TimeoutError)) else 2
    else:
        result['teardownExitCode'] = 0
    finally:
        save_result(result)
        print('F031', op, 'function', result['functionExitCode'], 'teardown', result['teardownExitCode'], flush=True)
    sys.exit(result['teardownExitCode'])
