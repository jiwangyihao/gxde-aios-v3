#!/usr/bin/env python3
"""F083: drive the shipping price editor; compare the actual assistant/message records before and after a cold host restart."""
import argparse
from contextlib import ExitStack
from decimal import Decimal
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import socket
import subprocess as sp
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Desktop, _run
    from attachments.verify import boot_display, stop
    from context_window.window import Window
    root = Path('/tmp/pricing'); root.mkdir(mode=0o700); hp = root/'host'; hp.mkdir(mode=0o700)
    out = Path('/mnt/out'); app = Path('/mnt/app'); node = '/mnt/runtime/node_modules/node/bin/node'
    assert 'DISPLAY' not in os.environ and os.readlink('/proc/self/ns/net') != os.environ['OUTER_NET']
    assert {n for _,n in socket.if_nameindex()} == {'lo'}
    requests = []; key = uuid4().hex

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            assert self.path == '/v1/chat/completions' and self.client_address[0] == '127.0.0.1'
            assert self.headers.get('authorization') == 'Bearer '+key and 'cookie' not in self.headers
            req = json.loads(self.rfile.read(int(self.headers['content-length'])))
            assert req['model'] == 'sample' and req['stream'] is True
            turn = len(requests); assert turn < 2
            users = [m['content'] for m in req['messages'] if m['role'] == 'user']
            marker = 'W8 pricing '+('A','B')[turn]
            def has_marker(content):
                text = content if isinstance(content, str) else '\n'.join(part['text'] for part in content if part.get('type') == 'text')
                return marker in {line.strip() for line in text.splitlines()}
            assert sum(has_marker(content) for content in users) == 1, 'Missing or duplicated request marker'
            requests.append(marker)
            def event(delta, finish, usage=None):
                payload = {'id':'pricing-'+str(turn),'model':'sample','object':'chat.completion.chunk','created':int(time.time()),'choices':[{'index':0,'delta':delta,'finish_reason':finish}]}
                if usage is not None: payload['usage']=usage
                return 'data: '+json.dumps(payload)+'\n\n'
            data=(event({'role':'assistant','content':'Received '+marker},None)+event({},'stop',{'prompt_tokens':8,'completion_tokens':2,'total_tokens':10})+'data: [DONE]\n\n').encode()
            self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)

    with ExitStack() as stack:
        ep=ThreadingHTTPServer(('127.0.0.1',0),Endpoint); stack.callback(ep.server_close)
        threading.Thread(target=ep.serve_forever,daemon=True).start();stack.callback(ep.shutdown)
        receiver='http://127.0.0.1:'+str(ep.server_port)
        boot_display(stack,root,isolated_socket_dir=True,screen_size=(1800,1200))
        report={'surface':'isolated X11/Openbox, shipping Qt and packaged host, synthetic provider response','elf':hashlib.sha256(app.read_bytes()).hexdigest(),
                'runtimeManifest':hashlib.sha256(Path('/mnt/runtime/gxde-host-runtime.json').read_bytes()).hexdigest(),'receipts':{}}
        def start(mode):
            env=dict(os.environ,HOME=str(hp),USERPROFILE=str(hp),DSH_HOME=str(hp/'dsh'),DSH_AGENTS_HOME=str(hp/'agents'),GXDE_TEST_PRICING_KEY=key)
            env.pop('DISPLAY',None);env.pop('AT_SPI_BUS_ADDRESS',None)
            p=sp.Popen([node,'/mnt/tests/model_pricing/host.mjs',mode,receiver],stdin=sp.PIPE,stdout=sp.PIPE,stderr=stack.enter_context((out/('host-'+mode+'.log')).open('wb')),cwd=hp,env=env,bufsize=0); stack.callback(stop,p)
            deadline=time.monotonic()+35
            while select.select([p.stdout],[],[],max(0,deadline-time.monotonic()))[0]:
                line=p.stdout.readline(); assert line, 'packaged host exited during startup'
                if line.startswith(b'W8_PRICING_READY '): link=json.loads(line.removeprefix(b'W8_PRICING_READY '))['link'];break
            else:raise AssertionError('packaged host did not publish its own URL')
            u=urlsplit(link);assert u.hostname=='127.0.0.1' and u.query
            conn=http.client.HTTPConnection(u.hostname,u.port,timeout=8);conn.request('GET',u.path+'?'+u.query);res=conn.getresponse();assert res.status in (302,303)
            cookie=next(v.split(';',1)[0] for k,v in res.getheaders() if k.lower()=='set-cookie' and v.startswith('dsh-auth-'));res.read();conn.close()
            def rpc(method, args=None):
                c=http.client.HTTPConnection(u.hostname,u.port,timeout=12); rid=str(uuid4());c.request('POST','/api/'+method,json.dumps({'type':'client-request','method':method,'rpcId':rid,'payload':{'args':args or {}}}),{'Cookie':cookie,'Content-Type':'application/json'});r=c.getresponse();body=json.loads(r.read());c.close();assert r.status==200 and body['rpcId']==rid and body['result']['ok'],method;return body['result']['value']
            ui_root=root/('qt-'+mode);ui_root.mkdir(mode=0o700);ui=_Desktop(app,app,ui_root,{}, {},out);stack.callback(ui.accessibility.close)
            config=Path(ui.env['XDG_CONFIG_HOME'])/'GXDE';config.mkdir();(config/'gxde-aios-desktop.conf').write_text('[ChatAppearance]\nscheme=dark\n')
            ui.main=sp.Popen([app,'--chat'],env=dict(ui.env,GXDE_DSH_LAUNCH_URL=link),cwd=ui_root,stdout=sp.DEVNULL,stderr=stack.enter_context((out/('qt-'+mode+'.log')).open('wb')));stack.callback(stop,ui.main)
            xid=ui.window(ui.main.pid,'小埃同学',15,35,1000,710);_run('xdotool','windowactivate','--sync',xid);assert Path('/proc',str(ui.main.pid),'exe').samefile(app)
            return p,rpc,ui,Window(ui,xid)
        def quit(p,ui,win):
            win.close_dialog()
            win.key('alt+F4')
            assert ui.main.wait(12) == 0
            response, _ = p.communicate(input=b'quit\n', timeout=15)
            assert b'W8_PRICING_STOP' in response.splitlines() and p.returncode == 0
        def quote(rpc):
            sections=rpc('settings/describe')['namespaces'];sec=next(n for n in sections if n['ns']=='llm-pi-ai')
            return sec['value']['providers']['pricing-test']['models'][0].get('pricing'),sec['revision']
        def open_editor(win):
            win.open_settings();win.click('计价单位','radio button');win.reach('计价分母（token）');win.reach('保存模型报价')
        def set_field(win,name,value):
            win.click(name);win.key('ctrl+a');_run('xdotool','type','--clearmodifiers','--delay',1,'--',value)
            assert win.ui.wait('rendered '+name,lambda:(n:=win.node(name)) and n.text==value)
        def events(rpc,sid):
            page=rpc('session/events',{'request':{'address':{'kind':'session','sessionId':sid},'maxMessages':200}});assert not page['hasMore']
            return [r['event'] for r in page['records'] if r['type']=='event']
        def history(rpc,sid):
            return [{'seq':e['seq'],'usage':e['data']['usage']} for e in events(rpc,sid) if e['type']=='assistant/message' and 'usage' in e['data']]
        def send(rpc,ui,sid,label,count):
            assert rpc('session/prompt',{'request':{'sessionId':sid,'requestId':str(uuid4()),'mode':'queue','content':[{'type':'text','text':'W8 pricing '+label}]}})['accepted']
            ui.wait('real turn completed '+label,lambda:len([e for e in events(rpc,sid) if e['type']=='turn/end'])==count,25)
            return history(rpc,sid)
        def estimate(row,q,amount):
            usage=row['usage'];money=usage['estimatedCost'];assert usage['inputTokens']==8 and usage['outputTokens']==2
            assert 'reportedCost' not in usage and Decimal(str(money['amount']))==Decimal(amount) and money['currency']=='USD' and money['perTokens']==q['perTokens']
            assert money['revision']==q['revision'] and money['source']=='custom' and money['rate']==q
            assert usage['route']['provider']=='pricing-test' and usage['route']['model']=='sample' and usage['route']['origin']==receiver and money['at']==usage['route']['at']
            return {'seq':row['seq'],'inputTokens':8,'outputTokens':2,'amount':money['amount'],'currency':money['currency'],'perTokens':money['perTokens'],'source':'custom','revision':q['revision']}
        p,rpc,ui,win=start('seed');sid=rpc('session/create',{'request':{'workspaceId':rpc('workspace/create',{'request':{'path':str(hp/'project')}})['workspace']['workspaceId'],'agentPreset':'standard'}})['sessionId']
        rpc('session/selectModel',{'request':{'sessionId':sid,'provider':'pricing-test','model':'sample'}});open_editor(win)
        assert quote(rpc)[0] is None
        for name,value in [('报价币种','USD'),('输入单价','2'),('输出单价','4'),('计价分母（token）','0')]:set_field(win,name,value)
        before=quote(rpc);win.click('保存模型报价');ui.wait('invalid denominator',lambda:any('计价分母必须是' in n.name for n in ui.nodes()));assert quote(rpc)==before and requests==[]
        def save(units):
            set_field(win,'计价分母（token）',str(units));win.click('保存模型报价');q=ui.wait('authorized quote persisted',lambda:(q if (q:=quote(rpc)[0]) and q['perTokens']==units else None));assert q['source']=='custom' and q['origin']==receiver and q['currency']=='USD' and q['input']==2 and q['output']==4 and 'cachedRead' not in q and 'cachedWrite' not in q;return q
        qa=save(100);a=send(rpc,ui,sid,'A',1);assert len(a)==1;report['receipts']['A']=estimate(a[0],qa,'0.24')
        qb=save(1000);assert qb['revision']!=qa['revision'] and history(rpc,sid)==a and requests==['W8 pricing A'];ab=send(rpc,ui,sid,'B',2);assert len(ab)==2 and ab[0]==a[0];report['receipts']['B']=estimate(ab[1],qb,'0.024');pid=p.pid;qtpid=ui.main.pid
        quit(p,ui,win);p,rpc,ui,win=start('reopen');assert p.pid!=pid and ui.main.pid!=qtpid;open_editor(win);ui.wait('cold GUI reads price',lambda:(n:=win.node('计价分母（token）')) and n.text=='1000');assert quote(rpc)[0]==qb
        assert history(rpc,sid)==ab and requests==['W8 pricing A','W8 pricing B'];quit(p,ui,win);report.update(passed=True,coldFullUsageUnchanged=True,quotaWritesFromObserver=0,realRequests=len(requests));(out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print('PASS F083: A 0.24 USD /100; B 0.024 USD /1000; both original events unchanged after cold restart')


def main():
    if sys.argv[1:]==['--inside']:return inside()
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('rootfs','sdk','runtime','app','output'):p.add_argument('--'+k,type=Path,required=True)
    a=p.parse_args();os.umask(0o077);a.output.mkdir(parents=True,exist_ok=False)
    cmd=['bwrap','--unshare-all','--new-session','--die-with-parent','--cap-drop','ALL','--clearenv','--ro-bind',a.rootfs.resolve(strict=True),'/','--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/dev/shm','--tmpfs','/mnt','--ro-bind',a.sdk.resolve(strict=True),'/mnt/sdk','--ro-bind',a.runtime.resolve(strict=True),'/mnt/runtime','--ro-bind',a.app.resolve(strict=True),'/mnt/app','--ro-bind',Path(__file__).resolve().parents[1],'/mnt/tests','--bind',a.output.resolve(),'/mnt/out','--chdir','/tmp']
    env={'PATH':'/usr/bin:/bin','HOME':'/tmp/home','XDG_RUNTIME_DIR':'/tmp/run','LD_LIBRARY_PATH':'/mnt/sdk/lib','QML_IMPORT_PATH':'/mnt/sdk/lib/qt6/qml','QT_QUICK_BACKEND':'software','QT_QPA_PLATFORM':'xcb','QT_ACCESSIBILITY':'1','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1','OUTER_NET':os.readlink('/proc/self/ns/net'),'DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus','DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true'}
    for k,v in env.items():cmd+=['--setenv',k,v]
    cmd+=['--','/bin/sh','-ec','umask 077; mkdir -p /tmp/home /tmp/run /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; export LOCPATH=/tmp/locales LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8; exec dbus-run-session -- python3 -B /mnt/tests/model_pricing/window.py --inside']
    sp.run(cmd,check=True,timeout=165)


if __name__=='__main__':main()
