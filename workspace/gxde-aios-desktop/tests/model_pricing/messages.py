#!/usr/bin/env python3
"""F068/F083: one installed Qt session, native DeepSeek and quoted Messages on private HTTP peers."""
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
import time
import traceback
from urllib.parse import urlsplit
from uuid import uuid4

NATIVE = 'deepseek-official'
QUOTED = 'openrouter'
MODEL = 'deepseek-v4-pro'
PROMPT = 'Compare the same sample.'
REFS = {NATIVE:'QA_NATIVE_MESSAGES_KEY', QUOTED:'QA_QUOTED_MESSAGES_KEY'}
COUNTS = dict(input_tokens=8, output_tokens=2, cache_read_input_tokens=1, cache_creation_input_tokens=1)


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Accessibility, _Desktop, _private_environment, _run
    from attachments.verify import boot_display, stop
    from balance_x11 import bounded_line
    from context_window.window import Window, area, inside as contained
    from model_pricing.window import digest, file_digest, text_of, number, UNKNOWN, DISCLAIMER
    from panel_reading.window import active_owned

    assert __debug__ and not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY')
    assert {n for _,n in socket.if_nameindex()} == {'lo'} and not Path('/dev/input').exists()
    assert all(os.readlink('/proc/self/ns/'+key) != os.environ['OUTER_'+key.upper()] for key in ('net','pid','mnt'))
    root = Path('/tmp/pricing')
    home = root/'host'
    home.mkdir(mode=0o700, parents=True)
    app, out = Path('/mnt/app'), Path('/mnt/out')
    keys = {slot:secrets.token_hex(24) for slot in REFS}
    origins, turns, wire, frozen = {}, [], [], []
    report = dict(passed=False, serverOnly=True, elf=file_digest(app), wire=wire, views=[], history={},
                  settlements=[], launches=[], returns=[])

    def stage(label):
        report['stage'] = label
        data = json.dumps(report,ensure_ascii=False,indent=2)+'\n'
        assert not any(value in data for value in (*keys.values(), *origins.values()))
        (out/'result.json').write_text(data)

    def retire(proc, role):
        cleanup = proc.poll() is None
        stop(proc)
        report['returns'].append(dict(role=role,pid=proc.pid,exit=proc.returncode,cleanup=cleanup))

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            wire.append(dict(provider=self.server.slot,method='GET',unexpected=True))
            self.send_error(400)

        def do_POST(self):
            slot = self.server.slot
            row = dict(provider=slot,method='POST',accepted=False)
            wire.append(row)
            try:
                assert len(wire)==len(turns) and slot==turns[-1]['provider']
                turn = turns[-1]
                target = urlsplit(self.path)
                assert self.client_address[0]=='127.0.0.1' and target.path=='/anthropic/v1/messages'
                assert not self.headers.get('Cookie') and not self.headers.get('Authorization')
                assert self.headers.get_all('x-api-key')==[keys[slot]]
                size = int(self.headers['Content-Length'])
                assert 0<size<=524288
                raw = self.rfile.read(size)
                assert not any(k.encode() in raw for k in keys.values())
                body = json.loads(raw)
                assert body['model']==MODEL and body['stream'] is True
                # The adapter can append a context update as a user message.
                # Never let an identical prompt in an older turn satisfy this one.
                messages = body['messages']
                start = 0
                if len(turns)>1:
                    previous = turns[-2]['answer']
                    index, = [i for i,m in enumerate(messages)
                              if m['role']=='assistant' and previous in text_of(m['content'])]
                    start = index+1
                users = [text_of(m['content']) for m in messages[start:] if m['role']=='user']
                assert sum(line.strip()==PROMPT for value in users for line in value.splitlines())==1
                effort = body['output_config']['effort']
                thinking = body['thinking']['type']
                assert effort==turn['reasoningEffort']
                assert thinking==('enabled' if slot==NATIVE else 'adaptive')
                if slot==NATIVE:
                    assert self.headers['x-deepseek-harness-session-id']==sid
                usage = dict(COUNTS)
                # Only the documented OpenRouter extension has cost/is_byok.
                # Do not inject a currency or an OpenAI bill into native Messages.
                if slot==QUOTED and turn['extension'] is not None:
                    usage.update(cost=turn['extension'], is_byok=False, cost_details=None)
                message = dict(id=turn['id'], type='message', role='assistant', model=MODEL, content=[],
                               stop_reason=None, stop_sequence=None, usage=dict(COUNTS,output_tokens=0,service_tier='standard'))
                frames = [dict(type='message_start',message=message),
                          dict(type='content_block_start',index=0,content_block=dict(type='text',text='')),
                          dict(type='content_block_delta',index=0,delta=dict(type='text_delta',text=turn['answer'])),
                          dict(type='content_block_stop',index=0),
                          dict(type='message_delta',delta=dict(stop_reason='end_turn',stop_sequence=None),usage=usage),
                          dict(type='message_stop')]
                payload = ''.join('event: '+f['type']+'\ndata: '+json.dumps(f)+'\n\n' for f in frames).encode()
                row.update(path=target.path,model=MODEL,effort=effort,thinking=thinking,promptSha256=digest(PROMPT.encode()),
                           usage=usage,answerSha256=digest(turn['answer'].encode()),replySha256=digest(payload))
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.send_header('Content-Length',str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                row['accepted'] = True
            except Exception as error:
                row['failureLine'] = traceback.extract_tb(error.__traceback__)[-1].lineno
                self.send_error(400)

    def protocol(prefix, timeout=16):
        data = bounded_line(host.stdout.fileno(),timeout,1024*1024)
        assert data.startswith(prefix.encode()+b' ')
        return json.loads(data[len(prefix)+1:])

    def observe(op='observe', **args):
        host.stdin.write((json.dumps(dict(op=op,**args))+'\n').encode())
        host.stdin.flush()
        return protocol('W8_PRICING_'+('STOP' if op=='quit' else op.upper()))

    def rpc(method, **args):
        assert method in ('credentials/set','settings/replace','settings/describe','session/list',
                          'session/events','session/projections')
        rid = str(uuid4())
        conn = HTTPConnection('127.0.0.1',address.port,timeout=10)
        try:
            frame = dict(type='client-request', method=method, rpcId=rid, payload=dict(args=args))
            conn.request('POST','/api/'+method,json.dumps(frame),
                         {'Cookie':cookie,'Content-Type':'application/json','x-gxde-pricing-observer':'1'})
            response = conn.getresponse()
            data = response.read()
            assert response.status==200 and not any(k.encode() in data for k in keys.values())
            reply = json.loads(data)
            assert reply['rpcId']==rid and reply['result']['ok']
            return reply['result'].get('value')
        finally:
            conn.close()

    def section(name):
        return next(v for v in rpc('settings/describe')['namespaces'] if v['ns']==name)

    def configure():
        for slot,ref in REFS.items():
            rpc('credentials/set',ref=ref,value=keys[slot])
        def replace(ns, value):
            rpc('settings/replace',ns=ns,section=value,expectedRevision=section(ns)['revision'])
            assert section(ns)['user']==value
        replace('llm-deepseek',dict(baseURL=origins[NATIVE]+'/anthropic',apiKeyEnv=REFS[NATIVE]))
        quote = dict(input=5,output=0,cachedRead=0,cachedWrite=0,currency='CAD',perTokens=1000,
                     source='custom',origin=origins[QUOTED],revision=str(uuid4()))
        model = dict(id=MODEL,name='Quoted Messages',contextWindow=1048576,maxTokens=4096,input=['text'],
                     reasoningEfforts={'low':'low','high':'high'},compat={'forceAdaptiveThinking':True},pricing=quote)
        profile = dict(api='anthropic-messages',displayName='Relay',baseURL=origins[QUOTED]+'/anthropic',
                       apiKeyEnv=REFS[QUOTED],models=[model],retryPolicy={'mode':'normal','maxRetries':0})
        replace('llm-pi-ai',dict(providers={QUOTED:profile}))
        replace('agent-default-model',dict(provider=NATIVE,model=MODEL))
        return quote

    def events():
        page = rpc('session/events',request=dict(address=dict(kind='session',sessionId=sid),maxMessages=128))
        assert not page['hasMore']
        return [r['event'] for r in page['records'] if r['type']=='event']

    def projections():
        return rpc('session/projections',request=dict(sessionId=sid))['values']

    def start_host(phase, stack):
        nonlocal host, address, cookie
        stage(phase+'-host')
        env = dict(PATH='/usr/bin:/bin', HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'),
                   DSH_AGENTS_HOME=str(home/'agents'), GXDE_CATALOG_PRICING='1', BROWSER='/bin/false',
                   DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true')
        host = sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/model_pricing/host.mjs',
                         'seed' if phase=='warm' else 'reopen',origins[NATIVE]],cwd=home,env=env,
                        stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.DEVNULL,bufsize=0)
        stack.callback(retire,host,phase+'-host')
        ready = protocol('W8_PRICING_READY',35)
        assert report.setdefault('host',ready['identity'])==ready['identity']
        address = urlsplit(ready['link'])
        assert address.hostname=='127.0.0.1' and address.query
        conn = HTTPConnection(address.hostname,address.port,timeout=10)
        try:
            conn.request('GET',address.path+'?'+address.query)
            response = conn.getresponse()
            assert response.status in (302,303)
            cookie = next(v.split(';',1)[0] for k,v in response.getheaders() if k.lower()=='set-cookie' and v.startswith('dsh-auth-'))
            response.read()
        finally:
            conn.close()
        report['launches'].append(dict(phase=phase,hostPid=host.pid))
        return ready['link']

    def finish_host(phase):
        final = observe('quit')
        assert host.wait(15)==0
        assert final['walletCommands']==final['balanceActions']==final['balanceViews']==0
        report[phase+'Final'] = final

    def settle():
        stop_at = time.monotonic()+20
        while True:
            log = events()
            ends = [e for e in log if e['type']=='turn/end']
            if len(ends)==len(turns):
                break
            assert time.monotonic()<stop_at
            time.sleep(.08)
        assert not any(e['type'] in ('tool/call','llm/retry','assistant/attempt') for e in log)
        if ends[-1]['data']['reason']['kind']!='completed':
            err = ends[-1]['data']['reason'].get('error',{})
            report['errorCode'] = re.sub('[^A-Z_0-9]','',str(err.get('code','')))[:60]
            raise AssertionError('failed-turn')
        assert len(wire)==len(turns) and all(r['accepted'] for r in wire)
        assistants = [e for e in log if e['type']=='assistant/message']
        users = [e for e in log if e['type']=='user/message' and e['data']['source']['kind']=='user']
        assert len(assistants)==len(users)==len(turns)
        assert len({u['data']['source']['rpcId'] for u in users})==len(turns)
        assert all(text_of(u['data']['content']).strip()==PROMPT for u in users)
        row = assistants[-1]
        # buildRequest reuses the active header while the resolved envelope is unchanged.
        header = next(e for e in reversed(log) if e['type']=='request/header' and e['seq']<row['seq'])
        turn = turns[-1]
        selection = {k:turn[k] for k in ('provider','model','reasoningEffort')}
        config = header['data']['header']['config']
        assert {k:config.get(k) for k in selection}==selection
        previous_end = ends[-2]['seq'] if len(ends)>1 else -1
        assert previous_end<users[-1]['seq']<row['seq']<ends[-1]['seq']
        assert row['data']['turn']==ends[-1]['data']['turn']==len(turns)
        for kind in ('step/start','step/end'):
            step, = [e for e in log if e['type']==kind and e['data']['turn']==row['data']['turn']]
            assert step['data']['step']==row['data']['step']
            assert (step['seq']<row['seq'])==(kind=='step/start')
        if header['seq']<=previous_end:
            previous = report['settlements'][-1]
            assert previous['headerSeq']==header['seq'] and previous['selection']==selection
        assert text_of(row['data']['message']['content'])==turn['answer']
        usage = row['data']['usage']
        route = usage['route']
        assert route['origin']==origins[turn['provider']] and route['provider']==turn['provider'] and route['model']==MODEL
        assert not route.get('standardRateEligible')
        assert [usage[k] for k in ('inputTokens','outputTokens','cacheReadTokens','cacheWriteTokens','totalTokens')]==[8,2,1,1,12]
        observed = dict(seq=row['seq'],userSeq=users[-1]['seq'],headerSeq=header['seq'],turn=ends[-1]['data']['turn'],
                        selection=selection, matchedOrigin=True, usage={k:v for k,v in usage.items() if k not in ('route','estimatedCost','reportedCost')},
                        reported=usage.get('reportedCost'), estimate=None)
        if 'estimatedCost' in usage:
            est = usage['estimatedCost']
            observed['estimate'] = {k:est[k] for k in ('amount','currency','perTokens','revision','source')}
        report['settlements'].append(observed)
        stage('settled-'+str(len(turns)))
        p = projections()
        assert p['modelSelection']['lastUsed']==selection
        assert p['sessionStats']['lastUsage']==usage
        assert 'reportedCost' not in usage and p['sessionStats']['reportedTotals']=={}
        if turn['provider']==NATIVE:
            assert 'pricing' not in route and 'estimatedCost' not in usage
        else:
            cost = usage['estimatedCost']
            assert cost['rate']==route['pricing']==quote and cost['at']==route['at']
            assert all(cost[k]==quote[k] for k in ('currency','source','revision','perTokens'))
            assert Decimal(str(cost['amount']))==Decimal(8*quote['input'])/quote['perTokens']

    def check_history(label):
        stored = observe('durable',sessionId=sid)
        assert stored['assistants']==[e for e in events() if e['type']=='assistant/message']
        hashes = []
        for ev,raw in zip(stored['assistants'],stored['rows'],strict=True):
            data = base64.b64decode(raw['rawBase64'],validate=True)
            assert data.endswith(b'\n') and raw['seq']==ev['seq'] and digest(data)==raw['sha256']
            assert not any(v.encode() in data for v in keys.values())
            hashes.append(raw['sha256'])
        assert len(hashes)==len(turns) and hashes[:len(frozen)]==frozen
        frozen[:] = hashes
        report['history'][label] = hashes
        return stored['assistants'][-1]

    def next_turn(provider, effort, extension=None):
        turns.append(dict(provider=provider,model=MODEL,reasoningEffort=effort,extension=extension,
                          id='msg_'+uuid4().hex,answer='Reply '+uuid4().hex))

    class Labels(_Accessibility):
        # Never query editable values, counts, selection or protected names.
        def _call(self,bus,path,interface,method,*args):
            acc, prop = 'org.a11y.atspi.Accessible', 'org.freedesktop.DBus.Properties'
            send = super()._call
            if interface==acc and method=='GetInterfaces':
                return [v for v in send(bus,path,interface,method,*args) if v!='org.a11y.atspi.Text']
            if interface==prop:
                assert method=='Get' and args==(acc,'Name')
                role = str(send(bus,path,acc,'GetRoleName'))
                if role=='combo box':
                    identity = str(send(bus,path,prop,'Get',acc,'AccessibleId'))
                    prefix = 'QApplication.workspaceWindow.chatWorkspace.chatWorkSurface.chatComposerCard.'
                    if identity==prefix+'composerReasoning':
                        return '推理强度'
                    if identity==prefix+'composerModel':
                        return '会话模型'
                if role=='push button' and str(send(bus,path,prop,'Get',acc,'AccessibleId'))=='QApplication.chatActionDialog.confirmChatAction':
                    return 'create-session'
                if role in ('text','entry','password text'):
                    identity = str(send(bus,path,prop,'Get',acc,'AccessibleId'))
                    if role!='text':
                        return ''
                    if identity=='QApplication.chatActionDialog.chatActionPath':
                        return 'directory'
                    if re.fullmatch(r'QApplication\.workspaceWindow\.chatWorkspace\.chatWorkSurface\.chatComposerCard\.ScrollView_QMLTYPE_\d+\.chatInput',identity):
                        return 'draft'
                    if re.fullmatch(r'QApplication\.settingsDialog\.settingsSection_model\.QQuickControl\.TextField_QMLTYPE_\d+',identity):
                        return send(bus,path,interface,method,*args)
                    return ''
                if role not in ('label','status bar','combo box','push button','radio button','list item','page tab','panel'):
                    return ''
            else:
                assert (interface,method) in ((acc,'GetRoleName'),(acc,'GetState'),(acc,'GetChildren'),
                    ('org.a11y.atspi.Component','GetExtents'),('org.freedesktop.DBus','GetConnectionUnixProcessID'))
            return send(bus,path,interface,method,*args)

    class Desktop(Window):
        def node(self, name, role=None):
            rows = [n for n in self.ui.accessibility.nodes(self.ui.main.pid,role=role) if n.name==name]
            matches = [n for n in rows if n.visible] or rows
            assert len(matches)<=1, 'ambiguous-control'
            return matches[0] if matches else None

        def __init__(self, phase, stack, link):
            stage(phase+'-desktop')
            wd = root/phase
            wd.mkdir(mode=0o700)
            _private_environment(wd)
            ui = _Desktop(app,app,wd,{},{},out)
            ui.accessibility.close()
            ui.accessibility = Labels()
            stack.callback(ui.accessibility.close)
            ui.main = sp.Popen([app,'--chat'],env=dict(ui.env,GXDE_DSH_LAUNCH_URL=link),cwd=wd,
                               stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            stack.callback(retire,ui.main,phase+'-qt')
            xid = ui.window(ui.main.pid,'小埃同学',30,30,1180,900)
            _run('xdotool','windowactivate','--sync',xid)
            super().__init__(ui,xid)
            ui.find('draft')
            proc = Path('/proc',str(ui.main.pid))
            assert (proc/'exe').samefile(app)
            maps = (proc/'maps').read_text()
            libs = ('/mnt/sdk/lib/qt6/qml/QtQuick/Controls/Gxde/libgxde_style_plugin.so',
                    '/mnt/sdk/lib/libgxde-bernese-qt6.so.0.1.1')
            assert '/libQt6Core.so.6.8.2\n' in maps and all(p+'\n' in maps for p in libs)
            report['launches'][-1].update(qtPid=ui.main.pid,qt='6.8.2',sdk={Path(p).name:file_digest(Path(p)) for p in libs})

        def fill(self, name, value):
            if name=='draft':
                # Closing accounting returns focus to the composer controls.
                # Move through the real focus chain; do not type into a stale click target.
                assert self.xid==self.main
                for _ in range(20):
                    field = self.node(name,'text')
                    if field and field.enabled and field.states & (1<<12) and contained(field,area(self.xid)):
                        break
                    self.key('shift+Tab')
                else:
                    raise AssertionError('composer-not-focused')
            else:
                self.click(name)
                self.ui.wait('focused input',lambda:self.node(name).states & (1<<12))
            self.key('ctrl+a')
            assert self.node(name,'text').states & (1<<12)
            assert active_owned(self.ui,self.xid)
            sp.run(['xdotool','type','--clearmodifiers','--delay','2','--file','-'],input=value.encode(),
                   check=True,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=8)

        def choose(self, control, suffix):
            stage('choose-'+suffix)
            self.click(control)
            def choice():
                nodes = [n for n in self.ui.accessibility.nodes(self.ui.main.pid,role='list item')
                         if n.visible and n.enabled and (n.name==suffix or n.name.endswith(' · '+suffix))]
                assert len(nodes)<=1
                return nodes[0] if nodes else None
            item = self.ui.wait('native menu item',choice,6)
            assert _run('xdotool','getactivewindow','getwindowpid')==str(self.ui.main.pid)
            x,y,w,h = item.rect
            _run('xdotool','mousemove',x+w//2,y+h//2,'click',1)

        def show_labels(self, tab, labels):
            pane = self.ui.wait('active cost pane',lambda:self.node(tab,'panel'))
            x,y,w,h = pane.rect
            rect = (x,y,x+w,y+h)
            window = area(self.xid)
            remaining = set(labels)
            for _ in range(15):
                assert active_owned(self.ui,self.xid)
                for node in self.ui.nodes():
                    if node.name in remaining and contained(node,rect) and contained(node,window):
                        remaining.remove(node.name)
                if not remaining:
                    return
                _run('xdotool','mousemove',x+w-20,y+h//2,'click',5)
                time.sleep(.12)
            report['unseen'] = [i for i,t in enumerate(labels) if t in remaining]
            raise AssertionError('unseen-cost-field')

        def close(self):
            self.key('alt+F4')
            assert self.ui.main.wait(12)==0

    def show_cost(label, selected):
        stage('context-'+label)
        before = observe(),len(wire)
        row = check_history(label)
        usage = row['data']['usage']
        last = usage['route']['provider']
        view = projections()
        assert view['modelSelection']['next']['provider']==selected
        assert view['modelSelection']['lastUsed']['provider']==last
        assert view['sessionStats']['lastUsage']==usage and view['sessionStats']['reportedTotals']=={}
        button, = [n for n in win.ui.nodes() if n.name.startswith('上下文用量：') and n.enabled]
        win.click(button.name)
        win.wait_for_dialog('accounting')
        if win.node('用量与上下文'):
            win.click('用量与上下文')
        context = ['最近一次用量 · 记录 #'+str(row['seq'])+' · '+last+' / '+MODEL,
                   '本次请求：非缓存输入 8 个 token · 缓存读 1 个 token · 缓存写 1 个 token · 输出 2 个 token',
                   '本次总量：12 个 token · 其中推理输出：未报告']
        if selected!=last:
            context.append('下次请求将使用：'+selected+' / '+MODEL)
        win.show_labels('上下文',context)
        stage('fees-'+label)
        win.click('会话费用','page tab')
        labels = ['最近一次上游实报费用：未报告','会话上游实报合计：未报告',DISCLAIMER]
        if last==NATIVE:
            labels.append(UNKNOWN)
        else:
            saved = usage['estimatedCost']
            labels.extend(['最近一次用户自定费率估价：'+number(saved['amount'])+' CAD',
                           '已保存的计价分母：1000 tokens','已保存费率修订：'+saved['revision'],'费率来源：custom'])
        win.show_labels('会话费用',labels)
        win.close_dialog()
        assert (observe(),len(wire))==before
        report['views'].append(dict(stage=label,seq=row['seq'],last=last,next=selected,context=context,fees=labels))
        stage('read-'+label)

    def choose_model(provider):
        win.choose('会话模型','Quoted Messages' if provider==QUOTED else 'DeepSeek-V4-Pro')
        win.ui.wait('selected origin',lambda:(projections()['modelSelection'].get('next') or {}).get('provider')==provider)

    def send(provider, effort, label, extension=None):
        desired = dict(provider=provider,model=MODEL,reasoningEffort=effort)
        if projections()['modelSelection']['next']!=desired:
            win.choose('推理强度',effort.capitalize())
        win.ui.wait('selected effort',lambda:projections()['modelSelection']['next']==desired)
        stage('send-'+label)
        next_turn(provider,effort,extension)
        win.fill('draft',PROMPT)
        win.ui.wait('send enabled',lambda:(b:=win.node('发送')) and b.enabled)
        win.click('发送')
        settle()
        show_cost(label,provider)

    def set_free_rate():
        stage('edit-input-price')
        win.key('ctrl+comma')
        win.wait_for_dialog('settings')
        win.click('模型请求','list item')
        target = QUOTED+' / '+MODEL
        win.ui.wait('model selector',lambda:(box:=win.node('请求设置模型')) and box.enabled)
        if not win.node('当前请求设置模型：'+target):
            win.click('请求设置模型')
            win.click('选择请求设置模型：'+target,'list item')
        win.click('计价单位','radio button')
        win.ui.wait('quoted origin',lambda:win.node('自定义报价，修订：'+quote['revision']) and win.node('计价端点：'+origins[QUOTED]))
        win.fill('输入单价','0')
        win.click('保存模型报价')
        win.ui.find('已保存新报价；既有记录保留原费率')
        win.close_dialog()
        saved = section('llm-pi-ai')['value']['providers'][QUOTED]['models'][0]['pricing']
        assert saved['revision']!=quote['revision'] and saved==dict(quote,input=0,revision=saved['revision'])
        return saved

    host = address = cookie = sid = None
    try:
        with ExitStack() as life:
            for slot in keys:
                peer = ThreadingHTTPServer(('127.0.0.1',0),Peer)
                peer.slot = slot
                life.callback(peer.server_close)
                threading.Thread(target=peer.serve_forever,daemon=True).start()
                life.callback(peer.shutdown)
                origins[slot]='http://127.0.0.1:'+str(peer.server_port)
            boot_display(life,root,isolated_socket_dir=True,screen_size=(1750,1100))
            with ExitStack() as warm:
                link = start_host('warm',warm)
                stage('configure')
                quote = configure()
                win = Desktop('warm',warm,link)
                stage('create')
                win.click('新会话')
                win.wait_for_dialog('new session')
                win.fill('directory',str(home/'project'))
                win.click('create-session','push button')
                win.ui.wait('new session closed',lambda:active_owned(win.ui,win.main))
                win.xid=win.main
                session, = win.ui.wait('one session',lambda:rpc('session/list',_request={})['items'])
                sid = session['sessionId']
                choose_model(NATIVE)
                send(NATIVE,'low','native')
                choose_model(QUOTED)
                show_cost('selected-relay',QUOTED)
                send(QUOTED,'high','zero',0)
                send(QUOTED,'high','unreported')
                quote = set_free_rate()
                show_cost('after-edit',QUOTED)
                send(QUOTED,'high','positive',0.125)
                choose_model(NATIVE)
                show_cost('selected-native',NATIVE)
                win.close()
                finish_host('warm')
                counters = report['warmFinal']
                assert counters['sessionPrompts']==4 and counters['settingsMutations']==counters['sessionCreates']==1
                assert counters['observerPrompts']==0 and all(p['status']==200 and not p['observer'] for p in counters['prompts'])
            with ExitStack() as cold:
                link = start_host('cold',cold)
                assert [v['sessionId'] for v in rpc('session/list',_request={})['items']]==[sid]
                assert section('llm-pi-ai')['value']['providers'][QUOTED]['models'][0]['pricing']==quote
                win = Desktop('cold',cold,link)
                sidebar, = win.ui.wait('original conversation',lambda:[n for n in win.ui.nodes() if n.name.startswith('打开会话：')])
                win.sidebar(sidebar.name.removeprefix('打开会话：'))
                show_cost('cold',NATIVE)
                win.close()
                finish_host('cold')
                counters = report['coldFinal']
                assert not any(counters['catalog'].values()) and not any(counters[k] for k in ('sessionPrompts','sessionCreates','settingsMutations'))
        assert len(wire)==4 and len({p['pid'] for p in report['returns']})==4
        assert all(v['exit']==0 and not v['cleanup'] for v in report['returns'])
        report['passed']=True
        stage('complete')
    except Exception as error:
        report['failure'] = dict(type=type(error).__name__,sites=[[Path(f.filename).name,f.lineno]
                                 for f in traceback.extract_tb(error.__traceback__)[-7:]])
        stage(report.get('stage','setup'))
        raise SystemExit(1) from None


def main():
    if not __debug__:
        raise SystemExit(2)
    if sys.argv[1:]==['--inside']:
        return inside()
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('app','rootfs','sdk','runtime','output'):
        parser.add_argument('--'+key,type=Path,required=True)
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
          'exec dbus-run-session -- python3 -B /mnt/tests/model_pricing/messages.py --inside']
    return sp.run(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=240).returncode


if __name__=='__main__':
    sys.exit(main())
