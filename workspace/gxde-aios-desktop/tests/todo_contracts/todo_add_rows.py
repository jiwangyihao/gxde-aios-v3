"""Installed Todo add-dialog/row witness; all mutations originate in physical X11 input."""
from hashlib import sha256
from html import escape
import json
import os
import re
from types import SimpleNamespace

from PIL import Image

from f050 import ROW_FIELDS, _projection, _row
from f136 import ROUTE, _Peer, _boundary
from f136_ui import RowReader, _control
from readstate_gate import ReadGate
from run import OUTPUT, PROFILE
from todo_authority.actor import Client, FOCUSED
from todo_edit_conflict.ui import run as native
from todo_list_presentation import SCALE, _inside, _one

NEW, FORM, QUICK = '新建待办', '新待办内容', '新的待办内容'
WALK, NOTE = '散步十分钟', '整理一页笔记'
REFERENCE_COMMIT = 'f7f8afdac9c086f98daea366fc52297bb48f63c9'
REFERENCES = {
    '005': ('005-todo-add-dialog.png', 'b5d1195bed6b4b657648fd455a9860ba4e225882a0e2503685ead08078531e43', [320, 82]),
    '008': ('008-todo-add-complete-synthetic-text.png', '509b0e713806c08d59cd8879c2aa9b1ef6fc81484a5fb928edb16d6ed0fccf97', [320, 82]),
    '009': ('009-todo-two-complete-synthetic-items.png', '0893d3f4c893ce40219e7050a8ebd545b18cec55c9b5cd33ca577c442cc2ef4b', [320, 144]),
    '010': ('010-todo-one-completed-one-pending.png', '234cbf9a96a3ed192313a386bb681fbe45ea100725924977efdbcbc28bd9de2a', [320, 144]),
}


def _rect(window):
    return [window['geometry'][key] for key in ('x', 'y', 'width', 'height')]


def _named(ui, nodes, name, roles=None):
    return _one([node for node in nodes if node.name == name
                 and (roles is None or ui.access.roles[node.name, node.rect] in roles)], name)


def _native(ui, xid):
    return dict(window=ui.window_info(xid),
                properties=native('xprop', '-id', xid, 'WM_TRANSIENT_FOR', '_NET_WM_WINDOW_TYPE', '_NET_WM_PID'),
                activeWindow=native('xdotool', 'getactivewindow'),
                keyboardWindow=native('xdotool', 'getwindowfocus'))


def _click(ui, control, kind, **details):
    assert control['enabled'] and control['rect'][2] > 0 and control['rect'][3] > 0
    x, y, w, h = control['rect']
    ui.action(kind, 'mousemove', x+w//2, y+h//2, 'click', 1,
              accessibleName=control['name'], role=control['role'], rect=control['rect'], **details)


def attach(ui, owner):
    ui.access.close()
    ui.access = RowReader(ui.proc.pid)
    ui.todo_window = ui.wait(lambda: _one([x for x in ui.windows() if re.fullmatch(
        r'待办 · GXDE AIOS(?: [—–-] .+)?', native('xdotool', 'getwindowname', x))], 'installed Todo XID'),
        'installed --todo window')
    ui.find('共享所有者：' + owner)
    ui.find(NEW, enabled=True)
    assert ui.owner() == owner
    ui.add_rows_owner = owner
    assert all(os.environ.get(key) == value for key, value in SCALE.items())
    dpi = re.search(r'resolution:\s*(\d+)x(\d+) dots per inch', native('xdpyinfo'))
    assert dpi and dpi.groups() == ('96', '96'), 'Private X11 seat is not 96 DPI'
    ui.add_rows_dpi = dict(x11=[96, 96], qt=SCALE)
    ui.action('activate-installed-todo', 'windowactivate', '--sync', ui.todo_window)
    window = ui.window_info(ui.todo_window)
    assert window['geometry']['width'] == 320, 'The installed Todo must open at 320px without resizing'
    return dict(window=window, ownerId=owner, dpi=ui.add_rows_dpi)


def _sample(ui):
    nodes = ui.access.nodes()
    window = ui.window_info(ui.todo_window)
    rows = Client.rows(ui, nodes)
    for row in rows:
        source = _one([n for n in nodes if n.description == row['accessibleDescription']], row['id'])
        ref = ui.access.ref(source)
        children = [n for n in nodes if ref in ui.access.ancestors(n)]
        label = _one([n for n in children if (n.name == row['text'] or n.text == row['text'])
                      and ui.access.roles[n.name, n.rect] in ('label', 'static', 'text')], 'row text ' + row['id'])
        checkbox = _one([n for n in children if ui.access.roles[n.name, n.rect] == 'check box'], 'row checkbox')
        remove = _named(ui, children, '删除待办：' + row['text'], ('push button',))
        if not label or not checkbox:
            return None  # A real model replacement may straddle the read-only traversal.
        row.update(role=ui.access.roles[source.name, source.rect], accessible=list(ref),
                   label=_control(ui, label), checkbox=_control(ui, checkbox),
                   delete=_control(ui, remove) if remove else None)
    controls = [_control(ui, n) for n in nodes]
    return dict(window=window, rect=_rect(window), rows=rows, controls=controls,
                rowPitch=[b['rect'][1] - a['rect'][1] for a, b in zip(rows, rows[1:])],
                dpi=ui.add_rows_dpi, ownerId=ui.owner(nodes),
                activeWindow=native('xdotool', 'getactivewindow'),
                keyboardWindow=native('xdotool', 'getwindowfocus'))


def _list(ui, args):
    snapshot, quick = args['snapshot'], args.get('quick')

    def observed():
        view = _sample(ui)
        if (not view or view['ownerId'] != snapshot['owner']['hostId']
                or _projection(dict(items=view['rows'])) != _projection(snapshot)):
            return None
        field = _one([c for c in view['controls'] if c['name'] == QUICK], QUICK)
        if (field is not None) != (quick is not None) or (field and field['text'] != quick):
            return None
        if any(c['name'] == FORM for c in view['controls']):
            return None
        if view['activeWindow'] != ui.todo_window:
            return None
        focus = args.get('focus')
        if focus and not any(c['name'] == focus and c['focused'] for c in view['controls']):
            return None
        for row in view['rows']:
            assert row['role'] == 'list item' and row['checked'] == row['done']
            assert _inside(view['rect'], row['rect']), 'A full ID-bearing row is clipped'
            for key in ('label', 'checkbox', 'delete'):
                if row[key]:
                    assert _inside(row['rect'], row[key]['rect']), 'A row hit target escapes its captured ID'
            if not row['checkbox']['enabled'] or row['checkbox']['checked'] != row['done']:
                return None
        for first, second in zip(view['rows'], view['rows'][1:]):
            assert first['rect'][1] + first['rect'][3] <= second['rect'][1], 'Full row hit rectangles overlap'
        if args.get('focusId'):
            row = _row(dict(items=view['rows']), args['focusId'])
            if not any(c['focused'] and row['accessible'] in c['ancestors'] for c in view['controls']):
                return None
        if args.get('hoverId'):
            row = _row(dict(items=view['rows']), args['hoverId'])
            if not row['delete'] or not row['delete']['enabled']:
                return None
        if args.get('compact'):
            assert len(view['rows']) == 2 and view['rect'][2:] == [320, 144], 'Two-row List XID must be 320x144'
            assert view['rowPitch'] == [40], 'The actual native row-to-row pitch must be 40px'
        return view

    return ui._settled(observed, 'real ordered rows, complete hit rectangles, check states and native focus')


def _dialog(ui, text):
    def observed():
        xid = _one([x for x in ui.windows() if x != ui.todo_window
                    and native('xdotool', 'getwindowname', x).startswith(NEW)], 'new-entry XID')
        if not xid:
            return None
        surface = _native(ui, xid)
        rect = _rect(surface['window'])
        assert rect[2:] == [320, 82], 'New entry is not an independent 320x82 client XID'
        parent = re.search(r'window id # (0x[0-9a-fA-F]+)', surface['properties'])
        assert parent and int(parent[1], 16) == int(ui.todo_window), 'New entry is not transient for its own Todo XID'
        nodes = ui.access.nodes()
        field = _named(ui, nodes, FORM, ('text', 'entry'))
        confirm = _named(ui, nodes, '确定', ('push button',))
        cancel = _named(ui, nodes, '取消', ('push button',))
        if not field or not confirm or not cancel or field.text != text or not field.states & FOCUSED:
            return None
        if surface['activeWindow'] != xid or surface['keyboardWindow'] != xid:
            return None
        controls = {key: _control(ui, n) for key, n in (('field', field), ('confirm', confirm), ('cancel', cancel))}
        assert all(_inside(rect, c['rect']) for c in controls.values()), 'Input or a visible button lies outside the real dialog'
        assert field.enabled and cancel.enabled and (not text or confirm.enabled)
        a, b = controls['confirm']['rect'], controls['cancel']['rect']
        assert a[0]+a[2] <= b[0] or b[0]+b[2] <= a[0], 'Confirm and Cancel do not have separate visible hit rectangles'
        return dict(surface, rect=rect, parentWindow=ui.window_info(ui.todo_window), dpi=ui.add_rows_dpi,
                    ownerId=ui.add_rows_owner, **controls,
                    nativeControls=[_control(ui, n) for n in nodes if _inside(rect, n.rect)])
    return ui._settled(observed, 'own transient new-entry XID, focused native text field and two visible buttons')


def _insert(ui, name, text):
    field = ui.find(name, enabled=True)
    assert ui.access.roles[field.name, field.rect] in ('text', 'entry')
    ui._click_node(field, 'focus-native-draft')
    ui.action('select-native-draft', 'key', '--clearmodifiers', 'ctrl+a', accessibleName=name)
    ui.action('type-native-unicode', 'key', '--clearmodifiers', '--delay', 25,
              *([f'U{ord(c):04X}' for c in text] or ['BackSpace']),
              accessibleName=name, expectedUtf8Hex=text.encode('utf-8').hex())
    field = ui.wait(lambda: n if (n := ui.find(name, enabled=True)).text == text and n.states & FOCUSED else None,
                    'exact full Unicode text and native input focus')
    return dict(control=_control(ui, field), utf8Hex=field.text.encode('utf-8').hex(),
                method='physical XTEST Unicode keysyms; no EditableText, clipboard or model injection')


def _capture_ready(ui, xid):
    surface = _native(ui, xid)
    assert surface['activeWindow'] == xid, 'Never pass a parent screenshot off as the new-entry dialog'
    nodes = ui.access.nodes()
    assert not any(ui.access.roles[n.name, n.rect] == 'tool tip' for n in nodes), 'A tooltip obscures the capture'
    mapped = [dict(window=ui.window_info(x), properties=native('xprop', '-id', x, '_NET_WM_WINDOW_TYPE'))
              for x in ui.windows()]
    assert all('_NET_WM_WINDOW_TYPE_TOOLTIP' not in w['properties'] for w in mapped), 'Native tooltip is still mapped'
    return dict(surface, mappedWindows=mapped, tooltipFree=True,
                pointer=native('xdotool', 'getmouselocation', '--shell'))


def _hover(ui, args):
    before = _list(ui, args)
    row = _row(dict(items=before['rows']), args['id'])
    # Move focus using the real keyboard: the title button's keyboard tooltip can cover row one.
    ui.focus_row_control(row['id'], 'checkbox')
    x, y, w, h = row['label']['rect']
    ui.action('hover-visible-row-label', 'mousemove', x+w//2, y+h//2, id=row['id'], revision=row['revision'])
    after = _list(ui, dict(args, hoverId=row['id']))
    return dict(after, captureReady=_capture_ready(ui, ui.todo_window))


def _captured(view, ident):
    row = _row(dict(items=view['rows']), ident)
    return dict(ownerId=view['ownerId'], **{key: row[key] for key in ROW_FIELDS})


def _confirmation(ui):
    captured = ui.add_rows_delete

    def observed():
        nodes = ui.access.nodes()
        dialog = _named(ui, nodes, '删除待办', ('dialog',))
        if not dialog:
            return None
        children = [n for n in nodes if ui.access.ref(dialog) in ui.access.ancestors(n)]
        target = _one([n for n in children if n.name == captured['text'] or n.text == captured['text']], 'delete text')
        confirm = _named(ui, children, '删除', ('push button',))
        cancel = _named(ui, children, '取消', ('push button',))
        if not target or not confirm or not cancel or not confirm.enabled or not cancel.enabled:
            return None
        controls = {key: _control(ui, n) for key, n in (('dialog', dialog), ('target', target),
                                                       ('confirm', confirm), ('cancel', cancel))}
        assert all(_inside(dialog.rect, n.rect) for n in (target, confirm, cancel)), 'Delete confirmation is clipped'
        window = ui.window_info(native('xdotool', 'getactivewindow'))
        assert _inside(_rect(window), dialog.rect)
        return dict(window=window, captured=captured, **controls,
                    identityEvidence='physical trailing control under the captured ID/revision ListItem')
    return ui._settled(observed, 'single-row delete confirmation with original text and two visible buttons')


def act(ui, op, args):
    if op == 'list':
        return _list(ui, args)
    if op == 'title-plus':
        assert ui.owner() == args['snapshot']['owner']['hostId']
        ui.click(NEW, kind='physical-title-plus')
        view = _dialog(ui, args['text'])
        ui.add_rows_dialog = view['window']['id']
        return view
    if op == 'insert':
        return _insert(ui, args['field'], args['text'])
    if op == 'dialog':
        return _dialog(ui, args['text'])
    if op == 'dismiss-draft':
        before = _dialog(ui, args['text'])
        if args['method'] == 'button':
            _click(ui, before['cancel'], 'physical-cancel-new-entry')
        else:
            assert args['method'] == 'Escape'
            ui.action('physical-escape-new-entry', 'key', '--clearmodifiers', 'Escape')
        ui.wait(lambda: before['window']['id'] not in ui.windows(), 'new-entry XID withdrawn')
        return dict(before=before, after=_list(ui, dict(args, focus=NEW)))
    if op == 'submit':
        before = _dialog(ui, args['text'])
        captured = dict(ownerId=before['ownerId'], text=before['field']['text'],
                        field=before['field'], dialog=before['window'], method=args['method'])
        if args['method'] == 'button':
            _click(ui, before['confirm'], 'physical-native-confirm', captured=captured)
        else:
            assert args['method'] == 'Return' and before['field']['focused']
            ui.action('physical-native-enter', 'key', '--clearmodifiers', 'Return', captured=captured)
        return captured
    if op == 'acknowledged-close':
        ui.wait(lambda: ui.add_rows_dialog not in ui.windows(), 'host-acknowledged new-entry XID closure')
        return _list(ui, dict(args, focus=NEW))
    if op == 'quick':
        ui.action('physical-ctrl-n', 'key', '--clearmodifiers', 'ctrl+n')
        return _list(ui, dict(args, focus=QUICK))
    if op == 'quick-escape':
        ui.action('physical-quick-escape', 'key', '--clearmodifiers', 'Escape')
        return _list(ui, dict(args, focus=NEW))
    if op == 'hover':
        return _hover(ui, args)
    if op == 'press-row':
        before = _list(ui, args)
        row = _row(dict(items=before['rows']), args['id'])
        assert args['control'] in ('body', 'checkbox')
        target = row['label' if args['control'] == 'body' else 'checkbox']
        x, y, w, h = target['rect']
        point = [x+w//2, y+h//2]
        if args['control'] == 'body':
            for control in (row['checkbox'], row['delete']):
                assert control is None or not _inside(control['rect'], [*point, 1, 1]), 'Body press hit a different control'
        captured = _captured(before, row['id'])
        ui.add_rows_press = dict(captured=captured, control=args['control'], point=point, target=target)
        ui.action('physical-row-press', 'mousemove', *point, 'mousedown', 1, **ui.add_rows_press)
        return dict(ui.add_rows_press, before=before, held=_list(ui, args))
    if op == 'release-row':
        press = ui.add_rows_press
        ui.action('physical-row-release-once', 'mouseup', 1, **press)
        ui.add_rows_press = None
        return press
    if op == 'delete-open':
        before = _hover(ui, args)
        row = _row(dict(items=before['rows']), args['id'])
        ui.add_rows_delete = _captured(before, row['id'])
        _click(ui, row['delete'], 'physical-trailing-delete', captured=ui.add_rows_delete)
        return _confirmation(ui)
    if op == 'delete-cancel':
        before = _confirmation(ui)
        _click(ui, before['cancel'], 'physical-cancel-delete', captured=before['captured'])
        after = _list(ui, dict(args, focusId=before['captured']['id']))
        assert not any(c['role'] == 'dialog' and c['name'] == '删除待办' for c in after['controls'])
        return dict(before=before, after=after)
    if op == 'delete-confirm':
        before = _confirmation(ui)
        _click(ui, before['confirm'], 'physical-confirm-duplicate-id-delete', captured=before['captured'])
        return before['captured']
    if op == 'menu-open':
        key = args['key']
        assert key in ('Menu', 'shift+F10', 'pointer')
        if key != 'pointer':
            ui.focus_row_control(args['id'], 'checkbox')
        before = _list(ui, dict(args, **({'focusId': args['id']} if key != 'pointer' else {})))
        captured = _captured(before, args['id'])
        previous = set(ui.windows())
        if key == 'pointer':
            x, y, w, h = _row(dict(items=before['rows']), args['id'])['label']['rect']
            ui.action('physical-row-context-menu', 'mousemove', x+w//2, y+h//2, 'click', 3, captured=captured)
        else:
            ui.action('physical-row-menu-key', 'key', '--clearmodifiers', key, captured=captured)
        def mapped():
            xid = _one(list(set(ui.windows()) - previous), 'row management popup')
            return _native(ui, xid) if xid else None
        menu = ui.wait(mapped, 'real native row management popup')
        # GX can map its menu as a generic Qt popup. Its real operation below, not an EWMH label, identifies it.
        assert menu['window']['pid'] == ui.proc.pid and menu['window']['id'] not in previous
        ui.add_rows_menu = dict(surface=menu, captured=captured, key=key)
        return dict(before=before, **ui.add_rows_menu)
    if op == 'menu-edit-cancel':
        origin = ui.add_rows_menu
        captured = origin['captured']
        ui.action('select-edit-in-real-row-menu', 'key', '--clearmodifiers', 'Down', 'Return', captured=captured)
        def original_editor():
            editor = ui.editor()
            return editor if editor['open'] and editor['draft'] == captured['text'] and editor['saveEnabled'] else None
        editor = ui.wait(original_editor, 'Edit from the captured native row menu')
        assert origin['surface']['window']['id'] not in ui.windows()
        control = _control(ui, ui.find('取消', enabled=True))
        _click(ui, control, 'cancel-editor-without-writing', captured=captured)
        return dict(origin=origin, editor=editor, after=_list(ui, dict(args, focusId=captured['id'])))
    if op == 'menu-escape':
        origin = ui.add_rows_menu
        ui.action('physical-escape-management', 'key', '--clearmodifiers', 'Escape', captured=origin['captured'])
        ui.wait(lambda: origin['surface']['window']['id'] not in ui.windows(), 'original management popup dismissed')
        return dict(origin=origin, after=_list(ui, args))
    if op == 'capture-ready':
        return _capture_ready(ui, args['xid'])
    if op == 'input-audit':
        assert all(a['argv'][1] in ('windowactivate', 'mousemove', 'key', 'mouseup') for a in ui.actions)
        return dict(qtPid=ui.proc.pid, actions=ui.actions,
                    journal=str((ui.proof / 'primary-qt-actions.jsonl').relative_to(OUTPUT)),
                    input='physical XTEST only; AT-SPI reads only; no resize or business setters')
    raise ValueError(op)


def _disk(state):
    path = PROFILE / 'owner/dsh/gxde/todo/state.json'
    if not path.exists():
        assert state['todo']['items'] == [], 'Authoritative rows exist without their real durable file'
        return dict(path=str(path), exists=False, sha256=None)
    raw = path.read_bytes()
    value = json.loads(raw)
    assert value['version'] == 1 and value['users'] == state['todo']['items'], 'Real disk and real Host GET disagree'
    assert all(value[key] == [] for key in ('agents', 'links', 'imports')), 'Todo wrote a second namespace'
    return dict(path=str(path), exists=True, sha256=sha256(raw).hexdigest(), bytes=len(raw), contents=value)


def _capture(lab, actor, label, view, proof, reference=None):
    xid = view['window']['id']
    before = actor.call('capture-ready', xid=xid)
    photo = lab.photo(actor, label)
    assert photo['window']['id'] == xid and [photo['width'], photo['height']] == _rect(view['window'])[2:]
    with Image.open(OUTPUT / photo['file']) as image:
        assert image.mode in ('RGB', 'RGBA')
        dominant = max(image.getcolors(image.width * image.height), key=lambda item: item[0])[1][:3]
    if 'parentWindow' in view:  # The independent native entry form uses the fixture's light system palette.
        assert min(dominant) > 192, 'Expected the light entry dialog, not the dark Todo panel'
    else:
        assert max(dominant) < 128, 'Expected the dark Todo panel'
    source = None
    if reference is not None:
        filename, digest, pixels = REFERENCES[reference]
        assert [photo['width'], photo['height']] == pixels
        source = dict(file=filename, sourceCommit=REFERENCE_COMMIT, sha256=digest, pixels=pixels,
                      provenance='original reference metadata; not a candidate screenshot')
    return lab.save(label + '-evidence', dict(sourceReference=source, candidate=dict(photo, dominantRgb=list(dominant)),
                    ui=view, authority=proof, beforeCapture=before,
                    afterCapture=actor.call('capture-ready', xid=xid)))


def _gallery(lab, captures):
    states, panels = [], []
    for label, evidence in captures.items():
        view, candidate, source = evidence['ui'], evidence['candidate'], evidence['sourceReference']
        metrics = dict(window=view['window'], dpi=view.get('dpi'), rowPitch=view.get('rowPitch', []),
                       rows=[dict(id=r['id'], revision=r['revision'], text=r['text'], done=r['done'],
                                  checked=r['checked'], rowRect=r['rect'], labelRect=r['label']['rect'],
                                  labelName=r['label']['name'], labelText=r['label']['text'],
                                  checkboxRect=r['checkbox']['rect'], checkboxRole=r['checkbox']['role'])
                             for r in view.get('rows', [])],
                       field=view.get('field'), confirm=view.get('confirm'), cancel=view.get('cancel'))
        proof = label + '-evidence.json'
        states.append(dict(label=label, sourceReference=source, candidate=candidate, metrics=metrics, evidence=proof))
        source_name = (f"{source['sourceCommit']}:{source['file']}" if source
                       else 'Supplemental native state; no original reference assigned')
        panels.append('<section><h2>' + escape(label) + '</h2><p>Original source: <code>'
                      + escape(source_name) + '</code></p><p>Installed candidate: <code>'
                      + escape(candidate['file']) + '</code></p><img src="' + escape(candidate['file'], quote=True)
                      + '" width="' + str(candidate['width']) + '" height="' + str(candidate['height'])
                      + '" alt="' + escape(label, quote=True) + '"><p><a href="' + proof
                      + '">Native geometry, AT-SPI, disk, authenticated GET and POST evidence</a></p><pre>'
                      + escape(json.dumps(metrics, ensure_ascii=False, indent=2)) + '</pre></section>')
    lab.save('capture-gallery', dict(case=lab.case, states=states))
    html = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Installed Todo add/rows</title>'
            '<style>body{background:#171719;color:#eee;font:14px sans-serif;margin:24px}'
            'section{border-top:1px solid #555;padding:20px 0}pre{white-space:pre-wrap}'
            'a{color:#9cc9ff}code{overflow-wrap:anywhere}img{display:block}</style>'
            '<h1>Installed --todo · 中文 · dark · 96 DPI</h1>'
            '<p>Unscaled real client-XID captures. Source metadata is never presented as candidate output.</p>'
            + ''.join(panels) + '</html>')
    (OUTPUT / 'capture-gallery.html').write_text(html, encoding='utf-8')
    return dict(html='capture-gallery.html', json='capture-gallery.json')


def run(lab):
    duplicate = lab.case == 'todo_add_rows_duplicates'
    initial = lab.start_host()
    assert initial['todo']['items'] == [] and initial['posts'] == [] and initial['portal']['items'] == []
    owner = initial['todo']['owner']
    peer = _Peer(SimpleNamespace(endpoint=initial['origin'] + ROUTE,
                                launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
    lab.save('independent-login', peer.login())
    state, disk, captures, gestures = initial, _disk(initial), {}, []

    def boundary(label, request=None):
        nonlocal state, disk
        before, previous_disk = state, disk
        state = _boundary(lab, label, before, request)
        disk = _disk(state)
        if request is None:
            assert disk == previous_disk, label + ': a read, draft or cancellation rewrote durable state'
        else:
            assert disk['sha256'] != previous_disk['sha256'], 'Admitted physical mutation did not reach real disk'
        getter = peer.select_owner()
        assert getter['method'] == 'GET' and getter['path'] == ROUTE and getter['http'] == 200
        assert getter['response'] == dict(ok=True, snapshot=state['todo'])
        return lab.save(label + '-authority', dict(host=state, authenticatedGet=getter, disk=disk,
                        previousDiskSha256=previous_disk['sha256'], postDelta=len(state['posts'])-len(before['posts']),
                        expectedRequest=request))

    with ReadGate(lab.url) as gate:
        # Pass through genuine DSH responses unchanged; only mark and observe desktop GETs.
        lab.url = gate.upstream._replace(netloc=f'127.0.0.1:{gate.port}').geturl()
        previous = {key: os.environ.get(key) for key in SCALE}
        try:
            os.environ.update(SCALE)
            actor = lab.open('DuplicateRows' if duplicate else 'AddRows', '--todo', locale='zh_CN.UTF-8', scheme='dark')
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        assert actor.identity['locale'] == 'zh_CN.UTF-8' and actor.identity['codeset'] == 'UTF-8'
        assert actor.identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']

        def gesture(label, op, **args):
            value = actor.call(op, **args)
            gestures.append(dict(label=label, op=op, args=args, result=value))
            return lab.save(label + '-ui', value)

        def view(label, **args):
            return lab.save(label + '-ui', actor.call('list', snapshot=state['todo'], **args))

        def shot(label, shown, proof, reference=None):
            captures[label] = _capture(lab, actor, label, shown, proof, reference)

        try:
            boundary('installed-native-login-zero-write')
            shown = gesture('new-entry-empty', 'title-plus', snapshot=state['todo'], text='')
            proof = boundary('title-plus-zero-write')
            shot('duplicate-empty-dialog' if duplicate else '005-empty-new-entry', shown, proof,
                 None if duplicate else '005')
            # The real Host prepends. Add NOTE first so the requested final visual order is WALK, NOTE.
            first_text = WALK if duplicate else NOTE
            gesture('first-full-text', 'insert', field=FORM, text=first_text)
            shown = gesture('first-draft-visible', 'dialog', text=first_text)
            proof = boundary('first-draft-zero-write')
            shot('duplicate-first-draft' if duplicate else '008-full-note-draft', shown, proof,
                 None if duplicate else '008')
            gesture('physical-cancel-preserves-draft', 'dismiss-draft', snapshot=state['todo'], text=first_text, method='button')
            boundary('physical-cancel-zero-write')
            gesture('cancelled-draft-restored', 'title-plus', snapshot=state['todo'], text=first_text)
            boundary('cancelled-draft-reopen-zero-write')
            gesture('escape-preserves-draft', 'dismiss-draft', snapshot=state['todo'], text=first_text, method='Escape')
            boundary('escape-zero-write')
            gesture('escaped-draft-restored', 'title-plus', snapshot=state['todo'], text=first_text)
            boundary('escaped-draft-reopen-zero-write')
            intent = gesture('first-native-submit-button', 'submit', text=first_text, method='button')
            assert intent['ownerId'] == owner['hostId']
            boundary('first-add-exactly-once', dict(op='add', owner=owner, text=first_text))
            bottom = state['todo']['items'][0]
            gesture('first-ack-closes-restores-plus', 'acknowledged-close', snapshot=state['todo'])
            boundary('first-ack-no-resubmit')

            gesture('independent-quick-draft-open', 'quick', snapshot=state['todo'], quick='')
            gesture('independent-quick-draft-text', 'insert', field=QUICK, text=WALK)
            view('independent-quick-draft-visible', quick=WALK, focus=QUICK)
            gesture('independent-quick-draft-hidden', 'quick-escape', snapshot=state['todo'])
            boundary('independent-quick-draft-zero-write')
            gesture('successful-form-cleared', 'title-plus', snapshot=state['todo'], text='')
            gesture('second-full-text', 'insert', field=FORM, text=WALK)
            shown = gesture('second-draft-visible', 'dialog', text=WALK)
            proof = boundary('second-draft-zero-write')
            shot('duplicate-second-draft' if duplicate else 'walk-full-native-draft', shown, proof)
            intent = gesture('second-native-submit-enter', 'submit', text=WALK, method='Return')
            assert intent['ownerId'] == owner['hostId']
            boundary('second-add-exactly-once', dict(op='add', owner=owner, text=WALK))
            top = state['todo']['items'][0]
            assert top['id'] != bottom['id'] and _row(state['todo'], bottom['id']) == bottom
            assert [r['text'] for r in state['todo']['items']] == [WALK, first_text]
            gesture('second-ack-closes-restores-plus', 'acknowledged-close', snapshot=state['todo'])
            gesture('ctrl-n-original-draft-unchanged', 'quick', snapshot=state['todo'], quick=WALK)
            gesture('ctrl-n-draft-collapsed', 'quick-escape', snapshot=state['todo'])
            proof = boundary('two-adds-and-draft-independence')
            shown = gesture('two-rows-first-hover', 'hover', snapshot=state['todo'], id=top['id'], compact=True)
            shot('duplicate-two-pending' if duplicate else '009-two-full-pending-rows', shown, proof,
                 None if duplicate else '009')

            if duplicate:
                assert top['text'] == bottom['text'] == WALK
                assert [(r['revision'], r['done']) for r in state['todo']['items']] == [(1, False), (1, False)]
                pressed = gesture('same-text-second-body-press', 'press-row', snapshot=state['todo'],
                                  id=bottom['id'], control='body', compact=True)
                assert pressed['captured'] == dict(ownerId=owner['hostId'], **{k: bottom[k] for k in ROW_FIELDS})
                boundary('same-text-body-press-zero-write')
                gesture('same-text-second-body-release', 'release-row')
                proof = boundary('same-text-body-exact-id', dict(op='update', owner=owner, id=bottom['id'],
                                 expectedRevision=bottom['revision'], patch={'done': True}))
                assert _row(state['todo'], top['id']) == top, 'The indistinguishable first row changed'
                bottom = _row(state['todo'], bottom['id'])
                assert [(r['id'], r['revision'], r['done']) for r in state['todo']['items']] == [
                    (top['id'], 1, False), (bottom['id'], 2, True)]
                shown = view('same-text-separate-checked-state', compact=True)
                shot('duplicate-second-id-completed', shown, proof)

            pressed = gesture('first-body-press', 'press-row', snapshot=state['todo'], id=top['id'], control='body', compact=True)
            assert pressed['captured'] == dict(ownerId=owner['hostId'], **{k: top[k] for k in ROW_FIELDS})
            boundary('body-press-not-a-write')
            gesture('first-body-release-once', 'release-row')
            proof = boundary('first-body-toggle-exactly-once', dict(op='update', owner=owner, id=top['id'],
                             expectedRevision=top['revision'], patch={'done': True}))
            assert _row(state['todo'], bottom['id']) == bottom
            assert [(r['id'], r['revision'], r['done']) for r in state['todo']['items']] == [
                (top['id'], 2, True), (bottom['id'], bottom['revision'], bottom['done'])]
            shown = gesture('completed-first-row-hover', 'hover', snapshot=state['todo'], id=top['id'], compact=True)
            shot('duplicate-both-completed' if duplicate else '010-first-done-second-pending', shown, proof,
                 None if duplicate else '010')


            shown = gesture('trailing-x-original-id', 'delete-open', snapshot=state['todo'], id=top['id'], compact=True)
            assert shown['captured'] == dict(ownerId=owner['hostId'],
                    **{key: _row(state['todo'], top['id'])[key] for key in ROW_FIELDS})
            proof = boundary('trailing-x-opens-only')
            shot('single-id-delete-confirmation', shown, proof)
            gesture('single-id-delete-cancel', 'delete-cancel', snapshot=state['todo'])
            boundary('single-id-delete-cancel-zero-write')
            for label, key in (('pointer', 'pointer'), ('menu-key', 'Menu'), ('shift-f10', 'shift+F10')):
                gesture(label + '-management-open', 'menu-open', snapshot=state['todo'], id=top['id'], key=key)
                boundary(label + '-management-open-zero-write')
                if key == 'pointer':
                    gesture('pointer-menu-edit-cancel', 'menu-edit-cancel', snapshot=state['todo'])
                else:
                    gesture(label + '-management-escape', 'menu-escape', snapshot=state['todo'])
                boundary(label + '-management-dismiss-zero-write')

            if duplicate:
                survivor = _row(state['todo'], bottom['id'])
                removed = _row(state['todo'], top['id'])
                gesture('same-text-delete-exact-id-open', 'delete-open', snapshot=state['todo'], id=top['id'], compact=True)
                boundary('same-text-delete-open-zero-write')
                captured = gesture('same-text-delete-confirm', 'delete-confirm')
                assert captured['id'] == removed['id'] and captured['revision'] == removed['revision']
                proof = boundary('same-text-delete-exact-id', dict(op='remove', owner=owner, id=removed['id'],
                                 expectedRevision=removed['revision']))
                assert state['todo']['items'] == [survivor], 'Duplicate text deleted or revised the wrong ID'
                shown = gesture('duplicate-survivor', 'hover', snapshot=state['todo'], id=survivor['id'])
                shot('duplicate-original-id-removed', shown, proof)
            else:
                assert _row(state['todo'], bottom['id']) == bottom
            lab.save('native-input-audit', actor.call('input-audit'))
        finally:
            lab.close(actor)
        boundary('normal-close-zero-write')
        reads = gate.ledger()
        assert reads and len(reads) == len(state['desktopReads'])
        assert all(r['sequence'] == g['sequence'] and r['status'] == g['upstream'] == g['delivered'] == 200
                   for r, g in zip(state['desktopReads'], reads))
        lab.save('desktop-authenticated-get-ledger', dict(nativeGets=state['desktopReads'], delivery=reads))
        final = lab.stop_host()
    assert final['todo'] == state['todo'] and final['portal'] == initial['portal'] and final['posts'] == state['posts']
    assert len(final['posts']) == (5 if duplicate else 3), 'Extra submission, retry, completion or cancellation write'
    assert _disk(final) == disk, 'Normal shutdown rewrote authoritative state'
    lab.save('native-user-intents', gestures)
    gallery = _gallery(lab, captures)
    return dict(case=lab.case, owner=owner, ids=dict(first=top['id'], second=bottom['id']), captures=captures,
                finalSnapshot=final['todo'], disk=disk, postCount=len(final['posts']),
                locale='zh_CN.UTF-8', scheme='dark', dpi=96,
                hostInputs=initial['inputs'], hostVersions=initial['versions'],
                gallery=gallery,
                independentDuplicateCase='todo_add_rows_duplicates',
                capturePolicy='real active client XID scanout; distinct sourceReference and candidate filenames')
