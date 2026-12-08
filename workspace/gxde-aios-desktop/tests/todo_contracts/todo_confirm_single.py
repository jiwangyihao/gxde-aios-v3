"""Single-row delete consent: real filtered twins, physical keys and exact native POSTs.

The _before case is an evidence run, not an assertion that every old build must
consume a held key in the same way. Unknown writes and unobserved initial focus
still fail; known unsafe outcomes are named explicitly in its result.
"""
import time
from types import SimpleNamespace

from f050 import ROW_FIELDS, _row
from f136 import ROUTE, _Peer, _boundary, _post
from todo_confirm_single_ui import QUERY, TEXT, act, attach

GUARD = 'Excluded single-delete guard'


def _request(captured):
    return dict(op='remove', owner=captured['owner'], id=captured['id'], expectedRevision=captured['revision'])


def _boundary_result(lab, label, before, captured, *, expected):
    """Classify the real completed ledger, then use the existing exact-effect oracle."""
    started = time.monotonic()

    def settled():
        value = lab.observe()
        return value if time.monotonic() - started >= .4 else None

    observed = lab.wait(settled, label + ' completed native receipts')
    delta = observed['posts'][len(before['posts']):]
    lab.save(label + '-observed', dict(captured=captured, beforeTodo=before['todo'],
             afterTodo=observed['todo'], delta=delta, postDelta=len(delta)))
    assert len(delta) <= 1, 'Unexpected multiple native writes from one single-delete gesture: ' + label
    request = _request(captured) if delta else None
    after = _boundary(lab, label, before, request)
    count = len(after['posts']) - len(before['posts'])
    lab.save(label + '-classification', dict(postDelta=count, expectedDelta=expected,
             exactCapturedRequest=request, outcome='captured-row-removed' if count else 'no-write'))
    if expected is not None:
        assert count == expected, label + ': deletion requires a fresh explicit destructive choice'
    return after, count


def _confirmation(event, captured, *, candidate, focus='cancel'):
    surface, modal = event['surface'], event['surface']['modal']
    assert modal, 'No actual confirmation surface: ' + event['label']
    assert modal['hostXid'] and surface['inputWindow'] == modal['hostXid'], \
        'Keyboard focus is outside the observed confirmation host'
    labels = modal['labels']
    body = [label for label in labels if label['name'] == captured['text']]
    assert len(body) == 1 and body[0]['text'] == captured['text'], 'Confirmation changed or conflated the captured text'
    identities = [label for label in labels if captured['id'] in label['name']]
    # The ID is a separate native label, never prefixed onto the original task text.
    if candidate:
        assert modal['usable'], 'Confirmation or its actionable hit rectangles escape the actual host surface'
        assert len(identities) == 1 and identities[0]['text'] == identities[0]['name'], 'Missing distinct captured-ID label'
        assert identities[0]['accessible'] != body[0]['accessible'], 'ID and original text were merged'
        other = 'remove' if focus == 'cancel' else 'cancel'
        assert modal[focus]['focused'] and not modal[other]['focused'], 'Wrong scoped confirmation focus: expected ' + focus
    return dict(focusedAction=modal['focusedAction'], body=body[0], idLabels=identities,
                presentation=modal['presentation'], hostXid=modal['hostXid'],
                capturedOwner=captured['owner'], capturedId=captured['id'], capturedRevision=captured['revision'])


def _initial_focus(event, captured, *, candidate):
    """Only an unrepeated Return/Enter press and its PNG can prove initial focus."""
    physical, trace, through_png = event['physical'], event['trace'], event['traceAfterCapture']
    if not (physical['key'] in ('Return', 'KP_Enter') and physical['keydowns'] == 1 and physical['keyups'] == 0
            and event['surface']['modal'] and trace['nativePresses'] == through_png['nativePresses'] == 1
            and trace['physicallyDown'] and through_png['physicallyDown']):
        return None
    return dict(_confirmation(event, captured, candidate=candidate), eventLabel=event['label'],
                key=physical['key'], photos=event['photos'], traceAtObservation=trace, traceThroughPng=through_png)


def _restoration(lab, actor, state, captured, sibling, label, *, candidate):
    observed = actor.call('sample', label=label + '-observed-before-recovery')
    entry, recovery = observed['surface']['newEntry'], None
    if entry:
        # Preserve the actual unsafe focus and exact accepted write before any
        # recovery. Closing this form must never turn its evidence into a pass.
        lab.save(label + '-new-entry-before-recovery', dict(event=observed, newEntry=entry,
                 captured=captured, nativeTodo=state['todo'], capturedRemovals=[post for post in state['posts']
                 if post['request'] == _request(captured)]))
        assert not candidate, 'An opener gesture opened a new-entry transient instead of restoring safe list focus'
        _boundary(lab, label + '-before-recovery-no-extra-write', state)
        recovery = actor.call('dismiss-new-entry', observed=entry, label=label + '-escape-observed-new-entry')
        _boundary(lab, label + '-recovery-no-write', state)
    event = actor.call('list', snapshot=state['todo'], label=label)
    original = observed if entry else event
    focus = [c for c in original['surface']['focused'] if c['kind'] in
             ('delete', 'checkbox', 'search', 'new-task', 'new-entry', 'cancel', 'remove')]
    present = any(row['id'] == captured['id'] for row in state['todo']['items'])
    if present:
        valid = len(focus) == 1 and focus[0]['kind'] == 'delete' and focus[0]['id'] == captured['id'] \
            and focus[0]['revision'] == captured['revision']
        expected = dict(kind='delete', id=captured['id'], revision=captured['revision'])
    else:
        valid = len(focus) == 1 and focus[0]['kind'] in ('search', 'new-task')
        expected = dict(kind=['search', 'new-task'])
    wrong_twin = any(c['id'] == sibling for c in focus)
    record = lab.save(label + '-restoration', dict(present=present, expected=expected, focused=focus,
                     sameTextSiblingFocused=wrong_twin, unexpectedNewEntry=entry,
                     contractSatisfied=valid and not wrong_twin and entry is None,
                     event=original, recovery=recovery, afterRecovery=event if recovery else None))
    if candidate:
        assert record['contractSatisfied'], 'Close did not restore the original ID or a safe search/new-task input'
    return record


def run(lab):
    candidate = lab.case == 'todo_confirm_single'
    assert candidate or lab.case == 'todo_confirm_single_before'
    state = lab.start_host()
    assert not state['todo']['items'] and not state['posts'], 'Single confirmation requires a fresh private owner'
    owner = state['todo']['owner']
    peer = _Peer(SimpleNamespace(endpoint=state['origin'] + ROUTE,
                                launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
    peer.login()
    assert peer.select_owner()['response'] == dict(ok=True, snapshot=state['todo']) and peer.owner == owner
    setup_sequences, gestures = [], []

    def seed(label, request):
        nonlocal state
        state = _post(lab, peer, state, label, request)
        setup_sequences.append(state['posts'][-1]['sequence'])

    seed('single-seed-target', dict(op='add', owner=owner, text=TEXT))
    target = state['todo']['items'][0]['id']
    seed('single-seed-guard', dict(op='add', owner=owner, text=GUARD))
    guard_id = state['todo']['items'][0]['id']
    seed('single-seed-identical-sibling', dict(op='add', owner=owner, text=TEXT))
    sibling = state['todo']['items'][0]['id']
    guard, sibling_row = _row(state['todo'], guard_id), _row(state['todo'], sibling)

    def revisioned_target(label):
        nonlocal target
        if not any(row['id'] == target for row in state['todo']['items']):
            # A diagnostic baseline may already have removed its opener. Give the
            # next gesture a fresh official-API fixture, never fake the old ID back.
            seed(label + '-replacement', dict(op='add', owner=owner, text=TEXT))
            target = state['todo']['items'][0]['id']
        if _row(state['todo'], target)['revision'] == 1:
            for done in (True, False):
                row = _row(state['todo'], target)
                seed(label + ('-complete' if done else '-incomplete'),
                     dict(op='update', owner=owner, id=target, expectedRevision=row['revision'], patch={'done': done}))
        row = _row(state['todo'], target)
        assert row['revision'] > 1 and row['done'] is False and row['text'] == sibling_row['text']

    revisioned_target('single-seed-revision')
    initial_target = target
    actor = lab.open('SingleConfirm', '--todo', locale='zh_CN.UTF-8')
    assert actor.identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']

    def prepare(label):
        revisioned_target(label + '-setup')
        event = actor.call('prepare', snapshot=state['todo'], id=target, label=label + '-before')
        captured = event['captured']
        expected = dict(ownerId=owner['hostId'], **{key: _row(state['todo'], target)[key] for key in ROW_FIELDS})
        assert {key: captured[key] for key in expected} == expected and captured['owner'] == owner
        rows = event['view']['rows']
        assert {row['id'] for row in rows} == {target, sibling}, 'The excluded guard became visible or a twin disappeared'
        assert all(row['text'] == TEXT and row['done'] is False for row in rows), 'Twins must look identical'
        twin, = (row for row in rows if row['id'] == sibling)
        assert captured['rowAccessible'] != twin['accessible'], 'The two rows share an accessible identity'
        lab.save(label + '-origin', event)
        return captured

    def finish_opening(label, captured, opening, *, expected_open, focus='cancel'):
        nonlocal state
        before = state
        state, count = _boundary_result(lab, label + '-native', state, captured, expected=0 if candidate else None)
        settled = actor.call('sample', label=label + '-settled')
        modal, new_entry = settled['surface']['modal'], settled['surface']['newEntry']
        assert not (modal and new_entry), 'Both deletion and new-entry forms remain visible: ambiguous baseline outcome'
        if count:
            assert not modal, 'The opener was removed but a confirmation remains: unexpected retargeting'
            outcome = 'removed-without-fresh-choice-opened-new-entry' if new_entry else 'removed-without-fresh-choice'
        elif modal:
            outcome = 'confirmation-open'
        elif new_entry:
            outcome = 'opened-new-entry-without-write'
        else:
            outcome = 'dismissed-without-write'
        if candidate and expected_open:
            assert modal, 'An opener repeat or keyup dismissed the confirmation without fresh consent'
        observation = _confirmation(settled, captured, candidate=candidate, focus=focus) if modal else None
        record = dict(label=label, captured=captured, opening=opening, settled=settled, outcome=outcome,
                      postDelta=count, delta=state['posts'][len(before['posts']):], confirmation=observation,
                      unexpectedNewEntry=new_entry)
        lab.save(label + '-outcome', record)
        return record

    def dismiss(record, key, label):
        nonlocal state
        captured = record['captured']
        if record['outcome'] == 'confirmation-open':
            event = actor.call('tap', key=key, label=label + '-fresh-' + ('escape' if key == 'Escape' else 'initial-action'))
            state, count = _boundary_result(lab, label + '-dismiss-native', state, captured,
                                            expected=0 if candidate or key == 'Escape' else None)
            record['dismissal'] = dict(key=key, event=event, postDelta=count,
                                       outcome='fresh-initial-action-removed' if count else 'closed-without-write')
        record['restoration'] = _restoration(lab, actor, state, captured, sibling, label + '-closed', candidate=candidate)
        state = _boundary(lab, label + '-no-delayed-write', state)
        assert _row(state['todo'], guard_id) == guard and _row(state['todo'], sibling) == sibling_row
        gestures.append(lab.save(label + '-result', record))

    try:
        first = actor.call('filter', snapshot=state['todo'], label='single-original-filtered-window')
        assert [row['id'] for row in first['view']['rows']] == [sibling, target], 'Select the lower twin by ID, not first text match'
        state = _boundary(lab, 'single-filter-no-write', state)
        lab.save('single-fixture', dict(owner=owner, originalTarget=initial_target, sibling=sibling_row,
                 guard=guard, query=QUERY, first=first))

        # One real keydown, X-server repeats, then one real keyup. Return and
        # keypad Enter exercise both activation keys; Space may open on release.
        for key, slug, closing in (('Return', 'return', 'Return'), ('KP_Enter', 'enter', 'Escape'),
                                   ('space', 'space', 'space')):
            label = 'single-held-' + slug
            captured = prepare(label)
            pressed = held = held_native = None
            try:
                pressed = actor.call('press', key=key, label=label + '-keydown')
                held = actor.call('repeat', label=label + '-repeated')
                observed = lab.observe()
                held_native = lab.save(label + '-while-held-native', dict(todo=observed['todo'],
                                       delta=observed['posts'][len(state['posts']):], trace=held['trace']))
            finally:
                released = actor.call('release', label=label + '-keyup')
            first_observed = next((event for event in (pressed, held, released['beforeRelease'], released)
                                   if event['surface']['modal']), None)
            first_scope = (dict(_confirmation(first_observed, captured, candidate=candidate),
                                eventLabel=first_observed['label']) if first_observed else None)
            initial_scope = _initial_focus(pressed, captured, candidate=candidate)
            if candidate:
                assert first_observed, 'The opener never exposed a confirmation'
                if key != 'space':
                    assert initial_scope, 'Initial Enter focus and its PNG were not observed before genuine repeats'
                    assert held['surface']['modal'] and released['surface']['modal'], 'Held Enter dismissed the modal'
                assert not held_native['delta'], 'An opener repeat wrote before any fresh destructive selection'
                for event in (pressed, held, released['beforeRelease'], released):
                    if event['surface']['modal']:
                        _confirmation(event, captured, candidate=True)
            record = finish_opening(label, captured, dict(pressed=pressed, repeated=held, released=released,
                                    whileHeldNative=held_native, initial=initial_scope,
                                    firstObservedConfirmation=first_scope), expected_open=True)
            dismiss(record, closing, label)

        # A tight Space down/up pair also exercises the opener-release path,
        # without the observation delay between press and release above.
        label = 'single-fast-space'
        captured = prepare(label)
        tapped = actor.call('tap', key='space', label=label + '-keydown-keyup')
        record = finish_opening(label, captured, dict(tapped=tapped), expected_open=True)
        dismiss(record, 'Escape', label)

        # Move focus onto Remove while the opener is still physically held. Its
        # inherited keyup is not consent, even though Remove now owns focus.
        label = 'single-explicit-remove'
        captured = prepare(label)
        try:
            opened = actor.call('press', key='Return', label=label + '-opener-keydown')
            initial_scope = _initial_focus(opened, captured, candidate=candidate)
            if opened['surface']['modal']:
                first_scope = dict(_confirmation(opened, captured, candidate=candidate), eventLabel=opened['label'])
                selection = actor.call('choose-remove', label=label + '-fresh-selection-while-held',
                                       dialog=opened['surface']['modal']['dialog']['accessible'])
            else:
                first_scope = None
                selection = dict(reached=False, reason='confirmation-not-open-after-opener', events=[],
                                 selected=None, last=opened, captured=captured)
            observed = lab.observe()
            selected_native = lab.save(label + '-selected-while-held-native', dict(todo=observed['todo'],
                                       delta=observed['posts'][len(state['posts']):],
                                       trace=selection['last']['trace'], operationReached=selection['reached'],
                                       reason=selection['reason']))
        finally:
            released = actor.call('release', label=label + '-orphan-keyup-on-remove')
        selected = selection['selected']['surface']['modal'] if selection['reached'] else None
        before_keyup = released['beforeRelease']['surface']['modal']
        orphan_on_remove = bool(selected and before_keyup and before_keyup['remove']['focused']
                                and before_keyup['dialog']['accessible'] == selected['dialog']['accessible'])
        if candidate:
            assert initial_scope, 'Initial Cancel focus and its PNG were not captured before repeat'
            assert selection['reached'] and selection['selected']['trace']['physicallyDown'], \
                'Remove was not selected while the original Return remained down'
            assert orphan_on_remove, 'The inherited keyup did not target the original focused Remove'
            assert not selected_native['delta'], 'Selecting Remove consumed the still-held opener'
        record = finish_opening(label, captured, dict(pressed=opened, initial=initial_scope, selection=selection,
                                firstObservedConfirmation=first_scope, whileHeldNative=selected_native,
                                released=released), expected_open=True, focus='remove')
        settled_modal = record['settled']['surface']['modal']
        ready = bool(orphan_on_remove and settled_modal and settled_modal['remove']['focused']
                     and settled_modal['dialog']['accessible'] == selected['dialog']['accessible'])
        record['operationAvailability'] = dict(selectionReached=selection['reached'], reason=selection['reason'],
                                              orphanKeyupOnRemove=orphan_on_remove, freshActivationReachable=ready)
        if candidate:
            assert ready, 'Orphan keyup did not leave the original selected Remove ready for fresh consent'
        if ready:
            activated = actor.call('tap', key='Return', label=label + '-fresh-activation')
            state, count = _boundary_result(lab, label + '-accepted', state, captured, expected=1)
            record['explicitChoice'] = dict(selection=selection, orphanKeyup=released, activation=activated,
                                            postDelta=count, request=_request(captured), receipt=state['posts'][-1])
        else:
            assert not candidate
            record['explicitChoice'] = dict(outcome='not-reachable', reason=selection['reason'] or
                                            'original-remove-not-focused-after-opener-release')
            if settled_modal:
                assert opened['surface']['modal'] and settled_modal['dialog']['accessible'] \
                    == opened['surface']['modal']['dialog']['accessible'], 'Cannot dismiss a replacement confirmation'
                escaped = actor.call('tap', key='Escape', label=label + '-unreachable-selection-escape')
                state, count = _boundary_result(lab, label + '-unreachable-selection-escape-native', state,
                                                captured, expected=0)
                record['unreachableDismissal'] = dict(event=escaped, postDelta=count)
        record['restoration'] = _restoration(lab, actor, state, captured, sibling, label + '-after-mutation', candidate=candidate)
        state = _boundary(lab, label + '-no-repeat-or-delayed-write', state)
        gestures.append(lab.save(label + '-result', record))
        assert _row(state['todo'], guard_id) == guard and _row(state['todo'], sibling) == sibling_row
    finally:
        lab.close(actor)
        final = lab.stop_host()

    assert final['todo'] == state['todo'] and final['posts'] == state['posts'], 'Shutdown changed native business state'
    writes = [post for post in final['posts'] if post['sequence'] not in setup_sequences]
    if candidate:
        assert len(writes) == 1 and writes[0]['request']['id'] == initial_target
        assert [row['id'] for row in final['todo']['items']] == [sibling, guard_id]
    unsafe = [g['label'] for g in gestures if g['outcome'] != 'confirmation-open'
              or (g['opening'].get('initial') or g['opening'].get('firstObservedConfirmation')
                  or g.get('confirmation') or {}).get('focusedAction', 'cancel') != 'cancel'
              or g.get('explicitChoice', {}).get('outcome') == 'not-reachable'
              or g.get('dismissal', {}).get('postDelta', 0) or not g['restoration']['contractSatisfied']]
    witnesses = [g['opening']['initial'] for g in gestures if g['opening'].get('initial')]
    initial_evidence = lab.save('single-initial-focus-evidence', dict(
        status='observed-before-repeat' if witnesses else 'inconclusive', witnesses=witnesses,
        requirement='A scoped Return/KP_Enter keydown modal and PNG with exactly one native press throughout'))
    if not candidate and not witnesses:
        lab.save('single-before-inconclusive', dict(mode='before-observation-only', baselineClassification='inconclusive',
                 reason='No Return/KP_Enter initial-focus observation was completed before native repeat',
                 initialFocusEvidence=initial_evidence, observedOutcomes=[dict(label=g['label'], outcome=g['outcome'],
                 operationAvailability=g.get('operationAvailability')) for g in gestures],
                 physicalMutationPosts=writes, finalNativeSnapshot=final['todo']))
        raise AssertionError('Inconclusive baseline: initial Return/Enter focus and PNG were not observed before repeat')
    return dict(mode='candidate-contract' if candidate else 'before-observation-only', owner=owner,
                baselineClassification=None if candidate else 'unsafe-observed' if unsafe else 'already-safe-observed',
                initialFocusEvidence=initial_evidence, unsafeCases=unsafe, originalTarget=initial_target,
                sibling=sibling_row, excludedGuard=guard, setupPostSequences=setup_sequences,
                physicalMutationPosts=writes, gestures=gestures, finalNativeSnapshot=final['todo'],
                hostGenerations=lab.generation)
