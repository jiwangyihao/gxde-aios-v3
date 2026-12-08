"""One-generation installed Todo clear-completed consent, plus a before-image witness."""
import os
from pathlib import Path
import time
from types import SimpleNamespace

import f050
import f136
from run import PROFILE, profile_env

# The Lab process does not have the seat's AT-SPI dependencies on sys.path yet.
# Seat dispatch imports this module only after it has initialized its UI runtime.
if os.environ.get('F050_RUN'):
    from todo_confirm_bulk_ui import act, attach


TWIN = 'Maple 同名待办'
HIDDEN = 'Archive 筛选外的已完成待办\n隐藏项目也必须明确列入\n末行：隐藏范围'
GUARD = 'Maple 另一项未完成守卫'


def _rows(state):
    return [dict(row) for row in state['todo']['items'] if row['done']]


def _request(state, rows):
    return dict(op='clearCompleted', owner=state['todo']['owner'],
                rows=[dict(id=row['id'], expectedRevision=row['revision']) for row in rows])


def _quiet(lab, label, before, observation):
    if not observation:
        return f136._boundary(lab, label, before)
    # The _before alias records unsafe shipping behavior rather than asserting
    # candidate focus/write/geometry rules before the images can be saved.
    deadline = time.monotonic() + .45
    while True:
        after = lab.observe()
        f050._validate(after)
        assert after['pid'] == before['pid'] and after['todo']['owner'] == before['todo']['owner']
        assert after['posts'][:len(before['posts'])] == before['posts']
        if time.monotonic() >= deadline:
            break
        time.sleep(.04)
    delta = after['posts'][len(before['posts']):]
    lab.save(label, dict(observationOnly=True, before=before['todo'], after=after['todo'],
                        delta=delta, postDelta=len(delta), zeroPosts=not delta,
                        unchanged=after['todo'] == before['todo'], portalUnchanged=after['portal'] == before['portal']))
    return after


def _clear(lab, label, before, rows, guards):
    request = _request(before, rows)
    # f136._boundary's singular-row effect checker does not accept clearCompleted.
    # Reuse its exact receipt boundary and check the bulk effect without inventing
    # an id/expectedRevision shim or weakening the complete request comparison.
    after = f050._checkpoint(lab, label, before, 'todo', request)
    removed = {row['id'] for row in rows}
    assert len(removed) == len(rows) and rows == _rows(before)
    assert after['todo']['items'] == [row for row in before['todo']['items'] if row['id'] not in removed], \
        'Clear did not remove all and only the originally captured completed IDs'
    assert after['todo']['orderRevision'] != before['todo']['orderRevision']
    assert all(f050._row(after['todo'], row['id']) == row for row in guards), 'A pending/same-text sibling changed'
    receipt, = after['posts'][len(before['posts']):]
    lab.save(label + '-scope', dict(capturedOwner=before['todo']['owner'], capturedRows=rows,
                                  exactRequest=request, receipt=receipt, unchangedGuards=guards,
                                  finalRows=after['todo']['items'], explicitConfirmations=1))
    return f136._boundary(lab, label + '-no-repeat', after)


def _seed_completed(lab, peer, state, label):
    ids = {}
    for name, text in (('target', TWIN), ('hidden', HIDDEN + '（初始）')):
        state = f136._post(lab, peer, state, label + '-add-' + name,
                           dict(op='add', owner=peer.owner, text=text))
        row = state['todo']['items'][0]
        ids[name] = row['id']
        state = f136._post(lab, peer, state, label + '-complete-' + name,
                           dict(op='update', owner=peer.owner, id=row['id'],
                                expectedRevision=row['revision'], patch={'done': True}))
    hidden = f050._row(state['todo'], ids['hidden'])
    state = f136._post(lab, peer, state, label + '-hidden-text-revision',
                       dict(op='update', owner=peer.owner, id=hidden['id'],
                            expectedRevision=hidden['revision'], patch={'text': HIDDEN}))
    assert f050._row(state['todo'], ids['target'])['revision'] != f050._row(state['todo'], ids['hidden'])['revision']
    return state, ids


def _font_profile(name, points):
    # Configure the private Qt platform theme, not an application font or screen scaling.
    env = profile_env(PROFILE / 'clients' / name)
    path = Path(env['XDG_CONFIG_HOME']) / 'kdeglobals'
    with path.open('x', encoding='utf8') as settings:
        settings.write('[General]\nfont=Sans Serif,%d,-1,5,50,0,0,0,0,0\n' % points)
    return dict(source='private XDG_CONFIG_HOME/kdeglobals [General] font', pointSize=points,
                requiresActualSurfaceEnlargement=True)


def _step(lab, actor, prefix, name, op=None, **args):
    label = prefix + '-' + name
    return lab.save(label, actor.call(op or name, label=label, **args))


def _open(lab, actor, state, prefix, rows, observation):
    _step(lab, actor, prefix, 'native-menu', 'arm-bulk', rows=rows)
    state = _quiet(lab, prefix + '-menu-zero', state, observation)
    _step(lab, actor, prefix, 'opened', 'tap-trigger')
    state = _quiet(lab, prefix + '-open-zero', state, observation)
    view = _step(lab, actor, prefix, 'scope', rows=rows, strict=not observation)
    return state, view


def _geography(lab, actor, state, prefix, target, observation):
    """Non-mutating single and bulk observations with the same actual font/width."""
    forms = {}
    for kind in ('single', 'bulk'):
        label = prefix + '-' + kind
        _step(lab, actor, label, 'normal-layout', 'layout')
        _step(lab, actor, label, 'filtered-list', 'view', snapshot=state['todo'])
        rows = _rows(state)
        if kind == 'single':
            opened = _step(lab, actor, label, 'opened', 'open-single', snapshot=state['todo'],
                           row=f050._row(state['todo'], target), strict=not observation)
            state = _quiet(lab, label + '-open-zero', state, observation)
        else:
            state, opened = _open(lab, actor, state, label, rows, observation)
        forms[kind] = dict(baseline=opened)
        if opened['surface']['dialog']:
            constrained = _step(lab, actor, label, 'small-workarea', 'layout', height=240, constrained=True)
            forms[kind]['constrained'] = constrained
            measured = _step(lab, actor, label, 'constrained-scope', 'scope',
                             rows=rows if kind == 'bulk' else [f050._row(state['todo'], target)],
                             kind=kind, strict=not observation)
            forms[kind]['measured'] = measured
            forms[kind]['scroll'] = _step(lab, actor, label, 'scroll', strict=not observation)
            _step(lab, actor, label, 'escaped', 'escape', strict=not observation)
            state = _quiet(lab, label + '-escape-zero', state, observation)
        _step(lab, actor, label, 'reset')
        _step(lab, actor, label, 'normal-again', 'layout')
    return state, forms


def _font_comparison(lab, normal, large, observation):
    comparisons = {}
    for kind in ('single', 'bulk'):
        a, b = normal[kind]['baseline']['surface'], large[kind]['baseline']['surface']
        first = next((node for node in a.get('labels', []) if node['text'] == TWIN), None)
        second = next((node for node in b.get('labels', []) if node['text'] == TWIN), None)
        metric = 'glyphHeight' if first and second and first['glyphHeight'] and second['glyphHeight'] else 'labelHeight'
        baseline = first[metric] if first else None
        enlarged = second[metric] if second else None
        passed = bool(baseline and enlarged and enlarged >= baseline * 1.25)
        comparisons[kind] = dict(metric=metric, baseline=baseline, large=enlarged, enlarged=passed,
                                 baselineControl=first, largeControl=second,
                                 baselinePlacement=a['native'], largePlacement=b['native'],
                                 requiredOuterClientWidth=320)
    lab.save('bulk-confirm-private-font-comparison', dict(forms=comparisons, observationOnly=observation))
    if not observation:
        assert all(value['enlarged'] for value in comparisons.values()), \
            'Private system-font setting did not measurably enlarge BOTH actual confirmation bodies'
    return comparisons


def _held(lab, actor, state, prefix, rows, observation):
    _step(lab, actor, prefix, 'native-menu', 'arm-bulk', rows=rows)
    state = _quiet(lab, prefix + '-menu-zero', state, observation)
    pressed = False
    try:
        pressed = True
        opened = _step(lab, actor, prefix, 'pressed', 'press-trigger', strict=not observation)
        state = _quiet(lab, prefix + '-press-open-zero', state, observation)
        repeated = _step(lab, actor, prefix, 'repeat', 'held-repeat', strict=not observation)
        state = _quiet(lab, prefix + '-real-repeat-zero', state, observation)
        released = _step(lab, actor, prefix, 'released', 'release-trigger', strict=not observation)
        pressed = False
        state = _quiet(lab, prefix + '-release-zero', state, observation)
    finally:
        if pressed:
            actor.call('release-trigger', label=prefix + '-failure-release', strict=False)
    shown = _step(lab, actor, prefix, 'scope', rows=rows, strict=not observation)
    if not observation:
        assert shown['surface']['dialog']['accessible'] == repeated['heldDialog']['accessible']
        assert shown['surface']['native']['host']['id'] == repeated['heldDialog']['hostXid'], \
            'The originally held confirmation was replaced after release'
    if shown['surface']['dialog']:
        _step(lab, actor, prefix, 'escaped', 'escape', strict=not observation)
        state = _quiet(lab, prefix + '-escape-zero', state, observation)
    return state, dict(opened=opened, repeated=repeated, released=released, shown=shown)


def run(lab):
    observation = lab.case == 'todo_confirm_bulk_before'
    assert lab.case in ('todo_confirm_bulk', 'todo_confirm_bulk_before')
    state = lab.start_host()
    assert not state['todo']['items'] and not state['posts'], 'Confirmation journey requires a fresh private authority'
    peer = f136._Peer(SimpleNamespace(endpoint=state['origin'] + f136.ROUTE,
                                     launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
    peer.login()
    assert peer.select_owner()['response'] == dict(ok=True, snapshot=state['todo'])
    actor, completed, font_comparison = None, [], None
    try:
        guards = []
        for name, text in (('same-text-pending', TWIN), ('pending-sibling', GUARD)):
            state = f136._post(lab, peer, state, 'bulk-seed-' + name,
                               dict(op='add', owner=peer.owner, text=text))
            guards.append(dict(state['todo']['items'][0]))
        state, ids = _seed_completed(lab, peer, state, 'bulk-seed-first')
        captured = _rows(state)
        assert len({row['id'] for row in [*captured, *guards]}) == 4
        assert f050._row(state['todo'], ids['target'])['text'] == guards[0]['text']
        lab.save('bulk-original-scope', dict(owner=peer.owner, completed=captured, pending=guards,
                                           filteredOutCompletedId=ids['hidden'], query='Maple'))
        name = 'ConfirmBulkNormal'
        lab.save('bulk-normal-font-setting', _font_profile(name, 10))
        actor = lab.open(name, '--todo', locale='zh_CN.UTF-8')
        assert actor.identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']
        _step(lab, actor, 'bulk', 'initial-layout', 'layout')
        visible = _step(lab, actor, 'bulk', 'filtered-list', 'filter', snapshot=state['todo'])
        assert {row['id'] for row in visible['view']['rows']} == {ids['target'], *(row['id'] for row in guards)}
        state = _quiet(lab, 'bulk-filter-zero', state, observation)

        state, normal = _geography(lab, actor, state, 'bulk-normal-font', ids['target'], observation)
        # An unsafe before-build may clear directly from its menu. Keep that
        # evidence and explicitly reseed the next observation via the API.
        if observation and not _rows(state):
            state, ids = _seed_completed(lab, peer, state, 'bulk-before-font-reseed')
        lab.close(actor)
        actor = None
        state = _quiet(lab, 'bulk-normal-font-close-zero', state, observation)
        name = 'ConfirmBulkLarge'
        lab.save('bulk-large-font-setting', _font_profile(name, 20))
        actor = lab.open(name, '--todo', locale='zh_CN.UTF-8')
        _step(lab, actor, 'bulk-large', 'initial-layout', 'layout')
        _step(lab, actor, 'bulk-large', 'filtered-list', 'filter', snapshot=state['todo'])
        state, large = _geography(lab, actor, state, 'bulk-large-font', ids['target'], observation)
        font_comparison = _font_comparison(lab, normal, large, observation)

        if observation and not _rows(state):
            state, ids = _seed_completed(lab, peer, state, 'bulk-before-hold-reseed')
        _step(lab, actor, 'bulk-held', 'current-list', 'view', snapshot=state['todo'])
        state, held = _held(lab, actor, state, 'bulk-held', _rows(state), observation)
        if observation and not _rows(state):
            state, ids = _seed_completed(lab, peer, state, 'bulk-before-cancel-reseed')
        _step(lab, actor, 'bulk-cancel', 'current-list', 'view', snapshot=state['todo'])
        state, fresh = _open(lab, actor, state, 'bulk-fresh-cancel', _rows(state), observation)
        if fresh['surface']['dialog']:
            _step(lab, actor, 'bulk-fresh-cancel', 'initial-cancel', strict=not observation)
            state = _quiet(lab, 'bulk-fresh-initial-cancel-zero', state, observation)

        if not observation:
            for method in ('pointer', 'keyboard'):
                if method == 'keyboard':
                    state, ids = _seed_completed(lab, peer, state, 'bulk-keyboard-seed')
                _step(lab, actor, 'bulk-' + method, 'current-list', 'view', snapshot=state['todo'])
                rows = _rows(state)
                before = state
                state, view = _open(lab, actor, state, 'bulk-' + method, rows, False)
                _step(lab, actor, 'bulk-' + method, 'confirmed', 'confirm', method=method)
                state = _clear(lab, 'bulk-' + method + '-exact-post', before, rows, guards)
                _step(lab, actor, 'bulk-' + method, 'surviving-list', 'view', snapshot=state['todo'])
                state = f136._boundary(lab, 'bulk-' + method + '-survivors-zero', state)
                completed.append(dict(method=method, capturedRows=rows, shown=view, receipt=state['posts'][-1]))
        lab.save('bulk-final-installed-surface', actor.call('capture', label='bulk-final-installed'))
        lab.close(actor)
        actor = None
        state = _quiet(lab, 'bulk-normal-close-zero', state, observation)
        final = lab.stop_host()
        assert final['todo'] == state['todo'] and final['posts'] == state['posts']
        return dict(case=lab.case, observationOnly=observation, generations=lab.generation,
                    held=held, explicit=completed, fontComparison=font_comparison,
                    fontPointSizes=[10, 20], pendingOriginals=guards,
                    pendingPreserved=all(row in final['todo']['items'] for row in guards),
                    finalSnapshot=final['todo'], nativePosts=final['posts'], serviceExit=lab.processes[-1])
    finally:
        if actor is not None and actor.name in lab.actors:
            actor.call('release-trigger', label='bulk-cleanup-release', strict=False)
            lab.close(actor)
        if lab.host is not None:
            lab.stop_host()
