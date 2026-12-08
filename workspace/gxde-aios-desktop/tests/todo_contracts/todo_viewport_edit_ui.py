"""Read-only native viewport observations and physical input for the installed editor."""
import edit_frame_ui as frame
import f136_ui as rows
from edit_frame_native import clipboard
from f050 import _row_command


BARS = dict(draft='编辑草稿滚动条', review='冲突对照滚动条')
PANES = dict(draft='本地草稿', review='编辑待办')
VALUE = 'org.a11y.atspi.Value'


def attach(ui, owner_id):
    return frame.attach(ui, owner_id)


def _record(ui, key, ref):
    access = ui.access
    parts = access._call(*ref, frame.ACCESSIBLE, 'GetState')
    states = sum(int(part) << (32 * index) for index, part in enumerate(parts))
    name, rect = key
    parents, parent = [], access.parents.get(ref)
    while parent is not None and parent not in parents:
        parents.append(parent)
        parent = access.parents.get(parent)
    return dict(name=name, role=access.roles[key], rect=list(rect), accessible=list(ref),
                ancestors=[list(parent) for parent in parents], states=states,
                visible=bool(states & frame.VISIBLE and states & frame.SHOWING
                             and rect[2] > 0 and rect[3] > 0),
                enabled=bool(states & frame.ENABLED and states & frame.SENSITIVE),
                focused=bool(states & rows.FOCUSED))


def _snapshot(ui):
    value = frame._snapshot(ui)
    access = ui.access
    extra = {kind + suffix: None for kind in BARS for suffix in ('Pane', 'Bar')}
    extra.update(rebase=None, refresh=None, origin=None, server=None, version=None)
    for key, ref in access.refs.items():
        name, _ = key
        role = access.roles[key]
        kind = None
        for pane in BARS:
            if name == BARS[pane]:
                assert role == 'scroll bar', 'Named viewport rail is not a native scroll bar: ' + name
                kind = pane + 'Bar'
            elif name == PANES[pane] and role == 'panel':
                kind = pane + 'Pane'
        if name in ('按此版本编辑', '刷新编辑状态') and role == 'push button':
            kind = 'rebase' if name == '按此版本编辑' else 'refresh'
        for prefix, label in (('原事项 ID：', 'origin'), ('服务端当前内容：', 'server'), ('当前版本：', 'version')):
            if name.startswith(prefix) and role == 'label':
                kind = label
        if kind is None:
            continue
        assert extra[kind] is None, 'Ambiguous native viewport control: ' + kind
        record = _record(ui, key, ref)
        if kind.endswith('Bar') or kind == 'server':
            interfaces = list(map(str, access._call(*ref, frame.ACCESSIBLE, 'GetInterfaces')))
            record['interfaces'] = interfaces
            if kind.endswith('Bar') and VALUE in interfaces:
                record['value'] = {prop: float(access._call(*ref, frame.PROPERTIES, 'Get', VALUE, prop))
                                   for prop in ('MinimumValue', 'MaximumValue', 'CurrentValue')}
            if kind == 'server' and frame.TEXT in interfaces:
                count = int(access._call(*ref, frame.PROPERTIES, 'Get', frame.TEXT, 'CharacterCount'))
                tail = access._call(*ref, frame.TEXT, 'GetCharacterExtents',
                                    access.dbus.Int32(count - 1), access.dbus.UInt32(0)) if count else None
                record.update(characterCount=count, tailRect=list(map(int, tail)) if tail else None)
        extra[kind] = record
    value['viewport'] = extra
    return value


def _settled(ui, label, predicate=lambda value: True):
    def observed():
        value = _snapshot(ui)
        return value if predicate(value) else None
    return ui._settled(observed, label)


def _visible(record):
    return bool(record and record['visible'])


def _content(value, pane):
    if pane == 'draft':
        return value['controls']['field']['rect']
    labels = [value['viewport'][name]['rect'] for name in ('origin', 'server', 'version')]
    left, top = min(rect[0] for rect in labels), min(rect[1] for rect in labels)
    right = max(rect[0] + rect[2] for rect in labels)
    bottom = max(rect[1] + rect[3] for rect in labels)
    return [left, top, right - left, bottom - top]


def _policy(value, pane, overflow):
    controls = value['viewport']
    viewport, bar = controls[pane + 'Pane'], controls[pane + 'Bar']
    assert _visible(viewport), 'The actual viewport pane is unavailable: ' + pane
    content = _content(value, pane)
    measured = content[3] > viewport['rect'][3] + 1
    assert measured is overflow, 'The fixture did not produce the intended measured overflow: ' + pane
    assert _visible(bar) is overflow, 'An overflowing pane lost its rail, or a fitting pane has an empty rail: ' + pane
    if overflow:
        assert bar['role'] == 'scroll bar' and bar['name'] == BARS[pane] and bar['enabled']
        assert viewport['accessible'] in bar['ancestors'], 'The rail belongs to a different native pane'
        assert frame._contains(viewport['rect'], bar['rect']), 'The rail escaped its own viewport'
        assert 0 < bar['rect'][2] < viewport['rect'][2] // 3, 'The native rail consumes the editing surface'
    return dict(pane=viewport, bar=bar, contentRect=content, measuredOverflow=measured)


def _same_field(before, after, *, geometry=False):
    old, new = before['controls']['field'], after['controls']['field']
    assert old and new, 'The original real TextArea disappeared'
    for key in ('accessible', 'text', 'utf8Hex', 'characterCount', 'caretOffset', 'focused'):
        assert old[key] == new[key], 'Viewport interaction changed the draft field: ' + key
    assert frame._selection(old) == frame._selection(new), 'Viewport interaction changed the actual native selection'
    if geometry:
        assert old['rect'] == new['rect'] and old['viewportRect'] == new['viewportRect'], \
            'Scrolling the comparison moved the independent local draft'
    assert before['native']['inputFocusXid'] == after['native']['inputFocusXid'], 'Viewport interaction moved native input focus'
    assert before['native']['activeXid'] == after['native']['activeXid'], 'Viewport interaction changed native activation'


def _usable(ui, value, *, tail=False, save=True):
    native, controls = value['native'], value['controls']
    editor, primary = native['edit'], native['primary']
    assert primary['id'] == ui.edit_frame['primaryXid'] and primary['mapped'] and not primary['hidden']
    assert editor and editor['mapped'] and editor['transientFor'] == primary['id']
    assert native['activeXid'] in (primary['id'], editor['id'])
    area, client = frame._rect(native['workarea']), frame._rect(editor['geometry'])
    assert frame._contains(area, client), 'Editor escaped the real WM work area'
    field = controls['field']
    assert field and field['enabled'] and field['focused'], 'The actual editor lost text focus'
    pane = value['viewport']['draftPane']
    assert _visible(pane) and pane['rect'][2] >= 40 and pane['rect'][3] >= 18
    assert frame._contains(pane['rect'], field['viewportRect'])
    for kind in ('save', 'cancel'):
        button = controls[kind]
        assert button and button['enabled'] is (save if kind == 'save' else True)
        assert min(button['rect'][2:]) >= 16 and frame._contains(client, button['rect'])
        assert frame._contains(area, button['rect']), 'Footer hit target is outside the physical work area'
        assert not frame._overlap(pane['rect'], button['rect']), 'The local draft covers a footer button'
    assert not frame._overlap(controls['save']['rect'], controls['cancel']['rect'])
    if tail:
        text_rects = [selection['rect'] for selection in field['selections']] or [field['tailRect']]
        for rect in text_rects:
            if rect and rect != [0, 0, 0, 0]:
                assert frame._contains(field['viewportRect'], rect), 'The final selection/glyph is outside the text viewport'
            else:
                # Qt can export real offsets without glyph extents; retain both the
                # unavailable extents and the observed TextArea end, as edit_frame does.
                bottom = field['rect'][1] + field['rect'][3]
                viewport = field['viewportRect']
                assert viewport[1] < bottom <= viewport[1] + viewport[3] + 1, 'The actual draft end is clipped'


def _open(ui, args):
    state = ui.edit_frame
    assert state['fixture'].dock is None and frame._controls(ui)['field'] is None
    before = rows._view(ui, args['snapshot'])
    captured = rows._capture(before, args['id'])
    state.update(captured=captured, expectedDraft=captured['text'], editXid=None)
    previous = set(ui.windows())
    _row_command(ui, captured, edit=True)

    def opened():
        field = frame._controls(ui)['field']
        added = set(ui.windows()) - previous
        assert len(added) <= 1, 'Opening one original row created multiple native editors'
        return added.pop() if len(added) == 1 and field and field['focused'] and field['text'] == captured['text'] else None

    state['editXid'] = ui.wait(opened, 'native editor containing the captured original ID')
    state['fixture'].watch(state['editXid'])
    after = _settled(ui, 'initial short editor and footer controls')
    _usable(ui, after)
    short = _policy(after, 'draft', False)
    assert not _visible(after['viewport']['reviewPane']) and not _visible(after['viewport']['reviewBar'])
    state['phase'] = 'opened'
    return dict(**frame._ids(ui), captured=captured, before=before, after=after, shortViewport=short)


def _draft(ui, text):
    assert text.endswith('END')
    before = _snapshot(ui)
    _usable(ui, before)
    with clipboard(text) as owner:
        ui.action('viewport-select-original-text', 'key', '--clearmodifiers', 'ctrl+a')
        ui.action('viewport-paste-real-utf8-draft', 'key', '--clearmodifiers', 'ctrl+v')
        ui.wait(lambda: (field := frame._controls(ui)['field']) and field['text'] == text and field['focused'],
                'complete unsent UTF-8 draft')
    offered = owner.observation()
    assert any(request['accepted'] and request['utf8Bytes'] for request in offered['requests'])
    ui.action('viewport-select-final-END', 'key', '--clearmodifiers',
              'ctrl+End', 'shift+Left', 'shift+Left', 'shift+Left')
    after = _settled(ui, 'actual final-line selection', lambda value: frame._end_selected(value['controls']['field']))
    assert after['controls']['field']['text'] == text
    ui.edit_frame['expectedDraft'] = text
    _usable(ui, after, tail=True)
    return dict(before=before, clipboard=offered, after=after, longViewport=_policy(after, 'draft', True))


def _narrow(ui):
    state = ui.edit_frame
    before = _snapshot(ui)
    assert frame._end_selected(before['controls']['field']) and state['fixture'].dock is None
    screen = before['native']['screen']
    target = dict(x=(screen['width'] - 360) // 2, y=(screen['height'] - 640) // 2, width=360, height=640)
    start = len(state['events'])
    reservation = state['fixture'].reserve(target)
    ui.wait(lambda: state['fixture'].workarea() == target, 'real WM-published narrow work area')
    after = _settled(ui, 'same selected TextArea after narrowing the real native editor')
    assert after['native']['workarea'] == target and after['native']['screen'] == before['native']['screen']
    assert after['native']['edit']['id'] == before['native']['edit']['id']
    assert after['native']['edit']['geometry']['width'] < before['native']['edit']['geometry']['width']
    events = state['events'][start:]
    assert not any(event['type'] in ('UnmapNotify', 'DestroyNotify', 'MapNotify')
                   and event['xid'] in frame._ids(ui).values() for event in events), 'Narrowing recreated or hid an original window'
    _same_field(before, after)
    _usable(ui, after, tail=True)
    return dict(before=before, fixture=reservation, events=events, after=after,
                longViewport=_policy(after, 'draft', True))


def _at_edge(value, pane, direction):
    content, viewport = _content(value, pane), value['viewport'][pane + 'Pane']['rect']
    return (content[1] >= viewport[1] - 1 if direction == 'up'
            else content[1] + content[3] <= viewport[1] + viewport[3] + 1)


def _scroll(ui, pane, direction):
    assert pane in BARS and direction in ('up', 'down')
    before = _snapshot(ui)
    _policy(before, pane, True)
    after, samples = before, []
    for _ in range(12):
        if _at_edge(after, pane, direction):
            break
        viewport = after['viewport'][pane + 'Pane']['rect']
        x, y = viewport[0] + viewport[2] // 2, viewport[1] + viewport[3] // 2
        ui.action('viewport-wheel-' + pane + '-' + direction, 'mousemove', x, y,
                  'click', '--repeat', 8, '--delay', 12, 4 if direction == 'up' else 5,
                  pane=PANES[pane], point=[x, y])
        after = _settled(ui, 'settled physical wheel movement inside ' + pane)
        samples.append(dict(contentRect=_content(after, pane), bar=after['viewport'][pane + 'Bar']))
    assert _at_edge(after, pane, direction), 'Physical wheel input never reached the requested viewport edge'
    if not _at_edge(before, pane, direction):
        assert _content(before, pane)[1] != _content(after, pane)[1], 'The visible rail did not accompany real content scrolling'
    _same_field(before, after, geometry=pane == 'review')
    if pane == 'draft' and _visible(before['viewport']['reviewPane']):
        assert _content(before, 'review') == _content(after, 'review'), 'Local draft scrolling moved the comparison'
    _usable(ui, after, tail=pane == 'draft' and direction == 'down', save=after['controls']['save']['enabled'])
    _policy(after, pane, True)
    if pane == 'review' and direction == 'down':
        pane_rect = after['viewport']['reviewPane']['rect']
        server, version = after['viewport']['server'], after['viewport']['version']
        assert frame._contains(pane_rect, version['rect']), 'The actual final server revision cannot be reached'
        tail = server.get('tailRect')
        if tail and tail != [0, 0, 0, 0]:
            assert frame._contains(pane_rect, tail), 'The last server-text glyph is clipped at the comparison end'
        else:
            bottom = server['rect'][1] + server['rect'][3]
            assert pane_rect[1] < bottom <= pane_rect[1] + pane_rect[3], 'The server text end is not visible above the final revision'
    if pane == 'review' and direction == 'up':
        assert frame._contains(after['viewport']['reviewPane']['rect'], after['viewport']['origin']['rect']), \
            'The original ID/revision cannot be reached at the comparison start'
    return dict(pane=pane, direction=direction, before=before, samples=samples, after=after)


def _continue(ui, suffix):
    before = _snapshot(ui)
    assert suffix and frame._end_selected(before['controls']['field'])
    expected = ui.edit_frame['expectedDraft'][:-3] + suffix
    ui.action('viewport-type-over-surviving-selection', 'type', '--clearmodifiers', '--delay', 2, '--', suffix)
    after = _settled(ui, 'physical typing replaces only the preserved final selection',
                     lambda value: value['controls']['field'] and value['controls']['field']['text'] == expected)
    field = after['controls']['field']
    assert not field['selections'] and field['caretOffset'] == field['characterCount']
    _usable(ui, after, tail=True)
    ui.edit_frame['expectedDraft'] = expected
    return dict(before=before, after=after, expectedDraft=expected, suffix=suffix)


def _conflict(ui, args):
    before = _snapshot(ui)
    captured, current = ui.edit_frame['captured'], args['current']
    assert captured['id'] == current['id'] and current['revision'] > captured['revision']
    assert before['controls']['field']['text'] == ui.edit_frame['expectedDraft']
    _usable(ui, before, tail=True)
    # The installed editor alone owns its captured revision. This is an ordinary
    # physical Save shortcut, not a synthetic refusal or a revision setter.
    ui.action('viewport-submit-real-stale-edit-once', 'key', '--clearmodifiers', 'ctrl+Return')
    after = _settled(ui, 'actual stale response opens the same-ID comparison',
                     lambda value: _visible(value['viewport']['rebase'])
                     and value['viewport']['rebase']['enabled'] and value['controls']['save']
                     and not value['controls']['save']['enabled'] and value['viewport']['server']
                     and value['viewport']['server']['name'] == '服务端当前内容：' + current['text']
                     and value['viewport']['version']
                     and value['viewport']['version']['name'] == '当前版本：' + str(current['revision']))
    _same_field(before, after)
    expected_origin = '原事项 ID：' + captured['id'] + ' · 原版本 ' + str(captured['revision'])
    assert after['viewport']['origin']['name'] == expected_origin
    _usable(ui, after, tail=True, save=False)
    draft = _policy(after, 'draft', True)
    review = _policy(after, 'review', args['long'])
    if args['long']:
        bars = [after['viewport'][pane + 'Bar'] for pane in BARS]
        assert bars[0]['accessible'] != bars[1]['accessible'] and not frame._overlap(bars[0]['rect'], bars[1]['rect']), \
            'The two overflowing panes share one native rail'
    else:
        assert all(frame._contains(review['pane']['rect'], after['viewport'][name]['rect'])
                   for name in ('origin', 'server', 'version')), 'A supposedly short comparison is clipped'
    return dict(captured=captured, current=current, before=before, after=after,
                draftViewport=draft, comparisonViewport=review)


def _rebase(ui):
    before = _snapshot(ui)
    assert not before['controls']['save']['enabled'] and before['viewport']['rebase']['enabled']
    frame._click(ui, before['viewport']['rebase'], 'viewport-explicit-current-revision')
    after = _settled(ui, 'explicit version selection retains the draft without closing or saving',
                     lambda value: value['controls']['field'] and value['controls']['field']['focused']
                     and value['controls']['save']['enabled'] and not _visible(value['viewport']['reviewPane']))
    _same_field(before, after)
    _usable(ui, after, tail=True)
    assert not _visible(after['viewport']['reviewBar'])
    return dict(before=before, after=after, localDraft=after['controls']['field']['text'])


def _finish(ui, button):
    assert button in ('save', 'cancel')
    before = _snapshot(ui)
    _usable(ui, before, tail=True, save=before['controls']['save']['enabled'])
    assert before['controls']['field']['text'] == ui.edit_frame['expectedDraft']
    frame._click(ui, before['controls'][button], 'viewport-explicit-footer-' + button)
    after = _settled(ui, 'original editor closes through its physical footer',
                     lambda value: not value['native']['edit']['mapped'] and value['controls']['field'] is None)
    assert after['native']['primary']['mapped']
    ui.edit_frame['phase'] = 'finished'
    return dict(**frame._ids(ui), button=button, before=before, after=after)


def _restored(ui, args):
    state = ui.edit_frame
    assert state['phase'] == 'finished' and state['captured']['id'] == args['id']
    view = rows._view(ui, args['snapshot'], focus=dict(kind='checkbox', id=args['id']), forbidden_id=args['sibling'])
    after = _snapshot(ui)
    assert after['native']['primary']['id'] == state['primaryXid'] and after['native']['primary']['mapped']
    assert after['native']['activeXid'] == state['primaryXid'] and not after['native']['edit']['mapped']
    assert after['controls']['field'] is None and view['focused'][0]['ownerId'] == state['captured']['ownerId']
    state['phase'] = 'restored'
    return dict(**frame._ids(ui), focused=view['focused'][0], view=view, after=after)


def act(ui, op, args):
    state = ui.edit_frame
    state['sequence'] += 1
    state['before'] = state['last']
    try:
        if op == 'reset':
            return frame._reset(ui)
        if op == 'input-audit':
            allowed = {'key', 'type', 'mousemove', 'windowactivate'}
            assert all(action['argv'][1] in allowed for action in ui.actions)
            return dict(qtPid=ui.proc.pid, journal='primary-qt-actions.jsonl', commands=ui.actions,
                        applicationInput='physical XTEST keyboard/mouse; real X11 clipboard',
                        observation='read-only AT-SPI and X11', workarea='Openbox-owned no-focus dock fixture')
        state['before'] = _snapshot(ui)
        if op == 'open':
            return _open(ui, args)
        if op == 'draft':
            return _draft(ui, args['text'])
        if op == 'narrow':
            return _narrow(ui)
        if op == 'scroll':
            return _scroll(ui, args['pane'], args['direction'])
        if op == 'continue':
            return _continue(ui, args['suffix'])
        if op == 'conflict':
            return _conflict(ui, args)
        if op == 'rebase':
            return _rebase(ui)
        if op == 'finish':
            return _finish(ui, args['button'])
        if op == 'restored':
            return _restored(ui, args)
        raise ValueError('Unsupported todo_viewport_edit physical action: ' + op)
    except Exception as error:
        frame._failure(ui, op, error)
