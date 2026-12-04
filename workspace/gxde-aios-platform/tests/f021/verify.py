#!/usr/bin/python3
"""F021: isolated lifecycle/rejection fixture and separate real Dunst pointer activations."""
import ctypes as C
import json
import os
from pathlib import Path
import select
import subprocess as sp
import sys
import time
from contextlib import ExitStack

import dbus
import dbus.lowlevel as low
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

SERVICE = 'org.freedesktop.Notifications'
OBJ = '/org/freedesktop/Notifications'
E = Path('/evidence')
TEXT = ('GXDE AIOS', 'A request is waiting.')


def need(ok, why):
    if not ok:
        raise AssertionError(why)


def record(step, **fields):
    with (E / 'events.jsonl').open('a') as f:
        f.write(json.dumps(dict(step=step, **fields), ensure_ascii=False) + '\n')


def wait(label, predicate, seconds=5):
    end = time.monotonic() + seconds
    loop = GLib.MainContext.default()
    while True:
        while loop.pending(): loop.iteration(False)
        value = predicate()
        if value: return value
        need(time.monotonic() < end, label)
        time.sleep(.01)


class Client:
    def __init__(self, stack):
        self.p = sp.Popen(['/w5/client'], stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0)
        self.rows, self.tail = [], b''
        stack.callback(self.close)
        self.expect('ready', 0)

    def drain(self):
        while select.select([self.p.stdout], [], [], 0)[0]:
            chunk = os.read(self.p.stdout.fileno(), 8192)
            need(chunk, 'Qt consumer exited before observation')
            self.tail += chunk
            while b'\n' in self.tail:
                line, self.tail = self.tail.split(b'\n', 1)
                self.rows.append(json.loads(line))
        return self.rows

    def expect(self, kind, start):
        return wait('Qt consumer did not report '+kind,
                    lambda: next((r for r in self.drain()[start:] if r['e'] == kind), None))

    def command(self, op, answer, **args):
        start = len(self.drain())
        self.p.stdin.write((json.dumps(dict(op=op, **args))+'\n').encode())
        return self.expect(answer, start)

    def post(self, key, status):
        result = self.command('publish', 'publish', key=key)
        record('publish', key=key, **result)
        need(result['status'] == status, f'publish {key!r}: expected {status}, got {result}')

    def keys(self, kind='activated'): return [r['key'] for r in self.drain() if r['e'] == kind]

    def close(self):
        self.p.stdin.close()
        try: rc = self.p.wait(timeout=2)
        except sp.TimeoutExpired:
            self.p.kill(); self.p.wait(); raise AssertionError('Qt consumer did not exit')
        need(rc == 0, 'Qt consumer exited abnormally')


class Refusals(dbus.service.Object):
    """Protocol failures and stale-signal probes only; never a positive click oracle."""
    def __init__(self, bus):
        super().__init__(bus, OBJ)
        self.bus, self.mode, self.actions, self.ident = bus, 'no-actions', [], 73
        self.close_on_withdraw = 0

    @dbus.service.method(SERVICE, in_signature='', out_signature='as')
    def GetCapabilities(self): return ['body'] if self.mode == 'no-actions' else ['body','actions']

    @dbus.service.method(SERVICE, in_signature='susssasa{sv}i', out_signature='u')
    def Notify(self, app, replaces, icon, title, body, actions, hints, timeout):
        need(int(replaces) == 0 and (str(title), str(body)) == TEXT, 'invalid test publication')
        self.actions.append(str(actions[0]))
        if self.mode == 'denied': raise dbus.DBusException('refused', name='org.freedesktop.DBus.Error.AccessDenied')
        if self.mode == 'failure': raise dbus.DBusException('failed', name='org.freedesktop.DBus.Error.Failed')
        if self.mode == 'withdraw':
            if self.close_on_withdraw:
                self.signal('NotificationClosed', self.close_on_withdraw, 2)
            self.bus.release_name(SERVICE)
        return dbus.UInt32(0 if self.mode == 'zero' else self.ident)

    def signal(self, member, ident, value):
        message = low.SignalMessage(OBJ, SERVICE, member)
        message.append(ident, value, signature='us' if member == 'ActionInvoked' else 'uu')
        self.bus.send_message(message)
        self.bus.flush()


def statuses(bus, client):
    db = dbus.Interface(bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus'), 'org.freedesktop.DBus')
    need(not bus.name_has_owner(SERVICE) and SERVICE not in db.ListActivatableNames(), 'not a clean bus')
    client.post('', 'Invalid'); client.post('absent', 'NotFound')
    fixture = Refusals(bus)
    need(bus.request_name(SERVICE, dbus.bus.NAME_FLAG_DO_NOT_QUEUE) == dbus.bus.REQUEST_NAME_REPLY_PRIMARY_OWNER, 'could not own private error fixture')
    def close_barrier(server, key, ident):
        server.ident = ident; client.post(key, 'Ok')
        server.signal('NotificationClosed', ident, 2)
        wait('terminal close missing for '+key, lambda: key in client.keys('closed'))
        need(client.command('count', 'count')['activations'] == 0, 'stale signal became an activation')
    try:
        client.post('no-action', 'Unsupported'); need(not fixture.actions, 'non-actionable publication sent')
        for mode, code in [('denied','Denied'),('failure','Failed'),('zero','Failed')]:
            fixture.mode = mode; client.post(mode, code)
        fixture.mode = 'collision'; client.post('first-key', 'Ok'); sent = len(fixture.actions)
        first_action = fixture.actions[-1]
        client.post('first-key', 'Invalid'); need(len(fixture.actions) == sent, 'duplicate reached native service')
        client.post('colliding-id', 'Failed')
        wait('collision did not terminate original key', lambda: client.keys('closed') == ['first-key'])
        fixture.signal('ActionInvoked', 73, first_action)
        close_barrier(fixture, 'closed-key', 74)
        fixture.signal('ActionInvoked', 74, fixture.actions[-1])
        fixture.ident = 75; client.post('forgotten-key', 'Ok')
        client.command('forget', 'forgotten', key='forgotten-key')
        client.command('forget', 'forgotten', key='forgotten-key')
        client.command('forget', 'forgotten', key='unknown-key')
        fixture.signal('ActionInvoked', 75, fixture.actions[-1])
        fixture.ident = 76; client.post('outage-forgotten', 'Ok')
        fixture.ident = 77; client.post('survivor', 'Ok'); old_action = fixture.actions[-1]
        fixture.ident = 83; client.post('closed-during-notify', 'Ok'); closed_action = fixture.actions[-1]
        fixture.close_on_withdraw = 83
        fixture.ident = 78; fixture.mode = 'withdraw'; client.post('owner-lost-during-notify', 'Failed')
        wait('close before owner loss was discarded', lambda: client.keys('closed').count('closed-during-notify') == 1)
        client.post('after-service-exit', 'NotFound')
        client.command('forget', 'forgotten', key='outage-forgotten')
        need(client.keys('closed') == ['first-key', 'closed-key', 'closed-during-notify'], 'owner loss or forget became a terminal close')
        fixture.signal('ActionInvoked', 77, old_action)
        fixture.signal('NotificationClosed', 77, 2)
        fixture.mode = 'collision'
        need(bus.request_name(SERVICE, dbus.bus.NAME_FLAG_DO_NOT_QUEUE) == dbus.bus.REQUEST_NAME_REPLY_PRIMARY_OWNER, 'could not restore same owner')
        wait('wrong same-owner restoration', lambda: client.keys('republishRequested') == ['survivor'])
        fixture.ident = 77; client.post('survivor', 'Ok'); restored_action = fixture.actions[-1]
        need(restored_action != old_action, 'restoration reused a wire action')
        fixture.signal('ActionInvoked', 83, closed_action)
        fixture.signal('ActionInvoked', 77, old_action)
        fixture.signal('ActionInvoked', 77, 'default')
        fixture.signal('ActionInvoked', 999, restored_action)
        close_barrier(fixture, 'same-owner-barrier', 79)
        fixture.ident = 80; client.post('independent', 'Ok'); independent_action = fixture.actions[-1]
        replacement_bus = dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS'])
        replacement = Refusals(replacement_bus); replacement.mode = 'collision'
        try:
            fixture.ident = 84; client.post('closed-before-replacement', 'Ok')
            fixture.signal('NotificationClosed', 84, 2)
            bus.release_name(SERVICE)
            need(replacement_bus.request_name(SERVICE, dbus.bus.NAME_FLAG_DO_NOT_QUEUE) == dbus.bus.REQUEST_NAME_REPLY_PRIMARY_OWNER, 'could not replace owner')
            wait('independent keys lost on replacement', lambda: sorted(client.keys('republishRequested')) == ['independent', 'survivor', 'survivor'])
            wait('queued close was restored on replacement', lambda: client.keys('closed').count('closed-before-replacement') == 1)
            replacement.ident = 77; client.post('survivor', 'Ok'); current_action = replacement.actions[-1]
            replacement.ident = 80; client.post('independent', 'Ok')
            need(current_action not in (old_action, restored_action) and replacement.actions[-1] != independent_action, 'replacement reused actions')
            fixture.signal('ActionInvoked', 77, current_action)
            replacement.signal('ActionInvoked', 77, restored_action)
            replacement.signal('NotificationClosed', 80, 1)
            wait('independent close missing', lambda: 'independent' in client.keys('closed'))
            client.command('forget', 'forgotten', key='survivor')
            replacement.signal('ActionInvoked', 77, current_action)
            close_barrier(replacement, 'replacement-barrier', 81)
            need(len(set(fixture.actions + replacement.actions)) == len(fixture.actions + replacement.actions), 'action nonce reused')
        finally:
            replacement_bus.release_name(SERVICE)
            replacement.remove_from_connection(); replacement_bus.close()
        need(bus.request_name(SERVICE, dbus.bus.NAME_FLAG_DO_NOT_QUEUE) == dbus.bus.REQUEST_NAME_REPLY_PRIMARY_OWNER, 'old owner could not re-enter')
        close_barrier(fixture, 'reentry-barrier', 82)
        need(sorted(client.keys('republishRequested')) == ['independent', 'survivor', 'survivor'], 'terminal or forgotten key restored')
        need(all(r['guiThread'] for r in client.rows if r['e'] in ('closed', 'republishRequested')), 'lifecycle callback left GUI thread')
    finally:
        if bus.name_has_owner(SERVICE): bus.release_name(SERVICE)
        fixture.remove_from_connection()
    return {'status':'passed','scope':'refusals, terminal close, forget, same/new owner restoration, reused IDs and stale wire actions; no user click claimed'}


class Wire:
    """Monitor only the private bus. Attribute a reply to its call by destination + reply serial."""
    def __init__(self, stack):
        self.bus = dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS']); stack.callback(self.bus.close)
        self.calls, self.pending, self.actions, self.closed = [], {}, [], []
        self.bus.add_message_filter(self.observe)
        rules = [f"type='method_call',interface='{SERVICE}',member='Notify',path='{OBJ}'", "type='method_return'",
                 f"type='signal',interface='{SERVICE}',member='ActionInvoked',path='{OBJ}'",
                 f"type='signal',interface='{SERVICE}',member='NotificationClosed',path='{OBJ}'"]
        self.bus.call_blocking('org.freedesktop.DBus','/org/freedesktop/DBus','org.freedesktop.DBus.Monitoring','BecomeMonitor','asu',
                               (dbus.Array(rules,signature='s'), dbus.UInt32(0)))

    def observe(self, _, msg):
        typ = msg.get_type()
        if typ == low.MESSAGE_TYPE_METHOD_CALL and msg.get_interface() == SERVICE and msg.get_member() == 'Notify':
            app, rep, icon, title, body, actions, hints, ttl = msg.get_args_list()
            row = dict(sender=str(msg.get_sender()), service=str(msg.get_destination()), serial=int(msg.get_serial()),
                       replaces=int(rep), title=str(title), body=str(body), actions=list(map(str,actions)), stackTag=str(hints.get('x-dunst-stack-tag','')))
            self.calls.append(row); self.pending[(msg.get_sender(),msg.get_serial())] = row
        elif typ == low.MESSAGE_TYPE_METHOD_RETURN:
            row = self.pending.pop((msg.get_destination(),msg.get_reply_serial()), None)
            if row is not None:
                row.update(replySender=str(msg.get_sender()), id=int(msg.get_args_list()[0])); record('native-receipt', **row)
        elif typ == low.MESSAGE_TYPE_SIGNAL and msg.get_interface() == SERVICE and msg.get_path() == OBJ:
            ident, value = msg.get_args_list(); owner = str(msg.get_sender())
            if msg.get_member() == 'ActionInvoked':
                self.actions.append((owner,int(ident),str(value))); record('native-action',owner=owner,id=int(ident),action=str(value))
            elif msg.get_member() == 'NotificationClosed':
                self.closed.append((owner,int(ident),int(value))); record('native-close',owner=owner,id=int(ident),reason=int(value))
        # Monitoring connections receive copies of calls to other peers. Do not let
        # dbus-python dispatch them as local calls (which would send UnknownMethod).
        return low.HANDLER_RESULT_HANDLED


def stop(p):
    if p.poll() is None:
        p.terminate()
        try: p.wait(timeout=2)
        except sp.TimeoutExpired: p.kill();p.wait()


def pointer_child():
    # On our private display there is no WM. XQueryPointer returns the actual root child under the pointer.
    x = C.CDLL('libX11.so.6'); u, i, ptr = C.c_ulong, C.c_int, C.c_void_p
    x.XOpenDisplay.argtypes=[C.c_char_p]; x.XOpenDisplay.restype=ptr
    x.XDefaultRootWindow.argtypes=[ptr]; x.XDefaultRootWindow.restype=u
    x.XQueryPointer.argtypes=[ptr,u,C.POINTER(u),C.POINTER(u)]+[C.POINTER(i)]*4+[C.POINTER(C.c_uint)]
    x.XCloseDisplay.argtypes=[ptr]; d=x.XOpenDisplay(None);need(d,'no private X display')
    root,child,coords,keys=u(),u(),[i() for _ in range(4)],C.c_uint()
    try:
        need(x.XQueryPointer(d,x.XDefaultRootWindow(d),C.byref(root),C.byref(child),*(C.byref(v) for v in coords),C.byref(keys)), 'pointer query failed')
        return child.value
    finally: x.XCloseDisplay(d)


class Daemon:
    title = 'W5 F021 isolated notifications'
    def __init__(self, stack, bus):
        need(not bus.name_has_owner(SERVICE),'notification service already running')
        conf = Path('/tmp/dunstrc')
        conf.write_text('[global]\ntitle = '+self.title+'\norigin = top-left\nwidth = 350\noffset = (12,12)\n'
                        'sort = id\nnotification_limit = 5\nindicate_hidden = false\nstack_duplicates = false\nhistory_length = 20\n'
                        'mouse_left_click = do_action, close_current\nmouse_middle_click = do_action\nmouse_right_click = close_current\n[urgency_normal]\ntimeout = 4s\n')
        self.p=sp.Popen(['/w5/dunst','-conf',str(conf)],stdin=sp.DEVNULL,stdout=sp.DEVNULL);stack.callback(stop,self.p)
        self.owner=str(wait('Dunst did not own private service',lambda:bus.name_has_owner(SERVICE) and bus.get_name_owner(SERVICE)))
        db=dbus.Interface(bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus'),'org.freedesktop.DBus')
        need(int(db.GetConnectionUnixProcessID(self.owner))==self.p.pid and Path(f'/proc/{self.p.pid}/exe').samefile('/w5/dunst'),'wrong executable owns service')
        self.obj=bus.get_object(self.owner,OBJ);info=self.obj.GetServerInformation(dbus_interface=SERVICE)
        self.version=str(info[2]);caps=list(map(str,self.obj.GetCapabilities(dbus_interface=SERVICE)))
        need('dunst' in ' '.join(map(str,info)).lower() and 'actions' in caps,'Dunst does not support this test')
        record('daemon',owner=self.owner,pid=self.p.pid,version=self.version,capabilities=caps)

    def count(self, kind):
        return int(self.obj.Get('org.dunstproject.cmd0',kind+'Length',dbus_interface='org.freedesktop.DBus.Properties'))

    def click(self, count, button):
        wait('wrong visible entry count',lambda:self.count('displayed')==count)
        def window():
            ids=sp.run(['xdotool','search','--onlyvisible','--name','^'+self.title+'$'],capture_output=True,text=True,timeout=2).stdout.split()
            if len(ids)!=1: return None
            g=dict(s.split('=',1) for s in sp.check_output(['xdotool','getwindowgeometry','--shell',ids[0]],text=True,timeout=2).splitlines())
            x,y,w,h=(int(g[k]) for k in ('X','Y','WIDTH','HEIGHT'))
            return (int(ids[0]),x+w//2,y+h//(2*count)) if w>40 and h>=20*count else None
        xid,x,y=wait('no mapped Dunst stack',window)
        sp.run(['xdotool','mousemove',str(x),str(y)],check=True,timeout=2)
        need(pointer_child()==xid,'pointer outside Dunst window')
        record('pointer-click',owner=self.owner,xid=xid,x=x,y=y,button=button,displayed=count)
        sp.run(['xdotool','click',str(button)],check=True,timeout=2)


def real(stack,bus,client):
    trace=Wire(stack); daemon=Daemon(stack,bus); seen=[]
    def post(key):
        start=len(trace.calls); client.post(key,'Ok')
        wait('Notify reply not observed',lambda:len(trace.calls)==start+1 and 'id' in trace.calls[start]); r=trace.calls[start]
        need(r['service']==r['replySender']==daemon.owner and r['replaces']==0 and r['id']>0 and (r['title'],r['body'])==TEXT and
             len(r['actions'])==2 and r['actions'][0] not in ('','default',key) and key not in json.dumps(r,ensure_ascii=False), 'publication not independently attributable')
        return r
    def click(key,row,count,button=1):
        n=len(trace.actions);daemon.click(count,button);wait('missing real action',lambda:len(trace.actions)==n+1)
        need(trace.actions[-1]==(daemon.owner,row['id'],row['actions'][0]),'wrong Dunst action/entry')
        seen.append(key);wait('Qt activation missing',lambda:len(client.keys())>=len(seen))
        need(client.keys()==seen and all(r['guiThread'] for r in client.rows if r['e']=='activated'),'wrong navigation key or thread')
        if button==1: wait('clicked notification did not close',lambda:daemon.count('displayed')==count-1)
        record('verified-click',key=key,id=row['id'],owner=daemon.owner,guiThread=True)
    a=post('nav-alpha'); client.post('nav-alpha','Invalid'); b=post('nav-beta')
    need(a['id']!=b['id'] and a['actions'][0]!=b['actions'][0] and not client.keys(),'entries were combined or triggered by publish')
    click('nav-alpha',a,2);click('nav-beta',b,1)
    history=[int(v['id']) for v in daemon.obj.NotificationListHistory(dbus_interface='org.dunstproject.cmd0')]
    need({a['id'],b['id']}<=set(history),'Dunst history lacks closed notifications')
    record('closed-history',ids=history,historyAction='NOT RUN: Dunst invalidates actions on close')
    once=post('nav-once');click('nav-once',once,1,2)
    n=len(trace.actions);daemon.click(1,2);wait('missing repeated real action',lambda:len(trace.actions)==n+1)
    need(trace.actions[-1]==(daemon.owner,once['id'],once['actions'][0]),'repeat did not target the same entry')
    daemon.click(1,3);wait('consumed entry did not close',lambda:any(o==daemon.owner and i==once['id'] for o,i,_ in trace.closed))
    forgotten=post('nav-forgotten');client.command('forget','forgotten',key='nav-forgotten')
    daemon.click(1,1);wait('missing genuine action on forgotten entry',lambda:(daemon.owner,forgotten['id'],forgotten['actions'][0]) in trace.actions)
    wait('forgotten entry did not close',lambda:daemon.count('displayed')==0)
    dismissed=post('nav-dismiss');daemon.click(1,3)
    wait('dismissal not observed',lambda:any(o==daemon.owner and i==dismissed['id'] for o,i,_ in trace.closed) and 'nav-dismiss' in client.keys('closed'))
    need(client.keys()==seen,'dismissal activated an entry')
    expired=post('nav-timeout');wait('expiry not observed',lambda:(daemon.owner,expired['id'],1) in trace.closed and 'nav-timeout' in client.keys('closed'),8)
    need(client.keys()==seen,'timeout activated an entry')
    need(client.keys('closed')==['nav-dismiss','nav-timeout'],'activation or forget emitted a terminal close')
    former=post('nav-former-owner');post('nav-forgotten-outage');old_owner=daemon.owner;stop(daemon.p)
    wait('old owner still present',lambda:not bus.name_has_owner(SERVICE));client.post('nav-without-service','NotFound')
    client.command('forget','forgotten',key='nav-forgotten-outage')
    daemon=Daemon(stack,bus);need(old_owner!=daemon.owner,'expected a new service owner')
    wait('remaining live key not offered for revalidation',lambda:client.keys('republishRequested')==['nav-former-owner'])
    need(client.keys()==seen and client.keys('closed')==['nav-dismiss','nav-timeout'],'owner transition became activation or closure')
    restored=post('nav-former-owner');need(restored['actions'][0]!=former['actions'][0],'old wire action replayed')
    click('nav-former-owner',restored,1)
    new=post('nav-new-owner');click('nav-new-owner',new,1)
    late=post('nav-after-destruction');need(client.command('destroy','destroyed')['activations']==len(seen),'unexpected pre-destruction activation')
    daemon.click(1,1);wait('no genuine action after object destruction',lambda:(daemon.owner,late['id'],late['actions'][0]) in trace.actions)
    need(client.command('count','count')['activations']==len(seen) and client.keys()==seen,'callback after destruction')
    return dict(status='passed',service='Dunst '+daemon.version,firstTwoKeys=seen[:2],nativeIds=[a['id'],b['id']],
                dismissOrExpireActivated=False,changedOwner=True,consumedOnce=True,forgottenActivated=False,restoredKey='nav-former-owner',
                postDestructionCallback=False,closedHistoryAction='NOT RUN: not supported by Dunst',
                scope='Platform lifetime and key delivery; desktop notifiedapproval verifies session/pending-state revalidation.')


def main():
    need(os.environ.get('DISPLAY')==':95' and os.environ.get('XDG_CURRENT_DESKTOP')=='W5-F021' and os.environ.get('HOME')=='/tmp/f021-home' and
         os.environ.get('DBUS_SESSION_BUS_ADDRESS','').startswith('unix:') and all(os.environ.get('F021_OUTER_'+k.upper()) and
         os.readlink('/proc/self/ns/'+k)!=os.environ['F021_OUTER_'+k.upper()] for k in ('pid','net')),'requires isolated F021 wrapper')
    mode=sys.argv[1];need(mode in ('real','status'),'unknown mode');DBusGMainLoop(set_as_default=True)
    with ExitStack() as stack:
        bus=dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS']);stack.callback(bus.close)
        client=Client(stack); result=statuses(bus,client) if mode=='status' else real(stack,bus,client)
    (E/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__': main()
