"""Physical bulk-consent gestures and read-only observations of the installed Todo."""
import atexit
from hashlib import sha256
import os
import re
import time

from PIL import ImageGrab

from edit_frame_native import NativeFixture
from todo_confirm_keys import KeyTrace, set_seat_repeat
from edit_frame_ui import _contains, _intersection, _overlap, _rect, _window
from f136_ui import FOCUSABLE, IDENTITY, _focus, _view, attach as attach_rows
from todo_viewport_forms_ui import ACCESSIBLE, PROPERTIES, TEXT, _one, _records, _text

MENU, CLEAR, CONFIRM, CANCEL = '待办窗口操作', '清理已完成', '确认清理', '取消'
SEARCH, QUERY = '筛选待办文本', 'Maple'


def filtered(snapshot):
    return dict(snapshot, items=[row for row in snapshot['items'] if QUERY in row['text']])


def _key(ui, label, *keys):
    ui.action('confirm-bulk-' + label, 'key', '--clearmodifiers', *keys)


def _photo(ui, label, xid):
    assert re.fullmatch(r'[A-Za-z0-9_-]+', label)
    window = _window(ui, xid)  # window_info verifies this is the installed process's XID.
    assert window['mapped'] and not window['hidden']
    x, y, w, h = _rect(window['geometry'])
    path = ui.proof / (label + '.png')
    with ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ['DISPLAY']) as image:
        image.save(path)
    return dict(file=str(path.relative_to('/mnt/evidence')), window=window,
                width=w, height=h, sha256=sha256(path.read_bytes()).hexdigest())


def _metric(ui, control):
    value = _text(ui, control, tail_length=1)
    value['fontAttributes'] = {}
    if 'Text' in value['interfaces']:
        value['fontAttributes'] = dict(ui.access._call(*control['accessible'], TEXT, 'GetDefaultAttributes'))
    tail = value['tailRect']
    value['glyphHeight'] = tail[3] if tail and tail[2] > 0 and tail[3] > 0 else None
    value['labelHeight'] = control['rect'][3]
    return value


def _surface(ui):
    state = ui.confirm_bulk
    find = _records(ui)
    dialogs = [node for node in find(None, ('dialog',))
               if node['name'] == '删除待办' or re.fullmatch(r'清理 \d+ 项已完成待办？', node['name'])]
    dialog = _one(dialogs, 'Todo removal confirmation')
    primary = _window(ui, ui.todo_window)
    native_state = dict(primary=primary, workarea=state['fixture'].workarea(),
                        screen=state['fixture'].screen, **state['fixture'].focus())
    focused = [node for node in find(None) if node['focused']]
    if dialog is None:
        return dict(native=native_state, dialog=None, focused=focused)
    kind = 'single' if dialog['name'] == '删除待办' else 'bulk'
    confirm = _one(find('删除' if kind == 'single' else CONFIRM, ('push button',), parent=dialog), 'confirm')
    cancel = _one(find(CANCEL, ('push button',), parent=dialog), 'cancel')
    panes = find(dialog['name'], ('panel', 'pane', 'scroll pane'), parent=dialog)
    pane = _one([node for node in panes
                 if not find(CANCEL, ('push button',), parent=node)], 'confirmation body viewport')
    labels = find(None, ('label', 'static', 'text'), parent=pane or dialog, visible=False)
    labels = [_metric(ui, node) for node in labels if node['name']]
    transients = [window for xid in ui.windows() if xid != ui.todo_window
                  and (window := _window(ui, xid))['transientFor'] == ui.todo_window
                  and _contains(_rect(window['geometry']), dialog['rect'])]
    assert len(transients) <= 1, 'Ambiguous actual confirmation host'
    if transients:
        host, presentation, primary_accessible = transients[0], 'transient', None
    else:
        parent = _one([node for node in dialog['ancestorDetails']
                       if node['name'] == '待办 · GXDE AIOS'
                       and node['rect'] == _rect(primary['geometry'])], 'embedded confirmation ancestor')
        host, presentation = primary, 'embedded'
        primary_accessible = parent['accessible'] if parent else None
    native_state.update(host=host, presentation=presentation, primaryAccessible=primary_accessible)
    body = [node for node in labels if node['name'] in state.get('texts', []) or node['name'].startswith('ID：')]
    scroll = None
    if pane and body:
        top = min(node['rect'][1] for node in body)
        bottom = max(node['rect'][1] + node['rect'][3] for node in body)
        scroll = dict(viewport=pane['rect'], top=top, bottom=bottom,
                      overflow=top < pane['rect'][1] or bottom > pane['rect'][1] + pane['rect'][3],
                      bodyHeight=bottom - top,
                      rails=find(None, ('scroll bar',), parent=pane, visible=False))
    return dict(native=native_state, dialog=dialog, kind=kind, pane=pane,
                confirm=_metric(ui, confirm) if confirm else None,
                cancel=_metric(ui, cancel) if cancel else None, labels=labels, body=body,
                scroll=scroll, focused=focused,
                visibleCount=int(re.search(r'\d+', dialog['name'])[0]) if kind == 'bulk' else 1)


def _capture(ui, label):
    value = _surface(ui)
    images = [_photo(ui, label + '-app', ui.todo_window)]
    if value['dialog'] and value['native']['host']['id'] != ui.todo_window:
        images.append(_photo(ui, label + '-confirmation', value['native']['host']['id']))
    return dict(surface=value, images=images)


def _usable(value):
    assert value['dialog'], 'No actual confirmation remains open'
    controls = value['confirm'], value['cancel']
    native_state = value['native']
    area, host = _rect(native_state['workarea']), _rect(native_state['host']['geometry'])
    dialog = value['dialog']['rect']
    assert native_state['primary']['geometry']['width'] == 320, 'The Todo client is not 320 pixels wide'
    assert _contains(host, dialog) and _contains(area, dialog), 'Confirmation extends outside its actual available viewport'
    if native_state['presentation'] == 'embedded':
        assert native_state['primaryAccessible'] in value['dialog']['ancestors'], 'Missing real embedded ownership'
    else:
        assert native_state['host']['transientFor'] == native_state['primary']['id'], 'Confirmation transient lost its original owner'
    owned = {native_state['primary']['id'], native_state['host']['id']}
    assert native_state['activeXid'] in owned and native_state['inputFocusXid'] in owned
    for button in controls:
        assert button and button['enabled'] and button['visible'] and button['states'] & FOCUSABLE
        assert min(button['rect'][2:]) >= 16, 'Confirmation target is not usable'
        assert _contains(dialog, button['rect']) and _contains(area, button['rect']), 'Confirmation target is clipped'
    assert not _overlap(controls[0]['rect'], controls[1]['rect']), 'Confirmation targets overlap'
    for node in value['focused']:
        assert _contains(area, node['rect']), 'Focused confirmation control is outside the available viewport'
    assert value['pane'] and _contains(dialog, value['pane']['rect']), 'Body viewport is missing or clipped'


def _scope(value, rows, kind):
    assert value['dialog'] and value['kind'] == kind, 'The requested genuine confirmation did not open'
    assert value['cancel'] and value['confirm'], 'The confirmation omitted its actual buttons'
    names = [node['name'] for node in value['labels']]
    if kind == 'bulk':
        assert value['visibleCount'] == len(rows), 'Visible completed count differs from captured scope'
        assert sorted(name.removeprefix('ID：') for name in names if name.startswith('ID：')) == sorted(row['id'] for row in rows)
        for text in {row['text'] for row in rows}:
            assert names.count(text) == sum(row['text'] == text for row in rows), 'Visible text is not the captured multiset'
    else:
        assert sum(node['text'] == rows[0]['text'] for node in value['labels']) == 1, 'Single confirmation body changed'


def _menu(ui, label):
    previous = set(ui.windows())
    ui.confirm_bulk['origin'] = _one(_records(ui)(MENU, ('push button',)), 'window-menu opener')
    ui.click(MENU, kind='confirm-bulk-open-native-window-menu')

    def popup():
        added = set(ui.windows()) - previous
        assert len(added) <= 1, 'Ambiguous actual GX window menu'
        return _window(ui, next(iter(added))) if added else None

    window = ui.wait(popup, 'actual installed GX window menu')
    _key(ui, 'highlight-clear-completed', 'Down', 'Down', 'Down')
    ui.confirm_bulk['menu'] = window
    return dict(action=CLEAR, opener=MENU, menu=window,
                images=[_photo(ui, label + '-menu', window['id']), _photo(ui, label + '-app', ui.todo_window)],
                selection='third native menu item; scope verified against the ensuing confirmation')


def _layout(ui, height, constrained):
    state, fixture = ui.confirm_bulk, ui.confirm_bulk['fixture']
    fixture.withdraw()
    ui.wait(lambda: fixture.workarea() == state['originalArea'], 'original private workarea')
    width = 320
    target = dict(x=(fixture.screen['width'] - width) // 2,
                  y=(fixture.screen['height'] - height) // 2, width=width, height=height)
    reservation = fixture.reserve(target) if constrained else None
    if constrained:
        ui.wait(lambda: fixture.workarea() == target, 'genuine WM-published 320-pixel available viewport')
    ui.action('confirm-bulk-size-original-client', 'windowsize', '--sync', ui.todo_window, width, height,
              'windowmove', '--sync', ui.todo_window, target['x'], target['y'])
    # Wait only for the requested primary geometry, not for candidate dialog safety.
    # Observation aliases must be able to capture a genuinely broken dialog.
    ui.wait(lambda: _window(ui, ui.todo_window)['geometry']['width'] == width, '320-pixel outer client width')
    time.sleep(.15)
    return dict(requested=target, reservation=reservation, after=_surface(ui))


def _scroll(ui, label, strict):
    before = _surface(ui)
    assert before['dialog'] and before['pane'], 'No observed body viewport to scroll'
    if not before['scroll'] or not before['scroll']['overflow']:
        return dict(required=False, before=before, after=before)
    pane = _intersection([before['pane']['rect'], _rect(before['native']['host']['geometry']),
                          _rect(before['native']['workarea'])])
    assert min(pane[2:]) > 0, 'No physically reachable portion of the overflowing body'
    x, y, w, h = pane
    last = before
    samples = [before['scroll']]
    for _ in range(24):
        ui.action('confirm-bulk-scroll-real-body', 'mousemove', x + w // 2, y + h // 2,
                  'click', '--repeat', 3, '--delay', 30, 5)
        time.sleep(.05)
        current = _surface(ui)
        samples.append(current['scroll'])
        if current['scroll'] == last['scroll']:
            break
        last = current
    after = _capture(ui, label + '-bottom')
    moved = after['surface']['scroll']['top'] < before['scroll']['top']
    final = max(after['surface']['body'], key=lambda node: node['rect'][1] + node['rect'][3])
    tail = final['tailRect']
    readable = (_contains(after['surface']['pane']['rect'], tail) if tail and min(tail[2:]) > 0
                else after['surface']['pane']['rect'][1] < final['rect'][1] + final['rect'][3]
                <= sum(after['surface']['pane']['rect'][1::2]))
    if strict:
        assert moved and readable, 'Overflowing original body cannot be scrolled to its actual final text'
        _usable(after['surface'])
    return dict(required=True, moved=moved, finalTextReadable=readable, samples=samples, before=before, **after)


def _restored(ui, strict, label):
    value = _surface(ui)
    immediate_image = _photo(ui, label + '-returned-focus', ui.todo_window)
    if not strict:
        return dict(before=value, immediateImage=immediate_image)

    def actionable(surface):
        assert surface['dialog'] is None, 'Dismissal left a confirmation visible'
        native_state = surface['native']
        assert native_state['activeXid'] == native_state['inputFocusXid'] == ui.todo_window
        controls = [node for node in surface['focused'] if node['visible'] and node['enabled']
                    and node['states'] & FOCUSABLE
                    and node['role'] in ('push button', 'text', 'entry', 'check box', 'combo box')]
        assert len(controls) == 1, 'Confirmation did not restore one usable keyboard control'
        control, row = controls[0], None
        assert min(control['rect'][2:]) >= 16, 'Returned control has no usable native hit target'
        assert _contains(_rect(native_state['primary']['geometry']), control['rect'])
        assert _contains(_rect(native_state['workarea']), control['rect'])
        ancestor = _one([node for node in control['ancestorDetails'] if node['role'] == 'list item'],
                        'focused actionable control parent row')
        if ancestor:
            description = str(ui.access._call(*ancestor['accessible'], PROPERTIES, 'Get', ACCESSIBLE, 'Description'))
            identity = IDENTITY.fullmatch(description)
            assert identity, 'Returned control lost its actual row ID/revision'
            row = dict(id=identity[1], revision=int(identity[2]), description=description,
                       accessible=ancestor['accessible'])
        return dict(control=control, row=row,
                    action=dict(name=control['name'], role=control['role'], id=row['id'] if row else None))

    returned = actionable(value)
    control, returned_row = returned['control'], returned['row']
    origin = ui.confirm_bulk.get('origin')
    original_delete = (origin and origin.get('parentRow') and returned_row and control['role'] == 'push button'
                       and control['name'] == origin['name']
                       and all(returned_row[key] == origin['parentRow'][key] for key in ('id', 'revision')))
    input_or_opener = ((control['name'] in (MENU, '新建待办') and control['role'] == 'push button')
                       or (control['name'] in (SEARCH, '新的待办内容') and control['role'] in ('text', 'entry')))
    assert input_or_opener or original_delete, \
        'Confirmation did not return focus to a usable input or its exact original opener ID'
    # Record the actual returned ID/role/rect before input. One forward Tab proves
    # that keyboard navigation works; a hover-only row delete may then disappear,
    # so neither its accessible object nor reverse-Tab order is a stable contract.
    _key(ui, 'probe-returned-focus-forward', 'Tab')
    forward = _surface(ui)
    next_action = actionable(forward)
    assert next_action['action'] != returned['action'], 'Physical Tab did not leave the returned action'
    return dict(before=value, origin=origin, returnedRow=returned_row, returnedControl=control,
                immediateImage=immediate_image, tab=forward, tabAction=next_action)


def _dialog_identity(value):
    return dict(accessible=value['dialog']['accessible'], hostXid=value['native']['host']['id'],
                presentation=value['native']['presentation'])


def _held_dialog(ui, value, original=None):
    _scope(value, ui.confirm_bulk['capturedRows'], 'bulk')
    _usable(value)
    assert value['cancel']['focused'] and not value['confirm']['focused'], \
        'Held trigger changed the initial Cancel selection'
    identity = _dialog_identity(value)
    assert original is None or identity == original, 'The held confirmation closed or was replaced'
    return identity


def attach(ui, owner_id):
    value = attach_rows(ui, owner_id)
    assert ui.f136_locale == 'zh_CN.UTF-8'
    fixture = NativeFixture()
    atexit.register(fixture.close)
    value['keyboardRepeat'] = set_seat_repeat()
    ui.confirm_bulk = dict(fixture=fixture, originalArea=fixture.workarea(), menu=None, held=None, texts=[])
    return value


def act(ui, op, args):
    state = ui.confirm_bulk
    strict = args.get('strict', True)
    if op == 'layout':
        return _layout(ui, args.get('height', 720), args.get('constrained', False))
    if op in ('filter', 'view'):
        if op == 'filter':
            _key(ui, 'open-filter', 'ctrl+f')
            ui.fill(SEARCH, QUERY)
        view = _view(ui, filtered(args['snapshot']))
        assert ui.find(SEARCH).text == QUERY
        return dict(view=view, query=QUERY, capture=_capture(ui, args['label']))
    if op == 'arm-bulk':
        state['texts'] = [row['text'] for row in args['rows']]
        state['capturedRows'] = args['rows']
        return _menu(ui, args['label'])
    if op == 'press-trigger':
        assert state['held'] is None
        state['held'] = monitor = KeyTrace(ui, 'Return')
        state['heldDialog'], state['heldCursor'] = None, None
        ui.action('confirm-bulk-one-trigger-keydown', 'keydown', 'Return')
        # The real menu can stay open on keydown and activate during X11's
        # release/press auto-repeat pairs. Preserve the first frame as observed;
        # do not turn this initial-keydown receipt into a later dialog capture.
        captured = _capture(ui, args['label'])
        monitor.watch(ui.windows())
        proof = monitor.read()
        assert proof['physicallyDown'], 'The trigger is not held in its first native capture'
        if captured['surface']['dialog']:
            state['heldDialog'] = (_held_dialog(ui, captured['surface']) if strict
                                   else _dialog_identity(captured['surface']))
            state['heldCursor'] = len(proof['events'])
        return dict(input=proof, physicalKeyDowns=1, eventCursor=state['heldCursor'],
                    menuMapped=state['menu']['id'] in ui.windows(), heldDialog=state['heldDialog'], **captured)
    if op == 'held-repeat':
        monitor = state['held']
        assert monitor is not None
        first_dialog = None
        def repeated_on_dialog():
            nonlocal first_dialog
            monitor.watch(ui.windows())
            proof = monitor.read()
            assert proof['physicallyDown'], 'The trigger was released before native repeat proof'
            surface = _surface(ui)
            if state['heldDialog'] is None and surface['dialog']:
                first_dialog = _capture(ui, args['label'] + '-first-dialog')
                surface = first_dialog['surface']
                monitor.watch(ui.windows())
                proof = monitor.read()
                assert proof['physicallyDown'], 'The first live dialog was not observed while the trigger was held'
                state['heldDialog'] = _held_dialog(ui, surface) if strict else _dialog_identity(surface)
                state['heldCursor'] = len(proof['events'])
                first_dialog.update(input=proof, eventCursor=state['heldCursor'], observedBeforeExplicitKeyUp=True)
            if strict:
                if state['heldDialog'] is None:
                    return None
                _held_dialog(ui, surface, state['heldDialog'])
                later = [event for event in proof['events'][state['heldCursor']:]
                         if event['type'] == 'press' and event['xid'] == state['heldDialog']['hostXid']]
                proof['postOpenHostPresses'] = later
                if not later:
                    return None
            return proof if proof['nativePresses'] >= 4 else None
        proof = ui.wait(repeated_on_dialog, 'live held confirmation followed by a new real Return repeat on its host', 5)
        captured = _capture(ui, args['label'])
        if strict:
            _held_dialog(ui, captured['surface'], state['heldDialog'])
        return dict(input=proof, physicalKeyDowns=1, explicitKeyUp=False, firstDialog=first_dialog,
                    eventCursor=state['heldCursor'], heldDialog=state['heldDialog'], **captured)
    if op == 'release-trigger':
        monitor = state['held']
        if monitor is None:
            return dict(released=False)
        before = monitor.read()
        ui.action('confirm-bulk-one-trigger-keyup', 'keyup', 'Return')
        try:
            after = ui.wait(lambda: (value if not (value := monitor.read())['physicallyDown']
                                    and value['nativeReleases'] > before['nativeReleases'] else None),
                            'physical trigger release observed on its own native window')
        finally:
            monitor.close()
            state['held'] = None
        captured = _capture(ui, args['label'])
        if strict:
            _held_dialog(ui, captured['surface'], state['heldDialog'])
            assert any(event['type'] == 'release' and event['xid'] == state['heldDialog']['hostXid']
                       for event in after['events'][len(before['events']):]), \
                'Physical trigger release was not observed on the original confirmation host'
        return dict(released=True, before=before, input=after, physicalKeyUps=1,
                    heldDialog=state['heldDialog'], **captured)
    if op == 'tap-trigger':
        _key(ui, 'fresh-window-menu-choice', 'Return')
        time.sleep(.15)
        return _capture(ui, args['label'])
    if op == 'scope':
        value = ui._settled(lambda: _surface(ui), 'stable observed confirmation surface')
        if strict:
            _scope(value, args['rows'], args.get('kind', 'bulk'))
            _usable(value)
            assert value['cancel']['focused'] and not value['confirm']['focused'], 'Cancel is not the initial selection'
        return _capture(ui, args['label'])
    if op == 'open-single':
        row = args['row']
        state['texts'] = [row['text']]
        focused = _focus(ui, filtered(args['snapshot']), row['id'], 'delete')
        original, = (item for item in focused['rows'] if item['id'] == row['id'])
        state['origin'] = original['delete']
        _key(ui, 'open-original-single-delete', 'space')
        ui.wait(lambda: _surface(ui)['dialog'], 'actual single-row removal confirmation')
        value = _surface(ui)
        if strict:
            _scope(value, [row], 'single')
            _usable(value)
            assert value['cancel']['focused'], 'Single-row confirmation did not initially select Cancel'
        return _capture(ui, args['label'])
    if op in ('escape', 'initial-cancel'):
        before = _surface(ui)
        if strict:
            assert before['dialog'] and before['cancel']['focused'], 'Cancellation probe must start at initial Cancel'
        _key(ui, op, 'Escape' if op == 'escape' else 'Return')
        if strict:
            ui.wait(lambda: _surface(ui)['dialog'] is None, 'dismissed original confirmation')
        time.sleep(.12)
        return dict(before=before, focus=_restored(ui, strict, args['label']), **_capture(ui, args['label']))
    if op == 'confirm':
        before = _surface(ui)
        assert before['dialog'] and before['cancel']['focused'], 'Explicit selection must begin at initial Cancel'
        _usable(before)
        if args['method'] == 'pointer':
            node = before['confirm']
            x, y, w, h = node['rect']
            ui.action('confirm-bulk-one-explicit-pointer-choice', 'mousemove', x + w // 2, y + h // 2, 'click', 1,
                      accessibleName=node['name'], rect=node['rect'])
            selected = before['confirm']
        else:
            assert args['method'] == 'keyboard'
            for _ in range(32):
                _key(ui, 'new-keyboard-confirm-selection', 'Tab')
                selected = _surface(ui)
                if selected['confirm']['focused']:
                    break
            else:
                raise AssertionError('Confirm is not reachable by a fresh keyboard selection')
            _usable(selected)
            _key(ui, 'one-explicit-keyboard-confirm', 'Return')
        ui.wait(lambda: _surface(ui)['dialog'] is None, 'explicitly confirmed original dialog')
        return dict(before=before, selected=selected, method=args['method'], explicitConfirmations=1,
                    focus=_restored(ui, True, args['label']), **_capture(ui, args['label']))
    if op == 'scroll':
        return _scroll(ui, args['label'], strict)
    if op == 'capture':
        return _capture(ui, args['label'])
    if op == 'reset':
        state['fixture'].withdraw()
        ui.wait(lambda: state['fixture'].workarea() == state['originalArea'], 'original private workarea restored')
        return dict(workarea=state['fixture'].workarea())
    raise ValueError('Unsupported bulk confirmation action: ' + op)
