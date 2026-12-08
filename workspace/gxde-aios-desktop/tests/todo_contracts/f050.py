"""Installed F050: normal Todo edits and a draft-only Portal factory handoff."""
from hashlib import sha256
import json
import time
from uuid import uuid4


# DeskStore::factoryActions labels the local "todo" action this way. It does
# not add a Todo: Main.qml passes its text to TodoWindow.appendDraft.
FACTORY_TODO = '送入待办草稿'
ROW_FIELDS = ('id', 'revision', 'text', 'done')
CHECKED = 1 << 4


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def _projection(snapshot):
    return [{key: row[key] for key in ROW_FIELDS} for row in snapshot['items']]


def _row(snapshot, ident):
    rows = [row for row in snapshot['items'] if row['id'] == ident]
    _require(len(rows) == 1, 'Expected one original Todo ID: ' + ident)
    return rows[0]


def _validate(value):
    todo, portal = value['todo'], value['portal']
    owner = todo['owner']
    _require(isinstance(owner['hostId'], str) and owner['hostId']
             and owner == dict(namespace='user', hostId=owner['hostId'],
                               workspaceId=None, sessionId=None),
             'Todo must have exactly one canonical user owner')
    _require(portal['scope']['hostId'] == owner['hostId']
             and portal['scope']['workspaceId'] is None
             and portal['scope']['sessionId'] is None,
             'Portal and Todo must belong to the same native user host')
    _require(isinstance(todo['orderRevision'], str) and todo['orderRevision'],
             'Todo omitted its authoritative order revision')
    for snapshot in (todo, portal):
        ids = [row['id'] for row in snapshot['items']]
        _require(all(isinstance(ident, str) and ident for ident in ids)
                 and len(ids) == len(set(ids)), 'Missing or duplicate authoritative IDs')
    for row in todo['items']:
        _require(all(row[key] == item for key, item in owner.items()),
                 'A Todo row escaped the exact user owner')
        _require(type(row['revision']) is int and row['revision'] > 0
                 and type(row['done']) is bool and isinstance(row['text'], str)
                 and type(row['createdAt']) is int and type(row['updatedAt']) is int
                 and 0 <= row['createdAt'] <= row['updatedAt'],
                 'Invalid Todo revision, completion, or timestamps')
    sequences = [post['sequence'] for post in value['posts']]
    _require(all(type(sequence) is int for sequence in sequences)
             and sequences == sorted(set(sequences)), 'Completed POST receipts lost their order')
    _require(all(post['service'] in ('todo', 'portal') for post in value['posts']),
             'Unexpected service in the completed POST ledger')


def _checkpoint(lab, label, before, service=None, request=None):
    """Assert complete real receipts, including zero-write boundaries."""
    expected = len(before['posts']) + int(service is not None)
    started = time.monotonic()

    def observed():
        value = lab.observe()
        _validate(value)
        _require(value['pid'] == before['pid'], 'Host changed inside a generation')
        _require(value['todo']['owner'] == before['todo']['owner']
                 and value['portal']['scope'] == before['portal']['scope'],
                 'An action changed the selected authority')
        _require(len(value['posts']) <= expected, label + ': extra real HTTP POST')
        _require(value['posts'][:len(before['posts'])] == before['posts'],
                 'A completed receipt changed after its boundary')
        if len(value['posts']) < expected:
            return None
        if service is None:
            _require(value['todo'] == before['todo'] and value['portal'] == before['portal'],
                     label + ': read/draft/selection/shutdown changed business state')
        else:
            receipt = value['posts'][-1]
            _require(receipt['service'] == service and receipt['request'] == request
                     and receipt['status'] == 200 and receipt['response']['ok'] is True
                     and receipt['response']['snapshot'] == value[service],
                     label + ': actual POST fields or confirmed response differ')
            other = 'portal' if service == 'todo' else 'todo'
            _require(value[other] == before[other], label + ': mutation crossed into the other service')
            if service == 'todo':
                _require(receipt['response'] == dict(ok=True, snapshot=value['todo']),
                         'Todo success was not the stock confirmed response')
        # Continue observing a zero-write boundary, rather than merely sampling
        # immediately after a physical gesture. Later exact totals also cover
        # any delayed, duplicate, or shutdown submission.
        return value if service is not None or time.monotonic() - started >= .4 else None

    value = lab.wait(observed, label)
    lab.save(label, value)
    return value


def _todo_effect(before, after, request):
    old, new = before['todo'], after['todo']
    if request['op'] == 'add':
        previous = {row['id'] for row in old['items']}
        added = [row for row in new['items'] if row['id'] not in previous]
        _require(len(added) == 1, 'An explicit add must confirm exactly one fresh ID')
        target = added[0]
        _require(target['text'] == request['text'] and target['revision'] == 1
                 and target['done'] is False and new['items'] == [target, *old['items']]
                 and new['orderRevision'] != old['orderRevision'],
                 'Add changed another row, completion, revision, or prepend order')
        return target
    original = _row(old, request['id'])
    _require(original['revision'] == request['expectedRevision'],
             'Mutation did not send the captured original revision')
    if request['op'] == 'remove':
        _require(new['items'] == [row for row in old['items'] if row['id'] != original['id']]
                 and new['orderRevision'] != old['orderRevision'],
                 'Delete retained its ID or changed another complete row/order')
        return original
    _require(request['op'] == 'update' and set(request['patch']) in ({'text'}, {'done'}),
             'Normal editing must use one exact text or completion patch')
    target = _row(new, original['id'])
    changed = set(request['patch']) | {'revision', 'updatedAt'}
    _require(all(target[key] == value for key, value in request['patch'].items())
             and target['revision'] == original['revision'] + 1
             and target['updatedAt'] >= original['updatedAt']
             and {key: value for key, value in target.items() if key not in changed}
             == {key: value for key, value in original.items() if key not in changed}
             and new['items'] == [target if row['id'] == target['id'] else row for row in old['items']]
             and new['orderRevision'] == old['orderRevision'],
             'Update changed identity, unrelated bytes, completion, or order beyond its patch')
    return target


def _node(ui, nodes, name, role=None):
    matches = [node for node in nodes if node.name == name
               and (role is None or ui.access.roles.get((node.name, node.rect)) == role)]
    _require(len(matches) <= 1, 'Ambiguous physical control: ' + name)
    return matches[0] if matches else None


def _click_role(ui, name, role, kind):
    node = ui.wait(lambda: _node(ui, ui.access.nodes(), name, role), name + ' ' + role)
    _require(node.enabled, 'Disabled physical control: ' + name)
    x, y, width, height = node.rect
    ui.action(kind, 'mousemove', x + width // 2, y + height // 2, 'click', 1,
              accessibleName=name, role=role, rect=list(node.rect))


def _row_command(ui, source, edit):
    # GX renders this menu as its own Qt popup window on X11. Its menu items
    # are not exported under the Todo window's accessibility root.
    nodes = ui.access.nodes()
    desc = f"ID={source['id']}; revision={source['revision']}"
    row, = (n for n in nodes if n.description == desc)
    button = ui._row_control(nodes, row, '管理待办：' + source['text'])
    previous = set(ui.windows())
    ui._click_node(button, 'open-original-row-menu', id=source['id'], revision=source['revision'])
    def mapped():
        windows = set(ui.windows()) - previous
        _require(len(windows) <= 1, 'More than one window opened for the captured Todo row')
        return ui.window_info(windows.pop()) if windows else None
    menu = ui.wait(mapped, 'mapped row menu belonging to the installed Qt PID')
    # On X11 focus stays on the Todo window; Qt dispatches keys to its open menu.
    # Navigate forward: Up from no selection does not wrap to Delete. Qt skips
    # disabled moves and the separator. The first enabled action is always Edit.
    rows = ui.rows(nodes)
    steps = 1 if edit else 2 + int(source['id'] != rows[0]['id']) + int(source['id'] != rows[-1]['id'])
    ui.action('select-native-row-command', 'key', '--clearmodifiers', '--delay', 100, *(['Down'] * steps), 'Return',
              menu=menu, id=source['id'], intended='edit' if edit else 'delete')


def _no_chat(nodes):
    _require(not any(node.name == '消息草稿' for node in nodes),
             'The local factory action must not open a model/chat composer')


def _todo_view(ui, snapshot, draft=''):
    owner = snapshot['owner']['hostId']
    if ui.todo_window is None:
        ui.attach(owner)
    expected = _projection(snapshot)

    def observed():
        nodes = ui.access.nodes()
        _no_chat(nodes)
        field = _node(ui, nodes, '新的待办内容')
        add = _node(ui, nodes, '添加')
        if bool(field) != bool(add):
            return None
        draft_text = field.text if field else ''
        add_enabled = bool(add and add.enabled)
        owners = [node.name.removeprefix('共享所有者：') for node in nodes
                  if node.name.startswith('共享所有者：')]
        rows = ui.rows(nodes)
        if (owners != [owner] or rows != expected or draft_text != draft
                or (field is not None and not field.enabled) or add_enabled != bool(draft) or ui.editor(nodes)['open']):
            return None
        return dict(ownerId=owner, rows=rows, draft=draft_text, addEnabled=add_enabled,
                    editorOpen=False)

    value = ui.wait(observed, 'exact Todo owner, IDs, revisions, completion, order and draft')
    return dict(value, window=ui.window_info(ui.todo_window))


def _portal_window(ui):
    def observed():
        windows = [ui.window_info(ident) for ident in ui.windows()]
        matches = [window for window in windows if window['name'] == '传送门 · GXDE AIOS'
                   or window['name'].startswith('传送门 · GXDE AIOS — ')]
        _require(len(matches) <= 1, 'Duplicate installed Portal windows')
        return matches[0] if matches else None
    return ui.wait(observed, 'original installed --portal window')


def _portal_view(ui, snapshot, selected):
    window = _portal_window(ui)
    names = [item['name'] for item in snapshot['items']]
    _require(len(names) == len(set(names)), 'Synthetic Portal names must identify unique receipt rows')

    def observed():
        nodes = ui.access.nodes()
        _no_chat(nodes)
        checks = sorted((node for node in nodes if node.name.startswith('选择 ')),
                        key=lambda node: (node.rect[1], node.rect[0]))
        if [node.name for node in checks] != ['选择 ' + name for name in names]:
            return None
        if not names and _node(ui, nodes, '把内容放在这里') is None:
            return None
        rows = [dict(id=item['id'], name=check.name.removeprefix('选择 '),
                     selected=bool(check.states & CHECKED), checkboxRect=list(check.rect))
                for item, check in zip(snapshot['items'], checks)]
        selected_ids = [row['id'] for row in rows if row['selected']]
        if selected_ids != selected:
            return None
        return dict(window=window, rows=rows, selectedIds=selected_ids,
                    identitySource='unique staged name and checked row joined to native receipt/snapshot ID')

    return ui.wait(observed, 'receipt-bound Portal rows and physical selection')


def act(ui, op, args):
    """Only physical UI input and read-only AT-SPI/native-window observations."""
    if op == 'todo-read':
        return _todo_view(ui, args['snapshot'], args.get('draft', ''))
    if op == 'todo-confirm-delete':
        snapshot = args['snapshot']
        source = _row(snapshot, args['id'])
        captured = dict(ownerId=snapshot['owner']['hostId'], **{key: source[key] for key in ROW_FIELDS})
        _require(args['captured'] == captured, 'The confirmation is not for the original owner, ID and revision')
        _click_role(ui, '删除', 'push button', 'confirm-original-id-delete')
        remaining = [row for row in snapshot['items'] if row['id'] != source['id']]
        return dict(captured=captured, after=_todo_view(ui, dict(owner=snapshot['owner'], items=remaining)))
    if op in ('todo-add', 'todo-confirm-draft', 'todo-rename', 'todo-check', 'todo-open-delete'):
        snapshot = args['snapshot']
        before = _todo_view(ui, snapshot, args['text'] if op == 'todo-confirm-draft' else '')
        ui.activate()
        if op in ('todo-add', 'todo-confirm-draft'):
            if op == 'todo-add':
                ui.fill('新的待办内容', args['text'])
            _require(ui.find('新的待办内容').text == args['text'], 'Submitting a different draft')
            ui.click('添加', kind='explicit-todo-add')
            old_ids = {row['id'] for row in before['rows']}

            def added():
                rows = ui.rows()
                fresh = [row for row in rows if row['id'] not in old_ids]
                if len(fresh) != 1 or any(n.name in ('新的待办内容', '添加') for n in ui.access.nodes()):
                    return None
                _require(fresh[0]['text'] == args['text'] and fresh[0]['revision'] == 1
                         and fresh[0]['done'] is False and rows == [fresh[0], *before['rows']],
                         'Confirmed UI add changed another original ID or row')
                return fresh[0]

            target = ui.wait(added, 'native-confirmed new Todo and closed submitted quick editor')
            return dict(before=before, submittedText=args['text'], addedRow=target,
                        retyped=op == 'todo-add')
        source = _row(snapshot, args['id'])
        expected = _projection(snapshot)
        captured = dict(ownerId=before['ownerId'], **{key: source[key] for key in ROW_FIELDS})
        if op == 'todo-rename':
            _row_command(ui, source, edit=True)
            _require(ui.find('编辑待办内容').text == source['text'], 'Editor opened on a different original row')
            ui.fill('编辑待办内容', args['text'])
            _require(not ui.save()['open'], 'Normal rename did not receive confirmation')
            expected = [dict(row, text=args['text'], revision=row['revision'] + 1)
                        if row['id'] == source['id'] else row for row in expected]
        elif op == 'todo-check':
            ui._click_node(ui.row_control(source['id'], 'checkbox', enabled=True), 'physical-todo-checkbox',
                           id=source['id'], revision=source['revision'])
            expected = [dict(row, done=not row['done'], revision=row['revision'] + 1)
                        if row['id'] == source['id'] else row for row in expected]
        else:
            old_labels = {(node.name, node.rect) for node in ui.access.nodes()}
            _row_command(ui, source, edit=False)
            def confirmation():
                nodes = ui.access.nodes()
                dialog = _node(ui, nodes, '删除待办', 'dialog')
                button = _node(ui, nodes, '删除', 'push button')
                cancel = _node(ui, nodes, '取消', 'push button')
                if not (dialog and button and button.enabled and cancel and cancel.enabled):
                    return None
                x, y, width, height = dialog.rect
                target = next((n for n in nodes if n.name == source['text'] and (n.name, n.rect) not in old_labels
                               and x <= n.rect[0] < x + width and y <= n.rect[1] < y + height), None)
                return dict(captured=captured, title=dialog.name, target=target.name,
                            confirmRect=list(button.rect)) if target else None
            return ui.wait(confirmation, 'delete confirmation with the original row text')
        after = _todo_view(ui, dict(owner=snapshot['owner'], items=expected))
        return dict(before=before, captured=captured, after=after)
    if op == 'portal-read':
        if args.get('activate', False):
            window = _portal_window(ui)
            ui.action('activate-portal', 'windowactivate', '--sync', window['id'])
        return _portal_view(ui, args['snapshot'], args['selected'])
    if op == 'portal-draft':
        before = _portal_view(ui, args['snapshot'], [])
        ui.action('activate-portal', 'windowactivate', '--sync', before['window']['id'])
        ui.click('添加文本', kind='portal-new-text')
        ui.fill('待暂存文本', args['text'])
        _require(ui.find('保存', enabled=True).enabled, 'Portal local draft cannot be saved')
        return dict(before=before, draft=ui.find('待暂存文本').text, saveEnabled=True)
    if op == 'portal-save':
        _require(ui.find('待暂存文本').text == args['text'], 'Portal Save would change the typed payload')
        ui.click('保存', kind='portal-explicit-save')

        def saved():
            nodes = ui.access.nodes()
            selected = _node(ui, nodes, '选择 ' + args['text'])
            return dict(draftClosed=True, selectedName=selected.name) if (
                _node(ui, nodes, '待暂存文本') is None and selected is not None
                and selected.states & CHECKED) else None

        return ui.wait(saved, 'confirmed Portal Save closes draft and selects its real row')
    if op == 'factory-handoff':
        items = args['snapshot']['items']
        _require(len(items) == 1 and items[0]['text'] == args['text']
                 and items[0]['name'] == args['text'], 'Factory source is not the unique saved summary')
        source = _portal_view(ui, args['snapshot'], [items[0]['id']])
        _require(ui.todo_window is None, 'Factory must open this Portal process\'s original Todo window')
        ui.click(FACTORY_TODO, kind='local-factory-todo-draft')
        destination = _todo_view(ui, args['todo'], args['text'])
        _require(source['window']['pid'] == destination['window']['pid'],
                 'Factory handoff escaped the installed Portal process')
        return dict(factoryLabel=FACTORY_TODO, portalItemId=items[0]['id'], payload=args['text'],
                    source=source, destination=destination)
    raise ValueError('Unsupported F050 physical action: ' + op)


def run(lab):
    token = uuid4().hex[:12]
    texts = dict(keep='F050 keep ' + token, original='F050 original ' + token,
                 renamed='F050 renamed ' + token, remove='F050 remove ' + token,
                 summary='F050 summary ' + token + ': verify local factory handoff.')
    live = []
    host_running = False
    crops = []

    def photo(actor, label):
        lab.photo(actor, label)
        crops.append(label)

    def close_all():
        while live:
            lab.close(live[-1])
            live.pop()

    def todo_write(actor, before, label, op, request, **args):
        action = actor.call(op, snapshot=before['todo'], **args)
        after = _checkpoint(lab, label, before, 'todo', request)
        target = _todo_effect(before, after, request)
        view = actor.call('todo-read', snapshot=after['todo'])
        lab.save(label + '-ui', dict(action=action, readback=view,
                                    postSequence=after['posts'][-1]['sequence']))
        return after, target

    try:
        initial = lab.start_host()
        host_running = True
        _validate(initial)
        _require(initial['todo']['items'] == [] and initial['portal']['items'] == []
                 and initial['portal']['revision'] == 0 and initial['posts'] == [],
                 'F050 must start with empty, unseeded private service storage')
        lab.save('f050-initial', initial)
        owner = initial['todo']['owner']
        todo = lab.open('A', '--todo')
        live.append(todo)
        first_todo = todo.call('todo-read', snapshot=initial['todo'])
        lab.save('f050-first-todo', first_todo)
        current = _checkpoint(lab, 'f050-initial-open-read-only', initial)

        current, keep = todo_write(todo, current, 'f050-add-unrelated', 'todo-add',
                                  dict(op='add', owner=owner, text=texts['keep']), text=texts['keep'])
        keep_bytes = _bytes(keep)
        current, original = todo_write(todo, current, 'f050-add-original', 'todo-add',
                                      dict(op='add', owner=owner, text=texts['original']), text=texts['original'])
        current, renamed = todo_write(todo, current, 'f050-normal-rename', 'todo-rename',
                                     dict(op='update', owner=owner, id=original['id'],
                                          expectedRevision=original['revision'], patch={'text': texts['renamed']}),
                                     id=original['id'], text=texts['renamed'])
        current, completed = todo_write(todo, current, 'f050-normal-check', 'todo-check',
                                       dict(op='update', owner=owner, id=renamed['id'],
                                            expectedRevision=renamed['revision'], patch={'done': True}),
                                       id=renamed['id'])
        current, removed = todo_write(todo, current, 'f050-add-deletion-target', 'todo-add',
                                     dict(op='add', owner=owner, text=texts['remove']), text=texts['remove'])
        pending = todo.call('todo-open-delete', snapshot=current['todo'], id=removed['id'])
        lab.save('f050-original-delete-dialog', pending)
        current = _checkpoint(lab, 'f050-open-delete-no-write', current)
        current, deleted = todo_write(todo, current, 'f050-normal-delete', 'todo-confirm-delete',
                                     dict(op='remove', owner=owner, id=removed['id'],
                                          expectedRevision=removed['revision']), id=removed['id'], captured=pending['captured'])
        _require(deleted == removed and _bytes(_row(current['todo'], keep['id'])) == keep_bytes,
                 'Normal operations changed the unrelated complete row')
        photo(todo, 'f050-todo-normal-result')

        portal = lab.open('B', '--portal')
        live.append(portal)
        first_portal = portal.call('portal-read', snapshot=current['portal'], selected=[])
        lab.save('f050-first-portal', first_portal)
        current = _checkpoint(lab, 'f050-portal-open-read-only', current)
        draft = portal.call('portal-draft', snapshot=current['portal'], text=texts['summary'])
        lab.save('f050-portal-typed-draft', draft)
        current = _checkpoint(lab, 'f050-unsaved-portal-draft-no-writes', current)
        photo(portal, 'f050-portal-unsaved-text')
        saved = portal.call('portal-save', text=texts['summary'])
        before_stage = current
        stage_request = dict(op='stage', expectedRevision=current['portal']['revision'],
                             items=[dict(name=texts['summary'], kind='text', text=texts['summary'])])
        current = _checkpoint(lab, 'f050-portal-confirmed-stage', current, 'portal', stage_request)
        staged = current['portal']['items']
        _require(len(staged) == 1 and current['portal']['revision'] == before_stage['portal']['revision'] + 1,
                 'One physical Portal Save must create exactly one revision and item')
        staged = staged[0]
        stage_receipt = current['posts'][-1]
        _require(staged['kind'] == 'text' and staged['text'] == texts['summary']
                 and staged['name'] == texts['summary'] and staged['pinned'] is False
                 and 'blob' not in staged
                 and stage_receipt['response'] == dict(ok=True, snapshot=current['portal'], itemIds=[staged['id']]),
                 'Portal payload/ID is not the unique native-confirmed typed summary')
        selected = portal.call('portal-read', snapshot=current['portal'], selected=[staged['id']])
        lab.save('f050-portal-stage-ui', dict(save=saved, selected=selected, receipt=stage_receipt))
        photo(portal, 'f050-portal-confirmed-source')

        before_handoff = current
        handoff = portal.call('factory-handoff', snapshot=current['portal'], todo=current['todo'],
                              text=texts['summary'])
        current = _checkpoint(lab, 'f050-factory-handoff-no-auto-add-or-stage-change', current)
        _require(handoff['portalItemId'] == staged['id']
                 and handoff['source']['selectedIds'] == stage_receipt['response']['itemIds']
                 and handoff['payload'] == stage_receipt['request']['items'][0]['text']
                 and handoff['destination']['draft'] == staged['text']
                 and handoff['destination']['addEnabled'] is True,
                 'Selected Portal ID, real stage payload and unsubmitted Todo draft are not joined')
        lab.save('f050-factory-draft-ui', handoff)
        photo(portal, 'f050-factory-todo-unsubmitted-draft')
        current, factory_todo = todo_write(portal, current, 'f050-explicit-factory-todo-add',
                                          'todo-confirm-draft',
                                          dict(op='add', owner=owner, text=texts['summary']), text=texts['summary'])
        add_receipt = current['posts'][-1]
        _require(factory_todo['text'] == staged['text']
                 and factory_todo['id'] not in (keep['id'], original['id'], removed['id'])
                 and _bytes(_row(current['todo'], keep['id'])) == keep_bytes
                 and _row(current['todo'], completed['id']) == completed
                 and current['portal'] == before_handoff['portal'],
                 'Explicit Todo confirmation changed its source or another original row')
        lab.save('f050-cross-window-read', todo.call('todo-read', snapshot=current['todo']))
        photo(portal, 'f050-factory-todo-confirmed-result')
        lab.save('f050-source-after-handoff', portal.call('portal-read', snapshot=current['portal'],
                                                         selected=[staged['id']], activate=True))
        _require(len(current['posts']) == 8
                 and sum(post['service'] == 'todo' for post in current['posts']) == 7
                 and sum(post['service'] == 'portal' for post in current['posts']) == 1,
                 'Expected six normal Todo writes, one Portal Save and one explicit factory Todo add only')
        current = _checkpoint(lab, 'f050-before-full-quit', current)
        close_all()
        durable = _checkpoint(lab, 'f050-all-actors-quit-no-writes', current)
        lab.stop_host()
        host_running = False
        lab.save('f050-first-generation-stopped', dict(hostPid=initial['pid'], closedActors=['A', 'B'],
                                                       posts=len(durable['posts'])))

        cold = lab.start_host()
        host_running = True
        _validate(cold)
        _require(cold['pid'] != initial['pid'] and cold['posts'] == []
                 and cold['todo'] == durable['todo'] and cold['portal'] == durable['portal'],
                 'After both original Qt actors and host quit, cold services lost IDs/payload/order/revisions')
        lab.save('f050-cold-services-before-desktops', cold)
        cold_todo = lab.open('A', '--todo')
        live.append(cold_todo)
        cold_todo_view = cold_todo.call('todo-read', snapshot=cold['todo'])
        _require(cold_todo_view['window']['pid'] != first_todo['window']['pid'],
                 'Cold Todo was not a new installed Qt process')
        lab.save('f050-cold-todo-no-repair', cold_todo_view)
        photo(cold_todo, 'f050-cold-todo-result')
        cold = _checkpoint(lab, 'f050-cold-todo-open-zero-posts', cold)
        cold_portal = lab.open('B', '--portal')
        live.append(cold_portal)
        cold_portal_view = cold_portal.call('portal-read', snapshot=cold['portal'], selected=[])
        _require(cold_portal_view['window']['pid'] != first_portal['window']['pid'],
                 'Cold Portal was not a new installed Qt process')
        lab.save('f050-cold-portal-no-repair', cold_portal_view)
        photo(cold_portal, 'f050-cold-portal-result')
        cold = _checkpoint(lab, 'f050-cold-both-layers-read-zero-posts', cold)
        _require(_bytes(_row(cold['todo'], keep['id'])) == keep_bytes
                 and _row(cold['todo'], original['id']) == completed
                 and completed['revision'] == 3 and completed['done'] is True
                 and [row['id'] for row in cold['todo']['items']]
                 == [factory_todo['id'], original['id'], keep['id']]
                 and removed['id'] not in [row['id'] for row in cold['todo']['items']]
                 and cold['portal']['items'] == [staged],
                 'Cold read changed original IDs, unrelated bytes, completion, revision, order or deletion')
        close_all()
        cold = _checkpoint(lab, 'f050-cold-actors-quit-zero-posts', cold)
        lab.stop_host()
        host_running = False
        result = dict(case='F050', owner=owner,
                      originalIds=dict(unrelated=keep['id'], renamedAndCompleted=original['id'], deleted=removed['id']),
                      portalId=staged['id'], confirmedTodoId=factory_todo['id'], payload=staged['text'],
                      factoryLabel=FACTORY_TODO,
                      handoff=dict(newPosts=0, stagedUnchanged=True, automaticTodoAdd=False),
                      receipts=dict(stageSequence=stage_receipt['sequence'], stageRequest=stage_receipt['request'],
                                    addSequence=add_receipt['sequence'], addRequest=add_receipt['request']),
                      unrelatedCanonicalRowSha256=sha256(keep_bytes).hexdigest(),
                      finalRows=_projection(cold['todo']), orderRevision=cold['todo']['orderRevision'],
                      portalRevision=cold['portal']['revision'],
                      firstBootPosts=dict(todo=7, portal=1, total=len(durable['posts'])),
                      coldBootPosts=len(cold['posts']), hostPids=[initial['pid'], cold['pid']],
                      coldReadWithoutRepair=True, windowCropLabels=crops)
        lab.save('f050-result', result)
        return result
    finally:
        close_all()
        if host_running:
            lab.stop_host()
