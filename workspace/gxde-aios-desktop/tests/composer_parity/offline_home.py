#!/usr/bin/env python3
"""One installed --chat, one loopback Host, one seeded session; no prompts are needed."""
import json
import os
import re
import sys
import time

from seat import APP, OUTPUT, STATE, Child, Journey, error_record, process, require, save, wait_for
from PIL import ImageGrab

NOTICE = '连接主机后发送。'
ENTRY = '输入消息，或拖入文件'
FIRST = 'Offline draft  A/19'
EDITED = FIRST + '\n' + 'Retained local line  B/27'
EDITABLE, SELECTED = 1 << 7, 1 << 23


class OfflineHome(Journey):
    def start_primary(self):
        require(not os.environ.get('GXDE_DSH_LAUNCH_URL'), 'Must start without a launch link')
        self.primary = Child('offline-installed-chat', [APP, '--chat'], self.report, cwd=STATE / 'work')
        self.ui.pid = self.primary.pid
        self.primary_identity = process(self.primary.pid)
        require(self.primary_identity['exe'] == str(APP), 'Not the installed candidate')
        self.xid = self.owned_window('小埃同学')
        self.ui.title = self.commands.text('xdotool','getwindowname',self.xid)
        self.commands.run('xdotool','windowmove',self.xid,40,40,'windowsize','--sync',self.xid,900,620,
                          'windowactivate','--sync',self.xid)
        self.ui.find('消息草稿'); self.report['desktop'] = dict(pid=self.primary.pid,xid=self.xid)

    def windows(self, title):
        cmd = self.commands.run('xdotool','search','--all','--onlyvisible','--pid',self.primary.pid,
                                '--name','^'+re.escape(title)+r'($| [—–-] )',allowed=(0,1))
        return [int(x) for x in cmd.stdout.split()]

    def owned_window(self, title):
        def seen():
            found = self.windows(title)
            require(len(found) <= 1, 'Duplicate installed window: '+title)
            return found[0] if found else None
        return wait_for(title,seen)

    def settings(self):
        self.commands.run('xdotool','windowactivate','--sync',self.xid)
        self.ui.key('ctrl+comma')
        xid = self.owned_window('工作台设置')
        self.commands.run('xdotool','windowactivate','--sync',xid)
        transient=self.commands.text('xprop','-id',xid,'WM_TRANSIENT_FOR')
        parent=re.search(r'window id # (0x[0-9a-fA-F]+)',transient)
        require(parent and int(parent[1],16)==self.xid,'Settings opened for another workbench')
        self.ui.find('添加聊天宿主')
        return xid

    def close_settings(self):
        self.ui.key('Escape')
        wait_for('settings closed',lambda:not self.windows('工作台设置'))
        self.commands.run('xdotool','windowactivate','--sync',self.xid)

    def login(self):
        self.settings()
        heading=self.ui.find('启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。'); login=self.ui.find('连接')
        def editable():
            fields = [n for n in self.ui.nodes() if n.visible and n.enabled and n.states & EDITABLE
                      and n.name in ('','DSH 启动链接') and n.rect[1]>=heading.rect[1]+heading.rect[3]
                      and n.rect[1]+n.rect[3]<=login.rect[1]]
            require(len(fields)<=1,'Ambiguous private connection input')
            return fields[0] if fields else None
        field=wait_for('owned protected launch input',editable)
        x,y,w,h=field.rect;self.commands.run('xdotool','mousemove',x+w//2,y+h//2,'click',1)
        self.ui.key('ctrl+a'); self.commands.run('xdotool','type','--clearmodifiers','--delay',1,'--file','-',
                                                  data=self.host.url.encode())  # Never put a link in argv or receipts.
        self.ui.key('Return');self.ui.find('断开',action=True);self.close_settings()
        wait_for('connected workbench',lambda: not any(n.name==NOTICE for n in self.ui.nodes()))
        row=self.ui.find('打开会话：'+self.session_title,action=True)
        if not row.states & SELECTED: self.ui.click(row.name)
        wait_for('selected original session',lambda:self.ui.find(row.name).states & SELECTED)
        self.ui.exact(self.expected_draft)

    def logout(self):
        self.settings();self.ui.click('断开');wait_for('session logged out',lambda:not self.ui.find('断开').enabled)
        self.close_settings();self.ui.find('连接 DSH',action=True)

    def stage_draft(self, label, draft, *, offline, empty_home=False):
        self.phase=label
        self.ui.exact(draft)
        native=self.native.state(self.primary.pid,self.xid,self.ui.title)
        require(native['ownerPid']==self.primary.pid and native['mapState']=='IsViewable'
                and native['rect'][2:]==[900,620], 'Different, hidden or resized installed window')
        nodes=self.ui.nodes(); field=self.ui.find('消息草稿'); send=self.ui.find('发送')
        hints=self.ui.accessibility.descriptions(self.primary.pid,{'消息草稿','发送'})
        field_desc=[n['description'] for n in hints if n['name']=='消息草稿']
        require(len(field_desc)==1 and field.enabled and field.states & EDITABLE,'Draft is not editable')
        notices=[n for n in nodes if NOTICE in (n.name,n.text)]  # count nodes, not normalized strings
        require(len(notices)==int(offline),'Wrong whole-window connection notice count')
        require(not any(NOTICE in n['description'] for n in hints), 'Duplicate accessible notice in the composer')
        require(send.enabled == (not offline and bool(draft.strip())), 'Incorrect send availability')
        if offline:
            require(field_desc==[ENTRY] and not any(n.name=='正在同步会话，请稍候再发送。' for n in nodes),
                    'Offline editor advertises sending or repeats availability')
            require(notices[0].rect[1]+notices[0].rect[3]<=field.rect[1], 'Notice is inside the composer')
            self.ui.find('连接 DSH',action=True)
        if empty_home: require(any(n.name=='有什么可以帮你？' for n in nodes),'Expected real home hero')
        selected=[]
        if not offline:
            row=self.ui.find('打开会话：'+self.session_title);bindings=self.ui.accessibility.descriptions(self.primary.pid,{row.name})
            require(row.states & SELECTED and len(bindings)==1 and self.session_id in bindings[0]['description'].split(' · '),
                    'Wrong displayed session after login')
            selected=bindings
        host=self.host.observe();require(host['identity']==self.host.ready['identity'] and not host['problems'],'Host identity changed')
        require(all(v==0 for v in host['counts'].values()),'Draft or reconnect sent a prompt, created a session or started a turn')
        if self.session_id:
            require(host['sessions']==self.original,'Original session or native history changed')
        else: require(not host['sessions'],'Unexpected preexisting session')
        x,y,w,h=native['rect'];path=OUTPUT/(label+'.png')
        with ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']) as image: image.save(path)
        rec=dict(stage=label,window=native['rect'],pid=self.primary.pid,xid=self.xid,draft=draft,
                 editorRect=field.rect,editorDescription=field_desc[0],editable=True,sendEnabled=send.enabled,
                 connectionNoticeCount=len(notices),connectionNoticeRects=[n.rect for n in notices],
                 sessionBindings=selected,sessionId=self.session_id,screen=path.name,counts=host['counts'])
        save(label+'.ui.json',rec);save(label+'.host.json',host);self.report['checkpoints'].append(rec)

    def run(self):
        self.report['case']='home-offline-one';self.bootstrap()
        self.stage_draft('offline-empty','',offline=True,empty_home=True)
        self.ui.put(FIRST);self.ui.key('Return');self.ui.exact(FIRST)
        self.stage_draft('offline-filled',FIRST,offline=True,empty_home=True)
        seed=self.host.ask('prepare-offline-session');self.session_id=seed['sessionId'];self.session_title=seed['title']
        self.original=self.host.observe()['sessions'];require(len(self.original)==1 and self.original[0]['sessionId']==self.session_id,
                                                             'Seed did not yield one native session')
        self.expected_draft=FIRST;self.login();self.stage_draft('original-connected',FIRST,offline=False)
        self.logout();self.stage_draft('original-disconnected',FIRST,offline=True)
        self.ui.click('消息草稿',action=False);self.ui.key('ctrl+End');self.ui.key('shift+Return');self.ui.type_more('Retained local line  B/27')
        self.ui.key('Return');self.stage_draft('original-offline-edit',EDITED,offline=True)
        self.expected_draft=EDITED;self.login();self.stage_draft('original-reconnected',EDITED,offline=False)
        time.sleep(0.7);self.stage_draft('reconnected-settled',EDITED,offline=False)
        self.report['passed']=True


if __name__=='__main__':
    case=OfflineHome()
    try: case.run()
    except Exception as exc:
        case.report['failure']=dict(phase=case.phase,**error_record(exc))
        case.report['failureControls']=[(n.name,n.rect,n.enabled) for n in case.ui.nodes() if n.name][:130] if case.ui and case.primary and case.primary.poll() is None else []
    finally: case.cleanup()
    print(json.dumps({'passed':case.report['passed'],'phase':case.phase},ensure_ascii=False))
    sys.exit(0 if case.report['passed'] else 1)
