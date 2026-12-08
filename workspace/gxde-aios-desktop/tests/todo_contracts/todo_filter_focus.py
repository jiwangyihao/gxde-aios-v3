"""Real filtered Todo checkboxes: one physical Space per native owner/ID/revision write."""
import ctypes
from pathlib import Path
import time
from types import SimpleNamespace

from f136 import ROUTE, _Peer, _boundary, _post
from f136_ui import FOCUSED, _focus, _projection, _view, attach
from f050 import _row
from edit_frame_native import Display, Window, X, _Connection, _Event
from todo_edit_conflict.ui import run as native

SEARCH, COMBO, CLEAR = '筛选待办文本', '按完成状态筛选', '清除筛选'
QUERY, TWIN = 'F136', 'F136 同名待办'


def _filtered(snapshot, done, query):
    return dict(snapshot, items=[r for r in snapshot['items'] if r['done'] == done and query in r['text']])


def _observe(ui, args):
    view = _view(ui, _filtered(args['snapshot'], args['done'], args['query']))
    nodes = ui.access.nodes()
    search, = (n for n in nodes if n.name == SEARCH)
    clear, = (n for n in nodes if n.name == CLEAR)
    combo, = (n for n in nodes if n.name == COMBO)
    assert search.text == args['query'] and clear.enabled and combo.enabled, 'Filter text or filter visibility changed'
    assert native('xdotool','getwindowfocus') == ui.todo_window, 'Keyboard focus left the original installed Todo window'
    focus = list(view['focused'])
    focus.extend(dict(kind=kind,name=n.name,rect=list(n.rect)) for n,kind in ((search,'search'),(clear,'clear')) if n.states & FOCUSED)
    return dict(owner=view['ownerId'], xid=ui.todo_window, qtPid=ui.proc.pid, rows=_projection(view['rows']), focus=focus,
                focusedNames=[n.name for n in nodes if n.states & FOCUSED], query=search.text,
                filterControl=dict(name=combo.name,text=combo.text,rect=list(combo.rect)),
                emptyText=[n.name for n in nodes if n.name in ('本次搜索无结果','没有符合条件的待办')])


def _hold(ui):
    # Observe key events on the original window; neither XSelectInput nor XQueryKeymap sets focus.
    # Only our Xvfb is visible in this namespace. Read its real repeat events, not elapsed time alone.
    monitor = _Connection()
    try:
        X.XSelectInput(monitor.display, int(ui.todo_window), 1 | 2)  # KeyPressMask | KeyReleaseMask
        X.XSync(monitor.display, False)
        assert native('xdotool','getwindowfocus') == ui.todo_window
        ui.action('hold-Space', 'keydown', 'space')
        presses = releases = 0
        deadline = time.monotonic() + 4
        while presses < 4 and time.monotonic() < deadline:
            while X.XPending(monitor.display):
                event = _Event()
                X.XNextEvent(monitor.display, ctypes.byref(event))
                if str(event.any.window) == ui.todo_window:
                    presses += int(event.type == 2)
                    releases += int(event.type == 3)
            time.sleep(.02)
        assert presses >= 4, f'No sustained native auto-repeat: {presses} presses, {releases} releases'
        return dict(physicalKeyDowns=1, nativePresses=presses, nativeReleases=releases,
                    xid=ui.todo_window, explicitKeyUp=False)
    finally:
        monitor.close()


def act(ui, op, args):
    if op == 'select':
        if not any(n.name == SEARCH for n in ui.access.nodes()):
            ui.action('open-todo-search', 'key', '--clearmodifiers', 'ctrl+f')
        if args['query']:
            ui.fill(SEARCH,args['query'])
        ui.click(COMBO)
        keys = ('End', 'Return') if args['done'] else ('Home','Down','Return')
        ui.action('choose-completion-filter','key','--clearmodifiers',*keys)
        return _observe(ui,args)
    if op == 'focus-row':
        _focus(ui,_filtered(args['snapshot'],args['done'],args['query']),args['id'],'checkbox')
        return _observe(ui,args)
    if op == 'hold': return _hold(ui)
    if op == 'release': ui.action('release-Space','keyup','space'); return True
    if op == 'tap': ui.action('fresh-Space','key','space'); return True
    if op == 'observe': return _observe(ui,args)
    raise ValueError(op)


def run(lab):
    state = lab.start_host()
    assert not state['todo']['items'] and not state['posts']
    owner = state['todo']['owner']
    peer = _Peer(SimpleNamespace(endpoint=state['origin']+ROUTE, launch_env=lambda:{'GXDE_DSH_LAUNCH_URL':lab.url}))
    peer.login()
    assert peer.select_owner()['response'] == dict(ok=True,snapshot=state['todo'])
    ids = {}
    for name, text in [('last','F136 末行'), ('middle',TWIN), ('guard','筛选外守卫'), ('first',TWIN)]:
        state = _post(lab,peer,state,'seed-'+name,dict(op='add',owner=owner,text=text))
        ids[name] = state['todo']['items'][0]['id']
    a, b, c, guard_id = (ids[k] for k in ('first','middle','last','guard'))
    assert a != b and _row(state['todo'],a)['text'] == _row(state['todo'],b)['text']
    guard = _row(state['todo'],guard_id)
    state = _post(lab,peer,state,'seed-completed-guard',dict(op='update',owner=owner,id=guard_id,
                  expectedRevision=guard['revision'],patch={'done':True}))
    guard = _row(state['todo'],guard_id)
    order = [r['id'] for r in state['todo']['items']]
    assert order == [a,guard_id,b,c]
    seed_count = len(state['posts'])
    actor = lab.open('FilterFocus','--todo',locale='zh_CN.UTF-8')
    assert actor.identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop','--todo']
    results = []
    try:
        for done, query, direction in ((False,'','pending'),(True,QUERY,'completed')):
            def sample(op, **kw):
                return actor.call(op,snapshot=state['todo'],done=done,query=query,**kw)
            selected = sample('select')
            assert [r['id'] for r in selected['rows']] == [a,b,c]
            state = _boundary(lab,direction+'-select-no-write',state)
            current = sample('focus-row',id=b)
            assert [f.get('id') for f in current['focus']] == [b]
            state = _boundary(lab,direction+'-focus-no-write',state)
            for index,(target,neighbour) in enumerate(((b,c),(c,a),(a,None))):
                label = direction+'-'+str(index)
                old = _row(state['todo'],target)
                assert current['focus'][0]['kind']=='checkbox' and current['focus'][0]['id']==target
                request = dict(op='update',owner=owner,id=target,expectedRevision=old['revision'],patch={'done':not done})
                if index == 0:
                    try:
                        held = actor.call('hold')
                        pending = lab.observe()
                        delta = pending['posts'][len(state['posts']):]
                        lab.save(label+'-while-held',dict(input=held,posts=delta))
                        assert len(delta)<=1 and all(x['request']==request for x in delta)
                    finally:
                        actor.call('release')
                else:
                    actor.call('tap')  # No refocus before the next independent user gesture.
                state = _boundary(lab,label+'-activation',state,request)
                actual = sample('observe')
                evidence = dict(target=target,expectedNeighbour=neighbour,before=current,after=actual,
                                receipt=state['posts'][-1],photo=lab.photo(actor,label))
                results.append(lab.save(label+'-focus',evidence))
                if neighbour is None:
                    assert not actual['rows'] and len(actual['focus'])==1 and actual['focus'][0]['kind'] in ('clear','search'),                         'Empty result did not return to a visible filter control: '+str(actual['focus'])
                else:
                    assert [(f.get('kind'),f.get('id')) for f in actual['focus']] == [('checkbox',neighbour)],                         'Wrong visible checkbox after filtering: '+str(actual['focus'])
                state = _boundary(lab,label+'-no-extra-write',state)
                assert [r['id'] for r in state['todo']['items']]==order and _row(state['todo'],guard_id)==guard
                current = actual
    finally:
        lab.close(actor)
        final = lab.stop_host()
    assert final['todo']==state['todo'] and final['posts']==state['posts'] and len(final['posts'])==seed_count+6
    return dict(owner=owner,originalOrder=order,ids=ids,guard=guard,seedPosts=seed_count,gestures=results,
                mutations=final['posts'][seed_count:],finalRows=final['todo']['items'])
