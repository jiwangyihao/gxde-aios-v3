"""Installed entryContent: a retained END selection must stay painted when the rail appears."""
from collections import Counter
from itertools import groupby
from types import SimpleNamespace

from PIL import Image

from edit_frame_native import clipboard
from f050 import _row
from f125 import _quiet
from run import OUTPUT
from todo_viewport_forms import ROUTE, _Peer, _boundary, _peer_post
from todo_viewport_forms_ui import (_closed, _contains, _controls, _end_selected, _identity, _key, _one,
                                    _records, _rect, _settled, _snapshot, _window, act as form_act, attach)


def _focused_field(ui):
    value = _snapshot(ui)
    controls, native = value['controls'], value['native']
    found = controls['field'] if controls else None
    if found and found['focused']:
        window, identity = native['form']['window'], native['form']['identity']
        assert identity['presentation'] == 'transient' and identity['accessible'] in found['ancestors']
        assert window['id'] == ui.new_entry_window()['id'] != ui.todo_window
        assert native['activeXid'] == native['inputFocusXid'] == window['id']
        assert _contains(_rect(window['geometry']), found['rect'])
        return found
    return None


def act(ui, op, args):
    if op == 'select-tail':
        text = args['text']
        initial = _controls(ui)['field']
        assert initial['focused'] and not initial['text']
        with clipboard(text) as owner:
            _key(ui, 'paste-original-single-line', 'ctrl+v')
            ui.wait(lambda: (f := _controls(ui)['field']) and f['text'] == text
                    and f['caretOffset'] == f['characterCount'], 'complete pasted text at end')
        assert any(r['accepted'] for r in owner.observation()['requests'])
        _key(ui, 'select-END-once', 'shift+Left', 'shift+Left', 'shift+Left')
        view = _settled(ui, 'original focused END range', lambda v: _end_selected(v['controls']['field']))
        ui.viewport_forms['form']['expectedDraft'] = text
        return view
    if op == 'reopen-draft':
        assert _closed(_snapshot(ui))
        button = _one(_records(ui)('新建待办', ('push button',), reference=tuple(args['opener'])), 'original opener')
        assert button and button['focused']
        form = ui.viewport_forms['form']
        assert form['kind'] == 'new'
        form.update(hostXid=None, presentation=None, accessible=None, primaryAccessible=None)
        _key(ui, 'reopen-from-original-button', 'Return')

        def binding():
            controls = _controls(ui)
            if not controls or not controls['field'] or not controls['field']['focused']:
                return None
            window = _window(ui, ui.new_entry_window()['id'])
            assert window['id'] != ui.todo_window and window['transientFor'] == ui.todo_window
            if not window['mapped'] or not _contains(_rect(window['geometry']), controls['dialog']['rect']):
                return None
            return dict(hostXid=window['id'], presentation='transient',
                        accessible=controls['dialog']['accessible'], primaryAccessible=None)

        form.update(ui.wait(binding, 'reopened form accessibility identity and its actual native transient'))
        ui.viewport_forms['fixture'].watch(form['hostXid'])
        field = ui.wait(lambda: _focused_field(ui), 'actual focused reopened draft')
        return dict(field, formIdentity=_identity(form))
    if op == 'submit-draft':
        assert _identity(ui.viewport_forms['form']) == args['formIdentity']
        field = _focused_field(ui)
        assert field and field['accessible'] == args['field'] and field['text'] == args['text']
        _key(ui, 'explicitly-submit-reopened-draft', 'Return')
        def returned():
            find = _records(ui)
            button = _one(find('新建待办', ('push button',), reference=tuple(args['opener'])), 'original opener')
            after = _snapshot(ui)
            native = after['native']
            if (button and button['focused'] and not find('新待办内容') and _closed(after)
                    and native['activeXid'] == native['inputFocusXid'] == ui.todo_window):
                assert native['form']['identity'] == args['formIdentity']
                return dict(button, closedFormWindow=native['form']['window'])
            return None
        return ui.wait(returned, 'entry closed and original opener focused')
    return form_act(ui, op, args)


def _glyphs(png, state):
    # AT-SPI has no usable range extents here. Inspect the actual selected ink,
    # clipped to *both* the field and the viewport in the captured native client.
    x, y, w, h = state['controls']['field']['rect']
    px, py, pw, ph = state['controls']['pane']['rect']
    geo = state['native']['form']['window']['geometry']
    box = (max(x+2, px)-geo['x'], max(y+2, py)-geo['y'],
           min(x+w-2, px+pw)-geo['x'], min(y+h-2, py+ph)-geo['y'])
    with Image.open(png) as image:
        assert image.size == (geo['width'], geo['height'])
        assert 0 <= box[0] < box[2] <= image.width and 0 <= box[1] < box[3] <= image.height
        crop = image.crop(box).convert('RGB')
    colors = Counter(crop.getdata())
    # In both pinned palettes the selection has a blue background and light ink.
    highlight = max((rgb for rgb in colors if rgb[2]-rgb[0] > 45), key=colors.get)
    pixels = crop.load()
    area = [(x,y) for y in range(crop.height) for x in range(crop.width) if pixels[x,y] == highlight]
    x0, x1 = min(x for x,_ in area), max(x for x,_ in area)+1
    y0, y1 = min(y for _,y in area), max(y for _,y in area)+1
    assert y1-y0 >= 8, 'No selected text band in the captured input'
    threshold = (255 + highlight[0]) / 2
    cols = [{y for y in range(y0,y1) if pixels[x,y][0] > threshold} for x in range(x0,x1)]
    # The blinking caret is full line height, not part of a letter.
    for col in cols:
        if len(col) >= .85 * (y1-y0): col.clear()
    glyphs = []
    for painted, group in groupby(cols, bool):
        if not painted: continue
        glyph = list(group); ys = set.union(*glyph)
        glyphs.append([''.join('#' if y in col else '.' for col in glyph) for y in range(min(ys),max(ys)+1)])
    return dict(glyphs=glyphs, cropBox=box, highlightRGB=highlight,
                visibleFieldHeight=min(y+h,py+ph)-max(y,py))


def _compare(normal, narrow):
    a, b = normal['glyphs'], narrow['glyphs']
    assert len(a) == len(b) == 3, ('Selected END must contain three painted letters', len(a), len(b))
    # The caret blinks at the left edge of E, never inside N or the tested D.
    assert a[1:] == b[1:], 'The N or D glyph is not completely painted after narrowing'
    assert len(a[0]) == len(b[0]) and abs(len(a[0][0])-len(b[0][0])) <= 1
    common = min(len(a[0][0]),len(b[0][0]))-1
    assert common > 1 and [s[-common:] for s in a[0]] == [s[-common:] for s in b[0]], 'E is clipped'


def _journey(lab, actor, state, scheme, protected):
    text = scheme + '：合法单行原值 100% <保留> & ' + '长文本仍是同一个单行输入框，末尾可以选中并继续编辑。'*14 + 'edited-END'
    tag = 'entry-tail-' + scheme
    actor.call('layout', height=520)
    opened = actor.call('open', snapshot=state['todo'], kind='new', id=None)
    opener = opened['origin']['newEntry']['accessible']
    before = actor.call('select-tail', text=text)
    audit_before = actor.call('audit')['commands']
    normal_photo = lab.photo(actor, tag+'-normal')
    # No key, click, caret/selection operation, focus change or second opening.
    changed = actor.call('constrain-entry')
    after = changed['after']; narrow_photo = lab.photo(actor, tag+'-narrow')
    assert actor.call('audit')['commands'] == audit_before, 'Extra input between the two original frames'
    lab.save(tag+'-frames', dict(normal=before, narrow=after, normalPhoto=normal_photo,
                        narrowPhoto=narrow_photo, lastAction=audit_before[-1], identicalInputJournal=True))
    first, last = before['controls']['field'], after['controls']['field']
    assert all(f['focused'] and f['text']==text and _end_selected(f) for f in (first,last))
    assert first['accessible'] == last['accessible'] and first['selections'] == last['selections']
    assert first['caretOffset'] == last['caretOffset'] == len(text)-3
    assert before['native']['form']['identity'] == after['native']['form']['identity']
    assert before['native']['inputFocusXid'] == after['native']['inputFocusXid']
    assert first['rect'][3] == last['rect'][3] and 0 < last['rect'][2] < first['rect'][2]
    assert not before['scroll']['visibleRails'] and len(after['scroll']['visibleRails']) == 1
    sizing = changed['sizingBasis']
    assert (after['native']['workarea']['width'], after['native']['workarea']['height']) == (
        360, sizing['decorationHeight'] + sizing['dialogChrome'] + sizing['desiredPaneHeight'])
    normal = _glyphs(OUTPUT / normal_photo['file'], before)
    narrow = _glyphs(OUTPUT / narrow_photo['file'], after)
    _compare(normal,narrow)
    guard_boundary = _boundary(lab,tag+'-narrow-zero',state,protected)
    actor.call('finish', action='escape')
    actor.call('restored', snapshot=guard_boundary['todo'], forbiddenId=protected[0]['id'],
               focus=dict(kind='new-entry', accessible=opener))
    cancelled = _boundary(lab,tag+'-escape-zero',guard_boundary,protected)
    field = actor.call('reopen-draft', opener=opener)
    assert field['focused'] and field['text'] == text, 'Escape lost the original draft'
    reopened = _boundary(lab,tag+'-reopen-zero',cancelled,protected)
    returned = actor.call('submit-draft', field=field['accessible'], text=text, opener=opener,
                          formIdentity=field['formIdentity'])
    request = dict(op='add',owner=state['todo']['owner'],text=text)
    saved = _boundary(lab,tag+'-one-add',reopened,protected,request)
    quiet = _quiet(lab,saved,tag+'-no-repeated-add')
    assert quiet['posts'] == saved['posts'] and quiet['todo'] == saved['todo']
    added = quiet['todo']['items'][0]
    assert added['text']==text and len(quiet['posts']) == len(state['posts'])+1
    row = dict(scheme=scheme, requestedText=text, identity=actor.identity, normalPhoto=normal_photo,
               narrowPhoto=narrow_photo, selected=last['selections'], caret=last['caretOffset'],
               visibleFieldHeights=[normal['visibleFieldHeight'],narrow['visibleFieldHeight']],
               normalGlyphs=normal,narrowGlyphs=narrow, originalField=first['rect'],narrowField=last['rect'],
               workarea=after['native']['workarea'], returnedTo=returned['name'], guard=protected[0],
               reopenedText=field['text'], reopenedForm=field['formIdentity'], closedFormWindow=returned['closedFormWindow'],
               added=added, noInputBetweenFrames=True, cancelWrites=0, addWrites=1,
               requestReceipt=quiet['posts'][-1])
    return quiet,lab.save(tag+'-result',row)


def run(lab):
    state = lab.start_host()
    try:
        owner = state['todo']['owner']; assert state['todo']['items'] == [] and state['posts'] == []
        peer = _Peer(SimpleNamespace(endpoint=state['origin']+ROUTE, launch_env=lambda: {'GXDE_DSH_LAUNCH_URL':lab.url}))
        peer.login(); assert peer.select_owner()['response'] == dict(ok=True,snapshot=state['todo'])
        protected = []; results = []
        for name in ('守卫行','测试事项 A','测试事项 B'):
            state = _peer_post(lab,peer,state,'entry-seed-'+str(len(protected)),protected,dict(op='add',owner=owner,text=name))
            row = state['todo']['items'][0]
            if not protected:
                state = _peer_post(lab,peer,state,'entry-complete-guard',protected,
                                   dict(op='update',owner=owner,id=row['id'],expectedRevision=row['revision'],patch={'done':True}))
                row = _row(state['todo'],row['id'])
            protected.append(row)
        for scheme in ('light','dark'):
            if scheme == 'dark':
                # Five visible rows give the same normal-window height as the dark W9 reference.
                state = _peer_post(lab,peer,state,'entry-dark-layout-seed',protected,dict(op='add',owner=owner,text='测试事项 C'))
                protected.append(state['todo']['items'][0])
            actor = lab.open('EntryTail-'+scheme,'--todo',locale='zh_CN.UTF-8',scheme=scheme)
            try: state,result = _journey(lab,actor,state,scheme,protected)
            finally: lab.close(actor)
            results.append(result); protected.append(result['added'])
        final = lab.stop_host()
        assert final['todo']==state['todo'] and final['posts']==state['posts']
        return dict(themes=results, finalGuard=_row(final['todo'],protected[0]['id']),
                    seedPosts=5, explicitAdds=2, totalPosts=len(final['posts']))
    finally:
        if lab.host is not None and not lab.actors: lab.stop_host()
