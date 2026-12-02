#!/usr/bin/env python3
"""F021: ordinary pointer input on Dunst's mapped windows in an isolated X11 session.
Never call a notification action method, emit ActionInvoked, or select a session to stand in for a click.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import importlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def wait(label, predicate, seconds=8):
    deadline = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(label)
        time.sleep(.06)


class Frontend:
    title = 'GXDE private F021 notifications'

    def __init__(self, exe, root, stack, stop):
        import dbus
        import dbus.lowlevel as low
        # Stock Dunst, configured only for predictable geometry, no duplicate coalescing and no timeout.
        conf = root/'dunstrc'
        conf.write_text('[global]\ntitle = '+self.title+'\norigin = top-right\nwidth = 380\n'
                        'offset = (20, 20)\nnotification_limit = 4\nindicate_hidden = false\n'
                        'stack_duplicates = false\nsort = id\nhistory_length = 20\n'
                        'mouse_left_click = do_action, close_current\n'
                        '[urgency_low]\ntimeout = 0\n[urgency_normal]\ntimeout = 0\n[urgency_critical]\ntimeout = 0\n')
        self.exe = exe
        log = stack.enter_context((root/'dunst.log').open('wb'))
        self.bus = dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS'])
        stack.callback(self.bus.close)
        self.name = 'org.freedesktop.Notifications'
        if self.bus.name_has_owner(self.name):
            raise AssertionError('private bus already has a notification frontend')
        self.proc = sp.Popen([exe, '-conf', conf], stdout=log, stderr=sp.STDOUT)
        stack.callback(stop, self.proc)
        owner = wait('Dunst did not acquire the private notification service', lambda: self.bus.name_has_owner(self.name) and self.bus.get_name_owner(self.name))
        server = self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus')
        assert int(server.GetConnectionUnixProcessID(owner, dbus_interface='org.freedesktop.DBus')) == self.proc.pid
        self.service = self.bus.get_object(owner, '/org/freedesktop/Notifications')
        caps = self.service.GetCapabilities(dbus_interface=self.name)
        assert 'actions' in caps
        self.version = str(self.service.GetServerInformation(dbus_interface=self.name)[2])
        self.owner = str(owner)
        self.actions, self.receipts, pending = [], [], {}
        # A normal third-party subscriber cannot see a unicast ActionInvoked addressed to Qt.
        # Observe only the attested private notification service. This connection cannot invoke actions.
        observer = dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS'])
        stack.callback(observer.close)
        path = '/org/freedesktop/Notifications'
        def observe(_, msg):
            kind = msg.get_type()
            if kind == low.MESSAGE_TYPE_METHOD_CALL and msg.get_member() == 'Notify':
                sender, serial = str(msg.get_sender()), int(msg.get_serial())
                _, replaces, _, title, body, actions, _, _ = msg.get_args_list()
                row = {'sender':sender, 'serial':serial, 'replaces':int(replaces), 'title':str(title),
                       'body':str(body), 'actions':list(map(str,actions))}
                self.receipts.append(row)
                pending[sender, serial] = row
            elif kind == low.MESSAGE_TYPE_METHOD_RETURN and msg.get_sender() == self.owner:
                row = pending.pop((str(msg.get_destination()), int(msg.get_reply_serial())), None)
                if row is not None and msg.get_signature() == 'u':
                    row['id'] = int(msg.get_args_list()[0])
            elif kind == low.MESSAGE_TYPE_SIGNAL and msg.get_sender() == self.owner and msg.get_member() == 'ActionInvoked':
                ident, action = msg.get_args_list()
                self.actions.append((int(ident), str(action), str(msg.get_destination() or '')))
            return low.HANDLER_RESULT_HANDLED
        observer.add_message_filter(observe)
        rules = [f"type='method_call',destination='{self.owner}',interface='{self.name}',member='Notify',path='{path}'",
                 f"type='method_return',sender='{self.owner}'",
                 f"type='signal',sender='{self.owner}',interface='{self.name}',member='ActionInvoked',path='{path}'"]
        observer.call_blocking('org.freedesktop.DBus','/org/freedesktop/DBus','org.freedesktop.DBus.Monitoring',
                               'BecomeMonitor','asu',(dbus.Array(rules,signature='s'),dbus.UInt32(0)))

    def count(self, kind):
        return int(self.service.Get('org.dunstproject.cmd0', kind+'Length', dbus_interface='org.freedesktop.DBus.Properties'))

    def settle_bus(self):
        from gi.repository import GLib
        ctx = GLib.MainContext.default()
        while ctx.pending():
            ctx.iteration(False)
        return len(self.actions)

    def receipt(self, position, desktop_pid, private_values):
        import dbus
        def completed():
            self.settle_bus()
            return len(self.receipts)==position and 'id' in self.receipts[-1]
        wait('no matched native Notify return for the displayed entry', completed)
        row = self.receipts[position-1]
        db = dbus.Interface(self.bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus'),'org.freedesktop.DBus')
        assert int(db.GetConnectionUnixProcessID(row['sender']))==desktop_pid
        assert row['replaces']==0 and row['id']>0 and len(row['actions'])==2 and all(row['actions'])
        assert all(v not in (row['title']+' '+row['body']) for v in private_values)
        assert all(row['id']!=other['id'] and row['actions'][0]!=other['actions'][0] for other in self.receipts[:position-1])
        return row

    def window(self):
        ids = sp.run(['xdotool','search','--onlyvisible','--name','^'+self.title+'$'], capture_output=True, text=True, timeout=3).stdout.split()
        if len(ids) != 1:
            return None
        geom = sp.check_output(['xdotool','getwindowgeometry','--shell',ids[0]], text=True, timeout=3)
        values = dict(line.split('=',1) for line in geom.splitlines() if '=' in line)
        x,y,w,h = [int(values[k]) for k in ('X','Y','WIDTH','HEIGHT')]
        return (ids[0], (x,y,w,h)) if w > 40 and h > 12 else None

    def click_first(self, expected_count, receipt):
        assert self.proc.poll() is None and self.count('displayed') == expected_count
        xid,(x,y,w,h) = wait('notification is not a mapped Dunst window', self.window)
        # Top-right origin, ascending id; the first real notification is at the top of the Dunst stack.
        px,py = x+w//2, y+h//(2*expected_count)
        sp.run(['xdotool','mousemove',str(px),str(py)], check=True, timeout=4)
        pointer = dict(line.split('=', 1) for line in sp.check_output(
            ['xdotool','getmouselocation','--shell'], text=True, timeout=3).splitlines())
        assert (int(pointer['X']), int(pointer['Y'])) == (px, py)
        before = self.settle_bus()
        sp.run(['xdotool','click','1'], check=True, timeout=4)  # XTest ordinary press/release; never a targeted action RPC.
        wait('no native ActionInvoked after clicking the visible notification', lambda: self.settle_bus() == before+1)
        ident,action,destination = self.actions[-1]
        assert ident==receipt['id'] and action==receipt['actions'][0], 'click did not activate the original published item'
        assert not destination or destination==receipt['sender'], 'native action addressed to another client'
        return {'notificationId':ident, 'action':action, 'destination':destination, 'xid':int(xid), 'pointer':[px,py]}


def crop(path, rect):
    x,y,w,h = rect
    assert 0 <= x < 1600 and 0 <= y < 1000 and w > 8 and h > 8
    w,h = min(w,1600-x), min(h,1000-y)
    sp.run(['import','-window','root','-crop',f'{w}x{h}+{x}+{y}','+repage',str(path)], check=True, timeout=8)
    return {'file':path.name, 'sha256':digest(path), 'bounds':[x,y,w,h]}


def worker(args, result):
    root=Path('/tmp/g')
    assert Path.cwd()==root and Path(os.environ['HOME']).parent==root and not root.stat().st_mode & 0o077
    assert 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ
    assert all(os.readlink('/proc/self/ns/'+k)!=os.environ['W1_OUTER_'+k.upper()] for k in ('net','mnt'))
    assert {r['ifname'] for r in json.loads(sp.check_output(['ip','-j','link','show']))}=={'lo'}
    sys.path.insert(0,str(args.scope))
    w1 = importlib.import_module('background-reopen')
    from owned_cli import CLIHost, Receiver, profile, PROMPTS
    from dbus.mainloop.glib import DBusGMainLoop
    DBusGMainLoop(set_as_default=True)
    result.update(stage='private-display', privateBus=True, privateX11=True, loopbackOnly=True,
                  case=args.case,
                  appSha256=digest(args.app), daemonSha256=digest(args.dunst), historyActionVerified=False)
    with ExitStack() as stack:
        w1.boot_display(stack, root)
        work=root/'gui'; work.mkdir(mode=0o700); w1._private_environment(work)
        result['stage']='real-notification-service'
        frontend=Frontend(args.dunst,root,stack,w1.stop)
        result['service']={'version':frontend.version,'pid':frontend.proc.pid,'actionsAdvertised':True}
        monitor=w1.NotificationMonitor(root,stack); baseline=monitor.totals()
        rx=Receiver('background'); stack.callback(rx.close)
        home,patch=profile(root,rx); host=CLIHost(home,patch,rx,1,stack)
        titles={'first':'Orchard approval','second':'River approval','guard':'Foreground witness'}
        ids={k:host.new(title) for k,title in titles.items()}
        ui=w1.Chat(args.app,args.app,work,{}, {'launchUrl':host.url},work); stack.callback(ui.close)
        ui.start(); xid=ui.window(ui.main.pid,'GXDE AIOS · 桌面工作台',8,25,1500,932)
        result.update(hostPid=host.pid,chatPid=ui.main.pid,sessionIds=ids,nativeRequests={},clicks=[],images={})
        peer=None
        for n,key in enumerate(('first','second'),1):
            result['stage']='publish-'+key
            rx.release.clear(); ui.choose(ids[key],titles[key]); ui.send_message(PROMPTS['background'])
            ui.wait('the actual model received the held request',lambda:len(rx.arrivals)==n and not rx.fault)
            if n != 1 or args.case != 'expired':
                ui.choose(ids['guard'],titles['guard'])
            if peer is None:
                peer,focused=w1.focus_witness(ui,root,stack)
            else:
                w1._run('xdotool','windowactivate','--sync',peer)
            assert focused() and not w1.logged(host,ids[key],'approval/asked')
            rx.release.set()
            asked=ui.wait('background native approval',lambda:w1.logged(host,ids[key],'approval/asked'))
            assert len(asked)==1 and focused() and len(w1.logged(host,ids[key],'approval/decided'))==0
            result['nativeRequests'][key]=asked[0]
            try:
                wait('real Dunst service did not display notification '+str(n),lambda:frontend.count('displayed')==n)
            finally:
                totals=monitor.totals()
                observation={'bus':{k:totals[k]-baseline[k] for k in totals}, 'foregroundWitness':focused(),
                             'displayed':frontend.count('displayed'), 'waiting':frontend.count('waiting'), 'history':frontend.count('history')}
                result.setdefault('publications',{})[key]=observation
                if observation['displayed']!=n:
                    # Inspect only the settings status *after* measuring the failed publication. Never select a conversation or act on an approval.
                    w1._run('xdotool','windowactivate','--sync',xid)
                    ui.click('DSH 已连接'); ui.find('引擎连接')
                    observation['desktopStatus']=[v for node in ui.nodes() if '通知' in (v:=node.text or node.name)]
            assert observation['bus']['Notify']==n and observation['bus']['ActionInvoked']==0 and focused()
            observation['native']=frontend.receipt(n,ui.main.pid,[*ids.values(),*titles.values(),PROMPTS['background'],asked[0]['approvalId'],asked[0]['callId']])
            if n==1:
                w1._run('xdotool','windowactivate','--sync',xid)  # Preparing a different source, not returning through the notification.
                if args.case == 'expired':
                    # Original stays selected while unfocused. Stop it explicitly in Chat, not via a notification.
                    ui.active(ids['first'],titles['first']); ui.click('停止')
                    end=ui.wait('original turn ended after explicit stop',lambda:w1.logged(host,ids['first'],'turn/end'))
                    assert end[-1]['reason']=='aborted' and end[-1]['cause']=='user' and frontend.count('displayed')==1
                    ui.absent('停止'); result['originalEnd']=end[-1]
        _,rect=wait('no visible notification stack',frontend.window)
        result['images']['twoRealNotifications']=crop(args.artifacts/'two-notifications.png',rect)
        fact=w1.counts(host)
        if args.case == 'expired':
            assert fact['prompts']==2 and fact['cancels']==1 and fact['modelReceipts']==2 and fact['toolExecutions']==0
            assert not w1.logged(host,ids['second'],'approval/decided') and focused()
            result['beforeClick']=fact; result['stage']='click-expired-visible-banner'
            click=frontend.click_first(2,result['publications']['first']['native'])
            ui.wait('chat raised by the expired visible banner',lambda:w1.active_xid()==int(xid))
            ui.active(ids['guard'],titles['guard'])
            notice=ui.wait('expired notice rather than another approval',lambda:next((n for n in ui.nodes() if n.name.startswith('此通知已过期：')),None))
            result['images']['expired']=crop(args.artifacts/'expired-banner.png',notice.rect)
            result['clicks'].append(dict(click,notice=notice.name,unchangedSelection=ids['guard']))
            wait('only the later banner should remain visible',lambda:frontend.count('displayed')==1)
            assert len(w1.logged(host,ids['second'],'approval/asked'))==1 and not w1.logged(host,ids['second'],'approval/decided')
            assert w1.counts(host)==fact and not any(n.name.startswith('通知中的原审批：') for n in ui.nodes())
            final=monitor.totals(); result['bus']={k:final[k]-baseline[k] for k in final}
            assert result['bus']['Notify']==2 and result['bus']['ActionInvoked']==1
            result.update(status='expired-visible-banner-passed',stage='complete',afterClick=w1.counts(host),laterStillPending=True)
            return
        assert fact==dict(prompts=2,cancels=0,replies=0,modelReceipts=2,toolExecutions=0)
        for index,key in enumerate(('first','second')):
            result['stage']='click-'+key
            if index: w1._run('xdotool','windowactivate','--sync',peer)
            assert focused()
            click=frontend.click_first(2-index,result['publications'][key]['native'])
            ui.active(ids[key],titles[key]); ui.wait('chat raised by real notification',lambda:w1.active_xid()==int(xid))
            heading=ui.wait('visible original approval heading',lambda:next((n for n in ui.nodes() if n.name.startswith('通知中的原审批：')),None))
            match=re.match(r'通知中的原审批：([^\s]+)',heading.name); assert match
            click.update(sessionId=ids[key],waterfallEventId=match.group(1),card=heading.name,counts=w1.counts(host))
            assert click['counts']==fact and not w1.logged(host,ids[key],'approval/decided')
            result['clicks'].append(click); result['images'][key]=crop(args.artifacts/(key+'-card.png'),heading.rect)
            wait('Dunst did not close clicked item',lambda:frontend.count('displayed')==1-index)
        assert len({x['waterfallEventId'] for x in result['clicks']})==2 and len({x['notificationId'] for x in result['clicks']})==2
        assert all(len(w1.logged(host,ids[key],'approval/asked'))==1 and not w1.logged(host,ids[key],'approval/decided') for key in ('first','second'))
        result['stage']='retained-history'
        # Dunst explicitly discards actions on close (dunst(5), HISTORY). Inspect its actual retained items;
        # do not invoke a disabled history item and then count the absence of a decision as a passing test.
        history=frontend.service.NotificationListHistory(dbus_interface='org.dunstproject.cmd0')
        histories=[{'id':int(row['id']), 'summary':str(row['summary'])} for row in history]
        assert {x['notificationId'] for x in result['clicks']} <= {x['id'] for x in histories}
        result['history']={'entries':histories,'reason':'Dunst invalidates actions on close; retained history is not an actionable notification. Not tested.'}
        final=monitor.totals();result['bus']={k:final[k]-baseline[k] for k in final}
        assert result['bus']['Notify']==2 and result['bus']['ActionInvoked']==2 and w1.counts(host)==fact
        result.update(status='live-navigation-passed',stage='complete',counts=fact)


def main():
    me=Path(__file__).resolve(); parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',type=Path,required=True); parser.add_argument('--dunst',type=Path,required=True)
    parser.add_argument('--case',choices=('live','expired'),default='live')
    parser.add_argument('--artifacts',type=Path,required=True); parser.add_argument('--scope',type=Path,default=me.parents[2]/'contracts/checks/session-scope')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS); args=parser.parse_args(); os.umask(0o077)
    args.app=args.app.resolve(strict=True); args.dunst=args.dunst.resolve(strict=True); args.scope=args.scope.resolve(strict=True)
    args.artifacts=args.artifacts.resolve()
    if args.worker:
        result={'status':'failed','stage':'isolation'}
        try: worker(args,result)
        finally: (args.artifacts/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        return
    args.artifacts.mkdir(parents=True,exist_ok=True); art=Path(tempfile.mkdtemp(prefix=args.case+'-',dir=args.artifacts))
    print('F021 evidence:',art,flush=True)
    root=Path('/tmp/g'); env={k:str(root/k) for k in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR')}
    env.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true',QT_QUICK_CONTROLS_STYLE='Fusion',
               W1_OUTER_MNT=os.readlink('/proc/self/ns/mnt'),W1_OUTER_NET=os.readlink('/proc/self/ns/net'),DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/g/no-system-bus')
    shell='mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp; ip link set lo up; mkdir -m 700 /tmp/g "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"; cd /tmp/g; exec dbus-run-session -- "$@"'
    sp.run(['unshare','--user','--map-root-user','--net','--mount','--propagation','private','sh','-ec',shell,'notification-navigation',sys.executable,'-B',str(me),'--worker','--case',args.case,'--app',args.app,'--dunst',args.dunst,'--scope',args.scope,'--artifacts',art],env=env,check=True,timeout=145)


if __name__=='__main__':
    main()
