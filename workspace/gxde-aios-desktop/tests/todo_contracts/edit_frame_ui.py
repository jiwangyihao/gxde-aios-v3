"""Physical edit-frame journey on the installed Todo's private X11 seat.

Only the fixture changes desktop state: Openbox consumes a real dock's strut.
The application is driven by mouse/keyboard input and observed through AT-SPI
and X11; no Qt property, accessibility action, or editable-text setter is used.
"""
import atexit
import json
import re

from edit_frame_native import NativeFixture, clipboard
from f050 import _row_command
from f136_ui import FOCUSED, _view, attach as attach_rows
from todo_edit_conflict.ui import run


TEXT = 'org.a11y.atspi.Text'
PROPERTIES = 'org.freedesktop.DBus.Properties'
ACCESSIBLE = 'org.a11y.atspi.Accessible'
ENABLED, SENSITIVE, SHOWING, VISIBLE = (1 << bit for bit in (8, 24, 25, 30))
NAMES = dict(field='编辑待办内容', save='保存', cancel='取消')
RECT_KEYS = ('x', 'y', 'width', 'height')


def _rect(value):
    return [value[key] for key in RECT_KEYS]


def _contains(outer, inner):
    x, y, w, h = outer
    a, b, c, d = inner
    return c > 0 and d > 0 and x <= a and y <= b and a + c <= x + w and b + d <= y + h


def _intersection(rectangles):
    left = max(rect[0] for rect in rectangles)
    top = max(rect[1] for rect in rectangles)
    right = min(rect[0] + rect[2] for rect in rectangles)
    bottom = min(rect[1] + rect[3] for rect in rectangles)
    return [left, top, max(0, right - left), max(0, bottom - top)]


def _overlap(a, b):
    rect = _intersection([a, b])
    return rect[2] > 0 and rect[3] > 0


def _numbers(properties, name):
    found = re.search(r'^' + re.escape(name) + r'\([^\n]*?\)\s*=\s*([^\n]*)', properties, re.M)
    return [int(value, 0) for value in re.findall(r'0x[0-9a-fA-F]+|\d+', found[1])] if found else []


def _window(ui, xid):
    value = ui.window_info(xid)
    properties = run('xprop', '-id', xid, 'WM_TRANSIENT_FOR', '_NET_WM_WINDOW_TYPE',
                     '_NET_FRAME_EXTENTS', '_MOTIF_WM_HINTS', '_NET_WM_STATE')
    info = run('xwininfo', '-id', xid)
    # xdotool can add the WM frame offset twice for a reparented transient.
    for axis in ('X', 'Y'):
        value['geometry'][axis.lower()] = int(re.search(r'Absolute upper-left '+axis+r':\s*(-?\d+)', info)[1])
    transient = re.search(r'WM_TRANSIENT_FOR\(WINDOW\): window id # (0x[0-9a-fA-F]+)', properties)
    mapped = re.search(r'Map State:\s*(\S+)', info)
    override = re.search(r'Override Redirect State:\s*(\S+)', info)
    border = re.search(r'Border width:\s*(\d+)', info)
    frame = _numbers(properties, '_NET_FRAME_EXTENTS')
    motif = _numbers(properties, '_MOTIF_WM_HINTS')
    override_redirect = bool(override and override[1] == 'yes')
    border_width = int(border[1]) if border else None
    frameless = (frame == [0, 0, 0, 0] or
                 (len(motif) >= 3 and bool(motif[0] & 2) and motif[2] == 0) or
                 (override_redirect and border_width == 0))
    return dict(value, mapped=bool(mapped and mapped[1] == 'IsViewable'),
                mapState=mapped[1] if mapped else None,
                transientFor=str(int(transient[1], 16)) if transient else None,
                frameExtents=frame, motifHints=motif, frameless=frameless,
                overrideRedirect=override_redirect, borderWidth=border_width,
                hidden='_NET_WM_STATE_HIDDEN' in properties,
                nativeProperties=properties, xwininfo=info)


def _native(ui):
    state = ui.edit_frame
    fixture = state['fixture']
    mapped = ui.windows()
    state['events'].extend(fixture.events())

    def window(xid):
        if xid is None:
            return None
        # A closed Qt popup may be destroyed or simply unmapped. Do not query a
        # dead XID or present its last mapped rectangle as a current observation.
        return _window(ui, xid) if xid in mapped else dict(id=xid, mapped=False, geometry=None)

    return dict(workarea=fixture.workarea(), screen=fixture.screen, **fixture.focus(),
                primary=window(state['primaryXid']), edit=window(state['editXid']),
                otherWindows=[_window(ui, xid) for xid in mapped
                              if xid not in (state['primaryXid'], state['editXid'])],
                mappedXids=mapped, events=list(state['events']))


def _controls(ui):
    access = ui.access
    access.nodes()  # Populate RowReader's native references, ancestry and roles.
    by_ref = {ref: key for key, ref in access.refs.items()}
    controls = {}
    for kind, name in NAMES.items():
        matches = []
        for (native_name, rect), ref in access.refs.items():
            if native_name != name:
                continue
            parts = access._call(*ref, ACCESSIBLE, 'GetState')
            states = sum(int(part) << (32 * index) for index, part in enumerate(parts))
            if not (states & VISIBLE and states & SHOWING and rect[2] > 0 and rect[3] > 0):
                continue
            role = access.roles[native_name, rect]
            if kind != 'field' and role != 'push button':
                continue
            ancestors, seen = [], set()
            parent = access.parents.get(ref)
            while parent is not None and parent not in seen:
                seen.add(parent)
                key = by_ref.get(parent)
                ancestors.append(dict(accessible=list(parent), name=key[0] if key else None,
                                      rect=list(key[1]) if key else None,
                                      role=access.roles.get(key) if key else None))
                parent = access.parents.get(parent)
            matches.append(dict(name=name, role=role, states=states,
                                enabled=bool(states & ENABLED and states & SENSITIVE),
                                focused=bool(states & FOCUSED), rect=list(rect),
                                accessible=list(ref), ancestors=ancestors))
        assert len(matches) <= 1, 'Ambiguous native editor control: ' + name
        controls[kind] = matches[0] if matches else None

    field = controls['field']
    if field is not None:
        ref = field['accessible']
        integer = access.dbus.Int32
        count = int(access._call(*ref, PROPERTIES, 'Get', TEXT, 'CharacterCount'))
        text = str(access._call(*ref, TEXT, 'GetText', integer(0), integer(count)))
        caret = int(access._call(*ref, PROPERTIES, 'Get', TEXT, 'CaretOffset'))
        selections = []
        for index in range(int(access._call(*ref, TEXT, 'GetNSelections'))):
            start, end = map(int, access._call(*ref, TEXT, 'GetSelection', integer(index)))
            selected = str(access._call(*ref, TEXT, 'GetText', integer(start), integer(end)))
            rect = access._call(*ref, TEXT, 'GetRangeExtents', integer(start), integer(end), access.dbus.UInt32(0))
            selections.append(dict(start=start, end=end, text=selected,
                                   utf8Hex=selected.encode('utf-8').hex(), rect=list(map(int, rect))))
        tail = access._call(*ref, TEXT, 'GetCharacterExtents', integer(count - 1), access.dbus.UInt32(0)) if count else None
        # Qt's accessibility bridge exposes QTextDocument paragraph breaks as U+2029.
        # Keep the untouched AT-SPI bytes too; the HTTP receipt must still contain LF.
        field.update(text=text.replace('\u2029', '\n'), utf8Hex=text.encode('utf-8').hex(), characterCount=count,
                     caretOffset=caret, selections=selections, tailRect=list(map(int, tail)) if tail else None)
    return controls


def _snapshot(ui):
    value = dict(native=_native(ui))
    ui.edit_frame['last'] = value
    value['controls'] = _controls(ui)
    field, editor = value['controls']['field'], value['native']['edit']
    if field and editor and editor.get('geometry'):
        # A scrolled TextArea's content rectangle can begin above the screen.
        # RowReader retains its reference even when the stock visible-node list
        # omits that rectangle. Clip the observed content through native parents.
        bounds = [field['rect'], _rect(editor['geometry']), _rect(value['native']['workarea'])]
        bounds.extend(parent['rect'] for parent in field['ancestors']
                      if parent['rect'] and parent['rect'][2] > 0 and parent['rect'][3] > 0)
        field['viewportRect'] = _intersection(bounds)
    return value


def _settled(ui, description, predicate=lambda value: True):
    def observed():
        value = _snapshot(ui)
        return value if predicate(value) else None
    return ui._settled(observed, description)


def _selection(field):
    return [{key: item[key] for key in ('start', 'end', 'text', 'utf8Hex')}
            for item in field['selections']]


def _end_selected(field):
    return (field is not None and field['focused'] and len(field['selections']) == 1
            and field['selections'][0]['text'] == 'END'
            and field['selections'][0]['start'] == field['characterCount'] - 3
            and field['selections'][0]['end'] == field['characterCount']
            and field['caretOffset'] == field['characterCount'] - 3)


def _editor_usable(ui, value):
    state = ui.edit_frame
    native, controls = value['native'], value['controls']
    primary, editor = native['primary'], native['edit']
    assert ui.todo_window == state['primaryXid'], 'The originating primary XID changed'
    assert primary['mapped'] and not primary.get('hidden'), 'The original primary is no longer normally visible'
    assert editor and editor['mapped'] and not editor['hidden'], 'The original Edit XID is no longer normally visible'
    assert editor['transientFor'] == state['primaryXid'], 'Edit lost its native WM_TRANSIENT_FOR parent'
    assert primary['frameless'], 'The originating Todo is not frameless'
    assert native['activeXid'] in (state['primaryXid'], state['editXid']), 'An unrelated native window took activation'
    area, client = _rect(native['workarea']), _rect(editor['geometry'])
    assert _contains(area, client), 'Edit geometry is outside the WM-published available work area'
    field = controls['field']
    assert field and field['enabled'] and field['focused'], 'The real editor field lost focus or became unavailable'
    viewport = field.get('viewportRect')
    assert viewport and viewport[2] >= 40 and viewport[3] >= 18, 'The editor has no usable visible text viewport'
    for kind in ('save', 'cancel'):
        button = controls[kind]
        assert button and button['enabled'], 'The real ' + kind + ' control is unavailable'
        assert button['rect'][2] >= 16 and button['rect'][3] >= 16, 'The ' + kind + ' hit target collapsed'
        assert _contains(client, button['rect']) and _contains(area, button['rect']), \
            'The real ' + kind + ' control is outside reachable native geometry'
    assert not _overlap(controls['save']['rect'], controls['cancel']['rect']), 'Save and Cancel overlap'
    text_rects = [item['rect'] for item in field['selections']] or ([field['tailRect']] if field['tailRect'] else [])
    for rect in text_rects:
        # This case always selects/replaces the final word, not arbitrary body text.
        # If the bridge has no glyph geometry the end of the scrolled TextArea must
        # still be on screen. The previous viewport ended 53 px above it after shrink.
        # Qt may export the selection offsets/text but no character geometry.
        if rect == [0, 0, 0, 0]:
            assert field['rect'][1] + field['rect'][3] <= viewport[1] + viewport[3] + 1, \
                'The end of the draft is below the visible editing viewport'
            continue
        assert _contains(viewport, rect), 'The selected/end text is clipped out of its visible viewport'
        assert not any(_overlap(rect, controls[kind]['rect']) for kind in ('save', 'cancel')), \
            'The selected/end text lies under a footer control'


def _ids(ui):
    return {key: ui.edit_frame[key] for key in ('primaryXid', 'editXid')}


def _click(ui, control, kind):
    assert control and control['enabled'], 'Physical target is disabled: ' + kind
    x, y, width, height = control.get('viewportRect', control['rect'])
    ui.action(kind, 'mousemove', x + width // 2, y + height // 2, 'click', 1,
              accessibleName=control['name'], role=control['role'], rect=control['rect'],
              point=[x + width // 2, y + height // 2])


def attach(ui, owner_id):
    value = attach_rows(ui, owner_id)
    assert ui.f136_locale == 'zh_CN.UTF-8', 'The shared Chinese row-command fixture requires the Chinese installed seat'
    fixture = NativeFixture()
    atexit.register(fixture.close)
    ui.edit_frame = dict(fixture=fixture, primaryXid=ui.todo_window, editXid=None,
                         originalWorkarea=fixture.workarea(), events=[], sequence=0,
                         phase='attached', captured=None, expectedDraft=None, before=None, last=None)
    fixture.watch(ui.todo_window)
    return dict(value, primaryXid=ui.todo_window, workarea=ui.edit_frame['originalWorkarea'])


def _prepare(ui, args):
    state = ui.edit_frame
    assert state['phase'] in ('attached', 'reset') and state['fixture'].dock is None, 'Reset the preceding frame case first'
    snapshot, ident, draft = args['snapshot'], args['id'], args['draft']
    assert draft.endswith('END'), 'The shared draft must end in the three ASCII characters END'
    before = _view(ui, snapshot)
    row, = (row for row in before['rows'] if row['id'] == ident)
    captured = dict(ownerId=before['ownerId'], **{key: row[key] for key in ('id', 'revision', 'text', 'done')})
    state.update(captured=captured, expectedDraft=draft, editXid=None)
    assert _controls(ui)['field'] is None, 'A preceding editor is still open'
    original = _native(ui)
    area, geometry = original['workarea'], original['primary']['geometry']
    assert area == state['originalWorkarea'], 'The private work-area reservation was not reset'
    # Leave room for a usable initial editor on the old screen; it must move on change.
    x = area['x'] + area['width'] - geometry['width'] - 128
    y = area['y'] + area['height'] - geometry['height'] - 128
    assert x >= area['x'] and y >= area['y'], 'The initial primary cannot fit in the baseline work area'
    ui.action('edit-frame-place-parent-near-old-bottom-right', 'windowmove', '--sync',
              state['primaryXid'], x, y, requestedPosition=[x, y])
    placed = _settled(ui, 'primary near the old right/bottom work-area edges')
    position = placed['native']['primary']['geometry']
    right_gap = area['x'] + area['width'] - position['x'] - position['width']
    bottom_gap = area['y'] + area['height'] - position['y'] - position['height']
    assert (right_gap, bottom_gap) == (128, 128), 'The primary missed its original screen position'
    previous = set(ui.windows())
    _row_command(ui, captured, edit=True)

    def opened():
        controls = _controls(ui)
        field = controls['field']
        added = set(ui.windows()) - previous
        if len(added) == 1 and field and field['text'] == captured['text']:
            return added.pop()
        return None

    state['editXid'] = ui.wait(opened, 'actual Edit window containing the captured original row')
    state['fixture'].watch(state['editXid'])
    opened_view = _settled(ui, 'mapped frameless editor and its actual controls')
    with clipboard(draft) as owner:
        ui.wait(lambda: (field := _controls(ui)['field']) and field['focused'], 'actual AT-SPI editor focus')
        ui.action('edit-frame-select-original-text', 'key', '--clearmodifiers', 'ctrl+a')
        ui.action('edit-frame-paste-unsubmitted-unicode-draft', 'key', '--clearmodifiers', 'ctrl+v')
        ui.wait(lambda: (field := _controls(ui)['field']) and field['text'] == draft and field['focused'],
                'exact real-clipboard UTF-8 draft readback')
    offered = owner.observation()
    assert any(request['accepted'] and request['utf8Bytes'] for request in offered['requests']), \
        'No real UTF-8 clipboard request served the editor'
    ui.action('edit-frame-select-only-final-END', 'key', '--clearmodifiers',
              'ctrl+End', 'shift+Left', 'shift+Left', 'shift+Left')
    after = _settled(ui, 'physically selected final END with actual text focus',
                     lambda value: _end_selected(value['controls']['field']))
    assert after['controls']['field']['text'] == draft, 'Physical selection changed the unsent draft'
    _editor_usable(ui, after)
    state['phase'] = 'prepared'
    return dict(**_ids(ui), captured=captured, before=original, parentPlacement=placed,
                parentEdgeGaps=dict(right=right_gap, bottom=bottom_gap), opened=opened_view,
                clipboard=offered, after=after, draft=after['controls']['field']['text'],
                selection=after['controls']['field']['selections'])


def _change(ui):
    state = ui.edit_frame
    assert state['phase'] == 'prepared', 'Prepare the still-visible selected editor before changing the work area'
    before = _snapshot(ui)
    state['before'] = before
    _editor_usable(ui, before)
    assert _end_selected(before['controls']['field']), 'The final END selection was lost before the real WM change'
    area = before['native']['workarea']
    # Openbox caps each edge reservation at half the screen; split it across both sides.
    target = dict(x=area['x'] + (area['width'] - 360) // 2,
                  y=area['y'] + (area['height'] - 188) // 2, width=360, height=188)
    event_start = len(state['events'])
    reservation = state['fixture'].reserve(target)
    ui.wait(lambda: state['fixture'].workarea() == target, 'Openbox-published offset 360 x 188 available area')
    after = _settled(ui, 'same visible windows after the real work-area publication')
    assert after['native']['workarea'] == target != area, 'The WM did not actually change the available geometry'
    assert before['native']['screen'] == after['native']['screen'], 'The private X11 screen was replaced'
    events = state['events'][event_start:]
    assert not any(event['type'] in ('UnmapNotify', 'DestroyNotify', 'MapNotify')
                   and event['xid'] in _ids(ui).values() for event in events), \
        'The original primary/editor was hidden, destroyed or reopened during the available-area change'
    old_field, field = before['controls']['field'], after['controls']['field']
    assert field and field['text'] == old_field['text'] and field['utf8Hex'] == old_field['utf8Hex'], \
        'The available-area change altered the unsent UTF-8 draft'
    assert _selection(field) == _selection(old_field) and field['caretOffset'] == old_field['caretOffset'], \
        'The available-area change altered the actual selected range/caret'
    assert field['focused'] and before['native']['inputFocusXid'] == after['native']['inputFocusXid'], \
        'The no-focus reservation changed actual field/native input focus'
    assert before['native']['activeXid'] == after['native']['activeXid'], 'The no-focus dock took activation'
    _editor_usable(ui, after)
    state['phase'] = 'changed'
    return dict(**_ids(ui), before=before, fixture=reservation, after=after, events=events)


def _replace(ui, suffix):
    state = ui.edit_frame
    assert state['phase'] == 'changed' and suffix, 'Change the selected editor work area before physically continuing'
    before = _snapshot(ui)
    state['before'] = before
    _editor_usable(ui, before)
    field = before['controls']['field']
    assert _end_selected(field) and field['text'] == state['expectedDraft'], 'Replacement is not on the original END selection'
    expected = state['expectedDraft'][:-3] + suffix
    state['expectedDraft'] = expected
    # No re-focus, re-selection or paste: these XTEST characters must replace
    # the range that survived the real work-area change.
    ui.action('edit-frame-physically-replace-selected-END', 'type', '--clearmodifiers', '--delay', 2, '--', suffix)
    after = _settled(ui, 'physical continuation replacing only the selected END',
                     lambda value: value['controls']['field'] is not None
                     and value['controls']['field']['text'] == expected)
    field = after['controls']['field']
    assert not field['selections'] and field['caretOffset'] == field['characterCount'], 'Typing did not consume the selected END'
    _editor_usable(ui, after)
    state['phase'] = 'replaced'
    return dict(**_ids(ui), before=before, suffix=suffix, expectedDraft=expected,
                draft=field['text'], utf8Hex=field['utf8Hex'], after=after)


def _finish(ui, button):
    state = ui.edit_frame
    assert button in ('save', 'cancel'), 'Choose the real Save or Cancel control explicitly'
    before = _snapshot(ui)
    state['before'] = before
    _editor_usable(ui, before)
    assert before['controls']['field']['text'] == state['expectedDraft'], 'Finishing a different local draft'
    _click(ui, before['controls'][button], 'edit-frame-explicit-' + button)
    after = _settled(ui, 'original Edit XID closed by the explicit ' + button + ' click',
                     lambda value: not value['native']['edit']['mapped'] and value['controls']['field'] is None)
    assert after['native']['primary']['mapped'], 'Finishing the editor closed its originating primary'
    state['phase'] = 'finished'
    return dict(**_ids(ui), button=button, before=before, after=after, closed=True,
                closedOriginalEditor=state['editXid'])


def _restored(ui, args):
    state = ui.edit_frame
    assert state['phase'] == 'finished' and args['id'] == state['captured']['id'], 'Restore must refer to the captured original row ID'
    snapshot = args['snapshot']
    assert snapshot['owner']['hostId'] == state['captured']['ownerId'], 'The originating owner changed'
    view = _view(ui, snapshot, focus=dict(kind='checkbox', id=args['id']))
    after = _snapshot(ui)
    assert ui.todo_window == state['primaryXid'] and after['native']['primary']['mapped'], 'The original primary XID was replaced or hidden'
    assert not after['native']['edit']['mapped'] and after['controls']['field'] is None, 'The original editor reopened'
    assert after['native']['activeXid'] == state['primaryXid'], 'Native activation did not return to the originating primary'
    state['phase'] = 'restored'
    return dict(**_ids(ui), focused=view['focused'][0], view=view, after=after)


def _reset(ui):
    state = ui.edit_frame
    try:
        before = dict(native=_native(ui))
        state['before'] = before
    finally:
        withdrawal = state['fixture'].withdraw()
    ui.wait(lambda: state['fixture'].workarea() == state['originalWorkarea'], 'withdrawn fixture and original WM available area')
    after = dict(native=_native(ui))
    state['last'] = after
    state['phase'] = 'reset'
    return dict(**_ids(ui), before=before, withdrawal=withdrawal, after=after)


def _geometry_summary(value):
    native = value.get('native', {}) if value else {}
    return dict(workarea=native.get('workarea'),
                **{kind: {key: (native.get(kind) or {}).get(key) for key in ('id', 'mapped', 'geometry')}
                   for kind in ('primary', 'edit')})


def _failure(ui, op, error):
    state = ui.edit_frame
    after = {}
    # Diagnostic reads must not turn a failed geometry assertion into a missing
    # receipt. Preserve independent native and accessibility failures separately.
    try:
        after['native'] = _native(ui)
    except Exception as native_error:
        after['nativeObservationError'] = str(native_error)
        after['lastObservedNative'] = (state['last'] or {}).get('native')
    try:
        after['controls'] = _controls(ui)
    except Exception as control_error:
        after['controlObservationError'] = str(control_error)
    path = ui.proof / ('edit-frame-%02d-%s-failure.json' % (state['sequence'], op))
    evidence = dict(operation=op, error=str(error), **_ids(ui), captured=state['captured'],
                    expectedDraft=state['expectedDraft'], before=state['before'], after=after,
                    lastCompleteObservation=state['last'])
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    before_geometry = json.dumps(_geometry_summary(state['before']), ensure_ascii=False, separators=(',', ':'))
    after_geometry = json.dumps(_geometry_summary(after), ensure_ascii=False, separators=(',', ':'))
    raise AssertionError('edit_frame/' + op + ': before=' + before_geometry + '; after=' + after_geometry
                         + '; evidence=' + path.name + '; cause=' + str(error)) from error


def act(ui, op, args):
    """The host owns all POST accounting; this actor only drives/reads the UI."""
    state = ui.edit_frame
    state['sequence'] += 1
    state['before'] = state['last']
    try:
        if op == 'reset':
            return _reset(ui)
        state['before'] = _snapshot(ui)
        if op == 'prepare':
            return _prepare(ui, args)
        if op == 'change':
            return _change(ui)
        if op == 'replace':
            return _replace(ui, args['suffix'])
        if op == 'finish':
            return _finish(ui, args['button'])
        if op == 'restored':
            return _restored(ui, args)
        raise ValueError('Unsupported edit_frame UI operation: ' + op)
    except Exception as error:
        _failure(ui, op, error)
