#!/usr/bin/env python3
"""Revoke on one installed desktop while another has a pending draft on the same host."""
import argparse
from contextlib import ExitStack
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
import traceback
from urllib.parse import urlsplit
from uuid import uuid4


MODEL = 'shared-local-model'
ACCOUNTS = '/api/gxde/accounts'


def text(content):
    if isinstance(content, str):
        return content
    return '\n'.join(p['text'] for p in content if p.get('type') == 'text')


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Accessibility, _Desktop, _Node, _private_environment, _run
    from attachments.verify import boot_display, line, stop
    from context_window.window import Window, area, inside as contained
    from panel_reading.window import active_owned, physical_click

    assert __debug__ and not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY')
    assert all(os.readlink('/proc/self/ns/'+k) != os.environ['OUTER_'+k.upper()] for k in ('pid','mnt','net'))
    assert {name for _,name in socket.if_nameindex()} == {'lo'} and not Path('/dev/input').exists()
    root, app = Path('/tmp/credential-qa'), Path('/mnt/app')
    home = root/'host'
    home.mkdir(mode=0o700, parents=True)
    report = dict(passed=False, serverOnly=True, launches=[], returns=[], turns={}, state={}, steps=[])
    keys = {name:secrets.token_hex(24) for name in ('A','B')}
    assert keys['A'] != keys['B']
    servers, ids, sessions = {}, {}, {}

    def stage(label):
        report['stage'] = label
        data = json.dumps(report, indent=2)+'\n'
        assert not any(key in data for key in keys.values())
        (Path('/mnt/out')/'result.json').write_text(data)

    def retire(proc, role):
        cleanup = proc.poll() is None
        stop(proc)
        report['returns'].append(dict(role=role, pid=proc.pid, exit=proc.returncode, cleanup=cleanup))

    class Receiver(ThreadingHTTPServer):
        def __init__(self, slot):
            self.slot = slot
            self.expected = None
            self.counts = dict(tcp=0, post=0, other=0, invalid=0)
            super().__init__(('127.0.0.1',0), Handler)
            self.url = 'http://127.0.0.1:'+str(self.server_port)+'/v1'

        def get_request(self):
            connection = super().get_request()
            self.counts['tcp'] += 1
            return connection

        def handle_error(self, request, client_address):
            self.counts['invalid'] += 1

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.server.counts['other'] += 1
            self.send_error(400)

        def do_POST(self):
            receiver = self.server
            receiver.counts['post'] += 1
            try:
                assert self.client_address[0]=='127.0.0.1' and self.path=='/v1/chat/completions'
                assert self.headers.get_all('Authorization')==['Bearer '+keys[receiver.slot]]
                assert not self.headers.get('Cookie') and not self.headers.get('x-api-key')
                assert receiver.expected is not None
                prompt, answer = receiver.expected
                size = int(self.headers['Content-Length'])
                assert 0 < size <= 1024*1024
                body = self.rfile.read(size)
                assert not any(key.encode() in body for key in keys.values())
                data = json.loads(body)
                users = [text(m['content']) for m in data['messages'] if m['role']=='user']
                assert data['model']==MODEL and data['stream'] and sum(u.count(prompt) for u in users)==1
                def frame(delta, finish):
                    return 'data: '+json.dumps({'id':'reply','object':'chat.completion.chunk','model':MODEL,
                        'created':1700000000,'choices':[{'index':0,'delta':delta,'finish_reason':finish}]})+'\n\n'
                payload = (frame(dict(role='assistant',content=answer),None)+frame({},'stop')+'data: [DONE]\n\n').encode()
                receiver.expected = None
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.send_header('Content-Length',str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except Exception:
                receiver.counts['invalid'] += 1
                self.send_error(400)

    def counts():
        return {k:s.counts.copy() for k,s in servers.items()}

    class Host:
        def __init__(self, stack, phase):
            self.phase = phase
            self.rd, wr = os.pipe()
            stack.callback(os.close,self.rd)
            env = dict(HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'), DSH_AGENTS_HOME=str(home/'agents'),
                       PATH='/usr/bin:/bin', F080_PIPE_FD=str(wr), DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true')
            try:
                self.proc = sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/credential_separation/host.mjs',
                    'seed' if phase=='warm' else 'cold'], cwd=home, env=env, pass_fds=(wr,), stdin=sp.PIPE,
                    stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            finally:
                os.close(wr)
            stack.callback(retire,self.proc,phase+'-host')
            ready = json.loads(line(self.rd,35))
            assert ready['fileProvider']
            self.link = ready['link']
            url = urlsplit(self.link)
            assert url.scheme=='http' and url.hostname=='127.0.0.1' and url.port and url.query
            self.port = url.port
            conn = HTTPConnection(url.hostname,self.port,timeout=12)
            try:
                conn.request('GET',url.path+'?'+url.query)
                response = conn.getresponse()
                assert response.status in (302,303)
                self.cookie = next(v.split(';',1)[0] for k,v in response.getheaders()
                                   if k.lower()=='set-cookie' and v.startswith('dsh-auth-'))
            finally:
                conn.close()
            report['launches'].append(dict(role=phase+'-host', pid=self.proc.pid, backend='LocalCredentialProvider'))

        def command(self, action):
            self.proc.stdin.write((action+'\n').encode())
            self.proc.stdin.flush()
            return json.loads(line(self.rd,10))

        def prompts(self):
            return self.command('counts')['promptRequests']

        def close(self):
            assert self.command('quit') == {'stopping':True}
            assert self.proc.wait(15)==0

        def request(self, path, payload=None):
            # Window setup can outlast the Host's idle keep-alive. Give each
            # probe its own connection, never replay a request on disconnect.
            conn = HTTPConnection('127.0.0.1',self.port,timeout=12)
            try:
                conn.request('GET' if payload is None else 'POST',path,None if payload is None else json.dumps(payload),
                             {'Cookie':self.cookie,'Content-Type':'application/json'})
                resp = conn.getresponse()
                data = resp.read()
                assert resp.status==200 and not any(key.encode() in data for key in keys.values())
                return json.loads(data)
            finally:
                conn.close()

        def rpc(self, method, **args):
            assert method in ('workspace/create','session/create','session/rename','session/selectModel','session/list',
                              'session/events','settings/describe','credentials/describe')
            rid = str(uuid4())
            row = self.request('/api/'+method,dict(type='client-request',method=method,rpcId=rid,payload=dict(args=args)))
            assert row['rpcId']==rid and row['result']['ok']
            return row['result'].get('value')

        def events(self, sid):
            page = self.rpc('session/events',request=dict(address=dict(kind='session',sessionId=sid),maxMessages=128))
            assert not page['hasMore']
            return [r['event'] for r in page['records'] if r['type']=='event']

        def setup(self):
            state = self.request(ACCOUNTS)
            assert state['accounts']==[]
            for slot in keys:
                state = self.request(ACCOUNTS, dict(op='create', name='Lab '+slot, baseURL=servers[slot].url,
                    model=MODEL, secret=keys[slot], revision=state['revision'], defaultRevision=state['defaultRevision']))
                ids[slot], = [v['id'] for v in state['accounts'] if v['name']=='Lab '+slot]
            wid = self.rpc('workspace/create',request=dict(path=str(home/'project')))['workspace']['workspaceId']
            for name in ('B','A-peer','A'):
                sid = self.rpc('session/create',request=dict(workspaceId=wid,agentPreset='standard'))['sessionId']
                self.rpc('session/rename',request=dict(sessionId=sid,title='Revocation '+name))
                provider = ids[name[0]]
                selected = self.rpc('session/selectModel',request=dict(sessionId=sid,provider=provider,model=MODEL))['selected']
                assert selected['provider']==provider and selected['model']==MODEL
                sessions[name] = sid
                # The default may follow the acknowledged model selection asynchronously.
                until = time.monotonic()+6
                while self.request(ACCOUNTS)['activeId']!=provider:
                    assert time.monotonic()<until
                    time.sleep(.05)
            assert len(set(ids.values()))==2 and len(set(sessions.values()))==3

        def state(self, label, revoked):
            state = self.request(ACCOUNTS)
            assert state['activeId']==ids['A'] and len(state['accounts'])==2
            ns = {v['ns']:v['value'] for v in self.rpc('settings/describe')['namespaces']}
            assert ns['agent-default-model']['provider']==ids['A'] and ns['agent-default-model']['model']==MODEL
            refs = {}
            for slot, aid in ids.items():
                row, = [r for r in state['accounts'] if r['id']==aid]
                profile = ns['llm-pi-ai']['providers'][aid]
                assert row['name']==profile['displayName']=='Lab '+slot
                assert row['model']==profile['models'][0]['id']==MODEL
                assert row['baseURL']==profile['baseURL']==servers[slot].url
                assert row['configured'] == (slot=='B' or not revoked)
                refs[slot] = profile['apiKeyEnv']
            assert refs['A']!=refs['B']
            info = self.rpc('credentials/describe',refs=list(refs.values()))
            assert info[refs['A']]['configured']==(not revoked) and info[refs['B']]['configured']
            assert info[refs['B']]['source']=='file' and (revoked or info[refs['A']]['source']=='file')
            assert {s['sessionId'] for s in self.rpc('session/list',_request={})['items']}==set(sessions.values())
            report['state'][label] = dict(default='A', configured={k:info[v]['configured'] for k,v in refs.items()},
                                          distinctIds=True, routesPreserved=True, sessionsPreserved=True)
            return refs

    # Use IDs and roles for controls, never editable text or length. Only
    # non-editable account labels and the rendered conversation can supply names.
    workspace = 'QApplication.workspaceWindow.chatWorkspace.'
    nav = workspace+'chatNavigation.'
    composer = workspace+'chatWorkSurface.chatComposerCard.'
    dialog = 'QApplication.settingsDialog.'
    account = dialog+'settingsSection_model.QQuickControl.modelAccount'
    allowed = {
        (composer+'sendMessage','push button'):'send',
        (composer+'composerModel','combo box'):'model',
        (dialog+'settingsNavigation.settingsNavigation_model','list item'):'model-page',
        (account+'Revoke','push button'):'revoke',
        (account+'ConfirmRevoke','push button'):'confirm-revoke',
        (account+'CancelRevoke','push button'):'cancel-revoke',
    }
    names = {(account+'Default','label'), (account+'Status','status bar')}
    draft = re.compile(re.escape(composer)+r'ScrollView_QMLTYPE_[0-9]+\.chatInput')
    message = re.escape(workspace+'chatWorkSurface.')+r'ChatMessage_QMLTYPE_[0-9]+_QML_[0-9]+\.'
    prompt_label = re.compile(message+r'userBubble\.userMessageText')
    reply_label = re.compile(message+r'messageBody\.ChatMarkdownBody_QMLTYPE_[0-9]+')

    class Controls(_Accessibility):
        def nodes(self, pid, *, role=None, transcript=False):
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
                    if transcript and kind=='label' and (prompt_label.fullmatch(identity) or reply_label.fullmatch(identity)):
                        name = 'prompt' if prompt_label.fullmatch(identity) else 'response'
                    elif (identity,kind) in names:
                        name = str(call(prop,'Get',acc,'Name'))
                    if not name:
                        continue
                    states = sum(int(v) << (32*i) for i,v in enumerate(call(acc,'GetState')))
                    if not states & (1<<30):
                        continue
                    rect = tuple(int(n) for n in call('org.a11y.atspi.Component','GetExtents',self.dbus.UInt32(0)))
                    node = _Node(name,'',rect,states,frozenset())
                    if transcript and name in ('prompt','response') and node.visible:
                        node = _Node(name,str(call(prop,'Get',acc,'Name')),rect,states,frozenset())
                    result.append(node)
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
            stage(self.role+'-'+name)
            bounds = area(self.xid)
            for _ in range(18):
                n = self.find(lambda t:t==name, True)
                if contained(n,bounds):
                    physical_click(self.ui,n,self.xid)
                    report['steps'].append([self.role,name])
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

        def __init__(self, stack, host, index):
            self.host = host
            self.role = host.phase+'-qt-'+str(index)
            stage(self.role+'-launch')
            wd = root/self.role
            wd.mkdir(mode=0o700)
            _private_environment(wd)
            ui = _Desktop(app,app,wd,{},{},wd)
            ui.accessibility.close()
            ui.accessibility = Controls()
            stack.callback(ui.accessibility.close)
            ui.main = sp.Popen([app,'--chat'],env=dict(ui.env,GXDE_DSH_LAUNCH_URL=host.link),cwd=wd,
                               stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            stack.callback(retire,ui.main,self.role)
            xid = ui.window(ui.main.pid,'小埃同学',20+1190*index,35,1160,850)
            super().__init__(ui,xid)
            self.activate()
            ui.find('draft')
            assert Path('/proc',str(ui.main.pid),'exe').samefile(app)
            maps = Path('/proc',str(ui.main.pid),'maps').read_text()
            assert '/libQt6Core.so.6.8.2\n' in maps
            assert all(p+'\n' in maps for p in ('/mnt/sdk/lib/qt6/qml/QtQuick/Controls/Gxde/libgxde_style_plugin.so',
                                               '/mnt/sdk/lib/libgxde-bernese-qt6.so.0.1.1'))
            report['launches'].append(dict(role=self.role,pid=ui.main.pid,hostPid=host.proc.pid,window=int(xid),
                                           qt='6.8.2',gxtk7=True))

        def activate(self):
            assert self.xid==self.main and self.ui.main.poll() is None
            assert _run('xdotool','getwindowpid',self.main)==str(self.ui.main.pid)
            _run('xdotool','windowactivate','--sync',self.main)
            assert active_owned(self.ui,self.main)

        def selected(self, session):
            return any(n.name==session and n.states & (1<<23) for n in self.ui.nodes())

        def prepare(self, session, keep=False):
            self.activate()
            if not keep:
                self.press(session)
                self.ui.wait('selected session', lambda:self.selected(session))
            assert self.selected(session)
            self.find(lambda t:t=='model')
            marker = 'request-'+uuid4().hex
            self.fill('draft',marker)
            self.find(lambda t:t=='send',True)
            return marker

        def feedback(self, marker, answer, failure):
            bounds = area(self.main)
            def current_turn():
                assert active_owned(self.ui,self.main)
                nodes = [n for n in self.ui.accessibility.nodes(self.ui.main.pid,transcript=True)
                         if contained(n,bounds)]
                prompts = [n for n in nodes if n.name=='prompt' and n.text==marker]
                drafts = [n for n in nodes if n.name=='draft']
                if len(prompts)!=1 or len(drafts)!=1:
                    return None
                # A cold session can show the previous missing-credential error.
                # Match only the response below this turn, above the composer.
                _,y,_,height = prompts[0].rect
                replies = [n for n in nodes if n.name=='response' and y+height<=n.rect[1]
                           and n.rect[1]+n.rect[3]<=drafts[0].rect[1]]
                if len(replies)!=1:
                    return None
                body = replies[0].text
                if failure is None:
                    if body!=answer:
                        return None
                    shown = 'matching-answer'
                else:
                    if not body.startswith('模型处理失败（') or not ('MISSING_CREDENTIAL' in body or
                            'no credential for provider route' in body):
                        return None
                    assert not any(key in body for key in keys.values())
                    shown = '模型处理失败：缺少凭据'
                return dict(kind=shown, promptRect=prompts[0].rect, feedbackRect=replies[0].rect,
                            aboveComposer=True, sameTurn=True)
            return self.ui.wait('visible response to the submitted prompt',current_turn,10)

        def submit(self, session, marker, permitted, label):
            self.activate()
            assert self.selected(session)
            sid = sessions[session]
            other = {n:self.host.events(s) for n,s in sessions.items() if n!=session}
            old = self.host.events(sid)
            slot = session[0]
            answer = 'answer-'+uuid4().hex
            if permitted:
                servers[slot].expected = (marker,answer)
            before = counts()
            num = self.host.prompts()
            self.press('send')
            stage('submitted-'+label)
            def finished():
                batch = self.host.events(sid)[len(old):]
                end = [e['data']['reason'] for e in batch if e['type']=='turn/end']
                if not end:
                    return None
                assert len(end)==1
                return batch,end[0]
            batch, end = self.ui.wait('completed Qt prompt',finished,22)
            after = counts()
            delta = {k:{op:v-before[k][op] for op,v in values.items()} for k,values in after.items()}
            users = [e['data'] for e in batch if e['type']=='user/message' and e['data'].get('source',{}).get('rpcId')]
            replies = [e['data']['message'] for e in batch if e['type']=='assistant/message']
            reason = end.get('error',{})
            missing = ('MISSING_CREDENTIAL' in str(reason.get('code','')) or
                       'no credential for provider route' in reason.get('message',''))
            row = dict(window=self.role,session=session,hostPrompts=self.host.prompts()-num,
                       receivers=delta,completed=end['kind']=='completed',missingCredential=missing,
                       replies=len(replies),userBound=len(users)==1 and text(users[0]['content']).strip()==marker)
            report['turns'][label] = row
            stage('verifying-'+label)
            assert row['userBound'] and row['hostPrompts']==1
            assert all(self.host.events(sessions[n])==events for n,events in other.items())
            assert not any(e['type']=='llm/retry' for e in batch)
            if permitted:
                assert end['kind']=='completed' and len(replies)==1 and text(replies[0]['content'])==answer
                assert replies[0]['source']['provider']==ids[slot] and replies[0]['source']['model']==MODEL
                assert servers[slot].expected is None and delta[slot]['post']==1 and not delta[slot]['invalid']
                assert not delta[slot]['other'] and all(after[k]==before[k] for k in keys if k!=slot)
            else:
                assert end['kind']=='error' and missing and not replies and before==after
            assert self.selected(session)
            row['visible'] = self.feedback(marker,answer,None if permitted else reason)
            row['verified'] = True
            stage('verified-'+label)

        def revoke(self):
            self.activate()
            assert self.selected('A')
            self.key('ctrl+comma')
            self.wait_for_dialog('settings')
            parent = re.search(r'0x[0-9a-fA-F]+',_run('xprop','-id',self.xid,'WM_TRANSIENT_FOR'))
            assert parent and int(parent[0],16)==int(self.main)
            self.press('model-page')
            self.ui.find('新会话默认账号：Lab A')
            self.press('revoke')
            self.ui.find('cancel-revoke')
            self.press('confirm-revoke')
            self.ui.find('已撤销凭据，并从宿主重新读取确认。账号及路由已保留，默认选择、其他账号和已有会话未改动。')
            self.close_dialog()
            assert self.selected('A')
            report['confirmedByQt'] = True

        def close(self):
            self.activate()
            self.key('alt+F4')
            assert self.ui.main.wait(12)==0

    try:
        with ExitStack() as life:
            for slot in keys:
                server = servers[slot] = Receiver(slot)
                life.callback(server.server_close)
                threading.Thread(target=server.serve_forever,daemon=True).start()
                life.callback(server.shutdown)
            boot_display(life,root,isolated_socket_dir=True,screen_size=(2420,1060))
            with ExitStack() as warm:
                stage('warm-start')
                host = Host(warm,'warm')
                host.setup()
                for title,sid in sessions.items():
                    allowed[(nav+'sidebarSession-'+sid,'list item')] = title
                before = host.state('granted',False)
                first, peer = Desktop(warm,host,0), Desktop(warm,host,1)
                assert first.main!=peer.main and first.ui.main.pid!=peer.ui.main.pid
                first.submit('A',first.prepare('A'),True,'granted-first')
                peer.submit('A-peer',peer.prepare('A-peer'),True,'granted-peer')
                pending = peer.prepare('A-peer',keep=True)
                report['pendingDraftBeforeRevoke'] = True
                granted = counts()
                first.revoke()
                stage('revoked-readback')
                revoked = host.state('revoked',True)
                assert before['A']!=revoked['A'] and before['B']==revoked['B']
                assert counts()==granted
                # No reconnect, reselect, refresh, or retyping on the already open peer.
                peer.submit('A-peer',pending,False,'queued-peer')
                first.submit('A',first.prepare('A',keep=True),False,'same-session')
                assert granted==counts()
                peer.submit('B',peer.prepare('B'),True,'neighbor-warm')
                assert host.state('after-neighbor',True)==revoked
                history = {name:host.events(sid) for name,sid in sessions.items()}
                assert host.prompts()==5
                peer.close()
                first.close()
                host.close()
            report['warmCounts'] = counts()
            with ExitStack() as cold:
                stage('cold-start')
                host = Host(cold,'cold')
                assert host.state('reopened',True)==revoked
                assert all(host.events(sessions[n])==v for n,v in history.items())
                report['historyRestored'] = True
                first, peer = Desktop(cold,host,0), Desktop(cold,host,1)
                assert counts()==report['warmCounts'] and host.prompts()==0
                peer.submit('A-peer',peer.prepare('A-peer'),False,'peer-cold')
                first.submit('A',first.prepare('A'),False,'first-cold')
                assert counts()==report['warmCounts']
                first.submit('B',first.prepare('B'),True,'neighbor-cold')
                assert host.state('after-cold-requests',True)==revoked and host.prompts()==3
                peer.close()
                first.close()
                host.close()
            report['finalCounts'] = counts()
            assert all(v['post']==2 and not v['invalid'] and not v['other'] for v in counts().values())
        assert len(report['returns'])==6 and len({r['pid'] for r in report['returns']})==6
        assert all(r['exit']==0 and not r['cleanup'] for r in report['returns'])
        report['passed'] = True
        stage('complete')
    except Exception as error:
        report['failure'] = dict(type=type(error).__name__,sites=[[Path(f.filename).name,f.lineno]
                                 for f in traceback.extract_tb(error.__traceback__)[-7:]])
        report['finalCounts'] = counts()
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
          'exec dbus-run-session -- python3 -B /mnt/tests/credential_separation/two_windows.py --inside']
    return sp.run(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=240).returncode


if __name__=='__main__':
    sys.exit(main())
