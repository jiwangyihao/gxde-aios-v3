"""W7 N08: verify the installed workbench sidebar under private X11 theme notifications.

Requires a fresh network namespace (only lo), a writable test directory, Xvfb,
Openbox, xdotool, Pillow and python3-dbus. No live session bus or display is used.
"""
import argparse
import configparser
import hashlib
import json
import os
import re
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack

from PIL import Image, ImageChops, ImageGrab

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


def client_box(xid):
    geometry = _run('xwininfo', '-id', xid)
    x, y, w, h = [int(re.search(r'^\s*'+key+r':\s*(-?\d+)', geometry, re.M)[1])
                  for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
    return x, y, x+w, y+h


def ink_mask(image, background):
    delta = ImageChops.difference(image, Image.new('RGB', image.size, background))
    r, g, b = delta.split()
    return ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda d: 255 if d >= 8 else 0)


def compare_images(screen, rect, images):
    """Compare distinguishing rendered pixels, not the common outline or transparent background."""
    x, y, width, height = rect
    sw, sh = images['light'].size
    scale = min(width / sw, height / sh)
    w, h = round(sw * scale), round(sh * scale)
    ox, oy = x + (width - w) // 2, y + (height - h) // 2
    require(w > 2 and h > 2 and x >= 0 and y >= 0 and x+width <= screen.width and y+height <= screen.height,
            'mascot rectangle is empty or extends beyond the screen')
    # The released images have transparent corners, even when the image fits the width exactly.
    bg = screen.getpixel((ox, oy))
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
    ink = ink_mask(screen.crop((ox, oy, ox+w, oy+h)), bg)
    actual, reference = ink.getbbox(), ink_mask(refs[best], bg).getbbox()
    complete = actual and reference and max(abs(a-b) for a,b in zip(actual, reference)) <= 3
    return {'mode': best if complete and scores[best] <= 24 and scores[other]-scores[best] >= 20 else None,
            'samples': len(loc), 'medianErrors': scores, 'controlXYWH': list(rect), 'paintedXYWH': [ox, oy, w, h],
            'visibleInkXYWH': [ox+actual[0], oy+actual[1], actual[2]-actual[0], actual[3]-actual[1]] if actual else None,
            'visibleInkPixels': ink.histogram()[255]}


def run_case(app, output, profile, stack, report, compact=False, clipboard_reader=None):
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
    screen_size = (800, 600) if compact else (1600, 1000)
    boot_display(stack, profile, isolated_socket_dir=True, screen_size=screen_size)
    report['xvfbPid'] = _private_environment(profile)
    report['screenSize'] = list(screen_size)
    report['display'] = os.environ['DISPLAY']
    require(ImageGrab.grab(xdisplay=os.environ['DISPLAY']).size == screen_size, 'unexpected private X screen size')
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

    def click(control):
        require(control.enabled and active_window(proc.pid) == expected_xid, 'not an active sidebar control')
        x, y, w, h = control.rect
        _run('xdotool','mousemove',x+w//2,y+h//2,'click','1')

    def check_details(stage, mode):
        ns = visible(reader, proc.pid)
        click(next(n for n in ns if n.name in LICENSE))
        asset = assets[mode]
        fields = [asset[k] for k in ('author','source','license','copyright','changes','path')]
        if 'licenseFile' in asset:
            fields.extend([asset['licenseFile'], (pack/asset['licenseFile']).read_text(encoding='utf-8').strip()])
        deadline = time.monotonic()+6
        while time.monotonic()<deadline:
            xid = active_window(proc.pid)
            if xid and xid != expected_xid and any(all(f in n.text.replace('\u2029','\n') for f in fields)
                                                   for n in visible(reader,proc.pid)):
                screen = ImageGrab.grab(xdisplay=os.environ['DISPLAY'])
                path = output/(stage+'-details-client.png');screen.crop(client_box(xid)).save(path)
                report.setdefault('details', {})[stage] = {'xid':xid, 'mode':mode, 'source':asset['source'],
                                                          'path':asset['path'], 'screenshotSha256':digest(path)}
                break
            time.sleep(.08)
        else:
            raise AssertionError('current per-work attribution or installed notice missing in details: '+stage)
        require(active_window(proc.pid) == xid, 'license window lost focus before reading its end')
        _run('xdotool','key','--clearmodifiers','ctrl+End')
        deadline = time.monotonic()+3
        while True:
            end_frame = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).crop(client_box(xid))
            with Image.open(path) as first:
                if ImageChops.difference(first.convert('RGB'), end_frame.convert('RGB')).getbbox():
                    break
            require(time.monotonic()<deadline,'Ctrl+End did not scroll the installed notice')
            time.sleep(.08)
        tail_path = output/(stage+'-details-end-client.png');end_frame.save(tail_path)
        receipt = report['details'][stage]
        receipt['afterCtrlEnd'] = {'file':tail_path.name,'sha256':digest(tail_path)}
        if clipboard_reader and 'licenseFile' in asset:
            # Replace any previous copy before testing the visible button, including on the second theme.
            marker = profile/'copy-sentinel'; marker.write_bytes(('W7 N08 '+stage).encode())
            owner = subprocess.Popen([str(clipboard_reader),'--offer-text',str(marker)], stdout=subprocess.PIPE)
            try:
                require(line(owner.stdout.fileno(),4)=='ready','private clipboard owner was not ready')
                def copied():
                    return subprocess.check_output([str(clipboard_reader),'--read-clipboard'],timeout=4)
                require(copied()==marker.read_bytes(),'private clipboard baseline differs')
                button = next(n for n in visible(reader,proc.pid) if n.name in {'复制完整许可','Copy full license','Copy complete license'})
                require(button.enabled and active_window(proc.pid)==xid,'copy control unavailable')
                x,y,w,h=button.rect;_run('xdotool','mousemove',x+w//2,y+h//2,'click','1')
                deadline = time.monotonic()+4
                while (raw:=copied())==marker.read_bytes():
                    require(time.monotonic()<deadline,'copy button did not replace clipboard');time.sleep(.08)
                expected = (pack/asset['licenseFile']).read_bytes()
                receipt['copy']={'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),
                                 'file':asset['licenseFile'],'installedSha256':hashlib.sha256(expected).hexdigest()}
                require(raw==expected,'copied notice differs from installed file')
            finally:
                stop(owner)
        _run('xdotool','key','--clearmodifiers','Escape')
        deadline = time.monotonic()+5
        while active_window(proc.pid) != expected_xid or not any(n.name in LICENSE and n.states & (1<<12)
                                                                  for n in visible(reader,proc.pid)):
            require(time.monotonic()<deadline, 'license close did not restore focus to its opener')
            time.sleep(.08)


    def caption_bounds(frame, control, image_rect):
        # AT-SPI exposes the full string even when a label is clipped. Check actual ink as well.
        x, _, width, _ = image_rect
        cx, y, cw, height = control.rect
        mask = ink_mask(frame.crop((x, y, x+width, y+height)), frame.getpixel(image_rect[:2]))
        box = mask.getbbox()
        if not box:
            return None
        bands = []
        for row in range(height):
            if mask.crop((0, row, width, row+1)).getbbox():
                if not bands or row - bands[-1][1] > 2:
                    bands.append([row, row])
                else:
                    bands[-1][1] = row
        bounds = []
        for top, bottom in bands:
            left, _, right, _ = mask.crop((0, top, width, bottom+1)).getbbox()
            bounds.append({'inkXYWH':[x+left, y+top, right-left, bottom-top+1],
                           'leftInset':left, 'rightInset':width-right})
        return {'sidebarContentXW':[x,width], 'labelXYWH':list(control.rect),
                'labelInside':x <= cx and cx+cw <= x+width, 'rows':bounds}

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
            clean = lambda text: text.replace('\u2029','\n').replace('\u2028','\n')
            credit_nodes = [n for n in ns if manifest['name'] in (n.text or n.name)]
            credits = [clean(n.text or n.name) for n in credit_nodes]
            # Exact approved data package, not a display rule for user-supplied artwork.
            short_ok = credits == [manifest['name']+' · Tyson Tan\nCC BY-SA']
            draft = next((n for n in ns if n.name in {'Message draft','消息草稿'}),None)
            actions = [n for n in ns if n.name in HIDE | LICENSE]
            sidebar = ([pic] if pic else []) + actions + credit_nodes
            clear = draft and all(draft.rect[0]+draft.rect[2] <= n.rect[0] for n in sidebar)
            frame=ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB'); data={'mode':None};frames+=1
            if pic:data=compare_images(frame,pic.rect,images)
            caption = caption_bounds(frame, credit_nodes[0], pic.rect) if pic and len(credit_nodes)==1 else None
            last={'pid':proc.pid,'xid':xid,'artwork':data,'hideControl':hide is not None,'credit':credits,
                  'draftRect':list(draft.rect) if draft else None,'sidebarClearOfDraft':bool(clear),'captionInk':caption}
            if expected:
                ok=(pic and hide and names.intersection(LICENSE) and short_ok and data['mode']==expected
                    and clear and caption and caption['labelInside'] and len(caption['rows'])==2
                    and all(min(row['leftInset'],row['rightInset'])>=2 and row['inkXYWH'][3]>=9
                            for row in caption['rows']))
            else:
                ok=len(ns)>=3 and not pic and not hide and not credits and names.isdisjoint(LICENSE)
            if ok:
                stable+=1
                if stable>=2:
                    raw = frame.crop(client_box(xid));raw.save(output/(stage+'-client.png'))
                    report['stages'][stage]=dict(last,observations=frames,clientSize=list(raw.size))
                    return hide
            else:stable=0
            time.sleep(.08)
        report['mismatch']=last
        if frames:frame.save(output/(stage+'-failure.png'))
        raise AssertionError(f'{stage}: expected {expected or "hidden"}; observed {last}')

    start();observe('initial-light','light')
    initial = report['stages']['initial-light']
    require(initial['clientSize'] == ([800,600] if compact else [1180,780]), 'unexpected fresh-launch dimensions')
    geom = initial['artwork']['paintedXYWH']
    require(geom[2] >= 168 and geom[3] >= 256, 'installed portrait is less than twice the former 84x128 fit on either axis')
    draft = next(n for n in visible(reader,proc.pid) if n.name in {'Message draft','消息草稿'})
    click(draft); _run('xdotool','type','W7 N08 draft')
    deadline = time.monotonic()+4
    while not any(n.name==draft.name and n.text=='W7 N08 draft' for n in visible(reader,proc.pid)):
        require(time.monotonic()<deadline,'visible composer did not accept typing');time.sleep(.08)
    _run('xdotool','key','--clearmodifiers','ctrl+a','BackSpace')
    check_details('initial-light', 'light')
    for title,command,mode in [('native-dark','gxde dark','dark'),('portal-overrides-native','portal light','light'),
                               ('portal-releases-native','portal unset','dark'),('native-light-return','gxde light','light'),
                               ('portal-dark','portal dark','dark')]:
        announce(command);hide=observe(title,mode)
        if title == 'native-dark':
            check_details(title, mode)
    x,y,w,h=hide.rect; require(active_window(proc.pid)==expected_xid and hide.enabled,'not the active Hide button')
    _run('xdotool','mousemove',x+w//2,y+h//2,'click','1'); observe('explicitly-disabled',None)
    for title,command in [('disabled-portal-light','portal light'),('disabled-portal-unset','portal unset'),('disabled-native-dark','gxde dark')]:
        announce(command);observe(title,None)
    close();start();observe('disabled-after-restart',None);close()
    ini=configparser.ConfigParser(interpolation=None);ini.read(profile/'config/GXDE/gxde-aios-desktop.conf',encoding='utf-8')
    require(ini.getboolean('extensions','mascotEnabled',fallback=True) is False,'off preference lost');report['savedEnabled']=False


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--app',required=True,type=Path)
    parser.add_argument('--compact', action='store_true', help='cold start with an 800x600 private work area')
    parser.add_argument('--clipboard-reader', type=Path, help='optional built portal_drag_source on this private X display')
    parser.add_argument('--artifacts',required=True,type=Path);args=parser.parse_args();os.umask(0o077)
    output=args.artifacts;output.mkdir(mode=0o700);report={'status':'failed','processes':[],'stages':{},'notifications':[]}
    try:
        with tempfile.TemporaryDirectory(prefix='w7-theme-') as prof, ExitStack() as stack:
            run_case(args.app.resolve(strict=True),output,Path(prof),stack,report,args.compact,args.clipboard_reader)
        report['status']='passed';return 0
    except Exception as e:
        report['failure']=repr(e);print(report['failure'],file=sys.stderr);return 1
    finally:
        (output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print('W7 N08:',report['status'],report.get('phase'))


if __name__=='__main__':
    sys.exit(main())
