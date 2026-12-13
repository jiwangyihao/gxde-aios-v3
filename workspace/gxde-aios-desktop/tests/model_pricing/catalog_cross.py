#!/usr/bin/env python3
"""One installed desktop and native session. --cost-sources compares settlement across origins."""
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

BARE = 'zz-id-only'
NS = 'llm-pi-ai'
CAT = '完整模型目录元数据 JSON'
DEN = '计价分母（token）'
PRICE_FIELDS = {DEN: 'perTokens', '报价币种': 'currency', '输入单价': 'input', '输出单价': 'output',
                '缓存读取单价（可选）': 'cachedRead', '缓存写入单价（可选）': 'cachedWrite'}
# Both targets must leave room for the stock model-switch compactor's headroom.
CAPACITY = {'A': 196608, 'B': 262144}
TARIFFS = {
    'A': dict(currency='CAD', perTokens=400, input=2, output=7, cachedRead=0, cachedWrite=1),
    'B': dict(currency='USD', perTokens=250, input=3, output=6, cachedRead=1, cachedWrite=2),
}
ACCOUNTS = '/api/gxde/accounts'


def inside(cost_sources):
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Desktop, _private_environment, _run, _CHECKED
    from attachments.verify import boot_display, stop
    from balance_x11 import bounded_line
    from context_window.window import Window, area, inside as contained
    from model_pricing.window import digest, file_digest, text_of, TOKENS, number, DISCLAIMER
    from panel_reading.window import active_owned
    from settings_keyboard_x11 import SettingsAccessibility

    assert __debug__ and not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY')
    assert {name for _, name in socket.if_nameindex()} == {'lo'} and not Path('/dev/input').exists()
    assert all(os.readlink('/proc/self/ns/'+k) != os.environ['OUTER_'+k.upper()] for k in ('net','pid','mnt'))
    MODEL = 'deepseek-v4-pro' if cost_sources else 'shared-price'
    root = Path('/tmp/pricing')
    home = root/'host'
    home.mkdir(mode=0o700, parents=True)
    patch = home/'dsh/profiles/web/cordis.patch.yml'
    app, out = Path('/mnt/app'), Path('/mnt/out')
    keys = {s:secrets.token_hex(24) for s in TARIFFS}
    names = {s:'Lab '+s for s in keys}
    origins, ids, catalogs, expected, received, discovery, frozen = {}, {}, {}, [], [], [], []
    report = dict(passed=False, serverOnly=True, elf=file_digest(app), snapshots={}, returns=[],
                  estimates=[], controls=[], refused=[], receiverChecks=[], launches=[])
    if cost_sources:
        report.update(wireUsage=[], feeViews=[])

    def stage(label):
        report['stage'] = label
        raw = json.dumps(report, ensure_ascii=False, indent=2)+'\n'
        assert not any(key in raw for key in keys.values())
        assert not any(url in raw for url in origins.values())
        (out/'result.json').write_text(raw, encoding='utf-8')

    def retire(proc, label):
        cleanup = proc.poll() is None
        stop(proc)
        report['returns'].append(dict(role=label, pid=proc.pid, exit=proc.returncode, cleanup=cleanup))

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def authorized(self, path):
            slot = self.server.slot
            valid = (self.path==path and not self.headers.get('Cookie') and
                     self.headers.get_all('Authorization')==['Bearer '+keys[slot]])
            report['receiverChecks'].append(dict(slot=slot, method=self.command, valid=valid))
            if not valid:
                self.send_error(403)
            return valid

        def respond(self, kind, data):
            body = data.encode()
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.authorized('/v1/models'):
                return
            slot = self.server.slot
            discovery.append(slot)
            rich = dict(id=MODEL, display_name='Original '+slot, context_length=CAPACITY[slot],
                        max_output_tokens=731 if slot=='A' else 919, input=['text','image'] if slot=='A' else ['text'],
                        price_description='Catalog '+slot, pricing=TARIFFS[slot])
            self.respond('application/json', json.dumps({'data':[rich,{'id':BARE}]}))

        def do_POST(self):
            if not self.authorized('/v1/chat/completions'):
                return
            index = len(received)
            received.append(False)
            if index>=len(expected) or expected[index][0]!=self.server.slot:
                self.send_error(400)
                return
            marker = expected[index][1]
            size = int(self.headers['Content-Length'])
            assert 0<size<=262144
            body = json.loads(self.rfile.read(size))
            users = [text_of(m['content']) for m in body['messages'] if m['role']=='user']
            if body.get('model')!=MODEL or not body.get('stream') or sum(v.count(marker) for v in users)!=1:
                self.send_error(400)
                return
            sample = TOKENS
            if cost_sources:
                money = expected[index][3]
                if money is not None:
                    sample = dict(TOKENS, cost=money['amount'], currency=money['currency'])
                report['wireUsage'].append(dict(slot=self.server.slot, marker=marker, usage=sample))
            frames = [{'choices':[{'index':0,'delta':{'role':'assistant','content':'Received '+marker},'finish_reason':None}]},
                      {'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]}, {'choices':[], 'usage':sample}]
            data = ''.join('data: '+json.dumps({'id':'cross','object':'chat.completion.chunk','model':MODEL,
                                                'created':1,**frame})+'\n\n' for frame in frames)
            self.respond('text/event-stream', data+'data: [DONE]\n\n')
            received[index] = True

    def protocol(prefix, timeout=16):
        raw = bounded_line(host.stdout.fileno(), timeout, 1024*1024)
        assert raw.startswith(prefix.encode()+b' '), 'unexpected-host-line'
        return json.loads(raw[len(prefix)+1:])

    def observe(op='observe', **args):
        host.stdin.write((json.dumps({'op':op,**args})+'\n').encode())
        host.stdin.flush()
        return protocol('W8_PRICING_'+('STOP' if op=='quit' else op.upper()))

    def request(path, body=None):
        conn = HTTPConnection(address.hostname,address.port,timeout=12)
        try:
            conn.request('GET' if body is None else 'POST', path, None if body is None else json.dumps(body),
                         {'Cookie':cookie,'Content-Type':'application/json','x-gxde-pricing-observer':'1'})
            reply = conn.getresponse()
            data = reply.read()
            assert reply.status==200 and not any(key.encode() in data for key in keys.values()), 'host-request'
            return json.loads(data)
        finally:
            conn.close()

    def rpc(method, args=None, refusal=None):
        assert method in ('settings/describe','session/list','session/events','session/modelCatalog','session/projections',
                          'catalogMetadata/read','catalogMetadata/list') or (method=='catalogMetadata/save' and refusal)
        rid = str(uuid4())
        frame = request('/api/'+method,dict(type='client-request',method=method,rpcId=rid,payload={'args':args or {}}))
        result = frame['result']
        assert frame['rpcId']==rid
        if refusal:
            assert not result['ok'] and result['error']['code']==refusal, 'unexpected-catalog-refusal'
            return
        assert result['ok'], 'observer-read'
        return result['value']

    def read(slot):
        view = rpc('catalogMetadata/read',{'request':{'provider':ids[slot]}})
        assert view['provider']==ids[slot] and view['settingsPath']==['providers',ids[slot]]
        assert view['settingsNs']==NS and view['origin']==origins[slot] and view['modelsPresent']
        return view

    def setup():
        # Use only the official credential/configuration writer for the two disposable accounts.
        state = request(ACCOUNTS)
        assert state['accounts']==[]
        for slot in keys:
            state = request(ACCOUNTS,dict(op='create', name=names[slot], baseURL=origins[slot]+'/v1', model=MODEL,
                                          secret=keys[slot],revision=state['revision'],defaultRevision=state['defaultRevision']))
            row, = [v for v in state['accounts'] if v['name']==names[slot]]
            assert row['configured'] and row['model']==MODEL and row['baseURL']==origins[slot]+'/v1'
            ids[slot] = row['id']
            catalogs[slot] = [{'id':MODEL}]
        assert ids['A']!=ids['B']
        state = request(ACCOUNTS,dict(op='switch',id=ids['A'],revision=state['revision'],defaultRevision=state['defaultRevision']))
        assert request(ACCOUNTS)==state and state['activeId']==ids['A']
        report['accountIdsDistinct'] = True

    def snapshot(label):
        desc = next(ns for ns in rpc('settings/describe')['namespaces'] if ns['ns']==NS)
        accounts = request(ACCOUNTS)['accounts']
        assert len(accounts)==2 and all(v['configured'] and v['model']==MODEL for v in accounts)
        owners = desc['user']['providers']
        assert owners[ids['A']]['apiKeyEnv']!=owners[ids['B']]['apiKeyEnv']
        for slot, provider in ids.items():
            view = read(slot)
            assert view['models']==owners[provider]['models']==catalogs[slot], 'explicit-catalog-mismatch'
            assert view['revision']==desc['revision'] and owners[provider]['baseURL']==origins[slot]+'/v1'
            if len(catalogs[slot])==1:
                continue
            rich, sparse = catalogs[slot]
            assert sparse=={'id':BARE}
            resolved = observe('resolved',provider=provider,model=MODEL)
            assert resolved==dict(provider=provider,id=MODEL,contextWindow=rich['contextWindow'],
                                  defaultMaxTokens=rich['maxTokens'],inputModalities=rich['input'],
                                  priceDescription=rich['priceDescription'],pricing=rich['pricing']), 'wrong-native-model'
            bare = observe('resolved',provider=provider,model=BARE)
            assert not {'defaultMaxTokens','pricing','priceDescription'} & bare.keys()
        wire = observe()
        assert not any(wire[k] for k in ('walletCommands','balanceViews','balanceActions','observerPrompts'))
        report['snapshots'][label] = dict(revision=desc['revision'],patch=file_digest(patch),
            rows={s:digest(json.dumps(v,sort_keys=True).encode())for s,v in catalogs.items()},wire=wire)
        return report['snapshots'][label]

    def refused(label, view, code):
        before = snapshot('before-'+label)
        version = {k:view[k] for k in ('provider','subject','revision','snapshot')}
        rpc('catalogMetadata/save', {'request':dict(version,models=[{'id':'never-commit'}])}, code)
        after = snapshot('after-'+label)
        assert all(before[k]==after[k] for k in ('patch','revision','rows'))
        report['refused'].append(code)

    class Scope(SettingsAccessibility):
        # Only the catalog JSON and the six quote fields in this isolated model section.
        # The generic walker otherwise asks for the length of every Text interface.
        def _call(self, bus, path, interface, method, *args):
            send = super()._call
            acc, prop, text = 'org.a11y.atspi.Accessible', 'org.freedesktop.DBus.Properties', 'org.a11y.atspi.Text'
            def field():
                ident = str(send(bus,path,prop,'Get',acc,'AccessibleId'))
                if send(bus,path,acc,'GetRoleName') != 'text':
                    return None
                prefix = 'QApplication.settingsDialog.settingsSection_model.QQuickControl.'
                if not ident.startswith(prefix):
                    return None
                tail = ident[len(prefix):]
                if re.fullmatch(r'TextField_QMLTYPE_\d+', tail):
                    return PRICE_FIELDS
                if re.fullmatch(r'ScrollView_QMLTYPE_\d+\.TextArea_QMLTYPE_\d+', tail):
                    return (CAT,)
                return None
            if interface==prop and method=='Get' and args==(acc,'Name'):
                role = send(bus,path,acc,'GetRoleName')
                if role in ('password text','text','entry'):
                    ident = str(send(bus,path,prop,'Get',acc,'AccessibleId'))
                    if role=='password text' or ident.endswith(('.modelAccountSecret','.launchUrl')):
                        return ''
            if interface==acc and method=='GetInterfaces':
                items = send(bus,path,interface,method,*args)
                if text in items:
                    names = field()
                    if not names or send(bus,path,prop,'Get',acc,'Name') not in names:
                        return [k for k in items if k!=text]
                return items
            if interface==text or (interface==prop and args and args[0]==text):
                names = field()
                assert names and send(bus,path,prop,'Get',acc,'Name') in names
            return send(bus,path,interface,method,*args)

    class Desktop(Window):
        def node(self, name, role=None):
            rows = [n for n in self.ui.accessibility.nodes(self.ui.main.pid,role=role) if n.name==name]
            match = [n for n in rows if n.visible] or rows
            assert len(match)<=1, 'ambiguous-control'
            return match[0] if match else None

        def reach(self, name, role=None):
            self.ui.wait('control', lambda:self.node(name,role))
            bounds = area(self.xid)
            # A catalog TextArea accepts Tab as data. Scroll the outer settings
            # viewport instead of tabbing through (and changing) the draft.
            for _ in range(24):
                n = self.node(name,role)
                if n and contained(n,bounds):
                    m = self.node(name,role)
                    if m and n.rect==m.rect:
                        return m
                    continue
                if self.ui.accessibility.title == '工作台设置' and n and n.rect[3] > 0:
                    assert active_owned(self.ui,self.xid)
                    x,y,right,bottom = bounds
                    down = n.rect[1]+n.rect[3]//2 > (y+bottom)//2
                    # Stay in the settings gutter, outside the nested JSON scroller.
                    _run('xdotool','mousemove',right-32,(y+bottom)//2,'click','5' if down else '4')
                else:
                    self.key('Tab')
            report['unreachable'] = dict(bounds=bounds,rect=n.rect if n else None,
                                         visible=bool(n and n.visible),enabled=bool(n and n.enabled))
            raise AssertionError('unreachable-control')

        def fill(self, name, value):
            if name == CAT:
                # Focus travels back from discovery through reload to the editor.
                # Its document may be taller than the entire settings window.
                for _ in range(5):
                    field = self.node(CAT)
                    if field and field.enabled and field.states & (1 << 12):
                        break
                    self.key('shift+Tab')
                else:
                    raise AssertionError('catalog-focus')
            else:
                self.click(name)
                self.ui.wait('focused input',lambda:self.node(name).states & (1<<12))
            self.key('ctrl+a')
            assert active_owned(self.ui,self.xid)
            sp.run(['xdotool','type','--clearmodifiers','--delay','1','--file','-'], input=value.encode(),
                   check=True,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=12)
            if name==DEN:
                self.ui.wait('typed unit',lambda:self.node(name).text==value)

        def settings(self):
            self.key('ctrl+comma')
            self.wait_for_dialog('settings')
            parent = re.search(r'0x[0-9a-fA-F]+',_run('xprop','-id',self.xid,'WM_TRANSIENT_FOR'))
            assert parent and int(parent[0],16)==int(self.main)
            self.ui.accessibility.title='工作台设置'
            self.click('模型请求','list item')
            self.ui.wait('model controls',lambda:(box:=self.node('请求设置模型')) and box.enabled)

        def close_settings(self):
            self.close_dialog()
            self.ui.accessibility.title=None

        def target(self, slot, option):
            self.settings()
            target = names[slot]+' · '+ids[slot][-6:]+' / '+MODEL
            current = '当前请求设置模型：'+target
            if not self.node(current):
                self.click('请求设置模型')
                self.click('选择请求设置模型：'+target,'list item')
            self.ui.wait('selected model and provider',lambda:self.node(current) and self.node('请求设置模型').enabled)
            self.click(option,'radio button')
            self.ui.wait('active option',lambda:self.node(option,'radio button').states & _CHECKED)
            report['controls'].append([slot,option])

        def rendered(self):
            n = self.node(CAT)
            try:
                return json.loads(n.text.replace('\u2029','\n')) if n and n.text else None
            except ValueError:
                return None

        def catalog(self, slot):
            self.target(slot,'模型目录')
            label = '提供者：'+ids[slot]+'\n端点来源：'+origins[slot]+'\n目录修订：'
            self.ui.wait('bound catalog',lambda:any(n.name.startswith(label) for n in self.ui.nodes())
                         and self.rendered()==catalogs[slot])

        def catalog_feedback(self, expected):
            # The multi-line preview grows the editor and can move its status
            # below the viewport. Find the status in this dialog, then reveal it.
            def status():
                for n in self.ui.accessibility.nodes(self.ui.main.pid):
                    if n.name.startswith(expected):
                        return n
                    if n.name.startswith(('目录操作未获确认', '当前主体无权', '目录版本已过期', '未能确认保存结果')):
                        raise AssertionError('catalog-rejected')
            node = self.ui.wait('catalog feedback',status)
            report.setdefault('catalogFeedback',[]).append(dict(message=expected, initiallyVisible=node.visible))
            self.reach(node.name)

        def save_catalog(self, slot):
            stage('catalog-open-'+slot)
            self.catalog(slot)
            before = snapshot('pre-discovery-'+slot)
            stage('catalog-discover-'+slot)
            self.click('官方发现（不保存）')
            self.catalog_feedback('已发现候选元数据，尚未保存')
            rows = self.rendered()
            rich, sparse = rows
            q = rich['pricing']
            assert rich['id']==MODEL and rich['name']=='Original '+slot and sparse=={'id':BARE}
            assert rich['priceDescription']=='Catalog '+slot and rich['contextWindow']==CAPACITY[slot]
            assert rich['input']==(['text','image'] if slot=='A' else ['text']) and rich['maxTokens']==(731 if slot=='A' else 919)
            assert q['revision'] and q==dict(TARIFFS[slot],origin=origins[slot],source='provider',revision=q['revision'])
            assert discovery[-1]==slot and file_digest(patch)==before['patch'] and read(slot)['models']==catalogs[slot]
            stage('catalog-edit-'+slot)
            rich['name']='Chosen '+slot
            rich['contextWindow']+=37
            self.fill(CAT,json.dumps(rows,separators=(',',':')))
            self.ui.wait('complete edited array',lambda:self.rendered()==rows)
            assert file_digest(patch)==before['patch']
            stage('catalog-save-'+slot)
            self.click('提交目录保存')
            self.catalog_feedback('官方设置已保存并读回目录')
            assert self.rendered()==rows
            catalogs[slot]=rows
            after = snapshot('catalog-saved-'+slot)
            assert after['revision']>before['revision'] and after['wire']['catalog']['save']==before['wire']['catalog']['save']+1
            self.close_settings()

        def quote(self, slot):
            self.target(slot,'计价单位')
            q = catalogs[slot][0]['pricing']
            heading = ('提供者报价，修订：' if q['source']=='provider' else '自定义报价，修订：')+q['revision']
            self.ui.wait('quote source',lambda:self.node(heading) and self.node('计价端点：'+origins[slot]))
            for title,key in PRICE_FIELDS.items():
                n = self.node(title)
                assert n and n.enabled and n.text==str(q[key]), 'wrong-quote-field'

        def change_rate(self):
            stage('B-quote-open')
            self.quote('B')
            before = snapshot('before-denominator')
            stage('B-invalid-fraction')
            self.fill(DEN,'1.5')
            self.click('保存模型报价')
            self.ui.wait('unit refused',lambda:any(n.name.startswith('计价分母必须是') for n in self.ui.nodes()))
            assert snapshot('invalid-denominator')==before, 'refused-quote-wrote'
            report['refused'].append('local-fractional-denominator')
            stage('B-price-save')
            self.fill(DEN,'1250')
            self.click('保存模型报价')
            self.ui.find('已保存新报价；既有记录保留原费率')
            fresh = read('B')['models'][0]['pricing']
            old = catalogs['B'][0]['pricing']
            assert fresh['revision']!=old['revision'] and fresh==dict(old,source='custom',perTokens=1250,revision=fresh['revision'])
            catalogs['B'][0]['pricing']=fresh
            result = snapshot('new-denominator')
            assert result['revision']>before['revision'] and result['wire']['settingsMutations']==before['wire']['settingsMutations']+1
            self.close_settings()

        def session_model(self, slot):
            self.click('会话模型')
            def option():
                options = [n for n in self.ui.accessibility.nodes(self.ui.main.pid, role='list item')
                           if n.visible and n.name.endswith(' · Chosen '+slot)]
                assert len(options)<=1
                return options[0] if options else None
            target = self.ui.wait('model under exact account',option)
            assert target.enabled and _run('xdotool','getactivewindow','getwindowpid')==str(self.ui.main.pid)
            x,y,w,h=target.rect
            _run('xdotool','mousemove',x+w//2,y+h//2,'click',1)
            self.ui.wait('session provider selected',lambda:request(ACCOUNTS)['activeId']==ids[slot])
            report['controls'].append([slot,'会话模型'])

    def events():
        request = {'address':{'kind':'session','sessionId':sid},'maxMessages':100}
        page = rpc('session/events',{'request':request})
        assert not page['hasMore']
        return [r['event'] for r in page['records'] if r['type']=='event']

    def history(label):
        store = observe('durable', sessionId=sid)
        rows = store['rows']
        assert store['assistants']==[e for e in events() if e['type']=='assistant/message']
        assert len(rows)==len(store['assistants'])==len(expected)
        hashes=[]
        for raw,event,(slot,marker,q,reported) in zip(rows,store['assistants'],expected):
            original = base64.b64decode(raw['rawBase64'],validate=True)
            assert digest(original)==raw['sha256'] and event['seq']==raw['seq'] and original.endswith(b'\n')
            assert not any(key.encode() in original for key in keys.values())
            hashes.append(raw['sha256'])
            usage = event['data']['usage']
            assert text_of(event['data']['message']['content'])=='Received '+marker
            assert usage['route']['provider']==ids[slot] and usage['route']['model']==MODEL and usage['route']['origin']==origins[slot]
            cost = usage['estimatedCost']
            assert cost['rate']==q==usage['route']['pricing'] and all(cost[k]==q[k] for k in ('perTokens','revision','source','currency'))
            assert (usage['inputTokens'],usage['outputTokens'])==(8,2)
            if reported is None:
                assert 'reportedCost' not in usage
            else:
                assert usage['reportedCost']==reported
            assert Decimal(str(cost['amount']))==Decimal(8*q['input']+2*q['output'])/q['perTokens']
            if len(hashes)>len(frozen):
                report['estimates'].append(dict(account=slot,seq=event['seq'],**{k:cost[k] for k in ('amount','perTokens','revision','source','currency')}))
                if cost_sources:
                    assert cost['at']==usage['route']['at'] and usage['totalTokens']==10
                    report['estimates'][-1].update(reported=usage.get('reportedCost'),
                        originMatched=True, model=MODEL, input=q['input'], output=q['output'])
        assert hashes[:len(frozen)]==frozen, 'old-assistant-row-modified'
        frozen[:]=hashes
        report.setdefault('history',{})[label]=dict(rowHashes=hashes,physicalSha256=store['physicalSha256'],decodedSha256=store['decodedSha256'])
        return store['assistants'][-1]

    def send(slot, label, reported=None):
        stage('send-'+label)
        marker='cross '+label
        previous = events()
        expected.append((slot,marker,catalogs[slot][0]['pricing'].copy(),reported))
        win.fill('消息草稿',marker)
        win.click('发送')
        def done():
            rows = events()
            ends = [r['data']['reason']['kind'] for r in rows if r['type']=='turn/end']
            if len(ends)<len(expected):
                return False
            if ends!=['completed']*len(expected):
                new = rows[len(previous):]
                failure = [r['data']['reason'] for r in rows if r['type']=='turn/end'][-1]
                report['turnFailure'] = dict(ends=ends, types=[r['type'] for r in new], wire=observe(),
                    switchCompactionFailed='MODEL_SWITCH_COMPACTION_FAILED' in json.dumps(failure))
                raise AssertionError('incomplete-native-turn')
            # Native context events also use user/message. Only user-originated
            # submissions have a request identity and correspond to a Qt click.
            messages = [r['data'] for r in rows if r['type']=='user/message']
            users = [m for m in messages if m['source']['kind']=='user']
            assert [text_of(m['content']).strip() for m in users]==[v[1] for v in expected]
            assert len({m['source']['rpcId'] for m in users})==len(expected)
            assert sum(marker in text_of(m['content']) for m in messages)==1
            return True
        win.ui.wait('completed native turn',done,25)
        assert len(received)==len(expected) and all(received)
        history(label)

    def read_labels(pane_name, labels):
        # AT-SPI can expose a clipped child. Require every label inside both
        # the active dialog and its scroll pane, using the real wheel to reveal it.
        pane = win.ui.wait('accounting pane', lambda:win.node(pane_name,'panel'))
        x,y,w,h = pane.rect
        bounds = (x,y,x+w,y+h)
        window = area(win.xid)
        remaining = set(labels)
        for _ in range(18):
            assert active_owned(win.ui,win.xid)
            for n in win.ui.nodes():
                if n.name in remaining and contained(n,bounds) and contained(n,window):
                    remaining.remove(n.name)
            if not remaining:
                return
            _run('xdotool','mousemove',x+w-20,y+h//2,'click',5)
            time.sleep(.12)
        report['unseenFields'] = [i for i,s in enumerate(labels) if s in remaining]
        raise AssertionError('cost-label-not-visible')

    def fees(label, selected):
        stage('fees-'+label)
        before = snapshot('before-fees-'+label)
        assert request(ACCOUNTS)['activeId']==ids[selected]
        prior_requests = len(report['receiverChecks'])
        row = history(label)
        slot,_,q,reported = expected[-1]
        stats = rpc('session/projections',{'request':{'sessionId':sid}})['values']['sessionStats']
        usage = row['data']['usage']
        for key in ('reportedCost','estimatedCost','route'):
            assert stats['lastUsage'].get(key)==usage.get(key)
        totals = {}
        for _,_,_,money in expected:
            if money is not None:
                unit = money['currency']
                totals[unit] = totals.get(unit,0)+money['amount']
        assert stats['reportedTotals']==totals
        button, = [n for n in win.ui.nodes() if n.name.startswith('上下文用量：') and n.enabled]
        win.click(button.name)
        win.wait_for_dialog('cost and usage')
        if win.node('用量与上下文'):
            win.click('用量与上下文')
        context = ['最近一次用量 · 记录 #'+str(row['seq'])+' · '+ids[slot]+' / '+MODEL,
                   '本次总量：10 个 token · 其中推理输出：未报告']
        if slot!=selected:
            context.append('下次请求将使用：'+ids[selected]+' / '+MODEL)
        read_labels('上下文',context)
        win.click('会话费用','page tab')
        stage('amounts-'+label)
        kind = {'provider':'提供方费率估价','custom':'用户自定费率估价'}[q['source']]
        bill = '未报告' if reported is None else number(reported['amount'])+' '+reported['currency']
        unit = q['currency']+' / '+str(q['perTokens'])+' tokens'
        labels = ['最近一次上游实报费用：'+bill,
                  '最近一次'+kind+'：'+number(usage['estimatedCost']['amount'])+' '+q['currency'],
                  '已保存的计价分母：'+str(q['perTokens'])+' tokens', '已保存费率修订：'+q['revision'],
                  '输入单价：'+number(q['input'])+' '+unit+' · 输出单价：'+number(q['output'])+' '+unit,
                  '费率来源：'+q['source'], DISCLAIMER]
        labels.extend('会话上游实报合计（'+currency+'）：'+number(amount)+' '+currency
                      for currency,amount in totals.items())
        read_labels('会话费用',labels)
        win.close_dialog()
        assert snapshot('after-fees-'+label)==before and len(report['receiverChecks'])==prior_requests
        report['feeViews'].append(dict(stage=label, seq=row['seq'], last=slot, next=selected,
                                      reportedTotals=totals, labels=labels, contextVerified=True))
        stage('verified-'+label)

    def compare_sources():
        # One usage frame per response. The synthetic upstream amount and its
        # currency are independent of the selected model's saved tariff.
        send('A','positive',dict(amount=0.125,currency='CAD',source='upstream'))
        fees('positive','A')
        win.session_model('B')
        fees('selected-B','B')
        send('B','zero',dict(amount=0,currency='USD',source='upstream'))
        fees('zero','B')
        send('B','unreported')
        fees('unreported','B')
        stage('edit-input-price')
        win.quote('B')
        old = catalogs['B'][0]['pricing']
        win.fill('输入单价','5')
        win.click('保存模型报价')
        win.ui.find('已保存新报价；既有记录保留原费率')
        saved = read('B')['models'][0]['pricing']
        assert saved['revision']!=old['revision'] and saved==dict(old,input=5,source='custom',revision=saved['revision'])
        catalogs['B'][0]['pricing'] = saved
        win.close_settings()
        fees('after-edit','B')
        send('B','revised',dict(amount=0.375,currency='CAD',source='upstream'))
        fees('revised','B')
        win.session_model('A')
        fees('selected-A','A')

    def start(phase, group):
        nonlocal host, address, cookie
        stage(phase+'-start-host')
        env = dict(PATH='/usr/bin:/bin',HOME=str(home),USERPROFILE=str(home),DSH_HOME=str(home/'dsh'),
                   DSH_AGENTS_HOME=str(home/'agents'),GXDE_CATALOG_PRICING='1',BROWSER='/bin/false',
                   DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true')
        host = sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/model_pricing/host.mjs',
                         'seed' if phase=='warm' else 'reopen',origins['A']],cwd=home,env=env,
                        stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.DEVNULL,bufsize=0)
        group.callback(retire,host,phase+'-host')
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
        if phase=='warm':
            stage('managed-account-setup')
            setup()
        snapshot(phase+'-before-qt')
        stage(phase+'-desktop')
        wd = root/phase
        wd.mkdir(mode=0o700)
        _private_environment(wd)
        ui = _Desktop(app,app,wd,{},{},out)
        ui.accessibility.close()
        ui.accessibility = Scope()
        group.callback(ui.accessibility.close)
        ui.main = sp.Popen([app,'--chat'],env=dict(ui.env,GXDE_DSH_LAUNCH_URL=ready['link']),cwd=wd,
                           stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        group.callback(retire,ui.main,phase+'-qt')
        xid = ui.window(ui.main.pid,'小埃同学',35,35,1180,900)
        _run('xdotool','windowactivate','--sync',xid)
        ui.find('消息草稿')
        assert Path('/proc',str(ui.main.pid),'exe').samefile(app)
        maps = Path('/proc',str(ui.main.pid),'maps').read_text()
        libs = ('/mnt/sdk/lib/qt6/qml/QtQuick/Controls/Gxde/libgxde_style_plugin.so',
                '/mnt/sdk/lib/libgxde-bernese-qt6.so.0.1.1')
        assert '/libQt6Core.so.6.8.2\n' in maps and all(path+'\n' in maps for path in libs)
        report['launches'].append(dict(phase=phase,qtPid=ui.main.pid,hostPid=host.pid,qt='6.8.2',
                                       sdk={Path(path).name:file_digest(Path(path)) for path in libs}))
        return Desktop(ui,xid)

    def close(phase):
        win.key('alt+F4')
        assert win.ui.main.wait(12)==0
        final = observe('quit')
        assert host.wait(15)==0
        report[phase+'Final']=final
        assert final['observerPrompts']==final['walletCommands']==final['balanceViews']==final['balanceActions']==0
        if phase=='cold':
            assert not any(final['catalog'].values()) and not any(final[k] for k in ('sessionCreates','sessionPrompts','settingsMutations'))
        else:
            assert final['sessionPrompts']==len(received)==len(expected) and all(received)
            assert all(row['status']==200 and not row['observer'] for row in final['prompts'])
            assert final['settingsMutations']==1 and final['sessionCreates']==1
            assert final['catalog']==dict(account=3,discover=2,save=2,select=2,probe=0 if cost_sources else 3)

    host = address = cookie = None
    try:
        with ExitStack() as stack:
            stage('fixture')
            for slot in keys:
                server = ThreadingHTTPServer(('127.0.0.1',0),Receiver)
                server.slot = slot
                stack.callback(server.server_close)
                threading.Thread(target=server.serve_forever,daemon=True).start()
                stack.callback(server.shutdown)
                origins[slot] = 'http://127.0.0.1:'+str(server.server_port)
            boot_display(stack,root,isolated_socket_dir=True,screen_size=(1750,1100))
            with ExitStack() as warm:
                win = start('warm',warm)
                if not cost_sources:
                    original = read('A')
                win.save_catalog('A')
                win.save_catalog('B')
                assert discovery==['A','B']
                if not cost_sources:
                    stage('catalog-refusals')
                    refused('stale-catalog',original,'catalog/conflict')
                    refused('wrong-subject',dict(read('B'),subject='not-the-reader'),'catalog/subject-changed')
                assert request(ACCOUNTS)['activeId']==ids['A']
                stage('create-session')
                win.click('新会话')
                win.wait_for_dialog('new session')
                win.fill('主机工作目录（可留空）', str(home/'project'))
                win.click('确认')
                win.ui.wait('new session closed',lambda:active_owned(win.ui,win.main))
                win.xid=win.main
                session, = win.ui.wait('one session',lambda:rpc('session/list',{'_request':{}})['items'])
                sid = session['sessionId']
                if cost_sources:
                    compare_sources()
                else:
                    send('A','first')
                    stage('switch-to-B')
                    win.session_model('B')
                    send('B','before')
                    saved_b = read('B')
                    win.change_rate()
                    history('after-edit')
                    refused('catalog-before-price',saved_b,'catalog/conflict')
                    send('B','after')
                    stage('switch-back-A')
                    win.session_model('A')
                    send('A','return')
                snapshot('warm-complete')
                close('warm')
            stage('warm-complete')
            with ExitStack() as cold:
                win = start('cold',cold)
                assert [r['sessionId']for r in rpc('session/list',{'_request':{}})['items']]==[sid]
                assert request(ACCOUNTS)['activeId']==ids['A']
                sidebar = win.ui.wait('restored session',lambda:[n for n in win.ui.nodes() if n.name.startswith('打开会话：')])
                assert len(sidebar)==1
                win.sidebar(sidebar[0].name.removeprefix('打开会话：'))
                if cost_sources:
                    fees('cold', 'A')
                else:
                    for slot in ('B','A'):
                        stage('cold-catalog-'+slot)
                        win.catalog(slot)
                        win.close_settings()
                        stage('cold-quote-'+slot)
                        win.quote(slot)
                        win.close_settings()
                    history('cold')
                snapshot('cold-complete')
                assert len(received)==4 and discovery==['A','B']
                assert all(r['valid'] for r in report['receiverChecks'])
                close('cold')
        assert len(report['returns'])==4 and all(p['exit']==0 and not p['cleanup'] for p in report['returns'])
        assert len(set(p['pid'] for p in report['returns']))==4
        assert report['snapshots']['warm-complete']['rows']==report['snapshots']['cold-complete']['rows']
        report['passed']=True
        stage('complete')
    except Exception as error:
        report['failure']={'type':type(error).__name__, 'sites':[[Path(f.filename).name,f.lineno] for f in traceback.extract_tb(error.__traceback__)[-7:]]}
        stage(report.get('stage','initial'))
        raise SystemExit(1) from None


def main():
    if not __debug__:
        raise SystemExit(2)
    if sys.argv[1:]==['--inside']:
        return inside(os.environ.get('GXDE_COST_SOURCES')=='1')
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('app','rootfs','sdk','runtime','output'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--cost-sources',action='store_true',help='compare reported and estimated amounts across accounts')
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
    if args.cost_sources:
        env['GXDE_COST_SOURCES']='1'
    for k,v in env.items():cmd+=['--setenv',k,v]
    cmd+=['--','/bin/sh','-ec','umask 077; mkdir -p /tmp/home /tmp/run /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; '
          'localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; export LOCPATH=/tmp/locales LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8; '
          'exec dbus-run-session -- python3 -B /mnt/tests/model_pricing/catalog_cross.py --inside']
    return sp.run(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=240).returncode


if __name__=='__main__':
    sys.exit(main())
