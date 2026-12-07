#!/usr/bin/env python3
"""F052: a manual Portal must not follow the pointer or take focus on fullscreen exit."""
from contextlib import ExitStack
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import sysconfig
from types import SimpleNamespace

from live_display_x11 import (A, B, PREFIX, XR, Host, LiveWindow, Outputs, active_outputs,
                              host_api as h, inside, line, require, run, until, _CHECKED)

FULL = '_NET_WM_STATE_FULLSCREEN'
MAX = {'_NET_WM_STATE_MAXIMIZED_HORZ', '_NET_WM_STATE_MAXIMIZED_VERT'}
PIN = '固定传送门面板'


def client(pid, title):
    result = sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(pid),'--name','^'+title],
                    capture_output=True,text=True,timeout=3)
    require(result.returncode in (0,1), 'Could not query the owned window')
    ids = result.stdout.split()
    require(len(ids) <= 1, 'Ambiguous owned window')
    return int(ids[0]) if ids else None


def geometry(xid):
    text = run('xwininfo','-id',xid)
    rect = [int(re.search(r'^\s*'+name+r':\s*(-?\d+)',text,re.M)[1]) for name in
            ('Absolute upper-left X','Absolute upper-left Y','Width','Height')]
    return rect, 'Override Redirect State: yes' in text


def actor_windows(children, outputs):
    result = {}
    script = h.PROFILE / 'fullscreen-peer.tcl'
    script.write_text('wm title . [lindex $argv 0]\nwm geometry . 350x330\n'
                      'label .label -text [lindex $argv 0]; pack .label\n'
                      'update; puts [winfo id .]; flush stdout\n')
    for output in (A,B):
        title = 'F052 owned ' + output
        child = children.start(['/usr/bin/wish', script, title], protocol=True)
        inner = int(line(child.stdout.fileno(), 5), 16)
        require(Path(f'/proc/{child.pid}/exe').samefile('/usr/bin/wish'), 'Wrong peer executable')
        def managed_window():
            managed = {int(v, 16) for v in re.findall(r'0x[0-9a-fA-F]+', run('xprop', '-root', '_NET_CLIENT_LIST'))}
            xid = inner
            while xid and xid not in managed:
                parent = re.search(r'Parent window id:\s*(0x[0-9a-fA-F]+)', run('xwininfo', '-id', xid, '-children'))
                if not parent: return None
                xid = int(parent[1], 16)
            return xid if xid and run('xdotool', 'getwindowname', xid) == title else None
        xid = until(managed_window, 'Owned peer did not map as a managed top-level')
        x,y,_,_ = outputs[output]
        run('xdotool','windowmove',xid,x+110,y+120)
        until(lambda:inside(geometry(xid)[0],outputs[output]), 'Peer on wrong output')
        result[output] = xid
    return result


def panel_view(ui):
    xid = client(ui.app.pid,'传送门')
    qt = ui.qt(); screens = {s['name']:s['logical'] for s in qt['screens']}; win = qt.get('window')
    if xid is None or win is None:
        return {'xid':xid,'window':win,'screens':screens,'rect':None}
    rect, override = geometry(xid)
    return {'xid':xid, 'window':win,'screens':screens,'rect':rect,'overrideRedirect':override}


def peer_state(peers, outputs):
    state = {}
    for output,xid in peers.items():
        flags = set(re.findall(r'_NET_WM_STATE_[A-Z_]+',run('xprop','-id',xid,'_NET_WM_STATE')))
        rect,_ = geometry(xid)
        state[output] = {'xid':xid,'rect':rect,'fullscreen':FULL in flags,'maximized':sorted(flags & MAX),
                         'insideOutput':inside(rect,outputs[output])}
    return state


def writes(observation):
    return [r for r in observation['requests'] if r['path']==h.ROUTE and r['method'] not in ('GET','HEAD')]


def exercise(case, outputs, children, host, ui, report):
    pinned = case == 'pinned'; output = A if pinned else B
    selected = until(lambda:ui.control(PIN),'Panel pin unavailable')
    if bool(selected.states & _CHECKED) != pinned: ui.click(PIN)
    until(lambda:(n:=ui.control(PIN)) and bool(n.states & _CHECKED)==pinned, 'Wrong panel pin')
    if not pinned: ui.stage()
    before=host.observe('initial'); original=before['snapshot']; original_writes=writes(before)
    require((original['revision'],len(original['items']),len(original_writes))==((0,0,0) if pinned else (1,1,1)), 'Wrong service precondition')
    if not pinned:
        require(original['items'][0]['text']==ui.text and original_writes[0]['source']=='qt' and original_writes[0]['status']==200, 'No shipping UI save acknowledgment')
    report['snapshotBefore']=original
    peers=actor_windows(children,outputs)
    ox,oy,_,_=outputs[output]; pos=[ox+610,oy+380]
    run('xdotool','windowmove',ui.xid,*pos)
    def placed():
        view=panel_view(ui)
        return view if view['rect'] and view['rect'][:2]==pos and view['window']['screen']==output and not view['overrideRedirect'] else None
    initial=until(placed,'Manual placement did not settle'); expected=initial['rect'];report['initial']=initial
    require(initial['screens']==outputs and inside(expected,outputs[output]),'Qt and RandR topology do not agree')
    def activate(which):
        rect,_=geometry(peers[which]); run('xdotool','mousemove',rect[0]+40,rect[1]+60,'windowactivate','--sync',peers[which])
    def step(label, who, *, full=False, maximized=False, visible):
        def settled():
            rows=peer_state(peers,outputs); active=int(run('xdotool','getactivewindow')); focus=int(run('xdotool','getwindowfocus'))
            if not all(r['insideOutput'] for r in rows.values()) or rows[A]['fullscreen']!=full or rows[B]['fullscreen']:return None
            if full and rows[A]['rect']!=outputs[A]:return None
            if rows[B]['maximized']!=sorted(MAX if maximized else ()):return None
            return (rows,active,focus) if active==focus==peers[who] else None
        rows,active,focus=until(settled,'Peer flags, output or focus mismatch: '+label)
        def showing():
            v=panel_view(ui)
            return v if (bool(v['window'])==visible and bool(v['xid'])==visible and bool(v['rect'])==visible) else None
        panel=until(showing,'Panel visibility mismatch: '+label)
        require(panel['screens']==outputs and active_outputs()==outputs, 'Output topology changed')
        snap=host.observe(label); require(snap['snapshot']==original and writes(snap)==original_writes,'Staging changed: '+label)
        same_place = not visible or (panel['rect']==expected and panel['window']['screen']==output
                                     and not panel['overrideRedirect'])
        if visible:
            pin = until(lambda: ui.control(PIN), 'Missing panel pin after transition')
            require(bool(pin.states & _CHECKED) == pinned, 'Panel pin changed: '+label)
            if not pinned:
                until(lambda:(item:=ui.control(ui.labels['row'])) and item.states & _CHECKED,
                      'Original staged row not selected: '+label)
        focus_after=int(run('xdotool','getwindowfocus')); active_after=int(run('xdotool','getactivewindow'))
        require((active_after,focus_after)==(active,focus),'Panel stole focus: '+label)
        row={'stage':label,'foreground':who,'active':active,'inputFocus':focus,'peers':rows,'panel':panel,'visible':visible,
             'pointer':run('xdotool','getmouselocation','--shell'),'restoredInPlace':same_place,'snapshotUnchanged':True,
             'itemIds':[v['id'] for v in original['items']],'revision':original['revision'],'writeCount':len(original_writes)}
        report['steps'].append(row); h.save(h.OUTPUT/'result.json',report)
    activate(A);step('normal-a',A,visible=True)
    run('xdotool','key','alt+F11');step('foreground-full',A,full=True,visible=False)
    activate(B);step('background-full',B,full=True,visible=True)
    run('xdotool','key','alt+F10');step('maximized-b',B,full=True,maximized=True,visible=True)
    activate(A);step('return-to-full',A,full=True,maximized=True,visible=False)
    run('xdotool','key','alt+F11');step('exit-full',A,maximized=True,visible=True)
    require(all(r['restoredInPlace'] for r in report['steps']), 'Restored panel changed its manual position, size or output')


def main():
    case=os.environ['W7_PORTAL_SCENE'].removeprefix('fullscreen-');report={'case':case,'status':'failed','children':[],'steps':[]}
    try:
        require(case in ('pinned','staged') and not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY') and
                all(os.readlink('/proc/self/ns/'+n)!=os.environ['W3_OUTER_'+n.upper()] for n in ('user','net','pid','mnt')),'Use the private launcher')
        os.environ['GXDE_TEST_XORG_LIBDIR']=str(PREFIX/'lib'/sysconfig.get_config_var('MULTIARCH'))
        cfg=Path(os.environ['XDG_CONFIG_HOME']); (cfg/'openbox').mkdir(mode=0o700); (cfg/'GXDE').mkdir(mode=0o700)
        (cfg/'openbox/rc.xml').write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><keyboard>'
            '<keybind key="A-F10"><action name="ToggleMaximize"/></keybind><keybind key="A-F11"><action name="ToggleFullscreen"/></keybind>'
            '</keyboard></openbox_config>')
        # Fixture preference only; neither state transitions nor observations come from settings.
        (cfg/'GXDE/gxde-aios-desktop.conf').write_text('[panel]\nhideOnFullscreen=true\n')
        with ExitStack() as stack:
            options=SimpleNamespace(xrandr=XR,xorg=PREFIX/'lib/xorg/Xorg',modules=PREFIX/'lib/xorg/modules',artifacts=h.OUTPUT)
            Outputs(options,h.PROFILE/'x11',stack); outputs=active_outputs();report['outputs']=outputs
            require(set(outputs)=={A,B}, 'Two simultaneous RandR outputs required')
            children=h.Children(report); stack.callback(children.cleanup)
            address='unix:path='+str(h.PROFILE/'x11/access-bus'); bus=children.start(['dbus-daemon','--session','--nofork','--nopidfile','--address='+address,'--print-address=1'],protocol=True)
            observed=line(bus.stdout.fileno(),4);require(observed.startswith(address),'Not a private accessibility bus')
            os.environ['AT_SPI_BUS_ADDRESS']=observed;run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',observed)
            import dbus
            require(not dbus.SessionBus().name_has_owner('org.gxde.Portal'),'This test requires the EWMH backend')
            host=Host(children,'present',1); stack.callback(host.close); ui=LiveWindow(stack,children,host)
            exercise(case, outputs, children, host, ui, report)
        require(not any(r.get('forcedKill') for r in report['children']),'Forced fixture cleanup')
        report['status']='passed'
    except Exception as err:
        report['error']={'type':type(err).__name__,'reason':str(err) if isinstance(err,AssertionError) else 'Private witness failed',
                         'line':__import__('traceback').extract_tb(err.__traceback__)[-1].lineno}
    h.save(h.OUTPUT/'result.json',report);print(report['status'],report.get('error',{}),flush=True)
    return int(report['status']!='passed')


if __name__=='__main__': sys.exit(main())
