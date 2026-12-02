#!/usr/bin/python3
"""Measure one default drag-to-map interval; inspect, but never manufacture, preference controls."""
from contextlib import ExitStack
from pathlib import Path
import json
import os
import re
import select
import subprocess as sp
import time

import dbus
from PIL import Image
import desktop as gui
import panel_fixture as fx  # sandbox attestation and the existing opaque, independent Qt drag source only

E = Path('/evidence')
APP = '/w5/desktop'


def line(proc, timeout):
    fx.require(select.select([proc.stdout], [], [], timeout)[0], 'private observer did not reply')
    data = proc.stdout.readline(2048)
    fx.require(data.endswith(b'\n'), f'incomplete observer record (exit={proc.poll()})')
    return data


def windows(pid, title):
    pattern='^'+re.escape(title)+r'( [—–-] '+re.escape('GXDE AIOS 桌面工作台')+r')?$'
    found = sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(pid),'--name',pattern],
                   text=True,stdout=sp.PIPE,stderr=sp.DEVNULL,timeout=2)
    fx.require(found.returncode in (0,1), 'cannot query private X windows')
    return [int(v) for v in found.stdout.split()]


def capture(xid, pid, rect, filename):
    fx.require(int(fx.run('xdotool','getwindowpid',xid)) == pid, 'refusing capture of another client')
    x,y,w,h = map(int,rect); win=fx.native(xid); _,_,ww,wh=win['rect']
    fx.require(win['viewable'] and 0<=x<x+w<=ww and 0<=y<y+h<=wh and w<=1000 and h<=450, 'unbounded or unmapped crop')
    fx.run('import','-silent','-window',hex(xid),'-crop',f'{w}x{h}+{x}+{y}','+repage',E/filename)
    with Image.open(E/filename) as im:
        lo,hi=im.convert('L').getextrema()
        fx.require(im.size==(w,h) and hi-lo>20, 'private UI crop did not contain visible foreground pixels')
    return {'xid':xid,'clientLocal':[x,y,w,h],'png':filename}


def settings(app, env, access, log):
    # Use the normal CLI intent; do not write preferences to create an artificial control.
    f=sp.run([APP,'--chat'],env=env,stdout=log,stderr=log,timeout=6)
    fx.require(f.returncode==0 and app.poll() is None, 'could not open settings in the original process')
    title='GXDE AIOS · 桌面工作台'
    def unique_main():
        ids=windows(app.pid,title); fx.require(len(ids)<=1,'ambiguous workspace'); return ids[0] if ids else None
    xid=fx.until(unique_main,'shipping workspace not mapped',6)
    fx.require(int(fx.run('xdotool','getwindowpid',xid))==app.pid,'wrong workspace owner')
    def nodes(): return [n for n in access.nodes(app.pid) if n.visible]
    def named(name, action=False):
        return next((n for n in nodes() if n.name==name and (not action or (n.enabled and 'Action' in n.interfaces))),None)
    button=fx.until(lambda:named('连接 DSH',True),'connection/settings toolbar entry not visible',6)
    x,y,w,h=button.rect; fx.run('xdotool','mousemove',x+w//2,y+h//2,'click',1)
    tab=fx.until(lambda:named('引擎连接'),'settings tab not opened',5)
    px,py,pw,ph=fx.native(xid)['rect']
    tx,ty,tw,th=tab.rect
    fx.require(px<=tx+tw//2<px+pw and py<=ty+th//2<py+ph,'settings tab outside the owned workspace')
    # The login field need not appear in the AT-SPI tree. The shipping modal is
    # centred over this workspace; wheel from its content, not the tab or a text field.
    cx,cy=px+pw//2,py+ph//2
    fx.require(cy>ty+th,'workspace centre is not below the settings tab')
    fx.run('xdotool','mousemove',cx,cy,'click','--repeat',16,'--delay',30,5)
    names=('桌面集成','全屏时隐藏传送门','选择旧 config.ini')
    def coverage():
        visible=nodes(); found={s:next((n for n in visible if n.name==s),None) for s in names}
        return (visible,found) if all(found.values()) else None
    try:
        visible,controls=fx.until(coverage,'desktop integration controls not exposed after scrolling',4)
    except AssertionError:
        observed=[{'name':n.name,'rect':list(n.rect),'visible':n.visible,'interfaces':sorted(n.interfaces)}
                  for n in access.nodes(app.pid) if n.name]
        (E/'settings-tree.json').write_text(json.dumps(observed,ensure_ascii=False,indent=2)+'\n')
        w,h=min(740,pw),min(450,ph)
        capture(xid,app.pid,[(pw-w)//2,min(ph-h,(ph-h)//2+65),w,h],'settings-after-scroll.png')
        raise
    fx.require('Action' in controls[names[1]].interfaces and 'Action' in controls[names[2]].interfaces,'unexpected controls in desktop integration section')
    r=[n.rect for n in controls.values()]
    x0=max(px,min(x for x,_,_,_ in r)-4); y0=max(py,min(y for _,y,_,_ in r)-4)
    x1=min(px+pw,max(x+w for x,_,w,_ in r)+4); y1=min(py+ph,max(y+h for _,y,_,h in r)+4)
    crop=capture(xid,app.pid,[x0-px,y0-py,x1-x0,y1-y0],'desktop-integration.png')
    # Scope the negative finding to this frozen UI. Do not infer controls from a config filename or use the fullscreen checkbox as a substitute.
    candidates=sorted({n.name for n in visible if ('Action' in n.interfaces or 'Value' in n.interfaces) and
                       re.search(r'快捷入口|拖[拽动].*(?:唤起|弹出|延迟|延时)|(?:延迟|延时).*(?:显示|唤起)|自动.*(?:传送门|浮层)',n.name)})
    return {'path':'工作台 → 连接 DSH → 引擎连接 → 桌面集成','visibleControls':{s:list(controls[s].rect) for s in names},
            'matchingGlobalSwitchOrDelayControls':candidates,'crop':crop,'settingsEdited':False}


def measure(result,stack):
    xvfb=fx.attest(); work=Path('/tmp/f032-timing'); work.mkdir(mode=0o700)
    log=stack.enter_context((E/'runtime.log').open('wb'))
    accessbus=fx.start(stack,'dbus-daemon','--session','--nofork','--nopidfile','--address=unix:path=/run/f032/a11y','--print-address=1',stdout=sp.PIPE,stderr=log)
    address=line(accessbus,4).decode().strip(); fx.require(address.startswith('unix:path=/run/f032/a11y'),'unexpected accessibility endpoint')
    os.environ.update(AT_SPI_BUS_ADDRESS=address,QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',QT_ACCESSIBILITY='1')
    fx.run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',address); gui._private_environment(work)
    wm=fx.start(stack,'openbox','--sm-disable',stdout=log,stderr=log)
    fx.until(lambda:'window id #' in fx.run('xprop','-root','_NET_SUPPORTING_WM_CHECK'),'private window manager not ready')
    bus=dbus.SessionBus(); fx.require(not bus.name_has_owner('org.gxde.Portal') and 'org.gxde.Portal' not in bus.list_activatable_names(),'unexpected native Portal service')
    env=dict(os.environ, XDG_CONFIG_HOME=str(work/'config'),XDG_DATA_HOME=str(work/'data'),XDG_CACHE_HOME=str(work/'cache'))
    for k in ('XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_CACHE_HOME'): Path(env[k]).mkdir(mode=0o700)
    fx.require(not os.getenv('GXDE_DSH_LAUNCH_URL') and not list((work/'data').iterdir()),'not a fresh unpaired profile')
    app=fx.start(stack,APP,'--daemon',env=env,stdout=log,stderr=log)
    fx.until(lambda:fx.owned(app.pid,APP),'frozen primary not ready')
    access=gui._Accessibility();stack.callback(access.close);fx.until(lambda:access._root(app.pid),'private Qt client not ready')
    if os.environ['F032_CASE']=='settings':
        result['settings']=settings(app,env,access,log)
        candidates=result['settings']['matchingGlobalSwitchOrDelayControls']
        result.update(observationComplete=True,gestureCount=0,
                      globalOnOffComparison='NOT RUN: no identified switch' if not candidates else 'NOT RUN: candidate needs functional verification',
                      configurableDelayComparison='NOT RUN: no identified delay selector' if not candidates else 'NOT RUN: candidate needs functional verification')
        return
    # The private bus connection can precede the production event loop. A forwarded
    # daemon intent acknowledges readiness without manually opening the window under test.
    fence=sp.run([APP,'--daemon'],env=env,stdout=log,stderr=log,timeout=5)
    fx.require(fence.returncode==0 and app.poll() is None, 'primary did not acknowledge the daemon intent')
    portal_title='传送门 · GXDE AIOS';fx.require(not windows(app.pid,portal_title),'unexpected Portal mapping before input')
    pad=fx.Pad(stack,log)
    sx,sy,sw,sh=fx.native(pad.xid)['rect'];sx+=sw//2;sy+=sh//2
    fx.run('xdotool','mousemove',sx,sy)
    clock=fx.start(stack,'/w5/clock',str(app.pid),str(pad.proc.pid),stdin=sp.PIPE,stdout=sp.PIPE,stderr=log,bufsize=0)
    fx.require(json.loads(line(clock,3))=={'e':'ready'}, 'timing observer not armed')
    result['environment']={'xvfbPid':xvfb,'wmPid':wm.pid,'desktopPid':app.pid,'dragPid':pad.proc.pid,'sourceWindow':pad.xid,'gxdeServicePresent':False,'remoteConfigured':False}
    fx.run('xdotool','mousedown',1)
    try:
        fx.until(lambda:pad.find('press 1'),'no press on fixture pad')
        fx.run('xdotool','mousemove',sx+36,sy)
        fx.until(lambda:pad.find('exec 1'),'own Qt drag did not start')
        def identified_panel():
            ids=windows(app.pid,portal_title)
            fx.require(len(ids)<=1,'ambiguous visible Portal')
            if not ids: return None
            panel=fx.native(ids[0]);return ids[0] if panel['viewable'] and panel['overrideRedirect'] else None
        xid=fx.until(identified_panel,'no identifiable automatic Portal while held',5)
        result['observedWindow']={'xid':xid,'title':fx.run('xdotool','getwindowname',xid)}
        clock.stdin.write(f'{xid}\n'.encode());clock.stdin.flush()
        t=json.loads(line(clock,9));fx.require(clock.wait(1)==0 and t['e']=='measured' and t['desktopPid']==app.pid and t['sourcePid']==pad.proc.pid, 'not the attributed owner/map event pair')
        fx.require(0<=t['lowerMs']<=t['upperMs']<=8000 and ((t['followingMarkerMs']-t['xdndServerMs'])&0xffffffff)==t['upperMs'],'invalid X-server time bracket')
        fx.require(t['panelXid']==xid and xid in windows(app.pid,portal_title),'visible Portal does not match the bracketed event')
        result['mapInterval']=t
        fx.until(lambda:any(n.visible and n.name=='添加文本' for n in access.nodes(app.pid)),'no controls exposed in the automatic Portal')
        result['laterVisibleHeader']=capture(xid,app.pid,[18,14,275,58],'mapped-portal-header.png')
        fx.require(not any((work/'data').rglob('desk.json')) or all(not json.loads(f.read_text())['items'] for f in (work/'data').rglob('desk.json')),'staging was not empty')
        fx.run('xdotool','mousemove',3,1150)
    finally:
        fx.run('xdotool','mouseup',1)
    source=pad.done(1); result['sourceAfterRelease']=source
    fx.require(source['sourceSummary']=='source-summary 1 0 0','unexpected retrieval or still-active source')
    result.update(observationComplete=True,gestureCount=1,payloadRequests=0,
                  timingBoundary='X-server millisecond ticks: actual XFixes owner-change to MapNotify bracket, not first paint or a configured delay')


if __name__=='__main__':
    data={'case':'F032','scope':'isolated X11/XFixes; default native drag-to-map observation and frozen production settings',
          'observationComplete':False,'firstPaintTimed':False,'crossDeviceAuthorizationVerified':False}
    try:
        with ExitStack() as stack:measure(data,stack)
    except Exception as exc:
        data['error']=str(exc);raise
    finally:
        (E/'result.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
        print('F032 popup:',json.dumps({k:data.get(k) for k in ('observationComplete','mapInterval','globalOnOffComparison','configurableDelayComparison','error')},ensure_ascii=False),flush=True)
