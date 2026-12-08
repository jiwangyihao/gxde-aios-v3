"""PT-66/72: compare a real installed narrow Todo window with distinct native read outcomes."""
import re
import time
from readstate_gate import ReadGate

FIELD = '新的待办内容'
RETRY = '刷新共享待办'
EMPTY = '没有待办'
WAIT = '正在读取共享待办…'
ROW = 'PT66 host-confirmed row'
DRAFT = 'PT72 unsent local draft'
FOCUSED = 1 << 12


def attach(ui, _owner):
    # The owner is learned from the first authenticated GET. Do not wait for it here.
    from todo_edit_conflict.ui import run
    ui.todo_window = ui.wait(lambda: next((x for x in ui.windows() if
        run('xdotool','getwindowname',x).startswith('待办 · GXDE AIOS')), None), 'installed Todo window')
    ui.action('activate-read-window','windowactivate','--sync',ui.todo_window)
    ui.find('新建待办', enabled=True)
    return {'window':ui.window_info(ui.todo_window)}


def _view(ui):
    from todo_edit_conflict.ui import run
    native = run('xwininfo','-id',ui.todo_window)
    x,y,w,h = [int(re.search(r'^\s*'+s+r':\s*(-?\d+)',native,re.M)[1])
               for s in ('Absolute upper-left X','Absolute upper-left Y','Width','Height')]
    nodes = ui.access.nodes()
    def control(n):
        a,b,c,d = n.rect
        return dict(name=n.name,role=ui.access.roles.get((n.name,n.rect)),text=n.text,
                    rect=n.rect,inside=x<=a and y<=b and a+c<=x+w and b+d<=y+h,
                    focused=bool(n.states & FOCUSED),enabled=n.enabled)
    controls = [control(n) for n in nodes]
    labels = set(v for n in nodes for v in (n.name,n.text,n.description) if v)
    owner_node = next((n for n in nodes if n.name.startswith('共享所有者：')), None)
    header = re.match(r'^(?:上次读取：)?\d+ 项(?=\s|$)', owner_node.description) if owner_node else None
    field = next((c for c in controls if c['name']==FIELD),None)
    retry = next((c for c in controls if c['name']==RETRY and c['role']=='push button'),None)
    return dict(window=[x,y,w,h],pid=ui.proc.pid,labels=sorted(labels),field=field,retry=retry,
                count=header[0] if header else None,
                addEnabled=any(c['enabled'] for c in controls if c['name']=='添加'),rows=ui.rows(nodes),
                empty=any(c['name']==EMPTY and c['inside'] for c in controls),
                waiting=any(c['name']==WAIT and c['inside'] for c in controls),
                error=any('todo/read-failed' in s for s in labels),
                owner=owner_node.name.split('：', 1)[1] if owner_node else None)


def act(ui, op, args):
    if op=='view':
        state=args['state']
        def sample():
            v=_view(ui)
            if v['window'][2]>320: return None
            if state=='pending' and (not v['waiting'] or v['field']): return None
            if state=='empty' and (v['empty'] or v['field'] or v['rows'] or v['count'] != '0 项'
                                   or v['waiting'] or v['error']): return None
            if state in ('ready','failed'):
                if (not v['field'] or not v['field']['inside'] or v['field']['text']!=DRAFT
                        or v['rows']!=args['rows'] or v['owner']!=args['owner']):return None
                if state=='failed' and not (v['error'] and v['retry'] and v['retry']['enabled']):return None
                if state=='ready' and (v['error'] or not v['addEnabled']):return None
            return v
        return ui.wait(sample,state+' read surface')
    if op=='seed':
        ui.fill(FIELD,ROW);ui.action('explicit-add','key','--clearmodifiers','Return')
        ui.wait(lambda:not any(n.name in (FIELD,'添加') for n in ui.access.nodes()),'confirmed add closes the quick editor')
        ui.fill(FIELD,DRAFT);return ui.find(FIELD).text
    if op=='focus-retry':
        ui.focus(RETRY); v=_view(ui);btn=v['retry'];assert btn and btn['focused'] and btn['inside'] and btn['enabled'];return btn
    if op=='retry':
        v=_view(ui);assert v['retry'] and v['retry']['inside'] and v['retry']['focused']
        ui.action('explicit-keyboard-refresh','key','--clearmodifiers','space');return True
    raise ValueError(op)


def run(lab):
    original=lab.start_host();assert original['todo']['items']==[] and original['posts']==[]
    owner=original['todo']['owner']['hostId']; checkpoints={}; snapshots={}; pictures={}
    with ReadGate(lab.url) as gate:
        gate.arm('hold');lab.url=gate.upstream._replace(netloc=f'127.0.0.1:{gate.port}').geturl()
        client=lab.open('ReadState','--todo')
        def record(key):
            snap=lab.observe(); records=gate.ledger(); reads=snap.get('desktopReads',[])
            assert len(records)==len(reads) and all(r['status']==200 and r['sequence']==g['sequence']
                    for r,g in zip(reads,records)), 'Front-door ledger did not match actual native Todo GETs'
            snapshots[key]=lab.save(key+'-host',dict(snapshot=snap['todo'],posts=snap['posts'],nativeGets=reads,delivery=records))
            return snap
        def view(key,state,**kw):
            checkpoints[key]=lab.save(key+'-window',client.call('view',state=state,**kw))
            pictures[key]=lab.photo(client,key)
            return checkpoints[key]
        assert gate.held.wait(7)
        pending=view('first-held','pending');first=record('first-held')
        assert len(first['desktopReads'])==1 and gate.ledger()[0]['delivered'] is None and not first['posts']
        gate.arm('pass');empty=view('confirmed-empty','empty');empty_host=record('confirmed-empty')
        assert empty['owner']==owner and empty_host['todo']['items']==[] and not empty_host['posts'] and gate.ledger()[0]['delivered']==200
        assert client.call('seed')==DRAFT
        seeded=lab.wait(lambda:(v if len((v:=lab.observe())['posts'])==1 and v['todo']['items'] else None),'one explicit seed receipt')
        rows=[{k:r[k] for k in ('id','revision','text','done')} for r in seeded['todo']['items']]
        assert len(rows)==1 and rows[0]['text']==ROW and not rows[0]['done'] and rows[0]['revision']==1
        expect=dict(owner=owner,rows=rows);view('confirmed-row','ready',**expect)
        gate.offline();failed=view('offline-row','failed',**expect);prev=record('offline-row')
        def paused(key):
            # Two normal 1.5s poll periods. This assertion is made with the port listening.
            before=gate.ledger();time.sleep(3.25);cur=record(key)
            assert gate.ledger()==before and cur['posts']==seeded['posts'] and cur['todo']==seeded['todo']
            return len(before)
        gate.arm('503');gate.listen();n=paused('relit-no-retry');assert prev['posts']==seeded['posts']
        def keyboard_retry(label):
            btn=lab.save(label+'-focus',client.call('focus-retry'));pictures[label+'-focus']=lab.photo(client,label+'-focus')
            assert btn['focused'] and btn['inside'] and btn['enabled'];assert client.call('retry')
        keyboard_retry('failed-retry');lab.wait(lambda:len(gate.ledger())==n+1 and gate.ledger()[-1]['delivered']==503,'one failed explicit GET')
        again=view('retry-503','failed',**expect);gate.arm('pass');n=paused('healthy-no-retry')
        keyboard_retry('recovered-retry');lab.wait(lambda:len(gate.ledger())==n+1 and gate.ledger()[-1]['delivered']==200,'one successful explicit GET')
        recovered=view('recovered','ready',**expect);last=record('recovered')
        assert last['posts']==seeded['posts'] and last['todo']==seeded['todo'] and len(gate.ledger())==n+1
        assert all(not v['empty'] and not v['addEnabled'] and v['field']['text']==DRAFT
                   and v['count']=='上次读取：1 项' for v in (failed,again))
        assert recovered['field']['text']==DRAFT and not recovered['empty'];lab.close(client);final=lab.stop_host()
        assert final['posts']==seeded['posts'] and final['todo']==seeded['todo']
    lab.save('readstate-evidence',dict(checkpoints=list(snapshots),photos=pictures,confirmedRows=rows,postCount=len(final['posts'])))
    assert pending['waiting'] and not pending['empty'] and pending['count'] is None and not pending['addEnabled'], \
        'Before the authenticated first GET returns, show loading, not a zero count, offline/refresh instruction, or an empty result'
    assert pending['retry'] and not pending['retry']['enabled'] and not pending['owner']
    assert '尚未读到待办。请刷新列表。' not in pending['labels']
    assert recovered['count']=='1 项'
    assert not empty['empty'] and not empty['field'] and empty['count']=='0 项' and not empty['waiting']
    return dict(owner=owner,rows=rows,uiPid=pending['pid'],checkpoints=list(checkpoints),photos=pictures,
                postCount=len(final['posts']),lastNativeGetCount=len(final['desktopReads']))
