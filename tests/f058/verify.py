#!/usr/bin/python3
"""F058 only: one shipping Qt process, no window-navigation service, one genuine loopback DSH turn."""
import hashlib
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess as sp
import sys
import time
from contextlib import ExitStack
from urllib.parse import urlsplit
from uuid import uuid4

import dbus

E = Path('/evidence')
W = Path('/tmp/f058')
APP = Path('/w5/desktop')
WITNESS = Path('/w5/witness')
sys.path.insert(0, '/w5/qt')
import desktop as gui  # W4's read-only AT-SPI reader and private visible-control driver


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def emit(step, **fields):
    row = {'step': step, 'atMs': time.time_ns() // 1_000_000, **fields}
    with (E/'steps.jsonl').open('a') as f:
        f.write(json.dumps(row, ensure_ascii=False) + '\n')
    print('F058:', step, flush=True)


def records(file):
    if not file.is_file(): return []
    return [json.loads(line) for line in file.read_text().splitlines() if line]


def stop(p):
    if p.poll() is None:
        p.terminate()
        try: p.wait(timeout=3)
        except sp.TimeoutExpired: p.kill(); p.wait(timeout=3)


def ready_line(p, seconds):
    need(select.select([p.stdout], [], [], seconds)[0], 'private service not ready')
    return p.stdout.readline(4096).decode().strip()


def until(test, seconds, reason):
    end = time.monotonic() + seconds
    while True:
        value = test()
        if value: return value
        need(time.monotonic() < end, reason)
        time.sleep(.04)


def owned_exe(pid, path):
    try: return (Path('/proc')/str(pid)/'exe').samefile(path)
    except FileNotFoundError: return False


def sandbox():
    need(os.environ.get('DISPLAY') == ':94' and os.environ.get('QT_QPA_PLATFORM') == 'xcb' and
         os.environ.get('HOME') == '/tmp/f058-home' and os.environ.get('XDG_CURRENT_DESKTOP') == 'W5-F058' and
         not os.getenv('WAYLAND_DISPLAY') and not os.getenv('WAYLAND_SOCKET'), 'refusing non-private desktop')
    for var, name in [('F058_OUTER_NET','net'),('F058_OUTER_PID','pid')]:
        need(os.environ.get(var) and os.environ[var] != os.readlink('/proc/self/ns/'+name), 'refusing host namespace')
    links = json.loads(sp.check_output(['ip','-j','link','show']))
    need([l['ifname'] for l in links] == ['lo'] and 'UP' in links[0]['flags'], 'network must have only active loopback')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.connect(b'\0/tmp/.X11-unix/X94')
        pid, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    need(owned_exe(pid, '/usr/bin/Xvfb') and uid == os.getuid(), 'not the private Xvfb')
    os.environ['GXDE_ATTACHMENT_XVFB_PID'] = str(pid)
    extensions = sp.check_output(['xdpyinfo','-queryExtensions'], text=True)
    xfixes=bool(re.search(r'^\s*XFIXES\b', extensions, re.M))  # drag observation, NOT a window navigation route
    wm = sp.check_output(['xprop','-root','_NET_SUPPORTING_WM_CHECK','_NET_SUPPORTED'], text=True)
    need('window id #' not in wm and '_NET_CLIENT_LIST' not in wm, 'private root has a window manager')
    W.mkdir(mode=0o700)
    return pid, wm.splitlines(), xfixes


def forward(d, intent):
    # Same user data dir/instance lock; the secondary Qt process must acknowledge the request and exit.
    q = sp.run([d.app, '--'+intent], env=d.env, cwd=d.work, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=7)
    need(q.returncode == 0 and d.main.poll() is None and owned_exe(d.main.pid, APP), 'CLI intent did not leave the original Qt process running')


def visible_portal(d):
    return int(d.window(d.main.pid, '传送门 · GXDE AIOS', 12, 30, 1320, 1010))


def center(rect):
    x,y,w,h = rect
    return x+w//2,y+h//2


def within(point, rect):
    x,y,w,h = rect
    return x <= point[0] < x+w and y <= point[1] < y+h


def native_rows(): return records(E/'native.jsonl')


def notifies(pid): return [r for r in native_rows() if r['e']=='notification' and r['senderPid']==pid]


def visible_grid(d):
    ns = d.nodes()
    lines = sorted({t for n in ns for t in (n.text, n.name) if t and
                    ('窗口跃迁' in t or 'EWMH' in t or '可跃迁' in t) and len(t)<280})
    gate = d.find('窗口跃迁区')
    # Qt may merge a child caption into its accessible parent; archive only text actually exposed.
    refresh = [n for n in ns if n.name=='刷新' and 'Action' in n.interfaces]
    return gate.rect, lines, [{'enabled': n.enabled,'rect': n.rect} for n in refresh if within(center(n.rect), (12,30,1320,1010))]


def factory_click(d, title):
    # Both the item menu and the visible card can export the same action name.
    # Identify the actual DeskActionTile by its own role and description, not tree order.
    ax=d.accessibility; root=ax._root(d.main.pid); need(root is not None,'product accessibility root missing')
    shelf=d.find('暂存区放置区').rect; gate=d.find('窗口跃迁区').rect
    left=shelf[0]+shelf[2]; bottom=gate[1]-45; top=max(30,shelf[1]-72)
    for attempt in range(4):
        pending=[root];seen=set();found=[];candidates=[]
        while pending:
            bus,path=pending.pop()
            if (bus,path) in seen or bus!=root[0] or path.endswith('/null'): continue
            seen.add((bus,path));need(len(seen)<2500,'unexpected private client tree size')
            def call(iface,method,*args): return ax._call(bus,path,iface,method,*args)
            a='org.a11y.atspi.Accessible'; props='org.freedesktop.DBus.Properties'
            try:
                pending.extend((str(b) or bus,str(p)) for b,p in call(a,'GetChildren'))
                if str(call(props,'Get',a,'Name'))!=title: continue
                role=str(call(a,'GetRoleName'));desc=str(call(props,'Get',a,'Description'))
                states=sum(int(v)<<(32*i) for i,v in enumerate(call(a,'GetState')))
                if 'org.a11y.atspi.Component' not in call(a,'GetInterfaces'): continue
                rect=tuple(map(int,call('org.a11y.atspi.Component','GetExtents',dbus.UInt32(0))))
            except dbus.DBusException as err:
                if err.get_dbus_name() in ('org.freedesktop.DBus.Error.UnknownObject','org.freedesktop.DBus.Error.ServiceUnknown'): continue
                raise
            candidates.append({'role':role,'rect':rect,'description':desc})
            if 'button' in role and '可点击处理选中内容' in desc and states & gui._ENABLED and states & gui._VISIBLE and states & gui._SHOWING:
                found.append(rect)
        emit('factory-control',name=title,candidates=candidates)
        need(len(found)==1,'expected one production content-factory card: '+title)
        x,y=center(found[0]);need(left<x<1332,'factory action not in the Portal factory column')
        if top<y<bottom:
            gui._run('xdotool','mousemove',x,y,'click',1);return
        gui._run('xdotool','mousemove',x,(top+bottom)//2,'click','--repeat',2,5 if y>=bottom else 4)
        time.sleep(.18)
    raise RuntimeError('factory card could not be scrolled into view: '+title)


def gesture(d, count, xid, pad, gate):
    src=next(r['sourceXid'] for r in native_rows() if r['e']=='backend')
    need(int(gui._run('xdotool','getwindowpid',src))==pad.pid,'only the private drag pad can be used')
    geo=dict(line.split('=',1) for line in gui._run('xdotool','getwindowgeometry','--shell',src).splitlines())
    sx,sy=center(tuple(int(geo[k]) for k in ('X','Y','WIDTH','HEIGHT')))
    gx,gy = center(gate)
    need(sx>1450 and 12<=gx<1332 and 30<=gy<1040, 'unsafe fixture positions')
    cmds=lambda *args: gui._run('xdotool', *args)
    cmds('mousemove',sx,sy,'mousedown',1)
    def evidence():
        return [r for r in native_rows() if r['e']=='xdnd-status' and r['gesture']==count and
                r['fromTarget']==xid and within(r['position'],gate)]
    seen=[]
    try:
        cmds('mousemove',sx-40,sy)
        d.wait('source entered native QDrag', lambda:any(r.get('gesture')==count and r['e']=='gesture-start' for r in native_rows()),4)
        # Cross the Portal boundary only after aligning with the explicitly selected destination.
        cmds('mousemove',1450,gy);time.sleep(.12)
        for dx in (0,5,-4,9):
            cmds('mousemove',gx+dx,gy);time.sleep(.15)
            seen=evidence()
            if seen: break
        time.sleep(.55)
    finally: cmds('mouseup',1)
    d.wait('native gesture finished',lambda:any(r['e']=='gesture-finished' and r.get('gesture')==count for r in native_rows()),4)
    return {'gesture':count,'gateRect':gate,'portalXid':xid,'nativeStatusAtGate':seen,'reachedOwnedGate':bool(seen)}


def counts(root):
    wire=records(root/'wire.jsonl'); events=records(root/'native-events.jsonl'); model=records(root/'receive.jsonl')
    prompts=[r for r in wire if r['phase']=='request' and r['path']=='/api/session/prompt']
    users=[r for r in events if r.get('type')=='user/message' and (r.get('source') or {}).get('kind')=='user']
    return {'promptHttp':len(prompts),'userCommits':len(users),'modelReceipts':len(model),
            'uploads':sum(r['phase']=='request' and r['path']!='/api/session/prompt' for r in wire)}


EMPTY={'promptHttp':0,'userCommits':0,'modelReceipts':0,'uploads':0}


def grid_crop(d,xid,gate,key):
    # Xlib title matching and the EWMH display title need not return identical strings.
    # Bind to the exact-title, mapped, PID-owned client selected before this gesture.
    if not owned_exe(d.main.pid,APP): return {'exit':70,'file':None,'reason':'owner-executable-changed'}
    match=sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(d.main.pid),'--name','^传送门 · GXDE AIOS$'],capture_output=True,text=True,timeout=4)
    if match.returncode!=0 or match.stdout.split()!=[str(xid)]:
        return {'exit':71,'file':None,'reason':'visible-owner-title-or-window-changed'}
    x,y,w,h=gate
    r=sp.run([WITNESS,'--crop',str(d.main.pid),str(xid),str(x),str(max(0,y-4)),str(min(1250,w)),'250',key],timeout=4,
             env=dict(os.environ,HOME='/tmp/f058-home'))
    return {'exit':r.returncode,'file':key+'.png' if r.returncode==0 else None}


def private_copy():
    return sp.check_output([WITNESS,'--read-owned-copy'],timeout=4).decode('utf-8')


def copied_draft(d):
    d.main_window();d.click('消息草稿',action=False);d.key('ctrl+a');d.key('ctrl+c')
    value=private_copy();d.key('Right');return value


def session_and_chat(d,ready,receiver,sample,session,draft):
    expected_reply=ready['reply'];sid=session['id']
    d.selected(session);need(draft==sample and counts(receiver)==EMPTY,'draft or pre-send baseline differs')
    before=d.nodes();need(all(expected_reply not in (n.text or n.name) for n in before),'old reply already visible')
    # The actual, focused production editor has just copied this exact draft. Its Ctrl+Return invokes draft.submit().
    button=d.find('发送',action=True);focus=gui._run('xdotool','getwindowfocus')
    need(int(gui._run('xdotool','getwindowpid',focus))==d.main.pid,'explicit-send focus is not on the verified desktop')
    emit('draft-before-send',sessionId=sid,visibleDraft=draft,counts=counts(receiver),desktopPid=d.main.pid,sendEnabled=button.enabled)
    d.key('ctrl+Return');emit('one-explicit-send',method='focused production composer Ctrl+Return',sessionId=sid,desktopPid=d.main.pid)
    # Observe three independent boundaries. Do not discard peer evidence when a UI assertion is negative.
    deadline=time.monotonic()+15;visible_reply='';observations={};nodes=[];last=None
    while time.monotonic()<deadline:
        need(d.main.poll() is None,'shipping Qt process exited after submit')
        nodes=d.nodes();tags={n.name for n in nodes};chosen='当前会话：'+session['title'] in tags
        candidates=[n for n in nodes if n.name!='消息草稿' and (n.text.strip()==expected_reply or n.name.strip()==expected_reply)
                    and within(center(n.rect),(8,35,1180,780))]
        if chosen and candidates:
            matched=candidates[0];visible_reply=matched.text.strip() if matched.text.strip()==expected_reply else matched.name.strip()
            observations={'rect':matched.rect,'visible':matched.visible,'assistantHeader':'助手' in tags,'source':'mapped product accessible text/name'}
        durable=records(E/'committed-chat.jsonl');observed=counts(receiver)
        ended=any(e['type']=='turn/end' for e in durable);committedReply=any(e['type']=='assistant/message' and e['matchesFixtureReply'] for e in durable)
        signature=(tuple(observed.values()),ended,committedReply,bool(visible_reply))
        if signature!=last:
            emit('post-send-observation',counts=observed,turnEnded=ended,assistantCommitMatches=committedReply,qtReplySeen=bool(visible_reply),sessionSelected=chosen)
            last=signature
        if ended and committedReply and visible_reply and observed['modelReceipts']: break
        time.sleep(.12)
    recv=records(receiver/'receive.jsonl');native=records(receiver/'native-events.jsonl');wire=records(receiver/'wire.jsonl');durable=records(E/'committed-chat.jsonl')
    users=[e for e in native if e.get('type')=='user/message' and (e.get('source') or {}).get('kind')=='user'];prepared=[e for e in native if e['kind']=='model-prepared']
    endings=[r for r in wire if r['path']=='/api/session/prompt' and r['phase']=='response']
    pubs=[r for r in native if r.get('sessionId')==sid and (r['kind']=='model-prepared' or r.get('type') in ('user/message','assistant/message','turn/end','assistant/attempt'))]
    for filename,rows in [('wire.jsonl',wire),('session-events.jsonl',pubs)]:
        (E/filename).write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows))
    receipts=[];actual=[]
    for r in recv:
        matches=[r['texts'][p['textIndex']] for p in r['content'] if p['type']=='text' and r['texts'][p['textIndex']]==sample]
        actual.extend(matches);receipts.append({k:r[k] for k in ('sessionId','model','route','status','attribution','requestId','toolCount')} |
            {'exactSampleCount':len(matches),'images':len(r['images']),'textSha256':[hashlib.sha256(v.encode()).hexdigest() for v in matches]})
    (E/'receiver.json').write_text(json.dumps(receipts,ensure_ascii=False,indent=2)+'\n')
    if len(actual)==1:(E/'model-received.txt').write_bytes(actual[0].encode())
    if visible_reply:(E/'assistant-visible.txt').write_text(visible_reply)
    received=(counts(receiver)=={'promptHttp':1,'userCommits':1,'modelReceipts':1,'uploads':0}
              and len(receipts)==len(actual)==len(users)==len(prepared)==len(endings)==1
              and receipts[0]['status']=='accepted' and receipts[0]['route']=='target' and receipts[0]['images']==receipts[0]['toolCount']==0
              and sid==receipts[0]['sessionId']==users[0]['sessionId']==prepared[0]['sessionId'] and receipts[0]['model']==prepared[0]['model'] and endings[0]['statusCode']==200
              and any(e['type']=='user/message' and e['matchesStaged'] and e['requestId']==users[0]['source']['rpcId'] for e in durable))
    host_reply=any(e['type']=='assistant/message' and e['matchesFixtureReply'] and not e['interrupted'] for e in durable)
    completed=any(e['type']=='turn/end' and e.get('kind')=='completed' for e in durable)
    # Only export text from allowed, test-owned visible user/assistant/status nodes. Do not dump the accessibility tree.
    diagnostic=[]
    for n in nodes:
        value=n.text or n.name
        if not value or len(value)>240 or re.search(r'https?://|wss?://|token|cookie|authorization|bearer ',value,re.I):continue
        if value in ('你','助手','发生错误','DSH 已连接','发送','停止',sample,expected_reply) or re.search(r'失败|错误|Error|denied|refused|unavailable',value,re.I):diagnostic.append({'text':value,'rect':n.rect})
    result={'exactLoopbackReceipt':bool(received),'committedHostReply':host_reply,'completedTurn':completed,'visibleReplyVerified':bool(visible_reply),
            'sessionStillSelected':chosen,'replySurface':observations,'visibleDiagnostics':diagnostic}
    emit('chat-result',desktopPid=d.main.pid,sessionId=sid,counts=counts(receiver),**result)
    result['pass']=bool(received and host_reply and completed and visible_reply and chosen)
    return result


def establish(stack):
    xvfb,raw_wm,xfixes=sandbox()
    # Real private accessibility exports, no fake registry or window manager; only the product PID is inspected.
    access=sp.Popen(['dbus-daemon','--session','--nofork','--nopidfile','--address=unix:path=/run/f058/access','--print-address=1'],stdout=sp.PIPE)
    stack.callback(stop,access); ax=ready_line(access,4);need(ax.startswith('unix:path=/run/f058/access'),'foreign accessibility bus')
    os.environ.update(AT_SPI_BUS_ADDRESS=ax,QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',QT_ACCESSIBILITY='1')
    sp.run(['xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',ax],check=True)
    ui=W/'ui';ui.mkdir(mode=0o700);gui._private_environment(ui)
    sample='F058 '+uuid4().hex[:10]+' shelf  to  chat  \n  second line';file=W/'own-text.txt';file.write_bytes(sample.encode())
    nativeLog=stack.enter_context((W/'witness.stderr').open('wb'))
    pad=sp.Popen([WITNESS,file],stdout=sp.DEVNULL,stderr=nativeLog);stack.callback(stop,pad)
    def capability():
        need(pad.poll() is None, 'native capability witness exited');return next((r for r in native_rows() if r['e']=='backend'),None)
    native=until(capability,5,'missing native callback')
    bus=dbus.SessionBus(); names=bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus',introspect=False)
    who=dbus.Interface(names,'org.freedesktop.DBus');need(not who.NameHasOwner('org.gxde.Portal') and 'org.gxde.Portal' not in who.ListActivatableNames(),'GXDE Portal is available')
    ident=bus.get_object('org.freedesktop.Notifications','/org/freedesktop/Notifications',introspect=False).get_dbus_method('GetServerInformation','org.freedesktop.Notifications')()
    need(int(who.GetConnectionUnixProcessID(who.GetNameOwner('org.freedesktop.Notifications')))==pad.pid and ident[0]=='F058 private notification display','notification receiver not reachable before product launch')
    # Record a positive control before launching the product. Attribution uses the D-Bus sender PID.
    svc='org.freedesktop.Notifications';notify=dbus.Interface(bus.get_object(svc,'/org/freedesktop/Notifications',introspect=False),svc)
    cal=notify.Notify('F058 witness calibration',dbus.UInt32(0),'','F058 recorder calibration','Private receiver self-check',
                      dbus.Array([],signature='s'),dbus.Dictionary({},signature='sv'),dbus.Int32(1000))
    notify.CloseNotification(dbus.UInt32(cal))
    need(any(r['app']=='F058 witness calibration' and r['visible'] for r in notifies(os.getpid())),'notification positive control failed')
    need(native['qpa']=='xcb' and native['gxdeServiceAbsent'] and native['waylandDisplayAbsent'] and native['taskUnsupported'] and 'No EWMH window manager' in native['taskReason'],'missing authoritative refusal of the X11 window-navigation backend')
    emit('window-navigation-unavailable',xvfbPid=xvfb,qpa=native['qpa'],rootWmProperties=raw_wm,displayExtensions={'XFIXES':xfixes},
         deadlineCheck='before desktop start',gxdeBusOwner=False,gxdeActivatable=False,waylandSocket=False,taskReason=native['taskReason'],
         dragMonitorAvailable=native['dragMonitorAvailable'],dragMonitorIsWindowNavigation=False,taskRows=native['rows'],notificationServerAvailable=True)
    receiver=W/'receiver'; logs=stack.enter_context((W/'host.stderr').open('wb'))
    server=sp.Popen(['/w3/node_modules/node/bin/node','/w5/observe-host.mjs',receiver],cwd=W,stdin=sp.PIPE,stdout=sp.PIPE,stderr=logs)
    def finish():
        server.stdin.close()
        try:server.wait(timeout=5)
        except sp.TimeoutExpired:stop(server)
    stack.callback(finish)
    need(ready_line(server,22)=='PORTAL_HOST_READY','official DSH receiver did not boot')
    priv=receiver/'ready.json';need(priv.stat().st_mode&0o077==0,'login file is not private');ready=json.loads(priv.read_text()); url=urlsplit(ready['launchUrl'])
    need(url.scheme=='http' and url.hostname=='127.0.0.1' and not url.username, 'not an owned loopback host')
    session={'id':ready['targetSessionId'],'title':ready['titles']['target']}
    d=gui._Desktop(APP,WITNESS,ui,{'text':sample},{'launchUrl':ready['launchUrl'],'replyText':ready['reply']},E); stack.callback(d.close)
    d.drag_source=pad
    log=stack.enter_context((W/'desktop.stderr').open('wb'))
    d.main=sp.Popen([APP,'--daemon'],cwd=ui,env=dict(d.env,GXDE_DSH_LAUNCH_URL=ready['launchUrl']),stdout=sp.DEVNULL,stderr=log)
    d.wait('shipping daemon exclusive instance lock',lambda:owned_exe(d.main.pid,APP) and list((d.home/'data').rglob('desktop.lock')),5)
    # Legacy daemon checked after 1.5s. Observe before exposing ANY panel, not only after clicking.
    time.sleep(2.1);emit('daemon-after-legacy-warning-deadline',pid=d.main.pid,alive=d.main.poll() is None,notifyCalls=len(notifies(d.main.pid)))
    forward(d,'chat');d.main_window();d.find('DSH 已连接');d.select(session)
    need(counts(receiver)==EMPTY,'unexpected prior traffic');emit('chat-connected-before-window-request',pid=d.main.pid,exeVerified=owned_exe(d.main.pid,APP),sessionId=session['id'],counts=counts(receiver))
    return d,ready,receiver,session,pad,sample


def verify():
    with ExitStack() as stack:
        d,ready,receiver,sess,pad,sample=establish(stack)
        requests=[]
        for number in (1,2):
            if number==1:
                d.main_window();d.click('传送门')
            else:
                forward(d,'portal')
            xid=visible_portal(d);gate,labels,refresh=visible_grid(d)
            display=gesture(d,number,xid,pad,gate)
            _,after,_=visible_grid(d);display['visibleCrop']=grid_crop(d,xid,gate,'grid-'+str(number))
            emit('explicit-window-request',desktopPid=d.main.pid,entry='chat-toolbar/portal' if number==1 else 'forwarded --portal',
                 labelsBefore=labels,labelsAfter=after,refreshControl=refresh,notifyCalls=len(notifies(d.main.pid)),**display)
            requests.append(display)
            if number==1:
                d.click('隐藏传送门'); d.absent('窗口跃迁区')
        need(d.saved() is None or not d.saved()[1], 'grid navigation staged the drag or changed user content')
        stage_target=d.find('暂存区放置区').rect
        drop=gesture(d,3,xid,pad,stage_target)
        emit('explicit-staging-drop',desktopPid=d.main.pid,portalXid=xid,dropZone=stage_target,
             nativeStatus=drop['nativeStatusAtGate'],entry='Portal 暂存区放置区')
        def shelf():
            data=d.saved();return data[1][0] if data and len(data[1])==1 and data[1][0]['text']==sample else None
        item=d.wait('one persisted local original',shelf);need(item['kind']=='text' and item['mime']=='text/plain','wrong stored type')
        emit('staged',desktopPid=d.main.pid,sessionId=sess['id'],stagedId=item['id'],text=item['text'],mime=item['mime'],counts=counts(receiver))
        # Local content-factory result is distinct from transferring a draft and from remote execution.
        d.find('内容工厂');factory_click(d,'整理首尾空白')
        trimmed='\n'.join(line.strip() for line in sample.split('\n')).strip()
        field=d.find('本地处理结果');d.click('复制结果');actual=private_copy()
        emit('local-factory-result',action='整理首尾空白',visibleResultControl=field.name,copiedResult=actual,
             originalPreserved=bool(shelf()) and shelf()['id']==item['id'],stagedId=item['id'],counts=counts(receiver))
        need(actual==trimmed and trimmed!=sample and shelf()['id']==item['id'] and counts(receiver)==EMPTY,'local factory output or retention mismatch')
        gui._run('xdotool','windowfocus','--sync',xid);d.key('Escape');d.absent('本地处理结果')
        # Use the visible content-factory card, not the staging list's separate chat button.
        factory_click(d,'送入聊天草稿');d.main_window();d.find('选择草稿会话');d.click('选择草稿目标：'+sess['title']);d.click('加入此会话草稿');d.absent('选择草稿会话')
        d.selected(sess);draft=copied_draft(d);need(draft==sample and shelf()['id']==item['id'] and counts(receiver)==EMPTY,'factory did not preserve original/draft locally')
        emit('factory-to-chosen-draft',stagedId=item['id'],sourcePreserved=True,draft=draft,sessionId=sess['id'],counts=counts(receiver))
        chat=session_and_chat(d,ready,receiver,sample,sess,draft)
        warnings=notifies(d.main.pid); topic=[r for r in warnings if any(t in r['title']+r['body'] for t in ('传送门','窗口跃迁','窗口后端','window','Portal','portal'))]
        need(d.main.poll() is None and owned_exe(d.main.pid,APP),'primary exited after repeated requests or reply')
        need(shelf()['id']==item['id'], 'original staging item did not survive chat')
        reached=all(r['reachedOwnedGate'] for r in requests)
        documented=all(r['visibleCrop']['exit']==0 for r in requests)
        result={'scope':'F058 only; private Xvfb/xcb without EWMH WM or GXDE Portal. XFixes drag detection is not a navigation backend. No Wayland fallback or public network.',
                'desktopPid':d.main.pid,'sessionId':sess['id'],'bothWindowGesturesAcknowledgedByPortal':reached,'desktopAliveAtEnd':True,
                'desktopNotifyCount':len(warnings),'unsupportedDesktopNotifyCount':len(topic),'exactlyOneUnsupportedDesktopNotification':len(topic)==1,
                'bothVisibleGridCrops':documented,
                'repeatDistinguishes':'static visible grid labels are not freedesktop Notify; source drag action is not window activation or content receipt',
                'stagingRetained':True,'contentFactoryDraftExact':True,'preSendOutbound':EMPTY,'finalCounts':counts(receiver),'chat':chat}
        # A missing legacy warning is a measured product gap; never abort before testing recovery.
        rc=(0 if len(topic)==1 and chat['pass'] else 2) if reached and documented else 1
        result['strictExit']=rc;(E/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');emit('summary',**result)
        return rc


if __name__=='__main__':
    try: sys.exit(verify())
    except Exception as e:
        # No raw HTTP/DSH errors, login data, console/environment dumps or unfiltered node trees.
        reason=str(e) if isinstance(e,(RuntimeError,AssertionError)) else type(e).__name__
        if re.search(r'https?://|token=|cookie=|Authorization:|dsh-auth',reason,re.I): reason='redacted private runtime failure'
        emit('incomplete',reason=reason[:240]);print('F058 incomplete:',reason[:240],file=sys.stderr);sys.exit(1)
