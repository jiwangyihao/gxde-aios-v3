"""Physical installed Todo creation/removal forms and read-only native evidence."""
import atexit
import os
from pathlib import Path
import re
import socket
import struct
import time

from edit_frame_native import NativeFixture, clipboard
from edit_frame_ui import (_contains, _end_selected, _intersection, _overlap, _rect,
                           _window)
from f136_ui import (FOCUSED, _focus, _read, _view, attach as attach_rows)


ACCESSIBLE = 'org.a11y.atspi.Accessible'
PROPERTIES = 'org.freedesktop.DBus.Properties'
TEXT = 'org.a11y.atspi.Text'
ENABLED, SENSITIVE, SHOWING, VISIBLE = (1 << bit for bit in (8, 24, 25, 30))
MULTI_LINE = 1 << 17
TITLES = dict(new='新建待办', remove='删除待办')
STATUS = '待办已同步。'


def _key(ui, label, *keys):
    ui.action('viewport-forms-' + label, 'key', '--clearmodifiers', *keys)


def _records(ui):
    """Retain offscreen content rectangles, not just the stock visible-node list."""
    access = ui.access
    access.nodes()
    by_ref = {ref: key for key, ref in access.refs.items()}

    def record(ref):
        name, rect = by_ref[ref]
        parts = access._call(*ref, ACCESSIBLE, 'GetState')
        states = sum(int(part) << (32 * index) for index, part in enumerate(parts))
        ancestors, parent = [], access.parents.get(ref)
        while parent is not None and parent not in ancestors:
            ancestors.append(parent)
            parent = access.parents.get(parent)
        return dict(name=name, role=access.roles[name, rect], rect=list(rect), states=states,
                    accessible=list(ref), ancestors=[list(parent) for parent in ancestors],
                    ancestorDetails=[dict(accessible=list(parent), name=by_ref[parent][0],
                                          role=access.roles[by_ref[parent]], rect=list(by_ref[parent][1]))
                                     for parent in ancestors if parent in by_ref],
                    enabled=bool(states & ENABLED and states & SENSITIVE), focused=bool(states & FOCUSED),
                    visible=bool(states & VISIBLE and states & SHOWING and rect[2] > 0 and rect[3] > 0))

    def find(name, roles=None, parent=None, visible=True, reference=None):
        found = []
        for ref, (native_name, rect) in by_ref.items():
            if reference is not None and ref != reference:
                continue
            if name is not None and native_name != name or roles and access.roles[native_name, rect] not in roles:
                continue
            value = record(ref)
            if parent is not None and parent['accessible'] not in value['ancestors']:
                continue
            if not visible or value['visible']:
                found.append(value)
        return found

    return find


def _one(values, name):
    assert len(values) <= 1, 'Ambiguous actual form control: ' + name
    return values[0] if values else None


def _text(ui, control, *, selection=False, tail_length=3):
    access, ref = ui.access, control['accessible']
    interfaces = [str(value).rsplit('.', 1)[-1] for value in access._call(*ref, ACCESSIBLE, 'GetInterfaces')]
    result = dict(control, interfaces=interfaces)
    if 'Text' not in interfaces:
        assert not selection, 'The real single-line field omitted its native Text interface'
        return dict(result, text=control['name'], characterCount=None, tailRect=None,
                    textSource='AT-SPI Accessible.Name')
    integer = access.dbus.Int32
    count = int(access._call(*ref, PROPERTIES, 'Get', TEXT, 'CharacterCount'))
    raw = str(access._call(*ref, TEXT, 'GetText', integer(0), integer(count)))
    if not selection and not raw and control['name']:
        # Static GX labels on the Qt AT-SPI bridge can have a Name but no
        # Text contents. Keep both observations; never substitute the fixture.
        return dict(result, text=control['name'], characterCount=count, nativeText=raw,
                    tailRect=None, textSource='AT-SPI Accessible.Name (empty Text.GetText)')
    tail = access._call(*ref, TEXT, 'GetRangeExtents', integer(max(0, count - tail_length)),
                        integer(count), access.dbus.UInt32(0)) if count else None
    result.update(text=raw.replace('\u2029', '\n'), utf8Hex=raw.encode('utf-8').hex(),
                  characterCount=count, tailRect=list(map(int, tail)) if tail else None,
                  textSource='AT-SPI Text.GetText')
    if selection:
        selections = []
        for index in range(int(access._call(*ref, TEXT, 'GetNSelections'))):
            start, end = map(int, access._call(*ref, TEXT, 'GetSelection', integer(index)))
            selected = str(access._call(*ref, TEXT, 'GetText', integer(start), integer(end)))
            selections.append(dict(start=start, end=end, text=selected, utf8Hex=selected.encode('utf-8').hex()))
        result.update(caretOffset=int(access._call(*ref, PROPERTIES, 'Get', TEXT, 'CaretOffset')),
                      selections=selections)
    return result


def _controls(ui):
    form = ui.viewport_forms['form']
    if form is None:
        return None
    find = _records(ui)
    title = TITLES[form['kind']]
    confirm_name = '确定' if form['kind'] == 'new' else '删除'
    pane_roles = ('panel', 'pane', 'scroll pane')
    if form['accessible'] is not None:
        # Closure follows this original object even if its accessible title changes.
        dialog = _one(find(None, reference=tuple(form['accessible'])), 'captured native dialog')
        if dialog is None:
            return None
        pane = _one(find(title, pane_roles, parent=dialog), 'captured dialog content pane')
    else:
        # The title also names the header trigger and content pane. Choose the
        # nearest title-bearing ancestor that owns the pane and both buttons.
        scopes = []
        for pane in find(title, pane_roles):
            if find(confirm_name, ('push button',), parent=pane):
                continue
            dialogs = [dialog for dialog in find(title)
                       if dialog['accessible'] in pane['ancestors']
                       and find(confirm_name, ('push button',), parent=dialog)
                       and find('取消', ('push button',), parent=dialog)]
            if dialogs:
                dialog = min(dialogs, key=lambda value: pane['ancestors'].index(value['accessible']))
                scopes.append((dialog, pane))
        assert len(scopes) <= 1, 'Ambiguous native dialog/content ancestry for ' + title
        if not scopes:
            return None
        dialog, pane = scopes[0]
    confirm = _one(find(confirm_name, ('push button',), parent=dialog), 'dialog confirm')
    cancel = _one(find('取消', ('push button',), parent=dialog), 'dialog cancel')
    if pane is None:
        # A still-visible dialog is not closed just because its content vanished.
        return dict(dialog=dialog, pane=None, field=None, body=None, status=None,
                    confirm=confirm, cancel=cancel, rails=[])
    field = _one(find('新待办内容', parent=pane, visible=False), 'single-line new field') if form['kind'] == 'new' else None
    body = identity = None
    if form['kind'] == 'remove':
        labels = find(None, ('label', 'static', 'text'), parent=pane, visible=False)
        body = _one([label for label in labels if label['name'] == form['captured']['text']], 'deletion body')
        identity = _one([label for label in labels if label['name'] == 'ID：' + form['captured']['id']], 'deletion ID')
    status = _one(find(STATUS, parent=pane, visible=False), 'synchronized status')
    # Count every native scrollbar under this pane, including unnamed/wrong-name
    # rails; visibility and the expected inherited title are separate assertions.
    rails = find(None, ('scroll bar',), parent=pane, visible=False)
    if field:
        field = _text(ui, field, selection=True)
    if body:
        body = _text(ui, body, tail_length=len(form['captured']['text'].rsplit('\n', 1)[-1]))
    return dict(dialog=dialog, pane=pane, field=field, body=body, identity=identity, status=status,
                confirm=confirm, cancel=cancel, rails=rails)


def _identity(form):
    return {key: form[key] for key in ('accessible', 'hostXid', 'presentation', 'primaryAccessible')}


def _snapshot(ui):
    state, mapped = ui.viewport_forms, ui.windows()
    form = state['form']
    state['events'].extend(state['fixture'].events())

    def window(xid):
        return _window(ui, xid) if xid in mapped else dict(id=xid, mapped=False, geometry=None)

    controls = _controls(ui)
    native = dict(primary=window(ui.todo_window),
                  form=dict(identity=_identity(form), visible=controls is not None,
                            dialog=controls['dialog'] if controls else None,
                            window=window(form['hostXid'])) if form else None,
                  workarea=state['fixture'].workarea(), screen=state['fixture'].screen,
                  mappedXids=mapped, events=list(state['events']), **state['fixture'].focus())
    value = dict(native=native, controls=controls)
    if controls and controls['pane'] and (first := controls['field'] or controls['body']):
        pane = controls['pane']['rect']
        content_top = (controls['identity'] or first)['rect'][1]
        content_bottom = first['rect'][1] + first['rect'][3]
        status = controls['status']
        if status and status['visible']:
            content_bottom = max(content_bottom, status['rect'][1] + status['rect'][3])
        content_height = content_bottom - content_top
        value['scroll'] = dict(viewportRect=pane, contentHeight=content_height,
                               overflow=content_height > pane[3], offset=pane[1] - content_top,
                               bottomGap=content_bottom - pane[1] - pane[3],
                               visibleRails=[rail for rail in controls['rails'] if rail['visible']])
    state['last'] = value
    return value


def _settled(ui, label, predicate=lambda value: True):
    def observed():
        value = _snapshot(ui)
        return value if predicate(value) else None
    return ui._settled(observed, label)


def _usable(value):
    native, controls = value['native'], value['controls']
    primary, form = native['primary'], native['form']
    assert primary['mapped'] and not primary['hidden'] and form and form['visible'], 'The original primary/dialog is not visible'
    host, identity = form['window'], form['identity']
    assert host['mapped'] and not host['hidden'], 'The actual dialog host window is unavailable'
    assert controls and controls['dialog']['accessible'] == identity['accessible']
    if identity['presentation'] == 'embedded':
        assert host['id'] == primary['id'], 'Embedded dialog escaped its original native window'
        assert identity['primaryAccessible'] in controls['dialog']['ancestors'], 'Embedded dialog lost its native accessibility parent'
    else:
        assert identity['presentation'] == 'transient' and host['id'] != primary['id']
        assert host['transientFor'] == primary['id'], 'The actual transient lost its originating native parent'
    assert native['activeXid'] in (primary['id'], host['id']), 'Another window took form activation'
    assert native['inputFocusXid'] in (primary['id'], host['id']), 'Native input focus left the form/primary'
    if controls['field']:
        assert identity['presentation'] == 'transient', 'New entry must not be embedded in the primary Todo XID'
        assert native['activeXid'] == native['inputFocusXid'] == host['id'], 'New-entry input left its own native window'
    area, client = _rect(native['workarea']), controls['dialog']['rect']
    assert _contains(_rect(host['geometry']), client), 'The accessible dialog lies outside its actual native window'
    assert _contains(area, client), 'The real dialog extends outside the narrow available work area'
    assert controls['pane'] and controls['pane']['rect'][2] >= 40 and controls['pane']['rect'][3] >= 18
    assert _contains(client, controls['pane']['rect']), 'Content viewport lies outside the dialog'
    for kind in ('confirm', 'cancel'):
        button = controls[kind]
        assert button and button['enabled'], 'The actual ' + kind + ' button is unavailable'
        assert button['rect'][2] >= 16 and button['rect'][3] >= 16
        assert _contains(client, button['rect']) and _contains(area, button['rect']), 'Unreachable ' + kind + ' button'
    assert not _overlap(controls['confirm']['rect'], controls['cancel']['rect']), 'Footer buttons overlap'
    scroll = value['scroll']
    assert len(scroll['visibleRails']) == int(scroll['overflow']), 'Scrollbar visibility disagrees with actual content overflow'
    for rail in scroll['visibleRails']:
        assert rail['name'] == controls['pane']['name'] and rail['rect'][3] > rail['rect'][2]
        assert _contains(client, rail['rect']), 'The native vertical rail lies outside the form'


def _tab(ui, kind):
    for _ in range(32):
        value = _snapshot(ui)
        control = value['controls'][kind] if value['controls'] else None
        if control and control['focused']:
            return _settled(ui, 'actual keyboard focus on ' + kind,
                            lambda current: current['controls'] and current['controls'][kind]['focused'])
        _key(ui, 'tab-to-' + kind, 'Tab')
        time.sleep(.03)
    raise AssertionError('Actual form control is not keyboard-reachable: ' + kind)


def _origin(ui):
    view = _read(ui)
    if view is None:
        return None
    find = _records(ui)
    header = _one(find(TITLES['new'], ('push button',)), 'original new-entry button')
    focused = view['focused']
    if header and header['focused']:
        assert (len(focused) == 1 and focused[0]['kind'] == 'new-entry'
                and focused[0]['accessible'] == header['accessible']), 'Header focus disagrees with the row reader'
        focused = [dict(kind='new-entry', ownerId=view['ownerId'], **header)]
    return dict(ownerId=view['ownerId'], rows=view['rows'], focused=focused, newEntry=header)


def _x_server():
    display = os.environ['DISPLAY']
    match = re.fullmatch(r':(\d+)(?:\.0)?', display)
    assert match is not None, 'Require the formal private Xvfb seat'
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.connect(b'\0/tmp/.X11-unix/X' + match[1].encode())
        pid, uid, _ = struct.unpack('3i', probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    assert uid == os.getuid()
    command = Path('/proc/' + str(pid) + '/cmdline').read_bytes().split(b'\0')
    assert b'-nolisten' in command and b'tcp' in command, 'The private X server permits a TCP listener'
    return dict(display=display, pid=pid, uid=uid, identitySource='X11 socket SO_PEERCRED')


def attach(ui, owner_id):
    value = attach_rows(ui, owner_id)
    assert ui.f136_locale == 'zh_CN.UTF-8'
    fixture = NativeFixture()
    atexit.register(fixture.close)
    fixture.watch(ui.todo_window)
    ui.viewport_forms = dict(fixture=fixture, originalWorkarea=fixture.workarea(), form=None,
                             events=[], last=None, xServer=_x_server())
    return value


def _layout(ui, height):
    state, fixture = ui.viewport_forms, ui.viewport_forms['fixture']
    before = _snapshot(ui)
    width = 360
    target = dict(x=(fixture.screen['width'] - width) // 2,
                  y=(fixture.screen['height'] - height) // 2, width=width, height=height)
    fixture.withdraw()
    ui.wait(lambda: fixture.workarea() == state['originalWorkarea'], 'withdrawn preceding real WM reservation')
    reservation = fixture.reserve(target)
    ui.wait(lambda: fixture.workarea() == target, 'real narrow Openbox work area')
    after = _settled(ui, 'settled narrow native geometry', lambda value:
                     value['native']['workarea'] == target
                     and _contains(_rect(target), _rect(value['native']['primary']['geometry'])))
    assert after['native']['primary']['id'] == before['native']['primary']['id'] == ui.todo_window
    if before['native']['form'] and before['native']['form']['visible']:
        assert after['native']['form']['visible'] and after['native']['form']['identity'] == before['native']['form']['identity']
        assert after['native']['inputFocusXid'] == before['native']['inputFocusXid'], 'The no-focus dock stole input focus'
    return dict(before=before, fixture=reservation, after=after)


def _constrain_entry(ui):
    before = _settled(ui, 'measured single-line form before available-height constraint')
    _usable(before)
    controls = before['controls']
    assert controls['field'] and not before['scroll']['overflow']
    # Only painted content determines overflow; routine synchronization is now
    # metadata on the primary header, not a spare visible line in this form.
    desired_pane = max(18, controls['field']['rect'][3] // 2)
    assert desired_pane < before['scroll']['contentHeight']
    chrome = controls['dialog']['rect'][3] - controls['pane']['rect'][3]
    # The dock constrains the decorated window; the pane lives in its client area.
    host = before['native']['form']['window']
    frame = host['frameExtents']
    assert len(frame) == 4 or host['frameless'], 'Cannot measure the native form decorations'
    decorations = sum(frame[2:])
    requested_height = decorations + chrome + desired_pane
    assert requested_height < decorations + host['geometry']['height']
    changed = _layout(ui, requested_height)
    after = changed['after']
    _usable(after)
    assert after['scroll']['overflow'], 'Measured height constraint did not produce real content overflow'
    assert after['controls']['field']['text'] == controls['field']['text']
    return dict(changed, sizingBasis=dict(dialogChrome=chrome, decorationHeight=decorations, desiredPaneHeight=desired_pane,
                                         originalContentHeight=before['scroll']['contentHeight'],
                                         originalViewport=controls['pane']['rect']))


def _open(ui, args):
    snapshot, kind = args['snapshot'], args['kind']
    before = _view(ui, snapshot)
    assert not ui.viewport_forms['form'] or _closed(_snapshot(ui)), 'A preceding form is still open'
    previous = set(ui.windows())
    if kind == 'new':
        ui.action('viewport-forms-activate-primary', 'windowactivate', '--sync', ui.todo_window)
        for _ in range(64):
            origin = _origin(ui)
            if origin and origin['newEntry'] and origin['newEntry']['focused']:
                break
            _key(ui, 'tab-to-new-entry', 'Tab')
            time.sleep(.03)
        else:
            raise AssertionError('The real new-entry header button is not keyboard reachable')
        captured = dict(ownerId=snapshot['owner']['hostId'])
        ui.viewport_forms['form'] = dict(kind=kind, hostXid=None, presentation=None, accessible=None,
                                         primaryAccessible=None, captured=captured, expectedDraft=None)
        _key(ui, 'open-new-entry-from-original-button', 'Return')
    else:
        ident = args['id']
        focused = _focus(ui, snapshot, ident, 'delete')
        row, = (row for row in focused['rows'] if row['id'] == ident)
        captured = dict(ownerId=focused['ownerId'], **{key: row[key] for key in ('id', 'revision', 'text', 'done')})
        origin = _origin(ui)
        ui.viewport_forms['form'] = dict(kind=kind, hostXid=None, presentation=None, accessible=None,
                                         primaryAccessible=None, captured=captured, expectedDraft=None)
        _key(ui, 'open-captured-row-delete-confirmation', 'space')

    def binding():
        controls = _controls(ui)
        if controls is None:
            return None
        dialog = controls['dialog']
        primary = _window(ui, ui.todo_window)
        added = set(ui.windows()) - previous
        transients = [window for xid in added if (window := _window(ui, xid))['transientFor'] == ui.todo_window
                      and _contains(_rect(window['geometry']), dialog['rect'])]
        assert len(transients) <= 1, 'More than one native transient contains the original dialog'
        if transients:
            return dict(hostXid=transients[0]['id'], presentation='transient',
                        accessible=dialog['accessible'], primaryAccessible=None)
        if kind == 'new' or added or not _contains(_rect(primary['geometry']), dialog['rect']):
            return None
        parent = _one([ancestor for ancestor in dialog['ancestorDetails']
                       if ancestor['name'] == '待办 · GXDE AIOS'
                       and ancestor['rect'] == _rect(primary['geometry'])], 'embedded dialog native-window ancestor')
        if parent is None:
            return None
        return dict(hostXid=ui.todo_window, presentation='embedded', accessible=dialog['accessible'],
                    primaryAccessible=parent['accessible'])

    form = ui.viewport_forms['form']
    form.update(ui.wait(binding, 'actual GX dialog accessible object and its native hosting window'))
    if form['presentation'] == 'transient':
        ui.viewport_forms['fixture'].watch(form['hostXid'])
    after = _settled(ui, 'native form controls and measured content', lambda value: 'scroll' in value)
    if kind == 'remove':
        body = after['controls']['body']
        assert body['name'] == body['text'] == captured['text'], (
            'Deletion label differs from the captured row', captured['id'], captured['revision'],
            body['name'], body['text'], body['textSource'], body['characterCount'])
        assert after['controls']['identity'], 'Deletion did not identify the captured row'
        _usable(after)
        assert after['controls']['cancel']['focused'], 'A deletion confirmation must start on Cancel'
    else:
        field = after['controls']['field']
        assert field and field['focused'], ('New form did not focus its input', field)
        assert field['enabled'] and 'Text' in field['interfaces'] and not field['states'] & MULTI_LINE
    return dict(before=before, origin=origin, captured=captured, after=after, formIdentity=_identity(form))


def _draft(ui, args):
    text, suffix = args['text'], args.get('suffix')
    assert '\n' not in text and '\r' not in text and text.endswith('END')
    before = _tab(ui, 'field')['controls']['field']
    with clipboard(text) as offered:
        _key(ui, 'select-real-entry-text', 'ctrl+a')
        _key(ui, 'paste-real-entry-text', 'ctrl+v')
        ui.wait(lambda: (controls := _controls(ui)) and controls['field']['text'] == text,
                'exact original single-line clipboard text')
    receipt = offered.observation()
    assert any(request['accepted'] and request['utf8Bytes'] for request in receipt['requests'])
    # Qt's bridge need not advertise SINGLE_LINE. Home and Shift+End must
    # still select the entire physical line, even when the text exceeds its width.
    _key(ui, 'select-complete-single-line', 'Home', 'shift+End')
    line = _settled(ui, 'Home/Shift+End selects the full physical input line', lambda value:
                    [s['text'] for s in value['controls']['field']['selections']] == [text])['controls']['field']
    assert line['rect'][3] == before['rect'][3] and line['focused'], 'Long single-line input grew or lost focus'
    _key(ui, 'select-final-END', 'End', 'shift+Left', 'shift+Left', 'shift+Left')
    selected = _settled(ui, 'actual final END selection', lambda value: _end_selected(value['controls']['field']))
    assert selected['controls']['field']['text'] == text
    expected = text
    if suffix is not None:
        assert suffix.endswith('END') and suffix.isascii()
        expected = text[:-3] + suffix
        ui.action('viewport-forms-edit-selected-end', 'type', '--clearmodifiers', '--delay', 2, '--', suffix)
        replaced = _settled(ui, 'physical tail replacement', lambda value:
                            value['controls']['field']['text'] == expected and not value['controls']['field']['selections'])
        assert replaced['controls']['field']['caretOffset'] == replaced['controls']['field']['characterCount']
        _key(ui, 'reselect-only-final-END', 'End', 'shift+Left', 'shift+Left', 'shift+Left')
    else:
        replaced = None
    after = _settled(ui, 'final selected tail of the unchanged original prefix',
                     lambda value: _end_selected(value['controls']['field']))
    field = after['controls']['field']
    assert field['text'] == expected and not field['states'] & MULTI_LINE
    if field['tailRect'] and field['tailRect'] != [0, 0, 0, 0]:
        assert _contains(_intersection([field['rect'], after['controls']['pane']['rect']]), field['tailRect'])
    ui.viewport_forms['form']['expectedDraft'] = expected
    _usable(after)
    return dict(originalText=text, expectedText=expected, clipboard=receipt, selected=selected, replaced=replaced,
                fullLineSelection=[(s['start'], s['end']) for s in line['selections']],
                inputHeightBefore=before['rect'][3], inputHeightAfter=line['rect'][3], after=after)


def _scroll(ui, where):
    before = _settled(ui, 'stable actual content bounds before scrolling', lambda value: 'scroll' in value)
    _usable(before)
    if where == 'none':
        assert not before['scroll']['overflow'], 'Short/single-line content genuinely overflows this layout'
        x, y, width, height = before['controls']['pane']['rect']
        ui.action('viewport-forms-wheel-without-overflow', 'mousemove', x + width // 2, y + height // 2,
                  'click', '--repeat', 3, '--delay', 35, 5)
        after = _settled(ui, 'no phantom scrolling without overflow')
        assert after['scroll'] == before['scroll'], 'Short content moved despite having no overflow'
    else:
        assert where in ('top', 'bottom') and before['scroll']['overflow'], 'Scroll only genuinely overflowing content'
        _tab(ui, 'pane')
        _key(ui, 'scroll-content-' + where, 'Home' if where == 'top' else 'End')
        after = _settled(ui, 'actual content at ' + where, lambda value:
                         abs(value['scroll']['offset'] if where == 'top' else value['scroll']['bottomGap']) <= 1)
        if where == 'bottom':
            assert after['scroll']['offset'] > 0, 'The real overflowing body never moved'
            controls = after['controls']
            if controls['status'] and controls['status']['visible']:
                assert _contains(controls['pane']['rect'], controls['status']['rect']), 'Final status remains clipped'
            if controls['body']:
                body, pane = controls['body'], controls['pane']['rect']
                assert body['text'] == ui.viewport_forms['form']['captured']['text']
                if body['tailRect'] and body['tailRect'] != [0, 0, 0, 0]:
                    assert _contains(pane, body['tailRect']), 'Original multiline final line is not readable at the bottom'
                else:
                    bottom = body['rect'][1] + body['rect'][3]
                    assert pane[1] + 22 <= bottom <= pane[1] + pane[3], 'The original label final line is clipped'
            _key(ui, 'bottom-remains-bounded', 'End')
            bounded = _settled(ui, 'unchanged final scroll boundary')
            assert bounded['scroll'] == after['scroll'], 'Repeated End escaped the real bottom boundary'
    _usable(after)
    return dict(direction=where, before=before, after=after,
                tailObservation='AT-SPI glyph rectangle when exported; otherwise original label bottom plus screenshot')


def _buttons(ui):
    focused = {kind: _tab(ui, kind) for kind in ('cancel', 'confirm')}
    for value in focused.values():
        _usable(value)
    return focused


def _closed(value):
    native, controls = value['native'], value['controls']
    form, primary = native['form'], native['primary']
    if form['visible'] or controls is not None or not primary['mapped'] or primary['hidden']:
        return False
    if form['identity']['presentation'] == 'embedded':
        return form['window']['mapped'] and form['window']['id'] == primary['id']
    assert form['identity']['presentation'] == 'transient'
    return not form['window']['mapped']


def _finish(ui, action):
    assert action in ('cancel', 'confirm', 'escape')
    form = dict(ui.viewport_forms['form'])
    before = _snapshot(ui) if action == 'escape' else _tab(ui, 'cancel' if action == 'cancel' else 'confirm')
    _usable(before)
    if form['kind'] == 'new':
        assert before['controls']['field']['text'] == form['expectedDraft']
    key = 'Escape' if action == 'escape' else 'Return' if form['kind'] == 'remove' and action == 'confirm' else 'space'
    _key(ui, 'explicit-' + action, key)
    if form['presentation'] == 'transient':
        # A mapped-XID list is not an atomic snapshot of the disappearing window's geometry.
        ui.wait(lambda: form['hostXid'] not in ui.windows(), 'original transient withdrawn after the finish key')
    after = _settled(ui, 'original accessible dialog closed by the explicit key', _closed)
    return dict(action=action, key=key,
                form=form, identity=_identity(form), before=before, after=after)


def _restored(ui, args):
    expected, forbidden, samples = args['focus'], args['forbiddenId'], []

    def observed():
        if expected['kind'] in ('new-entry', 'new-task'):
            # The header and quick input remain identifiable outside the virtualized list.
            find = _records(ui)
            host = args['snapshot']['owner']['hostId']
            owner = _one(find('共享所有者：' + host), 'visible signed-in Todo owner')
            is_header = expected['kind'] == 'new-entry'
            control = _one(find(TITLES['new'] if is_header else '新的待办内容',
                                ('push button',) if is_header else None,
                                reference=tuple(expected['accessible']) if 'accessible' in expected else None),
                           'original header or quick entry')
            if not owner or not control:
                return None
            active = [dict(control, kind=expected['kind'], ownerId=host)] if control['focused'] else []
            value = dict(ownerId=host, focused=active)
        else:
            value = _origin(ui)
        if value is None:
            return None
        focused = value['focused']
        if not samples or samples[-1] != focused:
            samples.append(focused)
        assert all(item.get('id') != forbidden for item in focused), 'Focus jumped to the same-name surviving control'
        return value if (value['ownerId'] == args['snapshot']['owner']['hostId'] and len(focused) == 1
                         and all(focused[0].get(key) == wanted for key, wanted in expected.items())) else None

    view = ui._settled(observed, 'stable original-ID/entry focus after closure')
    after = _snapshot(ui)
    native = after['native']
    assert _closed(after), 'The original accessible dialog or transient reopened after closure'
    assert native['activeXid'] == native['inputFocusXid'] == ui.todo_window, 'Native window focus did not return to the original primary'
    return dict(expectedFocus=expected, focused=view['focused'][0], focusSamples=samples, view=view, native=native)


def act(ui, op, args):
    if op == 'layout':
        return _layout(ui, args['height'])
    if op == 'constrain-entry':
        return _constrain_entry(ui)
    if op == 'view':
        return _view(ui, args['snapshot'], focus=args.get('focus'), forbidden_id=args.get('forbiddenId'))
    if op == 'open':
        return _open(ui, args)
    if op == 'draft':
        return _draft(ui, args)
    if op == 'scroll':
        return _scroll(ui, args['where'])
    if op == 'buttons':
        return _buttons(ui)
    if op == 'finish':
        return _finish(ui, args['action'])
    if op == 'restored':
        return _restored(ui, args)
    if op == 'held':
        view = _view(ui, args['snapshot'])
        after = _settled(ui, 'original removal form retained after the origin disappeared')
        _usable(after)
        captured = ui.viewport_forms['form']['captured']
        assert all(row['id'] != captured['id'] for row in view['rows'])
        assert after['controls']['body']['text'] == captured['text']
        return dict(view=view, captured=captured, after=after)
    if op == 'fallback-probe':
        from f136_ui import act as row_action
        return row_action(ui, op, args)
    if op == 'audit':
        commands = [action['argv'] for action in ui.actions]
        assert all(command[1] in ('key', 'type', 'windowactivate', 'mousemove') for command in commands)
        return dict(commands=commands, journal='primary-qt-actions.jsonl', qtPid=ui.proc.pid,
                    xServer=ui.viewport_forms['xServer'],
                    input='XTEST keys/mouse and real X11 clipboard; AT-SPI is read-only')
    if op == 'reset':
        fixture = ui.viewport_forms['fixture']
        withdrawal = fixture.withdraw()
        ui.wait(lambda: fixture.workarea() == ui.viewport_forms['originalWorkarea'], 'original private work area restored')
        return dict(withdrawal=withdrawal, after=_snapshot(ui))
    raise ValueError('Unsupported viewport forms action: ' + op)
