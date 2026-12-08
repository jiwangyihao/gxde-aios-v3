"""Installed Todo editor continuity across a real private-X11 work-area change."""
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace

import f050
import f125

# The seed client owns its own real-login cookie jar; the Host witness stays read-only.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from todo_edit_conflict.journey import _Peer, ROUTE
from edit_frame_ui import act, attach


DRAFT = ('尚未发送的中文长草稿：调整可用工作区不能替我保存或取消。\n'
         + '\n'.join('第%02d行：保留原来的中文、换行和 %d%%；移动窗口后仍要继续输入，不能丢失选区。'
                     % (index, index * 3) for index in range(1, 13))
         + '\n最后一行只选择末尾三个字符：END')


def _boundary(lab, label, before, *, seed_count=None, request=None, client=None):
    after = f050._checkpoint(lab, label, before, 'todo' if request is not None else None, request)
    delta = after['posts'][len(before['posts']):]
    effect = f050._todo_effect(before, after, request) if request is not None else None
    if client is not None:
        receipt, = delta
        assert (client['method'] == 'POST' and client['path'] == ROUTE
                and client['http'] == receipt['status'] and client['request'] == receipt['request']
                and client['requestSha256'] == receipt['requestSha256']
                and client['response'] == receipt['response']), 'Seed client and real Host receipts disagree'
    excluded = len(after['posts']) if seed_count is None else seed_count
    lab.save(label + '-delta', dict(phase=('seed' if client is not None else 'setup')
                                   if seed_count is None else 'exercise',
             beforePostCount=len(before['posts']), afterPostCount=len(after['posts']),
             seedPostCount=excluded, operationPostCount=len(after['posts']) - excluded,
             postDelta=len(delta), delta=delta, expectedRequest=request, confirmedRow=effect,
             independentSeedClient=client))
    return after


def run(lab):
    boot = lab.start_host()
    try:
        assert boot['todo']['items'] == [] and boot['posts'] == [], 'Require a fresh private native owner'
        f050._validate(boot)
        owner = boot['todo']['owner']
        peer = _Peer(SimpleNamespace(endpoint=boot['origin'] + ROUTE,
                                    launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
        login, selected = peer.login(), peer.select_owner()
        assert selected['response'] == dict(ok=True, snapshot=boot['todo']) and peer.owner == owner
        lab.save('edit-frame-independent-native-login', dict(login=login, selectedOwner=selected))
        state = _boundary(lab, 'edit-frame-login-zero-posts', boot)
        seed_rows = []
        for index, text in enumerate(('W8 原始事项：按此行 ID 编辑', 'W8 对照事项：不得改变的另一行'), 1):
            request = dict(op='add', owner=owner, text=text)
            state = _boundary(lab, 'edit-frame-seed-' + str(index), state,
                              request=request, client=peer.post(request))
            seed_rows.append(state['todo']['items'][0])
        original, sibling = seed_rows
        ident = original['id']
        assert ident != sibling['id'] and state['todo']['items'] == [sibling, original]
        seed_count = len(state['posts'])
        assert seed_count == 2 and original['revision'] == sibling['revision'] == 1
        seeded = state
        lab.save('edit-frame-operation-baseline', dict(
            seedPostCount=seed_count, operationPostCount=0, seedReceipts=seeded['posts'],
            originalRow=original, unchangedSibling=sibling, nativeSnapshot=seeded['todo'],
            seedPurpose='One-time independent authenticated setup; excluded from operation POST counts'))

        actor = lab.open('EditFrame', '--todo', locale='zh_CN.UTF-8')
        journeys = []
        try:
            identity = actor.identity
            assert identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']
            assert identity['locale'] == 'zh_CN.UTF-8' and identity['codeset'] == 'UTF-8'
            primary_xid = identity['window']['id']
            state = _boundary(lab, 'edit-frame-attach-zero-posts', state, seed_count=seed_count)

            for button, suffix in (('cancel', 'continued-37%'), ('save', 'saved-58%')):
                label = 'edit-frame-' + button
                before_posts = len(state['posts'])
                row = f050._row(state['todo'], ident)
                expected_capture = dict(ownerId=owner['hostId'],
                                        **{key: row[key] for key in f050.ROW_FIELDS})
                prepared = lab.save(label + '-prepare-ui', actor.call(
                    'prepare', snapshot=state['todo'], id=ident, draft=DRAFT))
                assert prepared['primaryXid'] == primary_xid and prepared['editXid'] != primary_xid
                captured = prepared['captured']
                assert captured == expected_capture and captured['id'] == ident
                assert captured['revision'] == original['revision'], 'Cancel changed the captured original revision'
                state = _boundary(lab, label + '-prepare-zero-posts', state, seed_count=seed_count)

                changed = lab.save(label + '-change-ui', actor.call('change'))
                workarea_photo = lab.photo(actor, label + '-changed-workarea')
                state = _boundary(lab, label + '-change-zero-posts', state, seed_count=seed_count)

                expected = DRAFT[:-3] + suffix
                replaced = lab.save(label + '-replace-ui', actor.call('replace', suffix=suffix))
                assert replaced['expectedDraft'] == expected
                state = _boundary(lab, label + '-replace-zero-posts', state, seed_count=seed_count)
                assert len(state['posts']) == seed_count, 'Preparing or continuing the unsent draft posted a mutation'

                finished = lab.save(label + '-finish-ui', actor.call('finish', button=button))
                request = (dict(op='update', owner=owner, id=captured['id'],
                                expectedRevision=captured['revision'], patch={'text': expected})
                           if button == 'save' else None)
                state = _boundary(lab, label + '-finish-receipt', state,
                                  seed_count=seed_count, request=request)
                confirmed = f050._row(state['todo'], ident)
                if button == 'cancel':
                    assert state['todo'] == seeded['todo'] and state['posts'] == seeded['posts']
                else:
                    assert confirmed['id'] == captured['id'] and confirmed['revision'] == captured['revision'] + 1
                    receipt = state['posts'][-1]
                    actual_text = receipt['request']['patch']['text'].encode('utf-8')
                    assert actual_text == expected.encode('utf-8') and confirmed['text'] == expected
                    lab.save(label + '-exact-utf8-post', dict(
                        seedPostCount=seed_count, operationPostCount=1, serverReceipt=receipt,
                        expectedOwner=owner, originalId=captured['id'], expectedRevision=captured['revision'],
                        expectedText=expected, textUtf8Bytes=len(actual_text),
                        textUtf8Sha256=sha256(actual_text).hexdigest(), confirmedRow=confirmed))
                assert f050._row(state['todo'], sibling['id']) == sibling, 'Editing changed the sibling row'

                restored = lab.save(label + '-restored-ui', actor.call(
                    'restored', snapshot=state['todo'], id=ident))
                assert restored['primaryXid'] == primary_xid and restored['editXid'] == prepared['editXid']
                focused = restored['focused']
                assert (focused['id'] == ident and focused['id'] != sibling['id']
                        and focused['kind'] == 'checkbox' and focused['ownerId'] == owner['hostId']
                        and focused['revision'] == confirmed['revision']), 'Focus did not return to the original row ID'
                restored_photo = lab.photo(actor, label + '-restored-origin')
                state = _boundary(lab, label + '-restored-zero-posts', state, seed_count=seed_count)
                delta = state['posts'][before_posts:]
                assert len(delta) == int(button == 'save')
                journey = dict(button=button, originalId=ident, captured=captured,
                               primaryXid=primary_xid, editXid=prepared['editXid'],
                               draft=DRAFT, suffix=suffix, expectedDraft=expected,
                               prepare=prepared, change=changed, replace=replaced,
                               finish=finished, restored=restored,
                               photos=[workarea_photo, restored_photo],
                               seedPostCount=seed_count, beforePostCount=before_posts,
                               afterPostCount=len(state['posts']), operationPostDelta=len(delta), receipts=delta,
                               confirmedRow=confirmed, unchangedSibling=sibling)
                journeys.append(lab.save(label + '-result', journey))
                if button == 'cancel':
                    lab.save(label + '-reset-ui', actor.call('reset'))
                    state = _boundary(lab, label + '-reset-zero-posts', state, seed_count=seed_count)

            f125._quiet(lab, state, 'edit-frame-two-poll-intervals-no-duplicate')
            state = _boundary(lab, 'edit-frame-settled-zero-posts', state, seed_count=seed_count)
        finally:
            # Withdraw the real WM reservation before closing even when a geometry assertion fails.
            try:
                lab.save('edit-frame-before-exit-reset-ui', actor.call('reset'))
            finally:
                desktop_exit = lab.close(actor)
        assert desktop_exit['pid'] == identity['qtPid'] and desktop_exit['qtExit'] == desktop_exit['exit'] == 0
        state = _boundary(lab, 'edit-frame-desktop-exit-zero-posts', state, seed_count=seed_count)
        final = lab.stop_host()
        assert all(final[key] == state[key] for key in ('pid', 'todo', 'portal', 'posts'))
        assert final['posts'][:seed_count] == seeded['posts'] and len(final['posts']) == seed_count + 1
        assert final['todo']['items'] == [sibling, confirmed] and confirmed['revision'] == original['revision'] + 1
        service_exit = lab.processes[-1]
        assert service_exit['kind'] == 'host' and service_exit['pid'] == boot['pid'] and service_exit['exit'] == 0
        result = dict(case='edit_frame', hostPid=boot['pid'], hostRestarts=0, owner=owner,
                      installedSeat=identity, originalId=ident, originalRevision=original['revision'],
                      primaryXid=primary_xid, siblingUnchanged=sibling,
                      seedPostCount=seed_count, seedReceipts=seeded['posts'],
                      operationPostCount=len(final['posts']) - seed_count,
                      operationReceipts=final['posts'][seed_count:], totalBusinessPosts=len(final['posts']),
                      cancelOperationPosts=journeys[0]['operationPostDelta'],
                      saveOperationPosts=journeys[1]['operationPostDelta'], journeys=journeys,
                      finalNativeSnapshot=final['todo'], desktopExit=desktop_exit, serviceExit=service_exit)
        return lab.save('edit-frame-result', result)
    finally:
        if lab.host is not None and not lab.actors:
            lab.stop_host()
