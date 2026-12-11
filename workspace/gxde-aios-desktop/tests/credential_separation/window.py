#!/usr/bin/env python3
"""Installed F080: real Qt export/revoke/send, native DSH, disposable private loopback and cold restart."""
import argparse
from contextlib import ExitStack
from hashlib import file_digest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess as sp
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4


class CheckFailed(Exception):
    pass


def check(value, field):
    if not value:
        raise CheckFailed(field)


def text(parts):
    return parts if isinstance(parts, str) else '\n'.join(p['text'] for p in parts if p.get('type') == 'text')


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Desktop, _run, _private_environment
    from attachments.verify import boot_display, line, stop
    from context_window.window import Window
    from panel_reading.window import active_owned
    from settings_keyboard_x11 import SettingsAccessibility

    check(all(os.readlink('/proc/self/ns/'+k) != os.environ['OUTER_'+k.upper()] for k in ('net','mnt','pid')) and
          {n for _,n in socket.if_nameindex()} == {'lo'} and not any(os.environ.get(k) for k in
          ('DISPLAY','WAYLAND_DISPLAY','SSH_AUTH_SOCK','OPENAI_API_KEY','DEEPSEEK_API_KEY')), 'isolatedProcess')
    root = Path('/tmp/credential-qa'); root.mkdir(mode=0o700)
    for sub in ('host','import'): (root/sub).mkdir(mode=0o700)
    dest = root/'routes.json'; app = Path('/mnt/app'); receipt = Path('/mnt/out/result.json')
    report = {'passed':False, 'isolatedServer':True, 'osCredentialServiceExercised':False,
              'fileCredentialProviderExercised':False, 'wholeRowScored':False, 'checks':{}, 'requests':{}, 'exits':{}}
    def save():
        receipt.write_text(json.dumps(report, indent=2, sort_keys=True)+'\n', encoding='utf-8')
    def verified(field, ok):
        check(ok, field); report['checks'][field]=True; save()
    def generate(): return secrets.token_hex(24)
    keys = [generate(),generate()]; ambient=generate(); names=['Account A','Account B']; titles=['Account chat A','Account chat B']
    target_key=generate();check(len({*keys,ambient,target_key})==4,'distinctSyntheticCredentials')
    model='same-model'; urls=[]; aids=[]; sids=[]; original_refs=[]; servers=[]

    class Receiver(ThreadingHTTPServer):
        daemon_threads=True

        def __init__(self, owner):
            self.key=keys[owner]; self.counts=[0,0,0,0]; self.expected=None; self.reply=None
            super().__init__(('127.0.0.1',0), Handler)

        def get_request(self):
            pair=super().get_request(); self.counts[0]+=1; return pair

        def handle_error(self, request, client_address):
            self.counts[3]+=1

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def serve(self, method):
            s=self.server; s.counts[1 if method=='POST' else 2]+=1
            try:
                check(not self.headers.get('Cookie') and self.headers.get('Authorization')=='Bearer '+s.key, 'receiverAuth')
                if method=='GET':
                    check(self.path=='/v1/models','receiverListingPath')
                    payload=json.dumps({'data':[{'id':model}]}).encode(); mime='application/json'
                else:
                    check(self.path=='/v1/chat/completions','receiverModelPath')
                    length=int(self.headers['Content-Length']); check(0<length<=1024*1024,'requestBound')
                    raw=self.rfile.read(length); check(not any(k.encode() in raw for k in (*keys,ambient,target_key)),'noKeyInModelBody')
                    data=json.loads(raw); user=[text(m['content']) for m in data['messages'] if m['role']=='user']
                    check(data['model']==model and data['stream'] is True and s.expected is not None and
                          any(s.expected in m.splitlines() for m in user),'receiverRequestMatches')
                    def frame(delta, finish, usage=None):
                        value={'id':'receipt','object':'chat.completion.chunk','created':1700000000,'model':model,
                               'choices':[{'index':0,'delta':delta,'finish_reason':finish}]}
                        if usage: value['usage']=usage
                        return 'data: '+json.dumps(value)+'\n\n'
                    payload=(frame({'role':'assistant','content':s.reply},None)+frame({},'stop',{
                        'prompt_tokens':8,'completion_tokens':2,'total_tokens':10})+'data: [DONE]\n\n').encode()
                    mime='text/event-stream'; s.expected=None
                self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(payload)))
                self.end_headers();self.wfile.write(payload)
            except Exception:
                s.counts[3]+=1;self.send_error(400)

        def do_GET(self): self.serve('GET')
        def do_POST(self): self.serve('POST')

    class Host:
        def __init__(self, stack, phase):
            self.phase=phase; hp=root/('import' if phase=='import' else 'host')
            rd,wr=os.pipe();self.rd=rd;stack.callback(os.close,rd)
            env={k:v for k,v in os.environ.items() if k not in ('DISPLAY','XAUTHORITY','AT_SPI_BUS_ADDRESS','DBUS_SESSION_BUS_ADDRESS')}
            env.update(HOME=str(hp),USERPROFILE=str(hp),DSH_HOME=str(hp/'dsh'),DSH_AGENTS_HOME=str(hp/'agents'),F080_PIPE_FD=str(wr))
            if phase in ('warm','cold'): env[original_refs[0]]=ambient
            try:
                self.proc=sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/credential_separation/host.mjs',phase],
                                   cwd=hp,env=env,pass_fds=(wr,),stdin=sp.PIPE,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            finally: os.close(wr)
            stack.callback(stop,self.proc)
            ready=json.loads(line(rd,35)); self.link=ready['link']; self.file_backend=ready['fileProvider']
            u=urlsplit(self.link);check(u.scheme=='http' and u.hostname=='127.0.0.1' and u.port and u.query,'hostOrigin')
            self.conn=HTTPConnection(u.hostname,u.port,timeout=10);stack.callback(self.conn.close)
            self.conn.request('GET',u.path+'?'+u.query);r=self.conn.getresponse()
            check(r.status in (302,303),'ownerLogin');self.cookie=next(v.split(';',1)[0] for k,v in r.getheaders() if k.lower()=='set-cookie' and v.startswith('dsh-auth-'));r.read()

        def command(self, op):
            self.proc.stdin.write((op+'\n').encode());self.proc.stdin.flush();return json.loads(line(self.rd,10))

        def stop(self):
            check(self.command('quit')=={'stopping':True},'hostShutdownAck');report['exits'][self.phase+'Host']=self.proc.wait(15)
            check(self.proc.returncode==0,'hostExit');save()

        def request(self, path, body=None):
            self.conn.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),
                              {'Cookie':self.cookie,'Content-Type':'application/json'});resp=self.conn.getresponse();data=resp.read(4*1024*1024+1)
            check(len(data)<=4*1024*1024,'boundedHostResponse');return resp.status,json.loads(data)

        def rpc_frame(self, method, args):
            rid=str(uuid4());code,row=self.request('/api/'+method,{'type':'client-request','method':method,'rpcId':rid,'payload':{'args':args}})
            check(code==200 and row['rpcId']==rid,'rpcIdentity');return row['result']

        def rpc(self, method, args=None):
            row=self.rpc_frame(method,args or {});check(row['ok'],'nativeRpcSucceeded');return row.get('value')

        def accounts(self):
            code,row=self.request('/api/gxde/accounts');check(code==200,'accountsReadable');return row

        def mutate(self, op, **fields):
            current=self.accounts();code,row=self.request('/api/gxde/accounts',{'op':op,**fields,
                'revision':current['revision'],'defaultRevision':current['defaultRevision']})
            if code!=200:
                category=row.get('error',{}).get('code')
                permitted={'conflict','partial-failure','invalid-request','unavailable','not-found','mutation-failed','forbidden'}
                field=category if category in permitted else 'other'
                raise CheckFailed('setup.'+op+'.'+field)
            return row

        def sections(self): return {row['ns']:row for row in self.rpc('settings/describe')['namespaces']}

        def describe(self, refs): return self.rpc('credentials/describe',{'refs':refs})

        def events(self, sid):
            page=self.rpc('session/events',{'request':{'address':{'kind':'session','sessionId':sid},'maxMessages':128}})
            check(not page['hasMore'],'allSessionEvents');return [r['event'] for r in page['records'] if r['type']=='event']

    class PublicText(SettingsAccessibility):
        def _call(self,bus,path,interface,method,*args):
            if interface=='org.a11y.atspi.Text' and method=='GetText':
                name=super()._call(bus,path,'org.freedesktop.DBus.Properties','Get','org.a11y.atspi.Accessible','Name')
                if name!='消息草稿': return ''
            return super()._call(bus,path,interface,method,*args)

    class Qt(Window):
        def __init__(self,stack,host,session_ids):
            self.session_ids=session_ids
            work=root/('qt-'+host.phase);work.mkdir(mode=0o700);ui=_Desktop(app,app,work,{}, {},work)
            ui.accessibility.close();ui.accessibility=PublicText();stack.callback(ui.accessibility.close)
            common=root/('qt-import' if host.phase=='import' else 'qt-warm')/'desktop-home'
            ui.env.update(HOME=str(common),XDG_CONFIG_HOME=str(common/'config'),XDG_DATA_HOME=str(common/'data'),XDG_CACHE_HOME=str(common/'cache'))
            ui.main=sp.Popen([app,'--chat'],env=dict(ui.env,GXDE_DSH_LAUNCH_URL=host.link),cwd=work,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            stack.callback(stop,ui.main);xid=ui.window(ui.main.pid,'小埃同学',12,35,1180,780)
            check(Path('/proc',str(ui.main.pid),'exe').samefile(app),'installedQtExecutable');_run('xdotool','windowactivate','--sync',xid)
            super().__init__(ui,xid);self.host=host

        def node(self,name,role=None):
            matches=[n for n in self.ui.accessibility.nodes(self.ui.main.pid,role=role) if n.name==name and n.states & (1<<30)]
            rows=[n for n in matches if n.visible] or matches
            check(len(rows)<=1,'uniqueAccessibleControl');return rows[0] if rows else None

        def press(self,name):
            self.ui.wait('action enabled',lambda:(n:=self.node(name,'push button')) and n.enabled)
            self.click(name,'push button')

        def page(self):
            self.key('ctrl+comma');self.wait_for_dialog('native settings');self.ui.accessibility.title='工作台设置'
            self.click('模型请求','list item');self.ui.find('模型账号');self.ui.find('新会话默认账号：'+names[0]);self.ui.find('导出账号配置',action=True)

        def leave(self):
            self.close_dialog();self.ui.accessibility.title=None

        def export(self, cancel=False):
            self.press('导出账号配置')
            def chooser():
                active=_run('xdotool','getactivewindow')
                return active if active!=self.xid and active_owned(self.ui,active) and '导出账号配置' in _run('xdotool','getwindowname',active) else None
            self.ui.wait('owned save picker',chooser)
            if cancel: self.ui.key('Escape')
            else:
                self.ui.key('ctrl+l');self.ui.key('ctrl+a');self.type(str(dest));self.ui.key('Return')
            self.ui.wait('picker returned to settings',lambda:active_owned(self.ui,self.xid))
            if not cancel: self.ui.wait('export reached disk',lambda:dest.is_file() and dest.stat().st_size>0)

        @staticmethod
        def type(value):
            sp.run(['xdotool','type','--clearmodifiers','--delay','1','--file','-'],input=value.encode(),stdout=sp.DEVNULL,stderr=sp.DEVNULL,check=True)

        def send(self,who,expected,stage):
            h=self.host; srv=servers[who];sid=self.session_ids[who];self.sidebar(titles[who]);self.ui.click('消息草稿',action=False)
            self.ui.wait('composer focus',lambda:self.ui.find('消息草稿').states & (1<<12));self.key('ctrl+a');self.key('BackSpace')
            marker=generate();srv.expected=marker;srv.reply=generate();self.type(marker)
            self.ui.wait('draft accepted input',lambda:self.ui.find('消息草稿').text==marker)
            before=[s.counts.copy() for s in servers];num=h.command('counts')['promptRequests'];ev0=h.events(sid)
            self.press('发送');self.ui.wait('Qt submitted one prompt',lambda:h.command('counts')['promptRequests']==num+1)
            def terminal():
                events=h.events(sid)[len(ev0):];end=next((e['data']['reason'] for e in events if e['type']=='turn/end'),None)
                return (events,end) if end else None
            ev,end=self.ui.wait('native turn outcome',terminal,23)
            answers=[e['data']['message'] for e in ev if e['type']=='assistant/message'];msgs=[e for e in ev if e['type']=='user/message']
            check(any(text(e['data']['content'])==marker for e in msgs),'newUserTurnBound');after=[s.counts.copy() for s in servers]
            outcome={'qtPromptRequests':1,'receiverARequests':after[0][1]-before[0][1],'receiverBRequests':after[1][1]-before[1][1]}
            if expected:
                check(end['kind']=='completed' and len(answers)==1 and answers[0]['source']['provider']==aids[who] and
                      text(answers[0]['content'])==srv.reply and srv.expected is None,'responseActuallyDelivered')
                check(after[1-who]==before[1-who] and after[who][1]==before[who][1]+1 and after[who][2:]==before[who][2:],'oneMatchingReceiver')
            else:
                reason=end.get('error',{});missing=reason.get('code')=='MISSING_CREDENTIAL' or ('MISSING_CREDENTIAL' in str(reason.get('code','')) or 'no credential for provider route' in reason.get('message',''))
                check(end['kind']=='error' and missing and not answers and after==before,'credentialRejectedBeforeEgress')
                outcome.update(missingCredential=True, zeroNewTCPConnections=True, noModelAnswer=True)
            report['requests'][stage]=outcome;save()

        def stop(self):
            self.key('alt+F4');report['exits'][self.host.phase+'Qt']=self.ui.main.wait(12)
            check(self.ui.main.returncode==0,'qtExit');save()

    def stable_routes(h):
        sections=h.sections();routes=sections['llm-pi-ai']['value']['providers'];default=sections['agent-default-model']['value'];
        check(default['provider']==aids[0] and default['model']==model,'defaultAccountPreserved')
        for i,aid in enumerate(aids):
            v=routes[aid];check(v['api']=='openai-completions' and v['baseURL']==urls[i] and v['displayName']==names[i]
                                and v['models'][0]['id']==model,'accountMetadataPreserved')
        return [routes[aid]['apiKeyEnv'] for aid in aids]

    def deny_listing(h, i):
        counts=[s.counts.copy() for s in servers]; frame=h.rpc_frame('llm/discoverModels',{'settingsNs':'llm-pi-ai','request':{'provider':aids[i]}})
        err=frame.get('error',{});why=json.dumps(err)
        check(not frame['ok'] and ('MISSING_CREDENTIAL' in why or 'no credential for provider route' in why)
              and [s.counts for s in servers]==counts,'discoveryRejectedBeforeEgress')

    def no_shadowed_key(h):
        refs=stable_routes(h);check(refs[0]!=original_refs[0] and refs[1]==original_refs[1],'revokedRefDetached')
        info=h.describe([original_refs[0],*refs]);check(info[original_refs[0]].get('source')=='env' and not info[refs[0]]['configured']
            and info[refs[1]]['configured'] and info[refs[1]].get('source')=='file','fallbackCannotReactivateRoute')
        accounts=h.accounts(); statuses={r['id']:r['configured'] for r in accounts['accounts']}
        check(statuses=={aids[0]:False,aids[1]:True} and accounts['activeId']==aids[0],'accountsNotDeletedOrSwitched')
        stored=(root/'host/dsh/.credentials.yaml').read_bytes()
        check(keys[0].encode() not in stored and keys[1].encode() in stored and ambient.encode() not in stored,'onlyBRemainsInManagedStore')
        return refs

    try:
        with ExitStack() as life:
            for i in range(2):
                server=Receiver(i);servers.append(server);urls.append('http://127.0.0.1:'+str(server.server_port)+'/v1')
                life.callback(server.server_close);threading.Thread(target=server.serve_forever,daemon=True).start();life.callback(server.shutdown)
            with ExitStack() as s:
                h=Host(s,'seed');check(h.accounts()['accounts']==[],'disposableProfileEmpty')
                for i in range(2):
                    data=h.mutate('create',name=names[i],baseURL=urls[i],model=model,secret=keys[i]);aids.append(next(r['id'] for r in data['accounts'] if r['name']==names[i]))
                wid=h.rpc('workspace/create',{'request':{'path':str(root/'host/project')}})['workspace']['workspaceId']
                for i in (1,0):
                    sid=h.rpc('session/create',{'request':{'workspaceId':wid,'agentPreset':'standard'}})['sessionId']
                    h.rpc('session/rename',{'request':{'sessionId':sid,'title':titles[i]}})
                    h.rpc('session/selectModel',{'request':{'sessionId':sid,'provider':aids[i],'model':model}});sids.insert(0,sid)
                    # selectModel acknowledges the session before its background default save finishes.
                    deadline=time.monotonic()+6
                    while h.accounts()['activeId']!=aids[i]:
                        check(time.monotonic()<deadline,'nativeDefaultPersistedAfterSelection')
                        time.sleep(.05)
                original_refs.extend(stable_routes(h));info=h.describe(original_refs)
                check(len(set(aids))==len(set(sids))==len(set(original_refs))==2,'distinctOwners')
                store=root/'host/dsh/.credentials.yaml';configured=(root/'host/dsh/profiles/web/cordis.patch.yml').read_bytes()
                check(h.file_backend and stat.S_IMODE(store.stat().st_mode)==0o600 and not store.is_symlink() and
                      all(info[r].get('source')=='file' and info[r]['writable'] for r in original_refs) and
                      all(k.encode() in store.read_bytes() and k.encode() not in configured for k in keys),'fileProviderAndConfigSeparation')
                report['fileCredentialProviderExercised']=True;save()
                guard=h.accounts()
                h.mutate('edit',id=aids[0],name=keys[1],baseURL=urls[0],model=model)
                stale,err=h.request('/api/gxde/accounts',{'op':'revoke','id':aids[0],'revision':guard['revision'],'defaultRevision':guard['defaultRevision']})
                verified('staleRevokeRejectedBothKeysIntact',stale==409 and err=={'error':{'code':'conflict'}} and all(x['configured'] for x in h.describe(original_refs).values()))
                unsafe=h.accounts();code,err=h.request('/api/gxde/accounts',{'op':'export','revision':unsafe['revision'],'defaultRevision':unsafe['defaultRevision']})
                verified('exportRefusesCredentialInMetadata',code==409 and err=={'error':{'code':'conflict'}} and h.accounts()==unsafe)
                h.mutate('edit',id=aids[0],name=names[0],baseURL=urls[0],model=model)
                # Remove no rows or credentials: both accounts must work in the same subsequently opened Qt process.
                h.stop()
            boot_display(life,root,isolated_socket_dir=True,screen_size=(1800,1200));_private_environment(root)
            with ExitStack() as s:
                warm=Host(s,'warm');q=Qt(s,warm,sids);old_qt=q.ui.main.pid;old_host=warm.proc.pid
                q.send(0,True,'beforeRevokeA');q.send(1,True,'beforeRevokeB');q.page()
                snap=warm.accounts();q.export(cancel=True);verified('cancelExportNoFileOrAccountWrite',not dest.exists() and warm.accounts()==snap)
                q.ui.find('已取消导出，未写入文件。')
                q.export();raw=dest.read_bytes();patch=json.loads(raw)
                check(all(k.encode() not in raw for k in (*keys,ambient)),'noCredentialBytesInExport');check(len(patch)==2,'defaultAndAccountsExported')
                q.ui.find('账号配置已导出。文件不含密钥；导入后需在目标宿主配置凭据。')
                routes=patch[0]['config']['providers'];check(set(routes)==set(aids),'allAccountRoutesExported')
                for i,aid in enumerate(aids):
                    check(routes[aid]=={'api':'openai-completions','apiKeyEnv':original_refs[i],'displayName':names[i],'baseURL':urls[i],'models':[{'id':model}]},'exactUsableRouteFields')
                check(patch==[{'id':'llm-pi-ai','config':{'providers':routes}}, {'id':'agent-default-model','config':{'provider':aids[0],'model':model}}], 'nativePatchShape')
                report['exportedFields']={'patch':['id','config'],'route':sorted(routes[aids[0]]),'model':['id'],'default':['provider','model']}
                verified('exportExcludesBothCredentials',warm.accounts()==snap)
                q.press('撤销凭据');q.press('取消');verified('cancelRevokeNoWrite',warm.accounts()==snap and all(v['configured'] for v in warm.describe(original_refs).values()))
                q.press('撤销凭据');q.press('确认撤销');q.ui.wait('credential change and separate readback',lambda:any(not r['configured'] and r['id']==aids[0] for r in warm.accounts()['accounts']))
                q.ui.wait('Qt shows unconfigured account',lambda:any('凭据：未配置' in n.name for n in q.ui.nodes()));newrefs=no_shadowed_key(warm)
                q.ui.find('已撤销凭据，并从宿主重新读取确认。账号及路由已保留，默认选择、其他账号和已有会话未改动。')
                verified('accountAndDefaultSurviveRevoke',True);q.leave();q.send(0,False,'immediatelyAfterRevokeA');q.send(1,True,'afterRevokeB');deny_listing(warm,0)
                verified('sameOpenQtAndHostForRevokeAndRequests',q.ui.main.pid==old_qt and warm.proc.pid==old_host);history=[warm.events(sid) for sid in sids]
                q.stop();warm.stop()
            with ExitStack() as s:
                cold=Host(s,'cold');qc=Qt(s,cold,sids);check(old_qt!=qc.ui.main.pid and old_host!=cold.proc.pid,'coldProcessesDistinct')
                verified('coldPreservesAccountsReferencesAndSessions',no_shadowed_key(cold)==newrefs and [cold.events(sid) for sid in sids]==history)
                qc.page();qc.ui.wait('cold credential status',lambda:any('凭据：未配置' in n.name for n in qc.ui.nodes()));qc.leave()
                qc.send(0,False,'coldA');qc.send(1,True,'coldB');deny_listing(cold,0);qc.stop();cold.stop()
            def source_profile():
                digests=[]
                for path in ('host/dsh/.credentials.yaml','host/dsh/profiles/web/cordis.patch.yml'):
                    with (root/path).open('rb') as f: digests.append(file_digest(f,'sha256').digest())
                return digests
            before_import=source_profile()
            with ExitStack() as s:
                imported=Host(s,'import')
                check(stable_routes(imported)==original_refs and all(not x['configured'] for x in imported.describe(original_refs).values()),'importPreservesRoutesNotCredentials')
                wid=imported.rpc('workspace/create',{'request':{'path':str(root/'import/project')}})['workspace']['workspaceId']
                dest_sids=[]
                for title in titles:
                    sid=imported.rpc('session/create',{'request':{'workspaceId':wid,'agentPreset':'standard'}})['sessionId']
                    imported.rpc('session/rename',{'request':{'sessionId':sid,'title':title}});dest_sids.append(sid)
                dest_qt=Qt(s,imported,dest_sids)
                dest_qt.send(0,False,'importBeforeProvisionA');deny_listing(imported,1)
                # The receiving service must observe the destination credential, not the valid source one.
                servers[1].key=target_key
                imported.rpc('credentials/set',{'ref':original_refs[1],'value':target_key})
                info=imported.describe(original_refs)
                verified('onlyDestinationBConfigured',not info[original_refs[0]]['configured'] and info[original_refs[1]].get('source')=='file')
                dest_qt.send(0,False,'importOnlyBConfiguredA')
                b0=servers[1].counts.copy();listing=imported.rpc('llm/discoverModels',{'settingsNs':'llm-pi-ai','request':{'provider':aids[1]}})
                verified('cleanHostLoadsExportNeedsOwnCredential',any(row['id']==model for row in listing) and servers[1].counts[2]==b0[2]+1 and servers[1].counts[3]==0)
                selected=imported.rpc('session/selectModel',{'request':{'sessionId':dest_sids[1],'provider':aids[1],'model':model}})['selected']
                check(selected['provider']==aids[1] and selected['model']==model,'importBSelection')
                dest_qt.send(1,True,'importOwnCredentialB');dest_qt.stop();imported.stop()
            verified('targetProvisionLeavesSourceUntouched',source_profile()==before_import)
            verified('noUnattributedReceiverTraffic',all(s.counts[3]==0 for s in servers) and [s.counts[1] for s in servers]==[1,4] and [s.counts[2] for s in servers]==[0,1])
            report['passed']=True;save()
    except Exception as e:
        # Never serialize assertion locals, private route IDs, endpoint URLs, receiver data or host errors.
        field=str(e) if isinstance(e,CheckFailed) else 'witnessCompleted'
        report['checks'][field]=False
        if not isinstance(e,CheckFailed): report['checks']['callSite'+str(e.__traceback__.tb_lineno)]=False
        save();raise SystemExit(1) from None


def main():
    if sys.argv[1:]==['--inside']:return inside()
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('app','sdk','runtime','rootfs','output'):p.add_argument('--'+k,type=Path,required=True)
    a=p.parse_args();os.umask(0o077);a.output.mkdir(parents=True,exist_ok=False)
    args=['bwrap','--unshare-all','--new-session','--die-with-parent','--cap-drop','ALL','--clearenv','--ro-bind',a.rootfs.resolve(strict=True),'/',
          '--dev','/dev','--proc','/proc','--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt',
          '--ro-bind',a.sdk.resolve(strict=True),'/mnt/sdk','--ro-bind',a.runtime.resolve(strict=True),'/mnt/runtime','--ro-bind',a.app.resolve(strict=True),'/mnt/app',
          '--ro-bind',Path(__file__).resolve().parents[1],'/mnt/tests','--bind',a.output.resolve(),'/mnt/out','--chdir','/tmp']
    env={'HOME':'/tmp/home','XDG_RUNTIME_DIR':'/tmp/run','PATH':'/usr/bin:/bin','LD_LIBRARY_PATH':'/mnt/sdk/lib','QML_IMPORT_PATH':'/mnt/sdk/lib/qt6/qml',
         'QT_QUICK_BACKEND':'software','QT_QPA_PLATFORM':'xcb','QT_ACCESSIBILITY':'1','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1','DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus',
         'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true',**{'OUTER_'+k.upper():os.readlink('/proc/self/ns/'+k) for k in ('net','mnt','pid')}}
    for k,v in env.items():args+=['--setenv',k,v]
    args+=['--','/bin/sh','-ec','umask 077; mkdir -p /tmp/home /tmp/run /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; '
           'localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; export LOCPATH=/tmp/locales LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8; '
           'exec dbus-run-session -- python3 -B /mnt/tests/credential_separation/window.py --inside']
    result=sp.run(args,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=175)
    print(json.dumps({'driverExit':result.returncode,'passed':result.returncode==0}));return result.returncode


if __name__=='__main__':sys.exit(main())
