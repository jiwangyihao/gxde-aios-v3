"""One synthetic X11 seat: physical input only, read-only accessibility and window capture."""
from collections import deque
from contextlib import ExitStack
import hashlib
import importlib
import json
import locale
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import threading
import time

from PIL import ImageGrab

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from todo_edit_conflict.ui import UI, run
from attachments.verify import stop
from run import CASES, CASE_MODULES

APP = Path('/mnt/install/usr/bin/gxde-aios-desktop')


def reply(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def closing(ui):
    closed = []
    for _ in range(3):
        if ui.proc.poll() is not None:
            break
        ids = [x for x in ui.windows() if any(part in run('xdotool','getwindowname',x)
                                               for part in ('待办', '传送门', 'GXDE AIOS'))]
        if not ids:
            break
        active = sp.run(['xdotool','getactivewindow'], text=True, capture_output=True).stdout.strip()
        ident = active if active in ids else ids[0]
        ui.window_info(ident)  # Prove the WM target belongs to this actor before sending input.
        ui.action('normal-wm-close', 'windowactivate','--sync',ident,'key','--clearmodifiers','alt+F4')
        deadline = time.monotonic() + 5
        while ui.proc.poll() is None and ident in ui.windows() and time.monotonic() < deadline:
            time.sleep(.05)
        closed.append(ident)
    rc = ui.proc.wait(timeout=8)
    assert rc == 0 and closed, 'Installed desktop did not exit normally through the window manager'
    return {'pid':ui.proc.pid, 'qtExit':rc, 'windows':closed, 'method':'WM Alt+F4 / waitpid'}


def picture(ui, label):
    assert re.fullmatch(r'[A-Za-z0-9_-]+', label), 'Unsafe evidence name'
    xid = run('xdotool','getactivewindow')
    info = ui.window_info(xid)
    text = run('xwininfo','-id',xid)
    x,y,width,height = (int(re.search(r'^\s*'+pattern+r':\s*(-?\d+)',text,re.M)[1])
                        for pattern in ('Absolute upper-left X','Absolute upper-left Y','Width','Height'))
    assert x >= 0 and y >= 0 and width > 0 and height > 0
    path = ui.proof / (label + '.png')
    with ImageGrab.grab(bbox=(x,y,x+width,y+height),xdisplay=os.environ['DISPLAY']) as image:
        image.save(path)
    return {'file':str(path.relative_to('/mnt/evidence')), 'window':info, 'width':width,'height':height,
            'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def main():
    name, mode, case = sys.argv[1:]
    assert re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,30}',name) and mode in ('--todo','--portal')
    assert case in CASES
    assert Path(os.environ['HOME']).parent == Path('/mnt/profile/clients') / name
    assert os.environ['M9_TEST_HOME'] == os.environ['HOME'] and os.environ.get('GXDE_DSH_LAUNCH_URL') is None
    setup = json.loads(sys.stdin.readline())
    scene = importlib.import_module(CASE_MODULES.get(case, case))
    active_locale = locale.setlocale(locale.LC_ALL, '')
    codeset = locale.nl_langinfo(locale.CODESET)
    assert active_locale == os.environ['LC_ALL'] and codeset == 'UTF-8', 'Private locale did not load'
    # Private bus and X server. Never use an inherited desktop or personal AT-SPI bus.
    assert re.fullmatch(r':\d+(?:\.0)?',os.environ['DISPLAY'])
    diagnostics = deque(maxlen=10)
    with ExitStack() as stack:
        address = 'unix:path=' + str(Path(os.environ['XDG_RUNTIME_DIR']) / 'access-bus')
        bus = sp.Popen(['dbus-daemon','--session','--nofork','--nopidfile','--address='+address,'--print-address=1'],
                       stdout=sp.PIPE, stderr=sys.stderr, stdin=sp.DEVNULL, text=True)
        stack.callback(stop,bus)
        assert bus.stdout.readline().strip().split(',')[0] == address, 'Private accessibility bus did not start'
        os.environ.update(AT_SPI_BUS_ADDRESS=address, XDG_CURRENT_DESKTOP='OPENBOX', XDG_SESSION_TYPE='x11')
        run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',address)
        wm = sp.Popen(['openbox','--sm-disable','--config-file','/etc/xdg/openbox/rc.xml'],
                      stdout=sys.stderr,stderr=sys.stderr,stdin=sp.DEVNULL)
        stack.callback(stop,wm)
        until = time.monotonic() + 8
        while True:
            check = run('xprop','-root','_NET_SUPPORTING_WM_CHECK')
            ready = re.search(r'\b(0x[0-9a-fA-F]+)\s*$', check)
            if ready and int(ready[1],16) and wm.poll() is None:
                break
            assert wm.poll() is None and time.monotonic() < until, f'Private WM: exit={wm.poll()}, check={check}'
            time.sleep(.05)
        app_env = dict(os.environ, GXDE_DSH_LAUNCH_URL=setup.pop('url'))
        if case in ('todo_confirm_bulk', 'todo_confirm_bulk_before'):
            app_env.update(QT_QPA_PLATFORMTHEME='kde', XDG_CURRENT_DESKTOP='KDE', KDE_SESSION_VERSION='6')
        app = sp.Popen([str(APP),mode], env=app_env,
                       stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.PIPE)
        stack.callback(stop,app)
        assert os.path.samefile('/proc/%d/exe'%app.pid,APP)
        def collect():
            for row in app.stderr:
                line = row.decode('utf8',errors='replace').strip()
                if ('qml' in line.lower() or 'gxde' in line.lower()) and not re.search(r'http|cookie|token|auth|pass|secret|bearer',line,re.I):
                    diagnostics.append(line[:350])
        threading.Thread(target=collect,daemon=True).start()
        ui = UI(app,os.environ['F050_RUN'])
        if mode == '--todo':
            window = (scene.attach(ui, setup['owner']) if hasattr(scene, 'attach')
                      else ui.attach(setup['owner']))['window']
        else:
            def portal_id():
                return next((x for x in ui.windows() if '传送门' in run('xdotool','getwindowname',x)),None)
            xid = ui.wait(portal_id,'installed Portal window',20)
            ui.action('size-portal','windowsize','--sync',xid,1240,870,'windowmove','--sync',xid,16,24,
                      'windowactivate','--sync',xid)
            window = ui.window_info(xid)
        stack.callback(ui.access.close)
        reply({'ready':True,'qtPid':app.pid,'window':window,'desktopId':name,'argv':[str(APP),mode],
               'display':os.environ['DISPLAY'],'config':os.environ['XDG_CONFIG_HOME'],
               'locale':active_locale,'codeset':codeset,
               'busHash':hashlib.sha256(os.environ['DBUS_SESSION_BUS_ADDRESS'].encode()).hexdigest()})
        for line in sys.stdin:
            command = json.loads(line); op = command['op']; args = command.get('args',{})
            try:
                if op == '@close':
                    result = closing(ui); reply({'value':result}); return
                if op == '@photo': result = picture(ui,args['label'])
                else: result = scene.act(ui,op,args)
                reply({'value':result})
            except Exception as ex:
                reply({'error':str(ex)[:2400], 'op':op, 'qml':list(diagnostics),
                       'x11':run('xwininfo','-root','-tree').splitlines()[:85] if app.poll() is None else [],
                       'controls':[(node.name,node.rect) for node in ui.access.nodes() if node.name][:100] if app.poll() is None else []})
        raise RuntimeError('Actor closed without an orderly desktop exit')


if __name__ == '__main__':
    main()
