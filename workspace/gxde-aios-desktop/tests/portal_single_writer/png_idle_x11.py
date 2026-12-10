#!/usr/bin/env python3
"""Installed manual Portal: one real image, native pointer/keyboard, one service write.

Run inside the project-owned bwrap/Xvfb/Openbox/DSH harness, with the file drag
source mounted at /mnt/drag-source. Window PNGs use the real X client rectangle.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess as sp
import sys
import time

from PIL import Image, ImageDraw, ImageGrab, ImageStat

sys.path.insert(0, '/mnt/source/gxde-aios-desktop/tests')
from portal_single_writer import desktop as w
from portal_single_writer.released_geometry import read_json
from attachments.desktop import _Accessibility, _private_environment, _run, _CHECKED

APP = Path('/mnt/install/usr/bin/gxde-aios-desktop')
SOURCE = Path('/mnt/drag-source')
OUT = w.OUTPUT
NAME = 'portal-reference.png'
FOCUSED = 1 << 12


def wait(description, predicate, seconds=12):
    end = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= end:
            raise AssertionError(description)
        time.sleep(.06)


def rectangle(xid):
    raw = _run('xwininfo', '-id', xid)
    assert 'Map State: IsViewable' in raw
    return tuple(int(re.search(r'^\s*'+key+r':\s*(-?\d+)', raw, re.M)[1]) for key in
                 ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))


def owned_window(pid, pattern):
    result = sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(pid),'--name',pattern],capture_output=True,text=True,timeout=3)
    assert result.returncode in (0, 1)
    ids = result.stdout.split()
    assert len(ids) <= 1
    if ids:
        assert int(_run('xdotool','getwindowpid',ids[0])) == pid
        return ids[0]


def point():
    raw = _run('xdotool','getmouselocation','--shell')
    return [int(re.search(r'^'+k+r'=(\d+)$',raw,re.M)[1]) for k in ('X','Y')]


def contains(rect, pos):
    x,y,width,height=rect
    return x<=pos[0]<x+width and y<=pos[1]<y+height


def center(n):
    x,y,width,height=n.rect
    return x+width//2, y+height//2


def run(mode,report):
    os.umask(0o077)
    for ns in ('user','net','mnt','pid'):
        assert os.readlink('/proc/self/ns/'+ns)!=os.environ['W3_OUTER_'+ns.upper()]
    assert {n for _,n in socket.if_nameindex()}=={'lo'} and 'QT_SCALE_FACTOR' not in os.environ
    assert os.environ['HOME']==os.environ['M9_TEST_HOME']=='/mnt/profile/home' and os.environ['DSH_HOME']=='/mnt/profile/dsh'
    for k in ('HOME','DSH_HOME','DSH_AGENTS_HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_STATE_HOME','XDG_DATA_HOME','XDG_RUNTIME_DIR'):
        Path(os.environ[k]).mkdir(mode=0o700,parents=True,exist_ok=True)
    (w.PROFILE/'host').mkdir(mode=0o700); (OUT/'snapshots').mkdir(mode=0o700)
    prefs=Path(os.environ['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop.conf'
    prefs.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    prefs.write_text('[ChatAppearance]\nscheme=dark\nuseBackdrop=false\nreduceMotion=true\n')
    display=re.fullmatch(r':(\d+)',os.environ['DISPLAY'])[1]
    os.environ['GXDE_ATTACHMENT_XVFB_PID']=Path('/tmp/.X'+display+'-lock').read_text().strip()
    os.environ['AT_SPI_BUS_ADDRESS']=os.environ['DBUS_SESSION_BUS_ADDRESS']
    _private_environment(OUT)
    _run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',os.environ['AT_SPI_BUS_ADDRESS'])
    _run('xprop','-root','-f','RESOURCE_MANAGER','8s','-set','RESOURCE_MANAGER','Xft.dpi: 96\n')
    report['dpi']=re.search(r'resolution:\s*([^\n]+)',_run('xdpyinfo'))[1]
    assert '96x96' in report['dpi']
    png=w.PROFILE/NAME
    image=Image.new('RGB',(360,240));draw=ImageDraw.Draw(image)
    for y in range(0,240,24):
        for x in range(0,360,24):
            draw.rectangle((x,y,x+23,y+23),fill=(100,162,204) if (x//24+y//24)%2 else (171,207,112))
    image.save(png); digest=hashlib.sha256(png.read_bytes()).hexdigest(); size=png.stat().st_size
    report['sample']={'name':NAME,'pixels':list(image.size),'bytes':size,'sha256':digest}
    (OUT/'sample.png').write_bytes(png.read_bytes())
    with ExitStack() as stack:
        kids=w.Children(report);stack.callback(kids.cleanup)
        kids.start(['openbox','--sm-disable']);wait('private WM',lambda:'window id #' in _run('xprop','-root','_NET_SUPPORTING_WM_CHECK'))
        # This observer records op on the genuine carrier. No fault gate is armed.
        host=w.Host(kids,'present',1,env=dict(os.environ,W7_PORTAL_SCENE='remove-ack-normal'));stack.callback(host.close)
        acc=_Accessibility();stack.callback(acc.close)
        qt=kids.start([APP,'--portal'],env=dict(os.environ,GXDE_DSH_LAUNCH_URL=host.launch_url))
        assert Path(f'/proc/{qt.pid}/exe').resolve()==APP
        xid=wait('manual Portal XID',lambda:owned_window(qt.pid,'^(传送门|Portal)'))
        report.update(qtPid=qt.pid,xid=xid,elf=hashlib.sha256(APP.read_bytes()).hexdigest())
        def nodes(pid=None):return [n for n in acc.nodes(pid or qt.pid) if n.visible]
        def find(name,pid=None):return wait('visible '+name,lambda:next((n for n in nodes(pid) if n.name==name),None))
        def click(n):_run('xdotool','mousemove',*center(n),'click','1')
        def move(x,y):_run('xdotool','mousemove',x,y)
        def key(stroke):_run('xdotool','key','--clearmodifiers',stroke)
        def tabto(name):
            for count in range(60):
                if any(n.name==name and n.states & FOCUSED for n in nodes()):return count
                key('Tab')
            raise AssertionError('keyboard could not reach '+name)
        wait('authenticated staging GET',lambda:any(r['method']=='GET' and r['path']==w.ROUTE and r.get('status')==200 and r['source']=='qt' for r in host.observe('attached')['requests']))
        find('暂存区放置区')
        report['phase']='native PNG drag'
        src=kids.start([SOURCE,'--drag-file',png],env=os.environ.copy(),protocol=True)
        ready=read_json(src);assert ready['event']=='source-ready' and ready['fileUrl']==png.as_uri() and ready['sourcePid']==src.pid
        source_xid=wait('independent drag source',lambda:owned_window(src.pid,'W4 attachment drag source'))
        _run('xdotool','windowmove',source_xid,30,80,'windowraise',source_xid,'windowactivate','--sync',source_xid)
        origin=center(find('拖入原始文件',src.pid));dest=center(find('暂存区放置区'))
        box=rectangle(xid); assert contains(box,dest) and not contains(rectangle(source_xid),dest)
        report['entryTarget']={'source':rectangle(source_xid),'origin':origin,'portal':box,'dropTarget':dest}
        move(*origin);_run('xdotool','mousedown','1')
        try:
            move(origin[0]+36,origin[1]);offer=read_json(src)
            assert offer['event']=='drag-started' and offer['formats']==['text/uri-list'] and offer['urls']==[png.as_uri()]
            # Approach above the right staging pane, not through the left window-switch gate.
            above=(dest[0],max(2,box[1]-24));move(*above);time.sleep(.12)
            for step in range(1,10):
                move(dest[0],round(above[1]+(dest[1]-above[1])*step/9));time.sleep(.035)
            final=center(find('暂存区放置区'));move(*final);time.sleep(.18)
            report['lastDropTarget']={'rect':rectangle(xid),'point':point(),'controls':[n.name for n in nodes() if n.name]}
            assert contains(rectangle(xid),point())
        finally:_run('xdotool','mouseup','1')
        done=read_json(src);report['incoming']={'ready':ready,'offer':offer,'done':done,'sourceXid':source_xid}
        assert done['event']=='drag-finished' and done['dropAction']=='copy', done
        check_name='选择 '+NAME
        row=find(check_name);report['checkedAfterDrop']=bool(row.states & _CHECKED)
        initial=host.observe('admitted');item,=initial['snapshot']['items'];assert initial['snapshot']['revision']==1
        assert item['kind']=='image' and item['name']==NAME and item['blob']=={'sha256':digest,'byteLength':size}
        originals=[{'itemId':item['id'],'sha256':digest,'byteLength':size}];assert initial['originals']==originals
        if row.states & _CHECKED:
            click(row);wait('local checkbox cleared',lambda:not find(check_name).states & _CHECKED)
        # Move only inside the current real window, away from hover tooltips.
        def inside_point():
            x,y,width,height=rectangle(xid);return (x+width-9,y+8)
        move(*inside_point()); assert contains(rectangle(xid),point())
        def checkpoint(label, photo=False):
            view=host.observe(label); posts=[e for e in view['requests'] if e['method']=='POST' and e['path']==w.ROUTE]
            assert view['snapshot']==initial['snapshot'] and view['originals']==originals
            assert all(e['source']=='qt' and 200<=e['status']<300 and e['op'] in ('stage','bytes') for e in posts), posts
            mutations=[e for e in posts if e['op']!='bytes']
            assert len(mutations)==1 and mutations[0]['expectedRevision']==0 and hashlib.sha256(png.read_bytes()).hexdigest()==digest
            rect=rectangle(xid);ns=nodes();cur=point();row={'name':label,'client':list(rect),'pointer':cur,'inside':contains(rect,cur),'itemId':item['id'],'revision':view['snapshot']['revision'],'originalSha256':originals[0]['sha256'],'posts':len(posts),'selected':any(n.name==check_name and n.states&_CHECKED for n in ns),'controls':[n.name for n in ns if n.name], 'focus':_run('xdotool','getwindowfocus')}
            row.update(writes=len(mutations), operations=[(e['op'], e['expectedRevision']) for e in posts])
            if photo:
                with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as im:
                    x,y,wi,ht=rect; assert x>=0 and y>=0 and x+wi<=im.width and y+ht<=im.height
                    frame=im.crop((x,y,x+wi,y+ht)); assert ImageStat.Stat(frame.convert('L')).mean[0]<128
                    dest=OUT/(label+'.png');frame.save(dest);row['image']={'file':dest.name,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'size':list(frame.size)}
            report['checkpoints'].append(row);w.save(OUT/'result.json',report);return row
        time.sleep(.55);entry=checkpoint('entered',True);assert entry['inside'] and not entry['selected'] and src.poll() is None
        stable=point()
        # Close only the source using its normal top-level close, without moving the pointer.
        _run('wmctrl','-ic',hex(int(source_xid))) if shutil_available('wmctrl') else _run('xdotool','windowactivate','--sync',source_xid,'key','--clearmodifiers','alt+F4')
        report['sourceExit']=kids.finish(src,'source normal close');assert report['sourceExit']==0 and point()==stable
        time.sleep(.55);closed=checkpoint('source-exited-inside');assert closed['inside'] and closed['client']==entry['client']
        move(12,12);time.sleep(1.05);idle=checkpoint('idle-outside',True);assert not idle['inside'] and not idle['selected']
        report['modeObserved']={'entered':entry['client'][2:],'idle':idle['client'][2:],'nativeChanged':entry['client'][2:]!=idle['client'][2:]}
        if mode=='candidate':
            assert not report['checkedAfterDrop'], 'External admission checked the PNG without a user selection'
            assert entry['client'][2:]==[420,260] and idle['client'][2:]==[320,116], report['modeObserved']
            assert '内容工厂' in entry['controls'] and '窗口跃迁区' in entry['controls'] and '内容工厂' not in idle['controls'] and '窗口跃迁区' not in idle['controls']
        _run('xdotool','windowactivate','--sync',xid);move(*inside_point());time.sleep(.45)
        if mode == 'candidate':
            chips = ['预览图片', '保存图片…', '提取文字', '生成描述', '添加到待办']
            boxes = {name: find(name).rect for name in chips}
            centers = [(x + w//2, y + h//2) for x, y, w, h in boxes.values()]
            assert centers[0][1] == centers[1][1] == centers[2][1] < centers[3][1] == centers[4][1]
            assert centers[0][0] == centers[3][0] < centers[1][0] == centers[4][0] < centers[2][0]
            ask = find('问问小埃同学').rect
            assert all(b[0]+b[2] <= ask[0] and ask[1] <= b[1] and b[1]+b[3] <= ask[1]+ask[3] for b in boxes.values())
            assert '复制原件' not in entry['controls']
            report['defaultImageActions'] = boxes
        checked=find(check_name);assert checked.enabled;report['returnTabSteps']=tabto(check_name);key('space');wait('keyboard selection',lambda:find(check_name).states&_CHECKED);key('space');wait('keyboard deselection',lambda:not find(check_name).states&_CHECKED);checkpoint('keyboard-return')
        if mode == 'candidate':
            def expand():
                move(*inside_point())
                wait('returned to expanded staging and factory', lambda: rectangle(xid)[2] == 420 and
                     any(n.name == '内容工厂' for n in nodes()) and find(check_name).enabled)
            def outside_with(surface, still_open):
                original = rectangle(xid)
                move(12, 12)
                time.sleep(.7)  # past the idle deadline; no further window or focus request
                assert still_open(), surface + ' closed during pointer leave'
                assert rectangle(xid) == original and not contains(original, point()), surface + ' changed the owner geometry'
                hit = checkpoint(surface)
                assert '内容工厂' in hit['controls'] and hit['writes'] == 1
            expand()
            tabto(check_name); key('Menu')
            def menu_shown():
                return any(n.visible and n.enabled for n in acc.nodes(qt.pid, menu_item='复制原件'))
            wait('native keyboard row menu', menu_shown)
            outside_with('menu-held-outside', menu_shown)
            key('Escape');wait('row menu dismissed by user', lambda: not menu_shown())
            expand()
            if find(check_name).states & _CHECKED:
                tabto(check_name);key('space')
                wait('one unchecked retained image',lambda: not find(check_name).states & _CHECKED)
            tabto('预览 '+NAME);key('space')
            def preview_image():
                return any(n.name == '原图预览：'+NAME for n in nodes()) and bool(owned_window(qt.pid, '^暂存内容预览'))
            wait('real decoded PNG preview', preview_image)
            outside_with('preview-held-outside', preview_image)
            key('Escape');wait('user dismissed preview', lambda: not preview_image())
            wait('idle summary after preview dismissal', lambda: rectangle(xid)[2:] == (320, 116))
            expand()
            grip=find('拖出原始内容 '+NAME);start=center(grip); box=rectangle(xid)
            assert contains(box, start)
            # Read only the native selection owner on the already-attested private server.
            # This distinguishes a real QDrag from a pressed mouse that never started a drag.
            import ctypes as ct
            xlib=ct.CDLL('libX11.so.6');xlib.XOpenDisplay.argtypes=[ct.c_char_p];xlib.XOpenDisplay.restype=ct.c_void_p
            xlib.XInternAtom.argtypes=[ct.c_void_p,ct.c_char_p,ct.c_int];xlib.XInternAtom.restype=ct.c_ulong
            xlib.XGetSelectionOwner.argtypes=[ct.c_void_p,ct.c_ulong];xlib.XGetSelectionOwner.restype=ct.c_ulong
            xlib.XCloseDisplay.argtypes=[ct.c_void_p]
            display=xlib.XOpenDisplay(None);assert display;stack.callback(xlib.XCloseDisplay,display)
            xdnd=xlib.XInternAtom(display,b'XdndSelection',0);owner=lambda: int(xlib.XGetSelectionOwner(display,xdnd))
            before_owner=owner();move(*start);_run('xdotool','mousedown',1)
            try:
                move(start[0]-25,start[1]);move(start[0]-34,start[1]); drag_owner=wait('owned ongoing file drag',lambda:owner() if owner() and owner()!=before_owner else None)
                outside_with('outgoing-drag-held-outside',lambda:owner()==drag_owner)
                # Do not clear modifiers: xdotool also releases the held mouse button.
                _run('xdotool', 'key', 'Escape')
            finally:_run('xdotool','mouseup',1)
            report['cancelledNativeDrag']={'selectionOwnerBefore':before_owner,'selectionOwnerDuring':drag_owner,'userCancelled':True}
            def after_cancel():
                rect = rectangle(xid)
                report['postCancelObservation'] = {'rect': list(rect), 'pointer': point(), 'inside': contains(rect, point()),
                    'owner': owner(), 'controls': [node.name for node in nodes() if node.name],
                    'focus': _run('xdotool','getwindowfocus')}
                return rect[2:] == (320, 116)
            wait('idle layout after cancelled drag', after_cancel)
            checkpoint('after-drag-cancel')
            expand();tabto(check_name);key('space');wait('return by keyboard still selects same original',lambda:find(check_name).states & _CHECKED)
            key('space');wait('keyboard return does not persist selection',lambda:not find(check_name).states & _CHECKED)
            checkpoint('final-retained')
        key('Escape');wait('manual window dismissed',lambda:qt.poll() is not None or not owned_window(qt.pid,'^(传送门|Portal)'));host.close();report['qtCleanup']=kids.terminate(qt,'after genuine manual dismissal')
    report.update(status='passed',phase='complete')


def shutil_available(name):
    import shutil
    return shutil.which(name) is not None


if __name__=='__main__':
    mode=sys.argv[1];assert mode in ('baseline','candidate');report={'mode':mode,'status':'failed','phase':'setup','children':[],'checkpoints':[]}
    try:run(mode,report)
    except BaseException as err: report['error']=str(err);raise
    finally:w.save(OUT/'result.json',report)
