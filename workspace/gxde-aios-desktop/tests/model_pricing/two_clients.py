#!/usr/bin/env python3
"""F083: one installed Host, two separate shipping settings windows, one stale draft.

Run once with --action save and once with --action cancel, with separate empty outputs.
No test-initiated settings writes after the fixture is installed. Only Qt can prompt.
"""
import argparse
import base64
from contextlib import ExitStack
from decimal import Decimal
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess as sp
import sys
import threading
import traceback
from urllib.parse import urlsplit
from uuid import uuid4

DEN = '计价分母（token）'
SAVE = '保存模型报价'
RELOAD = '重新读取模型设置'
SUCCESS = '已保存新报价；既有记录保留原费率'
CONFLICT = '报价来源、权限或配置修订已改变；未保存，请重新读取'
NS = 'llm-pi-ai'
PROVIDER = 'pricing-test'


def inside(action):
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Desktop, _private_environment, _run, _CHECKED
    from attachments.verify import boot_display, stop
    from balance_x11 import bounded_line
    from context_window.window import Window, area, inside as contained
    from model_pricing.window import digest, file_digest, text_of, TOKENS, READ_METHODS
    from panel_reading.window import active_owned, _panel_pixels
    from settings_keyboard_x11 import SettingsAccessibility

    assert __debug__ and not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY')
    assert {name for _, name in socket.if_nameindex()} == {'lo'}
    assert all(os.readlink('/proc/self/ns/'+k) != os.environ['OUTER_'+k.upper()] for k in ('net','pid','mnt'))
    root = Path('/tmp/pricing')
    home = root/'host'
    home.mkdir(mode=0o700, parents=True)
    app, out = Path('/mnt/app'), Path('/mnt/out')
    key = secrets.token_hex(24)
    expected, received = [], []
    report = {'action': action, 'passed': False, 'serverOnly': True, 'elf': file_digest(app),
              'windows': {}, 'controls': [], 'saveClicks': {'A':0,'B':0}, 'steps': {}, 'returns': []}

    def stage(label):
        report['stage'] = label
        (out/'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')

    def retire(proc, label):
        cleanup = proc.poll() is None
        stop(proc)
        report['returns'].append({'role':label, 'pid':proc.pid, 'exit':proc.returncode, 'cleanup':cleanup})

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            received.append(False)
            i = len(received)-1
            checks = {'nextTurn': i < len(expected), 'path': self.path == '/v1/chat/completions',
                      'authorization': self.headers.get('Authorization') == 'Bearer '+key,
                      'noCookie': not self.headers.get('Cookie')}
            report.setdefault('receiverChecks', []).append(checks)
            if not all(checks.values()):
                self.send_error(403)
                return
            size = int(self.headers['Content-Length'])
            assert 0 < size <= 262144
            body = json.loads(self.rfile.read(size))
            users = [text_of(m['content']) for m in body['messages'] if m['role']=='user']
            # An adapter may wrap a user message or add user-role context. The
            # unique marker must also match the exact native user event below.
            checks.update(stream=body.get('stream') is True, model=body.get('model') == 'sample',
                          oneMarker=sum(msg.count(expected[i]) for msg in users) == 1)
            if not all(checks.values()):
                self.send_error(400)
                return
            frames = [{'choices':[{'index':0,'delta':{'role':'assistant','content':'Received '+expected[i]},'finish_reason':None}]},
                      {'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]}, {'choices':[], 'usage':TOKENS}]
            data = ''.join('data: '+json.dumps({'id':'price','object':'chat.completion.chunk','model':'sample',
                                                 'created':1,**frame})+'\n\n' for frame in frames)
            raw = (data+'data: [DONE]\n\n').encode()
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            received[i] = True

    class Client(Window):
        def __init__(self, label):
            self.label = label
            wd = root/label
            wd.mkdir(mode=0o700)
            _private_environment(wd)
            ui = _Desktop(app, app, wd, {}, {}, out)
            ui.accessibility.close()
            ui.accessibility = SettingsAccessibility()
            stack.callback(ui.accessibility.close)
            ui.main = sp.Popen([app, '--chat'], env=dict(ui.env,GXDE_DSH_LAUNCH_URL=link), cwd=wd,
                               stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            stack.callback(retire,ui.main,label)
            xid = ui.window(ui.main.pid,'小埃同学',15 if label=='A' else 1245,35,1180,900)
            super().__init__(ui,xid)
            self.activate()
            ui.find('消息草稿')
            assert Path('/proc',str(ui.main.pid),'exe').samefile(app)
            maps = Path('/proc',str(ui.main.pid),'maps').read_text()
            assert '/libQt6Core.so.6.8.2\n' in maps
            sdk = ['/mnt/sdk/lib/qt6/qml/QtQuick/Controls/Gxde/libgxde_style_plugin.so',
                   '/mnt/sdk/lib/libgxde-bernese-qt6.so.0.1.1']
            assert all(x+'\n' in maps for x in sdk)
            report['windows'][label] = {'pid':ui.main.pid,'main':xid,'settings':[],
                'sdk':{Path(x).name:file_digest(x) for x in sdk}}

        def activate(self):
            _run('xdotool','windowactivate','--sync',self.xid)
            assert active_owned(self.ui,self.xid)

        def node(self, name, role=None):
            nodes = [n for n in self.ui.accessibility.nodes(self.ui.main.pid,role=role)
                     if n.name == name]
            visible = [n for n in nodes if n.visible]
            candidates = visible or nodes
            assert len(candidates) <= 1, 'ambiguous-control'
            return candidates[0] if candidates else None

        def reach(self, name, role=None):
            if self.ui.accessibility.title != '工作台设置':
                return super().reach(name, role)
            # Clipped controls need actual keyboard traversal before Qt exposes
            # their visible geometry. Never click the off-viewport coordinates.
            bounds = area(self.xid)
            for _ in range(64):
                node = self.node(name, role)
                if node and contained(node, bounds):
                    # The current-section scroll and the async account block can
                    # move a control after it first becomes visible.
                    def settled():
                        nonlocal node
                        previous, node = node, self.node(name, role)
                        return (node if node and previous and node.rect == previous.rect
                                and contained(node, bounds) and active_owned(self.ui, self.xid) else None)
                    return self.ui.wait('settled pricing control', settled)
                self.key('Tab')
            raise AssertionError('settings-control-not-visible')

        def fill(self, name, value):
            self.click(name)
            self.ui.wait('focused editor',lambda:self.node(name).states & (1<<12))
            self.key('ctrl+a')
            _run('xdotool','type','--clearmodifiers','--delay',1,'--',value)
            self.ui.wait('visible field',lambda:self.node(name).text==value)

        def strip(self, label, node):
            bounds = area(self.xid)
            assert active_owned(self.ui,self.xid) and contained(node,bounds)
            image, crop = _panel_pixels(self.xid,node.rect,(bounds[0],bounds[1],bounds[2]-bounds[0],bounds[3]-bounds[1]))
            lo,hi = image.convert('L').getextrema()
            assert hi-lo>=24, 'empty-control'
            path = out/(self.label+'-'+label+'.png')
            image.save(path)
            report['controls'].append({'client':self.label,'xid':self.xid,'case':label,'file':path.name,
                'sha256':file_digest(path),'crop':list(crop),'name':node.name,'text':node.text,'enabled':node.enabled})

        def editor(self):
            self.activate()
            self.key('ctrl+comma')
            self.wait_for_dialog('settings')
            transient = re.search(r'0x[0-9a-fA-F]+',_run('xprop','-id',self.xid,'WM_TRANSIENT_FOR'))
            assert transient and int(transient[0],16)==int(self.main)
            report['windows'][self.label]['settings'].append(self.xid)
            self.ui.accessibility.title = '工作台设置'
            self.click('模型请求','list item')
            self.ui.find('已读取宿主：尚无已管理账号。可添加 OpenAI 兼容账号。')
            self.ui.find('当前请求设置模型：pricing-test / sample')
            self.ui.wait('model ready', lambda: (n := self.node('请求设置模型')) and n.enabled)
            stage(self.label + '-select-pricing')
            self.click('计价单位', 'radio button')
            self.ui.wait('pricing selected', lambda: (n := self.node('计价单位','radio button')) and n.states & _CHECKED)
            stage(self.label + '-pricing-visible')

        def read(self, label, q, draft=None):
            name = ('提供者报价，修订：' if q['source']=='provider' else '自定义报价，修订：')+q['revision']
            self.ui.wait('same provider and quote revision', lambda: self.node(name))
            self.strip(label+'-revision',self.reach(name))
            assert self.node('计价端点：'+origin)
            field = self.reach(DEN)
            assert field.enabled and field.text==str(draft if draft is not None else q['perTokens'])
            assert self.node('报价币种').text==q['currency'] and self.node('输入单价').text==str(q['input'])
            assert self.node('输出单价').text==str(q['output'])
            self.strip(label+'-denominator',field)

        def observe_controls(self):
            if self.xid == self.main or self.ui.main.poll() is not None:
                return
            keep = {'计价单位', DEN, SAVE, RELOAD, SUCCESS, CONFLICT, '模型请求'}
            report.setdefault('onStop', {})[self.label] = [
                dict(name=n.name, rect=n.rect, enabled=n.enabled, checked=bool(n.states & _CHECKED))
                for n in self.ui.nodes() if n.name in keep]

        def save(self, status):
            assert self.reach(SAVE, 'push button').enabled
            self.click(SAVE, 'push button')
            report['saveClicks'][self.label]+=1
            # Observe what the user actually sees, not a success inferred from a new revision.
            message = self.ui.wait('pricing response', lambda: self.node(SUCCESS) or self.node(CONFLICT))
            self.strip('response', self.reach(message.name))
            assert message.name==status, 'incorrect-pricing-feedback'

        def leave(self):
            self.close_dialog()
            self.ui.accessibility.title = None

    def host_line(prefix, timeout=15):
        data = bounded_line(host.stdout.fileno(),timeout,1024*1024)
        assert data.startswith(prefix.encode()+b' ')
        return json.loads(data[len(prefix)+1:])

    def observe(op='observe', **args):
        host.stdin.write((json.dumps({'op':op,**args})+'\n').encode());host.stdin.flush()
        return host_line('W8_PRICING_'+('STOP' if op=='quit' else op.upper()))

    def rpc(method,args=None,*,setup=False):
        assert method in READ_METHODS or (setup and method=='settings/mutate' and not report['windows'])
        ident = str(uuid4())
        conn = HTTPConnection(address.hostname,address.port,timeout=10)
        try:
            conn.request('POST','/api/'+method,json.dumps({'type':'client-request','method':method,'rpcId':ident,
                'payload':{'args':args or {}}}),{'Cookie':cookie,'Content-Type':'application/json','x-gxde-pricing-observer':'1'})
            reply = conn.getresponse();body = json.loads(reply.read())
            assert reply.status==200 and body['rpcId']==ident and body['result']['ok'], 'host-refused'
            return body['result']['value']
        finally:
            conn.close()

    def config():
        return next(x for x in rpc('settings/describe')['namespaces'] if x['ns']==NS)

    def checkpoint(label):
        section = config()
        models = section['value']['providers'][PROVIDER]['models']
        assert models==section['user']['providers'][PROVIDER]['models']
        assert [m['id'] for m in models]==['sample','zz-peer']
        assert models[1]==neighbor and models[0]['pricing']['origin']==origin
        q = models[0]['pricing']
        patch = home/'dsh/profiles/web/cordis.patch.yml'
        wire = observe()
        assert not any(wire[k] for k in ('walletCommands','balanceViews','balanceActions','observerPrompts'))
        step = {'revision':section['revision'],'rate':{k:v for k,v in q.items() if k!='origin'},'originMatched':True,
                'otherRate':{k:v for k,v in neighbor['pricing'].items() if k!='origin'},'patchSha256':file_digest(patch),
                'mutationRequests':wire['settingsMutations'],'sessionPrompts':wire['sessionPrompts'],'received':len(received)}
        report['steps'][label] = step
        return q,step

    def history(label):
        rows = observe('durable',sessionId=sid)
        page = rpc('session/events',{'request':{'address':{'kind':'session','sessionId':sid},'maxMessages':100}})
        assert not page['hasMore'] and rows['assistants']==[s['event'] for s in page['records'] if s['type']=='event' and s['event']['type']=='assistant/message']
        assert len(rows['rows'])==len(rows['assistants'])==len(expected)
        for raw,item in zip(rows['rows'],rows['assistants']):
            data = base64.b64decode(raw['rawBase64'],validate=True)
            assert key.encode() not in data and digest(data)==raw['sha256'] and raw['seq']==item['seq']
        report.setdefault('history',{})[label] = {'rowHashes':[r['sha256'] for r in rows['rows']],
            'physicalSha256':rows['physicalSha256'],'decodedSha256':rows['decodedSha256']}
        return rows

    def send(marker,q):
        expected.append(marker)
        a.fill('消息草稿',marker)
        a.click('发送')
        def completed():
            page = rpc('session/events', {'request': {'address': {'kind': 'session', 'sessionId': sid}, 'maxMessages': 100}})
            assert not page['hasMore']
            ends = [s['event']['data']['reason']['kind'] for s in page['records']
                    if s['type'] == 'event' and s['event']['type'] == 'turn/end']
            if len(ends) < len(expected):
                return False
            report['turnOutcomes'] = ends
            users = [text_of(s['event']['data']['content']).strip() for s in page['records']
                     if s['type'] == 'event' and s['event']['type'] == 'user/message']
            assert [text for text in users if text in expected] == expected, 'unexpected-user-events'
            assert ends == ['completed'] * len(expected), 'unexpected-turn-result'
            return True

        a.ui.wait('native turn completion', completed, 25)
        a.ui.wait('visible response', lambda: any((n.text or n.name).strip() == 'Received '+marker for n in a.ui.nodes()))
        a.ui.wait('one complete received turn',lambda:len(received)==len(expected) and all(received))
        rows = history(marker)
        event = rows['assistants'][-1]
        assert text_of(event['data']['message']['content'])=='Received '+marker
        usage = event['data']['usage'];cost = usage['estimatedCost']
        assert usage['route']['provider']==PROVIDER and usage['route']['model']=='sample' and usage['route']['origin']==origin
        assert cost['rate']==q==usage['route']['pricing'] and all(cost[k]==q[k] for k in ('perTokens','revision','source','currency'))
        assert (usage['inputTokens'],usage['outputTokens'])==(8,2) and 'reportedCost' not in usage
        assert Decimal(str(cost['amount']))==Decimal(8*q['input']+2*q['output'])/q['perTokens']
        report.setdefault('estimates',[]).append({k:cost[k] for k in ('amount','perTokens','revision','source','currency')})
        return rows

    try:
        with ExitStack() as stack:
            stage('fixture')
            endpoint = ThreadingHTTPServer(('127.0.0.1',0),Receiver)
            stack.callback(endpoint.server_close)
            threading.Thread(target=endpoint.serve_forever,daemon=True).start();stack.callback(endpoint.shutdown)
            origin = 'http://127.0.0.1:'+str(endpoint.server_port)
            env = dict(os.environ,HOME=str(home),USERPROFILE=str(home),DSH_HOME=str(home/'dsh'),
                       DSH_AGENTS_HOME=str(home/'agents'),GXDE_TEST_PRICING_KEY=key)
            host = sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/model_pricing/host.mjs','seed',origin],
                            env=env,cwd=home,stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.DEVNULL,bufsize=0)
            stack.callback(retire,host,'Host')
            ready = host_line('W8_PRICING_READY',35)
            link = ready['link'];address=urlsplit(link)
            assert address.hostname=='127.0.0.1' and address.query
            report['host'] = ready['identity']
            conn = HTTPConnection(address.hostname,address.port,timeout=10)
            conn.request('GET',address.path+'?'+address.query);resp=conn.getresponse()
            assert resp.status in (302,303)
            cookie = next(v.split(';',1)[0] for k,v in resp.getheaders() if k.lower()=='set-cookie' and v.startswith('dsh-auth-'))
            resp.read();conn.close()
            before = config();original = before['value']['providers'][PROVIDER]['models'][0]
            rate = dict(origin=origin,source='provider',revision='sample-v1',perTokens=200,currency='USD',input=3,output=5)
            neighbor = dict(original,id='zz-peer',pricing=dict(rate,perTokens=500,currency='CNY',input=7,output=11,revision='peer-v1'))
            op = {'op':'set','path':['providers',PROVIDER,'models'],'value':[dict(original,pricing=rate),neighbor]}
            rpc('settings/mutate',{'ns':NS,'expectedRevision':before['revision'],'ops':[op]},setup=True)
            q0,seed = checkpoint('setup')
            assert q0==rate and seed['mutationRequests']==1 and seed['revision']>before['revision']
            stage('create-session')
            boot_display(stack,root,isolated_socket_dir=True,screen_size=(2480,1100))
            a = Client('A')
            a.click('新会话');a.wait_for_dialog('new session')
            a.fill('主机工作目录（可留空）',str(home/'project'));a.click('确认')
            a.ui.wait('new session closed',lambda:active_owned(a.ui,a.main));a.xid=a.main
            sessions = a.ui.wait('new session',lambda:rpc('session/list',{'_request':{}})['items'])
            assert len(sessions)==1
            sid=sessions[0]['sessionId']
            stage('history-before-edit')
            previous=send('first quote',rate)
            stage('two-open-editors')
            b = Client('B')
            assert a.ui.main.pid!=b.ui.main.pid and a.ui.home!=b.ui.home
            def on_exit(exc_type, exc, tb):
                if exc_type:
                    for win in (a, b):
                        win.observe_controls()
            stack.push(on_exit)
            for win in (a,b):
                stage(win.label+'-open')
                win.editor();win.read('original',rate)
            assert a.xid!=b.xid
            stage('B-draft')
            b.fill(DEN,'50');b.read('draft',rate,50)
            _,initial=checkpoint('same-revision')
            assert initial['revision']==seed['revision'] and initial['mutationRequests']==1
            stage('A-save')
            a.activate();a.fill(DEN,'1000');a.save(SUCCESS)
            new,saved=checkpoint('A-confirmed')
            assert new['revision']!=rate['revision'] and new==dict(rate,perTokens=1000,source='custom',revision=new['revision'])
            assert saved['mutationRequests']==2 and saved['revision']>initial['revision']
            a.read('confirmed',new)
            stage('B-retained-draft')
            b.activate();b.read('stale',rate,50)
            assert checkpoint('B-before-action')[1]==saved
            stage('B-'+action)
            if action=='save':
                b.save(CONFLICT)
                assert not b.node(SAVE).enabled and b.node(RELOAD).enabled and b.node(DEN).text=='50'
                assert checkpoint('B-refused')[1]==saved
                stage('B-reload')
                b.click(RELOAD)
            else:
                b.leave()
                assert checkpoint('B-cancelled')[1]==saved
                stage('B-reopen')
                b.editor()
            b.read('reread',new)
            assert b.node(SAVE).enabled and b.node(CONFLICT) is None
            assert checkpoint('B-refreshed')[1]==saved
            assert history('after-edits')==previous
            stage('same-session-after-edit')
            b.leave();b.key('alt+F4');assert b.ui.main.wait(12)==0
            a.activate();a.leave()
            after=send('next quote',new)
            assert after['rows'][0]==previous['rows'][0] and after['assistants'][0]==previous['assistants'][0]
            assert checkpoint('after-turn')[0]==new
            stage('exit')
            a.key('alt+F4');assert a.ui.main.wait(12)==0
            final=observe('quit');assert host.wait(15)==0
            assert final['settingsMutations']==2 and final['sessionCreates']==1
            assert final['sessionPrompts']==len(received)==2 and all(received)
            assert all(p['status']==200 and not p['observer'] for p in final['prompts'])
            report['finalCounters']=final
        assert len(report['returns'])==3 and all(not p['cleanup'] and p['exit']==0 for p in report['returns'])
        report['passed']=True;stage('complete')
    except Exception as error:
        report['receiverAccepted'] = received
        report['failure']={'type':type(error).__name__,'sites':[[Path(f.filename).name,f.lineno] for f in traceback.extract_tb(error.__traceback__)[-6:]]}
        stage(report['stage']);raise SystemExit(1) from None


def main():
    if not __debug__:
        raise SystemExit(2)
    if sys.argv[1:] in (['--inside','save'],['--inside','cancel']):
        return inside(sys.argv[2])
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('app','rootfs','sdk','runtime','output'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--action',choices=('save','cancel'),required=True)
    args=parser.parse_args();os.umask(0o077);args.output.mkdir(parents=True,exist_ok=False)
    cmd=['bwrap','--unshare-all','--new-session','--die-with-parent','--clearenv','--cap-drop','ALL',
         '--ro-bind',args.rootfs.resolve(strict=True),'/', '--proc','/proc','--dev','/dev',
         '--tmpfs','/tmp','--tmpfs','/mnt','--tmpfs','/run','--tmpfs','/dev/shm',
         '--ro-bind',args.app.resolve(strict=True),'/mnt/app','--ro-bind',args.runtime.resolve(strict=True),'/mnt/runtime',
         '--ro-bind',args.sdk.resolve(strict=True),'/mnt/sdk','--ro-bind',Path(__file__).resolve().parents[1],'/mnt/tests',
         '--bind',args.output.resolve(),'/mnt/out','--chdir','/tmp']
    env={'HOME':'/tmp/home','PATH':'/usr/bin:/bin','XDG_RUNTIME_DIR':'/tmp/run','QT_QPA_PLATFORM':'xcb',
         'QT_QUICK_BACKEND':'software','LD_LIBRARY_PATH':'/mnt/sdk/lib','QML_IMPORT_PATH':'/mnt/sdk/lib/qt6/qml',
         'QT_ACCESSIBILITY':'1','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1','DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus',
         'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true','PYTHONDONTWRITEBYTECODE':'1',
         **{'OUTER_'+k.upper():os.readlink('/proc/self/ns/'+k) for k in ('pid','net','mnt')}}
    for k,v in env.items():cmd+=['--setenv',k,v]
    cmd+=['--','/bin/sh','-ec','umask 077; mkdir -p /tmp/home /tmp/run /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; '
          'localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; export LOCPATH=/tmp/locales LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8; '
          'exec dbus-run-session -- python3 -B /mnt/tests/model_pricing/two_clients.py --inside "$1"','--',args.action]
    return sp.run(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=170).returncode


if __name__=='__main__':
    sys.exit(main())
