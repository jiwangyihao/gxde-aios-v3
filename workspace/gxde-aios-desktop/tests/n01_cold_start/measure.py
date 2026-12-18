#!/usr/bin/python3
"""N01 process-cold paired measurement. Run only in its private bwrap seat."""
import argparse
import ctypes as C
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import struct
import subprocess as sp
import sys
import time
from urllib.parse import urlsplit

BASE = Path('/data')
TEXT = 'N01 输入：中文 English 12345 @#；可读性 Aa0O1l'

def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')

def run(*args, **kw):
    return sp.check_output(list(map(str, args)), text=True, timeout=8, **kw).strip()

def relay():
    """Byte-transparent observer; never synthesizes or changes an ACP response."""
    here = Path(os.environ['N01_TRIAL'])
    started = time.monotonic_ns()
    child = sp.Popen([str(BASE/'old-host/usr/lib/gxde-ai-core/gxde-ai-core'), *sys.argv[2:]],
                     stdin=sp.PIPE, stdout=sp.PIPE, stderr=open(here/'core.stderr', 'wb'))
    save(here/'core-start.json', {'pid': child.pid, 'at_ns': started})
    pending, buf, request_buf = {}, b'', b''
    events = []
    try:
        while child.poll() is None:
            ready, _, _ = select.select([sys.stdin.buffer, child.stdout], [], [], .1)
            for stream in ready:
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    if stream is sys.stdin.buffer:
                        child.stdin.close()
                    return child.wait(timeout=5)
                if stream is sys.stdin.buffer:
                    request_buf += chunk
                    lines = request_buf.split(b'\n')
                    request_buf = lines.pop()
                    for line in lines:
                        try:
                            msg = json.loads(line)
                            if 'id' in msg and 'method' in msg:
                                pending[msg['id']] = msg['method']
                        except ValueError:
                            pass
                    child.stdin.write(chunk)
                    child.stdin.flush()
                else:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                    buf += chunk
                    while b'\n' in buf:
                        line, buf = buf.split(b'\n', 1)
                        try:
                            msg = json.loads(line)
                        except ValueError:
                            continue
                        method = pending.pop(msg.get('id'), None)
                        if method:
                            events.append({'method': method, 'at_ns': time.monotonic_ns(),
                                           'ok': 'result' in msg and 'error' not in msg})
                            save(here/'core-rpc.json', events)
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except sp.TimeoutExpired:
                child.kill()
                child.wait()

class Attr(C.Structure):
    _fields_ = [('x', C.c_int), ('y', C.c_int), ('width', C.c_int), ('height', C.c_int),
                ('border_width', C.c_int), ('depth', C.c_int), ('visual', C.c_void_p),
                ('root', C.c_ulong), ('class_', C.c_int), ('bit_gravity', C.c_int),
                ('win_gravity', C.c_int), ('backing_store', C.c_int), ('backing_planes', C.c_ulong),
                ('backing_pixel', C.c_ulong), ('save_under', C.c_int), ('colormap', C.c_ulong),
                ('map_installed', C.c_int), ('map_state', C.c_int), ('all_event_masks', C.c_long),
                ('your_event_mask', C.c_long), ('do_not_propagate_mask', C.c_long),
                ('override_redirect', C.c_int), ('screen', C.c_void_p)]

class X11:
    def __init__(self):
        self.x = C.CDLL('libX11.so.6')
        self.x.XOpenDisplay.argtypes = [C.c_char_p]
        self.x.XOpenDisplay.restype = C.c_void_p
        self.x.XDefaultRootWindow.argtypes = [C.c_void_p]
        self.x.XDefaultRootWindow.restype = C.c_ulong
        self.x.XQueryTree.argtypes = [C.c_void_p, C.c_ulong, C.POINTER(C.c_ulong), C.POINTER(C.c_ulong), C.POINTER(C.POINTER(C.c_ulong)), C.POINTER(C.c_uint)]
        self.x.XGetWindowAttributes.argtypes = [C.c_void_p, C.c_ulong, C.POINTER(Attr)]
        self.x.XInternAtom.argtypes = [C.c_void_p, C.c_char_p, C.c_int]
        self.x.XInternAtom.restype = C.c_ulong
        self.x.XGetWindowProperty.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong, C.c_long, C.c_long, C.c_int, C.c_ulong, C.POINTER(C.c_ulong), C.POINTER(C.c_int), C.POINTER(C.c_ulong), C.POINTER(C.c_ulong), C.POINTER(C.POINTER(C.c_ubyte))]
        self.x.XFree.argtypes = [C.c_void_p]
        self.d = self.x.XOpenDisplay(None)
        if not self.d:
            raise RuntimeError('Cannot open private X11')
        self.root = self.x.XDefaultRootWindow(self.d)
        self.pid_atom = self.x.XInternAtom(self.d, b'_NET_WM_PID', 0)
    def window(self, pid):
        root, parent, count = C.c_ulong(), C.c_ulong(), C.c_uint()
        children = C.POINTER(C.c_ulong)()
        self.x.XQueryTree(self.d, self.root, C.byref(root), C.byref(parent), C.byref(children), C.byref(count))
        found = []
        for i in range(count.value):
            wid = children[i]
            a = Attr()
            if not self.x.XGetWindowAttributes(self.d, wid, C.byref(a)) or a.map_state != 2 or a.width < 500 or a.height < 400:
                continue
            typ, fmt, n, remain = C.c_ulong(), C.c_int(), C.c_ulong(), C.c_ulong()
            prop = C.POINTER(C.c_ubyte)()
            self.x.XGetWindowProperty(self.d, wid, self.pid_atom, 0, 1, 0, 6, C.byref(typ), C.byref(fmt), C.byref(n), C.byref(remain), C.byref(prop))
            value = C.cast(prop, C.POINTER(C.c_ulong))[0] if n.value else None
            if prop:
                self.x.XFree(prop)
            if value == pid:
                found.append((a.width*a.height, wid, [a.x, a.y, a.width, a.height]))
        if children:
            self.x.XFree(children)
        return max(found)[1:] if found else None

def proc_table():
    rows = {}
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            s = (p/'stat').read_text().rsplit(')', 1)[1].split()
            status = (p/'status').read_text()
            rss = int(re.search(r'^VmRSS:\s+(\d+)', status, re.M)[1])
            rows[int(p.name)] = {'pid': int(p.name), 'ppid': int(s[1]), 'rss_kib': rss,
                                 'ticks': int(s[11])+int(s[12]), 'start_ticks': int(s[19]),
                                 'comm': (p/'comm').read_text().strip(),
                                 'exe': os.readlink(p/'exe')}
        except (OSError, TypeError):
            pass
    return rows

def descendants(rows, root):
    ids = {root}
    while True:
        extra = {pid for pid, row in rows.items() if row['ppid'] in ids}
        if extra <= ids:
            return ids
        ids |= extra

def snapshot(pid, host_pid):
    rows = proc_table()
    host = descendants(rows, host_pid) if host_pid else set()
    ui = descendants(rows, pid) - host
    observers = {p for p in ui-{pid} if p in rows and 'python' in rows[p]['exe']}
    records = []
    for key, ids in [('main', {pid}), ('renderer', ui-{pid}-observers), ('host', host), ('observer', observers)]:
        for p in sorted(ids):
            if p in rows:
                records.append(dict(rows[p], role=key))
    return {'at_ns': time.monotonic_ns(), 'processes': records,
            **{key+'_rss_kib': sum(r['rss_kib'] for r in records if r['role']==key) for key in ['main','renderer','host']}}

def stop(child):
    if child is None:
        return None
    before = child.poll()
    if before is None:
        os.killpg(child.pid, signal.SIGTERM)
        try:
            child.wait(timeout=5)
        except sp.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=3)
    return {'before': before, 'exit': child.returncode, 'signal': 'SIGTERM' if before is None else None}

def native_ready(url):
    u = urlsplit(url)
    c = http.client.HTTPConnection('127.0.0.1', u.port, timeout=3)
    c.request('GET', u.path+'?'+u.query)
    r = c.getresponse()
    cookie = next((v.split(';')[0] for k,v in r.getheaders() if k.lower()=='set-cookie' and v.startswith('dsh-auth-')), None)
    status = r.status
    r.read()
    if status not in (302,303) or not cookie:
        raise RuntimeError('Native authentication did not complete')
    rid = secrets.token_hex(8)
    body = json.dumps({'type':'client-request','rpcId':rid,'method':'session/list','payload':{'args':{'_request':{}}}})
    c.request('POST', '/api/session/list', body, {'Content-Type':'application/json','Cookie':cookie})
    r = c.getresponse()
    data = json.loads(r.read())
    c.close()
    if r.status != 200 or data.get('rpcId')!=rid or data.get('result',{}).get('ok') is not True:
        raise RuntimeError('Native read-only RPC failed')
    return {'method':'session/list','ok':True,'items':len(data['result']['value']['items'])}

def environment(profile, trial):
    env = dict(os.environ)
    for key, child in [('HOME','home'),('XDG_CONFIG_HOME','config'),('XDG_DATA_HOME','data'),
                       ('XDG_CACHE_HOME','cache'),('XDG_STATE_HOME','state'),('XDG_RUNTIME_DIR','run'),
                       ('DSH_HOME','dsh'),('DSH_AGENTS_HOME','agents'),('TMPDIR','tmp')]:
        p = profile/child
        p.mkdir(mode=0o700)
        env[key] = str(p)
    env.update(N01_TRIAL=str(trial), GXDE_AI_CORE_HOME=str(profile/'home'),
               GXDE_AI_SEE_AICORE='/data/core-observer',
               LD_LIBRARY_PATH='/data/legacy-webengine/usr/lib/x86_64-linux-gnu:/data/toolkit/usr/lib/x86_64-linux-gnu',
               QML_IMPORT_PATH='/data/toolkit/usr/lib/x86_64-linux-gnu/qt6/qml:/data/legacy-webengine/usr/lib/x86_64-linux-gnu/qt6/qml:/usr/lib/x86_64-linux-gnu/qt6/qml',
               QTWEBENGINEPROCESS_PATH='/data/legacy-webengine/usr/lib/qt6/libexec/QtWebEngineProcess',
               QTWEBENGINE_RESOURCES_PATH='/data/legacy-webengine/usr/share/qt6/resources',
               QTWEBENGINE_LOCALES_PATH='/data/legacy-webengine/usr/share/qt6/translations/qtwebengine_locales',
               QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu --disable-dev-shm-usage',
               FONTCONFIG_FILE='/data/fonts.conf', QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software',
               LIBGL_ALWAYS_SOFTWARE='1', QT_FONT_DPI='96', QT_SCALE_FACTOR='1',
               QT_AUTO_SCREEN_SCALE_FACTOR='0', QT_ENABLE_HIGHDPI_SCALING='0',
               QT_STYLE_OVERRIDE='Fusion', QT_QUICK_CONTROLS_STYLE='QtQuick.Controls.Gxde',
               LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', NO_COLOR='1',
               DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/n01-no-system-bus')
    # The only seeded preferences are the same explicit light theme and disabled backdrop.
    for f in [profile/'config/GXDE/gxde-aios-desktop.conf',profile/'config/GXDE/gxde-ai-see.conf']:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('[ChatAppearance]\nscheme=light\nuseBackdrop=false\n')
    return env

def trial(kind, number, x11, out):
    from PIL import ImageGrab
    directory = out/f'{number:02d}-{kind}'
    directory.mkdir()
    profile = BASE/'profiles'/out.name/directory.name
    profile.mkdir(parents=True)
    env = environment(profile, directory)
    profiling = os.environ.get('N01_PROFILE') == '1'
    if profiling:
        env.update(QML_IMPORT_TRACE='1', QSG_RENDER_TIMING='1', QT_MESSAGE_PATTERN='[%{time process}] %{message}')
    ui = host = None
    result = {'kind':kind, 'number':number, 'input':TEXT,'profile':str(profile), 'samples':[]}
    save(directory/'environment.json', {k:env[k] for k in ['QT_FONT_DPI','QT_SCALE_FACTOR','QT_QPA_PLATFORM','QT_QUICK_BACKEND','QTWEBENGINE_CHROMIUM_FLAGS','FONTCONFIG_FILE','LANG','LD_LIBRARY_PATH','QML_IMPORT_PATH']})
    try:
        t0 = time.monotonic_ns()
        result['journey_start_ns'] = t0
        launch = None
        if kind!='old':
            root = BASE/'new/usr/libexec/gxde-aios/host'
            node_args = [str(root/'node_modules/node/bin/node')]
            if profiling:
                node_args += ['--cpu-prof','--cpu-prof-dir='+str(directory)]
            host = sp.Popen([*node_args,str(root/'scripts/start-host.mjs'),'web','--no-open','--host','127.0.0.1','--port','0'], env=env, cwd=profile/'home', stdout=sp.PIPE, stderr=open(directory/'host.stderr','wb'), start_new_session=True)
            result['host_pid'] = host.pid
            result['host_start_ns'] = t0
            result['host_samples'] = []
            buf = b''
            deadline = time.monotonic()+30
            while time.monotonic()<deadline:
                result['host_samples'].append(snapshot(-1,host.pid))
                if host.poll() is not None:
                    raise RuntimeError('Native host exited '+str(host.returncode))
                if select.select([host.stdout],[],[],.05)[0]:
                    buf += os.read(host.stdout.fileno(), 65536)
                    m = re.search(rb'http://127\.0\.0\.1:\d+/\?[^\s\x1b]+', buf)
                    if m:
                        launch = m[0].decode()
                        result['host_listener_ns'] = time.monotonic_ns()
                        break
            if not launch:
                # No credentials are persisted, even on a failed start.
                save(directory/'host-output-shape.json', {'bytes':len(buf),'lines':len(buf.splitlines())})
                raise RuntimeError('No launch URL from native host')
            result['host_readiness'] = native_ready(launch)
            result['host_ready_ns'] = time.monotonic_ns()
            env['GXDE_DSH_LAUNCH_URL'] = launch
        binary = BASE/({'old':'old/bin/gxde-ai-see','new':'new/usr/bin/gxde-aios-desktop','candidate':'candidate/usr/bin/gxde-aios-desktop'}[kind])
        ui_t0 = time.monotonic_ns()
        command = [str(binary),'--chat','-geometry','1000x700+100+100']
        if profiling:
            command = ['strace','-D','-ff','-ttt','-T','-e','trace=openat,newfstatat,access,mmap,connect,poll,ppoll,futex','-o',str(directory/'syscalls'),*command]
        ui = sp.Popen(command,env=env,cwd=profile/'home',stdout=open(directory/'ui.stdout','wb'),stderr=open(directory/'ui.stderr','wb'),start_new_session=True)
        result.update(ui_start_ns=ui_t0,main_pid=ui.pid)
        deadline = time.monotonic()+25
        first = None
        result['ui_samples']=[]
        while time.monotonic()<deadline:
            if ui.poll() is not None:
                raise RuntimeError('UI exited '+str(ui.returncode))
            result['ui_samples'].append(snapshot(ui.pid,result.get('host_pid')))
            window = x11.window(ui.pid)
            if window:
                wid, rect = window
                if 'mapped_ns' not in result:
                    result['mapped_ns'] = time.monotonic_ns()
                x,y,w,h = rect
                image = ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']).convert('RGB')
                roi = image.crop((min(250,w//3),80,w-25,h-25)).convert('L')
                hist = roi.histogram()
                dark = sum(hist[:145])
                light = sum(hist[220:])
                if 700 <= dark < roi.width*roi.height*.15 and light > roi.width*roi.height*.65:
                    first = image
                    result.update(first_frame_ns=time.monotonic_ns(),window=hex(wid),rect=rect,first_frame_ink=dark)
                    image.save(directory/'first-frame.png')
                    break
            time.sleep(.01)
        if first is None:
            raise RuntimeError('No painted body frame')
        if kind=='old':
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                p=directory/'core-rpc.json'
                events=json.loads(p.read_text()) if p.exists() else []
                ready=next((e for e in events if e['ok'] and e['method']=='gxde-ai-core/auth/providers/list'),None)
                if ready:
                    result['host_ready_ns']=ready['at_ns']
                    result['host_readiness']={'method':ready['method'],'ok':True}
                    break
                time.sleep(.02)
            else:
                raise RuntimeError('Old host did not complete a read-only provider inventory')
            core_start=json.loads((directory/'core-start.json').read_text())
            result['host_pid']=core_start['pid']
            result['host_start_ns']=core_start['at_ns']
        # Equalize the final RSS/UI-input geometry through the real X11 window.
        run('xdotool','windowsize',result['window'],'1000','700',env=env)
        run('xdotool','windowmove',result['window'],'100','100',env=env)
        wait_until=max(result['first_frame_ns'],result['host_ready_ns'])/1e9+2
        while time.monotonic()<wait_until:
            result['samples'].append(snapshot(ui.pid,result['host_pid']))
            time.sleep(.1)
        result['idle']=snapshot(ui.pid,result['host_pid'])
        x,y,w,h=x11.window(ui.pid)[1]
        ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']).save(directory/'ready.png')
        result['ready_rect']=[x,y,w,h]
        result['main_maps'] = sorted({line.split()[-1] for line in Path('/proc',str(ui.pid),'maps').read_text().splitlines() if '/' in line})
        webengine = any('libQt6WebEngine' in p for p in result['main_maps'])
        if webengine != (kind=='old'):
            raise RuntimeError('WebEngine loaded-dependency invariant failed')
        result['webengine_loaded']=webengine
        result['font_maps']={str(p['pid']): sorted({line.split()[-1] for line in Path('/proc',str(p['pid']),'maps').read_text().splitlines() if '.ttc' in line or '.ttf' in line}) for p in result['idle']['processes'] if p['role'] in ('main','renderer')}
        clipboard=sp.Popen(['xclip','-selection','clipboard','-in','-quiet'],stdin=sp.PIPE,stdout=sp.DEVNULL,stderr=sp.DEVNULL,env=env,start_new_session=True)
        try:
            clipboard.stdin.write(TEXT.encode())
            clipboard.stdin.close()
            run('xdotool','windowfocus','--sync',result['window'],env=env)
            run('xdotool','mousemove','--window',result['window'],'500','375','click','1',env=env)
            time.sleep(.08)
            run('xdotool','key','--clearmodifiers','ctrl+v',env=env)
            time.sleep(.12)
            run('xdotool','type','--clearmodifiers','--delay','15',' keyboard42',env=env)
            run('xdotool','key','--clearmodifiers','ctrl+a','ctrl+c',env=env)
            time.sleep(.12)
            copied=run('xclip','-selection','clipboard','-out',env=env)
            result['input_readback']=copied
            if copied != TEXT+' keyboard42':
                raise RuntimeError('Unicode paste / keyboard input did not round-trip')
            run('xdotool','key','Right',env=env)
            ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']).save(directory/'input.png')
            result['input_rss']=snapshot(ui.pid,result['host_pid'])
        finally:
            stop(clipboard)
        if kind != 'old':
            from settings_journey import check
            result['settings']=check(ui.pid,result['window'],directory,env,result['input_readback'])
        result['passed']=True
        result.update(first_frame_ms=(result['first_frame_ns']-ui_t0)/1e6,
                      journey_first_frame_ms=(result['first_frame_ns']-t0)/1e6,
                      host_ready_ms=(result['host_ready_ns']-t0)/1e6,
                      host_protocol_ready_ms=(result['host_ready_ns']-result['host_start_ns'])/1e6,
                      mapped_ms=(result['mapped_ns']-ui_t0)/1e6)
        print(directory.name, {k:round(result[k],2) for k in ['first_frame_ms','journey_first_frame_ms','host_ready_ms']}, {k:v for k,v in result['idle'].items() if k.endswith('_rss_kib')}, flush=True)
    except Exception as e:
        result.update(passed=False,error=str(e))
        print(directory.name,'FAILED',str(e),flush=True)
    finally:
        result['ui_cleanup']=stop(ui)
        result['host_cleanup']=stop(host)
        save(directory/'result.json',result)
    return result

def seat(out, order):
    if os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
        raise RuntimeError('Refusing inherited display')
    out.mkdir()
    Path('/tmp/.X11-unix').mkdir(mode=0o700, exist_ok=True)
    auth=out/'xauth'
    field=lambda b:struct.pack('!H',len(b))+b
    auth.write_bytes(b'\xff\xff'+field(b'')+field(b'')+field(b'MIT-MAGIC-COOKIE-1')+field(secrets.token_bytes(16)))
    auth.chmod(0o600)
    x=sp.Popen(['Xvfb','-displayfd','1','-auth',str(auth),'-nolisten','tcp','-noreset','-extension','GLX','-screen','0','1440x900x24','-dpi','96'],stdout=sp.PIPE,stderr=open(out/'xvfb.log','wb'),start_new_session=True)
    bus=None
    try:
        number=x.stdout.readline().decode().strip()
        if not number.isdigit():
            raise RuntimeError('Private Xvfb did not start')
        os.environ.update(DISPLAY=':'+number,XAUTHORITY=str(auth),XDG_RUNTIME_DIR=str(out))
        bus=sp.Popen(['dbus-daemon','--session','--nofork','--nopidfile','--print-address=1'],stdout=sp.PIPE,stderr=open(out/'dbus.log','wb'),start_new_session=True)
        os.environ['DBUS_SESSION_BUS_ADDRESS']=bus.stdout.readline().decode().strip()
        (out/'display.txt').write_text(run('xdpyinfo'))
        (out/'font-match.txt').write_text(run('fc-match','Noto Sans CJK SC')+'\n'+run('fc-match','sans-serif')+'\n')
        x11=X11()
        values=[trial(kind,n,x11,out) for n,kind in enumerate(order.split(','),1)]
        save(out/'summary.json',{'order':order.split(','),'results':values,'all_passed':all(r['passed'] for r in values)})
        return 0 if all(r['passed'] for r in values) else 1
    finally:
        save(out/'seat-cleanup.json',{'bus':stop(bus),'xvfb':stop(x)})

if __name__=='__main__':
    if sys.argv[1:2]==['--relay']:
        sys.exit(relay())
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',required=True)
    parser.add_argument('--order',default='old,new,new,old,old,new,new,old,old,new,new,old')
    args=parser.parse_args()
    sys.exit(seat(Path(args.out),args.order))
