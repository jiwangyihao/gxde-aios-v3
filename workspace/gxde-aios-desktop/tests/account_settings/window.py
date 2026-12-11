#!/usr/bin/env python3
"""F059 physical account CRUD; --owner-regressions isolates DEFAULT-02 native/Qt selection continuity."""
import argparse
from contextlib import ExitStack
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess as sp
import sys
import threading
from urllib.parse import urlsplit
from uuid import uuid4


def check(ok, label):
    if not ok:
        raise AssertionError(label)


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Desktop, _run
    from attachments.verify import boot_display, line, stop
    from context_window.window import Window, area
    from panel_reading.window import active_owned, _panel_pixels
    from settings_keyboard_x11 import SettingsAccessibility

    check(not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY') and
          os.readlink('/proc/self/ns/net') != os.environ['F059_OUTER_NET'] and
          {n for _, n in socket.if_nameindex()} == {'lo'}, 'private isolated loopback seat required')
    root, out, app = Path('/tmp/f059'), Path('/mnt/out'), Path('/mnt/app')
    root.mkdir(mode=0o700); home = root/'host'; home.mkdir(mode=0o700)
    report = {'passed': False, 'scope': 'installed Qt and installed DSH; isolated Xvfb, synthetic API accounts',
              'elfSha256': hashlib.file_digest(app.open('rb'), 'sha256').hexdigest(), 'checks': [], 'runs': []}

    def stage(label):
        report['stage'] = label
        (out/'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')

    keys = {tag: secrets.token_hex(24) for tag in ('A', 'A2', 'B', 'B2', 'cancel')}
    wire = []
    faults = []
    model = 'account-fixture'

    def receiver(stack, tag):
        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def do_POST(self):
                try:
                    version = 'B2' if tag == 'B' and self.path.startswith('/updated/') else tag
                    check(self.path == ('/updated/v1' if version == 'B2' else '/v1') + '/chat/completions' and
                          self.client_address[0] == '127.0.0.1' and not self.headers.get('cookie') and
                          self.headers.get('authorization') == 'Bearer ' + keys[version], 'wrong receiver or credential')
                    length = int(self.headers['content-length']); check(0 < length < 2**20, 'request size')
                    raw = self.rfile.read(length)
                    check(not any(k.encode() in raw for k in keys.values()), 'secret in model input')
                    body = json.loads(raw); check(body['model'] == model and body['stream'] is True, 'unexpected model')
                    user = [m['content'] for m in body['messages'] if m['role'] == 'user']
                    def lines(msg):
                        return (msg if isinstance(msg, str) else '\n'.join(p['text'] for p in msg if p.get('type')=='text')).splitlines()
                    tags = [v.strip() for msg in user for v in lines(msg) if v.strip().startswith('F059-check-')]
                    check(tags and tags[-1] not in [w['prompt'] for w in wire], 'missing or duplicate prompt')
                    marker = tags[-1]
                    def frame(delta, finish, usage=None):
                        row = {'id': marker, 'object':'chat.completion.chunk', 'model':model,'created':1700000000,
                               'choices':[{'index':0, 'delta':delta, 'finish_reason':finish}]}
                        if usage: row['usage'] = usage
                        return 'data: ' + json.dumps(row) + '\n\n'
                    reply = (frame({'role':'assistant', 'content':'Ack '+marker}, None) +
                             frame({}, 'stop', {'prompt_tokens':9,'completion_tokens':2,'total_tokens':11}) + 'data: [DONE]\n\n').encode()
                    self.send_response(200); self.send_header('Content-Type','text/event-stream')
                    self.send_header('Content-Length',str(len(reply))); self.end_headers(); self.wfile.write(reply)
                    wire.append({'receiver':version, 'prompt':marker, 'authenticated':True})
                except Exception:
                    faults.append(tag); self.send_error(400)

        server = ThreadingHTTPServer(('127.0.0.1', 0), Endpoint); stack.callback(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start(); stack.callback(server.shutdown)
        return 'http://127.0.0.1:' + str(server.server_port)

    class SafeAccess(SettingsAccessibility):
        def _call(self, bus, path, interface, method, *args):
            if interface == 'org.a11y.atspi.Text' and method == 'GetText':
                name = super()._call(bus, path, 'org.freedesktop.DBus.Properties', 'Get', 'org.a11y.atspi.Accessible', 'Name')
                if name not in ('账号名称', '服务地址', '模型标识'): return ''
            return super()._call(bus, path, interface, method, *args)

    class Live(Window):
        def node(self, name, role=None):
            matches=[n for n in self.ui.accessibility.nodes(self.ui.main.pid,role=role) if n.name==name and n.states & (1<<30)]
            visible=[n for n in matches if n.visible]
            candidates=visible or matches
            check(len(candidates)<=1,'ambiguous account control: '+name)
            return candidates[0] if candidates else None

        def reach(self, name, role=None):
            from context_window.window import inside
            for _ in range(64):
                bounds=area(self.xid)
                targets=[n for n in self.ui.accessibility.nodes(self.ui.main.pid,role=role) if n.name==name and inside(n,bounds)]
                check(len(targets)<=1,'ambiguous on-screen account control: '+name)
                if targets: return targets[0]
                self.key('Tab')
            raise AssertionError('account control not on screen: '+name)

        def open_page(self):
            self.key('ctrl+comma'); self.wait_for_dialog('owned settings window'); self.ui.accessibility.title='工作台设置'
            self.click('模型请求', 'list item'); self.button('添加账号'); self.ui.find('模型账号')

        def button(self, name):
            self.ui.wait('enabled '+name, lambda:self.reach(name,'push button').enabled)

        def press(self, name):
            self.button(name); self.click(name,'push button')

        def field(self, name, value):
            if name == 'API 密钥':
                # Qt may omit protected editors from AT-SPI; active drafts add a checkbox before the key.
                check(self.node('模型标识').states & (1<<12),'model must own focus before protected input')
                self.key('Tab')
                checkbox = self.node('将所选模型设为新会话默认', 'check box')
                if checkbox and checkbox.states & (1 << 12):
                    self.key('Tab')
                    check(not self.node('将所选模型设为新会话默认', 'check box').states & (1 << 12), 'protected editor follows default checkbox')
                check(active_owned(self.ui,self.xid) and not self.node('模型标识').states & (1<<12),'protected editor focus')
            else:
                self.click(name); self.ui.wait('field focus '+name, lambda:self.node(name).states & (1<<12))
            self.key('ctrl+a'); self.key('BackSpace')
            sp.run(['xdotool','type','--clearmodifiers','--delay','1','--file','-'], input=value.encode(), check=True)
            if name != 'API 密钥': self.ui.wait('field value '+name, lambda:self.node(name).text == value)

        def edit_fields(self, name, url, key=None):
            for label,value in [('账号名称',name),('服务地址',url),('模型标识',model)]: self.field(label,value)
            if key is not None: self.field('API 密钥',key)

        def choose(self, name, count):
            # Match the displayed identity, not the host's serialization order or a stale visual index.
            for i in range(count):
                self.click('选择账号'); self.ui.key('Home')
                for _ in range(i): self.ui.key('Down')
                self.ui.key('Return')
                selector=self.ui.accessibility._root(self.ui.main.pid)
                check(selector is not None, 'settings accessibility window lost')
                # Inspect the real account summary instead of opening and cancelling a draft just to identify it.
                bus, root_path=selector; pending=[root_path]; visited=set()
                while pending:
                    path=pending.pop()
                    if path in visited or path.endswith('/null'): continue
                    visited.add(path); check(len(visited)<2500,'account accessibility tree too large')
                    acc=self.ui.accessibility; a='org.a11y.atspi.Accessible'; props='org.freedesktop.DBus.Properties'
                    if str(acc._call(bus,path,props,'Get',a,'AccessibleId')).split('.')[-1]=='modelAccountSelector':
                        description=str(acc._call(bus,path,props,'Get',a,'Description'))
                        if description.startswith('所选账号：'+name+'。'): return
                        break
                    pending.extend(str(p) for b,p in acc._call(bus,path,a,'GetChildren') if (str(b) or bus)==bus)
            raise AssertionError('account absent from installed Qt selector')

        def acknowledged(self, prefix):
            self.ui.wait('Qt positive confirmation',lambda:any(n.name.startswith(prefix) and '从宿主重新读取确认' in n.name
                         for n in self.ui.nodes()))

        def read_mode(self):
            self.button('添加账号')
            self.ui.wait('account form closed',lambda:not any(n.name=='保存账号' and n.visible for n in self.ui.nodes()))

        def screenshot(self, label):
            self.read_mode(); check(active_owned(self.ui,self.xid),'own settings window')
            x,y,r,b=area(self.xid); rect=(x,y,r-x,b-y); im,_=_panel_pixels(self.xid,rect,rect)
            check(im.convert('L').getextrema()[1]-im.convert('L').getextrema()[0]>40,'empty settings capture')
            im.save(out/(label+'.png')); im.close()

    with ExitStack() as lifetime:
        a_url=receiver(lifetime,'A')+'/v1'; b_origin=receiver(lifetime,'B'); b_url=b_origin+'/v1'; b_new=b_origin+'/updated/v1'
        boot_display(lifetime,root,isolated_socket_dir=True,screen_size=(1800,1200))

        def launch(s, phase):
            rd,wr=os.pipe(); env=dict(os.environ, HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'),
                                      DSH_AGENTS_HOME=str(home/'agents'), F059_PIPE_FD=str(wr))
            for k in ('DISPLAY','XAUTHORITY','AT_SPI_BUS_ADDRESS','DBUS_SESSION_BUS_ADDRESS'): env.pop(k,None)
            try:
                p=sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/account_settings/host.mjs',phase],
                           env=env,cwd=home,pass_fds=(wr,),stdin=sp.PIPE,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            finally: os.close(wr)
            s.callback(stop,p); s.callback(os.close,rd)
            ctl=json.loads(line(rd,40)); endpoint=urlsplit(ctl['link'])
            check(ctl['ready'] and endpoint.scheme=='http' and endpoint.hostname=='127.0.0.1' and endpoint.query,'own launch link')
            def http(method,path,data=None,use_cookie=True):
                c=HTTPConnection('127.0.0.1',endpoint.port,timeout=12)
                headers={'Content-Type':'application/json'} if data is not None else {}
                if use_cookie: headers['Cookie']=cookie
                try:
                    c.request(method,path,json.dumps(data) if data is not None else None,headers); resp=c.getresponse()
                    return resp.status,resp.getheaders(),resp.read()
                finally: c.close()
            st,headers,_=http('GET',endpoint.path+'?'+endpoint.query,use_cookie=False)
            check(st in (302,303),'native cookie exchange'); cookie=next(v.split(';',1)[0] for k,v in headers if k.lower()=='set-cookie' and v.startswith('dsh-auth-'))
            def rpc(method,args=None):
                rid=str(uuid4()); st,_,data=http('POST','/api/'+method,{'type':'client-request','method':method,'rpcId':rid,'payload':{'args':args or {}}})
                row=json.loads(data); check(st==200 and row['rpcId']==rid and row['result']['ok'],method); return row['result'].get('value')
            def snap():
                st,_,data=http('GET','/api/gxde/accounts'); check(st==200,'authorized account snapshot HTTP '+str(st))
                check(not any(k.encode() in data for k in keys.values()),'credential returned to reader'); return json.loads(data)
            def ctrl(op):
                p.stdin.write((op+'\n').encode()); p.stdin.flush(); return json.loads(line(rd,10))
            qtroot=root/('qt-'+phase);qtroot.mkdir(mode=0o700); ui=_Desktop(app,app,qtroot,{}, {},out)
            ui.accessibility.close(); ui.accessibility=SafeAccess();s.callback(ui.accessibility.close)
            # Reuse the first desktop preferences on cold launch; do not copy the Host or its credentials.
            profile=root/'qt-first'/'desktop-home';ui.env.update(HOME=str(profile), XDG_CONFIG_HOME=str(profile/'config'),
                XDG_DATA_HOME=str(profile/'data'),XDG_CACHE_HOME=str(profile/'cache'))
            if os.environ.get('F059_OWNER_REGRESSIONS') == '1' and phase == 'first':
                appearance=profile/'config/GXDE/gxde-aios-desktop.conf'; appearance.parent.mkdir(parents=True,exist_ok=True)
                appearance.write_text('[ChatAppearance]\nscheme='+os.environ['F059_OWNER_THEME']+'\n')
            ui.main=sp.Popen([app,'--chat'],env=dict(ui.env,GXDE_DSH_LAUNCH_URL=ctl['link']),cwd=qtroot,stdout=sp.DEVNULL,stderr=sp.DEVNULL);s.callback(stop,ui.main)
            xid=ui.window(ui.main.pid,'小埃同学',20,32,1100,780);_run('xdotool','windowactivate','--sync',xid)
            check(Path('/proc',str(ui.main.pid),'exe').samefile(app),'uninstalled desktop')
            snap()  # Verify the installed owner endpoint before entering the same host from Qt.
            win=Live(ui,xid);win.open_page(); row={'phase':phase,'hostPid':p.pid,'qtPid':ui.main.pid,'xid':win.xid};report['runs'].append(row)
            def finish():
                win.close_dialog();win.key('alt+F4');row['qtExit']=ui.main.wait(10)
                check(ctrl('quit')=={'stopping':True},'packaged host orderly stop');row['hostExit']=p.wait(14)
                check(row['qtExit']==row['hostExit']==0,'process exit')
            return win,rpc,snap,ctrl,finish,http

        def unchanged(ctrl,snap):
            files=[home/'dsh'/p for p in ('.credentials.yaml','profiles/web/cordis.patch.yml')]
            return (ctrl('counts'),snap(),[(st.st_ino,st.st_mtime_ns,st.st_size) if f.exists() and (st:=f.stat()) else None for f in files])

        def settings(rpc):
            rows=rpc('settings/describe')['namespaces']; by={n['ns']:n for n in rows}
            return by['llm-pi-ai'],by['agent-default-model']

        def rows(snap): return {r['name']:r for r in snap()['accounts']}

        def events(rpc,sid):
            page=rpc('session/events',{'request':{'address':{'kind':'session','sessionId':sid},'maxMessages':128}})
            check(not page['hasMore'],'event page truncated');return [r['event'] for r in page['records'] if r['type']=='event']

        def turn(win,rpc,sid,tag,provider,receiver_tag):
            count=len(wire); before=events(rpc,sid); marker='F059-check-'+tag
            res=rpc('session/prompt',{'request':{'sessionId':sid,'requestId':str(uuid4()),'mode':'queue','content':[{'type':'text','text':marker}]}})
            check(res['accepted'],'native turn refused')
            def settled():
                ev=events(rpc,sid)[len(before):]; return ev if any(e['type']=='turn/end' for e in ev) else None
            ev=win.ui.wait('native session turn end: '+tag,settled,22)
            answers=[e for e in ev if e['type']=='assistant/message']
            check(len(answers)==1,'turn did not commit one new assistant answer: '+tag)
            answer=answers[0]['data']['message']
            # The native loop reuses an unchanged header; only headers at or before this answer apply.
            hdr=next(e['data']['header']['config'] for e in reversed(before+ev)
                     if e['type']=='request/header' and e['seq']<=answers[0]['seq'])
            check(answer['source']['provider']==hdr['provider']==provider and hdr['model']==model and
                  'Ack '+marker in json.dumps(answer['content']) and wire[count:]==[{'receiver':receiver_tag,'prompt':marker,'authenticated':True}] and not faults,'wrong session, receiver or answer: '+tag)

        def set_default(win,snap,rpc,aid):
            if snap()['activeId']!=aid:
                win.press('设为默认'); win.acknowledged('已将')
            win.ui.wait('default readback',lambda:snap()['activeId']==aid and settings(rpc)[1]['value']['provider']==aid)
            check(settings(rpc)[1]['value']['model']==model,'native default model differs');win.read_mode()
            win.ui.find('新会话默认账号：'+next(n for n,r in rows(snap).items() if r['id']==aid))

        def account_create(win,snap,name,url,key):
            win.press('添加账号');win.edit_fields(name,url,key);win.press('保存账号')
            row=win.ui.wait('created '+name,lambda:rows(snap).get(name));win.read_mode()
            win.acknowledged('已添加账号')
            check(row['baseURL']==url and row['model']==model and row['configured'],'incomplete account create');return row['id']

        def verified(label): report['checks'].append(label);stage(label)

        if os.environ.get('F059_OWNER_REGRESSIONS') == '1':
            def observe(ctrl, http, aid, selected):
                native = ctrl('native-account-state')
                expected = {'provider': aid, 'model': selected}
                check(native['selection'] == native['persisted'] == expected, 'native persisted default differs')
                status, _, raw = http('GET', '/api/gxde/accounts?catalog=1&selection=1')
                check(status == 200 and not any(k.encode() in raw for k in keys.values()), 'selection readback')
                current = json.loads(raw)
                check(current['activeId'] == aid and current['defaultSelection'] == expected, 'account/default selection disagreement')
                check(next(r for r in current['accounts'] if r['id'] == aid)['model'] == model, 'non-first native default was reordered')
                return native

            def draft(win, selected):
                win.press('编辑账号')
                win.ui.find('当前默认模型：' + selected + '。未勾选时保留此模型；更改仅影响新会话。')
                control = win.node('将所选模型设为新会话默认', 'check box')
                check(control and control.enabled and not control.states & (1 << 4), 'explicit default intent must start unchecked')
                win.reach('将所选模型设为新会话默认', 'check box')
                bounds=area(win.xid); rect=(bounds[0],bounds[1],bounds[2]-bounds[0],bounds[3]-bounds[1]); image,_=_panel_pixels(win.xid,rect,rect)
                try: image.save(out/('owner-draft-'+report['runs'][-1]['phase']+'.png'))
                finally: image.close()
                check(win.node('模型标识').text == model, 'first editable model differs from native secondary')

            stage('owner-first-login')
            with ExitStack() as s:
                w, rpc, snap, ctrl, finish, http = launch(s, 'first')
                check(snap()['accounts'] == [], 'dirty QA profile')
                aid = account_create(w, snap, 'Account A', a_url, keys['A'])
                bid = account_create(w, snap, 'Account B', b_url, keys['B'])
                initial = ctrl('native-account-state'); unrelated = initial['providers'][bid]
                old_ref = initial['providers'][aid]['apiKeyEnv']
                check(ctrl('seed-secondary') == {'seeded': True}, 'official owner setup')
                before = observe(ctrl, http, aid, 'secondary')
                check([r['id'] for r in before['providers'][aid]['models']] == [model, 'secondary'], 'secondary is not non-first')
                check(ctrl('counts')['accountPosts'] == 2, 'observer made account writes')
                w.close_dialog(); w.open_page(); w.choose('Account A', 2)
                draft(w, 'secondary'); w.edit_fields('Renamed A', a_url); w.press('保存账号')
                w.ui.wait('renamed active account', lambda: rows(snap).get('Renamed A', {}).get('id') == aid)
                w.read_mode(); w.acknowledged('已保存账号')
                renamed = observe(ctrl, http, aid, 'secondary')
                check(renamed['providers'][aid]['models'] == before['providers'][aid]['models'] and
                      renamed['providers'][aid]['apiKeyEnv'] == old_ref and renamed['providers'][bid] == unrelated,
                      'rename changed models, credentials or unrelated owner')
                verified('owner-secondary-rename-confirmed-by-Qt-and-native')
                draft(w, 'secondary'); w.edit_fields('Renamed A', a_url, keys['A2']); w.press('保存账号')
                w.read_mode(); w.acknowledged('已保存账号')
                rotated = observe(ctrl, http, aid, 'secondary'); new_ref = rotated['providers'][aid]['apiKeyEnv']
                check(new_ref != old_ref and rotated['providers'][aid]['models'] == [{'id': model}, {'id': 'secondary'}]
                      and rotated['providers'][bid] == unrelated, 'rotation lost native secondary or changed unrelated owner')
                credentials = rpc('credentials/describe', {'refs': [old_ref, new_ref, unrelated['apiKeyEnv']]})
                check(not credentials[old_ref]['configured'] and credentials[new_ref]['configured'] and
                      credentials[unrelated['apiKeyEnv']]['configured'], 'rotation reference ownership')
                check(ctrl('counts')['accountPosts'] == 4, 'unexpected warm account mutation')
                saved_rows = rows(snap); w.screenshot('owner-warm-secondary')
                verified('owner-secondary-rotation-positive-confirmation'); finish()

            stage('owner-cold-secondary')
            with ExitStack() as s:
                w, rpc, snap, ctrl, finish, http = launch(s, 'cold-owner')
                cold_state = observe(ctrl, http, aid, 'secondary')
                check(rows(snap) == saved_rows and cold_state['providers'] == rotated['providers'], 'cold native account state differs')
                w.choose('Renamed A', 2); draft(w, 'secondary'); w.press('取消'); w.read_mode()
                w.screenshot('owner-cold-secondary'); verified('owner-cold-native-secondary-visible-in-Qt')
                draft(w, 'secondary'); w.click('将所选模型设为新会话默认', 'check box')
                w.ui.wait('explicit default intent', lambda: w.node('将所选模型设为新会话默认', 'check box').states & (1 << 4))
                w.press('保存账号'); w.read_mode(); w.acknowledged('已保存账号')
                selected = observe(ctrl, http, aid, model)
                check(selected['providers'] == rotated['providers'] and ctrl('counts')['accountPosts'] == 1,
                      'explicit default choice changed provider or bypassed Qt')
                verified('owner-explicit-Qt-selection-only'); finish()

            stage('owner-cold-explicit')
            with ExitStack() as s:
                w, rpc, snap, ctrl, finish, http = launch(s, 'cold-owner-selected')
                final_state = observe(ctrl, http, aid, model)
                check(rows(snap) == saved_rows and final_state['providers'] == rotated['providers'], 'cold explicit selection changed accounts')
                w.choose('Renamed A', 2); draft(w, model); w.press('取消'); w.read_mode()
                w.screenshot('owner-cold-explicit')
                check(ctrl('counts')['accountPosts'] == 0, 'cold read mutated account')
                verified('owner-cold-explicit-native-default'); finish()
            for k in ('hostPid', 'qtPid'):
                check(len({r[k] for r in report['runs']}) == 3, 'reopen reused process')
            check(not wire and not faults, 'owner selection regression issued inference')
            report.update(passed=True, receiverRequests=[], officialOwnerSetupWrites=2,
                          accountMutationPostsFromObserver=0, deviceOrVisualSignoff=False)
            stage('finished')
            print('PASS DEFAULT-02 installed Qt non-first default, rename, credential rotation, explicit choice and cold reopens')
            return

        stage('first-login')
        with ExitStack() as s:
            w,rpc,snap,ctrl,finish,http=launch(s,'first');initial=snap();check(initial['accounts']==[],'dirty QA profile')
            baseline=unchanged(ctrl,snap);w.press('添加账号');w.edit_fields('Discard',a_url,keys['cancel']);w.press('取消');w.read_mode()
            check(unchanged(ctrl,snap)==baseline and not wire,'cancel create wrote native state');verified('cancel-create-zero-writes')
            aid=account_create(w,snap,'Account A',a_url,keys['A']);bid=account_create(w,snap,'Account B',b_url,keys['B']);check(aid!=bid,'nonunique stable ids')
            check(http('GET','/api/gxde/accounts',use_cookie=False)[0] in (401,403),'unauthenticated read admitted')
            check(ctrl('counts')['accountPosts']==2,'account writes not exclusively from the two Qt saves'); verified('qt-created-two-stable-ids')
            w.choose('Account A',2);set_default(w,snap,rpc,aid)
            wid=rpc('workspace/create',{'request':{'path':str(home/'project')}})['workspace']['workspaceId']
            def session(): return rpc('session/create',{'request':{'workspaceId':wid,'agentPreset':'standard'}})['sessionId']
            sa=session();turn(w,rpc,sa,'A-before',aid,'A');a_hist=events(rpc,sa);a_profile=settings(rpc)[0]['user']['providers'][aid]
            w.choose('Account B',2);baseline=unchanged(ctrl,snap);w.press('编辑账号');w.edit_fields('Discard edit',b_new,keys['cancel']);w.press('取消');w.read_mode()
            check(unchanged(ctrl,snap)==baseline,'cancel edit wrote native state');verified('cancel-edit-zero-writes')
            w.press('编辑账号');w.edit_fields('Renamed B',b_new,keys['B2']);w.press('保存账号');w.ui.wait('renamed account',lambda:rows(snap).get('Renamed B',{}).get('id')==bid);w.read_mode()
            check(rows(snap)['Renamed B']['baseURL']==b_new and settings(rpc)[0]['user']['providers'][aid]==a_profile and events(rpc,sa)==a_hist,'edit affected A');verified('nonactive-B-renamed-and-rotated-same-id')
            w.acknowledged('已保存账号')
            w.choose('Renamed B',2);set_default(w,snap,rpc,bid);check(events(rpc,sa)==a_hist,'switch rewrote A events');sb=session();check(sa!=sb,'session reuse')
            turn(w,rpc,sb,'B-new',bid,'B2');turn(w,rpc,sa,'A-after-switch',aid,'A'); ha,hb=events(rpc,sa),events(rpc,sb)
            saved={n:r.copy() for n,r in rows(snap).items()};provs=settings(rpc)[0]['user']['providers'];b_profile=provs[bid];check(provs[aid]['apiKeyEnv']!=provs[bid]['apiKeyEnv'],'shared credential ref')
            check(sorted(r['receiver'] for r in wire)==['A','A','B2'],'unexpected model traffic');w.screenshot('warm-two');verified('old-A-and-new-B-routed-independently');finish()

        stage('cold-two')
        with ExitStack() as s:
            w,rpc,snap,ctrl,finish,http=launch(s,'cold-two');check(rows(snap)==saved and snap()['activeId']==bid,'cold accounts/default differ')
            check(events(rpc,sa)==ha and events(rpc,sb)==hb,'cold changed either session')
            w.choose('Renamed B',2);w.press('编辑账号');check(w.node('服务地址').text==b_new and w.node('模型标识').text==model,'cold visible fields differ');w.press('取消');w.read_mode()
            check(not w.node('删除账号','push button').enabled,'active deletion actionable');w.screenshot('cold-two');verified('cold-two-accounts-default-and-sessions')
            w.choose('Account A',2);baseline=unchanged(ctrl,snap);w.press('删除账号');w.press('取消');w.read_mode()
            check(unchanged(ctrl,snap)==baseline,'cancel delete wrote native state');verified('cancel-delete-zero-writes')
            w.press('删除账号');w.press('确认删除');w.ui.wait('only B remains',lambda:set(rows(snap))=={'Renamed B'});w.read_mode()
            providers=settings(rpc)[0]['user']['providers'];check(aid not in providers and providers[bid]==b_profile and snap()['activeId']==bid,'delete changed survivor')
            w.acknowledged('已删除账号')
            check(events(rpc,sa)==ha and events(rpc,sb)==hb,'delete rewrote session log'); ref=rpc('credentials/describe',{'refs':[a_profile['apiKeyEnv'],b_profile['apiKeyEnv']]})
            check(not ref[a_profile['apiKeyEnv']]['configured'] and ref[b_profile['apiKeyEnv']]['configured'],'credential deletion leaked across accounts');verified('delete-inactive-A-only');finish()

        stage('cold-deleted')
        with ExitStack() as s:
            w,rpc,snap,ctrl,finish,http=launch(s,'cold-deleted');check(rows(snap)=={'Renamed B':saved['Renamed B']} and snap()['activeId']==bid,'deleted account resurrected')
            check(events(rpc,sa)==ha and events(rpc,sb)==hb,'history changed after delete/cold open');w.choose('Renamed B',1);w.screenshot('cold-survivor')
            turn(w,rpc,sb,'B-after-delete',bid,'B2');check(events(rpc,sa)==ha,'surviving B wrote deleted account history');verified('cold-delete-survivor-routes-and-history');finish()
        for k in ('hostPid','qtPid'): check(len({r[k] for r in report['runs']})==3,'reopen reused process')
        report.update(passed=True, receiverRequests=wire, ids={'A':aid,'B':bid}, differentSessionIds=sa!=sb,
                      settingsWritesFromObserver=0, deviceOrVisualSignoff=False);stage('finished')
        print('PASS F059 installed Qt account CRUD, session isolation, cancellation and two cold reopens')


def main():
    if sys.argv[1:]==['--inside']: return inside()
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('rootfs','sdk','runtime','app','output'): p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--owner-regressions', action='store_true', help='Run only the isolated native/Qt DEFAULT-02 regression')
    p.add_argument('--theme',choices=('dark','light'),default='light',help='Synthetic theme for the owner regression')
    a=p.parse_args();os.umask(0o077);a.output.mkdir(parents=True,exist_ok=False)
    cmd=['bwrap','--unshare-all','--new-session','--die-with-parent','--cap-drop','ALL','--clearenv','--ro-bind',a.rootfs.resolve(strict=True),'/',
         '--dev','/dev','--proc','/proc','--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt','--ro-bind',a.sdk.resolve(strict=True),'/mnt/sdk',
         '--ro-bind',a.runtime.resolve(strict=True),'/mnt/runtime','--ro-bind',a.app.resolve(strict=True),'/mnt/app','--ro-bind',Path(__file__).resolve().parents[1],'/mnt/tests','--bind',a.output.resolve(),'/mnt/out','--chdir','/tmp']
    env={'PATH':'/usr/bin:/bin','HOME':'/tmp/home','XDG_RUNTIME_DIR':'/tmp/run','LD_LIBRARY_PATH':'/mnt/sdk/lib','QML_IMPORT_PATH':'/mnt/sdk/lib/qt6/qml',
         'QT_QUICK_BACKEND':'software','QT_QPA_PLATFORM':'xcb','QT_ACCESSIBILITY':'1','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1','F059_OUTER_NET':os.readlink('/proc/self/ns/net'),
         'DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus','DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true'}
    if a.owner_regressions: env.update(F059_OWNER_REGRESSIONS='1', F059_OWNER_THEME=a.theme)
    for k,v in env.items(): cmd+=['--setenv',k,v]
    cmd+=['--','/bin/sh','-ec','umask 077; mkdir -p /tmp/home /tmp/run /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; '
          'localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; export LOCPATH=/tmp/locales LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8; exec dbus-run-session -- python3 -B /mnt/tests/account_settings/window.py --inside']
    sp.run(cmd,check=True,timeout=230)


if __name__=='__main__': main()
