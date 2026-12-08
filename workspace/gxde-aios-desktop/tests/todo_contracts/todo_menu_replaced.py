"""A held, filtered Todo menu must not survive its captured ID or revision."""
import ctypes
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit

import f050

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edit_frame_native import Display, X, _Connection
from f136_ui import _control, _projection, _view
from f136_ui import act as keyboard, attach as attach_rows
from todo_edit_conflict.ui import run as native

QUERY = 'AM1208 retained menu'
TEXT = QUERY + ' identical text'
GUARD = 'Unrelated guard outside the active filter'
SEARCH = '筛选待办文本'


def _stamp():
    return dict(utc=datetime.now(timezone.utc).isoformat(), unixNs=time.time_ns(),
                monotonicNs=time.monotonic_ns())


def _filtered(snapshot):
    return dict(snapshot, items=[row for row in snapshot['items'] if QUERY in row['text']])


def _sockets(pid):
    """Join real Qt-owned socket inodes to TCP ports; never infer a PID from timing."""
    inodes = {}
    for fd in (Path('/proc') / str(pid) / 'fd').iterdir():
        try:
            match = re.fullmatch(r'socket:\[(\d+)\]', fd.readlink().as_posix())
        except FileNotFoundError:
            continue  # A real connection can close during the read-only traversal.
        if match:
            inodes[match[1]] = fd.name
    rows = []
    for family in ('tcp', 'tcp6'):
        for line in (Path('/proc') / str(pid) / 'net' / family).read_text().splitlines()[1:]:
            fields = line.split()
            if fields[9] not in inodes:
                continue
            local, remote = (address.rsplit(':', 1) for address in fields[1:3])
            rows.append(dict(qtPid=pid, fd=inodes[fields[9]], inode=fields[9], family=family,
                             localAddress=local[0], localPort=int(local[1], 16),
                             remoteAddress=remote[0], remotePort=int(remote[1], 16), state=fields[3]))
    return sorted(rows, key=lambda row: (row['family'], row['inode']))


def attach(ui, owner_id):
    value = attach_rows(ui, owner_id)
    # The press spans another GUI's edits. Disable repeat only on this private Xvfb,
    # so elapsed time cannot synthesize a second press/release while the key is held.
    X.XAutoRepeatOff.argtypes, X.XAutoRepeatOff.restype = [Display], ctypes.c_int
    connection = _Connection()
    try:
        X.XAutoRepeatOff(connection.display)
        X.XSync(connection.display, False)
    finally:
        connection.close()
    ui.menu_held = False
    return value


def _sample(ui):
    nodes = ui.access.nodes()
    controls = [_control(ui, node) for node in nodes]
    search = [node for node in nodes if node.name == SEARCH]
    origin = ui.f136_menu
    windows = [ui.window_info(ident) for ident in ui.windows()]
    return dict(observed=_stamp(), qtPid=ui.proc.pid, ownerId=ui.owner(nodes),
                rows=ui.rows(nodes), controls=controls,
                focused=[control for control in controls if control['focused']],
                focusedWindow=native('xdotool', 'getwindowfocus'), windows=windows,
                query=search[0].text if search else None,
                editor=ui.editor(nodes),
                confirmationOpen=any(node.name == '删除待办' for node in nodes),
                origin=origin,
                originalMenuMapped=bool(origin and any(window['id'] == origin['window']['id']
                                                       for window in windows)),
                heldSpace=ui.menu_held)


def _visual_confirmation(ui, captured):
    """Observe the real modal surface without traversing AT-SPI during popup transitions."""
    from PIL import ImageGrab
    samples = ui.proof / 'native-confirmation-samples.jsonl'
    focused = native('xdotool', 'getwindowfocus')
    for ident in ui.windows():
        window = ui.window_info(ident)
        relation = native('xprop', '-id', ident, 'WM_TRANSIENT_FOR', '_NET_WM_WINDOW_TYPE')
        if ident != ui.todo_window:
            parent = re.search(r'window id # (0x[0-9a-fA-F]+)', relation)
            if not parent or int(parent[1], 16) != int(ui.todo_window):
                continue
        geometry = window['geometry']
        x, y, width, height = (geometry[key] for key in ('x', 'y', 'width', 'height'))
        image_path = ui.proof / ('native-confirmation-' + str(time.monotonic_ns()) + '.png')
        with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
            image.save(image_path)
        result = subprocess.run(['tesseract', str(image_path), 'stdout', '-l', 'eng+chi_sim', '--psm', '11'],
                                env=dict(os.environ, OMP_THREAD_LIMIT='1'), text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8, check=True)
        text = ''.join(result.stdout.split())
        observed = dict(observed=_stamp(), window=window, nativeType=relation, focusedWindow=focused,
                        ocr=result.stdout, image=str(image_path.relative_to('/mnt/evidence')))
        with samples.open('a') as stream:
            stream.write(json.dumps(observed, ensure_ascii=False) + '\n')
        if '删除待办' in text and ''.join(captured['text'].split()) in text:
            assert focused in (ui.todo_window, ident), 'Confirmation lost its original Qt focus'
            return observed
    return None


def _delete_point(ui, opened):
    from PIL import ImageGrab
    ident = opened['menu']['id']
    assert ident in ui.windows(), 'Original B menu disappeared before its actual visual selection'
    window = ui.window_info(ident)
    geometry = window['geometry']
    x, y, width, height = (geometry[key] for key in ('x', 'y', 'width', 'height'))
    image_path = ui.proof / ('native-delete-item-' + str(time.monotonic_ns()) + '.png')
    with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
        image.save(image_path)
    result = subprocess.run(['tesseract', str(image_path), 'stdout', '-l', 'chi_sim', '--psm', '11', 'tsv'],
                            env=dict(os.environ, OMP_THREAD_LIMIT='1'), text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8, check=True)
    image_path.with_suffix('.tsv').write_text(result.stdout)
    lines = {}
    for line in result.stdout.splitlines()[1:]:
        fields = line.split('\t')
        if len(fields) == 12 and fields[0] == '5':
            lines.setdefault(tuple(fields[1:5]), []).append(fields)
    matches = []
    for words in lines.values():
        if ''.join(word[11] for word in words) == '删除':
            left = min(int(word[6]) for word in words)
            top = min(int(word[7]) for word in words)
            right = max(int(word[6]) + int(word[8]) for word in words)
            bottom = max(int(word[7]) + int(word[9]) for word in words)
            matches.append([x + (left + right) // 2, y + (top + bottom) // 2])
    assert len(matches) <= 1, 'Ambiguous rendered Delete action in the original native popup'
    return dict(point=matches[0], window=window, image=str(image_path.relative_to('/mnt/evidence')),
                observed=_stamp()) if matches else None


def act(ui, op, args):
    if op.startswith('todo-'):
        return f050.act(ui, op, args)
    if op == 'peer-open-delete':
        snapshot = args['snapshot']
        source = f050._row(snapshot, args['id'])
        viewport_before = ui.window_info(ui.todo_window)
        ui.action('size-peer-for-visible-confirmation', 'windowsize', '--sync', ui.todo_window, 320, 520)
        ui.wait(lambda: ui.window_info(ui.todo_window)['geometry']['height'] == 520,
                'native B viewport sized for its confirmation')
        opened = keyboard(ui, 'menu-open', dict(snapshot=snapshot, id=source['id'],
                                               control='checkbox', key='Menu'))
        rendered = ui.wait(lambda: _delete_point(ui, opened), 'rendered original B Delete menu item')
        assert native('xdotool', 'getwindowfocus') in (ui.todo_window, opened['menu']['id'])
        ui.action('press-rendered-original-delete', 'mousemove', *rendered['point'], 'mousedown', 1,
                  captured=opened['captured'], rendered=rendered)
        ui.action('release-rendered-original-delete', 'mouseup', 1,
                  captured=opened['captured'], rendered=rendered)
        ui.wait(lambda: opened['menu']['id'] not in ui.windows(), 'original B menu unmaps before modal observation')
        ui.f136_menu = None
        try:
            modal = ui.wait(lambda: _visual_confirmation(ui, opened['captured']),
                            'native B delete dialog title and exact original text')
        except AssertionError as error:
            return dict(fixtureError=str(error), opened=opened, rendered=rendered,
                        viewportBefore=viewport_before, viewportAfter=ui.window_info(ui.todo_window))
        ui.peer_confirmation = dict(captured=opened['captured'], modal=modal)
        return dict(captured=opened['captured'], modal=modal, opened=opened, rendered=rendered,
                    viewportBefore=viewport_before, viewportAfter=ui.window_info(ui.todo_window))
    if op == 'peer-confirm-delete':
        held = ui.peer_confirmation
        assert args['captured'] == held['captured']
        modal = _visual_confirmation(ui, held['captured'])
        assert modal and modal['window']['id'] == held['modal']['window']['id'], 'Original confirmation disappeared'
        # An active top-level XID does not identify the focused Qt Quick item.
        # Use the enabled confirmation button only after matching the original dialog.
        confirmed = f050.act(ui, 'todo-confirm-delete', args)
        ui.peer_confirmation = None
        return dict(captured=held['captured'], before=modal, confirmed=confirmed, submitted=_stamp())
    if op == 'filter':
        if not any(node.name == SEARCH for node in ui.access.nodes()):
            ui.action('open-todo-search', 'key', '--clearmodifiers', 'ctrl+f')
        ui.fill(SEARCH, QUERY)
        return dict(view=_view(ui, _filtered(args['snapshot'])), native=_sample(ui))
    if op == 'observe':
        view = _view(ui, _filtered(args['snapshot']))
        return dict(view=view, native=_sample(ui))
    if op == 'sample':
        return _sample(ui)
    if op == 'arm-menu':
        assert not ui.menu_held and ui.f136_menu is None
        opened = keyboard(ui, 'menu-open', dict(snapshot=_filtered(args['snapshot']),
                         id=args['id'], control='checkbox', key='Menu'))
        # Existing F050 keyboard order: first Down highlights Edit. No estimated
        # popup coordinates, accessibility action, title lookup, or QML invocation.
        ui.action('highlight-original-menu-edit', 'key', '--clearmodifiers', 'Down',
                  captured=opened['captured'], menu=opened['menu'])
        from PIL import ImageGrab
        geometry = opened['menu']['geometry']
        x, y, width, height = (geometry[key] for key in ('x', 'y', 'width', 'height'))
        import os
        image_path = ui.proof / (args['label'] + '-highlighted.png')
        with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
            image.save(image_path)
        assert native('xdotool', 'getwindowfocus') in (ui.todo_window, opened['menu']['id'])
        ui.action('press-original-highlighted-menu', 'keydown', 'space',
                  captured=opened['captured'], menu=opened['menu'])
        ui.menu_held = True
        pressed = _sample(ui)
        assert pressed['originalMenuMapped'] and not pressed['editor']['open'], \
            'Fixture requires a held menu action, not an editor opened before B acts'
        return dict(opened=opened, pressed=pressed, highlightedImage=str(image_path.relative_to('/mnt/evidence')))
    if op == 'release-stale':
        assert ui.menu_held and ui.f136_menu is not None
        before = _sample(ui)
        origin = ui.f136_menu
        assert before['focusedWindow'] in (ui.todo_window, origin['window']['id']), \
            'Stale release must remain on the original installed Todo/popup, never another window'
        # Release the existing physical gesture only. In particular, do not send
        # Return/Space to a replacement checkbox after the old popup is retired.
        ui.action('release-original-highlighted-menu', 'keyup', 'space',
                  captured=origin['captured'], menu=origin['window'])
        ui.menu_held = False
        time.sleep(.25)
        after = _sample(ui)
        if not after['originalMenuMapped']:
            ui.f136_menu = None
        return dict(before=before, after=after, physicalKeyReleases=1, physicalKeyPresses=0,
                    releaseOnlyAfterDismissal=not before['originalMenuMapped'])
    if op == 'safe-focus':
        before = _sample(ui)
        assert ui.f136_menu is None and not before['editor']['open'] and not before['confirmationOpen']
        assert before['focusedWindow'] == ui.todo_window
        assert any(control['enabled'] and control['focusable'] for control in before['focused']), \
            'Retired menu left no visible usable native focus'
        ui.action('tab-after-retired-menu', 'key', '--clearmodifiers', 'Tab')
        after = _sample(ui)
        assert after['focusedWindow'] == ui.todo_window
        assert any(control['enabled'] and control['focusable'] for control in after['focused']), \
            'Physical Tab cannot leave the retired menu safely'
        return dict(before=before, after=after)
    if op == 'fresh-toggle':
        assert not ui.menu_held and ui.f136_menu is None
        return keyboard(ui, 'toggle', dict(snapshot=_filtered(args['snapshot']), id=args['id'], sibling=None))
    raise ValueError(op)


def run(lab):
    ledger, sockets, actors = [], {}, {}
    state = None
    host_port = None

    def record(label, **value):
        item = dict(label=label, observed=_stamp(), **value)
        ledger.append(item)
        lab.save('case-ledger', ledger)
        return item

    def transport():
        observations = {}
        for name, actor in actors.items():
            if name not in lab.actors:
                continue
            if not (Path('/proc') / str(actor.identity['qtPid']) / 'fd').exists():
                observations[name] = dict(qtPid=actor.identity['qtPid'], processGone=True,
                                          actorExit=actor.pipe.proc.poll())
                continue
            rows = _sockets(actor.identity['qtPid'])
            observations[name] = rows
            for row in rows:
                if row['remotePort'] == host_port:
                    sockets.setdefault(row['localPort'], set()).add(name)
        return observations

    def call(actor, op, receipt_label, **args):
        record(receipt_label + '-begin', actor=actor.name, op=op, transport=transport())
        value = actor.call(op, **args)
        lab.save(receipt_label + '-ui', value)
        record(receipt_label + '-end', actor=actor.name, op=op, transport=transport())
        assert not value.get('fixtureError'), value.get('fixtureError')
        return value

    def boundary(label, before, request=None, writer=None):
        observed = lab.observe()
        record(label + '-raw', host=observed, transport=transport())
        after = f050._checkpoint(lab, label, before, 'todo' if request is not None else None, request)
        if request is not None:
            f050._todo_effect(before, after, request)
            receipt = after['posts'][-1]
            assert sockets.get(receipt['remotePort']) == {writer}, \
                'Host POST remote port is not proven to belong to the intended original Qt PID'
            record(label + '-writer', actor=writer, qtPid=actors[writer].identity['qtPid'], receipt=receipt)
        return after

    def fresh(phase, current, ident):
        call(actors['A'], 'safe-focus', phase + '-usable-focus')
        boundary(phase + '-focus-no-write', current)
        row = f050._row(current['todo'], ident)
        changed = call(actors['A'], 'fresh-toggle', phase + '-new-explicit-gesture',
                       snapshot=current['todo'], id=ident)
        assert changed['captured'] == dict(ownerId=current['todo']['owner']['hostId'],
                                          **{key: row[key] for key in f050.ROW_FIELDS})
        request = dict(op='update', owner=current['todo']['owner'], id=ident,
                       expectedRevision=row['revision'], patch={'done': not row['done']})
        current = boundary(phase + '-exact-new-write', current, request, 'A')
        call(actors['A'], 'observe', phase + '-a-readback', snapshot=current['todo'])
        call(actors['B'], 'todo-read', phase + '-b-readback', snapshot=current['todo'])
        boundary(phase + '-readback-no-extra-write', current)
        return current

    def stale(phase, current, held):
        seen = call(actors['A'], 'observe', phase + '-a-refreshed', snapshot=current['todo'])
        assert seen['native']['query'] == QUERY
        assert seen['view']['ownerId'] == current['todo']['owner']['hostId']
        boundary(phase + '-refresh-no-write', current)
        released = call(actors['A'], 'release-stale', phase + '-real-stale-input')
        boundary(phase + '-stale-zero-post', current)
        call(actors['B'], 'todo-read', phase + '-b-unchanged', snapshot=current['todo'])
        actual = released['after']
        checks = dict(originalMenuRetiredBeforeRelease=not seen['native']['originalMenuMapped'],
                      originalMenuRetiredAfterRelease=not actual['originalMenuMapped'],
                      noStaleEditor=not actual['editor']['open'],
                      noStaleConfirmation=not actual['confirmationOpen'],
                      unchangedReplacementRows=actual['rows'] == _projection(_filtered(current['todo'])['items']),
                      sameOwner=actual['ownerId'] == current['todo']['owner']['hostId'])
        record(phase + '-contract', captured=held['opened']['captured'], checks=checks,
               actual=actual, host=lab.observe(), transport=transport())
        assert all(checks.values()), 'Stale menu contract failed: ' + ', '.join(key for key, ok in checks.items() if not ok)

    try:
        state = lab.start_host()
        assert state['todo']['items'] == [] and state['posts'] == []
        host_port = urlsplit(state['origin']).port
        owner = state['todo']['owner']
        actors.update((name, lab.open(name, '--todo')) for name in ('A', 'B'))
        record('original-processes', identities={name: actor.identity for name, actor in actors.items()},
               hostPid=state['pid'], transport=transport())
        assert all(actor.identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']
                   for actor in actors.values())
        ids = {}
        for label, text in (('guard', GUARD), ('original', TEXT)):
            call(actors['B'], 'todo-add', 'seed-' + label, snapshot=state['todo'], text=text)
            request = dict(op='add', owner=owner, text=text)
            state = boundary('seed-' + label + '-receipt', state, request, 'B')
            ids[label] = state['todo']['items'][0]['id']
        guard = dict(f050._row(state['todo'], ids['guard']))
        original = dict(f050._row(state['todo'], ids['original']))
        call(actors['A'], 'filter', 'a-nonempty-filter', snapshot=state['todo'])
        held = call(actors['A'], 'arm-menu', 'replacement-held-menu', snapshot=state['todo'],
                    id=ids['original'], label='replacement')
        assert held['opened']['captured'] == dict(ownerId=owner['hostId'],
                                                 **{key: original[key] for key in f050.ROW_FIELDS})
        boundary('held-menu-zero-post', state)
        confirmation = call(actors['B'], 'peer-open-delete', 'b-original-confirmation',
                            snapshot=state['todo'], id=ids['original'])
        call(actors['B'], 'peer-confirm-delete', 'b-remove-original', snapshot=state['todo'],
             id=ids['original'], captured=confirmation['captured'])
        state = boundary('b-remove-original-receipt', state,
                         dict(op='remove', owner=owner, id=ids['original'], expectedRevision=original['revision']), 'B')
        call(actors['B'], 'todo-add', 'b-add-exact-same-text', snapshot=state['todo'], text=TEXT)
        state = boundary('b-replacement-receipt', state, dict(op='add', owner=owner, text=TEXT), 'B')
        replacement = dict(state['todo']['items'][0])
        ids['replacement'] = replacement['id']
        assert replacement['id'] != original['id'] and replacement['text'] == original['text']
        assert replacement['revision'] == 1 and f050._row(state['todo'], ids['guard']) == guard
        record('identity-revision-ledger', owner=owner, original=original, replacement=replacement, guard=guard)
        stale('replacement', state, held)
        state = fresh('replacement', state, replacement['id'])

        # Same native ID, newer revision: a captured action must not silently rebase.
        row = f050._row(state['todo'], replacement['id'])
        held = call(actors['A'], 'arm-menu', 'revision-held-menu', snapshot=state['todo'],
                    id=row['id'], label='revision')
        boundary('revision-held-zero-post', state)
        call(actors['B'], 'todo-check', 'b-change-original-revision', snapshot=state['todo'], id=row['id'])
        state = boundary('b-revision-receipt', state,
                         dict(op='update', owner=owner, id=row['id'], expectedRevision=row['revision'],
                              patch={'done': not row['done']}), 'B')
        record('changed-revision-ledger', captured=held['opened']['captured'],
               current=f050._row(state['todo'], row['id']))
        stale('revision', state, held)
        state = fresh('revision', state, row['id'])
        assert f050._row(state['todo'], ids['guard']) == guard
        assert len(state['posts']) == 7
        return dict(owner=owner, ids=ids, guard=guard, finalRows=state['todo']['items'],
                    aWrites=2, bWrites=5, staleAttempts=2, stalePosts=0,
                    postOwnership={str(port): sorted(names) for port, names in sockets.items()},
                    ledger='case-ledger.json')
    finally:
        # Failure is retained before cleanup. Normal WM closes are not stale-action
        # evidence; the Host remains alive to witness every shutdown boundary.
        active_error = sys.exc_info()[0] is not None
        cleanup_errors = []
        if lab.host is not None:
            record('before-cleanup', host=lab.observe(), transport=transport())
        for actor in reversed(list(lab.actors.values())):
            try:
                record('close-' + actor.name + '-begin', qtPid=actor.identity['qtPid'])
                result = lab.close(actor)
                record('close-' + actor.name + '-end', result=result)
            except Exception as error:
                record('close-' + actor.name + '-failed', error=str(error), actorExit=actor.pipe.proc.poll())
                cleanup_errors.append(str(error))
        if lab.host is not None and not lab.actors:
            final = lab.stop_host()
            record('host-natural-exit', host=final, processes=lab.processes)
            if state is not None:
                assert final['todo'] == state['todo'] and final['posts'] == state['posts'], \
                    'Cleanup changed real Host state or POST receipts'
        if cleanup_errors and not active_error:
            raise AssertionError('Natural cleanup failed: ' + '; '.join(cleanup_errors))
