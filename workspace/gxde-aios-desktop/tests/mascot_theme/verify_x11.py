"""Run the installed workbench against private X11 and native/portal appearance notifications.

Requires a fresh network namespace (only lo), a writable test directory, Xvfb,
Openbox, xdotool, Pillow and python3-dbus. No live session bus or display is used.
"""
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack

from PIL import Image, ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _Accessibility, _private_environment, _run
from attachments.verify import boot_display, line, require, stop

IMAGE = {'Selected mascot', '所选形象'}
HIDE = {'Hide mascot', '关闭形象'}
LICENSE = {'View artwork licenses', '查看作品许可'}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def visible(reader, pid):
    return [n for n in reader.nodes(pid) if n.visible]


def active_window(pid):
    props = subprocess.check_output(['xprop', '-root', '_NET_ACTIVE_WINDOW'], text=True).split()
    if not props or not props[-1].startswith('0x') or int(props[-1], 16) == 0:
        return None
    xid = props[-1]
    owner = subprocess.run(['xprop', '-id', xid, '_NET_WM_PID'], capture_output=True, text=True)
    return xid if owner.returncode == 0 and owner.stdout.split()[-1:] == [str(pid)] else None


def compare_images(screen, rect, images):
    """Compare distinguishing rendered pixels, not the common outline or transparent background."""
    x, y, width, height = rect
    sw, sh = images['light'].size
    scale = min(width / sw, height / sh)
    w, h = round(sw * scale), round(sh * scale)
    ox, oy = x + (width - w) // 2, y + (height - h) // 2
    require(w > 2 and h > 2 and width > w + 2, 'unusable mascot fit or background sample')
    bg = screen.getpixel((x + 1, y + height // 2))
    refs = {}
    for mode, im in images.items():
        tex = im.transform((w, h), Image.Transform.AFFINE, (sw/w, 0, 0, 0, sh/h, 0), Image.Resampling.BILINEAR)
        refs[mode] = Image.alpha_composite(Image.new('RGBA', tex.size, (*bg, 255)), tex).convert('RGB')
    loc = [(a,b) for b in range(1,h-1) for a in range(1,w-1)
           if max(abs(v-u) for v,u in zip(refs['light'].getpixel((a,b)), refs['dark'].getpixel((a,b)))) >= 50]
    require(len(loc) >= 20, 'reference light/dark files are not distinguishable in this viewport')
    scores = {}
    for mode, im in refs.items():
        colors = [im.getpixel(p) for p in loc]
        errors = [[max(abs(v-u) for v,u in zip(rgb, screen.getpixel((ox+a+dx,oy+b+dy))))
                   for (a,b),rgb in zip(loc,colors)] for dx,dy in ((0,0),(1,0),(-1,0),(0,1),(0,-1))]
        scores[mode] = min(statistics.median(err) for err in errors)
    best = min(scores, key=scores.get)
    other = 'dark' if best == 'light' else 'light'
    return {'mode': best if scores[best] <= 24 and scores[other]-scores[best] >= 20 else None,
            'samples': len(loc), 'medianErrors': scores}


def run_case(app, output, profile, stack, report):
    require({n for _,n in socket.if_nameindex()} == {'lo'} and
            os.readlink('/proc/self/ns/net') != os.environ['MASCOT_PARENT_NET'], 'not a private network')
    require(not any(os.environ.get(k) for k in ('DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS','AT_SPI_BUS_ADDRESS')),
            'refusing an inherited graphical session')
    for key, dirname in {'HOME':'home','DSH_HOME':'dsh','XDG_CONFIG_HOME':'config','XDG_DATA_HOME':'data',
                         'XDG_STATE_HOME':'state','XDG_CACHE_HOME':'cache','XDG_RUNTIME_DIR':'run'}.items():
        path = profile / dirname; path.mkdir(mode=0o700); os.environ[key] = str(path)
    os.environ.update(M9_TEST_HOME=os.environ['HOME'], QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_SCALE_FACTOR='1',
                      GSETTINGS_BACKEND='memory', XDG_CURRENT_DESKTOP='W7-N08', MASCOT_PRIVATE_BUS='unix:path='+str(profile/'session'))
    bus = subprocess.Popen(['dbus-daemon','--session','--nofork','--nopidfile','--address='+os.environ['MASCOT_PRIVATE_BUS'],
                            '--print-address=1'], stdout=subprocess.PIPE)
    stack.callback(stop, bus)
    os.environ['DBUS_SESSION_BUS_ADDRESS'] = line(bus.stdout.fileno(), 5)
    require(os.environ['DBUS_SESSION_BUS_ADDRESS'].split(',')[0] == os.environ['MASCOT_PRIVATE_BUS'], 'unexpected bus')
    boot_display(stack, profile, isolated_socket_dir=True)
    report['xvfbPid'] = _private_environment(profile)
    provider = subprocess.Popen([sys.executable,'-B',str(Path(__file__).with_name('appearance_source.py'))],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    stack.callback(stop, provider)
    require(line(provider.stdout.fileno(),5) == 'ready','appearance service not ready')
    reader = _Accessibility(); stack.callback(reader.close)
    pack = app.parent.parent/'share/gxde-aios/mascots/spark.sparky'
    manifest = json.loads((pack/'mascot.json').read_bytes()); assets = manifest['assets']
    require(manifest['id']=='spark.sparky','not the installed Sparky data package')
    report.update(appSha256=digest(app),manifestSha256=digest(pack/'mascot.json'),installRoot=str(pack.parent),profile=str(profile))
    images = {k: Image.open(pack / v['path']).convert('RGBA') for k,v in assets.items()}
    require(images['light'].size==images['dark'].size,'incompatible paired artwork sizes')
    proc = None; expected_xid = None

    def start():
        nonlocal proc, expected_xid
        log = stack.enter_context((output/f'app-{len(report["processes"])+1}.log').open('xb'))
        proc = subprocess.Popen([str(app),'--chat'],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
        stack.callback(stop,proc); require((Path('/proc')/str(proc.pid)/'exe').samefile(app),'wrong executable')
        report['processes'].append({'pid':proc.pid}); expected_xid=None

    def close():
        require(active_window(proc.pid)==expected_xid, 'wrong window at close')
        _run('xdotool','key','--clearmodifiers','alt+F4'); rc=proc.wait(timeout=8); report['processes'][-1]['exit']=rc
        require(rc==0,'abnormal product exit')

    def announce(command):
        provider.stdin.write((command+'\n').encode()); provider.stdin.flush()
        require(line(provider.stdout.fileno(),3)==command,'theme stimulus not acknowledged')
        report['notifications'].append(command)

    def observe(stage, expected):
        nonlocal expected_xid
        report['phase']=stage; deadline=time.monotonic()+6; last={}; stable=0; frames=0
        while time.monotonic()<deadline:
            require(proc.poll() is None,'product exited during '+stage); xid=active_window(proc.pid)
            if not xid:
                time.sleep(.08); continue
            expected_xid = expected_xid or xid; require(xid==expected_xid,'different workbench window')
            ns=visible(reader,proc.pid); names={n.name for n in ns}
            pic=next((n for n in ns if n.name in IMAGE),None); hide=next((n for n in ns if n.name in HIDE),None)
            credits=[n.text or n.name for n in ns if 'Tyson Tan' in (n.text or n.name)]
            matches=[mode for mode,asset in assets.items() if any(all(asset[k] in t for k in ('path','author','source','license','copyright','changes')) for t in credits)]
            frame=ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB'); data={'mode':None};frames+=1
            if pic:data=compare_images(frame,pic.rect,images)
            last={'pid':proc.pid,'xid':xid,'creditThemes':matches,'artwork':data,'hideControl':hide is not None,'credit':credits}
            if expected:
                ok=pic and hide and matches==[expected] and data['mode']==expected
            else:
                ok=len(ns)>=3 and not pic and not hide and not credits and names.isdisjoint(LICENSE)
            if ok:
                stable+=1
                if stable>=2:
                    frame.save(output/(stage+'.png'));report['stages'][stage]=dict(last,observations=frames);return hide
            else:stable=0
            time.sleep(.08)
        report['mismatch']=last
        if frames:frame.save(output/(stage+'-failure.png'))
        raise AssertionError(f'{stage}: expected {expected or "hidden"}; observed credits {last.get("creditThemes")} and pixels {last.get("artwork")}')

    start();observe('initial-light','light')
    for title,command,mode in [('native-dark','gxde dark','dark'),('portal-overrides-native','portal light','light'),
                               ('portal-releases-native','portal unset','dark'),('native-light-return','gxde light','light'),
                               ('portal-dark','portal dark','dark')]:
        announce(command);hide=observe(title,mode)
    x,y,w,h=hide.rect; require(active_window(proc.pid)==expected_xid and hide.enabled,'not the active Hide button')
    _run('xdotool','mousemove',x+w//2,y+h//2,'click','1'); observe('explicitly-disabled',None)
    for title,command in [('disabled-portal-light','portal light'),('disabled-portal-unset','portal unset'),('disabled-native-dark','gxde dark')]:
        announce(command);observe(title,None)
    close();start();observe('disabled-after-restart',None);close()
    ini=configparser.ConfigParser(interpolation=None);ini.read(profile/'config/GXDE/gxde-aios-desktop.conf',encoding='utf-8')
    require(ini.getboolean('extensions','mascotEnabled',fallback=True) is False,'off preference lost');report['savedEnabled']=False


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--app',required=True,type=Path)
    parser.add_argument('--artifacts',required=True,type=Path);args=parser.parse_args();os.umask(0o077)
    output=args.artifacts;output.mkdir(mode=0o700);report={'status':'failed','processes':[],'stages':{},'notifications':[]}
    try:
        with tempfile.TemporaryDirectory(prefix='w7-theme-') as prof, ExitStack() as stack:
            run_case(args.app.resolve(strict=True),output,Path(prof),stack,report)
        report['status']='passed';return 0
    except Exception as e:
        report['failure']=repr(e);print(report['failure'],file=sys.stderr);return 1
    finally:
        (output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print('W7 theme:',report['status'],report.get('phase'))


if __name__=='__main__':
    sys.exit(main())
