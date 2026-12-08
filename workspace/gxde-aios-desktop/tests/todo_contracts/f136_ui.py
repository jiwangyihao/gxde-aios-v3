"""F136's read-only native accessibility reader and physical keyboard actor."""
import os
import re
import time

from todo_edit_conflict.ui import Reader, run


CHECKED, FOCUSABLE, FOCUSED = (1 << bit for bit in (4, 11, 12))
ACCESSIBLE = 'org.a11y.atspi.Accessible'
IDENTITY = re.compile(r'^ID=(.+); revision=(\d+)$')
FIELDS = ('id', 'revision', 'text', 'done')
LABELS = {
    'zh_CN.UTF-8': dict(title='待办 · GXDE AIOS', owner='共享所有者：', entry='新的待办内容', new='新建待办',
                       row=re.compile(r'^共享待办：(.*)，(已完成|未完成)$', re.DOTALL), done='已完成',
                       complete='完成：', incomplete='标为未完成：', delete='删除待办：'),
    'en_US.UTF-8': dict(title='To-do · GXDE AIOS', owner='Shared list owner: ', entry='New to-do text', new='New to-do item',
                       row=re.compile(r'^Shared to-do: (.*), (completed|incomplete)$', re.DOTALL), done='completed',
                       complete='Mark as complete: ', incomplete='Mark as incomplete: ', delete='Delete to-do item: '),
}


class RowReader(Reader):
    """Retain native parent edges, roles and both languages' ListItem descriptions.

    GetChildren supplies ancestry; text and rectangles never select a duplicate's
    checkbox. No AT-SPI Action, EditableText, Selection or focus setter is used.
    """
    def __init__(self, pid):
        super().__init__(pid)
        self.parents, self.refs = {}, {}

    def _call(self, bus, path, interface, method, *args):
        value = super()._call(bus, path, interface, method, *args)
        if interface == ACCESSIBLE and method == 'GetChildren':
            for child in value:
                self.parents[str(child[0]) or bus, str(child[1])] = (bus, path)
        elif interface == 'org.a11y.atspi.Component' and method == 'GetExtents':
            key = (self.names.get((bus, path), ''), tuple(map(int, value)))
            self.refs[key] = (bus, path)
            if self.roles[key] == 'list item' and key not in self.descriptions:
                self.descriptions[key] = str(super()._call(
                    bus, path, 'org.freedesktop.DBus.Properties', 'Get', ACCESSIBLE, 'Description'))
        return value

    def nodes(self):
        self.parents.clear()
        self.refs.clear()
        return super().nodes()

    def ref(self, node):
        return self.refs[node.name, node.rect]

    def ancestors(self, node):
        result, parent = [], self.parents.get(self.ref(node))
        while parent is not None and parent not in result:
            result.append(parent)
            parent = self.parents.get(parent)
        return result


def _unique(nodes, predicate, label):
    found = [node for node in nodes if predicate(node)]
    assert len(found) <= 1, 'Ambiguous native ' + label
    return found[0] if found else None


def _control(ui, node):
    return dict(name=node.name, text=node.text, role=ui.access.roles[node.name, node.rect],
                description=node.description, states=node.states, checked=bool(node.states & CHECKED),
                focused=bool(node.states & FOCUSED), focusable=bool(node.states & FOCUSABLE),
                enabled=node.enabled, rect=list(node.rect), accessible=list(ui.access.ref(node)),
                ancestors=[list(parent) for parent in ui.access.ancestors(node)])


def _read(ui):
    labels = LABELS[ui.f136_locale]
    nodes = ui.access.nodes()
    owner_node = _unique(nodes, lambda n: n.name.startswith(labels['owner']), 'visible owner')
    entry = _unique(nodes, lambda n: n.name == labels['entry'], 'new task input')
    header = _unique(nodes, lambda n: n.name == labels['new']
                     and ui.access.roles[n.name, n.rect] == 'push button', 'new-entry header button')
    if not owner_node or not header or not header.enabled or (entry is not None and not entry.enabled):
        return None
    owner = owner_node.name.removeprefix(labels['owner'])
    assert owner, 'The installed view omitted its signed-in owner'
    source = [node for node in nodes if labels['row'].fullmatch(node.name)]
    row_refs = {ui.access.ref(node) for node in source}

    def parent_row(node):
        return next((ref for ref in ui.access.ancestors(node) if ref in row_refs), None)

    rows, focused = [], []
    for node in source:
        assert ui.access.roles[node.name, node.rect] == 'list item', 'Todo row is not a native ListItem'
        identity = IDENTITY.fullmatch(node.description)
        assert identity is not None, 'ListItem lost its actual ID/revision description'
        ident, revision = identity.groups()
        label = labels['row'].fullmatch(node.name)
        text, done = label[1], label[2] == labels['done']
        ref = ui.access.ref(node)
        children = [child for child in nodes if parent_row(child) == ref]
        checkbox = _unique(children, lambda n: ui.access.roles[n.name, n.rect] == 'check box',
                           'checkbox under ID ' + ident)
        delete = _unique(children, lambda n: ui.access.roles[n.name, n.rect] == 'push button'
                         and n.name == labels['delete'] + text, 'Delete under ID ' + ident)
        if checkbox is None:
            return None  # A polled model can replace its delegates during traversal.
        expected_name = labels['incomplete' if done else 'complete'] + text
        assert checkbox.name == expected_name and ident not in checkbox.name, \
            'Checkbox Name must be the localized action and actual task text, never its ID'
        assert any(child.name == text or child.text == text for child in children), \
            'The parent row does not expose the task text actually displayed beside the checkbox'
        if bool(checkbox.states & CHECKED) != done or not checkbox.enabled or (delete and not delete.enabled):
            return None
        assert checkbox.states & FOCUSABLE, 'Checkbox is not natively focusable'
        if delete:
            assert delete.states & FOCUSABLE, 'Visible row delete control is not natively focusable'
        row = dict(id=ident, revision=int(revision), text=text, done=done,
                   role='list item', name=node.name, description=node.description,
                   rect=list(node.rect), accessible=list(ref), delete=None)
        for kind, child in (('checkbox', checkbox), ('delete', delete)):
            if child is None:
                continue  # The real trailing delete button is exposed on hover or keyboard focus only.
            row[kind] = dict(_control(ui, child), parentRow=dict(id=ident, revision=int(revision),
                            description=node.description, accessible=list(ref)))
            if child.states & FOCUSED:
                focused.append(dict(kind=kind, ownerId=owner, id=ident, revision=int(revision),
                                    name=child.name, role=row[kind]['role'], states=child.states))
        rows.append(row)
    rows.sort(key=lambda row: (row['rect'][1], row['rect'][0]))
    assert len({row['id'] for row in rows}) == len(rows), 'Native ListItems duplicated a stable ID'
    new_task = _control(ui, entry) if entry else None
    if entry and entry.states & FOCUSED:
        focused.append(dict(kind='new-task', ownerId=owner, name=entry.name,
                            role=new_task['role'], states=entry.states))
    new_entry = _control(ui, header)
    if header.states & FOCUSED:
        focused.append(dict(kind='new-entry', ownerId=owner, name=header.name,
                            role=new_entry['role'], states=header.states, accessible=new_entry['accessible']))
    assert len(focused) <= 1, 'More than one row control or entry control claims native focus'
    return dict(locale=ui.f136_locale, qtPid=ui.proc.pid, ownerId=owner,
                rows=rows, newTask=new_task, newEntry=new_entry, focused=focused)


def _projection(rows):
    return [{key: row[key] for key in FIELDS} for row in rows]


def _view(ui, snapshot, *, focus=None, forbidden_id=None, draft=''):
    expected = _projection(snapshot['items'])
    previous, since, samples = None, time.monotonic(), []

    def observed():
        nonlocal previous, since
        value = _read(ui)
        if value is None:
            return None
        signature = dict(rows=_projection(value['rows']), focused=value['focused'])
        if not samples or samples[-1] != signature:
            samples.append(signature)
        assert not forbidden_id or all(item.get('id') != forbidden_id for item in value['focused']), \
            'Focus jumped to the same-text sibling instead of the captured ID or entry control'
        matches = (value['ownerId'] == snapshot['owner']['hostId']
                   and _projection(value['rows']) == expected
                   and (value['newTask']['text'] if value['newTask'] else '') == draft)
        if focus is not None:
            matches = matches and len(value['focused']) == 1 and all(
                value['focused'][0].get(key) == wanted for key, wanted in focus.items())
        if not matches or value != previous:
            previous, since = value, time.monotonic()
            return None
        return value if time.monotonic() - since >= .25 else None

    value = ui.wait(observed, 'F136 localized native rows, states and ID-bound focus')
    return dict(value, window=ui.window_info(ui.todo_window), focusSamples=samples)


def _key(ui, label, key, **details):
    ui.action(label, 'key', '--clearmodifiers', key, **details)


def _focus(ui, snapshot, ident, kind):
    assert kind in ('checkbox', 'delete') and ui.f136_menu is None
    _view(ui, snapshot)
    ui.action('f136-activate-todo', 'windowactivate', '--sync', ui.todo_window)
    for _ in range(64):
        value = _read(ui)
        if value is not None:
            row, = (row for row in value['rows'] if row['id'] == ident)
            if row[kind] and row[kind]['focused']:
                return _view(ui, snapshot, focus=dict(kind=kind, id=ident))
        _key(ui, 'f136-tab-to-original-id', 'Tab', id=ident, control=kind)
        time.sleep(.04)
    raise AssertionError('The original ID/control is not reachable by physical Tab')


def _capture(view, ident):
    row, = (row for row in view['rows'] if row['id'] == ident)
    return dict(ownerId=view['ownerId'], **{key: row[key] for key in FIELDS})


def attach(ui, owner_id):
    ui.f136_locale = os.environ['LC_ALL']
    labels = LABELS[ui.f136_locale]
    old = ui.access
    ui.access = RowReader(ui.proc.pid)
    old.close()
    ui.f136_menu = None

    def window():
        found = [ident for ident in ui.windows() if re.fullmatch(
            re.escape(labels['title']) + r'(?: [—–-] .+)?', run('xdotool', 'getwindowname', ident))]
        assert len(found) <= 1, 'Duplicate installed localized Todo windows'
        return found[0] if found else None

    ui.todo_window = ui.wait(window, 'installed localized --todo window')
    ui.action('f136-activate-installed-window', 'windowactivate', '--sync', ui.todo_window)
    value = ui.wait(lambda: (value := _read(ui)) and value['ownerId'] == owner_id and value,
                    'localized signed-in owner and enabled new-entry header button')
    return dict(value, window=ui.window_info(ui.todo_window))


def act(ui, op, args):
    snapshot = args.get('snapshot')
    if op == 'view':
        return _view(ui, snapshot, focus=args.get('focus'), forbidden_id=args.get('forbiddenId'))
    if op == 'focus':
        view = _focus(ui, snapshot, args['id'], args['control'])
        return dict(view=view, captured=_capture(view, args['id']))
    if op == 'menu-open':
        key, kind, ident = args['key'], args['control'], args['id']
        assert key in ('Menu', 'shift+F10')
        before = _focus(ui, snapshot, ident, kind)
        captured = _capture(before, ident)
        windows = set(ui.windows())
        _key(ui, 'f136-open-row-menu', key, captured=captured, control=kind)

        def mapped():
            added = set(ui.windows()) - windows
            assert len(added) <= 1, 'Row key opened more than one native popup'
            return ui.window_info(added.pop()) if added else None

        menu = ui.wait(mapped, 'native row-menu popup owned by the original installed Qt PID')
        menu['nativeType'] = run('xprop', '-id', menu['id'], '_NET_WM_WINDOW_TYPE', 'WM_TRANSIENT_FOR')
        ui.f136_menu = dict(window=menu, captured=captured, control=kind, key=key)
        return dict(before=before, captured=captured, control=kind, key=key, menu=menu,
                    after=_view(ui, snapshot))
    if op == 'menu-escape':
        origin = ui.f136_menu
        assert origin is not None, 'No originating keyboard menu to cancel'
        captured = origin['captured']
        present = (snapshot['owner']['hostId'] == captured['ownerId']
                   and any(row['id'] == captured['id'] for row in snapshot['items']))
        expected = dict(kind=origin['control'], id=captured['id']) if present else dict(kind='new-entry')
        before = _view(ui, snapshot, forbidden_id=args.get('forbiddenId'))
        if present:
            assert origin['window']['id'] in ui.windows(), 'Menu closed while its origin remained current'
            _key(ui, 'f136-escape-originating-menu', 'Escape', captured=captured, control=origin['control'])
        ui.wait(lambda: origin['window']['id'] not in ui.windows(),
                'original native row menu closed by Escape' if present else 'obsolete native row menu retired without input')
        ui.f136_menu = None
        after = _view(ui, snapshot, focus=expected, forbidden_id=args.get('forbiddenId'))
        return dict(origin=origin, before=before, expectedFocus=expected, after=after)
    if op == 'toggle':
        ident = args['id']
        before = _focus(ui, snapshot, ident, 'checkbox')
        captured = _capture(before, ident)
        _key(ui, 'f136-space-captured-checkbox-once', 'space', captured=captured)
        expected = dict(snapshot, items=[dict(row, done=not row['done'], revision=row['revision'] + 1)
                        if row['id'] == ident else row for row in snapshot['items']])
        after = _view(ui, expected, focus=dict(kind='checkbox', id=ident), forbidden_id=args['sibling'])
        return dict(before=before, captured=captured, key='space', after=after)
    if op == 'fallback-probe':
        initial = args.get('initialFocus', 'new-entry')
        before = _view(ui, snapshot, focus=dict(kind=initial), forbidden_id=args['sibling'])
        if initial == 'new-entry':
            _key(ui, 'f136-open-explicit-quick-draft', 'ctrl+n')
            _view(ui, snapshot, focus=dict(kind='new-task'), forbidden_id=args['sibling'])
        ui.action('f136-type-unsubmitted-fallback-draft', 'type', '--clearmodifiers', '--delay', 2,
                  '--', 'F136 keyboard fallback')
        typed = _view(ui, snapshot, focus=dict(kind='new-task'), forbidden_id=args['sibling'],
                      draft='F136 keyboard fallback')
        _key(ui, 'f136-select-fallback-draft', 'ctrl+a')
        _key(ui, 'f136-clear-unsubmitted-fallback-draft', 'BackSpace')
        _key(ui, 'f136-collapse-quick-entry', 'Escape')
        after = _view(ui, snapshot, focus=dict(kind='new-entry'), forbidden_id=args['sibling'])
        assert after['newTask'] is None, 'Escape left the cleared quick editor visible'
        return dict(before=before, typed=typed, after=after, submitted=False)
    if op == 'input-audit':
        commands = [action['argv'] for action in ui.actions]
        assert all(command[1] in ('key', 'type', 'windowactivate') for command in commands), \
            'F136 must never click, drag, use a clipboard or set accessibility focus'
        return dict(physicalKeyboardOnly=True, commands=commands,
                    journal='primary-qt-actions.jsonl', qtPid=ui.proc.pid)
    raise ValueError('Unsupported F136 physical action: ' + op)
