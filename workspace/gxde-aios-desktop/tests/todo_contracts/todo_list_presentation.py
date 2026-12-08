"""Installed P0 Todo presentation: native gestures, authenticated rows and reference captures."""
import os
import re
from types import SimpleNamespace

from PIL import Image

from f050 import _projection, _row
from edit_frame_ui import _rect, _window
from f136 import ROUTE, _Peer, _boundary
from f136_ui import FOCUSED, RowReader, _control
from readstate_gate import ReadGate
from run import OUTPUT
from todo_authority.actor import Client
from todo_edit_conflict.ui import run as native

QUICK, FORM = '新的待办内容', '新待办内容'
NEW, ACTIONS = '新建待办', '待办窗口操作'
SEARCH, FILTER = '筛选待办文本', '按完成状态筛选'
EXPAND, COLLAPSE = '展开待办筛选', '收起待办筛选'
WALK, NOTE = '散步十分钟', '整理一页笔记'
OWNER = '共享所有者：'
WAIT = '正在读取共享待办…'
EMPTY = {'没有待办', '输入后按回车，或用 + 新建。'}
READY_STATUS = ('待办已同步。', '待办已添加。', '修改已保存。')
SCALE = {'QT_FONT_DPI': '96', 'QT_SCALE_FACTOR': '1', 'QT_SCREEN_SCALE_FACTORS': '1'}
REFERENCES = {
    '004': '004-todo-empty.png',
    '005': '005-todo-add-dialog.png',
    '009': '009-todo-two-complete-synthetic-items.png',
    '010': '010-todo-one-completed-one-pending.png',
}


def _inside(outer, inner):
    x, y, w, h = inner
    a, b, c, d = outer
    return w > 0 and h > 0 and a <= x and b <= y and x+w <= a+c and y+h <= b+d


def _one(values, name):
    assert len(values) <= 1, 'Ambiguous installed control: ' + name
    return values[0] if values else None


def attach(ui, _owner):
    # Do not wait for an owner: the first genuine desktop GET is held at the front door.
    ui.access.close()
    ui.access = RowReader(ui.proc.pid)
    ui.todo_window = ui.wait(lambda: next((x for x in ui.windows() if re.fullmatch(
        r'待办 · GXDE AIOS(?: [—–-] .+)?', native('xdotool', 'getwindowname', x))), None), 'installed Todo window')
    assert all(os.environ.get(key) == value for key, value in SCALE.items())
    dpi = re.search(r'resolution:\s*(\d+)x(\d+) dots per inch', native('xdpyinfo'))
    assert dpi and dpi.groups() == ('96', '96'), 'Private X screen is not 96 DPI'
    ui.presentation_dpi = dict(x11=list(map(int, dpi.groups())), qt=SCALE)
    ui.action('activate-installed-todo', 'windowactivate', '--sync', ui.todo_window)
    window = ui.window_info(ui.todo_window)
    assert window['geometry']['width'] == 320, 'Todo must open at 320 logical pixels without a resize'
    return dict(window=window)


def _sample(ui):
    window = ui.window_info(ui.todo_window)
    rect = [window['geometry'][key] for key in ('x', 'y', 'width', 'height')]
    nodes = ui.access.nodes()
    controls = [dict(_control(ui, node), inside=_inside(rect, node.rect)) for node in nodes]
    form_window = _window(ui, ui.new_entry_window()['id']) if any(node.name == FORM for node in nodes) else None

    def find(name, role=None):
        return _one([c for c in controls if c['name'] == name and (role is None or c['role'] == role)], name)

    # Reuse the production description/checkbox reader, including its native
    # ID/revision parsing and containment checks; never identify a row by title.
    rows = Client.rows(ui, nodes)
    for row in rows:
        row_node = next(n for n in nodes if n.description == row['accessibleDescription'])
        ref = ui.access.ref(row_node)
        labels = [n for n in nodes if (n.name == row['text'] or n.text == row['text'])
                  and ref in ui.access.ancestors(n) and ui.access.roles[n.name, n.rect] in ('label', 'static', 'text')]
        label = _one(labels, 'full text under ' + row['id'])
        if label is None:
            return None  # A polling snapshot may be replacing delegates during traversal.
        row['label'] = dict(_control(ui, label), inside=_inside(rect, label.rect))
    return dict(window=window, rect=rect, dpi=ui.presentation_dpi, rows=rows,
                controls=controls, count=_one([c for c in controls if c['name'].startswith(OWNER)], 'owner/count'),
                title=find('待办', 'heading'), new=find(NEW, 'push button'),
                quick=find(QUICK), form=find(FORM), formWindow=form_window, search=find(SEARCH), filter=find(FILTER),
                collapse=find(COLLAPSE), focused=[c for c in controls if c['focused']])


def _view(ui, args):
    snapshot = args['snapshot']
    quick, form = args.get('quick'), args.get('form')
    filters, query = args.get('filters', False), args.get('query', '')
    expected = _projection(snapshot)
    if filters:
        expected = [row for row in expected if query.lower() in row['text'].lower()]

    def observed():
        view = _sample(ui)
        if not view or not view['count'] or not view['title'] or not view['new']:
            return None
        count = view['count']
        if count['name'] != OWNER + snapshot['owner']['hostId']:
            return None
        if [{key: row[key] for key in ('id', 'revision', 'text', 'done')} for row in view['rows']] != expected:
            return None
        for key, text in (('quick', quick), ('form', form)):
            field = view[key]
            if (field is not None) != (text is not None):
                return None
            if field:
                bounds = _rect(view['formWindow']['geometry']) if key == 'form' else view['rect']
                if field['text'] != text or not field['enabled'] or not _inside(bounds, field['rect']):
                    return None
                if key == 'form':
                    xid = view['formWindow']['id']
                    assert xid != ui.todo_window and view['formWindow']['transientFor'] == ui.todo_window
                    assert native('xdotool', 'getactivewindow') == native('xdotool', 'getwindowfocus') == xid
        if bool(view['search']) != filters or bool(view['filter']) != filters or bool(view['collapse']) != filters:
            return None
        if filters and (view['search']['text'] != query or not all(view[key]['inside'] for key in ('search', 'filter', 'collapse'))):
            return None
        focus = args.get('focus')
        focused = [c for c in view['focused'] if c['role'] in ('push button', 'text', 'entry', 'check box', 'combo box')]
        focus_bounds = _rect(view['formWindow']['geometry']) if form is not None else view['rect']
        if focus and not any(_inside(focus_bounds, c['rect']) and c['enabled'] and c['name'] == focus for c in focused):
            return None
        if not any(status in count['description'] for status in READY_STATUS):
            return None
        assert view['rect'][2] == 320 and count['inside'], 'Ready Todo escaped the 320px client'
        # The owner/status metadata belongs to the small header count, not a
        # permanent visible footer whose Accessible.Name merely hides its text.
        _, cy, _, ch = count['rect']
        _, ty, _, th = view['title']['rect']
        assert max(cy, ty) < min(cy+ch, ty+th), 'Owner/status still occupies a separate visual row'
        count_text = str(len(snapshot['items'])) + ' 项'
        assert count_text in (count['text'] + '\n' + count['description']), 'Header count is not available to accessibility'
        if form is None:
            forbidden = EMPTY | {'添加', EXPAND, '刷新共享待办', '连接待办主机', *READY_STATUS}
            if quick is not None:
                forbidden.remove('添加')
            assert not any(c['name'] in forbidden or c['text'] in EMPTY for c in view['controls']), \
                'Idle list contains an editor/filter opener, empty CTA or visual sync/status row'
            assert not any(c['text'] in READY_STATUS and c['accessible'] != count['accessible'] for c in view['controls']), \
                'Ready sync status remains painted outside the header count'
        for row in view['rows']:
            assert row['checked'] == row['done'], 'Host completion and native checkbox disagree'
            assert _inside(view['rect'], row['rect']) and row['label']['inside'], 'A reference row or its full label is clipped'
            assert _inside(row['rect'], row['label']['rect']) and _inside(row['rect'], row['checkboxRect'])
        return view

    return ui._settled(observed, 'ready owner/count, full rows, requested drafts and native focus')


def _field(ui, name):
    node = ui.find(name, enabled=True)
    assert ui.access.roles[node.name, node.rect] in ('text', 'entry'), 'Not an actual text input'
    return node


def _insert(ui, name, text):
    ui._click_node(_field(ui, name), 'focus-for-unicode-input')
    ui.wait(lambda: _field(ui, name).states & FOCUSED, 'native input focus')
    ui.action('select-existing-draft', 'key', '--clearmodifiers', 'ctrl+a', accessibleName=name)
    keys = [f'U{ord(character):04X}' for character in text]
    ui.action('type-unicode-keysyms', 'key', '--clearmodifiers', '--delay', '25', *(keys or ['BackSpace']),
              accessibleName=name, expectedUtf8Hex=text.encode('utf-8').hex())
    node = ui.wait(lambda: n if (n := _field(ui, name)).text == text and n.states & FOCUSED else None,
                   'exact Unicode text readback, not xdotool type UTF-8 byte expansion')
    return dict(field=name, text=node.text, utf8Hex=node.text.encode('utf-8').hex(),
                owner=ui.owner(), focused=True, method='native XTEST Unicode keysyms; no clipboard')


def act(ui, op, args):
    if op == 'view':
        return _view(ui, args)
    if op == 'loading':
        def pending():
            view = _sample(ui)
            if not view:
                return None
            loading = [c for c in view['controls'] if c['name'] == WAIT or c['text'] == WAIT]
            if not any(c['inside'] for c in loading):
                return None
            assert not view['rows'] and not view['quick'] and not view['search'] and not view['count']
            assert not any(c['name'] in EMPTY for c in view['controls']), 'Unreturned first GET is not confirmed empty'
            return view
        return ui.wait(pending, 'visible loading before the real first GET is delivered')
    if op == 'title-plus':
        ui.click(NEW, kind='explicit-title-plus')
        return True
    if op == 'menu':
        previous = set(ui.windows())
        ui.click(ACTIONS, kind='open-window-actions-only')
        # GX maps this menu as its own native popup, outside the Todo AT-SPI subtree.
        def mapped():
            xid = _one(list(set(ui.windows()) - previous), 'Todo actions popup')
            return ui.window_info(xid) if xid else None
        return ui.wait(mapped, 'owned Todo actions popup')
    if op == 'expand-menu':
        ui.action('choose-window-menu-filter', 'key', '--clearmodifiers', '--delay', 80, 'Down', 'Return')
        return True
    if op == 'collapse':
        ui.click(COLLAPSE, kind='collapse-filters-only')
        return True
    if op in ('quick', 'find', 'escape'):
        key = {'quick': 'ctrl+n', 'find': 'ctrl+f', 'escape': 'Escape'}[op]
        ui.action('explicit-' + op, 'key', '--clearmodifiers', key)
        return True
    if op == 'insert':
        return _insert(ui, args['field'], args['text'])
    if op == 'submit':
        node = _field(ui, args['field'])
        assert node.text == args['text'] and node.states & FOCUSED
        button = ui.find('添加' if args['field'] == QUICK else '确定', enabled=True)
        intent = dict(ownerId=ui.owner(), field=args['field'], text=node.text, addButton=button.name)
        ui.action('explicit-enter-to-add', 'key', '--clearmodifiers', 'Return', captured=intent)
        return intent
    if op == 'check-first':
        view = _view(ui, args)
        first = view['rows'][0]
        assert first['id'] == args['id'] and first['text'] == WALK and not first['done']
        captured = dict(ownerId=args['snapshot']['owner']['hostId'],
                        **{key: first[key] for key in ('id', 'revision', 'text', 'done')})
        ui._click_node(ui.row_control(first['id'], 'checkbox', enabled=True), 'explicit-native-checkbox', captured=captured)
        return captured
    raise ValueError(op)


def _capture(lab, actor, peer, state, label, reference, view):
    getter = peer.select_owner()
    assert getter['method'] == 'GET' and getter['path'] == ROUTE and getter['http'] == 200
    assert getter['response'] == dict(ok=True, snapshot=state['todo'])
    photo = lab.photo(actor, label)
    if reference == '005':
        assert view['formWindow'] and photo['window']['id'] == view['formWindow']['id'] != view['window']['id']
    if reference != '005':
        assert photo['width'] == 320
        with Image.open(OUTPUT / photo['file']) as image:
            assert image.mode in ('RGB', 'RGBA')
            dominant = max(image.getcolors(image.width * image.height), key=lambda item: item[0])[1][:3]
        assert max(dominant) < 128, 'The captured Todo panel is not actually dark'
        photo['dominantRgb'] = list(dominant)
    return lab.save(label + '-evidence', dict(reference=REFERENCES[reference], photo=photo,
                    authenticatedGet=getter, nativePosts=state['posts'], ui=view))


def run(lab):
    initial = lab.start_host()
    assert initial['todo']['items'] == [] and initial['posts'] == [] and initial['portal']['items'] == []
    owner = initial['todo']['owner']
    peer = _Peer(SimpleNamespace(endpoint=initial['origin'] + ROUTE,
                                launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
    lab.save('independent-login', peer.login())
    assert peer.select_owner()['response'] == dict(ok=True, snapshot=initial['todo'])
    state, captures, gestures = initial, {}, []
    with ReadGate(lab.url) as gate:
        gate.arm('hold')
        lab.url = gate.upstream._replace(netloc=f'127.0.0.1:{gate.port}').geturl()
        previous = {key: os.environ.get(key) for key in SCALE}
        try:
            os.environ.update(SCALE)
            actor = lab.open('Presentation', '--todo', locale='zh_CN.UTF-8', scheme='dark')
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        assert actor.identity['locale'] == 'zh_CN.UTF-8' and actor.identity['codeset'] == 'UTF-8'
        assert actor.identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']
        try:
            def view(label, **args):
                value = actor.call('view', snapshot=state['todo'], **args)
                return lab.save(label + '-window', value)

            def quiet(label):
                nonlocal state
                state = _boundary(lab, label, state)

            def gesture(op, **args):
                value = actor.call(op, **args)
                gestures.append(dict(op=op, args=args, result=value))
                return value

            def shot(label, ref, shown):
                captures[ref] = _capture(lab, actor, peer, state, label, ref, shown)

            assert gate.held.wait(7), 'The first desktop GET did not reach the real Host'
            lab.save('first-get-held-window', actor.call('loading'))
            held = lab.observe()
            assert held['todo'] == initial['todo'] and held['posts'] == []
            assert held['desktopReads'] == [dict(sequence=1, status=200)]
            assert gate.ledger() == [dict(sequence=1, upstream=200, delivered=None, ids=[])]
            lab.save('first-get-held-host', dict(observed=held, delivery=gate.ledger()))
            gate.arm('pass')
            lab.wait(lambda: gate.ledger()[0]['delivered'] == 200, 'real first GET delivered')
            quiet('confirmed-empty-zero-post')
            shot('004-confirmed-empty', '004', view('004-confirmed-empty'))

            gesture('title-plus')
            shown = view('005-title-plus-open', form='', focus=FORM)
            quiet('title-plus-open-zero-post')
            shot('005-title-plus-open', '005', shown)
            gesture('insert', field=FORM, text=NOTE)
            view('dialog-unsubmitted-draft', form=NOTE, focus=FORM)
            quiet('dialog-typing-zero-post')
            gesture('escape')
            view('dialog-escape-restores-title', focus=NEW)
            quiet('dialog-escape-zero-post')

            lab.save('window-menu', gesture('menu'))
            quiet('window-menu-open-zero-post')
            gesture('expand-menu')
            view('menu-opens-filters', filters=True, focus=SEARCH)
            quiet('menu-filter-open-zero-post')
            gesture('insert', field=SEARCH, text=WALK)
            view('filter-only-empty', filters=True, query=WALK, focus=SEARCH)
            quiet('filter-typing-zero-post')
            gesture('collapse')
            view('filters-collapse-without-editor', focus=NEW)
            quiet('filter-collapse-zero-post')

            gesture('quick')
            view('ctrl-n-explicit-empty-editor', quick='', focus=QUICK)
            gesture('insert', field=QUICK, text=WALK)
            view('quick-unsent-draft', quick=WALK, focus=QUICK)
            quiet('quick-draft-zero-post')
            gesture('find')
            view('ctrl-f-with-quick-draft', quick=WALK, filters=True, focus=SEARCH)
            quiet('ctrl-f-zero-post')
            gesture('escape')
            view('escape-dismisses-filter-first', quick=WALK, focus=QUICK)
            quiet('filter-escape-preserves-draft-zero-post')
            gesture('escape')
            view('escape-collapses-unsent-editor', focus=NEW)
            quiet('quick-escape-zero-post')

            gesture('title-plus')
            view('resumed-separate-dialog-draft', form=NOTE, focus=FORM)
            quiet('dialog-draft-restoration-zero-post')
            intent = gesture('submit', field=FORM, text=NOTE)
            assert intent['ownerId'] == owner['hostId']
            state = _boundary(lab, 'explicit-resumed-dialog-add', state, dict(op='add', owner=owner, text=NOTE))
            note = state['todo']['items'][0]
            view('dialog-success-closes-without-quick-editor')

            gesture('quick')
            view('ctrl-n-restores-original-quick-draft', quick=WALK, focus=QUICK)
            quiet('quick-draft-restoration-zero-post')
            intent = gesture('submit', field=QUICK, text=WALK)
            assert intent['ownerId'] == owner['hostId']
            state = _boundary(lab, 'explicit-restored-quick-add', state, dict(op='add', owner=owner, text=WALK))
            walk = state['todo']['items'][0]
            assert [r['text'] for r in state['todo']['items']] == [WALK, NOTE]
            assert _row(state['todo'], note['id']) == note and walk['id'] != note['id']
            shot('009-two-full-pending-rows', '009', view('009-two-full-pending-rows'))

            captured = gesture('check-first', snapshot=state['todo'], id=walk['id'])
            assert captured == dict(ownerId=owner['hostId'], id=walk['id'], revision=1, text=WALK, done=False)
            state = _boundary(lab, 'explicit-first-native-checkbox', state,
                              dict(op='update', owner=owner, id=walk['id'], expectedRevision=walk['revision'], patch={'done': True}))
            assert _row(state['todo'], note['id']) == note
            assert [(r['id'], r['revision'], r['done']) for r in state['todo']['items']] == [
                (walk['id'], 2, True), (note['id'], 1, False)]
            shot('010-first-completed-second-pending', '010', view('010-first-completed-second-pending'))

            gesture('find')
            gesture('insert', field=SEARCH, text=WALK)
            view('real-rows-filter-without-write', filters=True, query=WALK, focus=SEARCH)
            quiet('real-rows-filter-zero-post')
            gesture('collapse')
            view('collapse-restores-both-real-rows', focus=NEW)
            quiet('real-rows-collapse-zero-post')
            gesture('quick')
            view('successful-add-cleared-quick-draft', quick='', focus=QUICK)
            gesture('escape')
            view('idle-again', focus=NEW)
            quiet('fresh-quick-and-escape-zero-post')
        finally:
            lab.close(actor)
        quiet('normal-close-zero-post')
        reads = gate.ledger()
        assert len(reads) == len(state['desktopReads']) and all(
            r['sequence'] == g['sequence'] and r['status'] == g['upstream'] == g['delivered'] == 200
            for r, g in zip(state['desktopReads'], reads))
        lab.save('desktop-authenticated-get-ledger', dict(nativeGets=state['desktopReads'], delivery=reads))
        final = lab.stop_host()
    assert final['todo'] == state['todo'] and final['portal'] == initial['portal'] and final['posts'] == state['posts']
    assert len(final['posts']) == 3, 'Only two explicit adds and one native checkbox may write'
    lab.save('native-user-intents', gestures)
    return dict(owner=owner, ids=dict(first=walk['id'], second=note['id']), captures=captures,
                finalSnapshot=final['todo'], postCount=3, locale='zh_CN.UTF-8', scheme='dark', dpi=96,
                hostInputs=initial['inputs'], hostVersions=initial['versions'],
                supplementalCases=dict(refusal='todo_contracts/run.py f050_done_conflict',
                    draftOwnerTransfer='todo_contracts/run.py todo_draft_owner',
                    readError='todo_contracts/run.py todo_readstate',
                    lostWrite='todo_authority/run-isolated.sh --ack-loss (host.mjs hold-next-reply/drop-held-reply)'))
