#!/usr/bin/python3
"""F078: use the installed catalog test's authenticated fixture from the shipping Qt window."""
import argparse
from contextlib import ExitStack
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
from urllib.parse import urlsplit
from uuid import uuid4


def actor():
    from attachments.desktop import _Desktop, _run
    from attachments.verify import boot_display, stop
    from context_window.window import Window, area
    from panel_reading.window import _panel_pixels, active_owned

    assert {name for _, name in socket.if_nameindex()} == {'lo'} and 'DISPLAY' not in os.environ
    work = Path('/tmp/catalog-qt'); work.mkdir(mode=0o700)
    out = Path('/mnt/evidence'); app = Path('/mnt/app')
    control = json.load(sys.stdin); url = urlsplit(control['url']); provider = control['provider']
    assert control['discover'] and url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port
    c = http.client.HTTPConnection(url.hostname, url.port, timeout=6)
    c.request('GET', url.path+'?'+url.query); res = c.getresponse()
    assert res.status in (302,303)
    cookie = next(v.split(';',1)[0] for k,v in res.getheaders() if k.lower()=='set-cookie' and v.startswith('dsh-auth-'))
    res.read(); c.close()

    def observe(method, args):
        assert method in ('catalogMetadata/list', 'catalogMetadata/read')
        rid = str(uuid4())
        c = http.client.HTTPConnection(url.hostname, url.port, timeout=6)
        try:
            c.request('POST', '/api/'+method, json.dumps({'type':'client-request','method':method,'rpcId':rid,
                      'payload':{'args':args}}), {'Cookie':cookie,'Content-Type':'application/json'})
            res = c.getresponse(); message = json.loads(res.read())
            assert res.status==200 and message['rpcId']==rid and message['result']['ok']
            return message['result']['value']
        finally:
            c.close()

    def stored():
        return observe('catalogMetadata/read', {'request':{'provider':provider}})['models']

    def stage(name):
        with (out/'catalog-gui-stages.txt').open('a') as stages:
            print(name, file=stages)

    with ExitStack() as stack:
        boot_display(stack, work, isolated_socket_dir=True, screen_size=(1800,1200))
        ui = _Desktop(app, app, work, {}, {}, out); stack.callback(ui.accessibility.close)
        config = Path(ui.env['XDG_CONFIG_HOME'])/'GXDE'; config.mkdir()
        (config/'gxde-aios-desktop.conf').write_text('[ChatAppearance]\nscheme=dark\n')
        log = stack.enter_context((out/'catalog-gui.log').open('wb'))
        ui.main = sp.Popen([app,'--chat'], env=dict(ui.env,GXDE_DSH_LAUNCH_URL=control['url']),
                           cwd=work, stdout=log, stderr=log); stack.callback(stop,ui.main)
        xid = ui.window(ui.main.pid,'小埃同学',20,30,1000,710); _run('xdotool','windowactivate','--sync',xid)
        assert Path('/proc',str(ui.main.pid),'exe').samefile(app); win = Window(ui,xid)
        field = '完整模型目录元数据 JSON'

        def picture(name):
            assert active_owned(ui,win.xid) and win.xid != win.main
            x,y,r,b=area(win.xid); rect=(x,y,r-x,b-y)
            image,_=_panel_pixels(win.xid,rect,rect)
            image.save(out/name); image.close()
            return rect

        def diagnose():
            if sys.exc_info()[0] is None or not active_owned(ui,win.xid) or win.xid==win.main:
                return
            picture('catalog-failure-private.png')
            relevant=('目录','授权','设置模型','当前请求','提供者：','计价单位','上下文窗口','模型请求')
            nodes=[{'name':n.name,'states':n.states,'rect':n.rect,'text':n.text if n.name==field else None}
                   for n in ui.accessibility.nodes(ui.main.pid) if any(t in n.name for t in relevant)]
            (out/'catalog-failure-nodes.private.json').write_text(json.dumps(nodes,ensure_ascii=False,indent=2))
        stack.callback(diagnose)

        def press_key_on(node_name,role):
            n=win.reach(node_name,role)
            assert n.enabled and active_owned(ui,win.xid)
            win.click(node_name,role)

        def open_catalog():
            stage('open settings / model catalog')
            win.open_settings()
            ui.wait('target model settings loaded',lambda:(n:=win.node('请求设置模型')) and n.enabled)
            # The GXSettingsDialog section moves when the provider list first loads. Activate
            # the actual native radio rather than relying on the coordinates measured before that change.
            ui.find('模型目录', action=True)
            for _ in range(40):
                if (n:=win.node('模型目录','radio button')) and n.states & (1<<12): break
                win.key('Tab')
            else: press_key_on('模型目录','radio button')
            if not win.node('模型目录','radio button').states & (1<<4): win.key('space')
            ui.wait('catalog radio selected',lambda:win.node('模型目录','radio button').states & (1<<4))
            name = '官方目录中已配置的提供者'
            choices = [row['provider'] for row in observe('catalogMetadata/list', {})['providers']]
            index = choices.index(provider)
            stage('select actual catalog provider')
            ui.wait('enabled provider selector', lambda: (n:=win.node(name)) and n.enabled)
            win.click(name)
            assert _run('xdotool','getwindowpid',_run('xdotool','getwindowfocus','-f')) == str(ui.main.pid)
            ui.key('Home')
            for _ in range(index): ui.key('Down')
            ui.key('Return')
            ui.wait('catalog provider selected', lambda:any(n.name.startswith('提供者：'+provider+'\n') for n in ui.nodes()))

        def rendered_rows():
            n = win.node(field)
            try: return json.loads(n.text.replace('\u2029', '\n')) if n and n.text else None
            except ValueError: return None

        open_catalog(); before = stored()
        ui.wait('catalog contents on screen',lambda:rendered_rows()==before)
        assert before[1]=={'id':'catalog-id-only'} and before[0]['pricing']['source']=='provider'
        stage('preview genuine discovery')
        win.click('官方发现（不保存）'); ui.wait('discovery preview',lambda:any('已发现候选元数据，尚未保存' in n.name for n in ui.nodes()))
        assert rendered_rows()==before and stored()==before
        changed=json.loads(json.dumps(before)); changed[0]['name']='Updated in the native catalog editor'
        stage('edit scrollable model array')
        for _ in range(48):
            n = win.node(field)
            if n and n.enabled and n.states & (1<<12): break
            win.key('Tab')
        else: raise AssertionError('model array editor did not receive keyboard focus')
        win.key('ctrl+a')
        _run('xdotool','type','--clearmodifiers','--delay',0,'--',json.dumps(changed,ensure_ascii=True))
        ui.wait('changed draft on screen',lambda:rendered_rows()==changed); assert stored()==before
        stage('save and host readback')
        win.click('提交目录保存'); ui.wait('saved rows from native settings',lambda:stored()==changed)
        ui.wait('positive save receipt on screen',lambda:any('官方设置已保存并读回目录' in n.name for n in ui.nodes()))
        win.close_dialog(); open_catalog(); ui.wait('reopened confirmed catalog',lambda:rendered_rows()==changed)
        rect=picture('catalog-reopened-private.png')
        assert stored()==changed
        win.close_dialog(); win.key('alt+F4'); assert ui.main.wait(8)==0
        (out/'catalog-gui.json').write_text(json.dumps({'passed':True,'scope':'private Xvfb, not a device or visual signoff',
            'desktopSha256':hashlib.sha256(app.read_bytes()).hexdigest(),'provider':provider,'previewNoWrite':True,
            'explicitSave':True,'reopened':True,'idOnly':changed[1],'otherPriceFieldsUnchanged':changed[0]['pricing']==before[0]['pricing'],
            'windowPx':list(rect[2:]),'qtExit':ui.main.returncode},indent=2)+'\n')
        print('F078_QT_CATALOG_PASS',flush=True)


def main():
    if sys.argv[1:]==['--inside']:
        return actor()
    if os.environ.get('GXDE_CATALOG_PHASE')=='warm':
        assert Path('/mnt/app').is_file() and Path('/mnt/evidence').is_dir() and 'DISPLAY' not in os.environ
        env=dict(os.environ,LANG='zh_CN.UTF-8',LC_ALL='zh_CN.UTF-8',LOCPATH='/tmp/locales',QML_IMPORT_PATH='/mnt/sdk/lib/qt6/qml',
                 LD_LIBRARY_PATH='/mnt/sdk/lib',QT_ACCESSIBILITY='1',QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',
                 QT_QUICK_BACKEND='software',QT_QPA_PLATFORM='xcb',DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/no-system-bus')
        os.execvpe('dbus-run-session',['dbus-run-session','--',sys.executable,'-B',__file__,'--inside'],env)
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('rootfs','sdk','runtime','app','output'): parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args(); os.umask(0o077); args.output.mkdir(parents=True,exist_ok=False)
    tests=Path(__file__).resolve().parent
    cmd=['bwrap','--unshare-all','--die-with-parent','--new-session','--cap-drop','ALL','--clearenv','--ro-bind',args.rootfs.resolve(strict=True),'/',
         '--proc','/proc','--dev','/dev','--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt',
         '--ro-bind',tests,'/mnt/tests','--ro-bind',tests.parents[1]/'gxde-aios-plugins/packages/workspace/test/catalog-metadata-host.mjs','/mnt/check.mjs',
         '--ro-bind',args.runtime.resolve(strict=True),'/mnt/runtime','--ro-bind',args.app.resolve(strict=True),'/mnt/app',
         '--ro-bind',args.sdk.resolve(strict=True),'/mnt/sdk','--bind',args.output.resolve(),'/mnt/evidence','--chdir','/tmp',
         '--setenv','PATH','/usr/bin:/bin','--setenv','HOME','/tmp/home','--setenv','PYTHONDONTWRITEBYTECODE','1',
         '--','/bin/sh','-ec','umask 077; mkdir -p /tmp/home /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; '
         'localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; '
         'exec /mnt/runtime/node_modules/node/bin/node /mnt/check.mjs /mnt/runtime installed /mnt/evidence /mnt/tests/catalog_metadata_x11.py --window']
    sp.run(cmd,check=True,timeout=145)


if __name__=='__main__': main()
