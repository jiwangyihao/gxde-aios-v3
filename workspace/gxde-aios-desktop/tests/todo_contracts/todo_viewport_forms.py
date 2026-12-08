"""Installed GX creation/removal viewport contracts, with exact native Host receipts."""
from pathlib import Path
import sys
from types import SimpleNamespace

import f050
import f125
from f136 import _boundary as host_boundary

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from todo_edit_conflict.journey import _Peer, ROUTE
from todo_viewport_forms_ui import act, attach


SCHEMES = ('light', 'dark')
TAIL = 'FORMS-LAST-LINE-END'


def _boundary(lab, label, before, protected, request=None, client=None):
    after = host_boundary(lab, label, before, request, client)
    for row in protected:
        assert f050._row(after['todo'], row['id']) == row, 'An unrelated surviving row changed ID, revision, completion or bytes'
    return after


def _peer_post(lab, peer, state, label, protected, request):
    return _boundary(lab, label, state, protected, request, peer.post(request))


def _capture(state, ident):
    row = f050._row(state['todo'], ident)
    return dict(ownerId=state['todo']['owner']['hostId'], **{key: row[key] for key in f050.ROW_FIELDS})


def _exercise(lab, actor, state, label, protected, sibling, *, kind, action,
              text=None, ident=None, long=False, peer=None):
    """One explicit keyboard finish; peer removal is separately attributed setup."""
    baseline = state
    expected_capture = _capture(state, ident) if kind == 'remove' else dict(ownerId=state['todo']['owner']['hostId'])
    evidence, photos = {}, []

    def step(name, op, *, photo=True, **args):
        value = actor.call(op, **args)
        evidence[name] = lab.save(label + '-' + name, value)
        if photo:
            photos.append(dict(stage=name, **lab.photo(actor, label + '-' + name)))
        return value

    opened = step('opened', 'open', snapshot=state['todo'], kind=kind, id=ident)
    assert opened['captured'] == expected_capture
    state = _boundary(lab, label + '-open-zero-posts', state, protected)
    initial_remove = kind == 'remove' and not long and peer is None
    expected_text = None
    if kind == 'new':
        draft = step('draft', 'draft', text=text, suffix='edited-END' if long else None)
        expected_text = text[:-3] + 'edited-END' if long else text
        assert draft['expectedText'] == expected_text
        # A long GX.TextField is still one line: length alone must not demand a vertical rail.
        step('unconstrained-no-overflow', 'scroll', where='none')
    elif initial_remove:
        assert opened['after']['controls']['cancel']['focused'] and not opened['after']['scroll']['overflow']
    elif not long:
        step('short-body-no-overflow', 'scroll', where='none')
    if long:
        # Constrain real WM geometry, not text properties or application state.
        # The held-origin case keeps enough list height to observe its live removal.
        if kind == 'new':
            step('constrained-layout', 'constrain-entry')
        else:
            step('constrained-layout', 'layout', height=520 if peer is not None else 240)
        top = step('scroll-top', 'scroll', where='top')
        bottom = step('scroll-bottom', 'scroll', where='bottom')
        assert bottom['after']['scroll']['offset'] > top['after']['scroll']['offset']
        if kind == 'remove':
            assert '\n' in expected_capture['text'] and expected_capture['text'].endswith(TAIL)
            assert bottom['after']['controls']['body']['text'] == expected_capture['text']
        else:
            assert bottom['after']['controls']['field']['text'] == expected_text
    if not initial_remove:
        step('keyboard-reachable-buttons', 'buttons')
    state = _boundary(lab, label + '-draft-scroll-buttons-zero-posts', state, protected)
    external = None
    if peer is not None:
        assert kind == 'remove' and action == 'escape'
        request = dict(op='remove', owner=state['todo']['owner'], id=expected_capture['id'],
                       expectedRevision=expected_capture['revision'])
        previous = state
        state = _peer_post(lab, peer, state, label + '-independent-origin-removal', protected, request)
        external = dict(request=request, receipts=state['posts'][len(previous['posts']):])
        held = step('original-control-gone-dialog-held', 'held', snapshot=state['todo'])
        assert held['captured'] == expected_capture and held['after']['native']['form']['identity'] == opened['formIdentity']
        state = _boundary(lab, label + '-held-origin-zero-extra-posts', state, protected)

    before_finish = state
    finished = step('keyboard-finish', 'finish', action=action)
    assert finished['identity'] == opened['formIdentity'] and finished['form']['captured'] == expected_capture
    request = None
    if action == 'confirm':
        request = (dict(op='add', owner=state['todo']['owner'], text=expected_text) if kind == 'new'
                   else dict(op='remove', owner=state['todo']['owner'], id=expected_capture['id'],
                             expectedRevision=expected_capture['revision']))
    state = _boundary(lab, label + '-actual-keyboard-receipt', state, protected, request)
    receipts = state['posts'][len(before_finish['posts']):]
    assert len(receipts) == int(action == 'confirm'), 'A finish was lost, repeated, or cancellation posted'
    if action != 'confirm':
        assert state['todo'] == before_finish['todo']
    elif kind == 'new':
        confirmed = f050._todo_effect(before_finish, state, request)
        assert receipts[0]['request']['text'].encode('utf-8') == expected_text.encode('utf-8')
        protected.append(confirmed)
    else:
        assert all(row['id'] != expected_capture['id'] for row in state['todo']['items'])

    if kind == 'new':
        focus = dict(kind='new-entry', accessible=opened['origin']['newEntry']['accessible'])
    elif action == 'confirm' or external is not None:
        focus = dict(kind='new-task')
    else:
        focus = dict(kind='delete', id=expected_capture['id'], revision=expected_capture['revision'])
    restored = step('restored-original-focus', 'restored', snapshot=state['todo'], focus=focus,
                    forbiddenId=sibling['id'])
    assert restored['focused']['ownerId'] == state['todo']['owner']['hostId']
    if long:
        step('restored-tall-narrow-layout', 'layout', height=520, photo=False)
    step('confirmed-installed-rows', 'view', snapshot=state['todo'],
         focus=focus if focus['kind'] != 'new-entry' else None, forbiddenId=sibling['id'])
    if kind == 'remove' and focus['kind'] == 'new-task':
        step('fallback-explicitly-editable', 'fallback-probe', snapshot=state['todo'], sibling=sibling['id'],
             initialFocus='new-task')
    state = _boundary(lab, label + '-restored-zero-duplicate-posts', state, protected)
    expected_posts = int(action == 'confirm') + int(external is not None)
    delta = state['posts'][len(baseline['posts']):]
    assert len(delta) == expected_posts and f050._row(state['todo'], sibling['id']) == sibling and sibling['done']
    result = dict(entry='entryContent' if kind == 'new' else 'removeContent', scenario=label, action=action,
                  owner=state['todo']['owner'], captured=expected_capture, originalText=text,
                  submittedText=expected_text if action == 'confirm' and kind == 'new' else None,
                  confirmedRow=f050._row(state['todo'], receipts[0]['response']['snapshot']['items'][0]['id'])
                  if kind == 'new' and action == 'confirm' else None,
                  beforePostCount=len(baseline['posts']), afterPostCount=len(state['posts']),
                  keyboardPostCount=len(receipts), expectedKeyboardPostCount=int(action == 'confirm'),
                  duplicatePostCount=len(delta) - expected_posts, keyboardReceipts=receipts,
                  independentOriginRemoval=external, unchangedCompletedSameTextControl=sibling,
                  primaryXid=actor.identity['window']['id'], formIdentity=opened['formIdentity'],
                  evidence=evidence, photos=photos, finalNativeSnapshot=state['todo'])
    return state, lab.save(label + '-result', result)


def run(lab):
    boot = lab.start_host()
    try:
        assert boot['todo']['items'] == [] and boot['posts'] == [], 'Require one fresh private installed Host generation'
        f050._validate(boot)
        owner = boot['todo']['owner']
        peer = _Peer(SimpleNamespace(endpoint=boot['origin'] + ROUTE,
                                    launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
        login, selected = peer.login(), peer.select_owner()
        assert peer.owner == owner and selected['response'] == dict(ok=True, snapshot=boot['todo'])
        lab.save('todo-viewport-forms-independent-login', dict(login=login, selectedOwner=selected))
        state = _boundary(lab, 'todo-viewport-forms-login-zero-posts', boot, [])
        protected, themes, identities = [], [], []

        for scheme in SCHEMES:
            prefix = 'todo-viewport-forms-' + scheme
            theme_start = len(state['posts'])
            multiline = (scheme + '：删除前核对原始行 ID，不能按同名匹配。\n'
                         + '\n'.join('第%02d行：原始中文正文、100%% 和 <原样>；滚动后必须仍可读取。' % index
                                     for index in range(1, 17)) + '\n' + TAIL)
            singleline = (scheme + '：合法单行原值 100% <保留> & '
                          + '长文本仍是同一个单行输入框，末尾可以选中并继续编辑。' * 14 + 'END')
            seeds = {}
            for name, text, done in (('completed-control', multiline, True),
                                      ('original-multiline', multiline, True),
                                      ('original-short', scheme + '：短删除正文', False)):
                request = dict(op='add', owner=owner, text=text)
                state = _peer_post(lab, peer, state, prefix + '-seed-' + name, protected, request)
                row = state['todo']['items'][0]
                if done:
                    request = dict(op='update', owner=owner, id=row['id'], expectedRevision=row['revision'], patch={'done': True})
                    state = _peer_post(lab, peer, state, prefix + '-complete-' + name, protected, request)
                    row = f050._row(state['todo'], row['id'])
                seeds[name] = row
                if name == 'completed-control':
                    protected.append(row)
            sibling, target, short = (seeds[name] for name in ('completed-control', 'original-multiline', 'original-short'))
            assert target['id'] != sibling['id'] and target['text'] == sibling['text']
            assert target['done'] and sibling['done'] and target['revision'] == sibling['revision'] == 2
            seed_posts = state['posts'][theme_start:]
            assert len(seed_posts) == 5
            actor = lab.open('ViewportForms-' + scheme, '--todo', locale='zh_CN.UTF-8', scheme=scheme)
            identity = actor.identity
            assert identity['locale'] == 'zh_CN.UTF-8' and identity['codeset'] == 'UTF-8'
            assert identity['argv'] == ['/mnt/install/usr/bin/gxde-aios-desktop', '--todo']
            for previous in identities:
                for field in ('busHash', 'config', 'qtPid'):
                    assert previous[field] != identity[field], 'Light/dark seats share ' + field
            identities.append(identity)
            journeys = []
            previous_entry = ''
            try:
                lab.save(prefix + '-narrow-workarea', actor.call('layout', height=520))
                lab.save(prefix + '-seeded-native-rows', actor.call('view', snapshot=state['todo']))
                state = _boundary(lab, prefix + '-launch-zero-posts', state, protected)
                for name, action, is_long in (('new-short-cancel', 'cancel', False),
                                               ('new-long-cancel', 'escape', True),
                                               ('new-long-confirm', 'confirm', True)):
                    state, journey = _exercise(lab, actor, state, prefix + '-' + name, protected, sibling,
                                               kind='new', action=action, long=is_long,
                                               text=singleline if is_long else scheme + '：短草稿 END')
                    assert journey['evidence']['opened']['after']['controls']['field']['text'] == previous_entry, 'Reopening lost the unsubmitted new-entry draft'
                    previous_entry = journey['evidence']['draft']['expectedText'] if action != 'confirm' else ''
                    journeys.append(journey)
                for name, ident, is_long in (('remove-short', short['id'], False),
                                              ('remove-multiline', target['id'], True)):
                    for action in (('cancel' if is_long else 'escape'), 'confirm'):
                        state, journey = _exercise(lab, actor, state, prefix + '-' + name + '-' + action,
                                                   protected, sibling, kind='remove', action=action,
                                                   ident=ident, long=is_long)
                        journeys.append(journey)
                # A second, independently removed origin proves cancellation cannot
                # restore a destroyed delegate or a same-text completed neighbour.
                request = dict(op='add', owner=owner, text=multiline)
                state = _peer_post(lab, peer, state, prefix + '-seed-disappearing-origin', protected, request)
                disappearing = state['todo']['items'][0]
                state, journey = _exercise(lab, actor, state, prefix + '-remove-missing-origin-cancel',
                                           protected, sibling, kind='remove', action='escape',
                                           ident=disappearing['id'], long=True, peer=peer)
                journeys.append(journey)
                audit = lab.save(prefix + '-physical-input-audit', actor.call('audit'))
                before_quiet = state
                state = f125._quiet(lab, state, prefix + '-two-poll-intervals-no-repeat')
                assert state['posts'] == before_quiet['posts']
                state = _boundary(lab, prefix + '-final-zero-duplicates', state, protected)
            finally:
                try:
                    lab.save(prefix + '-withdraw-real-workarea', actor.call('reset'))
                finally:
                    desktop_exit = lab.close(actor)
            assert desktop_exit['pid'] == identity['qtPid'] and desktop_exit['qtExit'] == desktop_exit['exit'] == 0
            state = _boundary(lab, prefix + '-normal-exit-zero-posts', state, protected)
            assert len(state['posts']) - theme_start == 10
            assert sum(journey['keyboardPostCount'] for journey in journeys) == 3
            # Sequential private X servers may reuse :99; compare actual socket peer PIDs instead.
            assert all(theme['physicalInput']['xServer']['pid'] != audit['xServer']['pid'] for theme in themes), \
                'Light/dark desktops reused a live X server rather than independent private seats'
            theme = dict(scheme=scheme, locale='zh_CN.UTF-8', installedSeat=identity, owner=owner,
                         seedRows=seeds, seedReceipts=seed_posts, disappearingOrigin=disappearing,
                         narrowWorkareas=[dict(width=360, height=height) for height in sorted({520} | {
                             journey['evidence']['constrained-layout']['after']['native']['workarea']['height']
                             for journey in journeys if 'constrained-layout' in journey['evidence']})],
                         journeys=journeys, physicalInput=audit, keyboardPostCount=3,
                         duplicatePostCount=sum(journey['duplicatePostCount'] for journey in journeys),
                         unchangedCompletedControl=f050._row(state['todo'], sibling['id']),
                         finalNativeSnapshot=state['todo'], desktopExit=desktop_exit)
            themes.append(lab.save(prefix + '-result', theme))

        final = lab.stop_host()
        assert all(final[key] == state[key] for key in ('pid', 'todo', 'portal', 'posts'))
        assert len(final['posts']) == 20 and len(final['todo']['items']) == len(protected) == 4
        assert all(f050._row(final['todo'], row['id']) == row for row in protected)
        replay = lab.save('todo-viewport-forms-w9-scenarios', dict(
            case='todo_viewport_forms', mode='--todo', hostGenerations=1, locale='zh_CN.UTF-8',
            schemes=list(SCHEMES), workareaMethod='existing edit_frame NativeFixture / real Openbox strut',
            scenarios=[dict(scheme=theme['scheme'], owner=owner, seedRows=theme['seedRows'],
                            disappearingOrigin=theme['disappearingOrigin'],
                            exercises=[dict(name=journey['scenario'], entry=journey['entry'],
                                            action=journey['action'], captured=journey['captured'],
                                            originalText=journey['originalText'], submittedText=journey['submittedText'],
                                            keyboardPostCount=journey['keyboardPostCount'],
                                            expectedFocus=journey['evidence']['restored-original-focus']['expectedFocus'],
                                            photos=journey['photos']) for journey in theme['journeys']]) for theme in themes],
            finalNativeSnapshot=final['todo'], preservedRows=protected))
        return dict(case='todo_viewport_forms', owner=owner, hostPid=boot['pid'], hostRestarts=0,
                    themes=themes, keyboardPostCount=6, totalBusinessPosts=len(final['posts']),
                    duplicatePostCount=sum(theme['duplicatePostCount'] for theme in themes),
                    finalNativeSnapshot=final['todo'], replayScenarios=replay, serviceExit=lab.processes[-1])
    finally:
        if lab.host is not None and not lab.actors:
            lab.stop_host()
