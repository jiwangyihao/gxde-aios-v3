"""F050 supplement: a completed row survives a second Qt client's stale removal."""
import f050


def act(ui, op, args):
    if op == 'submit-held-remove':
        # Only the installed dialog owns the expectedRevision. Do not reopen it or
        # pass a revision into the product when confirming after B's completion.
        captured = args['captured']
        nodes = ui.access.nodes()
        dialog = f050._node(ui, nodes, '删除待办', 'dialog')
        button = f050._node(ui, nodes, '删除', 'push button')
        assert dialog and button and button.enabled, 'The original confirmation is no longer actionable'
        x, y, w, h = dialog.rect
        assert any(n.name == captured['text'] and x <= n.rect[0] < x+w and y <= n.rect[1] < y+h
                   for n in nodes), 'The held dialog no longer shows the original target'
        ui._click_node(button, 'confirm-held-removal', captured=captured)

        def rejection():
            return next((s for n in ui.access.nodes() for s in (n.name, n.text) if 'todo/stale-row' in s), None)
        return {'qtPid': ui.proc.pid, 'refusal': ui.wait(rejection, 'visible stale-row refusal')}
    if op == 'dismiss-refusal':
        f050._click_role(ui, '取消', 'push button', 'dismiss-refused-removal')
        ui.wait(lambda: f050._node(ui, ui.access.nodes(), '删除待办', 'dialog') is None,
                'closed refused confirmation')
        return f050.act(ui, 'todo-read', args)
    return f050.act(ui, op, args)


def run(lab):
    empty = lab.start_host()
    assert empty['todo']['items'] == [] and empty['posts'] == []
    owner = empty['todo']['owner']
    a, b = (lab.open(name, '--todo') for name in ('A', 'B'))
    initial = {a.name: a.identity, b.name: b.identity}
    text = 'F050 completion survives stale removal'

    shown = a.call('todo-add', snapshot=empty['todo'], text=text)
    add = dict(op='add', owner=owner, text=text)
    seeded = f050._checkpoint(lab, '01-created', empty, 'todo', add)
    row = f050._todo_effect(empty, seeded, add)
    ident = row['id']
    assert shown['addedRow'] == f050._projection(seeded['todo'])[0]
    assert row['revision'] == 1 and row['done'] is False
    b.call('todo-read', snapshot=seeded['todo'])

    held = a.call('todo-open-delete', snapshot=seeded['todo'], id=ident)
    captured = held['captured']
    assert captured == dict(ownerId=owner['hostId'], id=ident, revision=1, text=text, done=False)
    lab.save('02-a-held-revision-1', held)
    f050._checkpoint(lab, '03-open-confirmation-no-write', seeded)

    checked = b.call('todo-check', snapshot=seeded['todo'], id=ident)
    update = dict(op='update', owner=owner, id=ident, expectedRevision=1, patch={'done': True})
    winner = f050._checkpoint(lab, '04-b-completion-receipt', seeded, 'todo', update)
    completed = f050._todo_effect(seeded, winner, update)
    assert completed['id'] == ident and completed['revision'] == 2 and completed['done'] is True
    assert checked['after']['rows'] == f050._projection(winner['todo'])
    lab.save('05-b-displayed-completed', checked)

    refused_ui = a.call('submit-held-remove', captured=captured)
    assert refused_ui['qtPid'] == a.identity['qtPid']
    refused = lab.observe()
    f050._validate(refused)
    assert refused['pid'] == winner['pid'] and refused['posts'][:-1] == winner['posts']
    assert len(refused['posts']) == 3 and refused['portal'] == winner['portal']
    attempt = refused['posts'][-1]
    assert attempt['sequence'] == 3 and attempt['service'] == 'todo' and attempt['status'] == 200
    assert attempt['request'] == dict(op='remove', owner=owner, id=ident, expectedRevision=captured['revision'])
    assert attempt['response']['ok'] is False and attempt['response']['code'] == 'todo/stale-row'
    assert attempt['response']['snapshot'] == refused['todo'] == winner['todo']
    lab.save('06-a-rejected-original-revision', refused)
    lab.save('07-a-visible-refusal', refused_ui)

    live_views = {'A': a.call('dismiss-refusal', snapshot=refused['todo']),
                  'B': b.call('todo-read', snapshot=refused['todo'])}
    lab.save('08-live-readback', live_views)
    for actor in (a, b):
        lab.close(actor)
    f050._checkpoint(lab, '09-original-clients-exited-no-writes', refused)

    # A fresh Qt process has no in-memory snapshot from either the winning or
    # the rejected response. Keep this same Host alive: a Host restart is not the gap.
    reopened = [lab.open(name, '--todo') for name in ('A', 'B')]
    fresh_views = {}
    for actor in reopened:
        assert actor.identity['config'] == initial[actor.name]['config']
        assert actor.identity['qtPid'] not in {old['qtPid'] for old in initial.values()}
        fresh_views[actor.name] = actor.call('todo-read', snapshot=refused['todo'])
    for view in (*live_views.values(), *fresh_views.values()):
        assert view['ownerId'] == owner['hostId']
        assert view['rows'] == [dict(id=ident, revision=2, text=text, done=True)]
    lab.save('10-fresh-qt-first-reads', fresh_views)
    for actor in reopened:
        lab.close(actor)
    last = f050._checkpoint(lab, '11-fresh-reads-and-exits-no-writes', refused)
    final = lab.stop_host()
    assert final['pid'] == empty['pid'] and final['todo'] == last['todo'] and final['posts'] == last['posts']
    return dict(case='F050 same-row stale removal', id=ident, owner=owner, hostPid=empty['pid'],
                originalRevision=1, winningRevision=2, winningDone=True, staleOperation='remove',
                staleExpectedRevision=attempt['request']['expectedRevision'], http=attempt['status'],
                refusal=attempt['response']['code'], finalDone=final['todo']['items'][0]['done'],
                qtPids={name: [initial[name]['qtPid'], fresh_views[name]['window']['pid']] for name in initial},
                totalBusinessPosts=len(final['posts']), postConflictWrites=0, hostRestarts=0)
