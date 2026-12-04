#!/usr/bin/env python3
"""Drive the shipping Portal → Chat draft chooser on two private X11 work areas."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

from PIL import Image, ImageGrab
from attachments.desktop import _Accessibility, _CHECKED, _private_environment
from attachments.verify import line, require, stop

SCALE = 1.75
SCENES = {'short': (71, 575, 2470, 375), 'regular': (37, 24, 2504, 1526)}
FOCUSED = 1 << 12
MAIN = 'GXDE AIOS · 桌面工作台'
CHOOSER = '选择草稿会话'
EXPLANATION = '选择原图和文字要加入的草稿。此步只在本机操作，不上传，也不发送。'
JOIN = '加入此会话草稿'


def digest(path):
    with path.open('rb') as fd:
        return hashlib.file_digest(fd, 'sha256').hexdigest()


def raw(*command, allowed=(0,)):
    p = sp.run(command, capture_output=True, text=True, timeout=5)
    require(p.returncode in allowed, f'{command[0]} exited {p.returncode}: {p.stderr}')
    return p.stdout.strip()


def until(what, fn, timeout=12):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(.07)
    raise AssertionError('Did not observe: ' + what)


def rect(xid):
    info = raw('xwininfo', '-id', xid)
    return tuple(int(re.search(r'^\s*' + field + r':\s*(-?\d+)', info, re.M)[1])
                 for field in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))


def contains(box, area):
    x,y,w,h = box; a,b,c,d = area
    return w > 0 and h > 0 and x >= a and y >= b and x+w <= a+c and y+h <= b+d


def pixels(item):
    return tuple(round(x * SCALE) for x in item.rect)


def workarea():
    text = raw('xprop', '-root', '_NET_WORKAREA').partition('=')[2]
    return tuple(map(int, re.findall(r'-?\d+', text)[:4]))


def capture(out, name):
    with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as image:
        image.save(out / (name + '.png'))


def exercise(a, profile, proof, stack):
    outer = json.loads((profile/'namespaces.json').read_text())
    require(all(os.readlink('/proc/self/ns/'+k) != v for k,v in outer.items()), 'Missing private namespace')
    require({row['ifname'] for row in json.loads(raw('ip','-j','link','show'))} == {'lo'}, 'Not loopback-only')
    # xvfb-run created an authenticated private server; obtain its PID from the kernel.
    number = re.fullmatch(r':(\d+)(?:\.0)?', os.environ['DISPLAY'])[1]
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.connect('\0/tmp/.X11-unix/X'+number)
        server, uid, _ = struct.unpack('3i',probe.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    require(uid == os.getuid() and (Path('/proc')/str(server)/'exe').resolve().name == 'Xvfb', 'Not the private Xvfb')
    os.environ['GXDE_ATTACHMENT_XVFB_PID'] = str(server)
    area = SCENES[a.scene]; left, top, w, h = area
    xconfig=profile/'openbox.xml'
    xconfig.write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><margins>'
        f'<left>{left}</left><right>{2560-left-w}</right><top>{top}</top><bottom>{1600-top-h}</bottom></margins>'
        '<applications><application class="*"><position force="yes"><x>80</x>'
        f'<y>{"-0" if a.scene == "short" else "100"}</y><monitor>1</monitor></position></application></applications></openbox_config>')
    def launch(argv, log, **kw):
        p=sp.Popen(argv, stderr=stack.enter_context((a.out/log).open('wb')), **kw); stack.callback(stop,p);return p
    launch(['openbox','--sm-disable','--config-file',xconfig], 'wm.log',stdout=sp.DEVNULL)
    until('configured nonzero-origin work area',lambda: workarea()==area)
    launch([a.compositor,'-n'],'compositor.log',stdout=sp.DEVNULL)
    bus=launch(['dbus-daemon','--session','--nofork','--nopidfile','--address=unix:path='+str(profile/'atspi'),'--print-address=1'],'atspi.log',stdout=sp.PIPE)
    address=line(bus.stdout.fileno(),5); os.environ['AT_SPI_BUS_ADDRESS']=address
    _private_environment(profile)
    raw('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',address)
    hostdir=profile/'receiver'; host=launch([a.runtime/'node_modules/node/bin/node',a.runtime/'test/portal-host-cli.mjs',hostdir], 'host.log',stdin=sp.PIPE,stdout=sp.PIPE)
    require(line(host.stdout.fileno(),35)=='PORTAL_HOST_READY','DSH host failed to start')
    ready=json.loads((hostdir/'ready.json').read_bytes()); require(urlsplit(ready['launchUrl']).hostname=='127.0.0.1','Not our host')
    require(ready['targetSessionId']!=ready['otherSessionId'],'Sessions are not independent')
    env=dict(os.environ,LANG='zh_CN.UTF-8',LC_ALL='zh_CN.UTF-8',GXDE_DSH_LAUNCH_URL=ready['launchUrl'])
    app=launch([a.app,'--portal'],'desktop.log',env=env,stdout=sp.DEVNULL)
    acc=_Accessibility(); stack.callback(acc.close)
    def nodes():
        require(app.poll() is None,'Shipping app exited')
        return [n for n in acc.nodes(app.pid) if n.visible]
    def find(label, pred=lambda n: True):
        return until(label,lambda: next((n for n in nodes() if n.name==label and pred(n)),None))
    def findwin(title):
        def search():
            ids=raw('xdotool','search','--all','--onlyvisible','--pid',str(app.pid),'--name','^'+re.escape(title)+'$',allowed=(0,1)).split()
            return ids[0] if len(ids)==1 else None
        return until('native '+title,search)
    def key(key):
        raw('xdotool','key','--clearmodifiers',key);proof['inputs'].append(key)
    def click(node):
        x,y,w,h=pixels(node);require(contains((x,y,w,h),area) and node.enabled,'Unreachable input: '+node.name)
        raw('xdotool','mousemove',str(x+w//2),str(y+h//2),'click','1');proof['inputs'].append(node.name)
    def focused(name):return find(name,lambda n: bool(n.states&FOCUSED))
    portal=findwin('传送门 · GXDE AIOS'); until('active Portal',lambda: raw('xdotool','getactivewindow')==portal)
    # A genuine file-URL clipboard offer keeps the filename and original PNG bytes.
    sample=profile/'input.png'; shutil.copyfile(a.image,sample)
    offer=launch([a.clipboard,'--offer-file',sample],'clipboard.log',stdout=sp.PIPE)
    require(line(offer.stdout.fileno(),6)=='ready','No private clipboard owner')
    paste=find('粘贴原始图片、文件或文本',lambda n:n.enabled);click(paste)
    select=find('选择 '+sample.name)
    if not select.states&_CHECKED:click(select)
    find('选择 '+sample.name,lambda n:n.states&_CHECKED)
    ask=find('问问小埃同学',lambda n:n.enabled and 'Action' in n.interfaces)
    proof.update(phase='open',workArea=area,scale=SCALE,portal=rect(portal),inputSha256=digest(sample));click(ask)
    main=findwin(MAIN); chooser=findwin(CHOOSER)
    until('active chooser',lambda:raw('xdotool','getactivewindow')==chooser)
    owner=raw('xprop','-id',chooser,'WM_TRANSIENT_FOR');require(int(re.search(r'0x[0-9a-fA-F]+',owner)[0],16)==int(main),'Wrong modal owner')
    title=find(CHOOSER,lambda n:n.rect[3]<100);info=find(EXPLANATION);cancel=focused('取消');join=find(JOIN)
    proof.update(phase='geometry',mainRect=rect(main),chooserRect=rect(chooser),modalOwner=owner,
                 controls={n.name:pixels(n) for n in (title,info,cancel,join)})
    require(contains(rect(main),area) and contains(rect(chooser),area),'Native window escaped work area')
    require(all(contains(pixels(n),rect(chooser)) for n in (title,info,cancel,join)),'Title, explanation or footer clipped')
    _, title_y, _, title_h = pixels(title)
    _, info_y, _, info_h = pixels(info)
    require(title_y + title_h <= info_y and info_y + info_h <= min(pixels(cancel)[1], pixels(join)[1]),
            'Title, explanation and footer must not overlap')
    if a.scene=='regular':
        require(abs(rect(main)[2]/SCALE-1180)<=1 and abs(rect(main)[3]/SCALE-780)<=1,'Normal workbench size changed')
    capture(a.out, 'chooser')
    with Image.open(a.out/'chooser.png') as image:
        for label in (title, info):
            x, y, w, h = pixels(label)
            # AT-SPI reports an unclipped rectangle even for scrolled-out text.
            ink = image.crop((x, y, x+w, y+h)).convert('L')
            dark, light = ink.getextrema()
            require(light - dark >= 48 and sum(ink.histogram()[:(light+dark)//2]) >= 32,
                    'Text not painted in its own visible rectangle: ' + label.name)
    proof['phase']='selection';key('Tab')
    seen=[]
    for step in range(6):
        row=until('keyboard focused session',lambda:next((n for n in nodes() if n.name.startswith('选择草稿目标：') and n.states&FOCUSED),None))
        seen.append(row.name)
        if row.name=='选择草稿目标：'+ready['titles']['other']:break
        key('Down')
    require(seen[-1]=='选择草稿目标：'+ready['titles']['other'],'Cannot reach independent target session')
    require(contains(pixels(row),rect(chooser)),'Focused session did not scroll into view')
    key('space');key('Tab');focused(JOIN)
    proof.update(selectedTitle=ready['titles']['other'],selectedSessionId=ready['otherSessionId'],visited=seen,selectionRect=pixels(row));capture(a.out,'selected')
    if a.scene=='short':
        key('space')
        until('closed chooser',lambda:raw('xdotool','getactivewindow')==main)
        find('当前会话：'+ready['titles']['other'])
        # In the short viewport parts of the composer can scroll out: navigate to it with the keyboard.
        def chip():return next((n for n in nodes() if n.name=='预览草稿附件：'+sample.name),None)
        for _ in range(60):
            if chip():break
            key('Tab')
        require(chip() is not None,'Original attachment missing from selected draft')
        proof['action']='joined-selected-draft'
    else:
        key('Tab');focused('取消');key('space')
        until('cancelled chooser',lambda:raw('xdotool','getactivewindow')==main)
        require(not any(n.name=='预览草稿附件：'+sample.name for n in nodes()),'Cancel changed the current draft')
        proof['action']='cancelled'
    capture(a.out,'after');proof['phase']='host-readback'
    wires=[json.loads(s) for s in (hostdir/'wire.jsonl').read_text().splitlines()]
    bad=[(row.get('method'),row.get('path')) for row in wires if row.get('phase')=='request' and row.get('path') in ('/api/session/prompt','/api/fileUploads/upload','/api/session/uploadFileBinary')]
    require(not bad and not (hostdir/'receive.jsonl').read_bytes() and digest(sample)==digest(a.image),'Unexpected send, upload or altered input')
    proof.update(status='passed',phase='done',promptOrUploadRequests=bad,modelRequests=0,originalUnchanged=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for opt in ('app','runtime','sdk','clipboard','image','compositor','out'):p.add_argument('--'+opt,required=True,type=Path)
    p.add_argument('--scene',choices=SCENES,required=True);p.add_argument('--worker',type=Path);a=p.parse_args();os.umask(0o077)
    for k in ('app','runtime','sdk','clipboard','image','compositor'):setattr(a,k,getattr(a,k).resolve(strict=True))
    a.out=a.out.resolve()
    if a.worker:
        proof={'status':'failed','phase':'setup','inputs':[],'appSha256':digest(a.app),'case':a.scene}
        with ExitStack() as stack:
            try:exercise(a,a.worker,proof,stack)
            except Exception as exc:
                proof['failure']=str(exc)
                if os.environ.get('DISPLAY'):
                    try:capture(a.out,'failure')
                    except OSError:pass
                raise
            finally:(a.out/'result.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n')
        return
    a.out.mkdir(mode=0o700,parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='wd-',dir='/tmp') as private:
        root=Path(private);(root/'namespaces.json').write_text(json.dumps({k:os.readlink('/proc/self/ns/'+k) for k in ('user','pid','mnt','net')}))
        env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8','QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software','QT_SCALE_FACTOR':str(SCALE),'QT_SCALE_FACTOR_ROUNDING_POLICY':'PassThrough','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1','QT_ACCESSIBILITY':'1','QML_IMPORT_PATH':str(a.sdk/'lib/qt6/qml'),'LD_LIBRARY_PATH':str(a.sdk/'lib'),'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true','DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+private+'/missing-system-bus','PYTHONDONTWRITEBYTECODE':'1'}
        for k in ('HOME','USERPROFILE','XDG_DATA_HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR','DSH_HOME','DSH_AGENTS_HOME'):
            f=root/k;f.mkdir(mode=0o700);env[k]=str(f)
        argv=[sys.executable,'-B',str(Path(__file__).resolve()),'--worker',private,'--scene',a.scene]
        for k in ('app','runtime','sdk','clipboard','image','compositor','out'):argv+=['--'+k,str(getattr(a,k))]
        with (a.out/'launcher.log').open('wb') as log:
            sp.run(['unshare','--user','--map-root-user','--mount','--net','--pid','--fork','--mount-proc','--propagation','private','--kill-child=KILL','sh','-ec','mount -t tmpfs -o mode=1777 tmpfs /tmp/.X11-unix; ip link set lo up; exec dbus-run-session -- xvfb-run -a -s "-screen 0 2560x1600x24 -dpi 96 -nolisten tcp -noreset -nolock" "$@"','destination',*argv],cwd=root,env=env,stdout=log,stderr=log,check=True,timeout=110)


if __name__=='__main__':
    main()
