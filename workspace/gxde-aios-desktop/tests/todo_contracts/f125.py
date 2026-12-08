"""F125: two physical X11 row drags against one native Todo owner."""
import os
import time

from f050 import _todo_effect


_FIELDS = ('id', 'revision', 'text', 'done')
_PROFILE_KEYS = ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME')
_QUIET_SECONDS = 3.2  # More than two stock 1500 ms polling intervals.


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _projection(snapshot):
    return [{key: row[key] for key in _FIELDS} for row in snapshot['items']]


def _unique(nodes, predicate, description):
    found = [node for node in nodes if predicate(node)]
    _require(len(found) == 1, 'Missing unique physical target: ' + description)
    return found[0]


def _view(ui):
    nodes = ui.access.nodes()
    rows = ui.rows(nodes)
    owner = _unique(nodes, lambda node: node.name.startswith('共享所有者：'), 'visible owner')
    targets = []
    for row in rows:
        description = 'ID={}; revision={}'.format(row['id'], row['revision'])
        item = _unique(nodes, lambda node: node.description == description, description)
        check = ui.row_control(row['id'], 'checkbox', nodes=nodes)
        label = ui.row_control(row['id'], 'label', nodes=nodes)
        x, y, width, height = item.rect
        left, top, label_width, label_height = label.rect
        _require(left >= check.rect[0] + check.rect[2] and label_width >= 16,
                 'No visible ID-bound text lane after the row checkbox')
        point = [left + label_width // 2, top + label_height // 2]
        _require(x < point[0] < x + width, 'Drag point is outside its ID-bearing row')
        targets.append(dict(id=row['id'], revision=row['revision'], rect=list(item.rect),
                            checkboxRect=list(check.rect), labelRect=list(label.rect),
                            point=point, enabled=check.enabled))
    return dict(ownerId=owner.name.removeprefix('共享所有者：'), rows=rows, rowTargets=targets,
                window=ui.window_info(ui.todo_window), qtPid=ui.proc.pid,
                display=os.environ.get('DISPLAY', ''),
                sessionBus=os.environ.get('DBUS_SESSION_BUS_ADDRESS', ''),
                profile={key: os.environ.get(key, '') for key in _PROFILE_KEYS},
                actionCount=len(ui.actions), held=ui._f125_held,
                messages=sorted({value for node in nodes for value in (node.name, node.text) if value}))


def _matching_view(ui, snapshot, geometry=None, notice=None):
    previous, since = None, time.monotonic()

    def matching():
        nonlocal previous, since
        value = _view(ui)
        matches = (value['ownerId'] == snapshot['owner']['hostId']
                   and value['rows'] == _projection(snapshot)
                   and all(row['enabled'] for row in value['rowTargets']))
        if notice is not None:
            matches = matches and (any(notice in text for text in value['messages']) if notice
                                   else not any('todo/stale-order' in text for text in value['messages']))
        if not matches or value != previous:
            previous, since = value, time.monotonic()
            return None
        return value if time.monotonic() - since >= .25 else None

    value = ui.wait(matching, 'F125 screen-ordered IDs, versions, owner and settled geometry')
    if geometry is not None:
        _require(value['window']['geometry'] == geometry, 'Row gesture changed Todo window geometry')
    return value


def act(ui, op, args):
    """Only stock AT-SPI reads and logged physical XTEST input; never business setters."""
    snapshot = args['snapshot']
    geometry = args.get('geometry')
    if op == 'attach':
        attachment = ui.attach(snapshot['owner']['hostId'])
        ui._f125_held = None
        value = _matching_view(ui, snapshot, geometry)
        _require(value['actionCount'] == 0, 'Cold/default open needed physical navigation or repair')
        return dict(value, attachment=attachment)
    if op == 'view':
        value = _matching_view(ui, snapshot, geometry, args.get('notice'))
        if 'held' in args:
            _require(bool(value['held']) == args['held'], 'Unexpected mouse gesture lifetime')
        return value

    before = _matching_view(ui, snapshot, geometry)
    if op in ('add', 'click', 'press'):
        _require(ui._f125_held is None, 'Cannot start another input while the left button is held')
        ui.action('f125-activate-owned-todo', 'windowactivate', '--sync', ui.todo_window)
    if op == 'add':
        text = args['text']
        _require(text.isascii() and text.strip() == text and text, 'Use nonempty synthetic ASCII text')
        old_ids = {row['id'] for row in before['rows']}
        ui.fill('新的待办内容', text)
        ui.click('添加', kind='f125-add-synthetic-row')

        def added():
            rows = ui.rows()
            fresh = [row for row in rows if row['id'] not in old_ids]
            if not fresh:
                return None
            _require(len(fresh) == 1 and fresh[0]['text'] == text and fresh[0]['done'] is False,
                     'Physical add did not expose exactly the submitted synthetic row')
            return fresh[0]

        return dict(typedText=text, addedRow=ui.wait(added, 'F125 real added ID and revision'))
    if op in ('click', 'press'):
        targets = {row['id']: row for row in before['rowTargets']}
        source = targets[args['id']]
        start = source['point']
        if op == 'click':
            ui.action('f125-row-click-without-drag', 'mousemove', '--sync', *start, 'click', 1,
                      id=args['id'], revision=source['revision'], point=start, rowRect=source['rect'])
            row, = (row for row in before['rows'] if row['id'] == args['id'])
            return dict(before=before, captured=dict(ownerId=before['ownerId'], **row))
        before_id = args['beforeId']
        target = targets[before_id] if before_id is not None else before['rowTargets'][-1]
        tx, ty, tw, th = target['rect']
        point = [target['point'][0], ty + (th // 4 if before_id is not None else 3 * th // 4)]
        _require(tx < point[0] < tx + tw and ty < point[1] < ty + th, 'Drop slot is not inside a row')
        _require(abs(point[1] - start[1]) >= max(24, source['rect'][3]),
                 'Physical mouse movement must cross at least one full row height')
        held = dict(owner=snapshot['owner'], id=args['id'], rowRevision=source['revision'],
                    expectedOrderRevision=snapshot['orderRevision'],
                    observedOrder=[row['id'] for row in before['rows']], beforeId=before_id,
                    pressPoint=start, point=point, windowGeometry=before['window']['geometry'],
                    revisionSource='native snapshot matched to pre-press AT-SPI ID/version/order',
                    button=1, outside=False)
        ui.action('f125-row-press', 'mousemove', '--sync', *start, 'mousedown', 1,
                  captured=held, rowRect=source['rect'])
        ui._f125_held = held
        ui.action('f125-row-move-with-button-held', 'sleep', .08, 'mousemove', '--sync', *point,
                  'sleep', .12, captured=held)
        after = _matching_view(ui, snapshot, geometry)
        return dict(captured=held, before=before, after=after)
    if op in ('outside', 'release'):
        held = ui._f125_held
        _require(held is not None, 'A physical row press must precede release')
        _require(before['window']['geometry'] == held['windowGeometry'], 'Held window moved or resized')
        if op == 'outside':
            left = min(row['rect'][0] for row in before['rowTargets'])
            x = before['window']['geometry']['x'] + 1
            _require(x < left, 'No owned window gutter outside the Todo list')
            point = [x, held['point'][1]]
            ui.action('f125-held-move-outside-list', 'mousemove', '--sync', *point, 'sleep', .12,
                      captured=held, point=point)
            ui._f125_held = dict(held, point=point, outside=True)
            return dict(before=before, after=_matching_view(ui, snapshot, geometry))
        # In particular, do not activate, click, re-press or re-target A after B's commit.
        ui.action('f125-held-row-release', 'mouseup', 1, captured=held,
                  observedOrder=[row['id'] for row in before['rows']])
        ui._f125_held = None
        return dict(captured=held, beforeRelease=before)
    raise ValueError('Unsupported F125 operation: ' + op)


def _same_state(before, after, label):
    _require(after['pid'] == before['pid'], label + ': host process changed')
    _require(after['posts'] == before['posts'], label + ': unexpected completed HTTP POST or retry')
    _require(after['todo'] == before['todo'], label + ': native Todo state changed')


def _quiet(lab, state, label):
    started = time.monotonic()

    def unchanged():
        current = lab.observe()
        _same_state(state, current, label)
        return current if time.monotonic() - started >= _QUIET_SECONDS else None

    current = lab.wait(unchanged, label, seconds=12)
    lab.save(label, dict(observation=current, quietSeconds=time.monotonic() - started))
    return current


def _one_post(lab, before, request, label, *, ok=True, code=None):
    count = len(before['posts'])

    def completed():
        current = lab.observe()
        _require(current['pid'] == before['pid'], label + ': host changed during gesture')
        _require(current['posts'][:count] == before['posts'], label + ': prior receipts changed')
        _require(count <= len(current['posts']) <= count + 1, label + ': extra HTTP POST or automatic retry')
        return current if len(current['posts']) == count + 1 else None

    current = lab.wait(completed, label + ' completed real HTTP POST')
    lab.save(label, current)
    receipt = current['posts'][-1]
    _require(receipt['service'] == 'todo' and receipt['status'] == 200, label + ': not a native Todo reply')
    _require(receipt['request'] == request, label + ': request lost its captured ID, owner or CAS')
    _require(receipt['response']['ok'] is ok, label + ': unexpected native acceptance')
    if code is not None:
        _require(receipt['response'].get('code') == code, label + ': wrong refusal code')
    _require(receipt['response']['snapshot'] == current['todo'], label + ': reply and native read disagree')
    _require(current['todo']['owner'] == before['todo']['owner'], label + ': owner changed')
    _require(receipt['sequence'] > (before['posts'][-1]['sequence'] if count else 0),
             label + ': receipt sequence did not advance')
    return current


def _only_order_changed(before, after, order):
    _require([row['id'] for row in after['items']] == order, 'Native row order differs from physical drop slot')
    _require({row['id']: row for row in after['items']} == {row['id']: row for row in before['items']},
             'Reordering changed membership, row versions, timestamps or other row fields')
    _require({key: value for key, value in before.items() if key not in ('items', 'orderRevision')}
             == {key: value for key, value in after.items() if key not in ('items', 'orderRevision')},
             'Reordering changed non-order snapshot fields')
    _require(isinstance(after['orderRevision'], str) and after['orderRevision']
             and after['orderRevision'] != before['orderRevision'], 'Committed reorder did not advance order CAS')


def _open_pair(lab, snapshot):
    actors = {name: lab.open(name, '--todo') for name in ('A', 'B')}
    views = {name: actor.call('attach', snapshot=snapshot) for name, actor in actors.items()}
    a, b = views['A'], views['B']
    _require(a['qtPid'] != b['qtPid'], 'A and B must be separate original Qt processes')
    _require(a['display'] and b['display'] and a['display'].split('.')[0] != b['display'].split('.')[0],
             'A and B must use separate physical X screens')
    _require(a['sessionBus'] and b['sessionBus'] and a['sessionBus'] != b['sessionBus'],
             'A and B must use separate private session buses')
    for key in _PROFILE_KEYS:
        _require(a['profile'][key] and b['profile'][key] and a['profile'][key] != b['profile'][key],
                 'A and B must have separate Qt profiles: ' + key)
    return actors, views


def run(lab):
    """Exercise the installed UI and real HTTP receipts, then restart Host and both Qt clients."""
    boot = lab.start_host()
    lab.save('f125-empty-host', boot)
    _require(boot['todo']['items'] == [] and boot['posts'] == [], 'F125 must start with empty private storage')
    owner = boot['todo']['owner']
    _require(owner['namespace'] == 'user' and owner['workspaceId'] is None and owner['sessionId'] is None,
             'F125 requires the real host user-level owner')
    _require(isinstance(boot['todo']['orderRevision'], str) and boot['todo']['orderRevision'], 'Missing native order CAS')
    actors, first_open = _open_pair(lab, boot['todo'])
    a, b = actors['A'], actors['B']
    lab.save('f125-first-open', first_open)
    _same_state(boot, lab.observe(), 'untouched two-window open')

    state, added = boot, []
    for text in ('F125 alpha', 'F125 bravo', 'F125 charlie'):
        physical = a.call('add', snapshot=state['todo'], text=text)
        next_state = _one_post(lab, state, dict(op='add', owner=owner, text=text), 'f125-add-' + text.split()[-1])
        old_ids = {row['id'] for row in state['todo']['items']}
        fresh = [row for row in next_state['todo']['items'] if row['id'] not in old_ids]
        _require(len(fresh) == 1, 'One physical add must produce one native identity')
        row = fresh[0]
        _require(row['text'] == text and row['revision'] == 1 and row['done'] is False, 'Unexpected added row fields')
        _require(physical['addedRow'] == {key: row[key] for key in _FIELDS}, 'UI added ID/version differs from receipt')
        _require([item for item in next_state['todo']['items'] if item['id'] != row['id']] == state['todo']['items'],
                 'Adding a synthetic row changed another row')
        added.append(row)
        state = next_state
    seeded = state
    views = {name: actor.call('view', snapshot=seeded['todo'], held=False) for name, actor in actors.items()}
    geometry = {name: view['window']['geometry'] for name, view in views.items()}
    order = [row['id'] for row in seeded['todo']['items']]
    _require(len(order) == len(set(order)) == 3 and len({row['text'] for row in added}) == 3, 'Need three distinct rows')
    first, middle, last = order
    lab.save('f125-seeded-identities', dict(observation=seeded, addedRows=added, windows=views))
    for name, actor in actors.items():
        lab.photo(actor, 'f125-' + name.lower() + '-seeded')

    click = a.call('click', snapshot=seeded['todo'], geometry=geometry['A'], id=middle)
    clicked = next(row for row in seeded['todo']['items'] if row['id'] == middle)
    request = dict(op='update', owner=owner, id=middle, expectedRevision=clicked['revision'],
                   patch={'done': not clicked['done']})
    _require(click['captured'] == dict(ownerId=owner['hostId'], **{key: clicked[key] for key in _FIELDS}),
             'Label click did not capture the original row ID and revision')
    toggled = _one_post(lab, seeded, request, 'f125-label-click-receipt')
    _todo_effect(seeded, toggled, request)
    lab.save('f125-click-input', dict(click, after=a.call('view', snapshot=toggled['todo'],
             geometry=geometry['A'], held=False), receipt=toggled['posts'][-1]))
    seeded = _quiet(lab, toggled, 'f125-label-click-no-duplicate')
    a.call('press', snapshot=seeded['todo'], geometry=geometry['A'], id=first, beforeId=None)
    outside = a.call('outside', snapshot=seeded['todo'], geometry=geometry['A'])
    lab.photo(a, 'f125-a-held-outside-list')
    outside_release = a.call('release', snapshot=seeded['todo'], geometry=geometry['A'])
    lab.save('f125-outside-input', dict(outside=outside, release=outside_release))
    _quiet(lab, seeded, 'f125-outside-release-no-write')
    a.call('view', snapshot=seeded['todo'], geometry=geometry['A'], held=False)

    held_a = a.call('press', snapshot=seeded['todo'], geometry=geometry['A'], id=first, beforeId=None)
    lab.save('f125-a-press-time-capture', held_a)
    lab.photo(a, 'f125-a-held-before-b')
    _same_state(seeded, lab.observe(), 'A press and movement before release')
    held_b = b.call('press', snapshot=seeded['todo'], geometry=geometry['B'], id=last, beforeId=first)
    lab.photo(b, 'f125-b-held-winning-drag')
    released_b = b.call('release', snapshot=seeded['todo'], geometry=geometry['B'])
    lab.save('f125-b-winning-input', dict(press=held_b, release=released_b))
    revision = seeded['todo']['orderRevision']
    winner = _one_post(lab, seeded, dict(op='move', owner=owner, id=last, beforeId=first,
                                       expectedOrderRevision=revision), 'f125-winning-receipt')
    winning_order = [last, first, middle]
    _only_order_changed(seeded['todo'], winner['todo'], winning_order)
    b.call('view', snapshot=winner['todo'], geometry=geometry['B'], held=False)
    observed_while_held = a.call('view', snapshot=winner['todo'], geometry=geometry['A'], held=True)
    _require(observed_while_held['held'] == held_a['captured'], 'A replaced its press-time capture after the poll')
    lab.save('f125-a-observes-winner-while-held', dict(window=observed_while_held, observation=lab.observe()))
    lab.photo(a, 'f125-a-new-order-still-held')
    _same_state(winner, lab.observe(), 'A observes B without releasing or retrying')
    released_a = a.call('release', snapshot=winner['todo'], geometry=geometry['A'])
    lab.save('f125-a-stale-release-input', released_a)
    stale = _one_post(lab, winner, dict(op='move', owner=owner, id=first, beforeId=None,
                                      expectedOrderRevision=revision), 'f125-stale-order-receipt',
                      ok=False, code='todo/stale-order')
    _require(stale['todo'] == winner['todo'], 'Stale release changed the winning order or another field')
    refusal = a.call('view', snapshot=stale['todo'], held=False, notice='todo/stale-order')
    # Record refusal layout without letting it suppress recovery and cold receipts.
    refusal_geometry = refusal['window']['geometry']
    lab.save('f125-visible-refusal', refusal)
    lab.photo(a, 'f125-a-stale-order-refusal')
    quiet_stale = _quiet(lab, stale, 'f125-stale-no-retry')
    race = quiet_stale['posts'][len(seeded['posts']):]
    _require(len(race) == 2 and [post['response']['ok'] for post in race] == [True, False],
             'Held race must have exactly one winning and one stale-order response')
    _require(all(post['request']['owner'] == owner and post['request']['expectedOrderRevision'] == revision
                 for post in race), 'Race did not share the exact original owner and captured order CAS')

    fresh = a.call('press', snapshot=stale['todo'], geometry=refusal_geometry, id=first, beforeId=None)
    _require(fresh['captured']['expectedOrderRevision'] != held_a['captured']['expectedOrderRevision'],
             'Recovery reused the stale gesture CAS')
    lab.photo(a, 'f125-a-fresh-recovery-drag')
    fresh_release = a.call('release', snapshot=stale['todo'], geometry=refusal_geometry)
    lab.save('f125-fresh-gesture-input', dict(press=fresh, release=fresh_release))
    recovered = _one_post(lab, stale, dict(op='move', owner=owner, id=first, beforeId=None,
                                         expectedOrderRevision=stale['todo']['orderRevision']), 'f125-recovery-receipt')
    final_order = [last, middle, first]
    _only_order_changed(stale['todo'], recovered['todo'], final_order)
    final_views = {name: actor.call('view', snapshot=recovered['todo'], held=False, notice='')
                   for name, actor in actors.items()}
    lab.save('f125-recovered-windows', final_views)
    for name, actor in actors.items():
        lab.photo(actor, 'f125-' + name.lower() + '-recovered')
    final = _quiet(lab, recovered, 'f125-recovered-no-extra-post')
    _require(len(final['posts']) == 7, 'Only three adds, one label toggle, winning move, stale move and explicit recovery are allowed')
    for actor in actors.values():
        lab.close(actor)
    closed = lab.observe()
    _same_state(final, closed, 'graceful first-generation Qt shutdown')
    lab.save('f125-before-host-shutdown', closed)
    lab.stop_host()

    cold = lab.start_host()
    lab.save('f125-cold-host-before-qt', cold)
    _require(cold['pid'] != boot['pid'], 'Cold proof must use a new native Host process')
    _require(cold['todo'] == final['todo'] and cold['posts'] == [], 'Cold host lost order/fields or performed a repair POST')
    cold_actors, cold_views = _open_pair(lab, cold['todo'])
    original_pids = {view['qtPid'] for view in first_open.values()}
    for name, actor in cold_actors.items():
        view = cold_views[name]
        _require(view['qtPid'] not in original_pids, 'Cold window is an old Qt process')
        _require(view['profile'] == first_open[name]['profile'], 'Cold window did not reuse its own original profile')
        lab.photo(actor, 'f125-' + name.lower() + '-cold-first-open')
    lab.save('f125-two-cold-open-windows', cold_views)
    _quiet(lab, cold, 'f125-cold-no-repair-post')
    cold_final_views = {}
    for name, actor in cold_actors.items():
        cold_final_views[name] = actor.call('view', snapshot=final['todo'], held=False)
        lab.close(actor)
    cold_closed = lab.observe()
    _same_state(cold, cold_closed, 'cold windows and graceful shutdown without repair')
    lab.save('f125-cold-final-receipts', cold_closed)
    lab.stop_host()

    phase_geometry = dict(
        recovered={name: view['window']['geometry'] for name, view in final_views.items()},
        coldFirstOpen={name: view['window']['geometry'] for name, view in cold_views.items()},
        coldFinal={name: view['window']['geometry'] for name, view in cold_final_views.items()})
    geometry_checks = {phase: actual == geometry for phase, actual in phase_geometry.items()}
    geometry_checks['refusal'] = (
        all(refusal_geometry[key] == geometry['A'][key] for key in ('x', 'y', 'width'))
        and refusal_geometry['height'] >= geometry['A']['height'])
    lab.save('f125-cross-phase-geometry', dict(baseline=geometry, refusal=refusal_geometry,
                                            phases=phase_geometry, checks=geometry_checks))
    _require(all(geometry_checks.values()), 'Cross-phase Todo geometry changed: '
             + ', '.join(phase for phase, passed in geometry_checks.items() if not passed))

    return dict(case='F125', owner=owner, ids={row['text']: row['id'] for row in added},
                rowVersions={row['id']: row['revision'] for row in seeded['todo']['items']}, initialOrder=order,
                winningOrder=winning_order, finalOrder=final_order,
                orderRevisions=dict(pressed=revision, winner=winner['todo']['orderRevision'],
                                    recovered=final['todo']['orderRevision']),
                boundaries=dict(click=[3, 4], outsideRelease=[4, 4], race=[4, 6], recovery=[6, 7], cold=[0, 0]),
                raceReplies=[post['sequence'] for post in race], staleCode='todo/stale-order',
                noRetry=True, unchangedRowFieldsDuringDrag=True, windowMoved=False, refusalGeometry=refusal_geometry,
                coldWindows=2, coldRepairPosts=0,
                input='physical X11 mouse row drag; ASCII keyboard entry only',
                notClaimed=['keyboard drag', 'touch', 'Windows'])
