"""PT-65: exercise two draft fields across a real desktop login, not a chat-host selection."""
import os
import re
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from run import HERE, NODE, PROFILE, profile_env
from f136 import ROUTE, _Peer
from f136_ui import attach, _view
from f050 import _todo_effect, _validate
from todo_edit_conflict.ui import run as xrun
from todo_viewport_forms_ui import _one, _records, _text
from edit_frame_native import clipboard
from edit_frame_ui import _window as _native_window

FIELDS = {'inline': '新的待办内容', 'form': '新待办内容'}
ADD = {'inline': '添加', 'form': '确定'}
DRAFT = {'inline': 'PT65 主输入 · 保留这份草稿 MAIN', 'form': 'PT65 新建窗口 · 另一份草稿 FORM'}
TRANSFER = '将现有草稿用于当前主机'
NEW = '新建待办'


def _inside(outer, inner):
    x,y,w,h = inner
    a,b,c,d = outer
    return w>0 and h>0 and a<=x and b<=y and x+w<=a+c and y+h<=b+d


def _click(ui, node, label):
    assert node and node['visible'] and node['enabled'], label
    x,y,w,h = node['rect']
    ui.action(label,'mousemove',x+w//2,y+h//2,'click',1,rect=node['rect'])


def _window(ui, xid):
    geo = _native_window(ui, xid)['geometry']
    return [geo[k] for k in ('x','y','width','height')]


def _draft_view(ui,kind,host_id):
    find = _records(ui)
    def in_form(node):return any(a['name']==NEW for a in node['ancestorDetails'])
    def field_control(name,roles=None):
        return _one([n for n in find(name,roles) if in_form(n)==(kind=='form')],name)
    field = field_control(FIELDS[kind],('entry','text'))
    add = field_control(ADD[kind],('push button',))
    if field is None or add is None:return None
    field = _text(ui,field,selection=True)
    move = field_control(TRANSFER,('push button',))
    # The header count's accessible name identifies the live owner, not a painted draft-migration explanation.
    notice = _one([n for n in find(None,('label','static','text')) if in_form(n)==(kind=='form')
                   and host_id in n['name'] and '草稿' in n['name']], 'draft destination label')
    cancel = field_control('取消',('push button',)) if kind=='form' else None
    window = _native_window(ui, ui.new_entry_window()['id'] if kind == 'form' else ui.todo_window)
    frame = [window['geometry'][key] for key in ('x', 'y', 'width', 'height')]
    def control(n):
        if n is None:return None
        clipping = [frame] + [a['rect'] for a in n['ancestorDetails'] if a['role'] in ('pane','panel','scroll pane','dialog')]
        return dict(name=n['name'],enabled=n['enabled'],focused=n['focused'],rect=n['rect'],ref=n['accessible'],
                    inside=all(_inside(rect,n['rect']) for rect in clipping))
    return dict(kind=kind,qtPid=ui.proc.pid,xid=window['id'],windowRect=frame,nativeWindow=window,
                inputFocus=xrun('xdotool','getwindowfocus'),activeWindow=xrun('xdotool','getactivewindow'),
                field=control(field),draft=field['text'],
                add=control(add),transfer=control(move),explanation=control(notice),cancel=control(cancel))


def _stable(ui,kind,owner,text):
    return ui._settled(lambda: v if (v:=_draft_view(ui,kind,owner)) and v['draft']==text
                       and v['inputFocus']==v['activeWindow']==v['xid'] else None,'original '+kind+' draft on its native window')


def _key(ui,label,key):ui.action(label,'key','--clearmodifiers',key)


def _switch_desktop(ui, args):
    assert ui.owner()==args['oldOwner'] and ui.windows()==[ui.todo_window]
    ui.click('待办窗口操作');popup=ui.wait(lambda:next((x for x in ui.windows() if x!=ui.todo_window),None),'mapped window operations')
    # Filter, pin, connect. With no completed rows the cleanup action is disabled.
    ui.action('choose-connect-todo-host','key','--clearmodifiers','--delay',100,'Down','Down','Down','Return')
    xid=ui.wait(lambda:next((x for x in ui.windows() if '工作台设置' in xrun('xdotool','getwindowname',x)),None),'desktop connection settings')
    parent = re.search(r'window id # (0x[0-9a-fA-F]+)', xrun('xprop', '-id', xid, 'WM_TRANSIENT_FOR'))
    assert parent, 'Connection settings must have a Workbench owner'
    main = str(int(parent[1], 16))
    ui.window_info(main)  # Verify the transient parent belongs to the installed desktop PID.
    ui.action('activate-desktop-settings','windowactivate','--sync',xid)
    rect=_window(ui,xid)
    def settings(name,role=None):
        return ui.wait(lambda:_one([n for n in _records(ui)(name,(role,) if role else None)
                                    if _inside(rect,n['rect']) and any(a['name']=='工作台设置' for a in n['ancestorDetails'])],name),name)
    assert settings('引擎连接','list item')['states'] & (1<<23)
    settings(args['oldOrigin'] + '/');assert settings('断开','push button')['enabled']
    hint=settings('启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。')
    login=settings('连接','push button');assert not login['enabled']
    x,y,w,h=hint['rect'];assert y+h<login['rect'][1]
    ui.action('focus-masked-launch-field','mousemove',x+w//2,(y+h+login['rect'][1])//2,'click',1)
    _key(ui,'clear-masked-launch-field','ctrl+a')
    # Secret via anonymous stdin only. Neither a URL in argv nor a clipboard/receipt copy.
    ui.action('type-private-launch-link','type','--clearmodifiers','--delay',1,'--file','-',input_text=args['url'])
    _click(ui,settings('连接','push button'),'explicit-login-to-second-desktop-host')
    settings(args['newOrigin'] + '/');settings('已登录 DSH');assert settings('断开','push button')['enabled']
    ui.action('click-neutral-heading','mousemove',x+w//2,y+h//2,'click',1)
    _key(ui,'close-settings','Escape');ui.wait(lambda:xid not in ui.windows(),'settings closed')
    assert main in ui.windows() and main != ui.todo_window, 'Closing settings must return to its own Workbench'
    ui.action('close-only-connection-workbench','windowactivate','--sync',main,'key','--clearmodifiers','alt+F4')
    ui.wait(lambda:ui.windows()==[ui.todo_window],'original Todo remains');ui.action('activate-original-todo','windowactivate','--sync',ui.todo_window)
    ui.find('共享所有者：'+args['newOwner']);assert ui.owner()==args['newOwner']
    return dict(qtPid=ui.proc.pid,todoXid=ui.todo_window,menuXid=popup,settingsXid=xid,workbenchXid=main,
                oldOwner=args['oldOwner'],newOwner=ui.owner(),oldOrigin=args['oldOrigin'],newOrigin=args['newOrigin'])


def act(ui,op,args):
    if op=='switch-desktop':return _switch_desktop(ui,args)
    if op=='rows':return _view(ui,args['snapshot'],draft=args.get('draft',''))
    if op=='open-form':
        def closed_with_opener():
            find = _records(ui)
            if find(FIELDS['form']):
                return None
            return _one(find(NEW, ('push button',)), 'Todo window New button')
        opener = ui.wait(closed_with_opener, 'closed form and original New button')
        ui.owner_draft_opener = opener['accessible']
        _click(ui, opener, 'open-new-from-title-button')
        ui.wait(lambda: ui.find(FIELDS['form']).states & (1 << 12), 'real new-entry field focus')
        window = ui.new_entry_window()
        ui.wait(lambda: xrun('xdotool','getwindowfocus') == xrun('xdotool','getactivewindow') == window['id'],
                'new-entry transient owns native keyboard input')
        return window
    if op=='cancel-form':
        window = ui.new_entry_window()
        _key(ui,'cancel-new-entry','Escape')
        def restored():
            find = _records(ui)
            opener = _one(find(NEW, ('push button',), reference=tuple(ui.owner_draft_opener)), 'original New button')
            return (opener and opener['focused'] and not find(FIELDS['form']) and window['id'] not in ui.windows()
                    and xrun('xdotool','getwindowfocus') == xrun('xdotool','getactivewindow') == ui.todo_window)
        return ui.wait(restored, 'new-entry transient closed and its original opener restored')
    kind,owner=args['kind'],args['owner']
    if op=='fill':
        if kind == 'inline':
            _key(ui,'open-inline-draft','ctrl+n')
        ui.click(FIELDS[kind]);assert _stable(ui,kind,owner,'')['field']['focused']
        with clipboard(DRAFT[kind]) as clip:
            _key(ui,'paste-private-draft','ctrl+v');v=_stable(ui,kind,owner,DRAFT[kind])
        assert any(r['accepted'] for r in clip.observation()['requests']);return v
    if op=='inspect':return _stable(ui,kind,owner,args.get('text',DRAFT[kind]))
    v=_stable(ui,kind,owner,DRAFT[kind]); assert 0<v['windowRect'][2]<=320
    if op=='blocked-enter':
        assert not v['add']['enabled'] and v['transfer'] and v['transfer']['enabled']
        ui.click(FIELDS[kind]);assert _stable(ui,kind,owner,DRAFT[kind])['field']['focused']
        _key(ui,'enter-without-draft-transfer','Return');return _stable(ui,kind,owner,DRAFT[kind])
    if op=='transfer':
        for _ in range(24):
            if (v:=_draft_view(ui,kind,owner))['transfer']['focused']:break
            _key(ui,'tab-to-draft-transfer','Tab')
        assert v['transfer']['focused'] and v['transfer']['inside'] and not v['add']['enabled'], ('transfer focus/geometry', v)
        _key(ui,'explicit-transfer-only','space')
        after=ui._settled(lambda: s if (s:=_draft_view(ui,kind,owner)) and s['transfer'] is None and s['add']['enabled'] else None,'transfer completed locally')
        assert after['draft']==DRAFT[kind];return dict(before=v,after=after)
    if op=='add':
        assert v['field']['focused'] and v['add']['enabled'] and not v['transfer'] and v['add']['inside']
        if kind == 'form':
            _key(ui,'fresh-enter-to-add-transferred-draft','Return')
            ui.wait(lambda: v['xid'] not in ui.windows() and not _records(ui)(FIELDS['form']),
                    'host-confirmed form add closes its own native window')
            ui.wait(lambda: (opener := _one(_records(ui)(NEW, ('push button',),
                            reference=tuple(ui.owner_draft_opener)), 'original New button')) and opener['focused']
                    and xrun('xdotool','getwindowfocus') == xrun('xdotool','getactivewindow') == ui.todo_window,
                    'host-confirmed form add restores its original opener')
        else:
            _click(ui,dict(v['add'],visible=True),'explicit-add-after-transfer')
        return True
    raise ValueError(op)


def run(lab):
    old=lab.start_host()
    env=dict(os.environ,**profile_env(PROFILE/'owner-b'))
    second=lab.pipe([NODE,str(HERE/'host.mjs'),'--second-owner'],env,'host-b')
    actor=None
    try:
        new=second.frame(60);new_url=new.pop('launchUrl');assert new.pop('ready') and new['pid']==second.proc.pid
        records={'A':old,'B':new};owners={s:v['todo']['owner'] for s,v in records.items()}
        assert owners['A']!=owners['B'] and old['pid']!=new['pid'] and old['origin']!=new['origin']
        peers={}
        for side,url in (('A',lab.url),('B',new_url)):
            data=records[side];_validate(data);assert not data['posts'] and not data['todo']['items']
            p=urlsplit(data['origin']);assert p.hostname=='127.0.0.1' and p.port
            peer=_Peer(SimpleNamespace(endpoint=data['origin']+ROUTE,launch_env=lambda url=url:{'GXDE_DSH_LAUNCH_URL':url}));peer.login()
            assert peer.select_owner()['response']==dict(ok=True,snapshot=data['todo']);peers[side]=peer
        lab.save('two-authorities',dict(A=old,B=new))
        def observe():
            second.send('observe');return {'A':lab.observe(),'B':second.frame()}
        def boundary(label,side=None,request=None):
            nonlocal records
            start=time.monotonic()
            def sample():
                current=observe()
                for s,v in current.items():
                    previous=records[s];_validate(v);assert v['pid']==previous['pid'] and v['todo']['owner']==owners[s] and v['portal']==previous['portal']
                    n=len(previous['posts']);assert v['posts'][:n]==previous['posts'];delta=v['posts'][n:]
                    if s==side:
                        if not delta:return None
                        hit,=delta;assert hit['service']=='todo' and hit['status']==200 and hit['request']==request and hit['response']==dict(ok=True,snapshot=v['todo']);_todo_effect(previous,v,request)
                    else:assert not delta and v['todo']==previous['todo'], 'Unexpected write on '+s+' at '+label
                return current if side or time.monotonic()-start>=.45 else None
            next_state=lab.wait(sample,label);ledger={s:dict(delta=len(next_state[s]['posts'])-len(records[s]['posts']),**next_state[s]) for s in records};records=next_state;lab.save(label+'-host',ledger)
        for s,peer in peers.items():
            for k,text in DRAFT.items():
                req=peer.add(text);assert peer.post(req)['response']['ok'];boundary('seed-'+s+'-'+k,s,req)
        guards={s:v['todo']['items'] for s,v in records.items()};assert len({r['id'] for items in guards.values() for r in items})==4
        actor=lab.open('OwnerDraft','--todo',locale='zh_CN.UTF-8'); assert actor.identity['argv']==['/mnt/install/usr/bin/gxde-aios-desktop','--todo']
        def draft(op,k,s='B',**kw):return actor.call(op,kind=k,owner=owners[s]['hostId'],**kw)
        actor.call('rows',snapshot=records['A']['todo']);draft('fill','inline','A');actor.call('open-form');draft('fill','form','A');actor.call('cancel-form');boundary('cancel-on-original')
        switch=actor.call('switch-desktop',oldOwner=owners['A']['hostId'],newOwner=owners['B']['hostId'],oldOrigin=old['origin'],newOrigin=new['origin'],url=new_url)
        lab.save('authentic-desktop-switch',switch);actor.call('rows',snapshot=records['B']['todo'],draft=DRAFT['inline']);boundary('reconnect')
        views={}; transfers={}
        for k in ('inline','form'):
            if k=='form':actor.call('open-form')
            views[k]=draft('blocked-enter',k);lab.save(k+'-blocked',dict(view=views[k],photo=lab.photo(actor,k+'-blocked')));boundary(k+'-blocked-enter')
        actor.call('cancel-form');boundary('cancel-on-new');assert draft('inspect','inline')['draft']==DRAFT['inline']
        for k in ('inline','form'):
            if k=='form':actor.call('open-form');assert not draft('inspect',k)['add']['enabled'], 'Migrating inline also migrated the dialog'
            transfers[k]=draft('transfer',k);lab.save(k+'-transfer',dict(view=transfers[k],photo=lab.photo(actor,k+'-transferred')));boundary(k+'-transfer-alone')
            draft('add',k);boundary(k+'-explicit-add','B',peers['B'].add(DRAFT[k]));actor.call('rows',snapshot=records['B']['todo'])
        actor.call('open-form');assert draft('inspect','form',text='')['draft']=='';actor.call('cancel-form');boundary('empty-after-confirmed-adds')
        for s in ('A','B'):
            snapshot=records[s]['todo'];assert peers[s].select_owner()['response']==dict(ok=True,snapshot=snapshot)
            assert all(r in snapshot['items'] for r in guards[s]);assert len(records[s]['posts'])==(2 if s=='A' else 4)
        lab.save('independent-readbacks',{s:v['todo'] for s,v in records.items()})
        for k,v in views.items():
            assert v['explanation'] and v['explanation']['inside'], 'No visible migration explanation naming the destination for '+k
            assert v['field']['inside'] and v['add']['inside'] and v['transfer']['inside'] and (k!='form' or v['cancel']['inside'])
            assert transfers[k]['after']['field']['focused'], 'Migration did not return focus to the original '+k+' draft'
            assert transfers[k]['after']['field']['ref'] == transfers[k]['before']['field']['ref']
        return dict(hosts=owners,guardRows=guards,connection=switch,reads={s:v['todo'] for s,v in records.items()},
                    posts={s:v['posts'] for s,v in records.items()},blocked=views,transfers=transfers)
    finally:
        if actor:lab.close(actor)
        lab.stop_host()
        second.send('quit');end=second.frame();assert end.pop('bye');lab.save('host-b-final',end)
        lab.processes.append(dict(kind='host',name='B',pid=second.proc.pid,exit=second.finish()));lab.children.remove(second)
