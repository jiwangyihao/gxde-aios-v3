"""Installed --todo editor/review viewports, on one real Host and two private theme seats."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import f050
import f125
import f136
from edit_frame import DRAFT
from todo_edit_conflict.journey import _Peer, ROUTE
from todo_viewport_edit_ui import act, attach


SHARED = 'W8 同名待办'
SERVER_LONG = ('服务端长版本：只在对照区查看，不能覆盖本地草稿。\n'
               + '\n'.join('服务端第%02d行：保留独立的中文换行与 %d%%，继续向下查看真实的末行。'
                           % (index, index * 3) for index in range(1, 25))
               + '\n服务端最后一行：SERVER-END')


def _rejected(lab, label, before, request):
    after = f125._one_post(lab, before, request, label, ok=False, code='todo/stale-row')
    f050._validate(after)
    assert after['todo'] == before['todo'] and after['portal'] == before['portal'], \
        'The rejected original revision changed authoritative business state'
    lab.save(label + '-delta', dict(expectedRequest=request, delta=after['posts'][len(before['posts']):],
                                   acceptedWrites=0, nativeSnapshotUnchanged=True))
    return after


def _theme(lab, label, requested, opened, photo):
    """Measure the same short-editor text/background region in actual window pixels."""
    from PIL import Image

    geometry = opened['after']['native']['edit']['geometry']
    assert photo['window']['id'] == opened['editXid']
    assert (photo['width'], photo['height']) == (geometry['width'], geometry['height'])
    x, y, width, height = opened['after']['controls']['field']['viewportRect']
    # The initial short text is identical on both seats, unselected, and measured
    # before narrowing. Exclude the frame/rail; include its first text line.
    crop = [x - geometry['x'] + 12, y - geometry['y'] + 8,
            x - geometry['x'] + width - 12, y - geometry['y'] + min(40, height - 8)]
    assert 0 <= crop[0] < crop[2] <= photo['width'] and 0 <= crop[1] < crop[3] <= photo['height']
    with Image.open(Path('/mnt/evidence') / photo['file']) as image:
        assert image.size == (photo['width'], photo['height'])
        histogram = image.crop(crop).convert('L').histogram()
    count = sum(histogram)

    def quantile(fraction):
        threshold, total = max(1, int(count * fraction)), 0
        for luminance, pixels in enumerate(histogram):
            total += pixels
            if total >= threshold:
                return luminance
        raise AssertionError('The screenshot measurement has no pixels')

    background = quantile(.5)
    observed = 'light' if background >= 128 else 'dark'
    foreground = quantile(.005 if observed == 'light' else .995)
    assert observed == requested, 'Requested theme did not appear in the installed editor pixels'
    assert abs(background - foreground) >= 40, 'The measured text/background region lacks visible contrast'
    return lab.save(label + '-theme-pixels', dict(
        requested=requested, observed=observed, screenshot=photo, localCrop=crop,
        pixels=count, backgroundLuminance=background, foregroundLuminance=foreground,
        lowLuminance=quantile(.005), highLuminance=quantile(.995),
        source='Actual installed-window screenshot; same short TextArea text/background region',
        text=opened['captured']['text'], selection=opened['after']['controls']['field']['selections']))


def _journey(lab, actor, scheme, state, peer, original_id, sibling, name):
    conflict = name in ('short-conflict-cancel', 'long-conflict-save')
    long_review = name == 'long-conflict-save'
    button = 'save' if name in ('ordinary-save', 'long-conflict-save') else 'cancel'
    label = 'todo-viewport-edit-' + scheme + '-' + name
    start = state
    steps, photos = {}, {}

    def step(key, op, **args):
        result = actor.call(op, **args)
        steps[key] = lab.save(label + '-' + key + '-ui', result)
        return result

    def photo(key):
        photos[key] = lab.photo(actor, label + '-' + key)
        return photos[key]

    row = f050._row(state['todo'], original_id)
    assert row['text'] == sibling['text'] == SHARED and row['done'] is True
    assert f050._row(state['todo'], sibling['id']) == sibling and row['id'] != sibling['id']
    opened = step('open-short', 'open', snapshot=state['todo'], id=original_id)
    captured = opened['captured']
    assert captured == dict(ownerId=state['todo']['owner']['hostId'],
                            **{key: row[key] for key in f050.ROW_FIELDS})
    assert opened['primaryXid'] == actor.identity['window']['id'] and opened['editXid'] != opened['primaryXid']
    short_photo = photo('short-no-rail')
    theme = _theme(lab, label, scheme, opened, short_photo) if name == 'ordinary-cancel' else None
    state = f136._boundary(lab, label + '-opened-zero-posts', state)

    step('long-draft', 'draft', text=DRAFT)
    narrowed = step('narrow-selected', 'narrow')
    photo('narrow-selected-tail')
    step('draft-top', 'scroll', pane='draft', direction='up')
    photo('draft-top')
    step('draft-end', 'scroll', pane='draft', direction='down')
    photo('draft-selected-end')
    expected = DRAFT
    if not conflict:
        suffix = 'continued-37%' if button == 'cancel' else 'saved-58%'
        continued = step('continued-selection', 'continue', suffix=suffix)
        expected = DRAFT[:-3] + suffix
        assert continued['expectedDraft'] == expected
    state = f136._boundary(lab, label + '-draft-narrow-scroll-zero-posts', state)
    assert state['todo'] == start['todo'] and state['posts'] == start['posts']

    peer_receipt = stale_receipt = current = None
    if conflict:
        # The independent authenticated client writes the ID/revision captured
        # from this actual row, never a label-selected sibling or the Host witness.
        peer_request = peer.update(captured, SERVER_LONG if long_review else '短')
        client = peer.post(peer_request)
        state = f136._boundary(lab, label + '-independent-peer-update', state, peer_request, client)
        peer_receipt = state['posts'][-1]
        current = f050._row(state['todo'], original_id)
        assert current['id'] == captured['id'] and current['revision'] == captured['revision'] + 1
        assert current['done'] is True and f050._row(state['todo'], sibling['id']) == sibling
        step('stale-comparison', 'conflict', current=current, long=long_review)
        stale_request = peer.update(captured, expected)
        state = _rejected(lab, label + '-rejected-captured-revision', state, stale_request)
        stale_receipt = state['posts'][-1]
        photo('long-comparison' if long_review else 'short-comparison-no-rail')
        if long_review:
            step('review-end', 'scroll', pane='review', direction='down')
            photo('server-last-line-and-revision')
            step('independent-draft-top', 'scroll', pane='draft', direction='up')
            step('independent-draft-end', 'scroll', pane='draft', direction='down')
            photo('independent-two-rails')
            step('review-top', 'scroll', pane='review', direction='up')
            photo('captured-id-and-revision')
            step('review-final-version', 'scroll', pane='review', direction='down')
        state = f136._boundary(lab, label + '-comparison-read-only', state)
        assert f050._row(state['todo'], original_id) == current
        if long_review:
            rebased = step('explicit-version-selection', 'rebase')
            assert rebased['localDraft'] == expected
            state = f136._boundary(lab, label + '-explicit-version-zero-posts', state)
            assert f050._row(state['todo'], original_id) == current
            photo('explicit-version-retains-local-draft')

    before_finish = state
    step('footer-' + button, 'finish', button=button)
    selected_revision = current['revision'] if long_review else captured['revision']
    request = (dict(op='update', owner=state['todo']['owner'], id=captured['id'],
                    expectedRevision=selected_revision, patch={'text': expected})
               if button == 'save' else None)
    state = f136._boundary(lab, label + '-footer-receipt', state, request)
    confirmed = f050._row(state['todo'], original_id)
    if button == 'cancel':
        assert state['todo'] == before_finish['todo'] and state['posts'] == before_finish['posts']
    else:
        assert confirmed['revision'] == selected_revision + 1 and confirmed['text'] == expected
        receipt = state['posts'][-1]
        assert receipt['request']['patch']['text'].encode('utf-8') == expected.encode('utf-8')
        assert state['posts'][len(before_finish['posts']):] == [receipt], 'Explicit save did not produce exactly one POST'
    assert confirmed['id'] == captured['id'] and confirmed['done'] is True
    assert f050._row(state['todo'], sibling['id']) == sibling
    restored = step('restored-original-row', 'restored', snapshot=state['todo'], id=original_id, sibling=sibling['id'])
    assert restored['editXid'] == opened['editXid'] and restored['primaryXid'] == opened['primaryXid']
    focused = restored['focused']
    assert (focused['id'] == original_id and focused['id'] != sibling['id']
            and focused['revision'] == confirmed['revision'] and focused['kind'] == 'checkbox'
            and focused['ownerId'] == captured['ownerId'])
    photo('restored-original-row-control')
    state = f136._boundary(lab, label + '-focus-restored-zero-posts', state)
    step('withdraw-private-reservation', 'reset')
    state = f136._boundary(lab, label + '-workarea-restored-zero-posts', state)

    delta = state['posts'][len(start['posts']):]
    assert len(delta) == 2 * int(conflict) + int(button == 'save')
    primary = [receipt for receipt in delta if peer_receipt is None or receipt['sequence'] != peer_receipt['sequence']]
    accepted = [receipt for receipt in primary if receipt['response']['ok']]
    rejected = [receipt for receipt in primary if not receipt['response']['ok']]
    assert len(accepted) == int(button == 'save') and rejected == ([stale_receipt] if conflict else [])
    result = lab.save(label + '-result', dict(
        entry='--todo', scheme=scheme, journey=name, desktopIdentity=actor.identity,
        captured=captured, originalId=original_id, initialSameNameSibling=sibling,
        sameNameIdsAtOpen=[original_id, sibling['id']], localDraft=expected,
        localDraftUtf8Sha256=sha256(expected.encode('utf-8')).hexdigest(),
        primaryXid=opened['primaryXid'], editXid=opened['editXid'],
        narrowGeometry=narrowed['after']['native']['edit']['geometry'],
        peerCurrentRow=current, peerReceipt=peer_receipt, rejectedOriginalRevision=stale_receipt,
        explicitSaveRequest=request, selectedExpectedRevision=selected_revision if button == 'save' else None,
        beforePostCount=len(start['posts']), afterPostCount=len(state['posts']), operationReceipts=delta,
        primaryReceipts=primary, primaryAcceptedWrites=len(accepted), primaryRejectedRequests=len(rejected),
        cancelAcceptedWrites=0 if button == 'cancel' else None, finalRow=confirmed,
        unchangedSibling=f050._row(state['todo'], sibling['id']), restoredFocus=focused,
        steps=steps, photos=photos, themeMeasurement=theme))
    return state, result


def run(lab):
    boot = lab.start_host()
    try:
        f050._validate(boot)
        assert boot['todo']['items'] == [] and boot['posts'] == [], 'Require one fresh private native Host generation'
        owner = boot['todo']['owner']
        peer = _Peer(SimpleNamespace(endpoint=boot['origin'] + ROUTE,
                                     launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
        login, selected = peer.login(), peer.select_owner()
        assert peer.owner == owner and selected['response'] == dict(ok=True, snapshot=boot['todo'])
        lab.save('todo-viewport-edit-independent-login', dict(login=login, selectedOwner=selected))
        state = f136._boundary(lab, 'todo-viewport-edit-login-zero-posts', boot)
        seeded_rows = []
        for kind in ('sibling', 'original'):
            request = peer.add(SHARED)
            state = f136._post(lab, peer, state, 'todo-viewport-edit-seed-' + kind, request)
            seeded_rows.append(state['todo']['items'][0])
        sibling, original = seeded_rows
        original_id = original['id']
        assert original_id != sibling['id'] and original['text'] == sibling['text']
        request = dict(op='update', owner=owner, id=original_id,
                       expectedRevision=original['revision'], patch={'done': True})
        state = f136._post(lab, peer, state, 'todo-viewport-edit-seed-completed-original', request)
        original = f050._row(state['todo'], original_id)
        seeded = state
        seed_count = len(state['posts'])
        assert seed_count == 3 and original['done'] is True and sibling['done'] is False
        lab.save('todo-viewport-edit-operation-baseline', dict(
            seedPostCount=seed_count, original=original, sibling=sibling, snapshot=state['todo'],
            setup='Independent real-login client; seed receipts excluded from primary-operation counts'))

        actors = {scheme: lab.open('ViewportEdit' + scheme.title(), '--todo', locale='zh_CN.UTF-8', scheme=scheme)
                  for scheme in ('light', 'dark')}
        identities = {scheme: actor.identity for scheme, actor in actors.items()}
        for field in ('display', 'busHash', 'config', 'qtPid'):
            assert identities['light'][field] != identities['dark'][field], 'Theme seats share ' + field
        for identity in identities.values():
            assert identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']
            assert identity['locale'] == 'zh_CN.UTF-8' and identity['codeset'] == 'UTF-8'
        state = f136._boundary(lab, 'todo-viewport-edit-two-private-seats-zero-posts', state)

        journeys, preconditions, audits, exits = [], [], {}, {}
        for scheme, actor in actors.items():
            for name in ('ordinary-cancel', 'ordinary-save', 'short-conflict-cancel', 'long-conflict-save'):
                row = f050._row(state['todo'], original_id)
                if row['text'] != SHARED:
                    label = 'todo-viewport-edit-' + scheme + '-' + name + '-same-name-precondition'
                    request = peer.update(row, SHARED)
                    state = f136._post(lab, peer, state, label, request)
                    preconditions.append(state['posts'][-1])
                state, result = _journey(lab, actor, scheme, state, peer, original_id, sibling, name)
                journeys.append(result)
            state = f125._quiet(lab, state, 'todo-viewport-edit-' + scheme + '-two-polls-no-duplicate')
            audits[scheme] = lab.save('todo-viewport-edit-' + scheme + '-physical-input-audit', actor.call('input-audit'))
            exits[scheme] = lab.close(actor)
            assert exits[scheme]['pid'] == identities[scheme]['qtPid'] and exits[scheme]['qtExit'] == exits[scheme]['exit'] == 0
            state = f136._boundary(lab, 'todo-viewport-edit-' + scheme + '-exit-zero-posts', state)

        themes = {item['scheme']: item['themeMeasurement'] for item in journeys if item['themeMeasurement'] is not None}
        assert themes['light']['observed'] == 'light' and themes['dark']['observed'] == 'dark'
        assert themes['light']['text'] == themes['dark']['text'] == SHARED
        assert themes['light']['localCrop'] == themes['dark']['localCrop'], 'Theme evidence measured different editor regions'
        assert themes['light']['backgroundLuminance'] - themes['dark']['backgroundLuminance'] >= 64
        assert themes['dark']['foregroundLuminance'] - themes['light']['foregroundLuminance'] >= 64
        final = lab.stop_host()
        assert all(final[key] == state[key] for key in ('pid', 'todo', 'portal', 'posts'))
        assert final['pid'] == boot['pid'] and final['posts'][:seed_count] == seeded['posts']
        assert len(final['posts']) == seed_count + len(preconditions) + sum(len(item['operationReceipts']) for item in journeys)
        assert f050._row(final['todo'], sibling['id']) == sibling and f050._row(final['todo'], original_id)['done'] is True
        assert sum(item['primaryAcceptedWrites'] for item in journeys) == 4
        assert sum(item['primaryRejectedRequests'] for item in journeys) == 4
        service_exit = lab.processes[-1]
        assert service_exit['kind'] == 'host' and service_exit['pid'] == boot['pid'] and service_exit['exit'] == 0
        return lab.save('todo-viewport-edit-result', dict(
            case='todo_viewport_edit', entry='--todo', hostPid=boot['pid'], hostRestarts=0,
            owner=owner, originalId=original_id, siblingId=sibling['id'], seedPostCount=seed_count,
            independentPreconditionReceipts=preconditions, identities=identities, themes=themes,
            journeys=journeys, physicalInputAudits=audits, desktopExits=exits, serviceExit=service_exit,
            primaryAcceptedWrites=4, primaryRejectedOriginalRevisionRequests=4,
            finalPostCount=len(final['posts']), finalNativeSnapshot=final['todo']))
    finally:
        for actor in list(lab.actors.values()):
            try:
                actor.call('reset')
            finally:
                lab.close(actor)
        if lab.host is not None:
            lab.stop_host()
