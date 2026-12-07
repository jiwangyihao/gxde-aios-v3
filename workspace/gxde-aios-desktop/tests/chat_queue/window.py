#!/usr/bin/env python3
"""Keyboard-only queue row selection and editing on an installed --chat window.

Run via run-isolated.sh. The X server, clipboard, host, profile and messages are
private to this run. Never persist an authenticated launch URL or user input.
"""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import re
import select
import socket
import subprocess as sp
import sys
import time

from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _Accessibility, _private_environment, _run
from attachments.verify import boot_display, line, require, stop

ROOT = Path('/work')
OUT = Path('/receipts')
APP = Path('/app/gxde-aios-desktop')
CLIP = '/app/clipboard'
FOCUSED = 1 << 12
SCREEN = (640, 480)


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def until(label, probe, timeout=8):
    end = time.monotonic() + timeout
    while True:
        result = probe()
        if result:
            return result
        require(time.monotonic() < end, label)
        time.sleep(.05)


def bounds(xid):
    raw = _run('xwininfo', '-id', xid)
    require('IsViewable' in raw, 'window-not-visible')
    x, y, w, h = (int(re.search(r'^\s*' + k + r':\s*(-?\d+)', raw, re.M)[1]) for k in
                  ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))
    return (x, y, x+w, y+h)


def contained(rect, box):
    x, y, w, h = rect
    return w > 0 and h > 0 and box[0] <= x < x+w <= box[2] and box[1] <= y < y+h <= box[3]


def owned_window(pid, title):
    found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(pid), '--name', '^'+re.escape(title)+'$'],
                   text=True, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=3)
    require(found.returncode in (0, 1), 'cannot-inspect-application-window')
    ids = found.stdout.split()
    require(len(ids) <= 1, 'ambiguous-application-window')
    return ids[0] if ids else None


def visible_tail(xid, path, first, last):
    area = bounds(xid)
    with ImageGrab.grab(bbox=area, xdisplay=os.environ['DISPLAY']) as image:
        image.save(path)
        # OCR works on a copy; the evidence image is the unannotated native window.
        with image.resize((image.width*2, image.height*2)) as enlarged:
            pixels = io.BytesIO()
            enlarged.save(pixels, format='PNG')
    text = sp.run(['tesseract', 'stdin', 'stdout', '-l', 'eng', '--psm', '6'], input=pixels.getvalue(),
                  stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=10, check=True).stdout.decode()
    words = ' '.join(text.upper().split())
    require(last in words and first not in words, 'tail-not-uniquely-visible')
    return {'image': path.name, 'clientBounds': area, 'tail': last, 'headAbsent': True}


def exercise(report, stack):
    require(Path.cwd() == ROOT and not any(k in os.environ for k in ('DISPLAY','WAYLAND_DISPLAY','XAUTHORITY'))
            and {n for _, n in socket.if_nameindex()} == {'lo'}, 'private-loopback-seat-required')
    for ns in ('mnt','pid','net'):
        require(os.readlink('/proc/self/ns/'+ns) != os.environ['QUEUE_OUTER_'+ns.upper()], 'private-namespace-required')
    host_home = ROOT/'host'; host_home.mkdir(mode=0o700)
    node = '/runtime/node_modules/node/bin/node'
    host = sp.Popen([node, str(Path(__file__).with_name('host.mjs')), '/runtime'], cwd=host_home,
                    env=dict(os.environ, HOME=str(host_home), USERPROFILE=str(host_home),
                             DSH_HOME=str(host_home/'dsh'), DSH_AGENTS_HOME=str(host_home/'agents')),
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
    stack.callback(stop, host)
    ready = json.loads(line(host.stdout.fileno(), 30))
    require(ready.get('ready') is True, 'native-host-start-'+str(ready.get('stage','unknown')))
    initial = ready['items']; guard, target = initial
    require(guard['id'] != target['id'] and guard['text'] != target['text'] and not ready['writes'], 'distinct-queue-required')
    report.update(initial=initial, sessionId=ready['sessionId'], screen=SCREEN, hostPid=host.pid)
    def observe():
        host.stdin.write(b'observe\n'); host.stdin.flush()
        value = json.loads(line(host.stdout.fileno(), 8))
        require('items' in value and value['prompts'] == value['inference'] == value['tools'] == 0, 'unexpected-host-activity')
        return value

    boot_display(stack, ROOT, isolated_socket_dir=True, screen_size=SCREEN)
    _private_environment(ROOT)
    app = sp.Popen([str(APP), '--data-dir', str(ROOT/'desktop'), '--chat'], cwd=ROOT,
                   env=dict(os.environ, GXDE_DSH_LAUNCH_URL=ready['launchUrl']),
                   stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    stack.callback(stop, app)
    access = _Accessibility(); stack.callback(access.close)
    main = until('native-chat-main', lambda: next(
        (x for title in ('GXDE AIOS · Desktop workspace', 'GXDE AIOS · 桌面工作台')
         if (x := owned_window(app.pid, title))), None), 15)
    require(os.path.samefile(Path('/proc')/str(app.pid)/'exe', APP), 'wrong-desktop-binary')
    _run('xdotool','windowactivate','--sync',main)
    main_box = bounds(main)
    require(contained((main_box[0],main_box[1],main_box[2]-main_box[0],main_box[3]-main_box[1]),(0,0,*SCREEN)), 'workbench-outside-narrow-screen')
    report.update(desktopPid=app.pid, workbenchBounds=main_box, desktopSha256=hashlib.sha256(APP.read_bytes()).hexdigest())
    def nodes():
        require(app.poll() is None, 'owned-desktop-exited')
        return access.nodes(app.pid)
    def key(xid, chord):
        require(_run('xdotool','getactivewindow') == xid and int(_run('xdotool','getwindowpid',xid)) == app.pid,
                'keyboard-focus-left-owned-window')
        _run('xdotool','key','--clearmodifiers',chord)
    def named(labels, *, focused=False, value=None):
        return next((n for n in nodes() if n.name in labels and n.enabled and (n.states & FOCUSED if focused else n.visible)
                     and (value is None or n.text.replace('\u2029','\n').replace('\u2028','\n') == value)), None)
    def tab_to(xid, labels):
        for _ in range(64):
            n = named(labels, focused=True)
            if n and contained(n.rect,bounds(xid)): return n
            key(xid,'Tab')
        raise AssertionError('tab-could-not-reach-'+labels[0])
    def click(node):
        require(contained(node.rect,main_box), 'opener-not-on-screen')
        x,y,w,h=node.rect; _run('xdotool','mousemove',x+w//2,y+h//2,'click',1)
    def focused_edit():
        return until('queue-edit-not-focused',lambda:named(['Edit','编辑'],focused=True))
    report['stage']='open-queue'
    expected_header=['Current conversation: '+ready['title'],'当前会话：'+ready['title']]
    until('host-not-connected',lambda:named(['DSH connected','DSH 已连接']))
    if not named(expected_header):
        row_labels=['Open conversation: '+ready['title'],'打开会话：'+ready['title']]
        row=named(row_labels)
        if not row or not contained(row.rect,main_box): click(until('no-sidebar-toggle',lambda:named(['Conversation list','会话列表'])))
        click(until('no-native-session-row',lambda:named(row_labels))); until('session-not-selected',lambda:named(expected_header))
    collapse_nav=named(['Hide conversations','收起会话'])
    if collapse_nav and contained(collapse_nav.rect,main_box):click(collapse_nav)
    tab_to(main,['View send queue (2)','查看待发送队列（2）']); key(main,'space')
    until('queue-did-not-expand',lambda:named(['Hide send queue (2)','收起待发送队列（2）'],focused=True))
    key(main,'Down'); first=focused_edit(); require(contained(first.rect,main_box),'first-edit-not-visible')
    key(main,'Down'); second=until('second-edit-not-focused',lambda:(n if (n:=named(['Edit','编辑'],focused=True)) and n.rect!=first.rect else None))
    require(contained(second.rect,main_box) and second.rect[1] > first.rect[1], 'non-first-row-not-selected')
    report['selection']={'method':'Space, Down, Down, Return', 'firstEditRect':first.rect,'secondEditRect':second.rect}
    for name in ('cancel','save'):
        report['stage']=name+'-open'; key(main,'Return'); dialog_title=['Edit queued message','编辑排队消息']; xid=until('queue-dialog-not-open',lambda:next((x for title in dialog_title if (x:=owned_window(app.pid,title))),None))
        require(xid!=main and int(_run('xdotool','getwindowpid',xid))==app.pid, 'wrong-queue-dialog-owner')
        edit_labels = ['Edit message content', '编辑消息内容']
        until('wrong-initial-queue-text', lambda: named(edit_labels, focused=True, value=target['text']))
        geometry = report.setdefault('dialogGeometry', {}).setdefault(name, [])
        def mapped_inside():
            area = bounds(xid)
            if not geometry or tuple(geometry[-1]) != area:
                geometry.append(area)
            return area if 0 <= area[0] < area[2] <= SCREEN[0] and 0 <= area[1] < area[3] <= SCREEN[1] else None
        area = until('editor-outside-narrow-window', mapped_inside, 2)
        first_line='QUEUE '+name.upper()+' HEAD'; last_line='QUEUE '+name.upper()+' TAIL'; text='\n'.join([first_line,*(f'{i:02d}  synthetic queue row' for i in range(1,51)),last_line+'  .'])
        offer=ROOT/(name+'.txt'); offer.write_bytes(text.encode()); clipboard=sp.Popen([CLIP,'--offer-text',str(offer)],stdout=sp.PIPE,stderr=sp.DEVNULL)
        try:
            require(select.select([clipboard.stdout],[],[],4)[0] and clipboard.stdout.readline()==b'ready\n','clipboard-not-owned')
            key(xid,'ctrl+a');key(xid,'ctrl+v');until('wrong-pasted-text',lambda:named(edit_labels,focused=True,value=text))
        finally: stop(clipboard)
        key(xid,'ctrl+End');key(xid,'shift+Home');key(xid,'ctrl+c');expected_clip=(last_line+'  .').encode();until('wrong-last-line-clipboard',lambda:sp.check_output([CLIP,'--read-clipboard'],timeout=4)==expected_clip)
        key(xid,'End'); report['stage']=name+'-pixels'; sample=visible_tail(xid,OUT/(name+'-tail.png'),first_line,last_line)
        before=observe();require(before['items']==initial and not before['writes'],'edit-or-reopen-mutated-queue')
        key(xid,'Tab'); cancel_button=until('cancel-not-keyboard-reachable',lambda:named(['Cancel','取消'],focused=True));require(contained(cancel_button.rect,area),'cancel-clipped')
        if name=='save':
            key(xid,'Tab'); button=until('confirm-not-keyboard-reachable',lambda:named(['Confirm','确认'],focused=True))
        else:button=cancel_button
        require(contained(button.rect,area),'action-button-clipped'); report['stage']=name+'-activate';key(xid,'space')
        until('queue-dialog-not-closed',lambda:not any(owned_window(app.pid,title) for title in dialog_title));until('main-not-active',lambda:_run('xdotool','getactivewindow')==main)
        if name=='cancel':
            after=observe();require(after['items']==initial and not after['writes'],'cancel-mutated-queue');again=focused_edit();require(again.rect==second.rect,'cancel-returned-to-wrong-row')
        else:
            def committed():
                snap=observe();require(len(snap['writes'])<=1,'duplicate-queue-update')
                return snap if snap['writes'] and snap['writes'][0]['status'] is not None else None
            after=until('no-finished-queue-update',committed); expected={'consumed':True,'status':200,'sessionId':ready['sessionId'],'itemId':target['id'],'kind':'edit','textSha256':text_hash(text)}
            require(after['writes']==[expected] and len(after['items'])==2 and after['items'][0]==guard and after['items'][1]['id']==target['id'] and after['items'][1]['text']==text,'wrong-queue-update-or-readback')
        report[name]={**sample,'button':button.name,'buttonRect':button.rect,'lines':len(text.splitlines()),'contentSha256':text_hash(text),'host':after}
    report['stage'] = 'desktop-shutdown'
    key(main, 'alt+F4')
    report['qtExit'] = app.wait(timeout=8)
    require(report['qtExit'] == 0, 'unclean-qt-exit')
    require(observe() == after, 'late-queue-mutation')
    report['stage'] = 'host-shutdown'
    host.stdin.close()  # EOF ends the read-only command loop before waiting for stock shutdown.
    report['hostExit'] = host.wait(timeout=12)
    require(report['hostExit'] == 0, 'unclean-host-exit')
    report.update(status='passed',stage='complete')


if __name__=='__main__':
    report={'status':'failed','stage':'startup'}
    try:
        os.umask(0o077)
        with ExitStack() as stack: exercise(report,stack)
    except Exception as exc:
        report['error']=str(exc)[:180] if isinstance(exc,AssertionError) else type(exc).__name__
    (OUT/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(report['stage'],report['status'],report.get('error',''))
    sys.exit(0 if report['status']=='passed' else 1)
