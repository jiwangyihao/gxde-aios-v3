"""Two installed --todo seats, one native authority: immutable clear-completed consent."""
from f136 import _boundary
from f136_ui import FOCUSED, _view, attach
from f050 import _checkpoint, _row, act as row_action
from todo_viewport_forms_ui import _one, _records

MENU = '待办窗口操作'
CLEAR = '清理已完成'
CONFIRM = '确认清理'
TWIN = 'Maple same name'
HIDDEN = 'Archive hidden from search'
QUERY = 'Maple'


def menu(ui, label):
    previous=set(ui.windows())
    ui.click(MENU)
    def popup():
        opened=set(ui.windows())-previous
        assert len(opened)<=1, 'Ambiguous window operations popup'
        return ui.window_info(opened.pop()) if opened else None
    window=ui.wait(popup,'mapped operations menu of the installed Todo process')
    steps = {CLEAR: 2, '刷新共享待办': 4}[label]
    keys = ('Down',) * steps + ('Return',)
    ui.action('choose-window-menu-action','key','--clearmodifiers','--delay',100,*keys)
    ui.wait(lambda:window['id'] not in ui.windows(),'chosen operations menu closed')
    return dict(menu=MENU, action=label, popup=window, pid=ui.proc.pid, xid=ui.todo_window)


def act(ui, op, args):
    if op == 'search':
        ui.action('open-todo-search', 'key','--clearmodifiers','ctrl+f')
        ui.fill('筛选待办文本',QUERY)
    if op in ('search','filtered'):
        snapshot=args['snapshot']
        subset=dict(snapshot,items=[r for r in snapshot['items'] if QUERY in r['text']])
        out=_view(ui,subset)
        assert ui.find('筛选待办文本').text==QUERY
        return dict(rows=out['rows'],owner=out['ownerId'],query=QUERY,xid=ui.todo_window)
    if op == 'open-clear': return menu(ui,CLEAR)
    if op == 'refresh': return menu(ui,'刷新共享待办')
    if op == 'scope':
        find=_records(ui)
        count=len(args['rows'])
        title=f'清理 {count} 项已完成待办？'
        title_node=_one(find(title,('dialog',)),title)
        confirm=_one(find(CONFIRM,('push button',)),CONFIRM)
        cancel=_one(find('取消',('push button',)),'取消')
        assert title_node and confirm and cancel and cancel['enabled'], 'Missing genuine bulk confirmation or its buttons'
        labels=[n for n in find(None,('label','static','text'),parent=title_node,visible=False) if n['name']]
        names=[n['name'] for n in labels]
        ids=[n.removeprefix('ID：') for n in names if n.startswith('ID：')]
        assert sorted(ids)==sorted(row['id'] for row in args['rows']), (ids,args['rows'])
        for text in {r['text'] for r in args['rows']}:
            assert names.count(text)==sum(r['text']==text for r in args['rows']), (text,names)
        return dict(title=title_node['name'],ids=ids,names=names,confirmEnabled=confirm['enabled'],
                    cancelFocused=cancel['focused'],qtPid=ui.proc.pid,xid=ui.todo_window)
    if op=='cancel':
        ui.click('取消',kind='cancel-held-bulk-scope')
        return ui.wait(lambda:not _records(ui)(CONFIRM,('push button',)), 'bulk dialog closed')
    if op=='confirm':
        ui.click(CONFIRM,kind='confirm-original-bulk-scope')
        return True
    return row_action(ui,op,args)


def run(lab):
    state=lab.start_host();owner=state['todo']['owner'];assert not state['todo']['items'] and not state['posts']
    a,b=(lab.open(name,'--todo',locale='zh_CN.UTF-8') for name in ('BulkA','BulkB'))
    assert all(actor.identity['argv']==['/mnt/install/usr/bin/gxde-aios-desktop','--todo'] for actor in (a,b))
    original={u.name:u.identity for u in (a,b)}
    def photo(name): return lab.photo(a,name)
    def quiet(label):
        nonlocal state
        state=_boundary(lab,label,state)
    def write(label,op,request,**args):
        nonlocal state
        result=b.call(op,snapshot=state['todo'],**args)
        state=_boundary(lab,label,state,dict(owner=owner,**request))
        return result
    def add(label,text):
        result=write(label,'todo-add',dict(op='add',text=text),text=text)
        return result['addedRow']['id']
    def toggle(label,ident):
        row=_row(state['todo'],ident)
        write(label,'todo-check',dict(op='update',id=ident,expectedRevision=row['revision'],patch={'done':not row['done']}),id=ident)
    def captured():return [dict(id=r['id'],text=r['text'],revision=r['revision']) for r in state['todo']['items'] if r['done']]
    def request(rows):return dict(op='clearCompleted',owner=owner,rows=[dict(id=x['id'],expectedRevision=x['revision']) for x in rows])
    def open_scope(label,rows):
        lab.save(label+'-menu',a.call('open-clear'))
        quiet(label+'-open-zero')
        v=lab.save(label+'-scope',a.call('scope',rows=rows)); assert v['cancelFocused'] and v['confirmEnabled']
        photo(label);return v
    try:
        target=add('setup-1',TWIN);guard=add('setup-2',TWIN);hidden=add('setup-3',HIDDEN)
        toggle('setup-4',target);toggle('setup-5',hidden)
        before_guard=_row(state['todo'],guard); assert len({target,guard,hidden})==3 and not before_guard['done']
        shown=a.call('search',snapshot=state['todo']); assert [r['id'] for r in shown['rows']]==[guard,target]
        lab.save('initial-filtered-A',shown);photo('filtered-before-menu');b.call('todo-read',snapshot=state['todo']);quiet('filter-only')
        rows=captured(); assert [x['id'] for x in rows]==[hidden,target]
        lab.save('first-menu',a.call('open-clear'))
        # If the shipping baseline writes at menu selection, freeze its *actual* request and both views.
        immediately=lab.observe()
        if immediately['posts']!=state['posts']:
            actual=_checkpoint(lab,'unconfirmed-menu-write',state,'todo',request(rows))
            assert actual['todo']['items']==[before_guard]
            lab.save('baseline-impact',dict(before=state['todo'],visibleBefore=shown['rows'],snapshot=actual['todo'],
                     receipt=actual['posts'][-1],B=b.call('todo-read',snapshot=actual['todo']),A=a.call('filtered',snapshot=actual['todo']),
                     inputs=1,explicitConfirmations=0,hiddenDeletedId=hidden,photo=photo('after-direct-menu')))
            raise AssertionError('Menu activation itself deleted the filter-hidden completed ID without a confirmation')
        quiet('first-open-zero');initial=lab.save('first-scope',a.call('scope',rows=rows)); assert initial['cancelFocused'] and initial['confirmEnabled'];photo('first-scope')
        a.call('cancel');quiet('cancel-zero');assert _row(state['todo'],guard)==before_guard
        open_scope('old',rows)
        toggle('peer-uncomplete-original',target)
        held=lab.save('held-after-uncomplete',a.call('scope',rows=rows)); assert held['ids']==initial['ids']
        a.call('confirm'); expected=request(rows)
        stale=lab.wait(lambda: (v if len((v:=lab.observe())['posts'])>len(state['posts']) else None),'Host reply to old revisions')
        receipt=stale['posts'][-1]
        assert stale['posts'][:-1]==state['posts'] and receipt['service']=='todo' and receipt['request']==expected
        assert receipt['status']==200 and not receipt['response']['ok'] and receipt['response']['code']=='todo/stale-row'
        assert receipt['response']['snapshot']==stale['todo']==state['todo'] and stale['portal']==state['portal']
        state=lab.save('stale-atomic-rejection',stale)
        refusal=lab.save('refused-dialog',a.call('scope',rows=rows)); assert not refusal['confirmEnabled']; a.call('cancel');quiet('refusal-dismiss-zero')
        toggle('peer-recomplete-original',target);a.call('filtered',snapshot=state['todo']); rows=captured();open_scope('renewed',rows)
        late=add('peer-add-same-name',TWIN);toggle('peer-complete-new-id',late)
        held=lab.save('held-after-late-completion',a.call('scope',rows=rows)); assert late not in held['ids'] and guard not in held['ids']
        quiet('late-row-no-recapture');photo('unchanged-confirmation'); prior=state
        a.call('confirm');state=_checkpoint(lab,'explicit-clear',state,'todo',request(rows)); removed={r['id'] for r in rows}
        assert state['todo']['items']==[r for r in prior['todo']['items'] if r['id'] not in removed]
        assert _row(state['todo'],guard)==before_guard and _row(state['todo'],late)['done']
        a.call('filtered',snapshot=state['todo']);a.call('refresh');a.call('filtered',snapshot=state['todo']);b.call('todo-read',snapshot=state['todo']);quiet('refresh-both-live')
    finally:
        for u in (a,b):lab.close(u)
        final=lab.stop_host()
    assert final['todo']==state['todo'] and final['posts']==state['posts']
    cold=lab.start_host();assert cold['todo']==state['todo'] and not cold['posts']; views={}
    for name in ('BulkA','BulkB'):
        u=lab.open(name,'--todo',locale='zh_CN.UTF-8')
        try:
            assert u.identity['qtPid']!=original[name]['qtPid'] and u.identity['config']==original[name]['config']
            views[name]=lab.save('cold-'+name,u.call('todo-read',snapshot=cold['todo']))
        finally:lab.close(u)
    cold_final=lab.stop_host();assert cold_final['todo']==final['todo'] and not cold_final['posts']
    return dict(owner=owner,originalIds=dict(target=target,guard=guard,hidden=hidden,late=late),confirmedRows=rows,
                accepted=state['posts'][-1],refused=receipt,unchangedGuard=before_guard,coldViews=views,final=final['todo'])
