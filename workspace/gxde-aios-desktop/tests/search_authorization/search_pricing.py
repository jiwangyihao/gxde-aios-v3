#!/usr/bin/env python3
"""Cross search authorization and priced, same-model accounts in one installed Qt session."""
import argparse
from contextlib import ExitStack
from decimal import Decimal
from hashlib import file_digest, sha256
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

MODEL = 'shared-price'
ACCOUNTS = '/api/gxde/accounts'
SERVICES = {'messages': 'deepseek-official', 'api': 'deepseek-search-api'}
LABELS = {'messages': 'DeepSeek 消息搜索', 'api': 'DeepSeek 搜索与抓取 API'}
PRICES = {'A': dict(currency='CAD', perTokens=400, input=2, output=7, cachedRead=0, cachedWrite=1),
          'B': dict(currency='USD', perTokens=250, input=3, output=6, cachedRead=1, cachedWrite=2)}
URL = 'https://example.invalid/independent-result'


def digest(path):
    with path.open('rb') as f:
        return file_digest(f, 'sha256').hexdigest()


def hash_json(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def text(content):
    if isinstance(content, str):
        return content
    return ''.join(b['text'] for b in content if b['type'] == 'text')


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Accessibility, _Desktop, _Node, _private_environment, _run
    from attachments.verify import boot_display, stop
    from balance_x11 import bounded_line
    from context_window.window import Window, area, inside as contained
    from panel_reading.window import active_owned, physical_click

    assert __debug__ and not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY')
    assert {name for _, name in socket.if_nameindex()} == {'lo'} and not Path('/dev/input').exists()
    assert all(os.readlink('/proc/self/ns/' + k) != os.environ['OUTER_'+k.upper()] for k in ('net','pid','mnt'))
    root = Path('/tmp/crossover')
    home = root/'host'
    home.mkdir(mode=0o700, parents=True)
    app, out = Path('/mnt/app'), Path('/mnt/out')
    keys = {k:secrets.token_hex(24) for k in (*PRICES, *SERVICES)}
    assert len(set(keys.values())) == 4
    origins, ids, catalogs, turns, frozen = {}, {}, {}, [], []
    wire, controls = [], []
    report = dict(passed=False, serverOnly=True, elf=digest(app), wire=wire, controls=controls,
                  launches=[], checks={}, returns=[], estimates=[])

    def clean(value):
        return not any(v in value for v in keys.values())

    def stage(name):
        report['stage'] = name
        raw = json.dumps(report, ensure_ascii=False, indent=2)+'\n'
        assert clean(raw) and not any(o in raw for o in origins.values())
        (out/'result.json').write_text(raw)

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, request, status, payload, stream=False):
            if stream:
                body = ''.join('data: '+json.dumps(frame)+'\n\n' for frame in payload)+'data: [DONE]\n\n'
            else:
                body = json.dumps(payload)
            request.update(status=status, matched=True)
            self.send_response(status)
            self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
            self.send_header('Content-Length', str(len(body.encode())))
            self.end_headers()
            self.wfile.write(body.encode())

        def receive(self):
            slot = self.server.slot
            row = dict(slot=slot, method=self.command, matched=False)
            wire.append(row)
            try:
                assert self.client_address[0] == '127.0.0.1' and not self.headers.get('Cookie')
                assert not self.headers.get('x-dsh-auth-token')
                assert self.headers.get_all('Authorization') == ['Bearer '+keys[slot]]
                assert self.headers.get_all('x-api-key') == ([keys[slot]] if slot == 'messages' else None)
                assert clean(str([(k,v) for k,v in self.headers.items() if k.lower() not in ('authorization','x-api-key')]))
                if self.command == 'GET':
                    assert slot in PRICES and self.path == '/v1/models'
                    rich = dict(id=MODEL, display_name='Tariff '+slot, context_length=196608 if slot=='A' else 262144,
                                max_output_tokens=731 if slot=='A' else 919, input=['text','image'] if slot=='A' else ['text'],
                                price_description='Catalog '+slot, pricing=PRICES[slot])
                    return self.respond(row, 200, {'data':[rich, {'id':'zz-id-only'}]})
                size = int(self.headers['Content-Length'])
                assert 0 < size <= 524288
                raw = self.rfile.read(size).decode()
                assert clean(raw)
                body = json.loads(raw)
                turn = turns[-1]
                row['turn'] = len(turns)
                if slot in SERVICES:
                    assert slot == turn['service'] and turn['requests'] == 1
                    if slot == 'api':
                        assert self.path == '/v1/tools/search'
                        assert body == {'query':turn['query'], 'count':2, 'need_content':False}
                        return self.respond(row, 503, {'error':{'message':turn['error']}})
                    assert self.path == '/anthropic/v1/messages' and body['tools'][0]['name'] == 'web_search'
                    assert text(body['messages'][0]['content']).endswith(turn['query'])
                    source = dict(type='web_search_result', url=URL, title='Local witness')
                    return self.respond(row, 200, {'content':[{'type':'web_search_tool_result','content':[source]}]})
                assert self.path == '/v1/chat/completions' and slot == turn['account']
                assert body['model'] == MODEL and body['stream']
                user = [text(m['content']) for m in body['messages'] if m['role']=='user']
                assert sum(s.count(turn['prompt']) for s in user) == 1
                tool = [v for v in body.get('tools',[]) if v['function']['name']=='web_search']
                row['searchOffered'] = bool(tool)
                assert len(tool) == int(bool(turn['service']))
                if turn['service'] and not turn['requests']:
                    call = dict(index=0, id=turn['id'], type='function', function={'name':'web_search',
                                'arguments':json.dumps({'queries':[turn['query']]})})
                    delta, finish = dict(role='assistant', content=None, tool_calls=[call]), 'tool_calls'
                else:
                    assert turn['requests'] == int(bool(turn['service']))
                    if turn['service']:
                        result, = [text(m['content']) for m in body['messages'] if m.get('tool_call_id') == turn['id']]
                        if turn['service'] == 'api':
                            assert 'HTTP 503' in result and turn['error'] in result and 'No results found.' not in result
                        else:
                            assert URL in result
                    delta, finish = dict(role='assistant', content=turn['answer']), 'stop'
                turn['requests'] += 1
                frame = dict(id=str(uuid4()), object='chat.completion.chunk', created=1, model=MODEL)
                self.respond(row, 200, [dict(frame, choices=[dict(index=0, delta=delta, finish_reason=None)]),
                    dict(frame, choices=[dict(index=0, delta={}, finish_reason=finish)]),
                    dict(frame, choices=[], usage=dict(prompt_tokens=8, completion_tokens=2, total_tokens=10))], True)
            except Exception as error:
                row['failureLine'] = traceback.extract_tb(error.__traceback__)[-1].lineno
                self.send_error(400)

        do_GET = do_POST = receive

    def observe(op, **args):
        host.stdin.write((json.dumps(dict(op=op, **args))+'\n').encode())
        host.stdin.flush()
        return json.loads(bounded_line(pipe, 14, 1024*1024))

    def request(path, body=None):
        conn = HTTPConnection('127.0.0.1', address.port, timeout=12)
        try:
            conn.request('GET' if body is None else 'POST', path, None if body is None else json.dumps(body),
                         {'Cookie':cookie, 'Content-Type':'application/json'})
            reply = conn.getresponse()
            data = reply.read().decode()
            assert reply.status == 200 and clean(data)
            return json.loads(data)
        finally:
            conn.close()

    def rpc(method, **args):
        assert method in ('settings/describe','settings/update','session/events','session/list',
                          'catalogMetadata/read','catalogMetadata/save','catalogMetadata/discover')
        rid = str(uuid4())
        frame = request('/api/'+method, dict(type='client-request', method=method, rpcId=rid, payload=dict(args=args)))
        assert frame['rpcId'] == rid and frame['result']['ok']
        return frame['result']['value']

    def catalog(slot):
        data = rpc('catalogMetadata/read', request={'provider':ids[slot]})
        assert data['settingsPath'] == ['providers',ids[slot]] and data['origin'] == origins[slot]
        return data

    def setup():
        state = request(ACCOUNTS)
        assert not state['accounts']
        for slot in PRICES:
            state = request(ACCOUNTS, dict(op='create', name='Lab '+slot, baseURL=origins[slot]+'/v1', model=MODEL,
                              secret=keys[slot], revision=state['revision'], defaultRevision=state['defaultRevision']))
            row, = [a for a in state['accounts'] if a['name']=='Lab '+slot]
            ids[slot] = row['id']
        assert ids['A'] != ids['B']
        request(ACCOUNTS, dict(op='switch', id=ids['A'], revision=state['revision'], defaultRevision=state['defaultRevision']))
        for slot, prices in PRICES.items():
            original = catalog(slot)
            version = {k:original[k] for k in ('provider','subject','revision','snapshot')}
            found = rpc('catalogMetadata/discover', request=version)
            rich, bare = found['models']
            assert bare == {'id':'zz-id-only'} and rich['id'] == MODEL and rich['name'] == 'Tariff '+slot
            assert rich['pricing'] == dict(prices, origin=origins[slot], source='provider', revision=rich['pricing']['revision'])
            saved = rpc('catalogMetadata/save', request=dict(version, models=found['models'], discoveryTokens=found['discoveryTokens']))
            assert saved['models'] == found['models'] and saved['revision'] > original['revision']
            catalogs[slot] = saved['models']

    def sections():
        return {s['ns']:s for s in rpc('settings/describe')['namespaces']}

    def switch(source):
        before = sections()['web']
        assert before['value']['searchProvider'] != SERVICES[source]
        after = rpc('settings/update', ns='web', patch={'searchProvider':SERVICES[source]}, expectedRevision=before['revision'])
        assert after['revision'] > before['revision'] and after['value']['searchProvider'] == SERVICES[source]
        report.setdefault('sourceChanges', []).append([source,before['revision'],after['revision']])

    def events():
        page = rpc('session/events', request={'address':{'kind':'session','sessionId':sid},'maxMessages':128})
        assert not page['hasMore']
        return [r['event'] for r in page['records'] if r['type']=='event']

    def history():
        saved = observe('history', sessionId=sid)
        log = events()
        assistants = [e for e in log if e['type']=='assistant/message']
        assert assistants == saved['assistants'] and clean(json.dumps(log))
        rows = saved['rows']
        assert rows[:len(frozen)] == frozen and len(rows) == len(assistants) == sum(t['requests'] for t in turns)
        assert not any(e['type'] in ('llm/retry','assistant/attempt') for e in log)
        users = [e for e in log if e['type']=='user/message' and e['data'].get('source',{}).get('rpcId')]
        assert [text(e['data']['content']).strip() for e in users] == [t['prompt'] for t in turns]
        assert len({e['data']['source']['rpcId'] for e in users}) == len(turns)
        results = [e for e in log if e['type']=='tool/result']
        assert len(results) == sum(bool(t['service']) for t in turns)
        for t in turns:
            if not t['service']:
                continue
            result, = [e['data'] for e in results if e['data']['message']['toolCallId']==t['id']]
            body = text(result['message']['content'])
            if t['service']=='api':
                assert result['message']['isError'] and result['error']['code']=='WEB_PROVIDER_ERROR'
                assert 'HTTP 503' in body and t['error'] in body
            else:
                assert not result['message'].get('isError') and URL in body
        expected = [t for t in turns for _ in range(t['requests'])]
        for i, (event, t) in enumerate(zip(assistants,expected)):
            slot = t['account']
            u = event['data']['usage']
            route, cost = u['route'], u['estimatedCost']
            assert route['provider']==ids[slot] and route['model']==MODEL and route['origin']==origins[slot]
            q = catalogs[slot][0]['pricing']
            assert cost['rate']==q==route['pricing'] and all(cost[k]==q[k] for k in ('perTokens','revision','source','currency'))
            assert (u['inputTokens'],u['outputTokens'])==(8,2) and 'reportedCost' not in u
            assert Decimal(str(cost['amount'])) == Decimal(8*q['input']+2*q['output'])/q['perTokens']
            if i >= len(frozen):
                report['estimates'].append(dict(account=slot, seq=event['seq'], **{k:cost[k] for k in ('amount','perTokens','revision','source','currency')}))
        frozen[:] = rows
        return rows.copy()

    def snapshot(label, selected, account, enabled, denied=False):
        state = request(ACCOUNTS)
        desc = sections()
        assert state['activeId'] == ids[account] and len(state['accounts'])==2
        owners = desc['llm-pi-ai']['user']['providers']
        refs = [owners[v]['apiKeyEnv'] for v in ids.values()]
        assert len(set(refs))==2
        for slot, provider in ids.items():
            row, = [a for a in state['accounts'] if a['id']==provider]
            assert row['name']=='Lab '+slot and row['configured'] and row['model']==MODEL
            assert row['baseURL']==owners[provider]['baseURL']==origins[slot]+'/v1'
            assert catalog(slot)['models']==owners[provider]['models']==catalogs[slot]
            rich, bare = catalogs[slot]
            info = observe('model', provider=provider, model=MODEL)
            assert info == dict(provider=provider, **{k:rich[k] for k in ('id','contextWindow','maxTokens','priceDescription','input','pricing')})
            sparse = observe('model', provider=provider, model=bare['id'])
            assert not {'pricing','priceDescription','maxTokens'} & sparse.keys()
        assert desc['web']['value']['searchProvider']==SERVICES[selected]
        for name, ns, suffix in [('messages','web-search-deepseek','/anthropic/v1'),('api','web-deepseek-api','/v1/tools')]:
            cfg = desc[ns]['value']
            assert cfg['baseURL']==origins[name]+suffix
            if cfg['apiKeyEnv'] != 'DEEPSEEK_API_KEY':
                assert re.fullmatch(r'GXDE_SEARCH_[0-9A-F]{32}', cfg['apiKeyEnv'])
                refs.append(cfg['apiKeyEnv'])
        assert len(refs)==len(set(refs))
        before = len(wire)
        status = observe('denied' if denied else 'status', provider=ids[account])
        assert status['selected'] == SERVICES[selected] and status['ready'] == (selected in enabled)
        assert status['services']=={v:k in enabled for k,v in SERVICES.items()} and len(wire)==before
        report['checks'][label] = dict(account=account, selected=selected, ready=status['services'],
            requests=before, writes=status['writes'], rows=history() if turns else [],
            modelRevision=desc['llm-pi-ai']['revision'], catalog={k:hash_json(v) for k,v in catalogs.items()},
            independentReferences=len(refs), deniedBeforeDispatch=denied)
        return status['writes']

    # Read only named actions and status labels, never Text, editable names, contents or lengths.
    # Qt type numbers vary with load order. All other parts of every path are fixed.
    workspace = 'QApplication.workspaceWindow.chatWorkspace.'
    composer = workspace+'chatWorkSurface.chatComposerCard.'
    nav = workspace+'chatNavigation.'
    dialog = 'QApplication.settingsDialog.'
    model = dialog+'settingsSection_model.QQuickControl.'
    allowed = {
        (nav+'newSessionSidebarButton','push button'):'new',
        (composer+'sendMessage','push button'):'send',
        (composer+'composerModel','combo box'):'model',
        ('QApplication.chatActionDialog.chatActionPath','text'):'directory',
        ('QApplication.chatActionDialog.confirmChatAction','push button'):'create',
        (dialog+'settingsNavigation.settingsNavigation_model','list item'):'settings-model',
    }
    draft = re.compile(re.escape(composer)+r'ScrollView_QMLTYPE_[0-9]+\.chatInput')
    option = re.compile(r'QApplication\.workspaceWindow\.QQuickPopupItem\.ItemDelegate_QMLTYPE_[0-9]+(?:_QML_[0-9]+)?')
    label = re.compile(re.escape(model)+r'Label_QMLTYPE_[0-9]+(?:_QML_[0-9]+)?')
    action = re.compile(re.escape(model)+r'SettingsActionButton_QMLTYPE_[0-9]+')
    radio = re.compile(re.escape(model)+r'RadioButton_QMLTYPE_[0-9]+')

    class Controls(_Accessibility):
        def nodes(self, pid, *, role=None):
            root = self._root(pid)
            if not root:
                return []
            bus, path = root
            pending, seen, result = [path], set(), []
            acc, prop = 'org.a11y.atspi.Accessible', 'org.freedesktop.DBus.Properties'
            while pending:
                path = pending.pop()
                if path in seen or path.endswith('/null'):
                    continue
                seen.add(path)
                assert len(seen)<2500
                def call(*args):
                    return self._call(bus, path, *args)
                try:
                    pending.extend(str(p) for b,p in call(acc,'GetChildren') if str(b) in ('',bus))
                    identity = str(call(prop,'Get',acc,'AccessibleId'))
                    kind = str(call(acc,'GetRoleName'))
                    if role and kind!=role:
                        continue
                    name = allowed.get((identity,kind))
                    if kind=='text' and draft.fullmatch(identity):
                        name = 'draft'
                    if ((kind in ('label','status bar') and label.fullmatch(identity)) or
                        (kind in ('check box','push button') and action.fullmatch(identity)) or
                        (kind=='radio button' and radio.fullmatch(identity)) or
                        (kind=='list item' and option.fullmatch(identity))):
                        name = str(call(prop,'Get',acc,'Name'))
                    if not name:
                        continue
                    states = sum(int(v) << (32*i) for i,v in enumerate(call(acc,'GetState')))
                    if not states & (1<<30):
                        continue
                    rect = tuple(int(n) for n in call('org.a11y.atspi.Component','GetExtents',self.dbus.UInt32(0)))
                    result.append(_Node(name,'',rect,states,frozenset()))
                except self.dbus.DBusException as e:
                    if e.get_dbus_name() not in ('org.freedesktop.DBus.Error.UnknownObject',
                            'org.freedesktop.DBus.Error.UnknownInterface','org.freedesktop.DBus.Error.ServiceUnknown'):
                        raise
            return result

    class Desktop(Window):
        def find(self, test, enabled=False):
            def match():
                items=[n for n in self.ui.accessibility.nodes(self.ui.main.pid) if test(n.name) and (not enabled or n.enabled)]
                assert len(items)<=1
                return items[0] if items else None
            return self.ui.wait('bound control',match,9)

        def press(self, name):
            stage('qt-'+name)
            bounds = area(self.xid)
            for _ in range(18):
                n = self.find(lambda t:t==name, True)
                if contained(n,bounds):
                    physical_click(self.ui,n,self.xid)
                    controls.append(name)
                    return
                assert self.xid!=self.main and active_owned(self.ui,self.xid)
                x,y,right,bottom = bounds
                down = n.rect[1]+n.rect[3]//2 > (y+bottom)//2
                _run('xdotool','mousemove',right-32,(y+bottom)//2,'click','5' if down else '4')
            raise AssertionError('outside-settings')

        def type_owned(self, value):
            assert active_owned(self.ui,self.xid)
            sp.run(['xdotool','type','--clearmodifiers','--delay','2','--file','-'],input=value.encode(),
                   check=True,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=6)

        def fill(self, name, value):
            self.press(name)
            self.ui.wait('focused',lambda:any(n.name==name and n.states & (1<<12) for n in self.ui.nodes()))
            self.key('ctrl+a')
            self.type_owned(value)

        def settings(self):
            self.key('ctrl+comma')
            self.wait_for_dialog('settings')
            parent = re.search(r'0x[0-9a-fA-F]+',_run('xprop','-id',self.xid,'WM_TRANSIENT_FOR'))
            assert parent and int(parent[0],16)==int(self.main)
            self.press('settings-model')
            stage('settings-loaded')
            self.find(lambda t:t.startswith('当前请求设置模型：'))

        def source(self, slot):
            stage('source-'+slot)
            self.find(lambda t:t.startswith('搜索服务：') and t.endswith(' · '+LABELS[slot]))
            controls.append(slot)

        def search(self, slot):
            self.settings()
            self.press('搜索授权')
            self.source(slot)

        def authorize(self, slot):
            self.press('启用独立搜索授权')
            self.ui.find('尚未保存搜索密钥')
            self.press('搜索授权')
            self.ui.absent('尚未保存搜索密钥')
            self.press('搜索授权')
            self.ui.find('尚未保存搜索密钥')
            self.source(slot)
            assert self.ui.find('搜索授权').states & (1<<12)
            self.key('Tab')
            assert not self.ui.find('搜索授权').states & (1<<12)
            self.type_owned(keys[slot])
            self.press('保存搜索密钥')
            self.ui.find('搜索密钥已保存')
            assert not self.ui.find('保存搜索密钥').enabled

        def choose(self, slot):
            self.press('model')
            stage('choose-model-'+slot)
            item = self.find(lambda name:name.endswith(' · Tariff '+slot),True)
            physical_click(self.ui,item,self.main)
            self.ui.wait('selected account',lambda:request(ACCOUNTS)['activeId']==ids[slot])
            controls.append('model-'+slot)

        def quote(self):
            self.settings()
            current = self.find(lambda s:s.startswith('当前请求设置模型：')).name
            # The two distinct Lab names use the six-character managed account suffix.
            slot, = [key for key, provider in ids.items()
                     if current == f'当前请求设置模型：Lab {key} · {provider[-6:]} / {MODEL}']
            self.press('计价单位')
            self.find(lambda t:t=='提供者报价，修订：'+catalogs[slot][0]['pricing']['revision'])
            self.find(lambda t:t=='计价端点：'+origins[slot])
            controls.append('quote-'+slot)
            self.press('模型目录')
            self.find(lambda t:t.startswith('提供者：'+ids[slot]+'\n端点来源：'+origins[slot]+'\n目录修订：'))
            controls.append('catalog-'+slot)
            self.close_dialog()

    def send(account, service, name):
        stage('send-'+name)
        before = len(wire)
        marker = str(uuid4())
        turn = dict(account=account, service=service, requests=0, prompt='check '+marker, answer='received '+marker,
                    id='call_'+uuid4().hex, query='search-'+marker, error='unavailable-'+marker)
        turns.append(turn)
        win.fill('draft',turn['prompt'])
        win.press('send')
        stage('await-'+name)
        def completed():
            assert all(r['matched'] for r in wire if 'failureLine' in r)
            log = events()
            ends = [e['data']['reason']['kind'] for e in log if e['type']=='turn/end']
            if len(ends)<len(turns):
                return False
            assert ends==['completed']*len(turns)
            reply = [e['data']['message'] for e in log if e['type']=='assistant/message'][-1]
            return text(reply['content'])==turn['answer']
        win.ui.wait('turn completed',completed,24)
        expected = [(account,200)]
        if service:
            expected += [(service,503 if service=='api' else 200),(account,200)]
        assert [(r['slot'],r['status']) for r in wire[before:]]==expected
        assert turn['requests']==1+int(bool(service))
        report.setdefault('turns',[]).append(dict(account=account, service=service, modelRequests=turn['requests']))

    def retire(proc, name):
        cleanup = proc.poll() is None
        stop(proc)
        report['returns'].append(dict(role=name, pid=proc.pid, exit=proc.returncode, cleanup=cleanup))

    def start(group, phase):
        nonlocal host, pipe, address, cookie
        stage(phase+'-host')
        pipe, wr = os.pipe()
        group.callback(os.close,pipe)
        env = dict(PATH='/usr/bin:/bin', HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'),
                   DSH_AGENTS_HOME=str(home/'agents'), REPLY_FD=str(wr), BROWSER='/bin/false',
                   DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true')
        try:
            host = sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/search_authorization/search_pricing.mjs'],
                env=env, cwd=home, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL, pass_fds=(wr,))
        finally:
            os.close(wr)
        group.callback(retire,host,phase+'-host')
        host.stdin.write((json.dumps(dict(warm=phase=='warm',messages=origins['messages'],api=origins['api']))+'\n').encode())
        host.stdin.flush()
        ready = json.loads(bounded_line(pipe,35))
        assert ready['pid']==host.pid
        assert report.setdefault('host',{k:ready[k] for k in ('manifest','entry')})=={k:ready[k] for k in ('manifest','entry')}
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
        if phase=='warm':
            stage('setup')
            setup()
            assert [(r['slot'],r['method']) for r in wire]==[('A','GET'),('B','GET')]
        stage(phase+'-desktop')
        wd = root/phase
        wd.mkdir(mode=0o700)
        _private_environment(wd)
        ui = _Desktop(app,app,wd,{},{},out)
        ui.accessibility.close()
        ui.accessibility = Controls()
        group.callback(ui.accessibility.close)
        ui.main = sp.Popen([app,'--chat'], env=dict(ui.env,GXDE_DSH_LAUNCH_URL=ready['link']), cwd=wd,
                           stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        group.callback(retire,ui.main,phase+'-qt')
        xid = ui.window(ui.main.pid,'小埃同学',35,35,1180,900)
        _run('xdotool','windowactivate','--sync',xid)
        ui.find('draft')
        assert Path('/proc',str(ui.main.pid),'exe').samefile(app)
        maps = Path('/proc',str(ui.main.pid),'maps').read_text()
        libs = ('/mnt/sdk/lib/qt6/qml/QtQuick/Controls/Gxde/libgxde_style_plugin.so',
                '/mnt/sdk/lib/libgxde-bernese-qt6.so.0.1.1')
        assert '/libQt6Core.so.6.8.2\n' in maps and all(path+'\n' in maps for path in libs)
        report['launches'].append(dict(phase=phase,qtPid=ui.main.pid,hostPid=host.pid,qt='6.8.2',
                                       sdk={Path(path).name:digest(Path(path)) for path in libs}))
        return Desktop(ui,xid)

    def close(phase):
        win.key('alt+F4')
        assert win.ui.main.wait(12)==0
        writes = observe('quit')
        assert host.wait(15)==0
        report[phase+'Final'] = writes
        return writes

    host = pipe = address = cookie = None
    try:
        with ExitStack() as stack:
            for slot in keys:
                server = ThreadingHTTPServer(('127.0.0.1',0),Receiver)
                server.slot = slot
                stack.callback(server.server_close)
                threading.Thread(target=server.serve_forever,daemon=True).start()
                stack.callback(server.shutdown)
                origins[slot] = 'http://127.0.0.1:'+str(server.server_port)
            boot_display(stack,root,isolated_socket_dir=True,screen_size=(1750,1100))
            with ExitStack() as warm:
                win = start(warm,'warm')
                snapshot('initial','messages','A',set())
                win.press('new')
                win.wait_for_dialog('new session')
                win.fill('directory',str(home/'project'))
                win.press('create')
                win.ui.wait('back to chat',lambda:active_owned(win.ui,win.main))
                win.xid = win.main
                session, = win.ui.wait('created session',lambda:rpc('session/list',_request={})['items'])
                sid = session['sessionId']
                allowed[(nav+'sidebarSession-'+sid,'list item')] = 'original-session'
                win.search('messages')
                win.authorize('messages')
                win.close_dialog()
                send('A','messages','before-switch')
                snapshot('before-switch','messages','A',{'messages'})

                # Keep a real removal confirmation open across an external settings change.
                win.search('messages')
                win.press('移除搜索密钥')
                win.ui.find('确认移除搜索密钥')
                switch('api')
                win.press('确认移除搜索密钥')
                win.ui.find('搜索服务或凭据状态已变化。已取消操作，请重新核对。')
                win.source('api')
                stale = snapshot('stale-remove','api','A',{'messages'},denied=True)
                assert stale['credentials/unset']==0 and stale['credentials/set']==1
                win.authorize('api')
                win.close_dialog()
                snapshot('both-enabled','api','A',set(SERVICES))
                send('A','api','failure')
                snapshot('failure','api','A',set(SERVICES))
                win.quote()
                win.search('api')
                win.press('移除搜索密钥')
                win.press('确认移除搜索密钥')
                win.ui.find('搜索密钥已移除')
                win.close_dialog()
                removed = snapshot('revoked','api','A',{'messages'},denied=True)
                assert removed['credentials/unset']==1 and removed['credentials/set']==2
                send('A',None,'revoked-A')
                snapshot('ordinary-A','api','A',{'messages'})
                win.choose('B')
                send('B',None,'revoked-B')
                snapshot('ordinary-B','api','B',{'messages'})
                switch('messages')
                win.search('messages')
                win.ui.find('搜索密钥已保存')
                win.close_dialog()
                send('B','messages','back-to-healthy')
                snapshot('healthy-B','messages','B',{'messages'})
                switch('api')
                win.search('api')
                win.ui.find('尚未保存搜索密钥')
                win.close_dialog()
                state = snapshot('before-close','api','B',{'messages'},denied=True)
                assert len(wire)==13 and all(r['matched'] for r in wire)
                assert close('warm')==state
                assert state=={'settings/update':5, 'settings/mutate':0, 'credentials/set':2, 'credentials/unset':1,
                    'catalogMetadata/save':2, 'catalogMetadata/discover':2, 'session/create':1, 'session/prompt':5,
                    'session/selectModel':1, 'gxde/accounts':3}
            before = len(wire)
            with ExitStack() as cold:
                win = start(cold,'cold')
                assert [s['sessionId'] for s in rpc('session/list',_request={})['items']]==[sid]
                win.press('original-session')
                win.ui.find('model')
                win.search('api')
                win.ui.find('尚未保存搜索密钥')
                win.close_dialog()
                win.quote()
                stage('cold-readback')
                restored = snapshot('cold','api','B',{'messages'},denied=True)
                assert close('cold')==restored and not any(restored.values()) and len(wire)==before
        assert len(report['returns'])==4 and all(r['exit']==0 and not r['cleanup'] for r in report['returns'])
        assert len({r['pid'] for r in report['returns']})==4 and len(frozen)==8
        report['passed'] = True
        stage('complete')
    except Exception as error:
        report['failure'] = {'type':type(error).__name__, 'sites':[[Path(f.filename).name,f.lineno]
                             for f in traceback.extract_tb(error.__traceback__)[-7:]]}
        stage(report.get('stage','initial'))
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
          'exec dbus-run-session -- python3 -B /mnt/tests/search_authorization/search_pricing.py --inside']
    return sp.run(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=240).returncode


if __name__=='__main__':
    sys.exit(main())
