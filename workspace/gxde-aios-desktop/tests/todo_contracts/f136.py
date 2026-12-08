"""Installed-only F136: bilingual row accessibility, keyboard menus and ID-bound focus."""
from pathlib import Path
import sys
from types import SimpleNamespace

import f050
import f125

# Reuse the existing independent real-login HTTP client, not the Host witness.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from todo_edit_conflict.journey import _Peer, ROUTE
from f136_ui import act, attach


LOCALES = (('zh-cn', 'zh_CN.UTF-8', 'F136 相同事项'),
           ('en-us', 'en_US.UTF-8', 'F136 identical task'))


def _boundary(lab, label, before, request=None, client=None):
    after = f050._checkpoint(lab, label, before, 'todo' if request is not None else None, request)
    delta = after['posts'][len(before['posts']):]
    if request is not None:
        if request['op'] == 'move':
            order = [row['id'] for row in before['todo']['items'] if row['id'] != request['id']]
            slot = order.index(request['beforeId']) if request['beforeId'] is not None else len(order)
            order.insert(slot, request['id'])
            f125._only_order_changed(before['todo'], after['todo'], order)
        else:
            f050._todo_effect(before, after, request)
        if client is not None:
            receipt, = delta
            assert (client['method'] == 'POST' and client['path'] == ROUTE
                    and client['http'] == receipt['status'] and client['request'] == receipt['request']
                    and client['requestSha256'] == receipt['requestSha256']
                    and client['response'] == receipt['response']), 'Peer and actual Host wire receipts disagree'
    lab.save(label + '-delta', dict(beforePosts=before['posts'], afterPosts=after['posts'],
             postDelta=len(delta), delta=delta, expectedRequest=request, independentClient=client))
    return after


def _post(lab, peer, state, label, request):
    # This client authenticates separately and writes only the public business route.
    # Lab.observe and the installed Host observer remain strictly read-only.
    return _boundary(lab, label, state, request, peer.post(request))


def _capture(state, ident):
    row = f050._row(state['todo'], ident)
    return dict(ownerId=state['todo']['owner']['hostId'], **{key: row[key] for key in f050.ROW_FIELDS})


def _menu_open(lab, actor, state, label, ident, control, key):
    shown = actor.call('menu-open', snapshot=state['todo'], id=ident, control=control, key=key)
    assert shown['captured'] == _capture(state, ident)
    after = _boundary(lab, label + '-open-service', state)
    lab.save(label + '-open-focus', shown)
    lab.photo(actor, label + '-open')
    return after, shown


def _menu_escape(lab, actor, state, label, sibling):
    restored = actor.call('menu-escape', snapshot=state['todo'], forbiddenId=sibling)
    after = _boundary(lab, label + '-escape-service', state)
    lab.save(label + '-escape-focus', restored)
    return after, restored


def _move_request(state, ident):
    rows = state['todo']['items']
    assert len(rows) == 2 and any(row['id'] == ident for row in rows)
    return dict(op='move', owner=state['todo']['owner'], id=ident,
                beforeId=None if rows[0]['id'] == ident else rows[0]['id'],
                expectedOrderRevision=state['todo']['orderRevision'])


def _live_view(lab, actor, state, label, *, control=None, ident=None, sibling):
    view = actor.call('view', snapshot=state['todo'], forbiddenId=sibling,
                      focus=dict(kind=control, id=ident) if control else None)
    lab.save(label + '-focus', view)
    return _boundary(lab, label + '-read-only', state), view


def run(lab):
    boot = lab.start_host()
    assert boot['todo']['items'] == [] and boot['posts'] == [], 'F136 requires a fresh private native owner'
    f050._validate(boot)
    peer = _Peer(SimpleNamespace(endpoint=boot['origin'] + ROUTE,
                                launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
    login, selected = peer.login(), peer.select_owner()
    assert selected['response'] == dict(ok=True, snapshot=boot['todo'])
    assert peer.owner == boot['todo']['owner']
    lab.save('f136-independent-native-login', dict(login=login, selectedOwner=selected))
    state = _boundary(lab, 'f136-login-read-only', boot)
    languages = []

    for language, locale, text in LOCALES:
        prefix = 'f136-' + language
        assert state['todo']['items'] == [], 'Each locale starts without another locale\'s rows'
        start_posts = len(state['posts'])
        actor = lab.open('F136-' + language, '--todo', locale=locale)
        assert actor.identity['locale'] == locale and actor.identity['codeset'] == 'UTF-8'
        assert actor.identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']
        first = actor.call('view', snapshot=state['todo'])
        lab.save(prefix + '-initial-installed-view', first)
        state = _boundary(lab, prefix + '-launch-read-only', state)
        added = []
        for index in (1, 2):
            before = state
            request = dict(op='add', owner=peer.owner, text=text)
            state = _post(lab, peer, state, prefix + '-seed-' + str(index), request)
            added.append(f050._todo_effect(before, state, request))
        # Choose the older/bottom ID, not the first match for an identical name.
        target, sibling = added[0]['id'], added[1]['id']
        unchanged_sibling = added[1]
        pair = actor.call('view', snapshot=state['todo'])
        assert [row['id'] for row in pair['rows']] == [sibling, target]
        assert pair['rows'][0]['text'] == pair['rows'][1]['text'] == text
        assert pair['rows'][0]['checkbox']['name'] == pair['rows'][1]['checkbox']['name']
        assert pair['rows'][0]['checkbox']['accessible'] != pair['rows'][1]['checkbox']['accessible']
        assert pair['rows'][0]['accessible'] != pair['rows'][1]['accessible']
        assert all(row['checkbox']['parentRow']['id'] == row['id'] and row['revision'] == 1
                   and row['checkbox']['checked'] is False for row in pair['rows'])
        lab.save(prefix + '-same-text-distinct-parent-ids', dict(view=pair, selectedId=target, siblingId=sibling))
        lab.photo(actor, prefix + '-same-text-rows')
        state = _boundary(lab, prefix + '-seed-display-read-only', state)
        menu_deltas, toggles, live_cases = [], [], []

        # Both keys on both controls, with the checked and unchecked localized Names.
        for control in ('checkbox', 'delete'):
            for key, key_label in (('Menu', 'menu'), ('shift+F10', 'shift-f10')):
                label = prefix + '-' + control + '-' + key_label
                state, opened = _menu_open(lab, actor, state, label, target, control, key)
                state, escaped = _menu_escape(lab, actor, state, label, sibling)
                assert escaped['origin']['captured'] == opened['captured']
                assert escaped['expectedFocus'] == dict(kind=control, id=target)
                menu_deltas.append(dict(case=label, key=key, control=control, id=target,
                                        openPostDelta=0, escapePostDelta=0,
                                        focus=escaped['after']['focused']))
            label = prefix + ('-space-complete' if control == 'checkbox' else '-space-incomplete')
            before = state
            physical = actor.call('toggle', snapshot=state['todo'], id=target, sibling=sibling)
            captured = physical['captured']
            assert captured == _capture(state, target)
            request = dict(op='update', owner=state['todo']['owner'], id=captured['id'],
                           expectedRevision=captured['revision'], patch={'done': not captured['done']})
            state = _boundary(lab, label + '-service', state, request)
            assert f050._row(state['todo'], sibling) == unchanged_sibling
            assert [{key: row[key] for key in f050.ROW_FIELDS} for row in physical['after']['rows']] \
                == f050._projection(state['todo'])
            assert len(state['posts']) - len(before['posts']) == 1
            lab.save(label + '-focus', physical)
            lab.photo(actor, label)
            toggles.append(dict(captured=captured, postDelta=1, receipt=state['posts'][-1],
                                focus=physical['after']['focused']))
            state = _boundary(lab, label + '-no-duplicate', state)

        removed = []
        for control, key, other_key in (('checkbox', 'Menu', 'shift+F10'),
                                        ('delete', 'shift+F10', 'Menu')):
            label = prefix + '-live-' + control
            focused = actor.call('focus', snapshot=state['todo'], id=target, control=control)
            assert focused['captured'] == _capture(state, target)
            lab.save(label + '-origin', focused)
            state = _boundary(lab, label + '-focus-read-only', state)

            # A real external update advances this ID's revision under native focus.
            original = f050._row(state['todo'], target)
            request = dict(op='update', owner=peer.owner, id=target,
                           expectedRevision=original['revision'], patch={'done': not original['done']})
            state = _post(lab, peer, state, label + '-external-refresh', request)
            state, refreshed = _live_view(lab, actor, state, label + '-refresh',
                                          control=control, ident=target, sibling=sibling)
            assert refreshed['focused'][0]['revision'] == original['revision'] + 1

            # No keyboard input occurs while the external move is reflected live.
            before_view = refreshed
            state = _post(lab, peer, state, label + '-external-move', _move_request(state, target))
            state, moved = _live_view(lab, actor, state, label + '-move',
                                      control=control, ident=target, sibling=sibling)
            old_row, = (row for row in before_view['rows'] if row['id'] == target)
            moved_row, = (row for row in moved['rows'] if row['id'] == target)
            assert old_row['rect'][1] != moved_row['rect'][1], 'Original focused ID did not move on screen'
            lab.photo(actor, label + '-moved-original-id')

            # Rebuild/reorder delegates while the existing GX.Menu retains its origin.
            state, opened = _menu_open(lab, actor, state, label + '-held-move', target, control, key)
            state = _post(lab, peer, state, label + '-held-external-move', _move_request(state, target))
            state, held_move = _live_view(lab, actor, state, label + '-held-move', sibling=sibling)
            state, restored = _menu_escape(lab, actor, state, label + '-held-move', sibling)
            assert restored['origin']['captured'] == opened['captured']
            assert restored['expectedFocus'] == dict(kind=control, id=target)
            menu_deltas.append(dict(case=label + '-held-move', key=key, control=control, id=target,
                                    openPostDelta=0, externalPostDelta=1, escapePostDelta=0,
                                    focus=restored['after']['focused']))

            # Delete precisely the captured origin, leaving a byte-identical same-text sibling.
            state, opened = _menu_open(lab, actor, state, label + '-held-remove', target, control, other_key)
            original = f050._row(state['todo'], target)
            request = dict(op='remove', owner=peer.owner, id=target, expectedRevision=original['revision'])
            state = _post(lab, peer, state, label + '-external-remove', request)
            state, removed_view = _live_view(lab, actor, state, label + '-removed', sibling=sibling)
            state, fallback = _menu_escape(lab, actor, state, label + '-held-remove', sibling)
            assert fallback['origin']['captured'] == opened['captured']
            assert fallback['expectedFocus'] == dict(kind='new-entry')
            assert state['todo']['items'] == [unchanged_sibling]
            reachable = actor.call('fallback-probe', snapshot=state['todo'], sibling=sibling)
            lab.save(label + '-reachable-new-task-input', reachable)
            lab.photo(actor, label + '-new-task-fallback')
            state = _boundary(lab, label + '-fallback-draft-zero-writes', state)
            menu_deltas.append(dict(case=label + '-held-remove', key=other_key, control=control, id=target,
                                    openPostDelta=0, externalPostDelta=1, escapePostDelta=0,
                                    focus=fallback['after']['focused']))
            live_cases.append(dict(control=control, original=focused['captured'],
                                   refreshedFocus=refreshed['focused'], movedFocus=moved['focused'],
                                   heldMoveRows=f050._projection(dict(items=held_move['rows'])),
                                   restoredFocus=restored['after']['focused'],
                                   survivingIds=[row['id'] for row in removed_view['rows']],
                                   removedId=target, fallbackFocus=fallback['after']['focused'],
                                   fallbackKeyboardReachable=reachable['after']['focused']))
            removed.append(target)
            if control == 'checkbox':
                before = state
                request = dict(op='add', owner=peer.owner, text=text)
                state = _post(lab, peer, state, label + '-new-distinct-origin', request)
                target = f050._todo_effect(before, state, request)['id']
                assert target not in {*removed, sibling}, 'A fresh same-text task reused a removed identity'
                actor.call('view', snapshot=state['todo'], focus=dict(kind='new-entry'), forbiddenId=sibling)
                state = _boundary(lab, label + '-replacement-display-read-only', state)

        audit = actor.call('input-audit')
        lab.save(prefix + '-physical-keyboard-audit', audit)
        state = f125._quiet(lab, state, prefix + '-two-poll-intervals-no-retry')
        state = _boundary(lab, prefix + '-final-read-only', state)
        exit_receipt = lab.close(actor)
        assert exit_receipt['qtExit'] == exit_receipt['exit'] == 0
        state = _boundary(lab, prefix + '-normal-exit-zero-writes', state)
        request = dict(op='remove', owner=peer.owner, id=sibling, expectedRevision=unchanged_sibling['revision'])
        state = _post(lab, peer, state, prefix + '-explicit-peer-cleanup', request)
        assert state['todo']['items'] == [] and len(state['posts']) - start_posts == 14
        evidence = dict(locale=locale, installedSeat=actor.identity, owner=peer.owner,
                        initialRows=added, siblingUnchanged=unchanged_sibling, removedOriginIds=removed,
                        keyboardSpace=toggles, menuCancelDeltas=menu_deltas, liveFocus=live_cases,
                        physicalKeyboardOnly=audit['physicalKeyboardOnly'], exit=exit_receipt,
                        beforePostCount=start_posts, afterPostCount=len(state['posts']), postDelta=14)
        languages.append(evidence)
        lab.save(prefix + '-result', evidence)

    state = _boundary(lab, 'f136-final-read-only', state)
    final = lab.stop_host()
    assert all(final[key] == state[key] for key in ('pid', 'todo', 'portal', 'posts'))
    assert len(final['posts']) == 28 and final['todo']['items'] == []
    return dict(case='F136 installed bilingual Todo row keyboard/accessibility', languages=languages,
                hostPid=boot['pid'], owner=peer.owner, hostRestarts=0, totalBusinessPosts=len(final['posts']),
                hostObservation='unchanged Lab.observe GETs and passive native POST/reply ledger',
                finalNativeSnapshot=final['todo'], serviceExit=lab.processes[-1])
