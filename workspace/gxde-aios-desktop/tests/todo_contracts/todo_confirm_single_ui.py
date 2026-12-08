"""Physical single-delete input and read-only evidence from the original Todo seat."""
from hashlib import sha256
import json
import os
import re
import time

from PIL import ImageGrab

from todo_confirm_keys import KeyTrace, set_seat_repeat
from edit_frame_ui import _contains, _rect, _window
from f136_ui import IDENTITY, _focus, _view, attach as attach_rows
from todo_edit_conflict.ui import run as native
from todo_viewport_forms_ui import _one, _records, _text

QUERY = 'Confirm single'
TEXT = QUERY + ' 相同待办'
SEARCH, TITLE, CANCEL, REMOVE = '筛选待办文本', '删除待办', '取消', '删除'
NEW, NEW_TEXT, ACCEPT = '新建待办', '新待办内容', '确定'


def _filtered(snapshot):
    return dict(snapshot, items=[row for row in snapshot['items'] if QUERY in row['text']])


def attach(ui, owner_id):
    value = attach_rows(ui, owner_id)
    ui.single_origin, ui.single_trace, ui.single_held = None, None, None
    ui.single_repeat = set_seat_repeat()
    return value


def _sample(ui):
    find = _records(ui)
    controls = find(None)
    primary = _window(ui, ui.todo_window)
    windows = [primary] + [_window(ui, xid) for xid in ui.windows() if xid != ui.todo_window]
    if ui.single_trace:
        ui.single_trace.watch([window['id'] for window in windows])
    search = _one([c for c in controls if c['name'] == SEARCH], 'active search')
    search = _text(ui, search) if search else None
    owners = [c['name'].removeprefix('共享所有者：') for c in controls if c['name'].startswith('共享所有者：')]
    assert len(owners) <= 1, 'Ambiguous visible Todo owner'
    rows = []
    for control in controls:
        if control['role'] != 'list item':
            continue
        description = str(ui.access._call(*control['accessible'], 'org.freedesktop.DBus.Properties',
                                          'Get', 'org.a11y.atspi.Accessible', 'Description'))
        identity = IDENTITY.fullmatch(description)
        assert identity, 'A visible row lost its native ID/revision'
        rows.append(dict(control, id=identity[1], revision=int(identity[2]), description=description))
    focused = []
    for control in controls:
        if not control['focused']:
            continue
        parent = next((row for row in rows if row['accessible'] in control['ancestors']), None)
        kind = ('delete' if control['role'] == 'push button' else 'checkbox') if parent else {
            SEARCH: 'search', '新的待办内容': 'new-task', '新待办内容': 'new-task',
            '新建待办': 'new-entry', CANCEL: 'cancel', REMOVE: 'remove',
        }.get(control['name'], control['role'])
        focused.append(dict(control, kind=kind, id=parent['id'] if parent else None,
                            revision=parent['revision'] if parent else None))

    def children(parent, name):
        return [c for c in controls if c['name'] == name and c['role'] == 'push button'
                and parent['accessible'] in c['ancestors']]

    scopes = [c for c in controls if c['name'] == TITLE and children(c, CANCEL) and children(c, REMOVE)]
    # Both an independent frame and its dialog can carry the same title. The
    # nearest common title-bearing ancestor identifies the actual GX surface.
    dialog = max(scopes, key=lambda c: len(c['ancestors'])) if scopes else None
    modal = None
    if dialog:
        cancel = _one(children(dialog, CANCEL), 'scoped Cancel')
        remove = _one(children(dialog, REMOVE), 'scoped Remove')
        labels = [_text(ui, c) for c in controls if dialog['accessible'] in c['ancestors']
                  and c['role'] in ('label', 'static', 'text') and c['name']]
        transients = [w for w in windows if w['id'] != ui.todo_window and w['transientFor'] == ui.todo_window
                      and _contains(_rect(w['geometry']), dialog['rect'])]
        assert len(transients) <= 1, 'Ambiguous native confirmation owner'
        if transients:
            host, presentation = transients[0], 'transient'
        elif any(a['rect'] == _rect(primary['geometry']) and a['name'].startswith('待办 · GXDE AIOS')
                 for a in dialog['ancestorDetails']):
            host, presentation = primary, 'embedded'
        else:
            host, presentation = None, 'unresolved'
        focused_actions = [kind for kind, button in (('cancel', cancel), ('remove', remove)) if button['focused']]
        usable = bool(host and _contains(_rect(host['geometry']), dialog['rect']) and all(
            button['enabled'] and _contains(dialog['rect'], button['rect']) for button in (cancel, remove)))
        modal = dict(dialog=dialog, cancel=_text(ui, cancel), remove=_text(ui, remove), labels=labels,
                     hostXid=host['id'] if host else None, presentation=presentation, usable=usable,
                     focusedAction=focused_actions[0] if len(focused_actions) == 1 else 'other')
    new_fields = [c for c in controls if c['name'] == NEW_TEXT]
    entry_scopes = [c for c in controls if c['name'] == NEW and children(c, CANCEL) and children(c, ACCEPT)
                    and any(c['accessible'] in field['ancestors'] for field in new_fields)]
    new_entry = None
    if entry_scopes:
        entry = max(entry_scopes, key=lambda c: len(c['ancestors']))
        field = _one([c for c in new_fields if entry['accessible'] in c['ancestors']], 'new-entry text input')
        hosts = [w for w in windows if w['id'] != ui.todo_window and w['transientFor'] == ui.todo_window
                 and _contains(_rect(w['geometry']), field['rect'])]
        assert len(hosts) <= 1, 'Ambiguous native owner of the observed new-entry form'
        host = hosts[0] if hosts else None
        new_entry = dict(dialog=entry, field=_text(ui, field, selection=True),
                         cancel=_text(ui, _one(children(entry, CANCEL), 'new-entry Cancel')),
                         confirm=_text(ui, _one(children(entry, ACCEPT), 'new-entry accept')),
                         hostXid=host['id'] if host else None, nativeWindow=host,
                         transientFor=host['transientFor'] if host else None)
    return dict(monotonicNs=time.monotonic_ns(), unixNs=time.time_ns(), qtPid=ui.proc.pid,
                ownerId=owners[0] if owners else None, origin=ui.single_origin, primary=primary, windows=windows,
                inputWindow=native('xdotool', 'getwindowfocus'), activeWindow=native('xdotool', 'getactivewindow'),
                search=search, rows=rows, focused=focused, modal=modal, newEntry=new_entry)


def _photo(ui, label, window):
    assert re.fullmatch(r'[A-Za-z0-9_-]+', label)
    x, y, width, height = _rect(window['geometry'])
    assert x >= 0 and y >= 0 and width > 0 and height > 0
    path = ui.proof / (label + '.png')
    assert not path.exists(), 'Refusing to overwrite an earlier physical event capture'
    started = time.monotonic_ns()
    with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
        image.save(path)
    finished = time.monotonic_ns()
    return dict(file=str(path.relative_to('/mnt/evidence')), sha256=sha256(path.read_bytes()).hexdigest(),
                xid=window['id'], qtPid=ui.proc.pid, rect=[x, y, width, height],
                captureStartedNs=started, captureFinishedNs=finished)


def _event(ui, label, *, sample=None, physical=None):
    sample = _sample(ui) if sample is None else sample
    trace = ui.single_trace.read() if ui.single_trace else None
    photos = [_photo(ui, label + '-todo', sample['primary'])]
    if sample['modal'] and sample['modal']['hostXid'] not in (None, ui.todo_window):
        window, = (w for w in sample['windows'] if w['id'] == sample['modal']['hostXid'])
        photos.append(_photo(ui, label + '-confirmation', window))
    if sample['newEntry'] and sample['newEntry']['hostXid'] not in (None, ui.todo_window):
        photos.append(_photo(ui, label + '-new-entry', sample['newEntry']['nativeWindow']))
    value = dict(label=label, surface=sample, physical=physical, trace=trace, photos=photos,
                 traceAfterCapture=ui.single_trace.read() if ui.single_trace else None)
    path = ui.proof / (label + '.json')
    assert not path.exists(), 'Refusing to overwrite an earlier physical event observation'
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    return value


def _list(ui, args):
    view = _view(ui, _filtered(args['snapshot']))
    sample = _sample(ui)
    assert sample['modal'] is None and sample['newEntry'] is None, 'An actual form is still open over the Todo list'
    assert sample['ownerId'] == args['snapshot']['owner']['hostId']
    assert sample['search'] and sample['search']['text'] == QUERY, 'The actual search filter changed'
    assert sample['inputWindow'] == sample['activeWindow'] == ui.todo_window, 'Native focus left the original Todo'
    return dict(_event(ui, args['label'], sample=sample), view=view)


def _tap(ui, args):
    assert ui.single_held is None
    key = args['key']
    ui.single_trace = KeyTrace(ui, key)
    try:
        ui.action(args['label'], 'keydown', key, 'keyup', key, captured=ui.single_origin)
        # Read the next real rendered frame, without inserting a second activation.
        time.sleep(.12)
        return _event(ui, args['label'], physical=dict(key=key, keydowns=1, keyups=1, selection=False))
    finally:
        ui.single_trace.close()
        ui.single_trace = None


def act(ui, op, args):
    label = args['label']
    if op == 'filter':
        if not any(node.name == SEARCH for node in ui.access.nodes()):
            ui.action('single-open-search', 'key', '--clearmodifiers', 'ctrl+f')
        ui.fill(SEARCH, QUERY)
        return _list(ui, args)
    if op == 'list':
        return _list(ui, args)
    if op == 'sample':
        return _event(ui, label)
    if op == 'prepare':
        assert ui.single_held is None
        view = _focus(ui, _filtered(args['snapshot']), args['id'], 'delete')
        row, = (row for row in view['rows'] if row['id'] == args['id'])
        assert row['delete']['focused'] and row['delete']['parentRow']['id'] == row['id']
        assert row['delete']['parentRow']['revision'] == row['revision']
        x, y, width, height = row['rect']
        ui.action('single-highlight-original-row', 'mousemove', x + width // 2, y + height // 2,
                  id=row['id'], revision=row['revision'])
        ui.single_origin = dict(owner=args['snapshot']['owner'], ownerId=view['ownerId'],
                                **{key: row[key] for key in ('id', 'revision', 'text', 'done')},
                                rowAccessible=row['accessible'], deleteAccessible=row['delete']['accessible'],
                                rowRect=row['rect'], deleteRect=row['delete']['rect'])
        return dict(_list(ui, args), captured=ui.single_origin, repeatSettings=ui.single_repeat)
    if op == 'press':
        key = args['key']
        assert key in ('Return', 'KP_Enter', 'space') and ui.single_held is None
        assert ui.single_origin is not None
        ui.single_trace = KeyTrace(ui, key)
        ui.action(label, 'keydown', key, captured=ui.single_origin)
        ui.single_held = key
        if key != 'space':
            def first_dialog():
                sample = _sample(ui)
                return sample if sample['modal'] or ui.single_trace.read()['nativePresses'] > 1 else None
            sample = ui.wait(first_dialog, 'first Return/Enter confirmation or first genuine repeat')
        else:
            sample = _sample(ui)
        return _event(ui, label, sample=sample, physical=dict(key=key, keydowns=1, keyups=0))
    if op == 'repeat':
        assert ui.single_held is not None and ui.single_trace is not None
        def repeated():
            ui.single_trace.watch(ui.windows())
            trace = ui.single_trace.read()
            assert trace['physicallyDown'], 'The opener was released before genuine autorepeat'
            return trace if trace['nativePresses'] >= 4 else None
        trace = ui.wait(repeated, 'one held opener producing at least three genuine repeats', 5)
        assert all(not e['sendEvent'] for e in trace['events']), 'Synthetic XSendEvent is not physical input'
        return _event(ui, label, physical=dict(key=ui.single_held, keydowns=0, keyups=0,
                                             source='X server autorepeat after one physical keydown'))
    if op == 'release':
        assert ui.single_held is not None
        key = ui.single_held
        try:
            try:
                before = _event(ui, label + '-before')
            finally:
                ui.action(label, 'keyup', key, captured=ui.single_origin)
                ui.single_held = None
            time.sleep(.12)
            value = _event(ui, label, physical=dict(key=key, keydowns=0, keyups=1, beforeRelease=before['label']))
            assert not value['trace']['physicallyDown'], 'The physical opener is still held after keyup'
            return dict(value, beforeRelease=before)
        finally:
            ui.single_trace.close()
            ui.single_trace = None
    if op == 'dismiss-new-entry':
        assert ui.single_held is None
        before = _event(ui, label + '-before')
        entry, observed = before['surface']['newEntry'], args['observed']
        assert entry and observed['hostXid'] and entry['hostXid'] == observed['hostXid'], \
            'The observed new-entry transient is no longer present'
        assert entry['transientFor'] == observed['transientFor'] == ui.todo_window, \
            'Recovery cannot target a window without the original native Todo parent'
        assert entry['dialog']['accessible'] == observed['dialog']['accessible'] \
            and entry['field']['accessible'] == observed['field']['accessible'], \
            'Recovery cannot target a replacement form or text input'
        xid = entry['hostXid']
        ui.action(label, 'windowactivate', '--sync', xid, 'key', '--clearmodifiers', 'Escape',
                  observedXid=xid, observedParent=entry['transientFor'], captured=ui.single_origin)
        ui.wait(lambda: xid not in ui.windows(), 'only the observed owned new-entry transient closes via Escape')
        return dict(before=before, target=entry, physical=dict(key='Escape', keydowns=1, keyups=1, xid=xid),
                    after=_event(ui, label + '-after'))
    if op == 'tap':
        return _tap(ui, args)
    if op == 'choose-remove':
        assert ui.single_held == 'Return'
        before = _event(ui, label + '-before')
        events, modal = [before], before['surface']['modal']
        if not modal or modal['dialog']['accessible'] != args['dialog']:
            return dict(reached=False, reason='original-confirmation-not-open-before-selection',
                        events=events, selected=None, last=before, captured=ui.single_origin)
        # Keep the opener down, but stop sending input if its original form goes
        # away. A diagnostic baseline can legitimately make this step unreachable.
        for index in range(8):
            ui.action(label + '-tab', 'key', '--clearmodifiers', 'Tab', captured=ui.single_origin)
            time.sleep(.04)
            event = _event(ui, label + '-tab-' + str(index), physical=dict(key='Tab', keydowns=1, keyups=1, selection=True))
            assert event['trace']['physicallyDown'], 'The original Return must remain down throughout selection'
            events.append(event)
            modal = event['surface']['modal']
            if not modal or modal['dialog']['accessible'] != args['dialog']:
                return dict(reached=False, reason='original-confirmation-closed-during-selection',
                            events=events, selected=None, last=event, captured=ui.single_origin)
            if modal['remove']['focused']:
                return dict(reached=True, reason=None, events=events, selected=event, last=event,
                            captured=ui.single_origin)
        return dict(reached=False, reason='remove-not-physically-tab-reachable', events=events,
                    selected=None, last=events[-1], captured=ui.single_origin)
    raise ValueError('Unsupported single-confirmation input: ' + op)
