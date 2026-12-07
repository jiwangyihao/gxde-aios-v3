#!/usr/bin/env python3
"""Click the installed shell's real main tray menu. No keepalive service or Host is started."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile

from attachments.desktop import _private_environment, _run
from attachments.verify import boot_display, require, stop
from entrypoint_tray import _TrayExercise, _inside, _process, _window
from installed_entrypoints_x11 import TITLES, boot_tray, wait

QUIT = '退出 GXDE AIOS'
ERROR = '无法移除保活启用标记；保活请求仍然保留。'
DRAFT = '消息草稿'
MARK = b'# This user requested desktop and managed Host keepalive.\n'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def owned_ids(pid):
    fields = dict(line.split(':', 1) for line in Path('/proc', str(pid), 'status').read_text().splitlines())
    uid = list(map(int, fields['Uid'].split()))
    caps = int(fields['CapEff'], 16)
    require(uid == [os.getuid()] * 4 and uid[0] != 0 and caps == 0, 'Expected an ordinary owner without effective capabilities')
    return {'uid': uid[0], 'effectiveCapabilities': caps}


def marker_state(path):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o600,
            'Unexpected marker type, mode or owner')
    return {'inode': st.st_ino, 'sha256': digest(path.read_bytes()), 'mode': stat.S_IMODE(st.st_mode), 'mtimeNs': st.st_mtime_ns}


def active(xid):
    return int(_run('xdotool', 'getactivewindow')) == int(xid, 16)


def click_quit(ui, label):
    icons = ui.wait('one primary XEmbed icon', lambda: ui.ready_icons(1))
    kind, rows, record = ui.menu(icons[0]['xid'])
    require(kind == 'global', 'Refusing to click an unidentified or Todo tray menu')
    ui.save_popup(record['popup'], ui.popup_pixels(record['popup']), label + '-menu')
    x, y, w, h = rows[QUIT]['rect']
    _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', '1')
    record['selected'] = QUIT
    return record


def case_worker(case):
    for name in ('pid', 'net', 'mnt'):
        require(os.readlink('/proc/self/ns/' + name) != os.environ['LX15_OUTER_' + name.upper()], 'Not in private ' + name + ' namespace')
    require(os.getuid() == os.geteuid() != 0 and os.environ['HOME'] == '/tmp/profile/home' and
            not any(os.getenv(k) for k in ('DISPLAY','WAYLAND_DISPLAY','WAYLAND_SOCKET')) and
            os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:'), 'Inherited desktop or unexpected identity')
    root, output, app = Path('/tmp/profile'), Path('/proof'), Path('/install/bin/gxde-aios-desktop')
    os.umask(0o077)
    for key in ('HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_CACHE_HOME','XDG_RUNTIME_DIR','XDG_STATE_HOME'):
        Path(os.environ[key]).mkdir(mode=0o700, parents=True, exist_ok=True)
    locale = root/'locale'; locale.mkdir()
    sp.run(['localedef','--no-archive','-i','zh_CN','-f','UTF-8',str(locale/'zh_CN.UTF-8')], check=True, timeout=15)
    os.environ.update(LOCPATH=str(locale), LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
    marker = Path(os.environ['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop/keepalive/k9-enabled'
    marker.parent.mkdir(mode=0o700, parents=True); marker.write_bytes(MARK); marker.chmod(0o600)
    before = marker_state(marker)
    if case == 'refused': marker.parent.chmod(0o500)
    require(os.access(marker.parent, os.W_OK) == (case == 'normal'), 'Test owner can bypass the fixture permissions')
    report = {'case':case, 'status':'failed', 'identity':owned_ids(os.getpid()), 'elfSha256':digest(app.read_bytes()),
              'fixture':'pre-existing synthetic opt-in; not a UI opt-in or a running scheduler', 'markerBefore':before,
              'markerDirMode':stat.S_IMODE(marker.parent.stat().st_mode), 'menus':[]}
    try:
        with ExitStack() as stack:
            boot_display(stack, root); _private_environment(output)
            log = stack.enter_context((output/'desktop.log').open('wb'))
            child = sp.Popen([app,'--chat'], stdin=sp.DEVNULL, stdout=log, stderr=log); stack.callback(stop,child)
            # An empty stalonetray can own the selection without mapping its window.
            report['tray'] = boot_tray(stack, argparse.Namespace(tray=Path('/tray/stalonetray')), root, before_application=False)
            ui = _TrayExercise(child.pid, output, '/tray/stalonetray'); stack.callback(ui.accessibility.close)
            report['app'] = {**ui.primary, **owned_ids(child.pid)}
            ids = ui.wait('mapped primary Chat', lambda: [x for x in ui.named_windows(TITLES['chat']) if ui.mapped(x)])
            require(len(ids) == 1, 'Ambiguous Chat window'); xid = ids[0]; report['workbenchXid'] = xid
            if case == 'refused':
                require(active(xid), 'Chat must receive the draft keystrokes')
                draft = ui.find(DRAFT); ui.click_node(draft)
                _run('xdotool','type','--clearmodifiers','LX15-original'); ui.wait('original draft', lambda: ui.ui()['draft'] == 'LX15-original')
                _run('xdotool','key','--clearmodifiers','alt+F4'); ui.wait('workbench hidden to tray',lambda:not ui.mapped(xid))
                report['hiddenBeforeQuit'] = True
            report['menus'].append(click_quit(ui, case))
            if case == 'refused':
                ui.wait('original workbench returned to foreground',lambda:ui.mapped(xid) and active(xid))
                def notice():
                    hits=[n for n in ui.nodes() if ERROR in (n.name,n.text)]
                    return hits[0] if len(hits)==1 else None
                node=ui.wait('specific visible keepalive failure',notice,timeout=4)
                require(_inside(node.rect,_window(xid)['rect']) and active(xid), 'Notice is not in the foreground Chat client')
                from PIL import ImageGrab
                x,y,w,h=node.rect
                image=ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']); image.save(output/'failure-notice.png')
                require(len(image.convert('L').getcolors(256))>1, 'Notice painted no text or detail')
                report['failure']={'reason':ERROR,'rect':list(node.rect),'client':_window(xid)['rect'],'samePrimary':_process(child.pid)==ui.primary,
                                   'activeXid':hex(int(_run('xdotool','getactivewindow'))),'marker':marker_state(marker),'noticePng':digest((output/'failure-notice.png').read_bytes())}
                require(report['failure']['marker']==before and ui.ui()['draft']=='LX15-original','Failure changed opt-in or original draft')
                ui.click_node(ui.find(DRAFT))
                _run('xdotool', 'key', 'End')
                _run('xdotool', 'type', '--clearmodifiers', '--', '-continued')
                ui.wait('editing after refusal', lambda: ui.ui()['draft'] == 'LX15-original-continued')
                report['failure']['draftContinued'] = True
                # Restoring permissions is not an exit request. Only a second deliberate tray click may withdraw the marker.
                marker.parent.chmod(0o700); require(child.poll() is None and marker_state(marker)==before,'Implicit retry after permissions changed')
                report['menus'].append(click_quit(ui,'explicit-retry'))
            rc=child.wait(timeout=8); report['exit']=rc; report['markerRemoved']=not marker.exists()
            require(rc==0 and report['markerRemoved'],'Tray exit did not remove only our opt-in and stop the original process normally')
            wait('primary XEmbed icon released', lambda:not ui.embedded()); report['traySurvived']=_process(report['tray']['pid'])==ui.tray_process
            require(report['traySurvived'],'Tray manager did not survive application exit')
            report['status']='passed'
    finally:
        write_json(output/'result.json',report)


def main():
    if len(sys.argv)==3 and sys.argv[1]=='--private-case':
        require(sys.argv[2] in ('normal','refused'),'Unknown case'); case_worker(sys.argv[2]); return
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',required=True,type=Path,help='Privately installed gxde-aios-desktop executable')
    parser.add_argument('--tray',required=True,type=Path,help='Real stalonetray executable')
    parser.add_argument('--qml-root',required=True,type=Path); parser.add_argument('--bernese-dir',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path); parser.add_argument('--case',choices=('normal','refused'),required=True)
    a=parser.parse_args(); app, tray, qml, libs=[p.resolve(strict=True) for p in (a.app,a.tray,a.qml_root,a.bernese_dir)]
    require(app.name == 'gxde-aios-desktop' and app.parent.name == 'bin', 'Supply the executable from the installed bin directory')
    os.umask(0o077); a.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    output=Path(tempfile.mkdtemp(prefix=a.case+'-',dir=a.output.resolve()));print('LX15 evidence:',output,flush=True)
    cmd=['bwrap','--die-with-parent','--new-session','--unshare-all','--uid','1000','--gid','1000','--cap-drop','ALL','--clearenv',
         '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
         '--dev','/dev','--proc','/proc','--perms','01777','--tmpfs','/tmp','--perms','01777','--dir','/tmp/.X11-unix',
         '--perms','0700','--dir','/tmp/profile','--perms','0700','--dir','/tmp/profile/runtime','--tmpfs','/run','--dir','/etc','--dir','/var/lib/xkb']
    for f in ('fonts','alternatives','passwd','group','machine-id','localtime'):
        cmd+=['--ro-bind-try','/etc/'+f,'/etc/'+f]
    cmd+=['--ro-bind',str(app.parent.parent),'/install','--ro-bind',str(tray),'/tray/stalonetray',
          '--ro-bind',str(qml),'/kit/qml','--ro-bind',str(libs),'/kit/lib','--ro-bind',str(Path(__file__).resolve().parent),'/qa',
          '--bind',str(output),'/proof','--chdir','/tmp']
    env={'PATH':'/usr/bin:/bin','HOME':'/tmp/profile/home','XDG_CONFIG_HOME':'/tmp/profile/config','XDG_DATA_HOME':'/tmp/profile/data',
         'XDG_CACHE_HOME':'/tmp/profile/cache','XDG_STATE_HOME':'/tmp/profile/state','XDG_RUNTIME_DIR':'/tmp/profile/runtime',
         'XDG_CURRENT_DESKTOP':'GXDE','LD_LIBRARY_PATH':'/kit/lib:/kit/qml/QtQuick/Controls/Gxde','QML_IMPORT_PATH':'/kit/qml',
         'QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software','QT_QUICK_CONTROLS_STYLE':'QtQuick.Controls.Gxde','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1',
         'DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus','GSETTINGS_BACKEND':'memory','LANG':'C.UTF-8','LC_ALL':'C.UTF-8',
         'QT_ACCESSIBILITY':'1','PYTHONDONTWRITEBYTECODE':'1','OMP_THREAD_LIMIT':'1','DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true'}
    for key in ('pid','net','mnt'): env['LX15_OUTER_'+key.upper()]=os.readlink('/proc/self/ns/'+key)
    for k,v in env.items():cmd+=['--setenv',k,v]
    cmd+=['/usr/bin/dbus-run-session','--','/usr/bin/python3','-B','/qa/'+Path(__file__).name,'--private-case',a.case]
    write_json(output/'command.json',cmd)
    with (output/'launcher.log').open('wb') as log: rc=sp.run(cmd,stdout=log,stderr=log,timeout=90).returncode
    (output/'exit').write_text(str(rc)+'\n');sys.exit(rc)


if __name__=='__main__': main()
