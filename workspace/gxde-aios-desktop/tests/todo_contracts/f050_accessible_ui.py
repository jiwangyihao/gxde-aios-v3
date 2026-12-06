"""Real Qt AT-SPI Toggle and ID-bound physical input for F050."""
from f136_ui import (
    CHECKED, FIELDS, IDENTITY, LABELS, _focus, _unique, _view,
    attach as _attach,
)

ACTION = 'org.a11y.atspi.Action'
STALE_ERRORS = frozenset((
    'org.freedesktop.DBus.Error.UnknownObject',
    'org.freedesktop.DBus.Error.UnknownInterface',
    'org.a11y.atspi.Error.InvalidObject',
))


def _remember_view(ui, value):
    """Keep native checkbox observations, without the traversal/focus samples."""
    rows = [dict(**{key: row[key] for key in FIELDS}, role=row['role'],
                 description=row['description'], accessible=row['accessible'],
                 checkbox={key: row['checkbox'][key] for key in
                           ('role', 'checked', 'enabled', 'focused', 'states', 'accessible', 'parentRow')})
            for row in value['rows']]
    result = dict(ownerId=value['ownerId'], qtPid=value['qtPid'], locale=value['locale'],
                  rows=rows, focused=value['focused'], window=value['window'])
    ui.f050_accessible_view = result
    return result


def _target(value, ident):
    row, = (row for row in value['rows'] if row['id'] == ident)
    checkbox = row['checkbox']
    return dict(ownerId=value['ownerId'], **{key: row[key] for key in FIELDS},
                ref=checkbox['accessible'], rowRef=row['accessible'],
                rowDescription=row['description'], role=checkbox['role'],
                checked=checkbox['checked'], enabled=checkbox['enabled'],
                focused=checkbox['focused'], states=checkbox['states'], rect=checkbox['rect'])


def _actions(ui, ref):
    """Read both native action APIs; equal named entries are not extra gestures."""
    advertised = ui.access._call(*ref, ACTION, 'GetActions')
    actions = []
    for index, item in enumerate(advertised):
        name = str(ui.access._call(*ref, ACTION, 'GetName', ui.access.dbus.Int32(index)))
        listed_name = str(item[0])
        if 'toggle' in (name.casefold(), listed_name.casefold()):
            assert name.casefold() == listed_name.casefold(), 'Native Toggle action APIs disagree'
        actions.append(dict(index=index, name=name, advertisedName=listed_name))
    return actions


def _toggles(actions):
    return [action for action in actions if action['name'].casefold() == 'toggle'
            and action['advertisedName'].casefold() == 'toggle']


def _captured(ui):
    captured = ui.f050_accessible_capture
    assert captured is not None, 'Capture the original owner/ID/revision checkbox first'
    return captured


def _cached_native(ui, captured):
    """Observe the original paths even when the ordinary enabled-only view refuses them."""
    labels = LABELS[ui.f136_locale]
    nodes = ui.access.nodes()
    owner = _unique(nodes, lambda node: node.name.startswith(labels['owner']), 'visible owner')
    if owner is None:
        return None
    owner_id = owner.name.removeprefix(labels['owner'])
    assert owner_id == captured['ownerId'], 'Captured checkbox changed authoritative owner'
    by_ref = {ui.access.ref(node): node for node in nodes}
    row_ref, checkbox_ref = tuple(captured['rowRef']), tuple(captured['ref'])
    row, checkbox = by_ref.get(row_ref), by_ref.get(checkbox_ref)
    if row is None or checkbox is None:
        return None
    role = lambda node: ui.access.roles[node.name, node.rect]
    assert role(row) == 'list item' and role(checkbox) == 'check box', 'Captured native roles changed'
    parent_row = next((ref for ref in ui.access.ancestors(checkbox)
                       if ref in by_ref and role(by_ref[ref]) == 'list item'), None)
    assert parent_row == row_ref, 'Original checkbox moved to another parent ListItem'
    identity, label = IDENTITY.fullmatch(row.description), labels['row'].fullmatch(row.name)
    assert identity is not None and label is not None, 'Original ListItem lost its native identity/state'
    ident, revision = identity.groups()
    text, done = label[1], label[2] == labels['done']
    assert ident == captured['id'] and text == captured['text'], 'Original paths were reused for another task'
    assert checkbox.name == labels['incomplete' if done else 'complete'] + text, \
        'Checkbox action name disagrees with its original parent row'
    return dict(ownerId=owner_id, id=ident, revision=int(revision), text=text, done=done,
                ref=list(checkbox_ref), rowRef=list(row_ref), rowDescription=row.description,
                role=role(checkbox), checked=bool(checkbox.states & CHECKED), enabled=checkbox.enabled,
                states=checkbox.states, rect=list(checkbox.rect))


def _original_state(ui, captured, *, enabled):
    value = _cached_native(ui, captured)
    assert value is not None, 'Original captured checkbox is no longer visible'
    assert value['revision'] == captured['revision'] and value['done'] == captured['done'], \
        'Original checkbox no longer shows the captured authoritative revision/state'
    assert value['checked'] == captured['done'], 'Native checked state is not the authoritative row value'
    assert value['enabled'] == enabled, 'Original checkbox has the wrong native enabled state'
    return value


def _invoke(ui, captured, *, negative=False, defunct=False):
    """At most one DoAction, always on the captured bus/path and canonical Toggle index."""
    result = dict(ownerId=captured['ownerId'], id=captured['id'], revision=captured['revision'],
                  ref=captured['ref'], actionName=captured['actionName'], actionIndex=captured['actionIndex'],
                  interface=ACTION, attempted=True, doActionIssued=False, accepted=None)
    try:
        if not defunct:
            actions = _actions(ui, captured['ref'])
            result['actions'] = actions
            # A live index must still denote Toggle; a disabled bridge can withhold its list.
            assert (negative and not actions) or any(
                action['index'] == captured['actionIndex'] and action['name'] == captured['actionName']
                for action in _toggles(actions)), 'Captured action index no longer names Toggle'
        # For a retired object, issue the saved action directly to its original path.
        # Enumerating first would test only discovery, not a late action from an AT client.
        result['doActionIssued'] = True
        accepted = ui.access._call(*captured['ref'], ACTION, 'DoAction',
                                   ui.access.dbus.Int32(captured['actionIndex']))
        result.update(accepted=bool(accepted), status='accepted' if accepted else 'declined', phase='DoAction')
    except ui.access.dbus.DBusException as error:
        name = error.get_dbus_name()
        if not negative or not result['doActionIssued'] or name not in STALE_ERRORS:
            raise  # Timeouts, disconnected services and generic failures are not stale-object evidence.
        result.update(status='stale-ref', phase='DoAction', errorName=name)
    if not negative:
        assert result['accepted'] is True, 'The enabled Qt checkbox rejected its advertised Toggle'
    return result


def attach(ui, owner_id):
    value = _attach(ui, owner_id)
    ui.f050_accessible_capture = None
    return _remember_view(ui, value)


def act(ui, op, args):
    """Seat protocol: view/capture(snapshot,id), a11y, pending(id,revision,done), blocked,
    mouse/space(snapshot,id), and defunct. Only capture replaces the retained reference.
    """
    if op == 'view':
        return _remember_view(ui, _view(ui, args['snapshot']))
    if op == 'capture':
        value = _view(ui, args['snapshot'])
        _remember_view(ui, value)
        target = _target(value, args['id'])
        actions = _actions(ui, target['ref'])
        toggles = _toggles(actions)
        assert toggles, 'Exact native checkbox does not advertise canonical Toggle'
        chosen = toggles[0]  # Qt may advertise Toggle more than once; dispatch only this entry.
        captured = dict(target, actionName=chosen['name'], actionIndex=chosen['index'], actions=actions)
        ui.f050_accessible_capture = captured
        return captured
    if op == 'a11y':
        captured = _captured(ui)
        before = _original_state(ui, captured, enabled=True)
        return dict(_invoke(ui, captured), before=before)
    if op == 'pending':
        captured = _captured(ui)
        assert (args['id'], args['revision'], args['done']) == \
               (captured['id'], captured['revision'], captured['done']), \
            'Pending observation must use the captured authoritative ID/revision/value'

        def pending():
            value = _cached_native(ui, captured)
            if value is not None and (value['revision'], value['done'], value['checked'], value['enabled']) == \
                    (args['revision'], args['done'], args['done'], False):
                return value
            return None

        return ui._settled(pending, 'original disabled checkbox retaining the authoritative revision and checked value')
    if op == 'blocked':
        captured = _captured(ui)
        before = _original_state(ui, captured, enabled=False)
        return dict(_invoke(ui, captured, negative=True), before=before)
    if op in ('mouse', 'space'):
        snapshot, ident = args['snapshot'], args['id']
        if op == 'space':
            value = _focus(ui, snapshot, ident, 'checkbox')
        else:
            ui.action('f050-activate-exact-checkbox-window', 'windowactivate', '--sync', ui.todo_window)
            value = _view(ui, snapshot)
        _remember_view(ui, value)
        target = _target(value, ident)
        if op == 'space':
            ui.action('f050-space-exact-checkbox-once', 'key', '--clearmodifiers', 'space', captured=target)
            gesture = dict(key='space')
        else:
            x, y, width, height = target['rect']
            point = [x + width // 2, y + height // 2]
            ui.action('f050-mouse-exact-checkbox-once', 'mousemove', *point, 'mousedown', 1, 'mouseup', 1,
                      captured=target, point=point)
            gesture = dict(button=1, point=point)
        return dict(target, attempted=True, status='dispatched', input=op, gesture=gesture,
                    pressReleaseCount=1, qtPid=ui.proc.pid)
    if op == 'defunct':
        captured = _captured(ui)
        view = ui.f050_accessible_view
        assert view['ownerId'] == captured['ownerId'] and len(view['rows']) == 1, \
            'Confirm the same-owner surviving sibling alone through view before the stale-ref probe'
        sibling, = view['rows']
        assert sibling['id'] != captured['id'] and sibling['text'] == captured['text'], \
            'The original row must be removed while its distinct same-text sibling survives'
        assert sibling['checkbox']['accessible'] != captured['ref'] \
            and sibling['accessible'] != captured['rowRef'], 'Retired native paths were reused by the sibling'
        return dict(_invoke(ui, captured, negative=True, defunct=True),
                    survivingId=sibling['id'], survivingRevision=sibling['revision'])
    raise ValueError('Unsupported F050 native checkbox action: ' + op)
