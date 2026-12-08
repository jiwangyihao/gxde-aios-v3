#!/usr/bin/env python3
"""Run scene.py with one isolated real GXDE Wayland compositor. No host display fallback."""
from __future__ import annotations
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import sysconfig
import tempfile
import time

HERE = Path(__file__).resolve().parent
GX = '4831f4d763e742227c7b5acdabba3ab5e709459b6b409178e7292199dc373466'
LAB = '0314bd2f3e2d1ccfdba772fce6f8433c42a1178789bdca1df2ab18f8c236f32d'
ARCH = sysconfig.get_config_var('MULTIARCH')

def need(truth, why):
    if not truth: raise RuntimeError(why)

def digest(path):
    with Path(path).open('rb') as stream: return hashlib.file_digest(stream,'sha256').hexdigest()

def receipt(path, data):
    with Path(path).open('x') as stream: json.dump(data,stream,indent=2);stream.write('\n')

def stop(child):
    if child.poll() is None:
        child.terminate()
        try: child.wait(timeout=5)
        except sp.TimeoutExpired: child.kill();child.wait(timeout=3)

def owned_socket(path, process):
    until=time.monotonic()+15
    while True:
        need(process.poll() is None, 'private-service-exited')
        if path.exists():
            with socket.socket(socket.AF_UNIX) as client:
                try: client.connect(str(path))
                except (FileNotFoundError,ConnectionRefusedError): pass
                else:
                    pid,uid,_=struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    need(pid==process.pid and uid==os.getuid(),'socket-owner-mismatch');return
        need(time.monotonic()<until,'private-socket-timeout');time.sleep(.04)

def inside():
    import dbus
    report={'scope':'private headless labwc hosting real gxde-wlcom','stage':'isolation','ok':False}; children={}; default=Path('/run/f052'); parent=Path('/run/parent'); out=Path('/evidence')
    try:
        for n in ('pid','net','mnt','ipc'):
            need(os.readlink('/proc/self/ns/'+n)!=os.environ['F052_OUTER_'+n.upper()],'outer-namespace')
        need(set(n for _,n in socket.if_nameindex())=={'lo'} and 'DISPLAY' not in os.environ and 'WAYLAND_SOCKET' not in os.environ,'external-display-or-network')
        for d in (default,parent,Path('/tmp/compositor'),Path('/tmp/lab-config')): d.mkdir(mode=0o700)
        Path('/tmp/lab-config/rc.xml').write_text('<labwc_config/>\n')
        bus_template='<busconfig><type>session</type><listen>unix:path={}</listen><auth>EXTERNAL</auth><policy context="default"><allow own="*"/><allow send_destination="*"/><allow receive_sender="*"/></policy></busconfig>'
        with ExitStack() as stack:
            def start(label,args,env):
                proc=sp.Popen(args,env=env,cwd='/tmp',stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL);children[label]=proc;stack.callback(stop,proc);return proc
            env=dict(os.environ,HOME='/tmp/compositor',XDG_RUNTIME_DIR=str(default),XDG_CONFIG_HOME='/tmp/compositor/config',XDG_CACHE_HOME='/tmp/compositor/cache')
            for name in ('session','access'):
                report['stage']=name+'-bus'; path=default/(name+'.bus'); conf=default/(name+'.conf');conf.write_text(bus_template.format(path));proc=start(name,['/usr/bin/dbus-daemon','--nofork','--nopidfile','--config-file='+str(conf)],env);owned_socket(path,proc)
            env.update(DBUS_SESSION_BUS_ADDRESS='unix:path=/run/f052/session.bus',AT_SPI_BUS_ADDRESS='unix:path=/run/f052/access.bus',DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/no-system-bus'); bus=dbus.bus.BusConnection(env['DBUS_SESSION_BUS_ADDRESS']);stack.callback(bus.close); daemon=dbus.Interface(bus.get_object('org.freedesktop.DBus','/org/freedesktop/DBus',introspect=False),'org.freedesktop.DBus')
            report['stage']='labwc';labenv=dict(env,XDG_RUNTIME_DIR=str(parent),WLR_BACKENDS='headless',WLR_HEADLESS_OUTPUTS='1',WLR_RENDERER='pixman',LABWC_UPDATE_ACTIVATION_ENV='0',WLR_XWAYLAND='/lab/usr/bin/Xwayland'); labenv.pop('WAYLAND_DISPLAY',None); lab=start('labwc',['/lab/usr/bin/labwc','-C','/tmp/lab-config'],labenv);owned_socket(parent/'wayland-0',lab)
            report['stage']='gxde-wlcom';gx=start('gxde-wlcom',['/gx/usr/bin/gxde-wlcom','-d','-D','noxwayland','-D','logtostdout'],dict(env,WAYLAND_DISPLAY=str(parent/'wayland-0'),WLR_BACKENDS='wayland',WLR_WL_OUTPUTS='1',WLR_RENDERER='pixman',KYWC_RENDERER='pixman'));owned_socket(default/'wayland-0',gx)
            deadline=time.monotonic()+8
            while not daemon.NameHasOwner('org.gxde.Portal',timeout=1):
                need(gx.poll() is None and time.monotonic()<deadline,'gxde-portal-owner-not-ready');time.sleep(.04)
            owner=str(daemon.GetNameOwner('org.gxde.Portal',timeout=1));need(int(daemon.GetConnectionUnixProcessID(owner,timeout=1))==gx.pid,'portal-owner-is-not-compositor');report['compositorOwnsSocketAndDBus']=True
            scene_path = '/probe/contrast_scene.py' if env.get('F052_CONTRAST') == '1' else '/probe/scene.py'
            report['stage']='scene';scene=start('scene',['/usr/bin/python3','-I','-B',scene_path],dict(env,WAYLAND_DISPLAY='wayland-0',QT_QPA_PLATFORM='wayland'));rc=scene.wait(timeout=192);report['sceneExit']=rc
            need(gx.poll() is None and lab.poll() is None and str(daemon.GetNameOwner('org.gxde.Portal',timeout=1))==owner,'compositor-lifetime-changed');report['sameCompositorAfterScene']=True
            need(rc==0,'consumer-scene-failed');report['ok']=True;report['stage']='complete'
    except (RuntimeError,sp.TimeoutExpired,OSError) as error:
        report['error']=str(error) if type(error) is RuntimeError else type(error).__name__
    finally:
        report['processExits']={k:p.returncode for k,p in children.items()};receipt(out/'compositor.json',report)
    return 0 if report['ok'] else 1

def outer():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('app','runtime','sdk','gx','lab','foreground','artifacts'): parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--contrast', action='store_true', help='Run only the owned maximized/fullscreen contrast with contrast_peer as --foreground')
    a=parser.parse_args(); app,runtime,sdk,gx,lab,peer=(getattr(a,k).resolve(strict=True) for k in ('app','runtime','sdk','gx','lab','foreground'))
    need(digest(gx/'usr/bin/gxde-wlcom')==GX and digest(lab/'usr/bin/labwc')==LAB,'wrong-compositor-distribution');need(app.is_file() and peer.is_file() and (runtime/'gxde-host-runtime.json').is_file(),'incomplete-runtime')
    qml=next((r for r in (Path('lib')/ARCH/'qt6/qml',Path('lib/qt6/qml'),Path('qml')) if (sdk/r/'QtQuick/Controls/Gxde/qmldir').is_file()),None);need(qml is not None,'genuine-qt-controls-required');sdk_lib=f'/sdk/lib:/sdk/lib/{ARCH}'
    a.artifacts.mkdir(mode=0o700,parents=True,exist_ok=True);out=Path(tempfile.mkdtemp(prefix='authority-',dir=a.artifacts.resolve()));print(out,flush=True)
    argv=['bwrap','--die-with-parent','--new-session','--unshare-all','--cap-drop','ALL','--clearenv','--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--dev','/dev','--proc','/proc','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/dev/shm','--dir','/etc']
    def ro(src,dst):argv.extend(['--ro-bind',str(src),str(dst)])
    # A private share tree can accept the compositor's resources without modifying /usr.
    argv += ['--tmpfs', '/usr/share']
    for name in ('X11', 'xkeyboard-config-2', 'fonts', 'fontconfig', 'icons', 'locale', 'glib-2.0', 'mime', 'glvnd', 'vulkan', 'drirc.d', 'wayland', 'qt6'):
        resource = Path('/usr/share') / name
        if resource.is_dir(): ro(resource, resource)
    for name in ('ld.so.cache','fonts','localtime','alternatives'):
        if (Path('/etc')/name).exists():ro(Path('/etc')/name,'/etc/'+name)
    # Do not expose the real account database, system bus, display, HOME or credentials.
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='input-',dir=out) as tmp:
        temp=Path(tmp); (temp/'passwd').write_text(f'qa:x:{os.getuid()}:{os.getgid()}:QA:/tmp/compositor:/bin/sh\n');(temp/'group').write_text(f'qa:x:{os.getgid()}:\n');(temp/'machine-id').write_text(secrets.token_hex(16)+'\n');(temp/'hosts').write_text('127.0.0.1 localhost\n');(temp/'nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files\n'); sample=temp/'owned';sample.mkdir(mode=0o700);(sample/'note.txt').write_text('F052 harmless local input '+secrets.token_hex(16)+'\n');(sample/'note.txt').chmod(0o400)
        for n in ('passwd','group','machine-id','hosts','nsswitch.conf'):ro(temp/n,'/etc/'+n)
        ro(sample,'/input');ro(sdk,'/sdk');ro(gx,'/gx');ro(lab,'/lab');ro(gx/'etc/gxde-wlcom','/etc/gxde-wlcom');ro(gx/'usr/share/gxde-wlcom','/usr/share/gxde-wlcom');ro(app,'/app/gxde-aios-desktop');ro(peer,'/probe/foreground')
        for n in ('run.py','scene.py','host.mjs','reader.py'):ro(HERE/n,'/probe/'+n)
        if a.contrast:
            ro(HERE/'contrast_scene.py', '/probe/contrast_scene.py')
            receipt(out/'contrast-inputs.json', {'scene':digest(HERE/'contrast_scene.py'), 'peerSource':digest(HERE/'contrast_peer.c')})
        for n in ('node_modules','packages','package.json','gxde-host-runtime.json'):ro(runtime/n,'/runtime/'+n)
        plugins=HERE.parents[2]/'gxde-aios-plugins';ro(plugins/'scripts','/runtime/scripts');ro(plugins/'test/context-host.mjs','/runtime/test/context-host.mjs')
        if Path('/usr/local').is_dir(): argv += ['--tmpfs', '/usr/local']
        for root, mount in ((gx, '/gx'), (lab, '/lab')):
            for directory in ('usr/share/dbus-1', 'etc/dbus-1'):
                if (root / directory).is_dir(): argv += ['--tmpfs', f'{mount}/{directory}']
        argv+=['--bind',str(out),'/evidence','--chdir','/tmp','--remount-ro','/']
        env={'PATH':'/usr/bin:/bin:/lab/usr/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8','XDG_CONFIG_DIRS':'/etc/xdg','XDG_DATA_DIRS':'/usr/share','XDG_CURRENT_DESKTOP':'GXDE','XDG_SESSION_TYPE':'wayland','LD_LIBRARY_PATH':f'/gx/usr/lib/{ARCH}:/lab/usr/lib/{ARCH}','F052_INFLIGHT_PRIVATE':'1','QT_QUICK_BACKEND':'software','LIBGL_ALWAYS_SOFTWARE':'1','PYTHONDONTWRITEBYTECODE':'1','F052_DESKTOP_ENV':json.dumps({'LD_LIBRARY_PATH':sdk_lib,'QML_IMPORT_PATH':str(Path('/sdk')/qml),'QT_QUICK_BACKEND':'software'})}
        if a.contrast: env['F052_CONTRAST']='1'
        for n in ('pid','mnt','net','ipc'):env['F052_OUTER_'+n.upper()]=os.readlink('/proc/self/ns/'+n)
        for k,v in env.items():argv+=['--setenv',k,v]
        argv+=['--','/usr/bin/python3','-I','-B','/probe/run.py','--inside']
        receipt(out/'inputs.json',{k:{'path':str(f),'sha256':digest(f)} for k,f in {'desktop':app,'hostManifest':runtime/'gxde-host-runtime.json','compositor':gx/'usr/bin/gxde-wlcom','labwc':lab/'usr/bin/labwc','foreground':peer,'sdkQmldir':sdk/qml/'QtQuick/Controls/Gxde/qmldir','sample':sample/'note.txt',**{n:HERE/n for n in ('run.py','scene.py','reader.py','host.mjs')}}.items()});rc=sp.run(argv,timeout=220,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}).returncode
        (out/'launcher.exit').write_text(str(rc)+'\n');return rc

if __name__=='__main__':
    os.umask(0o077);sys.exit(inside() if sys.argv[1:]==['--inside'] else outer())
